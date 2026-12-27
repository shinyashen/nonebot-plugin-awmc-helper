"""落雪 ``notes/livePlayback.ts`` 的实时速度、候选记录与动画时钟控制。"""

from __future__ import annotations

import math
from typing import Any
from dataclasses import dataclass

import numpy as np

from .active import ActiveSet
from .appear import VisibleIntervals
from .extap_clock import (
    TIMELINE_ORIGIN,
    timeline_frames_at,
    timeline_frame_displacement,
)
from .note_timing import (
    effective_time,
    spawn_predicate,
    window_predicate,
)
from .motion_clock import (
    motion_seed,
    advance_motion_frame,
)
from .motion_parts import (
    ACTIVE_AFTER,
    GROUND_MAIN_PART,
    MotionPart,
    motion_parts,
)
from .notes_tables import speed_for_row_index


@dataclass(frozen=True, slots=True)
class LivePlaybackData:
    timeline: Any
    runs: tuple[Any, ...]


@dataclass(slots=True)
class _ClockState:
    frame: float
    step: int
    seeded: bool = False


@dataclass(slots=True)
class _Slot:
    frame: float = 0.0
    busy: bool = False


class _LivePlayback:
    __slots__ = (
        "_by_part",
        "_by_record",
        "_candidates",
        "_clocks",
        "_model_states",
        "_multiplier",
        "_parts",
        "_pools",
        "_previous",
        "_sampled_step",
        "_sampled_timeline",
        "_score",
        "_slack",
        "_spawned",
        "_speed_row",
        "_state",
        "_steps",
        "_visible",
        "_written",
    )

    def __init__(
        self,
        score: Any,
        runs: Any,
        state: Any,
        model_states: Any,
        slack: int,
    ) -> None:
        if type(slack) is not int or slack < 0:
            raise ValueError("Live slack must be a non-negative integer")
        self._score = score
        self._state = state
        self._model_states = model_states
        self._slack = slack
        count = len(score.records)
        starts = [-1] * count
        ends = [0] * count
        for run in runs:
            obj = run["object"] if isinstance(run, dict) else run.object
            record = int(obj["record"] if isinstance(obj, dict) else obj.record)
            spawn = int(obj["spawn"] if isinstance(obj, dict) else obj.spawn)
            removal = int(run["removal"] if isinstance(run, dict) else run.removal)
            if record < 0 or record >= count:
                raise ValueError(f"Object run names record {record} of {count}")
            starts[record] = spawn
            ends[record] = max(ends[record], removal + slack)
        intervals: list[int] = []
        counts = [0] * count
        steps = 0
        for record in range(count):
            if starts[record] < 0:
                continue
            counts[record] = 1
            intervals.extend((starts[record], ends[record]))
            steps = max(steps, ends[record])
        self._steps = steps
        self._candidates = ActiveSet(
            VisibleIntervals(
                row=0,
                steps=steps,
                intervals=tuple(intervals),
                interval_counts=tuple(counts),
                from_step=0,
                to_step=steps + 1,
            ),
            (math.inf,) * count,
        )
        self._spawned = [-1] * count
        self._visible = [-1] * count
        self._parts = motion_parts(score, runs, 0)
        self._by_record: dict[int, list[MotionPart]] = {}
        self._by_part: dict[int, MotionPart] = {}
        for part in self._parts:
            obj = part.run["object"] if isinstance(part.run, dict) else part.run.object
            record = int(obj["record"] if isinstance(obj, dict) else obj.record)
            self._by_record.setdefault(record, []).append(part)
            self._by_part[record * 0x10000 + part.part] = part
        self._clocks: dict[MotionPart, _ClockState] = {}
        self._pools: dict[str, list[_Slot]] = {}
        self._previous = -1
        self._speed_row = -1
        self._multiplier = 1.0
        self._written = 0
        self._sampled_step = math.nan
        self._sampled_timeline = 0.0

    @property
    def records(self) -> list[int]:
        return self._visible

    def _reset(self) -> None:
        self._spawned[:] = [-1] * len(self._spawned)
        self._clocks.clear()
        self._pools.clear()
        for part in self._parts:
            part.slot = None

    def _spawn_steps(self, row: int, multiplier: float, limit: int) -> list[int]:
        """按精确 ``spawnPredicate`` 扫描最早出生 step；语义等价于上游优化版。"""
        self._state.speed = float(
            np.float32(np.float32(speed_for_row_index(row)) * np.float32(multiplier))
        )
        result = [-1] * len(self._score.records)
        for record_index, record in enumerate(self._score.records):
            for step in range(limit):
                self._state.now_frames = float(np.float32(step * 0.5))
                if spawn_predicate(
                    self._state,
                    self._score,
                    record,
                ):
                    result[record_index] = step
                    break
        return result

    def _in_window(self, part: MotionPart, step: int) -> bool:
        window = part.window
        if window is None:
            return False
        now = float(np.float32(step * 0.5))
        if now >= window.time_frames:
            return True
        index = step - window.from_step
        if 0 <= index < len(window.memo) and window.memo[index] != 0:
            return window.memo[index] == 2
        self._state.now_frames = now
        effective = effective_time(
            self._state,
            self._score,
            window.key,
            window.time_frames,
        )
        value = window_predicate(
            self._state,
            self._score,
            -1,
            effective,
            0,
            1,
        )
        if 0 <= index < len(window.memo):
            window.memo[index] = 2 if value else 1
        return value

    def _advance(self, part: MotionPart, step: int) -> None:
        obj = part.run["object"] if isinstance(part.run, dict) else part.run.object
        record = int(obj["record"] if isinstance(obj, dict) else obj.record)
        clock = self._clocks.get(part)
        if clock is None:
            inherited = 0.0
            if part.pool is not None:
                pool = self._pools.setdefault(part.pool, [])
                slot = next(
                    (entry for entry in pool if not entry.busy),
                    None,
                )
                if slot is None:
                    slot = _Slot()
                    pool.append(slot)
                slot.busy = True
                part.slot = slot
                inherited = slot.frame
            clock = _ClockState(
                frame=(part.initial if part.initial is not None else inherited),
                step=self._spawned[record] - 1,
            )
            self._clocks[part] = clock
        end = min(
            step,
            part.release + self._slack - 1,
        )
        for current in range(clock.step + 1, end + 1):
            shown = self._model_states.shown_at(
                record,
                (GROUND_MAIN_PART if part.pool is None else part.part),
                current,
            )
            active = current >= self._spawned[record] + ACTIVE_AFTER
            self._state.now_frames = float(np.float32(current * 0.5))
            in_window = self._in_window(part, current)
            clock.seeded = False
            if not shown or (not active and part.pool is not None):
                if (
                    active
                    and in_window
                    and part.seed is not None
                    and part.seed != "displayed-in-window"
                ):
                    clock.frame = motion_seed(
                        timeline_frames_at(
                            self._state,
                            self._score,
                        ),
                        part.seed_scale,
                    )
            elif part.seed is not None and (
                part.seed == "displayed-or-in-window" or in_window
            ):
                clock.seeded = True
                clock.frame = advance_motion_frame(
                    motion_seed(
                        timeline_frames_at(
                            self._state,
                            self._score,
                        ),
                        part.seed_scale,
                    ),
                    part.clock,  # type: ignore[arg-type]
                    part.tick,
                )
            else:
                clock.frame = advance_motion_frame(
                    clock.frame,
                    part.clock,  # type: ignore[arg-type]
                    part.tick,
                )
        clock.step = end
        if part.slot is not None:
            part.slot.frame = clock.frame
            if step >= part.release + self._slack:
                part.slot.busy = False

    def update(
        self,
        step: int,
        row: int,
        multiplier: float,
    ) -> int:
        changed = row != self._speed_row or multiplier != self._multiplier
        if step == self._previous and not changed:
            return self._written
        if self._previous < 0 or step < self._previous or step - self._previous > 120:
            self._reset()
            if step == 0:
                births = self._spawn_steps(row, multiplier, 1)
                self._spawned[:] = births
            else:
                births = self._spawn_steps(
                    row,
                    multiplier,
                    self._steps + 1,
                )
                for record, birth in enumerate(births):
                    if 0 <= birth <= step:
                        self._spawned[record] = birth
        self._state.speed = float(
            np.float32(np.float32(speed_for_row_index(row)) * np.float32(multiplier))
        )
        for part, _clock in list(self._clocks.items()):
            if part.release + self._slack <= step:
                self._advance(part, step)
                self._clocks.pop(part, None)
        self._candidates.advance_to(step)
        ids = self._candidates.records()
        written = 0
        for record in ids:
            self._state.now_frames = float(np.float32(step * 0.5))
            if self._spawned[record] < 0:
                if not spawn_predicate(
                    self._state,
                    self._score,
                    self._score.records[record],
                ):
                    continue
                self._spawned[record] = max(
                    0,
                    step - ACTIVE_AFTER,
                )
            for part in self._by_record.get(record, ()):
                if step < part.release + self._slack:
                    self._advance(part, step)
            self._visible[written] = record
            written += 1
        self._state.now_frames = float(np.float32(step * 0.5))
        self._previous = step
        self._speed_row = row
        self._multiplier = float(multiplier)
        self._written = written
        return written

    def has(self, record: int, part: int) -> bool:
        return record * 0x10000 + part in self._by_part

    def at(
        self,
        record: int,
        part: int,
        model: int,
        presentation_step: int,
    ) -> float:
        descriptor = self._by_part.get(record * 0x10000 + part)
        if descriptor is None or descriptor.model != model:
            raise ValueError("Live animation model binding differs")
        clock = self._clocks.get(descriptor)
        if clock is None:
            raise ValueError(f"Live animation is inactive for {record}/{part}")
        fraction = presentation_step - self._previous
        if clock.seeded:
            if self._sampled_step != presentation_step:
                self._sampled_step = presentation_step
                self._sampled_timeline = TIMELINE_ORIGIN + timeline_frame_displacement(
                    self._score,
                    0,
                    presentation_step * 0.5,
                )
            seed = self._sampled_timeline * descriptor.seed_scale
            frame = (
                math.fmod(
                    seed,
                    descriptor.clock.upper,
                )
                if descriptor.clock.loop and descriptor.clock.upper > 0
                else seed
            )
            return advance_motion_frame(
                frame,
                descriptor.clock,  # type: ignore[arg-type]
                descriptor.tick,
            )
        return (
            advance_motion_frame(
                clock.frame,
                descriptor.clock,  # type: ignore[arg-type]
                descriptor.tick * fraction,
            )
            if fraction > 0
            else clock.frame
        )


def create_live_playback(
    score: Any,
    runs: Any,
    state: Any,
    model_states: Any,
    slack: int = 0,
) -> _LivePlayback:
    return _LivePlayback(
        score,
        runs,
        state,
        model_states,
        slack,
    )


__all__ = ["LivePlaybackData", "create_live_playback"]
