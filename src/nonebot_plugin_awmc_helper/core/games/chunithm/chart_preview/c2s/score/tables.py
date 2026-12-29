"""原始 C2S score 引擎使用的布局和常量表。"""

from __future__ import annotations

import struct
from typing import Any, Final

from ..tables import load_table


def _bits_to_float(bits: int) -> float:
    return struct.unpack("<f", struct.pack("<I", bits & 0xFFFFFFFF))[0]


def _floats(values: dict[str, int]) -> dict[str, float]:
    return {key: _bits_to_float(bits) for key, bits in values.items()}


_TABLE: Final[dict[str, Any]] = load_table("score")

K: Final[dict[str, Any]] = _TABLE["constants"]
_FLOAT_BITS: Final[dict[str, int]] = _TABLE["floats"]
F: Final[dict[str, float]] = _floats(_FLOAT_BITS)
T: Final[dict[str, Any]] = _TABLE["tables"]
LAYOUT: Final[dict[str, Any]] = _TABLE["layout"]
STORES: Final[dict[str, list[dict[str, Any]]]] = _TABLE["stores"]
POST: Final[dict[str, Any]] = _TABLE["post"]
PK: Final[dict[str, Any]] = POST["constants"]
PF: Final[dict[str, float]] = _floats(POST["floats"])
STATS: Final[dict[str, Any]] = POST["stats"]
SORT_STRIDES: Final[tuple[int, ...]] = tuple(POST["sortStrides"])
TICK_CONSTRUCTOR: Final[list[dict[str, Any]]] = POST["tickConstructor"]

NOTE_NAMES: Final[tuple[bytes, ...]] = tuple(
    name.encode("ascii") for name in T["noteNames"]
)
ENUMS: Final[dict[str, tuple[bytes, ...]]] = {
    name: tuple(value.encode("ascii") for value in values)
    for name, values in (
        ("chrDirection", T["chrDirection"]),
        ("airColor", T["airColor"]),
        ("slideGroup", T["slideGroup"]),
        ("color", T["color"]),
    )
}

__all__ = [
    "ENUMS",
    "LAYOUT",
    "NOTE_NAMES",
    "PF",
    "PK",
    "POST",
    "SORT_STRIDES",
    "STATS",
    "STORES",
    "TICK_CONSTRUCTOR",
    "F",
    "K",
    "T",
]
