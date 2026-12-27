"""落雪 ``notes/stripFloat.ts`` 的精确二进制算术。

有限值保存为 ``m × 2^e``，仅实现 round-to-nearest-even；binary32 store
拒绝非正规数与溢出。该模块供 Notes 时间参数和测试直接消费，避免测试依赖
``note_runtime`` 的私有 helper。
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ExactValue:
    """有限二进制值 ``m × 2^e``，不要求最小规范化。"""

    m: int
    e: int


def exact(value: float) -> ExactValue:
    """把 Python/JS double 精确分解为 ``(m, e)``。"""
    if not math.isfinite(value):
        raise ValueError("non-finite x87 operand")
    if value == 0:
        return ExactValue(0, 0)
    bits = struct.unpack("<Q", struct.pack("<d", value))[0]
    sign = -1 if bits >> 63 else 1
    exponent = (bits >> 52) & 0x7FF
    mantissa = bits & 0xFFFFFFFFFFFFF
    if exponent == 0:
        return ExactValue(sign * mantissa, -1074)
    return ExactValue(
        sign * (mantissa | (1 << 52)),
        exponent - 1075,
    )


def round(value: ExactValue, bits: int) -> ExactValue:
    """按 round-half-to-even 舍入到 ``bits`` 个有效位。"""
    if type(bits) is not int or bits <= 0:
        raise ValueError("precesion bits must be a positive integer")
    if value.m == 0:
        return value
    negative = value.m < 0
    magnitude = -value.m if negative else value.m
    drop = magnitude.bit_length() - bits
    if drop <= 0:
        return value
    quotient = magnitude >> drop
    remainder = magnitude - (quotient << drop)
    half = 1 << (drop - 1)
    if remainder > half or (remainder == half and quotient & 1):
        quotient += 1
    return ExactValue(
        -quotient if negative else quotient,
        value.e + drop,
    )


def add(left: ExactValue, right: ExactValue) -> ExactValue:
    """精确求和；零操作数保持另一侧的表示。"""
    if left.m == 0:
        return right
    if right.m == 0:
        return left
    exponent = min(left.e, right.e)
    return ExactValue(
        (left.m << (left.e - exponent)) + (right.m << (right.e - exponent)),
        exponent,
    )


def neg(value: ExactValue) -> ExactValue:
    """精确取反。"""
    return ExactValue(-value.m, value.e)


def sub(left: ExactValue, right: ExactValue) -> ExactValue:
    """精确求差。"""
    return add(left, neg(right))


def mul(left: ExactValue, right: ExactValue) -> ExactValue:
    """精确乘积。"""
    return ExactValue(left.m * right.m, left.e + right.e)


def to_f32(value: ExactValue) -> float:
    """一次舍入到 binary32；拒绝非正规结果与溢出。"""
    if value.m == 0:
        return 0.0
    rounded = round(value, 24)
    top = abs(rounded.m).bit_length() - 1 + rounded.e
    if top < -126 or top > 127:
        raise ValueError("f32 subnormal/overflow at store is not modelled")
    return float(rounded.m) * 2.0**rounded.e


def precision_bits(precision: str) -> int:
    """返回 x87 精度选择器对应的有效位数。"""
    if precision == "single":
        return 24
    if precision == "extended":
        return 64
    raise TypeError("x87 precision must be single or extended")


__all__ = [
    "ExactValue",
    "add",
    "exact",
    "mul",
    "neg",
    "precision_bits",
    "round",
    "sub",
    "to_f32",
]
