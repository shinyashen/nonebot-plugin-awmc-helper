"""C2S 后处理第二步：修正越界 lane 与宽度。"""

from __future__ import annotations

from .common import (
    J40,
    J50,
    ScoreRun,
    i32,
    set_i32,
    real_width,
    signed_i32,
    width_index,
)
from .production import sample_joints, retime_samples

LANE_MIN = -16
LANE_END = 32


def fit_lane(lane: int, width: int) -> tuple[int, int, bool]:
    lane_before = lane
    width_before = width
    if lane >= LANE_MIN and signed_i32(lane + width) < LANE_END:
        return lane, width, False
    left = signed_i32(LANE_MIN - lane)
    if left > 0:
        width = max(1, signed_i32(width - left))
        lane = 0
    if signed_i32(width + lane - LANE_END) > 0:
        width = max(1, signed_i32(LANE_END - lane))
        lane = signed_i32(LANE_END - width)
    return lane, width, lane != lane_before or width != width_before


def _fit_joint(joint: bytearray) -> None:
    lane = i32(joint, 0x10)
    width = real_width(i32(joint, 0x20))
    if lane < LANE_MIN:
        set_i32(joint, 0x10, LANE_MIN)
    elif signed_i32(lane + width) >= LANE_END and lane > LANE_END - width:
        set_i32(joint, 0x10, signed_i32(LANE_END - width))


def fit_lanes(run: ScoreRun) -> None:
    """在全部 AIR 挂接完成后修正对象 lane，同时同步 CRUSH samples。"""
    for note in run.notes.items:
        view = note.view
        lane = i32(view, 0x28)
        width = real_width(i32(view, 0x2C))
        fitted_lane, fitted_width, changed = fit_lane(lane, width)
        set_i32(view, 0x28, fitted_lane)
        if changed:
            set_i32(view, 0x2C, width_index(fitted_width))
            run.diagnostics.append(
                {
                    "kind": "note-position-fixed",
                    "laneBefore": lane,
                    "laneAfter": fitted_lane,
                    "widthBefore": width,
                    "widthAfter": fitted_width,
                }
            )
        type_code = i32(view, 0x10)
        if type_code in {2, 9, 10}:
            for joint in note.vectors[J40].items:
                _fit_joint(joint)
            if type_code in {9, 10}:
                sample_joints(run, note, i32(view, 0x6C))
                retime_samples(run, note)
        if i32(view, 0x14) == 8:
            for joint in note.vectors[J50].items:
                _fit_joint(joint)


__all__ = ["LANE_END", "LANE_MIN", "fit_lane", "fit_lanes"]
