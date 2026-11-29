"""Register an explicitly built macOS x86_64 payload without rewriting other hosts."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import shutil
import struct

TOOLCHAINS = Path(__file__).resolve().parents[2] / "src/retrolarium_kit/core/toolchains"


def register(payloads: Path, record_path: Path) -> dict:
    record = json.loads(record_path.read_text(encoding="utf-8"))
    if record.get("host") != "macos-x86_64" or record.get("deployment_target") != "10.13":
        raise ValueError("Expected the explicit macOS x86_64 / 10.13 build record")
    path = TOOLCHAINS / "manifest.json"
    original = json.loads(path.read_text(encoding="utf-8"))
    result = copy.deepcopy(original)
    expected_sources = {
        name: component["source"].rsplit("/", 1)[-1] for name, component in original["components"].items()
    }
    if record.get("source_commits") != expected_sources:
        raise ValueError("macOS build sources differ from the current pinned component sources")
    image = record.get("builder_image", "")
    if len(image) != 71 or not image.startswith("sha256:"):
        raise ValueError("macOS build needs its exact local compiler image ID")
    pending = []
    for name, component in result["components"].items():
        host = copy.deepcopy(component["hosts"]["linux-x86_64"])
        for item in host["files"]:
            relative = item["install_path"]
            source = payloads / relative
            source.resolve().relative_to(payloads.resolve())
            data = source.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            facts = dict(size=len(data), sha256=digest)
            if not data or record["files"].get(relative) != facts:
                raise ValueError(f"macOS payload differs from its build record: {relative}")
            if item.get("executable"):
                if data[:4] != b"\xcf\xfa\xed\xfe" or struct.unpack_from("<I", data, 4)[0] != 0x01000007:
                    raise ValueError(f"macOS executable is not an x86_64 Mach-O: {relative}")
            item.update(package_path="payloads/macos-x86_64/" + relative, **facts)
            pending.append((source, TOOLCHAINS / item["package_path"]))
        component["hosts"]["macos-x86_64"] = host
        if "corresponding_sources" in component:
            component["corresponding_sources"]["macos-x86_64"] = copy.deepcopy(
                component["corresponding_sources"]["linux-x86_64"]
            )
    if set(record["files"]) != {str(source.relative_to(payloads)).replace("\\", "/") for source, _ in pending}:
        raise ValueError("macOS build contains undeclared files")
    result.setdefault("distribution", {})["macos-x86_64"] = "macOS x86_64 development payloads; deployment target 10.13"
    result.setdefault("host_build_environments", {})["macos-x86_64"] = {
        key: record[key] for key in ("builder_image", "deployment_target", "recipe", "source_commits")
    }
    # Every existing host and source archive record remains byte-for-byte equivalent.
    for name, component in original["components"].items():
        for host in ("windows-x86_64", "linux-x86_64"):
            if component["hosts"][host] != result["components"][name]["hosts"][host]:
                raise ValueError("Registering macOS changed an existing host")
    for source, destination in pending:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payloads", type=Path, required=True)
    parser.add_argument("--build-record", type=Path, required=True)
    args = parser.parse_args()
    manifest = register(args.payloads.resolve(), args.build_record.resolve())
    print("Registered macos-x86_64 for:", ", ".join(manifest["components"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
