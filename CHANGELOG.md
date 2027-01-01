# Changelog

## 0.6.0 — Unreleased

- Include license identity metadata in the synthetic CRT architecture fixtures.

- Use the Core contract that matches generated Z80 resources with their analysis
  fragments.

- Preserve exact toolchain license bytes across Git checkouts and verify their
  sizes and hashes in source-only and final staging.

- Align the package dependency on Core with the coordinated CI revision.

- Assemble separate Z80 programs before the Mega Drive main program when
  overriding the bundled recipe with a container.

- Replace movie golden values atomically only after MAME returns every requested
  measurement.

- Require separate original and working images in ROM projects.

- Keep the original Alien Soldier region after Hex edits. Play recordings to the
  end unless a stop frame is specified, even with earlier checkpoints.

- Separate private game data, built assemblers and MAME checks into explicit
  integration groups; do not discover sibling game repositories automatically.

- Reject nonpositive movie stop frames and compare hexadecimal snapshots
  independently of their whitespace.

- Report invalid Flicky workspace documents as ordinary Kit errors.

- Reject early terminators in Pac-Man menu and pause screen payloads.

- Keep every Doraemon World 2 orientation when repacking edited screens.

- Verify original ROM identities, recover plain document edits, retain container
  recipes, and reserve Castle state for empty rooms.

- Use the selected machine's launch plan for movie checks, restore power-on RAM
  after power cycles, and reject unsupported 50 Hz GMV inputs.

- Use the project region for Movie plans, verify the machine on Resume and honor
  the recorded machine when a check has no explicit override. Keep the playback
  position and earlier checks across power cycles.

- Track the selected game profile in standalone preset builds and rebuild
  cleaned disassemblies before exporting IPS patches.

- Use the recorded MAME machine for PAL movie durations and match older
  recordings to the active image.

- Plan movies from disassembly workspaces, check the selected revision before
  resuming and keep the original Vs. board for edited images.

- Require complete Flicky fonts and the same graphics asset order as Studio
  before encoding.

- Read SNES container hashes and sizes in Studio workspaces and allow a fresh
  build when the previous artifact is missing.

- Validate movie cell sizes, Solomon streams and Doraemon text before use and
  select PAL noise timing for SMB previews.

- Check maze reachability and final record values. Keep AS labels in column zero
  and handle short ca65 directives and invalid formatter inputs.

- Protect audio inputs during export and import, report malformed audio
  documents, retain Pac-Man note extensions and reject asynchronous MIDI tracks.

- Select game profiles from command inputs and keep reports and builds from
  replacing the discovered profile.

- Reject inconsistent shared bytes in Z80 programs with overlapping ROM spans.

- Preserve local images and unrelated assets during import and repair. Recover
  an interrupted snapshot swap before restoring original documents.

- Use the cartridge revision to time PAL NES sound effects and noise in Studio
  previews.

- Track repository profiles in Studio builds, refresh source-only checksums and
  preserve stream boundaries, controller input and MIDI event order.

- Keep assignment names, quoted bytes and block nesting intact when formatting
  assembly. Quote tool paths for Make.

- Preserve extracted edits during preparation, recover interrupted source
  refreshes and protect custom game profiles during builds.

- Run lint and code formatters on unpacked game projects without requiring Git.
  Respect project exclusions and keep hand-formatted JSON intact.

- Require complete movie checkpoints, the requested image for revision playback
  and results for explicitly selected profile tables.

- Refresh unchanged documents together with their originals, flag conflicting
  edits and duplicate document schemas, and expose FDS synthesis in disk
  projects.

- Recover missing project originals from a fresh export. Check all originals
  before resetting a revision and roll back interrupted writes. Keep movie
  conversions separate from their inputs and align prepared recordings only
  once.

- Preserve local edits during source updates and check script changes before
  replacing files. Refresh resource layouts and Alien Soldier baselines without
  losing edits. Select the movie machine for the active revision.

- Name unreadable documents and invalid movie check fields in diagnostics. Keep
  CLI help available without importing project handlers.

- Report unavailable assembler packages in fresh checkouts. Accept a Flicky
  level writer for IPS patches and show readable movie, demo and route errors.

- Expand Solomon room streams after merging all edits, in direct builds and
  Studio alike. Use the revision container for NES launch validation and the
  assembler directory for older Nuts & Milk layouts.

- Refresh downloaded source files against the previous and current pins. Leave
  edits and project state in place. Skip unrelated broken repositories when
  locating a ROM and let Studio lock its revision before preparation.

- Protect existing files during game extraction and project upgrades. Refresh
  read-only tables on prepare and keep Alien Soldier originals intact when a
  later document conflicts with the new profile.

- Recognize Nuts & Milk Japan in Studio's Open ROM catalog. Prepare the pinned
  ca65 source and edit levels, object slots, CHR, metatiles, palettes, screens,
  motion and audio. `audio render-nuts-milk-wav` previews current scores and
  noise effects. MAME stage Playtest uses a separate launch image.

- Reuse unchanged Alien Soldier exports and parsed Mega Drive routines when
  reopening projects. Rebuild changed content from source.

- Link Linux x86_64 assemblers dynamically against glibc and check that they
  require no version newer than 2.17. Restrict direct dependencies to libc and
  optional libm. Run reference builds on Ubuntu 22.04 and Debian 12 in CI.

- Leave byte-identical source refreshes unchanged instead of rotating another
  complete backup. Preserve distinct earlier edits and interrupted swaps.

- Stage Kit sources without requiring materialized host payloads when the caller
  rebuilds and validates them separately. Accept only the matching amd64 VC100
  CRT in Windows x64 staging. Document both Windows LLVM CRT profiles, the
  static SDK CRT and their pending redistribution reviews.

- Stage each of the four planned release hosts separately, including Studio's
  embedded Kit. Exclude other hosts' payloads and corresponding sources; verify
  the staged inventory. Verify the Linux assembler ABI separately from the
  Studio package requirements.

- Recover interrupted source snapshot swaps without replacing saved edits,
  retain earlier backups and detect source-file deletions. Check fresh linker
  symbols against the resource placement contract before merging document edits.
  Require coverage of every editable span, including nested record-table planes.

- Include Nuts & Milk in ordinary CI discovery and guard nested test packages.
  Report invalid source metadata and truncated stage records consistently.

- Declare pinned macOS x64 and Windows x86 assemblers alongside Windows/Linux
  x64. Package host-specific wheels and reproduce Windows x86 ASL source from
  the upstream archive and checked-in patch. Private four-platform RC acceptance
  does not replace public dependency redistribution reviews.

- Store verified repository records outside game projects, bound to canonical
  paths and the current pinned catalog. Ignore project-supplied trust markers;
  migrate older/moved projects by comparing their scripts with the pinned
  archive. Preserve explicit consent and development overrides.

- Check executable imports and bytecode, bound repository downloads, and leave
  user Git checkouts unmarked. Pin the source of the Core dependency.

- Add original synthetic SMB fixtures for public tests, keeping full ROM-based
  integration corpora local and outside Git/releases.

- Support source-built Alien Soldier resources and improve Flicky palettes,
  sound, source upgrades and playtests. Keep repository status checks passive.

- Harden resource writes, build/cache handling and movie playback. Run shared
  portable Python tests and document installation and recognized ROM hashes.

- Keep public distribution pending separate reviews of both Windows runtime
  profiles and acceptance of all four target packages.

## 0.5.0

Tagged baseline:
[v0.5.0](https://github.com/Retrolarium/retrolarium-kit/tree/v0.5.0).

## Early development milestones

These versions tracked internal development before the first public tag,
`v0.5.0`. The public Git history combines the NES resource work from `0.4.0` and
the Studio project work from `0.5.0` in
[one commit](https://github.com/Retrolarium/retrolarium-kit/commit/dcd6f84e4f11660d8e39d58601b9ab532e25592e).

- **0.4.0 (2026-09-11)** — Added typed NES resource bundles for editing CHR
  tiles, palettes and nametables.
- **0.3.0 (2026-09-11)** — Introduced game profiles and the first game codec for
  editing Castle Excellent rooms and objects within the game's limits.
- **0.2.0 (2026-09-11)** — Bundled build tools for NES, SNES and Mega Drive and
  verified their checksums before use.
- **0.1.0 (2026-09-10)** — Introduced `rltool` to disassemble NES NROM images
  into ca65 projects and verify byte-for-byte rebuilds.
