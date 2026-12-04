"""Synthetic native data extraction; no original game tables in fixtures."""

from __future__ import annotations

import hashlib
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from retrolarium_kit.games.nuts_milk import preview_data


def synthetic_image() -> bytes:
    image = bytearray(24592)

    def put(cpu, values):
        at = 16 + cpu - 0xC000
        image[at : at + len(values)] = bytes(values)

    for i in range(10):
        put(0xE8F5 + i * 8, [80 + i * 4 + j for j in range(4)] + [i % 4, 0, 0, 0])
    put(0xF362, struct.pack("<12H", *(800 + 31 * i for i in range(12))))
    for cpu, size in ((0xE51E, 38), (0xE4DA, 68)):
        packet = bytes((0, 32, 99, 0, 255, 255))
        put(cpu, packet + bytes(size - len(packet)))
    operands = {
        0xECC0: (0xA2, 32),
        0xECC2: (0xA9, 17),
        0xECCA: (0xA2, 16),
        0xECCC: (0xA9, 34),
        0xECD4: (0xA2, 16),
        0xECD6: (0xA9, 51),
        0xEC98: (0xA2, 4),
        0xEC9D: (0xA9, 12),
        0xECA2: (0xA9, 13),
        0xECAC: (0xA2, 9),
        0xECB1: (0xA9, 14),
        0xC9EE: (0xA9, 0),
        0xCA50: (0xE0, 6),
        0xCA54: (0xA2, 0),
        0xE430: (0xA9, 61),
        0xE43A: (0xA9, 62),
        0xE424: (0xA9, 35),
        0xE429: (0xA2, 64),
        0xEF5E: (0xA9, 77),
        0xEF88: (0xA9, 255),
        0xF2F7: (0xA9, 0x9A),
        0xF301: (0xA9, 0x97),
        0xF30B: (0xA9, 48),
    }
    for cpu, instruction in operands.items():
        put(cpu, instruction)
    put(0xCA56, (0xE8, 0xE8))
    return bytes(image)


class PreviewDataTests(unittest.TestCase):
    def test_extracts_periods_descriptors_packets_and_runtime_operands(self):
        image = synthetic_image()
        with patch.object(preview_data, "ROM_SHA256", hashlib.sha256(image).hexdigest()):
            data = preview_data.extract(image)
        self.assertEqual(data["audio"]["base_periods"], [800 + 31 * i for i in range(12)])
        self.assertEqual(data["terrain"][0], {"tiles": [80, 81, 82, 83], "palette": 0})
        self.assertEqual(data["sprites"][0], {"tiles": [100, 101, 102, 103], "palette": 1})
        self.assertEqual(data["overlays"]["zero"], [{"address": 8192, "values": [99]}])
        self.assertEqual(data["title_attributes"], [17] * 32 + [34] * 16 + [51] * 16)
        self.assertEqual(data["water_tiles"], [61, 62])
        self.assertEqual(data["motion_tile_phases"], [2, 4, 6])
        self.assertEqual(data["blank_tile"], 77)

    def test_prepared_metadata_roundtrip_retains_source_identity(self):
        image = synthetic_image()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rom = root / "synthetic.nes"
            rom.write_bytes(image)
            with patch.object(preview_data, "ROM_SHA256", hashlib.sha256(image).hexdigest()):
                preview_data.write(root, rom)
                path = root / preview_data.RELATIVE_PATH
                data = preview_data.load(path)
                self.assertEqual(data, json.loads(path.read_text()))
                self.assertEqual(data["source_sha256"], hashlib.sha256(image).hexdigest())


if __name__ == "__main__":
    unittest.main()
