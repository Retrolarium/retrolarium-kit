from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from retrolarium_kit.games.flicky.workspace import build, graphics
from retrolarium_kit.games.flicky.workspace.content import FlickyWorkspaceError


class GraphicsTests(unittest.TestCase):
    def test_fonts_fill_their_slots_exactly(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, kind, path, size in graphics.ASSETS:
                if kind != "tiles_1bpp":
                    continue
                with self.subTest(name=name):
                    (root / path).parent.mkdir(parents=True, exist_ok=True)
                    (root / path).write_bytes(bytes(size))
                    asset = dict(id=name, kind=kind, capacity=size, tiles=graphics.font_to_tiles(bytes(size)))
                    self.assertEqual(bytes(size), graphics.encode_asset(asset, root))
                    for delta in (-8, 8):
                        asset["tiles"] = graphics.font_to_tiles(bytes(size + delta))
                        with self.assertRaisesRegex(ValueError, "tile count"):
                            graphics.encode_asset(asset, root)

    def test_graphics_follow_studio_order(self):
        assets = [{"id": row[0]} for row in graphics.ASSETS]
        self.assertEqual(len(assets), len(graphics.asset_table({"assets": assets})))
        with self.assertRaisesRegex(ValueError, "order"):
            graphics.asset_table({"assets": assets[::-1]})


class LevelWriterTests(unittest.TestCase):
    """The native level writer runs between the snapshot's own build steps;
    a failure is a FlickyWorkspaceError with its output, not a
    CalledProcessError, and its output does not reach the kit's stdout."""

    def test_a_failing_level_writer_is_a_workspace_error(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            staged = root / "build" / "content" / "src"
            staged.mkdir(parents=True)
            failed = subprocess.CompletedProcess(["writer"], 2, stdout="level 3 does not fit\n")
            with (
                mock.patch.object(build, "validate_workspace"),
                mock.patch.object(build, "_run"),
                mock.patch.object(build, "stage_sources", return_value=staged / "main.s"),
                mock.patch.object(build.subprocess, "run", return_value=failed) as run,
                self.assertRaisesRegex(FlickyWorkspaceError, r"level writer failed \(2\):\nlevel 3 does not fit"),
            ):
                build.build_content(root, as_bin=root / "asl", p2bin=root / "p2bin", level_writer=root / "writer")
            self.assertEqual(subprocess.PIPE, run.call_args.kwargs["stdout"])


if __name__ == "__main__":
    unittest.main()
