"""Read private rendering/audio tables when preparing a Japan source project.

Only native addresses, layout rules and hardware opcodes live here. Extracted
values belong to the local snapshot, never to the Kit/Studio source tree.
"""

from __future__ import annotations

import hashlib
import json
import struct
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from retrolarium_kit.core.authoring import AuthoringError
from retrolarium_kit.games.nuts_milk.screens import decode_list

RELATIVE_PATH = "generated/assets/native-preview.json"
SCHEMA = "retrolarium.nuts-milk-native-preview"
SCHEMA_VERSION = 4
ROM_SHA256 = "e70b0059f7e3fea7ebaebf2bc4b80468ddad0b04e344e8e5359a3fa55f48dd28"


def extract(image: bytes) -> dict[str, Any]:
    if len(image) != 24592 or hashlib.sha256(image).hexdigest() != ROM_SHA256:
        raise AuthoringError("Native preview extraction requires the exact Nuts & Milk Japan ROM")

    def read(address: int, size: int) -> bytes:
        offset = 16 + address - 0xC000
        if not 16 <= offset <= 16400 - size:
            raise AuthoringError("Native preview range is outside the NROM PRG bank")
        return image[offset : offset + size]

    def immediate(address: int, opcode: int = 0xA9) -> int:
        instruction = read(address, 2)
        if instruction[0] != opcode:
            raise AuthoringError(f"Native preview instruction changed at ${address:04X}")
        return instruction[1]

    def descriptor(address: int) -> dict[str, Any]:
        raw = read(address, 8)
        return {"tiles": list(raw[:4]), "palette": raw[4] & 3}

    title_attributes = []
    for count_address, value_address in ((0xECC0, 0xECC2), (0xECCA, 0xECCC), (0xECD4, 0xECD6)):
        title_attributes.extend([immediate(value_address)] * immediate(count_address, 0xA2))
    first_color = immediate(0xEC98, 0xA2)
    title_colors = [
        {"index": first_color, "value": immediate(0xEC9D)},
        {"index": first_color + 1, "value": immediate(0xECA2)},
        {"index": immediate(0xECAC, 0xA2), "value": immediate(0xECB1)},
    ]
    phase = immediate(0xC9EE)
    phase_limit, phase_reset = immediate(0xCA50, 0xE0), immediate(0xCA54, 0xA2)
    increment = read(0xCA56, 2).count(0xE8)  # two native INX instructions
    if increment == 0 or phase_limit % increment:
        raise AuthoringError("Unsupported native actor phase cycle")
    phases = []
    for _ in range(phase_limit // increment):
        phase = (phase_reset if phase == phase_limit else phase) + increment
        phases.append(phase)
    from retrolarium_kit.games.nuts_milk.music import ALL_TRACKS, DISPLAY_LABELS, track_document

    pool = read(0xF37A, 617)
    # CF7D advances a single 8x8 OAM tile, not a 2x2 actor. The four
    # spawn slots at CEE0/CEE4 share two distinct native frame cycles.
    hazards = []
    increment, mask = immediate(0xCF81, 0x69), immediate(0xCF83, 0x29)
    variants = dict.fromkeys(zip(read(0xCEE0, 4), read(0xCEE4, 4)))
    for index, (base, attributes) in enumerate(variants):
        frames, tile = [], base
        while tile not in frames:
            frames.append(tile)
            tile = (tile + increment) & mask
        if tile != base or len(frames) < 2:
            raise AuthoringError("Unsupported native spinning-hazard frame cycle")
        hazards.append(
            {
                "id": f"spinning-hazard-{index + 1}",
                "label": f"Spinning hazard · {index + 1}",
                "palette": attributes & 3,
                "bases": frames,
                "width_tiles": 1,
                "height_tiles": 1,
            }
        )
    return {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "source_sha256": hashlib.sha256(image).hexdigest(),
        "terrain": [descriptor(0xE8F5 + code * 8) for code in range(4)],
        "sprites": [descriptor(0xE91D + slot * 8) for slot in range(5)],
        "overlays": {"zero": decode_list(read(0xE51E, 38)), "nonzero": decode_list(read(0xE4DA, 68))},
        "hud": {
            "packets": decode_list(read(0xE486, 71)),
            "digit_zero": immediate(0xC790, 0x09),
            "initial_lives": immediate(0xC24B),
            "lives": [immediate(0xE544, 0xA2), immediate(0xE546, 0xA0)],
            "timer": [immediate(0xE553, 0xA2), immediate(0xE555, 0xA0)],
            "round": [immediate(0xE55E, 0xA2), immediate(0xE560, 0xA0)],
            "bonus": [immediate(0xE56D, 0xA2), immediate(0xE56F, 0xA0)],
        },
        "bonus_hidden_tiles": [immediate(0xD549), immediate(0xD1E4)],
        "bonus_target": {
            "x": immediate(0xCDBE, 0xA2),
            "y": immediate(0xCDAA),
            "base": immediate(0xCD58),
            "attributes": immediate(0xCD5D),
        },
        "animations": [
            {
                "id": "player-walk",
                "label": "Milk · walking",
                "palette": descriptor(0xE93D)["palette"],
                "bases": [(immediate(0xC3D1) & 0xF8) | phase for phase in range(0, immediate(0xDD8B, 0x29) + 1, 2)],
            },
            {
                "id": "enemy-walk",
                "label": "Nuts · walking",
                "palette": descriptor(0xE935)["palette"],
                "bases": [(immediate(0xC3D1) & 0xF8) | phase for phase in range(0, immediate(0xDD8B, 0x29) + 1, 2)],
            },
            {
                "id": "player-states",
                "label": "Milk · state poses",
                "palette": descriptor(0xE93D)["palette"],
                "bases": list(read(0xDDB9, 9)),
            },
            {
                "id": "player-fall",
                "label": "Milk · falling",
                "palette": descriptor(0xE93D)["palette"],
                "bases": list(read(0xDDB5, 4)),
            },
            {
                "id": "bonus-target",
                "label": "Yogurt · bonus motion",
                "palette": immediate(0xCD5D) & 3,
                "bases": [immediate(0xCD58)] * 16,
                "y_deltas": [v if v < 128 else v - 256 for v in read(0xCE4F, 16)],
            },
        ]
        + hazards,
        "water_tiles": [immediate(0xE430), immediate(0xE43A)],
        "water_address": (immediate(0xE424) << 8) | immediate(0xE429, 0xA2),
        "blank_tile": immediate(0xEF5E),
        "scroll_offset": (-immediate(0xEF88)) & 7,
        "title_attributes": title_attributes,
        "title_colors": title_colors,
        "motion_tile_phases": phases,
        "audio": {
            "tracks": [track_document(pool, d) for d in ALL_TRACKS],
            "labels": DISPLAY_LABELS,
            "base_periods": list(struct.unpack("<12H", read(0xF362, 24))),
            "pulse_controls": {"pulse1": immediate(0xF2F7), "pulse2": immediate(0xF301)},
            "triangle_linear_reload": immediate(0xF30B) & 0x7F,
            "noise_periods": list(read(0xF2D1, 3)),
            "noise_control": immediate(0xF2C0),
            "noise_length": immediate(0xF2CB),
            "effect_sweeps": {"pulse2": immediate(0xF0E1), "pulse2-alt": immediate(0xF13D)},
        },
    }


def audio_parameters(document: Mapping[str, Any]) -> dict[str, Any]:
    """Validate the renderer's input independently of any original table values."""
    audio = document.get("audio")
    if not isinstance(audio, dict):
        raise AuthoringError("Native preview is missing the extracted audio parameters")
    periods, controls = audio.get("base_periods"), audio.get("pulse_controls")
    if (
        not isinstance(periods, list)
        or len(periods) != 12
        or any(type(value) is not int or not 1 <= value <= 0x7FF for value in periods)
    ):
        raise AuthoringError("Native preview needs twelve 11-bit note periods")
    if (
        not isinstance(controls, dict)
        or set(controls) != {"pulse1", "pulse2"}
        or any(type(value) is not int or not 0 <= value <= 255 for value in controls.values())
    ):
        raise AuthoringError("Native preview needs both pulse control registers")
    reload = audio.get("triangle_linear_reload")
    if type(reload) is not int or not 0 <= reload <= 127:
        raise AuthoringError("Native triangle linear reload is outside the hardware range")
    return audio


def write(snapshot: Path, rom: Path) -> None:
    path = snapshot / RELATIVE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(extract(rom.read_bytes()), indent=2) + "\n", encoding="utf-8", newline="\n")


def load(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise AuthoringError("Re-run Kit studio prepare to extract the local native preview data") from error
    if not isinstance(document, dict) or (
        document.get("schema"),
        document.get("schema_version"),
        document.get("source_sha256"),
    ) != (SCHEMA, SCHEMA_VERSION, ROM_SHA256):
        raise AuthoringError("Native preview identity differs from Nuts & Milk Japan")
    audio_parameters(document)
    return document
