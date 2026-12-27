"""落雪 ``notes/airHoldParts.ts`` 的 AIR HOLD 部件与逐帧深度。"""

from __future__ import annotations

import math
from typing import Any
from dataclasses import dataclass
from collections.abc import Callable

import numpy as np

from .band_frame import region_key_at
from .note_space import lane_position
from .note_matrix import NOTE_WIDTHS, width_index
from .note_timing import effective_time
from .record_fields import int_field, float_field, uint8_field
from .note_placement import placement_scale
from .air_slide_parts import AIR_PARENT_KIND, effective_minus_now

FRAMES_PER_MS = 0.05999999865889549
AIR_HOLD_ELEMENT_Y = 15.723999977111816
BODY_OFFSET = 9.999999747378752e-5
HEIGHT_FACTOR = 0.25

AIR_HOLD_PART = {
    "head": 0xFFFE,
    "body": 0xFFFD,
    "tail": 0xFFFC,
    "plain": 0xFFFB,
}

HEAD = tuple(161 - index for index in range(16))
BODY = tuple(323 - index for index in range(16))
ELEMENT_FIRST = tuple(357 - index for index in range(16))
ELEMENT_SECOND = tuple(373 - index for index in range(16))
PLAIN_MODEL = 306
TAIL_MODEL = 307


def _f32(value: float) -> float:
    return float(np.float32(value))


def _frames(milliseconds: float) -> float:
    return _f32(_f32(milliseconds) * FRAMES_PER_MS)


def _width_of(index: int) -> int:
    return NOTE_WIDTHS[index] if 0 <= index < len(NOTE_WIDTHS) else 0


@dataclass(frozen=True, slots=True)
class AirHoldElementPlan:
    k: int
    models: tuple[Any, Any]
    timeline_key: int
    time_frames: float


@dataclass(frozen=True, slots=True)
class AirHoldPlan:
    head: Any
    plain: Any
    body: Any
    tail: Any
    x: float
    sx: float
    width: int
    head_key: int
    head_frames: float
    tail_key: int
    tail_frames: float
    elements: tuple[AirHoldElementPlan, ...]


@dataclass(slots=True)
class AirHoldFrame:
    head: float = 0.0
    top: float = 0.0
    height: float = 0.0
    elements: np.ndarray = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.elements is None:
            self.elements = np.empty(0, dtype="f8")


def create_air_hold_frame() -> AirHoldFrame:
    return AirHoldFrame(elements=np.empty(0, dtype="f8"))


def _model_factory(context: Any) -> Callable[[int], Any]:
    if callable(context):
        return context
    return getattr(context, "model")


def plan_air_hold(
    record: Any,
    index: int,
    score: Any,
    regions: Any,
    context: Any,
) -> AirHoldPlan:
    """冻结一条 AIR HOLD 的头、尾和元素标记放置。"""
    model = _model_factory(context)
    primary = int_field(record, 0x10, ("primary_type", "type"))
    kind = AIR_PARENT_KIND[primary] if 0 <= primary < len(AIR_PARENT_KIND) else 3
    lane = int_field(record, 0x28, ("lane",))
    width = _width_of(int_field(record, 0x2C, ("width_index",)))
    if kind == 0:
        head_time = float_field(record, 0x08, ("time_ms", "time"))
        head_key = int_field(record, 0x70, ("head_key", "timeline_key", "key"))
    elif kind == 1:
        head_time = float_field(
            record, 0x38, ("hold_tail_time_ms", "tail_time_ms", "head_time_ms")
        )
        head_key = int_field(
            record,
            0x74,
            ("tail_key", "head_key", "timeline_key", "key"),
        )
    elif kind == 2:
        chain = score.slide_joints.get(index)
        if not chain:
            raise ValueError(f"AIR HOLD record {index} has no parent joints")
        last = chain[-1]
        head_time = float_field(last, 0x08, ("time_ms", "time", "end_time_ms"))
        lane = int_field(last, 0x10, ("lane", "end_lane"))
        width = _width_of(int_field(last, 0x20, ("width_index", "end_width_index")))
        head_key = int_field(
            record,
            0x74,
            ("tail_key", "head_key", "timeline_key", "key"),
        )
    else:
        raise ValueError(
            f"AIR HOLD record {index} sits on unsupported parent type {primary}"
        )

    slot = width_index(width)
    head = model(HEAD[slot])
    tail_frames = _frames(
        float_field(record, 0x20, ("tail_time_ms", "tail_ms", "end_time_ms"))
    )
    tail_key = region_key_at(
        regions,
        record,
        lane,
        float(width),
        position_offset=0x18,
    )
    joints = score.air_holds.get(index)
    if joints is None:
        raise ValueError(f"AIR HOLD record {index} has no element vector")
    count = len(joints) + (
        1
        if uint8_field(
            record,
            0x24,
            ("tail_element", "tail_flag", "tail_present"),
            default=0,
        )
        else 0
    )
    pair = (model(ELEMENT_FIRST[slot]), model(ELEMENT_SECOND[slot]))
    elements = []
    for k in range(count):
        joint = joints[k] if k < len(joints) else None
        elements.append(
            AirHoldElementPlan(
                k=k,
                models=pair,
                timeline_key=(
                    region_key_at(regions, joint, lane, float(width))
                    if joint is not None
                    else tail_key
                ),
                time_frames=(
                    _frames(
                        float_field(
                            joint,
                            0x08,
                            ("time_ms", "time", "end_time_ms"),
                        )
                    )
                    if joint is not None
                    else tail_frames
                ),
            )
        )
    return AirHoldPlan(
        head=head,
        plain=model(PLAIN_MODEL),
        body=model(BODY[slot]),
        tail=model(TAIL_MODEL),
        x=lane_position(lane, _f32(width)),
        sx=placement_scale(width, head.units),
        width=width,
        head_key=head_key,
        head_frames=_frames(head_time),
        tail_key=tail_key,
        tail_frames=tail_frames,
        elements=tuple(elements),
    )


@dataclass(frozen=True, slots=True)
class AirHoldVisibility:
    head_done: bool
    element_shown: Callable[[int], bool]


def _depth_at(state: Any, argument: float, score: Any) -> float:
    from .note_space import depth_at

    return depth_at(state, argument, 1, 1, score.scroll)


def air_hold_frame(
    plan: AirHoldPlan,
    state: Any,
    score: Any,
    now_frames: float,
    visibility: AirHoldVisibility,
    out: AirHoldFrame,
) -> None:
    """求一帧的头部深度、身体上下边界及各元素深度。"""
    if len(out.elements) < len(plan.elements):
        out.elements = np.empty(len(plan.elements), dtype="f8")
    out.head = _depth_at(
        state,
        effective_minus_now(
            state,
            score,
            plan.head_key,
            plan.head_frames,
        ),
        score,
    )

    def depth_of(key: int, time: float) -> float:
        return _depth_at(
            state,
            _f32(effective_time(state, score, key, time) - now_frames),
            score,
        )

    first = depth_of(plan.head_key, plan.head_frames)
    low = first
    high = first
    ahead = _f32(plan.tail_frames - now_frames) > 0

    def include(value: float) -> None:
        nonlocal low, high
        if not value > low:
            low = value
        if not high > value:
            high = value

    include(depth_of(plan.tail_key, plan.tail_frames))
    for element in plan.elements:
        if not visibility.element_shown(element.k):
            out.elements[element.k] = math.nan
            continue
        if _f32(element.time_frames - now_frames) > 0:
            ahead = True
        depth = depth_of(element.timeline_key, element.time_frames)
        out.elements[element.k] = depth
        include(depth)
    if ahead and visibility.head_done:
        include(_depth_at(state, 0.0, score))
    out.top = high
    out.height = _f32(_f32(high - low) * HEIGHT_FACTOR)


def air_hold_head_matrix(
    plan: AirHoldPlan,
    frame: AirHoldFrame,
    out: np.ndarray,
) -> None:
    out[:] = np.asarray(
        (plan.sx, 0, 0, plan.x, 0, 1, 0, 0, 0, 0, 1, frame.head),
        dtype="f4",
    )


def air_hold_plain_matrix(
    plan: AirHoldPlan,
    frame: AirHoldFrame,
    out: np.ndarray,
) -> None:
    out[:] = np.asarray(
        (1, 0, 0, plan.x, 0, 1, 0, 0, 0, 0, 1, frame.head),
        dtype="f4",
    )


def air_hold_element_matrix(
    plan: AirHoldPlan,
    frame: AirHoldFrame,
    k: int,
    out: np.ndarray,
) -> None:
    depth = float(frame.elements[k])
    x0 = _f32(plan.x * 0)
    z0 = _f32(depth * 0)
    out[:] = np.asarray(
        (
            plan.sx,
            0,
            0,
            _f32(z0 + plan.x),
            0,
            1,
            0,
            _f32(_f32(x0 + AIR_HOLD_ELEMENT_Y) + z0),
            0,
            0,
            1,
            _f32(x0 + depth),
        ),
        dtype="f4",
    )


def air_hold_body_matrix(
    plan: AirHoldPlan,
    frame: AirHoldFrame,
    out: np.ndarray,
) -> None:
    out[:] = np.asarray(
        (
            plan.sx,
            0,
            0,
            _f32(plan.x + BODY_OFFSET),
            0,
            1,
            0,
            0,
            0,
            0,
            frame.height,
            frame.top,
        ),
        dtype="f4",
    )


def air_hold_tail_matrix(
    plan: AirHoldPlan,
    frame: AirHoldFrame,
    out: np.ndarray,
) -> None:
    out[:] = np.asarray(
        (
            1,
            0,
            0,
            _f32(plan.x + BODY_OFFSET),
            0,
            1,
            0,
            0,
            0,
            0,
            frame.height,
            frame.top,
        ),
        dtype="f4",
    )


__all__ = [
    "AIR_HOLD_ELEMENT_Y",
    "AIR_HOLD_PART",
    "AirHoldElementPlan",
    "AirHoldFrame",
    "AirHoldPlan",
    "AirHoldVisibility",
    "air_hold_body_matrix",
    "air_hold_element_matrix",
    "air_hold_frame",
    "air_hold_head_matrix",
    "air_hold_plain_matrix",
    "air_hold_tail_matrix",
    "create_air_hold_frame",
    "plan_air_hold",
]
