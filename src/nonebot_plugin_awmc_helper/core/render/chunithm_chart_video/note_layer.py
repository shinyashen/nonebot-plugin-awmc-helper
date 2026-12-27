"""落雪 ``notes/noteLayer.ts`` 的 Notes 帧编排合同层。"""

from __future__ import annotations

import math
from typing import Any, Protocol
from dataclasses import field, dataclass
from collections.abc import Callable, Sequence

import numpy as np

from .end import compute_end
from .active import ActiveSet
from .appear import (
    FRAMES_PER_STEP,
    VisibleIntervals,
    record_end_ms,
    compute_appear,
    steps_for_score,
)
from .evaluate import (
    EvaluateInput,
    JudgeVisibility,
    EvaluatedInstance,
    evaluate_instances,
    create_evaluate_store,
)
from .note_space import NoteSpaceState, bind_hit_depth
from .visibility import compute_judge_visibility
from .baked_speed import assert_baked_speed
from .extap_clock import extap_frame, timeline_frames_at
from .ground_runs import cover_runs, ground_runs_of
from .motion_clock import MotionTick
from .notes_tables import speed_for_row_index
from .record_plans import DEPTH_SCALE, BuildRecordPlans, build_record_plans
from .motion_frames import motion_frames_of, create_motion_frames
from .motion_supply import MotionSupply, create_motion_supply
from .timeline_columns import timeline_count, timeline_column

INSTANCE_CAPACITY = 32768
BAND_VERTEX_CAPACITY = 65536
HOLD_BAND = "note/band/hold"
PASS_SORT_MODES = {0: "depthDescending", 2: "keyAscending"}


class BandBufferLike(Protocol):
    def reset(self) -> None: ...

    def commit(self, vertices: int) -> int: ...

    def offset(self) -> int: ...


class BandAssemblerLike(Protocol):
    def assemble(
        self,
        step: int,
        now_frames: float,
        records: Sequence[int],
        count: int,
        buffer: BandBufferLike,
        out: list[Any],
    ) -> None: ...


class LiveBandSinkLike(Protocol):
    kind: str

    def append(self, record: int, time_seconds: float, mode: int) -> None: ...

    def clear(self) -> None: ...


@dataclass(slots=True)
class NoteLayerLive:
    model_states: Any
    band_states: Any
    visibility: JudgeVisibility
    bands: Any


@dataclass(frozen=True, slots=True)
class FrameInput:
    instances: Sequence[EvaluatedInstance]
    bands: Sequence[Any] = ()
    animation_frame: float | None = None
    animation_frame_of: Callable[[str], float | None] | None = None


@dataclass(slots=True)
class DrawStats:
    draws: int = 0
    instances: int = 0
    band_vertices: int = 0
    cpu_ms: float = 0.0


@dataclass(frozen=True, slots=True)
class NoteFrameOrder:
    camera_position: Sequence[float]
    model_depth: Callable[[Sequence[float], float], float] = lambda joint, offset: 0.0
    band_depth: Callable[[str], float] = lambda profile: 0.0
    gpu_epoch: Callable[[], Any] | None = None


@dataclass(frozen=True, slots=True)
class PreparedNoteDraw(Protocol):
    pass_index: int
    key: int
    depth: float
    source: object

    def draw(self) -> DrawStats: ...


@dataclass(frozen=True, slots=True)
class PreparedNoteFrame:
    entries: Sequence[Any]
    stats: DrawStats


@dataclass(frozen=True, slots=True)
class PreparedNoteLayerFrame:
    entries: Sequence[Any]
    stats: DrawStats
    notes: int


class NoteRendererLike(Protocol):
    def prepare(
        self,
        frame: FrameInput,
        order: NoteFrameOrder,
    ) -> PreparedNoteFrame: ...

    def frame(self, frame: FrameInput) -> DrawStats: ...

    def bands(self) -> BandBufferLike: ...

    def set_view_projection(self, matrix: np.ndarray) -> None: ...

    def dispose(self) -> None: ...


@dataclass(slots=True)
class NoteLayerInput:
    pack: Any
    score: Any
    timeline: Any
    speed_row: int
    view_projection: np.ndarray
    renderer: NoteRendererLike | None = None
    renderer_factory: Callable[[Any, Any, dict[str, Any]], NoteRendererLike] | None = (
        None
    )
    gl: Any = None
    strict_resources: bool = False
    record_plans: BuildRecordPlans | None = None
    motion: Any = None
    lifetimes: Any = None
    live_playback_data: Any = None
    visibility_block_steps: int | None = None
    textures: Any = None
    textures_by_name: Any = None
    live: NoteLayerLive | None = None
    live_slack: int = 0
    band_assemblers: dict[str, tuple[Any, ...]] | None = None


def _lifetime_intervals(
    lifetimes: Any,
    record_count: int,
    row: int,
    steps: int,
) -> VisibleIntervals:
    lists: list[list[tuple[int, int]]] = [[] for _ in range(record_count)]
    for index, raw_record in enumerate(lifetimes.records):
        record = int(raw_record)
        if record < 0 or record >= record_count:
            raise ValueError(f"Object {index} names record {record} of {record_count}")
        start = int(lifetimes.spawns[index])
        end = int(lifetimes.removals[index])
        if end > start:
            lists[record].append((start, end))
    intervals: list[int] = []
    counts: list[int] = []
    for values in lists:
        values.sort(key=lambda value: value[0])
        merged: list[tuple[int, int]] = []
        for start, end in values:
            if merged and start <= merged[-1][1]:
                merged[-1] = (
                    merged[-1][0],
                    max(merged[-1][1], end),
                )
            else:
                merged.append((start, end))
        counts.append(len(merged))
        for start, end in merged:
            intervals.extend((start, end))
    return VisibleIntervals(
        row=row,
        steps=steps,
        intervals=tuple(intervals),
        interval_counts=tuple(counts),
        from_step=0,
        to_step=steps + 1,
    )


@dataclass(slots=True)
class _BandStates:
    times: tuple[float, ...]
    notes: tuple[int, ...]
    states: tuple[int, ...]
    record_count: int
    _by_record: dict[int, tuple[tuple[float, ...], tuple[int, ...]]] = field(init=False)

    def __post_init__(self) -> None:
        if not (len(self.times) == len(self.notes) == len(self.states)):
            raise ValueError("Band columns must be parallel")
        grouped: dict[int, tuple[list[float], list[int]]] = {}
        previous = -math.inf
        for index, (time, note, state) in enumerate(
            zip(self.times, self.notes, self.states, strict=True)
        ):
            if note < 0 or note >= self.record_count:
                raise ValueError(
                    f"Band event {index} names record {note} of {self.record_count}"
                )
            if index > 0 and time < previous:
                raise ValueError(f"Band event {index} is out of time order")
            previous = time
            entry = grouped.setdefault(note, ([], []))
            entry[0].append(float(time))
            entry[1].append(int(state))
        self._by_record = {
            record: (tuple(values[0]), tuple(values[1]))
            for record, values in grouped.items()
        }

    def has(self, record: int) -> bool:
        return record in self._by_record

    def state_at(self, record: int, step: int) -> int:
        if record < 0 or record >= self.record_count:
            return 0
        entry = self._by_record.get(record)
        if entry is None:
            return 0
        times, states = entry
        now = step / 120.0
        index = np.searchsorted(times, now, side="right") - 1
        return states[index] if index >= 0 else 0


class _MotionFramesBinding:
    __slots__ = ("_animated", "_recorded")

    def __init__(self, animated: Callable[[str], bool], recorded: Any) -> None:
        self._animated = animated
        self._recorded = recorded

    def animated(self, model: str) -> bool:
        return bool(self._animated(model))

    def has(self, record: int, part: int) -> bool:
        return bool(self._recorded.has(record, part))

    def at(
        self,
        record: int,
        part: int,
        model: int,
        step: int,
    ) -> float:
        return float(self._recorded.at(record, part, model, step))


class _LiveBandSink:
    __slots__ = ("_assembler", "kind")

    def __init__(self, kind: str, assembler: Any) -> None:
        self.kind = kind
        self._assembler = assembler

    def append(self, record: int, time_seconds: float, mode: int) -> None:
        self._assembler.append(record, time_seconds, mode)

    def clear(self) -> None:
        self._assembler.clear()


class LivePlaybackLike(Protocol):
    @property
    def records(self) -> Sequence[int]: ...

    def update(
        self,
        step: int,
        row: int,
        multiplier: float,
    ) -> int: ...

    def has(self, record: int, part: int) -> bool: ...

    def at(
        self,
        record: int,
        part: int,
        model: int,
        presentation_step: int,
    ) -> float: ...


class NoteLayer:
    """把已绑定谱面编排为可准备的实例和 band 帧。"""

    def __init__(self, input: NoteLayerInput) -> None:
        self.input = input
        self.pack = input.pack
        self.score = input.score
        self.timeline = (
            input.live_playback_data.timeline
            if input.live_playback_data is not None
            else input.timeline
        )
        self.speed_row = input.speed_row
        self.speed_multiplier = 1.0
        self.block_steps = input.visibility_block_steps
        if self.block_steps is not None and (
            type(self.block_steps) is not int
            or self.block_steps < 1
            or self.block_steps > 2**53 - 1
        ):
            raise ValueError("Visibility block size must be a positive safe integer")
        records = input.score.records
        self._records = records
        plans = input.record_plans or build_record_plans(
            input.pack,
            input.score,
        )
        self.plans = plans.plans
        self.mesh_matrices = plans.mesh_matrices
        self.required_models = plans.required_models
        self.model_states = (
            input.live.model_states
            if input.live is not None
            else __import__(
                "nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.model_states",
                fromlist=["create_model_states"],
            ).create_model_states(self.timeline, len(records))
        )
        self.ground_runs = ground_runs_of(self.timeline, len(records))
        if input.strict_resources:
            if (
                any(
                    getattr(record, "primary_type", None) == 1
                    or getattr(record, "type", None) == 1
                    for record in records
                )
                and HOLD_BAND not in input.pack.entries
            ):
                raise ValueError("The selected chart requires the HOLD band profile")
            for index, plan in enumerate(self.plans):
                if (
                    plan.air is not None
                    or plan.air_hold is not None
                    or plan.air_slide is not None
                    or (
                        plan.ladder is not None
                        and any(element is not None for element in plan.ladder)
                    )
                ) and not self.model_states.has(index):
                    raise ValueError(
                        f"Record {index} needs observed model states; "
                        "rebake the chart timeline"
                    )

        self.motion: MotionSupply = create_motion_supply(
            input.pack,
            required_models=(self.required_models if input.strict_resources else ()),
        )
        if input.strict_resources and input.live_playback_data is None:
            assert_baked_speed(self.timeline, input.speed_row)
        recorded = None
        if input.strict_resources and input.live_playback_data is None:
            recorded = (
                motion_frames_of(input.motion, input.speed_row)
                if input.motion is not None
                else create_motion_frames(self.timeline, input.speed_row)
            )
        self.motion_frames: Any = (
            _MotionFramesBinding(self.motion.animated, recorded)
            if recorded is not None
            else None
        )

        judge_times = timeline_column(self.timeline, "judge", "time")
        judge_records = timeline_column(self.timeline, "judge", "note")
        judge_phases = timeline_column(self.timeline, "judge", "kind")
        judge_parts = timeline_column(self.timeline, "judge", "part")
        self.visibility = (
            input.live.visibility
            if input.live is not None
            else compute_judge_visibility(
                records=records,
                times=judge_times,
                notes=judge_records,
                phases=judge_phases,
                parts=judge_parts,
            )
        )
        self.removal = compute_end(
            judge_times=judge_times,
            judge_records=judge_records,
            is_long=lambda _record: False,
            end_seconds=lambda record: record_end_ms(records[record]) / 1000.0,
            record_count=len(records),
        )
        self.steps = steps_for_score(records)
        self.from_step = 0
        self.to_step = self.steps + 1 if self.block_steps is None else 0
        if input.live_playback_data is not None:
            self.active: ActiveSet | None = None
        elif input.lifetimes is not None:
            self.active = ActiveSet(
                _lifetime_intervals(
                    input.lifetimes,
                    len(records),
                    input.speed_row,
                    self.steps,
                ),
                (math.inf,) * len(records),
            )
        elif self.block_steps is None:
            visible = cover_runs(
                compute_appear(
                    records=records,
                    score=input.score,
                    row=input.speed_row,
                    steps=self.steps,
                ),
                self.ground_runs,
            )
            self.active = ActiveSet(visible, self.removal)
        else:
            self.active = None

        self.state = NoteSpaceState(
            now_frames=0.0,
            speed=speed_for_row_index(input.speed_row),
            view_offset=0.0,
            depth_scale=DEPTH_SCALE,
        )
        self.live_playback: LivePlaybackLike | None = None
        self._set_hit_speed: Callable[[float], None] | None = None
        if input.live_playback_data is not None:
            from .live_playback import create_live_playback

            data = input.live_playback_data
            self.live_playback = create_live_playback(
                input.score,
                data.runs,
                self.state,
                self.model_states,
                input.live_slack,
            )
            self.motion_frames = _MotionFramesBinding(
                self.motion.animated,
                self.live_playback,
            )
            runs = data.runs
            times_by_record = []
            steps_by_record = []
            for index, record in enumerate(records):
                times = [
                    float(
                        getattr(
                            record,
                            "time_ms",
                            getattr(record, "time", 0.0),
                        )
                    )
                ]
                tail = float(
                    getattr(
                        record,
                        "primary_end_time_ms",
                        getattr(record, "tail_time_ms", 0.0),
                    )
                )
                if tail > times[0]:
                    times.append(tail)
                for mapping_name in (
                    "slide_joints",
                    "air_slides",
                    "air_holds",
                ):
                    for joint in getattr(
                        self.score,
                        mapping_name,
                        {},
                    ).get(index, ()):
                        times.append(
                            float(
                                getattr(
                                    joint,
                                    "time_ms",
                                    getattr(joint, "time", 0.0),
                                )
                            )
                        )
                ladder = getattr(self.score, "ladders", {}).get(index)
                if ladder is not None:
                    for joint in getattr(ladder, "joints", ()):
                        times.append(
                            float(
                                getattr(
                                    joint,
                                    "time_ms",
                                    getattr(joint, "time", 0.0),
                                )
                            )
                        )
                times_by_record.append(tuple(times))
                steps_by_record.append(
                    tuple(
                        int(getattr(judge, "step"))
                        for run in runs
                        if int(
                            getattr(
                                getattr(run, "object", run),
                                "record",
                            )
                        )
                        == index
                        for judge in getattr(run, "judges", ())
                    )
                )
            self._set_hit_speed = bind_hit_depth(
                self.state,
                tuple(times_by_record),
                tuple(steps_by_record),
            )
        self.store = create_evaluate_store(INSTANCE_CAPACITY)

        self.band_states = (
            input.live.band_states
            if input.live is not None
            else _BandStates(
                timeline_column(self.timeline, "band", "time"),
                timeline_column(self.timeline, "band", "note"),
                timeline_column(self.timeline, "band", "state"),
                len(records),
            )
        )
        injected = input.band_assemblers or {}
        self.slides = self._assembler("slides", injected)
        self.ladders = self._assembler("ladders", injected)
        self.air_slides = self._assembler("air_slides", injected)
        self.hold_assembler = self._assembler("hold", injected)
        if self.slides is None and any(
            int(getattr(record, "primary_type", getattr(record, "type", -1))) == 2
            for record in records
        ):
            from .slide_assembler import create_slide_band_assembler

            self.slides = create_slide_band_assembler(
                self.score,
                self.state,
                input.pack,
                self.timeline,
            )
        if self.ladders is None and any(
            int(getattr(record, "primary_type", getattr(record, "type", -1))) == 9
            for record in records
        ):
            from .ladder_assembler import create_ladder_band_assembler

            self.ladders = create_ladder_band_assembler(
                score=self.score,
                manager=self.state,
                pack=input.pack,
                timeline=self.timeline,
            )
        if self.air_slides is None and getattr(self.score, "air_slides", None):
            from .air_slide_parts import air_slide_band_plans
            from .air_band_assembler import create_air_band_assembler

            self.air_slides = create_air_band_assembler(
                score=self.score,
                manager=self.state,
                timeline=self.timeline,
                plans=air_slide_band_plans(self.score, input.pack),
            )
        if self.hold_assembler is None and (
            HOLD_BAND in input.pack.entries
            and timeline_count(self.timeline, "band") > 0
        ):
            self.hold_assembler = self._default_hold_assembler()
        self.live_bands: list[_LiveBandSink] = []
        if input.live is not None:
            for kind, family in (
                ("slide", self.slides),
                ("airband", self.ladders),
                ("airband", self.air_slides),
            ):
                if family is None:
                    continue
                sink = _LiveBandSink(kind, family)
                input.live.bands.add(sink)
                self.live_bands.append(sink)

        self.owns_renderer = input.renderer is None
        if input.renderer is not None:
            self.renderer = input.renderer
        elif input.renderer_factory is not None:
            self.renderer = input.renderer_factory(
                input.gl,
                input.pack,
                {
                    "models": self.required_models,
                    "required_models": (
                        self.required_models if input.strict_resources else None
                    ),
                    "instance_capacity": INSTANCE_CAPACITY,
                    "band_vertex_capacity": BAND_VERTEX_CAPACITY,
                    "pass_sort_modes": dict(PASS_SORT_MODES),
                    "view_projection": input.view_projection,
                    "textures": input.textures,
                    "textures_by_name": input.textures_by_name,
                },
            )
        else:
            raise ValueError("NoteLayer needs an injected renderer or renderer_factory")
        self._instances: list[EvaluatedInstance] = []
        self._bands: list[Any] = []

    @staticmethod
    def _assembler(
        name: str,
        injected: dict[str, tuple[Any, ...]],
    ) -> Any:
        value = injected.get(name)
        if value is None:
            return None
        if isinstance(value, tuple):
            return value[0] if value else None
        return value

    def _default_hold_assembler(self) -> Any:
        assembler = self.input.band_assemblers
        if assembler is not None:
            return assembler.get("hold", (None,))[0]
        from .band_assembler import create_band_assembler

        entry = self.input.pack.entries[HOLD_BAND]
        return create_band_assembler(
            {
                "score": self.score,
                "manager": self.state,
                "states": self.band_states,
                "profile": HOLD_BAND,
                "layer": int(entry.meta.get("layer", 0)),
                "initial_key": int(entry.meta.get("initialKey", 0)),
                "x87": "extended",
            }
        )

    def _set_block(self, step: int) -> None:
        assert self.block_steps is not None
        next_from = math.floor(step / self.block_steps) * self.block_steps
        next_to = min(next_from + self.block_steps, self.steps + 1)
        visible = cover_runs(
            compute_appear(
                records=self._records,
                score=self.score,
                row=self.speed_row,
                steps=self.steps,
                from_step=next_from,
                to_step=next_to,
            ),
            self.ground_runs,
        )
        self.active = ActiveSet(visible, self.removal)
        self.from_step = next_from
        self.to_step = next_to

    def _evaluate_frame(
        self,
        step: int,
        camera_position: Sequence[float] | None = None,
        presentation_step: int | None = None,
    ) -> FrameInput:
        if step < 0 or step > self.steps or not math.isfinite(step):
            self._instances.clear()
            self._bands.clear()
            return FrameInput((), ())
        step = math.trunc(step)
        if (
            self.live_playback is None
            and self.input.lifetimes is None
            and self.block_steps is not None
            and (self.active is None or step < self.from_step or step >= self.to_step)
        ):
            self._set_block(step)
        if self.live_playback is None:
            assert self.active is not None
            self.active.advance_to(step)
            raw_records = self.active.records
            records = raw_records() if callable(raw_records) else raw_records
            count = self.active.count()
        else:
            raw_records = self.live_playback.records
            records = raw_records() if callable(raw_records) else raw_records
            count = self.live_playback.update(
                step,
                self.speed_row,
                self.speed_multiplier,
            )
        shown_step = step if presentation_step is None else presentation_step
        now_frames = float(np.float32(shown_step * FRAMES_PER_STEP))
        self.state.now_frames = now_frames
        written = evaluate_instances(
            EvaluateInput(
                state=self.state,
                score=self.score,
                mesh_matrices=self.mesh_matrices,
                plans=self.plans,
                records=records,
                count=count,
                now_frames=now_frames,
                band_states=self.band_states,
                visibility=self.visibility,
                model_states=self.model_states,
                strict_clocks=self.input.strict_resources,
                motion_frames=self.motion_frames,
                step=(shown_step if self.live_playback is not None else step),
                camera_position=camera_position,
            ),
            self.store,
        )
        self._instances[:] = list(self.store.instances[:written])
        if any(
            assembler is not None
            for assembler in (
                self.hold_assembler,
                self.slides,
                self.ladders,
                self.air_slides,
            )
        ):
            buffer = self.renderer.bands()
            self._bands.clear()
            if self.hold_assembler is not None:
                self.hold_assembler.assemble(
                    step,
                    now_frames,
                    records,
                    count,
                    buffer,
                    self._bands,
                )
            else:
                buffer.reset()
            for assembler in (
                self.slides,
                self.ladders,
                self.air_slides,
            ):
                if assembler is not None:
                    assembler.assemble(
                        step,
                        now_frames,
                        records,
                        count,
                        buffer,
                        self._bands,
                    )
        timeline_frames = timeline_frames_at(self.state, self.score)
        tick = MotionTick(FRAMES_PER_STEP, False)
        return FrameInput(
            instances=tuple(self._instances),
            bands=tuple(self._bands),
            animation_frame=extap_frame(timeline_frames, tick),
            animation_frame_of=self.motion.at(timeline_frames, tick),
        )

    def frame(self, step: int) -> DrawStats:
        if step < 0 or step > self.steps or not math.isfinite(step):
            return DrawStats()
        return self.renderer.frame(self._evaluate_frame(step))

    def prepare(
        self,
        step: int,
        order: NoteFrameOrder,
        presentation_step: int | None = None,
    ) -> PreparedNoteLayerFrame:
        frame = self._evaluate_frame(
            step,
            order.camera_position,
            presentation_step,
        )
        visible = {instance.record for instance in frame.instances}
        for band in frame.bands:
            record = (
                band["record"]
                if isinstance(band, dict)
                else getattr(band, "record", None)
            )
            if record is not None:
                visible.add(int(record))
        prepared = self.renderer.prepare(frame, order)
        return PreparedNoteLayerFrame(
            entries=prepared.entries,
            stats=prepared.stats,
            notes=len(visible),
        )

    def set_speed(
        self,
        row: int,
        multiplier: float = 1.0,
    ) -> None:
        if self.live_playback is None:
            raise RuntimeError("Live speed data is unavailable")
        self.state.speed = float(
            np.float32(np.float32(speed_for_row_index(row)) * np.float32(multiplier))
        )
        self.speed_row = row
        self.speed_multiplier = float(multiplier)
        if self._set_hit_speed is not None:
            self._set_hit_speed(float(multiplier))

    def advance(self, step: int) -> None:
        if 0 <= step <= self.steps and self.live_playback is not None:
            self.live_playback.update(
                math.trunc(step),
                self.speed_row,
                self.speed_multiplier,
            )

    def set_view_projection(self, matrix: np.ndarray) -> None:
        self.renderer.set_view_projection(matrix)

    def detach_renderer(self) -> None:
        self.owns_renderer = False

    def dispose(self) -> None:
        if self.input.live is not None:
            for sink in self.live_bands:
                self.input.live.bands.delete(sink)
        if self.owns_renderer:
            self.renderer.dispose()
        self.owns_renderer = False


def create_note_layer(input: NoteLayerInput) -> NoteLayer:
    return NoteLayer(input)


__all__ = [
    "DrawStats",
    "FrameInput",
    "LivePlaybackLike",
    "NoteFrameOrder",
    "NoteLayer",
    "NoteLayerInput",
    "NoteLayerLive",
    "NoteRendererLike",
    "PreparedNoteFrame",
    "PreparedNoteLayerFrame",
    "create_note_layer",
]
