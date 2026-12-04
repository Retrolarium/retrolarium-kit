"""Nuts & Milk fixed special-actor OAM vertical-motion sequence."""

from __future__ import annotations

import hashlib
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

CODEC = "nuts-milk.oam-motion.v1"
OWNER_FILE_OFFSET = 0x0AD0
OWNER_CPU_ADDRESS = 0xCAC0
OWNER_SIZE = 48
SOURCE_SHA256 = "c9a0edb32326fa4f1bebc2abb6b2b4053995a4eb96ccbe55bb49772c36f0e702"
ALLOWED_DELTAS = frozenset((-4, -2, -1, 0, 1, 2, 4))


def _signed(byte: int) -> int:
    return byte - 0x100 if byte >= 0x80 else byte


def _delta(value: Any, where: str) -> int:
    if type(value) is not int or value not in ALLOWED_DELTAS:
        raise NesResourceError(f"{where} must be one of the observed signed Y deltas {sorted(ALLOWED_DELTAS)}")
    return value


def _decode(image: bytes, resource: ResourceSpec) -> dict[str, Any]:
    offset, size = _span(resource, OWNER_SIZE)
    if offset != OWNER_FILE_OFFSET or size != OWNER_SIZE:
        raise NesResourceError("OAM motion must match the verified $CAC0-$CAEF owner")
    if len(image) < offset + size:
        raise NesResourceError("OAM motion table exceeds the source ROM")
    raw = image[offset : offset + size]
    if hashlib.sha256(raw).hexdigest() != SOURCE_SHA256:
        raise NesResourceError("OAM motion bytes differ from the reviewed original")
    deltas = [_signed(value) for value in raw]
    if sum(deltas[:24]) != 0 or sum(deltas[24:]) != 0:
        raise NesResourceError("each 24-update actor phase must return to its starting Y")
    return {
        "id": resource.resource_id,
        "kind": resource.kind,
        "codec": resource.codec,
        "cpu_address": OWNER_CPU_ADDRESS,
        "source_bytes": list(raw),
        "deltas": deltas,
    }


def _parse(raw: dict[str, Any], spec: ResourceSpec) -> Encoded:
    if set(raw) != {"id", "kind", "codec", "cpu_address", "source_bytes", "deltas"} or (
        raw.get("id"),
        raw.get("kind"),
        raw.get("codec"),
        raw.get("cpu_address"),
    ) != (spec.resource_id, spec.kind, spec.codec, OWNER_CPU_ADDRESS):
        raise NesResourceError("OAM motion identity or fixed CPU address differs from the verified contract")
    source_values = raw.get("source_bytes")
    if not isinstance(source_values, list) or len(source_values) != OWNER_SIZE:
        raise NesResourceError("source_bytes must retain the 48-byte OAM-motion owner")
    if any(type(value) is not int or value < 0 or value > 255 for value in source_values):
        raise NesResourceError("source_bytes contains an invalid byte")
    source = bytes(source_values)
    if hashlib.sha256(source).hexdigest() != SOURCE_SHA256:
        raise NesResourceError("source_bytes differ from the reviewed original owner")
    offset, size = _span(spec, OWNER_SIZE)
    if offset != OWNER_FILE_OFFSET or size != OWNER_SIZE:
        raise NesResourceError("OAM-motion writer range differs from $CAC0-$CAEF")
    values = raw.get("deltas")
    if not isinstance(values, list) or len(values) != OWNER_SIZE:
        raise NesResourceError("the fixed 48-update motion sequence cannot be resized")
    signed = [_delta(value, f"deltas[{index}]") for index, value in enumerate(values)]
    if sum(signed[:24]) != 0 or sum(signed[24:]) != 0:
        raise NesResourceError("each 24-update actor phase must retain zero net displacement")
    fields = {"id", "kind", "codec", "cpu_address", "source_bytes", "deltas"}
    return fields, None, (_EncodedSpan(offset, bytes(value & 0xFF for value in signed)),)


register(NesCodec(CODEC, decode=_decode, parse=_parse))
