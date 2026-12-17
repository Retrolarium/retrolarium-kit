"""Git invocation policy for each game checkout reader."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from retrolarium_kit.core import git_index, source_snapshot
from retrolarium_kit.core.lint import text
from retrolarium_kit.games.flicky import content
from retrolarium_kit.studio import repository


class IndexTests(unittest.TestCase):
    def test_all_readers_use_an_isolated_index_listing(self):
        def listing(argv, **kwargs):
            self.assertIn("core.fsmonitor=false", argv)
            hooks = next(arg.split("=", 1)[1] for arg in argv if arg.startswith("core.hooksPath="))
            self.assertEqual(list(Path(hooks).iterdir()), [])
            self.assertIn("ls-files", argv)
            self.assertEqual(kwargs["env"]["GIT_CONFIG_NOSYSTEM"], "1")
            self.assertNotIn("GIT_DIR", kwargs["env"])
            return subprocess.CompletedProcess(argv, 0, stdout=b"src/main.asm\0")

        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, GIT_DIR="unused"):
            root = Path(folder)
            (root / ".git").mkdir()
            (root / "src").mkdir()
            (root / "src/main.asm").touch()
            with patch.object(git_index.subprocess, "run", side_effect=listing) as run:
                source_snapshot.tracked_files(root, ["src"])
                content._source_names(root)
                repository._repository_files(root)
                text.project_files(root)
            self.assertEqual(run.call_count, 4)
