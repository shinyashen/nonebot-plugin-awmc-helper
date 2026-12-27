"""Stage 碰撞形状注册、延迟查询与最近形状距离。"""

from __future__ import annotations

import math
from typing import Any, Protocol

import numpy as np

_KEY = "collision"


class CollisionScene(Protocol):
    class_state: dict[str, Any]


class CollisionNode(Protocol):
    pass


class CollisionShape(Protocol):
    kind: int
    group: int
    registered: bool
    hit_mask: int
    world: np.ndarray | None


class CollisionQuery(Protocol):
    def evaluate(self, node: Any) -> None: ...


def _f32(value: float) -> float:
    return float(np.float32(value))


def _state(scene: CollisionScene) -> dict[str, Any]:
    state = scene.class_state.get(_KEY)
    if state is None:
        state = {"shapes": [], "pending": []}
        scene.class_state[_KEY] = state
    return state


def bind_stage_collisions(scenes: tuple[CollisionScene, ...]) -> None:
    shared = {"shapes": [], "pending": []}
    for scene in scenes:
        if _KEY in scene.class_state:
            raise RuntimeError("Stage collision: scenes were already updated")
        scene.class_state[_KEY] = shared


def register_collision_shape(scene: CollisionScene, element: CollisionShape) -> None:
    _state(scene)["shapes"].append(element)


def unregister_collision_shape(scene: CollisionScene, element: CollisionShape) -> None:
    if not element.registered:
        return
    shapes = _state(scene)["shapes"]
    try:
        shapes.remove(element)
    except ValueError as exc:
        raise RuntimeError("Stage collision: registered shape is missing") from exc
    element.registered = False


def enqueue_collision_query(
    scene: CollisionScene,
    query: CollisionQuery,
    node: Any,
) -> None:
    _state(scene)["pending"].append((query, node))


def cancel_collision_queries(scene: CollisionScene, query: CollisionQuery) -> None:
    collision = scene.class_state.get(_KEY)
    if collision is not None:
        collision["pending"] = [
            entry for entry in collision["pending"] if entry[0] is not query
        ]


def run_collision_queries(scene: CollisionScene) -> None:
    collision = scene.class_state.get(_KEY)
    if collision is None:
        return
    while collision["pending"]:
        query, node = collision["pending"].pop()
        query.evaluate(node)


def _sphere_distance(left: np.ndarray, right: np.ndarray) -> float:
    x = _f32(right[0] - left[0])
    y = _f32(right[1] - left[1])
    z = _f32(right[2] - left[2])
    return _f32(math.sqrt(_f32(_f32(_f32(y * y) + _f32(x * x)) + _f32(z * z))))


def _plane_distance(point: np.ndarray, plane: np.ndarray) -> float:
    nx, ny, nz = plane[4], plane[5], plane[6]
    squared = _f32(_f32(_f32(nx * nx) + _f32(ny * ny)) + _f32(nz * nz))
    if abs(squared) >= _f32(0.0000001) and abs(_f32(squared - 1.0)) >= _f32(0.0000001):
        inverse = _f32(1.0 / _f32(math.sqrt(squared)))
        nx, ny, nz = _f32(nx * inverse), _f32(ny * inverse), _f32(nz * inverse)
    return abs(
        _f32(
            _f32(
                _f32(_f32(point[0] - plane[0]) * nx)
                + _f32(_f32(point[1] - plane[1]) * ny)
            )
            + _f32(_f32(point[2] - plane[2]) * nz)
        )
    )


def _planes_distance(left: np.ndarray, right: np.ndarray) -> float:
    dot = _f32(
        _f32(_f32(left[5] * right[5]) + _f32(left[4] * right[4]))
        + _f32(left[6] * right[6])
    )
    return (
        abs(_f32(abs(dot) - 1.0)) < _f32(0.0000001) and _plane_distance(right, left)
    ) or 0.0


def collision_hit(scene: CollisionScene, element: CollisionShape, mask: int) -> bool:
    if element.hit_mask & mask:
        return True
    assert element.world is not None
    a = element.world
    for other in _state(scene)["shapes"]:
        if other is element or not other.group & mask:
            continue
        assert other.world is not None
        b = other.world
        if element.kind == 1:
            hit = other.kind == 3 and b[4] >= _plane_distance(b, a)
        elif other.kind == 1:
            hit = a[4] >= _plane_distance(a, b)
        else:
            hit = _f32(a[4] + b[4]) >= _sphere_distance(a, b)
        if hit:
            other.hit_mask |= element.group
            return True
    return False


def collision_distance(
    scene: CollisionScene, element: CollisionShape, mask: int
) -> float:
    assert element.world is not None
    a = element.world
    nearest = -1.0
    for other in _state(scene)["shapes"]:
        if other is element or not other.group & mask:
            continue
        assert other.world is not None
        b = other.world
        if element.kind == 1:
            distance = (
                _planes_distance(a, b)
                if other.kind == 1
                else _f32(_plane_distance(b, a) - b[4])
            )
        elif other.kind == 1:
            distance = _f32(_plane_distance(a, b) - a[4])
        else:
            distance = _f32(_sphere_distance(a, b) - _f32(a[4] + b[4]))
        if nearest < 0 or nearest > distance:
            nearest = max(distance, 0.0)
    return nearest


def collision_plane_side(
    scene: CollisionScene, element: CollisionShape, mask: int
) -> int:
    assert element.world is not None
    point = element.world
    for other in _state(scene)["shapes"]:
        if other is element or not other.group & mask or other.kind != 1:
            continue
        assert other.world is not None
        plane = other.world
        x = _f32(point[0] - plane[0])
        y = _f32(point[1] - plane[1])
        z = _f32(point[2] - plane[2])
        dot = _f32(_f32(_f32(plane[5] * y) + _f32(plane[4] * x)) + _f32(plane[6] * z))
        return 1 if dot > 0 else -1
    return 0


__all__ = [
    "bind_stage_collisions",
    "cancel_collision_queries",
    "collision_distance",
    "collision_hit",
    "collision_plane_side",
    "enqueue_collision_query",
    "register_collision_shape",
    "run_collision_queries",
    "unregister_collision_shape",
]
