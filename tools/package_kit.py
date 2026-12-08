"""Build a host-specific Kit wheel without collecting other hosts' payloads.

Run with a Python environment containing setuptools and wheel. The source
checkout is unchanged; only tracked sources and the selected pinned payloads
enter a temporary build tree. No downloads or toolchain builds are performed.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from check_toolchain_payloads import problems

ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = {
    "windows-x86_64": "win_amd64",
    "windows-x86": "win32",
    "linux-x86_64": "linux_x86_64",
    "macos-x86_64": "macosx_10_13_x86_64",
}
TOOLCHAINS = Path("src/retrolarium_kit/core/toolchains")


def stage(destination: Path, host: str, root: Path = ROOT) -> None:
    issues = problems(root / TOOLCHAINS, [host])
    if issues:
        raise ValueError("\n".join(issues))
    names = (
        subprocess.check_output(
            ["git", "ls-files", "-z", "--", "src", "pyproject.toml", "README.md", "LICENSE*"], cwd=root
        )
        .decode("utf-8")
        .split("\0")
    )
    for name in filter(None, names):
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / name, target)
    manifest_path = destination / TOOLCHAINS / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    payloads = []
    for component in manifest["components"].values():
        component["hosts"] = {host: component["hosts"][host]}
        payloads.extend(component["hosts"][host]["files"])
        if "corresponding_sources" in component:
            source = component["corresponding_sources"][host]
            component["corresponding_sources"] = {host: source}
    manifest["distribution"] = {host: manifest["distribution"][host]}
    if "host_build_environments" in manifest:
        manifest["host_build_environments"] = {
            name: value for name, value in manifest["host_build_environments"].items() if name == host
        }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    for record in payloads:
        relative = TOOLCHAINS / record["package_path"]
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / relative, target)
    # Keep only corresponding sources referenced by this host's manifest.
    sources = destination / TOOLCHAINS / "sources"
    required = {
        item["package_path"]
        for component in manifest["components"].values()
        for item in component.get("corresponding_sources", {}).values()
    }
    if sources.is_dir():
        for path in sources.iterdir():
            if path.is_file() and path.relative_to(destination / TOOLCHAINS).as_posix() not in required:
                path.unlink()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=PLATFORMS, required=True)
    parser.add_argument("--out", type=Path, default=ROOT / "build/wheels")
    args = parser.parse_args(argv)
    output = args.out.resolve()
    output.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.setdefault(
        "SOURCE_DATE_EPOCH",
        subprocess.check_output(["git", "show", "-s", "--format=%ct", "HEAD"], cwd=ROOT, text=True).strip(),
    )
    with tempfile.TemporaryDirectory(prefix="retrolarium-kit-wheel-") as temporary:
        directory = Path(temporary)
        stage(directory, args.host)
        subprocess.run(
            [
                sys.executable,
                "-c",
                "from setuptools import setup; setup()",
                "bdist_wheel",
                "--plat-name",
                PLATFORMS[args.host],
                "--dist-dir",
                str(output),
            ],
            cwd=directory,
            env=env,
            check=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
