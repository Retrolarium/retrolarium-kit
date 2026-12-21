"""Alien Soldier's stages: the object placements and the stage records.

A spawn list is a run of twelve-byte placements read by
`Sys_ProcessSpawnList`, ended by the word $7FFF: X and Y in the stage, the
object type (a byte offset into `Entity_UpdateHandlerTable`, whose low two
bits mark easy-only and hard-only objects), a parameter the handler reads,
and the bounds of the object slots it may take.

A stage record is thirty bytes that `Stage_ApplyConfigurationRecord` copies
into the stage state: the state offset, the spawn list, the enemy spawn
director, two palette effect offsets, the sprite priority bit, the primary
and secondary camera positions, the two planes' entry modes, the player's
start (biased by $80) and the palette offset list. `Stage_InitializerOffsets`
gives each stage slot the routine that applies one of them.

The document lets placements move and change type, parameter and slots, and
lets a record's numbers change within what their readers index; the source owns the identities of the lists and their continuation order.
A record sharing an empty list may carry its own placements.
"""

from __future__ import annotations

from collections import Counter
import re
from typing import Any

from retrolarium_kit.core.errors import KitError
from retrolarium_kit.platform.megadrive.asl import SourceTree, parse_number


SCHEMA = "alien-soldier.levels"
DOCUMENT = "levels/levels.json"
TERMINATOR = 0x7FFF
PLACEMENT_FIELDS = ("x", "y", "type", "parameter", "slot_first", "slot_limit")
RECORD_FIELDS = (
    ("state_offset", "dc.w"),
    ("spawn_list", "dc.l"),
    ("spawn_director", "dc.w"),
    ("palette_primary", "dc.b"),
    ("palette_secondary", "dc.b"),
    ("sprite_priority", "dc.w"),
    ("camera_x", "dc.w"),
    ("camera_y", "dc.w"),
    ("secondary_camera_x", "dc.w"),
    ("secondary_camera_y", "dc.w"),
    ("plane_a_mode", "dc.w"),
    ("plane_b_mode", "dc.w"),
    ("player_x", "dc.b"),
    ("player_y", "dc.b"),
    ("palette_list", "dc.l"),
)
LABEL_FIELDS = {"spawn_list", "palette_list"}
RECORD_SOURCE = "src/stages/configuration_records.s"
HANDLERS = "Entity_UpdateHandlerTable"
INITIALIZERS = "Stage_InitializerOffsets"
RECORD_LEA = re.compile(r"^\s+lea\s+(?P<record>[A-Za-z_][A-Za-z0-9_]*)\(pc\),a0\b")
# The tables a record's numbers index, and how: plane modes are offsets of
# four from 4 (zero skips the table, and the primary plane's reader masks bit
# 15); the director and palette effects index word tables from zero.
PLANE_TABLES = {
    "plane_a_mode": "Stage_EntryPrimaryPlaneVRAMParameterPointers",
    "plane_b_mode": "Stage_EntrySecondaryPlaneVRAMParameterPointers",
}
WORD_TABLES = {
    "spawn_director": "EnemySpawn_DirectorHandlers",
    "palette_primary": "Palette_PrimaryEffectOffsets",
    "palette_secondary": "Palette_SecondaryEffectOffsets",
}


class LevelError(ValueError, KitError):
    """A level document that does not fit the source."""


def _placements(data: bytes) -> tuple[list[dict[str, int]], bool]:
    """A list's placements, and whether it ends with the terminator (eight
    lists do not: the spawner runs on into the list that follows)."""
    terminated = len(data) % 12 == 2 and int.from_bytes(data[-2:], "big") == TERMINATOR
    body = data[:-2] if terminated else data
    if len(body) % 12:
        raise LevelError("not a spawn list")
    placements = [
        dict(
            zip(
                PLACEMENT_FIELDS,
                (int.from_bytes(body[at + 2 * index : at + 2 * index + 2], "big") for index in range(6)),
            )
        )
        for at in range(0, len(body), 12)
    ]
    return placements, terminated


def records(tree: SourceTree) -> dict[str, dict[str, Any]]:
    """The stage records `Stage_ApplyConfigurationRecord` reads (one
    stage's record lies elsewhere, has its own reader and stays as it is)."""
    expected = [kind for _, kind in RECORD_FIELDS]
    found = {}
    for label in tree.labels_in(RECORD_SOURCE):
        block = tree.block(label)
        if block.kind != "mixed":
            continue
        operands = [(directive.kind, operand.text) for directive in block.directives for operand in directive.operands]
        if [kind for kind, _ in operands] != expected:
            continue
        fields = {}
        for (name, _), (_, text) in zip(RECORD_FIELDS, operands):
            fields[name] = text if name in LABEL_FIELDS else parse_number(text)
        if all(value is not None for value in fields.values()):
            found[label] = fields
    return found


def stages(tree: SourceTree) -> list[dict[str, str]]:
    """Each stage slot's initializer and the record it applies."""
    slots = []
    for operand in tree.block(INITIALIZERS).operands:
        routine = operand.text.split("-")[0]
        record = ""
        block = tree.block(routine)
        for line in block.file.lines[block.line : block.line + 8]:
            match = RECORD_LEA.match(line.split(";")[0])
            if match:
                record = match["record"]
                break
        slots.append({"initializer": routine, "record": record})
    return slots


def spawn_lists(tree: SourceTree, found: dict[str, dict[str, Any]]) -> dict[str, tuple[list[dict[str, int]], bool]]:
    """The lists the records name (a record may hold a number instead, such
    as $80000000, which names none)."""
    lists = {}
    for label in dict.fromkeys(fields["spawn_list"] for fields in found.values()):
        if parse_number(label) is None:
            # Deleting every entry of an unterminated segment leaves
            # its label immediately before the continuation.
            block = tree.block(label)
            lists[label] = _placements(
                b"" if not block.directives and not any(map(str.strip, tree.body(label))) else tree.data(label)
            )
    return lists


def handlers(tree: SourceTree) -> dict[str, str]:
    """Object type (as $hex) to the handler label it runs."""
    return {f"${4 * index:X}": operand.text for index, operand in enumerate(tree.block(HANDLERS).operands)}


def _table_length(tree: SourceTree, label: str, stops: set[str]) -> int:
    """How many entries a table has: its own and those of the labels that
    follow it with the same directive, up to the next table."""
    kind, count = tree.block(label).kind, 0
    for name in tree.order[tree.order.index(label) :]:
        block = tree.block(name)
        if (name in stops and name != label) or block.kind != kind:
            break
        count += len(block.operands)
    return count


def _domains(tree: SourceTree) -> dict[str, set[int]]:
    domains = {}
    tables = set(PLANE_TABLES.values()) | set(WORD_TABLES.values())
    for field, table in PLANE_TABLES.items():
        offsets = {4 * (index + 1) for index in range(_table_length(tree, table, tables))}
        if field == "plane_a_mode":
            offsets |= {0x8000 | offset for offset in offsets}
        domains[field] = {0} | offsets
    for field, table in WORD_TABLES.items():
        domains[field] = {2 * index for index in range(_table_length(tree, table, tables))}
    return domains


def export(tree: SourceTree) -> dict[str, Any]:
    found = records(tree)
    return {
        "schema": SCHEMA,
        "schema_version": 1,
        "handlers": handlers(tree),
        "stages": stages(tree),
        "records": [{"label": label, **fields} for label, fields in found.items()],
        "spawn_lists": [
            {"label": label, "terminated": terminated, "placements": items}
            for label, (items, terminated) in spawn_lists(tree, found).items()
        ],
    }


def _word(value: Any, where: str, low: int = 0, high: int = 0xFFFF) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise LevelError(f"{where} must be {low}..{high}")
    return value


# The last 128 KiB bank, excluding the final byte placed by org and
# rounded down to a whole word. Check the actual addresses after assembly.
PADDING = "src/data/rom_final_padding.s"
POOL_LIMIT = 0x1FFFE
POOL_START = "EditedPlacementsStart"
POOL_END = "EditedPlacementsEnd"


def _encode(label, placements, terminated, types):
    if not isinstance(placements, list) or len(placements) * 12 > POOL_LIMIT:
        raise LevelError(f"{label}: invalid or oversized placement list")
    data = bytearray()
    for index, item in enumerate(placements):
        where = f"{label} placement {index}"
        if not isinstance(item, dict):
            raise LevelError(f"{where}: expected an object")
        for field in PLACEMENT_FIELDS:
            data += _word(item.get(field), f"{where} {field}").to_bytes(2, "big")
        if item["x"] >= TERMINATOR:
            raise LevelError(f"{where}: X must precede the end marker")
        kind = item["type"]
        if kind & 3 == 3 or f"${kind & ~3:X}" not in types:
            raise LevelError(f"{where}: invalid handler or difficulty")
        # The allocator probes the first slot even for equal bounds.
        first, limit = item["slot_first"], item["slot_limit"]
        if (
            not 0xC620 <= first <= limit <= 0xDD00
            or first == 0xDD00
            or any((n - 0xC620) % 0x60 for n in (first, limit))
        ):
            raise LevelError(f"{where}: invalid object slot range")
    if terminated:
        data += TERMINATOR.to_bytes(2, "big")
    return bytes(data)


def _chains(tree, lists):
    """Walk physical neighbours, including the independent post-boss entry
    between two stage lists. Configuration order alone skips that entry."""
    files = {tree.block(label).file.path for label in lists}
    if len(files) != 1:
        raise LevelError("cannot establish spawn list order")
    labels = tree.labels_in(files.pop())
    chain = []
    for label in labels:
        if not chain and label not in lists:
            continue
        if chain and label == chain[-1] + "_End" and not tree.block(label).directives:
            continue
        if label not in lists and not label.endswith("SpawnList"):
            raise LevelError(f"unknown continuation of {chain[-1]}")
        chain.append(label)
        if (lists[label] if label in lists else _placements(tree.data(label)))[1]:
            yield chain
            chain = []
    if chain:
        raise LevelError(f"unterminated spawn chain at {chain[-1]}")


def _relocate(tree, blocks):
    """Move names in the staged source. Leave the old bytes in place so
    code and DMA sources keep their addresses. Symbolic references, including
    immediate loads outside the stage records, follow the new definitions."""
    if sum(map(len, blocks.values())) > POOL_LIMIT:
        raise LevelError("edited spawn chains exceed the ROM tail")
    tail = tree.files.get(PADDING)
    if not tail or POOL_START in tree.blocks:
        raise LevelError("missing or already used final ROM padding")
    anchors = [n for n, line in enumerate(tail.lines) if re.fullmatch(r"\s*org\s+\$1FFFFF\s*", line, re.I)]
    if len(anchors) != 1:
        raise LevelError("unknown final ROM boundary")
    lines = ["                align   2", POOL_START + ":"]
    for label, data in blocks.items():
        end = label + "_End"
        for name in (label, end):
            if name in tree.blocks:
                old = tree.block(name)
                old.file.lines[old.line] = "Original_" + old.file.lines[old.line]
                old.file.changed = True
        lines.append(label + ":")
        for at in range(0, len(data), 12):
            words = (int.from_bytes(data[i : i + 2], "big") for i in range(at, min(at + 12, len(data)), 2))
            lines.append("                dc.w    " + ", ".join(f"${word:04X}" for word in words))
        if end in tree.blocks:
            lines.append(end + ":")
    lines.append(POOL_END + ":")
    tail.lines[anchors[0] : anchors[0]] = lines
    tail.changed = True


def apply(tree: SourceTree, document: dict[str, Any]) -> None:
    if document.get("schema") != SCHEMA or document.get("schema_version") != 1:
        raise LevelError("not an Alien Soldier level document")
    found = records(tree)
    if document.get("handlers") != handlers(tree) or document.get("stages") != stages(tree):
        raise LevelError("the handler table and stage slots are the source's")
    items = document.get("records")
    if not isinstance(items, list) or [item.get("label") for item in items] != list(found):
        raise LevelError("the stage records differ from the source")
    domains = _domains(tree)
    for item in items:
        label, old = item["label"], found[item["label"]]
        values: list[int | None] = []
        for name, kind in RECORD_FIELDS:
            value = item.get(name)
            if name in LABEL_FIELDS:
                if value != old[name]:
                    raise LevelError(f"{label}: {name} is the source's")
                values.append(None)
                continue
            high = 0xFF if kind == "dc.b" else 0xFFFF
            _word(value, f"{label} {name}", 0, high)
            if name in domains and value not in domains[name]:
                raise LevelError(f"{label}: {name} ${value:X} is not an entry its reader indexes")
            values.append(value)
        tree.set_values(label, values)
    lists = spawn_lists(tree, found)
    items = document.get("spawn_lists")
    if not isinstance(items, list) or [item.get("label") for item in items] != list(lists):
        raise LevelError("the spawn lists differ from the source")
    uses = Counter(record["spawn_list"] for record in found.values())
    types = document["handlers"]
    encoded = {}
    resized = set()
    for item in items:
        label = item["label"]
        old, terminated = lists[label]
        if item.get("terminated") is not terminated:
            raise LevelError(f"{label}: cannot change the terminator")
        encoded[label] = _encode(label, item.get("placements"), terminated, types)
        if uses[label] > 1 and not old and item["placements"]:
            raise LevelError(f"{label}: add placements to an individual stage record")
        if len(item["placements"]) != len(old):
            resized.add(label)

    moved = {}
    if resized:
        for chain in _chains(tree, lists):
            if resized.intersection(chain):
                for label in chain:
                    moved[label] = encoded[label] if label in encoded else tree.data(label)
    for record in document["records"]:
        if "placements" not in record:
            continue
        label = record["spawn_list"]
        if uses[label] < 2 or lists.get(label) != ([], True):
            raise LevelError(f"{label}: only a shared empty list can be split")
        name = "Private_" + record["label"]
        if name in tree.blocks:
            raise LevelError(f"{name}: duplicate private list")
        data = _encode(name, record["placements"], True, types)
        if record["placements"]:
            moved[name] = data
            tree.set_text(record["label"], 1, name)
    for label, data in encoded.items():
        if label not in moved:
            tree.set_data(label, data)
    if moved:
        _relocate(tree, moved)
