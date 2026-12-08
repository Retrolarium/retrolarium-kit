"""Recreate Windows x86 ASL corresponding source from upstream plus our patch.

Output is a deterministic archive. Original historical tar/gzip timestamps are
not reproduced; use --check to compare every file with the currently pinned
archive before deliberately updating its manifest identity.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
TOOLCHAINS = ROOT / "src/retrolarium_kit/core/toolchains"


def files(path: Path) -> dict[str, tuple[bytes, int]]:
    with tarfile.open(path) as archive:
        return {
            member.name.split("/", 1)[1]: (archive.extractfile(member).read(), member.mode)
            for member in archive.getmembers()
            if member.isfile()
        }


def prepare(output: Path, check: bool = False) -> str:
    component = json.loads((TOOLCHAINS / "manifest.json").read_text())["components"]["asl"]
    source = component["corresponding_sources"]["windows-x86_64"]
    upstream = TOOLCHAINS / source["package_path"]
    if hashlib.sha256(upstream.read_bytes()).hexdigest() != source["sha256"]:
        raise ValueError("Upstream ASL archive does not match the manifest")
    original = files(upstream)
    patch = ROOT / "tools/toolchains/asl-x86-crt.patch"
    with tempfile.TemporaryDirectory(prefix="retrolarium-asl-source-") as temporary:
        directory = Path(temporary)
        for name, (content, _) in original.items():
            path = directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        subprocess.run(["git", "apply", "--whitespace=nowarn", str(patch)], cwd=directory, check=True)
        changed = re.findall(r"^\+\+\+ b/(.+)$", patch.read_text(), re.M)
        for name in changed:
            path = directory / name
            path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        (directory / "xp-crt-adaptation.patch").write_bytes(
            patch.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        )
        updated = {
            path.relative_to(directory).as_posix(): (
                path.read_bytes(),
                original.get(path.relative_to(directory).as_posix(), (b"", 0o644))[1],
            )
            for path in directory.rglob("*")
            if path.is_file()
        }
        if check:
            current = files(TOOLCHAINS / component["corresponding_sources"]["windows-x86"]["package_path"])
            if {k: v[0] for k, v in current.items()} != {k: v[0] for k, v in updated.items()}:
                raise ValueError(
                    "Recreated ASL source differs: "
                    + repr(
                        [
                            name
                            for name in set(current) | set(updated)
                            if current.get(name, (None,))[0] != updated.get(name, (None,))[0]
                        ]
                    )
                )
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode="w", format=tarfile.GNU_FORMAT) as archive:
                for name, (content, mode) in sorted(updated.items()):
                    member = tarfile.TarInfo("asl/" + name)
                    member.size = len(content)
                    member.mode = mode
                    member.mtime = 0
                    archive.addfile(member, io.BytesIO(content))
    return hashlib.sha256(output.read_bytes()).hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "build/asl-x86-sources.tar.gz")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    print(prepare(args.out.resolve(), args.check))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
