"""落雪 ``chart/worker/computeChart.ts`` 的 Python worker 请求处理器。"""

from __future__ import annotations

import re
import math
from typing import Any
from dataclasses import replace, dataclass
from collections.abc import Mapping

from .chart_bake import BakeRecord, BakeContext, bake_events
from .chart_load import (
    ChartReply,
    ChartAnswer,
    ChartReplyError,
)
from .lxchu_bind import spawn_steps
from .play_chart import adapt_play_score, play_note_objects
from .parse_chart import parse_chart
from .judge_timing import JUDGE_TIMING_SIZE, JudgeTimingConfig
from .lxchu_events import LxchuScore
from .lxchu_lifecycle import (
    LxchuJudgePart,
    LxchuLifecycle,
    LxchuRenderSettings,
)
from .judge_timing_config import compile_judge_timing_ini

MAX_BIND_DIFFICULTY = 3
DEFAULT_SPEED_ROW = 0
_SHIFT_JIS_SECTION = re.compile(r"^\s*\[[A-Z][A-Z.]+\]")
_STEP_SECONDS = 1.0 / 120.0


@dataclass(frozen=True, slots=True)
class WorkerJudge:
    step: int
    phase: int = 0
    result: int = 4
    judge_phase: int = 0
    part: int = 1
    element: bool = False


@dataclass(slots=True)
class WorkerRun:
    object: Any
    removal: int
    judges: list[WorkerJudge]


@dataclass(frozen=True, slots=True)
class WorkerLifetimes:
    records: tuple[int, ...]
    spawns: tuple[int, ...]
    removals: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class WorkerMotion:
    speed_row: int
    tracks: Any = None

    @property
    def speedRow(self) -> int:
        return self.speed_row


@dataclass(frozen=True, slots=True)
class WorkerEffectInstances:
    ids: tuple[int, ...]
    resource: tuple[int, ...]
    group: tuple[int, ...]
    created: tuple[int, ...]
    start: tuple[int, ...]
    end: tuple[int, ...]
    end_reason: tuple[int, ...]
    display_state: tuple[int, ...]
    animation: tuple[int, ...]
    flags: tuple[int, ...]
    scale_x: tuple[float, ...]
    scale_y: tuple[float, ...]
    scale_z: tuple[float, ...]
    reveal: tuple[int, ...]
    pos_x: tuple[float, ...]
    pos_y: tuple[float, ...]
    pos_z: tuple[float, ...]
    kind: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class WorkerEffectConsumption:
    instance: tuple[int, ...]
    entry: tuple[int, ...]
    step: tuple[int, ...]
    low: tuple[int, ...]
    high: tuple[int, ...]
    crt: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class WorkerEffectMoves:
    paths: tuple[Any, ...]
    instance: tuple[int, ...] = ()
    step: tuple[int, ...] = ()
    x: tuple[float, ...] = ()
    y: tuple[float, ...] = ()
    z: tuple[float, ...] = ()


@dataclass(frozen=True, slots=True)
class WorkerChartEffects:
    possible_resources: tuple[int, ...]
    instances: WorkerEffectInstances
    consumption: WorkerEffectConsumption
    moves: WorkerEffectMoves
    sequence: object
    keyBeams: Any = None

    @property
    def possibleResources(self) -> tuple[int, ...]:
        return self.possible_resources


@dataclass(frozen=True, slots=True)
class WorkerLivePlayback:
    timeline: Any
    runs: tuple[WorkerRun, ...]


@dataclass(frozen=True, slots=True)
class WorkerMirrored:
    score: Any
    effects: WorkerChartEffects


@dataclass(frozen=True, slots=True)
class WorkerLoaded:
    timeline: Any
    score: Any
    motion: WorkerMotion
    lifetimes: WorkerLifetimes
    effects: WorkerChartEffects
    livePlayback: WorkerLivePlayback
    mirrored: WorkerMirrored | None = None


@dataclass(frozen=True, slots=True)
class _BoundRequest:
    source: LxchuScore
    difficulty: int
    mirror: bool
    config: bytes
    music_id: int
    include_mirror: bool
    mirrored_source: LxchuScore | None


def _get(value: Any, *names: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
        return default
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _speed_for_row(row: int) -> float:
    from ....render.chunithm_chart_video.notes_tables import SPEED_ROWS

    if type(row) is not int or row < 0 or row >= len(SPEED_ROWS):
        raise ValueError("Chart speed row is outside the speed table")
    return float(SPEED_ROWS[row])


def _config_bytes(config: Any) -> bytes:
    raw = bytes(config.data if isinstance(config, JudgeTimingConfig) else config)
    if len(raw) == JUDGE_TIMING_SIZE:
        return raw
    text = raw.decode("shift_jis", errors="replace")
    if _SHIFT_JIS_SECTION.match(text):
        return compile_judge_timing_ini(raw)
    raise ValueError("Unsupported judge configuration format")


def _parse_request(request: Any) -> _BoundRequest:
    chart_bytes = _get(request, "bytes")
    config_value = _get(request, "config")
    if chart_bytes is None or config_value is None:
        raise ValueError("No chart has been sent to this worker")
    difficulty = int(_get(request, "difficulty", default=0))
    bound_difficulty = min(difficulty, MAX_BIND_DIFFICULTY)
    mirror = bool(_get(request, "mirror", default=False))
    config = _config_bytes(config_value)
    source = parse_chart(
        bytes(chart_bytes),
        difficulty=bound_difficulty,
        mirror=mirror,
    )
    mirrored_source = (
        parse_chart(
            bytes(chart_bytes),
            difficulty=bound_difficulty,
            mirror=not mirror,
        )
        if bool(_get(request, "includeMirror", "include_mirror", default=False))
        else None
    )
    return _BoundRequest(
        source=source,
        difficulty=bound_difficulty,
        mirror=mirror,
        config=config,
        music_id=int(_get(request, "musicId", "music_id", default=0)),
        include_mirror=bool(
            _get(request, "includeMirror", "include_mirror", default=False)
        ),
        mirrored_source=mirrored_source,
    )


def _lifecycle(
    source: LxchuScore,
    bound: _BoundRequest,
    speed_row: int,
    judge_timing_row: int | None,
) -> LxchuLifecycle:
    try:
        config = JudgeTimingConfig.from_bytes(bound.config)
    except Exception as exc:
        raise ValueError(str(exc)) from exc
    # lifecycleContext 默认 20；只有显式传入时才覆盖。
    row = 20 if judge_timing_row is None else judge_timing_row
    settings = LxchuRenderSettings(
        speed_row=speed_row,
        speed=_speed_for_row(speed_row),
        difficulty=bound.difficulty,
        judge_timing_row=int(row),
        judge_config=config,
    )
    return LxchuLifecycle(source, settings)


def _judge_events(
    lifecycle: LxchuLifecycle,
) -> list[dict[str, Any]]:
    return [
        {
            "kind": "judge",
            "time": judgment.step * _STEP_SECONDS,
            "note": judgment.note_index,
            "result": 4,
            "phase": int(judgment.phase),
            "part": int(judgment.part),
        }
        for judgment in lifecycle.judgments
    ]


def _cue_events(lifecycle: LxchuLifecycle, difficulty: int) -> list[dict[str, Any]]:
    from ....render.chunithm_chart_video.sfx_schedule import (
        build_cue_timeline,
    )

    timeline = build_cue_timeline(
        lifecycle.score,
        lifecycle,
        difficulty=difficulty,
    )
    events: list[dict[str, Any]] = []
    for row in timeline.rows:
        events.append(
            {
                "kind": "cue",
                "time": row.step * _STEP_SECONDS,
                "cue": row.cue,
                "channel": row.channel,
                "gain": row.gain,
            }
        )
    for stop in timeline.stops:
        events.append(
            {
                "kind": "cuestop",
                "time": stop.step * _STEP_SECONDS,
                "row": stop.row,
                "reason": stop.reason,
            }
        )
    return events


def _lifecycle_events(lifecycle: LxchuLifecycle) -> list[dict[str, Any]]:
    events = _judge_events(lifecycle)
    for event in lifecycle.score.air_model_events:
        events.append(
            {
                "kind": "airmodel",
                "time": event.time_seconds,
                "note": event.note,
                "part": event.part,
                "shown": 1 if event.shown else 0,
            }
        )
    for event in lifecycle.score.band_events:
        events.append(
            {
                "kind": "band",
                "time": event.time_seconds,
                "note": event.note,
                "state": event.state,
            }
        )
    for event in lifecycle.score.slide_events:
        events.append(
            {
                "kind": "slide",
                "time": event.time_seconds,
                "note": event.note,
                "mode": event.mode,
            }
        )
    for event in lifecycle.score.air_band_events:
        events.append(
            {
                "kind": "airband",
                "time": event.time_seconds,
                "note": event.note,
                "mode": event.mode,
            }
        )
    return events


def _runs(
    play_score: Any,
    lifecycle: LxchuLifecycle,
    objects: tuple[Any, ...],
) -> tuple[WorkerRun, ...]:
    runs: list[WorkerRun] = []
    for object_ in objects:
        record = int(_get(object_, "record"))
        secondary = int(_get(object_, "slot")) == 9
        judges = [
            WorkerJudge(
                step=judgment.step,
                phase=0,
                result=4,
                judge_phase=int(judgment.phase),
                part=2 if secondary else 1,
                element=judgment.element,
            )
            for judgment in lifecycle.judgments
            if judgment.note_index == record
            and (
                judgment.part is LxchuJudgePart.SECONDARY
                if secondary
                else judgment.part is LxchuJudgePart.PRIMARY
            )
        ]
        removal = lifecycle.timed[record].remove_step
        runs.append(
            WorkerRun(
                object=object_,
                removal=removal,
                judges=judges,
            )
        )
    return tuple(runs)


def _effects(
    play_score: Any,
    lifecycle: LxchuLifecycle,
) -> WorkerChartEffects:
    from ....render.chunithm_chart_video.effect_requests import (
        build_effect_requests,
    )
    from ....render.chunithm_chart_video.effects_schedule import effect_sweep

    plan = build_effect_requests(play_score.source, lifecycle)
    schedule = effect_sweep(plan.requests, play_score.steps)
    specs = schedule.specs
    instances = WorkerEffectInstances(
        ids=tuple(item.creation.instance_id for item in specs),
        resource=tuple(item.resource_id for item in specs),
        group=tuple(0 for _ in specs),
        created=tuple(item.created_step for item in specs),
        start=tuple(
            item.reveal if item.resource_id != 44 else item.created_step + 2
            for item in specs
        ),
        end=tuple(item.end_step for item in specs),
        end_reason=tuple(item.end_reason for item in specs),
        display_state=tuple(item.creation.display_state for item in specs),
        animation=tuple(item.creation.animation for item in specs),
        flags=tuple(int(item.creation.mirror) for item in specs),
        scale_x=tuple(item.creation.scale[0] for item in specs),
        scale_y=tuple(item.creation.scale[1] for item in specs),
        scale_z=tuple(item.creation.scale[2] for item in specs),
        reveal=tuple(item.reveal for item in specs),
        pos_x=tuple(item.creation.position[0] for item in specs),
        pos_y=tuple(item.creation.position[1] for item in specs),
        pos_z=tuple(item.creation.position[2] for item in specs),
        kind=tuple(255 for _ in specs),
    )
    consumptions = [
        (index, entry, spec.created_step)
        for index, spec in enumerate(specs)
        for entry in range(max(1, len(_effect_draws(spec.resource_id))))
    ]
    consumption = WorkerEffectConsumption(
        instance=tuple(item[0] for item in consumptions),
        entry=tuple(item[1] for item in consumptions),
        step=tuple(item[2] for item in consumptions),
        low=tuple(1 for _ in consumptions),
        high=tuple(0 for _ in consumptions),
        crt=tuple(1 for _ in consumptions),
    )
    return WorkerChartEffects(
        possible_resources=schedule.possible_resources,
        instances=instances,
        consumption=consumption,
        moves=WorkerEffectMoves(
            paths=tuple(None for _ in specs),
        ),
        sequence=object(),
        keyBeams=None,
    )


def _effect_draws(resource: int) -> tuple[tuple[int, int, int], ...]:
    from .play_effects import EFFECT_DRAWS

    return EFFECT_DRAWS.get(resource, ())


def _effect_events(effects: WorkerChartEffects) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for index, resource in enumerate(effects.instances.resource):
        created = effects.instances.created[index]
        events.append(
            {
                "kind": "effect",
                "time": created * _STEP_SECONDS,
                "resource": resource,
                "note": 0xFFFFFFFF,
                "lane": 0,
                "width": 0,
                "rngLow": 1,
                "rngHigh": 0,
                "crt": 1,
            }
        )
    return events


def _measure_times(lifecycle: LxchuLifecycle) -> tuple[float, ...]:
    last_tick = 0
    for note in lifecycle.score.notes:
        last_tick = max(
            last_tick,
            note.start_tick,
            note.end_tick,
            note.body_end_tick or note.end_tick,
        )
    last_measure = math.ceil(last_tick / 384)
    return tuple(
        lifecycle.score.timeline.ms_at_tick(measure * 384)
        for measure in range(last_measure + 2)
    )


def _build_loaded(
    bound: _BoundRequest,
    *,
    include_score: bool,
    speed_row: int,
    judge_timing_row: int | None,
) -> Any:
    lifecycle = _lifecycle(
        bound.source,
        bound,
        speed_row,
        judge_timing_row,
    )
    play_score = adapt_play_score(
        lifecycle.score,
        bound.config,
        difficulty=bound.difficulty,
        judge_timing_row=20 if judge_timing_row is None else judge_timing_row,
        mirror=bound.mirror,
    )
    spawns = spawn_steps(
        lifecycle.score,
        speed=_speed_for_row(speed_row),
        step_count=play_score.steps,
    )
    objects = play_note_objects(play_score, spawns)
    runs = _runs(play_score, lifecycle, objects)
    effects = _effects(play_score, lifecycle) if include_score else None
    all_events = [
        *_judge_events(lifecycle),
        *_cue_events(lifecycle, bound.difficulty),
        *(_effect_events(effects) if effects is not None else ()),
    ]
    records = tuple(BakeRecord(type=record.type_code) for record in play_score.records)
    context = BakeContext(
        music_id=bound.music_id,
        default_speed_row=speed_row,
        measure_times_ms=_measure_times(lifecycle),
    )
    timeline = bake_events(records, all_events, context)
    if not include_score:
        return timeline
    live_events = _lifecycle_events(lifecycle)
    live_timeline = bake_events(
        records,
        live_events,
        BakeContext(
            music_id=bound.music_id,
            default_speed_row=speed_row,
        ),
    )
    lifetimes = WorkerLifetimes(
        records=tuple(int(_get(run.object, "record")) for run in runs),
        spawns=tuple(int(_get(run.object, "spawn")) for run in runs),
        removals=tuple(run.removal for run in runs),
    )
    motion_tracks = None
    try:
        from ....render.chunithm_chart_video.motion_tracks import (
            MotionTrackSet,
        )

        motion_tracks = MotionTrackSet.build(
            lifecycle.score,
            lifecycle,
            speed=_speed_for_row(speed_row),
        )
    except (ValueError, KeyError):
        motion_tracks = None
    mirrored = None
    if bound.mirrored_source is not None:
        mirror_bound = replace(
            bound,
            source=bound.mirrored_source,
            mirror=not bound.mirror,
            include_mirror=False,
            mirrored_source=None,
        )
        mirrored_loaded = _build_loaded(
            mirror_bound,
            include_score=True,
            speed_row=speed_row,
            judge_timing_row=judge_timing_row,
        )
        mirrored = WorkerMirrored(
            score=mirrored_loaded.score,
            effects=mirrored_loaded.effects,
        )
    assert effects is not None
    return WorkerLoaded(
        timeline=timeline,
        score=play_score,
        motion=WorkerMotion(speed_row=speed_row, tracks=motion_tracks),
        lifetimes=lifetimes,
        effects=effects,
        livePlayback=WorkerLivePlayback(
            timeline=live_timeline,
            runs=runs,
        ),
        mirrored=mirrored,
    )


def _error_reply(request_id: int, error: BaseException) -> ChartAnswer:
    name = getattr(error, "name", type(error).__name__)
    line = getattr(error, "line", None)
    return ChartAnswer(
        message=ChartReply(
            id=request_id,
            ok=False,
            error=ChartReplyError(
                name=str(name),
                message=str(error),
                line=line if isinstance(line, int) else None,
            ),
        )
    )


def _answer_loaded(
    request: Any,
    bound: _BoundRequest,
) -> ChartAnswer:
    request_id = int(_get(request, "id", default=0))
    include_score = bool(_get(request, "includeScore", "include_score", default=False))
    speed_row = _get(request, "speedRow", "speed_row", default=0)
    if speed_row is None:
        speed_row = 0
    speed_row = int(speed_row)
    judge_timing_row = _get(
        request,
        "judgeTimingRow",
        "judge_timing_row",
        default=None,
    )
    try:
        loaded = _build_loaded(
            bound,
            include_score=include_score,
            speed_row=speed_row,
            judge_timing_row=(
                None if judge_timing_row is None else int(judge_timing_row)
            ),
        )
    except BaseException as exc:
        return _error_reply(request_id, exc)
    if not include_score:
        return ChartAnswer(
            message=ChartReply(
                id=request_id,
                ok=True,
                timeline=loaded,
            )
        )
    assert isinstance(loaded, WorkerLoaded)
    return ChartAnswer(
        message=ChartReply(
            id=request_id,
            ok=True,
            timeline=loaded.timeline,
            score=loaded.score,
            motion=loaded.motion,
            lifetimes=loaded.lifetimes,
            effects=loaded.effects,
            livePlayback=loaded.livePlayback,
            mirrored=loaded.mirrored,
        )
    )


def handle_chart_request(request: Any) -> ChartAnswer:
    """处理一次无状态请求；解析、绑定和 lifecycle 都从头执行。"""
    try:
        bound = _parse_request(request)
    except BaseException as exc:
        return _error_reply(int(_get(request, "id", default=0)), exc)
    return _answer_loaded(request, bound)


def create_chart_handler():
    """创建在无 ``bytes`` 请求间复用已绑定谱面的处理器。"""
    kept: _BoundRequest | None = None

    def handle(request: Any) -> ChartAnswer:
        nonlocal kept
        request_id = int(_get(request, "id", default=0))
        if _get(request, "bytes") is not None:
            try:
                kept = _parse_request(request)
            except BaseException as exc:
                return _error_reply(request_id, exc)
        if kept is None:
            return _error_reply(
                request_id,
                ValueError("No chart has been sent to this worker"),
            )
        return _answer_loaded(request, kept)

    return handle


__all__ = [
    "WorkerChartEffects",
    "WorkerEffectConsumption",
    "WorkerEffectInstances",
    "WorkerEffectMoves",
    "WorkerJudge",
    "WorkerLifetimes",
    "WorkerLivePlayback",
    "WorkerLoaded",
    "WorkerMirrored",
    "WorkerMotion",
    "WorkerRun",
    "create_chart_handler",
    "handle_chart_request",
]
