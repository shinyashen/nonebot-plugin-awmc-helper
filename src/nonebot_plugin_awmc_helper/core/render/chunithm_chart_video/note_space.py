"""落雪 ``notes/space.ts`` 的 lane、滚动倍率与深度求值。"""

from __future__ import annotations

import math
from dataclasses import field, dataclass
from collections.abc import Callable, Sequence

import numpy as np

DEPTH_ORIGIN = np.float32(-65.0)
LANE_CENTRE = np.float32(8.0)
QUERY_SCALE = np.float32(0.05999999865889549)
FRAMES_PER_MS = 0.05999999865889549


def _f32(value: float) -> float:
    return float(np.float32(value))


def _checked_f32(value: float) -> float:
    result = _f32(value)
    if not math.isfinite(result) or (result != 0 and abs(result) < 2.0**-126):
        raise ValueError("Only finite normal numbers and zero are supported")
    return result


def _int32_trunc(value: float) -> int:
    if not math.isfinite(value):
        return 0
    unsigned = math.trunc(value) & 0xFFFFFFFF
    return unsigned - 0x100000000 if unsigned >= 0x80000000 else unsigned


@dataclass(frozen=True, slots=True)
class ScrollRow:
    start: float
    end: float
    value: float


@dataclass(slots=True)
class ScrollTable:
    rows: tuple[ScrollRow, ...] = ()
    indexed: bool = False
    _maximum_end: tuple[float, ...] = field(
        default_factory=tuple,
        init=False,
        repr=False,
    )

    def register_immutable(self) -> None:
        previous_start = -math.inf
        maximum = -math.inf
        ends: list[float] = []
        for row in self.rows:
            if (
                not math.isfinite(row.start)
                or not math.isfinite(row.end)
                or not math.isfinite(row.value)
                or row.start < previous_start
            ):
                self.indexed = False
                self._maximum_end = ()
                return
            previous_start = row.start
            maximum = max(maximum, row.end)
            ends.append(maximum)
        self.indexed = True
        self._maximum_end = tuple(ends)


def lane_position(lane: float, width: float) -> float:
    converted = np.float32(_int32_trunc(lane))
    xmm1 = np.float32(converted + np.float32(width))
    xmm2 = np.float32(converted - LANE_CENTRE)
    xmm1 = np.float32(xmm1 - LANE_CENTRE)
    xmm2 = np.float32(xmm2 + xmm2)
    xmm1 = np.float32(xmm1 + xmm1)
    return float(np.float32(xmm2 + xmm1))


def speed_at(table: ScrollTable, milliseconds: float) -> float:
    query = _f32(_f32(milliseconds) + 1.0)
    rows = table.rows
    if table.indexed and math.isfinite(query):
        low = 0
        high = len(rows)
        while low < high:
            middle = (low + high) // 2
            if table._maximum_end[middle] <= query:
                low = middle + 1
            else:
                high = middle
        for index in range(low, len(rows)):
            row = rows[index]
            if row.start > query:
                break
            if query < row.end and row.value != 0:
                return float(np.float32(row.value))
        return 1.0
    for row in rows:
        if row.start > query:
            break
        if query >= row.end:
            continue
        if row.value != 0:
            return float(np.float32(row.value))
    return 1.0


@dataclass(frozen=True, slots=True)
class HitDepthAnchor:
    time: float
    advance: float


@dataclass(slots=True)
class HitDepthBinding:
    anchors: tuple[tuple[HitDepthAnchor, ...], ...]
    record: int = 0
    multiplier: float = 1.0


@dataclass(slots=True)
class NoteSpaceState:
    now_frames: float
    speed: float
    view_offset: float
    depth_scale: float = 1.5
    hit_depth: HitDepthBinding | None = None


def bind_hit_depth(
    state: NoteSpaceState,
    times_by_record: Sequence[Sequence[float]],
    judge_steps_by_record: Sequence[Sequence[int]],
) -> Callable[[float], None]:
    anchors: list[tuple[HitDepthAnchor, ...]] = []
    for times, judge_steps in zip(
        times_by_record,
        judge_steps_by_record,
    ):
        record_anchors: list[HitDepthAnchor] = []
        for milliseconds in times:
            time = _f32(milliseconds * FRAMES_PER_MS)
            judge = next(
                (
                    step
                    for step in judge_steps
                    if time >= step * 0.5 and time - step * 0.5 <= 0.5001
                ),
                None,
            )
            if judge is not None:
                record_anchors.append(
                    HitDepthAnchor(
                        time=time,
                        advance=_f32(time - judge * 0.5),
                    )
                )
        record_anchors.sort(key=lambda anchor: anchor.time)
        anchors.append(tuple(record_anchors))
    binding = HitDepthBinding(tuple(anchors))
    state.hit_depth = binding

    def set_multiplier(multiplier: float) -> None:
        binding.multiplier = multiplier

    return set_multiplier


def select_hit_depth(state: NoteSpaceState, record: int) -> None:
    binding = getattr(state, "hit_depth", None)
    if binding is not None:
        binding.record = record


def depth_at(
    state: NoteSpaceState,
    frames: float,
    flag_display: int,
    flag_scroll: int,
    scroll: ScrollTable,
) -> float:
    if type(flag_display) is not int or type(flag_scroll) is not int:
        raise TypeError("Two integer byte flags are required")
    arg = _f32(frames)
    multiplier = 1.0
    xmm0 = arg
    if flag_display & 0xFF:
        if flag_scroll & 0xFF and arg > 0:
            summed = _f32(float(np.float32(state.now_frames)) + arg)
            multiplier = speed_at(
                scroll,
                _f32(summed * QUERY_SCALE),
            )
        xmm0 = _f32(float(np.float32(state.view_offset)) + arg)
    hit = getattr(state, "hit_depth", None)
    if hit is not None and hit.multiplier > 1 and xmm0 > 0:
        anchors = hit.anchors[hit.record]
        time = float(np.float32(state.now_frames)) + arg
        nearest = min(
            anchors,
            key=lambda anchor: abs(anchor.time - time),
            default=None,
        )
        if nearest is not None:
            xmm0 = _f32(
                xmm0 - min(xmm0, nearest.advance) * (1.0 - 1.0 / hit.multiplier)
            )
    value = _f32(float(np.float32(state.depth_scale)) * xmm0)
    value = _f32(value * float(np.float32(state.speed)))
    value = _f32(value * multiplier)
    return _f32(float(DEPTH_ORIGIN) - value)


__all__ = [
    "DEPTH_ORIGIN",
    "HitDepthAnchor",
    "HitDepthBinding",
    "NoteSpaceState",
    "ScrollRow",
    "ScrollTable",
    "bind_hit_depth",
    "depth_at",
    "lane_position",
    "select_hit_depth",
    "speed_at",
]
