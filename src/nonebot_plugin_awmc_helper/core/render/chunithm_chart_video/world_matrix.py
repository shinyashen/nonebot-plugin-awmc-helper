"""落雪 ``notes/worldMatrix.ts`` 的 3×4 affine 世界矩阵组合。"""

from __future__ import annotations

import math
from collections.abc import Sequence

import numpy as np

IDENTITY = (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0)
_SMALLEST_NORMAL = 2.0**-126


class WorldMatrixError(ValueError):
    """矩阵操作数或结果超出参考 f32 有限正规域。"""


def _finite_f32(value: float, label: str, index: int) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise WorldMatrixError(f"{label}[{index}] must be finite")
    rounded = float(np.float32(number))
    if rounded != number:
        raise WorldMatrixError(f"{label}[{index}] must be an exact float32")
    return number


def _normal(value: float) -> float:
    if not math.isfinite(value) or (value != 0 and abs(value) < _SMALLEST_NORMAL):
        raise WorldMatrixError("A product must be a finite normal float32 or zero")
    return value


def _f(value: float) -> float:
    rounded = float(np.float32(_normal(value)))
    return _normal(rounded)


def affine(
    values: Sequence[float] | None,
    label: str,
) -> tuple[float, ...]:
    """读取并校验恰好十二个有限、精确的 f32。"""
    if values is None or len(values) != 12:
        count = 0 if values is None else len(values)
        raise WorldMatrixError(f"{label} must hold twelve values, got {count}")
    return tuple(_finite_f32(float(values[index]), label, index) for index in range(12))


def _check_affine(
    values: Sequence[float] | np.ndarray,
    label: str,
) -> None:
    if len(values) != 12:
        raise WorldMatrixError(f"{label} must hold twelve values, got {len(values)}")
    for index in range(12):
        _finite_f32(float(values[index]), label, index)


def multiply_affine(
    left: Sequence[float] | np.ndarray,
    right: Sequence[float] | np.ndarray,
    out: np.ndarray | None = None,
) -> np.ndarray:
    """按上游逐乘积/逐对求和舍入顺序相乘。"""
    _check_affine(left, "The left transform")
    _check_affine(right, "The right transform")
    if out is None:
        output = np.empty(12, dtype="f4")
    else:
        output = out
        if output.shape != (12,):
            raise WorldMatrixError(
                f"The output matrix must hold twelve values, got {output.shape}"
            )
    for row in range(0, 12, 4):
        for column in range(4):
            first = _f(float(left[row + 3]) * (1.0 if column == 3 else 0.0))
            second = _f(float(left[row + 2]) * float(right[8 + column]))
            third = _f(float(left[row + 1]) * float(right[4 + column]))
            fourth = _f(float(left[row]) * float(right[column]))
            output[row + column] = np.float32(
                _f(_f(first + second) + _f(third + fourth))
            )
    return output


def compose_world_matrix(
    note: Sequence[float] | np.ndarray,
    mesh_matrix: Sequence[float] | np.ndarray | None,
    out: np.ndarray | None = None,
) -> np.ndarray:
    return multiply_affine(
        note,
        IDENTITY if mesh_matrix is None else mesh_matrix,
        out,
    )


__all__ = [
    "IDENTITY",
    "WorldMatrixError",
    "affine",
    "compose_world_matrix",
    "multiply_affine",
]
