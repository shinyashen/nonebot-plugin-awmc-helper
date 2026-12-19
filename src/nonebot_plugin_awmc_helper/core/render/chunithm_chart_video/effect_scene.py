"""谱面 effect 请求、admission、AFB playback 与逐帧 packet 的门面。

对应落雪 ``effects/schedule.ts`` 与 ``effects/playback.ts``。本模块不推导 note
资源，也不连接 GL；它把完整谱面的 canonical 请求固化为一次 sweep，再用顺序
playback 推进，避免渲染每一帧时从谱面开头重放。
"""

from __future__ import annotations

import math
from typing import Protocol
from dataclasses import dataclass
from collections.abc import Mapping, Sequence

from .field_camera import FIELD_CAMERA_UP, FIELD_CAMERA_EYE
from .effect_requests import EffectRequestPlan, build_effect_requests
from .effects_decoder import EffectResource
from .effects_runtime import (
    EffectPacket,
    EffectRuntime,
    EffectPlayback,
    effect_player_layer,
)
from .effects_schedule import EffectSchedule, chart_steps, effect_sweep
from .effects_animation import EffectCamera
from .effect_interpolation import EffectInterpolation
from ...games.chunithm.chart_preview.lxchu_events import LxchuScore
from ...games.chunithm.chart_preview.lxchu_lifecycle import LxchuLifecycle

STEPS_PER_SECOND = 120


def step_for_seconds(seconds: float) -> int:
    """逐语义移植上游 ``loop/audioClock.ts::stepForSeconds``。"""
    if not math.isfinite(seconds) or seconds <= 0:
        return 0
    step = math.floor(seconds * STEPS_PER_SECOND)
    if seconds < step / STEPS_PER_SECOND:
        step -= 1
    if seconds >= (step + 1) / STEPS_PER_SECOND:
        step += 1
    return step


class EffectRuntimeProtocol(Protocol):
    """测试可替换的 AFB runtime；生产实现是 ``EffectRuntime``。"""

    def playback(self, specs: Sequence[object]) -> EffectPlayback: ...


@dataclass(frozen=True, slots=True)
class EffectScenePlan:
    """一张谱面的完整 effect 输入，所有 step 都相对于谱面零点。"""

    requests: EffectRequestPlan
    schedule: EffectSchedule
    steps: int


def build_effect_scene_plan(
    score: LxchuScore,
    lifecycle: LxchuLifecycle,
) -> EffectScenePlan:
    """生成整曲 effect 请求与 admission 结果。"""
    end_ms = max((item.end_ms for item in lifecycle.timed), default=0.0)
    steps = chart_steps(end_ms)
    requests = build_effect_requests(score, lifecycle)
    if requests.steps != steps:
        raise RuntimeError("effect request 与 scene horizon 不一致")
    schedule = effect_sweep(requests.requests, steps)
    return EffectScenePlan(requests=requests, schedule=schedule, steps=steps)


class EffectScene:
    """按 120 Hz step 顺序给出 effect draw packet。"""

    def __init__(
        self,
        plan: EffectScenePlan,
        resources: Mapping[int, EffectResource],
        *,
        camera: EffectCamera | None = None,
    ) -> None:
        if plan.requests.unsupported:
            raise ValueError(
                "effect 请求存在未覆盖语义：" + "；".join(plan.requests.unsupported)
            )
        missing = sorted(
            set(plan.requests.possible_resources) - set(resources),
        )
        if missing:
            raise ValueError("effect 资源未全部加载：" + ", ".join(map(str, missing)))
        self.plan = plan
        # 上游 EffectHost 把 scene.readEffectCamera() 交给 scheduler。CP1 只接受
        # 已验证的固定 play camera；不能退回 EffectRuntime 的通用占位相机，否则
        # billboard/camera-facing 的 world matrix 会与落雪不同。
        self.runtime = EffectRuntime(
            resources,
            camera=camera
            or EffectCamera(position=FIELD_CAMERA_EYE, up=FIELD_CAMERA_UP),
            layer_parameters={
                resource_id: effect_player_layer(resource_id)
                for resource_id in resources
            },
        )
        self.playback = self.runtime.playback(plan.schedule.specs)
        self._last_step = -1
        self._last_packets: tuple[EffectPacket, ...] = ()
        self._packet_cache: dict[int, tuple[EffectPacket, ...]] = {}
        self.interpolation = EffectInterpolation()
        self._interpolation_step = -1

    def _rebuild(self) -> None:
        self.playback = self.runtime.playback(self.plan.schedule.specs)
        self._last_step = -1
        self._last_packets = ()
        self._packet_cache.clear()
        self.interpolation.reset()
        self._interpolation_step = -1

    def _packets_for_step(self, step: int) -> tuple[EffectPacket, ...]:
        if step < 0:
            raise ValueError("effect step 不能为负")
        cached = self._packet_cache.get(step)
        if cached is not None:
            return cached
        if step < self._last_step:
            self._rebuild()
        if step == self._last_step:
            return self._last_packets
        packets = tuple(self.playback.advance_to(step))
        self._last_step = step
        self._last_packets = packets
        self._packet_cache[step] = packets
        for old in tuple(self._packet_cache):
            if old < step - 1:
                del self._packet_cache[old]
        return packets

    def packets_at_step(self, step: int) -> tuple[EffectPacket, ...]:
        """返回该 step 的 packet；允许重复读取，不允许倒退。"""
        return self._packets_for_step(step)

    def packets_at_fraction(self, seconds: float) -> tuple[EffectPacket, ...]:
        """按上游 step/next-step 规则返回插值后的 current-step packets。"""
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("seconds 必须是非负有限数")
        step = step_for_seconds(seconds)
        current = self._packets_for_step(step)
        next_packets = self._packets_for_step(step + 1)
        if step != self._interpolation_step:
            self.interpolation.prepare(current, next_packets)
            self._interpolation_step = step
        fraction = seconds * STEPS_PER_SECOND - step
        return self.interpolation.apply(fraction)

    def packets_at_seconds(self, seconds: float) -> tuple[EffectPacket, ...]:
        """返回 seconds 所在 current step 的未插值 packet。"""
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("seconds 必须是非负有限数")
        return self.packets_at_step(step_for_seconds(seconds))


__all__ = [
    "EffectScene",
    "EffectScenePlan",
    "build_effect_scene_plan",
    "effect_player_layer",
    "step_for_seconds",
]
