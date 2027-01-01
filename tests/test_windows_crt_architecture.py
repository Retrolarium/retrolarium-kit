"""Selected-host CRT architecture metadata; no Windows programs are executed."""

import hashlib
import importlib.util
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
spec = importlib.util.spec_from_file_location("package_kit", ROOT / "tools/package_kit.py")
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)


class WindowsCrtArchitectureTests(unittest.TestCase):
    def stage(self, root, machine):
        data = bytearray(128)
        data[:2] = b"MZ"
        struct.pack_into("<I", data, 60, 64)
        data[64:68] = b"PE\0\0"
        struct.pack_into("<H", data, 68, machine)
        relative = "payloads/windows-x86_64/tool/msvcr100.dll"
        path = root / relative
        path.parent.mkdir(parents=True)
        path.write_bytes(data)
        record = {"package_path": relative, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        license_data = b"synthetic tool license\n"
        license_path = root / "licenses" / "tool.txt"
        license_path.parent.mkdir()
        license_path.write_bytes(license_data)
        license_record = {
            "license_file": "licenses/tool.txt",
            "license_size": len(license_data),
            "license_sha256": hashlib.sha256(license_data).hexdigest(),
        }
        manifest = {
            "distribution": {"windows-x86_64": "local LLVM"},
            "components": {"tool": {**license_record, "hosts": {"windows-x86_64": {"files": [record]}}}},
        }
        (root / "manifest.json").write_text(json.dumps(manifest))

    def test_valid_x64_crt_can_accompany_llvm_tools(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.stage(root, 0x8664)
            package.validate_staged_host(root, "windows-x86_64")

    def test_x86_crt_is_still_refused_in_x64_stage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.stage(root, 0x14C)
            with self.assertRaisesRegex(ValueError, "Windows x86 CRT"):
                package.validate_staged_host(root, "windows-x86_64")


if __name__ == "__main__":
    unittest.main()
