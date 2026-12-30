"""A game repository's descriptor: the .rlj at the root of a disassembly.

The descriptor (schema "retrolarium.game") names the game and its kit
profile, the revisions the repository builds (each with the ROM file it
expects at the root) and the repository's asset split. A revision may also
be an image the repository builds itself from another revision's ROM (an
expanded layout, say): its [revisions.build] names that revision and the
command, and the kit runs it when the image is missing. The studio's views
are the kit's, one set per profile (studio/views/<profile>.toml), so the
repositories do not each carry a copy. The descriptor is tracked in the
repository; nothing it leads to is:

- the ROM copies at the root (the repository ignores them already);
- hack/<revision>/: the documents the studio edits, created from the ROM the
  first time and laid over it on build (ignored: they hold game data);
- .retrolarium/<revision>/: the project generated for the studio and every
  build, trace and cache (ignored).

Games rebuilt from their source (Flicky, Alien Soldier; see
source_games.py) work differently: each revision gets a snapshot of the
repository in .retrolarium/<revision>/<snapshot folder>, and the edited
documents are inside it.

Opening a revision ("prepare") checks its ROM, splits the repository's
assets when they are missing (no make needed): a [split] that names the
assets manifest (retrolarium.assets, core/assets.py) is split by the kit
itself, an older [split] command runs with the kit's own Python. It then
creates hack/<revision> and writes the generated project the studio opens.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from typing import Any, Mapping
from importlib import resources

from retrolarium_kit.core.git_index import list_files
from retrolarium_kit.core.authoring import AuthoringError
from retrolarium_kit.core.file_io import atomic_write
from retrolarium_kit.core.errors import BUILD_TIMEOUT, KitError
from retrolarium_kit.core import repository_trust, source_snapshot
from retrolarium_kit.core.self_command import child_environment
from retrolarium_kit.studio.source_games import SourceGame, source_game


SCHEMA = "retrolarium.game"
SCHEMA_VERSION = 1
WORKSPACE_DIRECTORY = ".retrolarium"
HACK_DIRECTORY = "hack"
# How long a repository's split, check or build script may run, in seconds:
# the kit's BUILD_TIMEOUT (core/errors.py). The Studio waits 20 minutes for the
# kit as a backstop, so keep this below that.
SCRIPT_TIMEOUT = BUILD_TIMEOUT
# The record of the last legacy split check or split that succeeded, in the
# workspace: what lets a status read say "ok" without running the check.
SPLIT_MARKER = "split-ok.json"
PLATFORMS = frozenset({"nes", "snes", "megadrive"})


class GameRepositoryError(AuthoringError):
    """A game descriptor or one of its revisions cannot be used."""


@dataclass(frozen=True)
class Revision:
    id: str
    label: str
    rom: str
    sha256: str
    # A revision the repository builds: the revision whose ROM it starts
    # from and the command ({rom}: that ROM, {output}: this revision's).
    built_from: str | None = None
    build: tuple[str, ...] = ()


@dataclass(frozen=True)
class GameDescriptor:
    path: Path
    root: Path
    id: str
    name: str
    platform: str
    profile: str
    revisions: tuple[Revision, ...]
    split: Mapping[str, Any] | None
    workspace: Mapping[str, Any]
    source_mode: str = "rom"
    descriptor_sha256: str | None = None

    def revision(self, revision_id: str) -> Revision:
        for revision in self.revisions:
            if revision.id == revision_id:
                return revision
        raise GameRepositoryError(f"{self.name} has no revision {revision_id!r}")


def _string(value: object, context: str) -> str:
    if not isinstance(value, str) or not value:
        raise GameRepositoryError(f"{context} must be a non-empty string")
    return value


def _identifier(value: object, context: str) -> str:
    """An id that names files (the generated project): letters, digits, '-'
    and '_' only, so it cannot lead out of its folder."""
    text = _string(value, context)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", text):
        raise GameRepositoryError(f"{context} must be letters, digits, '-' and '_': {text!r}")
    return text


def _relative(value: object, context: str) -> str:
    text = _string(value, context)
    path = PurePosixPath(text)
    if "\\" in text or path.is_absolute() or ".." in path.parts or ":" in text.split("/")[0]:
        raise GameRepositoryError(f"{context} must be a relative path inside the repository")
    return text


def _command(value: object, context: str) -> list[str]:
    if not isinstance(value, list) or not value or any(not isinstance(item, str) for item in value):
        raise GameRepositoryError(f"{context} must be a list of strings: a script and its arguments")
    _relative(value[0], f"{context}[0]")
    return list(value)


def profile_views(profile_id: str) -> Mapping[str, Any]:
    """The studio views of a profile: its [workspace] with its tabs."""
    view_file = resources.files("retrolarium_kit.studio") / "views" / f"{profile_id}.toml"
    try:
        workspace = tomllib.loads(view_file.read_text(encoding="utf-8")).get("workspace")
    except FileNotFoundError:
        raise GameRepositoryError(f"the kit has no studio views for the {profile_id} profile") from None
    if not isinstance(workspace, Mapping) or not isinstance(workspace.get("tabs"), list):
        raise GameRepositoryError(f"the {profile_id} views need [workspace] with [[workspace.tabs]]")
    return workspace


def is_descriptor(path: Path) -> bool:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8")).get("schema") == SCHEMA
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        return False


def load_descriptor(path: Path) -> GameDescriptor:
    path = path.resolve()
    try:
        payload = path.read_bytes()
        raw = tomllib.loads(payload.decode("utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        raise GameRepositoryError(f"cannot read {path.name}: {exc}") from exc
    if raw.get("schema") != SCHEMA or raw.get("schema_version") != SCHEMA_VERSION:
        raise GameRepositoryError(f"{path.name} is not a {SCHEMA} v{SCHEMA_VERSION} descriptor")
    game = raw.get("game")
    if not isinstance(game, Mapping):
        raise GameRepositoryError("the descriptor needs a [game] table")
    platform = _string(game.get("platform"), "game.platform")
    if platform not in PLATFORMS:
        raise GameRepositoryError(f"game.platform must be one of {sorted(PLATFORMS)}")
    profile_id = _string(game.get("profile"), "game.profile")
    built_from_source = source_game(profile_id)
    if built_from_source is not None:
        try:
            shas = built_from_source.revisions(path.parent)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise GameRepositoryError(f"cannot load revisions for {path.name}: {exc}") from exc
    else:
        profile = _profile_by_id(path.parent, profile_id)
        shas = {revision.revision_id: revision.sha256 for revision in profile.revisions}
    revisions = []
    for index, item in enumerate(raw.get("revisions") or []):
        if (
            not isinstance(item, Mapping)
            or not {"id", "label", "rom"} <= set(item)
            or set(item) - {"id", "label", "rom", "build"}
        ):
            raise GameRepositoryError(f"revisions[{index}] needs id, label and rom, and may have build")
        revision_id = _identifier(item["id"], f"revisions[{index}].id")
        if revision_id not in shas:
            raise GameRepositoryError(f"revisions[{index}].id {revision_id!r} is not a {profile_id} revision")
        built_from, build = None, ()
        if "build" in item:
            spec = item["build"]
            if not isinstance(spec, Mapping) or set(spec) != {"from", "command"}:
                raise GameRepositoryError(f"revisions[{index}].build needs from and command")
            built_from = _string(spec["from"], f"revisions[{index}].build.from")
            build = tuple(_command(spec["command"], f"revisions[{index}].build.command"))
        revisions.append(
            Revision(
                revision_id,
                _string(item["label"], f"revisions[{index}].label"),
                _relative(item["rom"], f"revisions[{index}].rom"),
                shas[revision_id],
                built_from,
                build,
            )
        )
    if not revisions:
        raise GameRepositoryError("the descriptor lists no revisions")
    known_ids = {revision.id for revision in revisions}
    for revision in revisions:
        if revision.built_from is not None and (
            revision.built_from not in known_ids
            or next(r for r in revisions if r.id == revision.built_from).built_from is not None
        ):
            raise GameRepositoryError(f"{revision.id} must be built from a dumped revision of the descriptor")
    split = raw.get("split")
    if split is not None:
        # Either the kit splits the repository's assets manifest
        # (retrolarium.assets, core/assets.py), or the repository runs its own
        # command (descriptors of releases before the manifest).
        if not isinstance(split, Mapping) or "revision" not in split:
            raise GameRepositoryError("split needs a revision")
        if "manifest" in split:
            if set(split) - {"revision", "manifest", "image"}:
                raise GameRepositoryError("a manifest split has revision, manifest and may have image")
            _relative(split["manifest"], "split.manifest")
            if "image" in split:
                _string(split["image"], "split.image")
        elif not {"command"} <= set(split) or set(split) - {"revision", "command", "check"}:
            raise GameRepositoryError("split needs manifest, or command and may have check")
        else:
            _command(split["command"], "split.command")
            if "check" in split:
                _command(split["check"], "split.check")
        if _string(split["revision"], "split.revision") not in {r.id for r in revisions}:
            raise GameRepositoryError("split.revision must be one of the revisions")
    if "workspace" in raw:
        raise GameRepositoryError(
            f"{path.name}: the studio views come from the kit now; remove [workspace] from the descriptor"
        )
    workspace = profile_views(profile_id)
    for tab in workspace["tabs"]:
        only = tab.get("revisions") if isinstance(tab, Mapping) else None
        if only is not None and (not isinstance(only, list) or not only or not set(only) <= set(shas)):
            raise GameRepositoryError(
                f"{profile_id} view {tab.get('id')!r}: revisions must list revisions of the profile"
            )
    return GameDescriptor(
        path,
        path.parent,
        _identifier(game.get("id"), "game.id"),
        _string(game.get("name"), "game.name"),
        platform,
        profile_id,
        tuple(revisions),
        split,
        workspace,
        built_from_source.mode if built_from_source else "rom",
        hashlib.sha256(payload).hexdigest(),
    )


def _profile_by_id(root: Path, profile_id: str):
    """The game profile a repository keeps, which its descriptor names
    ("pacman.v1")."""
    from retrolarium_kit.core.game_profiles import PROFILE_PATH, repository_profile

    profile = repository_profile(root)
    if profile is None:
        raise GameRepositoryError(f"the repository has no {PROFILE_PATH.as_posix()}, the profile of {profile_id}")
    if f"{profile.game_id}.v{profile.profile_version}" != profile_id:
        raise GameRepositoryError(
            f"{PROFILE_PATH.as_posix()} is the profile of "
            f"{profile.game_id}.v{profile.profile_version}, not {profile_id}"
        )
    return profile


def _extraction_stamp(descriptor: GameDescriptor) -> str:
    """What the originals were taken with: a newer kit that decodes the
    profile differently (new resources, changed codecs) takes them again."""
    from retrolarium_kit import __version__

    profile = _profile_by_id(descriptor.root, descriptor.profile)
    resources = [(item.resource_id, item.codec, item.kind, item.parameters) for item in profile.resources]
    # A version's own resources, overrides and payloads count too.
    revisions = [
        (item.revision_id, item.resources, item.resource_overrides, item.payloads) for item in profile.revisions
    ]
    digest = hashlib.sha256(
        json.dumps([resources, revisions], sort_keys=True, default=repr).encode("utf-8")
    ).hexdigest()
    return f"{__version__} {digest}\n"


def _refresh_document(edited: Path, pristine: Path, original: Path) -> bytes | None:
    from retrolarium_kit.studio.create import merge_bundle

    payload = pristine.read_bytes()
    if edited.read_bytes() == payload:
        return None
    try:
        document = json.loads(edited.read_bytes())
        fresh = json.loads(payload)
        previous = json.loads(original.read_bytes()) if original.is_file() else None
    except ValueError as exc:
        raise GameRepositoryError(f"cannot refresh {edited}: {exc}") from exc
    if document == fresh:
        return None
    if original.is_file() and document == previous:
        return payload
    if all(isinstance(item, dict) and isinstance(item.get("resources"), list) for item in (document, fresh)):
        if merge_bundle(document, fresh, original):
            return (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    elif not original.is_file():
        if not isinstance(document, dict) or not isinstance(fresh, dict) or document.keys() != fresh.keys():
            raise GameRepositoryError(f"cannot update edited document {edited}: incompatible profile")
    elif previous != fresh:
        raise GameRepositoryError(f"cannot update edited document {edited}: incompatible profile")
    return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def identify_rom(path: Path) -> list[dict[str, str]]:
    """Every revision of the repository catalog whose image this file is."""
    return identify_digest(_sha256(path))


def identify_digest(digest: str) -> list[dict[str, str]]:
    """Recognize the original of an edited image without reopening it."""
    return [
        {"game": game_id, "revision": revision["id"], "name": revision["name"]}
        for game_id, entry in repository_catalog()["games"].items()
        for revision in entry["revisions"]
        if revision["sha256"] == digest
    ]


def _build_revision(descriptor: GameDescriptor, revision: Revision) -> dict[str, object] | None:
    """Build a revision the repository makes from another revision's ROM;
    None when it is ready, else why it is not."""
    if not revision.build or _rom_status(descriptor, revision) == "ok":
        return None
    base = descriptor.revision(revision.built_from)
    if _rom_status(descriptor, base) != "ok":
        return {
            "status": "needs-rom",
            "revision": revision.id,
            "label": base.label,
            "rom": base.rom,
            "message": f"{descriptor.name} [{revision.label}] is built from {base.label}: it needs {base.rom}.",
        }
    split = _split_status(descriptor, run=True)
    if split["status"] == "failed":
        return {"status": "build-failed", "revision": revision.id, "message": str(split.get("output", ""))}
    target = descriptor.root / revision.rom
    target.parent.mkdir(parents=True, exist_ok=True)
    command = [part.replace("{output}", str(target)) for part in revision.build]
    result = _run(descriptor, command, descriptor.root / base.rom)
    if result.returncode != 0 or _rom_status(descriptor, revision) != "ok":
        return {
            "status": "build-failed",
            "revision": revision.id,
            "message": f"building {revision.rom} failed: " + (result.stdout + result.stderr)[-2000:],
        }
    return None


def _rom_status(descriptor: GameDescriptor, revision: Revision) -> str:
    rom = descriptor.root / revision.rom
    if not rom.is_file():
        return "missing"
    return "ok" if _sha256(rom) == revision.sha256 else "mismatch"


def _project_path(descriptor: GameDescriptor, revision: Revision) -> Path:
    return descriptor.root / WORKSPACE_DIRECTORY / revision.id / f"{descriptor.id}-{revision.id}.rlj"


def _tabs(descriptor: GameDescriptor, revision: Revision) -> list[Mapping[str, Any]]:
    """The views of one revision: a tab with `revisions` shows only in those."""
    return [tab for tab in descriptor.workspace["tabs"] if revision.id in tab.get("revisions", [revision.id])]


def _documents(descriptor: GameDescriptor, revision: Revision) -> list[tuple[str, str | None]]:
    """The documents the views edit, with the profile resource each holds."""
    seen: dict[str, str | None] = {}
    for tab in _tabs(descriptor, revision):
        document = tab.get("document")
        if isinstance(document, str):
            seen.setdefault(_relative(document, "workspace.tabs.document"), tab.get("resource"))
    return list(seen.items())


def _edits(descriptor: GameDescriptor, revision: Revision) -> Path:
    """Where a revision's edited documents live."""
    game = source_game(descriptor.profile)
    if game is not None:
        return descriptor.root / WORKSPACE_DIRECTORY / revision.id / game.directory
    return descriptor.root / HACK_DIRECTORY / revision.id


def _edited_documents(descriptor: GameDescriptor, revision: Revision) -> list[str]:
    """Every document a revision's project edits: those its views open, and
    for a game rebuilt from source all the documents of its snapshot."""
    game = source_game(descriptor.profile)
    if game is not None:
        return game.documents()
    return [document for document, _resource in _documents(descriptor, revision)]


def _edited(descriptor: GameDescriptor, revision: Revision) -> bool:
    """Whether the edited documents differ from the ones first taken from
    the ROM (kept in .retrolarium/<revision>/original)."""
    hack = _edits(descriptor, revision)
    original = descriptor.root / WORKSPACE_DIRECTORY / revision.id / "original"
    for document in _edited_documents(descriptor, revision):
        edited, pristine = hack / document, original / document
        if not edited.is_file():
            continue
        if not pristine.is_file():
            return True
        if edited.suffix == ".json":
            # The studio saves JSON in its own layout: compare the values.
            try:
                if json.loads(edited.read_text(encoding="utf-8")) != json.loads(pristine.read_text(encoding="utf-8")):
                    return True
                continue
            except (OSError, ValueError):
                return True
        if edited.read_bytes() != pristine.read_bytes():
            return True
    return False


def _run(descriptor: GameDescriptor, command: list[str], rom: Path) -> subprocess.CompletedProcess[str]:
    # The game's scripts ask this kit for its assemblers through RLTOOL.
    arguments = [part.replace("{rom}", str(rom)) for part in command]
    # Only the scripts of the download the kit verified, unchanged, and only
    # with the user's consent.
    ensure_repository_verified(descriptor.root)
    marker = repository_trust.authorize_scripts(descriptor.root, [arguments[0]])
    if marker is not None and descriptor.descriptor_sha256 is not None:
        if marker["scripts"].get(descriptor.path.name) != descriptor.descriptor_sha256:
            raise repository_trust.RepositoryTrustError("the loaded game descriptor differs from the verified download")
    # Bounded: a script that hangs must not hold the Studio's task queue.
    try:
        return subprocess.run(
            [sys.executable, str(descriptor.root / arguments[0]), *arguments[1:]],
            cwd=descriptor.root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=child_environment(),
            timeout=SCRIPT_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        raise GameRepositoryError(f"{arguments[0]} did not finish in {SCRIPT_TIMEOUT // 60} minutes") from None


def _split_status(descriptor: GameDescriptor, *, run: bool) -> dict[str, object]:
    """Whether the repository's split outputs come from the right ROM, and
    the split's own result when `run` asks to make them."""
    split = descriptor.split
    if split is None:
        return {"status": "none"}
    reference = descriptor.revision(split["revision"])
    rom = descriptor.root / reference.rom
    if _rom_status(descriptor, reference) != "ok":
        return {"status": "unavailable", "needs": reference.label, "rom": reference.rom}
    if "manifest" in split:
        from retrolarium_kit.core import assets

        try:
            manifest = assets.load(descriptor.root / split["manifest"], descriptor.root)
            image = split.get("image", split["revision"])
            if not assets.check(manifest, [image]):
                return {"status": "ok"}
            if not run:
                return {"status": "needed"}
            assets.split(manifest, [image], {image: rom}, missing_only=True)
        except assets.AssetsError as exc:
            return {"status": "failed", "output": str(exc)}
        return {"status": "made"}
    marker = descriptor.root / WORKSPACE_DIRECTORY / SPLIT_MARKER
    state = _split_state(descriptor, reference)
    if not run:
        # A legacy check is executable code, which a status read never runs:
        # the split is ok when the last check or split that succeeded was
        # made from this ROM by these scripts and this kit.
        try:
            recorded = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            recorded = None
        return {"status": "ok" if state is not None and recorded == state else "needed"}
    marker.unlink(missing_ok=True)
    if "check" in split and _run(descriptor, split["check"], rom).returncode == 0:
        _write_split_marker(marker, state)
        return {"status": "ok"}
    result = _run(descriptor, split["command"], rom)
    if result.returncode != 0:
        return {"status": "failed", "output": (result.stdout + result.stderr)[-2000:]}
    _write_split_marker(marker, state)
    return {"status": "made"}


def _split_state(descriptor: GameDescriptor, reference: Revision) -> dict[str, str] | None:
    """What a legacy split's outputs depend on: the ROM it splits, the
    repository's scripts (those of the commands among them) and the kit."""
    from retrolarium_kit import __version__

    split = descriptor.split or {}
    commands = [split[key][0] for key in ("check", "command") if key in split]
    try:
        # Bytecode is disposable interpreter output, not split input. Keep the
        # trust checks unchanged, but do not let a cache invalidate this marker.
        scripts = {
            name: digest
            for name, digest in repository_trust.script_files(descriptor.root, commands).items()
            if "__pycache__" not in PurePosixPath(name).parts
        }
    except (repository_trust.RepositoryTrustError, OSError):
        return None
    return {
        "rom_sha256": reference.sha256,
        "scripts_digest": repository_trust.scripts_digest(scripts),
        "kit_version": __version__,
    }


def _write_split_marker(marker: Path, state: dict[str, str] | None) -> None:
    if state is None:
        return
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def revision_statuses(descriptor: GameDescriptor) -> dict[str, object]:
    split = _split_status(descriptor, run=False)
    revisions = []
    for revision in descriptor.revisions:
        project = _project_path(descriptor, revision)
        status = _rom_status(descriptor, revision)
        entry = {
            "id": revision.id,
            "label": revision.label,
            "rom": revision.rom,
            "rom_status": status,
            "edited": _edited(descriptor, revision),
            "project": str(project) if project.is_file() else None,
        }
        if revision.build:
            # "buildable": opening it builds the image from the base's ROM.
            base = descriptor.revision(revision.built_from)
            entry["built_from"] = {"id": base.id, "label": base.label, "rom": base.rom}
            if status != "ok" and _rom_status(descriptor, base) == "ok":
                entry["rom_status"] = "buildable"
        revisions.append(entry)
    return {
        "schema": "retrolarium.game-revisions",
        "game": {"id": descriptor.id, "name": descriptor.name},
        "descriptor": str(descriptor.path),
        "split": split,
        "revisions": revisions,
    }


def _toml(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ", ".join(_toml(item) for item in value) + "]"
    raise GameRepositoryError(f"cannot write {type(value).__name__} to TOML")


def _project_text(descriptor: GameDescriptor, revision: Revision) -> str:
    """The generated project: the descriptor's views over hack/<revision>
    (a game rebuilt from source: over its snapshot)."""
    up = "../.."
    game = source_game(descriptor.profile)
    lines = [
        "# Generated by the Retrolarium Kit from " + descriptor.path.name + "; do not edit.",
        'schema = "retrolarium.project"',
        "schema_version = 1",
        "",
        "[project]",
        f"id = {_toml(descriptor.id + '-' + revision.id)}",
        f"name = {_toml(descriptor.name + ' [' + revision.label + ']')}",
        f"platform = {_toml(descriptor.platform)}",
        f"profile = {_toml(descriptor.profile)}",
        f"source_mode = {_toml(descriptor.source_mode)}",
        "",
        "[source]",
        *([f"manifest = {_toml(game.manifest)}"] if game else [f"rom = {_toml(up + '/' + revision.rom)}"]),
        f"sha256 = {_toml(revision.sha256)}",
        *([] if game else [f"repository = {_toml(up)}"]),
        "",
        "[workspace]",
    ]
    workspace = descriptor.workspace
    for key in ("layout", "startup_tab"):
        if key in workspace:
            lines.append(f"{key} = {_toml(workspace[key])}")
    for tab in _tabs(descriptor, revision):
        lines += ["", "[[workspace.tabs]]"]
        for key, value in tab.items():
            if key in ("resource", "revisions"):
                continue
            if key == "document":
                document = _relative(value, "workspace.tabs.document")
                value = f"{game.directory}/{document}" if game else f"{up}/{HACK_DIRECTORY}/{revision.id}/{document}"
            lines.append(f"{key} = {_toml(value)}")
    lines += [
        "",
        "[operations]",
        'validate = "project.validate"',
        'build = "project.build"',
        'verify = "project.verify"',
        'launch = "project.launch"',
        "",
    ]
    return "\n".join(lines)


def _install_rom(rom: Path, target: Path, expected: str) -> None:
    if target.exists():
        if target.is_file() and _sha256(target) == expected:
            return
        raise GameRepositoryError(f"{target} already exists with different contents; move it before importing")
    data = rom.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise GameRepositoryError(f"{rom} changed during import")
    atomic_write(target, data)


def prepare_revision(descriptor: GameDescriptor, revision_id: str, *, rom: Path | None = None) -> dict[str, object]:
    """Make one revision ready to open and return its generated project."""
    from retrolarium_kit.games.catalog import extract_game

    if _upgrade_download(descriptor.root):
        descriptor = load_descriptor(descriptor.path)
    revision = descriptor.revision(revision_id)
    target = descriptor.root / revision.rom
    if rom is not None:
        # A built revision is given the ROM it is built from.
        given = descriptor.revision(revision.built_from) if revision.build else revision
        if _sha256(rom) != given.sha256:
            matches = identify_rom(rom)
            return {
                "status": "rom-mismatch",
                "revision": revision.id,
                "identified": matches,
                "message": (
                    f"This file is {matches[0]['name']}, not {descriptor.name} [{given.label}]."
                    if matches
                    else "This file is not a ROM the kit knows (or it was changed)."
                ),
            }
        if rom.resolve() != (descriptor.root / given.rom).resolve():
            _install_rom(rom, descriptor.root / given.rom, given.sha256)
    built = _build_revision(descriptor, revision)
    if built is not None:
        return built
    status = _rom_status(descriptor, revision)
    if status != "ok":
        return {
            "status": "needs-rom" if status == "missing" else "rom-mismatch",
            "revision": revision.id,
            "label": revision.label,
            "rom": revision.rom,
            "message": (
                f"{descriptor.name} [{revision.label}] needs its ROM ({revision.rom})."
                if status == "missing"
                else f"{revision.rom} is not {descriptor.name} [{revision.label}]."
            ),
        }
    split = _split_status(descriptor, run=True)
    hack = _edits(descriptor, revision)
    original = descriptor.root / WORKSPACE_DIRECTORY / revision.id / "original"
    created = []
    game = source_game(descriptor.profile)
    if game is not None:
        created = _prepare_source(descriptor, revision, target, original, game)
    else:
        stamp_file = original / ".kit-extraction"
        stamp = _extraction_stamp(descriptor)
        refresh = not stamp_file.is_file() or stamp_file.read_text(encoding="utf-8") != stamp
        original.mkdir(parents=True, exist_ok=True)
        changes: dict[Path, bytes] = {}
        with tempfile.TemporaryDirectory(dir=original) as work:
            for document, resource in _documents(descriptor, revision):
                pristine = original / document
                path = hack / document
                fresh = pristine
                if refresh or not pristine.is_file():
                    fresh = Path(work) / document
                    fresh.parent.mkdir(parents=True, exist_ok=True)
                    extract_game(target, fresh, resource=resource)
                if path.is_file():
                    update = _refresh_document(path, fresh, pristine)
                    if update is not None:
                        changes[path] = update
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    changes[path] = fresh.read_bytes()
                    created.append(f"{HACK_DIRECTORY}/{revision.id}/{document}")
                if fresh != pristine:
                    pristine.parent.mkdir(parents=True, exist_ok=True)
                    changes[pristine] = fresh.read_bytes()
        changes[stamp_file] = stamp.encode("utf-8")
        _replace_documents(changes)
    project = _project_path(descriptor, revision)
    project.parent.mkdir(parents=True, exist_ok=True)
    text = _project_text(descriptor, revision)
    if not project.is_file() or project.read_text(encoding="utf-8") != text:
        project.write_text(text, encoding="utf-8", newline="\n")
    return {
        "status": "ready",
        "revision": revision.id,
        "label": revision.label,
        "project": str(project),
        "split": split,
        "created_documents": created,
    }


def _replace_documents(changes: dict[Path, bytes]) -> None:
    """Read the entire preimage before publishing the first document."""
    before = {path: path.read_bytes() if path.exists() else None for path in changes}
    written = []
    try:
        for path, data in changes.items():
            if before[path] != data:
                atomic_write(path, data)
                written.append(path)
    except OSError as exc:
        failed = []
        for path in reversed(written):
            try:
                if before[path] is None:
                    path.unlink(missing_ok=True)
                else:
                    atomic_write(path, before[path])
            except OSError:
                failed.append(str(path))
        if failed:
            raise GameRepositoryError(f"could not roll back changes to {', '.join(failed)}") from exc
        raise


def reset_revision(descriptor: GameDescriptor, revision_id: str) -> dict[str, object]:
    """Put back the documents a revision had when they were first taken
    from its ROM, discarding its edits."""
    revision = descriptor.revision(revision_id)
    original = descriptor.root / WORKSPACE_DIRECTORY / revision.id / "original"
    edits = _edits(descriptor, revision)
    changes = {}
    restored = []
    documents = list(_edited_documents(descriptor, revision))
    game = source_game(descriptor.profile)
    if game is not None:
        try:
            source_snapshot.recover(edits)
            if not (edits / game.record).is_file():
                raise GameRepositoryError("Missing source snapshot; prepare the revision before resetting")
            source_snapshot.finish_refresh(edits, original, documents)
        except source_snapshot.SnapshotError as exc:
            raise GameRepositoryError(str(exc)) from exc
    for document in documents:
        pristine, path = original / document, edits / document
        if not pristine.is_file():
            raise GameRepositoryError(
                f"{descriptor.name} [{revision.label}] has no original of {document}; open the version once first"
            )
        data = pristine.read_bytes()
        if path.is_file() and path.read_bytes() == data:
            continue
        changes[path] = data
        restored.append(document)
    _replace_documents(changes)
    return {"status": "reset", "revision": revision.id, "label": revision.label, "restored_documents": restored}


# What a repository's own files are when it is copied for a check: Git's
# list in a checkout, else everything but what the studio and builds make.
_UNTRACKED = frozenset({".git", WORKSPACE_DIRECTORY, HACK_DIRECTORY, "build", "__pycache__"})


def _repository_files(root: Path) -> list[str]:
    if (root / ".git").exists():
        result = list_files(root)
        if result.returncode:
            raise GameRepositoryError(f"cannot list the files of {root}: {result.stderr.decode(errors='replace')}")
        return [os.fsdecode(raw) for raw in result.stdout.split(b"\0") if raw]
    return sorted(
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and not _UNTRACKED & set(path.relative_to(root).parts)
    )


def _process_failure(error: subprocess.CalledProcessError) -> str:
    """A failed child process as a check reason: its exit code and the last
    lines of what it printed."""
    output = "".join(
        value.decode("utf-8", errors="replace") if isinstance(value, bytes) else value
        for value in (error.stdout, error.stderr)
        if value
    )
    tail = "\n".join(output.strip().splitlines()[-5:])
    command = error.cmd[0] if isinstance(error.cmd, (list, tuple)) and error.cmd else error.cmd
    return f"{command} failed with exit code {error.returncode}" + (f":\n{tail}" if tail else "")


def check_repository(
    descriptor: GameDescriptor,
    revision_ids: list[str] | None = None,
    *,
    flicky_level_writer: Path | None = None,
    release: Path | None = None,
    present: bool = False,
) -> dict[str, object]:
    """Prove that the kit opens every revision of a repository and gives its
    ROM back unchanged: in a throwaway copy of the repository, each revision
    is prepared from its ROM, validated, built with no edits and compared
    byte for byte with that ROM. With `present`, a revision whose ROM is not
    here is skipped (and said so) instead of failing; a check that skips them
    all fails. The user's hack/ and .retrolarium/ are neither read nor
    written."""
    from retrolarium_kit.studio.project import build_studio_project, validate_studio_project

    chosen = (
        [descriptor.revision(revision_id) for revision_id in revision_ids]
        if revision_ids
        else list(descriptor.revisions)
    )
    results = []
    if present:

        def required_rom(revision: Revision) -> str:
            return descriptor.revision(revision.built_from).rom if revision.build else revision.rom

        here = [revision for revision in chosen if (descriptor.root / required_rom(revision)).is_file()]
        results += [
            {
                "revision": revision.id,
                "label": revision.label,
                "status": "skipped",
                "reason": f"{required_rom(revision)} is not here",
            }
            for revision in chosen
            if revision not in here
        ]
        chosen = here
    with tempfile.TemporaryDirectory(prefix="rltool-check-") as directory:
        copy = Path(directory) / descriptor.root.name
        for name in _repository_files(descriptor.root):
            source = descriptor.root / name
            if source.is_file():
                (copy / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, copy / name)
        for revision in descriptor.revisions:
            rom = descriptor.root / revision.rom
            # A built revision is built again in the copy: the check proves the build.
            if rom.is_file() and not revision.build:
                (copy / revision.rom).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(rom, copy / revision.rom)
        shadow = load_descriptor(copy / descriptor.path.name)
        for revision in chosen:
            entry: dict[str, object] = {"revision": revision.id, "label": revision.label}
            results.append(entry)
            try:
                ready = prepare_revision(shadow, revision.id)
                if ready["status"] != "ready":
                    entry.update(status="failed", reason=ready.get("message", ready["status"]))
                    continue
                project = Path(str(ready["project"]))
                validate_studio_project(project)
                report = build_studio_project(
                    project, flicky_level_writer=flicky_level_writer if shadow.source_mode == "flicky-content" else None
                )
            except subprocess.CalledProcessError as exc:
                entry.update(status="failed", reason=_process_failure(exc))
                continue
            except (KitError, ValueError, OSError) as exc:
                # A kit refusal (KitError; older ones are still ValueErrors)
                # or a file it cannot use fails this revision, not the check.
                entry.update(status="failed", reason=str(exc))
                continue
            built = (project.parent / report["artifact"]["path"]).read_bytes()
            original = (copy / revision.rom).read_bytes()
            if built != original:
                entry.update(status="failed", reason="a build with no edits differs from the ROM")
                continue
            entry.update(status="ok", documents=len(_edited_documents(shadow, revision)), size=len(built))
    failed = [entry["revision"] for entry in results if entry["status"] not in ("ok", "skipped")]
    if not chosen:
        failed.append("none")
    report = {
        "schema": "retrolarium.game-check",
        "game": {"id": descriptor.id, "name": descriptor.name},
        "profile": descriptor.profile,
        "status": "failed" if failed else "ok",
        "revisions": results,
    }
    if release is not None:
        report["release"] = check_release(descriptor, release)
        if report["release"]["status"] != "ok":
            report["status"] = "failed"
    return report


# Every release of the Retrolarium line, 3.0 and its 3.x minors, is a retrolarium release.
RELEASE_LINES = {"3.0": "retrolarium", "3.x": "retrolarium"}


def check_release(descriptor: GameDescriptor, manifest: Path) -> dict[str, object]:
    """Check the Retrolarium part of a repository's 3.0 (or 3.x) release
    manifest against the descriptor and this kit: the descriptor, profile
    and revisions it names, the kit version it pins (which must be this kit's
    once the release is tag-ready; a development draft may leave it empty),
    and that every editor it lists as removed is gone from the repository."""
    from retrolarium_kit import __version__

    problems: list[str] = []
    try:
        document = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise GameRepositoryError(f"cannot read the release manifest {manifest}: {exc}") from exc
    if not isinstance(document, dict):
        raise GameRepositoryError(f"the release manifest {manifest} is not a JSON object")
    line = document.get("release_line")
    if not isinstance(line, str) or line not in RELEASE_LINES or RELEASE_LINES[line] != document.get("release_kind"):
        problems.append(
            f"release_line {line!r} and release_kind {document.get('release_kind')!r} "
            "are not 3.0 or 3.x with release_kind retrolarium"
        )
    status = document.get("status")
    if status not in {"development", "tag-ready", "tagged"}:
        problems.append(f"status {status!r} is not development, tag-ready or tagged")
    section = document.get("retrolarium")
    if not isinstance(section, Mapping):
        return {"status": "failed", "problems": problems + ["the manifest has no retrolarium section"]}
    named = descriptor.root / str(section.get("descriptor", ""))
    if not named.is_file() or named.resolve() != descriptor.path.resolve():
        problems.append(f"retrolarium.descriptor names {section.get('descriptor')!r}, not {descriptor.path.name}")
    if section.get("profile") != descriptor.profile:
        problems.append(f"retrolarium.profile is {section.get('profile')!r}, the descriptor's is {descriptor.profile}")
    listed = section.get("revisions")
    own = [revision.id for revision in descriptor.revisions]
    if not isinstance(listed, list) or sorted(map(str, listed)) != sorted(own):
        problems.append(f"retrolarium.revisions {listed!r} differ from the descriptor's {own}")
    kit = section.get("kit") if isinstance(section.get("kit"), Mapping) else {}
    pinned = kit.get("version")
    if pinned is None:
        if status != "development":
            problems.append("a release that is not in development must pin the kit version")
    elif pinned != __version__:
        problems.append(f"the manifest pins kit {pinned}, this is kit {__version__}")
    removed = section.get("removed_authoring")
    if not isinstance(removed, list) or not removed:
        problems.append("retrolarium.removed_authoring lists no removed editor")
    else:
        for index, item in enumerate(removed):
            if not isinstance(item, Mapping) or not item.get("path") or not item.get("replaced_by"):
                problems.append(f"removed_authoring[{index}] needs path and replaced_by")
                continue
            try:
                removed_path = _relative(item["path"], f"removed_authoring[{index}].path")
            except GameRepositoryError as exc:
                problems.append(str(exc))
                continue
            if (descriptor.root / removed_path).exists():
                problems.append(f"removed_authoring[{index}] {removed_path} is still in the repository")
    if (descriptor.root / "scripts" / "authoring").is_dir() and any(
        (descriptor.root / "scripts" / "authoring").rglob("*.py")
    ):
        problems.append("scripts/authoring/ still holds tools")
    return {
        "status": "failed" if problems else "ok",
        "manifest": str(manifest),
        "release_status": status,
        "kit": {"pinned": pinned, "running": __version__},
        "problems": problems,
    }


def _prepare_source(
    descriptor: GameDescriptor, revision: Revision, rom: Path, original: Path, game: SourceGame
) -> list[str]:
    """Make the revision's snapshot of the repository, keeping a pristine copy
    of its documents; a snapshot of an older source moves to the current one
    with its edits (the pristine copies tell which they are)."""
    workspace = descriptor.root / WORKSPACE_DIRECTORY / revision.id
    snapshot = _edits(descriptor, revision)
    documents = game.documents()
    created = []
    try:
        source_snapshot.recover(snapshot)
        source_snapshot.finish_refresh(snapshot, original, documents)
        # A project may have been copied without its originals. Never
        # promote editable documents to baselines, even on a current snapshot.
        missing = [doc for doc in documents if not (original / doc).is_file() and (snapshot / doc).is_file()]
        if missing:
            with tempfile.TemporaryDirectory(dir=workspace) as temp:
                fresh = Path(temp)
                game.create(descriptor.root, rom, fresh, revision.id, revision.rom)
                _replace_documents({original / doc: (fresh / game.directory / doc).read_bytes() for doc in missing})
        # A snapshot moves to the current source once its originals are kept;
        # one that lacks a document a newer kit edits gets it either way.
        if snapshot.is_dir() and (
            all((original / document).is_file() for document in documents)
            or not all((snapshot / document).is_file() for document in documents)
        ):
            game.refresh(descriptor.root, workspace, original)
        if not snapshot.is_dir():
            game.create(descriptor.root, rom, workspace, revision.id, revision.rom)
            created = [f"{WORKSPACE_DIRECTORY}/{revision.id}/{snapshot.name}/{document}" for document in documents]
    except (source_snapshot.SnapshotError, *game.errors) as exc:
        raise GameRepositoryError(str(exc)) from exc
    for document in documents:
        pristine = original / document
        if not pristine.is_file():
            pristine.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(pristine, (snapshot / document).read_bytes())
        if not (snapshot / document).is_file():
            target = snapshot / document
            target.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(target, pristine.read_bytes())
            created.append(f"{WORKSPACE_DIRECTORY}/{revision.id}/{snapshot.name}/{document}")
    return created


# The limits of a repository archive: no game repository comes near them.
ARCHIVE_ENTRIES = 20_000
ARCHIVE_BYTES = 2 << 30
ARCHIVE_DOWNLOAD_BYTES = 2 << 30
DOWNLOAD_SECONDS = 15 * 60
_COMMIT = re.compile(r"[0-9a-f]{40}")
_DIGEST = re.compile(r"[0-9a-f]{64}")


def validate_catalog(document: object) -> Mapping[str, Any]:
    from retrolarium_kit.core import repository_catalog as catalog

    try:
        return catalog.validate_catalog(document)
    except catalog.CatalogError as exc:
        raise GameRepositoryError(str(exc)) from exc


def repository_catalog() -> Mapping[str, Any]:
    from retrolarium_kit.core import repository_catalog as catalog

    return catalog.repository_catalog()


def _archive_url(catalog: Mapping[str, Any], entry: Mapping[str, Any], source: str | None) -> str:
    literal = source or os.environ.get("RETROLARIUM_GAMES_SOURCE")
    if literal and Path(literal).exists():
        return literal  # Existing local paths may contain literal braces.
    # The commit the catalog pins; the tag or branch only names it.
    ref = entry.get("commit") or entry.get("ref")
    if not isinstance(ref, str) or not ref:
        raise GameRepositoryError("the repository catalog entry needs a non-empty Git ref")
    try:
        default = (
            "{organization}/{repository}/archive/{ref}.zip"
            if re.fullmatch(r"[0-9a-f]{40}", ref)
            else "{organization}/{repository}/archive/refs/{ref}.zip"
        )
        template = source or os.environ.get("RETROLARIUM_GAMES_SOURCE") or default
        return template.format(organization=catalog["organization"], repository=entry["repository"], ref=ref)
    except (KeyError, IndexError, ValueError) as exc:
        raise GameRepositoryError(
            f"the source template {template!r} may use {{organization}}, {{repository}} and {{ref}} only"
        ) from exc


def repository_url(catalog: Mapping[str, Any], entry: Mapping[str, Any]) -> str:
    """Where a person reads the pinned commit of a game repository."""
    return f"{str(catalog['organization']).rstrip('/')}/{entry['repository']}/tree/{entry['commit']}"


def unpack_archive(archive: Path, unpacked: Path) -> Path:
    """Unpack a repository archive into `unpacked` and return its root (the
    one folder a GitHub archive holds, <repository>-<commit>). Refused: more
    than ARCHIVE_ENTRIES entries or ARCHIVE_BYTES bytes, a path that leads
    out of the folder, a symbolic link."""
    import stat
    import zipfile

    try:
        with zipfile.ZipFile(archive) as bundle:
            entries = bundle.infolist()
            if len(entries) > ARCHIVE_ENTRIES:
                raise GameRepositoryError(f"the archive holds more than {ARCHIVE_ENTRIES} entries")
            if sum(item.file_size for item in entries) > ARCHIVE_BYTES:
                raise GameRepositoryError(f"the archive unpacks to more than {ARCHIVE_BYTES >> 30} GiB")
            for item in entries:
                name = item.filename
                parts = PurePosixPath(name).parts
                if name.startswith("/") or "\\" in name or ".." in parts or (parts and ":" in parts[0]):
                    raise GameRepositoryError(f"the archive holds an unsafe path: {name}")
                if stat.S_ISLNK(item.external_attr >> 16):
                    raise GameRepositoryError(f"the archive holds a symbolic link: {name}")
            bundle.extractall(unpacked)
    except zipfile.BadZipFile as exc:
        raise GameRepositoryError(f"{archive.name} is not a zip archive: {exc}") from exc
    entries = list(unpacked.iterdir())
    return entries[0] if len(entries) == 1 and entries[0].is_dir() else unpacked


def download_repository(url: str, staging: Path) -> Path:
    """The repository at `url` (a URL, a zip file or a folder) unpacked under
    `staging`; its root."""
    import urllib.request

    unpacked = staging / "unpacked"
    if Path(url).is_dir():
        # A folder for development: copied as it is, without its Git data.
        root = unpacked / Path(url).name
        shutil.copytree(url, root, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        return root
    archive = staging / "repository.zip"
    if Path(url).is_file():
        if Path(url).stat().st_size > ARCHIVE_DOWNLOAD_BYTES:
            raise GameRepositoryError(f"the archive download exceeds {ARCHIVE_DOWNLOAD_BYTES} bytes")
        shutil.copyfile(url, archive)
    else:
        try:
            deadline = time.monotonic() + DOWNLOAD_SECONDS
            with urllib.request.urlopen(url, timeout=60) as response, archive.open("wb") as out:
                total = 0
                # HTTP read1 returns after one underlying read, so a slowly
                # arriving body cannot keep read(size) filling forever.
                read = getattr(response, "read1", response.read)
                while True:
                    if time.monotonic() >= deadline:
                        raise GameRepositoryError("the repository download exceeded its time limit")
                    block = read(min(1 << 20, ARCHIVE_DOWNLOAD_BYTES - total + 1))
                    if time.monotonic() >= deadline:
                        raise GameRepositoryError("the repository download exceeded its time limit")
                    if not block:
                        break
                    total += len(block)
                    if total > ARCHIVE_DOWNLOAD_BYTES:
                        raise GameRepositoryError(f"the archive download exceeds {ARCHIVE_DOWNLOAD_BYTES} bytes")
                    out.write(block)
        except OSError as exc:
            raise GameRepositoryError(f"cannot download {url}: {exc}") from exc
    return unpack_archive(archive, unpacked)


# A repository whose scripts differ from its pinned commit stays refused until
# they change: the record keeps a saved project from downloading the archive
# again before every build. Under .retrolarium/, outside the script digest.
REFUSAL = Path(".retrolarium", "verification-refused.json")


def _refusal(target: Path, entry: Mapping[str, Any], scripts: str) -> str | None:
    """The reason recorded for refusing these scripts at this commit, if any."""
    try:
        document = json.loads((target / REFUSAL).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (
        not isinstance(document, dict)
        or document.get("commit") != entry["commit"]
        or document.get("scripts_digest") != scripts
        or not isinstance(document.get("reason"), str)
    ):
        return None
    return document["reason"]


def _record_refusal(target: Path, entry: Mapping[str, Any], scripts: str, reason: str) -> None:
    path = target / REFUSAL
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        document = {"commit": entry["commit"], "scripts_digest": scripts, "reason": reason}
        path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    except OSError:
        pass  # Only a cache: the next build checks again.


def _archive_files(root: Path) -> dict[str, str]:
    return {path.relative_to(root).as_posix(): _sha256(path) for path in root.rglob("*") if path.is_file()}


def _update_download(target: Path, previous: Path, fresh: Path) -> None:
    """Replace only files owned by the preceding archive, never user work."""
    old, new = _archive_files(previous), _archive_files(fresh)
    changes = []
    for name in sorted(old.keys() | new.keys()):
        path = target / name
        if (
            PurePosixPath(name).parts[0] in {HACK_DIRECTORY, WORKSPACE_DIRECTORY}
            or path.resolve() != target.resolve() / name
        ):
            raise GameRepositoryError(f"cannot update repository path {path}")
        actual = _sha256(path) if path.is_file() else None
        if actual == new.get(name) or (actual is not None and old.get(name) == new.get(name)):
            continue  # Also resumes an interrupted update.
        if actual != old.get(name) or (path.exists() and not path.is_file()):
            raise GameRepositoryError(
                f"local changes in {path}; keep a copy and restore the old source before updating"
            )
        changes.append(name)
    applied = []
    try:
        for name in changes:
            path = target / name
            if name in new:
                path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write(path, (fresh / name).read_bytes())
            else:
                path.unlink()
            applied.append(name)
    except OSError:
        for name in reversed(applied):
            if name in old:
                atomic_write(target / name, (previous / name).read_bytes())
            else:
                (target / name).unlink()
        raise


def _upgrade_download(target: Path, source: str | None = None) -> bool:
    if (target / ".git").exists():
        return False
    old = repository_trust.stored_record(target)
    if not old:
        return False
    catalog = repository_catalog()
    entry = catalog["games"].get(old["game"])
    if (
        not entry
        or old["repository"] != entry["repository"]
        or (old["commit"], old["content_sha256"]) == (entry["commit"], entry["content_sha256"])
    ):
        return False
    if not re.fullmatch(r"[a-f0-9]{40}", old["commit"]):
        raise GameRepositoryError(f"unknown previous revision for {target}")
    with tempfile.TemporaryDirectory(prefix="retrolarium-update-") as work:

        def archive(label: str, pin: Mapping[str, Any]) -> Path:
            folder = Path(work) / label
            folder.mkdir()
            root = download_repository(_archive_url(catalog, pin, source), folder)
            if repository_trust.tree_digest(root) != pin["content_sha256"]:
                raise GameRepositoryError(f"cannot match {label} archive for {target}; project left intact")
            return root

        previous = archive("previous", {**entry, "commit": old["commit"], "content_sha256": old["content_sha256"]})
        fresh = archive("current", entry)
        repository_trust.clear_bytecode_caches(target)
        expected = repository_trust.script_files(fresh, [entry["descriptor"]])
        # Do not advance any files before detecting script conflicts. A
        # retry may have either the old or the new copy of each script.
        prior = repository_trust.script_files(previous)
        local = repository_trust.script_files(target)
        for name, digest in local.items():
            if digest not in (prior.get(name), expected.get(name)):
                raise GameRepositoryError(f"additional local scripts or edits in {target}: {name}")
        _update_download(target, previous, fresh)
        if expected != repository_trust.script_files(target, [entry["descriptor"]]):
            raise GameRepositoryError(f"additional local scripts in {target}; review the downloaded sources")
        repository_trust.write_marker(
            target,
            game=old["game"],
            repository=entry["repository"],
            commit=entry["commit"],
            content_sha256=entry["content_sha256"],
            url=repository_url(catalog, entry),
            expected_scripts=expected,
        )
    return True


def _reverify(game_id: str, catalog: Mapping[str, Any], entry: Mapping[str, Any], target: Path) -> None:
    """Give a repository an older kit downloaded (no verification record) its
    record: download the pinned commit again and, when its content matches
    the catalog and its scripts are the ones in `target`, record `target` as
    verified. Anything else leaves it unverified (its scripts do not run).
    Changed scripts are remembered, so later builds refuse them at once; a
    failed download is not, so the next build tries again."""
    repository_trust.clear_bytecode_caches(target)
    descriptor = [entry["descriptor"]]
    scripts = repository_trust.scripts_digest(repository_trust.script_files(target, descriptor))
    reason = _refusal(target, entry, scripts)
    if reason is not None:
        raise GameRepositoryError(reason)
    # The comparison copy goes to the system's temporary folder: the folder
    # above `target` may be any ancestor of a saved project, or read-only.
    staging = Path(tempfile.mkdtemp(prefix="retrolarium-verify-"))
    try:
        try:
            root = download_repository(_archive_url(catalog, entry, None), staging)
        except GameRepositoryError as exc:
            raise GameRepositoryError(
                f"{target} has no verification record, and the kit cannot compare it with "
                f"{entry['repository']} at {entry['commit'][:12]} now ({exc}); "
                "its scripts run once that check succeeds"
            ) from exc
        if repository_trust.tree_digest(root) != entry["content_sha256"]:
            raise GameRepositoryError(f"the content of {entry['repository']} does not match the catalog")
        expected_scripts = repository_trust.script_files(root, descriptor)
        if expected_scripts != repository_trust.script_files(target, descriptor):
            reason = f"the scripts in {target} are not those of {entry['repository']} at {entry['commit'][:12]}"
            _record_refusal(target, entry, scripts, reason)
            raise GameRepositoryError(reason)
        for name, digest in _archive_files(root).items():
            installed = target / name
            if not installed.is_file() or _sha256(installed) != digest:
                raise GameRepositoryError(
                    f"{installed} differs from the pinned archive; keep your project and restore this source file first"
                )
        repository_trust.write_marker(
            target,
            game=game_id,
            repository=entry["repository"],
            commit=entry["commit"],
            content_sha256=entry["content_sha256"],
            url=repository_url(catalog, entry),
            expected_scripts=expected_scripts,
        )
        try:
            (target / REFUSAL).unlink(missing_ok=True)
        except OSError:
            pass  # A stale refusal cache must not undo successful verification.
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def ensure_repository_verified(base: Path) -> None:
    """Upgrade an older project's missing verification record before scripts run.

    Opening a saved project bypasses fetch_repository. Locate its catalogued
    repository (also above source snapshots), then compare its scripts with
    the pinned archive. This never grants consent or accepts changed scripts.
    Explicit development overrides retain their existing behavior.
    """
    if repository_trust.unverified_allowed() or repository_trust.find_marker(base) is not None:
        return
    catalog = repository_catalog()
    base = base.resolve()
    for folder in (base, *base.parents):
        if (folder / ".git").exists():
            return  # User checkouts require the explicit unverified override.
        for game_id, entry in catalog["games"].items():
            if (folder / entry["descriptor"]).is_file():
                _reverify(game_id, catalog, entry, folder)
                return


def fetch_repository(game_id: str, games: Path, *, source: str | None = None) -> Path:
    """Download a game's repository as an archive (no Git needed) into
    games/<repository> and return its descriptor. The archive is the commit
    the catalog pins, and its content must match the catalog's digest.
    `source` (or $RETROLARIUM_GAMES_SOURCE) is a URL, file or folder template
    with {organization}, {repository} and {ref}; its content is checked the
    same way unless RETROLARIUM_UNVERIFIED_GAMES=1 accepts a different one
    (for development), which leaves the download unverified."""
    catalog = repository_catalog()
    entry = catalog["games"].get(game_id)
    if entry is None:
        raise GameRepositoryError(f"the kit knows no repository for {game_id!r}")
    target = games / entry["repository"]
    descriptor = target / entry["descriptor"]
    if descriptor.is_file():
        _upgrade_download(target, source)
        if (
            source is None
            and not os.environ.get("RETROLARIUM_GAMES_SOURCE")
            and not (target / ".git").exists()
            and repository_trust.read_marker(target) is None
        ):
            try:
                _reverify(game_id, catalog, entry, target)
            except (GameRepositoryError, repository_trust.RepositoryTrustError, OSError) as exc:
                print(f"warning: {target} stays unverified: {exc}", file=sys.stderr)
        return descriptor
    if target.exists():
        raise GameRepositoryError(f"{target} exists but has no {entry['descriptor']}")
    url = _archive_url(catalog, entry, source)
    games.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".download-", dir=games))
    try:
        root = download_repository(url, staging)
        if not (root / entry["descriptor"]).is_file():
            raise GameRepositoryError(f"the archive has no {entry['descriptor']} at its top")
        verified = repository_trust.tree_digest(root) == entry["content_sha256"]
        expected_scripts = repository_trust.script_files(root, [entry["descriptor"]]) if verified else {}
        if not verified:
            overridden = source is not None or bool(os.environ.get("RETROLARIUM_GAMES_SOURCE"))
            if not (overridden and repository_trust.unverified_allowed()):
                raise GameRepositoryError(
                    f"the content of {url} does not match the catalog's {entry['repository']} at commit "
                    f"{entry['commit'][:12]}; the kit does not use it"
                )
            print(f"warning: {url} is not the catalog's {entry['repository']}; it stays unverified", file=sys.stderr)
            # Whatever record an unverified archive carries is not the kit's.
            (root / repository_trust.MARKER).unlink(missing_ok=True)
        root.rename(target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    if verified:
        repository_trust.write_marker(
            target,
            game=game_id,
            repository=entry["repository"],
            commit=entry["commit"],
            content_sha256=entry["content_sha256"],
            url=repository_url(catalog, entry),
            expected_scripts=expected_scripts,
        )
    return descriptor


def open_rom(
    rom: Path, games: Path, *, known: list[Path] = (), source: str | None = None, locate_only: bool = False
) -> dict[str, object]:
    """Everything "Open ROM" needs: identify the ROM, find its game's
    repository (one already opened, one downloaded before, or a fresh
    download into `games`) and prepare the revision the ROM is."""
    rom = rom.resolve()
    digest = _sha256(rom)
    matches = identify_rom(rom)
    if not matches:
        return {"status": "unknown", "rom": str(rom)}
    match = matches[0]

    def ready(descriptor: GameDescriptor, revision: Revision) -> dict[str, object]:
        if locate_only:
            return {"status": "located", "revision": revision.id, "project": str(_project_path(descriptor, revision))}
        return prepare_revision(descriptor, revision.id, rom=rom)

    for path in known:
        if not path.is_file() or not is_descriptor(path):
            continue
        try:
            descriptor = load_descriptor(path)
        except (AuthoringError, OSError, UnicodeError, KitError):
            continue
        revision = next((item for item in descriptor.revisions if item.sha256 == digest), None)
        if revision is not None:
            return {
                **ready(descriptor, revision),
                "descriptor": str(descriptor.path),
                "name": match["name"],
                "downloaded": False,
            }
    if match["game"] not in repository_catalog()["games"]:
        return {"status": "unsupported", "game": match["game"], "name": match["name"]}
    entry = repository_catalog()["games"][match["game"]]
    downloaded = not (games / entry["repository"] / entry["descriptor"]).is_file()
    existing = games / entry["repository"] / entry["descriptor"]
    descriptor = load_descriptor(
        existing if locate_only and existing.is_file() else fetch_repository(match["game"], games, source=source)
    )
    revision = next((item for item in descriptor.revisions if item.sha256 == digest), None)
    if revision is None:
        return {
            "status": "unsupported",
            "game": match["game"],
            "name": match["name"],
            "descriptor": str(descriptor.path),
        }
    return {
        **ready(descriptor, revision),
        "descriptor": str(descriptor.path),
        "name": match["name"],
        "downloaded": downloaded,
    }


def ips_patch(original: bytes, edited: bytes) -> bytes:
    """An IPS patch from `original` to `edited` (same size or larger). A
    record starts at a 24-bit offset, so a change may begin at 0xFFFFFF at
    the latest (a file of exactly 16 MiB is patchable)."""
    if len(edited) < len(original):
        raise GameRepositoryError("IPS cannot shrink a ROM")
    out = bytearray(b"PATCH")
    index = 0
    size = len(edited)
    while index < size:
        if index < len(original) and original[index] == edited[index]:
            index += 1
            continue
        start = index
        if start > 0xFFFFFF:
            raise GameRepositoryError(f"IPS cannot address a change at offset 0x{start:X} (beyond 16 MiB)")
        # Offset 0x454F46 spells "EOF": a record starts one byte earlier
        # there, so it holds one byte less of the run.
        limit = 0xFFFE if start == 0x454F46 else 0xFFFF
        while index < size and (index >= len(original) or original[index] != edited[index]) and index - start < limit:
            index += 1
        if start == 0x454F46:
            start -= 1
        chunk = edited[start:index]
        out += start.to_bytes(3, "big") + len(chunk).to_bytes(2, "big") + chunk
    out += b"EOF"
    return bytes(out)
