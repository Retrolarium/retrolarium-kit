# Bundled build toolchains

## Decision

The planned release retains four hosts: Windows x64, Windows x86 for XP/Win7,
Linux x64 and macOS x64. All four are currently a private release-candidate
matrix, not a declaration of published binaries. Runtime acceptance and
permission to publish binary dependencies are separate gates. The Linux
assemblers use the system glibc dynamically. Their ABI check and the independent
Studio package review have different scopes. The Microsoft CRT review for both
Windows LLVM profiles is also pending below. Passing private development tests
does not establish public release readiness.

`retrolarium-kit` owns the compiler identities required by its generated and
authoring projects. A normal wheel installation carries the payload bytes; first
use materializes them from package data into a writable cache and checks every
size and SHA-256 before returning a command path. There is no implicit network
access and no fallback to an uncontrolled `PATH` executable.

The release is deliberately smaller than the full set of toolchains the game
disassemblies have used over time:

| Suite       | Component    | Identity                 | Windows x64 | Windows x86 | Linux x64 | macOS x64 |
| ----------- | ------------ | ------------------------ | ----------- | ----------- | --------- | --------- |
| `nes`       | ca65 + ld65  | cc65 2.19, Git `0fca835` | pinned      | pinned      | pinned    | pinned    |
| `megadrive` | Flamewing AS | 1.42 Beta, build 212     | pinned      | pinned      | pinned    | pinned    |
| `megadrive` | p2bin        | Clownacy `e26d8aa8...`   | pinned      | pinned      | pinned    | pinned    |

These columns describe the manifest's binary identities, not public release
approval. Target runtime and redistribution gates are separate.

This covers Castle Excellent, Castlequest, Doraemon, Pac-Man, SMB1 and Solomon's
Key on NES, plus the Flicky and Alien Soldier AS/p2bin build contract. It also
covers the common build-212 toolchain used by S1/SK-derived projects.

## Why not copy every executable named `asw.exe`

The local corpus contains four distinct Windows AS executables:

- the current Flamewing build 212 used by Flicky, Alien Soldier and the
  S1/SK-derived projects;
- a different modified build-212 family used by the S2 project;
- historical build 58 in the Shining Force I project;
- build 228 plus companion utilities in the Shining Force II project.

Their byte identities are not interchangeable merely because they accept a
similar dialect. Legacy profiles will be added only with a project fixture that
proves which commands are required and whether the output remains exact. This
prevents a larger but ambiguous wheel from silently selecting the wrong
assembler.

## How the payloads are built

Windows and Linux payloads are built from source by `tools/toolchains/build.sh`,
with a separate pinned builder for each host:

- cc65's `ca65` and `ld65` from <https://github.com/cc65/cc65> at commit
  `0fca83500b1a32fa1758bf2484562a00381f5642`, with the build id `Git 0fca835`;
- AS (`asl` and its message catalogs) from the Flamewing source archive
  `asl-flamewing-721a327a803585e2d1f59acac93cbd0768213d06.tar.gz` in
  `core/toolchains/sources`, the same revision for Windows and Linux;
- p2bin from <https://github.com/Clownacy/p2bin> at commit
  `e26d8aa8c43e285bac5e3b7df3be1adae515994f`, with its submodules.

The Linux x86_64 builder is the manylinux2014 image pinned by registry digest in
`tools/toolchains/linux-image`. All four executables require a dynamic loader
and `libc.so.6`. The only optional direct dependency is `libm.so.6`. The build
checks all versioned imports against glibc 2.17 with readelf. CI runs both
assembler/linker pairs on synthetic inputs in the builder and in pinned Ubuntu
22.04 and Debian 12 images with networking disabled. Studio independently
rebuilds its tools with Longreach LLVM and checks the ABI of its complete Debian
package.

Windows x64 programs use MinGW-w64 and static linking without timestamps. The
Dockerfile pins Debian bookworm-slim and a dated package snapshot. The manifest
records this default under `build_environment` and the Linux override under
`host_build_environments`.

Build the payloads with `tools/build_toolchains.ps1` on Windows or
`tools/build_toolchains.sh` on Linux and macOS; both run `build.sh` with
`core/toolchains/sources` read-only and `core/toolchains/payloads` as its output
(the POSIX script runs the container as the calling user). For Linux alone, run
`bash tools/build_toolchains.sh 4 linux-x86_64` or
`./tools/build_toolchains.ps1 -Jobs 4 -Target linux-x86_64`.
`tools/toolchains/write_manifest.py` writes the manifest after a deliberate
rebuild (a new image, snapshot or source commit); an unchanged rebuild needs no
new manifest. `rltool build-tools status` and
`python tools/check_toolchain_payloads.py` compare the payloads with it.

The payloads are not tracked. A wheel must carry them, so run
`python tools/check_toolchain_payloads.py` before `python -m build` or
`uv build`: it fails, naming every missing or changed file and the script that
builds them, when the payloads are incomplete.

## Host-specific wheels

Select the package host explicitly. Other hosts need not be built or installed:

```sh
python tools/check_toolchain_payloads.py --host linux-x86_64
python tools/package_kit.py --host linux-x86_64 --out build/wheels
```

The packaging environment needs setuptools 77 or later and wheel. Supported host
values are `windows-x86_64`, `windows-x86`, `linux-x86_64` and `macos-x86_64`.
Each wheel carries only that host's manifest entries, executables and
corresponding sources; its platform tag prevents installation on a different
host. The original source checkout and complete four-host manifest are
unchanged. Direct `python -m build` collects every materialized payload and is
unsuitable for distributing these host-specific packages. With no `--host`, the
payload checker audits the four planned release hosts; `--all-hosts` explicitly
audits every host declared in the manifest, including future development-only
hosts. Package identity checks do not replace runtime or licensing acceptance on
the target operating system.

Studio packages use the same staging operation without building a wheel:

```sh
python tools/package_kit.py --host windows-x86_64 --stage-only --out build/kit-stage
```

The destination must be empty. Copy its `src/retrolarium_kit` into the
application's Kit directory. Staging copies only the selected host's manifest,
payloads and corresponding sources, and verifies the resulting inventory and
hashes. Use `windows-x86`, `linux-x86_64` or `macos-x86_64` for the other three
packages.

## macOS x86-64 payloads

The separate `tools/toolchains/build-macos.sh` recipe builds the same pinned
sources for **macOS x86-64, deployment target 10.13**, using the existing local
[Longreach Qt](https://github.com/OpenKaryon/longreach-qt)
`qt5-macos-amd64-llvm21` SDK. It does not download or build that SDK. The
manifest records its immutable image ID and source commits under
`host_build_environments.macos-x86_64`. Apple Silicon and earlier macOS versions
have not been accepted by this gate.

Build into an ignored/private directory with the SDK already installed locally:

```sh
python tools/build_toolchains_macos.py --out build/toolchains-macos
python tools/toolchains/register_macos.py \
    --payloads build/toolchains-macos/macos-x86_64 \
    --build-record build/toolchains-macos/macos-build.json
python tools/check_toolchain_payloads.py
```

The wrapper resolves the local image to its immutable ID before starting the
container. Its output contains `macos-build.json` and seven payload files:
`ca65`, `ld65`, `asl`, `p2bin` and three AS message catalogs. Registration
checks sizes, hashes, source pins and Mach-O x86-64 identities before adding the
host. The existing Windows/Linux records remain unchanged; regenerating them
with `write_manifest.py` preserves separately registered hosts. Changing a
component source pin requires rebuilding its separately registered hosts too.

The materialized tools have executed on macOS 10.13.6: ca65/ld65 built an exact
two-byte synthetic NES image, and AS/p2bin built an exact four-byte synthetic
68000 image. These ROM-free probes establish native execution, not acceptance of
every game or readiness of a distributable macOS application package. AS uses
the same complete GPL corresponding-source archive as the other hosts. Payload
binaries and local build records remain ignored by Git.

## Rights and provenance

- cc65 is redistributed under its zlib license (`licenses/cc65-Zlib.txt`).
- AS is GPL-2.0-or-later. The package carries the complete Flamewing source
  archive the binaries are built from (`corresponding_sources` in the manifest),
  the message catalogs and the GPL text.
- p2bin is the ISC-licensed Clownacy fork.
- Windows x86 AS uses the separately pinned `asl-xp-local.tar.gz` corresponding
  source, including `COPYING` and `asl-x86-crt.patch`. Other hosts retain the
  unmodified upstream archive.
- Windows x86 also carries Microsoft's `msvcr100.dll`, supplied by the builder
  from a licensed VC100 distribution. It is not covered by the assembler's GPL,
  zlib or ISC licenses. Its redistribution terms and the distributor's
  entitlement must be recorded before public binary publication. Local file
  possession and a matching SHA-256 establish identity, not redistribution
  permission. This review remains pending; private RC acceptance is separate.
- Studio's LLVM Windows x64 package likewise carries the amd64 VC100 runtime
  extracted from the pinned `vcredist_x64.exe`; the x86 package uses
  `vcredist_x86.exe`. Staging checks the selected PE architecture and identity.
  The same redistribution review applies to both architectures; including the
  EULA and checking a hash do not establish the distributor's entitlement.
- The LLVM application build also uses the Microsoft static CRT from the pinned
  xwin SDK (`/MT`, including `libcmt.lib`). It is a different input from the
  adjacent VC100 DLL and must be covered by the SDK/runtime review. LLVM
  compilation does not change those runtime terms. Studio records each target's
  pending or completed review independently in its release qualification file.

## Source refresh backups

Refreshing to identical source and documents is a no-op: it does not rotate
`.before-refresh` or create another archive. Changed snapshots retain the
previous snapshot, and an older distinct backup is archived before the swap.
These archives may contain unique edits; they are not disposable build caches.
Existing archives and failed swaps are preserved. Choosing a history retention
policy or removing old versions is a separate operation, not an automatic side
effect of a successful source refresh.

The authoritative machine-readable record is
`src/retrolarium_kit/core/toolchains/manifest.json`: package paths, installed
paths, sizes, hashes, licenses, source revisions, supported hosts and the build
environment.

## API and cache boundary

`materialize_build_toolchain("nes")` returns `ca65` and `ld65` paths.
`materialize_build_toolchain("megadrive")` returns `asl`, `p2bin`, and the
required `AS_MSGPATH` environment. The default cache is under Local AppData on
Windows or the XDG cache root elsewhere; `RETROLARIUM_TOOLCHAIN_HOME` and the
explicit API argument can relocate it.

The package directory is treated as immutable. This matters for system Python
installs and ensures that restoring executable bits on Unix never mutates the
wheel installation. A cache entry is accepted only after all files match the
manifest.

## Native project build boundary

Review third-party sources before assembly. Directives such as `.incbin` and
`binclude` can include any file readable by the user in the resulting ROM. On
Windows, standalone ASL builds without Studio's UTF-8 argument adapter may
require paths representable in the active ANSI code page.

Generated NES and SNES manifests select the fixed `ca65-ld65-v1` recipe;
generated Mega Drive manifests select `asl-p2bin-v1`. `rltool project build`
materializes the declared suite and invokes its commands directly without a
shell, Make, Docker or a repository-local `bin/`. The build result records the
toolchain release, host and recipe. `--container IMAGE` remains an explicit
compatibility override using the manifest's literal argv array;
`--container default` selects the manifest's `default_container`. Docker runs
only with one of them: a build operation without a bundled recipe fails with
"this build needs a container: rerun with --container IMAGE" instead of starting
the declared image by itself. The container gets the project folder bind-mounted
at `/work` (the path quoted inside `--mount`; a path holding a double quote or a
line break is refused), runs as the calling user on POSIX (`--user uid:gid`) so
`build/` stays the user's, and is stopped when it exceeds the 15-minute build
bound (`core/containers.py`).

The native gate currently rebuilds real modular emitter output byte-identically
for NES, SNES and Mega Drive. This validates AS-specific `binclude` output as
well as the compiler probes.

The complete Castle Excellent source at commit `7a04b408...` was also copied to
an ignored clean workspace without its repository-local `bin/`, previous build
directory or ROM inputs. The materialized NES suite passed the source project's
own pinned-binary audit and produced the canonical 65,552-byte image with
SHA-256 `fd6214cdc441070b9edab74b9c31ad16007bd0873e32c0c883de4544ca69f261`.
Neither the source checkout nor the resulting image is tracked here.

## Next compatibility gates

1. Build Flicky using materialized AS/p2bin with its repo-local compiler
   directory hidden.
2. Add modified AS and historical Shining Force profiles only alongside exact
   build fixtures and their complete GPL corresponding sources.

## Experimental Windows x86 payloads

An opt-in `windows-x86` host adds ca65/ld65, ASL and p2bin built with the
Longreach Qt i386 XP SDK (LLVM 21.1.8). Existing Windows x64, Linux and macOS
entries are preserved. Core selects x86 payloads for a 32-bit Windows Python,
including when the native OS is 64-bit; explicit host arguments remain exact.

```powershell
python tools/build_toolchains_windows_x86.py --qt-kit path/to/longreach-qt --crt path/to/licensed/msvcr100.dll
python tools/toolchains/register_windows_x86.py --payloads build/toolchains-windows-x86/payloads/windows-x86 --build-record build/toolchains-windows-x86/windows-x86-build.json
python tools/check_toolchain_payloads.py
```

The CRT is the licensed Microsoft VC100 x86 build whose SHA-256 is
`1221a09484964a6f38af5e34ee292b9afefccb3dc6e55435fd3aaf7c235d9067`. It is
supplied explicitly, copied beside each component, and pinned in the manifest.
Payload executables and DLLs remain ignored build output.

To reconstruct the x86 ASL corresponding source without a private workspace:

```sh
python tools/toolchains/prepare_asl_x86_sources.py --check --out build/asl-x86-sources.tar.gz
```

This applies the checked-in patch to the pinned upstream archive and verifies
every resulting file against the existing Windows x86 archive. Output uses
deterministic tar/gzip metadata; two runs produce the same SHA-256. Historical
archive timestamps are not reproduced, so its whole-file hash differs from the
older manifest pin. Updating that pin requires a separate deliberate
registration; the recipe does not change it or any assembler binary.

The x86 ASL source archive includes `tools/toolchains/asl-x86-crt.patch`: its
checked `strcpy` implementation and all callers are renamed together to avoid a
CRT import collision. The checks remain present. ANSI stdio is enabled for
correct 64-bit listing formats. Other platforms retain the original
corresponding-source archive. The manifest's per-host build record identifies
the exact SDK image, Longreach commit and pinned input commits.

Local acceptance used real Studio GUI workflows on XP SP3 x86 and Win7 SP1 x64
with the same x86 Python and tool payloads. Private ROMs and evidence remain
local. This does not establish installer, emulator, all filesystems or hardware
compatibility. Security, race and ACL suites run on GitHub only.
