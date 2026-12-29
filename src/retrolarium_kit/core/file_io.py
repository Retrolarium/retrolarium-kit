"""Atomic output helpers shared by authoring and maintained-source adapters."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile


def check_audio_output(output: Path | None, *inputs: Path | None) -> None:
    from retrolarium_kit.core.authoring import AuthoringError
    from retrolarium_kit.core.game_profiles import opened_profile_paths

    if output is None:
        return
    for source in (*inputs, *opened_profile_paths()):
        if source is not None and (
            source.resolve() == output.resolve() or (output.exists() and source.exists() and output.samefile(source))
        ):
            raise AuthoringError(f"Audio output would replace an input: {source}")


def atomic_write(path: Path, payload: bytes, *, durable: bool = True) -> None:
    """Replace path with payload in one step. durable also flushes it to the
    disk first; a built image skips that (the next build makes it again, and
    the flush costs most of a second on Windows)."""
    path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            if durable:
                stream.flush()
                os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def atomic_write_json(path: Path, value: object) -> None:
    atomic_write(
        path,
        (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8"),
    )
