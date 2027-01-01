from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from retrolarium_kit.core.project import (
    MAME_VS_START,
    OPEN_DISK_SYS_ROMS,
    OPEN_DISK_SYS_START,
    ProjectError,
    build_project,
    fds_bios,
    install_fds_bios,
    launch_image_plan,
    launch_image_smoke,
    launch_plan,
    launch_project_smoke,
    verify_project,
    vs_machine,
)
from helpers import fds_side as fds_fixture


def digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def write_project(root: Path, rom: bytes | None = None) -> Path:
    if rom is None:
        rom = b"NES\x1a" + bytes((1, 0, 0, 0)) + bytes(8) + bytes(0x4000)
    files = {
        "analysis/instructions.json": b'{"schema":"retrolarium.nes.instructions","schema_version":1}',
        "analysis/pointers.json": b'{"schema":"retrolarium.nes.pointers","schema_version":1}',
        "analysis/banks/bank00/analysis-input.nes": b"input",
        "analysis/banks/bank00/instructions.tsv": b"tsv",
        "generated/symbols.json": b'{"schema":"retrolarium.nes.symbols","schema_version":1}',
        "generated/assets/header.bin": rom[:4],
        "generated/src/prg.asm": b'.segment "PRG"\n',
        "generated/build/rebuilt.nes": rom,
    }
    for relative, payload in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    manifest = {
        "schema": "retrolarium.nes.disassembly",
        "schema_version": 1,
        "task": "nes.disassemble",
        "mode": "blind",
        "input": {
            "format": "ines",
            "mapper": 0,
            "mapper_profile": "nrom",
            "regions": [],
            "projections": [],
            "sha256": digest(rom),
            "size": len(rom),
        },
        "backend": {
            "id": "ghidra",
            "analysis_root": "analysis",
            "banks": [
                {
                    "analysis_input": "banks/bank00/analysis-input.nes",
                    "analysis_input_sha256": digest(b"input"),
                    "facts": "banks/bank00/instructions.tsv",
                    "facts_sha256": digest(b"tsv"),
                }
            ],
        },
        "facts": {
            "path": "analysis/instructions.json",
            "sha256": digest(files["analysis/instructions.json"]),
        },
        "symbols": {
            "path": "generated/symbols.json",
            "sha256": digest(files["generated/symbols.json"]),
        },
        "pointers": {
            "path": "analysis/pointers.json",
            "sha256": digest(files["analysis/pointers.json"]),
        },
        "source": {
            "dialect": "ca65",
            "directory": "generated",
            "coverage": "complete",
            "whole_rom_fallback": False,
            "units": ["generated/src/prg.asm"],
        },
        "assets": {
            "schema": "retrolarium.assets",
            "schema_version": 1,
            "items": [
                {
                    "id": "nes.container.header",
                    "path": "generated/assets/header.bin",
                    "asset_file_offset": 0,
                    "size": 4,
                    "sha256": digest(rom[:4]),
                }
            ],
        },
        "operations": {
            "build": {
                "id": "retrolarium.project.build",
                "project_directory": "generated",
                "output": "generated/build/rebuilt.nes",
                "default_container": "test-ca65:1",
            },
            "verify": {
                "id": "retrolarium.project.verify",
                "artifact": "generated/build/rebuilt.nes",
                "expected_sha256": digest(rom),
                "expected_size": len(rom),
            },
            "launch": {
                "id": "retrolarium.project.launch",
                "artifact": "generated/build/rebuilt.nes",
                "platform": "nes",
                "default_machine": "nes",
                "supported_machines": ["famicom", "nes", "nespal"],
                "supported_modes": ["interactive-plan", "smoke"],
            },
        },
        "verification": {"status": "not-run"},
    }
    path = root / "manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


class ProjectOperationTests(unittest.TestCase):
    def test_mame_home_routes_project_and_disk_plans(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            home = root / "User data"
            mame = root / "installed" / "mame"
            for folder in ("plugins", "bgfx"):
                (mame.parent / folder).mkdir(parents=True)
            mame.touch()
            manifest = write_project(root)
            disk = root / "edited.fds"
            disk.write_bytes(fds_fixture())
            with patch.dict(os.environ, {"RETROLARIUM_MAME_HOME": ""}):
                self.assertEqual(launch_plan(manifest, mame=mame)["working_directory"], str(mame.parent))
            with patch.dict(os.environ, {"RETROLARIUM_MAME_HOME": str(home)}):
                direct = launch_image_plan(disk, platform="nes", mame=mame)
                self.assertEqual(direct["fds_bios"], "opendisksys")
                for plan in (launch_plan(manifest, mame=mame), direct):
                    self.assertEqual(plan["working_directory"], str(home))
                    args = plan["arguments"]
                    self.assertEqual(args[args.index("-cfg_directory") + 1], str(home / "cfg"))
                    self.assertEqual(args[args.index("-nvram_directory") + 1], str(home / "nvram"))
                    self.assertEqual(args[args.index("-inipath") + 1].split(";")[0], str(home / "ini"))
                    self.assertEqual(args[args.index("-rompath") + 1].split(";")[0], str(home / "roms"))
                    self.assertEqual(args.count("-rompath"), 1)
                    self.assertEqual(args[args.index("-bgfx_path") + 1], str(mame.parent / "bgfx"))
                    self.assertEqual(args[args.index("-pluginspath") + 1], str(mame.parent / "plugins"))
                self.assertIn(str(OPEN_DISK_SYS_ROMS), args[args.index("-rompath") + 1].split(";"))
                dump = root / "test.rom"
                dump.write_bytes(b"synthetic")
                with patch.dict(
                    "retrolarium_kit.core.project.FDS_BIOS", {hashlib.sha1(b"synthetic").hexdigest(): "test"}
                ):
                    result = install_fds_bios(dump, mame)
                self.assertEqual(Path(result["path"]), home / "roms/fds/rp2c33a-01a.bin")
                self.assertEqual(fds_bios(mame), Path(result["path"]))
                self.assertEqual(launch_image_plan(disk, platform="nes", mame=mame)["fds_bios"], "user")

    def test_bios_write_failure_is_a_project_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dump = root / "test.rom"
            dump.write_bytes(b"synthetic")
            with (
                patch.dict(os.environ, {"RETROLARIUM_MAME_HOME": directory}),
                patch.dict("retrolarium_kit.core.project.FDS_BIOS", {hashlib.sha1(b"synthetic").hexdigest(): "test"}),
                patch("retrolarium_kit.core.project.atomic_write", side_effect=PermissionError("read only")),
                self.assertRaisesRegex(ProjectError, "cannot install.*read only"),
            ):
                install_fds_bios(dump, root / "mame")

    def test_direct_image_launch_plan_validates_container_and_machine(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            rom = root / "edited.nes"
            rom.write_bytes(b"NES\x1a" + bytes((1, 0, 0, 0)) + bytes(8) + bytes(0x4000))
            mame = root / "consoles.exe"
            mame.write_bytes(b"mame")
            plan = launch_image_plan(rom, platform="nes", mame=mame, machine="famicom")
            self.assertEqual("retrolarium.game.launch", plan["operation"])
            self.assertEqual("famicom", plan["arguments"][0])
            self.assertEqual(str(rom), plan["arguments"][2])
            with self.assertRaises(ProjectError):
                launch_image_plan(rom, platform="nes", mame=mame, machine="genesis")

    def test_disk_launch_plan_falls_back_to_open_disk_sys(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            disk = root / "edited.fds"
            disk.write_bytes(fds_fixture())
            mame = root / "consoles.exe"
            mame.write_bytes(b"mame")

            plan = launch_image_plan(disk, platform="nes", mame=mame)
            arguments = plan["arguments"]
            self.assertEqual("opendisksys", plan["fds_bios"])
            self.assertEqual(["fds", "-flop", str(disk.resolve())], arguments[:3])
            rompath = arguments[arguments.index("-rompath") + 1].split(";")
            self.assertEqual([str(root / "roms"), str(OPEN_DISK_SYS_ROMS)], rompath)
            self.assertEqual("299", arguments[arguments.index("-seconds_to_run") + 1])
            self.assertEqual(str(OPEN_DISK_SYS_START), arguments[arguments.index("-autoboot_script") + 1])
            self.assertTrue(OPEN_DISK_SYS_START.is_file())

            headless = launch_image_plan(disk, platform="nes", mame=mame, interactive=False)
            self.assertIn("-rompath", headless["arguments"])
            self.assertNotIn("-seconds_to_run", headless["arguments"])
            self.assertNotIn("-autoboot_script", headless["arguments"])

            # The user's dump: one MAME knows runs as it is, any other (the
            # older dump) gets past MAME's warning like OpenDiskSysROM.
            dump = bytes(0x2000)
            (root / "roms" / "fds").mkdir(parents=True)
            (root / "roms" / "fds" / "rp2c33a-01a.bin").write_bytes(dump)
            own = launch_image_plan(disk, platform="nes", mame=mame)
            self.assertEqual("user", own["fds_bios"])
            self.assertNotIn("-rompath", own["arguments"])
            self.assertEqual(str(OPEN_DISK_SYS_START), own["arguments"][own["arguments"].index("-autoboot_script") + 1])
            with patch("retrolarium_kit.core.project.FDS_BIOS_KNOWN", hashlib.sha1(dump).hexdigest()):
                known = launch_image_plan(disk, platform="nes", mame=mame)
            self.assertEqual("user", known["fds_bios"])
            self.assertNotIn("-seconds_to_run", known["arguments"])

    def test_vs_launch_plan_writes_the_boards_rom_set(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            chips = bytes(range(256)) * (0xC000 // 256)
            # iNES with 2 x 16 KiB PRG, 2 x 8 KiB CHR, mapper 99 (Vs. System).
            rom = root / "edited.nes"
            rom.write_bytes(b"NES" + bytes((2, 2, 0x30, 0x60)) + bytes(8) + chips)
            mame = root / "consoles.exe"
            mame.write_bytes(b"mame")

            self.assertEqual("suprmrio", vs_machine("smb1", "vs_smb"))
            self.assertIsNone(vs_machine("smb1", "ju"))
            cache = root / "cache"
            with patch.dict(os.environ, {"RETROLARIUM_MAME_ROMS": str(cache)}):
                plan = launch_image_plan(rom, platform="nes", mame=mame, machine="suprmrio")
            arguments = plan["arguments"]
            sets = list(cache.iterdir())
            self.assertEqual(1, len(sets))
            self.assertEqual(["suprmrio", "-rompath", str(sets[0])], arguments[:3])
            self.assertFalse((root / "mame-roms").exists())
            self.assertNotIn("-cart", arguments)
            self.assertEqual("299", arguments[arguments.index("-seconds_to_run") + 1])
            self.assertEqual(str(MAME_VS_START), arguments[arguments.index("-autoboot_script") + 1])
            self.assertTrue(MAME_VS_START.is_file())
            folder = sets[0] / "suprmrio"
            self.assertEqual(chips[:0x2000], (folder / "mds-sm4-4__1dor6d_e.1d or 6d").read_bytes())
            self.assertEqual(chips[0x6000:0x8000], (folder / "mds-sm4-4__1aor6a_e.1a or 6a").read_bytes())
            self.assertEqual(chips[0xA000:], (folder / "mds-sm4-4__2aor8a_e.2a or 8a").read_bytes())
            # The palette ROM MAME checks against: CRC 0c2e8e4d.
            palette = (folder / "rp2c04-0004.pal").read_bytes()
            self.assertEqual("0f9090225eb1f08ae5072d40af3e95547cbce05f", hashlib.sha1(palette).hexdigest())

            with patch.dict(os.environ, {"RETROLARIUM_MAME_ROMS": str(cache)}):
                headless = launch_image_plan(rom, platform="nes", mame=mame, machine="suprmrio", interactive=False)
            self.assertNotIn("-seconds_to_run", headless["arguments"])
            # A Vs. image needs its arcade machine; a console image cannot use one.
            with self.assertRaisesRegex(ProjectError, "Vs. System"):
                launch_image_plan(rom, platform="nes", mame=mame)
            console = root / "console.nes"
            console.write_bytes(b"NES" + bytes((2, 2, 0, 0)) + bytes(8) + chips)
            with self.assertRaisesRegex(ProjectError, "Vs. System"):
                launch_image_plan(console, platform="nes", mame=mame, machine="suprmrio")
            short = root / "short.nes"
            short.write_bytes(b"NES" + bytes((1, 1, 0x30, 0x60)) + bytes(8) + chips[:0x6000])
            with self.assertRaisesRegex(ProjectError, "do not fill the chips"):
                launch_image_plan(short, platform="nes", mame=mame, machine="suprmrio")

    def test_older_bios_dump_installs_under_the_name_mame_loads(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            mame = root / "consoles.exe"
            mame.write_bytes(b"mame")
            older = root / "disksys.rom"
            older.write_bytes(b"older dump")
            digest = hashlib.sha1(b"older dump").hexdigest()
            with patch.dict("retrolarium_kit.core.project.FDS_BIOS", {digest: "older dump"}):
                result = install_fds_bios(older, mame)
            self.assertEqual(str(root / "roms" / "fds" / "rp2c33a-01a.bin"), result["path"])
            self.assertEqual(b"older dump", (root / "roms" / "fds" / "rp2c33a-01a.bin").read_bytes())
            older.write_bytes(b"something else")
            with self.assertRaises(ProjectError):
                install_fds_bios(older, mame)

    def test_disk_launch_plan_refuses_a_semicolon_in_the_rom_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve() / "a;b"
            root.mkdir()
            disk = root / "edited.fds"
            disk.write_bytes(fds_fixture())
            mame = root / "consoles.exe"
            mame.write_bytes(b"mame")
            with self.assertRaisesRegex(ProjectError, "';'"):
                launch_image_plan(disk, platform="nes", mame=mame)

    def test_open_disk_sys_image_matches_its_manifest(self) -> None:
        manifest = json.loads((OPEN_DISK_SYS_ROMS / "manifest.json").read_text(encoding="utf-8"))
        image = (OPEN_DISK_SYS_ROMS / manifest["image"]).read_bytes()
        self.assertEqual("fds/rp2c33a-01a.bin", manifest["image"])
        self.assertEqual(manifest["size"], len(image))
        self.assertEqual(manifest["sha256"], digest(image))
        self.assertTrue((OPEN_DISK_SYS_ROMS / manifest["license_file"]).is_file())

    def test_direct_image_smoke_retains_a_run_result(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            rom = root / "edited.nes"
            rom.write_bytes(b"NES\x1a" + bytes((1, 0, 0, 0)) + bytes(8) + bytes(0x4000))
            mame = root / "consoles.exe"
            mame.write_bytes(b"mame")
            completed = subprocess.CompletedProcess([], 0, "out", "err")
            with patch("retrolarium_kit.core.project.subprocess.run", return_value=completed) as run:
                result = launch_image_smoke(
                    rom,
                    platform="nes",
                    mame=mame,
                    output=root / "runs",
                    seconds=1,
                    timeout=5,
                )
            self.assertEqual("completed", result["status"])
            self.assertIn("-seconds_to_run", run.call_args.args[0])
            self.assertTrue((Path(result["run_directory"]) / "run-result.json").is_file())

    def test_launch_plan_is_explicit_argv_and_restricts_machine(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            manifest = write_project(root)
            mame = root / "consoles.exe"
            mame.write_bytes(b"mame")

            plan = launch_plan(manifest, mame=mame, machine="nespal", attach_window="0x1234")
            self.assertEqual("retrolarium.process-spec", plan["schema"])
            self.assertEqual("nespal", plan["arguments"][0])
            self.assertIn("-attach_window", plan["arguments"])
            self.assertNotIn("shell", plan)
            with self.assertRaises(ProjectError):
                launch_plan(manifest, mame=mame, machine="arbitrary-driver")

    def test_smoke_launch_writes_run_result(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            manifest = write_project(root)
            mame = root / "consoles.exe"
            mame.write_bytes(b"mame")
            completed = subprocess.CompletedProcess([], 0, "out", "err")
            with patch("retrolarium_kit.core.project.subprocess.run", return_value=completed) as run:
                result = launch_project_smoke(
                    manifest,
                    mame=mame,
                    seconds=1,
                    timeout=5,
                    output=root / "runs",
                )

            self.assertEqual("completed", result["status"])
            self.assertIn("-seconds_to_run", run.call_args.args[0])
            self.assertEqual(1, len(list((root / "runs").glob("*/run-result.json"))))

    def test_smoke_launch_records_timeout_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            manifest = write_project(root)
            mame = root / "consoles.exe"
            mame.write_bytes(b"mame")
            timeout = subprocess.TimeoutExpired([str(mame)], 1, output=b"partial output", stderr=b"partial error")
            with patch("retrolarium_kit.core.project.subprocess.run", side_effect=timeout):
                result = launch_project_smoke(
                    manifest,
                    mame=mame,
                    seconds=1,
                    timeout=1,
                    output=root / "runs",
                )

            self.assertEqual("timeout", result["status"])
            run_directory = next((root / "runs").iterdir())
            self.assertEqual("partial output", (run_directory / "stdout.log").read_text())
            self.assertEqual("partial error", (run_directory / "stderr.log").read_text())

    def test_smoke_launch_classifies_missing_mame_device_rom(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            manifest = write_project(root)
            mame = root / "consoles.exe"
            mame.write_bytes(b"mame")
            completed = subprocess.CompletedProcess(
                [],
                2,
                "",
                "spc700.rom NOT FOUND (tried in s_smp snes)\n"
                "Fatal error: Required files are missing, the machine cannot be run.\n",
            )
            with patch("retrolarium_kit.core.project.subprocess.run", return_value=completed):
                result = launch_project_smoke(
                    manifest,
                    mame=mame,
                    seconds=1,
                    timeout=5,
                    output=root / "runs",
                )

            self.assertEqual("missing-dependency", result["status"])
            self.assertEqual(
                {
                    "kind": "mame-required-roms",
                    "message": ("MAME cannot start because required device ROMs are missing"),
                    "files": ["spc700.rom"],
                },
                result["failure"],
            )

    def test_build_uses_declared_directory_container_and_argv(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest = write_project(Path(directory))
            completed = subprocess.CompletedProcess([], 0)
            # The declared container runs only when asked (--container default).
            with patch("retrolarium_kit.core.project.subprocess.run", return_value=completed) as run:
                result = build_project(manifest, container="default")

            command = run.call_args.args[0]
            self.assertEqual("docker", command[0])
            self.assertIn("test-ca65:1", command)
            self.assertEqual(["make", "all"], command[-2:])
            self.assertEqual("built", result["status"])
            self.assertTrue((Path(directory) / "build-result.json").is_file())

    def test_build_without_a_recipe_runs_a_container_only_when_asked(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest = write_project(Path(directory))
            with (
                patch("retrolarium_kit.core.project.subprocess.run") as run,
                self.assertRaisesRegex(ProjectError, "needs a container: rerun with --container test-ca65:1"),
            ):
                build_project(manifest)
            run.assert_not_called()
            completed = subprocess.CompletedProcess([], 0)
            with patch("retrolarium_kit.core.project.subprocess.run", return_value=completed) as run:
                build_project(manifest, container="other-ca65:2")
            self.assertIn("other-ca65:2", run.call_args.args[0])

    def test_container_default_needs_a_declared_image(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest = write_project(Path(directory))
            document = json.loads(manifest.read_text(encoding="utf-8"))
            del document["operations"]["build"]["default_container"]
            manifest.write_text(json.dumps(document), encoding="utf-8")
            with (
                patch("retrolarium_kit.core.project.subprocess.run") as run,
                self.assertRaisesRegex(ProjectError, "needs a default_container"),
            ):
                build_project(manifest, container="default")
            run.assert_not_called()

    def test_a_container_build_that_hangs_is_stopped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            manifest = write_project(Path(directory))
            calls = []

            def run(command, **options):
                calls.append(command)
                if command[1] == "run":
                    raise subprocess.TimeoutExpired(command, options["timeout"], output=b"assembling\n")
                return subprocess.CompletedProcess(command, 0)

            with (
                patch("retrolarium_kit.core.project.subprocess.run", side_effect=run),
                patch("sys.stderr"),
                self.assertRaisesRegex(ProjectError, "docker did not finish in 15 minutes"),
            ):
                build_project(manifest, container="default")
            name = calls[0][calls[0].index("--name") + 1]
            self.assertEqual(["docker", "kill", name], calls[1])

    def test_container_override_assembles_z80_before_the_main_program(self):
        from retrolarium_kit.core.project import _docker_build

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "main.s").touch()
            (root / "sound.asm").touch()
            operation = {
                "runner": "retrolarium-kit",
                "recipe": "asl-p2bin-v1",
                "toolchain_suite": "megadrive",
                "source": "main.s",
                "object": "build/main.p",
                "z80_prebuild": [
                    {
                        "source": "sound.asm",
                        "object": "build/sound.p",
                        "output": "build/sound.bin",
                        "rom_offset": 20,
                        "rom_size": 2,
                    }
                ],
            }
            steps = []

            def assemble(command, **kwargs):
                self.assertEqual(command[:2], ["docker", "run"])
                args = command[command.index("test-as:1") + 1 :]
                steps.append(args)
                if args[0] == "p2bin":
                    (root / args[2]).write_bytes(b"ok")

            with patch("retrolarium_kit.core.project._run_build_process", side_effect=assemble):
                result = _docker_build(operation, root, "test-as:1", root / "rebuilt.bin")
            self.assertEqual(result, {"kind": "docker", "container": "test-as:1"})
            self.assertEqual([step[0] for step in steps], ["asl", "p2bin", "asl", "p2bin"])
            self.assertEqual(steps[0][-1], "sound.asm")
            self.assertEqual(steps[1][2], "build/sound.bin")
            self.assertEqual(steps[2][-1], "build/retrolarium-main.68k")
            self.assertEqual((root / "rebuilt.bin").read_bytes(), b"ok")

    def test_overlapping_programs_must_agree_after_assembly(self):
        from unittest.mock import Mock
        from retrolarium_kit.core.project import _asl_build

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            (root / "main.s").touch()
            programs = []
            for index in range(2):
                (root / f"{index}.asm").touch()
                programs.append(
                    {
                        "source": f"{index}.asm",
                        "object": f"{index}.p",
                        "output": f"{index}.bin",
                        "rom_offset": str(20 + index),
                        "rom_size": "2",
                    }
                )

            def assemble(argv, **kwargs):
                if argv[0] == "p2bin":
                    (root / argv[2]).write_bytes(bytes((1, 2)))

            tools = Mock()
            tools.command.side_effect = lambda name: name
            with patch("retrolarium_kit.core.project._run_build_process", side_effect=assemble):
                with self.assertRaisesRegex(ProjectError, "shared ROM bytes"):
                    _asl_build(
                        {"source": "main.s", "object": "main.p", "z80_prebuild": programs},
                        root,
                        root / "out.bin",
                        tools,
                    )

    def test_verify_reports_exact_and_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            manifest = write_project(root)
            self.assertEqual("exact", verify_project(manifest)["status"])

            (root / "generated/build/rebuilt.nes").write_bytes(b"changed")
            self.assertEqual("mismatch", verify_project(manifest)["status"])


if __name__ == "__main__":
    unittest.main()
