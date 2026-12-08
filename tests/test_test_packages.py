"""Test discovery structure, without importing or executing game test suites."""

import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check_test_packages", ROOT / "tools/check_test_packages.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class TestPackageDiscoveryTests(unittest.TestCase):
    def test_nested_test_modules_require_every_package_initializer(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            folder = root / "games/synthetic"
            folder.mkdir(parents=True)
            (folder / "test_example.py").write_text("# synthetic module, not executed\n")
            self.assertEqual(["games", "games/synthetic"], guard.missing_packages(root))
            (root / "games/__init__.py").write_text("")
            (folder / "__init__.py").write_text("")
            self.assertEqual([], guard.missing_packages(root))

    def test_root_modules_and_non_test_helpers_need_no_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "test_example.py").write_text("# not executed\n")
            (root / "helpers").mkdir()
            (root / "helpers/data.py").write_text("# not a test module\n")
            self.assertEqual([], guard.missing_packages(root))

    def test_checkout_has_no_unreachable_game_tests(self):
        self.assertEqual([], guard.missing_packages(ROOT / "tests"))
