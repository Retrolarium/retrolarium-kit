"""Read a game's config/lint.json and run the checks it asks for.

    {
      "schema": "retrolarium.lint",
      "schema_version": 1,
      "assembly": {"dialect": "ca65", "paths": ["src"]},
      "text": {"json": "indent", "skip": ["assets/generated", "references"]}
    }

`assembly` is the house style of the game's assembler (ca65, or asl with its
column settings). Set `assembly.label_length` to true to check labels on the
original sources, independently of formatting. `text` is the text-format contract, with its JSON layout
("indent" or "valid") and the trees it skips beyond the ones every repository
skips. A section left out is not run. `code` runs Retrolarium Core's
formatters over the other languages (retrolarium_core.formatting: Markdown,
Python, Lua, JSON and the rest); it runs unless the config says
`"code": false`.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
import json
from pathlib import Path
from typing import Any, Callable

from retrolarium_kit.core.lint import asl, ca65, labels, text
from retrolarium_kit.core.lint.issues import Issue, LintError

SCHEMA = "retrolarium.lint"
CONFIG_PATH = Path("config/lint.json")
SECTIONS = ("assembly", "text", "code")
DIALECTS: dict[str, tuple[Any, type]] = {"ca65": (ca65, ca65.Ca65Style), "asl": (asl, asl.AslStyle)}


@dataclass(frozen=True)
class LintConfig:
    dialect: str | None = None
    paths: tuple[str, ...] = ("src",)
    style: Any = None
    text_skip: tuple[str, ...] | None = None
    json_layout: str = "valid"
    sections: tuple[str, ...] = field(default=())


def _style(dialect: str, settings: dict[str, Any]) -> Any:
    module, style_type = DIALECTS[dialect]
    names = {item.name for item in fields(style_type)}
    unknown = sorted(set(settings) - names)
    if unknown:
        raise LintError(f"lint config: {dialect} has no setting {', '.join(unknown)}")
    if "label_tab" in settings and (type(settings["label_tab"]) is not int or settings["label_tab"] <= 0):
        raise LintError("label_tab must be a positive integer")
    return style_type(**settings)


def parse_config(document: dict[str, Any]) -> LintConfig:
    if document.get("schema") != SCHEMA or document.get("schema_version") != 1:
        raise LintError(f"lint config must be {SCHEMA} version 1")
    unknown = sorted(set(document) - {"schema", "schema_version", *SECTIONS})
    if unknown:
        raise LintError(f"lint config has unknown sections: {', '.join(unknown)}")
    sections: list[str] = []
    dialect = None
    paths: tuple[str, ...] = ("src",)
    style = None
    assembly = document.get("assembly")
    if assembly is not None:
        settings = dict(assembly)
        dialect = settings.pop("dialect", None)
        if dialect not in DIALECTS:
            raise LintError(f"lint config: assembly dialect must be one of {', '.join(DIALECTS)}")
        paths = tuple(settings.pop("paths", ["src"]))
        label_length = settings.pop("label_length", False)
        if not isinstance(label_length, bool):
            raise LintError("lint config: assembly label_length must be true or false")
        style = _style(dialect, settings)
        sections.append("assembly")
        if label_length:
            sections.append("labels")
    text_skip = None
    json_layout = "valid"
    if document.get("text") is not None:
        settings = document["text"]
        unknown = sorted(set(settings) - {"skip", "json"})
        if unknown:
            raise LintError(f"lint config: text has no setting {', '.join(unknown)}")
        text_skip = tuple(settings.get("skip", []))
        json_layout = settings.get("json", "valid")
        if json_layout not in ("indent", "valid"):
            raise LintError("lint config: text json must be indent or valid")
        sections.append("text")
    if document.get("code", True) is not False:
        sections.append("code")
    return LintConfig(dialect, paths, style, text_skip, json_layout, tuple(sections))


def load_config(root: Path, path: Path | None = None) -> LintConfig:
    config = path if path is not None else root / CONFIG_PATH
    if not config.is_file():
        raise LintError(f"no lint config at {config}")
    try:
        return parse_config(json.loads(config.read_text(encoding="utf-8")))
    except json.JSONDecodeError as exc:
        raise LintError(f"lint config {config} is not JSON: {exc}") from exc


def assembly_files(
    root: Path, config: LintConfig, paths: tuple[str, ...] = (), *, suffixes: tuple[str, ...] = ()
) -> list[Path]:
    module, _ = DIALECTS[config.dialect]
    suffixes = suffixes or module.SUFFIXES
    files: set[Path] = set()
    for entry in paths or config.paths:
        path = root / entry
        if path.is_dir():
            for suffix in suffixes:
                files.update(path.rglob(f"*{suffix}"))
        elif path.suffix.lower() in suffixes:
            files.add(path)
    return sorted(files, key=lambda item: item.as_posix().lower())


def unpacked_code_files(config: LintConfig, names: list[str]) -> list[str]:
    # The text section owns JSON layout, including hand-formatted JSON.
    if config.text_skip is not None:
        return [name for name in names if not name.lower().endswith(".json")]
    return names


def run(
    root: Path,
    config: LintConfig,
    *,
    fix: bool = False,
    only: tuple[str, ...] = (),
    paths: tuple[str, ...] = (),
    report: Callable[[str], None] = print,
) -> list[Issue]:
    """Check (and with fix, first normalize) the tree; return what is left.
    `paths` narrows assembly and label checks to those files or folders."""
    root = root.resolve()
    selected = [section for section in config.sections if not only or section in only]
    issues: list[Issue] = []
    candidates = None
    if ("text" in selected or "code" in selected) and not text.has_index(root):
        candidates = text.unpacked_files(root, config.text_skip or ())
    if "assembly" in selected:
        module, _ = DIALECTS[config.dialect]
        files = assembly_files(root, config, paths)
        if not files:
            raise LintError(f"no {config.dialect} sources under {', '.join(paths or config.paths)}")
        changed = 0
        if fix:
            for path in files:
                try:
                    changed += module.format_file(path, config.style)
                except UnicodeDecodeError:
                    # lint_file reports the unreadable file with its path.
                    continue
        found = [issue for path in files for issue in module.lint_file(path, config.style)]
        issues += found
        action = f"formatted {changed}, checked" if fix else "checked"
        report(
            f"[{'OK' if not found else 'FAIL'}] {config.dialect} style: {action} {len(files)} source(s)"
            + (f", {len(found)} issue(s)" if found else "")
        )
    if "labels" in selected:
        exceptions = labels.load_exceptions(root)
        files = assembly_files(root, config, paths, suffixes=labels.SUFFIXES)
        if not files:
            raise LintError(f"no assembly sources under {', '.join(paths or config.paths)} for label check")
        found = []
        for path in files:
            source = path.relative_to(root).as_posix()
            found.extend(labels.lint_file(path, config.dialect, exceptions.get(source, {})))
        issues += found
        report(f"[{'FAIL' if found else 'OK'}] assembly labels: checked {len(files)} source(s)")
    if "text" in selected:
        files = text.project_files(root, config.text_skip or (), candidates=candidates)
        changed = 0
        if fix:
            for path in files:
                try:
                    changed += text.format_file(path, config.json_layout)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    pass  # reported by the check below
        found = [issue for path in files for issue in text.lint_file(path, config.json_layout)]
        issues += found
        action = f"formatted {changed}, checked" if fix else "checked"
        report(
            f"[{'OK' if not found else 'FAIL'}] text format: {action} {len(files)} file(s)"
            + (f", {len(found)} issue(s)" if found else "")
        )
    if "code" in selected:
        from retrolarium_core import formatting

        if candidates is not None:
            candidates = unpacked_code_files(config, candidates)
        if fix:
            formatting.results(root, candidates=candidates)
        for result in formatting.results(root, check=True, candidates=candidates):
            if result.missing:
                report(f"{result.language.upper()} FORMAT NOT CHECKED: install {result.missing}")
                continue
            if result.error:
                issues.append(Issue(root, 0, "code-format", f"{result.language}: {result.error}"))
                report(f"[FAIL] {result.language} format: the formatter failed")
                continue
            issues += [
                Issue(root / name, 0, "code-format", f"the {result.language} formatter would change it")
                for name in result.changed
            ]
            report(
                f"[{'OK' if not result.changed else 'FAIL'}] {result.language} format: "
                f"{'formatted, ' if fix else ''}checked {result.files} file(s)"
                + (f", {len(result.changed)} to format" if result.changed else "")
            )
    return issues
