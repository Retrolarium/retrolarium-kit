"""Check the assembler payloads before the kit is packaged.

The payloads (core/toolchains/payloads, built by tools/build_toolchains.ps1
or tools/build_toolchains.sh) are not tracked, but a wheel must carry them:
without them the bundled builds fail at first use. This checks every file
core/toolchains/manifest.json pins, by size and SHA-256, and fails with the
command that builds them. By default check the four planned release hosts.
Select --host for a host-specific package or --all-hosts to audit the manifest;
run tools/package_kit.py to keep other hosts out of its wheel.

    python tools/check_toolchain_payloads.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

TOOLCHAINS = Path(__file__).resolve().parents[1] / "src" / "retrolarium_kit" / "core" / "toolchains"
RELEASE_HOSTS = ("windows-x86_64", "windows-x86", "linux-x86_64", "macos-x86_64")


def problems(toolchains: Path = TOOLCHAINS, hosts: list[str] | None = None) -> list[str]:
    """Every payload file the manifest pins that is missing or differs."""
    manifest = json.loads((toolchains / "manifest.json").read_text(encoding="utf-8"))
    available = {host for component in manifest["components"].values() for host in component["hosts"]}
    selected = available if hosts is None else set(hosts)
    unknown = selected - available
    if unknown:
        return ["unknown toolchain hosts: " + ", ".join(sorted(unknown))]
    found = []
    for component_id, component in manifest["components"].items():
        for host in sorted(selected):
            entry = component["hosts"].get(host)
            if entry is None:
                found.append(f"{component_id} ({host}): host is not declared")
                continue
            records = list(entry["files"])
            source = component.get("corresponding_sources", {}).get(host)
            if source:
                records.append(source)
            for record in records:
                path = toolchains / record["package_path"]
                if not path.is_file():
                    found.append(f"{component_id} ({host}): {record['package_path']} is missing")
                    continue
                data = path.read_bytes()
                if len(data) != record["size"] or hashlib.sha256(data).hexdigest() != record["sha256"]:
                    found.append(f"{component_id} ({host}): {record['package_path']} differs from the manifest")
    return found


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--host", action="append", help="check only this host (repeatable); default: the four release hosts"
    )
    selection.add_argument("--all-hosts", action="store_true", help="audit every host declared in the manifest")
    args = parser.parse_args(argv)
    hosts = args.host or list(RELEASE_HOSTS)
    if args.all_hosts:
        manifest = json.loads((TOOLCHAINS / "manifest.json").read_text(encoding="utf-8"))
        hosts = sorted({host for component in manifest["components"].values() for host in component["hosts"]})
    found = problems(hosts=hosts)
    for line in found:
        print(line, file=sys.stderr)
    if found:
        print(
            "error: the toolchain payloads are incomplete; build them with tools/build_toolchains.sh "
            "(or tools/build_toolchains.ps1 on Windows), plus tools/build_toolchains_macos.py "
            "and tools/toolchains/register_macos.py for macOS; Windows x86 uses "
            "tools/build_toolchains_windows_x86.py and tools/toolchains/register_windows_x86.py. "
            "Build only the hosts selected for the package",
            file=sys.stderr,
        )
        return 1
    print("OK: selected payloads and corresponding sources match the manifest")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
