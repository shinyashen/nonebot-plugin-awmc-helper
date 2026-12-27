"""canonical hex 文本的单字节读取，对应落雪 ``chart/bind/hexByte.ts``。"""

from __future__ import annotations

import math

_UNDEFINED = ord("-")


def _char_code(text: str, index: int) -> int | None:
    if 0 <= index < len(text):
        return ord(text[index])
    return None


def _nibble(code: int | None) -> int:
    if code is None or code >= 128:
        return -1
    if ord("0") <= code <= ord("9"):
        return code - ord("0")
    if ord("a") <= code <= ord("f"):
        return code - ord("a") + 10
    if ord("A") <= code <= ord("F"):
        return code - ord("A") + 10
    return -1


def hex_byte(hex_text: str, at: int) -> int:
    """读取指定位置的两字符十六进制字节；``--`` 视为 0。"""
    if type(at) is not int:
        if isinstance(at, float) and math.isfinite(at):
            at = math.trunc(at)
        else:
            raise ValueError(f"Invalid canonical hex at {at}")
    high_code = _char_code(hex_text, at)
    low_code = _char_code(hex_text, at + 1)
    if high_code == _UNDEFINED and low_code == _UNDEFINED:
        return 0
    high = _nibble(high_code)
    low = _nibble(low_code)
    if high < 0 or low < 0:
        raise ValueError(f"Invalid canonical hex at {at}")
    return (high << 4) | low


__all__ = ["hex_byte"]
