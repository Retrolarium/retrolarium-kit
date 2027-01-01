"""Build a host-specific Kit wheel without collecting other hosts' payloads.

Run with a Python environment containing setuptools and wheel. The source
checkout is unchanged; only tracked sources and the selected pinned payloads
enter a temporary build tree. No downloads or toolchain builds are performed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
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


def stage(destination: Path, host: str, root: Path = ROOT, *, include_payloads: bool = True) -> None:
    """Stage one host; source-only intermediates require final payload validation."""
    if destination.exists() and any(destination.iterdir()):
        raise ValueError("Kit staging requires an empty destination")
    if include_payloads:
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
        relative = Path(name)
        if relative.is_relative_to(TOOLCHAINS / "payloads") or relative.is_relative_to(TOOLCHAINS / "sources"):
            continue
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
            payloads.append(source)
    manifest["distribution"] = {host: manifest["distribution"][host]}
    if "host_build_environments" in manifest:
        manifest["host_build_environments"] = {
            name: value for name, value in manifest["host_build_environments"].items() if name == host
        }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    validate_licenses(destination / TOOLCHAINS, manifest)
    if not include_payloads:
        return
    for record in payloads:
        relative = TOOLCHAINS / record["package_path"]
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / relative, target)
    validate_staged_host(destination / TOOLCHAINS, host)


def validate_licenses(toolchains: Path, manifest: dict) -> None:
    for name, component in manifest["components"].items():
        license_file = component.get("license_file")
        relative = Path(license_file) if isinstance(license_file, str) else Path()
        if relative.is_absolute() or ".." in relative.parts or relative.parts[:1] != ("licenses",):
            raise ValueError(f"{name}: invalid toolchain license path")
        data = (toolchains / relative).read_bytes()
        if len(data) != component.get("license_size") or hashlib.sha256(data).hexdigest() != component.get(
            "license_sha256"
        ):
            raise ValueError(f"{name}: toolchain license differs from the manifest")


def validate_staged_host(toolchains: Path, host: str) -> None:
    """The staged manifest and payload inventory describe exactly one host."""
    manifest = json.loads((toolchains / "manifest.json").read_text(encoding="utf-8"))
    validate_licenses(toolchains, manifest)
    if set(manifest["distribution"]) != {host}:
        raise ValueError("Kit staging contains another host's distribution entries")
    expected = set()
    for component in manifest["components"].values():
        if set(component["hosts"]) != {host}:
            raise ValueError("Kit staging contains another host's manifest entries")
        expected.update(record["package_path"] for record in component["hosts"][host]["files"])
        if "corresponding_sources" in component:
            if set(component["corresponding_sources"]) != {host}:
                raise ValueError("Kit staging contains another host's source entries")
            expected.add(component["corresponding_sources"][host]["package_path"])
    actual = {
        path.relative_to(toolchains).as_posix()
        for folder in ("payloads", "sources")
        for path in (toolchains / folder).rglob("*")
        if path.is_file()
    }
    if actual != expected:
        raise ValueError("Kit staging payload/source inventory differs from the selected host")
    hosts = toolchains / "payloads"
    if any(path.name != host for path in hosts.iterdir()):
        raise ValueError("Kit staging contains another host's payload directory")
    if host == "windows-x86_64":
        for path in toolchains.rglob("*"):
            if path.name.lower() != "msvcr100.dll":
                continue
            data = path.read_bytes()
            pe = struct.unpack_from("<I", data, 60)[0] if len(data) >= 64 and data[:2] == b"MZ" else len(data)
            if (
                pe + 6 > len(data)
                or data[pe : pe + 4] != b"PE\0\0"
                or struct.unpack_from("<H", data, pe + 4)[0] != 0x8664
            ):
                raise ValueError("Windows x64 Kit staging must not contain the Windows x86 CRT")
    issues = problems(toolchains, [host])
    if issues:
        raise ValueError("\n".join(issues))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", choices=PLATFORMS, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--stage-only", action="store_true", help="write a selected-host source tree without a wheel")
    args = parser.parse_args(argv)
    if args.stage_only:
        if args.out is None:
            parser.error("--stage-only requires --out (an empty staging directory)")
        stage(args.out.resolve(), args.host)
        return 0
    output = (args.out or ROOT / "build/wheels").resolve()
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
