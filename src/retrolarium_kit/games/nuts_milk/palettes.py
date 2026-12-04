"""Nuts & Milk palette resources with verified PPU mirror aliases."""

from __future__ import annotations

import functools

from retrolarium_kit.platform.nes.resources import (
    NesCodec,
    decode_palette,
    parse_palette,
    register,
)

CODEC = "nuts-milk.palette-table.v1"

register(
    NesCodec(
        CODEC,
        decode=functools.partial(decode_palette, mirror_pairs=True),
        parse=functools.partial(parse_palette, mirror_pairs=True),
    )
)
