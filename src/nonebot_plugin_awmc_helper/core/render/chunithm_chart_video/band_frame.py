"""落雪 ``notes/bandFrame.ts`` 的 region 重定时与 HOLD band 计划。"""

from __future__ import annotations

from typing import Any
from dataclasses import dataclass

import numpy as np

from .note_matrix import NOTE_WIDTHS
from .record_fields import beat_at, get_int32, get_float32

REGION_TYPE = 12
POSITION_EPSILON = 0.0052083334885537624
FRAMES_PER_MS = 0.05999999865889549


def _f32(value: float) -> float:
    return float(np.float32(value))


def width_of(index: int) -> int:
    return NOTE_WIDTHS[index] if 0 <= index < len(NOTE_WIDTHS) else 0


def region_records(score: Any) -> tuple[Any, ...]:
    return tuple(
        record for record in score.records if get_int32(record, 0x10) == REGION_TYPE
    )


def region_key_at(
    regions: Any,
    position: Any,
    lane: int,
    width: float,
    *,
    position_offset: int = 0,
) -> int:
    """返回覆盖给定位置与 lane span 的最高 region key。"""
    at = _f32(beat_at(position, position_offset) + POSITION_EPSILON)
    key = 0
    for region in regions:
        candidate = get_int32(region, 0x70)
        region_lane = get_int32(region, 0x28)
        region_width = width_of(get_int32(region, 0x2C))
        if not key < candidate:
            continue
        if not at >= beat_at(region, 0):
            continue
        if at >= beat_at(region, 0x30):
            continue
        if lane < region_lane:
            continue
        if (int(lane + width) | 0) <= (int(region_lane + region_width) | 0):
            key = candidate
    return key


@dataclass(frozen=True, slots=True)
class BandPlan:
    head_key: int
    tail_key: int
    head_frames: float
    tail_frames: float
    lane: float
    width: int


def plan_band(record: Any, regions: Any) -> BandPlan:
    """冻结一条 HOLD 的 band 头尾时间与 region key。"""
    raw_width = get_int32(record, 0x2C)
    width = width_of(raw_width)
    lane = get_int32(record, 0x28)
    return BandPlan(
        head_key=get_int32(record, 0x70),
        tail_key=region_key_at(
            regions,
            record,
            lane,
            float(width),
            position_offset=0x30,
        ),
        head_frames=_f32(_f32(get_float32(record, 0x08)) * FRAMES_PER_MS),
        tail_frames=_f32(_f32(get_float32(record, 0x20)) * FRAMES_PER_MS),
        lane=_f32(_f32(width * 0.5) + lane),
        width=width,
    )


__all__ = [
    "POSITION_EPSILON",
    "REGION_TYPE",
    "BandPlan",
    "plan_band",
    "region_key_at",
    "region_records",
    "width_of",
]
