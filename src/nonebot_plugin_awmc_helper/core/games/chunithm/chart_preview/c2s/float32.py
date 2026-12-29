"""与落雪 ``chart/parse/c2s/float32.ts`` 相同的 binary32 辅助函数。"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass

UINT32_MASK = 0xFFFFFFFF
INT32_MIN = -(1 << 31)
INT32_MAX = (1 << 31) - 1


@dataclass(frozen=True, slots=True)
class FloorConstants:
    floor_magic: float
    one: float
    sign_mask: int


def fround(value: float) -> float:
    """按 JS ``Math.fround`` 舍入到 binary32。"""
    try:
        return struct.unpack("<f", struct.pack("<f", float(value)))[0]
    except OverflowError:
        return math.copysign(math.inf, float(value))


def float_to_bits(value: float) -> int:
    return struct.unpack("<I", struct.pack("<f", float(value)))[0]


def bits_to_float(bits: int) -> float:
    return struct.unpack("<f", struct.pack("<I", bits & UINT32_MASK))[0]


def floor_float32(value: float, constants: FloorConstants) -> float:
    sign = float_to_bits(value) & constants.sign_mask
    bias_bits = (
        float_to_bits(constants.floor_magic)
        if abs(value) < constants.floor_magic
        else 0
    ) | sign
    bias = bits_to_float(bias_bits)
    result = fround(fround(value + bias) - bias)
    if not (fround(result - value) <= bits_to_float(sign)):
        result = fround(result - constants.one)
    return result


def floor_finite_float32(value: float, constants: FloorConstants) -> float:
    if not math.isfinite(value):
        raise ValueError("向下取整的输入超出支持范围（非有限值）")
    return floor_float32(value, constants)


def truncate_to_int32(value: float) -> int:
    if not (value > -2147483649 and value < 2147483648):
        return INT32_MIN
    return int(value) if value >= 0 else -int(-value)


__all__ = [
    "FloorConstants",
    "bits_to_float",
    "float_to_bits",
    "floor_finite_float32",
    "floor_float32",
    "fround",
    "truncate_to_int32",
]
