"""Synthetic functional checks for interrupted source refreshes."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import helpers  # noqa: F401
from retrolarium_kit.core import source_snapshot


class SnapshotRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.snapshot = self.root / "snapshot"
        self.fresh = self.root / "fresh"
        self.backup = self.root / "snapshot.before-refresh"
        for path, value in ((self.snapshot, "edited"), (self.fresh, "new source")):
            path.mkdir()
            (path / "document.txt").write_text(value)

    def test_a_previous_backup_survives_the_next_successful_refresh(self):
        self.backup.mkdir()
        (self.backup / "document.txt").write_text("earlier edit")
        source_snapshot.replace(self.snapshot, self.fresh)
        archived = list(self.root.glob("snapshot.before-refresh-*"))
        self.assertEqual(len(archived), 1)
        self.assertEqual((archived[0] / "document.txt").read_text(), "earlier edit")
        self.assertEqual((self.backup / "document.txt").read_text(), "edited")
        self.assertEqual((self.snapshot / "document.txt").read_text(), "new source")

    def test_identical_refresh_does_not_create_or_rotate_backups(self):
        (self.fresh / "document.txt").write_text("edited")
        self.backup.mkdir()
        (self.backup / "document.txt").write_text("earlier edit")
        old_archive = self.root / "snapshot.before-refresh-existing"
        old_archive.mkdir()
        (old_archive / "document.txt").write_text("oldest edit")
        for _ in range(2):
            source_snapshot.replace(self.snapshot, self.fresh)
        self.assertEqual((self.snapshot / "document.txt").read_text(), "edited")
        self.assertEqual((self.backup / "document.txt").read_text(), "earlier edit")
        self.assertEqual(list(self.root.glob("snapshot.before-refresh-*")), [old_archive])
        self.assertEqual((old_archive / "document.txt").read_text(), "oldest edit")

    def test_changed_refresh_then_identical_refresh_keeps_one_backup(self):
        source_snapshot.replace(self.snapshot, self.fresh)
        self.fresh.mkdir()
        (self.fresh / "document.txt").write_text("new source")
        source_snapshot.replace(self.snapshot, self.fresh)
        self.assertEqual((self.backup / "document.txt").read_text(), "edited")
        self.assertEqual(list(self.root.glob("snapshot.before-refresh-*")), [])

    def test_failed_install_restores_the_original_snapshot(self):
        move = source_snapshot.rename

        def fail_fresh(source, target):
            if source == self.fresh:
                raise PermissionError("synthetic unavailable file")
            move(source, target)

        with self.assertRaises(PermissionError):
            source_snapshot.replace(self.snapshot, self.fresh, move=fail_fresh)
        self.assertEqual((self.snapshot / "document.txt").read_text(), "edited")

    def test_failed_recovery_keeps_the_only_copy_and_names_it(self):
        self.snapshot.rename(self.backup)
        with patch.object(source_snapshot, "rename", side_effect=PermissionError("synthetic unavailable file")):
            with self.assertRaisesRegex(source_snapshot.SnapshotError, "saved edits remain") as raised:
                source_snapshot.recover(self.snapshot)
        self.assertIn(str(self.backup), str(raised.exception))
        self.assertEqual((self.backup / "document.txt").read_text(), "edited")
        self.assertFalse(self.snapshot.exists())
        self.assertTrue(source_snapshot.recover(self.snapshot))
        self.assertEqual((self.snapshot / "document.txt").read_text(), "edited")

    def test_create_refuses_a_clean_replacement_while_recovery_is_pending(self):
        self.snapshot.rename(self.backup)
        with self.assertRaisesRegex(source_snapshot.SnapshotError, "studio prepare"):
            source_snapshot.create(
                self.root / "source",
                self.root / "synthetic-input",
                self.snapshot,
                folders=("src",),
                revision="synthetic",
                rom_name="synthetic-input",
                cut=lambda *_: [],
                export=lambda _: self.fail("must not create a replacement"),
            )
        self.assertEqual((self.backup / "document.txt").read_text(), "edited")
        self.assertFalse(self.snapshot.exists())
