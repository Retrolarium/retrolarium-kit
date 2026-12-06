"""Nuts & Milk (Japan) stage records at PRG $F600."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from retrolarium_kit.core.authoring import ResourceSpec
from retrolarium_kit.platform.nes.resources import (
    Encoded,
    NesCodec,
    NesResourceError,
    _byte,
    _EncodedSpan,
    _integer,
    _matrix,
    _span,
    register,
    register_counters,
)

CODEC = "nuts-milk.level-records.v1"
WIDTH = 16
HEIGHT = 11
CELL_COUNT = WIDTH * HEIGHT
HEADER_SIZE = 13
STAGE_COUNT = 50
SLOT_CODES = (9, 8, 8, 8, 7, 7, 5, 5, 5, 5, 5)


def _position_markers(header: bytes) -> list[dict[str, int | str]]:
    markers: list[dict[str, int | str]] = []
    active_fruits = 0
    for slot, code in enumerate(SLOT_CODES):
        position = header[slot + 1]
        if position == 0xFF:
            continue
        if position >= CELL_COUNT:
            raise NesResourceError(f"level marker slot {slot} position {position} is outside 16x11")
        actual_code = code
        if code == 5:
            # $EA09 rotates the selector only after a non-$FF position.
            actual_code = 5 + ((header[12] >> (7 - active_fruits)) & 1)
            active_fruits += 1
        markers.append({"slot": slot, "code": actual_code, "cell": position})
    cells = [int(marker["cell"]) for marker in markers]
    if len(set(cells)) != len(cells):
        raise NesResourceError("level marker positions overlap")
    return markers


def decode_record(record: bytes, number: int) -> dict[str, object]:
    if len(record) < HEADER_SIZE + 1 or record[0] != len(record):
        raise NesResourceError(f"stage {number} record length header is invalid")
    header = record[:HEADER_SIZE]
    if len(header) != HEADER_SIZE:
        raise NesResourceError(f"stage {number} header is truncated")
    stream = record[HEADER_SIZE:]
    tiles: list[int] = []
    nibbles = 0
    for packed in stream:
        for code in (packed & 0x0F, packed >> 4):
            value = code & 0x03
            run = ((code >> 2) & 0x03) + 1
            tiles.extend([value] * min(run, CELL_COUNT - len(tiles)))
            nibbles += 1
            if len(tiles) == CELL_COUNT:
                break
        if len(tiles) == CELL_COUNT:
            break
    if len(tiles) != CELL_COUNT or (nibbles + 1) // 2 != len(stream):
        raise NesResourceError(f"stage {number} RLE does not consume exactly a 16x11 grid")
    # Func_B00_E984 stores decoded runs at $0650,Y while Y counts down from
    # $B0, so CPU-visible row-major memory contains the expanded stream in
    # reverse order. Header positions address that resulting memory grid.
    tiles.reverse()
    return {
        "number": number,
        "tiles": [tiles[row * WIDTH : (row + 1) * WIDTH] for row in range(HEIGHT)],
        "markers": _position_markers(header),
        "selector_reserved": header[12] & 0x07,
        "source_record": list(record),
    }


def decode_level_payload(payload: bytes) -> list[dict[str, object]]:
    stages: list[dict[str, object]] = []
    cursor = 0
    for number in range(1, STAGE_COUNT + 1):
        if cursor >= len(payload):
            raise NesResourceError(f"level payload ends before stage {number}")
        size = payload[cursor]
        if size < HEADER_SIZE + 1 or cursor + size > len(payload):
            raise NesResourceError(f"stage {number} record exceeds the level payload")
        stages.append(decode_record(payload[cursor : cursor + size], number))
        cursor += size
    if any(payload[cursor:]):
        raise NesResourceError("nonzero data follows the 50th stage record")
    return stages


def _decode_levels(image: bytes, resource: ResourceSpec) -> dict[str, object]:
    width = _integer(resource.parameters.get("width"), f"{resource.resource_id}.width", minimum=1)
    height = _integer(resource.parameters.get("height"), f"{resource.resource_id}.height", minimum=1)
    count = _integer(resource.parameters.get("stage_count"), f"{resource.resource_id}.stage_count", minimum=1)
    if (width, height, count) != (WIDTH, HEIGHT, STAGE_COUNT):
        raise NesResourceError("Nuts & Milk level geometry or stage count differs from the verified engine")
    offset, size = _span(resource, _integer(resource.parameters.get("size"), f"{resource.resource_id}.size", minimum=1))
    payload = image[offset : offset + size]
    if len(payload) != size:
        raise NesResourceError(f"{resource.resource_id} exceeds the source image")
    return {
        "id": resource.resource_id,
        "kind": resource.kind,
        "codec": resource.codec,
        "width": width,
        "height": height,
        "stage_count": count,
        "stages": decode_level_payload(payload),
    }


def _encode_record(
    stage: Mapping[str, Any],
    number: int,
    tiles: tuple[tuple[int, ...], ...],
    markers: list[dict[str, int | str]],
    reserved: int,
    source_record: bytes,
) -> bytes:
    slots: list[int | None] = [None] * len(SLOT_CODES)
    seen_cells: set[int] = set()
    for index, marker in enumerate(markers):
        if not isinstance(marker, dict) or set(marker) != {"slot", "code", "cell"}:
            raise NesResourceError(f"stage {number}.markers[{index}] fields are invalid")
        slot = marker["slot"]
        code = _integer(marker["code"], f"stage {number}.markers[{index}].code")
        cell = _integer(marker["cell"], f"stage {number}.markers[{index}].cell")
        slot_index = _integer(slot, f"stage {number}.markers[{index}].slot")
        if slot_index >= len(SLOT_CODES):
            raise NesResourceError(f"stage {number}.markers[{index}].slot is invalid")
        expected = SLOT_CODES[slot_index]
        if code not in ((5, 6) if expected == 5 else (expected,)):
            raise NesResourceError(f"stage {number} marker code does not match slot {slot_index}")
        if cell >= CELL_COUNT:
            raise NesResourceError(f"stage {number} marker cell is outside 16x11")
        if slots[slot_index] is not None or cell in seen_cells:
            raise NesResourceError(f"stage {number} marker slots or cells overlap")
        slots[slot_index] = cell
        seen_cells.add(cell)
    header = bytearray([0xFF] * HEADER_SIZE)
    # Bits are consumed densely by active fruit slots, not by header index.
    # Preserve the unused tail of the original selector; low three bits remain
    # exposed as selector_reserved for the existing document contract.
    selector_bits = source_record[12] & 0xF8
    header[12] = reserved
    code_by_slot = {int(marker["slot"]): int(marker["code"]) for marker in markers}
    active_fruits = 0
    for slot_index, cell in enumerate(slots):
        if cell is None:
            continue
        header[slot_index + 1] = cell
        if SLOT_CODES[slot_index] == 5:
            mask = 1 << (7 - active_fruits)
            active_fruits += 1
            if code_by_slot[slot_index] == 6:
                selector_bits |= mask
            else:
                selector_bits &= ~mask
    header[12] |= selector_bits
    original = decode_record(source_record, number)
    if original["tiles"] == [list(row) for row in tiles]:
        # A marker-only edit must not canonicalize an unused final RLE nibble.
        stream = bytearray(source_record[HEADER_SIZE:])
    else:
        codes: list[int] = []
        # The writer consumes cells in descending RAM-address order. Reverse
        # the editor's row-major map before packing to reproduce that stream.
        flat = list(reversed([value for row in tiles for value in row]))
        position = 0
        while position < CELL_COUNT:
            value = flat[position]
            run = 1
            while position + run < CELL_COUNT and flat[position + run] == value and run < 4:
                run += 1
            codes.append(((run - 1) << 2) | value)
            position += run
        stream = bytearray()
        for index in range(0, len(codes), 2):
            low = codes[index]
            high = codes[index + 1] if index + 1 < len(codes) else 0
            stream.append(low | (high << 4))
    size = HEADER_SIZE + len(stream)
    if size > 0xFF:
        raise NesResourceError(f"stage {number} exceeds the 255-byte record limit")
    header[0] = size
    return bytes(header) + bytes(stream)


def _parse_levels(raw: dict[str, Any], spec: ResourceSpec) -> Encoded:
    expected_fields = {"id", "kind", "codec", "width", "height", "stage_count", "stages"}
    width = _integer(spec.parameters.get("width"), f"{spec.resource_id}.width", minimum=1)
    height = _integer(spec.parameters.get("height"), f"{spec.resource_id}.height", minimum=1)
    count = _integer(spec.parameters.get("stage_count"), f"{spec.resource_id}.stage_count", minimum=1)
    capacity = _integer(spec.parameters.get("size"), f"{spec.resource_id}.size", minimum=1)
    if (
        (width, height, count) != (WIDTH, HEIGHT, STAGE_COUNT)
        or raw.get("width") != width
        or raw.get("height") != height
        or raw.get("stage_count") != count
    ):
        raise NesResourceError("level resource geometry or stage count differs from profile")
    values = raw.get("stages")
    if not isinstance(values, list) or len(values) != count:
        raise NesResourceError(f"{spec.resource_id}.stages must contain {count} stages")
    records: list[bytes] = []
    for number, stage in enumerate(values, 1):
        if not isinstance(stage, dict) or set(stage) != {
            "number",
            "tiles",
            "markers",
            "selector_reserved",
            "source_record",
        }:
            raise NesResourceError(f"stage {number} fields differ from the level codec contract")
        if stage.get("number") != number:
            raise NesResourceError(f"stage sequence must be numbered 1 through {count}")
        tiles = _matrix(stage.get("tiles"), height, width, f"stage {number}.tiles", maximum=3)
        markers = stage.get("markers")
        if not isinstance(markers, list) or len(markers) > len(SLOT_CODES):
            raise NesResourceError(f"stage {number}.markers exceeds the engine slot count")
        reserved = _integer(stage.get("selector_reserved"), f"stage {number}.selector_reserved")
        if reserved > 7:
            raise NesResourceError(f"stage {number}.selector_reserved must be 0..7")
        source_record_raw = stage.get("source_record")
        if not isinstance(source_record_raw, list) or not source_record_raw:
            raise NesResourceError(f"stage {number}.source_record must be a nonempty byte array")
        source_record = bytes(
            _byte(value, f"stage {number}.source_record[{i}]") for i, value in enumerate(source_record_raw)
        )
        original = decode_record(source_record, number)
        if (
            original["tiles"] == [list(row) for row in tiles]
            and original["markers"] == markers
            and original["selector_reserved"] == reserved
        ):
            record = source_record
        else:
            record = _encode_record(stage, number, tiles, markers, reserved, source_record)
        records.append(record)
    used = sum(map(len, records))
    if used > capacity:
        raise NesResourceError(f"stage records need {used} bytes, exceeding the fixed {capacity}-byte range")
    payload = b"".join(records) + bytes(capacity - used)
    offset, _size = _span(spec, capacity)
    return expected_fields, payload, (_EncodedSpan(offset, payload),)


def _counters(resources: list[Mapping[str, Any]]) -> dict[str, int]:
    levels = [item for item in resources if item.get("codec") == CODEC]
    return {
        "nuts_milk_stages": sum(len(item.get("stages", [])) for item in levels),
        "nuts_milk_level_cells": sum(
            len(stage.get("tiles", [])) * (len(stage.get("tiles", [])[0]) if stage.get("tiles") else 0)
            for item in levels
            for stage in item.get("stages", [])
        ),
    }


register(NesCodec(CODEC, decode=_decode_levels, parse=_parse_levels))
register_counters(_counters)
