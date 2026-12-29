"""原始 C2S score 记录的数值与位置辅助函数。"""

from __future__ import annotations

import math
import struct
from typing import Any
from dataclasses import field, dataclass

from .tables import ENUMS, LAYOUT, NOTE_NAMES, F, K, T
from .storage import Vec, NoteRecord
from ..commands import CommandRecord, token, c_string, read_float, read_integer

UINT32_MASK = 0xFFFFFFFF
INT32_MIN = -(1 << 31)
INT32_MAX = (1 << 31) - 1


def i32(view: bytes | bytearray, offset: int) -> int:
    return struct.unpack_from("<i", view, offset)[0]


def u32(view: bytes | bytearray, offset: int) -> int:
    return struct.unpack_from("<I", view, offset)[0]


def f32(view: bytes | bytearray, offset: int) -> float:
    return struct.unpack_from("<f", view, offset)[0]


def set_u8(view: bytearray, offset: int, value: int) -> None:
    view[offset] = value & 0xFF


def set_u32(view: bytearray, offset: int, value: int) -> None:
    view[offset : offset + 4] = struct.pack("<I", value & UINT32_MASK)


def set_i32(view: bytearray, offset: int, value: int) -> None:
    set_u32(view, offset, value)


def set_f32(view: bytearray, offset: int, value: float) -> None:
    view[offset : offset + 4] = struct.pack("<f", fround(value))


def float_to_bits(value: float) -> int:
    return struct.unpack("<I", struct.pack("<f", fround(value)))[0]


def bits_to_float(bits: int) -> float:
    return struct.unpack("<f", struct.pack("<I", bits & UINT32_MASK))[0]


def fround(value: float) -> float:
    """按 JS ``Math.fround`` 舍入；溢出保持为同号无穷大。"""
    try:
        return struct.unpack("<f", struct.pack("<f", float(value)))[0]
    except OverflowError:
        return math.copysign(math.inf, float(value))


def signed_i32(value: int) -> int:
    value &= UINT32_MASK
    return value - (1 << 32) if value > INT32_MAX else value


def unsigned_i32(value: int) -> int:
    return value & UINT32_MASK


def truncate_to_i32(value: float) -> int:
    """复刻 JS 的 ToInt32 截断及非范围值回落到 int32 最小值。"""
    if not math.isfinite(value) or not (-2147483649 < value < 2147483648):
        return INT32_MIN
    return signed_i32(math.trunc(value))


def floor_float32(value: float) -> float:
    """复刻 ``float32.ts::floorFloat32`` 的 magic-number 取整。"""
    sign_bits = float_to_bits(value) & K["signMask"]
    bias_bits = (
        float_to_bits(F["floorMagic"]) if abs(value) < F["floorMagic"] else 0
    ) | sign_bits
    bias = bits_to_float(bias_bits)
    result = fround(fround(value + bias) - bias)
    if not (fround(result - value) <= bits_to_float(sign_bits)):
        result = fround(result - F["one"])
    return result


def floor_finite_float32(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError("向下取整的输入超出支持范围")
    return floor_float32(value)


@dataclass(slots=True)
class ScoreTimeline:
    bpm: bytearray
    met: Vec[bytearray] = field(default_factory=lambda: Vec[bytearray]())
    dcm: Vec[bytearray] = field(default_factory=lambda: Vec[bytearray]())
    clk: Vec[bytearray] = field(default_factory=lambda: Vec[bytearray]())
    map: dict[int, Vec[bytearray]] = field(default_factory=dict)


@dataclass(slots=True)
class ScoreRun:
    mirror: bool
    serial: int
    counter: int
    diagnostics: list[dict[str, Any]]
    resolution: int
    bpm: bytearray
    timeline: ScoreTimeline
    notes: Vec[NoteRecord]
    lines: list[Vec[bytearray]]
    clock_lines: Vec[bytearray]
    owner: bytearray
    strings: dict[int, bytes]


J40 = int(LAYOUT["joints"]["primary"])
J50 = int(LAYOUT["joints"]["secondary"])
SAMPLES = int(LAYOUT["joints"]["samples"])
T148 = int(LAYOUT["ticks"]["primary"])
T158 = int(LAYOUT["ticks"]["secondary"])


def floor_f(value: float) -> float:
    return floor_finite_float32(value)


def floor_any_f(value: float) -> float:
    return floor_float32(value)


def u32_to_f32(value: int) -> float:
    return fround(value & UINT32_MASK)


def command_bits(record: CommandRecord, index: int) -> float:
    """返回上游 ``readFloatBits`` 解释后的 binary32 数值。"""
    return read_float(record, index)


def command_int(record: CommandRecord, index: int) -> int:
    return read_integer(record, index)


def scaled10(record: CommandRecord, index: int) -> int:
    value = fround(
        fround(fround(command_bits(record, index)) * F["heightScale"]) + F["half"]
    )
    return truncate_to_i32(value)


def raw_token(record: CommandRecord, index: int) -> bytes:
    return token(record, index)


def cstr(value: bytes) -> bytes:
    return c_string(value)


def note_index(value: bytes) -> int:
    for index, name in enumerate(NOTE_NAMES):
        if value == name:
            return index
    return -1


def note_type(value: bytes) -> int:
    index = note_index(cstr(value))
    return -1 if index < 0 else int(T["noteTypes"][index])


def enum_index(table: str, value: bytes) -> int:
    if not value:
        return 0
    values = ENUMS[table]
    try:
        return values.index(value)
    except ValueError:
        return 0


def width_index(width: int) -> int:
    bounded = 16 if width > 16 else 0 if width < 0 else width
    return int(T["widthIndex"][bounded])


def real_width(index: int) -> int:
    if index < 0 or index >= K["realWidthRows"]:
        return 0
    return int(T["realWidth"][index])


def clamp_width(width: int) -> int:
    if width > K["widthMax"]:
        return int(K["widthMax"])
    if width < K["widthMin"]:
        return int(K["widthMin"])
    return width


def position(
    run: ScoreRun,
    view: bytearray,
    offset: int,
    measure: int,
    tick: int,
) -> None:
    """写入 12 字节 position，并以已累计 BPM 行查找 timeMs。"""
    from .position import write_position, lookup_position_time

    write_position(
        view,
        offset,
        measure & UINT32_MASK,
        tick & UINT32_MASK,
        run.resolution,
    )
    set_f32(view, offset + 8, lookup_position_time(view, offset, run.bpm))


def copy_pos(
    target: bytearray,
    target_offset: int,
    source: bytearray,
    source_offset: int,
) -> None:
    """复制位置的三个原始 binary32 字段。"""
    for delta in (0, 4, 8):
        set_u32(
            target,
            target_offset + delta,
            u32(source, source_offset + delta),
        )


def beat(view: bytearray, offset: int) -> float:
    return fround(fround(f32(view, offset) * F["beatScale"]) + f32(view, offset + 4))


def differs(
    left: bytearray,
    left_offset: int,
    right: bytearray,
    right_offset: int,
) -> bool:
    x = fround(
        fround(f32(left, left_offset) * F["beatScale"]) + f32(left, left_offset + 4)
    )
    y = fround(
        fround(f32(right, right_offset) * F["beatScale"]) + f32(right, right_offset + 4)
    )
    if not (fround(x + F["nearEpsilon"]) >= y):
        return True
    if not (fround(y + F["nearEpsilon"]) >= x):
        return True
    return False


def last_of(vector: Vec[Any]) -> Any:
    if not vector.items:
        raise ValueError("读取空数组的末元素")
    return vector.items[-1]


def _joint_tail(type_code: int) -> bool:
    return type_code == 2 or 8 < type_code <= 10


def tail_lane(note: NoteRecord) -> int:
    if _joint_tail(i32(note.view, 0x10)):
        return i32(last_of(note.vectors[J40]), 0x10)
    return i32(note.view, 0x28)


def tail_width(note: NoteRecord) -> int:
    if _joint_tail(i32(note.view, 0x10)):
        return i32(last_of(note.vectors[J40]), 0x20)
    return i32(note.view, 0x2C)


def valid_secondary(value: int) -> bool:
    return 0 <= value < K["secondaryLimit"]


__all__ = [
    "INT32_MAX",
    "INT32_MIN",
    "J40",
    "J50",
    "SAMPLES",
    "T148",
    "T158",
    "UINT32_MASK",
    "ScoreRun",
    "ScoreTimeline",
    "beat",
    "bits_to_float",
    "clamp_width",
    "command_bits",
    "command_int",
    "copy_pos",
    "cstr",
    "differs",
    "enum_index",
    "f32",
    "float_to_bits",
    "floor_any_f",
    "floor_f",
    "fround",
    "i32",
    "last_of",
    "note_index",
    "note_type",
    "position",
    "raw_token",
    "real_width",
    "scaled10",
    "set_f32",
    "set_i32",
    "set_u8",
    "set_u32",
    "signed_i32",
    "tail_lane",
    "tail_width",
    "truncate_to_i32",
    "u32",
    "u32_to_f32",
    "unsigned_i32",
    "valid_secondary",
    "width_index",
]
