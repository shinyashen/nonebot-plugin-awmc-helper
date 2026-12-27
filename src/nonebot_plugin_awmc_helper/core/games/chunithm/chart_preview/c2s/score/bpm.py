"""BPM 原始行生产、排序和累计，对应上游 ``c2s/bpm.ts``。"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .common import (
    UINT32_MASK,
    f32,
    u32,
    fround,
    set_f32,
    set_u32,
    command_int,
    float_to_bits,
    floor_finite_float32,
)
from ..tables import load_table
from .position import write_position
from ..commands import CommandRecord, read_float
from .introsort import BPM_SORT_STRIDE, sort_position_records

_BPM = load_table("bpm")
A = _BPM["accumulate"]
AC = A["constants"]
AF = A["fields"]
ACCEPTED_IDS = tuple(int(value) for value in _BPM["acceptedIds"])
COLUMNS = _BPM["columns"]
SEQUENCE_OFFSET = int(_BPM["sequenceOffset"])
BPM_OFFSET = int(_BPM["bpmOffset"])
RECORD_BYTES = int(_BPM["recordBytes"])
INITIAL_RECORD = bytes(int(value) for value in _BPM["initialRecord"])
PASS = _BPM["pass"]


@dataclass(slots=True)
class BpmPassResult:
    skipped: bool
    next_sequence: int
    records: bytearray


def _uint32(value: int) -> int:
    if type(value) is not int or not 0 <= value <= UINT32_MASK:
        raise ValueError("参数必须是 uint32 整数")
    return value


def _finite(value: float) -> float:
    if not math.isfinite(value):
        raise ValueError("BPM 计算的输入超出支持范围（非有限值）")
    return value


def produce_bpm_record(
    rows: list[bytearray],
    record: CommandRecord,
    sequence: int,
    resolution: int,
) -> bool:
    """把一条 BPM 命令写成 20 字节原始行。"""
    if record.id not in ACCEPTED_IDS:
        return False
    _uint32(sequence)
    _uint32(resolution)
    raw = bytearray(INITIAL_RECORD)
    write_position(
        raw,
        0,
        command_int(record, int(COLUMNS["position0"])) & UINT32_MASK,
        command_int(record, int(COLUMNS["position1"])) & UINT32_MASK,
        resolution,
    )
    set_u32(raw, SEQUENCE_OFFSET, sequence)
    set_u32(
        raw,
        BPM_OFFSET,
        float_to_bits(float(read_float(record, int(COLUMNS["bpm"])))),
    )
    rows.append(raw)
    return True


def accumulate_bpm_times(records: bytearray) -> None:
    """按排序后的位置累计每行 offset 8 的 millisecond 时间。"""
    stride = int(A["stride"])
    if not records or len(records) % stride:
        raise TypeError("BPM 记录必须非空且为整条记录")

    def floor(value: float) -> float:
        return floor_finite_float32(_finite(value))

    previous0 = 0.0
    previous4 = 0.0
    elapsed = 0.0
    bpm = _finite(f32(records, int(AF["bpm16"])))
    offset = 0
    while offset < len(records):
        p0 = _finite(f32(records, offset + int(AF["position0"])))
        p4 = _finite(f32(records, offset + int(AF["position4"])))
        previous = fround(fround(previous0 * AC["beatScale"]) + previous4)
        current = fround(fround(p0 * AC["beatScale"]) + p4)
        delta = fround(
            fround(fround(current - previous) * AC["tickScale"]) + AC["half"]
        )
        delta = fround(floor(delta) * AC["tickUnit"])
        major = fround(floor(fround(delta * AC["quarter"])) * AC["beatScale"])
        delta = fround(major + fround(delta - major))
        if bpm == 0:
            raise ValueError("BPM 为 0，无法累计时间")
        elapsed = _finite(
            fround(fround(fround(delta * AC["minuteMs"]) / bpm) + elapsed)
        )
        set_f32(records, offset + int(AF["time8"]), elapsed)
        previous0 = p0
        previous4 = p4
        bpm = _finite(f32(records, offset + int(AF["bpm16"])))
        offset += stride


def prepare_bpm(
    owner: bytearray,
    records: tuple[CommandRecord, ...],
    next_sequence: int,
    mode: int,
) -> BpmPassResult:
    """执行 BPM 通道并返回连续原始行。"""
    _uint32(next_sequence)
    _uint32(mode)
    if mode == PASS["skipMode"]:
        return BpmPassResult(True, next_sequence, bytearray())
    rows: list[bytearray] = []
    resolution = u32(owner, int(PASS["resolutionOffset"]))
    for record in records:
        if record.id != PASS["commandId"]:
            continue
        if not produce_bpm_record(rows, record, next_sequence, resolution):
            raise RuntimeError("BPM 命令分派不一致")
        next_sequence = (next_sequence + 1) & UINT32_MASK
    output = bytearray(len(rows) * RECORD_BYTES)
    for index, row in enumerate(rows):
        output[index * RECORD_BYTES : (index + 1) * RECORD_BYTES] = row
    if output:
        sort_position_records(output, BPM_SORT_STRIDE)
        accumulate_bpm_times(output)
    return BpmPassResult(False, next_sequence, output)


__all__ = [
    "BPM_OFFSET",
    "RECORD_BYTES",
    "SEQUENCE_OFFSET",
    "BpmPassResult",
    "accumulate_bpm_times",
    "prepare_bpm",
    "produce_bpm_record",
]
