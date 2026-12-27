"""落雪 ``notes/bandFrame.ts`` 的 region 重定时与 HOLD band 计划。"""

from __future__ import annotations

from typing import Any
from dataclasses import dataclass

import numpy as np

from .note_matrix import NOTE_WIDTHS
from .note_timing import to_ms, effective_time, timeline_integral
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


def _f32_bits(value: float) -> int:
    return int(np.asarray([value], dtype="<f4").view("<u4")[0])


def write_band_frame_words(
    out: Any,
    plan: BandPlan,
    state: Any,
    score: Any,
    now_frames: float,
    band_state: int,
    scratch: Any = None,
) -> tuple[int, int, int, int, int, int]:
    """把 ``band-frame`` 的六个 u32 字写入调用方缓冲。"""
    del scratch
    if len(out) < 6:
        raise ValueError(f"A band frame needs 6 words, got room for {len(out)}")
    now = _f32(now_frames)
    state.now_frames = now
    te_head = effective_time(
        state,
        score,
        plan.head_key,
        plan.head_frames,
    )
    te_tail = effective_time(
        state,
        score,
        plan.tail_key,
        plan.tail_frames,
    )
    position = timeline_integral(score, 0, 0.0, to_ms(now))
    clock = _f32(_f32(position * FRAMES_PER_MS) + 216000.0)
    words = (
        int(band_state) & 0xFFFFFFFF,
        _f32_bits(_f32(te_head - now)),
        _f32_bits(_f32(plan.head_frames - now)),
        _f32_bits(_f32(te_tail - now)),
        _f32_bits(_f32(plan.tail_frames - now)),
        _f32_bits(clock),
    )
    for index, word in enumerate(words):
        out[index] = word
    return words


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
    "write_band_frame_words",
]
