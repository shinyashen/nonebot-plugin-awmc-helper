"""离线 note 动画轨，对应落雪 ``chart/lifecycle/motion.ts``。

MINE 和 AIR 的 recorded clock 不能由每帧独立 seed 代替：它们依赖对象生命周期、
显示区间和共享 slot。这里在渲染前一次生成完整 frame 轨，后续 seek/并行只读查表。
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass

from .motion_clock import MotionTick, MotionBinding, motion_seed, motion_frame
from ...games.chunithm.chart_preview.lxchu_bind import chart_spawn_step_count
from ...games.chunithm.chart_preview.lxchu_events import (
    LxchuAir,
    LxchuNote,
    LxchuScore,
    LxchuAirHold,
    LxchuAirSlide,
    LxchuObjectKind,
    scroll_at,
    region_key_at,
    timeline_frames_at,
    timeline_integral_ms,
)
from ...games.chunithm.chart_preview.lxchu_lifecycle import (
    LxchuLifecycle,
    LxchuJudgeComponent,
    air_hold_element_ticks,
)

_FRAMES_PER_MS = 0.05999999865889549
_MS_PER_FRAME = 16.66666603088379
_STEP_FRAMES = 0.5
_ACTIVE_AFTER = 2
_SHARED_BELOW = 210
_DOWN_SEED_SCALE = 0.4000000059604645
_EARLY_FRAMES = 30.0
_DEPTH_ORIGIN = -65.0
_DEPTH_SCALE = 1.5
_WINDOW_MINIMUM = -550.0
_WINDOW_MAXIMUM = 550.0

GROUND_MAIN_PART = 0xFFF8
PLAIN_AIR_PART = 0xFFFA
AIR_HOLD_HEAD_PART = 0xFFFE
AIR_SLIDE_HEAD_PART = 0xFFFF
MINE_PART = 0xFFF9

_AIR_MODEL_BASES = (161, 177, 177, 193, 209, 209)
_AIR_DIRECTIONS = {
    "up": 0,
    "upright": 1,
    "upleft": 2,
    "down": 3,
    "downright": 4,
    "downleft": 5,
}


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _width_index(width: int) -> int:
    value = width - 1
    return 0 if value < 0 else 15 if value >= 15 else value


def _next_frames(current: float, binding: MotionBinding, tick: float) -> float:
    return motion_frame(binding, current, MotionTick(tick, False))


def _seeded_frames(
    absolute: float,
    binding: MotionBinding,
    scale: float,
    tick: float,
) -> float:
    return motion_frame(
        binding,
        motion_seed(absolute, scale),
        MotionTick(tick, False),
    )


def _model_clock(model: int, *, mine: bool = False) -> tuple[MotionBinding, float]:
    if mine:
        return MotionBinding(49.0, True), 1.0
    if 146 <= model <= 225:
        upper = 120.0
    elif 342 <= model <= 357:
        upper = 20.0
    elif 358 <= model <= 373:
        upper = 60.0
    else:
        upper = -1.0
    if upper < 0:
        raise ValueError(f"model {model} has no offline motion clock")
    scale = _DOWN_SEED_SCALE if 178 <= model <= 209 else 1.0
    return MotionBinding(upper, True), scale


def _pool_name(model: int, family: str) -> str:
    return f"shared/{model}" if model < _SHARED_BELOW else f"{family}/{model}"


def _air_model(direction: str, width: int) -> int:
    index = _AIR_DIRECTIONS.get(direction)
    if index is None:
        raise ValueError(f"unknown AIR direction {direction!r}")
    return _AIR_MODEL_BASES[index] - _width_index(width)


def _air_slide_head_model(color: str, width: int) -> int:
    slot = _width_index(width)
    variant = 2 if color == "default" else 0
    base = 161 if variant == 2 else 225
    return base - slot


@dataclass(slots=True)
class _Slot:
    frame: float = 0.0
    busy: bool = False


@dataclass(slots=True)
class _TrackPart:
    record: int
    part: int
    model: int
    order: int
    binding: MotionBinding
    tick: float
    seed_scale: float
    pool: str | None
    initial: float | None
    seed: str | None
    bind: int
    release: int
    transform_from: int
    shown_steps: tuple[int, ...]
    shown_values: tuple[bool, ...]
    window_key: int | None = None
    window_time_frames: float | None = None
    inherited: float = 0.0
    slot: _Slot | None = None


def _shown_changes(
    score: LxchuScore,
    record: int,
    part: int,
) -> tuple[tuple[int, ...], tuple[bool, ...]]:
    steps: list[int] = []
    values: list[bool] = []
    for event in score.air_model_events:
        if event.note != record or event.part != part:
            continue
        step = round(event.time_seconds * 120.0)
        if steps and steps[-1] == step:
            values[-1] = event.shown
        else:
            steps.append(step)
            values.append(event.shown)
    return tuple(steps), tuple(values)


def _parent_air_position(score: LxchuScore, note: LxchuNote) -> tuple[int, int, int]:
    if note.kind is LxchuObjectKind.SLIDE and note.segments:
        last = note.segments[-1]
        return last.end_tick, last.lane, last.width
    if note.kind is LxchuObjectKind.HOLD:
        tick = note.body_end_tick if note.body_end_tick is not None else note.end_tick
        return tick, note.lane, note.width
    return note.start_tick, note.lane, note.width


def _head_window(
    score: LxchuScore,
    note: LxchuNote,
    *,
    bind: int,
    release: int,
) -> tuple[int, float]:
    tick, lane, width = _parent_air_position(score, note)
    key = region_key_at(score.notes, tick, lane, width)
    time_frames = _f32(_f32(score.timeline.ms_at_tick(tick)) * _FRAMES_PER_MS)
    return key, time_frames


class MotionTrackSet:
    """按绝对 step 查询 recorded-clock frame。"""

    __slots__ = ("_lifecycle", "_score", "_speed", "_steps", "_tracks")

    def __init__(
        self,
        tracks: dict[tuple[int, int, int], tuple[int, tuple[float, ...]]],
        *,
        steps: int,
        lifecycle: LxchuLifecycle,
        score: LxchuScore,
        speed: float,
    ) -> None:
        self._tracks = tracks
        self._steps = steps
        self._lifecycle = lifecycle
        self._score = score
        self._speed = _f32(speed)

    @classmethod
    def build(
        cls,
        score: LxchuScore,
        lifecycle: LxchuLifecycle,
        *,
        speed: float = 6.4,
    ) -> "MotionTrackSet":
        binding = getattr(score, "c2s", None)
        if binding is not None:
            for index, raw_note in enumerate(binding.raw_notes):
                if raw_note.secondary_type == 3 and raw_note.type_code == 9:
                    raise ValueError(
                        f"An AIR part on a parent of type {raw_note.type_code}"
                    )
        steps = chart_spawn_step_count(score)
        parts = cls._parts(score, lifecycle, steps)
        return cls._simulate(
            parts,
            steps=steps,
            lifecycle=lifecycle,
            score=score,
            speed=speed,
        )

    @staticmethod
    def _parts(
        score: LxchuScore,
        lifecycle: LxchuLifecycle,
        steps: int,
    ) -> list[_TrackPart]:
        parts: list[_TrackPart] = []

        def add(
            *,
            record: int,
            part: int,
            model: int,
            order: int,
            bind: int,
            release: int,
            pool: str | None,
            initial: float | None,
            seed: str | None,
            window: tuple[int, float] | None,
            mine: bool = False,
        ) -> None:
            if bind < 0:
                return
            binding, seed_scale = _model_clock(model, mine=mine)
            key, time_frames = window if window is not None else (None, None)
            shown_steps, shown_values = _shown_changes(
                score,
                record,
                GROUND_MAIN_PART if mine else part,
            )
            parts.append(
                _TrackPart(
                    record=record,
                    part=part,
                    model=model,
                    order=order,
                    binding=binding,
                    tick=1.0 if mine else _STEP_FRAMES,
                    seed_scale=seed_scale,
                    pool=pool,
                    initial=initial,
                    seed=seed,
                    bind=bind,
                    release=min(release, steps),
                    transform_from=bind + _ACTIVE_AFTER,
                    shown_steps=shown_steps,
                    shown_values=shown_values,
                    window_key=key,
                    window_time_frames=time_frames,
                )
            )

        for index, note in enumerate(score.notes):
            timed = lifecycle.timed[index]
            if note.kind is LxchuObjectKind.MINE:
                primary_order = lifecycle._object_ranks.get((index, 8), index * 2)
                add(
                    record=index,
                    part=MINE_PART,
                    model=145 - _width_index(note.width),
                    order=primary_order,
                    bind=timed.spawn_step,
                    release=timed.remove_step,
                    pool=None,
                    initial=0.0,
                    seed=None,
                    window=None,
                    mine=True,
                )
                continue
            secondary_order = lifecycle._object_ranks.get((index, 9))
            if secondary_order is None:
                continue
            _tick, _lane, width = _parent_air_position(score, note)
            window = _head_window(
                score,
                note,
                bind=timed.spawn_step,
                release=timed.remove_step,
            )
            plain = next(
                (item for item in note.attachments if isinstance(item, LxchuAir)),
                None,
            )
            if plain is not None:
                judged = next(
                    (
                        item
                        for item in lifecycle.judgments
                        if item.note_index == index
                        and item.component is LxchuJudgeComponent.AIR
                        and item.phase == 0
                    ),
                    None,
                )
                if judged is None:
                    raise ValueError(f"AIR record {index} is never judged")
                model = _air_model(plain.direction, width)
                add(
                    record=index,
                    part=PLAIN_AIR_PART,
                    model=model,
                    order=secondary_order,
                    bind=timed.spawn_step,
                    release=judged.step,
                    pool=_pool_name(model, "shared"),
                    initial=None,
                    seed="displayed-in-window",
                    window=window,
                )

            holds = [
                item for item in note.attachments if isinstance(item, LxchuAirHold)
            ]
            if holds:
                release = timed.remove_step - 1
                head = 161 - _width_index(width)
                add(
                    record=index,
                    part=AIR_HOLD_HEAD_PART,
                    model=head,
                    order=secondary_order,
                    bind=timed.spawn_step,
                    release=release,
                    pool=_pool_name(head, "hold"),
                    initial=None,
                    seed="in-window",
                    window=window,
                )
                for element_index, element_tick in enumerate(
                    air_hold_element_ticks(tuple(holds))
                ):
                    time_frames = _f32(
                        _f32(score.timeline.ms_at_tick(element_tick)) * _FRAMES_PER_MS
                    )
                    for sub, first_model in enumerate((357, 373)):
                        model = first_model - _width_index(width)
                        add(
                            record=index,
                            part=element_index * 2 + sub,
                            model=model,
                            order=secondary_order,
                            bind=timed.spawn_step,
                            release=release,
                            pool=_pool_name(model, "hold"),
                            initial=time_frames,
                            seed="displayed-or-in-window",
                            window=window,
                        )

            air_slide = next(
                (item for item in note.attachments if isinstance(item, LxchuAirSlide)),
                None,
            )
            if air_slide is not None:
                release = timed.remove_step - 1
                head = _air_slide_head_model(air_slide.color, width)
                add(
                    record=index,
                    part=AIR_SLIDE_HEAD_PART,
                    model=head,
                    order=secondary_order,
                    bind=timed.spawn_step,
                    release=release,
                    pool=_pool_name(head, "slide"),
                    initial=None,
                    seed="in-window",
                    window=window,
                )
                for node_index, segment in enumerate(air_slide.segments):
                    if not segment.shown:
                        continue
                    time_frames = _f32(
                        _f32(score.timeline.ms_at_tick(segment.end_tick))
                        * _FRAMES_PER_MS
                    )
                    for sub, first_model in enumerate((357, 373)):
                        model = first_model - _width_index(segment.width)
                        add(
                            record=index,
                            part=node_index * 2 + sub,
                            model=model,
                            order=secondary_order,
                            bind=timed.spawn_step,
                            release=release,
                            pool=_pool_name(model, "slide"),
                            initial=time_frames,
                            seed="displayed-or-in-window",
                            window=window,
                        )
        return parts

    @classmethod
    def _simulate(
        cls,
        parts: list[_TrackPart],
        *,
        steps: int,
        lifecycle: LxchuLifecycle,
        score: LxchuScore,
        speed: float,
    ) -> "MotionTrackSet":
        speed_value = _f32(speed)
        absolute_cache: dict[int, float] = {}

        def absolute_at(step: int) -> float:
            cached = absolute_cache.get(step)
            if cached is None:
                now_frames = _f32(step * _STEP_FRAMES)
                now_ms = _f32(now_frames * _MS_PER_FRAME)
                cached = timeline_frames_at(score.timeline, now_ms)
                absolute_cache[step] = cached
            return cached

        def in_window(part: _TrackPart, step: int) -> bool:
            if part.window_key is None or part.window_time_frames is None:
                return False
            now = _f32(step * _STEP_FRAMES)
            if now >= part.window_time_frames:
                return True
            now_ms = _f32(now * _MS_PER_FRAME)
            target_ms = _f32(part.window_time_frames * _MS_PER_FRAME)
            effective_ms = timeline_integral_ms(
                score.timeline,
                part.window_key,
                now_ms,
                target_ms,
            )
            effective_frames = _f32(_f32(effective_ms) * _FRAMES_PER_MS)
            if _EARLY_FRAMES > _f32(effective_frames - now):
                return True
            delta = _f32(effective_frames - now)
            scale = (
                scroll_at(score.timeline, _f32(_f32(delta + now) * _MS_PER_FRAME))
                if delta > 0
                else 1.0
            )
            depth = _f32(
                _DEPTH_ORIGIN
                - _f32(_f32(_f32(_DEPTH_SCALE * delta) * speed_value) * scale)
            )
            return not (_WINDOW_MINIMUM > depth) and not (depth > _WINDOW_MAXIMUM)

        pure_cache: dict[tuple[float, float, float], list[float | None]] = {}

        def pure_frame(part: _TrackPart, step: int) -> float:
            key = (part.binding.upper, part.seed_scale, part.tick)
            values = pure_cache.setdefault(key, [None] * steps)
            cached = values[step]
            if cached is None:
                cached = _seeded_frames(
                    absolute_at(step),
                    part.binding,
                    part.seed_scale,
                    part.tick,
                )
                values[step] = cached
            return cached

        frames: dict[int, tuple[int, tuple[float, ...]]] = {}

        def run(part: _TrackPart) -> None:
            end = min(part.release, steps)
            count = max(0, end - part.bind)
            values: list[float | None] = [None] * count
            frame = part.initial if part.initial is not None else part.inherited
            change = 0
            shown = False
            seeds_hidden = part.seed in {"in-window", "displayed-or-in-window"}
            step = part.bind
            while step < end:
                while (
                    change < len(part.shown_steps) and part.shown_steps[change] <= step
                ):
                    shown = part.shown_values[change]
                    change += 1
                next_step = min(
                    part.shown_steps[change] if change < len(part.shown_steps) else end,
                    end,
                )
                if not shown:
                    if seeds_hidden and part.window_key is not None:
                        for candidate in range(
                            next_step - 1,
                            max(step, part.transform_from) - 1,
                            -1,
                        ):
                            if in_window(part, candidate):
                                frame = motion_seed(
                                    absolute_at(candidate),
                                    part.seed_scale,
                                )
                                break
                    step = next_step
                    continue
                while step < next_step:
                    advanced = _next_frames(frame, part.binding, part.tick)
                    if (
                        part.seed is None
                        or part.window_key is None
                        or (
                            part.seed != "displayed-in-window"
                            and step < part.transform_from
                        )
                    ):
                        frame = advanced
                    elif part.seed == "displayed-or-in-window":
                        frame = pure_frame(part, step)
                    else:
                        seeded = pure_frame(part, step)
                        frame = (
                            advanced
                            if seeded == advanced or not in_window(part, step)
                            else seeded
                        )
                    values[step - part.bind] = frame
                    step += 1
            floats = [math.nan if value is None else value for value in values]
            first = 0
            last = len(floats)
            while first < last and math.isnan(floats[first]):
                first += 1
            while last > first and math.isnan(floats[last - 1]):
                last -= 1
            frames[id(part)] = (
                part.bind + first,
                tuple(floats[first:last]),
            )
            if part.slot is not None:
                part.slot.frame = frame

        events: list[tuple[int, int, int, int, bool, _TrackPart]] = []
        for index, part in enumerate(parts):
            events.append((part.bind, 0, part.order, index, True, part))
            if part.release < steps:
                events.append((part.release, 1, part.order, index, False, part))
        events.sort(key=lambda item: item[:4])
        pools: dict[str, list[_Slot]] = {}
        for _step, _phase, _order, _index, bind, part in events:
            if part.pool is None:
                if not bind:
                    run(part)
                continue
            if bind:
                slots = pools.setdefault(part.pool, [])
                slot = next((item for item in slots if not item.busy), None)
                if slot is None:
                    slot = _Slot()
                    slots.append(slot)
                slot.busy = True
                part.slot = slot
                part.inherited = slot.frame
            else:
                run(part)
                assert part.slot is not None
                part.slot.busy = False
        for part in parts:
            if id(part) not in frames:
                run(part)

        tracks: dict[tuple[int, int, int], tuple[int, tuple[float, ...]]] = {}
        for part in parts:
            entry = frames.get(id(part))
            if entry is None:
                continue
            first, values = entry
            if values:
                tracks[(part.record, part.part, part.model)] = (first, values)
        return cls(
            tracks,
            steps=steps,
            lifecycle=lifecycle,
            score=score,
            speed=speed,
        )

    def has(self, record: int, part: int) -> bool:
        return any(key[0] == record and key[1] == part for key in self._tracks)

    def frame_at(
        self,
        record: int,
        part: int,
        model: int,
        step: int,
    ) -> float | None:
        entry = self._tracks.get((record, part, model))
        if entry is None:
            return None
        first, values = entry
        index = step - first
        if 0 <= index < len(values):
            return values[index]
        return None


__all__ = [
    "AIR_HOLD_HEAD_PART",
    "AIR_SLIDE_HEAD_PART",
    "GROUND_MAIN_PART",
    "MINE_PART",
    "PLAIN_AIR_PART",
    "MotionTrackSet",
]
