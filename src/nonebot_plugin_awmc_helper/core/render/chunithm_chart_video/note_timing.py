"""落雪 ``notes/timing.ts`` 的 Note 时间、窗口与深度参数语义。"""

from __future__ import annotations

import math
from typing import Any, Protocol
from dataclasses import field, dataclass
from collections.abc import Mapping, Sequence

import numpy as np

from .stage_x87 import subtract, to_float32, from_number, precision_bits
from .note_space import ScrollTable, speed_at

MS_PER_FRAME = 16.66666603088379
FRAMES_PER_MS = 0.05999999865889549
EARLY_FRAMES = 30.0
DEPTH_ORIGIN = np.float32(-65.0)
WINDOW_MINIMUM = -550.0
WINDOW_MAXIMUM = 550.0
PASSED_FRAME_LIMIT = -10.0
PASSED_DEPTH = 40.0
LONG_TYPES = frozenset((1, 2, 9, 10, 12))
LONG_SECONDARY_TYPES = frozenset((5, 8))
EXTENDED_BITS = precision_bits(0x37F)


class NoteTimingRecord(Protocol):
    time_ms: float
    primary_type: int
    secondary_type: int
    head_key: int
    tail_key: int
    primary_end_time_ms: float
    secondary_end_time_ms: float


@dataclass(frozen=True, slots=True)
class NoteTimelineScore:
    records: Sequence[NoteTimingRecord]
    timeline: Mapping[int, Sequence[tuple[float, float, float]]]
    scroll: ScrollTable
    _immutable: bool = field(default=False, init=False, repr=False, compare=False)
    _indexed: dict[int, tuple[tuple[float, float, float], ...] | None] = field(
        default_factory=dict,
        init=False,
        repr=False,
        compare=False,
    )


@dataclass(slots=True)
class NoteTimingState:
    now_frames: float
    speed: float
    view_offset: float
    depth_scale: float


def _checked(value: float) -> float:
    number = float(value)
    if not math.isfinite(number) or (number != 0 and abs(number) < 2.0**-126):
        raise ValueError("Only finite normal numbers and zero are supported")
    return number


def _f32(value: float) -> float:
    return _checked(float(np.float32(value)))


def to_ms(frames: float) -> float:
    return _f32(frames * MS_PER_FRAME)


def to_frames(milliseconds: float) -> float:
    return _f32(milliseconds * FRAMES_PER_MS)


def _int32(value: int) -> int:
    unsigned = value & 0xFFFFFFFF
    return unsigned - 0x100000000 if unsigned >= 0x80000000 else unsigned


def map_find(
    score: NoteTimelineScore,
    key: float,
) -> Sequence[tuple[float, float, float]] | None:
    if type(key) is not int:
        if (
            not isinstance(key, float)
            or not math.isfinite(key)
            or key != math.trunc(key)
        ):
            raise TypeError("A timeline key must be an integer")
        key = int(key)
    return score.timeline.get(_int32(int(key)))


def register_immutable_timeline(score: Any) -> None:
    """把不变 score 的 SFL 行登记为可缓存索引。"""
    object.__setattr__(score, "_immutable", True)


def _indexed_timeline(
    score: NoteTimelineScore,
    key: int,
    rows: Sequence[tuple[float, float, float]],
) -> tuple[tuple[float, float, float], ...] | None:
    if not getattr(score, "_immutable", False):
        return None
    cache = score._indexed
    if key in cache:
        return cache[key]
    indexed: tuple[tuple[float, float, float], ...] | None = None
    try:
        output: list[tuple[float, float, float]] = []
        previous_end = -math.inf
        for raw in rows:
            if len(raw) != 3:
                raise ValueError("A timeline row carries start, end and value")
            start = _checked(float(raw[0]))
            end = _checked(float(raw[1]))
            value = _checked(float(raw[2]))
            if start < previous_end or end < start:
                raise ValueError("Timeline rows must be ordered")
            output.append((start, end, value))
            previous_end = end
        indexed = tuple(output)
    except (TypeError, ValueError):
        indexed = None
    cache[key] = indexed
    return indexed


def timeline_integral(
    score: NoteTimelineScore,
    key: int,
    from_argument: float,
    to_argument: float,
) -> float:
    from_value = _f32(from_argument)
    to_value = _f32(to_argument)
    if from_value > to_value:
        return to_value
    rows = map_find(score, key)
    if rows is None:
        return to_value
    accumulator = to_value
    indexed = _indexed_timeline(score, _int32(int(key)), rows)
    if indexed is not None:
        lo = 0
        hi = len(indexed)
        while lo < hi:
            middle = (lo + hi) >> 1
            if indexed[middle][1] <= from_value:
                lo = middle + 1
            else:
                hi = middle
        for row_start, row_end, row_value in indexed[lo:]:
            if row_start >= to_value:
                break
            start = max(row_start, from_value)
            end = min(row_end, to_value)
            if start > end:
                continue
            accumulator = _f32(
                _f32(_f32(end - start) * _f32(row_value - 1.0)) + accumulator
            )
        return accumulator
    for raw in rows:
        if len(raw) != 3:
            raise ValueError("Incomplete timeline rows")
        start_value = _checked(float(raw[0]))
        if start_value >= to_value:
            break
        end_value = _checked(float(raw[1]))
        if from_value >= end_value:
            continue
        start = max(start_value, from_value)
        end = min(end_value, to_value)
        if start > end:
            continue
        multiplier = _checked(float(raw[2]))
        accumulator = _f32(
            _f32(_f32(end - start) * _f32(multiplier - 1.0)) + accumulator
        )
    return accumulator


def frame_delta(
    state: NoteTimingState,
    score: NoteTimelineScore,
    key: int,
    time: float,
    integrate: bool,
) -> float:
    now = _checked(float(np.float32(state.now_frames)))
    if _int32(int(key)) >= 0 and integrate:
        return _f32(
            to_frames(
                timeline_integral(
                    score,
                    key,
                    to_ms(now),
                    to_ms(time),
                )
            )
            - now
        )
    return _f32(time - now)


def effective_time(
    state: NoteTimingState,
    score: NoteTimelineScore,
    key: int,
    time: float,
) -> float:
    return to_frames(
        timeline_integral(
            score,
            key,
            to_ms(state.now_frames),
            to_ms(_f32(time)),
        )
    )


def extended_depth_argument(
    state: NoteTimingState,
    score: NoteTimelineScore,
    key: int,
    time: float,
) -> float:
    now = _checked(float(np.float32(state.now_frames)))
    product = (
        timeline_integral(
            score,
            key,
            to_ms(now),
            to_ms(_f32(time)),
        )
        * FRAMES_PER_MS
    )
    delta = now - product
    virtual = delta - now
    if now - (delta - virtual) + (-product - virtual) == 0:
        return -_f32(delta)
    return -_checked(
        to_float32(
            subtract(
                from_number(now),
                from_number(product),
                EXTENDED_BITS,
            )
        )
    )


def scroll_query(state: NoteTimingState, dt: float) -> float:
    return to_ms(_f32(dt + state.now_frames))


def flag_of(value: int) -> bool:
    if type(value) is not int:
        raise TypeError("An integer byte flag is required")
    return (value & 0xFF) != 0


def is_long_note(record: NoteTimingRecord, secondary_flag: int) -> bool:
    if flag_of(secondary_flag) and record.secondary_type in LONG_SECONDARY_TYPES:
        return True
    return record.primary_type in LONG_TYPES


def end_position(record: NoteTimingRecord, secondary_flag: int) -> float:
    secondary = (
        flag_of(secondary_flag) and record.secondary_type in LONG_SECONDARY_TYPES
    )
    return record.secondary_end_time_ms if secondary else record.primary_end_time_ms


def _scroll_at(
    score: NoteTimelineScore,
    state: NoteTimingState,
    dt: float,
) -> float:
    return speed_at(score.scroll, scroll_query(state, dt))


def _depth(
    state: NoteTimingState,
    time: float,
    scale: float,
) -> float:
    return _f32(
        float(DEPTH_ORIGIN)
        - _f32(
            _f32(
                _f32(float(np.float32(state.depth_scale)) * time)
                * float(np.float32(state.speed))
            )
            * scale
        )
    )


def _spawn_side(
    state: NoteTimingState,
    score: NoteTimelineScore,
    time: float,
    key: int,
) -> bool:
    now = _checked(float(np.float32(state.now_frames)))
    if EARLY_FRAMES > _f32(time - now):
        return True
    dt = frame_delta(state, score, key, time, True)
    scale = _scroll_at(score, state, dt) if dt > 0 else 1.0
    z = _depth(
        state,
        _f32(float(np.float32(state.view_offset)) + dt),
        scale,
    )
    if WINDOW_MINIMUM > z:
        return False
    return not (z > WINDOW_MAXIMUM)


def spawn_predicate(
    state: NoteTimingState,
    score: NoteTimelineScore,
    record: NoteTimingRecord,
) -> bool:
    head = to_frames(record.time_ms)
    if _spawn_side(state, score, head, record.head_key):
        return True
    if not is_long_note(record, 0):
        return False
    tail = to_frames(end_position(record, 0))
    return _spawn_side(state, score, tail, record.tail_key)


def window_predicate(
    state: NoteTimingState,
    score: NoteTimelineScore,
    key: int,
    t_argument: float,
    flag_integral: int,
    flag_scroll: int,
) -> bool:
    t = _f32(t_argument)
    integral = flag_of(flag_integral)
    scroll = flag_of(flag_scroll)
    if EARLY_FRAMES > _f32(t - state.now_frames):
        return True
    dt = frame_delta(state, score, key, t, integral)
    scale = 1.0
    if scroll:
        if dt > 0:
            scale = _scroll_at(score, state, dt)
        dt = _f32(dt + state.view_offset)
    z = _depth(state, dt, scale)
    if WINDOW_MINIMUM > z:
        return False
    return not (z > WINDOW_MAXIMUM)


def passed_line(
    state: NoteTimingState,
    score: NoteTimelineScore,
    key: int,
    t_argument: float,
    flag_integral: int,
) -> bool:
    t = _f32(t_argument)
    integral = flag_of(flag_integral)
    if _f32(t - state.now_frames) > PASSED_FRAME_LIMIT:
        return False
    dt = frame_delta(state, score, key, t, integral)
    scale = _scroll_at(score, state, dt) if dt > 0 else 1.0
    z = _depth(
        state,
        _f32(state.view_offset + dt),
        scale,
    )
    return not (PASSED_DEPTH > z)


__all__ = [
    "EARLY_FRAMES",
    "EXTENDED_BITS",
    "FRAMES_PER_MS",
    "LONG_SECONDARY_TYPES",
    "LONG_TYPES",
    "MS_PER_FRAME",
    "NoteTimelineScore",
    "NoteTimingRecord",
    "NoteTimingState",
    "effective_time",
    "end_position",
    "extended_depth_argument",
    "flag_of",
    "frame_delta",
    "is_long_note",
    "map_find",
    "passed_line",
    "register_immutable_timeline",
    "scroll_query",
    "spawn_predicate",
    "timeline_integral",
    "to_frames",
    "to_ms",
    "window_predicate",
]
