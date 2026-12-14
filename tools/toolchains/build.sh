#!/bin/bash
# Run in the pinned manylinux2014 image for Linux or the Debian
# Dockerfile for Windows. Only the selected host's files go to /out.
set -euo pipefail

CC65_COMMIT=0fca83500b1a32fa1758bf2484562a00381f5642
P2BIN_COMMIT=e26d8aa8c43e285bac5e3b7df3be1adae515994f
ASL_ARCHIVE=/sources/asl-flamewing-721a327a803585e2d1f59acac93cbd0768213d06.tar.gz
WINDOWS=x86_64-w64-mingw32
WINDOWS_LINK="-static -s -Wl,--no-insert-timestamp"
LINUX_LINK="-s -static-libgcc"
JOBS="${JOBS:-$(nproc)}"

host=${1:-windows-x86_64}
case "$host" in
linux-x86_64 | windows-x86_64) ;;
*)
    echo "Unsupported build host: $host" >&2
    exit 1
    ;;
esac
work=/tmp/toolchains
mkdir "$work"
export SOURCE_DATE_EPOCH=1704067200
export LC_ALL=C
export TZ=UTC

# cc65: ca65 and ld65, named as before ("V2.19 - Git 0fca835"; left to
# itself the makefile asks git, whose short form can grow).
CC65_BUILD_ID="Git ${CC65_COMMIT:0:7}"
checkout() {
    git init --quiet "$1"
    git -C "$1" remote add origin "$2"
    git -C "$1" fetch --quiet --depth 1 origin "$3"
    git -C "$1" checkout --quiet --detach "$3"
}
checkout "$work/cc65" https://github.com/cc65/cc65 "$CC65_COMMIT"
checkout "$work/p2bin" https://github.com/Clownacy/p2bin "$P2BIN_COMMIT"
git -C "$work/p2bin" submodule --quiet update --init --recursive
mkdir -p "$work/asl"
tar -xzf "$ASL_ARCHIVE" -C "$work/asl" --strip-components=1
cmake_flags=(-DCMAKE_BUILD_TYPE=Release)
suffix=""
cross=""
if [ "$host" = linux-x86_64 ]; then
    link="$LINUX_LINK"
    # GNU make 3.82 can enumerate wildcard matches in filesystem order.
    # Stabilize both common.a and the two final link lines.
    sed -i 's|$$(wildcard $1/\*.c)|$$(sort $$(wildcard $1/*.c))|' "$work/cc65/src/Makefile"
    grep -Fq '$$(sort $$(wildcard $1/*.c))' "$work/cc65/src/Makefile"
    # AS requests a diagnostic introduced in GCC 11. The pinned compiler
    # is GCC 10. Filter that flag only, leaving the source archive unchanged.
    cat >"$work/gcc10.sh" <<'SH'
#!/bin/bash
args=()
for arg in "$@"; do
    if [[ "$arg" != -Warray-parameter=2 ]]; then args+=("$arg"); fi
done
exec "${args[@]}"
SH
    cmake_flags+=(-DCMAKE_POLICY_VERSION_MINIMUM=3.5 "-DCMAKE_C_COMPILER_LAUNCHER=bash;$work/gcc10.sh")
else
    link="$WINDOWS_LINK"
    suffix=".exe"
    cross="$WINDOWS-"
    cmake_flags+=(-DCMAKE_SYSTEM_NAME=Windows -DCMAKE_SYSTEM_PROCESSOR=x86_64 -DCMAKE_C_COMPILER="${cross}gcc")
    # Only the native message compiler is needed for a cross build.
    cmake -S "$work/asl" -B "$work/native" -DCMAKE_BUILD_TYPE=Release
    cmake --build "$work/native" -j"$JOBS" --target rescomp
    cmake_flags+=(-DIMPORT_EXECUTABLES="$work/native/ImportExecutables.cmake")
fi
make -C "$work/cc65/src" -j"$JOBS" ca65 ld65 CROSS_COMPILE="$cross" LDFLAGS="$link" BUILD_ID="$CC65_BUILD_ID"
for component in p2bin asl; do
    cmake -S "$work/$component" -B "$work/$component-target" "${cmake_flags[@]}" -DCMAKE_EXE_LINKER_FLAGS="$link"
    cmake --build "$work/$component-target" -j"$JOBS" --target "$component"
done
out="/out/$host"
mkdir -p "$out/cc65" "$out/asl" "$out/p2bin"
cp "$work/cc65/bin/ca65$suffix" "$work/cc65/bin/ld65$suffix" "$out/cc65/"
cp "$work/p2bin-target/p2bin$suffix" "$out/p2bin/"
cp "$work/asl-target/asl$suffix" "$out/asl/"
for file in as.msg cmdarg.msg ioerrs.msg; do
    cp "$work/asl-target/$file" "$out/asl/"
done
if [ "$host" = linux-x86_64 ]; then
    bash "$(dirname "$0")/check-linux.sh" "$out"
    bash "$(dirname "$0")/smoke-linux.sh" "$out"
fi
cd /out && find "$host" -type f | sort | xargs sha256sum
