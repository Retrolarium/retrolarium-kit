"""Confirmed [address low, address high, data..., 0] PPU screen list."""

from __future__ import annotations
from typing import Any
from retrolarium_kit.core.authoring import ResourceSpec
from retrolarium_kit.platform.nes.resources import (
    Encoded,
    NesCodec,
    NesResourceError,
    _EncodedSpan,
    _span,
    register,
)

CODEC = "nuts-milk.ppu-display-list.v1"


def decode_list(raw: bytes) -> list[dict[str, Any]]:
    commands = []
    p = 0
    while p + 2 <= len(raw):
        low, high = raw[p], raw[p + 1]
        if low == high == 0xFF:
            if any(raw[p + 2 :]):
                raise NesResourceError("nonzero data follows the display-list sentinel")
            return commands
        address = (high << 8) | low
        if not 0x2000 <= address <= 0x3FFF:
            raise NesResourceError(f"PPU address {address:#06x} is outside PPU memory")
        p += 2
        values = []
        while p < len(raw) and raw[p] != 0:
            values.append(raw[p])
            p += 1
        if p >= len(raw):
            raise NesResourceError("display-list command has no zero terminator")
        if not values:
            raise NesResourceError("display-list command has no PPU data")
        p += 1
        commands.append({"address": address, "values": values})
    raise NesResourceError("display list has no $FFFF sentinel")


def _decode(image: bytes, resource: ResourceSpec) -> dict[str, Any]:
    offset, size = _span(resource, int(resource.parameters.get("size", 0)))
    if int(resource.parameters.get("file_offset", -1)) != offset or size != 369:
        raise NesResourceError("screen list must match the verified 369-byte range")
    raw = image[offset : offset + size]
    if len(raw) != size:
        raise NesResourceError("screen list exceeds source image")
    commands = decode_list(raw)
    return {
        "id": resource.resource_id,
        "kind": resource.kind,
        "codec": resource.codec,
        "screen_id": "title",
        "label": "Title and menu",
        "commands": commands,
        "source_list": list(raw),
    }


def _parse(raw: dict[str, Any], spec: ResourceSpec) -> Encoded:
    fields = {"id", "kind", "codec", "screen_id", "label", "commands", "source_list"}
    if set(raw) != fields or raw.get("screen_id") != "title" or raw.get("label") != "Title and menu":
        raise NesResourceError("screen document identity differs from the verified display list")
    source = raw.get("source_list")
    if not isinstance(source, list):
        raise NesResourceError("source_list must retain the original fixed display list")
    original = bytes(source)
    baseline = decode_list(original)
    commands = raw.get("commands")
    if not isinstance(commands, list) or len(commands) != len(baseline):
        raise NesResourceError("screen command count is fixed by the engine")
    out = bytearray()
    for i, (command, old) in enumerate(zip(commands, baseline)):
        if not isinstance(command, dict) or set(command) != {"address", "values"}:
            raise NesResourceError(f"command {i} has invalid fields")
        address = command["address"]
        values = command["values"]
        if type(address) is not int or address != old["address"]:
            raise NesResourceError(f"command {i} PPU address is fixed")
        if not isinstance(values, list) or len(values) != len(old["values"]):
            raise NesResourceError(f"command {i} byte count is fixed")
        if any(type(v) is not int or v < 1 or v > 255 for v in values):
            raise NesResourceError(f"command {i} includes an invalid/terminating tile byte")
        out.extend((address & 255, address >> 8, *values, 0))
    out.extend((255, 255))
    capacity = int(spec.parameters.get("size", 0))
    offset = int(spec.parameters.get("file_offset", -1))
    if len(original) != capacity or len(out) != capacity:
        raise NesResourceError("screen display list must preserve its 369-byte fixed capacity")
    if out == original:
        replacement = original
    else:
        replacement = bytes(out)
    return fields, None, (_EncodedSpan(offset, replacement),)


def decode(image: bytes, spec: ResourceSpec) -> dict[str, Any]:
    return _decode(image, spec)


def parse(raw: dict[str, Any], spec: ResourceSpec) -> Encoded:
    return _parse(raw, spec)


register(NesCodec(CODEC, decode=decode, parse=parse))
