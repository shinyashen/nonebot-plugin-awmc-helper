"""与落雪 ``chart/parse/c2s/decimal.ts`` 相同的整数和 binary32 解析。"""

from __future__ import annotations

import re

_INT_RE = re.compile(r"^[\t\n\v\f\r ]*([+-]?\d+)")
_FLOAT_RE = re.compile(
    r"^[\t\n\v\f\r ]*([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?"
)
_SPECIAL_RE = re.compile(r"^[\t\n\v\f\r ]*[+-]?(?:0x|inf|nan)", re.IGNORECASE)


def _ascii_text(value: bytes) -> str:
    try:
        return value.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ValueError("数值字段包含非 ASCII 字节") from exc


def decimal_float32_bits(value: bytes) -> int:
    """解析十进制文本并返回以 uint32 表示的 binary32 位形。"""
    text = _ascii_text(value)
    if _SPECIAL_RE.match(text):
        raise ValueError("不支持的浮点数写法（十六进制、inf 或 nan）")
    match = _FLOAT_RE.match(text)
    if match is None:
        raise ValueError("浮点数字段无法解析")
    sign = 0x80000000 if match.group(1) == "-" else 0
    fraction = match.group(3) or match.group(4) or ""
    digits = (match.group(2) or "") + fraction
    numerator = int(digits)
    if numerator == 0:
        return sign
    exponent_text = match.group(5)
    power = (int(exponent_text) if exponent_text else 0) - len(fraction)
    if abs(power) > 4096:
        raise ValueError("浮点数指数超出支持范围")
    denominator = 1
    if power >= 0:
        numerator *= 10**power
    else:
        denominator = 10**-power
    exponent = numerator.bit_length() - denominator.bit_length()
    if (
        numerator < denominator << exponent
        if exponent >= 0
        else numerator << -exponent < denominator
    ):
        exponent -= 1
    shift = 149 if exponent < -126 else 23 - exponent
    scaled_numerator = numerator << shift if shift >= 0 else numerator
    scaled_denominator = denominator << -shift if shift < 0 else denominator
    quotient, remainder = divmod(scaled_numerator, scaled_denominator)
    twice = remainder * 2
    if twice > scaled_denominator or (twice == scaled_denominator and quotient & 1):
        quotient += 1
    if exponent < -126:
        raise ValueError("浮点数下溢超出支持范围")
    if quotient == 1 << 24:
        quotient >>= 1
        exponent += 1
    if exponent > 127:
        raise ValueError("浮点数上溢")
    return sign | ((exponent + 127) << 23) | (quotient - (1 << 23))


def decimal_int32(value: bytes) -> int:
    match = _INT_RE.match(_ascii_text(value))
    if match is None:
        raise ValueError("整数字段无法解析")
    number = int(match.group(1))
    if not -(1 << 31) <= number <= (1 << 31) - 1:
        raise ValueError("整数字段超出 32 位范围")
    return number


__all__ = ["decimal_float32_bits", "decimal_int32"]
