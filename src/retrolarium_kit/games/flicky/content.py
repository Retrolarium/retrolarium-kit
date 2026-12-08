"""The Flicky source snapshot a studio project edits and builds.

The game repository is an import source, never a build target: its tracked
files and the user's ROM are copied into a relocatable snapshot, the assets
are split from the ROM there, and the kit's content workspace
(workspace/) makes the documents the studio edits. A build stages the
documents into a copy of the snapshot's source and runs its build scripts.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import subprocess
import tempfile
import time

from retrolarium_core.megadrive import stamp_cartridge_checksum
from retrolarium_kit.core import source_snapshot
from retrolarium_kit.core.build_toolchains import BuildToolchainError, materialize_build_toolchain
from retrolarium_kit.core.errors import KitError
from retrolarium_kit.core.repository_trust import authorize_scripts
from retrolarium_kit.games.flicky.bonus_motion import export_bonus_motion, validate_bonus_motion
from retrolarium_kit.games.flicky.demo import export_attract_demos, validate_attract_demos
from retrolarium_kit.games.flicky.bonus_placement import (
    export_bonus_placements,
    validate_bonus_placements,
)
from retrolarium_kit.games.flicky.title_layout import export_title_layout, validate_title_layout
from retrolarium_kit.games.flicky.workspace.build import build_content
from retrolarium_kit.games.flicky.workspace.content import (
    FlickyWorkspaceError,
    initialize as initialize_workspace,
    validate_workspace,
)


CANONICAL_SHA256 = "4df1a91e08376ae773a6eb8e5abe310f94ca39d8f81583b91a9477fedcb68c11"
CANONICAL_SIZE = 131072
ROM_NAME = "Flicky (UE) [!].bin"
SOURCE_DIRECTORY = "flicky-source"
SOURCE_PATHS = ("assets", "config", "data", "mk", "scripts", "src", "third_party")
WORKSPACE_FILES = {
    "level_layouts": "content/workspace/level/levels.json",
    "graphics_assets": "content/workspace/graphics/graphics.json",
    "graphics_semantics": "content/workspace/graphics/semantics.json",
    "graphics_sequences": "content/workspace/graphics/sequences.json",
    "z80_sound_banks": "content/workspace/sound/z80_sound_data.asm",
}
SNAPSHOT_RECORD = "retrolarium-flicky-snapshot.json"
SHARED_PALETTE_SOURCE = "src/game/screens/game_over.s"
SHARED_PALETTE_ASSET = "data/palettes/shared-compact.bin"
SHARED_PALETTE_INCLUDE = re.compile(
    r'^(Gfx_SharedPalette:[ \t]*)binclude[ \t]+"data/palettes/shared-compact\.bin"(?=[ \t]*(?:;.*)?$)',
    re.MULTILINE,
)


class FlickyContentError(ValueError, KitError):
    """The Flicky source snapshot or build violates its contract."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _canonical_rom(path: Path) -> None:
    if not path.is_file() or path.stat().st_size != CANONICAL_SIZE or _sha256(path) != CANONICAL_SHA256:
        raise FlickyContentError("Flicky requires the exact canonical (UE) ROM")


def _source_names(source_root: Path) -> list[str]:
    """The repository's files under SOURCE_PATHS: Git's list in a checkout;
    in a downloaded archive (no .git), the files there but what the
    repository ignores: ROM slices (*.bin) and Python caches."""
    if not (source_root / ".git").exists():
        return sorted(
            path.relative_to(source_root).as_posix()
            for top in SOURCE_PATHS
            if (source_root / top).is_dir()
            for path in (source_root / top).rglob("*")
            if path.is_file() and path.suffix != ".bin" and "__pycache__" not in path.parts
        )
    result = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--", *SOURCE_PATHS],
        cwd=source_root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode:
        raise FlickyContentError("Flicky source must be a readable Git checkout")
    return [os.fsdecode(raw) for raw in result.stdout.split(b"\0") if raw]


def _tracked_files(source_root: Path) -> list[Path]:
    files: list[Path] = []
    for name in _source_names(source_root):
        portable = PurePosixPath(name)
        if portable.is_absolute() or PureWindowsPath(name).is_absolute() or "\\" in name or ".." in portable.parts:
            raise FlickyContentError(f"unsafe source path: {name}")
        path = source_root.joinpath(*portable.parts)
        if path.is_symlink() or not path.is_file():
            raise FlickyContentError(f"source file is missing or symlinked: {name}")
        files.append(Path(*portable.parts))
    if not files:
        raise FlickyContentError("Flicky source checkout has no tracked files")
    return files


def _extract_assets(snapshot: Path, rom: Path) -> None:
    """Recreate ignored source assets from the verified ROM, not local caches."""

    manifest_path = snapshot / "assets/manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FlickyContentError(f"cannot read Flicky asset manifest: {exc}") from exc
    if manifest.get("schema_version") != 1 or not isinstance(manifest.get("assets"), list):
        raise FlickyContentError("Flicky asset manifest is unsupported")
    image = rom.read_bytes()
    for asset in manifest["assets"]:
        try:
            relative = PurePosixPath(asset["path"])
            # retrolarium.assets names the file offset; source 3.0 its address.
            address = asset["offset"] if "offset" in asset else asset["address"]
            address = int(address, 0) if isinstance(address, str) else address
            size = asset["size"]
            expected_sha1 = asset["sha1"]
        except (KeyError, TypeError, ValueError) as exc:
            raise FlickyContentError("invalid Flicky asset entry") from exc
        if (
            relative.is_absolute()
            or PureWindowsPath(asset["path"]).is_absolute()
            or "\\" in asset["path"]
            or ".." in relative.parts
            or not relative.parts
            or not isinstance(size, int)
            or size <= 0
            or address < 0
            or address + size > len(image)
        ):
            raise FlickyContentError(f"invalid Flicky asset range: {relative}")
        content = image[address : address + size]
        if hashlib.sha1(content).hexdigest() != expected_sha1:
            raise FlickyContentError(f"Flicky asset hash differs: {relative}")
        target = snapshot / "data" / Path(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def _shared_palette_source(root: Path) -> str:
    path = root / SHARED_PALETTE_SOURCE
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _expand_shared_palette(snapshot: Path) -> str | None:
    """Give the Studio scene reader its word table in the local snapshot."""
    source = _shared_palette_source(snapshot)
    match = SHARED_PALETTE_INCLUDE.search(source)
    if match is None:
        return None
    payload = (snapshot / SHARED_PALETTE_ASSET).read_bytes()
    if not payload or len(payload) % 2:
        raise FlickyContentError("Flicky shared palette must contain big-endian words")
    words = [f"${int.from_bytes(payload[i : i + 2], 'big'):04X}" for i in range(0, len(payload), 2)]
    rows = [", ".join(words[i : i + 8]) for i in range(0, len(words), 8)]
    table = match[1] + "dc.w " + "\n                dc.w ".join(rows)
    path = snapshot / SHARED_PALETTE_SOURCE
    original_hash = _sha256(path)
    path.write_text(
        source[: match.start()] + table + source[match.end() :],
        encoding="utf-8",
        newline="\n",
    )
    return original_hash


def _snapshot_files(root: Path, files: list[Path]) -> dict[str, str]:
    return {relative.as_posix(): _sha256(root / relative) for relative in files}


def _validate_snapshot(source: Path) -> None:
    try:
        record = json.loads((source / SNAPSHOT_RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FlickyContentError(f"cannot read Flicky snapshot record: {exc}") from exc
    if (
        record.get("schema") != "retrolarium.flicky-source-snapshot"
        or record.get("schema_version") != 1
        or record.get("canonical_sha256") != CANONICAL_SHA256
        or not isinstance(record.get("files"), dict)
    ):
        raise FlickyContentError("Flicky snapshot record is unsupported")
    for name, expected in record["files"].items():
        relative = PurePosixPath(name)
        if (
            relative.is_absolute()
            or PureWindowsPath(name).is_absolute()
            or "\\" in name
            or ".." in relative.parts
            or not relative.parts
        ):
            raise FlickyContentError(f"unsafe Flicky snapshot path: {name}")
        path = source.joinpath(*relative.parts)
        if (
            not path.resolve().is_relative_to(source.resolve())
            or not path.is_file()
            or path.is_symlink()
            or _sha256(path) != expected
        ):
            raise FlickyContentError(f"Flicky source snapshot changed: {name}")


def import_flicky_source(source_root: Path, canonical_rom: Path, project_root: Path) -> dict[str, object]:
    """Create a self-contained source/workspace copy without touching source_root."""

    source_root = source_root.resolve()
    canonical_rom = canonical_rom.resolve()
    project_root = project_root.resolve()
    _canonical_rom(canonical_rom)
    files = _tracked_files(source_root)
    destination = project_root / SOURCE_DIRECTORY
    try:
        source_snapshot.require_new_snapshot(destination)
    except source_snapshot.SnapshotError as exc:
        raise FlickyContentError(str(exc)) from exc
    project_root.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".flicky-import-", dir=project_root))
    try:
        for relative in files:
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_root / relative, target)
        shutil.copy2(canonical_rom, staging / ROM_NAME)
        _extract_assets(staging, staging / ROM_NAME)
        shared_palette_source_hash = _expand_shared_palette(staging)
        try:
            initialize_workspace(staging)
        except FlickyWorkspaceError as exc:
            raise FlickyContentError(str(exc)) from exc
        levels_path = staging / WORKSPACE_FILES["level_layouts"]
        levels = json.loads(levels_path.read_text(encoding="utf-8"))
        levels["bonus_placements"] = export_bonus_placements(staging)
        levels["attract_demos"] = export_attract_demos(staging)
        levels_path.write_text(json.dumps(levels, indent=2) + "\n", encoding="utf-8", newline="\n")
        sequences_path = staging / WORKSPACE_FILES["graphics_sequences"]
        sequences = json.loads(sequences_path.read_text(encoding="utf-8"))
        sequences["bonus_motion"] = export_bonus_motion(staging)
        sequences_path.write_text(json.dumps(sequences, indent=2) + "\n", encoding="utf-8", newline="\n")
        semantics_path = staging / WORKSPACE_FILES["graphics_semantics"]
        semantics = json.loads(semantics_path.read_text(encoding="utf-8"))
        semantics["title_layout"] = export_title_layout(staging)
        semantics_path.write_text(json.dumps(semantics, indent=2) + "\n", encoding="utf-8", newline="\n")
        for relative in WORKSPACE_FILES.values():
            if not (staging / relative).is_file():
                raise FlickyContentError(f"Flicky workspace missing {relative}")
        asset_manifest = json.loads((staging / "assets/manifest.json").read_text(encoding="utf-8"))
        asset_files = [Path("data", *PurePosixPath(item["path"]).parts) for item in asset_manifest["assets"]]
        snapshot_record = {
            "schema": "retrolarium.flicky-source-snapshot",
            "schema_version": 1,
            "canonical_sha256": CANONICAL_SHA256,
            "files": _snapshot_files(staging, files + asset_files),
        }
        if shared_palette_source_hash is not None:
            snapshot_record["shared_palette_source_sha256"] = shared_palette_source_hash
        (staging / SNAPSHOT_RECORD).write_text(
            json.dumps(snapshot_record, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        staging.rename(destination)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return {
        "source": str(destination),
        "source_sha256": CANONICAL_SHA256,
        "tracked_files": len(files),
        "documents": WORKSPACE_FILES.copy(),
    }


def _same_document(a: Path, b: Path) -> bool:
    """Whether two workspace documents hold the same: JSON by its values (the
    studio saves it in its own layout), anything else byte for byte."""
    if not a.is_file() or not b.is_file():
        return False
    if a.suffix == ".json":
        try:
            return json.loads(a.read_text(encoding="utf-8")) == json.loads(b.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
    return a.read_bytes() == b.read_bytes()


def _rename(source: Path, target: Path) -> None:
    """Rename a folder; Windows refuses while a scanner still reads files
    just written in it, so a refusal is tried again for a few seconds."""
    for attempt in range(40):
        try:
            source.rename(target)
            return
        except PermissionError:
            if attempt == 39:
                raise
            time.sleep(0.25)


def refresh_flicky_source(source_root: Path, project_root: Path, original: Path) -> list[str] | None:
    """Move a snapshot imported from an older source to the repository's
    current one, carrying the workspace documents edited in it; None when the
    snapshot already holds the repository's files.

    `original` holds the documents as the snapshot first had them. An edited
    document moves over when the newer source gives the same document
    unedited; one the newer source changes too stops the refresh, and the
    snapshot stays as it is. The replaced snapshot is kept beside the new one
    (flicky-source.before-refresh), and `original` gets the newer documents."""

    source_root, project_root = source_root.resolve(), project_root.resolve()
    snapshot = project_root / SOURCE_DIRECTORY
    record = json.loads((snapshot / SNAPSHOT_RECORD).read_text(encoding="utf-8"))
    manifest = json.loads((snapshot / "assets/manifest.json").read_text(encoding="utf-8"))
    assets = {Path("data", *PurePosixPath(item["path"]).parts).as_posix() for item in manifest.get("assets", [])}
    imported = {name: digest for name, digest in record.get("files", {}).items() if name not in assets}
    if original_hash := record.get("shared_palette_source_sha256"):
        imported[SHARED_PALETTE_SOURCE] = original_hash
    current = _snapshot_files(source_root, _tracked_files(source_root))
    if imported == current and not SHARED_PALETTE_INCLUDE.search(_shared_palette_source(snapshot)):
        return None
    staging = Path(tempfile.mkdtemp(prefix=".flicky-refresh-", dir=project_root))
    try:
        import_flicky_source(source_root, snapshot / ROM_NAME, staging)
        fresh = staging / SOURCE_DIRECTORY
        baselines = {relative: (fresh / relative).read_bytes() for relative in WORKSPACE_FILES.values()}
        carried, conflicts = [], []
        for relative in WORKSPACE_FILES.values():
            mine = snapshot / relative
            if not mine.is_file() or _same_document(mine, original / relative):
                continue
            if _same_document(original / relative, fresh / relative):
                shutil.copyfile(mine, fresh / relative)
                carried.append(relative)
            else:
                conflicts.append(relative)
        if conflicts:
            raise FlickyContentError(
                "the game's source changed under edited documents ("
                + ", ".join(conflicts)
                + "); the project keeps its older source, which this kit cannot build"
            )
        try:
            validate_workspace(fresh)
        except FlickyWorkspaceError as exc:
            raise FlickyContentError(f"the edits do not fit the game's current source: {exc}") from exc
        try:
            source_snapshot.replace(snapshot, fresh, move=_rename)
        except (source_snapshot.SnapshotError, OSError) as exc:
            raise FlickyContentError(str(exc)) from exc
        for relative, data in baselines.items():
            (original / relative).parent.mkdir(parents=True, exist_ok=True)
            (original / relative).write_bytes(data)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return carried


def validate_flicky_source_snapshot(project_root: Path) -> dict[str, str]:
    """Check pinned source inputs and all five edited workspace artifacts."""

    source = project_root.resolve() / SOURCE_DIRECTORY
    _canonical_rom(source / ROM_NAME)
    _validate_snapshot(source)
    for relative in WORKSPACE_FILES.values():
        if not (source / relative).is_file():
            raise FlickyContentError(f"Flicky workspace missing {relative}")
    sequences = json.loads((source / WORKSPACE_FILES["graphics_sequences"]).read_text(encoding="utf-8"))
    validate_bonus_motion(sequences, source)
    levels = json.loads((source / WORKSPACE_FILES["level_layouts"]).read_text(encoding="utf-8"))
    validate_bonus_placements(levels, source)
    validate_attract_demos(levels, source)
    semantics = json.loads((source / WORKSPACE_FILES["graphics_semantics"]).read_text(encoding="utf-8"))
    validate_title_layout(semantics, source)
    try:
        validate_workspace(source)
    except FlickyWorkspaceError as exc:
        raise FlickyContentError(str(exc)) from exc
    return {key: _sha256(source / relative) for key, relative in WORKSPACE_FILES.items()}


def build_flicky_source_snapshot(
    project_root: Path,
    *,
    native_writer: Path | None = None,
) -> dict[str, object]:
    """Build edited Flicky documents in the imported snapshot and publish a ROM."""

    project_root = project_root.resolve()
    source = project_root / SOURCE_DIRECTORY
    document_hashes = validate_flicky_source_snapshot(project_root)
    # AS and p2bin are the kit's own (the megadrive suite), not the game's.
    try:
        tools = materialize_build_toolchain("megadrive")
        as_bin, p2bin = tools.command("asl"), tools.command("p2bin")
    except BuildToolchainError as exc:
        raise FlickyContentError(f"Flicky assembler tools are unavailable: {exc}") from exc
    selected_writer = (
        native_writer
        or os.environ.get("RETROLARIUM_FLICKY_LEVEL_WRITER")
        or shutil.which("retrolarium-flicky-level-writer")
    )
    if not selected_writer:
        raise FlickyContentError(
            "native Flicky level writer is required; pass "
            "--flicky-level-writer, set RETROLARIUM_FLICKY_LEVEL_WRITER, "
            "or install it on PATH"
        )
    writer = Path(selected_writer).resolve()
    if not writer.is_file():
        raise FlickyContentError(f"native Flicky level writer is missing: {writer}")
    # The snapshot's own scripts build it: only those of the repository the
    # kit downloaded and verified, unchanged (or an unverified one the user
    # accepts), and only with the user's consent.
    authorize_scripts(source, ["scripts/run.py"])
    try:
        build_content(source, as_bin=as_bin, p2bin=p2bin, level_writer=writer)
    except (FlickyWorkspaceError, subprocess.CalledProcessError) as exc:
        raise FlickyContentError(str(exc)) from exc
    built = source / "build/content/flicky.bin"
    if not built.is_file() or built.stat().st_size != CANONICAL_SIZE:
        raise FlickyContentError("Flicky content build did not produce a 128 KiB ROM")
    output_dir = project_root / "build"
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / "flicky-edited.bin"
    descriptor, temporary_name = tempfile.mkstemp(prefix=".flicky-", suffix=".bin", dir=output_dir)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            # The source assembler leaves the canonical header checksum in
            # place after edits. The tested MAME boot path rejects it, so publish a
            # stamped ROM; the zero-edit image stays byte-for-byte canonical.
            stream.write(stamp_cartridge_checksum(built.read_bytes()))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    return {
        "artifact": str(output),
        "size": output.stat().st_size,
        "sha256": _sha256(output),
        "source_sha256": CANONICAL_SHA256,
        "documents": document_hashes,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="operation", required=True)
    importing = subcommands.add_parser("import", help="create isolated source snapshot")
    importing.add_argument("source_root", type=Path)
    importing.add_argument("canonical_rom", type=Path)
    importing.add_argument("project_root", type=Path)
    building = subcommands.add_parser("build", help="build imported Flicky documents")
    building.add_argument("project_root", type=Path)
    building.add_argument("--native-writer", type=Path)
    args = parser.parse_args()
    if args.operation == "import":
        result = import_flicky_source(args.source_root, args.canonical_rom, args.project_root)
    else:
        result = build_flicky_source_snapshot(args.project_root, native_writer=args.native_writer)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
