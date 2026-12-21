"""Alien Soldier's objects: the sprite mappings grouped by the source file
that holds them, each block with what it draws with — the object attribute
(base tile, palette line, priority), the art loaded where its tiles are and
the palette commands that colour its line — and the animation scripts that
show them.

A static piece takes its tiles from VRAM that the stage, a boss or the
object itself filled; the source does not say which for each mapping. The
game repository records what was seen in play (config/object_art.json, by
mapping block: the attribute, each art payload with the VRAM address it was
loaded at, the palette blocks, and the colour tables its code copies into a
line itself, where no palette command colours it: the SEGA logo's). A block
it does not list takes the context
of the nearest listed block of its file, marked as borrowed. A file with no
listed block that a stage spawns draws with what that stage loads and its
colours; a file with no listed block that is named after a boss (the corresponding source symbol and
the corresponding source symbol) takes that boss's context from the source, marked
as derived: the art its asset set loads (or the lists its code plays), the
stage's palette list and the set's palette command, and an attribute whose base tile is where that art
goes, the priority the boss's code gives the objects drawn from it
($E(a5)), and the palette line that, exclusive-ored with most of the file's
pieces' lines, is the one the boss's command writes: in play the bosses'
own tiles show in that line (Joker's and the directly driven boss's in line 3). Other files have no context and their static pieces
draw as outlines. Dynamic pieces carry their own art and need none. The
repository may also list blocks the game never draws (`outlines`: the cut boss's second form, whose code hangs the game before it draws); they take
no context of any kind and draw as outlines.

The repository also records what each placement of the stages' spawn lists
drew when the game spawned it (`spawns`: the list and index, the type and
parameter that find it again after edits, the mapping block and frame and
the object attribute), so the levels can show the objects in their art.

Nothing here edits anything: the document is read from the source when a
project opens.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any

from retrolarium_kit.core.errors import KitError
from retrolarium_kit.games.alien_soldier import animations, compressed_tiles, levels, mappings, palettes, tiles
from retrolarium_kit.platform.megadrive.asl import SourceTree, parse_number


SCHEMA = "alien-soldier.objects"
DOCUMENT = "graphics/objects.json"
ART = Path("config/object_art.json")
ART_SCHEMA = "alien-soldier.object-art"
# Commands the studio loads art with: LZSS to VRAM, or an uncompressed block.
LZSS_TO_VRAM, UNCOMPRESSED = 7, 1
# A colour table's length: one line.
TABLE_COLOURS = 16


# A boss's code setting an object's attribute word.
ATTRIBUTE = re.compile(r"^\s+move\.w\s+#(?P<value>[^,\s]+),\$E\(a[0-6]\)\s*$")
# A list a boss's code points a0 at.
LIST_REFERENCE = re.compile(r"(?:lea|movea\.l)\s+#?\(?([A-Za-z_][A-Za-z0-9_]*)\)?(?:\.l|\(pc\))?,a0")
# Words of a file name too general to name a boss by.
GENERAL = {"stage", "shared", "data", "entity", "frontend", "palette", "scene", "options", "password", "planet", "ship"}
PRIORITY = 0x8000
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Words that close a file name without naming anything (the corresponding source symbol).
TAIL = {
    "sprite",
    "sprites",
    "mapping",
    "mappings",
    "animation",
    "animations",
    "frames",
    "assets",
    "data",
    "core",
    "and",
}


class ObjectError(ValueError, KitError):
    """An object art record that does not fit the source."""


def _number(value: Any) -> int | None:
    return parse_number(value) if isinstance(value, str) else value if isinstance(value, int) else None


def _document(tree: SourceTree) -> dict[str, Any]:
    path = tree.root / ART
    if not path.is_file():
        return {}
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema") != ART_SCHEMA or document.get("schema_version") != 1:
        raise ObjectError(f"{ART.as_posix()} is not an Alien Soldier object art record")
    return document


def recorded(tree: SourceTree) -> dict[str, dict[str, Any]]:
    """config/object_art.json's records by mapping block, checked against the
    source; empty when the repository has none."""
    document = _document(tree)
    if not document:
        return {}
    blocks = {block["label"] for block in mappings.export(tree)["blocks"]}
    compressed = set(compressed_tiles.payloads(tree))
    plain = set(tiles.payload_labels(tree))
    colours = palettes.blocks(tree)
    found = {}
    for label, record in document.get("mappings", {}).items():
        attribute = _number(record.get("attribute"))
        if label not in blocks or attribute is None or not 0 <= attribute <= 0xFFFF:
            raise ObjectError(f"{ART.as_posix()}: {label} is not a mapping block with an attribute")
        loads = []
        for source, address in record.get("art", []):
            vram = _number(address)
            if source not in compressed | plain or vram is None or not 0 <= vram < 0x10000 or vram % 32:
                raise ObjectError(f"{ART.as_posix()}: {label} loads {source} at {address}")
            loads.append(
                {"source": source, "command": LZSS_TO_VRAM if source in compressed else UNCOMPRESSED, "vram": vram}
            )
        commands = []
        for name, offset in record.get("palettes", []):
            if name not in colours or not any(command["offset"] == offset for command in colours[name]):
                raise ObjectError(f"{ART.as_posix()}: {label} names no palette command {name}+{offset}")
            commands.append([name, offset])
        found[label] = {"attribute": attribute, "loads": loads, "palettes": commands}
        tables = []
        for name, line in record.get("tables", []):
            if (
                name not in tree.blocks
                or tree.block(name).kind not in {"dc.w", "binclude"}
                or len(tree.data(name)) < 2 * TABLE_COLOURS
                or line not in range(4)
            ):
                raise ObjectError(f"{ART.as_posix()}: {label} names no colour table {name} for line {line}")
            data = tree.data(name)
            values = [int.from_bytes(data[2 * index : 2 * index + 2], "big") for index in range(TABLE_COLOURS)]
            tables.append({"label": name, "line": line, "colours": values})
        if tables:
            found[label]["tables"] = tables
    return found


def outlines(tree: SourceTree) -> set[str]:
    """config/object_art.json's blocks the game never draws, checked
    against the source."""
    listed = _document(tree).get("outlines", [])
    if not listed:
        return set()
    blocks = {block["label"] for block in mappings.export(tree)["blocks"]}
    for label in listed:
        if label not in blocks:
            raise ObjectError(f"{ART.as_posix()}: {label} in outlines is not a mapping block")
    return set(listed)


def boss_contexts(tree: SourceTree, artless: bool = False) -> dict[str, dict[str, Any]]:
    """What each boss's asset set draws with, by the set's label: the loads
    (its list's, or those of the lists its code plays), its palette command
    and an attribute for the first load (see the module text). With
    `artless`, sets that load no art (a the multi-form encounter form keeps the art
    before it and brings its colours) come too, with no loads, as do the
    lettered sets (Sirene's timed ones, which install the cut forms)."""
    from retrolarium_kit.games.alien_soldier.assets import asset_lists
    from retrolarium_kit.games.alien_soldier.levels import handlers
    from retrolarium_kit.games.alien_soldier.stages import _boss_files

    lists = asset_lists(tree)
    types = handlers(tree)
    colours = palettes.blocks(tree)
    offsets = {item["label"]: item["commands"] for item in palettes._lists(tree)}
    fought_on = _stage_palettes(tree)
    found = {}
    for label in tree.order:
        named = label.endswith("AssetSet") or (artless and re.search(r"AssetSet[A-Z]$", label))
        if not named or tree.block(label).kind != "mixed":
            continue
        fields = [operand.text for directive in tree.block(label).directives for operand in directive.operands]
        kind = parse_number(fields[0]) if fields else None
        if len(fields) < 3 or kind is None or fields[2] not in colours:
            continue
        handler = types.get(f"${kind:X}")
        code = (
            [line for path in _boss_files(tree, handler) for item in tree.labels_in(path) for line in tree.body(item)]
            if handler in tree.blocks
            else []
        )
        names = [fields[1]] if fields[1] in lists else []
        names += [name for name in LIST_REFERENCE.findall("\n".join(code)) if name in lists and name not in names]
        loads = [
            {"source": command.source, "command": LZSS_TO_VRAM, "vram": command.destination}
            for name in names
            for command in lists[name]
            if command.command == LZSS_TO_VRAM
        ]
        if not loads and not artless:
            continue
        base = loads[0]["vram"] // 32 if loads else 0
        words = Counter(
            parse_number(match["value"])
            for line in code
            if (match := ATTRIBUTE.match(line)) and parse_number(match["value"]) is not None
        )
        # The priority the code gives the objects drawn from that art.
        priority = next((word & PRIORITY for word, _ in words.most_common() if word & 0x7FF == base), 0)
        # The colours the fight shows: the shared prelude, the stage's list,
        # then the boss's command.
        stage = [list(pair) for pair in offsets.get(fought_on.get(label, ""), [])]
        commands = [[palettes.PRELUDE, 0], *stage, [fields[2], 0]]
        line = colours[fields[2]][0]["destination"] // 32 if colours[fields[2]] else 0
        found[label] = {
            "attribute": priority | base,
            "loads": loads,
            "palettes": commands,
            "line": line,
            "prefix": PurePosixPath(tree.block(handler).file.path).stem.split("_")[0] if handler in tree.blocks else "",
            "type": kind,
        }
    return found


def _stage_palettes(tree: SourceTree) -> dict[str, str]:
    """The palette list of the stage whose handlers load each boss asset set."""
    from retrolarium_kit.games.alien_soldier import stages as stage_module

    scenes = stage_module.scenes(tree)
    found_records = stage_module.records(tree)
    loaders = stage_module._table_routines(tree, stage_module.LOADERS)
    states = stage_module.stage_states(tree, scenes)
    from retrolarium_kit.games.alien_soldier.levels import handlers

    types = handlers(tree)
    found: dict[str, str] = {}
    by_file: dict[str, str] = {}
    for scene in scenes:
        record = found_records.get(scene["record"])
        if not record or scene["index"] >= len(loaders) or not scene["palette_list"]:
            continue
        loader = loaders[scene["index"]]
        own = stage_module._own_handlers(tree, loader, record["state_offset"], states.get(loader, []))
        # The stage's handlers, the routines they call, and the code of the
        # objects they spawn (the stage-backed boss, the multi-form encounter).
        for lines in stage_module._reached(tree, own):
            for line in lines:
                if (match := stage_module.BOSS_SET.match(line)) and match["label"].endswith("AssetSet"):
                    found.setdefault(match["label"], scene["palette_list"])
                elif (match := stage_module.ENTITY.match(line)) and parse_number(match["value"]):
                    spawned = types.get(f"${parse_number(match['value']):X}")
                    for path in stage_module._boss_files(tree, spawned) if spawned in tree.blocks else []:
                        by_file.setdefault(path, scene["palette_list"])
        for routine in own:
            by_file.setdefault(tree.block(routine).file.path, scene["palette_list"])
    # A set loaded elsewhere takes the stage of the file that loads it: a
    # stage's handlers' file, or the code of a boss whose stage is known
    # (the stage-backed boss brings the extended-reach boss in).
    for label, palette_list in list(found.items()):
        fields = [operand.text for directive in tree.block(label).directives for operand in directive.operands]
        handler = types.get(f"${parse_number(fields[0]) or 0:X}") if fields else None
        for path in stage_module._boss_files(tree, handler) if handler in tree.blocks else []:
            by_file.setdefault(path, palette_list)

    # Or a file named like a stage's handlers' (the corresponding source symbol
    # and the corresponding source symbol).
    def prefix(path: str) -> str:
        return "_".join(PurePosixPath(path).stem.split("_")[:2])

    by_prefix: dict[str, str] = {}
    for path, palette_list in by_file.items():
        by_prefix.setdefault(prefix(path), palette_list)
    for item in tree.order:
        body = tree.body(item)
        path = tree.block(item).file.path
        stage_list = by_file.get(path) or by_prefix.get(prefix(path))
        for line in body:
            match = stage_module.BOSS_SET.match(line)
            if match and match["label"].endswith("AssetSet") and match["label"] not in found and stage_list:
                found[match["label"]] = stage_list
    return found


def _screen_contexts(
    tree: SourceTree,
    contexts: dict[str, dict[str, Any]],
    blocks: list[dict[str, Any]],
    definitions: list[dict[str, Any]],
    profile: str,
) -> None:
    """Blocks still without a context that a screen's code draws (the ending
    planet's burst: ending_starfield_and_planet and the "ending" screen)
    take that screen's art and colours, and the attribute its code gives
    the objects drawn from that art."""
    from retrolarium_kit.games.alien_soldier import screens

    if not definitions:
        return
    missing = {block["label"] for block in blocks if block["label"] not in contexts and block["kind"] == "static"}
    scripts: dict[str, list[str]] = {}
    for script in animations.export(tree)["scripts"]:
        for item in script["entries"]:
            if item["target"] in missing and item["target"] not in scripts.setdefault(script["label"], []):
                scripts[script["label"]].append(item["target"])
    wanted = missing | set(scripts)
    files: dict[str, str] = {}
    for label in tree.order:
        path = tree.block(label).file.path
        for line in tree.body(label):
            for name in IDENTIFIER.findall(line.split(";")[0]):
                if name in wanted and name != label:
                    for target in scripts.get(name, [name]):
                        files.setdefault(target, path)
    offsets = {item["label"]: item["commands"] for item in palettes._lists(tree)}
    by_id = {screen["id"]: screen for screen in screens.scenes(tree, definitions, profile)}
    for block, path in files.items():
        screen = by_id.get(PurePosixPath(path).stem.split("_")[0])
        if screen is None:
            continue
        loads = [
            {"source": load["source"], "command": load["command"], "vram": load["vram"] & 0xFFFF}
            for load in screen["vram"]
        ]
        colour = screen.get("palette", {})
        commands = [[palettes.PRELUDE, 0], *(list(pair) for pair in offsets.get(colour.get("list", ""), []))]
        if colour.get("command"):
            commands.append([colour["command"], 0])
        tiles = {load["vram"] // 32 + offset for load in loads for offset in range(_tile_count(tree, load))}
        code = [line for label in tree.labels_in(path) for line in tree.body(label)]
        words = Counter(
            parse_number(match["value"])
            for line in code
            if (match := ATTRIBUTE.match(line)) and parse_number(match["value"]) is not None
        )
        attribute = next((word for word, _ in words.most_common() if word & 0x7FF in tiles), 0)
        contexts[block] = {
            "attribute": attribute,
            "loads": loads,
            "palettes": commands,
            "borrowed": True,
            "derived": True,
        }


def _tile_count(tree: SourceTree, load: dict[str, Any]) -> int:
    data = tree.data(load["source"])
    codec = compressed_tiles.payloads(tree).get(load["source"])
    return len(compressed_tiles.decode(codec, data) if codec else data) // 32


def _spawning_stage(tree: SourceTree, spawn_list: str) -> dict[str, Any] | None:
    """The loads and colours of the stage whose record names a spawn list."""
    from retrolarium_kit.games.alien_soldier import stages as stage_module

    if not hasattr(_spawning_stage, "cache") or _spawning_stage.cache[0] is not tree:
        found_records = stage_module.records(tree)
        by_list = {}
        for scene in stage_module.scenes(tree):
            record = found_records.get(scene["record"])
            if not record or record["spawn_list"] in by_list:
                continue
            by_list[record["spawn_list"]] = scene_context(tree, scene)
        _spawning_stage.cache = (tree, by_list)
    return _spawning_stage.cache[1].get(spawn_list)


def scene_context(tree: SourceTree, scene: dict[str, Any]) -> dict[str, Any]:
    """The art a stage's scene loads into VRAM and the colours it sets."""
    offsets = {item["label"]: item["commands"] for item in palettes._lists(tree)}
    colours = [[palettes.PRELUDE, 0], *(list(pair) for pair in offsets.get(scene["palette_list"], []))]
    if scene["visual_palette"]:
        colours.append([scene["visual_palette"], 0])
    loads = [
        {"source": load["source"], "command": load["command"], "vram": load["vram"]}
        for load in scene["vram"]
        if load["command"] in (UNCOMPRESSED, LZSS_TO_VRAM)
    ]
    return {"loads": loads, "palettes": colours}


def _boss_of(stem: str, sets: dict[str, dict[str, Any]]) -> str | None:
    """The asset set a mapping file is named after: the longest run of its
    leading words that the set's label holds (joker_sprite_mappings and
    Boss_JokerAssetSet)."""
    words = stem.split("_")
    # The boss whose code's files start like this one (the corresponding source symbol and
    # The corresponding source symbol), else the set named like it.
    by_code = next((label for label, item in sets.items() if item.get("prefix") == words[0]), None)
    if by_code and words[0] not in GENERAL:
        return by_code
    for count in range(len(words), 0, -1):
        key = "".join(words[:count]).lower()
        if len(key) < 4 or (count == 1 and key in GENERAL):
            continue
        match = next((label for label in sets if key in label.lower().replace("_", "")), None)
        if match:
            return match
    return None


def title(stem: str, names: list[str]) -> str:
    """A group's title from its file's name: the words without the closing
    ones, numbers apart, the game's own names as it spells them."""
    words = [part for word in stem.split("_") for part in re.findall(r"[a-z]+|\d[a-z0-9]*", word)]
    while len(words) > 1 and words[-1] in TAIL:
        words.pop()
    spelled = {re.sub(r"[^a-z0-9]", "", name.lower()): name for name in names}
    out, at = [], 0
    while at < len(words):
        for end in range(len(words), at, -1):
            name = spelled.get("".join(words[at:end]))
            if name:
                out.append(name)
                at = end
                break
        else:
            # A number with letters is an entity type in hex (1c0).
            out.append(words[at].upper() if words[at][0].isdigit() else words[at])
            at += 1
    text = " ".join(out)
    return text[:1].upper() + text[1:]


def _line_colours(
    colours: dict[str, list[dict[str, Any]]], commands: list[list[Any]], lines: list[int]
) -> list[int | None]:
    """Colours 1..15 of each of `lines` once `commands` ([block, offset],
    in order) have written colour RAM."""
    cram: list[int | None] = [None] * 64
    for name, offset in commands:
        for command in colours.get(name, []):
            if command["offset"] == offset:
                start = command["destination"] // 2
                for at, value in enumerate(command["colours"]):
                    if 0 <= start + at < 64:
                        cram[start + at] = value & 0xEEE
    return [cram[line * 16 + entry] for line in lines for entry in range(1, 16)]


def _lines(block: dict[str, Any], attribute: int) -> list[int]:
    """The palette lines a block's static pieces draw in with `attribute`."""
    return sorted(
        {
            ((piece["attributes"] & 0x7FFF) ^ (attribute & 0xF800)) >> 13 & 3
            for item in block["mappings"]
            for piece in item["pieces"]
            if "art" not in piece
        }
    )


def _preview_numbers(raw, size, low, high):
    if not isinstance(raw, list) or len(raw) != size:
        raise ObjectError(f"{ART}: expected {size} placement preview values")
    values = [_number(v) for v in raw]
    if any(type(n) is not int or not low <= n <= high for n in values):
        raise ObjectError(f"{ART}: invalid placement preview coordinates or attributes")
    return values


def placement_previews(tree: SourceTree, blocks: dict, records: dict) -> dict[str, dict]:
    """Resolve the repository's display recipes without adding synthetic spawns.

    A controller's marker is an editor offset relative to its spawn point.
    Only a directly drawn sprite can omit it. Mappings stay symbolic so that
    edits to their pieces appear in the library without another export.
    """
    recipes = _document(tree).get("placement_previews", [])
    if not isinstance(recipes, list):
        raise ObjectError(f"{ART}: expected a placement preview list")
    if not recipes:
        return {}
    handlers = levels.handlers(tree)
    stages = levels.stages(tree)
    result = {}
    for recipe in recipes:
        if not isinstance(recipe, dict):
            raise ObjectError(f"{ART}: invalid placement preview")
        owners = recipe.get("handlers")
        if not isinstance(owners, dict) or not owners or not all(isinstance(n, str) and n for n in owners.values()):
            raise ObjectError(f"{ART}: missing placement preview handlers")
        indices = [i for i, stage in enumerate(stages) if stage["record"] and stage["record"] == recipe.get("record")]
        if len(indices) != 1:
            raise ObjectError(f"{ART}: ambiguous or missing stage for {owners}")
        preview = {"stage": indices[0]}
        if "marker" in recipe:
            preview["marker"] = _preview_numbers(recipe["marker"], 2, -32, 32)
        kinds = set(recipe) - {"handlers", "record", "marker"}
        if len(kinds) != 1 or ("marker" not in recipe and "single" not in recipe):
            raise ObjectError(f"{ART}: invalid preview kind or missing controller marker for {owners}")
        if "pattern_table" in recipe:
            label = recipe["pattern_table"]
            if not isinstance(label, str) or label not in tree.blocks or tree.block(label).kind != "dc.w":
                raise ObjectError(f"{ART}: unknown terrain frame table for {owners}")
            # Each word queues an upper and a lower pattern. Use the held peak.
            preview["patterns"] = list(tree.data(label)[-2:])
        elif "region" in recipe:
            x, y, w, h = _preview_numbers(recipe["region"], 4, 0, 8192)
            if (
                not 0 < w <= 512
                or not 0 < h <= 512
                or x + w > 8192
                or y + h > 8192
                or any(n % 32 for n in (x, y, w, h))
            ):
                raise ObjectError(f"{ART}: invalid plane A preview region for {owners}")
            preview["region"] = [x, y, w, h]
        elif "single" in recipe:
            single = recipe["single"]
            if not isinstance(single, dict):
                raise ObjectError(f"{ART}: expected a hardware sprite for {owners}")
            attribute, size = _preview_numbers([single.get("attribute"), single.get("size")], 2, 0, 0xFFFF)
            x, y = _preview_numbers([single.get("x"), single.get("y")], 2, -128, 127)
            if size > 15 or (attribute & 0x7FF) + (1 + (size >> 2)) * (1 + (size & 3)) > 2048:
                raise ObjectError(f"{ART}: invalid hardware sprite for {owners}")
            preview["single"] = {"attributes": attribute, "size": size, "x": x, "y": y}
        elif "parts" in recipe:
            parts = recipe["parts"]
            if not isinstance(parts, list) or not 1 <= len(parts) <= 64:
                raise ObjectError(f"{ART}: invalid preview parts for {owners}")
            preview["parts"] = []
            for part in parts:
                if not isinstance(part, list) or len(part) != 3 or not isinstance(part[0], str):
                    raise ObjectError(f"{ART}: expected a mapping and position for {owners}")
                block = part[0]
                if block not in records or not blocks.get(block, {}).get("mappings"):
                    raise ObjectError(f"{ART}: missing placement preview mapping or art for {block}")
                x, y = _preview_numbers(part[1:], 2, -256, 256)
                preview["parts"].append({"block": block, "attribute": records[block]["attribute"], "x": x, "y": y})
        else:
            raise ObjectError(f"{ART}: unknown placement preview for {owners}")
        # Multiple type IDs may share one routine but use different art.
        for key, handler in owners.items():
            if handlers.get(key) != handler or key in result:
                raise ObjectError(f"{ART}: missing or ambiguous placement handler {key} {handler}")
            result[key] = preview
    return result


def spawns(tree: SourceTree) -> list[dict[str, Any]]:
    """config/object_art.json's placement records, checked against the
    source."""
    frames = {block["label"]: len(block["mappings"]) for block in mappings.export(tree)["blocks"]}
    found = []
    for record in _document(tree).get("spawns", []):
        values = {key: _number(record.get(key)) for key in ("index", "type", "parameter", "frame", "attribute")}
        if (
            record.get("list") not in tree.blocks
            or record.get("mapping") not in frames
            or any(value is None or not 0 <= value <= 0xFFFF for value in values.values())
            or values["frame"] >= frames[record["mapping"]]
        ):
            raise ObjectError(f"{ART.as_posix()}: spawn record {record} does not fit the source")
        found.append({"list": record["list"], "block": record["mapping"], **values})
    return found


def export(tree: SourceTree, definitions: list[dict[str, Any]] = (), profile: str = "jp") -> dict[str, Any]:
    blocks = mappings.export(tree)["blocks"]
    records = recorded(tree)
    groups: dict[str, list[str]] = {}
    for block in blocks:
        stem = PurePosixPath(tree.block(block["label"]).file.path).stem
        groups.setdefault(stem, []).append(block["label"])
    from retrolarium_kit.core.game_names import GameNames

    # The stage names as the game spells them ("the stage-backed boss / the extended-reach boss": both).
    names = [
        part.strip()
        for value in GameNames.load(tree.root).names.get("stages", {}).values()
        for part in value.split("/")
    ]
    contexts = {}
    sets = boss_contexts(tree)
    by_label = {block["label"]: block for block in blocks}
    for stem, labels in groups.items():
        listed = [index for index, label in enumerate(labels) if label in records]
        boss = None if listed else _boss_of(stem, sets)
        for index, label in enumerate(labels):
            if label in records:
                contexts[label] = {**records[label], "borrowed": False}
            elif listed:
                nearest = min(listed, key=lambda other: (abs(other - index), other))
                contexts[label] = {**records[labels[nearest]], "borrowed": True}
            elif boss and "Cutscene" not in label:
                # The object's palette line, exclusive-ored with the pieces'
                # (most of the file's), gives the line the boss's command
                # writes: Joker's pieces carry it, the Valkirie's object does.
                lines = Counter(
                    piece["attributes"] >> 13 & 3
                    for name in labels
                    for item in by_label[name]["mappings"]
                    for piece in item["pieces"]
                )
                piece_line = lines.most_common(1)[0][0] if lines else 0
                context = {key: value for key, value in sets[boss].items() if key not in ("line", "prefix")}
                context["attribute"] |= (piece_line ^ sets[boss]["line"]) << 13
                contexts[label] = {**context, "borrowed": True, "derived": True}
    _screen_contexts(tree, contexts, blocks, list(definitions), profile)
    # What play recorded matched palette blocks by their colours, not by what
    # wrote them: a block drawn from a boss's art takes that boss's commands
    # (the multi-form encounter, the camera-only encounter's fighting form) when they leave the colours
    # play recorded on its lines; a block in other colours keeps what play
    # saw (the scene character draws from the multi-form encounter's art in the scene's).
    owners = {load["source"]: label for label, item in sets.items() for load in item["loads"]}
    colours = palettes.blocks(tree)
    for label, context in contexts.items():
        owner = next((owners[load["source"]] for load in context["loads"] if load["source"] in owners), None)
        if not owner or context.get("derived"):
            continue
        lines = _lines(by_label[label], context["attribute"])
        if not context["palettes"] or _line_colours(colours, sets[owner]["palettes"], lines) == _line_colours(
            colours, context["palettes"], lines
        ):
            context["palettes"] = sets[owner]["palettes"]
    # A borrowed block a stage spawns draws with what that stage loads, in its
    # colours (stage 7's counter alien draws from the art its first state
    # loads, not its file-mate's).
    placed = spawns(tree)
    for spawn in placed:
        context = contexts.get(spawn["block"])
        stage = _spawning_stage(tree, spawn["list"])
        if context and context.get("borrowed") and not context.get("derived") and stage:
            contexts[spawn["block"]] = {"attribute": spawn["attribute"], **stage, "borrowed": True}
    for label in outlines(tree):
        contexts.pop(label, None)
    shown: dict[str, list[str]] = {}
    for script in animations.export(tree)["scripts"]:
        for item in script["entries"]:
            if item["duration"] and script["label"] not in shown.setdefault(item["target"], []):
                shown[item["target"]].append(script["label"])
    return {
        "schema": SCHEMA,
        "schema_version": 1,
        "groups": [{"id": stem, "title": title(stem, names), "blocks": labels} for stem, labels in groups.items()],
        "contexts": contexts,
        "animations": shown,
        "spawns": placed,
        "placement_previews": placement_previews(tree, by_label, records),
    }
