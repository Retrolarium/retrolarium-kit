"""Synthetic input rejection regressions; run with the GitHub Python suite."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import helpers  # noqa: F401
from retrolarium_kit.core import source_snapshot
from retrolarium_kit.games.nuts_milk import content


class SnapshotInputValidationTests(unittest.TestCase):
    def test_create_checks_the_rom_name_before_copying(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(source_snapshot.shutil, "copy2") as copy:
                with self.assertRaises(source_snapshot.SnapshotError):
                    source_snapshot.create(
                        root,
                        root / "input",
                        root / "snapshot",
                        folders=("src",),
                        revision="synthetic",
                        rom_name="../outside",
                        cut=lambda *_: [],
                        export=lambda _: None,
                    )
                copy.assert_not_called()

    def test_record_errors_are_reported_as_snapshot_errors(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for value in (
                [],
                {},
                {
                    "schema": source_snapshot.SCHEMA,
                    "schema_version": 1,
                    "files": {},
                    "rom": "../outside",
                    "revision": "synthetic",
                },
            ):
                with self.subTest(value=value):
                    (root / source_snapshot.RECORD).write_text(json.dumps(value))
                    with self.assertRaises(source_snapshot.SnapshotError):
                        source_snapshot.load_record(root)

    def test_invalid_resource_entries_have_a_domain_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            paths = [Path(temporary) / name for name in ("mine.json", "old.json", "new.json")]
            for path in paths:
                path.write_text(json.dumps({"resources": [None]}))
            with self.assertRaises(content.NutsMilkContentError):
                content._merge_added_metatiles(*paths)
