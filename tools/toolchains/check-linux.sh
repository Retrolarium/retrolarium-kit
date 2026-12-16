#!/bin/bash
# Run in the builder, where binutils is available.
set -euo pipefail
export LC_ALL=C
for path in cc65/ca65 cc65/ld65 asl/asl p2bin/p2bin; do
    file="$1/$path"
    readelf -W -l "$file" | grep 'Requesting program interpreter: /lib64/ld-linux-x86-64.so.2'
    readelf -W -d "$file" | awk -v file="$file" '
        $2 == "(NEEDED)" {
            if ($NF == "[libc.so.6]") libc = 1
            else if ($NF != "[libm.so.6]") {
                print file ": unexpected NEEDED dependency " $NF > "/dev/stderr"
                failed = 1
            }
        }
        END {
            if (!libc) print file ": missing NEEDED libc.so.6" > "/dev/stderr"
            exit (failed || !libc)
        }'
    highest=$(readelf -W -V "$file" | grep -oE 'GLIBC_[0-9.]+' | sort -V | tail -1)
    echo "$path: $highest"
    test "$(printf '%s\n' "$highest" GLIBC_2.17 | sort -V | tail -1)" = GLIBC_2.17
done
