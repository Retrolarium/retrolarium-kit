# Retrolarium Kit documentation

How the kit builds projects and what each game's editable resources look like.

For a read-only MAME installation, set `RETROLARIUM_MAME_HOME` to a writable
user directory before invoking Kit. Launch plans use it as the working
directory, store settings in `cfg/` and `nvram/`, and search `ini/` and `roms/`
there before the installed resources. Vs. sets retain their own first search
path. `studio fds-bios` finds and installs the user's BIOS under `roms/fds/` in
that directory. Without the variable, Kit uses the MAME installation directory
as before. Smoke runs keep their own configuration per run.

- [toolchains.md](toolchains.md): the assemblers the kit ships and how they are
  pinned, cached and licensed.
- [platform/nes/resources.md](platform/nes/resources.md): the NES resource
  bundle (CHR, palettes, nametables) and its transactional build.
- [platform/nes/text.md](platform/nes/text.md): fixed-width NES text fields and
  screen text.
- [platform/nes/fds_synthesis.md](platform/nes/fds_synthesis.md): FDS wave RAM
  and volume programs of the Disk System games.
- [games/smb/world.md](games/smb/world.md),
  [games/smb/levels.md](games/smb/levels.md),
  [games/smb/music.md](games/smb/music.md): Super Mario Bros. courses, level
  areas and music.
- [games/pacman/maze.md](games/pacman/maze.md),
  [games/pacman/screens.md](games/pacman/screens.md),
  [games/pacman/sound.md](games/pacman/sound.md): Pac-Man maze, screens and
  sound.
- [games/doraemon/rooms.md](games/doraemon/rooms.md) documents seeded World 3
  room generation, matching neighbor passages and candidate previews.
- [games/castle_excellent/reachability.md](games/castle_excellent/reachability.md)
  documents the bounded original-mechanics room route prototype.
