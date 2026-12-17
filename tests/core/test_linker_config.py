"""ld65 configuration outputs for the bundled NES and SNES recipe."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from retrolarium_kit.core import project


class LinkerConfigTests(unittest.TestCase):
    def test_project_outputs_and_discard_region(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            config = root / "linker.cfg"
            config.write_text(
                'MEMORY { ROM: file = %O; RAM: file = ""; DEBUG: file = "build/data #1"; }\n',
                encoding="utf-8",
            )
            project._check_linker_outputs(config, root)

    def test_nonproject_output_is_rejected_before_assembly(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(project, "_run_build_process") as run:
            root = Path(folder).resolve()
            (root / "main.asm").write_text("", encoding="utf-8")
            recipe = {"source": "main.asm", "linker_config": "main.cfg", "object": "main.o", "map": "main.map"}
            for name in ((root / "data.bin").as_posix(), "../other.bin"):
                (root / "main.cfg").write_text(f'MEMORY {{ ROM: file = "{name}"; }}', encoding="utf-8")
                with self.assertRaisesRegex(project.ProjectError, "ld65 file"):
                    project._ca65_build(recipe, root, root / "output.bin", Mock())
                run.assert_not_called()
