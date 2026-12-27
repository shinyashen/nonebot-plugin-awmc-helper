"""落雪 ``field/barlines.ts`` 的小节线位置与投影缩放语义。"""

from __future__ import annotations

from typing import Any, Protocol, TypeGuard
from collections.abc import Mapping, Callable, Sequence

import numpy as np
from numpy.typing import ArrayLike

from .note_space import ScrollRow, ScrollTable, NoteSpaceState, depth_at
from .note_timing import (
    NoteTimingState,
    NoteTimelineScore,
    to_ms,
    to_frames,
    window_predicate,
    timeline_integral,
)
from .effects_math import f32
from .notes_tables import speed_for_row_index
from .record_plans import DEPTH_SCALE

BAR_CAPACITY = 512
_PASSED_DEPTH = 40.0


class BarlineScore(Protocol):
    @property
    def timeline(self) -> object: ...

    @property
    def bar_times(self) -> Sequence[float]: ...

    @property
    def scroll(self) -> ScrollTable: ...


class _LxchuTimelineLike(Protocol):
    speeds: Sequence[Any]
    scrolls: Sequence[Any]

    def ms_at_tick(self, tick: int) -> float: ...


def _is_lxchu_timeline(value: object) -> TypeGuard[_LxchuTimelineLike]:
    return (
        not isinstance(value, Mapping)
        and hasattr(value, "speeds")
        and hasattr(value, "scrolls")
        and callable(getattr(value, "ms_at_tick", None))
    )


def _timing_score(score: BarlineScore) -> NoteTimelineScore:
    """把 Lxchu 时间轴适配为公开 Notes timing score，其余实现保持原样。"""
    timeline = score.timeline
    scroll = score.scroll
    if isinstance(timeline, Mapping) and isinstance(scroll, ScrollTable):
        return NoteTimelineScore((), timeline, scroll)
    if not _is_lxchu_timeline(timeline):
        raise TypeError("A score timeline must be a Notes event map or LxchuTimeline")
    rows: list[tuple[float, float, float]] = []
    for event in timeline.speeds:
        if event.layer != 0:
            continue
        rows.append(
            (
                f32(float(timeline.ms_at_tick(event.start_tick))),
                f32(float(timeline.ms_at_tick(event.end_tick))),
                f32(float(event.value)),
            )
        )
    scroll_rows: list[ScrollRow] = []
    for event in timeline.scrolls:
        scroll_rows.append(
            ScrollRow(
                start=f32(float(timeline.ms_at_tick(event.start_tick))),
                end=f32(float(timeline.ms_at_tick(event.end_tick))),
                value=f32(float(event.value)),
            )
        )
    adapted_scroll = ScrollTable(tuple(scroll_rows))
    adapted_scroll.register_immutable()
    return NoteTimelineScore((), {0: tuple(rows)}, adapted_scroll)


def create_barline_positions() -> Callable[
    [BarlineScore, float, int, float],
    np.ndarray,
]:
    """创建复用 positions buffer 的逐帧小节线 producer。"""
    positions = np.zeros(BAR_CAPACITY, dtype=np.float32)

    def positions_at(
        score: BarlineScore,
        seconds: float,
        speed_row: int,
        multiplier: float,
    ) -> np.ndarray:
        now = f32(float(seconds) * 60.0)
        now_ms = to_ms(now)
        speed = f32(speed_for_row_index(speed_row) * float(multiplier))
        timing_score = _timing_score(score)
        timing_state = NoteTimingState(
            now_frames=now,
            speed=speed,
            view_offset=0.0,
            depth_scale=DEPTH_SCALE,
        )
        space_state = NoteSpaceState(
            now_frames=now,
            speed=speed,
            view_offset=0.0,
            depth_scale=DEPTH_SCALE,
        )
        times = score.bar_times
        low = 0
        high = len(times)
        while low < high:
            middle = (low + high) >> 1
            if f32(float(times[middle])) <= now_ms:
                low = middle + 1
            else:
                high = middle
        count = 0
        for index in range(max(1, low), len(times)):
            if count >= BAR_CAPACITY:
                break
            time_ms = f32(float(times[index]))
            if not window_predicate(
                timing_state,
                timing_score,
                0,
                to_frames(time_ms),
                1,
                0,
            ):
                continue
            integral = timeline_integral(
                timing_score,
                0,
                now_ms,
                time_ms,
            )
            delta = to_frames(f32(integral - now_ms))
            z = depth_at(
                space_state,
                delta,
                1,
                0,
                timing_score.scroll,
            )
            if -550.0 <= z <= _PASSED_DEPTH:
                positions[count] = f32(z)
                count += 1
        return positions[:count]

    return positions_at


def barline_scale(
    view_projection: ArrayLike,
    z: float,
) -> float:
    """计算 1080 线视口中 10px 的地面跨度对应的世界缩放。"""
    matrix = [
        float(value) for value in np.asarray(view_projection, dtype="f8").reshape(-1)
    ]
    if len(matrix) < 16:
        raise ValueError("viewProjection must contain at least 16 values")
    depth = float(z)
    y = (matrix[6] * depth + matrix[7]) / (matrix[14] * depth + matrix[15])
    offset = 10.0 / 1080.0

    def ground_z(screen_y: float) -> float:
        return (matrix[7] - screen_y * matrix[15]) / (screen_y * matrix[14] - matrix[6])

    return f32((ground_z(y - offset) - ground_z(y + offset)) * 0.3448275625705719)


__all__ = ["BAR_CAPACITY", "barline_scale", "create_barline_positions"]
