"""Register an explicit Windows x86 build, preserving every other host."""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import shutil
import struct
from pathlib import Path

TOOLCHAINS = Path(__file__).resolve().parents[2] / "src/retrolarium_kit/core/toolchains"
FILES = {
    "cc65": ["ca65.exe", "ld65.exe", "msvcr100.dll"],
    "asl": ["asl.exe", "as.msg", "cmdarg.msg", "ioerrs.msg", "msvcr100.dll"],
    "p2bin": ["p2bin.exe", "msvcr100.dll"],
}


def register(payloads: Path, record_path: Path) -> dict:
    record = json.loads(record_path.read_text())
    original = json.loads((TOOLCHAINS / "manifest.json").read_text())
    result = copy.deepcopy(original)
    sources = {name: c["source"].rsplit("/", 1)[-1] for name, c in original["components"].items()}
    if record.get("host") != "windows-x86" or record.get("source_commits") != sources:
        raise ValueError("Expected the pinned Windows x86 build")
    if re.fullmatch(r"sha256:[0-9a-f]{64}", record.get("builder_image", "")) is None:
        raise ValueError("Missing compiler image identity")
    if re.fullmatch(r"[0-9a-f]{40}", record.get("longreach_commit", "")) is None:
        raise ValueError("Missing Longreach commit identity")
    expected = {f"{name}/{file}" for name, files in FILES.items() for file in files}
    if set(record.get("files", {})) != expected:
        raise ValueError("The build record has a different file inventory")
    pending = []
    for name, files in FILES.items():
        component = result["components"][name]
        entries = []
        for file in sorted(files):
            rel = f"{name}/{file}"
            source = payloads / rel
            data = source.read_bytes()
            facts = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
            if not data or facts != record["files"][rel]:
                raise ValueError(f"Payload differs from its build record: {rel}")
            if file.endswith((".exe", ".dll")):
                pe = struct.unpack_from("<I", data, 60)[0]
                if (
                    data[:2] != b"MZ"
                    or data[pe : pe + 4] != b"PE\0\0"
                    or struct.unpack_from("<H", data, pe + 4)[0] != 0x14C
                ):
                    raise ValueError(f"Expected a PE32 i386 payload: {rel}")
            if file == "msvcr100.dll" and facts["sha256"] != record.get("crt_sha256"):
                raise ValueError("CRT identity differs")
            package = "payloads/windows-x86/" + rel
            entries.append({"package_path": package, "install_path": rel, **facts, "executable": file.endswith(".exe")})
            pending.append((source, TOOLCHAINS / package))
        component["hosts"]["windows-x86"] = {
            "commands": copy.deepcopy(component["hosts"]["windows-x86_64"]["commands"]),
            "files": entries,
            "binary_architecture": "x86",
        }
    result.setdefault("distribution", {})["windows-x86"] = (
        "Experimental XP-compatible PE32 payloads; local GUI acceptance on XP SP3 and Win7 SP1"
    )
    result.setdefault("host_build_environments", {})["windows-x86"] = {
        k: record[k] for k in ["builder_image", "longreach_commit", "recipe", "source_commits", "crt_sha256"]
    }
    for name, component in original["components"].items():
        for host, entry in component["hosts"].items():
            if host != "windows-x86" and result["components"][name]["hosts"][host] != entry:
                raise ValueError("Existing host changed")
    for source, destination in pending:
        destination.parent.mkdir(parents=True, exist_ok=True)
        if source.resolve() != destination.resolve():
            shutil.copy2(source, destination)
    (TOOLCHAINS / "manifest.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payloads", type=Path, required=True)
    parser.add_argument("--build-record", type=Path, required=True)
    args = parser.parse_args()
    register(args.payloads.resolve(), args.build_record.resolve())
    print("Registered windows-x86")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
