"""Independent source and document edits use the same fixed native layout."""

import unittest
import json
from pathlib import Path
import tempfile
from unittest.mock import patch

from retrolarium_kit.games.nuts_milk import content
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


class NativeLayoutTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.snapshot = Path(temporary.name) / content.SOURCE_DIRECTORY
        for name in ("config", "src/revisions", "build"):
            (self.snapshot / name).mkdir(parents=True, exist_ok=True)
        (self.snapshot / "src/main.asm").write_text("SyntheticTable:\n    .byte $00\n")
        (self.snapshot / "src/revisions/jp.asm").write_text('; synthetic fixture\n.include "../main.asm"\n')
        spec = {
            "revisions": {"jp": {"engine": "synthetic", "dbg": "must-not-use-stale.dbg", "offsets": "image"}},
            "engines": {
                "synthetic": [{"name": "patterns", "resource": "graphics", "label": "SyntheticTable", "size": 1}]
            },
        }
        profile = {
            "revisions": [{"id": "jp"}],
            "resources": [{"id": "graphics", "parameters": {"file_offset": 18, "size": 1}}],
        }
        (self.snapshot / "config/profile_tables.json").write_text(json.dumps(spec))
        (self.snapshot / "config/game_profile.json").write_text(json.dumps(profile))
        self.debug = self.snapshot / "build/source-base.dbg"

    def write_debug(self, offset):
        self.debug.write_text(
            'file\tid=0,name="src/main.asm"\n'
            "seg\tid=0,start=0x8000,size=0x10,ooffs=16\n"
            f"span\tid=0,seg=0,start={offset},size=1\n"
            "line\tid=0,file=0,line=1\n"
            "line\tid=1,file=0,line=2,span=0\n"
            f'sym\tname="SyntheticTable",type=lab,val=0x{0x8000 + offset:X},def=0\n'
        )

    def test_generated_assembly_paths_are_relative_to_assembler(self):
        self.write_debug(2)
        generated = self.snapshot / "generated"
        (generated / "build").mkdir(parents=True)
        (generated / "main.asm").write_bytes((self.snapshot / "src/main.asm").read_bytes())
        dbg = generated / "build/source-base.dbg"
        dbg.write_bytes(self.debug.read_bytes().replace(b"src/main.asm", b"main.asm"))
        content._check_native_layout(self.snapshot, "jp", dbg)

    def test_native_layout_uses_the_current_build_debug_file(self):
        self.write_debug(2)
        content._check_native_layout(self.snapshot, "jp", self.debug)

    def test_shifted_source_is_refused_before_any_document_patch_is_written(self):
        self.write_debug(3)
        original = bytes(32)
        edited = bytearray(original)
        edited[18] = 7
        # A value-only merge accepts the stale offset because both cells are zero.
        self.assertEqual(7, _merge_resource_edits(original, original, bytes(edited))[18])

        def assemble(_operation, _directory, output, _suite):
            output.write_bytes(original)

        with (
            patch.object(content.source_snapshot, "verify", return_value={"revision": "jp"}),
            patch.object(content, "_validate_actor_configuration_document"),
            patch.object(content, "materialize_build_toolchain"),
            patch.object(content, "_ca65_build", side_effect=assemble),
            patch.object(content, "_merge_resource_edits") as merge,
            patch.object(content, "atomic_write") as write,
        ):
            with self.assertRaisesRegex(NutsMilkContentError, "native resource layout changed"):
                content.build(self.snapshot.parent)
        merge.assert_not_called()
        write.assert_not_called()

    def add_record_table(self, bind):
        profile_path = self.snapshot / "config/game_profile.json"
        profile = json.loads(profile_path.read_text())
        profile["resources"].append(
            {
                "id": "settings",
                "codec": "nes.record-table.v1",
                "parameters": {
                    "records": 2,
                    "tables": [{"file_offset": 20, "fields": [{"name": "first"}, {"name": "second"}]}],
                },
            }
        )
        profile_path.write_text(json.dumps(profile))
        if bind:
            path = self.snapshot / "config/profile_tables.json"
            spec = json.loads(path.read_text())
            spec["engines"]["synthetic"].append(
                {"name": "settings", "resource": "settings", "table": 0, "label": "SyntheticSettings", "size": 4}
            )
            path.write_text(json.dumps(spec))
        with (self.snapshot / "src/main.asm").open("a") as source:
            source.write("SyntheticSettings:\n    .byte $00, $00, $00, $00\n")

    def settings_debug(self, offset):
        self.write_debug(2)
        with self.debug.open("a") as stream:
            stream.write(
                f"span\tid=1,seg=0,start={offset},size=4\n"
                "line\tid=2,file=0,line=3\n"
                "line\tid=3,file=0,line=4,span=1\n"
                f'sym\tname="SyntheticSettings",type=lab,val=0x{0x8000 + offset:X},def=2\n'
            )

    def test_every_editable_record_table_needs_a_native_binding(self):
        self.add_record_table(bind=False)
        self.settings_debug(4)
        with self.assertRaisesRegex(NutsMilkContentError, "omits editable spans: settings table 0"):
            content._check_native_layout(self.snapshot, "jp", self.debug)

    def test_record_table_uses_the_fresh_symbol_and_its_full_width(self):
        self.add_record_table(bind=True)
        self.settings_debug(4)
        content._check_native_layout(self.snapshot, "jp", self.debug)
        self.settings_debug(5)
        with self.assertRaisesRegex(NutsMilkContentError, "native resource layout changed"):
            content._check_native_layout(self.snapshot, "jp", self.debug)

    def test_an_empty_engine_cannot_silently_disable_the_layout_check(self):
        path = self.snapshot / "config/profile_tables.json"
        spec = json.loads(path.read_text())
        spec["engines"]["synthetic"] = []
        path.write_text(json.dumps(spec))
        self.write_debug(2)
        with self.assertRaisesRegex(NutsMilkContentError, "omits editable spans"):
            content._check_native_layout(self.snapshot, "jp", self.debug)

    def test_missing_layout_contract_is_an_explicit_failure(self):
        (self.snapshot / "config/profile_tables.json").unlink()
        with self.assertRaisesRegex(NutsMilkContentError, "cannot verify the fixed native resource layout"):
            content._check_native_layout(self.snapshot, "jp", self.debug)


if __name__ == "__main__":
    unittest.main()
