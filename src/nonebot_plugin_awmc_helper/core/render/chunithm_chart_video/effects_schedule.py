"""effect request admission、capacity、eviction 与寿命。

对应上游 ``chart/sweep/effects.ts`` 的请求后段。谱面对象到 ``EffectRequest``
的映射属于 sweep 接线层；本模块不猜测 note class 到 resource id 的对应关系。
"""

from __future__ import annotations

import math
from typing import Any
from dataclasses import replace, dataclass
from collections.abc import Mapping, Callable, Sequence

from .effects_math import f32
from .effects_runtime import (
    EffectMove,
    EffectPacket,
    EffectRuntime,
    EffectCreation,
    EffectConsumption,
    EffectInstanceSpec,
    effect_player_rank,
    _ScheduleSimulation,
    effect_player_layer,
)
from .effects_animation import EffectStreams, advance_effect_random

STEP_HZ = 120
TAIL_SECONDS = 2.0
GROUP_CAPACITY: tuple[int, ...] = (24, 24, 24, 32, 16, 16, 16, 4, 48, 4)
GROUP_INTERVAL_FRAMES: tuple[int, ...] = (0, 0, 0, 0, 0, 0, 0, 5, 0, 5)
_INTERVAL_MS = tuple(
    int(f32(f32(f32(1000 / STEP_HZ) * frames) + 0.5))
    for frames in GROUP_INTERVAL_FRAMES
)

_SECTION_DRAWS = ((0, 4, 0), (0, 4, 0))
_AIR_BOMB_DRAWS = (
    (1, 0, 3),
    (1, 0, 3),
    (1, 4, 0),
    (1, 4, 0),
    (7, 0, 3),
)
_EFFECT_DRAWS: dict[int, tuple[tuple[int, int, int], ...]] = {
    **dict.fromkeys((2, 3, 4, 5, 6, 7, 8), _SECTION_DRAWS),
    14: ((1, 8, 0),) * 6,
    15: ((1, 8, 0),) * 6,
    16: ((1, 8, 0),),
    17: ((1, 8, 0),) * 3,
    18: ((1, 8, 0),) * 3,
    19: ((1, 8, 0),) * 6,
    20: ((1, 8, 0),) * 6,
    21: ((1, 8, 0),) * 6,
    22: ((0, 4, 0),) * 6 + ((1, 4, 0),) * 6,
    23: ((1, 0, 3),),
    24: ((1, 4, 0),),
    25: ((1, 4, 0),),
    26: ((1, 4, 0),) * 2,
    27: (),
    28: ((1, 4, 0),),
    **dict.fromkeys(range(29, 43), _AIR_BOMB_DRAWS),
    44: ((0, 4, 0), (0, 5, 0), (0, 4, 0)),
    45: ((1, 0, 3),) * 5,
    48: ((0, 4, 0),),
    60: (
        (1, 21, 0),
        (1, 21, 0),
        (1, 4, 0),
        (1, 0, 3),
        (1, 0, 3),
        (1, 5, 0),
    ),
}


def _advance_consumption(
    streams: EffectStreams,
    effect_draws: int,
    particle_draws: int,
) -> None:
    for _ in range(effect_draws):
        advance_effect_random(streams)
    crt = streams.crt & 0xFFFFFFFF
    for _ in range(particle_draws):
        crt = (crt * 0x343FD + 0x269EC3) & 0xFFFFFFFF
    streams.crt = crt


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


@dataclass(slots=True)
class EffectSchedulerOptions:
    """实时 effect scheduler 的资源、实例与相机输入。"""

    resources: Mapping[int, Any] | Sequence[Any]
    specs: Sequence[EffectInstanceSpec]
    camera: Any | None = None
    maximum_particles: int = 10_000
    layer_parameters: Mapping[int, int | None] | None = None
    delta: float = 0.5
    scene_mask: int = 1
    judge_position_offset: float = 0.0
    critical_display_row: int = 0


class EffectScheduler:
    """实时 effect 生命周期调度器；模拟继续由 :class:`EffectRuntime` 执行。"""

    def __init__(self, options: EffectSchedulerOptions) -> None:
        if (
            type(options.delta) is bool
            or not isinstance(options.delta, (int, float))
            or not math.isfinite(options.delta)
        ):
            raise ValueError("EffectScheduler delta 必须是有限数")
        if not math.isfinite(options.judge_position_offset):
            raise ValueError("Effect judge position must be finite")
        if (
            type(options.critical_display_row) is not int
            or not 0 <= options.critical_display_row <= 3
        ):
            raise ValueError("Invalid critical display option")
        if type(options.scene_mask) is not int or options.scene_mask < 0:
            raise ValueError("effect sceneMask 必须是非负整数")
        resources = (
            {
                index: resource
                for index, resource in enumerate(options.resources)
                if resource is not None
            }
            if not isinstance(options.resources, Mapping)
            else dict(options.resources)
        )
        layer_parameters: dict[int, int | None]
        if isinstance(options.layer_parameters, Mapping):
            layer_parameters = {
                int(resource_id): value
                for resource_id, value in options.layer_parameters.items()
            }
        elif options.layer_parameters is not None:
            layer_parameters = dict(enumerate(options.layer_parameters))
        else:
            layer_parameters = {}
        self._resources = resources
        self.specs = tuple(options.specs)
        self._validate_players(self.specs)
        self._judge_position_offset = float(options.judge_position_offset)
        self._critical_display_row = options.critical_display_row
        self.runtime = EffectRuntime(
            resources,
            maximum_particles=options.maximum_particles,
            camera=options.camera,
            layer_parameters=layer_parameters,
            scene_mask=options.scene_mask,
        )
        self._simulation = _ScheduleSimulation(
            self.runtime,
            self.specs,
            delta=float(options.delta),
            activate=self._activate,
            update_spec=self._updated_spec,
        )
        self._has_camera = options.camera is not None
        self._current = -1
        self._span = self._compute_span(self.specs)

    @staticmethod
    def _compute_span(specs: Sequence[EffectInstanceSpec]) -> int:
        span = 1
        for spec in specs:
            if spec.reveal == spec.created_step:
                span = max(span, spec.end_step - spec.created_step)
        return span

    @staticmethod
    def _validate_players(specs: Sequence[EffectInstanceSpec]) -> None:
        for spec in specs:
            try:
                effect_player_layer(spec.resource_id)
            except ValueError as exc:
                raise ValueError(
                    f"Effect resource {spec.resource_id} has no place in the "
                    "update order"
                ) from exc

    def _active(self, step: int) -> tuple[EffectInstanceSpec, ...]:
        return tuple(
            spec for spec in self.specs if spec.created_step <= step < spec.end_step
        )

    def _activate(self, spec: EffectInstanceSpec):
        creation = spec.creation
        display_state = creation.display_state
        if spec.group == 2 and display_state == 0 and self._critical_display_row >= 2:
            display_state = 12
        position = creation.position
        if spec.group == 2:
            position = (
                position[0],
                position[1],
                f32(position[2] + self._judge_position_offset),
            )
        if display_state != creation.display_state or position != creation.position:
            spec = replace(
                spec,
                creation=replace(
                    creation,
                    display_state=display_state,
                    position=position,
                ),
            )
        return self.runtime._create_instance(spec)

    @staticmethod
    def _updated_spec(
        retained: EffectInstanceSpec,
        following: EffectInstanceSpec,
    ) -> EffectInstanceSpec:
        # 上游保留 live tree 的 creation/resource；只替换每步读取的 end/reveal/move。
        return replace(
            retained,
            end_step=following.end_step,
            reveal_step=following.reveal_step,
            moves=following.moves,
            end_reason=following.end_reason,
            consumption=following.consumption,
        )

    @property
    def step(self) -> int:
        return self._current

    @property
    def live_count(self) -> int:
        return len(self._active(self._current))

    @staticmethod
    def _emit_packet(sink: Any, packet: EffectPacket) -> None:
        if sink is None:
            return
        if hasattr(packet, "vertices") or hasattr(packet, "instances"):
            sink.primitive(packet)
        else:
            sink.particle(packet)

    @classmethod
    def _emit(cls, sink: Any, packets: Sequence[EffectPacket]) -> None:
        if sink is None:
            return
        for packet in packets:
            cls._emit_packet(sink, packet)

    def update(
        self,
        specs: Sequence[EffectInstanceSpec],
        camera: Any | None,
        sink_at_step: Callable[[int], Any | None],
    ) -> bool:
        """合并新增/变化实例；活动实例被移除或回退 eviction 时拒绝且不改状态。"""
        next_specs = tuple(specs)
        next_by_id = {spec.creation.instance_id: spec for spec in next_specs}
        if any(instance_id not in next_by_id for instance_id in self._simulation.live):
            return False
        for previous in self.specs:
            instance_id = previous.creation.instance_id
            following = next_by_id.get(instance_id)
            if following is None:
                continue
            if (
                following.end_step < previous.end_step
                and following.end_step <= self._current
                and previous.end_step > self._current - 1
            ):
                return False
        self._validate_players(next_specs)
        if camera is not None:
            self.runtime.camera = camera
            self._has_camera = True

        def packet_sink(step: int):
            target = sink_at_step(step)
            if target is None:
                return None
            return lambda packet: self._emit_packet(target, packet)

        self._simulation.update_specs(
            next_specs,
            self._current,
            packet_sink,
        )
        self.specs = next_specs
        self._span = self._compute_span(self.specs)
        return True

    def advance_to(
        self,
        step: int,
        camera: Any | None,
        sink: Any,
    ) -> None:
        """前进或重建到目标 step，并只把该 step 的 draws 写到 sink。"""
        if camera is not None:
            self.runtime.camera = camera
            self._has_camera = True
        elif not self._has_camera:
            raise ValueError("No camera to advance the effects with")
        self._validate_players(self.specs)
        if step <= self._current or step - self._current > self._span:
            self._simulation.rebuild(step)
        for current in range(self._simulation.step + 1, step + 1):
            stub = sink if current == step else None
            self._simulation._run_step(
                current,
                (
                    (lambda packet, target=stub: self._emit_packet(target, packet))
                    if stub is not None
                    else None
                ),
            )
        self._current = step
        self._simulation.step = step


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

    consumption_by_instance: list[list[EffectConsumption]] = [[] for _ in accepted]
    random_plan: list[tuple[int, int, int, int, int, int]] = []
    for instance, request_item in enumerate(accepted):
        draws = _EFFECT_DRAWS.get(request_item.resource_id)
        if draws is None:
            raise ValueError(f"Effect resource {request_item.resource_id} has no draws")
        base = (
            request_item.active_step
            if request_item.resource_id == 44
            else request_item.step
        )
        if base is None or base < 0:
            continue
        player = effect_player_rank(request_item.resource_id)
        for entry, (dt, effect_draws, particle_draws) in enumerate(draws):
            draw_step = base + dt
            if (
                (effect_draws == 0 and particle_draws == 0)
                or draw_step >= steps
                or endings[instance][0] <= draw_step
            ):
                continue
            random_plan.append(
                (
                    draw_step,
                    player,
                    instance,
                    entry,
                    effect_draws,
                    particle_draws,
                )
            )
    random_plan.sort()
    random = EffectStreams(1, 0, 1)
    for (
        draw_step,
        _player,
        instance,
        entry,
        effect_draws,
        particle_draws,
    ) in random_plan:
        consumption_by_instance[instance].append(
            EffectConsumption(
                entry=entry,
                step=draw_step,
                low=random.low,
                high=random.high,
                crt=random.crt,
            )
        )
        _advance_consumption(random, effect_draws, particle_draws)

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
                consumption=tuple(consumption_by_instance[instance]),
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
    "EffectScheduler",
    "EffectSchedulerOptions",
    "chart_steps",
    "create_effect_scheduler",
    "effect_sweep",
]


def create_effect_scheduler(
    options: EffectSchedulerOptions | Mapping[str, Any],
) -> EffectScheduler:
    """创建实时 scheduler；对外行为与 ``effects/schedule.ts`` 对齐。"""
    if isinstance(options, Mapping):
        normalized = EffectSchedulerOptions(
            resources=options["resources"],
            specs=options.get("specs", options.get("instances", ())),
            camera=options.get("camera"),
            maximum_particles=int(
                options.get(
                    "maximum_particles",
                    options.get("maximumParticles", 10_000),
                )
            ),
            layer_parameters=options.get(
                "layer_parameters",
                options.get("layerParameters"),
            ),
            delta=float(options.get("delta", 0.5)),
            scene_mask=int(options.get("scene_mask", options.get("sceneMask", 1))),
            judge_position_offset=float(
                options.get(
                    "judge_position_offset",
                    options.get("judgePositionOffset", 0.0),
                )
            ),
            critical_display_row=int(
                options.get(
                    "critical_display_row",
                    options.get("criticalDisplayRow", 0),
                )
            ),
        )
    else:
        normalized = options
    return EffectScheduler(normalized)
