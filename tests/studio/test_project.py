from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from helpers import patched_manifest
from helpers import game_profile
from retrolarium_kit.games.flicky.content import WORKSPACE_FILES as FLICKY_WORKSPACE_FILES
from retrolarium_kit.studio.project import (
    StudioProjectError,
    load_studio_project,
    migrate_studio_project,
    validate_studio_project,
)
from retrolarium_kit.studio.create import create_flicky_studio_project, create_studio_project


SHA256 = "a" * 64


def manifest(platform: str = "nes") -> dict[str, object]:
    return {
        "schema": f"retrolarium.{platform}.disassembly",
        "schema_version": 1,
        "input": {"sha256": SHA256, "size": 16},
    }


def write_project(root: Path, tabs: str, *, startup: str = "levels") -> Path:
    (root / "disassembly").mkdir()
    (root / "documents").mkdir()
    (root / "disassembly/manifest.json").write_text("{}", encoding="utf-8")
    (root / "documents/levels.toml").write_text('schema = "test.levels"\nschema_version = 1\n', encoding="utf-8")
    (root / "documents/graphics.toml").write_text('schema = "test.graphics"\nschema_version = 1\n', encoding="utf-8")
    project = root / "fixture.rlj"
    project.write_text(
        f'''schema = "retrolarium.project"
schema_version = 1

[project]
id = "fixture"
name = "Fixture"
platform = "nes"
profile = "fixture.v1"
source_mode = "source-project"

[source]
disassembly = "disassembly/manifest.json"
sha256 = "{SHA256}"

[workspace]
layout = "auto"
startup_tab = "{startup}"

{tabs}

[operations]
validate = "project.validate"
''',
        encoding="utf-8",
    )
    return project


LEVELS_TAB = """[[workspace.tabs]]
id = "levels"
title = "Levels"
kind = "level.tile-grid"
group = "content"
document = "documents/levels.toml"
codec = "pacman.maze-rle@1"
capabilities = ["paint", "undo"]"""

GRAPHICS_TAB = """[[workspace.tabs]]
id = "graphics"
title = "Graphics"
kind = "graphics.tile-set"
group = "assets"
document = "documents/graphics.toml"
codec = "nes.chr-2bpp.v1"
capabilities = ["pixel-paint"]"""


class OriginalIdentityTests(unittest.TestCase):
    def test_patch_refuses_modified_original(self):
        import hashlib
        from retrolarium_kit.studio.project import rom_as_is

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            original = b"synthetic cartridge"
            (root / "original.bin").write_bytes(original)
            (root / "edited.bin").write_bytes(original + b"edit")
            project = root / "game.rlj"
            project.write_text(
                '[project]\nprofile="rom.v1"\n[source]\noriginal="original.bin"\nrom="edited.bin"\nsha256="'
                + hashlib.sha256(original).hexdigest()
                + '"\n'
            )
            self.assertIsNotNone(rom_as_is(project))
            descriptor = project.read_text()
            project.write_text(descriptor.replace("edited.bin", "./original.bin"))
            with self.assertRaisesRegex(StudioProjectError, "different files"):
                rom_as_is(project)
            project.write_text(descriptor)
            (root / "original.bin").write_bytes(original[:4])
            with self.assertRaisesRegex(StudioProjectError, "identity"):
                rom_as_is(project)


class StudioProjectTests(unittest.TestCase):
    def load(self, path: Path) -> dict[str, object]:
        with patch(
            "retrolarium_kit.studio.project.load_disassembly_manifest",
            return_value=manifest(),
        ):
            return load_studio_project(path)

    def test_flicky_graphics_depends_on_live_palette_document(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "flicky-source"
            record = source / "retrolarium-flicky-snapshot.json"
            record.parent.mkdir(parents=True)
            record.write_text(
                json.dumps(
                    {
                        "schema": "retrolarium.flicky-source-snapshot",
                        "schema_version": 1,
                        "canonical_sha256": "4df1a91e08376ae773a6eb8e5abe310f94ca39d8f81583b91a9477fedcb68c11",
                        "files": {},
                    }
                ),
                encoding="utf-8",
            )
            for relative in FLICKY_WORKSPACE_FILES.values():
                document = source / relative
                document.parent.mkdir(parents=True, exist_ok=True)
                document.write_text("{}", encoding="utf-8")
            with patch("retrolarium_kit.studio.create.validate_flicky_source_snapshot"):
                project = create_flicky_studio_project(root)
            tabs = {tab["id"]: tab for tab in project["workspace"]["tabs"]}
            self.assertEqual("Sound", tabs["sound"]["title"])
            self.assertEqual(["semantics"], tabs["graphics"]["depends_on"])
            self.assertEqual(
                ["graphics", "semantics", "animations"],
                tabs["levels"]["depends_on"],
            )

    def test_project_owns_visible_tab_order(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            project = write_project(Path(temporary), f"{GRAPHICS_TAB}\n\n{LEVELS_TAB}")
            # The startup tab can name either enabled tab; file order remains canonical.
            document = self.load(project)
            tabs = document["workspace"]["tabs"]  # type: ignore[index]
            self.assertEqual(["graphics", "levels"], [tab["id"] for tab in tabs])
            self.assertEqual(["assets", "content"], [tab["group"] for tab in tabs])

    def test_disabled_tab_is_retained_but_not_a_startup_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            disabled = GRAPHICS_TAB + "\nenabled = false"
            project = write_project(Path(temporary), f"{LEVELS_TAB}\n\n{disabled}")
            document = self.load(project)
            tabs = document["workspace"]["tabs"]  # type: ignore[index]
            self.assertEqual([True, False], [tab["enabled"] for tab in tabs])
            project.write_text(
                project.read_text(encoding="utf-8").replace('startup_tab = "levels"', 'startup_tab = "graphics"'),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(StudioProjectError, "must name an enabled tab"):
                self.load(project)

    def test_rejects_unknown_kind_and_path_escape(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = write_project(root, LEVELS_TAB)
            project.write_text(
                project.read_text(encoding="utf-8").replace('kind = "level.tile-grid"', 'kind = "game.magic-editor"'),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(StudioProjectError, "unsupported value"):
                self.load(project)
            project.write_text(
                project.read_text(encoding="utf-8")
                .replace('kind = "game.magic-editor"', 'kind = "level.tile-grid"')
                .replace('document = "documents/levels.toml"', 'document = "../outside"'),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(StudioProjectError, "without '..'"):
                self.load(project)

    def test_rejects_missing_dependency_and_cycle(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            missing = LEVELS_TAB + '\ndepends_on = ["palettes"]'
            project = write_project(root, missing)
            with self.assertRaisesRegex(StudioProjectError, "unknown tab 'palettes'"):
                self.load(project)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            levels = LEVELS_TAB + '\ndepends_on = ["graphics"]'
            graphics = GRAPHICS_TAB + '\ndepends_on = ["levels"]'
            project = write_project(root, f"{levels}\n\n{graphics}")
            with self.assertRaisesRegex(StudioProjectError, "dependency cycle"):
                self.load(project)

    def test_project_relocates_without_rewriting_internal_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            original = base / "original"
            original.mkdir()
            project = write_project(original, LEVELS_TAB)
            source_text = project.read_text(encoding="utf-8")
            relocated = base / "relocated"
            shutil.copytree(original, relocated)
            relocated_project = relocated / project.name
            with patch(
                "retrolarium_kit.studio.project.load_disassembly_manifest",
                return_value=manifest(),
            ):
                inspection = load_studio_project(relocated_project)
            self.assertEqual(source_text, relocated_project.read_text(encoding="utf-8"))
            self.assertEqual(str(relocated.resolve()), inspection["project_root"])
            document_path = inspection["workspace"]["tabs"][0]["document_path"]
            self.assertTrue(Path(document_path).is_relative_to(relocated.resolve()))

    def test_reports_toml_line_and_column(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            project = Path(temporary) / "broken.rlj"
            project.write_text('schema = "unterminated', encoding="utf-8")
            with self.assertRaisesRegex(StudioProjectError, r"broken\.rlj:\d+:\d+:"):
                load_studio_project(project)

    def test_rejects_retired_retrolarium_extension(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            project = write_project(Path(temporary), LEVELS_TAB)
            retired = project.with_suffix(".retrolarium")
            project.replace(retired)
            with self.assertRaisesRegex(StudioProjectError, r"must use the \.rlj"):
                load_studio_project(retired)

    def test_unreadable_documents_report_the_filename(self) -> None:
        from retrolarium_kit.games.catalog import AuthoringError, _load_json
        from retrolarium_kit.studio.create import _read_bundle

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "broken.json"
            for content in ("{}".encode("utf-16"), b"{"):
                path.write_bytes(content)
                with self.assertRaisesRegex(AuthoringError, "broken.json"):
                    _load_json(path)
                with self.assertRaisesRegex(StudioProjectError, "broken.json"):
                    _read_bundle(path)
                self.assertEqual(path.read_bytes(), content)

    def test_table_shape_follows_only_an_unedited_original(self) -> None:
        from retrolarium_kit.studio.create import merge_bundle

        def bundle(key, value):
            return {
                "resources": [
                    {
                        "codec": "nes.record-table.v1",
                        "id": "table",
                        "fields": [{"name": key}],
                        "records": [{key: value}],
                    }
                ]
            }

        with tempfile.TemporaryDirectory() as temporary:
            original = Path(temporary) / "base.json"
            original.write_text(json.dumps(bundle("old", 1)), encoding="utf-8")
            fresh = bundle("new", 1)
            clean = bundle("old", 1)
            self.assertEqual(merge_bundle(clean, fresh, original), ["table"])
            self.assertEqual(clean, fresh)
            edited = bundle("old", 3)
            with self.assertRaisesRegex(StudioProjectError, "incompatible profile"):
                merge_bundle(edited, fresh, original)
            self.assertEqual(edited, bundle("old", 3))
            self.assertEqual(json.loads(original.read_text(encoding="utf-8")), bundle("old", 1))

    def test_merge_follows_profile_and_preserves_edits(self) -> None:
        from retrolarium_kit.studio.create import merge_bundle

        with tempfile.TemporaryDirectory() as temporary:
            original = Path(temporary) / "bundle.json"
            original.write_text('{"resources":[{"id":"old","value":2}]}', encoding="utf-8")
            table = {"id": "read", "codec": "nes.byte-tables.v1", "offset": 42}
            fresh = {"resources": [table, {"id": "edit", "value": 1}]}
            mine = {"resources": [{"id": "old", "value": 3}, {"id": "edit", "value": 6}, {**table, "offset": 1}]}
            with self.assertRaisesRegex(StudioProjectError, "cannot remove"):
                merge_bundle(mine, fresh, original)
            mine["resources"][0]["value"] = 2
            merge_bundle(mine, fresh, original)
            self.assertEqual(mine["resources"], [table, {"id": "edit", "value": 6}])

    def test_migration_keeps_neighboring_projects(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            project = write_project(Path(temporary), LEVELS_TAB)
            other = project.with_name("neighbor.rlj")
            other.write_bytes(b"other project")
            with self.assertRaisesRegex(StudioProjectError, "already exists"):
                migrate_studio_project(project, output=other)
            self.assertEqual(other.read_bytes(), b"other project")

    def test_migration_preserves_comments_and_line_endings(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            project = write_project(Path(temporary), LEVELS_TAB)
            legacy = (
                project.read_text(encoding="utf-8")
                .replace(
                    'schema = "retrolarium.project"\n',
                    '# project identity\nschema = "retrolarium.project" # keep schema\n',
                )
                .replace(
                    "schema_version = 1",
                    "schema_version = 0 # legacy version",
                )
                .replace("\n", "\r\n")
            )
            project.write_bytes(legacy.encode("utf-8"))
            with patch(
                "retrolarium_kit.studio.project.load_disassembly_manifest",
                return_value=manifest(),
            ):
                result = migrate_studio_project(project)
            expected = legacy.replace("schema_version = 0", "schema_version = 1", 1)
            self.assertEqual(expected.encode("utf-8"), project.read_bytes())
            self.assertEqual("migrated", result["status"])
            self.assertEqual(0, result["from_version"])
            self.assertEqual(1, result["to_version"])

    def test_migration_inserts_missing_legacy_version_without_reformatting(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            project = write_project(Path(temporary), LEVELS_TAB)
            legacy = project.read_text(encoding="utf-8").replace(
                "schema_version = 1\n", "# version was implicit in v0\n", 1
            )
            project.write_text(legacy, encoding="utf-8")
            with patch(
                "retrolarium_kit.studio.project.load_disassembly_manifest",
                return_value=manifest(),
            ):
                migrate_studio_project(project)
            migrated = project.read_text(encoding="utf-8")
            self.assertIn('schema = "retrolarium.project"\nschema_version = 1\n', migrated)
            self.assertIn("# version was implicit in v0", migrated)

    def test_validate_returns_only_enabled_tabs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            disabled = GRAPHICS_TAB + "\nenabled = false"
            project = write_project(Path(temporary), f"{LEVELS_TAB}\n\n{disabled}")
            with patch(
                "retrolarium_kit.studio.project.load_disassembly_manifest",
                return_value=manifest(),
            ):
                result = validate_studio_project(project)
            self.assertEqual("valid", result["status"])
            self.assertEqual(["levels"], result["enabled_tabs"])

    def test_snes_workspace_rebuilds_after_clean_and_verifies_the_container(self):
        from helpers import cartridge
        from retrolarium_core.snes import image_manifest, parse_snes
        from retrolarium_kit.studio.project import build_studio_project, verify_studio_project

        for header in (False, True):
            with self.subTest(header=header), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                source = root / "retrolarium-project.json"
                data = cartridge("lorom", copier_header=header)
                image = parse_snes(data)
                value = manifest("snes")
                value["input"] = image_manifest(image)
                source.write_text(json.dumps(value), encoding="utf-8")
                project = root / "test.rlj"
                artifact = root / "rebuilt.sfc"
                artifact.write_bytes(data)
                with patched_manifest(value):
                    created = create_studio_project(source, project, project_id="test", name="Test", profile="test.v1")
                    self.assertEqual(image.sha256, created["source"]["sha256"])
                artifact.unlink()

                def load(path, *, verify_rebuilt=True):
                    self.assertTrue(artifact.exists() or not verify_rebuilt)
                    return value

                def assemble(*args, **kwargs):
                    artifact.write_bytes(data)
                    return {"artifact": {"path": artifact.name}}

                with (
                    patch("retrolarium_kit.studio.project.load_disassembly_manifest", side_effect=load),
                    patch("retrolarium_kit.studio.project.build_project", side_effect=assemble),
                    patch("retrolarium_kit.studio.project.verify_project", return_value={"status": "exact"}) as verify,
                ):
                    build_studio_project(project)
                    verify.assert_called_once()
                    self.assertEqual("current", verify_studio_project(project)["status"])

    def test_binary_preset_tracks_local_profile_and_exports_after_clean(self):
        import argparse
        import hashlib
        from helpers import HONKEYPONG_PROFILE, nrom16_image
        from retrolarium_kit.cli.studio import command_studio_patch
        from retrolarium_kit.core import game_profiles
        from retrolarium_kit.studio.project import verify_studio_project

        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.dict(game_profiles._OPENED),
            patch.dict(game_profiles._PROFILE_FILES),
        ):
            root = Path(temporary)
            profile = root / game_profiles.PROFILE_PATH
            profile.parent.mkdir()
            data = nrom16_image()
            sha = hashlib.sha256(data).hexdigest()
            config = json.loads(HONKEYPONG_PROFILE.read_text())
            config["revisions"][0].update(sha256=sha, sha1=hashlib.sha1(data).hexdigest(), size=len(data))
            profile.write_text(json.dumps(config))
            project = root / "game.rlj"
            source = root / "disassembly.json"
            value = manifest()
            value["input"].update(sha256=sha, size=len(data))
            source.write_text(json.dumps(value))
            artifact = root / "rebuilt.nes"
            with patched_manifest(value):
                create_studio_project(
                    source,
                    project,
                    project_id="game",
                    name="Game",
                    profile="honkeypong.v1",
                    source_mode="binary-profile",
                )

            def load(path, *, verify_rebuilt=True):
                self.assertTrue(artifact.exists() or not verify_rebuilt)
                return value

            def assemble(*args, **kwargs):
                artifact.write_bytes(data)
                return {"artifact": {"path": artifact.name}}

            with (
                patch("retrolarium_kit.studio.project.load_disassembly_manifest", side_effect=load),
                patch("retrolarium_kit.studio.project.build_project", side_effect=assemble),
                patch("retrolarium_kit.studio.create.build_project", side_effect=assemble),
                patch("retrolarium_kit.studio.project.verify_project", return_value={"status": "exact"}),
                patch("retrolarium_kit.cli.studio.print_json"),
            ):
                output = root / "change.ips"
                command_studio_patch(argparse.Namespace(project=project, output=output, flicky_level_writer=None))
                self.assertEqual(output.read_bytes(), b"PATCHEOF")
                self.assertEqual(verify_studio_project(project)["status"], "current")
                config["name"] = "Changed"
                profile.write_text(json.dumps(config))
                self.assertIn("profile", verify_studio_project(project)["differences"])
                profile.unlink()
                self.assertIn("profile", verify_studio_project(project)["differences"])

    def test_create_emits_a_minimal_code_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "disassembly/manifest.json"
            source.parent.mkdir()
            source.write_text(json.dumps(manifest()), encoding="utf-8")
            output = root / "fixture.rlj"
            with patched_manifest(manifest()):
                result = create_studio_project(
                    source,
                    output,
                    project_id="fixture",
                    name="Fixture",
                    profile="fixture.v1",
                )
            self.assertTrue(output.is_file())
            self.assertIn('kind = "code.analysis"', output.read_text(encoding="utf-8"))
            self.assertEqual("code", result["workspace"]["startup_tab"])

    def test_create_materializes_nes_resource_tabs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "disassembly/manifest.json"
            source.parent.mkdir()
            source.write_text(json.dumps(manifest()), encoding="utf-8")
            resources = root / "documents/resources.json"
            resources.parent.mkdir()
            resources.write_text(
                json.dumps(
                    {
                        "schema": "retrolarium.nes-resource-bundle",
                        "schema_version": 1,
                        "game": "fixture",
                        "revision": "fixture-v1",
                        "source_sha256": SHA256,
                        "resources": [
                            {"id": "world", "kind": "world", "codec": "smb.world.v1"},
                            {"id": "maze", "kind": "level", "codec": "pacman.maze-rle.v1"},
                            {"id": "screen", "kind": "screen", "codec": "nes.nametable.v1"},
                            {"id": "text", "kind": "text", "codec": "nes.fixed-text-fields.v1"},
                            {"id": "chr", "kind": "graphics", "codec": "nes.chr-2bpp.v1"},
                            {"id": "metatiles", "kind": "metatile", "codec": "nes.metatile-2x2.v1"},
                            {"id": "palette", "kind": "palette", "codec": "nes.palette-table.v1"},
                            {"id": "actors", "kind": "animation", "codec": "pacman.actor-mapping.v1"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            output = root / "fixture.rlj"
            with patched_manifest(manifest()):
                result = create_studio_project(
                    source,
                    output,
                    project_id="fixture",
                    name="Fixture",
                    profile="fixture.v1",
                    resource_document=resources,
                )
            tabs = result["workspace"]["tabs"]
            self.assertEqual(
                ["world", "maze", "screens", "text", "graphics", "metatiles", "palettes", "animations", "code"],
                [tab["id"] for tab in tabs],
            )
            self.assertEqual(
                [
                    [],
                    ["graphics"],
                    ["graphics", "palettes"],
                    [],
                    ["palettes"],
                    ["graphics", "palettes"],
                    [],
                    ["graphics"],
                    [],
                ],
                [tab["depends_on"] for tab in tabs],
            )
            self.assertEqual("world", result["workspace"]["startup_tab"])

    def test_create_materializes_castle_excellent_rooms_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "disassembly/manifest.json"
            source.parent.mkdir()
            source.write_text(json.dumps(manifest()), encoding="utf-8")
            resources = root / "documents/castle-excellent-levels.json"
            resources.parent.mkdir()
            resources.write_text(
                json.dumps(
                    {
                        "schema": "retrolarium.castle-excellent-levels",
                        "schema_version": 1,
                        "game": "castle-excellent",
                        "revision": "castlequest-usa",
                        "source_sha256": SHA256,
                        "width": 20,
                        "height": 20,
                        "rooms": [
                            {
                                "number": 1,
                                "cells": [[0] * 20 for _ in range(20)],
                                "objects": [],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            output = root / "castle-excellent.rlj"
            with patched_manifest(manifest()):
                result = create_studio_project(
                    source,
                    output,
                    project_id="castle-excellent-castlequest-usa",
                    name="Castlequest (USA)",
                    profile="castle-excellent.v1",
                    source_mode="binary-profile",
                    resource_document=resources,
                )

            tabs = result["workspace"]["tabs"]
            self.assertEqual(["rooms", "code"], [tab["id"] for tab in tabs])
            self.assertEqual("rooms", result["workspace"]["startup_tab"])
            self.assertEqual("castle-excellent.rooms", tabs[0]["kind"])
            self.assertEqual("castle-excellent.prefix-rooms@1", tabs[0]["codec"])
            self.assertEqual(
                ["edit", "preview", "playtest", "restore", "undo"],
                tabs[0]["capabilities"],
            )
            self.assertEqual("documents/castle-excellent-levels.json", tabs[0]["document"])

    def test_create_materializes_solomon_rooms_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "disassembly/manifest.json"
            source.parent.mkdir()
            source.write_text(json.dumps(manifest()), encoding="utf-8")
            rooms = root / "documents/levels.json"
            rooms.parent.mkdir()
            rooms.write_text(
                json.dumps(
                    {
                        "schema": "retrolarium.solomon-rooms",
                        "schema_version": 3,
                        "game": "solomons-key",
                        "revision": "europe",
                        "source_sha256": SHA256,
                        "width": 16,
                        "height": 12,
                        "rooms": [{} for _ in range(53)],
                    }
                ),
                encoding="utf-8",
            )
            graphics = root / "documents/graphics.json"
            graphics.write_text(
                json.dumps(
                    {
                        "schema": "retrolarium.nes-resource-bundle",
                        "schema_version": 1,
                        "game": "solomons-key",
                        "revision": "europe",
                        "source_sha256": SHA256,
                        "resources": [
                            {"id": "chr-bank-0", "kind": "graphics", "codec": "nes.chr-2bpp.v1"},
                            {"id": "room-palettes", "kind": "palette", "codec": "nes.palette-table.v1"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            art = root / "documents/room-art.json"
            art.write_text(
                json.dumps(
                    {
                        "schema": "retrolarium.solomon-room-art",
                        "schema_version": 1,
                        "game": "solomons-key",
                        "revision": "europe",
                        "source_sha256": SHA256,
                        "room_group_colors": [0] * 14,
                        "room_map_patterns": [{} for _ in range(58)],
                    }
                ),
                encoding="utf-8",
            )
            sprites = root / "documents/sprite-frames.json"
            sprites.write_text(
                json.dumps(
                    {
                        "schema": "retrolarium.solomon-sprite-frames",
                        "schema_version": 1,
                        "game": "solomons-key",
                        "revision": "europe",
                        "source_sha256": SHA256,
                        "frames": [{} for _ in range(28)],
                    }
                ),
                encoding="utf-8",
            )
            with patched_manifest(manifest()):
                result = create_studio_project(
                    source,
                    root / "solomon.rlj",
                    project_id="solomons-key-europe",
                    name="Solomon's Key (Europe)",
                    profile="solomons-key.v1",
                    source_mode="binary-profile",
                    resource_documents=(rooms, art, sprites, graphics),
                )
            tabs = result["workspace"]["tabs"]
            self.assertEqual(
                ["rooms", "mirrors", "special", "room-art", "sprite-frames", "graphics", "palettes", "code"],
                [tab["id"] for tab in tabs],
            )
            self.assertEqual("solomon.rooms", tabs[0]["kind"])
            self.assertEqual("solomon.rooms@3", tabs[0]["codec"])
            self.assertEqual("documents/levels.json", tabs[0]["document"])
            self.assertEqual("solomon.mirrors", tabs[1]["kind"])
            self.assertEqual("solomon.mirrors@3", tabs[1]["codec"])
            self.assertEqual("documents/levels.json", tabs[1]["document"])
            self.assertEqual("solomon.special", tabs[2]["kind"])
            self.assertEqual("solomon.special@3", tabs[2]["codec"])
            self.assertEqual("documents/levels.json", tabs[2]["document"])
            self.assertEqual(
                ["room-art", "sprite-frames", "graphics", "palettes"],
                tabs[0]["depends_on"],
            )
            self.assertEqual("solomon.room-art", tabs[3]["kind"])
            self.assertEqual("documents/room-art.json", tabs[3]["document"])
            self.assertEqual(["graphics", "palettes"], tabs[3]["depends_on"])
            self.assertEqual("solomon.sprite-frames", tabs[4]["kind"])
            self.assertEqual("documents/sprite-frames.json", tabs[4]["document"])
            self.assertEqual(["graphics", "palettes"], tabs[4]["depends_on"])
            self.assertEqual("documents/graphics.json", tabs[5]["document"])
            self.assertEqual("documents/graphics.json", tabs[6]["document"])

            animations = root / "documents/animations.json"
            animations.write_text(
                json.dumps(
                    {
                        "schema": "retrolarium.solomon-animations",
                        "schema_version": 1,
                        "game": "solomons-key",
                        "revision": "europe",
                        "source_sha256": SHA256,
                        "enemy_configuration": [8] * 27,
                        "group_pointers": [0] * 33,
                        "descriptors": [{} for _ in range(340)],
                        "selectors": [{} for _ in range(4)],
                        "frames": [{} for _ in range(275)],
                    }
                ),
                encoding="utf-8",
            )
            with patched_manifest(manifest()):
                modern = create_studio_project(
                    source,
                    root / "solomon-modern.rlj",
                    project_id="solomons-key-europe",
                    name="Solomon's Key (Europe)",
                    profile="solomons-key.v1",
                    source_mode="binary-profile",
                    resource_documents=(rooms, art, animations, graphics),
                )
                with self.assertRaisesRegex(StudioProjectError, "cannot own the same ROM bytes"):
                    create_studio_project(
                        source,
                        root / "solomon-conflict.rlj",
                        project_id="solomons-key-europe",
                        name="Solomon's Key (Europe)",
                        profile="solomons-key.v1",
                        source_mode="binary-profile",
                        resource_documents=(rooms, art, sprites, animations, graphics),
                    )
            modern_tabs = modern["workspace"]["tabs"]
            self.assertEqual(
                ["rooms", "mirrors", "special", "room-art", "animations", "graphics", "palettes", "code"],
                [tab["id"] for tab in modern_tabs],
            )
            self.assertEqual(
                ["room-art", "animations", "graphics", "palettes"],
                modern_tabs[0]["depends_on"],
            )
            self.assertEqual("solomon.animations", modern_tabs[4]["kind"])

    def test_create_composes_castle_excellent_rooms_and_graphics_documents(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "disassembly/manifest.json"
            source.parent.mkdir()
            source.write_text(json.dumps(manifest()), encoding="utf-8")
            documents = root / "documents"
            documents.mkdir()
            levels = documents / "levels.json"
            levels.write_text(
                json.dumps(
                    {
                        "schema": "retrolarium.castle-excellent-levels",
                        "schema_version": 1,
                        "source_sha256": SHA256,
                        "rooms": [{"cells": [[0]], "objects": []}],
                    }
                ),
                encoding="utf-8",
            )
            graphics = documents / "graphics.json"
            graphics.write_text(
                json.dumps(
                    {
                        "schema": "retrolarium.nes-resource-bundle",
                        "schema_version": 1,
                        "source_sha256": SHA256,
                        "resources": [
                            {"id": "chr-0", "kind": "graphics", "codec": "nes.chr-2bpp.v1"},
                            {"id": "chr-1", "kind": "graphics", "codec": "nes.chr-2bpp.v1"},
                            {"id": "room-palettes", "kind": "palette", "codec": "nes.palette-table.v1"},
                            {
                                "id": "room-cell-visuals",
                                "kind": "metatile",
                                "codec": "castle-excellent.room-cell-visuals.v1",
                            },
                            {
                                "id": "metasprite-descriptors",
                                "kind": "animation",
                                "codec": "castle-excellent.metasprite-descriptors.v1",
                            },
                            {"id": "sub-command-text", "kind": "text", "codec": "castle-excellent.sub-command-text.v1"},
                            {
                                "id": "sfx-parameters",
                                "kind": "audio-parameter",
                                "codec": "castle-excellent.sfx-parameters.v1",
                            },
                            {"id": "music", "kind": "audio", "codec": "castle-excellent.mml-music.v1"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with patched_manifest(manifest()):
                result = create_studio_project(
                    source,
                    root / "castle-excellent.rlj",
                    project_id="castle-excellent",
                    name="Castle Excellent",
                    profile="castle-excellent.v1",
                    resource_documents=(levels, graphics),
                )
            tabs = result["workspace"]["tabs"]
            self.assertEqual(
                [
                    "rooms",
                    "music-sounds",
                    "sfx-parameters",
                    "screens-text",
                    "graphics",
                    "room-cells",
                    "palettes",
                    "animations",
                    "code",
                ],
                [tab["id"] for tab in tabs],
            )
            self.assertEqual(["room-cells", "graphics", "palettes"], tabs[0]["depends_on"])
            self.assertEqual("castle-excellent.mml-music", tabs[1]["kind"])
            self.assertEqual("castle-excellent.mml-music.v1", tabs[1]["codec"])
            self.assertEqual("data.fixed-byte-records", tabs[2]["kind"])
            self.assertEqual("castle-excellent.sfx-parameters.v1", tabs[2]["codec"])
            self.assertEqual("data.fixed-byte-records", tabs[3]["kind"])
            self.assertEqual("castle-excellent.sub-command-text.v1", tabs[3]["codec"])
            self.assertEqual(["palettes"], tabs[4]["depends_on"])
            self.assertEqual("documents/graphics.json", tabs[4]["document"])
            self.assertEqual("castle-excellent.room-cells", tabs[5]["kind"])
            self.assertEqual(["graphics", "palettes"], tabs[5]["depends_on"])
            self.assertEqual("castle-excellent.metasprites", tabs[7]["kind"])
            self.assertEqual(["graphics", "palettes"], tabs[7]["depends_on"])

    def test_create_selects_profile_palette_codec(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "disassembly/manifest.json"
            source.parent.mkdir()
            source.write_text(json.dumps(manifest()), encoding="utf-8")
            resources = root / "documents/resources.json"
            resources.parent.mkdir()
            resources.write_text(
                json.dumps(
                    {
                        "schema": "retrolarium.nes-resource-bundle",
                        "schema_version": 1,
                        "game": "fixture",
                        "revision": "fixture-v1",
                        "source_sha256": SHA256,
                        "resources": [
                            {
                                "id": "palette",
                                "kind": "palette",
                                "codec": "pacman.palette-table.v1",
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            output = root / "fixture.rlj"
            with patched_manifest(manifest()):
                result = create_studio_project(
                    source,
                    output,
                    project_id="fixture",
                    name="Fixture",
                    profile="fixture.v1",
                    resource_document=resources,
                )

            palettes = result["workspace"]["tabs"][0]
            self.assertEqual("palettes", palettes["id"])
            self.assertEqual("pacman.palette-table.v1", palettes["codec"])

    def test_create_maps_smb_levels_to_procedural_editor(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "manifest.json"
            source.write_text(json.dumps(manifest()), encoding="utf-8")
            resources = root / "resources.json"
            resources.write_text(
                json.dumps(
                    {
                        "schema": "retrolarium.nes-resource-bundle",
                        "schema_version": 1,
                        "game": "smb1",
                        "revision": "ju",
                        "source_sha256": SHA256,
                        "resources": [
                            {"id": "levels", "kind": "level", "codec": "smb.levels.v1"},
                            {"id": "levels-extended", "kind": "level", "codec": "smb.levels.v1"},
                            {"id": "metatiles", "kind": "metatile", "codec": "nes.metatile-2x2.v1"},
                            {"id": "palettes", "kind": "palette", "codec": "nes.ppu-palette-packets.v1"},
                            {"id": "player-palettes", "kind": "palette", "codec": "nes.palette-table.v1"},
                            {"id": "ui-text", "kind": "text", "codec": "nes.fixed-text-fields.v1"},
                            {
                                "id": "title-screen",
                                "kind": "screen",
                                "codec": "nes.ppu-screen-packets.v1",
                                "text_fields": [{"key": "title"}],
                            },
                            {"id": "chr", "kind": "graphics", "codec": "nes.chr-2bpp.v1"},
                            {"id": "player-frames", "kind": "animation", "codec": "smb.player-frames.v1"},
                            {"id": "music", "kind": "audio", "codec": "smb.apu-music.v1"},
                            {"id": "swim-stomp-envelope", "kind": "audio", "codec": "smb.apu-envelope.v1"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with patched_manifest(manifest()):
                result = create_studio_project(
                    source,
                    root / "smb.rlj",
                    project_id="smb",
                    name="SMB",
                    profile="smb1.v1",
                    resource_document=resources,
                )
            levels = result["workspace"]["tabs"][0]
            self.assertEqual("levels", levels["id"])
            self.assertEqual("level.procedural", levels["kind"])
            self.assertEqual("smb.levels.v1", levels["codec"])
            self.assertEqual(
                1,
                sum(tab["id"] == "levels" for tab in result["workspace"]["tabs"]),
            )
            self.assertIn("playtest", levels["capabilities"])
            self.assertEqual(["graphics", "palettes"], levels["depends_on"])
            metatiles = next(tab for tab in result["workspace"]["tabs"] if tab["id"] == "metatiles")
            self.assertEqual("metatile.composer", metatiles["kind"])
            self.assertEqual(["graphics", "palettes"], metatiles["depends_on"])
            player_frames = next(tab for tab in result["workspace"]["tabs"] if tab["id"] == "player-frames")
            self.assertEqual("animation.mapping", player_frames["kind"])
            self.assertEqual("smb.player-frames.v1", player_frames["codec"])
            self.assertEqual(["graphics", "palettes"], player_frames["depends_on"])
            palettes = next(tab for tab in result["workspace"]["tabs"] if tab["id"] == "palettes")
            self.assertEqual("nes.palette-table.v1", palettes["codec"])
            text = next(tab for tab in result["workspace"]["tabs"] if tab["id"] == "text")
            self.assertEqual("text.fixed", text["kind"])
            self.assertEqual("nes.fixed-text-fields.v1", text["codec"])
            screens = next(tab for tab in result["workspace"]["tabs"] if tab["id"] == "screens")
            self.assertEqual("screen.tilemap", screens["kind"])
            self.assertEqual("nes.ppu-screen-packets.v1", screens["codec"])
            self.assertEqual(["graphics", "palettes"], screens["depends_on"])
            music = next(tab for tab in result["workspace"]["tabs"] if tab["id"] == "music-sounds")
            self.assertEqual("audio.sequencer", music["kind"])
            self.assertEqual("smb.apu-music.v1", music["codec"])
            self.assertEqual("Sound", music["title"])
            self.assertEqual(
                ["edit", "midi-import", "restore", "undo", "wav-preview"],
                music["capabilities"],
            )

            resource_value = json.loads(resources.read_text(encoding="utf-8"))
            resource_value["revision"] = "pal"
            resources.write_text(json.dumps(resource_value), encoding="utf-8")
            with patched_manifest(manifest()):
                pal_result = create_studio_project(
                    source,
                    root / "smb-pal.rlj",
                    project_id="smb-pal",
                    name="SMB PAL",
                    profile="smb1.v1",
                    resource_document=resources,
                )
            pal_levels = pal_result["workspace"]["tabs"][0]
            self.assertNotIn("playtest", pal_levels["capabilities"])

    def test_create_maps_complete_fds_music_to_typed_editor(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "manifest.json"
            source.write_text(json.dumps(manifest()), encoding="utf-8")
            resources = root / "resources.json"
            resources.write_text(
                json.dumps(
                    {
                        "schema": "retrolarium.nes-resource-bundle",
                        "schema_version": 1,
                        "game": "smb1",
                        "revision": "ann_fds",
                        "source_sha256": SHA256,
                        "resources": [
                            {
                                "id": "swim-stomp-envelope",
                                "kind": "audio",
                                "codec": "smb.apu-envelope.v1",
                            },
                            {
                                "id": "fds-music",
                                "kind": "audio",
                                "codec": "fds.music.v1",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with patched_manifest(manifest()):
                result = create_studio_project(
                    source,
                    root / "ann.rlj",
                    project_id="ann",
                    name="ANN",
                    profile="smb1.v1",
                    resource_document=resources,
                )
            synthesis = result["workspace"]["tabs"][0]
            self.assertEqual("synthesis", synthesis["id"])
            self.assertEqual("FDS Synthesis", synthesis["title"])
            self.assertEqual("audio.synthesis", synthesis["kind"])
            self.assertEqual("fds.music.v1", synthesis["codec"])
            self.assertEqual(["edit", "restore", "undo"], synthesis["capabilities"])

    def test_create_maps_combined_smb_audio_to_two_editors(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "manifest.json"
            source.write_text(json.dumps(manifest()), encoding="utf-8")
            resources = root / "resources.json"
            resources.write_text(
                json.dumps(
                    {
                        "schema": "retrolarium.nes-resource-bundle",
                        "schema_version": 1,
                        "game": "smb1",
                        "revision": "ann_fds",
                        "source_sha256": SHA256,
                        "resources": [
                            {"id": "music", "kind": "audio", "codec": "smb.apu-music.v1"},
                            {"id": "swim-stomp-envelope", "kind": "audio", "codec": "smb.apu-envelope.v1"},
                            {"id": "fds-synthesis", "kind": "audio", "codec": "fds.synthesis.v1"},
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with patched_manifest(manifest()):
                result = create_studio_project(
                    source,
                    root / "ann.rlj",
                    project_id="ann",
                    name="ANN",
                    profile="smb1.v1",
                    resource_document=resources,
                )
            by_id = {tab["id"]: tab for tab in result["workspace"]["tabs"]}
            self.assertEqual("smb.apu-music.v1", by_id["music-sounds"]["codec"])
            self.assertEqual("audio.sequencer", by_id["music-sounds"]["kind"])
            self.assertEqual("fds.synthesis.v1", by_id["synthesis"]["codec"])
            self.assertEqual("audio.synthesis", by_id["synthesis"]["kind"])
            self.assertEqual(
                by_id["music-sounds"]["document"],
                by_id["synthesis"]["document"],
            )

    def test_smb_revision_matrix_creates_only_supported_editor_tabs(self) -> None:
        profile = game_profile("smb1")
        expected_common = {
            "world",
            "levels",
            "graphics",
            "metatiles",
            "palettes",
            "player-frames",
            "code",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "manifest.json"
            source.write_text(json.dumps(manifest()), encoding="utf-8")
            for revision in profile.revisions:
                revision_id = revision.revision_id
                resources = []
                for resource in profile.resources_for(revision):
                    item = {
                        "id": resource.resource_id,
                        "kind": resource.kind,
                        "codec": resource.codec,
                    }
                    if resource.kind == "screen" and resource.parameters.get("text_fields"):
                        item["text_fields"] = [{"key": "profile-text"}]
                    resources.append(item)
                resource_path = root / f"{revision_id}.json"
                resource_path.write_text(
                    json.dumps(
                        {
                            "schema": "retrolarium.nes-resource-bundle",
                            "schema_version": 1,
                            "game": "smb1",
                            "revision": revision_id,
                            "source_sha256": SHA256,
                            "resources": resources,
                        }
                    ),
                    encoding="utf-8",
                )
                with self.subTest(revision=revision_id), patched_manifest(manifest()):
                    result = create_studio_project(
                        source,
                        root / f"{revision_id}.rlj",
                        project_id=revision_id,
                        name=revision.name,
                        profile="smb1.v1",
                        resource_document=resource_path,
                    )
                    tabs = result["workspace"]["tabs"]
                    by_id = {tab["id"]: tab for tab in tabs}
                    self.assertTrue(expected_common.issubset(by_id), set(by_id))
                    if revision_id in {"ann_fds", "smb2_jp_fds"}:
                        self.assertEqual("fds.music.v1", by_id["synthesis"]["codec"])
                        self.assertEqual("audio.synthesis", by_id["synthesis"]["kind"])
                        self.assertEqual("smb.apu-music.v1", by_id["music-sounds"]["codec"])
                        self.assertEqual("audio.sequencer", by_id["music-sounds"]["kind"])
                        self.assertIn("screens", by_id)
                        self.assertIn("text", by_id)
                    else:
                        self.assertEqual("smb.apu-music.v1", by_id["music-sounds"]["codec"])
                        self.assertEqual("audio.sequencer", by_id["music-sounds"]["kind"])
                        self.assertNotIn("synthesis", by_id)

    def test_create_maps_packet_screen_text_to_text_editor(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "manifest.json"
            source.write_text(json.dumps(manifest()), encoding="utf-8")
            resources = root / "resources.json"
            resources.write_text(
                json.dumps(
                    {
                        "schema": "retrolarium.nes-resource-bundle",
                        "schema_version": 1,
                        "game": "screen-text-probe",
                        "revision": "probe-v1",
                        "source_sha256": SHA256,
                        "resources": [
                            {
                                "id": "title-screen",
                                "kind": "screen",
                                "codec": "nes.ppu-screen-packets.v1",
                                "text_fields": [{"key": "title"}],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            with patched_manifest(manifest()):
                result = create_studio_project(
                    source,
                    root / "screen-text.rlj",
                    project_id="screen-text",
                    name="Screen text",
                    profile="screen-text.v1",
                    resource_document=resources,
                )

            text = next(tab for tab in result["workspace"]["tabs"] if tab["id"] == "text")
            self.assertEqual("text.fixed", text["kind"])
            self.assertEqual("nes.ppu-screen-packets.v1", text["codec"])


if __name__ == "__main__":
    unittest.main()
