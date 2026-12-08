"""Exercise the normal source update workflow with synthetic documents."""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from retrolarium_kit.core import source_snapshot
from retrolarium_kit.games.nuts_milk import content
from retrolarium_kit.studio import repository, source_games


class SourceRefreshTests(unittest.TestCase):
    source_folder = "generated"

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.source, self.project, self.original = root / "source", root / "project", root / "original"
        for folder in (self.source_folder, "assets", "config"):
            (self.source / folder).mkdir(parents=True)
        self.asm_relative = f"{self.source_folder}/main.asm"
        self.asm = self.source / self.asm_relative
        self.asm.write_text("; first annotation\n")
        self.rom = root / "synthetic.nes"
        self.rom.write_bytes(bytes(32))
        manifest = {
            "schema": "retrolarium.assets",
            "schema_version": 1,
            "images": [
                {
                    "id": "jp",
                    "file": "synthetic.nes",
                    "size": 32,
                    "sha1": hashlib.sha1(self.rom.read_bytes()).hexdigest(),
                }
            ],
            "assets": [
                {
                    "path": "header.bin",
                    "image": "jp",
                    "offset": 0,
                    "size": 16,
                    "sha1": hashlib.sha1(bytes(16)).hexdigest(),
                }
            ],
            "output": "generated",
        }
        (self.source / content.MANIFEST).write_text(json.dumps(manifest))
        self.exported_value = 1
        self.preview_patch = patch.object(
            content.preview_data,
            "extract",
            return_value={"fixture": "synthetic preview", "schema_version": content.preview_data.SCHEMA_VERSION},
        )
        self.preview_patch.start()
        self.addCleanup(self.preview_patch.stop)

        def exporter(snapshot):
            def export():
                path = snapshot / content.DOCUMENT
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps({"value": self.exported_value}))

            return export

        # Native codecs have their own cases; here the real snapshot engine
        # transports edits while a small exporter models its resource baseline.
        self.export_patch = patch.object(content, "_export", side_effect=exporter)
        self.export_patch.start()
        self.addCleanup(self.export_patch.stop)
        self.validate_patch = patch.object(content, "_validate_snapshot", side_effect=source_snapshot.verify)
        self.validate_patch.start()
        self.addCleanup(self.validate_patch.stop)
        content.import_source(self.source, self.rom, self.project, "jp", content.ROM_NAME)
        self.snapshot = self.project / content.SOURCE_DIRECTORY
        dest = self.original / content.DOCUMENT
        dest.parent.mkdir(parents=True)
        shutil.copy2(self.snapshot / content.DOCUMENT, dest)

    def test_current_source_does_not_replace_project(self):
        self.assertIsNone(content.refresh_source(self.source, self.project, self.original))

    def test_older_snapshot_gains_native_data_without_losing_saved_edits(self):
        record_path = self.snapshot / source_snapshot.RECORD
        record = json.loads(record_path.read_text())
        record["files"].pop(content.preview_data.RELATIVE_PATH)
        record_path.write_text(json.dumps(record))
        (self.snapshot / content.preview_data.RELATIVE_PATH).unlink()
        (self.snapshot / content.DOCUMENT).write_text('{"value": 2}')
        self.assertEqual(content.refresh_source(self.source, self.project, self.original), [content.DOCUMENT])
        self.assertEqual(json.loads((self.snapshot / content.DOCUMENT).read_text()), {"value": 2})
        self.assertIn(content.preview_data.RELATIVE_PATH, source_snapshot.verify(self.snapshot)["files"])

    def test_deleted_source_file_refreshes_without_losing_edits(self):
        obsolete = self.source / "config/obsolete.json"
        obsolete.write_text("{}")
        content.refresh_source(self.source, self.project, self.original)
        self.assertTrue((self.snapshot / "config/obsolete.json").is_file())
        (self.snapshot / content.DOCUMENT).write_text('{"value": 2}')
        obsolete.unlink()
        self.assertEqual(content.refresh_source(self.source, self.project, self.original), [content.DOCUMENT])
        self.assertFalse((self.snapshot / "config/obsolete.json").exists())
        self.assertEqual(json.loads((self.snapshot / content.DOCUMENT).read_text()), {"value": 2})
        self.assertTrue(source_snapshot.current(self.snapshot, self.source, (self.source_folder, "assets", "config")))

    def test_legacy_inventory_refreshes_once_and_preserves_edits(self):
        record_path = self.snapshot / source_snapshot.RECORD
        record = json.loads(record_path.read_text())
        record.pop("source_files")
        record_path.write_text(json.dumps(record))
        (self.snapshot / content.DOCUMENT).write_text('{"value": 2}')
        self.assertEqual(content.refresh_source(self.source, self.project, self.original), [content.DOCUMENT])
        self.assertEqual(json.loads((self.snapshot / content.DOCUMENT).read_text()), {"value": 2})
        self.assertIsNone(content.refresh_source(self.source, self.project, self.original))

    def test_annotation_update_preserves_saved_resource_edit(self):
        (self.snapshot / content.DOCUMENT).write_text('{"value": 2}')
        self.asm.write_text("; reviewed annotation\n")
        self.assertEqual(content.refresh_source(self.source, self.project, self.original), [content.DOCUMENT])
        self.assertEqual((self.snapshot / self.asm_relative).read_text(), "; reviewed annotation\n")
        self.assertEqual(json.loads((self.snapshot / content.DOCUMENT).read_text()), {"value": 2})
        self.assertEqual(json.loads((self.original / content.DOCUMENT).read_text()), {"value": 1})
        source_snapshot.verify(self.snapshot)

    def test_prepare_recovers_edits_after_both_swap_and_rollback_fail(self):
        workspace = self.source / ".retrolarium/jp"
        workspace.parent.mkdir()
        self.project.rename(workspace)
        self.project = workspace
        self.snapshot = workspace / content.SOURCE_DIRECTORY
        (self.snapshot / content.DOCUMENT).write_text('{"value": 2}')
        self.asm.write_text("; source update A\n")
        move = source_snapshot.rename
        calls = []

        def fail_swap_and_rollback(source, target):
            calls.append((source, target))
            if len(calls) in (3, 4):
                raise PermissionError("synthetic unavailable file")
            move(source, target)

        with patch.object(source_snapshot, "rename", side_effect=fail_swap_and_rollback):
            with self.assertRaises((content.NutsMilkContentError, OSError)):
                content.refresh_source(self.source, self.project, self.original)
        backup = self.snapshot.with_name(self.snapshot.name + ".before-refresh")
        self.assertFalse(self.snapshot.exists())
        self.assertEqual(json.loads((backup / content.DOCUMENT).read_text()), {"value": 2})
        revision = repository.Revision("jp", "Synthetic Japan", "synthetic.nes", "0" * 64)
        descriptor = repository.GameDescriptor(
            self.source / "synthetic.rlj",
            self.source,
            "synthetic",
            "Synthetic",
            "nes",
            content.PROFILE,
            (revision,),
            None,
            {},
            "source",
        )
        created = repository._prepare_source(
            descriptor, revision, self.rom, self.original, source_games.source_game(content.PROFILE)
        )
        self.assertEqual(json.loads((self.snapshot / content.DOCUMENT).read_text()), {"value": 2})
        self.assertEqual(created, [])
        self.asm.write_text("; source update B\n")
        content.refresh_source(self.source, self.project, self.original)
        self.assertEqual(json.loads((self.snapshot / content.DOCUMENT).read_text()), {"value": 2})
        self.assertEqual(json.loads((backup / content.DOCUMENT).read_text()), {"value": 2})
        source_snapshot.verify(self.snapshot)

    def test_source_directory_migration_preserves_saved_resource_edit(self):
        (self.snapshot / content.DOCUMENT).write_text('{"value": 2}')
        other_folder = "src" if self.source_folder == "generated" else "generated"
        destination = self.source / other_folder / "main.asm"
        destination.parent.mkdir(exist_ok=True)
        self.asm.rename(destination)
        self.assertEqual(content.refresh_source(self.source, self.project, self.original), [content.DOCUMENT])
        self.assertEqual((self.snapshot / other_folder / "main.asm").read_text(), "; first annotation\n")
        self.assertFalse((self.snapshot / self.asm_relative).exists())
        self.assertEqual(json.loads((self.snapshot / content.DOCUMENT).read_text()), {"value": 2})
        self.assertEqual(json.loads((self.original / content.DOCUMENT).read_text()), {"value": 1})
        source_snapshot.verify(self.snapshot)

    def test_new_metatiles_preserve_existing_edit_and_extend_the_original_baseline(self):
        old = {"game": "synthetic", "resources": [{"id": "graphics", "value": 1}]}
        edited = {"game": "synthetic", "resources": [{"id": "graphics", "value": 2}]}
        new = {"game": "synthetic", "resources": [old["resources"][0], {"id": "terrain-metatiles", "value": 3}]}
        (self.original / content.DOCUMENT).write_text(json.dumps(old))
        (self.snapshot / content.DOCUMENT).write_text(json.dumps(edited))

        def exporter(snapshot):
            def export():
                path = snapshot / content.DOCUMENT
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps(new))

            return export

        content._export.side_effect = exporter
        self.asm.write_text("; new source profile resource\n")
        self.assertEqual(content.refresh_source(self.source, self.project, self.original), [content.DOCUMENT])
        actual = json.loads((self.snapshot / content.DOCUMENT).read_text())
        self.assertEqual(actual["resources"], [edited["resources"][0], new["resources"][1]])
        self.assertEqual(json.loads((self.original / content.DOCUMENT).read_text()), new)

    def test_preview_version_update_preserves_saved_resource_edit(self):
        preview = self.snapshot / content.preview_data.RELATIVE_PATH
        preview.write_text(json.dumps({"schema_version": content.preview_data.SCHEMA_VERSION - 1}))
        record_path = self.snapshot / source_snapshot.RECORD
        record = json.loads(record_path.read_text())
        record["files"][content.preview_data.RELATIVE_PATH] = source_snapshot.sha256_file(preview)
        record_path.write_text(json.dumps(record))
        (self.snapshot / content.DOCUMENT).write_text('{"value": 2}')
        self.assertEqual(content.refresh_source(self.source, self.project, self.original), [content.DOCUMENT])
        self.assertEqual(json.loads((self.snapshot / content.DOCUMENT).read_text()), {"value": 2})
        self.assertEqual(json.loads(preview.read_text())["schema_version"], content.preview_data.SCHEMA_VERSION)
        source_snapshot.verify(self.snapshot)

    def test_changed_baseline_keeps_older_project_and_its_edit(self):
        (self.snapshot / content.DOCUMENT).write_text('{"value": 2}')
        self.asm.write_text("; incompatible source update\n")
        self.exported_value = 3
        with self.assertRaisesRegex(content.NutsMilkContentError, "keeps its older source"):
            content.refresh_source(self.source, self.project, self.original)
        self.assertEqual((self.snapshot / self.asm_relative).read_text(), "; first annotation\n")
        self.assertEqual(json.loads((self.snapshot / content.DOCUMENT).read_text()), {"value": 2})
        source_snapshot.verify(self.snapshot)


class MaintainedLayoutRefreshTests(SourceRefreshTests):
    source_folder = "src"


if __name__ == "__main__":
    unittest.main()
