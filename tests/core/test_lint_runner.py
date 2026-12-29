"""rltool lint: a game's config/lint.json, the text contract and the command."""

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (src/ on sys.path)
from retrolarium_kit.cli import main
from retrolarium_kit.core.lint import LintError, load_config, run
from retrolarium_kit.core.lint.runner import parse_config
from retrolarium_kit.core.lint import text

CONFIG = {
    "schema": "retrolarium.lint",
    "schema_version": 1,
    "assembly": {"dialect": "ca65", "paths": ["src"]},
    "text": {"json": "indent", "skip": ["references"]},
}


def repository(root: Path, config: dict = CONFIG) -> None:
    (root / "config").mkdir()
    (root / "config" / "lint.json").write_bytes((json.dumps(config, indent=2) + "\n").encode())
    (root / "src").mkdir()
    (root / "src" / "main.asm").write_bytes(b"Start:\n    RTS\n")
    (root / "notes.md").write_bytes(b"# Notes\n")


class ConfigTests(unittest.TestCase):
    def test_sections_and_settings_are_read(self) -> None:
        config = parse_config(CONFIG)
        self.assertEqual(config.sections, ("assembly", "text", "code"))
        self.assertEqual(parse_config({**CONFIG, "code": False}).sections, ("assembly", "text"))
        self.assertEqual((config.dialect, config.paths, config.json_layout), ("ca65", ("src",), "indent"))
        asl = parse_config(
            {"schema": "retrolarium.lint", "schema_version": 1, "assembly": {"dialect": "asl", "comment_column": 48}}
        )
        self.assertEqual(asl.style.comment_column, 48)

    def test_unknown_settings_are_refused(self) -> None:
        for document in (
            {**CONFIG, "schema_version": 2},
            {**CONFIG, "extra": {}},
            {**CONFIG, "assembly": {"dialect": "nasm"}},
            {**CONFIG, "assembly": {"dialect": "ca65", "comment_column": 40}},
            {**CONFIG, "assembly": {"dialect": "asl", "label_length": 40}},
            {**CONFIG, "text": {"json": "pretty"}},
        ):
            with self.assertRaises(LintError):
                parse_config(document)


class RunTests(unittest.TestCase):
    def test_unpacked_project_checks_and_fixes_code_without_git(self) -> None:
        from retrolarium_core import formatting

        def formatter(root, files, check, own):
            self.assertEqual(files, ["src/tool.py"])
            source = root / files[0]
            if source.read_bytes() == b"x = 1\n":
                return [], []
            if not check:
                source.write_bytes(b"x = 1\n")
            return files, []

        language = formatting.Language("Python", ("*.py", "*.json"), (), formatter, lambda: None)
        with (
            tempfile.TemporaryDirectory() as work,
            mock.patch.object(formatting, "LANGUAGES", (language,)),
            mock.patch.object(formatting, "_git_files", side_effect=AssertionError("unexpected Git lookup")),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            root = Path(work).resolve()
            repository(root, {**CONFIG, "text": {"json": "valid", "skip": ["references"]}})
            source = root / "src/tool.py"
            source.write_bytes(b"x=1\n")
            layout = b'{"b": 1, "a": [1,2]}\n'
            (root / "data.json").write_bytes(layout)
            (root / ".formatignore").write_bytes(b"archive/\n")
            for folder in ("build", ".retrolarium", "hack", "references", "archive", "third_party", "node_modules"):
                (root / folder).mkdir()
                (root / folder / "example.py").write_bytes(b"x=1\n")
            config = load_config(root)
            issues = run(root, config)
            self.assertEqual([(issue.code, issue.path) for issue in issues], [("code-format", source)])
            self.assertEqual(source.read_bytes(), b"x=1\n")
            self.assertEqual(main(["lint", "--project", work, "--fix"]), 0)
            self.assertEqual(source.read_bytes(), b"x = 1\n")
            self.assertEqual((root / "data.json").read_bytes(), layout)
            source.write_bytes(b"x=1\n")
            self.assertEqual(main(["format", "--project", work]), 0)
            self.assertEqual(source.read_bytes(), b"x = 1\n")
            self.assertEqual(main(["format", "--project", work, "--check"]), 0)
            self.assertFalse((root / ".git").exists())

    def test_failed_checkout_listing_does_not_switch_to_unpacked_files(self) -> None:
        failed = subprocess.CompletedProcess(["git"], 1, stdout=b"", stderr=b"index unavailable")
        with tempfile.TemporaryDirectory() as work, mock.patch.object(text, "list_files", return_value=failed):
            root = Path(work)
            repository(root)
            (root / ".git").write_text("gitdir: other", encoding="utf-8")
            with self.assertRaisesRegex(LintError, "index unavailable"):
                run(root, load_config(root), only=("text",))

    def test_label_limit_applies_to_original_assembly_and_exact_exceptions(self) -> None:
        config = {
            **CONFIG,
            "assembly": {"dialect": "asl", "label_length": True},
            "code": False,
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(root, config)
            local = "." + "L" * 40
            long_name = "N" * 41
            source = f'{"A" * 40}:\n{local}:\n; {long_name}:\n                dc.b    "{long_name}:"\n'
            (root / "src/main.asm").write_bytes(source.encode())
            (root / "src/defs.inc").write_bytes(f"{long_name} equ 1\n{long_name} dc.b 1\n".encode())
            command = ["lint", "--project", str(root), "--only", "labels", "--fix"]
            errors = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors):
                self.assertEqual(main(command), 1)
            self.assertIn("src/main.asm:2: [label-length]", errors.getvalue())
            self.assertIn("src/defs.inc:1: [label-length]", errors.getvalue())
            self.assertIn("src/defs.inc:2: [label-length]", errors.getvalue())
            self.assertNotIn("src/main.asm:1:", errors.getvalue())
            self.assertNotIn("src/main.asm:3:", errors.getvalue())
            self.assertNotIn("src/main.asm:4:", errors.getvalue())
            self.assertEqual((root / "src/main.asm").read_bytes(), source.encode())

            exceptions = root / "config/asm-label-exceptions.json"
            exceptions.write_text(json.dumps({"src/defs.inc": {local: "Retained external name"}}), encoding="utf-8")
            issues = run(root, load_config(root), only=("labels",), report=lambda line: None)
            self.assertEqual(len(issues), 3)
            exceptions.write_text(
                json.dumps({"src/main.asm": {local: "Retained external name"}, "src/defs.inc": {long_name: "ABI"}}),
                encoding="utf-8",
            )
            self.assertEqual(run(root, load_config(root), only=("labels",), report=lambda line: None), [])
            exceptions.write_text(json.dumps({"src/defs.inc": {long_name: "  "}}), encoding="utf-8")
            with self.assertRaisesRegex(LintError, "nonempty reason"):
                run(root, load_config(root), only=("labels",), report=lambda line: None)

    def test_a_clean_tree_passes_and_fix_repairs_a_dirty_one(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(root)
            config = load_config(root)
            self.assertEqual(run(root, config, report=lambda line: None), [])
            (root / "src" / "main.asm").write_bytes(b"start: rts\n")
            (root / "data.json").write_bytes(b'{"b": 1, "a": [1,2]}')
            (root / "references").mkdir()
            (root / "references" / "loose.txt").write_bytes(b"left alone  \r\n")
            codes = {issue.code for issue in run(root, config, report=lambda line: None)}
            self.assertEqual(codes, {"label-line", "text-format"})
            self.assertEqual(run(root, config, fix=True, report=lambda line: None), [])
            self.assertEqual(
                (root / "data.json").read_text(encoding="utf-8"), '{\n  "b": 1,\n  "a": [\n    1,\n    2\n  ]\n}\n'
            )
            self.assertEqual((root / "references" / "loose.txt").read_bytes(), b"left alone  \r\n")

    def test_makefile_recipes_report_shell_dependencies_even_after_formatting(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(root)
            path = root / "Makefile"
            recipes = (
                b"good:\n\t@python run.py --flag value\n\n"
                b"sets:\n\t@PYTHONPATH=scripts python run.py\n\n"
                b"builtin:\n\t@test -f rom.bin\n"
            )
            path.write_bytes(recipes.replace(b"\n", b"\r\n"))
            self.assertEqual([i.code for i in text.lint_file(path)], ["text-format", "make-env", "make-shell"])
            issues = run(root, load_config(root), only=("text",), fix=True, report=lambda line: None)
            self.assertEqual([(i.line, i.code) for i in issues], [(5, "make-env"), (8, "make-shell")])
            self.assertEqual(path.read_bytes(), recipes)

    def test_makefile_fragments_distinguish_commands_from_continuations(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            repository(root)
            fragment = root / "src" / "rules.mk"
            fragment.write_bytes(
                b"export MODE=fast\n.PHONY: build \\\n\ttest test-full\n"
                b"build:\n\t@echo testing\n\t$(MAKE) \\\n\tMODE=fast\n\t@test-runner\n"
                b"\t-@[ -f file ]\n\t+ echo  -n hello\n\t@source setup.sh\n\texport KEY=value\n"
            )
            (root / "references").mkdir()
            (root / "references" / "skip.mk").write_bytes(b"skip:\n\ttest -f file\n")
            (root / "notes.md").write_bytes(b"\ttest -f file\n")
            issues = run(root, load_config(root), only=("text",), report=lambda line: None)
            self.assertEqual(
                [(i.path, i.line, i.code) for i in issues], [(fragment, n, "make-shell") for n in range(9, 13)]
            )

    def test_kit_makefile_uses_portable_recipes(self) -> None:
        path = Path(__file__).resolve().parents[2] / "Makefile"
        self.assertTrue(path.is_file())
        self.assertEqual([i for i in text.lint_file(path) if i.code != "text-format"], [])

    def test_valid_json_keeps_its_layout(self) -> None:
        path_config = {**CONFIG, "text": {"json": "valid"}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(root, path_config)
            (root / "data.json").write_bytes(b'{"b": 1, "a": [1,2]}\n')
            (root / "empty.py").write_bytes(b"")
            self.assertEqual(run(root, load_config(root), report=lambda line: None), [])
            (root / "broken.json").write_bytes(b"{\n")
            codes = {issue.code for issue in run(root, load_config(root), report=lambda line: None)}
            self.assertEqual(codes, {"json"})

    def test_ignored_files_and_studio_folders_are_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(root)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".gitignore").write_bytes(b"tmp/\n")
            for folder in ("tmp", "hack", ".retrolarium", "build"):
                (root / folder).mkdir()
                (root / folder / "x.json").write_bytes(b"{bad")
            names = {path.relative_to(root).as_posix() for path in text.project_files(root)}
            self.assertEqual(names, {".gitignore", "config/lint.json", "notes.md", "src/main.asm"})

    def test_the_command_reports_and_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository(root)
            (root / "src" / "main.asm").write_bytes(b"start: rts\n")
            errors = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors):
                self.assertEqual(main(["lint", "--project", str(root)]), 1)
            self.assertIn("src/main.asm:1: [label-line]", errors.getvalue())
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(
                    main(["lint", "--project", str(root), "--fix", "--only", "assembly", "src/main.asm"]), 0
                )
            self.assertEqual((root / "src" / "main.asm").read_bytes(), b"start:\n    RTS\n")


class HooksCommandTests(unittest.TestCase):
    def test_the_hooks_reach_this_kit_through_rltool(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(["hooks", "install", "--project", str(root)]), 0)
            hook = (root / ".git" / "hooks" / "pre-commit").read_text(encoding="utf-8")
            self.assertIn("export RLTOOL=", hook)
            self.assertIn("rltool.py", hook)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(["hooks", "uninstall", "--project", str(root)]), 0)
            self.assertFalse((root / ".git" / "hooks" / "pre-commit").exists())


if __name__ == "__main__":
    unittest.main()
