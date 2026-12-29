"""A game repository copied into a project to be edited and rebuilt.

Some games are edited by changing their source and assembling it again
rather than by patching their ROM. Such a project keeps a snapshot: the
repository's tracked files under the folders the build needs, the user's ROM,
the data the build cuts out of it, and the documents the studio edits. The
repository itself is never written.

The snapshot carries a record (`retrolarium-source-snapshot.json`): the
revision, the ROM's SHA-256 and the SHA-256 of every file copied or cut, so
a snapshot whose source was changed by hand is refused. Documents are not in
the record; they are the edits.

When the repository moves on (a newer release), `refresh` builds a snapshot
of the current source and carries each edited document over, provided the
new source gives that document unedited as the old one did; the documents as
first exported (kept by the caller in `original`) tell which are edited.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import stat
import tempfile
import time
from typing import Callable, Iterable
import uuid

from retrolarium_kit.core.git_index import list_files
from retrolarium_kit.core.file_io import atomic_write
from retrolarium_kit.core.errors import KitError


RECORD = "retrolarium-source-snapshot.json"
SCHEMA = "retrolarium.source-snapshot"


class SnapshotError(ValueError, KitError):
    """A snapshot cannot be made, refreshed or trusted."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe(name: str) -> PurePosixPath:
    if not isinstance(name, str) or not name or name == ".":
        raise SnapshotError("source path must be a nonempty relative file name")
    portable = PurePosixPath(name)
    if portable.is_absolute() or bool(PureWindowsPath(name).drive) or "\\" in name or ".." in portable.parts:
        raise SnapshotError(f"unsafe source path: {name}")
    return portable


def tracked_files(source_root: Path, folders: Iterable[str]) -> list[str]:
    """The repository's files under `folders`: Git's list in a checkout; in a
    downloaded archive (no .git), the files there but ROM slices (*.bin) and
    Python caches."""
    folders = list(folders)
    if (source_root / ".git").exists():
        result = list_files(source_root, folders)
        if result.returncode:
            raise SnapshotError(f"{source_root} is not a readable Git checkout")
        names = [os.fsdecode(raw) for raw in result.stdout.split(b"\0") if raw]
    else:
        names = sorted(
            path.relative_to(source_root).as_posix()
            for folder in folders
            if (source_root / folder).is_dir()
            for path in (source_root / folder).rglob("*")
            if path.is_file() and path.suffix != ".bin" and "__pycache__" not in path.parts
        )
    for name in names:
        path = source_root.joinpath(*_safe(name).parts)
        if path.is_symlink() or not path.is_file():
            raise SnapshotError(f"source file is missing or a link: {name}")
    if not names:
        raise SnapshotError(f"{source_root} has no files under {', '.join(folders)}")
    return names


def same_document(a: Path, b: Path) -> bool:
    """Whether two documents hold the same: JSON by its values (the studio
    saves it in its own layout), anything else byte for byte."""
    if not a.is_file() or not b.is_file():
        return False
    if a.suffix == ".json":
        try:
            return json.loads(a.read_text(encoding="utf-8")) == json.loads(b.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
    return a.read_bytes() == b.read_bytes()


def rename(source: Path, target: Path) -> None:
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


def backup_path(snapshot: Path) -> Path:
    return snapshot.with_name(snapshot.name + ".before-refresh")


def require_new_snapshot(snapshot: Path) -> None:
    """Never create a clean project over an interrupted refresh's only copy."""
    if snapshot.exists() or snapshot.is_symlink():
        raise SnapshotError(f"the snapshot already exists: {snapshot}")
    backup = backup_path(snapshot)
    if backup.exists() or backup.is_symlink():
        raise SnapshotError(f"saved edits remain in {backup}; run studio prepare to restore them first")


def recover(snapshot: Path) -> bool:
    """Restore an interrupted swap before the caller validates or refreshes it."""
    if snapshot.exists() or snapshot.is_symlink():
        return False
    backup = backup_path(snapshot)
    if not backup.exists() and not backup.is_symlink():
        return False
    if backup.is_symlink() or not backup.is_dir():
        raise SnapshotError(f"the saved snapshot is not a directory: {backup}")
    try:
        rename(backup, snapshot)
    except OSError as exc:
        raise SnapshotError(
            f"cannot restore the snapshot; saved edits remain in {backup}; "
            "close programs holding its files and retry studio prepare"
        ) from exc
    return True


def _tree_files(root: Path) -> dict[str, str] | None:
    """Compare ordinary snapshot trees conservatively, without following links."""
    result = {}
    try:
        pending = [root]
        while pending:
            directory = pending.pop()
            if not stat.S_ISDIR(directory.lstat().st_mode):
                return None
            for path in directory.iterdir():
                before = path.lstat()
                name = path.relative_to(root).as_posix()
                if stat.S_ISDIR(before.st_mode):
                    result[name + "/"] = "directory:" + str(stat.S_IMODE(before.st_mode))
                    pending.append(path)
                elif stat.S_ISREG(before.st_mode):
                    result[name] = str(stat.S_IMODE(before.st_mode)) + ":" + sha256_file(path)
                    after = path.lstat()
                    if (before.st_ino, before.st_size, before.st_mtime_ns) != (
                        after.st_ino,
                        after.st_size,
                        after.st_mtime_ns,
                    ):
                        return None
                else:
                    return None
    except OSError:
        return None
    return result


def replace(snapshot: Path, fresh: Path, move: Callable[[Path, Path], None] | None = None) -> None:
    """Swap changed snapshots; identical refreshes do not rotate backups.

    Unique earlier edits and failed swaps remain recoverable. The caller owns
    the fresh staging tree and cleans it up even when this operation is a no-op.
    Existing backup archives are never pruned here.
    """
    backup = backup_path(snapshot)
    if backup.exists() or backup.is_symlink():
        if backup.is_symlink() or not backup.is_dir():
            raise SnapshotError(f"the saved snapshot is not a directory: {backup}")
    current_files = _tree_files(snapshot)
    if current_files is not None and current_files == _tree_files(fresh):
        return
    move = move or rename
    if backup.exists() or backup.is_symlink():
        archived = backup.with_name(backup.name + "-" + uuid.uuid4().hex)
        move(backup, archived)
    move(snapshot, backup)
    try:
        move(fresh, snapshot)
    except OSError:
        try:
            move(backup, snapshot)
        except OSError as exc:
            raise SnapshotError(
                f"snapshot refresh and rollback failed; saved edits remain in {backup}; "
                "close programs holding its files and retry studio prepare"
            ) from exc
        raise


def create(
    source_root: Path,
    rom: Path,
    destination: Path,
    *,
    folders: Iterable[str],
    revision: str,
    rom_name: str,
    cut: Callable[[Path, Path], list[str]],
    export: Callable[[Path], None],
) -> list[str]:
    """Make the snapshot at `destination` (which must not exist): copy the
    tracked files, the ROM (as `rom_name`), let `cut(snapshot, rom)` cut the
    build's data out of it (returning the files it wrote) and
    `export(snapshot)` write the documents. Returns the files recorded."""
    source_root, destination = source_root.resolve(), destination.resolve()
    require_new_snapshot(destination)
    _safe(rom_name)
    names = tracked_files(source_root, folders)
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".snapshot-", dir=destination.parent))
    try:
        for name in names:
            target = staging.joinpath(*_safe(name).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_root / name, target)
        shutil.copy2(rom, staging / rom_name)
        recorded = names + [rom_name] + cut(staging, staging / rom_name)
        export(staging)
        record = {
            "schema": SCHEMA,
            "schema_version": 1,
            "revision": revision,
            "rom": rom_name,
            "rom_sha256": sha256_file(staging / rom_name),
            "source_files": sorted(names),
            "files": {name: sha256_file(staging.joinpath(*_safe(name).parts)) for name in sorted(set(recorded))},
        }
        (staging / RECORD).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
        rename(staging, destination)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    return sorted(set(recorded))


def load_record(snapshot: Path) -> dict:
    try:
        record = json.loads((snapshot / RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SnapshotError(f"cannot read the snapshot record: {exc}") from exc
    if (
        not isinstance(record, dict)
        or record.get("schema") != SCHEMA
        or record.get("schema_version") != 1
        or not isinstance(record.get("files"), dict)
    ):
        raise SnapshotError("the snapshot record is not a retrolarium.source-snapshot v1")
    _safe(record.get("rom"))
    if record["rom"] not in record["files"] or not isinstance(record.get("revision"), str):
        raise SnapshotError("the snapshot record has no recorded ROM or revision")
    for name in record["files"]:
        _safe(name)
    return record


def verify(snapshot: Path) -> dict:
    """The record, once every recorded file is checked unchanged."""
    record = load_record(snapshot)
    for name, digest in record["files"].items():
        path = snapshot.joinpath(*_safe(name).parts)
        if not path.is_file() or path.is_symlink() or sha256_file(path) != digest:
            raise SnapshotError(f"the snapshot's source changed: {name}")
    return record


def current(snapshot: Path, source_root: Path, folders: Iterable[str]) -> bool:
    """Whether the snapshot holds the repository's tracked files as they are."""
    record = load_record(snapshot)
    names = tracked_files(source_root, folders)
    # Older records do not distinguish copied source from extracted assets.
    # Refresh once instead of guessing which files may have been deleted.
    return record.get("source_files") == sorted(names) and all(
        record["files"].get(name) == sha256_file(source_root / name) for name in names
    )


_PENDING = ".pending-originals.json"


def finish_refresh(snapshot: Path, original: Path, documents: Iterable[str]) -> None:
    """Replay only known documents. Leave the journal until every write succeeds."""
    journal = snapshot / _PENDING
    if not journal.exists():
        return
    try:
        pending = json.loads(journal.read_bytes())
        allowed = set(documents)
        if not isinstance(pending, dict) or not pending.keys() <= allowed:
            raise ValueError("unexpected document list")
        decoded = {name: base64.b64decode(value, validate=True) for name, value in pending.items()}
    except (TypeError, ValueError) as exc:
        raise SnapshotError(f"invalid pending originals: {exc}") from exc
    for name, data in decoded.items():
        path = original.joinpath(*_safe(name).parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, data)
    journal.unlink()


def publish(
    snapshot: Path,
    fresh: Path,
    original: Path,
    baselines: dict[str, bytes],
    move: Callable[[Path, Path], None] | None = None,
) -> None:
    """Carry the pristine documents through the same rename as the edits."""
    pending = {
        name: base64.b64encode(data).decode("ascii")
        for name, data in baselines.items()
        if not (original / name).is_file() or (original / name).read_bytes() != data
    }
    if pending:
        current = _tree_files(snapshot)
        same = current is not None and current == _tree_files(fresh)
        atomic_write((snapshot if same else fresh) / _PENDING, json.dumps(pending).encode())
        if same:
            finish_refresh(snapshot, original, baselines)
            return
    replace(snapshot, fresh, move=move)
    finish_refresh(snapshot, original, baselines)


def refresh(
    snapshot: Path,
    original: Path,
    documents: Iterable[str],
    remake: Callable[[Path], None],
    check: Callable[[Path], None],
    merge_document: Callable[[Path, Path, Path], bytes | None] | None = None,
) -> list[str]:
    """Replace `snapshot` with one of the current source, made by
    `remake(staging)`, carrying the edited documents over; `check(fresh)`
    must accept the carried edits. A document the new source changes under
    an edit stops the refresh. The old snapshot is kept beside the new one
    (`<name>.before-refresh`) and `original` gets the new documents. An optional
    caller-supplied merge can return a migrated edited document for a changed
    baseline, or None to retain the conflict. It runs only in staging; validation
    must accept its result before any current snapshot is replaced."""
    documents = list(documents)
    finish_refresh(snapshot, original, documents)
    staging = Path(tempfile.mkdtemp(prefix=".snapshot-refresh-", dir=snapshot.parent))
    try:
        fresh = staging / snapshot.name
        remake(fresh)
        baselines = {relative: (fresh / relative).read_bytes() for relative in documents}
        carried, conflicts = [], []
        for relative in documents:
            mine = snapshot / relative
            if not mine.is_file() or same_document(mine, original / relative):
                continue
            if same_document(original / relative, fresh / relative):
                shutil.copyfile(mine, fresh / relative)
                carried.append(relative)
            else:
                merged = merge_document(mine, original / relative, fresh / relative) if merge_document else None
                if merged is None:
                    conflicts.append(relative)
                else:
                    (fresh / relative).write_bytes(merged)
                    carried.append(relative)
        if conflicts:
            raise SnapshotError(
                "the game's source changed under edited documents ("
                + ", ".join(conflicts)
                + "); the project keeps its older source"
            )
        check(fresh)
        publish(snapshot, fresh, original, baselines)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return carried
