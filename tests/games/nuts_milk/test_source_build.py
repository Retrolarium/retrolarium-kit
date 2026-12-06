"""Independent source and document edits use the same fixed native layout."""

import unittest

from retrolarium_kit.games.nuts_milk.content import NutsMilkContentError, _merge_resource_edits


class SourceBuildTests(unittest.TestCase):
    def setUp(self):
        self.original = bytes(32)

    def test_code_and_document_edits_both_survive(self):
        code = bytearray(self.original)
        document = bytearray(self.original)
        code[20] = 3
        document[24] = 2
        actual = _merge_resource_edits(bytes(code), self.original, bytes(document))
        self.assertEqual(actual, bytes(20) + b"\x03" + bytes(3) + b"\x02" + bytes(7))

    def test_unchanged_document_preserves_assembly(self):
        code = self.original[:20] + b"\x03" + self.original[21:]
        self.assertEqual(_merge_resource_edits(code, self.original, self.original), code)

    def test_identical_overlapping_edits_are_compatible(self):
        edited = self.original[:20] + b"\x03" + self.original[21:]
        self.assertEqual(_merge_resource_edits(edited, self.original, edited), edited)

    def test_different_overlapping_edits_report_the_offset(self):
        code = self.original[:20] + b"\x03" + self.original[21:]
        document = self.original[:20] + b"\x02" + self.original[21:]
        with self.assertRaisesRegex(NutsMilkContentError, "conflict at file offset 0x14"):
            _merge_resource_edits(code, self.original, document)

    def test_native_size_and_header_remain_fixed(self):
        with self.assertRaisesRegex(NutsMilkContentError, "image size"):
            _merge_resource_edits(self.original + b"\x00", self.original, self.original)
        with self.assertRaisesRegex(NutsMilkContentError, "iNES header"):
            _merge_resource_edits(b"\x01" + self.original[1:], self.original, self.original)


if __name__ == "__main__":
    unittest.main()
