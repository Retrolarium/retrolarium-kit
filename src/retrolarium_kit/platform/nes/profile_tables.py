"""Find where a game keeps the tables and constants a kit codec reads.

    rltool profile tables [--root GAME] [--check] [--list REVISION:LABEL]

The kit reads what a game draws with (scenery tables, metatile numbers) from
the image built from the game's own disassembly, so none of it is copied
into the kit. A profile only records where each value lies. This works those
places out from the ca65 debug files of the game's builds and prints them as
the "tables" parameter of an nes.byte-tables.v1 resource, per revision; with
--check it compares them with the game's config/game_profile.json instead,
so a source change that moves a table fails the game's tests.

The spec belongs to the game: its repository keeps it as
config/profile_tables.json, beside the labels it names. It names every
value without its contents: a table by its label
(its size runs to the next label unless given), and a constant an
instruction loads by the label before it and which immediate operand it is
among the instructions assembled after that label ("immediate": 0 is the
first). Lines a revision does not assemble are skipped, so one spec serves
every revision built from the same source.

An entry may also name `resource`: its span is then compared directly with
that resource's file_offset/size parameters, including revision overrides.
This covers fixed-span codecs such as CHR without inventing byte-tables data.
For nes.record-table.v1, `table` selects the zero-based storage table; its size
is the record count times the number of byte fields in that table.

Each revision says which debug file to read and how offsets count: "image"
from the start of the output file, or "payload" from the start of the
segment the value lies in (an FDS file or a Vs. PRG payload).
"""

from __future__ import annotations

import json
import re
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path

from retrolarium_kit.core.errors import KitError
from retrolarium_kit.platform.nes import records

IMMEDIATE = re.compile(r"^\s*(?:[A-Za-z_][A-Za-z0-9_]*:\s*)?(?:LD[AXY]|CMP|CP[XY]|ORA|AND|ADC|SBC|EOR)\s+#", re.I)
CODEC = "nes.byte-tables.v1"


class ProfileTablesError(ValueError, KitError):
    """A spec, debug file or profile the tables cannot be worked out from."""


@dataclass(frozen=True)
class Segment:
    start: int
    size: int
    output_offset: int | None


def _fields(line: str) -> dict[str, str]:
    result = {}
    for part in line.split("\t", 1)[1].split(","):
        key, _, value = part.partition("=")
        result[key] = value.strip('"')
    return result


class DebugInfo:
    """The parts of an ld65 --dbgfile the tables need."""

    def __init__(self, path: Path, root: Path):
        if not path.is_file():
            raise ProfileTablesError(f"{path} is not here: build the revision first")
        self.files: dict[int, Path] = {}
        self.segments: dict[int, Segment] = {}
        self.spans: dict[int, tuple[int, int, int]] = {}
        self.line_spans: dict[tuple[int, int], list[int]] = {}
        self.lines: dict[int, tuple[int, int]] = {}
        self.symbols: dict[str, tuple[int, int]] = {}
        for raw in path.read_text(encoding="utf-8").splitlines():
            kind = raw.split("\t", 1)[0]
            if kind not in {"file", "seg", "span", "line", "sym"}:
                continue
            item = _fields(raw)
            if kind == "file":
                # Relative source names count from the game's root, where it builds.
                self.files[int(item["id"])] = root / Path(item["name"].replace("\\", "/"))
            elif kind == "seg":
                self.segments[int(item["id"])] = Segment(
                    int(item["start"], 16), int(item["size"], 16), int(item["ooffs"]) if "ooffs" in item else None
                )
            elif kind == "span":
                self.spans[int(item["id"])] = (int(item["seg"]), int(item["start"]), int(item["size"]))
            elif kind == "line":
                key = (int(item["file"]), int(item["line"]))
                self.lines[int(item["id"])] = key
                if "span" in item:
                    self.line_spans.setdefault(key, []).extend(int(span) for span in item["span"].split("+"))
            elif kind == "sym" and item.get("type") == "lab" and "val" in item:
                definition = int(item["def"].split("+")[0])
                self.symbols[item["name"]] = (int(item["val"], 16), definition)
        self.addresses = sorted(value for value, _ in self.symbols.values())

    def label(self, name: str) -> int:
        if name not in self.symbols:
            raise ProfileTablesError(f"label {name} is not in the debug file")
        return self.symbols[name][0]

    def next_label_after(self, address: int) -> int:
        index = bisect_right(self.addresses, address)
        if index == len(self.addresses):
            raise ProfileTablesError(f"no label follows ${address:04X}")
        return self.addresses[index]

    def _assembled_after(self, name: str):
        """The source lines assembled after label name, as (span, text)."""
        if name not in self.symbols:
            raise ProfileTablesError(f"label {name} is not in the debug file")
        file_id, line = self.lines[self.symbols[name][1]]
        source = self.files[file_id].read_text(encoding="utf-8").splitlines()
        for number in range(line + 1, len(source) + 1):
            spans = self.line_spans.get((file_id, number))
            if spans:
                yield self.spans[spans[0]], source[number - 1].split(";", 1)[0], number

    def position(self, segment: int, start: int) -> tuple[Segment, int]:
        """A span start as (segment, address in the segment's own counting).
        Spans count from the segment start; label values may not (a source
        that sets its own origin), so placements go through spans."""
        record = self.segments[segment]
        return record, record.start + start

    def table(self, name: str) -> tuple[Segment, int]:
        (segment, start, _), _, _ = next(self._assembled_after(name))
        return self.position(segment, start)

    def immediates(self, name: str):
        """Each immediate instruction assembled after label name, in order,
        as (segment, operand address, source text)."""
        for (segment, start, size), text, number in self._assembled_after(name):
            if not IMMEDIATE.match(text):
                continue
            if size != 2:
                raise ProfileTablesError(f"line {number} after {name} is not a two-byte instruction")
            record, address = self.position(segment, start + 1)
            yield record, address, text.strip()

    def immediate(self, name: str, which: int) -> tuple[Segment, int]:
        for index, (segment, address, _) in enumerate(self.immediates(name)):
            if index == which:
                return segment, address
        raise ProfileTablesError(f"{name} has fewer than {which + 1} immediates after it")


def resolve(entries: list[dict], debug: DebugInfo, mode: str) -> dict[str, dict[str, int]]:
    result: dict[str, dict[str, int]] = {}
    for entry in entries:
        if "immediate" in entry:
            (segment, address), size = debug.immediate(entry["after"], int(entry["immediate"])), 1
        else:
            segment, address = debug.table(entry["label"])
            value = debug.label(entry["label"])
            size = int(entry["size"]) if "size" in entry else debug.next_label_after(value) - value
        if mode == "image":
            if segment.output_offset is None:
                raise ProfileTablesError("an image offset needs a segment written to the output file")
            offset = segment.output_offset + address - segment.start
        elif mode == "payload":
            offset = address - segment.start
        else:
            raise ProfileTablesError(f"unknown offset mode {mode!r}")
        result[entry["name"]] = {"file_offset": offset, "size": size}
    return result


def match(settings: dict, resolved: dict, game_root: Path) -> dict[str, dict[str, int]]:
    """Offsets in a revision the disassembly does not build: each table of a
    built reference revision, found once in this revision's image."""
    reference = (game_root / settings["reference_image"]).read_bytes()
    image = (game_root / settings["image"]).read_bytes()
    result = {}
    for name, place in resolved[settings["revision"]].items():
        if place["size"] < 4:
            raise ProfileTablesError(f"{name}: a constant this short cannot be found by its bytes")
        needle = reference[place["file_offset"] : place["file_offset"] + place["size"]]
        found = image.find(needle)
        if found < 0 or image.find(needle, found + 1) >= 0:
            raise ProfileTablesError(f"{name} is not in {settings['image']} exactly once")
        result[name] = {"file_offset": found, "size": place["size"]}
    return result


def load_spec(game_root: Path, spec_path: Path | None = None) -> dict:
    path = spec_path or game_root / "config" / "profile_tables.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProfileTablesError(f"cannot read {path}: {exc}") from exc


def resolve_all(
    game_root: Path, spec: dict, revisions: set[str] | None = None, *, assembly_root: Path | None = None
) -> dict[str, dict]:
    """Every revision's tables: only the given revisions, and a revision
    found by match only when its image and its reference are here."""
    selected = None if revisions is None else set(revisions)
    if selected is not None:
        for revision in revisions:
            settings = spec["revisions"].get(revision)
            if settings is None:
                raise ProfileTablesError(f"unknown revision {revision}")
            if "match" in settings:
                selected.add(settings["match"]["revision"])
    output: dict[str, dict] = {}
    for revision, settings in spec["revisions"].items():
        if "match" in settings or (selected is not None and revision not in selected):
            continue
        debug = DebugInfo(game_root / settings["dbg"], assembly_root or game_root)
        output[revision] = resolve(spec["engines"][settings["engine"]], debug, settings["offsets"])
    for revision, settings in spec["revisions"].items():
        if "match" not in settings or (revisions is not None and revision not in revisions):
            continue
        found = settings["match"]
        if (
            found["revision"] in output
            and (game_root / found["image"]).is_file()
            and (game_root / found["reference_image"]).is_file()
        ):
            output[revision] = match(found, output, game_root)
    if revisions is not None:
        for revision in sorted(revisions):
            if not output.get(revision):
                raise ProfileTablesError(f"no tables checked for {revision}: check the reference and revision images")
        output = {key: value for key, value in output.items() if key in revisions}
    return output


def listing(game_root: Path, spec: dict, which: str) -> list[str]:
    """The immediates a revision assembles after a label, to write a spec."""
    revision, _, label = which.partition(":")
    debug = DebugInfo(game_root / spec["revisions"][revision]["dbg"], game_root)
    return [f"{index} {text}" for index, (_, _, text) in enumerate(debug.immediates(label))]


def resource_spans(profile: dict, revision_id: str) -> dict[tuple[str, int | None], dict[str, int]]:
    """Storage spans of fixed resources, including every record-table plane."""
    revision = next((r for r in profile.get("revisions", []) if r["id"] == revision_id), None)
    if revision is None:
        raise ProfileTablesError(f"{revision_id} is not a revision of the profile")
    own = revision.get("resources")
    result = {}
    for resource in own if own is not None else profile.get("resources", []):
        parameters = dict(resource.get("parameters", {}))
        if own is None:
            for override in revision.get("resource_overrides") or []:
                if override.get("id") == resource["id"]:
                    parameters.update(override.get("parameters", {}))
        if resource.get("codec") == records.CODEC:
            shape = records.layout(parameters, resource["id"])
            for index, table in enumerate(shape["tables"]):
                result[(resource["id"], index)] = {
                    "file_offset": table["file_offset"],
                    "size": shape["records"] * len(table["fields"]),
                }
        elif "file_offset" in parameters and "size" in parameters:
            result[(resource["id"], None)] = {key: parameters[key] for key in ("file_offset", "size")}
    return result


def _profile_tables(
    profile: dict,
    revision_id: str,
    names: set[str],
    bindings: dict[str, str] | None = None,
    table_bindings: dict[str, int] | None = None,
) -> dict:
    """A revision's tables as config/game_profile.json records them: the
    byte-tables resources naming these tables, from the revision's own
    resources or from the shared ones with the revision's override."""
    revision = next((r for r in profile.get("revisions", []) if r["id"] == revision_id), None)
    if revision is None:
        raise ProfileTablesError(f"{revision_id} is not a revision of the profile")
    own = revision.get("resources")
    recorded = {}
    bindings = bindings or {}
    table_bindings = table_bindings or {}
    spans = resource_spans(profile, revision_id) if table_bindings else {}
    for resource in own if own is not None else profile.get("resources", []):
        # A spec entry with `resource` binds a native span directly to that
        # resource's file_offset/size; it need not use the byte-tables codec.
        bound = {name for name in names if bindings.get(name) == resource["id"]}
        if bound:
            parameters = dict(resource.get("parameters", {}))
            if own is None:
                for override in revision.get("resource_overrides") or []:
                    if override.get("id") == resource["id"]:
                        parameters.update(override.get("parameters", {}))
            for name in bound:
                if name in recorded:
                    raise ProfileTablesError(f"{revision_id}: resource binding {name} is ambiguous")
                if name in table_bindings:
                    index = table_bindings[name]
                    if (
                        resource.get("codec") != records.CODEC
                        or type(index) is not int
                        or (resource["id"], index) not in spans
                    ):
                        raise ProfileTablesError(f"{revision_id}: invalid storage table for {name}")
                    recorded[name] = spans[(resource["id"], index)]
                else:
                    recorded[name] = {key: parameters.get(key) for key in ("file_offset", "size")}
        if resource.get("codec") != CODEC:
            continue
        tables = resource.get("parameters", {}).get("tables", {})
        if own is None:
            for override in revision.get("resource_overrides") or []:
                if override.get("id") == resource["id"] and "tables" in override.get("parameters", {}):
                    tables = override["parameters"]["tables"]
        for name in sorted((names - bindings.keys()) & tables.keys()):
            if name in recorded:
                raise ProfileTablesError(f"{revision_id}: table {name} belongs to more than one {CODEC} resource")
            recorded[name] = tables[name]
    missing = names - recorded.keys()
    if missing:
        raise ProfileTablesError(f"{revision_id}: the profile has no tables or resource bindings {sorted(missing)}")
    return recorded


def check(
    game_root: Path, spec: dict, revisions: set[str] | None = None, *, assembly_root: Path | None = None
) -> list[str]:
    """Where config/game_profile.json disagrees with the tables the builds
    give (empty when it agrees)."""
    path = game_root / "config" / "game_profile.json"
    try:
        profile = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProfileTablesError(f"cannot read {path}: {exc}") from exc
    built = resolve_all(game_root, spec, revisions, assembly_root=assembly_root)
    problems = []
    for revision, tables in built.items():
        settings = spec["revisions"][revision]
        engine = settings.get("engine") or spec["revisions"][settings["match"]["revision"]]["engine"]
        entries = spec["engines"][engine]
        names = {entry["name"] for entry in entries}
        bindings = {entry["name"]: entry["resource"] for entry in entries if "resource" in entry}
        table_bindings = {entry["name"]: entry["table"] for entry in entries if "table" in entry}
        recorded = _profile_tables(profile, revision, names, bindings, table_bindings)
        for name, place in tables.items():
            have = recorded.get(name)
            if have != place:
                problems.append(f"{revision} {name}: the profile has {have}, the build gives {place}")
    return problems
