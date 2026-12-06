"""Synthetic sparse terrain descriptor writes, without ROM data."""

import copy
import unittest
from retrolarium_kit.core.authoring import ResourceSpec
from retrolarium_kit.games.nuts_milk import metatiles


class MetatileTests(unittest.TestCase):
    def fixture(self):
        spec = ResourceSpec(
            "terrain-metatiles", "metatile-set", metatiles.CODEC, "fixed", {"file_offset": metatiles.OFFSET, "size": 32}
        )
        image = bytearray([0xA7] * (metatiles.OFFSET + 48))
        for i in range(4):
            at = metatiles.OFFSET + i * 8
            image[at : at + 5] = bytes([80 + i, 90 + i, 100 + i, 110 + i, i * 0x55])
        return spec, image

    def test_exact_roundtrip_keeps_padding_and_following_actor_descriptors(self):
        spec, image = self.fixture()
        data = metatiles._decode(image, spec)
        _, _, spans = metatiles._parse(data, spec)
        output = image.copy()
        for span in spans:
            output[span.offset : span.offset + len(span.replacement)] = span.replacement
        self.assertEqual(output, image)

    def test_chr_and_palette_edit_write_only_the_selected_descriptor(self):
        spec, image = self.fixture()
        data = copy.deepcopy(metatiles._decode(image, spec))
        data["records"][1]["tiles"][2] = 33
        data["records"][1]["palette"] = 3
        _, _, spans = metatiles._parse(data, spec)
        output = image.copy()
        for span in spans:
            output[span.offset : span.offset + len(span.replacement)] = span.replacement
        self.assertEqual(
            [i for i, (a, b) in enumerate(zip(image, output)) if a != b], [metatiles.OFFSET + 10, metatiles.OFFSET + 12]
        )
        self.assertEqual(output[metatiles.OFFSET + 12], 0xFF)
