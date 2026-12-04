"""Read private rendering/audio tables when preparing a Japan source project.

Only native addresses, layout rules and hardware opcodes live here. Extracted
values belong to the local snapshot, never to the Kit/Studio source tree.
"""

from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path
from typing import Any, Mapping

from retrolarium_kit.core.authoring import AuthoringError
from retrolarium_kit.games.nuts_milk.screens import decode_list

RELATIVE_PATH = "generated/assets/native-preview.json"
SCHEMA = "retrolarium.nuts-milk-native-preview"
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
    return {
        "schema": SCHEMA,
        "schema_version": 1,
        "source_sha256": hashlib.sha256(image).hexdigest(),
        "terrain": [descriptor(0xE8F5 + code * 8) for code in range(4)],
        "sprites": [descriptor(0xE91D + slot * 8) for slot in range(5)],
        "overlays": {"zero": decode_list(read(0xE51E, 38)), "nonzero": decode_list(read(0xE4DA, 68))},
        "water_tiles": [immediate(0xE430), immediate(0xE43A)],
        "water_address": (immediate(0xE424) << 8) | immediate(0xE429, 0xA2),
        "blank_tile": immediate(0xEF5E),
        "scroll_offset": (-immediate(0xEF88)) & 7,
        "title_attributes": title_attributes,
        "title_colors": title_colors,
        "motion_tile_phases": phases,
        "audio": {
            "base_periods": list(struct.unpack("<12H", read(0xF362, 24))),
            "pulse_controls": {"pulse1": immediate(0xF2F7), "pulse2": immediate(0xF301)},
            "triangle_linear_reload": immediate(0xF30B) & 0x7F,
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
    ) != (SCHEMA, 1, ROM_SHA256):
        raise AuthoringError("Native preview identity differs from Nuts & Milk Japan")
    audio_parameters(document)
    return document
