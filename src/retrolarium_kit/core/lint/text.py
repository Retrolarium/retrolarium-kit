"""The text-format contract for a game repository's own files.

Text files (sources, configs, docs, scripts) use LF endings, carry no
trailing spaces and end with exactly one newline (an empty file stays empty).
JSON must parse; a game that lays its JSON out by machine asks for two-space
indentation with the key order kept (`"json": "indent"`), one that lays it out
by hand keeps its layout (`"json": "valid"`, the default).

The files are the ones Git sees in a checkout (tracked, or untracked and not
ignored), else every file. Trees the repository does not author are skipped:
Git's, the build output, the Retrolarium project folders (.retrolarium, hack),
Python caches and whatever the game's config adds.
"""

from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path

from retrolarium_kit.core.git_index import list_files
from retrolarium_kit.core.lint.issues import Issue, LintError, write_text

TEXT_SUFFIXES = frozenset({".asm", ".cfg", ".inc", ".java", ".json", ".lua", ".md", ".mk", ".py", ".s", ".txt"})
MAKEFILE_NAMES = frozenset({"Makefile", "makefile", "GNUmakefile"})
TEXT_NAMES = MAKEFILE_NAMES | {".editorconfig", ".gitattributes", ".gitignore"}
INLINE_ENVIRONMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
SHELL_COMMAND = re.compile(r"(?:test|\[|echo[ \t]+-n|source|export)(?=[ \t]|$)")
ALWAYS_SKIPPED = (".git", ".retrolarium", "build", "hack")


def _skipped(relative: Path, skip: tuple[tuple[str, ...], ...]) -> bool:
    parts = relative.parts
    if "__pycache__" in parts:
        return True
    return any(parts[: len(prefix)] == prefix for prefix in skip)


def has_index(root: Path) -> bool:
    """A worktree can have a .git file instead of a directory."""
    try:
        (root / ".git").lstat()
    except FileNotFoundError:
        return False
    return True


def _walk_error(error: OSError) -> None:
    raise LintError(f"cannot list project files: {error}") from error


def _linked(path: Path) -> bool:
    # Do not descend into directory links or Windows junctions in an unpacked tree.
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_reparse_tag", 0) & 0x20000000)


def unpacked_files(root: Path, skip: tuple[str, ...]) -> list[str]:
    """Collect project-relative names without consulting a parent checkout."""
    prefixes = tuple(Path(item).parts for item in (*ALWAYS_SKIPPED, *skip))
    names = []
    for folder, dirs, files in os.walk(root, onerror=_walk_error):
        here = Path(folder)
        relative = here.relative_to(root)
        dirs[:] = [
            name
            for name in dirs
            if name not in {".git", ".venv", "node_modules", "third_party"}
            and not _skipped(relative / name, prefixes)
            and not _linked(here / name)
            and not (here / name / ".git").exists()
        ]
        for name in files:
            path = relative / name
            if not _skipped(path, prefixes) and not _linked(root / path) and (root / path).is_file():
                names.append(path.as_posix())
    return sorted(names)


def project_files(root: Path, skip: tuple[str, ...] = (), *, candidates: list[str] | None = None) -> list[Path]:
    """The text files the contract covers, under root."""
    if candidates is None:
        if has_index(root):
            listed = list_files(root, include_untracked=True)
            if listed.returncode:
                raise LintError(listed.stderr.decode("utf-8", "replace").strip() or "git ls-files failed")
            candidates = [os.fsdecode(raw) for raw in listed.stdout.split(b"\0") if raw]
        else:
            candidates = unpacked_files(root, skip)
    prefixes = tuple(Path(item).parts for item in (*ALWAYS_SKIPPED, *skip))
    paths = []
    for name in candidates:
        relative = Path(name)
        if relative.suffix.lower() not in TEXT_SUFFIXES and relative.name not in TEXT_NAMES:
            continue
        if not _skipped(relative, prefixes) and (root / relative).is_file():
            paths.append(root / relative)
    return sorted(set(paths))


def normalize_text(text: str) -> str:
    if not text:
        return text
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(line.rstrip() for line in lines).rstrip("\n") + "\n"


def formatted(path: Path, original: str, json_layout: str = "valid") -> str:
    if path.suffix.lower() == ".json":
        document = json.loads(original)
        if json_layout == "indent":
            return json.dumps(document, ensure_ascii=False, indent=2) + "\n"
    return normalize_text(original)


def _makefile_issues(path: Path, original: str) -> list[Issue]:
    """Flag recipe prefixes that depend on a Unix shell when make may use cmd.exe."""
    issues = []
    continued = False
    for number, line in enumerate(original.splitlines(), start=1):
        # A tab can also indent a continued prerequisite list or command argument.
        recipe = not continued and line.startswith("\t")
        continued = (len(line) - len(line.rstrip("\\"))) % 2 == 1
        if not recipe:
            continue
        command = line.lstrip("\t @-+")
        if INLINE_ENVIRONMENT.match(command):
            issues.append(Issue(path, number, "make-env", "cmd.exe cannot set an environment variable inline"))
        elif match := SHELL_COMMAND.match(command):
            issues.append(Issue(path, number, "make-shell", f"cmd.exe does not support {match[0]!r} in recipes"))
    return issues


def lint_file(path: Path, json_layout: str = "valid") -> list[Issue]:
    try:
        original = path.read_bytes().decode("utf-8")
        expected = formatted(path, original, json_layout)
    except (OSError, UnicodeDecodeError) as exc:
        return [Issue(path, 0, "read-error", str(exc))]
    except json.JSONDecodeError as exc:
        return [Issue(path, exc.lineno, "json", f"invalid JSON: {exc.msg}")]
    issues = []
    if original != expected:
        wanted = "LF, no trailing spaces, one final newline"
        if json_layout == "indent" and path.suffix.lower() == ".json":
            wanted += ", JSON indented by 2"
        issues.append(Issue(path, 0, "text-format", f"needs formatting ({wanted})"))
    if path.name in MAKEFILE_NAMES or path.suffix.lower() == ".mk":
        issues.extend(_makefile_issues(path, original))
    return issues


def format_file(path: Path, json_layout: str = "valid") -> bool:
    original = path.read_bytes().decode("utf-8")
    expected = formatted(path, original, json_layout)
    if original == expected:
        return False
    write_text(path, expected)
    return True
