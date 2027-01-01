"""Synthetic functional checks of selecting one host for Kit packaging."""

import hashlib
import contextlib
import importlib.util
import io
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


def license_fixture(toolchains):
    path = toolchains / "licenses" / "fixture.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"synthetic license\n")
    return {
        "license_file": "licenses/fixture.txt",
        "license_size": path.stat().st_size,
        "license_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


class HostPackagingTests(unittest.TestCase):
    def test_each_release_host_stages_only_its_payloads_and_corresponding_sources(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            toolchains = root / package.TOOLCHAINS
            manifest = {"distribution": {}, "components": {"fixture": {"hosts": {}, "corresponding_sources": {}}}}
            component = manifest["components"]["fixture"]
            component.update(license_fixture(toolchains))
            tracked = [
                (package.TOOLCHAINS / "licenses/fixture.txt").as_posix(),
                "pyproject.toml",
                (package.TOOLCHAINS / "manifest.json").as_posix(),
            ]
            (root / "pyproject.toml").write_text("[project]\nname='fixture'\nversion='1.0'\n")
            for host in package.PLATFORMS:
                names = [f"payloads/{host}/fixture/tool"]
                if host == "windows-x86":
                    names.append(f"payloads/{host}/fixture/msvcr100.dll")
                sources = "sources/asl-xp-local.tar.gz" if host == "windows-x86" else "sources/upstream.tar.gz"
                records = []
                for name in [*names, sources]:
                    path = toolchains / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"synthetic toolchain fixture")
                    records.append(
                        {
                            "package_path": name,
                            "size": path.stat().st_size,
                            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                        }
                    )
                    # Even a tracked foreign payload must not leak into staging.
                    tracked.append((package.TOOLCHAINS / name).as_posix())
                component["hosts"][host] = {"files": records[:-1]}
                component["corresponding_sources"][host] = records[-1]
                manifest["distribution"][host] = "synthetic release host"
            manifest_path = toolchains / "manifest.json"
            manifest_path.write_text(json.dumps(manifest))
            with mock.patch.object(package.subprocess, "check_output", return_value="\0".join(tracked).encode()):
                for host in package.PLATFORMS:
                    with self.subTest(host=host):
                        destination = root / host
                        package.stage(destination, host, root)
                        staged = destination / package.TOOLCHAINS
                        copied = json.loads((staged / "manifest.json").read_text())
                        self.assertEqual({host}, set(copied["distribution"]))
                        self.assertEqual({host}, {path.name for path in (staged / "payloads").iterdir()})
                        self.assertEqual(host == "windows-x86", (staged / "sources/asl-xp-local.tar.gz").exists())
                        self.assertEqual(host == "windows-x86", any(staged.rglob("msvcr100.dll")))
                        self.assertEqual([], package.problems(staged, [host]))
            self.assertEqual(manifest, json.loads(manifest_path.read_text()))

    def test_source_only_staging_preserves_hashed_license_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tools = root / package.TOOLCHAINS
            license = license_fixture(tools)
            manifest = {
                "distribution": {"linux-x86_64": "synthetic"},
                "components": {"fixture": {**license, "hosts": {"linux-x86_64": {"files": []}}}},
            }
            path = tools / "manifest.json"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            names = [path.relative_to(root).as_posix(), (package.TOOLCHAINS / license["license_file"]).as_posix()]
            with mock.patch.object(package.subprocess, "check_output", return_value="\0".join(names).encode()):
                destination = root / "output"
                package.stage(destination, "linux-x86_64", root, include_payloads=False)
            staged = destination / package.TOOLCHAINS
            package.validate_licenses(staged, json.loads((staged / "manifest.json").read_text()))
            self.assertEqual((staged / license["license_file"]).read_bytes(), b"synthetic license\n")

    def test_payload_checker_defaults_to_all_four_release_hosts(self):
        checker = sys.modules[package.problems.__module__]
        self.assertEqual(set(package.PLATFORMS), set(checker.RELEASE_HOSTS))
        with (
            mock.patch.object(checker, "problems", return_value=[]) as check,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(0, checker.main([]))
            check.assert_called_once_with(hosts=list(checker.RELEASE_HOSTS))
        with (
            mock.patch.object(checker, "problems", return_value=[]) as check,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(0, checker.main(["--host", "windows-x86_64"]))
            check.assert_called_once_with(hosts=["windows-x86_64"])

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
            manifest["components"]["fixture"].update(license_fixture(toolchains))
            manifest_path = toolchains / "manifest.json"
            manifest_path.write_text(json.dumps(manifest))
            (root / "pyproject.toml").write_text("[project]\nname='fixture'\nversion='1.0'\n")
            self.assertEqual([], package.problems(toolchains, ["linux-x86_64"]))
            destination = root / "staged"
            names = (
                "pyproject.toml\0"
                + manifest_path.relative_to(root).as_posix()
                + "\0"
                + (package.TOOLCHAINS / "licenses/fixture.txt").as_posix()
                + "\0"
            )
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
