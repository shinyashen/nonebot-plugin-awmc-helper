"""Stage 相机使用的精确 x87 扩展精度算术。

逐函数对应落雪 ``stage/camera/extended.ts`` 与 ``chart/bind/x87.ts``：有限值
保存为 ``(-1)^s * m * 2^e``，按控制字的 24/53/64 位精度仅做 round-to-nearest。
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ExtendedValue:
    kind: str
    sign: int
    mantissa: int = 0
    exponent: int = 0


def precision_bits(fpcw: int) -> int:
    """返回控制字选择的有效位数（24/53/64）。"""
    if type(fpcw) is not int:
        raise TypeError("The control word must be an integer")
    if (fpcw >> 10) & 3:
        raise ValueError(f"Rounding mode {(fpcw >> 10) & 3} is not supported")
    pc = (fpcw >> 8) & 3
    if pc == 1:
        raise ValueError("Precision control 1 is reserved")
    return 24 if pc == 0 else 53 if pc == 2 else 64


def from_number(value: float) -> ExtendedValue:
    """把 Python/JS double 精确分解成扩展精度值。"""
    if math.isnan(value):
        return ExtendedValue("nan", 0)
    bits = struct.unpack("<Q", struct.pack("<d", value))[0]
    sign = bits >> 63
    if value == 0:
        return ExtendedValue("zero", sign)
    if not math.isfinite(value):
        return ExtendedValue("inf", sign)
    exponent = (bits >> 52) & 0x7FF
    fraction = bits & ((1 << 52) - 1)
    if exponent == 0:
        return ExtendedValue("fin", sign, fraction, -1074)
    return ExtendedValue("fin", sign, fraction | (1 << 52), exponent - 1075)


def _round_to(
    value: ExtendedValue,
    precision: int,
    minimum_lead: int,
    maximum_lead: int,
) -> ExtendedValue:
    if value.kind != "fin":
        return value
    mantissa = value.mantissa
    exponent = value.exponent
    lead = mantissa.bit_length() - 1 + exponent
    quantum = max(lead - precision + 1, minimum_lead - precision + 1)
    if quantum > exponent:
        shift = quantum - exponent
        kept = mantissa >> shift
        remainder = mantissa - (kept << shift)
        half = 1 << (shift - 1)
        if remainder > half or (remainder == half and kept & 1):
            kept += 1
        mantissa = kept
        exponent = quantum
    if mantissa == 0:
        return ExtendedValue("zero", value.sign)
    if mantissa.bit_length() - 1 + exponent > maximum_lead:
        return ExtendedValue("inf", value.sign)
    return ExtendedValue("fin", value.sign, mantissa, exponent)


def _round_precision(value: ExtendedValue, bits: int) -> ExtendedValue:
    return _round_to(value, bits, -16382, 16383)


def _special_to_number(value: ExtendedValue) -> float:
    if value.kind == "nan":
        return math.nan
    if value.kind == "zero":
        return -0.0 if value.sign else 0.0
    return -math.inf if value.sign else math.inf


def _to_float32_parts(value: float) -> float:
    """模拟 Math.fround；struct 的溢出映射为对应符号的无穷。"""
    try:
        return struct.unpack("<f", struct.pack("<f", value))[0]
    except OverflowError:
        return -math.inf if math.copysign(1.0, value) < 0 else math.inf


def to_float32(value: ExtendedValue) -> float:
    """按 IEEE round-to-nearest 存回 single precision。"""
    rounded = _round_to(value, 24, -126, 127)
    if rounded.kind == "fin":
        number = math.ldexp(float(rounded.mantissa), rounded.exponent)
        return _to_float32_parts(-number if rounded.sign else number)
    return _to_float32_parts(_special_to_number(rounded))


def negate(value: ExtendedValue) -> ExtendedValue:
    if value.kind == "nan":
        return value
    return ExtendedValue(value.kind, value.sign ^ 1, value.mantissa, value.exponent)


def add(left: ExtendedValue, right: ExtendedValue, bits: int) -> ExtendedValue:
    if left.kind == "nan" or right.kind == "nan":
        return ExtendedValue("nan", 1)
    if left.kind == "inf" or right.kind == "inf":
        if left.kind == "inf" and right.kind == "inf" and left.sign != right.sign:
            return ExtendedValue("nan", 1)
        return left if left.kind == "inf" else right
    if left.kind == "zero" and right.kind == "zero":
        return ExtendedValue("zero", left.sign & right.sign)
    if left.kind == "zero":
        return _round_precision(right, bits)
    if right.kind == "zero":
        return _round_precision(left, bits)
    if left.kind != "fin" or right.kind != "fin":
        return ExtendedValue("nan", 1)
    exponent = min(left.exponent, right.exponent)
    left_mantissa = left.mantissa << (left.exponent - exponent)
    right_mantissa = right.mantissa << (right.exponent - exponent)
    if left.sign:
        left_mantissa = -left_mantissa
    if right.sign:
        right_mantissa = -right_mantissa
    mantissa = left_mantissa + right_mantissa
    if mantissa == 0:
        return ExtendedValue("zero", 0)
    return _round_precision(
        ExtendedValue("fin", int(mantissa < 0), abs(mantissa), exponent),
        bits,
    )


def subtract(left: ExtendedValue, right: ExtendedValue, bits: int) -> ExtendedValue:
    return add(left, negate(right), bits)


def multiply(left: ExtendedValue, right: ExtendedValue, bits: int) -> ExtendedValue:
    if left.kind == "nan" or right.kind == "nan":
        return ExtendedValue("nan", 1)
    sign = left.sign ^ right.sign
    if (left.kind == "inf" and right.kind == "zero") or (
        left.kind == "zero" and right.kind == "inf"
    ):
        return ExtendedValue("nan", 1)
    if left.kind == "inf" or right.kind == "inf":
        return ExtendedValue("inf", sign)
    if left.kind != "fin" or right.kind != "fin":
        return ExtendedValue("zero", sign)
    return _round_precision(
        ExtendedValue(
            "fin",
            sign,
            left.mantissa * right.mantissa,
            left.exponent + right.exponent,
        ),
        bits,
    )


def divide(left: ExtendedValue, right: ExtendedValue, bits: int) -> ExtendedValue:
    if left.kind == "nan" or right.kind == "nan":
        return ExtendedValue("nan", 1)
    sign = left.sign ^ right.sign
    if left.kind == "inf":
        return (
            ExtendedValue("nan", 1)
            if right.kind == "inf"
            else ExtendedValue("inf", sign)
        )
    if right.kind == "inf":
        return ExtendedValue("zero", sign)
    if right.kind == "zero":
        return (
            ExtendedValue("nan", 1)
            if left.kind == "zero"
            else ExtendedValue("inf", sign)
        )
    if left.kind != "fin" or right.kind != "fin":
        return ExtendedValue("zero", sign)
    shift = max(
        0,
        bits + 3 + right.mantissa.bit_length() - left.mantissa.bit_length() + 1,
    )
    numerator = left.mantissa << shift
    quotient, remainder = divmod(numerator, right.mantissa)
    sticky = int(remainder != 0)
    return _round_precision(
        ExtendedValue(
            "fin",
            sign,
            (quotient << 1) | sticky,
            left.exponent - right.exponent - shift - 1,
        ),
        bits,
    )


__all__ = [
    "ExtendedValue",
    "add",
    "divide",
    "from_number",
    "multiply",
    "negate",
    "precision_bits",
    "subtract",
    "to_float32",
]
