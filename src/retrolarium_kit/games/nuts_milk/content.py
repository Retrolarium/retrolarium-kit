"""Maintained source projects for Nuts & Milk Japan."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from retrolarium_kit.core import assets, source_snapshot
from retrolarium_kit.core.authoring import AuthoringError
from retrolarium_kit.core.build_toolchains import materialize_build_toolchain
from retrolarium_kit.core.errors import KitError
from retrolarium_kit.core.file_io import atomic_write, atomic_write_json
from retrolarium_kit.core.game_profiles import load_game_profile, recognize_revision
from retrolarium_kit.core.project import _ca65_build
from retrolarium_kit.games.nuts_milk import music, preview_data
from retrolarium_kit.platform.nes.resources import build_resources, decode_resources, parse_resource_document
from retrolarium_kit.platform.nes import profile_tables

PROFILE = "nuts-milk-jp.v1"
SOURCE_DIRECTORY = "nuts-milk-source"
# Keep generated for older published source layouts and derived snapshot data.
FOLDERS = ("src", "generated", "assets", "config")
MANIFEST = "assets/manifest.json"
DOCUMENT = "content/graphics.json"
ROM_NAME = "nuts-milk-j.nes"
OUTPUT = "build/nuts-milk-edited.nes"


class NutsMilkContentError(ValueError, KitError):
    """The source snapshot or its build is invalid."""


NutsMilkError = NutsMilkContentError


def _profile(snapshot: Path) -> Path:
    return snapshot / "config/game_profile.json"


def _cut(revision: str):
    def cut(snapshot: Path, rom: Path) -> list[str]:
        manifest = assets.load(snapshot / MANIFEST, snapshot)
        assets.split(manifest, [revision], {revision: rom})
        preview_data.write(snapshot, rom)
        return sorted(
            {preview_data.RELATIVE_PATH, *(f"{manifest.output}/{asset.path}" for asset in manifest.assets_of(revision))}
        )

    return cut


def _export(snapshot: Path):
    def export() -> None:
        (snapshot / "content").mkdir(parents=True, exist_ok=True)
        payload = (snapshot / ROM_NAME).read_bytes()
        profile, revision = recognize_revision(payload, [load_game_profile(_profile(snapshot))])
        atomic_write_json(snapshot / DOCUMENT, decode_resources(payload, profile, revision).as_dict())

    return export


def revisions(root: Path) -> dict[str, str]:
    profile = json.loads((root / "config/game_profile.json").read_text(encoding="utf-8"))
    return {item["id"]: item["sha256"] for item in profile["revisions"]}


def documents() -> list[str]:
    return [DOCUMENT]


def _merge_added_metatiles(mine: Path, original: Path, fresh: Path) -> bytes | None:
    """Carry older edits only when every existing resource baseline is identical."""
    old, new, edited = (json.loads(p.read_text(encoding="utf-8")) for p in (original, fresh, mine))
    if any(not isinstance(d, dict) or not isinstance(d.get("resources"), list) for d in (old, new, edited)):
        return None
    if any(
        not isinstance(r, dict) or not isinstance(r.get("id"), str) for d in (old, new, edited) for r in d["resources"]
    ):
        raise NutsMilkContentError("resource baseline contains an invalid resource record")
    tables = [{r["id"]: r for r in d["resources"]} for d in (old, new, edited)]
    before, after, current = tables
    if set(after) - set(before) != {"terrain-metatiles"} or set(current) != set(before):
        return None
    if any(after.get(key) != value for key, value in before.items()):
        return None
    if any(
        {k: v for k, v in d.items() if k != "resources"} != {k: v for k, v in old.items() if k != "resources"}
        for d in (new, edited)
    ):
        return None
    merged = dict(new)
    merged["resources"] = [current.get(r["id"], r) for r in new["resources"]]
    return (json.dumps(merged, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def import_source(source_root: Path, rom: Path, project_root: Path, revision: str, rom_name: str) -> list[str]:
    try:
        source_snapshot.create(
            source_root,
            rom,
            Path(project_root) / SOURCE_DIRECTORY,
            folders=FOLDERS,
            revision=revision,
            rom_name=ROM_NAME,
            cut=_cut(revision),
            export=lambda snapshot: _export(snapshot)(),
        )
        return documents()
    except (
        source_snapshot.SnapshotError,
        assets.AssetsError,
        AuthoringError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ) as exc:
        raise NutsMilkContentError(str(exc)) from exc


def refresh_source(source_root: Path, project_root: Path, original: Path) -> list[str] | None:
    """Refresh maintained source, carrying edits over an unchanged resource baseline."""
    snapshot = Path(project_root) / SOURCE_DIRECTORY
    try:
        record = source_snapshot.verify(snapshot)
        preview_path = snapshot / preview_data.RELATIVE_PATH
        current_preview = (
            preview_path.is_file()
            and json.loads(preview_path.read_text(encoding="utf-8")).get("schema_version")
            == preview_data.SCHEMA_VERSION
        )
        if source_snapshot.current(snapshot, source_root, FOLDERS) and current_preview:
            return None

        def remake(fresh: Path) -> None:
            source_snapshot.create(
                source_root,
                snapshot / record["rom"],
                fresh,
                folders=FOLDERS,
                revision=record["revision"],
                rom_name=record["rom"],
                cut=_cut(record["revision"]),
                export=lambda root: _export(root)(),
            )
            # Old catalogs and the former contiguous bonus view alias the same
            # owner bytes. Retain only a validated, unedited original baseline.
            # Keep an older baseline's document shape during metadata refresh,
            # so existing note/level edits can pass the normal conflict check.
            baseline_path, fresh_path = original / DOCUMENT, fresh / DOCUMENT
            if baseline_path.is_file():
                baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
                generated = json.loads(fresh_path.read_text(encoding="utf-8"))
                for old in baseline.get("resources", []):
                    if old.get("id") != "music":
                        continue
                    if music.resolve_pool(old) != bytes(old.get("source_pool", [])):
                        continue
                    for new in generated.get("resources", []):
                        if new.get("id") == "music" and old.get("source_pool") == new.get("source_pool"):
                            new["tracks"] = old["tracks"]
                            fresh_path.write_text(json.dumps(generated, indent=2) + "\n", encoding="utf-8")

        return source_snapshot.refresh(
            snapshot, original, documents(), remake, _validate_snapshot, merge_document=_merge_added_metatiles
        )
    except (
        source_snapshot.SnapshotError,
        assets.AssetsError,
        AuthoringError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ) as exc:
        raise NutsMilkContentError(str(exc)) from exc


def _validate_actor_configuration_records(records: object) -> None:
    if not isinstance(records, list) or len(records) != 2:
        raise NutsMilkContentError("actor-configurations must contain two records")
    for index, record in enumerate(records):
        if not isinstance(record, dict):
            raise NutsMilkContentError(f"actor configuration {index + 1} is not a record")
        direction = record.get("direction")
        start_x = record.get("start_x")
        if type(direction) is not int or direction not in (0, 1) or type(start_x) is not int:
            raise NutsMilkContentError(f"actor configuration {index + 1} has an invalid direction or X")
        valid_x = 1 <= start_x <= 240 if direction == 0 else 0 <= start_x <= 239
        if not valid_x:
            movement = "left" if direction == 0 else "right"
            bounds = "1–240" if direction == 0 else "0–239"
            raise NutsMilkContentError(
                f"actor configuration {index + 1} moving {movement} needs an initial X in {bounds} "
                "to avoid 8-bit wrap before the boundary check"
            )


def _validate_actor_configuration_document(document: Path) -> None:
    payload = json.loads(document.read_text(encoding="utf-8"))
    resources = payload.get("resources")
    if not isinstance(resources, list):
        raise NutsMilkContentError("resource bundle has no resource list")
    resource = next(
        (item for item in resources if isinstance(item, dict) and item.get("id") == "actor-configurations"), None
    )
    if resource is None:
        raise NutsMilkContentError("resource bundle has no actor-configurations table")
    _validate_actor_configuration_records(resource.get("records"))


def _validate_snapshot(snapshot: Path) -> dict[str, str]:
    source_snapshot.verify(snapshot)
    preview_data.load(snapshot / preview_data.RELATIVE_PATH)
    doc = snapshot / DOCUMENT
    payload = (snapshot / ROM_NAME).read_bytes()
    profile, revision = recognize_revision(payload, [load_game_profile(_profile(snapshot))])
    document = parse_resource_document(json.loads(doc.read_text(encoding="utf-8")), profile, revision)
    build_resources(payload, document, profile, revision)
    _validate_actor_configuration_document(doc)
    return {DOCUMENT: hashlib.sha256(doc.read_bytes()).hexdigest()}


def validate(project_root: Path) -> dict[str, str]:
    try:
        return _validate_snapshot(Path(project_root) / SOURCE_DIRECTORY)
    except (
        source_snapshot.SnapshotError,
        AuthoringError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ) as exc:
        raise NutsMilkContentError(str(exc)) from exc


def _merge_resource_edits(assembled: bytes, original: bytes, edited: bytes) -> bytes:
    """Apply document changes without erasing independently maintained code.

    Resource codecs keep their original-ROM identity contract. Assembly is a
    separate input, with fixed native placement; conflicting writes are errors.
    """
    if len(assembled) != len(original) or len(edited) != len(original):
        raise NutsMilkContentError("maintained assembly changed the native image size")
    if assembled[:16] != original[:16]:
        raise NutsMilkContentError("maintained assembly changed the iNES header")
    merged = bytearray(assembled)
    for offset, (before, after) in enumerate(zip(original, edited)):
        if before == after:
            continue
        if assembled[offset] not in (before, after):
            raise NutsMilkContentError(f"source and document edits conflict at file offset {offset:#x}")
        merged[offset] = after
    return bytes(merged)


def _check_native_layout(snapshot: Path, revision: str, debug: Path) -> None:
    """Use this assembly's symbols before writing fixed-offset document edits."""
    try:
        spec = profile_tables.load_spec(snapshot)
        if revision not in spec.get("revisions", {}):
            raise NutsMilkContentError(f"the native layout contract has no revision {revision}")
        settings = spec["revisions"][revision]
        entries = spec["engines"][settings["engine"]]
        profile = json.loads(_profile(snapshot).read_text(encoding="utf-8"))
        required = set(profile_tables.resource_spans(profile, revision))
        revision_profile = next(r for r in profile["revisions"] if r["id"] == revision)
        active = revision_profile.get("resources")
        if active is None:
            active = profile.get("resources", [])
        editable = {r["id"] for r in active if r.get("codec") != "nes.resource-bundle.v1"}
        if editable - {name for name, _ in required}:
            raise NutsMilkContentError("native layout contract cannot describe every editable resource")
        covered = {(entry.get("resource"), entry.get("table")) for entry in entries}
        if not required or not required <= covered:
            missing = sorted(
                f"{name}" + (f" table {index}" if index is not None else "") for name, index in required - covered
            )
            raise NutsMilkContentError("native layout contract omits editable spans: " + ", ".join(missing))
        if "match" in settings:
            raise NutsMilkContentError("native layout contract must use this revision's own build symbols")
        settings["dbg"] = debug.relative_to(snapshot).as_posix()
        problems = profile_tables.check(snapshot, spec, {revision}, assembly_root=debug.parent.parent)
        if problems:
            raise NutsMilkContentError("native resource layout changed: " + "; ".join(problems))
    except (
        profile_tables.ProfileTablesError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        AttributeError,
        StopIteration,
    ) as exc:
        raise NutsMilkContentError(f"cannot verify the fixed native resource layout: {exc}") from exc


def build(project_root: Path, **_: object) -> dict[str, object]:
    project = Path(project_root)
    snapshot = project / SOURCE_DIRECTORY
    try:
        record = source_snapshot.verify(snapshot)
        _validate_actor_configuration_document(snapshot / DOCUMENT)
        modern = (snapshot / "src/revisions/jp.asm").is_file()
        assembly_root = snapshot if modern else snapshot / "generated"
        base = assembly_root / "build/source-base.nes"
        base.parent.mkdir(parents=True, exist_ok=True)
        suite = materialize_build_toolchain("nes")
        _ca65_build(
            {
                "source": "src/revisions/jp.asm" if modern else "main.asm",
                "linker_config": "config/linker/nrom128.cfg" if modern else "linker.cfg",
                "object": "build/main.o",
                "map": "build/main.map",
                "debug": "build/source-base.dbg",
            },
            assembly_root,
            base,
            suite,
        )
        _check_native_layout(snapshot, record["revision"], assembly_root / "build/source-base.dbg")
        output = project / OUTPUT
        assembled = base.read_bytes()
        payload = (snapshot / ROM_NAME).read_bytes()
        profile, revision = recognize_revision(payload, [load_game_profile(_profile(snapshot))])
        document_path = snapshot / DOCUMENT
        document_bytes = document_path.read_bytes()
        document = parse_resource_document(json.loads(document_bytes.decode("utf-8")), profile, revision)
        resource_image, details = build_resources(payload, document, profile, revision)
        rebuilt = _merge_resource_edits(assembled, payload, resource_image)
        atomic_write(output, rebuilt, durable=False)
        report = {
            **details,
            "assembled_sha256": hashlib.sha256(assembled).hexdigest(),
            "output_sha256": hashlib.sha256(rebuilt).hexdigest(),
            "changed_bytes": sum(a != b for a, b in zip(payload, rebuilt)),
            "output": str(output.resolve()),
            "document": str(document_path.resolve()),
        }
        report_path = project / "build/nuts-milk-resource-write.json"
        atomic_write_json(report_path, report)
        report["report"] = str(report_path.resolve())
        return {
            "artifact": str(output),
            "size": output.stat().st_size,
            "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "source_sha256": record["rom_sha256"],
            "documents": {DOCUMENT: hashlib.sha256(document_bytes).hexdigest()},
            "changed": [
                "graphics",
                "levels",
                "main-palettes",
                "stage-palettes",
                "title-screen",
                "music",
                "actor-motion",
                "actor-configurations",
                "stage-timers",
                "stage-bonus-steps",
                "terrain-metatiles",
            ],
            "assembly": str(base),
            "resource_writer": report,
        }
    except (source_snapshot.SnapshotError, AuthoringError, OSError, ValueError, RuntimeError) as exc:
        raise NutsMilkContentError(str(exc)) from exc


def original(project: Path) -> Path:
    return Path(project) / SOURCE_DIRECTORY / ROM_NAME
