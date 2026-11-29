"""Build pinned macOS assemblers with an existing local Longreach SDK image."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--image", default="qt5-macos-amd64-llvm21:latest")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    facts = json.loads(subprocess.check_output(["docker", "image", "inspect", args.image], text=True))[0]
    image = facts["Id"]
    output = args.out.resolve()
    output.mkdir(parents=True, exist_ok=True)
    toolchains = ROOT / "src/retrolarium_kit/core/toolchains"
    command = ["docker", "run", "--rm", "--entrypoint", "/bin/bash"]
    if os.name != "nt":
        command += ["--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp"]
    for source, target, readonly in (
        (toolchains / "sources", "/sources", True),
        (ROOT / "tools/toolchains", "/recipe", True),
        (output, "/out", False),
    ):
        # Quote paths for Docker's CSV mount syntax, including commas.
        quoted = str(source).replace('"', '""')
        mount = f'type=bind,"source={quoted}",target={target}'
        if readonly:
            mount += ",readonly"
        command += ["--mount", mount]
    command += [
        "-e",
        f"RETROLARIUM_MACOS_BUILDER_IMAGE={image}",
        "-e",
        f"JOBS={args.jobs}",
        image,
        "/recipe/build-macos.sh",
    ]
    subprocess.run(command, check=True)
    print("Built macOS payloads:", output)
    print("Register with tools/toolchains/register_macos.py before packaging.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
