# Nuts & Milk Japan maintained-source support

Kit supports local maintained-source projects for the Japan revision with
profile `nuts-milk-jp.v1`. The matching game source checkout supplies
`nuts_milk.rlj`, `assets/manifest.json`, `config/game_profile.json` and the ca65
source. It is not downloaded from the public source catalog yet.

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
palette tables, the title/menu display list, three fixed music streams, bounded
actor motion/configuration, stage timers and bonus-mode parameters.

Marker-only edits preserve the original terrain RLE, including unused nibble
bits. Terrain edits share the original level-pool capacity. Music editing
retunes notes with fixed nine-frame timing; length changes, conditional noise
effects and a complete sound-driver simulation are not claimed. Preview is
host-side synthesis in Kit and reflects unsaved Studio edits.

Preparation also extracts native preview tables into
`generated/assets/native-preview.json` inside the private source snapshot. It
supplies rendering descriptors, display packets, title attributes and audio
periods/register values. Kit and Studio contain only addresses and decoding
rules, not copies of these tables. The snapshot record hashes this derived file.
Re-prepare an older project to add it without discarding edits. The standalone
`audio render-nuts-milk-wav` command requires its path through
`--native-preview`.

Re-running preparation refreshes changed maintained source. Saved resource edits
carry forward only when their original document baseline is unchanged. A
conflicting source update leaves the older project and its edits intact.

Playtest uses MAME and a separate launch image with one guarded stage operand;
the saved build is unchanged. Stages are numbered 1–50. Attract behavior is
algorithmic, so no recorded Demo editor is exposed. Actor types whose roles are
still unknown retain neutral slot names.

ROMs, extracted payloads, prepared projects and reports remain private and
untracked. Synthetic codec, refresh and audio tests are under
`tests/games/nuts_milk/`. Real-ROM GUI acceptance runs locally through Studio's
`tools/gui_regression/run_source.py`. Security, ACL and race suites run only on
GitHub under the current project policy.
