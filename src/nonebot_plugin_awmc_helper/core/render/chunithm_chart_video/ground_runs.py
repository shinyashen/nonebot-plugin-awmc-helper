"""落雪 ``notes/groundRuns.ts`` 的观测地面显隐区间覆盖。"""

from __future__ import annotations

import math
from typing import Any

from .appear import VisibleIntervals
from .timeline_columns import timeline_column
from ...games.chunithm.chart_preview.lxchu_note_visibility import (
    seconds_for_step,
    step_for_seconds,
)

GROUND_MAIN_PART = 0xFFF8
GROUND_TAIL_PART = 0xFFF7
SLIDE_JOINT_PART_BASE = 0xE000
SLIDE_JOINT_PART_LIMIT = 0x1000


def is_ground_part(part: int) -> bool:
    return part in {GROUND_MAIN_PART, GROUND_TAIL_PART} or (
        SLIDE_JOINT_PART_BASE <= part < SLIDE_JOINT_PART_BASE + SLIDE_JOINT_PART_LIMIT
    )


def _effective_step(seconds: float) -> int:
    step = step_for_seconds(seconds)
    return step + 1 if seconds_for_step(step) < seconds else step


def _merged(
    intervals: list[tuple[int, float | int]],
) -> tuple[tuple[int, float | int], ...]:
    intervals.sort(key=lambda item: item[0])
    output: list[tuple[int, float | int]] = []
    for start, raw_end in intervals:
        end = raw_end
        if output and start <= output[-1][1]:
            previous_start, previous_end = output[-1]
            output[-1] = (previous_start, max(previous_end, end))
        else:
            output.append((start, end))
    return tuple(output)


def ground_runs_of(
    timeline: Any,
    record_count: int,
) -> dict[int, tuple[tuple[int, float | int], ...]]:
    """索引 bake 观测到的 ground 部件显隐，合并成每条记录的 step runs。"""
    times = timeline_column(timeline, "airmodel", "time")
    notes = timeline_column(timeline, "airmodel", "note")
    parts = timeline_column(timeline, "airmodel", "part")
    shown = timeline_column(timeline, "airmodel", "shown")
    if not (len(times) == len(notes) == len(parts) == len(shown)):
        raise ValueError("Model state columns must be parallel")
    opened: dict[int, int] = {}
    pieces: dict[int, list[tuple[int, float | int]]] = {}

    def add(record: int, start: int, end: float) -> None:
        if end <= start:
            return
        pieces.setdefault(record, []).append((start, end))

    for index, (time, note, part, state) in enumerate(
        zip(times, notes, parts, shown, strict=True)
    ):
        part = int(part)
        if not is_ground_part(part):
            continue
        note = int(note)
        if note < 0 or note >= record_count:
            raise ValueError(
                f"Model event {index} names record {note} of {record_count}"
            )
        key = note * 0x10000 + part
        step = _effective_step(float(time))
        start = opened.get(key)
        if state:
            if start is None:
                opened[key] = step
        elif start is not None:
            opened.pop(key)
            add(note, start, step)
    for key, start in opened.items():
        add(key // 0x10000, start, math.inf)
    return {record: _merged(pieces[record]) for record in sorted(pieces)}


def cover_runs(
    visible: VisibleIntervals,
    runs: dict[int, tuple[tuple[int, float | int], ...]],
) -> VisibleIntervals:
    """把观测 runs 与可见窗口求并，并裁到当前扫描块。"""
    from_step = visible.from_step or 0
    to_step = visible.to_step if visible.to_step is not None else visible.steps + 1
    intervals: list[int] = []
    counts: list[int] = []
    open_at_end: list[bool] = []
    cursor = 0
    for record, count in enumerate(visible.interval_counts):
        list_values: list[tuple[int, float | int]] = []
        for index in range(count):
            list_values.append(
                (
                    visible.intervals[cursor],
                    visible.intervals[cursor + 1],
                )
            )
            cursor += 2
        opened = bool(visible.open_at_end is not None and visible.open_at_end[record])
        for start, end in runs.get(record, ()):
            clipped_start = max(start, from_step)
            clipped_end = min(end, to_step)
            if clipped_start >= clipped_end:
                continue
            list_values.append((clipped_start, clipped_end))
            if end > to_step:
                opened = True
        covered = _merged(list_values)
        for start, end in covered:
            intervals.extend((start, int(end)))
        counts.append(len(covered))
        open_at_end.append(opened)
    return VisibleIntervals(
        row=visible.row,
        steps=visible.steps,
        intervals=tuple(intervals),
        interval_counts=tuple(counts),
        from_step=from_step,
        to_step=to_step,
        open_at_end=tuple(open_at_end),
    )


__all__ = [
    "GROUND_MAIN_PART",
    "GROUND_TAIL_PART",
    "cover_runs",
    "ground_runs_of",
    "is_ground_part",
]
