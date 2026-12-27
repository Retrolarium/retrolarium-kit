# Nuts & Milk Japan

Studio's **File → Open ROM** uses the Kit catalog to fetch the pinned
[Nuts & Milk source](https://github.com/RetrolariumLab/nuts_and_milk_src). Kit
checks the source tree, then prepares revision `jp` using profile
`nuts-milk-jp.v1`. The source supplies `nuts_milk.rlj`, `assets/manifest.json`,
`config/game_profile.json` and the ca65 code. For a local checkout, use the
commands below.

Supply your own ROM whose SHA-256 is
`e70b0059f7e3fea7ebaebf2bc4b80468ddad0b04e344e8e5359a3fa55f48dd28`. From a Kit
checkout, prepare the game descriptor and then use the returned project path:

```sh
python rltool.py studio prepare /path/to/source/nuts_milk.rlj --revision jp --rom /path/to/private.nes
python rltool.py studio validate /path/to/source/.retrolarium/jp/nuts-milk-jp.rlj
python rltool.py studio build /path/to/source/.retrolarium/jp/nuts-milk-jp.rlj
python rltool.py studio verify /path/to/source/.retrolarium/jp/nuts-milk-jp.rlj
```

The build assembles the maintained ca65 source, then applies typed resource
writers to the assembled image. An unmodified project must reproduce every
original ROM byte. Resources include 512 CHR tiles, 50 fixed 16×11 stages, two
palette tables, the title/menu display list, 18 native music/effect entries and
three noise auditions, four writable terrain metatiles, bounded actor
motion/configuration, stage timers and bonus-mode parameters.

Marker-only edits preserve the original terrain RLE, including unused nibble
bits. Terrain edits share the original level-pool capacity. Music editing
retunes notes at each entry's native fixed cadence (3, 5 or 9 frames, including
initial counters). Shared stream aliases stay consistent; length changes and
state-dependent stream transitions are not writable. Preview is host-side
synthesis in Kit and reflects unsaved Studio edits. It includes pulse sweeps and
separate auditions of the three conditional noise effects, with the native noise
period, envelope and length operands. Score preview does not invent noise events
in music that the game triggers from player actions. A complete sound-driver
simulation is not claimed.

Preparation also extracts native preview tables into
`generated/assets/native-preview.json` inside the private source snapshot. It
supplies rendering descriptors, display packets, title attributes and audio
periods/register values, bonus sprite substitutions, the HUD and additional CHR
animation mappings, including both single-tile spinning-hazard frame cycles.
These hazards use 8×8 tiles, while actor compositions use 16×16 sprites. Kit and
Studio contain only addresses and decoding rules, not copies of these tables.
The snapshot record hashes this derived file. Re-prepare an older project to add
it without discarding edits. The standalone `audio render-nuts-milk-wav` command
requires its path through `--native-preview`.

Re-running preparation refreshes changed maintained source. Saved resource edits
carry forward only when their original document baseline is unchanged. A
conflicting source update leaves the older project and its edits intact.

## Maintained source builds

The current source entry is `src/revisions/jp.asm`, with native layout in
`config/linker/nrom128.cfg`. Kit also accepts the earlier published
`generated/main.asm` layout. Repository Make builds use extracted assets under
`assets/generated/`; `split` overwrites those assets, while ordinary builds
consume the current files. Studio preparation extracts its own original assets
inside an immutable source snapshot; root asset edits belong to the direct
source build, and Studio edits its project documents.

The source's `verify` target compares against the original ROM. `studio verify`
instead checks that an artifact matches its current project/documents. It can
accept an intentionally changed artifact. Neither check substitutes for the
other.

Kit identifies the original input before resource serialization. It assembles
the maintained source separately, then applies document changes to that result.
Independent code edits survive; conflicting source/document writes to the same
byte are rejected. Native image size and header stay fixed. The resource codecs
retain their original-source identity checks. Annotating a source must preserve
the original bytes, while an intentional code edit is allowed to change them.

Source `profile-check` compares eight fixed resource spans with ld65 symbols
through `config/profile_tables.json`. A spec entry with `resource` binds its
label/span to that resource's `file_offset` and `size`, including revision
overrides. This detects profile drift without copying asset contents into Kit.

Playtest uses MAME and a separate launch image with one guarded stage operand;
the saved build is unchanged. The guarded operand is the normal game-start
instruction at CPU $C23D, not the DESIGN/editor initializer at $E14A. Optional
`--cell 0..175` sets the player slot in that launch image only; Studio's start
chip and player library use this path. Native readiness checks reject editor and
attract modes. Stages are numbered 1–50. Attract play reads 18 button/countdown
records at CPU $C070; durations count control reads (possibly several per video
frame), with zero meaning 256 reads. No Demo editor is exposed: writable
execution/lifetime bounds remain unqualified. Actor types whose roles are still
unknown retain neutral slot names.

ROMs, extracted payloads, prepared projects and reports remain private and
untracked. Synthetic codec, refresh and audio tests are under
`tests/games/nuts_milk/`. Real-ROM GUI acceptance runs locally through Studio's
`tools/gui_regression/nuts_milk_jp_suite.json` and the workflow matrix.
Security, ACL and race suites run only on GitHub under the current project
policy.

Studio's main palette sample is one CHR sheet recolored by the selected row;
stage palettes show the corresponding stage automatically. Native actor walk,
state/fall poses and bonus bobbing are additional read-only animation views;
their shared pixels remain editable in Graphics. The existing special-actor
motion/configuration editors retain their bounded writes. Bonus scenes hide
enemy/spring pieces as the gameplay loader does and show the separate goal
actor, rather than exposing the intermediate DESIGN-mode scene.

## Terrain metatiles

The Metatiles tab exposes four shared 16×16 background blocks. Each block has
four CHR indexes from the background pattern bank and a BG 0–3 palette selector.
The palette is repeated in all four two-bit fields of the native attribute byte;
three trailing bytes per descriptor and the adjacent sprite descriptors stay
untouched. Appearance changes apply to all stages; terrain collision codes stay
unchanged. Stage-dependent colours preview the last selected stage.

Adding this resource to an older source project preserves existing edits only
when every old resource baseline matches the new source. A source change under
an existing edited resource still blocks migration. Audio display names follow
[the call-site audit](nuts_milk_audio.md); codec IDs and saved labels stay
stable.

## Compatibility facts and private data

The codec and MAME bridge contain addresses, lengths, slot types, counters and
labels needed to interpret the game's formats. These are integration facts, not
copied graphics, audio streams, level tables or game text. Artwork, native
preview tables and editable resource contents are extracted from the owner's ROM
into a private project. The launch-site guard compares with that verified
private ROM at runtime; no instruction sequence or short-range digest is stored
in this adapter. Keep private ROMs, extracted documents and GUI reports out of
Git.

## Native layout contract

Source builds compare fresh ld65 symbols with `config/profile_tables.json`
before applying any document changes. Every editable resource storage span must
be bound, including each `nes.record-table.v1` plane. A contract that covers
graphics but omits timer, actor-configuration or bonus tables is incomplete and
the build refuses it. Older source checkouts need the complete eleven-resource
contract before building with this adapter; refreshing a project alone cannot
repair missing metadata in its source repository.

A record-table binding names `resource`, zero-based `table`, native `label` and
`size`. The checker derives the profile span from the record count and field
count, including column layouts and revision overrides. For example, two
synthetic two-byte records need a four-byte native span. No original table
values are stored in the contract.
