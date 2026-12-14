#!/bin/bash
# The POSIX form of tools/build_toolchains.ps1: builds the assemblers the kit
# ships (cc65's ca65 and ld65, the AS macro assembler, p2bin) for Windows
# x86-64 and Linux x86-64 in Docker, from the AS source archive in
# core/toolchains/sources and cc65 and p2bin at the commits
# tools/toolchains/build.sh pins, into core/toolchains/payloads. The builders
# use pinned manylinux and Debian inputs. The
# result must match the digests in core/toolchains/manifest.json; check with
# `python tools/check_toolchain_payloads.py` or `rltool build-tools status`.
#
#     tools/build_toolchains.sh [JOBS] [both|linux-x86_64|windows-x86_64]
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
toolchains="$here/../src/retrolarium_kit/core/toolchains"
sources="$(cd "$toolchains/sources" && pwd)"
mkdir -p "$toolchains/payloads"
payloads="$(cd "$toolchains/payloads" && pwd)"
image=retrolarium-toolchains
target="${2:-both}"
[[ "$target" == linux-x86_64 || "$target" == windows-x86_64 || "$target" == both ]] || exit 2
# As the calling user, so the payloads are not root's.
arguments=(run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp)
arguments+=(--mount "type=bind,\"source=$sources\",target=/sources,readonly")
arguments+=(--mount "type=bind,\"source=$payloads\",target=/out")
if [ "${1:-0}" -gt 0 ]; then
    arguments+=(-e "JOBS=$1")
fi
if [[ "$target" != windows-x86_64 ]]; then
    docker "${arguments[@]}" --mount "type=bind,source=$here/toolchains,target=/recipe,readonly" \
        --entrypoint bash "$(cat "$here/toolchains/linux-image")" /recipe/build.sh linux-x86_64
fi
if [[ "$target" != linux-x86_64 ]]; then
    docker build -t "$image" "$here/toolchains"
    docker "${arguments[@]}" "$image" windows-x86_64
fi
echo "Wrote the assemblers to $payloads"
