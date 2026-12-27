"""中二 Notes 的多区间可见性、移除与 observed-ground 补窗语义。

对应落雪 ``notes/appear.ts``、``notes/active.ts``、``notes/end.ts`` 和
``notes/groundRuns.ts``。一个记录不再简化为单个 ``[spawn, remove)`` 窗口；
每个 speed 下先逐 120 Hz step 求 spawn predicate，再由独立的 remove 条件裁切。
"""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass
from collections.abc import Mapping, Callable, Sequence

from .lxchu_bind import spawn_visible_ranges
from .lxchu_events import (
    LxchuNote,
    LxchuScore,
    LxchuAirHold,
    LxchuAirSlide,
    LxchuObjectKind,
    LxchuAirModelEvent,
)

STEPS_PER_SECOND = 120
STEP_SECONDS = 1.0 / STEPS_PER_SECOND
FRAMES_PER_STEP = 0.5
TAIL_SECONDS = 2.0
MAX_INTERVALS = 4
NEVER_REMOVED = 0x7FFFFFFF
UNJUDGED_GRACE_SECONDS = 0.1
DEFAULT_SPEED = 6.4

_LONG_KINDS = frozenset(
    {
        LxchuObjectKind.HOLD,
        LxchuObjectKind.SLIDE,
        LxchuObjectKind.CRUSH,
        LxchuObjectKind.SLA,
    }
)
_GROUND_MAIN_PART = 0xFFF8
_GROUND_TAIL_PART = 0xFFF7
_SLIDE_JOINT_PART_BASE = 0xE000
_SLIDE_JOINT_PART_LIMIT = 0x1000


@dataclass(frozen=True, slots=True)
class LxchuVisibleIntervals:
    """每个记录按升序排列的半开可见区间 ``[start, end)``。"""

    row: int
    steps: int
    intervals: tuple[int, ...]
    interval_counts: tuple[int, ...]
    from_step: int = 0
    to_step: int | None = None
    open_at_end: tuple[bool, ...] | None = None


def seconds_for_step(step: int) -> float:
    """120 Hz step 的规范秒时间；与落雪 ``secondsForStep`` 的除法次序一致。"""
    return step / STEPS_PER_SECOND


def step_for_seconds(seconds: float) -> int:
    """对应落雪 ``stepForSeconds``；负值与非有限值映射为 0。"""
    if not math.isfinite(seconds):
        return 0
    if seconds <= 0:
        return 0
    step = math.floor(seconds * STEPS_PER_SECOND)
    if seconds < seconds_for_step(step):
        step -= 1
    if seconds >= seconds_for_step(step + 1):
        step += 1
    return step


def effective_step(seconds: float) -> int:
    """事件时间变成有效状态时的第一个 step。"""
    step = step_for_seconds(seconds)
    return step + 1 if seconds_for_step(step) < seconds else step


def _single_record_end_ms(score: LxchuScore, note: LxchuNote) -> float:
    last = float(score.timeline.ms_at_tick(note.start_tick))
    if note.kind in _LONG_KINDS:
        tick = note.body_end_tick if note.body_end_tick is not None else note.end_tick
        last = max(last, float(score.timeline.ms_at_tick(tick)))
    for attachment in note.attachments:
        if isinstance(attachment, LxchuAirHold):
            tail = attachment.end_tick
        elif isinstance(attachment, LxchuAirSlide) and attachment.segments:
            tail = attachment.segments[-1].end_tick
        else:
            continue
        last = max(last, float(score.timeline.ms_at_tick(tail)))
    return last


def record_end_ms(score: LxchuScore, record: int) -> float:
    """记录的头部或任一长尾中最晚的毫秒时间。"""
    return _single_record_end_ms(score, score.notes[record])


def steps_for_score(score: LxchuScore) -> int:
    """从最晚记录尾再向后覆盖两秒所需的完整网格步数。"""
    last = max(
        (_single_record_end_ms(score, note) for note in score.notes),
        default=0.0,
    )
    return math.ceil((last / 1000.0 + TAIL_SECONDS) * STEPS_PER_SECOND)


def compute_visible_intervals(
    score: LxchuScore,
    *,
    speed: float = DEFAULT_SPEED,
    row: int = 0,
    steps: int | None = None,
    from_step: int = 0,
    to_step: int | None = None,
    max_intervals: int = MAX_INTERVALS,
) -> LxchuVisibleIntervals:
    """按落雪 ``computeAppear`` 扫描指定 speed 下的全部记录可见区间。"""
    grid_steps = steps_for_score(score) if steps is None else steps
    if type(grid_steps) is not int or grid_steps < 0:
        raise ValueError(f"invalid grid step count {grid_steps!r}")
    total = grid_steps + 1
    if type(from_step) is not int or from_step < 0:
        raise ValueError(f"invalid from_step {from_step!r}")
    end = total if to_step is None else to_step
    if type(end) is not int or end <= from_step or end > total:
        raise ValueError(f"invalid to_step {end!r} for a grid of {total} steps")

    ranges = spawn_visible_ranges(
        score,
        speed=speed,
        steps=grid_steps,
        from_step=from_step,
        to_step=end,
        max_intervals=max_intervals,
    )
    intervals: list[int] = []
    counts: list[int] = []
    open_at_end: list[bool] = []
    for record in ranges:
        counts.append(len(record))
        for start, finish in record:
            intervals.extend((start, finish))
        open_at_end.append(bool(record) and record[-1][1] == end)
    return LxchuVisibleIntervals(
        row=row,
        steps=grid_steps,
        intervals=tuple(intervals),
        interval_counts=tuple(counts),
        from_step=from_step,
        to_step=end,
        open_at_end=tuple(open_at_end),
    )


def first_appear_times(table: LxchuVisibleIntervals) -> tuple[float, ...]:
    """每个记录首次出现的秒时间；整张表都不可见时为 NaN。"""
    result: list[float] = []
    at = 0
    for count in table.interval_counts:
        result.append(table.intervals[at] * STEP_SECONDS if count else math.nan)
        at += count * 2
    return tuple(result)


def visible_at_step(
    table: LxchuVisibleIntervals,
    record: int,
    step: int,
) -> bool:
    """指定 step 是否落在该记录的任一区间内。"""
    if record < 0 or record >= len(table.interval_counts):
        return False
    at = sum(table.interval_counts[:record]) * 2
    for index in range(table.interval_counts[record]):
        start = table.intervals[at + index * 2]
        finish = table.intervals[at + index * 2 + 1]
        if start <= step < finish:
            return True
    return False


def removal_step(seconds: float) -> int:
    """对应落雪 ``removalStep``；移除时刻所在 step 仍整步绘制。"""
    if not math.isfinite(seconds):
        return NEVER_REMOVED
    base = -1 if seconds < 0 else step_for_seconds(seconds)
    return min(NEVER_REMOVED, base + 1)


def temporary_removal_times(
    judge_times: Sequence[float],
    judge_records: Sequence[int],
    record_count: int,
) -> tuple[float, ...]:
    """上游 ``active.test.ts`` 的临时规则：每个记录最晚一次判定。"""
    if len(judge_times) != len(judge_records):
        raise ValueError("judge columns must be parallel")
    result = [math.nan] * record_count
    for time, record in zip(judge_times, judge_records, strict=True):
        if record < 0 or record >= record_count:
            continue
        if not math.isfinite(result[record]) or time >= result[record]:
            result[record] = time
    return tuple(result)


def compute_end(
    judge_times: Sequence[float],
    judge_records: Sequence[int],
    *,
    record_count: int,
    end_seconds: Callable[[int], float],
) -> tuple[float, ...]:
    """对应落雪 ``computeEnd``：有判定取最晚判定，否则取记录尾加宽限。"""
    if len(judge_times) != len(judge_records):
        raise ValueError(
            "judge columns must be parallel: "
            f"{len(judge_times)} times for {len(judge_records)} records"
        )
    ends = [0.0] * record_count
    judged = [False] * record_count
    for index, (time, record) in enumerate(
        zip(judge_times, judge_records, strict=True)
    ):
        if record < 0 or record >= record_count:
            raise ValueError(
                f"judge event {index} names record {record} of {record_count}"
            )
        if not math.isfinite(time):
            raise ValueError(f"judge event {index} has a non-finite time")
        if not judged[record] or time > ends[record]:
            ends[record] = time
        judged[record] = True
    for record in range(record_count):
        if not judged[record]:
            ends[record] = end_seconds(record) + UNJUDGED_GRACE_SECONDS
    return tuple(ends)


def _merge_intervals(
    values: Sequence[tuple[int, int | float]],
) -> list[tuple[int, int | float]]:
    merged: list[tuple[int, int | float]] = []
    for start, finish in sorted(values, key=lambda item: item[0]):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], finish))
        else:
            merged.append((start, finish))
    return merged


def _is_ground_part(part: int) -> bool:
    return part in {_GROUND_MAIN_PART, _GROUND_TAIL_PART} or (
        _SLIDE_JOINT_PART_BASE
        <= part
        < _SLIDE_JOINT_PART_BASE + _SLIDE_JOINT_PART_LIMIT
    )


def ground_runs_of(
    events: Sequence[LxchuAirModelEvent],
    record_count: int,
) -> dict[int, tuple[tuple[int, int | float], ...]]:
    """记录任一 ground part 处于 observed shown 的合并区间。"""
    opened: dict[tuple[int, int], int] = {}
    pieces: dict[int, list[tuple[int, int | float]]] = {}

    def add(record: int, start: int, finish: float) -> None:
        if finish <= start:
            return
        pieces.setdefault(record, []).append((start, finish))

    for event in events:
        if not _is_ground_part(event.part):
            continue
        if event.note < 0 or event.note >= record_count:
            raise ValueError(f"model event names record {event.note} of {record_count}")
        key = (event.note, event.part)
        step = effective_step(event.time_seconds)
        start = opened.get(key)
        if event.shown:
            if start is None:
                opened[key] = step
        elif start is not None:
            opened.pop(key)
            add(event.note, start, step)
    for (record, _part), start in opened.items():
        add(record, start, math.inf)
    return {
        record: tuple(_merge_intervals(pieces[record])) for record in sorted(pieces)
    }


def cover_runs(
    visible: LxchuVisibleIntervals,
    runs: Mapping[int, Sequence[tuple[int, int | float]]],
) -> LxchuVisibleIntervals:
    """将每个记录的可见区间扩展到 observed ground runs，并裁切到当前扫描块。"""
    from_step = visible.from_step
    to_step = visible.to_step if visible.to_step is not None else visible.steps + 1
    intervals: list[int] = []
    counts: list[int] = []
    open_at_end: list[bool] = []
    at = 0
    for record, count in enumerate(visible.interval_counts):
        values: list[tuple[int, int | float]] = []
        for index in range(count):
            values.append(
                (
                    visible.intervals[at + index * 2],
                    visible.intervals[at + index * 2 + 1],
                )
            )
        at += count * 2
        opened = (
            bool(visible.open_at_end[record])
            if visible.open_at_end is not None and record < len(visible.open_at_end)
            else False
        )
        for start, finish in runs.get(record, ()):
            clipped_start = max(start, from_step)
            clipped_end = min(finish, to_step)
            if clipped_start >= clipped_end:
                continue
            values.append((clipped_start, clipped_end))
            if finish > to_step:
                opened = True
        covered = _merge_intervals(values)
        for start, finish in covered:
            intervals.extend((int(start), int(finish)))
        counts.append(len(covered))
        open_at_end.append(opened)
    return LxchuVisibleIntervals(
        row=visible.row,
        steps=visible.steps,
        intervals=tuple(intervals),
        interval_counts=tuple(counts),
        from_step=from_step,
        to_step=visible.to_step,
        open_at_end=tuple(open_at_end),
    )


def lifetime_intervals(
    *,
    records: Sequence[int],
    spawns: Sequence[int],
    removals: Sequence[int],
    record_count: int,
    row: int,
    steps: int,
) -> LxchuVisibleIntervals:
    """``noteLayer.ts::lifetimeIntervals``：每个记录所有对象生命期的并集。"""
    if not (len(records) == len(spawns) == len(removals)):
        raise ValueError("object lifetime columns must be parallel")
    lists: list[list[tuple[int, int]]] = [[] for _ in range(record_count)]
    for index, (record, spawn, removal) in enumerate(
        zip(records, spawns, removals, strict=True)
    ):
        if record < 0 or record >= record_count:
            raise ValueError(f"object {index} names record {record} of {record_count}")
        if removal > spawn:
            lists[record].append((spawn, removal))
    intervals: list[int] = []
    counts: list[int] = []
    for values in lists:
        merged = _merge_intervals(values)
        counts.append(len(merged))
        for start, finish in merged:
            intervals.extend((int(start), int(finish)))
    return LxchuVisibleIntervals(
        row=row,
        steps=steps,
        intervals=tuple(intervals),
        interval_counts=tuple(counts),
    )


class LxchuActiveSet:
    """对应落雪 ``createActiveSet`` 的可重建集合；成员条件为区间开放且未 remove。"""

    def __init__(
        self,
        table: LxchuVisibleIntervals,
        removal_seconds: Sequence[float],
    ) -> None:
        record_count = len(table.interval_counts)
        if len(removal_seconds) != record_count:
            raise ValueError(
                "active set needs one removal time per record: "
                f"{len(removal_seconds)} for {record_count} records"
            )
        enters: list[tuple[int, int]] = []
        leaves: list[tuple[int, int]] = []
        at = 0
        for record, count in enumerate(table.interval_counts):
            for index in range(count):
                enters.append((table.intervals[at + index * 2], record))
                leaves.append((table.intervals[at + index * 2 + 1], record))
            at += count * 2
        self._enters = tuple(sorted(enters))
        self._leaves = tuple(sorted(leaves))
        removal_steps = tuple(removal_step(value) for value in removal_seconds)
        order = tuple(
            sorted(range(record_count), key=lambda index: (removal_steps[index], index))
        )
        self._removal_order = order
        self._removal_column = tuple(removal_steps[index] for index in order)
        self._record_count = record_count
        self._open_counts = [0] * record_count
        self._removed = [False] * record_count
        self._active: tuple[int, ...] = ()
        self._step = -1
        self._enter_cursor = 0
        self._leave_cursor = 0
        self._removal_cursor = 0
        self.rebuild(0)

    @property
    def step(self) -> int:
        return self._step

    def records(self) -> tuple[int, ...]:
        return self._active

    def count(self) -> int:
        return len(self._active)

    def _sync(self) -> None:
        self._active = tuple(
            record
            for record in range(self._record_count)
            if self._open_counts[record] > 0 and not self._removed[record]
        )

    def rebuild(self, step: int) -> None:
        self._open_counts = [0] * self._record_count
        self._removed = [False] * self._record_count
        self._enter_cursor = bisect_right(self._enters, (step, self._record_count))
        self._leave_cursor = bisect_right(self._leaves, (step, self._record_count))
        self._removal_cursor = bisect_right(self._removal_column, step)
        for _event_step, record in self._enters[: self._enter_cursor]:
            self._open_counts[record] += 1
        for _event_step, record in self._leaves[: self._leave_cursor]:
            self._open_counts[record] -= 1
        for record in self._removal_order[: self._removal_cursor]:
            self._removed[record] = True
        self._sync()
        self._step = step

    def advance_to(self, step: int) -> None:
        if not math.isfinite(step):
            return
        target = math.trunc(step)
        if self._step < 0 or target < self._step:
            self.rebuild(target)
            return
        while (
            self._enter_cursor < len(self._enters)
            and self._enters[self._enter_cursor][0] <= target
        ):
            _event_step, record = self._enters[self._enter_cursor]
            self._enter_cursor += 1
            self._open_counts[record] += 1
        while (
            self._leave_cursor < len(self._leaves)
            and self._leaves[self._leave_cursor][0] <= target
        ):
            _event_step, record = self._leaves[self._leave_cursor]
            self._leave_cursor += 1
            self._open_counts[record] -= 1
        while (
            self._removal_cursor < len(self._removal_order)
            and self._removal_column[self._removal_cursor] <= target
        ):
            record = self._removal_order[self._removal_cursor]
            self._removal_cursor += 1
            self._removed[record] = True
        self._sync()
        self._step = target


__all__ = [
    "DEFAULT_SPEED",
    "FRAMES_PER_STEP",
    "MAX_INTERVALS",
    "NEVER_REMOVED",
    "STEPS_PER_SECOND",
    "STEP_SECONDS",
    "TAIL_SECONDS",
    "UNJUDGED_GRACE_SECONDS",
    "LxchuActiveSet",
    "LxchuVisibleIntervals",
    "compute_end",
    "compute_visible_intervals",
    "cover_runs",
    "effective_step",
    "first_appear_times",
    "ground_runs_of",
    "lifetime_intervals",
    "record_end_ms",
    "removal_step",
    "seconds_for_step",
    "step_for_seconds",
    "steps_for_score",
    "temporary_removal_times",
    "visible_at_step",
]
