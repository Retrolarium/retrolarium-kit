"""ROM-free positive checks of macOS build-suite declarations and regeneration."""

import contextlib
import copy
import io
import importlib.util
import json
from pathlib import Path
import unittest
import tempfile
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("toolchain_manifest_writer", ROOT / "tools/toolchains/write_manifest.py")
writer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(writer)


class MacosToolchainDeclarationsTests(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads((ROOT / "src/retrolarium_kit/core/toolchains/manifest.json").read_text())

    def test_both_suites_have_complete_macos_command_declarations(self):
        commands = {}
        for suite in self.manifest["suites"].values():
            for name in suite["components"]:
                host = self.manifest["components"][name]["hosts"]["macos-x86_64"]
                installed = {r["install_path"] for r in host["files"]}
                self.assertTrue(set(host["commands"].values()) <= installed)
                self.assertTrue(all(r["package_path"].startswith("payloads/macos-x86_64/") for r in host["files"]))
                commands.update(host["commands"])
        self.assertEqual({"ca65", "ld65", "asl", "p2bin"}, set(commands))

    def test_mac_asl_uses_the_same_pinned_corresponding_sources(self):
        sources = self.manifest["components"]["asl"]["corresponding_sources"]
        self.assertEqual(sources["linux-x86_64"], sources["macos-x86_64"])
        self.assertEqual(sources["windows-x86_64"], sources["macos-x86_64"])

    def test_windows_linux_manifest_regeneration_retains_mac_host(self):
        regenerated = copy.deepcopy(self.manifest)
        for component in regenerated["components"].values():
            component["hosts"].pop("macos-x86_64")
            component.get("corresponding_sources", {}).pop("macos-x86_64", None)
        regenerated["distribution"].pop("macos-x86_64")
        for host in ("macos-x86_64", "windows-x86"):
            regenerated["host_build_environments"].pop(host)
        writer.preserve_other_hosts(regenerated, self.manifest)
        self.assertEqual(self.manifest, regenerated)


class MacosBuildWrapperTests(unittest.TestCase):
    def test_local_image_is_resolved_before_the_build_and_recorded_by_id(self):
        spec = importlib.util.spec_from_file_location("macos_build_wrapper", ROOT / "tools/build_toolchains_macos.py")
        wrapper = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(wrapper)
        image = "sha256:" + "a" * 64
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "mac, payloads"
            with (
                contextlib.redirect_stdout(io.StringIO()),
                mock.patch("sys.argv", ["build", "--out", str(output), "--jobs", "2"]),
                mock.patch.object(
                    wrapper.subprocess, "check_output", return_value=json.dumps([{"Id": image}])
                ) as inspect,
                mock.patch.object(wrapper.subprocess, "run") as execute,
            ):
                self.assertEqual(0, wrapper.main())
            inspect.assert_called_once_with(["docker", "image", "inspect", "qt5-macos-amd64-llvm21:latest"], text=True)
            command = execute.call_args.args[0]
            self.assertIn("RETROLARIUM_MACOS_BUILDER_IMAGE=" + image, command)
            self.assertEqual([image, "/recipe/build-macos.sh"], command[-2:])
            self.assertIn("JOBS=2", command)
            self.assertTrue(any("mac, payloads" in arg and '"source=' in arg for arg in command))
            self.assertTrue(execute.call_args.kwargs["check"])


if __name__ == "__main__":
    unittest.main()
