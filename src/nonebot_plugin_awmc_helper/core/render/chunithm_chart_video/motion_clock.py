"""Note 子对象动画时钟与 model frame 供给。

对应落雪 ``notes/motionClock.ts`` 与 ``notes/motionSupply.ts``。clock-bound model
每帧从 timeline seed 重算，不做跨帧累计；recorded-clock model 的 frame 只由 bake
的 motion 行提供。
"""

from __future__ import annotations

import re
import math
from dataclasses import dataclass
from collections.abc import Callable, Iterable

import numpy as np

from .pack import Pack

EPSILON_UPPER = 1.1920928955078125e-7
TIMELINE_ORIGIN = 216000.0
EX_TAP_UPPER = 50.0
DOWN_ANIMATION_SCALE = 0.4000000059604645
SEED_SCALES = (
    (146, 177, 1.0),
    (178, 209, DOWN_ANIMATION_SCALE),
    (210, 225, 1.0),
    (342, 373, 1.0),
)
RECORDED_CLOCKS = (130, 145)
SHARED_FRAME = (82, 97, 51)
MODEL_NAME = re.compile(r"^note/model/(\d+)(?:~(\d+))?$")


class MotionClockError(ValueError):
    """动画时钟输入或 pack 契约不符合落雪格式。"""


def _f32(value: float) -> float:
    return float(np.float32(value))


def _normal(value: float, what: str) -> float:
    result = _f32(value)
    if not math.isfinite(result) or (result != 0 and abs(result) < 2.0**-126):
        raise MotionClockError(f"Unsupported {what}")
    return result


@dataclass(frozen=True, slots=True)
class MotionBinding:
    upper: float
    loop: bool
    rate: float = 1.0
    scale: float = 1.0


@dataclass(frozen=True, slots=True)
class MotionTick:
    frame_delta: float
    paused: bool


@dataclass(frozen=True, slots=True)
class _FixedMotion:
    upper: float
    loop: bool
    rate: float
    scale: float


def _validate(binding: MotionBinding) -> _FixedMotion:
    upper = _normal(binding.upper, "motion upper bound")
    if upper < 0:
        raise MotionClockError("Negative motion upper bound is unsupported")
    return _FixedMotion(
        upper=upper,
        loop=binding.loop,
        rate=_normal(binding.rate, "motion rate"),
        scale=_normal(binding.scale, "motion scale"),
    )


def _step_of(tick: MotionTick) -> float:
    if type(tick.paused) is not bool:
        raise TypeError("Explicit application pause gate required")
    return 0.0 if tick.paused else _normal(tick.frame_delta, "animation frame delta")


def advance_motion_frame(current: float, binding: _FixedMotion, step: float) -> float:
    delta = _f32(_f32(step * binding.rate) * binding.scale)
    following = _f32(current + delta)
    if not math.isfinite(following):
        raise MotionClockError("Animation frame overflow")
    if delta >= 0 and following >= binding.upper:
        if binding.loop and binding.upper > EPSILON_UPPER:
            following = _f32(math.fmod(following, binding.upper))
        else:
            following = 0.0 if binding.loop else binding.upper
    elif delta < 0 and following < 0:
        if binding.loop and binding.upper > EPSILON_UPPER:
            following = _f32(_f32(math.fmod(following, binding.upper)) + binding.upper)
        else:
            following = 0.0
    return following


def motion_frame(binding: MotionBinding, seed: float, tick: MotionTick) -> float:
    fixed = _validate(binding)
    current = _normal(seed, "animation seed")
    if current < 0:
        raise MotionClockError("Unsupported negative animation seed")
    return advance_motion_frame(current, fixed, _step_of(tick))


def motion_accumulate(
    binding: MotionBinding,
    start: float,
    ticks: int,
    tick: MotionTick,
) -> float:
    if (
        type(ticks) is not int
        or ticks < 0
        or ticks > 2**53 - 1
    ):
        raise MotionClockError("A tick count is required")
    fixed = _validate(binding)
    step = _step_of(tick)
    current = _normal(start, "animation start")
    for _index in range(ticks):
        current = advance_motion_frame(current, fixed, step)
    return current


def motion_seed(timeline_frames: float, scale: float) -> float:
    return _normal(
        _f32(_normal(timeline_frames, "timeline frame") * _normal(scale, "seed scale")),
        "animation seed",
    )


def extap_frame(absolute_frame: float, tick: MotionTick) -> float:
    """复刻 ExTAP 共享 51 帧时钟。"""
    absolute = _f32(absolute_frame)
    if (
        not math.isfinite(absolute)
        or absolute < 0
        or (absolute != 0 and absolute < 2.0**-126)
    ):
        raise MotionClockError("Unsupported absolute animation frame")
    return motion_frame(MotionBinding(EX_TAP_UPPER, True), absolute, tick)


def _recorded_clock(model_id: int) -> bool:
    return RECORDED_CLOCKS[0] <= model_id <= RECORDED_CLOCKS[1]


def _seed_scale(model_id: int) -> float | None:
    for first, last, scale in SEED_SCALES:
        if first <= model_id <= last:
            return scale
    return None


@dataclass(slots=True)
class _Clock:
    binding: MotionBinding
    scale: float
    stamp: int = -1
    frame: float = 0.0


class MotionSupply:
    """按 model entry 供给当前动画 frame。"""

    def __init__(
        self,
        clocks: dict[str, _Clock],
        recorded: set[str],
    ) -> None:
        self._clocks = clocks
        self._recorded = recorded
        self._stamp = 0
        self._absolute = 0.0
        self._tick = MotionTick(0.0, True)

    def animated(self, model: str) -> bool:
        return model in self._clocks or model in self._recorded

    def at(
        self,
        timeline_frames: float,
        tick: MotionTick,
    ) -> Callable[[str], float | None]:
        self._absolute = timeline_frames
        self._tick = tick
        self._stamp += 1

        def frame_of(model: str) -> float | None:
            clock = self._clocks.get(model)
            if clock is None:
                return None
            if clock.stamp != self._stamp:
                clock.frame = motion_frame(
                    clock.binding,
                    motion_seed(self._absolute, clock.scale),
                    self._tick,
                )
                clock.stamp = self._stamp
            return clock.frame

        return frame_of


def create_motion_supply(
    pack: Pack,
    *,
    required_models: Iterable[str] = (),
) -> MotionSupply:
    clocks: dict[str, _Clock] = {}
    recorded: set[str] = set()
    for name, entry in pack.entries.items():
        match = MODEL_NAME.fullmatch(name)
        if match is None:
            continue
        materials = entry.meta.get("materials")
        if not isinstance(materials, list):
            continue
        resource: str | None = None
        shared_resources: list[object] = []
        for material in materials:
            if not isinstance(material, dict):
                continue
            binding = material.get("uvAnimation")
            if not isinstance(binding, dict):
                continue
            if "loop" not in binding:
                shared_resources.append(binding.get("resource"))
                continue
            value = binding.get("resource")
            if not isinstance(value, str):
                raise MotionClockError(f"Model {name} binds a clock to no resource")
            if binding.get("loop") is not True:
                raise MotionClockError(f"Model {name} has a non-loop clock")
            if resource is not None and resource != value:
                raise MotionClockError(
                    f"Model {name} binds more than one resource to its clock"
                )
            resource = value
        model_id = int(match.group(1))
        if shared_resources:
            if resource is not None:
                raise MotionClockError(
                    f"Model {name} mixes clock-bound and shared-frame materials"
                )
            if not SHARED_FRAME[0] <= model_id <= SHARED_FRAME[1]:
                raise MotionClockError(
                    f"Animated model {model_id} binds no clock and the shared "
                    "frame is not its own"
                )
            for used in shared_resources:
                used_entry = pack.entries.get(used) if isinstance(used, str) else None
                entry_meta = used_entry.meta if used_entry is not None else None
                if entry_meta is None:
                    raise MotionClockError(
                        f"Pack has no resource {used!s} for model {model_id}"
                    )
                if entry_meta.get("frameCount") != SHARED_FRAME[2]:
                    raise MotionClockError(
                        f"Resource {used} has a frame count the shared "
                        "frame does not cover"
                    )
            continue
        if resource is None:
            continue
        scale = _seed_scale(model_id)
        if scale is None and not _recorded_clock(model_id):
            raise MotionClockError(f"Clock-bound model {model_id} has no seed rule")
        resource_entry = pack.entries.get(resource)
        frame_count = (
            resource_entry.meta.get("frameCount")
            if resource_entry is not None
            else None
        )
        if resource_entry is None:
            raise MotionClockError(f"Pack has no resource {resource} for {name}")
        if type(frame_count) is not int or frame_count < 1:
            raise MotionClockError(f"Resource {resource} has no frame count")
        if scale is None:
            recorded.add(name)
            continue
        clocks[name] = _Clock(
            binding=MotionBinding(float(frame_count - 1), True),
            scale=scale,
        )

    for name in required_models:
        match = MODEL_NAME.fullmatch(name)
        if match is None:
            continue
        model_id = int(match.group(1))
        if _seed_scale(model_id) is not None and name not in clocks:
            raise MotionClockError(
                f"Model {name} is missing its animation clock binding"
            )
        if _recorded_clock(model_id) and name not in recorded:
            raise MotionClockError(
                f"Model {name} is missing its animation clock binding"
            )
    return MotionSupply(clocks, recorded)


__all__ = [
    "DOWN_ANIMATION_SCALE",
    "EX_TAP_UPPER",
    "MotionBinding",
    "MotionClockError",
    "MotionSupply",
    "MotionTick",
    "advance_motion_frame",
    "create_motion_supply",
    "extap_frame",
    "motion_accumulate",
    "motion_frame",
    "motion_seed",
]
