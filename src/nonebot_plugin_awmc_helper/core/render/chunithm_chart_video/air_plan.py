"""落雪 ``notes/air.ts`` 的 AIR 子记录校验与冻结放置。"""

from __future__ import annotations

import math
from typing import Any
from dataclasses import dataclass

import numpy as np

from .note_space import lane_position
from .record_fields import int_field, float_field
from .note_placement import INITIAL_DEPTH

SIDES = (1, 1, 1, 0, 0, 0)
FRAMES_PER_MS = 0.05999999865889549
DOWN_ANIMATION_SCALE = 0.4000000059604645
RECORD_BRANCH = (0, 1, 2, 3, 0, 3, 0, 3, 3, 3, 3, 0)

AIR_MODELS = (
    *(161 - index for index in range(16)),
    *(177 - index for index in range(16)),
    *(177 - index for index in range(16)),
    *(193 - index for index in range(16)),
    *(209 - index for index in range(16)),
    *(209 - index for index in range(16)),
)


def _f32(value: float) -> float:
    return float(np.float32(value))


def _clamp_width(raw: float) -> int:
    value = int(raw - 1)
    return 0 if value < 0 else 15 if value >= 15 else value


def _width_of(index: int) -> int:
    return index + 1 if 0 <= index < 16 else 0


def _read_air(
    record: Any,
    joints: Any = None,
) -> tuple[int, int, int, int, int, float, int]:
    if int_field(record, 0x14, ("secondary_type", "secondary")) != 3:
        raise ValueError("An AIR sub-record is required")
    primary = int_field(record, 0x10, ("primary_type", "type"))
    branch = RECORD_BRANCH[primary] if 0 <= primary < len(RECORD_BRANCH) else 3
    if branch == 3:
        raise ValueError("Unsupported AIR parent type")
    direction = int_field(record, 0x90, ("air_direction", "direction"))
    colour = int_field(
        record, 0x94, ("air_colour", "air_color", "colour", "color")
    )
    if not 0 <= direction < len(SIDES):
        raise ValueError("AIR direction out of range")
    if not 0 <= colour <= 2:
        raise ValueError("AIR colour out of range")

    lane = int_field(record, 0x28, ("lane",))
    width = _width_of(int_field(record, 0x2c, ("width_index",)))
    milliseconds: float
    if branch == 2:
        if not joints:
            raise ValueError("Slide parent has no final joint")
        last = joints[-1]
        milliseconds = float_field(last, 0x08, ("time_ms", "time", "end_time_ms"))
        lane = int_field(last, 0x10, ("lane", "end_lane"))
        width = _width_of(
            int_field(last, 0x20, ("width_index", "end_width_index"))
        )
    elif branch == 1:
        milliseconds = float_field(
            record,
            0x38,
            ("hold_tail_time_ms", "tail_time_ms", "head_time_ms"),
        )
    else:
        milliseconds = float_field(record, 0x08, ("time_ms", "time"))
    if width < 1 or width > 16 or lane < -16 or lane + width > 32:
        raise ValueError("AIR lane out of range")
    model_id = AIR_MODELS[direction * 16 + _clamp_width(width)]
    return branch, direction, colour, lane, width, milliseconds, model_id


def air_model_for(record: Any, joints: Any = None) -> int:
    return _read_air(record, joints)[-1]


@dataclass(frozen=True, slots=True)
class AirPlan:
    model_id: int
    direction: int
    colour_flag: int
    lane: int
    width: int
    time_frames: float
    timeline_key: int
    position: tuple[float, float, float]
    scale: tuple[float, float, float]


def air_prepare(
    record: Any,
    input: Any,
) -> AirPlan:
    """冻结 AIR 的 time/region 与放置缩放。"""
    branch, direction, colour, lane, width, milliseconds, model_id = _read_air(
        record,
        getattr(input, "joints40", None),
    )
    units = input.model_units(model_id)
    if (
        isinstance(units, bool)
        or not isinstance(units, (int, float))
        or not math.isfinite(float(units))
        or float(units) != math.trunc(float(units))
    ):
        raise ValueError("Model units must be an int32")
    units = int(units)
    x = _f32(_f32(width) / _f32(units)) if units > 0 else 1.0
    model_scale_z = _f32(input.model_scale_z)
    key = int_field(
        record,
        0x70 if branch == 0 else 0x74,
        ("head_key", "tail_key", "timeline_key", "key"),
    )
    return AirPlan(
        model_id=model_id,
        direction=direction,
        colour_flag=int(
            colour == 2 or (colour == 0 and SIDES[direction] == 0)
        ),
        lane=lane,
        width=width,
        time_frames=_f32(_f32(milliseconds) * FRAMES_PER_MS),
        timeline_key=key,
        position=(
            lane_position(lane, _f32(width)),
            0.0,
            float(INITIAL_DEPTH),
        ),
        scale=(
            _f32((-1 if direction in {2, 4} else 1) * x),
            1.0,
            model_scale_z,
        ),
    )


__all__ = [
    "AIR_MODELS",
    "DOWN_ANIMATION_SCALE",
    "RECORD_BRANCH",
    "SIDES",
    "AirPlan",
    "air_model_for",
    "air_prepare",
]
