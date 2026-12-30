"""Game inputs are explicit; neighbouring repositories do not affect unit tests."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import helpers


class GameSourceSelectionTests(unittest.TestCase):
    def test_only_the_configured_root_is_used(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            with mock.patch.dict(os.environ, {"RETROLARIUM_GAME_SOURCES": str(root)}):
                self.assertEqual(helpers.game_repository("probe_src"), root / "probe_src")

    def test_neighbouring_checkout_is_not_implicitly_discovered(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work).resolve()
            (root / "retrolariumlab/probe_src").mkdir(parents=True)
            helper = root / "checkout/tests/helpers.py"
            helper.parent.mkdir(parents=True)
            with (
                mock.patch.object(helpers, "__file__", str(helper)),
                mock.patch.dict(os.environ, {"RETROLARIUM_GAME_SOURCES": ""}),
            ):
                self.assertEqual(
                    helpers.game_repository("probe_src"), root / "checkout/game-repositories-not-found/probe_src"
                )
