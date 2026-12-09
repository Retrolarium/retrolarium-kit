"""Synthetic functional checks of selecting one host for Kit packaging."""

import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
with mock.patch.object(sys, "path", [str(ROOT / "tools"), *sys.path]):
    spec = importlib.util.spec_from_file_location("kit_package_host", ROOT / "tools/package_kit.py")
    package = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(package)


class HostPackagingTests(unittest.TestCase):
    def test_a_linux_package_needs_no_windows_payload(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            toolchains = root / package.TOOLCHAINS
            native = toolchains / "payloads/linux-x86_64/fixture/tool"
            native.parent.mkdir(parents=True)
            native.write_bytes(b"synthetic tool")
            record = {
                "package_path": "payloads/linux-x86_64/fixture/tool",
                "size": native.stat().st_size,
                "sha256": hashlib.sha256(native.read_bytes()).hexdigest(),
            }
            manifest = {
                "distribution": {"linux-x86_64": "test", "windows-x86": "test"},
                "components": {
                    "fixture": {
                        "hosts": {
                            "linux-x86_64": {"files": [record]},
                            "windows-x86": {"files": [{**record, "package_path": "payloads/windows-x86/missing"}]},
                        }
                    }
                },
            }
            manifest_path = toolchains / "manifest.json"
            manifest_path.write_text(json.dumps(manifest))
            (root / "pyproject.toml").write_text("[project]\nname='fixture'\nversion='1.0'\n")
            self.assertEqual([], package.problems(toolchains, ["linux-x86_64"]))
            destination = root / "staged"
            names = "pyproject.toml\0" + manifest_path.relative_to(root).as_posix() + "\0"
            with mock.patch.object(package.subprocess, "check_output", return_value=names.encode()):
                package.stage(destination, "linux-x86_64", root)
            copied = json.loads((destination / package.TOOLCHAINS / "manifest.json").read_text())
            self.assertEqual({"linux-x86_64"}, set(copied["distribution"]))
            self.assertEqual({"linux-x86_64"}, set(copied["components"]["fixture"]["hosts"]))
            self.assertEqual(
                native.read_bytes(), (destination / package.TOOLCHAINS / record["package_path"]).read_bytes()
            )
            self.assertEqual(manifest, json.loads(manifest_path.read_text()))
            # Distribution descriptions are optional; payload declarations own
            # the selectable hosts, including in minimal build manifests.
            manifest.pop("distribution")
            manifest_path.write_text(json.dumps(manifest))
            self.assertEqual([], package.problems(toolchains, ["linux-x86_64"]))
