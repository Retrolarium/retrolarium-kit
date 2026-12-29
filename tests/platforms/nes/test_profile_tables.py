"""rltool profile tables: the table places a game's builds give, compared
with its config/game_profile.json (Pac-Man's repository; skipped without
it or without its japan-v10 build)."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from helpers import game_repository
from retrolarium_kit.platform.nes import profile_tables


class ProfileResourceTablesTests(unittest.TestCase):
    def test_native_spans_bind_to_resource_parameters(self) -> None:
        profile = {
            "revisions": [{"id": "fixture"}],
            "resources": [
                {"id": "art", "codec": "nes.chr-2bpp.v1", "parameters": {"file_offset": 16, "size": 8}},
            ],
        }
        bindings = {"patterns": "art"}
        self.assertEqual(
            {"patterns": {"file_offset": 16, "size": 8}},
            profile_tables._profile_tables(profile, "fixture", {"patterns"}, bindings),
        )
        profile["revisions"][0]["resource_overrides"] = [{"id": "art", "parameters": {"file_offset": 24}}]
        self.assertEqual(
            {"patterns": {"file_offset": 24, "size": 8}},
            profile_tables._profile_tables(profile, "fixture", {"patterns"}, bindings),
        )
        with self.assertRaisesRegex(profile_tables.ProfileTablesError, "no tables or resource bindings"):
            profile_tables._profile_tables(profile, "fixture", {"patterns"}, {"patterns": "missing"})

    def test_record_planes_bind_by_index_and_include_every_byte_field(self):
        profile = {
            "revisions": [{"id": "fixture", "resource_overrides": [{"id": "settings", "parameters": {"records": 3}}]}],
            "resources": [
                {
                    "id": "settings",
                    "codec": "nes.record-table.v1",
                    "parameters": {
                        "records": 2,
                        "tables": [
                            {"file_offset": 32, "fields": [{"name": "x"}, {"name": "y"}]},
                            {"file_offset": 48, "columns": True, "fields": [{"name": "kind"}]},
                        ],
                    },
                }
            ],
        }
        expected = {"position": {"file_offset": 32, "size": 6}, "kind": {"file_offset": 48, "size": 3}}
        self.assertEqual(
            expected,
            profile_tables._profile_tables(
                profile,
                "fixture",
                set(expected),
                {"position": "settings", "kind": "settings"},
                {"position": 0, "kind": 1},
            ),
        )

    def test_tables_can_span_resources_with_revision_overrides(self) -> None:
        profile = {
            "revisions": [
                {
                    "id": "fixture",
                    "resource_overrides": [
                        {"id": "sound", "parameters": {"tables": {"music": {"file_offset": 32, "size": 8}}}},
                    ],
                }
            ],
            "resources": [
                {
                    "id": "art",
                    "codec": profile_tables.CODEC,
                    "parameters": {"tables": {"graphics": {"file_offset": 16, "size": 8}}},
                },
                {
                    "id": "sound",
                    "codec": profile_tables.CODEC,
                    "parameters": {"tables": {"music": {"file_offset": 24, "size": 8}}},
                },
            ],
        }
        self.assertEqual(
            {"graphics": {"file_offset": 16, "size": 8}, "music": {"file_offset": 32, "size": 8}},
            profile_tables._profile_tables(profile, "fixture", {"graphics", "music"}),
        )
        profile["revisions"][0]["resources"] = [profile["resources"][0]]
        with self.assertRaisesRegex(profile_tables.ProfileTablesError, "no.*music"):
            profile_tables._profile_tables(profile, "fixture", {"graphics", "music"})

    def test_duplicate_table_names_are_rejected(self) -> None:
        resource = {
            "id": "one",
            "codec": profile_tables.CODEC,
            "parameters": {"tables": {"shared": {"file_offset": 16, "size": 8}}},
        }
        profile = {"revisions": [{"id": "fixture"}], "resources": [resource, {**resource, "id": "two"}]}
        with self.assertRaisesRegex(profile_tables.ProfileTablesError, "more than one"):
            profile_tables._profile_tables(profile, "fixture", {"shared"})


class ProfileTablesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.game = game_repository("pacman_src")
        if not (self.game / "build" / "revisions" / "japan-v10" / "pacman.dbg").is_file():
            missing = "pacman_src with its japan-v10 build is not present"
            if os.environ.get("RETROLARIUM_REQUIRE_GAMES"):
                raise AssertionError(missing)
            self.skipTest(missing)

    def test_the_check_finds_a_table_the_profile_misplaces(self) -> None:
        spec = profile_tables.load_spec(self.game)
        self.assertEqual([], profile_tables.check(self.game, spec, {"japan-v10"}))
        with tempfile.TemporaryDirectory() as directory:
            copy = Path(directory)
            shutil.copytree(self.game / "src", copy / "src")
            shutil.copytree(self.game / "config", copy / "config")
            dbg = Path("build/revisions/japan-v10/pacman.dbg")
            (copy / dbg).parent.mkdir(parents=True)
            shutil.copyfile(self.game / dbg, copy / dbg)
            path = copy / "config" / "game_profile.json"
            profile = json.loads(path.read_text(encoding="utf-8"))
            resource = next(r for r in profile["resources"] if r.get("codec") == profile_tables.CODEC)
            name, place = next(iter(resource["parameters"]["tables"].items()))
            place["file_offset"] += 1
            path.write_text(json.dumps(profile), encoding="utf-8")
            problems = profile_tables.check(copy, spec, {"japan-v10"})
        self.assertEqual(1, len(problems))
        self.assertIn(f"japan-v10 {name}", problems[0])

    def test_no_silent_skip_for_selected_revision(self):
        spec = {"revisions": {"derived": {"match": {"revision": "base"}}}}
        for selected in ("typo", "derived"):
            with self.assertRaisesRegex(profile_tables.ProfileTablesError, selected):
                profile_tables.resolve_all(self.game, spec, {selected})

    def test_a_revision_not_built_is_named(self) -> None:
        spec = {"revisions": {"x": {"engine": "e", "dbg": "build/none.dbg", "offsets": "image"}}, "engines": {"e": []}}
        with self.assertRaisesRegex(profile_tables.ProfileTablesError, "build the revision first"):
            profile_tables.resolve_all(self.game, spec)


if __name__ == "__main__":
    unittest.main()
