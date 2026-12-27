"""Notes AIR/region 纯层使用的记录字段读取适配。

原始落雪记录是 ``DataView``。Python 纯层同时接受两类只读对象：

- 提供 ``get_int32``/``get_float32``/``get_uint8`` 的 DataView 等价对象；
- 以语义属性承载对应字段的领域/测试对象。
"""

from __future__ import annotations

from typing import Any
from collections.abc import Mapping

_MISSING = object()

_SEMANTIC: dict[int, tuple[str, ...]] = {
    0x04: ("beat",),
    0x08: ("time_ms", "time"),
    0x10: ("primary_type", "type"),
    0x14: ("secondary_type", "secondary", "closes_chain", "shown"),
    0x18: ("height_tenths",),
    0x20: ("tail_time_ms", "tail_ms", "width_index"),
    0x24: ("tail_element", "tail_flag", "tail_present"),
    0x28: ("lane",),
    0x2c: ("width_index",),
    0x30: ("tail_position",),
    0x38: ("hold_tail_time_ms", "tail_time_ms"),
    0x70: ("head_key", "timeline_key", "key", "region_key"),
    0x74: ("tail_key", "timeline_key", "key", "region_key"),
    0x90: ("air_direction", "direction"),
    0x94: ("air_colour", "air_color", "colour", "color"),
    0x98: ("slide_kind", "kind"),
    0x9c: ("air_height_tenths", "height_tenths"),
}


def _semantic_value(record: Any, names: tuple[str, ...]) -> Any:
    for name in names:
        if isinstance(record, Mapping) and name in record:
            return record[name]
        if hasattr(record, name):
            return getattr(record, name)
    return _MISSING


def _raw_method(record: Any, names: tuple[str, ...]) -> Any:
    for name in names:
        method = getattr(record, name, None)
        if method is not None:
            return method
    return None


def int_field(
    record: Any,
    offset: int,
    names: tuple[str, ...],
    *,
    default: int | None = None,
) -> int:
    method = _raw_method(record, ("get_int32", "getInt32"))
    if method is not None:
        return int(method(offset, True))
    value = _semantic_value(record, names)
    if value is _MISSING:
        if default is not None:
            return default
        raise AttributeError(f"Record has no field for offset 0x{offset:x}")
    return int(value)


def uint8_field(
    record: Any,
    offset: int,
    names: tuple[str, ...],
    *,
    default: int | None = None,
) -> int:
    method = _raw_method(record, ("get_uint8", "getUint8", "get_int32", "getInt32"))
    if method is not None:
        raw = (
            method(offset, True)
            if method.__name__ in {"get_uint8", "get_int32"}
            else method(offset)
        )
        return int(raw) & 0xFF
    value = _semantic_value(record, names)
    if value is _MISSING:
        if default is not None:
            return default
        raise AttributeError(f"Record has no field for offset 0x{offset:x}")
    return int(value) & 0xFF


def float_field(
    record: Any,
    offset: int,
    names: tuple[str, ...],
    *,
    default: float | None = None,
) -> float:
    method = _raw_method(record, ("get_float32", "getFloat32"))
    if method is not None:
        return float(method(offset, True))
    value = _semantic_value(record, names)
    if value is _MISSING:
        if default is not None:
            return default
        raise AttributeError(f"Record has no field for offset 0x{offset:x}")
    return float(value)


def get_int32(record: Any, offset: int, *, default: int | None = None) -> int:
    return int_field(record, offset, _SEMANTIC.get(offset, ()), default=default)


def get_uint8(record: Any, offset: int, *, default: int | None = None) -> int:
    return uint8_field(record, offset, _SEMANTIC.get(offset, ()), default=default)


def get_float32(record: Any, offset: int, *, default: float | None = None) -> float:
    return float_field(record, offset, _SEMANTIC.get(offset, ()), default=default)


def beat_at(record: Any, offset: int) -> float:
    """读取一个十二字节 beat position 的 ``group*4 + beat``。"""
    if _raw_method(record, ("get_float32", "getFloat32")) is not None:
        import numpy as np

        return float(
            np.float32(
                float(np.float32(get_float32(record, offset) * 4.0))
                + float(np.float32(get_float32(record, offset + 4)))
            )
        )
    names = (
        ("tail_beat", "end_beat", "beat")
        if offset in {0x18, 0x30}
        else ("beat", "start_beat", "position_beat")
    )
    value = _semantic_value(record, names)
    if value is not _MISSING:
        return float(value)
    raise AttributeError(f"Record has no beat field for offset 0x{offset:x}")


__all__ = [
    "beat_at",
    "float_field",
    "get_float32",
    "get_int32",
    "get_uint8",
    "int_field",
    "uint8_field",
]
