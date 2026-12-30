from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from retrolarium_kit.studio import repository
from retrolarium_kit.studio.repository import (
    GameRepositoryError,
    check_release,
    check_repository,
    fetch_repository,
    identify_rom,
    ips_patch,
    load_descriptor,
    open_rom,
    prepare_revision,
    profile_views,
    reset_revision,
    revision_statuses,
)
from retrolarium_kit.studio.project import build_studio_project, load_studio_project, verify_studio_project
from retrolarium_kit.core.game_profiles import game_profiles, repository_profile
from helpers import GAME_REPOSITORIES, game_repository


def apply_ips(original: bytes, patch: bytes) -> bytes:
    assert patch[:5] == b"PATCH"
    out = bytearray(original)
    at = 5
    while patch[at : at + 3] != b"EOF":
        offset = int.from_bytes(patch[at : at + 3], "big")
        size = int.from_bytes(patch[at + 3 : at + 5], "big")
        data = patch[at + 5 : at + 5 + size]
        if len(out) < offset + size:
            out.extend(bytes(offset + size - len(out)))
        out[offset : offset + size] = data
        at += 5 + size
    return bytes(out)


# The ROMs are not part of the repository; the descriptor tests run where
# the Pac-Man disassembly sits beside this checkout.
PACMAN = game_repository("pacman_src")
V10 = PACMAN / "Pac-Man (J) (V1.0) [!].nes"
V11 = PACMAN / "Pac-Man (J) (V1.1) [!].nes"
# The game's profile, which a repository keeps beside its descriptor.
PROFILE = PACMAN / "config" / "game_profile.json"

DESCRIPTOR = """schema = "retrolarium.game"
schema_version = 1

[game]
id = "pacman"
name = "Pac-Man"
platform = "nes"
profile = "pacman.v1"

[[revisions]]
id = "japan-v10"
label = "Japan · v1.0"
rom = "pacman10.nes"

[[revisions]]
id = "japan-v11"
label = "Japan · v1.1"
rom = "pacman11.nes"

"""


# A revision the repository builds itself (the expanded NROM-256 image of
# Source Reconstruction 3.0): the built-revision tests need one, and 3.1 keeps
# none, so the profile copy gains it when the repository's lacks it.
BUILT_REVISION = {
    "id": "japan-v10-nrom256",
    "name": "Pac-Man Japan v1.0 expanded (NROM-256)",
    "size": 40976,
    "sha1": "1a351d963c3e644aa8c59cb28406fb0d3029dbb2",
    "sha256": "6ea0a5ce61c410aa77b48fb208b2793dcac18f6f9e6eef5b490cced630a61512",
    "container": "ines",
    "mapper": 0,
}


def write_repository(root: Path, descriptor: str = DESCRIPTOR) -> Path:
    """A Pac-Man repository: the descriptor and the game's profile."""
    (root / "config").mkdir(parents=True, exist_ok=True)
    profile = json.loads(PROFILE.read_text(encoding="utf-8"))
    if BUILT_REVISION["id"] not in [item["id"] for item in profile["revisions"]]:
        profile["revisions"].append(BUILT_REVISION)
    (root / "config" / "game_profile.json").write_text(json.dumps(profile, indent=2), encoding="utf-8")
    (root / "pacman.rlj").write_text(descriptor, encoding="utf-8")
    return root / "pacman.rlj"


class SourceRefreshTests(unittest.TestCase):
    def test_import_keeps_local_image(self):
        with tempfile.TemporaryDirectory() as work:
            source, target = Path(work) / "input", Path(work) / "local"
            source.write_bytes(b"input")
            digest = repository._sha256(source)
            repository._install_rom(source, target, digest)
            with mock.patch.object(repository, "atomic_write") as write:
                repository._install_rom(source, target, digest)
                write.assert_not_called()
            target.write_bytes(b"edited")
            with self.assertRaises(GameRepositoryError):
                repository._install_rom(source, target, digest)
            self.assertEqual(target.read_bytes(), b"edited")

    def test_repair_keeps_other_assets_and_source(self):
        from retrolarium_kit.core import assets

        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "in").write_bytes(b"ab")
            (root / "tile.tmp").write_bytes(b"keep")
            image = assets.Image("id", "in", 2, assets.sha1(b"ab"))

            def resource(name):
                return assets.Asset(name, "id", 0, 1, assets.sha1(b"a"))

            manifest = assets.Manifest(root, ".", (image,), (resource("tile"), resource("in")))
            with self.assertRaises(assets.AssetsError):
                assets.split(manifest)
            self.assertFalse((root / "tile").exists())
            assets.split(assets.Manifest(root, ".", (image,), (resource("tile"),)), missing_only=True)
            self.assertEqual((root / "tile.tmp").read_bytes(), b"keep")
            self.assertEqual((root / "tile").read_bytes(), b"a")

    def test_resume_originals_after_swap(self):
        from retrolarium_kit.core import source_snapshot

        with tempfile.TemporaryDirectory() as work:
            snapshot, fresh, original = (Path(work) / name for name in ("snapshot", "fresh", "original"))
            for folder in (snapshot, fresh, original):
                folder.mkdir()
                (folder / "doc").write_bytes(b"old")
            (fresh / "doc").write_bytes(b"edited")

            def write(path, data):
                if path.parent == original:
                    raise OSError("disk full")
                repository.atomic_write(path, data)

            with mock.patch.object(source_snapshot, "atomic_write", side_effect=write):
                with self.assertRaises(OSError):
                    source_snapshot.publish(snapshot, fresh, original, {"doc": b"new"})
            source_snapshot.finish_refresh(snapshot, original, ["doc"])
            self.assertEqual((snapshot / "doc").read_bytes(), b"edited")
            self.assertEqual((original / "doc").read_bytes(), b"new")

    def test_refresh_plain_document(self):
        with tempfile.TemporaryDirectory() as work:
            old, edited, fresh = (Path(work) / name for name in ("old", "edited", "fresh"))
            old.write_bytes(b'{"value":1}')
            edited.write_bytes(old.read_bytes())
            fresh.write_bytes(b'{"value":2}')
            self.assertEqual(repository._refresh_document(edited, fresh, old), fresh.read_bytes())
            edited.write_bytes(b'{"value":3}')
            with self.assertRaises(repository.GameRepositoryError):
                repository._refresh_document(edited, fresh, old)
            self.assertIsNone(repository._refresh_document(edited, old, old))

    def test_changed_layout_conflicts_with_edits(self):
        from retrolarium_kit.studio.create import merge_bundle
        from retrolarium_kit.studio.project import StudioProjectError

        with tempfile.TemporaryDirectory() as work:
            for codec in ("nes.fixed-text-fields.v1", "nes.ppu-screen-packets.v1", "nes.chr-2bpp.v1"):
                item = {"id": "a", "codec": codec, "offset": 0, "value": 1}
                old = Path(work) / "old"
                old.write_text(json.dumps({"resources": [item]}), encoding="utf-8")
                with self.assertRaises(StudioProjectError):
                    merge_bundle({"resources": [dict(item, value=2)]}, {"resources": [dict(item, offset=1)]}, old)

    def test_fds_views(self):
        tab = next(item for item in profile_views("smb1.v1")["tabs"] if item["id"] == "synthesis")
        self.assertEqual(set(tab["revisions"]), {"ann_fds", "smb2_jp_fds"})

    def test_reset_restores_snapshot_before_documents(self):
        from retrolarium_kit.core import source_snapshot

        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            game = mock.Mock(record="record.json", directory="source")
            game.documents.return_value = ["doc"]
            desc = mock.Mock(root=root)
            desc.revision.return_value = mock.Mock(id="test")
            base = root / repository.WORKSPACE_DIRECTORY / "test"
            backup = source_snapshot.backup_path(base / "source")
            backup.mkdir(parents=True)
            (backup / game.record).write_text("{}")
            (base / "original").mkdir()
            (base / "original" / "doc").write_bytes(b"base")
            with mock.patch.object(repository, "source_game", return_value=game):
                reset_revision(desc, "test")
            self.assertTrue((base / "source" / game.record).is_file())
            self.assertEqual((base / "source" / "doc").read_bytes(), b"base")

    def test_reset_checks_every_original_first(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            descriptor = mock.Mock(root=root)
            descriptor.revision.return_value = mock.Mock(id="test")
            original = root / repository.WORKSPACE_DIRECTORY / "test" / "original"
            original.mkdir(parents=True)
            (original / "a").write_bytes(b"base")
            (root / "a").write_bytes(b"edit")
            with (
                mock.patch.object(repository, "_edits", return_value=root),
                mock.patch.object(repository, "_edited_documents", return_value=["a", "b"]),
            ):
                with self.assertRaises(GameRepositoryError):
                    reset_revision(descriptor, "test")
            self.assertEqual((root / "a").read_bytes(), b"edit")

    def test_missing_original_is_exported_from_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workspace = root / repository.WORKSPACE_DIRECTORY / "jp"
            snapshot = workspace / "source"
            snapshot.mkdir(parents=True)
            (snapshot / "doc").write_bytes(b"edit")

            def create(repo, rom, work, revision, name):
                (work / "source").mkdir()
                (work / "source/doc").write_bytes(b"base")

            game = mock.Mock(directory="source", create=create, errors=(ValueError,))
            game.documents.return_value = ["doc"]
            with mock.patch.object(repository, "_edits", return_value=snapshot):
                repository._prepare_source(
                    mock.Mock(root=root), mock.Mock(id="jp"), root / "game", workspace / "original", game
                )
            self.assertEqual((workspace / "original/doc").read_bytes(), b"base")
            self.assertEqual((snapshot / "doc").read_bytes(), b"edit")

    def test_move_to_new_sources_preserves_local_work(self) -> None:
        with tempfile.TemporaryDirectory() as work:
            old, new, local = (Path(work) / name for name in ("old", "new", "local"))
            for root in (old, new, local):
                root.mkdir()
                (root / "source").write_bytes(b"old")
            for root in (old, new, local):
                (root / "level.asm").write_text("unchanged", encoding="utf-8")
            (local / "level.asm").write_text("edited", encoding="utf-8")
            (new / "source").write_bytes(b"new")
            (new / "profile").write_bytes(b"data")
            for folder in ("hack", ".retrolarium"):
                (local / folder).mkdir()
                (local / folder / "edit").write_bytes(b"mine")
            repository._update_download(local, old, new)
            self.assertEqual((local / "level.asm").read_text(encoding="utf-8"), "edited")
            self.assertEqual((local / "source").read_bytes(), b"new")
            self.assertEqual((local / "profile").read_bytes(), b"data")
            for folder in ("hack", ".retrolarium"):
                self.assertEqual((local / folder / "edit").read_bytes(), b"mine")


class IpsTests(unittest.TestCase):
    def test_patch_round_trips_changes_and_growth(self) -> None:
        original = bytes(range(256)) * 4
        edited = bytearray(original)
        edited[3] = 0xFF
        edited[500:520] = bytes(20)
        edited += b"tail"
        patch = ips_patch(original, bytes(edited))
        self.assertEqual(bytes(edited), apply_ips(original, patch))
        self.assertEqual(b"PATCHEOF", ips_patch(original, original))

    def test_a_change_at_eof_offset_starts_a_byte_early(self) -> None:
        original = bytes(0x454F50)
        edited = bytearray(original)
        edited[0x454F46] = 1
        patch = ips_patch(original, bytes(edited))
        self.assertEqual(b"\x45\x4f\x45", patch[5:8])
        self.assertEqual(bytes(edited), apply_ips(original, patch))

    def test_a_longest_run_at_eof_offset_still_fits_a_record(self) -> None:
        original = bytes(0x454F46 + 0x10000)
        edited = bytearray(original)
        edited[0x454F46 : 0x454F46 + 0xFFFF] = b"\x01" * 0xFFFF
        patch = ips_patch(original, bytes(edited))
        self.assertEqual(bytes(edited), apply_ips(original, patch))

    def test_a_file_of_exactly_16_mib_patches_its_last_byte(self) -> None:
        original = bytes(0x1000000)
        edited = bytearray(original)
        edited[0xFFFFFF] = 0x5A
        patch = ips_patch(original, bytes(edited))
        self.assertEqual(b"\xff\xff\xff\x00\x01\x5a", patch[5:11])
        self.assertEqual(bytes(edited), apply_ips(original, patch))

    def test_a_record_may_run_past_16_mib_but_not_start_there(self) -> None:
        original = bytes(0x1000000)
        grown = bytearray(original + bytes(4))
        grown[0xFFFFFE:] = b"\x01" * 6
        self.assertEqual(bytes(grown), apply_ips(original, ips_patch(original, bytes(grown))))
        # Growth the last record does not reach starts at 0x1000000.
        with self.assertRaisesRegex(GameRepositoryError, "offset 0x1000000"):
            ips_patch(original, original + b"\x01")

    def test_shrinking_is_refused(self) -> None:
        with self.assertRaises(GameRepositoryError):
            ips_patch(bytes(4), bytes(2))

    def test_patch_preserves_project_and_rom_inputs(self) -> None:
        from retrolarium_kit.cli import main

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "game.rlj"
            project.write_text(
                '[project]\nprofile="rom.v1"\n[source]\noriginal="base.bin"\nrom="edited.bin"\n', encoding="utf-8"
            )
            (root / "base.bin").write_bytes(b"base")
            (root / "edited.bin").write_bytes(b"edit")
            inputs = {path: path.read_bytes() for path in root.iterdir()}
            for path, data in inputs.items():
                with self.subTest(path=path), contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(main(["studio", "patch", str(project), "--output", str(path)]), 1)
                    self.assertEqual(path.read_bytes(), data)

    def test_a_rom_opened_as_it_is_patches_without_a_build(self) -> None:
        from retrolarium_kit.cli import main
        from retrolarium_kit.studio.project import rom_as_is

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "original").mkdir()
            original = bytes(range(256)) * 2
            edited = bytearray(original)
            edited[10] = 0xEE
            (root / "original" / "game.bin").write_bytes(original)
            (root / "game.bin").write_bytes(bytes(edited))
            project = root / "game.rlj"
            project.write_text(
                'schema = "retrolarium.project"\nschema_version = 1\n\n[project]\nid = "game"\n'
                'name = "game"\nplatform = "unknown"\nprofile = "rom.v1"\nsource_mode = "rom"\n\n'
                f'[source]\nrom = "game.bin"\noriginal = "original/game.bin"\nsha256 = "{hashlib.sha256(original).hexdigest()}"\n',
                encoding="utf-8",
            )
            self.assertEqual(
                ((root / "original" / "game.bin").resolve(), (root / "game.bin").resolve()), rom_as_is(project)
            )
            output = root / "game.ips"
            with contextlib.redirect_stdout(io.StringIO()):
                main(["studio", "patch", str(project), "--output", str(output)])
            self.assertEqual(bytes(edited), apply_ips(original, output.read_bytes()))


@unittest.skipUnless(V10.is_file() and V11.is_file() and PROFILE.is_file(), "the Pac-Man ROMs are not available")
class DescriptorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.descriptor = load_descriptor(write_repository(self.root))

    def tearDown(self) -> None:
        shutil.rmtree(self.root)

    def test_a_missing_rom_is_asked_for_and_a_wrong_one_is_named(self) -> None:
        self.assertEqual("missing", revision_statuses(self.descriptor)["revisions"][0]["rom_status"])
        self.assertEqual("needs-rom", prepare_revision(self.descriptor, "japan-v10")["status"])
        wrong = prepare_revision(self.descriptor, "japan-v10", rom=V11)
        self.assertEqual("rom-mismatch", wrong["status"])
        self.assertEqual("japan-v11", wrong["identified"][0]["revision"])
        self.assertFalse((self.root / "pacman10.nes").exists())
        self.assertEqual("japan-v10", identify_rom(V10)[0]["revision"])

    def test_prepare_build_and_patch(self) -> None:
        ready = prepare_revision(self.descriptor, "japan-v10", rom=V10)
        self.assertEqual("ready", ready["status"])
        self.assertEqual(V10.read_bytes(), (self.root / "pacman10.nes").read_bytes())
        self.assertEqual({"hack/japan-v10/resources.json", "hack/japan-v10/demo.json"}, set(ready["created_documents"]))
        project = Path(ready["project"])
        self.assertEqual(self.root / ".retrolarium" / "japan-v10", project.parent)
        inspection = load_studio_project(project)
        self.assertEqual("rom", inspection["project"]["source_mode"])
        self.assertEqual("Pac-Man [Japan · v1.0]", inspection["project"]["name"])
        # Unedited, the build is the ROM itself.
        report = build_studio_project(project)
        built = project.parent / report["artifact"]["path"]
        self.assertEqual(V10.read_bytes(), built.read_bytes())
        self.assertEqual("current", verify_studio_project(project)["status"])
        self.assertFalse(revision_statuses(self.descriptor)["revisions"][0]["edited"])
        # An edit in hack/ lands in the build; the ROM copy stays original.
        bundle_path = self.root / "hack" / "japan-v10" / "resources.json"
        bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
        palette = next(r for r in bundle["resources"] if r["id"] == "round-gameplay")
        palette["values"][1] = (palette["values"][1] + 1) % 0x40
        bundle_path.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
        self.assertEqual("mismatch", verify_studio_project(project)["status"])
        report = build_studio_project(project)
        edited = (project.parent / report["artifact"]["path"]).read_bytes()
        self.assertNotEqual(V10.read_bytes(), edited)
        self.assertEqual(V10.read_bytes(), (self.root / "pacman10.nes").read_bytes())
        self.assertEqual(edited, apply_ips(V10.read_bytes(), ips_patch(V10.read_bytes(), edited)))
        # Preparing again keeps the edits and the project.
        again = prepare_revision(self.descriptor, "japan-v10")
        self.assertEqual([], again["created_documents"])
        self.assertTrue(revision_statuses(self.descriptor)["revisions"][0]["edited"])
        # Resetting puts the ROM's documents back.
        self.assertEqual(["resources.json"], reset_revision(self.descriptor, "japan-v10")["restored_documents"])
        self.assertFalse(revision_statuses(self.descriptor)["revisions"][0]["edited"])
        build_studio_project(project)
        self.assertEqual("current", verify_studio_project(project)["status"])
        self.assertEqual(V10.read_bytes(), (project.parent / report["artifact"]["path"]).read_bytes())
        with self.assertRaises(GameRepositoryError):
            reset_revision(self.descriptor, "japan-v11")

    def test_open_rom_downloads_the_repository_once(self) -> None:
        archives = self.root / "archives"
        archives.mkdir()
        with zipfile.ZipFile(archives / "pacman_src.zip", "w") as bundle:
            bundle.writestr("pacman_src-main/pacman.rlj", DESCRIPTOR)
            bundle.write(PROFILE, "pacman_src-main/config/game_profile.json")
        games = self.root / "games"
        source = str(archives / "{repository}.zip")
        # A test archive is not the catalog's commit: accepted unverified.
        unverified = mock.patch.dict("os.environ", {"RETROLARIUM_UNVERIFIED_GAMES": "1"})
        unverified.start()
        self.addCleanup(unverified.stop)
        first = open_rom(V11, games, source=source)
        self.assertEqual(("ready", "japan-v11", True), (first["status"], first["revision"], first["downloaded"]))
        self.assertTrue((games / "pacman_src" / "hack" / "japan-v11" / "demo.json").is_file())
        again = open_rom(V10, games, source=source)
        self.assertEqual(("ready", "japan-v10", False), (again["status"], again["revision"], again["downloaded"]))
        # A descriptor already opened wins over the download folder.
        known = open_rom(V10, self.root / "elsewhere", known=[self.root / "pacman.rlj"])
        self.assertEqual(str(self.root / "pacman.rlj"), known["descriptor"])
        stranger = self.root / "stranger.nes"
        stranger.write_bytes(b"NES\x1a" + bytes(16))
        self.assertEqual("unknown", open_rom(stranger, games)["status"])

    def test_an_archive_cannot_write_outside_its_folder(self) -> None:
        archives = self.root / "archives"
        archives.mkdir()
        with zipfile.ZipFile(archives / "pacman_src.zip", "w") as bundle:
            bundle.writestr("../escape.txt", "x")
        with self.assertRaises(GameRepositoryError):
            fetch_repository("pacman", self.root / "games", source=str(archives / "{repository}.zip"))
        self.assertFalse((self.root / "escape.txt").exists())

    def test_downloads_name_a_release_tag_branch_or_commit(self) -> None:
        catalog = repository.repository_catalog()
        for game, entry in catalog["games"].items():
            self.assertRegex(entry["ref"], r"^(?:(tags|heads)/[\w.-]+|[0-9a-f]{40})$", game)
            self.assertRegex(entry["commit"], r"^[0-9a-f]{40}$", game)
        flicky = catalog["games"]["flicky"]
        self.assertRegex(flicky["ref"], r"^[0-9a-f]{40}$")
        self.assertEqual(
            f"https://github.com/RetrolariumLab/flicky_src/archive/{flicky['ref']}.zip",
            repository._archive_url(catalog, flicky, None),
        )
        alien = catalog["games"]["alien-soldier"]
        self.assertRegex(alien["ref"], r"^[0-9a-f]{40}$")
        self.assertEqual(
            f"https://github.com/RetrolariumLab/alien_soldier_src/archive/{alien['ref']}.zip",
            repository._archive_url(catalog, alien, None),
        )
        # A release tag only names the commit the catalog pins and downloads.
        pacman = catalog["games"]["pacman"]
        self.assertEqual("tags/source-reconstruction-3.1", pacman["ref"])
        self.assertEqual(
            f"https://github.com/RetrolariumLab/pacman_src/archive/{pacman['commit']}.zip",
            repository._archive_url(catalog, pacman, None),
        )

    def test_a_view_can_belong_to_some_revisions(self) -> None:
        views = profile_views("pacman.v1")
        only_v11 = {
            **views,
            "tabs": [{**tab, "revisions": ["japan-v11"]} if tab["id"] == "demo" else tab for tab in views["tabs"]],
        }
        with mock.patch.object(repository, "profile_views", return_value=only_v11):
            descriptor = load_descriptor(self.root / "pacman.rlj")
        ready = prepare_revision(descriptor, "japan-v10", rom=V10)
        self.assertEqual(["hack/japan-v10/resources.json"], ready["created_documents"])
        tabs = load_studio_project(Path(ready["project"]))["workspace"]["tabs"]
        self.assertNotIn("demo", [tab["id"] for tab in tabs])
        only_v12 = {**views, "tabs": [{**views["tabs"][0], "revisions": ["japan-v12"]}]}
        with (
            mock.patch.object(repository, "profile_views", return_value=only_v12),
            self.assertRaises(GameRepositoryError),
        ):
            load_descriptor(self.root / "pacman.rlj")

    def test_a_newer_kit_adds_its_resources_and_keeps_edits(self) -> None:
        ready = prepare_revision(self.descriptor, "japan-v10", rom=V10)
        bundle_path = self.root / "hack" / "japan-v10" / "resources.json"
        bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
        palette = next(r for r in bundle["resources"] if r["id"] == "round-gameplay")
        palette["values"][1] = (palette["values"][1] + 1) % 0x40
        # As an older kit left them: one resource fewer, older originals.
        dropped = bundle["resources"].pop()
        bundle_path.write_text(json.dumps(bundle), encoding="utf-8")
        stamp = Path(ready["project"]).parent / "original" / ".kit-extraction"
        stamp.write_text("0.0.0 old\n", encoding="utf-8")
        prepare_revision(self.descriptor, "japan-v10")
        upgraded = json.loads(bundle_path.read_text(encoding="utf-8"))
        self.assertEqual(dropped["id"], upgraded["resources"][-1]["id"])
        self.assertEqual(palette, next(r for r in upgraded["resources"] if r["id"] == "round-gameplay"))
        self.assertNotEqual("0.0.0 old\n", stamp.read_text(encoding="utf-8"))
        self.assertTrue(revision_statuses(self.descriptor)["revisions"][0]["edited"])

    def test_check_builds_every_revision_in_a_copy(self) -> None:
        shutil.copyfile(V10, self.root / "pacman10.nes")
        shutil.copyfile(V11, self.root / "pacman11.nes")
        report = check_repository(self.descriptor)
        self.assertEqual("ok", report["status"])
        self.assertEqual(
            [("japan-v10", "ok"), ("japan-v11", "ok")],
            [(entry["revision"], entry["status"]) for entry in report["revisions"]],
        )
        # The check leaves the user's folders alone: it never made them here.
        self.assertFalse((self.root / "hack").exists())
        self.assertFalse((self.root / ".retrolarium").exists())
        (self.root / "pacman11.nes").unlink()
        report = check_repository(self.descriptor)
        self.assertEqual("failed", report["status"])
        self.assertEqual("ok", report["revisions"][0]["status"])
        self.assertIn("needs its ROM", report["revisions"][1]["reason"])
        only = check_repository(self.descriptor, ["japan-v10"])
        self.assertEqual(("ok", 1), (only["status"], len(only["revisions"])))
        # Only the ROMs that are here: the missing one is skipped, not failed.
        here = check_repository(self.descriptor, present=True)
        self.assertEqual("ok", here["status"])
        self.assertEqual(
            {("japan-v10", "ok"), ("japan-v11", "skipped")},
            {(entry["revision"], entry["status"]) for entry in here["revisions"]},
        )
        (self.root / "pacman10.nes").unlink()
        self.assertEqual("failed", check_repository(self.descriptor, present=True)["status"])

    def test_views_come_from_the_kit_not_the_descriptor(self) -> None:
        self.assertEqual("maze", self.descriptor.workspace["startup_tab"])
        (self.root / "pacman.rlj").write_text(DESCRIPTOR + '\n[workspace]\nlayout = "auto"\n', encoding="utf-8")
        with self.assertRaisesRegex(GameRepositoryError, "views come from the kit"):
            load_descriptor(self.root / "pacman.rlj")

    def built(self, build: str) -> None:
        (self.root / "pacman.rlj").write_text(DESCRIPTOR + BUILT + build, encoding="utf-8")
        self.descriptor = load_descriptor(self.root / "pacman.rlj")
        # The repository is a test checkout, not a verified download: its
        # build script runs only as an accepted unverified repository, with
        # consent for every repository's scripts.
        unverified = mock.patch.dict(
            "os.environ", {"RETROLARIUM_UNVERIFIED_GAMES": "1", "RETROLARIUM_ALLOW_REPOSITORY_SCRIPTS": "all"}
        )
        unverified.start()
        self.addCleanup(unverified.stop)

    def test_a_built_revision_is_made_from_its_base_rom(self) -> None:
        # A stand-in build: it copies the ROM it is given, which is not the
        # expanded image, so the kit names the failed build.
        (self.root / "copy.py").write_text(
            "import shutil, sys\nshutil.copyfile(sys.argv[1], sys.argv[2])\n", encoding="utf-8"
        )
        self.built('from = "japan-v10"\ncommand = ["copy.py", "{rom}", "{output}"]\n')
        expanded = revision_statuses(self.descriptor)["revisions"][2]
        self.assertEqual(("missing", "japan-v10"), (expanded["rom_status"], expanded["built_from"]["id"]))
        skipped = repository.check_repository(self.descriptor, ["japan-v10-nrom256"], present=True)
        self.assertEqual(skipped["revisions"][0]["status"], "skipped")
        needs = prepare_revision(self.descriptor, "japan-v10-nrom256")
        self.assertEqual(("needs-rom", "pacman10.nes"), (needs["status"], needs["rom"]))
        # The ROM given for it is its base's, and lands where the base's goes.
        self.assertEqual("rom-mismatch", prepare_revision(self.descriptor, "japan-v10-nrom256", rom=V11)["status"])
        failed = prepare_revision(self.descriptor, "japan-v10-nrom256", rom=V10)
        self.assertEqual(V10.read_bytes(), (self.root / "pacman10.nes").read_bytes())
        self.assertEqual("build-failed", failed["status"])
        # A stale image is built again when the revision opens.
        self.assertTrue((self.root / "build/expanded/pacman.nes").is_file())
        self.assertEqual("buildable", revision_statuses(self.descriptor)["revisions"][2]["rom_status"])

    def test_a_built_revision_names_a_dumped_one(self) -> None:
        for build, message in (
            ('from = "japan-v12"\ncommand = ["x.py"]\n', "built from a dumped revision"),
            ('command = ["x.py"]\n', "build needs from and command"),
        ):
            with self.subTest(build=build), self.assertRaisesRegex(GameRepositoryError, message):
                self.built(build)

    @unittest.skipUnless(
        (PACMAN / "pacman.rlj").is_file()
        and "japan-v10-nrom256" in (PACMAN / "pacman.rlj").read_text(encoding="utf-8"),
        "the Pac-Man repository keeps no expanded revision",
    )
    def test_the_repository_builds_its_expanded_revision(self) -> None:
        # The checkout beside the kit is the developer's own, not a download.
        with mock.patch.dict(
            "os.environ", {"RETROLARIUM_UNVERIFIED_GAMES": "1", "RETROLARIUM_ALLOW_REPOSITORY_SCRIPTS": "all"}
        ):
            report = check_repository(load_descriptor(PACMAN / "pacman.rlj"), ["japan-v10-nrom256"])
        self.assertEqual(("ok", "ok"), (report["status"], report["revisions"][0]["status"]))


@unittest.skipUnless(PROFILE.is_file(), "the Pac-Man repository is not available")
class RepositoryProfileTests(unittest.TestCase):
    def test_nuts_milk_japan_opens_the_pinned_source(self) -> None:
        catalog = repository.repository_catalog()
        entry = catalog["games"]["nuts-milk"]
        self.assertEqual("nuts_milk.rlj", entry["descriptor"])
        self.assertEqual(
            f"https://github.com/RetrolariumLab/nuts_and_milk_src/archive/{entry['commit']}.zip",
            repository._archive_url(catalog, entry, None),
        )
        digest = "e70b0059f7e3fea7ebaebf2bc4b80468ddad0b04e344e8e5359a3fa55f48dd28"
        with mock.patch.object(repository, "_sha256", return_value=digest):
            self.assertEqual(
                [{"game": "nuts-milk", "revision": "jp", "name": "Nuts & Milk (Japan)"}],
                identify_rom(Path("renamed.nes")),
            )

    def test_the_profile_comes_from_the_repository(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "pacman.rlj").write_text(DESCRIPTOR, encoding="utf-8")
            with self.assertRaisesRegex(GameRepositoryError, "no config/game_profile.json"):
                load_descriptor(root / "pacman.rlj")
            write_repository(root, DESCRIPTOR.replace('"pacman.v1"', '"pacman.v2"'))
            with self.assertRaisesRegex(GameRepositoryError, "profile of pacman.v1, not pacman.v2"):
                load_descriptor(root / "pacman.rlj")
            self.assertEqual("pacman.v1", load_descriptor(write_repository(root)).profile)
            self.assertEqual(
                ["japan-v10", "japan-v11", "japan-v10-nrom256"],
                [item.revision_id for item in game_profiles().get("pacman").revisions],
            )

    def test_open_rom_knows_the_revisions_the_repositories_keep(self) -> None:
        games = repository.repository_catalog()["games"]
        for game_id, folder in GAME_REPOSITORIES.items():
            profile = repository_profile(game_repository(folder))
            if profile is None:
                continue
            with self.subTest(game=game_id):
                self.assertEqual(
                    [(item.revision_id, item.name, item.sha256) for item in profile.revisions],
                    [(item["id"], item["name"], item["sha256"]) for item in games[game_id]["revisions"]],
                )


@unittest.skipUnless(PROFILE.is_file(), "the Pac-Man repository is not available")
class ReleaseManifestTests(unittest.TestCase):
    """The Retrolarium part of a 3.0 manifest; no ROM is needed."""

    def setUp(self) -> None:
        from retrolarium_kit import __version__

        self.version = __version__
        self.root = Path(tempfile.mkdtemp())
        self.descriptor = load_descriptor(write_repository(self.root))
        self.manifest = self.root / "release.json"

    def tearDown(self) -> None:
        shutil.rmtree(self.root)

    def check(self, **changes) -> dict:
        document = {
            "release_line": "3.0",
            "release_kind": "retrolarium",
            "status": "development",
            "retrolarium": {
                "descriptor": "pacman.rlj",
                "profile": "pacman.v1",
                "revisions": ["japan-v10", "japan-v11"],
                "kit": {"version": None, "commit": None},
                "removed_authoring": [{"path": "scripts/authoring/maze_studio.py", "replaced_by": "Levels view"}],
            },
        }
        for key, value in changes.items():
            target = document["retrolarium"] if key in document["retrolarium"] else document
            target[key] = value
        self.manifest.write_text(json.dumps(document), encoding="utf-8")
        return check_release(self.descriptor, self.manifest)

    def test_a_development_draft_may_leave_the_kit_unpinned(self) -> None:
        self.assertEqual(("ok", []), (self.check()["status"], self.check()["problems"]))

    def test_release_requires_line_and_kind(self):
        self.assertIn("release_line", self.check(release_line=None, release_kind=None)["problems"][0])

    def test_a_tag_ready_release_pins_this_kit(self) -> None:
        self.assertIn("must pin the kit version", self.check(status="tag-ready")["problems"][0])
        pinned = {"version": self.version, "commit": "0" * 40}
        self.assertEqual("ok", self.check(status="tag-ready", kit=pinned)["status"])
        other = self.check(status="tag-ready", kit={"version": "0.0.1", "commit": None})
        self.assertIn("this is kit", other["problems"][0])

    def test_a_minor_release_of_the_line_is_accepted(self) -> None:
        self.assertEqual("ok", self.check(release_line="3.x")["status"])
        self.assertIn("are not 3.0 or 3.x", self.check(release_line="4.0")["problems"][0])
        self.assertIn("are not 3.0 or 3.x", self.check(release_kind="advanced")["problems"][0])

    def test_the_manifest_matches_the_descriptor_and_the_tree(self) -> None:
        self.assertIn("differ from the descriptor", self.check(revisions=["japan-v10"])["problems"][0])
        self.assertIn("profile", self.check(profile="smb1.v1")["problems"][0])
        (self.root / "scripts/authoring").mkdir(parents=True)
        (self.root / "scripts/authoring/maze_studio.py").write_text("", encoding="utf-8")
        problems = self.check()["problems"]
        self.assertTrue(any("still in the repository" in item for item in problems))
        self.assertTrue(any("scripts/authoring/ still holds tools" in item for item in problems))


# Pac-Man's expanded NROM-256 revision, built rather than dumped; the test
# adds its build table.
BUILT = """[[revisions]]
id = "japan-v10-nrom256"
label = "Japan · v1.0 expanded"
rom = "build/expanded/pacman.nes"

[revisions.build]
"""


FLICKY = game_repository("flicky_src")


@unittest.skipUnless(
    (FLICKY / "Flicky (UE) [!].bin").is_file() and (FLICKY / "flicky.rlj").is_file(),
    "the Flicky repository and ROM are not available",
)
class FlickyDescriptorTests(unittest.TestCase):
    def test_a_downloaded_repository_opens_through_its_snapshot(self) -> None:
        listed = subprocess.run(["git", "ls-files", "-z"], cwd=FLICKY, capture_output=True, check=True).stdout
        with tempfile.TemporaryDirectory() as directory:
            # The repository as an archive gives it: tracked files, no .git.
            root = Path(directory) / "flicky_src"
            for name in filter(None, listed.decode().split("\0")):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(FLICKY / name, root / name)
            shutil.copyfile(FLICKY / "flicky.rlj", root / "flicky.rlj")
            descriptor = load_descriptor(root / "flicky.rlj")
            self.assertEqual("needs-rom", prepare_revision(descriptor, "ue")["status"])
            ready = prepare_revision(descriptor, "ue", rom=FLICKY / "Flicky (UE) [!].bin")
            self.assertEqual("ready", ready["status"])
            inspection = load_studio_project(Path(ready["project"]))
            self.assertEqual("flicky-content", inspection["project"]["source_mode"])
            palette_source = root / "src/game/screens/game_over.s"
            if 'binclude "data/palettes/shared-compact.bin"' in palette_source.read_text(encoding="utf-8"):
                revision = root / ".retrolarium/ue"
                snapshot_source = revision / "flicky-source/src/game/screens/game_over.s"
                text = snapshot_source.read_text(encoding="utf-8")
                palette = text.split("Gfx_SharedPalette:", 1)[1].splitlines()
                words = []
                for line in palette:
                    if "dc.w " not in line:
                        break
                    words.extend(
                        int(word.strip().removeprefix("$"), 16) for word in line.split("dc.w ", 1)[1].split(",")
                    )
                self.assertEqual(
                    (root / "data/palettes/shared-compact.bin").read_bytes(),
                    b"".join(word.to_bytes(2, "big") for word in words),
                )
                self.assertIn(
                    'binclude "data/palettes/shared-compact.bin"',
                    palette_source.read_text(encoding="utf-8"),
                )
                self.assertEqual("ready", prepare_revision(descriptor, "ue")["status"])
                self.assertFalse((revision / "flicky-source.before-refresh").exists())
            self.assertFalse(revision_statuses(descriptor)["revisions"][0]["edited"])
            levels = root / ".retrolarium" / "ue" / "flicky-source" / "content" / "workspace" / "level" / "levels.json"
            levels.write_text(levels.read_text(encoding="utf-8").replace("\n", "\n ", 1) + " ", encoding="utf-8")
            self.assertFalse(revision_statuses(descriptor)["revisions"][0]["edited"])
            value = json.loads(levels.read_text(encoding="utf-8"))
            value["edited_by_test"] = True
            levels.write_text(json.dumps(value), encoding="utf-8")
            self.assertTrue(revision_statuses(descriptor)["revisions"][0]["edited"])


if __name__ == "__main__":
    unittest.main()
