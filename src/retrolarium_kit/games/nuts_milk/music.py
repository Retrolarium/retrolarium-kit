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


# Native entry points and stream layout, never copies of score bytes. Several
# entries deliberately alias the same owner bytes (title suffixes and SFX).
EXTRA_TRACKS = (
    ("sequence-f37a", "$F046", 0xF37A, 64, "Title music"),
    ("sequence-f3da", "$F064", 0xF3DA, 32, "Interlude · $F064"),
    ("sequence-f503", "$F01B", 0xF503, 64, "Stage theme · odd rounds"),
    ("sequence-f544", "$F01B", 0xF544, 64, "Stage theme · even rounds"),
    ("sequence-f37b", "$F039", 0xF37B, 64, "Bonus theme"),
    ("effect-f585", "$F09A", 0xF585, 5, "Sound effect · $F09A"),
    ("effect-f58b", "$F0B1", 0xF58B, 5, "Sound effect · $F0B1"),
    ("effect-f591", "$F10C", 0xF591, 2, "Sound effect · $F10C"),
    ("effect-f594", "$F0C8", 0xF594, 2, "Sound effect · $F0C8"),
    ("effect-f597", "$F128", 0xF597, 1, "Sound effect · $F128"),
    ("effect-f599", "$F0E8", 0xF599, 16, "Sound effect · $F0E8"),
    ("effect-f5aa", "$F08D", 0xF5AA, 9, "Sound effect · $F08D"),
    ("effect-f5b6", "$F080", 0xF5B6, 2, "Timer warning"),
    ("effect-f5b9", "$F004", 0xF5B9, 30, "Sound effect · $F004"),
    ("effect-f5da", "$EFED", 0xF5DA, 8, "Sound effect · $EFED"),
)
ALL_TRACKS = TRACKS + EXTRA_TRACKS


# Display names only: original codec labels remain stable for saved documents.
# Call-site evidence and shared uses are documented in docs/nuts_milk_audio.md.
DISPLAY_LABELS = {
    "sequence-f43d": "Round clear",
    "sequence-f49d": "Round start",
    "sequence-f4d0": "Life lost",
    "sequence-f37a": "Title / ending theme",
    "sequence-f3da": "Extra life",
    "sequence-f503": "Stage theme · odd rounds",
    "sequence-f544": "Stage theme · even rounds",
    "sequence-f37b": "Bonus theme",
    "effect-f585": "Collect fruit / bonus reward",
    "effect-f58b": "Reward / actor hit",
    "effect-f591": "Jump",
    "effect-f594": "Stun enemy",
    "effect-f597": "Land on a platform",
    "effect-f599": "Hit · lose life",
    "effect-f5aa": "Pause / resume",
    "effect-f5b6": "Timer warning",
    "effect-f5b9": "Bonus-round intro",
    "effect-f5da": "Long fall",
    "noise-0": "Splash · tail",
    "noise-1": "Splash · middle",
    "noise-2": "Splash · start",
}


def layout(track_id: str, *, legacy_bonus: bool = False) -> tuple[int, tuple[tuple[str, int, int, int, int], ...]]:
    """Stride and (APU lane, offset, notes, frames/step, initial counter)."""
    definition = next((v for v in ALL_TRACKS if v[0] == track_id), None)
    if definition is None:
        raise NesResourceError(f"unknown audio entry {track_id}")
    steps = definition[3]
    if track_id == "sequence-f37b":
        # $F289-$F29D advances three bytes in bonus mode, even with $3E clear.
        return (1, (("triangle", 0, 191, 9, 0),)) if legacy_bonus else (3, (("triangle", 0, 64, 9, 0),))
    if track_id in {v[0] for v in TRACKS} or track_id in ("sequence-f37a", "sequence-f3da"):
        return 3, tuple((name, offset, steps, 9, 0) for name, offset in CHANNELS)
    if track_id in ("sequence-f503", "sequence-f544"):
        return 1, (("triangle", 0, steps, 9, 0),)
    if track_id == "effect-f5b9":
        return 1, (("pulse1", 0, 30, 5, 0), ("pulse2", 1, 29, 3, 0))
    pulse1 = track_id in ("effect-f585", "effect-f58b", "effect-f5aa", "effect-f5b6")
    return 1, (
        (
            "pulse1" if pulse1 else "pulse2",
            0,
            steps,
            5 if pulse1 else 3,
            4 if track_id in ("effect-f585", "effect-f58b") else 0 if pulse1 else 2,
        ),
    )


def track_document(pool: bytes, definition: tuple, *, legacy_bonus: bool = False) -> dict[str, Any]:
    track_id, entry, pointer, steps, label = definition
    stride, lanes = layout(track_id, legacy_bonus=legacy_bonus)
    if legacy_bonus:
        steps = 191
    channels = []
    for channel_id, lane, count, frames, counter in lanes:
        start = pointer - POOL_CPU_START + lane
        end = start + count * stride
        if start < 0 or end >= len(pool) or pool[end] != 0:
            raise NesResourceError(f"{track_id}.{channel_id} lacks its fixed terminator")
        values = [pool[start + step * stride] for step in range(count)]
        for step, value in enumerate(values):
            _note_byte(value, f"{track_id}.{channel_id}[{step}]")
        channels.append(
            {
                "id": channel_id,
                "cpu_address": pointer + lane,
                "values": values,
                "step_frames": frames,
                "initial_counter": counter,
            }
        )
    return {
        "id": track_id,
        "label": label,
        "entry_point": entry,
        "cpu_address": pointer,
        "step_count": steps,
        "stride": stride,
        "channels": channels,
    }


def _decode(image: bytes, resource: ResourceSpec) -> dict[str, Any]:
    offset, size = _span(resource, int(resource.parameters.get("size", 0)))
    if (offset, size, resource.parameters.get("cpu_start")) != (POOL_FILE_OFFSET, POOL_SIZE, POOL_CPU_START):
        raise NesResourceError("audio pool differs from the verified Nuts & Milk owner")
    pool = image[offset : offset + size]
    if hashlib.sha256(pool).hexdigest() != SOURCE_POOL_SHA256:
        raise NesResourceError("audio pool differs from the reviewed original bytes")
    return {
        "id": resource.resource_id,
        "kind": resource.kind,
        "codec": resource.codec,
        "source_pool": list(pool),
        "tracks": [track_document(pool, d) for d in ALL_TRACKS],
    }


def resolve_pool(raw: dict[str, Any]) -> bytes:
    source_raw = raw.get("source_pool")
    if (
        not isinstance(source_raw, list)
        or len(source_raw) != POOL_SIZE
        or any(type(v) is not int or not 0 <= v <= 255 for v in source_raw)
    ):
        raise NesResourceError("source_pool must retain the 617-byte audio owner")
    source = bytes(source_raw)
    if hashlib.sha256(source).hexdigest() != SOURCE_POOL_SHA256:
        raise NesResourceError("source_pool differs from the reviewed original bytes")
    definitions = raw.get("tracks")
    if not isinstance(definitions, list) or len(definitions) not in (len(TRACKS), len(ALL_TRACKS)):
        raise NesResourceError("audio document must retain the original or expanded entry catalog")
    changed: dict[int, int] = {}
    for actual, expected in zip(definitions, ALL_TRACKS):
        # Earlier expanded documents exposed a contiguous 191-byte bonus view.
        # Preserve its edits at their original owner addresses when building.
        legacy_bonus = (
            expected[0] == "sequence-f37b"
            and isinstance(actual, dict)
            and actual.get("step_count") == 191
            and actual.get("stride") == 1
        )
        original = track_document(source, expected, legacy_bonus=legacy_bonus)
        if isinstance(actual, dict) and "stride" not in actual:
            actual = {
                **actual,
                "stride": 3,
                "channels": [{**lane, "step_frames": 9, "initial_counter": 0} for lane in actual.get("channels", [])],
            }
        if not isinstance(actual, dict) or set(actual) != set(original):
            raise NesResourceError("audio entry fields differ from the native layout")
        if any(actual.get(key) != original[key] for key in original if key != "channels"):
            raise NesResourceError("audio entry identity/length differs from the native layout")
        lanes = actual.get("channels")
        stride, _ = layout(expected[0], legacy_bonus=legacy_bonus)
        if not isinstance(lanes, list) or len(lanes) != len(original["channels"]):
            raise NesResourceError("audio entry channel count differs from the native layout")
        for lane, baseline in zip(lanes, original["channels"]):
            if (
                not isinstance(lane, dict)
                or set(lane) != set(baseline)
                or any(
                    lane.get(key) != baseline[key] for key in ("id", "cpu_address", "step_frames", "initial_counter")
                )
            ):
                raise NesResourceError("audio lane identity differs from the native layout")
            values = lane.get("values")
            if not isinstance(values, list) or len(values) != len(baseline["values"]):
                raise NesResourceError("audio lane length is fixed")
            for i, value in enumerate(values):
                _note_byte(value, "audio note")
                at = lane["cpu_address"] - POOL_CPU_START + i * stride
                if (source[at] == 0x81) != (value == 0x81):
                    raise NesResourceError("audio edits must retain native hold commands")
                if value != source[at]:
                    if at in changed and changed[at] != value:
                        raise NesResourceError("shared audio aliases contain conflicting pitch edits")
                    changed[at] = value
    replacement = bytearray(source)
    for at, value in changed.items():
        replacement[at] = value
    return bytes(replacement)


def _parse(raw: dict[str, Any], spec: ResourceSpec) -> Encoded:
    fields = {"id", "kind", "codec", "source_pool", "tracks"}
    if set(raw) != fields or (raw.get("id"), raw.get("kind"), raw.get("codec")) != (
        spec.resource_id,
        spec.kind,
        spec.codec,
    ):
        raise NesResourceError("music document identity or fields differ from the native contract")
    if _span(spec, POOL_SIZE) != (POOL_FILE_OFFSET, POOL_SIZE):
        raise NesResourceError("music writer range differs from the verified audio owner")
    return fields, None, (_EncodedSpan(POOL_FILE_OFFSET, resolve_pool(raw)),)


register(NesCodec(CODEC, decode=_decode, parse=_parse))
