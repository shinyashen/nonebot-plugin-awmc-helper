"""Stage 场景 pass、node draw key 与稳定排序。"""

from __future__ import annotations

from typing import TypeVar, Protocol
from functools import cmp_to_key
from dataclasses import dataclass

import numpy as np

from .stage_graph import StageNodeRecord

_ROOT_LAYER = 5


class StageOrderNode(Protocol):
    record: StageNodeRecord | None
    parent: StageOrderNode | None


@dataclass(frozen=True, slots=True)
class StagePass:
    index: int
    sort: int


class StageOrderEntry(Protocol):
    key: int
    depth: float


_T = TypeVar("_T", bound=StageOrderEntry)


def stage_node_layer(node: StageOrderNode) -> int:
    if node.record is None:
        return _ROOT_LAYER
    layer = node.record.layer
    if layer != -1:
        return (layer << 24) >> 24
    return stage_node_layer(node.parent) if node.parent is not None else _ROOT_LAYER


def stage_draw_key(node: StageOrderNode) -> int:
    layer = stage_node_layer(node)
    key = 0
    if layer < 0:
        layer = _ROOT_LAYER
    if layer != 0:
        key |= 0x8000
    key |= ((layer & 255) << 8) & 0x7F00
    priority = node.record.priority if node.record is not None else 0
    return key | ((priority + 0x80) & 255)


def stage_model_depth(
    joint: np.ndarray | tuple[float, ...],
    view: np.ndarray | tuple[float, ...],
    projection: np.ndarray | tuple[float, ...],
    offset: float,
) -> float:
    def f32(value: float) -> float:
        return float(np.float32(value))

    x, y, z = joint[12], joint[13], joint[14]
    a = view
    b = projection
    q0 = f32(f32(f32(f32(a[1] * y) + f32(a[0] * x)) + f32(a[2] * z)) + a[3])
    q1 = f32(f32(f32(f32(a[5] * y) + f32(a[4] * x)) + f32(a[6] * z)) + a[7])
    q2 = f32(f32(f32(f32(a[9] * y) + f32(a[8] * x)) + f32(a[10] * z)) + a[11])
    q3 = f32(f32(f32(f32(a[13] * y) + f32(a[12] * x)) + f32(a[14] * z)) + a[15])
    depth = f32(offset + q2)
    return f32(
        f32(f32(f32(b[9] * q1) + f32(b[8] * q0)) + f32(b[10] * depth)) + f32(b[11] * q3)
    )


def sort_stage_pass(entries: list[_T], mode: int) -> list[_T]:
    def compare(left: _T, right: _T) -> int:
        order = left.depth - right.depth if mode == 3 else left.key - right.key
        if not order and mode == 6:
            order = right.depth - left.depth
        return -1 if order < 0 else 1 if order > 0 else 0

    return sorted(entries, key=cmp_to_key(compare))


STAGE_PASSES = (
    StagePass(4, 5),
    StagePass(8, 3),
    StagePass(12, 3),
    StagePass(16, 6),
    StagePass(24, 5),
)


def stage_mesh_pass(flags: int, user_id: int, key: int) -> int | None:
    kind = 2 if flags & 0x20 else 1 if flags & 0x40 else 0
    if flags & 0x80:
        kind = 3
    if flags & 0x2000:
        kind = 4
    if user_id != 0:
        return None
    if kind < 3:
        return (8, 12, 16)[kind]
    if kind == 3:
        return 4 if key < 0x8000 else 24
    return None


__all__ = [
    "STAGE_PASSES",
    "StageOrderEntry",
    "StageOrderNode",
    "StagePass",
    "sort_stage_pass",
    "stage_draw_key",
    "stage_mesh_pass",
    "stage_model_depth",
    "stage_node_layer",
]
