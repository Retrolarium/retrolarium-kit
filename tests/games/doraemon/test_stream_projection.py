"""Repacking must preserve every runtime orientation."""

import unittest
from retrolarium_kit.games.doraemon.world2 import streams as s
from retrolarium_kit.games.doraemon.world2.projection import project_screen


class StreamProjectionTests(unittest.TestCase):
    def test_edit_preserves_untouched_vertical_screen(self):
        region = bytearray(i % 127 for i in range(480))
        region[15:20] = bytes([5, 5, 5, 6, 7])
        pointer = lambda offset: (s.REGION_ADDRESS + offset).to_bytes(2, "little")
        payload = pointer(240) + pointer(0) * 118 + bytes(region).ljust(s.REGION_SIZE, b"\0")
        value = {"raw_hex": payload.hex(), "screens": s._decode_payload(payload)}
        self.assertEqual(payload, s.encode_screens(value))
        value["screens"][0][0][0] = 42
        rebuilt = s.encode_screens(value)
        result = {"raw_hex": rebuilt.hex(), "screens": s._decode_payload(rebuilt)}
        for direction in range(4):
            self.assertEqual(project_screen(value, 1, direction).cells, project_screen(result, 1, direction).cells)
