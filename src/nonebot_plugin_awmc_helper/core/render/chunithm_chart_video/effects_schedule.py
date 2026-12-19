"""effect request admission、capacity、eviction 与寿命。

对应上游 ``chart/sweep/effects.ts`` 的请求后段。谱面对象到 ``EffectRequest``
的映射属于 sweep 接线层；本模块不猜测 note class 到 resource id 的对应关系。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .effects_math import f32
from .effects_runtime import (
    EffectMove,
    EffectCreation,
    EffectInstanceSpec,
)

STEP_HZ = 120
TAIL_SECONDS = 2.0
GROUP_CAPACITY: tuple[int, ...] = (24, 24, 24, 32, 16, 16, 16, 4, 48, 4)
GROUP_INTERVAL_FRAMES: tuple[int, ...] = (0, 0, 0, 0, 0, 0, 0, 5, 0, 5)
_INTERVAL_MS = tuple(
    int(f32(f32(f32(1000 / STEP_HZ) * frames) + 0.5))
    for frames in GROUP_INTERVAL_FRAMES
)

END_NATURAL = 0
END_EVICTED = 1
END_STOPPED = 2
_NEVER = 0x7FFF_FFFF

EFFECT_LIFE_FRAMES: dict[int, float] = {
    **dict.fromkeys((*range(2, 9), *range(14, 22)), 30.0),
    22: 40.0,
    **dict.fromkeys(range(23, 43), 60.0),
    44: -1.0,
    45: 45.0,
    48: 25.0,
    60: 45.0,
}


def chart_steps(end_ms: float) -> int:
    """上游 ``nativeChart.ts::chartSteps`` 的 120 Hz 总步数。"""
    if not math.isfinite(end_ms) or end_ms < 0:
        raise ValueError("effect chart end_ms 必须是非负有限数")
    # JavaScript Math.round 对 .5 向正无穷，Python round 是 banker's rounding。
    return math.floor((end_ms / 1000.0 + TAIL_SECONDS) * STEP_HZ + 0.5)


@dataclass(frozen=True, slots=True)
class EffectRequest:
    """已按 note/judgment 生成的一条 effect row。"""

    step: int
    phase: int
    order: int
    sequence: int
    group: int
    resource_id: int
    animation: int = 100
    display_state: int = 0
    position: tuple[float, float, float] = (0.0, 0.0, -65.0)
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)
    mirror: bool = False
    active_step: int | None = None
    stop_step: int | None = None
    moves: tuple[EffectMove, ...] = ()


@dataclass(frozen=True, slots=True)
class EffectSchedule:
    specs: tuple[EffectInstanceSpec, ...]
    possible_resources: tuple[int, ...]


def effect_sweep(
    requests: list[EffectRequest] | tuple[EffectRequest, ...],
    steps: int,
) -> EffectSchedule:
    """严格执行 capacity、admission、eviction 与 stopped/natural end。"""
    if steps < 0:
        raise ValueError("steps 不能为负")
    ordered = sorted(
        requests,
        key=lambda item: (
            item.step,
            item.phase,
            item.order,
            item.sequence,
        ),
    )
    emitted = [0] * len(GROUP_CAPACITY)
    next_time = [0.0] * len(GROUP_CAPACITY)
    queues: list[list[int]] = [[] for _ in GROUP_CAPACITY]
    heads = [0] * len(GROUP_CAPACITY)
    live = [0] * len(GROUP_CAPACITY)
    accepted: list[EffectRequest] = []
    endings: list[tuple[int, int]] = []
    horizon = steps + 400
    release: dict[int, list[tuple[int, int]]] = {}
    dead: list[bool] = []

    def schedule_release(instance: int, step: int, reason: int) -> None:
        if step <= horizon:
            release.setdefault(step, []).append((instance, reason))

    def release_instance(instance: int, step: int, reason: int) -> None:
        if dead[instance]:
            return
        dead[instance] = True
        endings[instance] = (step, reason)
        live[accepted[instance].group] -= 1

    request_index = 0
    previous_step: int | None = None
    for step in range(horizon + 1):
        if previous_step != step:
            emitted = [0] * len(GROUP_CAPACITY)
            previous_step = step
        while request_index < len(ordered) and ordered[request_index].step == step:
            request_item = ordered[request_index]
            request_index += 1
            group = request_item.group
            if not 0 <= group < len(GROUP_CAPACITY):
                raise ValueError(f"effect group {group} 越界")
            if emitted[group] >= GROUP_CAPACITY[group]:
                continue
            if _INTERVAL_MS[group]:
                now = (step * 1000) // STEP_HZ
                if now < next_time[group]:
                    continue
                next_time[group] = now + _INTERVAL_MS[group]
            emitted[group] += 1
            instance = len(accepted)
            accepted.append(request_item)
            endings.append((horizon, END_STOPPED))
            dead.append(False)
            if live[group] >= GROUP_CAPACITY[group]:
                queue = queues[group]
                while heads[group] < len(queue) and dead[queue[heads[group]]]:
                    heads[group] += 1
                release_instance(
                    queue[heads[group]],
                    step,
                    END_EVICTED,
                )
                heads[group] += 1
            queues[group].append(instance)
            live[group] += 1
            try:
                life_frames = EFFECT_LIFE_FRAMES[request_item.resource_id]
            except KeyError as exc:
                raise ValueError(
                    f"Effect resource {request_item.resource_id} has no life"
                ) from exc
            if life_frames >= 0:
                release_step = step + int(2 * life_frames) + 1
                if release_step <= horizon:
                    schedule_release(
                        instance,
                        release_step,
                        END_NATURAL,
                    )
                else:
                    endings[instance] = (horizon, END_NATURAL)
            else:
                schedule_release(
                    instance,
                    request_item.stop_step
                    if request_item.stop_step is not None
                    else horizon,
                    END_STOPPED,
                )
        for instance, reason in release.get(step, ()):
            release_instance(instance, step, reason)

    specs: list[EffectInstanceSpec] = []
    for instance, request_item in enumerate(accepted):
        end, reason = endings[instance]
        active = (
            request_item.active_step
            if request_item.active_step is not None
            else request_item.step
        )
        reveal = active - 1 if request_item.resource_id == 44 else request_item.step
        if reveal < request_item.step:
            reveal = _NEVER
        specs.append(
            EffectInstanceSpec(
                resource_id=request_item.resource_id,
                created_step=request_item.step,
                end_step=end,
                creation=EffectCreation(
                    instance_id=instance + 1,
                    animation=request_item.animation,
                    display_state=request_item.display_state,
                    position=request_item.position,
                    scale=request_item.scale,
                    mirror=request_item.mirror,
                ),
                reveal_step=reveal,
                moves=request_item.moves,
                end_reason=reason,
            )
        )
    return EffectSchedule(
        specs=tuple(specs),
        possible_resources=tuple(sorted({item.resource_id for item in requests})),
    )


__all__ = [
    "EFFECT_LIFE_FRAMES",
    "END_EVICTED",
    "END_NATURAL",
    "END_STOPPED",
    "GROUP_CAPACITY",
    "GROUP_INTERVAL_FRAMES",
    "STEP_HZ",
    "TAIL_SECONDS",
    "EffectRequest",
    "EffectSchedule",
    "chart_steps",
    "effect_sweep",
]
