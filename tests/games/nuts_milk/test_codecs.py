"""Synthetic native-format cases; no commercial ROM or extracted data."""

from __future__ import annotations

import copy
import hashlib
import unittest
from unittest.mock import patch

from retrolarium_kit.core.authoring import ResourceSpec
from retrolarium_kit.games.nuts_milk import levels, motion, screens
from retrolarium_kit.platform.nes.resources import NesResourceError


def stage_record() -> bytes:
    # One different cell and 175 empty cells, with an unused high nibble.
    codes = [1] + [12] * 43 + [8]
    stream = bytes(codes[i] | ((codes[i + 1] if i + 1 < len(codes) else 15) << 4) for i in range(0, len(codes), 2))
    header = bytearray([255] * 13)
    header[0], header[7], header[12] = 13 + len(stream), 34, 173
    return bytes(header) + stream


class NativeCodecTests(unittest.TestCase):
    def test_marker_move_preserves_rle_padding_and_inactive_selector_bits(self):
        source = stage_record()
        stage = levels.decode_record(source, 1)
        self.assertEqual(stage["tiles"][-1][-1], 1)
        self.assertEqual(stage["tiles"][0][0], 0)
        markers = copy.deepcopy(stage["markers"])
        markers[0]["cell"] += 1
        encoded = levels._encode_record(
            stage, 1, tuple(map(tuple, stage["tiles"])), markers, stage["selector_reserved"], source
        )
        expected = bytearray(source)
        expected[7] += 1
        self.assertEqual(encoded, bytes(expected))
        self.assertEqual(encoded[-1] >> 4, 15)

    def test_fruit_selector_skips_empty_header_slots(self):
        source = bytearray(stage_record())
        source[7:12] = bytes((255, 12, 255, 24, 255))
        source[12] = 0b10010101
        stage = levels.decode_record(bytes(source), 1)
        self.assertEqual([(m["slot"], m["code"]) for m in stage["markers"]], [(7, 6), (9, 5)])

    def test_deleting_first_fruit_keeps_other_types_in_native_overlay(self):
        source = bytearray(stage_record())
        source[7:12] = bytes((10, 20, 30, 40, 50))
        source[12] = 0b10101101
        stage = levels.decode_record(bytes(source), 1)
        markers = stage["markers"][1:]
        encoded = levels._encode_record(
            stage, 1, tuple(map(tuple, stage["tiles"])), markers, stage["selector_reserved"], bytes(source)
        )
        # Independent native $E9F8/$EA09 overlay: $FF skips ROL completely.
        selector = encoded[12]
        native_types = []
        for position in encoded[7:12]:
            if position != 255:
                native_types.append(5 + (selector >> 7))
                selector = (selector << 1) & 255
        self.assertEqual(native_types, [5, 6, 5, 6])
        self.assertEqual(encoded[7:12], bytes((255, 20, 30, 40, 50)))
        self.assertEqual(encoded[12] & 15, source[12] & 15)
        self.assertEqual(encoded[13:], source[13:])

    def test_level_pool_budget_covers_all_fifty_records(self):
        source = stage_record()
        payload = source * 50
        spec = ResourceSpec(
            "levels",
            "levels",
            levels.CODEC,
            "fixed",
            {"width": 16, "height": 11, "stage_count": 50, "file_offset": 16, "size": len(payload)},
        )
        doc = levels._decode_levels(bytes(16) + payload, spec)
        self.assertEqual(levels._parse_levels(doc, spec)[1], payload)
        doc["stages"][0]["tiles"] = [[(x + y) % 4 for x in range(16)] for y in range(11)]
        with self.assertRaisesRegex(NesResourceError, "exceeding the fixed"):
            levels._parse_levels(doc, spec)

    def test_screen_edit_retains_packet_addresses_and_length(self):
        packet = bytes((0, 32, 49, 50, 0, 255, 255))
        spec = ResourceSpec("title-screen", "screens", screens.CODEC, "fixed", {"file_offset": 16, "size": len(packet)})
        doc = {
            "id": "title-screen",
            "kind": "screens",
            "codec": screens.CODEC,
            "screen_id": "title",
            "label": "Title and menu",
            "commands": screens.decode_list(packet),
            "source_list": list(packet),
        }
        doc["commands"][0]["values"][0] = 51
        spans = screens.parse(doc, spec)[2]
        self.assertEqual(spans[0].offset, 16)
        self.assertEqual(spans[0].replacement, bytes((0, 32, 51, 50, 0, 255, 255)))

    def test_motion_edit_balances_each_phase_and_changes_only_owned_bytes(self):
        source = bytes(48)
        spec = ResourceSpec(
            "actor-motion", "animations", motion.CODEC, "fixed", {"file_offset": motion.OWNER_FILE_OFFSET, "size": 48}
        )
        with patch.object(motion, "SOURCE_SHA256", hashlib.sha256(source).hexdigest()):
            doc = motion._decode(bytes(motion.OWNER_FILE_OFFSET) + source, spec)
            doc["deltas"][0:2] = [1, -1]
            span = motion._parse(doc, spec)[2][0]
            self.assertEqual(span.offset, motion.OWNER_FILE_OFFSET)
            self.assertEqual(span.replacement, bytes((1, 255)) + bytes(46))
            doc["deltas"][1] = 0
            with self.assertRaisesRegex(NesResourceError, "zero net displacement"):
                motion._parse(doc, spec)


if __name__ == "__main__":
    unittest.main()
