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
    for cpu, size in ((0xE51E, 38), (0xE4DA, 68), (0xE486, 71)):
        packet = bytes((0, 32, 99, 0, 255, 255))
        put(cpu, packet + bytes(size - len(packet)))
    operands = {
        0xC790: (0x09, 40),
        0xC24B: (0xA9, 3),
        0xE544: (0xA2, 12),
        0xE546: (0xA0, 5),
        0xE553: (0xA2, 18),
        0xE555: (0xA0, 5),
        0xE55E: (0xA2, 25),
        0xE560: (0xA0, 5),
        0xE56D: (0xA2, 14),
        0xE56F: (0xA0, 15),
        0xD549: (0xA9, 65),
        0xD1E4: (0xA9, 67),
        0xCDBE: (0xA2, 100),
        0xCDAA: (0xA9, 70),
        0xCD58: (0xA9, 128),
        0xCD5D: (0xA9, 34),
        0xC3D1: (0xA9, 136),
        0xDD8B: (0x29, 6),
        0xCF81: (0x69, 1),
        0xCF83: (0x29, 0xF3),
        0xF2C0: (0xA9, 11),
        0xF2CB: (0xA9, 48),
        0xF0E1: (0xA9, 0x9B),
        0xF13D: (0xA9, 0xA2),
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
    put(0xCEE0, (0x80, 0x90, 0x80, 0x90))
    put(0xCEE4, (1, 2, 1, 2))
    return bytes(image)


class PreviewDataTests(unittest.TestCase):
    def test_extracts_periods_descriptors_packets_and_runtime_operands(self):
        image = synthetic_image()
        with (
            patch.object(preview_data, "ROM_SHA256", hashlib.sha256(image).hexdigest()),
            patch("retrolarium_kit.games.nuts_milk.music.ALL_TRACKS", ()),
        ):
            data = preview_data.extract(image)
        self.assertEqual(data["audio"]["base_periods"], [800 + 31 * i for i in range(12)])
        self.assertEqual(data["terrain"][0], {"tiles": [80, 81, 82, 83], "palette": 0})
        self.assertEqual(data["sprites"][0], {"tiles": [100, 101, 102, 103], "palette": 1})
        self.assertEqual(data["overlays"]["zero"], [{"address": 8192, "values": [99]}])
        self.assertEqual(data["title_attributes"], [17] * 32 + [34] * 16 + [51] * 16)
        self.assertEqual(data["water_tiles"], [61, 62])
        self.assertEqual(data["motion_tile_phases"], [2, 4, 6])
        self.assertEqual(data["blank_tile"], 77)
        hazards = [v for v in data["animations"] if v["id"].startswith("spinning-hazard-")]
        self.assertEqual([v["bases"] for v in hazards], [[0x80, 0x81, 0x82, 0x83], [0x90, 0x91, 0x92, 0x93]])
        self.assertEqual([v["palette"] for v in hazards], [1, 2])
        self.assertTrue(all(v["width_tiles"] == v["height_tiles"] == 1 for v in hazards))

    def test_prepared_metadata_roundtrip_retains_source_identity(self):
        image = synthetic_image()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rom = root / "synthetic.nes"
            rom.write_bytes(image)
            with (
                patch.object(preview_data, "ROM_SHA256", hashlib.sha256(image).hexdigest()),
                patch("retrolarium_kit.games.nuts_milk.music.ALL_TRACKS", ()),
            ):
                preview_data.write(root, rom)
                path = root / preview_data.RELATIVE_PATH
                data = preview_data.load(path)
                self.assertEqual(data, json.loads(path.read_text()))
                self.assertEqual(data["source_sha256"], hashlib.sha256(image).hexdigest())


if __name__ == "__main__":
    unittest.main()
