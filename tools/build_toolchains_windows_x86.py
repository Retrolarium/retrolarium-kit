"""Build opt-in Windows x86 assemblers with the Longreach XP SDK."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TC = ROOT / "src/retrolarium_kit/core/toolchains"
CRT_SHA = "1221a09484964a6f38af5e34ee292b9afefccb3dc6e55435fd3aaf7c235d9067"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qt-kit", type=Path, required=True)
    parser.add_argument("--crt", type=Path, required=True, help="Licensed Microsoft VC100 x86 msvcr100.dll")
    parser.add_argument("--image", default="qt5-win-i386-llvm21:latest")
    parser.add_argument("--out", type=Path, default=ROOT / "build/toolchains-windows-x86")
    args = parser.parse_args()
    qt = args.qt_kit.resolve()
    out = args.out.resolve()
    crt = args.crt.resolve()
    if hashlib.sha256(crt.read_bytes()).hexdigest() != CRT_SHA:
        raise ValueError("The CRT differs from the accepted VC100 x86 build")
    if not (qt / "cmake/qt5/toolchain-win-i386-llvm.cmake").is_file():
        raise ValueError("The Longreach i386 toolchain is missing")
    manifest = json.loads((TC / "manifest.json").read_text())
    source = manifest["components"]["asl"]["corresponding_sources"]["windows-x86"]
    if hashlib.sha256((TC / source["package_path"]).read_bytes()).hexdigest() != source["sha256"]:
        raise ValueError("The ASL source archive differs")
    image = subprocess.check_output(
        ["docker", "image", "inspect", "--format", "{{.Id}}", args.image], text=True
    ).strip()
    out.mkdir(parents=True, exist_ok=False)
    command = ["docker", "run", "--rm", "--entrypoint", "/bin/bash"]
    for path, target, readonly in [
        (out, "/work", False),
        (qt / "cmake", "/kit-cmake", True),
        (TC / "sources", "/sources", True),
        (ROOT / "tools/toolchains", "/recipe", True),
    ]:
        command += ["--mount", f"type=bind,source={path},target={target}" + (",readonly" if readonly else "")]
    subprocess.run([*command, image, "/recipe/build-windows-x86.sh"], check=True)
    payloads = out / "payloads/windows-x86"
    for name in ["cc65", "asl", "p2bin"]:
        shutil.copyfile(crt, payloads / name / "msvcr100.dll")
    record = {
        "host": "windows-x86",
        "builder_image": image,
        "recipe": "tools/toolchains/build-windows-x86.sh",
        "longreach_commit": subprocess.check_output(["git", "-C", str(qt), "rev-parse", "HEAD"], text=True).strip(),
        "crt_sha256": CRT_SHA,
        "source_commits": {n: c["source"].rsplit("/", 1)[-1] for n, c in manifest["components"].items()},
        "files": {
            p.relative_to(payloads).as_posix(): {
                "size": p.stat().st_size,
                "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            }
            for p in payloads.rglob("*")
            if p.is_file()
        },
    }
    (out / "windows-x86-build.json").write_text(json.dumps(record, indent=2) + "\n")
    print(out / "windows-x86-build.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
