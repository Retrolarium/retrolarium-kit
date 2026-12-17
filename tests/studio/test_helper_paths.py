"""Studio's CLI fallback resolves helpers from PATH using Core."""

from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from retrolarium_kit.games.flicky import content
from retrolarium_kit.studio import playtest


class HelperPathsTests(unittest.TestCase):
    def test_helpers_use_core_search(self):
        from retrolarium_core.host import which_on_path

        self.assertIs(content.which_on_path, which_on_path)
        self.assertIs(playtest.which_on_path, which_on_path)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            binary = root / ("retrolarium-ymfm-renderer.exe" if os.name == "nt" else "retrolarium-ymfm-renderer")
            binary.touch(mode=0o755)
            with patch.dict(os.environ, {"PATH": str(root), "RETROLARIUM_YMFM_RENDERER": ""}):
                self.assertEqual(playtest.ymfm_renderer(), binary.resolve())
