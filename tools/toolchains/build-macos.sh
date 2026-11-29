#!/bin/bash
# Run in the local Longreach Qt5 macOS x86_64 image; no ROMs are involved.
set -euo pipefail
CC65=0fca83500b1a32fa1758bf2484562a00381f5642
P2BIN=e26d8aa8c43e285bac5e3b7df3be1adae515994f
ASL=721a327a803585e2d1f59acac93cbd0768213d06
JOBS=${JOBS:-4}
work=$(mktemp -d /tmp/retrolarium-macos-toolchains.XXXXXXXX)
prefix=$(cat /opt/osxcross-prefix)
test -n "$prefix"
export PATH="/usr/local/osxcross/bin:$PATH"
mkdir -p /out/macos-x86_64/cc65 /out/macos-x86_64/asl /out/macos-x86_64/p2bin
printf '%s\n' "$work" >/out/build-work-directory.txt

fetch() {
    git init -q "$work/$1"
    git -C "$work/$1" remote add origin "$2"
    git -C "$work/$1" fetch --depth 1 -q origin "$3"
    git -C "$work/$1" checkout --detach -q FETCH_HEAD
    test "$(git -C "$work/$1" rev-parse HEAD)" = "$3"
}
fetch cc65 https://github.com/cc65/cc65 "$CC65"
make -C "$work/cc65/src" -j"$JOBS" ca65 ld65 \
    CC="${prefix}clang -mmacosx-version-min=10.13" LD="${prefix}clang" AR="${prefix}ar" \
    LDFLAGS="-Wl,-no_uuid -mmacosx-version-min=10.13" BUILD_ID="Git ${CC65:0:7}"
cp "$work/cc65/bin/ca65" "$work/cc65/bin/ld65" /out/macos-x86_64/cc65/

cat >"$work/macos.cmake" <<'EOF'
set(CMAKE_SYSTEM_NAME Darwin)
set(CMAKE_SYSTEM_PROCESSOR x86_64)
file(READ /opt/osxcross-prefix CROSS_PREFIX)
string(STRIP "${CROSS_PREFIX}" CROSS_PREFIX)
set(CMAKE_C_COMPILER "${CROSS_PREFIX}clang")
set(CMAKE_CXX_COMPILER "${CROSS_PREFIX}clang++")
set(CMAKE_AR "${CROSS_PREFIX}ar")
set(CMAKE_RANLIB "${CROSS_PREFIX}ranlib")
file(GLOB MACOS_SDK /usr/local/osxcross/SDK/MacOSX*.sdk)
list(SORT MACOS_SDK)
list(GET MACOS_SDK 0 CMAKE_OSX_SYSROOT)
set(CMAKE_OSX_DEPLOYMENT_TARGET 10.13)
set(CMAKE_FIND_ROOT_PATH "${CMAKE_OSX_SYSROOT}" /usr/local/osxcross)
set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)
string(APPEND CMAKE_EXE_LINKER_FLAGS_INIT " -Wl,-no_uuid")
EOF

fetch p2bin https://github.com/Clownacy/p2bin "$P2BIN"
git -C "$work/p2bin" submodule update --init --recursive --depth 1
git -C "$work/p2bin" submodule status --recursive >/out/p2bin-submodules.txt
if grep -Eq '^[-+U]' /out/p2bin-submodules.txt; then
    echo 'Pinned p2bin submodule checkout differs' >&2
    exit 1
fi
cmake -S "$work/p2bin" -B "$work/p2bin-macos" -DCMAKE_TOOLCHAIN_FILE="$work/macos.cmake" -DCMAKE_BUILD_TYPE=Release
cmake --build "$work/p2bin-macos" --parallel "$JOBS"
cp "$work/p2bin-macos/p2bin" /out/macos-x86_64/p2bin/

archive="/sources/asl-flamewing-${ASL}.tar.gz"
echo "355b67422db3c61511d224019347b5e83c89359830570d68dd57841087697aef  $archive" | sha256sum -c -
mkdir "$work/asl"
tar -xzf "$archive" -C "$work/asl" --strip-components=1
cmake -S "$work/asl" -B "$work/asl-native" -DCMAKE_BUILD_TYPE=Release
cmake --build "$work/asl-native" --parallel "$JOBS"
cmake -S "$work/asl" -B "$work/asl-macos" -DCMAKE_TOOLCHAIN_FILE="$work/macos.cmake" -DCMAKE_BUILD_TYPE=Release \
    -DIMPORT_EXECUTABLES="$work/asl-native/ImportExecutables.cmake"
cmake --build "$work/asl-macos" --target asl --parallel "$JOBS"
cp "$work/asl-macos/asl" "$work/asl-macos/as.msg" "$work/asl-macos/cmdarg.msg" "$work/asl-macos/ioerrs.msg" /out/macos-x86_64/asl/

python3 - <<'PY'
from pathlib import Path
import hashlib, json, os, struct
root=Path('/out/macos-x86_64')
files={}
for p in sorted(root.rglob('*')):
    if not p.is_file(): continue
    data=p.read_bytes()
    if p.suffix != '.msg':
        if data[:4] != b'\xcf\xfa\xed\xfe' or struct.unpack_from('<I',data,4)[0] != 0x01000007:
            raise SystemExit('Not an x86_64 Mach-O executable: '+str(p))
    files[p.relative_to(root).as_posix()]=dict(size=len(data),sha256=hashlib.sha256(data).hexdigest())
record=dict(host='macos-x86_64',deployment_target='10.13',builder_image=os.environ['RETROLARIUM_MACOS_BUILDER_IMAGE'],
            recipe='tools/toolchains/build-macos.sh',source_commits=dict(cc65='0fca83500b1a32fa1758bf2484562a00381f5642',
            p2bin='e26d8aa8c43e285bac5e3b7df3be1adae515994f',asl='721a327a803585e2d1f59acac93cbd0768213d06'),files=files)
Path('/out/macos-build.json').write_text(json.dumps(record,indent=2)+'\n')
print('MACOS_TOOLCHAIN_BUILD_COMPLETE',len(files))
PY
