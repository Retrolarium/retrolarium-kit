"""Input movies: FCEUX .fm2 and Gens .gmv recordings, one neutral format, and
runs in MAME that snapshot chosen RAM cells.

A movie is a list of frames; each frame holds the pressed buttons of pads one
and two, as MAME's controller masks, and an optional command (soft reset or
power cycle) that comes before that frame's input. The neutral file
(``.rlmovie``) is text: a header, then runs of identical frames,

    # retrolarium movie 1
    platform nes
    source fm2 <sha1 of the recording>
    title Any% with warps
    kind tas
    frames 103652
    offset 0
    ---
    <count> <pad one hex> <pad two hex> [reset|power]

``title``, ``kind`` (tas, longplay, attract, other), ``author``,
``description`` and ``rom`` (the SHA-1 of the image it was recorded on) are
optional, one line each. A movie recorded in MAME (Retrolarium Studio) says
``source mame``: it plays back frame for frame with no alignment.

Frames are numbered as the recording emulator counts them: frame n is the
state after n emulated frames. A run in MAME (mame_movie.lua) feeds the frames
to the emulated pads, reads the requested RAM cells after the frames a check
names, and exits after the last. MAME runs a frame before the script starts
and takes a pad's input a frame later than FCEUX does; ALIGNMENT says how many
leading frames MAME skips and how its frame count trails the recording's, as
measured against FCEUX playing the same movie (equal RAM at every frame
checked). A movie's ``offset`` adds to the skip.

Work RAM starts as the recording emulator leaves it at power-on (POWER_ON):
a game that reads RAM it never cleared (Solomon's Key seeds its random
numbers so) plays differently otherwise. The kit's MAME plugin rlpoweron
fills it before the first instruction. A MAME movie ported from another
emulator's says so (``source mame from fm2 ...``) and keeps that one's RAM.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

from retrolarium_kit.core.errors import KitError

# MAME's controller masks: NES joypad (:ctrlN:joypad:JOYPAD) and the Mega
# Drive 3-button pad (:ctrlN:mdpad:PAD).
NES_MASKS = {"A": 0x01, "B": 0x02, "S": 0x04, "T": 0x08, "U": 0x10, "D": 0x20, "L": 0x40, "R": 0x80}
MD_MASKS = {"U": 0x01, "D": 0x02, "L": 0x04, "R": 0x08, "B": 0x10, "C": 0x20, "A": 0x40, "S": 0x80}
PLATFORMS = ("nes", "megadrive")
# (leading frames MAME skips, frames MAME's count trails the recording's)
ALIGNMENT = {"nes": (2, 1), "megadrive": (2, 1)}

# The longest movie read: a day of play at 60 frames a second.
MAX_FRAMES = 60 * 60 * 60 * 24
# The header lines a movie may describe itself with, in the order written.
DESCRIPTION_KEYS = ("title", "kind", "author", "description", "rom", "machine")
MOVIE_KINDS = ("tas", "longplay", "attract", "other")
COMMANDS = ("reset", "power")
LUA = Path(__file__).with_name("mame_movie.lua")
PLUGINS = Path(__file__).with_name("mame_plugins")
# Power-on work RAM by the recording's emulator: (fill repeated, bytes).
# FCEUX's default is 00 00 00 00 FF FF FF FF over the 2 KiB.
POWER_ON = {"fm2": ("00000000ffffffff", 0x800)}


class MovieError(ValueError, KitError):
    pass


@dataclass(frozen=True)
class Frame:
    pad1: int = 0
    pad2: int = 0
    command: str = ""


@dataclass
class Movie:
    platform: str
    frames: list[Frame]
    source: str = ""
    offset: int = 0
    notes: dict[str, str] = field(default_factory=dict)

    def runs(self) -> list[tuple[int, Frame]]:
        result: list[tuple[int, Frame]] = []
        for frame in self.frames:
            if result and result[-1][1] == frame and not frame.command:
                result[-1] = (result[-1][0] + 1, frame)
            else:
                result.append((1, frame))
        return result


def _sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def read_fm2(path: Path) -> Movie:
    """An FCEUX movie: one ``|commands|port0|port1|port2|`` line a frame,
    gamepads as ``RLDUTSBA`` with ``.`` or a space for a released button."""
    data = path.read_bytes()
    frames = []
    notes = {}
    order = "RLDUTSBA"
    for number, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
        if not line.startswith("|"):
            key, _, value = line.partition(" ")
            if key:
                notes[key] = value
            continue
        fields = line.split("|")
        if len(fields) < 4:
            raise MovieError(f"{path}:{number}: not an fm2 frame")
        try:
            commands = int(fields[1] or "0")
        except ValueError:
            raise MovieError(f"{path}:{number}: not an fm2 frame") from None
        if commands & ~0x03:
            raise MovieError(f"{path}:{number}: FDS or VS commands are not supported")
        pads = []
        for text in fields[2:4]:
            mask = 0
            for index, char in enumerate(text[:8].ljust(8, ".")):
                if char not in ". ":
                    mask |= NES_MASKS[order[index]]
            pads.append(mask)
        command = "power" if commands & 0x02 else "reset" if commands & 0x01 else ""
        frames.append(Frame(pads[0], pads[1], command))
    if notes.get("palFlag", "0") != "0":
        raise MovieError(f"{path}: PAL movies are not supported")
    if notes.get("fourscore", "0") != "0":
        raise MovieError(f"{path}: Four Score movies are not supported")
    return Movie("nes", frames, f"fm2 {_sha1(data)}", notes=notes)


# Gens .gmv: a 64-byte header, then three bytes a frame (pad one, pad two,
# the extra 6-button keys); a cleared bit is a pressed button, bits 0-7 being
# Up, Down, Left, Right, A, B, C, Start.
_GMV_BITS = ("U", "D", "L", "R", "A", "B", "C", "S")


def read_gmv(path: Path) -> Movie:
    data = path.read_bytes()
    if not data.startswith(b"Gens Movie TEST"):
        raise MovieError(f"{path}: not a Gens movie")
    # 0x14 and 0x15: pad one's and pad two's kind, "3" or "6" buttons.
    if data[0x14:0x15] == b"6":
        raise MovieError(f"{path}: a 6-button pad one is not supported")
    if data[0x15:0x16] == b"6":
        raise MovieError(f"{path}: a 6-button pad two is not supported")
    if len(data) < 64:
        raise MovieError(f"{path}: incomplete Gens movie header")
    if data[0x16] & 0x80:
        raise MovieError(f"{path}: 50 Hz Gens movies are not supported")
    body = data[64:]
    if len(body) % 3:
        raise MovieError(f"{path}: the frame data is not a whole number of frames")
    frames = []
    for index in range(0, len(body), 3):
        pads = []
        for value in body[index : index + 2]:
            mask = 0
            for bit, name in enumerate(_GMV_BITS):
                if not value & (1 << bit):
                    mask |= MD_MASKS[name]
            pads.append(mask)
        frames.append(Frame(pads[0], pads[1]))
    description = data[0x18:0x40].split(b"\0", 1)[0].decode("latin-1", "replace")
    return Movie("megadrive", frames, f"gmv {_sha1(data)}", notes={"description": description})


def read_movie(path: Path) -> Movie:
    suffix = path.suffix.lower()
    if suffix == ".fm2":
        return read_fm2(path)
    if suffix == ".gmv":
        return read_gmv(path)
    if suffix == ".rlmovie":
        return read_rlmovie(path)
    raise MovieError(f"{path}: unknown movie format")


def power_on(movie: Movie) -> tuple[str, int] | None:
    """The work RAM fill the movie starts from: its recording emulator's, or
    for a MAME movie ported from another emulator's (``source mame from fm2``)
    that emulator's; None for MAME's own."""
    words = movie.source.split()
    if words[:2] == ["mame", "from"] and len(words) > 2:
        return POWER_ON.get(words[2])
    return POWER_ON.get(words[0]) if words else None


def alignment(movie: Movie) -> tuple[int, int]:
    """How the movie's frames line up with MAME's: none for a recording made
    in MAME itself."""
    return (0, 0) if movie.source.split(" ")[0] == "mame" else ALIGNMENT[movie.platform]


def write_rlmovie(movie: Movie, path: Path) -> None:
    lines = ["# retrolarium movie 1", f"platform {movie.platform}"]
    if movie.source:
        lines.append(f"source {movie.source}")
    for key in DESCRIPTION_KEYS:
        value = " ".join(str(movie.notes.get(key, "")).split())
        if value:
            lines.append(f"{key} {value}")
    lines += [f"frames {len(movie.frames)}", f"offset {movie.offset}", "---"]
    for count, frame in movie.runs():
        line = f"{count} {frame.pad1:02x} {frame.pad2:02x}"
        lines.append(f"{line} {frame.command}" if frame.command else line)
    from retrolarium_kit.core.file_io import atomic_write

    atomic_write(path, ("\n".join(lines) + "\n").encode("utf-8"))


def read_rlmovie(path: Path) -> Movie:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except UnicodeError as exc:
        raise MovieError(f"{path}: expected a UTF-8 Retrolarium movie") from exc
    if not lines or lines[0] != "# retrolarium movie 1":
        raise MovieError(f"{path}: not a Retrolarium movie")
    header: dict[str, str] = {}
    position = 1
    while position < len(lines) and lines[position] != "---":
        key, _, value = lines[position].partition(" ")
        header[key] = value
        position += 1
    platform = header.get("platform", "")
    if platform not in PLATFORMS:
        raise MovieError(f"{path}: unknown platform {platform!r}")
    frames: list[Frame] = []
    for number, line in enumerate(lines[position + 1 :], position + 2):
        parts = line.split()
        if len(parts) not in (3, 4) or (len(parts) == 4 and parts[3] not in COMMANDS):
            raise MovieError(f"{path}:{number}: not a run of frames")
        try:
            count, pad1, pad2 = int(parts[0]), int(parts[1], 16), int(parts[2], 16)
        except ValueError:
            raise MovieError(f"{path}:{number}: not a run of frames") from None
        # Checked before the frames are made: a tiny file must not ask for
        # more memory than a day of play.
        if count < 1 or len(frames) + count > MAX_FRAMES or not (0 <= pad1 <= 0xFF and 0 <= pad2 <= 0xFF):
            raise MovieError(f"{path}:{number}: not a run of frames")
        command = parts[3] if len(parts) == 4 else ""
        frames.append(Frame(pad1, pad2, command))
        frames.extend([Frame(pad1, pad2)] * (count - 1))
    try:
        declared = int(header["frames"]) if "frames" in header else len(frames)
        offset = int(header.get("offset", "0"))
    except ValueError:
        raise MovieError(f"{path}: the frames and offset lines must be numbers") from None
    if declared != len(frames):
        raise MovieError(f"{path}: {len(frames)} frames, the header says {header['frames']}")
    notes = {key: header[key] for key in DESCRIPTION_KEYS if header.get(key)}
    return Movie(platform, frames, header.get("source", ""), offset, notes)


@dataclass(frozen=True)
class Cell:
    """A run of RAM bytes. A cell with a tolerance is a number (``endian``
    big or little) that may differ from the reference by that much: on the
    NES a moved routine can cross a page boundary and cost the odd lag
    frame, so a position may trail by a few pixels."""

    name: str
    address: int
    length: int = 1
    space: str = "program"
    tolerance: int = 0
    endian: str = "big"

    def value(self, text: str) -> int:
        return int.from_bytes(bytes.fromhex(text), "little" if self.endian == "little" else "big")


@dataclass(frozen=True)
class Check:
    """What a run reads: named RAM cells after each listed frame (``end`` is
    the movie's last frame)."""

    cells: tuple[Cell, ...]
    frames: tuple[int | str, ...]


def machine_for(platform: str) -> str:
    return {"nes": "nes", "megadrive": "genesis"}[platform]


def _resolve_frames(check: Check, total: int) -> list[int]:
    if not check.frames:
        raise MovieError("no movie check frames")
    result = []
    for frame in check.frames:
        number = total if frame == "end" else int(frame)
        if not 1 <= number <= total:
            raise MovieError(f"check frame {frame} is outside the movie (1..{total})")
        result.append(number)
    return sorted(set(result))


def run_in_mame(
    movie: Movie,
    rom: Path,
    check: Check,
    *,
    mame: Path,
    machine: str | None = None,
    timeout: float = 3600.0,
    watch: bool = False,
    stay: bool | None = None,
    stop_at: int | None = None,
) -> dict[str, dict[str, str]]:
    """Play the movie on rom in MAME (no window, no sound, unthrottled) and
    return {frame label: {cell: hex bytes}}; a frame label is the number, or
    ``end`` for the movie's last frame. ``watch`` shows it instead: a window
    with sound at the game's speed and the frame counted in a corner, left
    open at the end until it is closed (``stay`` False: closed at the end)."""
    from retrolarium_kit.core.project import MAME_MACHINES

    selected = machine if machine is not None else movie.notes.get("machine") or machine_for(movie.platform)
    if not isinstance(selected, str) or selected not in MAME_MACHINES.get(movie.platform, ()):
        raise MovieError(f"unsupported {movie.platform} MAME machine: {selected}")
    stay = watch if stay is None else stay
    total = len(movie.frames)
    frames = _resolve_frames(check, total)
    skip, trail = alignment(movie)
    # MAME's count trails the recording's: a frame at or before the trail is
    # one MAME never reads.
    if frames and frames[0] <= trail:
        raise MovieError(f"check frame {frames[0]} comes before MAME's first frame; check from {trail + 1} on")
    skip += movie.offset
    played = movie.frames[skip:] if skip >= 0 else [Frame()] * -skip + movie.frames
    # Checkpoints control reads. A viewer can keep watching past the final read.
    end = total if watch else frames[-1]
    if stop_at is not None:
        if not frames[-1] <= stop_at <= total:
            raise MovieError("stop frame must cover the requested checks and lie inside the movie")
        end = stop_at
    last = end - trail
    played = played[:last] + [Frame()] * max(0, last - len(played))
    with tempfile.TemporaryDirectory(prefix="rlmovie-") as directory:
        folder = Path(directory)
        inputs = folder / "input.txt"
        inputs.write_text(
            "".join(
                f"{count} {frame.pad1} {frame.pad2} {COMMANDS.index(frame.command) + 1 if frame.command else 0}\n"
                for count, frame in Movie(movie.platform, played).runs()
            ),
            encoding="utf-8",
            newline="\n",
        )
        reads = folder / "reads.txt"
        reads.write_text(
            "".join(
                f"{frame - trail} {cell.space} {cell.address} {cell.length} {cell.name}\n"
                for frame in frames
                for cell in check.cells
            ),
            encoding="utf-8",
            newline="\n",
        )
        output = folder / "out.txt"
        environment = dict(
            os.environ,
            RL_MOVIE_INPUT=str(inputs),
            RL_MOVIE_READS=str(reads),
            RL_MOVIE_OUTPUT=str(output),
            RL_MOVIE_OFFSET="0",
            RL_MOVIE_FRAMES=str(len(played)),
            RL_MOVIE_STAY="1" if stay else "0",
            RL_MOVIE_DRAW="1" if watch else "0",
        )
        headless = ["-nofilter"] if watch else ["-video", "none", "-sound", "none", "-nothrottle"]
        fill = power_on(movie)
        plugin = []
        if fill:
            environment.update(RL_MOVIE_RAM_FILL=fill[0], RL_MOVIE_RAM_SIZE=str(fill[1]))
            plugin = ["-pluginspath", f"{mame.parent / 'plugins'};{PLUGINS}", "-plugin", "rlpoweron"]
        from retrolarium_kit.core.project import launch_image_plan, ProjectError

        try:
            plan = launch_image_plan(rom, platform=movie.platform, mame=mame, machine=selected, interactive=False)
        except ProjectError as exc:
            raise MovieError(str(exc)) from exc
        command = [
            str(mame),
            *plan["arguments"],
            *headless,
            *plugin,
            "-autoboot_delay",
            "0",
            "-autoboot_script",
            str(LUA),
        ]
        working_directory = plan["working_directory"]
        try:
            result = subprocess.run(
                command,
                cwd=working_directory,
                env=environment,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=None if watch else timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise MovieError(f"MAME did not finish within {timeout} seconds") from exc
        error = Path(str(output) + ".error")
        if error.is_file():
            raise MovieError(f"the MAME movie script failed: {error.read_text(encoding='utf-8').strip()}")
        if result.returncode or not output.is_file():
            raise MovieError(
                f"MAME stopped before the movie ended (exit {result.returncode}): "
                f"{(result.stdout + result.stderr).strip()[-600:]}"
            )
        snapshot: dict[str, dict[str, str]] = {}
        pending = {(frame, cell.name): cell.length for frame in frames for cell in check.cells}
        if not pending:
            raise MovieError("no movie measurements requested")
        try:
            for line in output.read_text(encoding="utf-8").splitlines():
                frame, name, value = line.split(" ", 2)
                number = int(frame) + trail
                length = pending.pop((number, name), None)
                if length is None or len(bytes.fromhex(value)) != length:
                    raise MovieError(f"unexpected measurement at frame {number} for {name}")
                label = "end" if number == total and "end" in check.frames else str(number)
                snapshot.setdefault(label, {})[name] = value
        except ValueError as exc:
            raise MovieError(f"invalid movie measurement: {exc}") from exc
        if pending:
            frame, name = next(iter(pending))
            raise MovieError(f"missing measurement at frame {frame} for {name}")
        return snapshot


def _check_integer(value: object, field: str) -> int:
    if isinstance(value, (int, str)) and not isinstance(value, bool):
        try:
            return int(value)
        except ValueError:
            pass
    raise ValueError(f"{field} must be an integer")


def load_check(path: Path) -> tuple[dict, Check]:
    """A game's movie check (``retrolarium.movie-check`` v1): the movie, the
    RAM cells, the frames to read them after, and the committed expected
    values."""
    try:
        spec = json.loads(path.read_text(encoding="utf-8"))
        if spec.get("schema") != "retrolarium.movie-check" or spec.get("schema_version") != 1:
            raise MovieError(f"{path}: not a retrolarium.movie-check v1 file")
        if not isinstance(spec.get("movie"), str) or not spec["movie"].strip():
            raise ValueError("movie must name a recording")
        if "offset" in spec:
            spec["offset"] = _check_integer(spec["offset"], "offset")
        if not isinstance(spec.get("frames"), list) or not spec["frames"]:
            raise ValueError("frames must be a non-empty list")
        frames = tuple("end" if f == "end" else _check_integer(f, "frame") for f in spec["frames"])
        expected = spec.get("expected", {})
        if not isinstance(expected, dict):
            raise ValueError("expected must be a map of frames")
        for label, values in expected.items():
            if label != "end":
                _check_integer(label, "expected frame")
            if not isinstance(values, dict):
                raise ValueError(f"expected frame {label} must contain cell values")
            for name, value in values.items():
                if not isinstance(value, str):
                    raise ValueError(f"expected frame {label} cell {name} must contain hex bytes")
                bytes.fromhex(value)
        cells = tuple(
            Cell(
                name,
                int(str(item["address"]), 0),
                _check_integer(item.get("length", 1), "cell length"),
                item.get("space", "program"),
                int(item.get("tolerance", 0)),
                item.get("endian", "big"),
            )
            for name, item in spec["cells"].items()
        )
        for cell in cells:
            if cell.length <= 0:
                raise ValueError(f"cell {cell.name} length must be positive")
            for label, values in expected.items():
                if cell.name in values and len(bytes.fromhex(values[cell.name])) != cell.length:
                    raise ValueError(f"expected frame {label} cell {cell.name} has the wrong length")
        return spec, Check(cells, frames)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
        raise MovieError(f"cannot read movie check {path}: {exc}") from exc


def require_checkpoints(check: Check, total: int, expected: dict, stop_at: int | None = None) -> None:
    """Check declared measurements before adding a playback-only stop frame."""
    for frame in _resolve_frames(check, total):
        if stop_at is not None and frame > stop_at:
            continue
        label = "end" if frame == total and "end" in check.frames else str(frame)
        values = expected.get(label)
        if not values or not check.cells or any(cell.name not in values for cell in check.cells):
            raise MovieError(f"missing expected cells for frame {label}; run rltool movie golden first")


def compare(
    expected: dict[str, dict[str, str]], actual: dict[str, dict[str, str]], cells: tuple[Cell, ...] = ()
) -> list[str]:
    """The differences between two snapshots, one line each; a cell with a
    tolerance only counts when it is further off than that."""
    by_name = {cell.name: cell for cell in cells}
    problems = []
    for label, values in expected.items():
        for name, value in values.items():
            got = actual.get(label, {}).get(name)
            if got is not None and bytes.fromhex(got) == bytes.fromhex(value):
                continue
            cell = by_name.get(name)
            if (
                got is not None
                and cell is not None
                and cell.tolerance
                and abs(cell.value(got) - cell.value(value)) <= cell.tolerance
            ):
                continue
            problems.append(f"frame {label}: {name} is {got}, expected {value}")
    return problems


MOVIE_SUFFIXES = (".rlmovie", ".fm2", ".gmv")
# Frames a second, to tell a movie's length.
FRAME_RATES = {"nes": 60.0988, "megadrive": 59.9227}


def describe_movies(folder: Path, *, active_rom: str = "", active_machine: str = "") -> list[dict]:
    """The movies in a folder, for a list to choose from: each one's path,
    platform, length and description. A recording another emulator made is
    described by the movie check that plays it (its ``title``, ``kind``,
    ``author`` and ``description``), a Retrolarium movie by its own header
    when it has one."""
    checks: dict[str, dict] = {}
    for check_path in sorted(folder.glob("*.check.json")):
        try:
            spec = json.loads(check_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(spec, dict) and isinstance(spec.get("movie"), str):
            checks[spec["movie"]] = spec
    result = []
    for path in sorted(folder.iterdir()) if folder.is_dir() else []:
        if path.suffix.lower() not in MOVIE_SUFFIXES or not path.is_file():
            continue
        try:
            movie = read_movie(path)
        except (OSError, ValueError, MovieError):
            continue
        check = checks.get(path.name, {})
        notes = {key: str(check[key]) for key in DESCRIPTION_KEYS if check.get(key)}
        if path.suffix.lower() == ".rlmovie":
            notes = {**notes, **movie.notes}
        machine = notes.get("machine")
        if not machine and active_rom and notes.get("rom", "").lower() == active_rom.lower():
            # A legacy recording can borrow the machine only from the same image.
            machine = active_machine
        rate = 50.0 if machine in ("nespal", "megadriv", "snespal") else FRAME_RATES[movie.platform]
        frames = len(movie.frames)
        result.append(
            {
                "path": str(path),
                "file": path.name,
                "platform": movie.platform,
                "source": movie.source.split(" ")[0],
                "frames": frames,
                "seconds": round(frames / rate, 2),
                "checked": path.name in checks,
                **{key: notes.get(key, "") for key in DESCRIPTION_KEYS},
            }
        )
    return result
