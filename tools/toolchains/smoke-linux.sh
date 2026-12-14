#!/bin/bash
# Works in minimal glibc images without a compiler or Python.
set -euo pipefail
tools=$(cd "$1" && pwd)
cd "$(mktemp -d)"
cat >probe.asm <<'ASM'
.segment "ROM"
.byte $52, $4C
ASM
cat >probe.cfg <<'CFG'
MEMORY { ROM: start = $8000, size = $0002, file = %O; }
SEGMENTS { ROM: load = ROM, type = ro; }
CFG
"$tools/cc65/ca65" -o probe.o probe.asm
"$tools/cc65/ld65" -C probe.cfg -o nes.bin probe.o
cat >probe.asm <<'ASM'
                cpu 68000
                org $000000
                dc.b $52, $4C
                end
ASM
AS_MSGPATH="$tools/asl" "$tools/asl/asl" -q -o probe.p probe.asm
"$tools/p2bin/p2bin" probe.p md.bin -p=FF
for output in nes.bin md.bin; do
    test "$(wc -c <"$output")" -eq 2
    test "$(cat "$output")" = RL
done
echo "NES and Mega Drive probes passed"
