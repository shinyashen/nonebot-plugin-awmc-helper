"""落雪 ``notes/modelFlags.ts`` 的模型变体与 alternate 标记。"""

from __future__ import annotations

import math
from typing import Protocol
from dataclasses import dataclass
from collections.abc import Sequence

import numpy as np

CHARACTER_TAP = 4
ATTACHED_AIR_TYPES = frozenset((3, 5, 8))
MAX_MARKED_TYPE = 2
WIDTH_COUNT = 16
BEAT_TICKS = 96
GROUP_TICKS = 384
ROUNDING_BIAS = 8388608
SIGN = 0x80000000


class ModelFlagRecord(Protocol):
    primary_type: int
    marker: int
    beat: float
    group: float
    lane: int
    width_index: int
    secondary_type: int


@dataclass(frozen=True, slots=True)
class ModelFlags:
    variant: tuple[int, ...]
    alternate: tuple[int, ...]


def _f32(value: float) -> float:
    return float(np.float32(value))


def _bits(value: float) -> int:
    return int(np.array([value], dtype="<f4").view("<u4")[0])


def _from_bits(bits: int) -> float:
    return float(np.array([bits & 0xFFFFFFFF], dtype="<u4").view("<f4")[0])


def _int32(value: int) -> int:
    unsigned = value & 0xFFFFFFFF
    return unsigned - 0x100000000 if unsigned >= 0x80000000 else unsigned


def _truncated_int32(value: float) -> int:
    if not math.isfinite(value) or abs(value) >= 2147483648:
        return -2147483648
    return _int32(math.trunc(value))


def _position_key(record: ModelFlagRecord) -> int:
    index = record.width_index
    width = index + 1 if 0 <= index < WIDTH_COUNT else 0
    x = _f32(_f32(record.beat * BEAT_TICKS) + _f32(record.group * GROUP_TICKS))
    sign = _bits(x) & SIGN
    bias = _from_bits(
        (_bits(float(ROUNDING_BIAS)) if abs(x) < ROUNDING_BIAS else 0) | sign
    )
    rounded = _f32(_f32(x + bias) - bias)
    if not _f32(rounded - x) <= _from_bits(sign):
        rounded = _f32(rounded - 1)
    shifted = _f32(rounded + 0.5)
    truncated = _truncated_int32(shifted)
    first = _int32((truncated << 4) + record.lane)
    return _int32((first << 4) + width)


def attached_air(record: ModelFlagRecord) -> bool:
    return record.secondary_type in ATTACHED_AIR_TYPES


def model_flags(records: Sequence[ModelFlagRecord]) -> ModelFlags:
    variant = [0] * len(records)
    alternate = [0] * len(records)
    seen: set[int] = set()
    for index, record in enumerate(records):
        marked = record.primary_type > 0 and (
            (record.primary_type <= MAX_MARKED_TYPE and record.marker != 0)
            or record.primary_type == CHARACTER_TAP
        )
        if not marked:
            continue
        variant[index] = 1
        key = _position_key(record)
        alternate[index] = int(key in seen)
        seen.add(key)
    return ModelFlags(tuple(variant), tuple(alternate))


__all__ = [
    "ATTACHED_AIR_TYPES",
    "ModelFlagRecord",
    "ModelFlags",
    "attached_air",
    "model_flags",
]
