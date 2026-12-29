"""lint: check (or with --fix, apply) a game repository's house style.
format: format tracked files or an unpacked game project.
hooks: install the core's Git hooks into a game repository."""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
from pathlib import Path
import sys


def command_lint(args: argparse.Namespace) -> None:
    from retrolarium_kit.core.lint import LintError, load_config, run

    root = args.project.resolve()
    config = load_config(root, args.config)
    paths = tuple(str(path.resolve().relative_to(root) if path.is_absolute() else path) for path in args.paths)
    issues = run(root, config, fix=args.fix, only=tuple(args.only or ()), paths=paths)
    if issues:
        limit = args.limit
        for issue in issues[:limit] if limit else issues:
            print(issue.render(root), file=sys.stderr)
        if limit and len(issues) > limit:
            print(f"... and {len(issues) - limit} more", file=sys.stderr)
        raise LintError(f"{len(issues)} style issue(s)")


def command_format(args: argparse.Namespace) -> None:
    from retrolarium_core import formatting

    from retrolarium_kit.core.lint import text
    from retrolarium_kit.core.lint.runner import CONFIG_PATH, load_config, unpacked_code_files

    root = args.project.resolve()
    candidates = None
    if not text.has_index(root) and (root / CONFIG_PATH).is_file():
        config = load_config(root)
        candidates = unpacked_code_files(config, text.unpacked_files(root, config.text_skip or ()))
    if formatting.run(root, args.check, out=sys.stdout, candidates=candidates):
        raise SystemExit(1)


def rltool_command() -> str:
    """How a Makefile reaches this kit: RLTOOL for the installed hooks."""
    python = Path(sys.executable).as_posix()
    script = Path(__file__).resolve().parents[3] / "rltool.py"
    args = [python, script.as_posix()] if script.is_file() else [python, "-m", "retrolarium_kit"]
    return subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)


def command_hooks(args: argparse.Namespace) -> None:
    from retrolarium_core import hooks, stop_words

    root = args.project.resolve()
    if args.action == "uninstall":
        for path in hooks.uninstall(root):
            print(f"removed {path}")
        return
    for path in hooks.install(root, args.force, {"RLTOOL": rltool_command()}):
        print(f"installed {path}")
    if stop_words.locate(root) is None:
        print(stop_words.not_performed(root), file=sys.stderr)


def add_parsers(commands: argparse._SubParsersAction) -> None:
    lint = commands.add_parser("lint", help="check a game repository's house style (config/lint.json)")
    lint.add_argument(
        "--project", type=Path, default=Path("."), help="repository root (default: the current directory)"
    )
    lint.add_argument("--config", type=Path, help="lint config (default: config/lint.json)")
    lint.add_argument("--fix", action="store_true", help="normalize the files before checking them")
    lint.add_argument(
        "--only", action="append", choices=("assembly", "labels", "text", "code"), help="run one section (repeatable)"
    )
    lint.add_argument("--limit", type=int, default=200, help="issues to print (0: all)")
    lint.add_argument("paths", nargs="*", type=Path, help="assembly files or folders to check instead of the config's")
    lint.set_defaults(handler=command_lint)

    formatter = commands.add_parser("format", help="format tracked files or an unpacked game with config/lint.json")
    formatter.add_argument(
        "--project", type=Path, default=Path("."), help="repository root (default: the current directory)"
    )
    formatter.add_argument("--check", action="store_true", help="report the files to format, change nothing")
    formatter.set_defaults(handler=command_format)

    hooks = commands.add_parser("hooks", help="install the core's Git hooks (stop words, make lint) into a repository")
    hooks.add_argument("action", choices=("install", "uninstall"))
    hooks.add_argument(
        "--project", type=Path, default=Path("."), help="repository root (default: the current directory)"
    )
    hooks.add_argument("--force", action="store_true", help="replace hooks that are not the core's")
    hooks.set_defaults(handler=command_hooks)
