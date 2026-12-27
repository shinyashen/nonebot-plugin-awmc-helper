"""落雪 ``chart/sweep/effects.ts`` 的完整 autoplay effect sweep。"""

from __future__ import annotations

import math
from typing import Any
from dataclasses import dataclass
from collections.abc import Sequence

from .play_chart import PlayScore, PlayObject, step_frames
from .play_effects import (
    EFFECT_DEPTH,
    EFFECT_DRAWS,
    GROUP_CAPACITY,
    EFFECT_END_EVICTED,
    EFFECT_END_NATURAL,
    EFFECT_END_STOPPED,
    EFFECT_LIFE_FRAMES,
    CHARA_LOCAL_RESOURCE,
    CHARA_GLOBAL_RESOURCES,
    CHARA_GLOBAL_RESOURCES_MIRROR,
    EffectEmit,
    _EmitItem,
    _EmitJudge,
    slide_keep_path,
    live_effect_requests,
    advance_effect_random,
    create_effect_admission,
)
from .lxchu_lifecycle import LxchuLifecycle

NEVER = 0x7FFFFFFF


@dataclass(frozen=True, slots=True)
class SweepEffectInstances:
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
class SweepEffectConsumption:
    instance: tuple[int, ...]
    entry: tuple[int, ...]
    step: tuple[int, ...]
    low: tuple[int, ...]
    high: tuple[int, ...]
    crt: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class SweepEffectMoves:
    instance: tuple[int, ...]
    step: tuple[int, ...]
    x: tuple[float, ...]
    y: tuple[float, ...]
    z: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class EffectSweepResult:
    possible_resources: tuple[int, ...]
    instances: SweepEffectInstances
    consumption: SweepEffectConsumption
    moves: SweepEffectMoves
    events: tuple[dict[str, Any], ...]


def _collect_requests(
    play_score: PlayScore,
    runs: Sequence[Any],
    steps: int,
) -> list[EffectEmit]:
    items: list[tuple[tuple[int, int, int, int], _EmitItem]] = []
    for run in runs:
        object_ = run.object
        if object_.spawn < steps and object_.class_name in {
            "SlideNote",
            "FlickNote",
        }:
            items.append(
                (
                    (object_.spawn, 2, object_.order, 0),
                    _EmitItem(object=object_, step=object_.spawn),
                )
            )
        secondary = object_.slot == 9
        judges = list(run.judges)
        part = 0
        tick = 0
        element = 0
        for sequence, judgment in enumerate(judges):
            judge_step = int(judgment.step)
            if judge_step >= steps:
                continue
            phase = int(getattr(judgment, "phase", 0))
            judge_phase = int(getattr(judgment, "judge_phase", 0))
            is_element = bool(getattr(judgment, "element", False))
            items.append(
                (
                    (judge_step, phase, object_.order, sequence),
                    _EmitItem(
                        object=object_,
                        step=judge_step,
                        judge=_EmitJudge(
                            step=judge_step,
                            phase=phase,
                            result=4,
                            judge_phase=judge_phase,
                            part=2 if secondary else 1,
                            element=is_element,
                        ),
                        seq=sequence,
                        part=part,
                        tick=tick,
                        element=element,
                    ),
                )
            )
            if judge_phase > 0 or is_element:
                part += 1
            if is_element:
                element += 1
            elif judge_phase > 0:
                tick += 1
    items.sort(key=lambda pair: pair[0])
    emitted: list[EffectEmit] = []
    emit = live_effect_requests(play_score, emitted.append)
    for _key, item in items:
        emit(item, True)
    return emitted


def _mode_steps(lifecycle: LxchuLifecycle) -> tuple[dict[int, int], dict[int, int]]:
    begun: dict[int, int] = {}
    ended: dict[int, int] = {}
    for event in lifecycle.score.slide_events:
        step = math.floor(event.time_seconds * 120.0 + 0.5)
        if event.mode == 1 and event.note not in begun:
            begun[event.note] = step
        if event.mode == 3 and event.note not in ended:
            ended[event.note] = step
    return begun, ended


def _player_rank() -> dict[int, int]:
    from ....render.chunithm_chart_video.effects_runtime import PLAYER_ORDER

    return {resource: index for index, resource in enumerate(PLAYER_ORDER)}


def sweep_autoplay_effects(
    play_score: PlayScore,
    lifecycle: LxchuLifecycle,
    objects: Sequence[PlayObject],
    runs: Sequence[Any],
    steps: int,
) -> EffectSweepResult:
    requests = _collect_requests(play_score, runs, steps)
    possible: dict[int, None] = {}
    for request in requests:
        possible[request.resource] = None
    for run in runs:
        object_ = run.object
        record = play_score.records[int(object_.record)]
        if object_.class_name == "CharaTapNote" or (
            object_.class_name in {"HoldNote", "SlideNote"} and record.flag_8c != 0
        ):
            direction = record.chr_direction
            if 0 <= direction < len(CHARA_GLOBAL_RESOURCES):
                resources = (
                    CHARA_GLOBAL_RESOURCES_MIRROR
                    if play_score.mirror
                    else CHARA_GLOBAL_RESOURCES
                )
                possible[resources[direction]] = None
                possible[CHARA_LOCAL_RESOURCE] = None

    begun, ended = _mode_steps(lifecycle)
    removal: dict[int, int] = {}
    for run in runs:
        object_ = run.object
        if object_.class_name == "SlideNote":
            removal[int(object_.record)] = int(run.removal)

    admit = create_effect_admission()
    horizon = steps + 400
    accepted: list[EffectEmit] = []
    end = [horizon] * len(requests)
    reason = [EFFECT_END_STOPPED] * len(requests)
    dead = [False] * len(requests)
    release_at: dict[int, list[tuple[int, int]]] = {}
    queues: list[list[int]] = [[] for _ in GROUP_CAPACITY]
    heads = [0] * len(GROUP_CAPACITY)
    live = [0] * len(GROUP_CAPACITY)

    def schedule(instance: int, step: int, why: int) -> None:
        if step <= horizon:
            release_at.setdefault(step, []).append((instance, why))

    def release(instance: int, step: int, why: int) -> None:
        if dead[instance]:
            return
        dead[instance] = True
        end[instance] = step
        reason[instance] = why
        live[accepted[instance].group] -= 1

    next_request = 0
    for step in range(horizon + 1):
        while next_request < len(requests) and requests[next_request].step == step:
            request = requests[next_request]
            next_request += 1
            group = request.group
            if not admit(group, step):
                continue
            instance = len(accepted)
            accepted.append(request)
            if live[group] >= GROUP_CAPACITY[group]:
                queue = queues[group]
                while heads[group] < len(queue) and dead[queue[heads[group]]]:
                    heads[group] += 1
                release(queue[heads[group]], step, EFFECT_END_EVICTED)
                heads[group] += 1
            queues[group].append(instance)
            live[group] += 1
            life = EFFECT_LIFE_FRAMES.get(request.resource)
            if life is None:
                raise ValueError(f"Effect resource {request.resource} has no life")
            if life >= 0:
                schedule(
                    instance,
                    step + int(2 * life) + 1,
                    EFFECT_END_NATURAL,
                )
            else:
                schedule(
                    instance,
                    ended.get(
                        request.note,
                        removal.get(request.note, horizon),
                    ),
                    EFFECT_END_STOPPED,
                )
        for instance, why in release_at.get(step, ()):
            release(instance, step, why)
    for instance in range(len(accepted)):
        if not dead[instance]:
            end[instance] = horizon

    created = [request.step for request in accepted]
    resource = [request.resource for request in accepted]
    start = list(created)
    for instance, request in enumerate(accepted):
        if request.resource == 44:
            first = begun.get(request.note)
            start[instance] = -1 if first is None else first + 2

    plan: list[tuple[int, int, int, int]] = []
    player_rank = _player_rank()
    for instance, request in enumerate(accepted):
        base = start[instance]
        if base < 0:
            continue
        draws = EFFECT_DRAWS.get(request.resource)
        if draws is None:
            raise ValueError(f"Effect resource {request.resource} has no draws")
        player = player_rank.get(request.resource)
        if player is None:
            raise ValueError(f"Effect resource {request.resource} has no player layer")
        for entry, (dt, effect, particle) in enumerate(draws):
            birth_step = base + dt
            if (
                (not effect and not particle)
                or birth_step >= steps
                or end[instance] <= birth_step
            ):
                continue
            plan.append((birth_step, player, instance, entry))
    plan.sort()

    consumption_instance: list[int] = []
    consumption_entry: list[int] = []
    consumption_step: list[int] = []
    consumption_low: list[int] = []
    consumption_high: list[int] = []
    consumption_crt: list[int] = []
    stream_steps: list[int] = []
    stream_after: list[tuple[int, int, int]] = []
    random = {"low": 1, "high": 0, "crt": 1}
    last_step = -1
    for birth_step, _player, instance, entry in plan:
        if birth_step != last_step:
            if last_step >= 0:
                stream_steps.append(last_step)
                stream_after.append((random["low"], random["high"], random["crt"]))
            last_step = birth_step
        consumption_instance.append(instance)
        consumption_entry.append(entry)
        consumption_step.append(birth_step)
        consumption_low.append(random["low"])
        consumption_high.append(random["high"])
        consumption_crt.append(random["crt"])
        draws = EFFECT_DRAWS[resource[instance]][entry]
        advance_effect_random(random, draws[1], draws[2])
    if last_step >= 0:
        stream_steps.append(last_step)
        stream_after.append((random["low"], random["high"], random["crt"]))

    reveal = [
        created[index]
        if request.resource != 44
        else NEVER
        if start[index] < 0
        else start[index] - 1
        for index, request in enumerate(accepted)
    ]
    paths: dict[int, Any] = {}
    move_keys: list[tuple[int, int]] = []
    move_x: list[float] = []
    for instance, request in enumerate(accepted):
        if request.resource != 44 or start[instance] < 0:
            continue
        path = paths.get(request.note)
        if path is None:
            path = slide_keep_path(play_score, request.note)
            paths[request.note] = path
        last = min(end[instance], steps)
        for step in range(reveal[instance], last):
            move_keys.append((step, instance))
            move_x.append(path(step_frames(step)))
    order = sorted(range(len(move_keys)), key=lambda index: move_keys[index])
    moves_instance = tuple(move_keys[index][1] for index in order)
    moves_step = tuple(move_keys[index][0] for index in order)
    moves_x = tuple(move_x[index] for index in order)
    moves_y = tuple(0.0 for _ in order)
    moves_z = tuple(EFFECT_DEPTH for _ in order)

    events: list[dict[str, Any]] = []
    cursor = 0
    before_low = 1
    before_high = 0
    before_crt = 1
    for instance, request in enumerate(accepted):
        step = created[instance]
        while cursor < len(stream_steps) and stream_steps[cursor] < step:
            before_low, before_high, before_crt = stream_after[cursor]
            cursor += 1
        events.append(
            {
                "time": step / 120.0,
                "resource": request.resource,
                "note": request.note,
                "lane": request.lane,
                "width": request.width,
                "rngLow": before_low,
                "rngHigh": before_high,
                "crt": before_crt,
            }
        )
    return EffectSweepResult(
        possible_resources=tuple(possible),
        instances=SweepEffectInstances(
            resource=tuple(resource),
            group=tuple(request.group for request in accepted),
            created=tuple(created),
            start=tuple(start),
            end=tuple(end[: len(accepted)]),
            end_reason=tuple(reason[: len(accepted)]),
            display_state=tuple(request.display_state for request in accepted),
            animation=tuple(request.animation for request in accepted),
            flags=tuple(1 if request.flags else 0 for request in accepted),
            scale_x=tuple(request.scale_x for request in accepted),
            scale_y=tuple(1.0 for _ in accepted),
            scale_z=tuple(1.0 for _ in accepted),
            reveal=tuple(reveal),
            pos_x=tuple(request.x for request in accepted),
            pos_y=tuple(request.y for request in accepted),
            pos_z=tuple(request.z for request in accepted),
            kind=tuple(request.kind for request in accepted),
        ),
        consumption=SweepEffectConsumption(
            instance=tuple(consumption_instance),
            entry=tuple(consumption_entry),
            step=tuple(consumption_step),
            low=tuple(consumption_low),
            high=tuple(consumption_high),
            crt=tuple(consumption_crt),
        ),
        moves=SweepEffectMoves(
            instance=moves_instance,
            step=moves_step,
            x=moves_x,
            y=moves_y,
            z=moves_z,
        ),
        events=tuple(events),
    )


__all__ = [
    "EffectSweepResult",
    "SweepEffectConsumption",
    "SweepEffectInstances",
    "SweepEffectMoves",
    "sweep_autoplay_effects",
]
