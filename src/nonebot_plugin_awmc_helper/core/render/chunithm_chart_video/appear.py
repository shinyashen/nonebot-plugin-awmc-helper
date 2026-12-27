"""落雪 ``notes/appear.ts`` 的可见 step 区间扫描。"""

from __future__ import annotations

import math
from typing import Any, cast
from dataclasses import dataclass

from .note_space import NoteSpaceState
from .note_timing import (
    end_position,
    is_long_note,
    spawn_predicate,
)
from .notes_tables import speed_for_row_index

STEP_SECONDS = 1.0 / 120.0
FRAMES_PER_STEP = 0.5
TAIL_SECONDS = 2
MAX_INTERVALS = 4


@dataclass(frozen=True, slots=True)
class VisibleIntervals:
    row: int
    steps: int
    intervals: tuple[int, ...]
    interval_counts: tuple[int, ...]
    from_step: int = 0
    to_step: int | None = None
    open_at_end: tuple[bool, ...] | None = None


def _record_time(record: Any) -> float:
    return float(getattr(record, "time_ms", getattr(record, "time", 0.0)))


def record_end_ms(record: Any) -> float:
    """记录头、长条尾和挂接长 AIR 尾中的最晚毫秒时间。"""
    last = _record_time(record)
    for secondary_flag in (0, 1):
        if is_long_note(record, secondary_flag):
            tail = end_position(record, secondary_flag)
            if tail > last:
                last = tail
    return last


def steps_for_score(records: Any) -> int:
    """扫描覆盖最后记录结束点后两秒所需的网格数。"""
    last_ms = 0.0
    for record in records:
        end = record_end_ms(record)
        if end > last_ms:
            last_ms = end
    return math.ceil((last_ms / 1000.0 + TAIL_SECONDS) * 120.0)


def compute_appear(
    *,
    records: Any,
    score: Any,
    row: int,
    steps: int | None = None,
    from_step: int | None = None,
    to_step: int | None = None,
    max_intervals: int = MAX_INTERVALS,
) -> VisibleIntervals:
    """逐 step 调用 ``spawnPredicate``，把每条记录的上升沿压成半开区间。"""
    count_steps = steps_for_score(records) if steps is None else steps
    if type(count_steps) is not int or count_steps < 0:
        raise ValueError(f"Invalid grid step count {count_steps}")
    if type(max_intervals) is not int or max_intervals <= 0:
        raise ValueError(f"Invalid interval limit {max_intervals}")
    total = count_steps + 1
    start_step = 0 if from_step is None else from_step
    end_step = total if to_step is None else to_step
    if type(start_step) is not int or start_step < 0:
        raise ValueError(f"Invalid fromStep {start_step}")
    if type(end_step) is not int or end_step <= start_step or end_step > total:
        raise ValueError(f"Invalid toStep {end_step} for a grid of {total} steps")

    state = NoteSpaceState(
        now_frames=0.0,
        speed=speed_for_row_index(row),
        view_offset=0.0,
        depth_scale=1.5,
    )
    count = len(records)
    intervals = [0] * (count * max_intervals * 2)
    interval_counts = [0] * count
    opened = [-1] * count

    for step in range(start_step, end_step):
        state.now_frames = float(np_float32(step * FRAMES_PER_STEP))
        for record_index, record in enumerate(records):
            visible = spawn_predicate(
                cast(Any, state),
                score,
                record,
            )
            opened_at = opened[record_index]
            if visible and opened_at < 0:
                opened[record_index] = step
            elif not visible and opened_at >= 0:
                if interval_counts[record_index] >= max_intervals:
                    raise ValueError(
                        f"Record {record_index} has more than {max_intervals} "
                        f"visible intervals at row {row}"
                    )
                at = (
                    record_index * max_intervals * 2 + interval_counts[record_index] * 2
                )
                intervals[at] = opened_at
                intervals[at + 1] = step
                interval_counts[record_index] += 1
                opened[record_index] = -1

    packed: list[int] = []
    open_at_end = [False] * count
    for record_index in range(count):
        if opened[record_index] >= 0:
            open_at_end[record_index] = True
            if interval_counts[record_index] >= max_intervals:
                raise ValueError(
                    f"Record {record_index} has more than {max_intervals} "
                    f"visible intervals at row {row}"
                )
            at = record_index * max_intervals * 2 + interval_counts[record_index] * 2
            intervals[at] = opened[record_index]
            intervals[at + 1] = end_step
            interval_counts[record_index] += 1
        base = record_index * max_intervals * 2
        for index in range(interval_counts[record_index]):
            packed.append(intervals[base + index * 2])
            packed.append(intervals[base + index * 2 + 1])
    return VisibleIntervals(
        row=row,
        steps=count_steps,
        intervals=tuple(packed),
        interval_counts=tuple(interval_counts),
        from_step=start_step,
        to_step=end_step,
        open_at_end=tuple(open_at_end),
    )


def first_appear_times(table: VisibleIntervals) -> tuple[float, ...]:
    output: list[float] = []
    at = 0
    for count in table.interval_counts:
        output.append(math.nan if count == 0 else table.intervals[at] * STEP_SECONDS)
        at += count * 2
    return tuple(output)


def visible_at_step(table: VisibleIntervals, record: int, step: int) -> bool:
    at = sum(table.interval_counts[:record]) * 2
    for index in range(table.interval_counts[record]):
        start = table.intervals[at + index * 2]
        end = table.intervals[at + index * 2 + 1]
        if start <= step < end:
            return True
    return False


def np_float32(value: float) -> float:
    import numpy as np

    return float(np.float32(value))


__all__ = [
    "FRAMES_PER_STEP",
    "MAX_INTERVALS",
    "STEP_SECONDS",
    "TAIL_SECONDS",
    "VisibleIntervals",
    "compute_appear",
    "first_appear_times",
    "record_end_ms",
    "steps_for_score",
    "visible_at_step",
]
