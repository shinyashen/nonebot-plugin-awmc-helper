"""C2S 头部与时间轴规范化。

对应落雪 ``c2s/{float32,position,header,bpm,chart,score/common}.ts``。
落雪在内存里把 measure/beat 写成两个 binary32 字段；本模块保留同样的
binary32 舍入序列，再投送到现有 ``LxchuTimeline`` 的 384-tick 坐标。
"""

from __future__ import annotations

import re
import math
import struct
from dataclasses import dataclass

from .commands import (
    CommandRecord,
    read_text,
    read_float,
    read_integer,
)
from ..lxchu_events import (
    LxchuBpmEvent,
    LxchuTimeline,
    LxchuMeterEvent,
    LxchuSpeedEvent,
    LxchuScrollEvent,
)

_UINT32_MAX = 0xFFFFFFFF
_INT32_MIN = -(1 << 31)
_INT32_MAX = (1 << 31) - 1

_FLOOR_MAGIC = 8_388_608.0
_BEAT_SCALE = 4.0
_TICK_SCALE = 384.0
_TICK_UNIT = 0.0026041667442768812
_QUARTER = 0.25
_NEAR_EPSILON = 0.0052083334885537624
_DEFAULT_BPM = 150.0
_DEFAULT_METER = 4
_DEFAULT_RESOLUTION = 384
_DEFAULT_PROG_BPM = 240.0
_DEFAULT_PROG_AER = 0.9990000128746033


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _float_to_bits(value: float) -> int:
    return struct.unpack("<I", struct.pack("<f", value))[0]


def _bits_to_float(bits: int) -> float:
    return struct.unpack("<f", struct.pack("<I", bits & _UINT32_MAX))[0]


def _uint32(value: int, message: str = "参数必须是 uint32 整数") -> int:
    if type(value) is not int or not 0 <= value <= _UINT32_MAX:
        raise ValueError(message)
    return value


def _to_u32_float(value: int) -> float:
    """复刻 ``position.ts::toFloat32`` 对 uint32 的转换。"""
    value = _uint32(value)
    signed = value if value <= _INT32_MAX else value - (1 << 32)
    converted = signed + ((1 << 32) if value > _INT32_MAX else 0)
    return _f32(float(converted))


def floor_float32(value: float) -> float:
    """复刻 ``float32.ts::floorFloat32`` 的 magic-number 取整。"""
    if not math.isfinite(value):
        raise ValueError("向下取整的输入超出支持范围")
    sign = _float_to_bits(value) & 0x80000000
    bias_bits = (
        _float_to_bits(_FLOOR_MAGIC) if abs(value) < _FLOOR_MAGIC else 0
    ) | sign
    bias = _bits_to_float(bias_bits)
    result = _f32(_f32(value + bias) - bias)
    if not (_f32(result - value) <= _bits_to_float(sign)):
        result = _f32(result - 1.0)
    return result


def write_position(
    measure: int,
    tick: int,
    resolution: int,
) -> tuple[float, float]:
    """返回 C2S 位置的两个 binary32 字段，对应 ``writePosition``。"""
    _uint32(measure)
    _uint32(tick)
    _uint32(resolution)
    if resolution == 0:
        return 0.0, 0.0
    value = _f32(
        _f32(_to_u32_float(tick) / _to_u32_float(resolution)) + _to_u32_float(measure)
    )
    value = _f32(_f32(value * _BEAT_SCALE) * _TICK_SCALE)
    value = _f32(value + _f32(0.5))
    rounded = _f32(floor_float32(value) * _TICK_UNIT)
    field0 = floor_float32(_f32(rounded * _f32(_QUARTER)))
    field4 = _f32(rounded - _f32(field0 * _f32(_BEAT_SCALE)))
    return field0, field4


def certified_beat(measure: int, tick: int, resolution: int) -> float:
    """C2S 写入后的四拍坐标；用于 ``differs`` 的 0.0052-beat 容差比较。"""
    field0, field4 = write_position(measure, tick, resolution)
    return _f32(_f32(field0 * _f32(_BEAT_SCALE)) + field4)


def tick384(measure: int, tick: int, resolution: int) -> int:
    """把 C2S ``(measure, tick, resolution)`` 投送到 384-tick 领域坐标。"""
    field0, field4 = write_position(measure, tick, resolution)
    value = _f32(_f32(_f32(field4 * _f32(_QUARTER)) + field0) * _f32(_TICK_SCALE))
    return int(value)


def positions_equal(left: float, right: float) -> bool:
    """复刻 ``score/common.ts::differs`` 的否定。"""
    return (
        _f32(left + _f32(_NEAR_EPSILON)) >= right
        and _f32(right + _f32(_NEAR_EPSILON)) >= left
    )


@dataclass(frozen=True, slots=True)
class C2sHeader:
    """C2S 头部命令的规范化结果。"""

    version: tuple[str, str]
    version_numbers: tuple[tuple[int, int, int], tuple[int, int, int]]
    music: int
    sequence_id: int
    difficult: str
    level: float
    creator: str
    bpm_def: tuple[float, float, float, float]
    met_def: tuple[int, int]
    resolution: int
    clock_def: int
    prog_judge_bpm: float
    prog_judge_aer: float
    tutorial: bool
    combo_bpm_configured: bool = False


@dataclass(frozen=True, slots=True)
class C2sClock:
    """上游 ``CLK`` 时间轴事件；领域 ``LxchuTimeline`` 暂不消费它。"""

    tick: int
    sequence: int


@dataclass(frozen=True, slots=True)
class C2sTimelineResult:
    header: C2sHeader
    timeline: LxchuTimeline
    clocks: tuple[C2sClock, ...]
    next_sequence: int


def _parse_version_numbers(raw: bytes) -> tuple[int, int, int]:
    text = raw.decode("latin-1")
    at = 0
    values: list[int] = []
    number_re = re.compile(r"^[\t\n\v\f\r ]*([+-]?[0-9]+)")
    for assignment in range(3):
        match = number_re.match(text[at:])
        if match is None:
            return 0, 0, 0
        number = int(match.group(1))
        if number < _INT32_MIN or number > _INT32_MAX:
            raise ValueError("版本号数值超出 32 位范围")
        values.append(number & 0xFFFFFFFF)
        at += len(match.group(0))
        if assignment < 2:
            if at >= len(text) or text[at] != ".":
                return 0, 0, 0
            at += 1
    return values[0], values[1], values[2]


def parse_header_and_timeline(
    records: tuple[CommandRecord, ...],
) -> C2sTimelineResult:
    """处理类别 0/1 命令并生成落雪领域时间轴。"""
    version: tuple[str, str] = ("", "")
    version_numbers: tuple[tuple[int, int, int], tuple[int, int, int]] = (
        (0, 0, 0),
        (0, 0, 0),
    )
    music = 0
    sequence_id = 0
    difficult = ""
    level = 0.0
    creator = ""
    bpm_def: tuple[float, float, float, float] = (
        _DEFAULT_BPM,
        _DEFAULT_BPM,
        _DEFAULT_BPM,
        _DEFAULT_BPM,
    )
    met_def: tuple[int, int] = (_DEFAULT_METER, _DEFAULT_METER)
    resolution = _DEFAULT_RESOLUTION
    clock_def = 0
    prog_judge_bpm = _DEFAULT_PROG_BPM
    prog_judge_aer = _DEFAULT_PROG_AER
    tutorial = False
    combo_bpm_configured = False
    sequence = 0

    for record in records:
        if record.id == 0:
            version = (
                read_text(record, 1).decode("utf-8", "replace"),
                read_text(record, 2).decode("utf-8", "replace"),
            )
            version_numbers = (
                _parse_version_numbers(read_text(record, 1)),
                _parse_version_numbers(read_text(record, 2)),
            )
            sequence = (sequence + 1) & _UINT32_MAX
        elif record.id == 1:
            music = read_integer(record, 1)
            sequence = (sequence + 1) & _UINT32_MAX
        elif record.id == 2:
            sequence_id = read_integer(record, 1)
            sequence = (sequence + 1) & _UINT32_MAX
        elif record.id == 3:
            difficult = read_text(record, 1).decode("utf-8", "replace")
            sequence = (sequence + 1) & _UINT32_MAX
        elif record.id == 4:
            level = read_float(record, 1)
            sequence = (sequence + 1) & _UINT32_MAX
        elif record.id == 5:
            creator = read_text(record, 1).decode("utf-8", "replace")
            sequence = (sequence + 1) & _UINT32_MAX
        elif record.id == 6:
            bpm_def = (
                read_float(record, 1),
                read_float(record, 2),
                read_float(record, 3),
                read_float(record, 4),
            )
        elif record.id == 7:
            met_def = (read_integer(record, 1), read_integer(record, 2))
            sequence = (sequence + 1) & _UINT32_MAX
        elif record.id == 8:
            sequence = (sequence + 1) & _UINT32_MAX
        elif record.id == 9:
            clock_def = read_integer(record, 1)
            sequence = (sequence + 1) & _UINT32_MAX
        elif record.id == 10:
            prog_judge_bpm = read_float(record, 1)
            combo_bpm_configured = True
            sequence = (sequence + 1) & _UINT32_MAX
        elif record.id == 11:
            prog_judge_aer = read_float(record, 1)
            sequence = (sequence + 1) & _UINT32_MAX
        elif record.id == 12:
            tutorial = read_integer(record, 1) > 0
            sequence = (sequence + 1) & _UINT32_MAX

    # 上游 RESOLUTION header 命令没有写入槽；owner 保持 initializeHeader 的 384。
    header = C2sHeader(
        version=version,
        version_numbers=version_numbers,
        music=music,
        sequence_id=sequence_id,
        difficult=difficult,
        level=level,
        creator=creator,
        bpm_def=bpm_def,  # type: ignore[arg-type]
        met_def=met_def,
        resolution=resolution,
        clock_def=clock_def,
        prog_judge_bpm=prog_judge_bpm,
        prog_judge_aer=prog_judge_aer,
        tutorial=tutorial,
        combo_bpm_configured=combo_bpm_configured,
    )

    bpms: list[LxchuBpmEvent] = []
    meters: list[LxchuMeterEvent] = []
    speeds: list[LxchuSpeedEvent] = []
    scrolls: list[LxchuScrollEvent] = []
    clocks: list[C2sClock] = []

    # 类别 1 命令按源顺序分配 sequence；SFE 与落雪当前实现一致地不消费。
    for record in records:
        if record.id == 13:
            tick = tick384(
                read_integer(record, 1),
                read_integer(record, 2),
                resolution,
            )
            bpms.append(LxchuBpmEvent(tick=tick, bpm=read_float(record, 3)))
            sequence = (sequence + 1) & _UINT32_MAX
        elif record.id == 14:
            tick = tick384(
                read_integer(record, 1),
                read_integer(record, 2),
                resolution,
            )
            meters.append(
                LxchuMeterEvent(
                    tick=tick,
                    lower=read_integer(record, 3),
                    upper=read_integer(record, 4),
                )
            )
            sequence = (sequence + 1) & _UINT32_MAX
        elif record.id in {15, 16, 18, 19}:
            start_tick = tick384(
                read_integer(record, 1),
                read_integer(record, 2),
                resolution,
            )
            end_tick = tick384(
                read_integer(record, 1),
                read_integer(record, 2) + read_integer(record, 3),
                resolution,
            )
            if record.id == 19:
                scrolls.append(
                    LxchuScrollEvent(
                        start_tick=start_tick,
                        end_tick=end_tick,
                        value=read_float(record, 4),
                    )
                )
            else:
                speeds.append(
                    LxchuSpeedEvent(
                        start_tick=start_tick,
                        end_tick=end_tick,
                        value=0.0 if record.id == 15 else read_float(record, 4),
                        layer=read_integer(record, 5) if record.id == 18 else 0,
                    )
                )
            sequence = (sequence + 1) & _UINT32_MAX
        elif record.id == 20:
            tick = tick384(
                read_integer(record, 1),
                read_integer(record, 2),
                resolution,
            )
            clocks.append(C2sClock(tick=tick, sequence=sequence))
            sequence = (sequence + 1) & _UINT32_MAX

    timeline = LxchuTimeline(
        bpms=tuple(sorted(bpms, key=lambda event: event.tick)),
        meters=tuple(sorted(meters, key=lambda event: event.tick)),
        speeds=tuple(sorted(speeds, key=lambda event: event.start_tick)),
        scrolls=tuple(sorted(scrolls, key=lambda event: event.start_tick)),
    )
    return C2sTimelineResult(
        header=header,
        timeline=timeline,
        clocks=tuple(sorted(clocks, key=lambda event: event.tick)),
        next_sequence=sequence,
    )


__all__ = [
    "C2sClock",
    "C2sHeader",
    "C2sTimelineResult",
    "certified_beat",
    "floor_float32",
    "parse_header_and_timeline",
    "positions_equal",
    "tick384",
    "write_position",
]
