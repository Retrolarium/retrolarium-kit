"""Four native terrain descriptors: four CHR bytes and one repeated palette.

Each descriptor is eight bytes; only bytes 0..4 belong to this editor.
The last three bytes and the following actor descriptors are never written.
"""

from __future__ import annotations

from typing import Any

from retrolarium_kit.core.authoring import ResourceSpec
from retrolarium_kit.platform.nes.resources import Encoded, NesCodec, NesResourceError, _EncodedSpan, _span, register

CODEC = "nuts-milk.terrain-metatiles.v1"
OFFSET = 0x2905  # CPU $E8F5, after the iNES header.
COUNT = 4
STRIDE = 8


def _layout(spec: ResourceSpec) -> None:
    if _span(spec, COUNT * STRIDE) != (OFFSET, COUNT * STRIDE):
        raise NesResourceError("Terrain metatiles must use the four descriptors at $E8F5-$E914")


def _decode(image: bytes, spec: ResourceSpec) -> dict[str, Any]:
    _layout(spec)
    if len(image) < OFFSET + COUNT * STRIDE:
        raise NesResourceError("Terrain descriptors exceed the source image")
    records = []
    for i in range(COUNT):
        at = OFFSET + i * STRIDE
        attribute = image[at + 4]
        if attribute != (attribute & 3) * 0x55:
            raise NesResourceError("A terrain descriptor must repeat its palette in all four attribute quadrants")
        records.append({"tiles": list(image[at : at + 4]), "palette": attribute & 3})
    return {"id": spec.resource_id, "kind": spec.kind, "codec": CODEC, "records": records}


def _parse(raw: dict[str, Any], spec: ResourceSpec) -> Encoded:
    _layout(spec)
    fields = {"id", "kind", "codec", "records"}
    if set(raw) != fields:
        raise NesResourceError("Terrain metatile document fields differ from the codec")
    records = raw.get("records")
    if not isinstance(records, list) or len(records) != COUNT:
        raise NesResourceError("Terrain metatiles must retain all four records")
    spans = []
    for i, record in enumerate(records):
        if not isinstance(record, dict) or set(record) != {"tiles", "palette"}:
            raise NesResourceError("Each terrain metatile needs four tiles and one palette")
        tiles, palette = record["tiles"], record["palette"]
        if (
            not isinstance(tiles, list)
            or len(tiles) != 4
            or any(type(v) is not int or not 0 <= v <= 255 for v in tiles)
        ):
            raise NesResourceError("Terrain CHR tile indexes must be four bytes")
        if type(palette) is not int or not 0 <= palette <= 3:
            raise NesResourceError("Terrain palette must be 0..3")
        spans.append(_EncodedSpan(OFFSET + i * STRIDE, bytes([*tiles, palette * 0x55])))
    return fields, None, tuple(spans)


register(NesCodec(CODEC, decode=_decode, parse=_parse))
