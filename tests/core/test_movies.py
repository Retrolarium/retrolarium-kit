"""Movies: FCEUX and Gens recordings, the neutral format, and runs in MAME."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import helpers  # noqa: F401  (src/ on sys.path)
from retrolarium_kit.core import movies
from retrolarium_kit.core.movies import Cell, Check, Frame, Movie, MovieError

FM2 = """version 3
emuVersion 22020
palFlag 0
fourscore 0
port0 1
port1 0
|2|........|||
|0|.......A|||
|0|R......A|||
|1|........|||
|0|...U....|||
"""


def gmv(frames: list[tuple[int, int]], pad_one: bytes = b"3") -> bytes:
    header = bytearray(64)
    header[0:15] = b"Gens Movie TEST"
    header[0x14:0x16] = pad_one + b"3"
    return bytes(header) + b"".join(bytes((one, two, 0xFF)) for one, two in frames)


# A homebrew NROM image (no game data): its NMI reads controller one and
# stores the eight buttons, A first in bit 7, at $10, then counts frames at
# $11. Reset waits two vblanks and enables NMI.
_PROGRAM = bytes.fromhex(
    "78 A2 FF 9A 2C 02 20 10 FB 2C 02 20 10 FB A9 80 8D 00 20 4C 13 C0"  # C000 reset
    "A9 01 8D 16 40 A9 00 8D 16 40 A2 08 AD 16 40 4A 26 12 CA D0 F7"  # C016 nmi
    "A5 12 85 10 E6 11 40"
)  # C02B


def probe_rom() -> bytes:
    prg = bytearray(0x4000)
    prg[: len(_PROGRAM)] = _PROGRAM
    prg[0x3FFA:0x4000] = bytes.fromhex("16 C0 00 C0 31 C0")
    return b"NES\x1a" + bytes((1, 1, 0, 0)) + bytes(8) + bytes(prg) + bytes(0x2000)


def reversed_bits(value: int) -> int:
    return int(f"{value:08b}"[::-1], 2)


class MoviePlanTests(unittest.TestCase):
    def test_snapshot_hex_whitespace_is_not_a_difference(self):
        self.assertEqual(movies.compare({"1": {"ram": "0A 1b"}}, {"1": {"ram": "0a1B"}}), [])
        self.assertEqual(len(movies.compare({"1": {"ram": "0A 1b"}}, {"1": {"ram": "0a1c"}})), 1)

    def test_zero_stop_frame_is_rejected_before_loading_or_playing(self):
        from argparse import Namespace
        from retrolarium_kit.cli.movie import _play

        for stop_at in (0, -1):
            with self.assertRaisesRegex(MovieError, "positive frame"):
                _play(Namespace(stop_at=stop_at), Path("not-read.json"))

    def plan(self, root, *arguments):
        import contextlib
        import io
        from retrolarium_kit.cli import parser

        mame = root / "mame"
        mame.touch()
        args = parser().parse_args(["movie", "plan", "--mame", str(mame), *map(str, arguments)])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            args.handler(args)
        return json.loads(out.getvalue())

    def test_resume_matches_revision_and_platform(self):
        import hashlib
        from helpers import nrom16_image

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            rom = root / "base.nes"
            rom.write_bytes(nrom16_image())
            sha = hashlib.sha1(rom.read_bytes()).hexdigest()
            path = root / "session.rlmovie"
            args = ("--rom", rom, "--movie", path, "--prepared", root / "playing.rlmovie", "--resume")
            for platform, digest in (("nes", "a" * 40), ("megadrive", sha)):
                movies.write_rlmovie(Movie(platform, [Frame()], "mame", notes={"rom": digest}), path)
                with self.assertRaises(MovieError):
                    self.plan(root, *args)
            movies.write_rlmovie(Movie("nes", [Frame()], "mame", notes={"rom": sha}), path)
            self.assertEqual(sha, self.plan(root, *args)["rom"]["sha1"])

    def test_megadrive_plan_keeps_the_original_region_after_hex_edits(self):
        from unittest.mock import patch
        from retrolarium_kit.studio.repository import repository_catalog

        revisions = repository_catalog()["games"]["alien-soldier"]["revisions"]
        with tempfile.TemporaryDirectory() as folder, patch("retrolarium_kit.core.project.load_megadrive"):
            root = Path(folder)
            rom = root / "edited.md"
            rom.write_bytes(b"edited")
            for revision in revisions:
                args = ("--rom", rom, "--platform", "megadrive", "--original-sha256", revision["sha256"])
                expected = {"jp": "megadrij", "eu": "megadriv"}[revision["id"]]
                self.assertEqual(self.plan(root, *args)["plan"]["machine"], expected)
                self.assertEqual(self.plan(root, *args, "--machine", "genesis")["plan"]["machine"], "genesis")

    def test_movie_plan_uses_the_exact_disassembly_build(self):
        import hashlib
        from helpers import nrom16_image, patched_manifest
        from retrolarium_kit.studio.create import create_studio_project

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            rom = root / "rebuilt.nes"
            rom.write_bytes(nrom16_image())
            (root / "build-result.json").write_text(json.dumps({"artifact": {"path": rom.name}}), encoding="utf-8")
            manifest = {
                "schema": "retrolarium.nes.disassembly",
                "schema_version": 1,
                "input": {"sha256": hashlib.sha256(rom.read_bytes()).hexdigest(), "size": rom.stat().st_size},
            }
            source = root / "manifest.json"
            source.write_text(json.dumps(manifest), encoding="utf-8")
            project = root / "game.rlj"
            with patched_manifest(manifest):
                create_studio_project(source, project, project_id="example", name="Example", profile="example.v1")
                plan = self.plan(root, "--project", project)
            self.assertEqual(rom.resolve(), Path(plan["rom"]["path"]))

    def test_resume_uses_normalized_runs_and_checks_the_machine(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            rom = root / "probe.nes"
            rom.write_bytes(probe_rom())
            take = root / "take.rlmovie"
            prepared = root / "playing.rlmovie"
            text = "# retrolarium movie 1\nplatform nes\nsource mame\nmachine nespal\nframes 610\n---\n10 00 00\n600  01 00\n"
            take.write_text(text)
            args = ("--rom", rom, "--movie", take, "--prepared", prepared, "--resume")
            with self.assertRaisesRegex(MovieError, "different MAME machine"):
                self.plan(root, *args)
            self.assertFalse(prepared.exists())
            self.plan(root, *args, "--machine", "nespal")
            self.assertEqual(take.read_text(), text)
            self.assertIn("600 01 00", prepared.read_text())
            self.assertEqual(len(movies.read_movie(prepared).frames), 610)

    def test_standalone_project_uses_the_playtest_machine(self):
        from unittest.mock import patch
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            rom = root / "original.bin"
            rom.write_bytes(bytes(256) + b"SEGA" + bytes(252))
            inspection = {
                "project_root": str(root),
                "project": {"platform": "megadrive", "profile": "alien-soldier.v1"},
            }
            for machine in ("megadriv", "megadrij"):
                with (
                    self.subTest(machine=machine),
                    patch("retrolarium_kit.studio.project.load_studio_project", return_value=inspection),
                    patch("retrolarium_kit.studio.create._project_source", return_value=rom),
                    patch(
                        "retrolarium_kit.studio.playtest.source_game",
                        return_value=SimpleNamespace(machine=lambda path: machine),
                    ),
                ):
                    self.assertEqual(self.plan(root, "--project", root / "game.rlj")["plan"]["machine"], machine)

    def test_edited_vs_image_uses_the_original_board(self):
        from unittest.mock import patch
        from retrolarium_kit.studio.repository import repository_catalog

        entries = repository_catalog()["games"]["smb1"]["revisions"]
        digest = next(entry["sha256"] for entry in entries if entry["id"] == "vs_smb")
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"RETROLARIUM_MAME_ROMS": folder}):
            root = Path(folder)
            rom = root / "edited.nes"
            rom.write_bytes(b"NES" + bytes((2, 2, 0x30, 0x60)) + bytes(8 + 0xC000))
            result = self.plan(root, "--rom", rom, "--original-sha256", digest)
            self.assertEqual("suprmrio", result["plan"]["machine"])


class RecordingTests(unittest.TestCase):
    def test_gmv_50hz_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pal.gmv"
            data = bytearray(64)
            data[:14] = b"Gens Movie TEST"
            data[0x16] = 0x80
            path.write_bytes(data)
            with self.assertRaisesRegex(MovieError, "50 Hz"):
                movies.read_gmv(path)

    def test_golden_only_replaces_complete_measurements(self):
        from argparse import Namespace
        from unittest.mock import patch
        from retrolarium_kit.cli.movie import command_golden

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "check.json"
            args = Namespace(checks=[path], rom=path.with_suffix(".nes"), mame=path)
            movies.write_rlmovie(Movie("nes", [Frame(), Frame()], "mame"), path.with_suffix(".rlmovie"))
            spec = {
                "schema": "retrolarium.movie-check",
                "schema_version": 1,
                "movie": "check.rlmovie",
                "cells": {"pad": {"address": 16}},
                "frames": [1, "end"],
                "expected": {"end": {"pad": "ff"}},
            }
            before = json.dumps(spec).encode()
            path.write_bytes(before)
            complete = "1 pad 00\n2 pad 02\n"

            def run(command, *, env, **kwargs):
                Path(env["RL_MOVIE_OUTPUT"]).write_text(output)
                return subprocess.CompletedProcess(command, code, "", "")

            with (
                patch(
                    "retrolarium_kit.core.project.launch_image_plan",
                    return_value={"arguments": [], "working_directory": "."},
                ),
                patch("subprocess.run", side_effect=run),
            ):
                for code, output in [
                    (1, complete),
                    (0, ""),
                    (0, "1 pad 00\n"),
                    (0, complete + complete),
                    (0, complete.replace("02", "0200")),
                ]:
                    with self.assertRaises(MovieError):
                        command_golden(args)
                    self.assertEqual(path.read_bytes(), before)
                code, output = 0, complete
                command_golden(args)
                self.assertEqual(json.loads(path.read_bytes())["expected"], {"1": {"pad": "00"}, "end": {"pad": "02"}})

    def test_watching_continues_after_the_last_checkpoint(self):
        from unittest.mock import patch

        movie = Movie("nes", [Frame()] * 1000, "mame")
        check = Check((Cell("pad", 16),), (120,))

        def run(command, *, env, **kwargs):
            self.assertEqual(Path(env["RL_MOVIE_READS"]).read_text().count("\n"), 1)
            Path(env["RL_MOVIE_OUTPUT"]).write_text("120 pad 00\n")
            return subprocess.CompletedProcess(command, 0)

        with (
            patch(
                "retrolarium_kit.core.project.launch_image_plan",
                return_value={"arguments": [], "working_directory": "."},
            ),
            patch("subprocess.run", side_effect=run) as launch,
        ):
            for watch, stop_at, length in ((True, None, 1000), (True, 300, 300), (False, None, 120)):
                movies.run_in_mame(movie, Path("test.nes"), check, mame=Path("mame"), watch=watch, stop_at=stop_at)
                self.assertEqual(launch.call_args.kwargs["env"]["RL_MOVIE_FRAMES"], str(length))

    def test_check_machine_overrides_recording_then_platform(self):
        from unittest.mock import patch

        movie = Movie("nes", [Frame()], "mame", notes={"machine": "nespal"})
        check = Check((Cell("pad", 16),), ("end",))

        def run(command, *, env, **kwargs):
            Path(env["RL_MOVIE_OUTPUT"]).write_text("1 pad 00\n")
            return subprocess.CompletedProcess(command, 0)

        with (
            patch(
                "retrolarium_kit.core.project.launch_image_plan",
                side_effect=lambda rom, **kw: {
                    "arguments": [kw["machine"], "-cart", str(rom)],
                    "working_directory": ".",
                },
            ),
            patch("subprocess.run", side_effect=run) as launch,
        ):

            def play(machine=None):
                movies.run_in_mame(movie, Path("test.nes"), check, mame=Path("mame"), machine=machine)
                return launch.call_args.args[0][1]

            self.assertEqual(play(), "nespal")
            self.assertEqual(play("famicom"), "famicom")
            movie.notes["machine"] = "genesis"
            with self.assertRaises(MovieError):
                play()
            movie.notes.clear()
            self.assertEqual(play(), "nes")

    def test_pal_recording_duration_uses_its_own_machine(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, machine in (("current", "nespal"), ("old", ""), ("other", "nes")):
                movie = Movie("nes", [Frame()] * 3000, "mame", notes={"rom": "a" * 40, "machine": machine})
                movies.write_rlmovie(movie, root / (name + ".rlmovie"))

            def lengths(sha):
                return {
                    item["file"]: item["seconds"]
                    for item in movies.describe_movies(root, active_rom=sha, active_machine="nespal")
                }

            times = lengths("a" * 40)
            self.assertEqual(60, times["current.rlmovie"])
            self.assertEqual(60, times["old.rlmovie"])
            self.assertLess(times["other.rlmovie"], 51)
            self.assertLess(lengths("b" * 40)["old.rlmovie"], 51)

    def test_hex_case_and_second_controller(self):
        self.assertEqual([], movies.compare({"a": {"byte": "AF"}}, {"a": {"byte": "af"}}))
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "pad.gmv"
            data = bytearray(gmv([(0xFF, 0xFF)]))
            data[0x15] = ord("6")
            path.write_bytes(data)
            with self.assertRaisesRegex(MovieError, "pad two"):
                movies.read_gmv(path)

    def test_conversion_keeps_its_input(self):
        from argparse import Namespace
        from retrolarium_kit.cli.movie import command_convert

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "input.fm2"
            path.write_bytes(FM2.encode())
            with self.assertRaises(MovieError):
                command_convert(Namespace(input=path, output=path))
            self.assertEqual(path.read_bytes(), FM2.encode())

    def test_fm2_pads_and_commands(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "movie.fm2"
            path.write_text(FM2, encoding="utf-8")
            movie = movies.read_fm2(path)
        self.assertEqual("nes", movie.platform)
        self.assertEqual(
            [Frame(0, 0, "power"), Frame(0x01, 0), Frame(0x81, 0), Frame(0, 0, "reset"), Frame(0x10, 0)], movie.frames
        )
        self.assertTrue(movie.source.startswith("fm2 "))

    def test_gmv_pads_are_active_low(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "movie.gmv"
            # Up and Start held, then A, C and Right on pad one.
            path.write_bytes(gmv([(0xFF & ~0x01 & ~0x80, 0xFF), (0xFF & ~0x10 & ~0x40 & ~0x08, 0xFF)]))
            movie = movies.read_gmv(path)
            self.assertEqual([Frame(0x81, 0), Frame(0x40 | 0x20 | 0x08, 0)], movie.frames)
            path.write_bytes(gmv([(0xFF, 0xFF)], pad_one=b"6"))
            with self.assertRaisesRegex(MovieError, "6-button"):
                movies.read_gmv(path)

    def test_the_neutral_format_keeps_every_frame(self) -> None:
        movie = Movie(
            "nes",
            [Frame(0, 0, "power"), Frame(1, 0), Frame(1, 0), Frame(1, 0, "reset"), Frame(0, 2)],
            "fm2 x",
            offset=1,
        )
        self.assertEqual(4, len(movie.runs()))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "movie.rlmovie"
            movies.write_rlmovie(movie, path)
            again = movies.read_rlmovie(path)
        self.assertEqual(
            (movie.platform, movie.frames, movie.source, movie.offset),
            (again.platform, again.frames, again.source, again.offset),
        )

    def test_bad_runs_are_refused_before_frames_are_made(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "movie.rlmovie"
            for run in ("999999999999 00 00", "0 00 00", "x 00 00", "1 100 00"):
                path.write_text(f"# retrolarium movie 1\nplatform nes\n---\n{run}\n", encoding="utf-8")
                with self.assertRaises(MovieError, msg=run):
                    movies.read_rlmovie(path)
            path.write_text("# retrolarium movie 1\nplatform nes\noffset two\n---\n1 00 00\n", encoding="utf-8")
            with self.assertRaises(MovieError):
                movies.read_rlmovie(path)

    def test_a_movie_ported_to_mame_keeps_the_recording_emulators_power_on_ram(self) -> None:
        self.assertEqual(movies.POWER_ON["fm2"], movies.power_on(Movie("nes", [], "fm2 FCEUX 2.1.3")))
        self.assertEqual(movies.POWER_ON["fm2"], movies.power_on(Movie("nes", [], "mame from fm2 TASVideos 1795M")))
        self.assertEqual((0, 0), movies.alignment(Movie("nes", [], "mame from fm2")))
        self.assertIsNone(movies.power_on(Movie("nes", [], "mame")))
        self.assertIsNone(movies.power_on(Movie("nes", [], "")))

    def test_a_movie_keeps_its_description_and_a_studio_movie_needs_no_alignment(self) -> None:
        movie = Movie(
            "nes",
            [Frame(1, 0)] * 3,
            "mame",
            notes={"title": "All rooms", "kind": "longplay", "author": "D.", "comment": "dropped"},
        )
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            movies.write_rlmovie(movie, folder / "all-rooms.rlmovie")
            again = movies.read_rlmovie(folder / "all-rooms.rlmovie")
            (folder / "tas.fm2").write_text(FM2, encoding="utf-8")
            (folder / "tas.check.json").write_text(
                '{"movie": "tas.fm2", "title": "Any%", "kind": "tas"}', encoding="utf-8"
            )
            listed = {item["file"]: item for item in movies.describe_movies(folder)}
            recorded = movies.read_fm2(folder / "tas.fm2")
        self.assertEqual({"title": "All rooms", "kind": "longplay", "author": "D."}, again.notes)
        self.assertEqual((0, 0), movies.alignment(again))
        self.assertEqual(movies.ALIGNMENT["nes"], movies.alignment(recorded))
        self.assertEqual(
            ("All rooms", "mame", 3),
            (
                listed["all-rooms.rlmovie"]["title"],
                listed["all-rooms.rlmovie"]["source"],
                listed["all-rooms.rlmovie"]["frames"],
            ),
        )
        self.assertEqual(
            ("Any%", "tas", True), (listed["tas.fm2"]["title"], listed["tas.fm2"]["kind"], listed["tas.fm2"]["checked"])
        )

    def test_movie_checks_validate_fields_before_playback(self) -> None:
        spec = dict(schema="retrolarium.movie-check", schema_version=1, cells={}, frames=["10", "end"])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.check.json"
            for fields, reason in [
                ({}, "movie"),
                ({"offset": "later"}, "offset"),
                ({"frames": ["later"]}, "frame"),
                ({"frames": []}, "frame"),
                ({"expected": {"later": {}}}, "expected frame"),
                ({"cells": {"x": {"address": 0, "length": 0}}}, "length"),
                ({"cells": {"x": {"address": 0, "length": 2}}, "expected": {"end": {"x": "00"}}}, "length"),
                ({"expected": {"end": []}}, "cell"),
            ]:
                data = {**spec, "movie": "sample.fm2", **fields} if fields else spec
                path.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaisesRegex(MovieError, f"sample.check.json.*{reason}"):
                    movies.load_check(path)
            path.write_text(json.dumps({**spec, "movie": "sample.fm2", "offset": "-2"}), encoding="utf-8")
            metadata, check = movies.load_check(path)
            self.assertEqual((metadata["offset"], check.frames), (-2, (10, "end")))

    def test_expected_covers_every_declared_measurement(self):
        check = movies.Check((Cell("x", 1), Cell("y", 2)), (4, 8, "end"))
        expected = {"4": {"x": "01", "y": "02"}}
        movies.require_checkpoints(check, 8, expected, stop_at=6)
        with self.assertRaisesRegex(MovieError, "end"):
            movies.require_checkpoints(check, 8, expected)
        expected["end"] = {"x": "01"}
        with self.assertRaisesRegex(MovieError, "end"):
            movies.require_checkpoints(check, 8, expected)
        expected["end"]["y"] = "02"
        movies.require_checkpoints(check, 8, expected)

    def test_snapshots_compare_cell_by_cell(self) -> None:
        expected = {"100": {"lives": "03"}, "end": {"lives": "01", "score": "0120"}}
        self.assertEqual(
            [], movies.compare(expected, {"100": {"lives": "03"}, "end": {"lives": "01", "score": "0120"}})
        )
        self.assertEqual(
            ["frame end: score is 0100, expected 0120"],
            movies.compare(expected, {"100": {"lives": "03"}, "end": {"lives": "01", "score": "0100"}}),
        )

    def test_a_tolerance_lets_a_number_trail_a_little(self) -> None:
        x = Cell("x", 0x38, 2, tolerance=8, endian="little")
        expected = {"100": {"x": "1c01"}}
        self.assertEqual([], movies.compare(expected, {"100": {"x": "1601"}}, (x,)))
        self.assertEqual(
            ["frame 100: x is 0001, expected 1c01"], movies.compare(expected, {"100": {"x": "0001"}}, (x,))
        )
        self.assertEqual(["frame 100: x is 1601, expected 1c01"], movies.compare(expected, {"100": {"x": "1601"}}))


@unittest.skipUnless(
    os.environ.get("RETROLARIUM_MAME") and shutil.which(os.environ.get("RETROLARIUM_MAME", "")),
    "RETROLARIUM_MAME names the MAME that plays movies",
)
class MameTests(unittest.TestCase):
    def test_power_keeps_earlier_checks_and_continues_on_the_new_machine(self):
        frames = [Frame(1)] * 90 + [Frame(command="power")] + [Frame(2)] * 90
        check = Check((Cell("pad", 0x10),), (90, "end"))
        with tempfile.TemporaryDirectory() as directory:
            rom = Path(directory) / "probe.nes"
            rom.write_bytes(probe_rom())
            snapshot = movies.run_in_mame(
                Movie("nes", frames, "mame"),
                rom,
                check,
                mame=Path(shutil.which(os.environ["RETROLARIUM_MAME"])),
                timeout=60,
            )
        self.assertEqual(int(snapshot["90"]["pad"], 16), reversed_bits(1))
        self.assertEqual(int(snapshot["end"]["pad"], 16), reversed_bits(2))

    def test_a_pad_reaches_the_game_on_the_frame_the_recording_says(self) -> None:
        frames = [Frame()] * 60 + [Frame(0x01)] * 30 + [Frame(0x82)] * 30
        check = Check((Cell("pad", 0x10), Cell("frames", 0x11)), (60, 61, 90, 91, "end"))
        with tempfile.TemporaryDirectory() as directory:
            rom = Path(directory) / "probe.nes"
            rom.write_bytes(probe_rom())
            snapshot = movies.run_in_mame(
                Movie("nes", frames), rom, check, mame=Path(shutil.which(os.environ["RETROLARIUM_MAME"]))
            )
        pads = {label: int(cells["pad"], 16) for label, cells in snapshot.items()}
        self.assertEqual(
            {
                "60": 0,
                "61": reversed_bits(0x01),
                "90": reversed_bits(0x01),
                "91": reversed_bits(0x82),
                "end": reversed_bits(0x82),
            },
            pads,
        )


if __name__ == "__main__":
    unittest.main()
