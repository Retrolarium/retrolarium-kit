#!/bin/bash
# Runs only product build targets in the Longreach i386 XP SDK.
set -euo pipefail
export LC_ALL=C
jobs="${JOBS:-4}"
tools=/opt/llvm-runtime-xp/bin/i686-w64-mingw32
mkdir -p /work/assembler-sources /work/build /work/payloads/windows-x86/{cc65,asl,p2bin}
cd /work/assembler-sources
if [ ! -d cc65 ]; then
    git clone --quiet https://github.com/cc65/cc65 cc65
    git -C cc65 checkout --quiet 0fca83500b1a32fa1758bf2484562a00381f5642
fi
test "$(git -C cc65 rev-parse HEAD)" = 0fca83500b1a32fa1758bf2484562a00381f5642
make -C cc65/src -j"$jobs" ca65 ld65 CROSS_COMPILE=i686-w64-mingw32- \
    CC="$tools-clang" AR="$tools-ar" USER_CFLAGS=-DENABLE_VIRTUAL_TERMINAL_PROCESSING=0x0004 \
    LDFLAGS="-static -s -Wl,--no-insert-timestamp" BUILD_ID="Git 0fca835"
if [ ! -d p2bin ]; then
    git clone --quiet https://github.com/Clownacy/p2bin p2bin
    git -C p2bin checkout --quiet e26d8aa8c43e285bac5e3b7df3be1adae515994f
fi
test "$(git -C p2bin rev-parse HEAD)" = e26d8aa8c43e285bac5e3b7df3be1adae515994f
git -C p2bin submodule --quiet update --init --recursive
cmake -S p2bin -B /work/build/p2bin -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_TOOLCHAIN_FILE=/kit-cmake/qt5/toolchain-win-i386-llvm.cmake \
    -DCMAKE_C_FLAGS=-Dinline=__inline -DCMAKE_EXE_LINKER_FLAGS="-static -s -Wl,--no-insert-timestamp"
cmake --build /work/build/p2bin -j"$jobs" --target p2bin
if [ ! -d asl ]; then
    mkdir asl
    tar -xzf /sources/asl-xp-local.tar.gz -C asl --strip-components=1
fi
# The SDK exports a cross CC. rescomp must execute on the Linux build host.
cmake -S asl -B /work/build/asl-host-linux -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_C_COMPILER=/usr/bin/gcc
cmake --build /work/build/asl-host-linux -j"$jobs" --target rescomp
cmake -S asl -B /work/build/asl-x86 -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_TOOLCHAIN_FILE=/kit-cmake/qt5/toolchain-win-i386-llvm.cmake \
    -DCMAKE_C_FLAGS=-D__USE_MINGW_ANSI_STDIO=1 -DCMAKE_EXE_LINKER_FLAGS="-static -s -Wl,--no-insert-timestamp" \
    -DIMPORT_EXECUTABLES=/work/build/asl-host-linux/ImportExecutables.cmake
cmake --build /work/build/asl-x86 -j"$jobs" --target asl
cp cc65/bin/ca65.exe cc65/bin/ld65.exe /work/payloads/windows-x86/cc65/
cp /work/build/p2bin/p2bin.exe /work/payloads/windows-x86/p2bin/
cp /work/build/asl-x86/asl.exe /work/payloads/windows-x86/asl/
for name in as.msg cmdarg.msg ioerrs.msg; do
    cp "/work/build/asl-x86/$name" /work/payloads/windows-x86/asl/
done
