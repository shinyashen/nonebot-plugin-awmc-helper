"""落雪 ``notes/extapClock.ts`` 的绝对 timeline 动画帧。"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .note_timing import to_ms, timeline_integral
from .motion_clock import MotionTick, extap_frame, motion_frame

TIMELINE_ORIGIN = 216000.0


def _clock_value(value: float) -> float:
    result = float(np.float32(value))
    if not math.isfinite(result) or (result != 0 and abs(result) < 2.0**-126):
        raise ValueError("Unsupported animation clock value")
    return result


def timeline_frames_at(state: Any, score: Any) -> float:
    """当前 note 时间的绝对动画帧，不带 display speed override。"""
    now = to_ms(_clock_value(state.now_frames))
    position = _clock_value(timeline_integral(score, 0, 0.0, now))
    return _clock_value(
        float(
            np.float32(
                np.float32(position * 0.05999999865889549) + np.float32(TIMELINE_ORIGIN)
            )
        )
    )


def timeline_frame_displacement(
    score: Any,
    from_frames: float,
    to_frames: float,
) -> float:
    """返回未把大绝对帧纪元压成 float32 的子步位移。"""
    from_ms = (from_frames / 60.0) * 1000.0
    to_ms_value = (to_frames / 60.0) * 1000.0
    elapsed = timeline_integral(score, 0, from_ms, to_ms_value) - from_ms
    return (elapsed * 60.0) / 1000.0


__all__ = [
    "TIMELINE_ORIGIN",
    "MotionTick",
    "extap_frame",
    "motion_frame",
    "timeline_frame_displacement",
    "timeline_frames_at",
]
