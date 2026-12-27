"""落雪 ``notes/motionFrames.ts`` 的逐部件动画帧查询。"""

from __future__ import annotations

import math
from typing import Any, Protocol
from dataclasses import dataclass
from collections.abc import Mapping, Sequence

from .baked_speed import BakedSpeedMismatchError, assert_baked_speed
from ...games.chunithm.chart_preview.lxchu_note_visibility import step_for_seconds


class MotionFrames(Protocol):
    def has(self, record: int, part: int) -> bool: ...

    def at(self, record: int, part: int, model: int, step: int) -> float: ...


def _column(timeline: Any, kind: str, name: str) -> Sequence[Any]:
    column = getattr(timeline, "column", None)
    if column is not None:
        try:
            return column(kind, name)
        except (KeyError, TypeError):
            count = getattr(timeline, "count", None)
            if count is not None and int(count(kind)) == 0:
                return ()
            raise
    events = getattr(timeline, "events", None)
    if isinstance(events, Mapping) and isinstance(events.get(kind), Mapping):
        return events[kind][name]
    if isinstance(timeline, Mapping):
        events = timeline.get("events")
        if isinstance(events, Mapping) and isinstance(events.get(kind), Mapping):
            return events[kind][name]
    raise TypeError(f"Timeline does not expose column {kind!r}/{name!r}")


@dataclass(frozen=True, slots=True)
class _Entry:
    steps: tuple[int, ...]
    models: tuple[int, ...]
    frames: tuple[float, ...]


class _RecordedMotionFrames:
    __slots__ = ("_index",)

    def __init__(self, index: dict[int, _Entry]) -> None:
        self._index = index

    def has(self, record: int, part: int) -> bool:
        return record * 0x10000 + part in self._index

    def at(self, record: int, part: int, model: int, step: int) -> float:
        entry = self._index.get(record * 0x10000 + part)
        if entry is None:
            raise ValueError(f"Motion frame not recorded for {record}/{part}")
        low = 0
        high = len(entry.steps)
        while low < high:
            middle = (low + high) // 2
            if entry.steps[middle] < step:
                low = middle + 1
            else:
                high = middle
        if low >= len(entry.steps) or entry.steps[low] != step:
            raise ValueError(
                f"Motion frame not recorded at step {step} for {record}/{part}"
            )
        if entry.models[low] != model:
            raise ValueError("Recorded motion model binding differs")
        return entry.frames[low]


def create_motion_frames(timeline: Any, speed_row: int) -> MotionFrames:
    """构造与烘焙速度及模型绑定绑定的精确帧查询。"""
    assert_baked_speed(timeline, speed_row)
    times = _column(timeline, "motion", "time")
    notes = _column(timeline, "motion", "note")
    parts = _column(timeline, "motion", "part")
    models = _column(timeline, "motion", "model")
    frames = _column(timeline, "motion", "frame")
    if not (len(times) == len(notes) == len(parts) == len(models) == len(frames)):
        raise ValueError("Recorded motion columns must be parallel")

    indexed: dict[int, tuple[list[int], list[int], list[float]]] = {}
    for time, note, part, model, raw_frame in zip(
        times, notes, parts, models, frames, strict=True
    ):
        key = int(note) * 0x10000 + int(part)
        entry = indexed.setdefault(key, ([], [], []))
        steps, entry_models, entry_frames = entry
        step = step_for_seconds(float(time))
        frame = float(raw_frame)
        if not math.isfinite(frame) or frame < 0 or (steps and step <= steps[-1]):
            raise ValueError("Invalid recorded motion frame order")
        steps.append(step)
        entry_models.append(int(model))
        entry_frames.append(frame)
    return _RecordedMotionFrames(
        {
            key: _Entry(tuple(steps), tuple(models), tuple(frames))
            for key, (steps, models, frames) in indexed.items()
        }
    )


class _ComputedMotionFrames:
    __slots__ = ("_index", "_tracks")

    def __init__(self, tracks: Any, index: dict[int, int]) -> None:
        self._tracks = tracks
        self._index = index

    def has(self, record: int, part: int) -> bool:
        return record * 0x10000 + part in self._index

    def at(self, record: int, part: int, model: int, step: int) -> float:
        index = self._index.get(record * 0x10000 + part)
        if index is None:
            raise ValueError(f"No motion track for {record}/{part}")
        tracks = self._tracks
        models = (
            tracks["models"][index]
            if isinstance(tracks, Mapping)
            else tracks.models[index]
        )
        if int(models) != model:
            raise ValueError("Motion track model binding differs")
        if isinstance(tracks, Mapping):
            offsets = tracks["offsets"]
            firsts = tracks["firsts"]
            frames = tracks["frames"]
        else:
            offsets = tracks.offsets
            firsts = tracks.firsts
            frames = tracks.frames
        at = int(offsets[index]) + int(step) - int(firsts[index])
        raw = (
            frames[at]
            if int(offsets[index]) <= at < int(offsets[index + 1])
            else math.nan
        )
        frame = float(raw)
        if math.isnan(frame):
            raise ValueError(
                f"Motion of {record}/{part} is not advanced at step {step}"
            )
        return frame


def _track_field(tracks: Any, name: str) -> Any:
    if isinstance(tracks, Mapping):
        return tracks[name]
    return getattr(tracks, name)


def motion_frames_of(tracks: Any, speed_row: int) -> MotionFrames:
    """把已计算的 motion tracks 包装成严格的逐 step 查询。"""
    baked = _track_field(tracks, "speed_row")
    if baked != speed_row:
        raise BakedSpeedMismatchError(int(baked), speed_row)
    records = _track_field(tracks, "records")
    parts = _track_field(tracks, "parts")
    if not (len(records) == len(parts)):
        raise ValueError("Motion track record and part columns must be parallel")
    index: dict[int, int] = {}
    for offset, (record, part) in enumerate(zip(records, parts, strict=True)):
        key = int(record) * 0x10000 + int(part)
        if key in index:
            raise ValueError(f"Two motion tracks for {record}/{part}")
        index[key] = offset
    return _ComputedMotionFrames(tracks, index)


__all__ = [
    "MotionFrames",
    "create_motion_frames",
    "motion_frames_of",
]
