"""Stage 模型节点层级、rest pose、蒙皮与 provider 矩阵纯求值。"""

from __future__ import annotations

import re
import math
import struct
from typing import Any, NoReturn
from dataclasses import dataclass
from collections.abc import Mapping

import numpy as np

from .stage_model import StageModelError
from .stage_motion_math import f32

_BLEND_WEIGHTS = 1
_SECOND_BLEND_WEIGHTS = 2
_SAFE_INTEGER = 2**53 - 1
_INITIAL_MAX = 1.1754943508222875e-38


def _fail(message: str) -> NoReturn:
    raise StageModelError(f"Stage model: {message}")


def _is_safe_integer(value: object) -> bool:
    return type(value) is int and abs(value) <= _SAFE_INTEGER


def _as_float(word: int) -> float:
    return struct.unpack("<f", struct.pack("<I", word & 0xFFFFFFFF))[0]


def _words(fields: Mapping[str, Any], key: str, length: int) -> list[float]:
    value = fields.get(key)
    words = value.get("words") if isinstance(value, Mapping) else None
    if not isinstance(words, list) or len(words) != length:
        _fail(f"node: {key}")
    return [_as_float(int(word)) for word in words]


def _reference(fields: Mapping[str, Any], key: str) -> int:
    value = fields.get(key)
    reference = value.get("ref") if isinstance(value, Mapping) else None
    if type(reference) is not int:
        _fail(f"node: {key}")
    return reference


def stage_provider_nodes(model: Any) -> tuple[int, ...]:
    by_ref = {node.ref: index for index, node in enumerate(model.nodes)}
    if len(by_ref) != len(model.nodes) or any(
        not _is_safe_integer(node.ref) or node.ref <= 0 for node in model.nodes
    ):
        _fail("invalid or duplicate node ref")

    def ref(index: int, key: str) -> int:
        value = _reference(model.nodes[index].fields, key)
        if not _is_safe_integer(value) or value < 0:
            _fail(f"invalid node {key}")
        return value

    roots: list[int] = []
    for index, node in enumerate(model.nodes):
        name = node.fields.get("_name")
        if not isinstance(name, str):
            _fail("invalid provider name")
        if ref(index, "_parent") == 0:
            roots.append(index)
    if len(roots) != 1:
        _fail("ambiguous scene roots")
    root = roots[0]
    if ref(root, "_sibling") != 0:
        _fail("ambiguous scene roots")
    providers: list[int] = []
    names: set[str] = set()
    seen: set[int] = set()
    stack: list[tuple[int, int]] = [(root, 0)]
    while stack:
        index, parent = stack.pop()
        node = model.nodes[index]
        if (seen and index in seen) or ref(index, "_parent") != parent:
            _fail("invalid scene hierarchy")
        if index in seen:
            _fail("invalid scene hierarchy")
        seen.add(index)
        name = str(node.fields["_name"])
        if name not in names:
            providers.append(index)
            names.add(name)
        children: list[int] = []
        siblings: set[int] = set()
        child = ref(index, "_child")
        while child != 0:
            child_index = by_ref.get(child)
            if child_index is None or child in siblings:
                _fail("invalid scene hierarchy")
            siblings.add(child)
            children.append(child_index)
            child = ref(child_index, "_sibling")
        for child_index in reversed(children):
            stack.append((child_index, node.ref))
    if len(seen) != len(model.nodes):
        _fail("disconnected scene nodes")
    return tuple(providers)


def compose_affine(first: Any, second: Any, output: np.ndarray) -> np.ndarray:
    for row in range(0, 12, 4):
        for column in range(4):
            output[row + column] = f32(
                f32(
                    f32(first[row + 3] * (1.0 if column == 3 else 0.0))
                    + f32(first[row + 2] * second[column + 8])
                )
                + f32(
                    f32(first[row + 1] * second[column + 4])
                    + f32(first[row] * second[column])
                )
            )
    return output


def provider_local(
    translation: Any,
    quaternion: Any,
    scale: Any,
    output: np.ndarray | None = None,
) -> np.ndarray:
    result = np.zeros(12, dtype=np.float32) if output is None else output
    xx = f32(quaternion[0] * quaternion[0])
    yy = f32(quaternion[1] * quaternion[1])
    zz = f32(quaternion[2] * quaternion[2])
    yx = f32(quaternion[1] * quaternion[0])
    zy = f32(quaternion[2] * quaternion[1])
    xz = f32(quaternion[0] * quaternion[2])
    wz = f32(quaternion[3] * quaternion[2])
    wx = f32(quaternion[3] * quaternion[0])
    wy = f32(quaternion[3] * quaternion[1])
    result[0] = f32(f32(1.0 - f32(f32(zz + yy) * 2.0)) * scale[0])
    result[1] = f32(f32(f32(yx - wz) * 2.0) * scale[1])
    result[2] = f32(f32(f32(xz + wy) * 2.0) * scale[2])
    result[3] = translation[0]
    result[4] = f32(f32(f32(yx + wz) * 2.0) * scale[0])
    result[5] = f32(f32(1.0 - f32(f32(xx + zz) * 2.0)) * scale[1])
    result[6] = f32(f32(f32(zy - wx) * 2.0) * scale[2])
    result[7] = translation[1]
    result[8] = f32(f32(f32(xz - wy) * 2.0) * scale[0])
    result[9] = f32(f32(f32(zy + wx) * 2.0) * scale[1])
    result[10] = f32(f32(1.0 - f32(f32(yy + xx) * 2.0)) * scale[2])
    result[11] = translation[2]
    return result


def invert_affine(matrix: Any, output: np.ndarray | None = None) -> np.ndarray:
    result = np.zeros(12, dtype=np.float32) if output is None else output
    a, b, c, tx = matrix[0], matrix[1], matrix[2], matrix[3]
    d, e, h, ty = matrix[4], matrix[5], matrix[6], matrix[7]
    g, j, k, tz = matrix[8], matrix[9], matrix[10], matrix[11]
    determinant = f32(
        f32(f32(f32(f32(a * e) * k) + f32(f32(b * h) * g)) + f32(f32(c * d) * j))
        - f32(f32(a * h) * j)
    )
    det = f32(f32(determinant - f32(f32(d * b) * k)) - f32(f32(c * e) * g))
    if abs(det) > 1.1920928955078125e-7:
        reciprocal = f32(1.0 / det)
        result[0] = f32(f32(f32(k * e) - f32(j * h)) * reciprocal)
        result[1] = f32(f32(f32(j * c) - f32(k * b)) * reciprocal)
        result[2] = f32(f32(f32(h * b) - f32(e * c)) * reciprocal)
        result[4] = f32(f32(f32(g * h) - f32(k * d)) * reciprocal)
        result[5] = f32(f32(f32(k * a) - f32(g * c)) * reciprocal)
        result[6] = f32(f32(f32(d * c) - f32(h * a)) * reciprocal)
        result[8] = f32(f32(f32(j * d) - f32(g * e)) * reciprocal)
        result[9] = f32(f32(f32(g * b) - f32(j * a)) * reciprocal)
        result[10] = f32(f32(f32(e * a) - f32(d * b)) * reciprocal)
    else:
        result.fill(0.0)
        result[0] = result[5] = result[10] = 1.0
    for row in range(0, 12, 4):
        result[row + 3] = f32(
            f32(-f32(result[row] * tx) - f32(result[row + 1] * ty))
            - f32(result[row + 2] * tz)
        )
    return result


def rest_pose(model: Any) -> list[np.ndarray]:
    providers = stage_provider_nodes(model)
    by_name = {model.nodes[index].fields["_name"]: index for index in providers}
    by_ref = {node.ref: node for node in model.nodes}
    worlds: list[np.ndarray | None] = [None] * len(model.nodes)
    for index in providers:
        node = model.nodes[index]
        local = provider_local(
            _words(node.fields, "_translation", 3),
            _words(node.fields, "_quaternion", 4),
            _words(node.fields, "_scale", 3),
        )
        parent_ref = _reference(node.fields, "_parent")
        parent_node = by_ref.get(parent_ref)
        parent = (
            -1
            if parent_ref == 0
            else by_name.get(
                parent_node.fields.get("_name") if parent_node is not None else None,
                -2,
            )
        )
        if parent == -2 or (parent >= 0 and worlds[parent] is None):
            _fail("node: parent order")
        worlds[index] = (
            local
            if parent < 0
            else compose_affine(
                worlds[parent],
                local,
                np.zeros(12, dtype=np.float32),
            )
        )
    for index, node in enumerate(model.nodes):
        worlds[index] = worlds[by_name[node.fields["_name"]]]
    return [world for world in worlds if world is not None]


@dataclass(frozen=True, slots=True)
class StageShapeSkin:
    bones: tuple[int, ...]
    binds: tuple[np.ndarray, ...]
    adjustment: int | None
    influences: int


@dataclass(frozen=True, slots=True)
class StageSkinBounds:
    center: np.ndarray
    size: np.ndarray
    sphere: np.ndarray


def _shape_bone_names(shape: Any) -> list[str] | None:
    if not any(element.semantic == _BLEND_WEIGHTS for element in shape.layout):
        return None
    field = shape.fields.get("_blendTargetName")
    raw = field.get("raw") if isinstance(field, Mapping) else None
    if not isinstance(raw, str):
        raise StageModelError(f"Stage skin {shape.name}: no blend targets")
    pairs = re.findall(r"..", raw)
    data = bytes(int(pair, 16) for pair in pairs)
    if len(data) < 4:
        raise StageModelError(f"Stage skin {shape.name}: no blend targets")
    count = struct.unpack_from("<I", data, 0)[0]
    names: list[str] = []
    at = 4
    for _ in range(count):
        if at + 2 > len(data):
            raise StageModelError(f"Stage skin {shape.name}: no blend targets")
        length = struct.unpack_from("<H", data, at)[0]
        at += 2
        end = at + length
        if end > len(data):
            raise StageModelError(f"Stage skin {shape.name}: no blend targets")
        while end > at and data[end - 1] == 0:
            end -= 1
        names.append(data[at:end].decode("latin1"))
        at += length
    return names


def stage_shape_skin(model: Any, shape: Any) -> StageShapeSkin | None:
    target_names = _shape_bone_names(shape)
    if target_names is None:
        return None
    providers = stage_provider_nodes(model)
    provider_by_name = {
        model.nodes[index].fields["_name"]: (index, provider)
        for provider, index in enumerate(providers)
    }
    by_name: dict[str, tuple[int, int, int]] = {}
    for bind_node, node in enumerate(model.nodes):
        name = node.fields.get("_fullName")
        if not isinstance(name, str) or name in by_name:
            raise StageModelError(f"Stage skin {shape.name}: ambiguous node name")
        provider_node, provider = provider_by_name[str(node.fields["_name"])]
        by_name[name] = (provider_node, provider, bind_node)
    mesh_bind = _words(shape.fields, "_meshBindMatrix", 12)
    targets: list[tuple[int, int, int]] = []
    for name in target_names:
        found = by_name.get(name)
        if found is None:
            raise StageModelError(f"Stage skin {shape.name}: bone {name}")
        targets.append(found)
    bones = tuple(target[0] for target in targets)
    binds = tuple(
        compose_affine(
            _words(model.nodes[bind_node].fields, "_mtxBind", 12),
            mesh_bind,
            np.zeros(12, dtype=np.float32),
        )
        for _, _, bind_node in targets
    )
    adjustment: int | None = None
    if len(bones) >= 32:
        first = min(target[1] for target in targets)
        if first != 0 and first < 0xFFFFFF:
            adjustment = providers[first]
    influences = (
        4
        if any(element.semantic == _SECOND_BLEND_WEIGHTS for element in shape.layout)
        else 2
    )
    return StageShapeSkin(bones, binds, adjustment, influences)


def skin_mesh_world(
    skin: StageShapeSkin,
    worlds: list[np.ndarray],
    mesh_world: np.ndarray,
) -> np.ndarray:
    if skin.adjustment is None:
        return mesh_world
    return compose_affine(
        mesh_world,
        worlds[skin.adjustment],
        np.zeros(12, dtype=np.float32),
    )


def skin_palette(
    skin: StageShapeSkin,
    worlds: list[np.ndarray],
    mesh_world: np.ndarray,
    output: np.ndarray,
) -> None:
    inverse_mesh = invert_affine(mesh_world)
    relative = np.zeros(12, dtype=np.float32)
    result = np.zeros(12, dtype=np.float32)
    for index, bone in enumerate(skin.bones):
        compose_affine(inverse_mesh, worlds[bone], relative)
        compose_affine(relative, skin.binds[index], result)
        output[index * 12 : index * 12 + 12] = result


def skin_bounds(
    skin: StageShapeSkin,
    worlds: list[np.ndarray],
    mesh_world: np.ndarray,
    source_center: Any,
    source_size: Any,
) -> StageSkinBounds | None:
    """以源包围盒并集全部骨骼位置，返回 draw-local center/size/sphere。"""
    if not skin.bones:
        return None
    inverse = invert_affine(mesh_world)
    relative = np.zeros(12, dtype=np.float32)
    minimum = [float(np.finfo(np.float32).max)] * 3
    maximum = [_INITIAL_MAX] * 3
    for bone in skin.bones:
        compose_affine(inverse, worlds[bone], relative)
        for axis in range(3):
            value = float(relative[axis * 4 + 3])
            minimum[axis] = min(value, minimum[axis])
            maximum[axis] = max(value, maximum[axis])
    center = np.zeros(3, dtype=np.float32)
    size = np.zeros(3, dtype=np.float32)
    half = [0.0] * 3
    for axis in range(3):
        extent = f32(float(source_size[axis]) * 0.5)
        low = min(f32(float(source_center[axis]) - extent), minimum[axis])
        high = max(f32(extent + float(source_center[axis])), maximum[axis])
        half[axis] = f32(f32(high - low) * 0.5)
        center[axis] = f32(f32(high + low) * 0.5)
        size[axis] = f32(half[axis] * 2.0)
    radius = f32(
        math.sqrt(
            f32(f32(half[0] * half[0]) + f32(half[1] * half[1]))
            + f32(half[2] * half[2])
        )
    )
    return StageSkinBounds(
        center=center,
        size=size,
        sphere=np.asarray(
            (center[0], center[1], center[2], radius),
            dtype=np.float32,
        ),
    )


def skin_world_sphere(sphere: Any, world: Any) -> np.ndarray:
    """用 bone/joint world 变换 sphere 中心，并保留 draw-local 半径。"""
    result = np.zeros(4, dtype=np.float32)
    for axis in range(3):
        row = axis * 4
        result[axis] = f32(
            f32(f32(world[row + 1] * sphere[1]) + f32(world[row] * sphere[0]))
            + f32(world[row + 2] * sphere[2])
            + world[row + 3]
        )
    result[3] = sphere[3]
    return result


__all__ = [
    "StageShapeSkin",
    "StageSkinBounds",
    "compose_affine",
    "invert_affine",
    "provider_local",
    "rest_pose",
    "skin_bounds",
    "skin_mesh_world",
    "skin_palette",
    "skin_world_sphere",
    "stage_provider_nodes",
    "stage_shape_skin",
]
