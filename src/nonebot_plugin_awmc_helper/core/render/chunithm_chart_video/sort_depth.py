"""Field draw 的 binary32 排序深度。

逐步骤对应落雪 ``render/sortDepth.ts``。排序矩阵必须由 Field camera 源提供；
本模块不接受从最终 view-projection 反推的 cameraA/cameraB。
"""

from __future__ import annotations

import math
from typing import Protocol
from dataclasses import dataclass
from collections.abc import Sequence

import numpy as np

SMALLEST_NORMAL = 2.0**-126
ROUNDS_TO_INFINITY = 2.0**128 - 2.0**103
SUPPORTED_FPCW = frozenset((0x007F, 0x027F, 0x037F))
SUPPORTED_MXCSR = 0x1F80


class SortDepthError(ValueError):
    """输入超出参考排序实现支持的浮点域。"""


@dataclass(frozen=True, slots=True)
class SortDepthEnvironment:
    fpcw: int
    mxcsr: int


class SortDepthCamera(Protocol):
    def model(self, joint_matrix_3x4: Sequence[float], offset: float) -> float:
        """从模型关节矩阵 translation 与 material offset 求深度。"""
        raise NotImplementedError

    def primitive(self, sort_position: Sequence[float], offset: float) -> float:
        """从 primitive sort position 与 offset 求深度。"""
        raise NotImplementedError


def _normal(value: float) -> float:
    if not math.isfinite(value):
        raise SortDepthError("排序运算仅支持有限正规数和零")
    if value != 0 and abs(value) < SMALLEST_NORMAL:
        raise SortDepthError("排序运算仅支持有限正规数和零")
    return value


def _step(value: float) -> float:
    magnitude = abs(value)
    if value != 0 and not SMALLEST_NORMAL <= magnitude < ROUNDS_TO_INFINITY:
        raise SortDepthError("排序运算仅支持有限正规数和零")
    rounded = float(np.float32(value))
    if not math.isfinite(rounded) or (rounded != 0 and abs(rounded) < SMALLEST_NORMAL):
        raise SortDepthError("排序运算仅支持有限正规数和零")
    return rounded


def _element(value: float) -> float:
    if not math.isfinite(value) or float(np.float32(value)) != float(value):
        raise SortDepthError("需要原始有限 binary32 值")
    return _normal(float(value))


def _load_matrix(values: Sequence[float]) -> tuple[float, ...]:
    if len(values) != 16:
        raise SortDepthError("排序矩阵长度必须是 16")
    return tuple(_element(float(value)) for value in values)


@dataclass(frozen=True, slots=True)
class _Camera:
    a: tuple[float, ...]
    b: tuple[float, ...]

    def depth(
        self,
        x: float,
        y: float,
        z: float,
        offset: float,
        *,
        model: bool,
    ) -> float:
        a = self.a
        b = self.b
        q0 = _step(
            _step(_step(_step(a[1] * y) + _step(a[0] * x)) + _step(a[2] * z)) + a[3]
        )
        q1 = _step(
            _step(_step(_step(a[5] * y) + _step(a[4] * x)) + _step(a[6] * z)) + a[7]
        )
        q2 = _step(
            _step(_step(_step(a[9] * y) + _step(a[8] * x)) + _step(a[10] * z)) + a[11]
        )
        q3 = _step(
            _step(_step(_step(a[13] * y) + _step(a[12] * x)) + _step(a[14] * z)) + a[15]
        )
        depth_z = (
            _normal(float(np.float32(offset + q2))) if model else _step(offset + q2)
        )
        return _step(
            _step(_step(_step(b[9] * q1) + _step(b[8] * q0)) + _step(b[10] * depth_z))
            + _step(b[11] * q3)
        )

    def model(self, joint_matrix_3x4: Sequence[float], offset: float) -> float:
        if len(joint_matrix_3x4) != 12:
            raise SortDepthError("模型矩阵长度必须是 12")
        values = tuple(_element(float(value)) for value in joint_matrix_3x4)
        return self.depth(
            values[3],
            values[7],
            values[11],
            _element(float(offset)),
            model=True,
        )

    def primitive(self, sort_position: Sequence[float], offset: float) -> float:
        if len(sort_position) != 3:
            raise SortDepthError("primitive sort position 长度必须是 3")
        return self.depth(
            _element(float(sort_position[0])),
            _element(float(sort_position[1])),
            _element(float(sort_position[2])),
            _element(float(offset)),
            model=False,
        )


def create_sort_depth_camera(
    camera_a: Sequence[float],
    camera_b: Sequence[float],
    environment: SortDepthEnvironment,
) -> SortDepthCamera:
    """校验 environment 与两份 camera matrix 后创建排序查询器。"""
    if environment.fpcw not in SUPPORTED_FPCW or environment.mxcsr != SUPPORTED_MXCSR:
        raise SortDepthError("排序浮点环境超出已验证范围")
    return _Camera(_load_matrix(camera_a), _load_matrix(camera_b))


__all__ = [
    "SMALLEST_NORMAL",
    "SUPPORTED_FPCW",
    "SUPPORTED_MXCSR",
    "SortDepthCamera",
    "SortDepthEnvironment",
    "SortDepthError",
    "create_sort_depth_camera",
]
