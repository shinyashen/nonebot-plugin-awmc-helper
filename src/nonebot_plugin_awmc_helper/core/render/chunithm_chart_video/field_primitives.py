"""落雪 ``field/{matrices,wall,order}.ts`` 的公开纯语义。"""

from __future__ import annotations

import math
import struct
from typing import Any
from dataclasses import dataclass
from collections.abc import Sequence

import numpy as np

from .sort_depth import (
    SortDepthCamera,
    SortDepthEnvironment,
    create_sort_depth_camera,
)

_COLOR_AT = (14, 13, 12, 15)
_Z_OFFSET = 8


@dataclass(frozen=True, slots=True)
class FieldWallData:
    """Field wall 模板、可选 z 位模式和顶点布局。"""

    template: bytes
    z_bits: Sequence[int]
    stride: int
    count: int


@dataclass(frozen=True, slots=True)
class FieldWallAttributes:
    """解包后的 wall 顶点属性。"""

    a_position: np.ndarray
    a_color: np.ndarray
    a_uv0: np.ndarray


@dataclass(frozen=True, slots=True)
class FieldFrame:
    """Field 每帧绘制输入。"""

    view: Sequence[float]
    projection: Sequence[float]
    view_projection: Sequence[float]
    environment: Any
    wall_raw_id: int
    mask_shown: bool
    divider_row: int
    divider_color: int
    bar_positions: Sequence[float] | None = None


def matrix_to_webgl(matrix: Sequence[float]) -> np.ndarray:
    """把行主序 4×4 矩阵转置为 WebGL 列主序 binary32 数组。"""
    if len(matrix) != 16 or not all(math.isfinite(float(v)) for v in matrix):
        raise TypeError("需要有限的 4×4 矩阵")
    return np.asarray(
        [matrix[(index % 4) * 4 + index // 4] for index in range(16)],
        dtype=np.float32,
    )


def affine_to_webgl(matrix: Sequence[float]) -> np.ndarray:
    """把行主序 3×4 仿射矩阵补成列主序 4×4。"""
    if len(matrix) != 12 or not all(math.isfinite(float(v)) for v in matrix):
        raise TypeError("需要有限的 3×4 矩阵")
    return np.asarray(
        [
            matrix[0],
            matrix[4],
            matrix[8],
            0,
            matrix[1],
            matrix[5],
            matrix[9],
            0,
            matrix[2],
            matrix[6],
            matrix[10],
            0,
            matrix[3],
            matrix[7],
            matrix[11],
            1,
        ],
        dtype=np.float32,
    )


def wall_z(wall: FieldWallData, raw_id: int) -> float:
    """读取一个 wall 位置选择项的 binary32 z。"""
    if type(raw_id) is not int or not 0 <= raw_id < len(wall.z_bits):
        raise ValueError("FieldWall rawId must be 0..16")
    return struct.unpack(
        "<f",
        struct.pack("<I", int(wall.z_bits[raw_id]) & 0xFFFFFFFF),
    )[0]


def wall_vertex_bytes(wall: FieldWallData, raw_id: int) -> bytes:
    """复制 wall 模板并把每个顶点 z 替换为所选值。"""
    z = wall_z(wall, raw_id)
    output = bytearray(wall.template)
    for offset in range(_Z_OFFSET, len(output), wall.stride):
        struct.pack_into("<f", output, offset, z)
    return bytes(output)


def wall_attributes(wall: FieldWallData, raw_id: int) -> FieldWallAttributes:
    """把选定 wall 顶点拆成 position/color/uv 三个属性数组。"""
    vertices = wall_vertex_bytes(wall, raw_id)
    positions = np.zeros(wall.count * 3, dtype=np.float32)
    colors = np.zeros(wall.count * 4, dtype=np.float32)
    uvs = np.zeros(wall.count * 2, dtype=np.float32)
    for index in range(wall.count):
        offset = index * wall.stride
        for component in range(3):
            positions[index * 3 + component] = struct.unpack_from(
                "<f", vertices, offset + component * 4
            )[0]
        for component, at in enumerate(_COLOR_AT):
            colors[index * 4 + component] = np.float32(vertices[offset + at] / 255)
        uvs[index * 2] = struct.unpack_from("<f", vertices, offset + 16)[0]
        uvs[index * 2 + 1] = struct.unpack_from("<f", vertices, offset + 20)[0]
    return FieldWallAttributes(positions, colors, uvs)


def field_frame_depths(frame: FieldFrame) -> SortDepthCamera:
    """创建当前 Field 帧的排序深度相机。"""
    environment = frame.environment
    if isinstance(environment, SortDepthEnvironment):
        env = environment
    elif isinstance(environment, dict):
        env = SortDepthEnvironment(
            fpcw=int(environment["fpcw"]),
            mxcsr=int(environment["mxcsr"]),
        )
    else:
        env = SortDepthEnvironment(
            fpcw=int(getattr(environment, "fpcw")),
            mxcsr=int(getattr(environment, "mxcsr")),
        )
    return create_sort_depth_camera(
        frame.view,
        frame.projection,
        env,
    )


def primitive_depth(
    depths: SortDepthCamera,
    sort_position: Sequence[float],
    sort_distance_offset: float,
) -> float:
    """计算 Field primitive 排序深度。"""
    return depths.primitive(sort_position, sort_distance_offset)


def model_depth(
    depths: SortDepthCamera,
    world_3x4: Sequence[float],
    sort_distance_offset: float,
) -> float:
    """计算 Field 模型排序深度。"""
    return depths.model(world_3x4, sort_distance_offset)


__all__ = [
    "FieldFrame",
    "FieldWallAttributes",
    "FieldWallData",
    "affine_to_webgl",
    "field_frame_depths",
    "matrix_to_webgl",
    "model_depth",
    "primitive_depth",
    "wall_attributes",
    "wall_vertex_bytes",
    "wall_z",
]
