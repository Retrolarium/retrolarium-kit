"""Nuts & Milk (Japan) fixed-width 2A03 score data."""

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

CODEC = "nuts-milk.audio-score.v1"
POOL_CPU_START = 0xF37A
POOL_FILE_OFFSET = 13194
POOL_SIZE = 617
SOURCE_POOL_SHA256 = "1ec0e6847137b4f49bcce3aed5cbe61a891831513d8bad79b44d3c63705ebb1e"
CHANNELS = (("pulse1", 0), ("pulse2", 1), ("triangle", 2))
# These entry routines reset the driver to 9-frame, three-byte-stride mode.
TRACKS = (
    ("sequence-f43d", "$F144", 0xF43D, 31, "Driver entry $F144 → stream $F43D"),
    ("sequence-f49d", "$F163", 0xF49D, 16, "Driver entry $F163 → stream $F49D"),
    ("sequence-f4d0", "$F182", 0xF4D0, 16, "Driver entry $F182 → stream $F4D0"),
)


def _note_byte(value: Any, where: str) -> int:
    if type(value) is not int or not 0 <= value <= 255:
        raise NesResourceError(f"{where} must be a byte")
    if value == 0x81:
        return value  # no timer write: retain the previous pitch
    octave, note = value >> 4, value & 0x0F
    if value == 0 or octave > 5 or note > 11:
        raise NesResourceError(f"{where} is not a Nuts & Milk pitch or hold command")
    return value


def _track_document(pool: bytes, track_id: str, entry: str, pointer: int, steps: int, label: str) -> dict[str, Any]:
    end = pointer - POOL_CPU_START + steps * 3
    if end < 0 or end + 3 > len(pool):
        raise NesResourceError(f"{track_id} exceeds the fixed audio pool")
    channels = []
    for channel_id, lane in CHANNELS:
        values = [pool[pointer - POOL_CPU_START + step * 3 + lane] for step in range(steps)]
        for step, value in enumerate(values):
            _note_byte(value, f"{track_id}.{channel_id}[{step}]")
        if pool[end + lane] != 0:
            raise NesResourceError(f"{track_id}.{channel_id} lacks its fixed zero terminator")
        channels.append({"id": channel_id, "cpu_address": pointer + lane, "values": values})
    return {
        "id": track_id,
        "label": label,
        "entry_point": entry,
        "cpu_address": pointer,
        "step_count": steps,
        "channels": channels,
    }


def _decode(image: bytes, resource: ResourceSpec) -> dict[str, Any]:
    offset, size = _span(resource, int(resource.parameters.get("size", 0)))
    if offset != POOL_FILE_OFFSET or size != POOL_SIZE:
        raise NesResourceError("audio pool must match the verified fixed Nuts & Milk range")
    if resource.parameters.get("cpu_start") != POOL_CPU_START:
        raise NesResourceError("audio pool CPU base differs from the verified driver range")
    pool = image[offset : offset + size]
    if len(pool) != size:
        raise NesResourceError("audio pool exceeds the source ROM")
    if hashlib.sha256(pool).hexdigest() != SOURCE_POOL_SHA256:
        raise NesResourceError("audio pool differs from the reviewed original bytes")
    tracks = [_track_document(pool, *definition) for definition in TRACKS]
    return {
        "id": resource.resource_id,
        "kind": resource.kind,
        "codec": resource.codec,
        "source_pool": list(pool),
        "tracks": tracks,
    }


def _parse(raw: dict[str, Any], spec: ResourceSpec) -> Encoded:
    fields = {"id", "kind", "codec", "source_pool", "tracks"}
    if set(raw) != fields or (raw.get("id"), raw.get("kind"), raw.get("codec")) != (
        spec.resource_id,
        spec.kind,
        spec.codec,
    ):
        raise NesResourceError("music document identity or fields differ from the fixed score contract")
    source_raw = raw.get("source_pool")
    if not isinstance(source_raw, list) or len(source_raw) != POOL_SIZE:
        raise NesResourceError("source_pool must retain the 617-byte audio owner")
    if any(type(value) is not int or not 0 <= value <= 255 for value in source_raw):
        raise NesResourceError("source_pool contains an invalid byte")
    source = bytes(source_raw)
    if hashlib.sha256(source).hexdigest() != SOURCE_POOL_SHA256:
        raise NesResourceError("source_pool differs from the reviewed original bytes")
    offset, size = _span(spec, POOL_SIZE)
    if offset != POOL_FILE_OFFSET or size != POOL_SIZE:
        raise NesResourceError("music writer range differs from the verified audio owner")
    definitions = raw.get("tracks")
    if not isinstance(definitions, list) or len(definitions) != len(TRACKS):
        raise NesResourceError("the three pinned music score entries are fixed")
    replacement = bytearray(source)
    for actual, expected in zip(definitions, TRACKS):
        track_id, entry, pointer, steps, label = expected
        if not isinstance(actual, dict) or set(actual) != {
            "id",
            "label",
            "entry_point",
            "cpu_address",
            "step_count",
            "channels",
        }:
            raise NesResourceError(f"{track_id} has invalid track fields")
        if (
            actual.get("id"),
            actual.get("label"),
            actual.get("entry_point"),
            actual.get("cpu_address"),
            actual.get("step_count"),
        ) != (track_id, label, entry, pointer, steps):
            raise NesResourceError(f"{track_id} identity, entry or length is fixed by the driver")
        channels = actual.get("channels")
        if not isinstance(channels, list) or len(channels) != len(CHANNELS):
            raise NesResourceError(f"{track_id} must retain pulse 1, pulse 2 and triangle")
        for channel_doc, (channel_id, lane) in zip(channels, CHANNELS):
            if not isinstance(channel_doc, dict) or set(channel_doc) != {
                "id",
                "cpu_address",
                "values",
            }:
                raise NesResourceError(f"{track_id}.{channel_id} has invalid channel fields")
            if channel_doc.get("id") != channel_id or channel_doc.get("cpu_address") != pointer + lane:
                raise NesResourceError(f"{track_id}.{channel_id} address is fixed by the interleaved stream")
            values = channel_doc.get("values")
            if not isinstance(values, list) or len(values) != steps:
                raise NesResourceError(f"{track_id}.{channel_id} must retain {steps} fixed steps")
            for step, value in enumerate(values):
                value = _note_byte(value, f"{track_id}.{channel_id}[{step}]")
                address = pointer - POOL_CPU_START + step * 3 + lane
                source_value = source[address]
                if (source_value == 0x81) != (value == 0x81):
                    raise NesResourceError(
                        f"{track_id}.{channel_id}[{step}] must retain its fixed $81 hold-command type"
                    )
                replacement[address] = value
    return fields, None, (_EncodedSpan(offset, bytes(replacement)),)


register(NesCodec(CODEC, decode=_decode, parse=_parse))
