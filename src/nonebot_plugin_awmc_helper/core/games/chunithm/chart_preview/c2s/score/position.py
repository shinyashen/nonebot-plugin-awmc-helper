"""位置编码与 BPM 时间查表，对应上游 ``c2s/{position,bpm,float32}.ts``。"""

from __future__ import annotations

import math
from typing import Any

from .common import (
    UINT32_MASK,
    f32,
    fround,
    set_f32,
    set_u32,
    signed_i32,
    floor_float32,
)
from ..tables import load_table

_POSITION: dict[str, Any] = load_table("position")
C: dict[str, Any] = _POSITION["constants"]
SIGN_MASK = int(_POSITION["signMask"])
LAYOUT = _POSITION["layout"]
U32_CONVERSION = [int(value) for value in _POSITION["u32Conversion"]]
ROW_STEP = int(_POSITION["rowStep"])
CONSTRUCTOR_ZERO_STORE = int(_POSITION["constructorZeroStore"])


def _finite(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError("时间计算的输入超出支持范围（非有限值）")
    return value


def _uint32(value: int) -> int:
    if type(value) is not int or not 0 <= value <= UINT32_MASK:
        raise ValueError("参数必须是 uint32 整数")
    return value


def _to_float32(value: int) -> float:
    value = _uint32(value)
    converted = signed_i32(value) + U32_CONVERSION[value >> 31]
    return fround(float(converted))


def write_position(
    output: bytearray,
    offset: int,
    measure: int,
    tick: int,
    resolution: int,
) -> None:
    """把 ``(measure, tick, resolution)`` 写入 12 字节位置记录。"""
    _uint32(measure)
    _uint32(tick)
    _uint32(resolution)
    if resolution == 0:
        return
    set_u32(output, offset + int(LAYOUT["position8"]), CONSTRUCTOR_ZERO_STORE)
    value = fround(
        fround(_to_float32(tick) / _to_float32(resolution)) + _to_float32(measure)
    )
    value = fround(fround(value * C["beatScale"]) * C["tickScale"])
    value = fround(value + C["half"])
    rounded = fround(floor_float32(value) * C["tickUnit"])
    field0 = floor_float32(fround(rounded * C["quarter"]))
    set_f32(output, offset + int(LAYOUT["position0"]), field0)
    set_f32(
        output,
        offset + int(LAYOUT["position4"]),
        fround(rounded - fround(field0 * C["beatScale"])),
    )


def lookup_position_time(
    query: bytearray,
    query_offset: int,
    records: bytes | bytearray,
) -> float:
    """在按位置排序且已累计 timeMs 的 BPM 记录中查时间。"""
    if len(records) % abs(ROW_STEP):
        raise TypeError("BPM 记录跨度必须是整条记录的倍数")
    if not records:
        return 0.0
    position_value = fround(
        fround(
            _finite(f32(query, query_offset + int(LAYOUT["query0"]))) * C["beatScale"]
        )
        + _finite(f32(query, query_offset + int(LAYOUT["query4"])))
    )
    bound = fround(position_value + C["lookupTolerance"])
    end = len(records)
    while end > 0:

        def read(delta: int) -> float:
            return _finite(f32(records, end + delta))

        at = fround(
            fround(read(int(LAYOUT["rowFromEnd0"])) * C["beatScale"])
            + read(int(LAYOUT["rowFromEnd4"]))
        )
        if at > bound:
            end += ROW_STEP
            continue
        delta = fround(fround(fround(position_value - at) * C["tickScale"]) + C["half"])
        delta = fround(floor_float32(delta) * C["tickUnit"])
        major = fround(floor_float32(fround(delta * C["quarter"])) * C["beatScale"])
        delta = fround(fround(delta - major) + major)
        delta = fround(delta * C["minuteMs"])
        divisor = read(int(LAYOUT["rowFromEnd16"]))
        if divisor == 0:
            raise ValueError("BPM 为 0，无法换算时间")
        return _finite(
            fround(fround(delta / divisor) + read(int(LAYOUT["rowFromEnd8"])))
        )
    return 0.0


__all__ = ["lookup_position_time", "write_position"]
