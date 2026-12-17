"""Read the index of a game checkout without running repository hooks."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
from typing import Iterable


def list_files(
    root: Path, paths: Iterable[str] = (), *, include_untracked: bool = False
) -> subprocess.CompletedProcess[bytes]:
    """The only Git operation needed by Kit's runtime. Paths are literal pathspecs."""
    env = {name: value for name, value in os.environ.items() if not name.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS="0")
    with tempfile.TemporaryDirectory(prefix="retrolarium-hooks-") as hooks:
        return subprocess.run(
            [
                "git",
                "-c",
                "core.fsmonitor=false",
                "-c",
                f"core.hooksPath={hooks}",
                "--literal-pathspecs",
                "ls-files",
                "-z",
                "--cached",
                *(["--others", "--exclude-standard"] if include_untracked else []),
                "--",
                *paths,
            ],
            cwd=root,
            env=env,
            capture_output=True,
        )
