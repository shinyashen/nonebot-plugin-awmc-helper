"""落雪 ``notes/placement.ts`` 与 ``tables.ts`` 的模型/摆放选择。"""

from __future__ import annotations

from typing import Protocol
from dataclasses import dataclass

import numpy as np

from .note_matrix import NOTE_WIDTHS, from_bits, width_index

FRAMES_PER_MS = 0.05999999865889549
FLAT_Y_SCALE = from_bits(1065353216)
INITIAL_DEPTH = from_bits(3323740160)
_SLIDE_AIR_ROW = (
    289,
    288,
    287,
    286,
    285,
    284,
    283,
    282,
    281,
    280,
    279,
    278,
    277,
    276,
    275,
    274,
)
_SLIDE_MODEL_INDICES: tuple[
    tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...]],
    ...,
] = (
    (
        (17, 16, 15, 14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2),
        (33, 32, 31, 30, 29, 28, 27, 26, 25, 24, 23, 22, 21, 20, 19, 18),
        _SLIDE_AIR_ROW,
    ),
    (
        (49, 48, 47, 46, 45, 44, 43, 42, 41, 40, 39, 38, 37, 36, 35, 34),
        (65, 64, 63, 62, 61, 60, 59, 58, 57, 56, 55, 54, 53, 52, 51, 50),
        _SLIDE_AIR_ROW,
    ),
    (
        (
            305,
            304,
            303,
            302,
            301,
            300,
            299,
            298,
            297,
            296,
            295,
            294,
            293,
            292,
            291,
            290,
        ),
        _SLIDE_AIR_ROW,
        _SLIDE_AIR_ROW,
    ),
)
_SLIDE_PARTS = ("head", "joint", "jointAir")
_FLAT_FAMILIES = {
    0: "tap",
    1: "holdHead",
    4: "tap",
    6: "flick",
    11: "mine",
}


class PlacementRecord(Protocol):
    time_ms: float
    lane: int
    width_index: int
    timeline_key: int


@dataclass(frozen=True, slots=True)
class Placement:
    x: float
    y: float
    sx: float
    sy: float
    time_frames: float
    timeline_key: int


def placement_width(record: PlacementRecord) -> int:
    index = record.width_index
    return NOTE_WIDTHS[index] if 0 <= index < len(NOTE_WIDTHS) else 0


def placement_scale(width: float, units: float | None) -> float:
    if units is None or not units > 0:
        return 1.0
    return float(np.float32(np.float32(width) / np.float32(units)))


def compute_placement(
    record: PlacementRecord,
    units: float | None,
) -> Placement:
    from .note_runtime import lane_position

    width = placement_width(record)
    return Placement(
        x=lane_position(record.lane, float(np.float32(width))),
        y=0.0,
        sx=placement_scale(width, units),
        sy=1.0,
        time_frames=float(np.float32(np.float32(record.time_ms) * FRAMES_PER_MS)),
        timeline_key=record.timeline_key,
    )


def _model_table(family: str) -> tuple[int, ...]:
    from . import note_runtime

    return {
        "tap": note_runtime.TAP_MODELS,
        "tapAlt0": note_runtime.TAP_ALT0_MODELS,
        "tapAlt1": note_runtime.TAP_ALT1_MODELS,
        "mine": note_runtime.MINE_MODELS,
        "flick": note_runtime.FLICK_MODELS,
        "holdHead": note_runtime.HOLD_HEAD_MODELS,
        "holdTail": note_runtime.HOLD_TAIL_MODELS,
        "holdTailAir": note_runtime.HOLD_TAIL_AIR_MODELS,
    }[family]


def model_for_width(family: str, index: int) -> int:
    row = _model_table(family)
    if type(index) is not int or index < 0:
        index = 0
    return row[min(index, len(row) - 1)]


def slide_model_for(kind: int, part: str, index: int) -> int:
    if part not in _SLIDE_PARTS:
        raise ValueError("A slide mesh part is required")
    clamped_kind = min(max(int(kind), 0), 2)
    row = _SLIDE_MODEL_INDICES[clamped_kind][_SLIDE_PARTS.index(part)]
    if type(index) is not int or index < 0:
        index = 0
    return row[min(index, len(row) - 1)]


def flat_model_for(
    primary_type: int,
    variant: int,
    alternate: bool,
    width_index_value: int,
) -> int | None:
    family = _FLAT_FAMILIES.get(primary_type)
    if family is None:
        return None
    if family in {"tap", "holdHead"} and variant != 0:
        return model_for_width(
            "tapAlt1" if alternate else "tapAlt0",
            width_index_value,
        )
    return model_for_width(family, width_index_value)


def hold_tail_model_for(
    attached: bool,
    width_index_value: int,
) -> int:
    return model_for_width(
        "holdTailAir" if attached else "holdTail",
        width_index_value,
    )


def slide_head_model_for(
    kind: int,
    variant: int,
    alternate: bool,
    width_index_value: int,
) -> int:
    if variant != 0:
        return model_for_width(
            "tapAlt1" if alternate else "tapAlt0",
            width_index_value,
        )
    return slide_model_for(kind, "head", width_index_value)


def slide_joint_model_for(
    kind: int,
    air_variant: bool,
    width_index_value: int,
) -> int:
    return slide_model_for(
        kind,
        "jointAir" if air_variant else "joint",
        width_index_value,
    )


__all__ = [
    "FLAT_Y_SCALE",
    "FRAMES_PER_MS",
    "INITIAL_DEPTH",
    "Placement",
    "PlacementRecord",
    "compute_placement",
    "flat_model_for",
    "hold_tail_model_for",
    "model_for_width",
    "placement_scale",
    "placement_width",
    "slide_head_model_for",
    "slide_joint_model_for",
    "slide_model_for",
    "width_index",
]
