"""落雪 ``notes/ladderElements.ts`` 的 AIR LADDER 采样标记。"""

from __future__ import annotations

import math
from typing import Any
from dataclasses import dataclass
from collections.abc import Callable

import numpy as np

from .stage_x87 import multiply, subtract, to_float32, from_number
from .band_frame import width_of
from .note_matrix import write_matrix
from .note_timing import effective_time
from .record_fields import beat_at
from .note_placement import placement_scale

FIRST = tuple(407 - index for index in range(16))
REST = tuple(389 - index for index in range(16))
LADDER_MODEL_TABLES = {"first": FIRST, "rest": REST}
FRAMES_PER_MS = 0.05999999865889549
BEATS_PER_GROUP = 4
POSITION_EPSILON = 0.0052083334885537624
LANE_TOLERANCE = 0.000009999999747378752
WIDTH_BIAS = 0.9990000128746033
HEIGHT_BASE = 1.0
HEIGHT_SCALE = 3.8934998512268066
HEIGHT_OFFSET = 0.14999961853027344
LANE_OFFSET = 8.0
LANE_SCALE = 4.0


def _f32(value: float) -> float:
    return float(np.float32(value))


def ladder_width_index(width: float) -> int:
    n = math.trunc(_f32(width + WIDTH_BIAS)) - 1
    unsigned = n & 0xFFFFFFFF
    signed = unsigned - 0x100000000 if unsigned >= 0x80000000 else unsigned
    return 0 if signed < 0 else 15 if signed >= 15 else signed


def ladder_region_key(
    regions: Any,
    position: Any,
    lane: float,
    width: float,
) -> int:
    """按 ladder 自身的 lane tolerance 选择最高覆盖 region key。"""
    at = _f32(beat_at(position, 0) + POSITION_EPSILON)
    key = 0
    for region in regions:
        candidate = _int_key(region)
        region_lane_raw = _int_lane(region)
        region_width = width_of(_int_width_index(region))
        if not key < candidate:
            continue
        if not at >= beat_at(region, 0):
            continue
        if at >= beat_at(region, 0x30):
            continue
        if -LANE_TOLERANCE > _f32(lane - region_lane_raw):
            continue
        right = _f32(
            _f32(lane + width) - _f32((region_lane_raw + region_width) & 0xFFFFFFFF)
        )
        if not (right > LANE_TOLERANCE):
            key = candidate
    return key


def effect_lane(lane: float) -> float:
    delta = subtract(from_number(lane), from_number(LANE_OFFSET), 64)
    result = multiply(delta, from_number(LANE_SCALE), 64)
    return to_float32(result)


def height_y(height: float) -> float:
    return _f32(_f32(_f32(height - HEIGHT_BASE) * HEIGHT_SCALE) + HEIGHT_OFFSET)


@dataclass(frozen=True, slots=True)
class LadderElementPlan:
    model: Any
    x: float
    y: float
    sx: float
    width: float
    timeline_key: int
    time_frames: float


def _model_factory(context: Any) -> Callable[[int], Any]:
    if callable(context):
        return context
    return getattr(context, "model")


def _sample_lane(sample: Any) -> float:
    return _float_named(sample, 0x10, ("lane",))


def _sample_height(sample: Any) -> float:
    return _float_named(
        sample,
        0x14,
        ("height_tenths", "height"),
    )


def _sample_width(sample: Any) -> float:
    return _float_named(
        sample,
        0x18,
        ("width", "lane_width"),
    )


def _sample_time(sample: Any) -> float:
    return _float_named(sample, 0x08, ("time_ms", "time"))


def _int_key(region: Any) -> int:
    return _int_named(region, 0x70, ("region_key", "key", "timeline_key"))


def _int_lane(region: Any) -> int:
    return _int_named(region, 0x28, ("lane",))


def _int_width_index(region: Any) -> int:
    return _int_named(region, 0x2C, ("width_index",))


def plan_ladder_elements(
    samples: Any,
    context: Any,
) -> tuple[LadderElementPlan | None, ...]:
    """冻结每个 ladder 采样点的模型与区域重定时。"""
    model = _model_factory(context)
    regions = context.regions
    width_of_value = context.width_of
    output: list[LadderElementPlan | None] = []
    for k, sample in enumerate(samples):
        lane = _sample_lane(sample)
        width = _sample_width(sample)
        model_id = (FIRST if k == 0 else REST)[ladder_width_index(width)]
        if model_id == 0:
            output.append(None)
            continue
        selected = model(model_id)
        output.append(
            LadderElementPlan(
                model=selected,
                x=effect_lane(_f32(_f32(width * 0.5) + lane)),
                y=height_y(_sample_height(sample)),
                sx=placement_scale(width, selected.units),
                width=width,
                timeline_key=_ladder_region_key_with_width(
                    regions,
                    sample,
                    lane,
                    width,
                    width_of_value,
                ),
                time_frames=_f32(_f32(_sample_time(sample)) * FRAMES_PER_MS),
            )
        )
    return tuple(output)


def _ladder_region_key_with_width(
    regions: Any,
    position: Any,
    lane: float,
    width: float,
    width_of_value: Callable[[int], int],
) -> int:
    at = _f32(beat_at(position, 0) + POSITION_EPSILON)
    key = 0
    for region in regions:
        candidate = _int_key(region)
        region_lane = _int_lane(region)
        region_width = width_of_value(_int_width_index(region))
        if not key < candidate:
            continue
        if not at >= beat_at(region, 0):
            continue
        if at >= beat_at(region, 0x30):
            continue
        if -LANE_TOLERANCE > _f32(lane - region_lane):
            continue
        right = _f32(
            _f32(lane + width) - _f32((region_lane + region_width) & 0xFFFFFFFF)
        )
        if not (right > LANE_TOLERANCE):
            key = candidate
    return key


def ladder_element_matrix(
    element: LadderElementPlan,
    state: Any,
    score: Any,
    now_frames: float,
    out: np.ndarray,
) -> float:
    te = effective_time(state, score, element.timeline_key, element.time_frames)
    argument = _f32(te - now_frames)
    from .note_space import depth_at

    z = depth_at(state, argument, 1, 1, score.scroll)
    write_matrix(out, 0, element.x, element.y, z, element.sx, 1, 1)
    return z


def _raw_method(record: Any, *names: str) -> Any:
    for name in names:
        method = getattr(record, name, None)
        if method is not None:
            return method
    return None


def _semantic(record: Any, names: tuple[str, ...]) -> Any:
    for name in names:
        if hasattr(record, name):
            return getattr(record, name)
        if isinstance(record, dict) and name in record:
            return record[name]
    raise AttributeError(f"Sample has none of {names!r}")


def _float_named(record: Any, offset: int, names: tuple[str, ...]) -> float:
    method = _raw_method(record, "get_float32", "getFloat32")
    if method is not None:
        return float(method(offset, True))
    return float(_semantic(record, names))


def _int_named(record: Any, offset: int, names: tuple[str, ...]) -> int:
    method = _raw_method(record, "get_int32", "getInt32")
    if method is not None:
        return int(method(offset, True))
    return int(_semantic(record, names))


__all__ = [
    "FIRST",
    "LADDER_MODEL_TABLES",
    "REST",
    "LadderElementPlan",
    "effect_lane",
    "height_y",
    "ladder_element_matrix",
    "ladder_region_key",
    "ladder_width_index",
    "plan_ladder_elements",
]
