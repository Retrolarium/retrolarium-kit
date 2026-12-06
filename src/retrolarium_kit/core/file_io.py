"""Atomic output helpers shared by authoring and maintained-source adapters."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile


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
