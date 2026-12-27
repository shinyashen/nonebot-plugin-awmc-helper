"""落雪 ``math/matrix.ts`` 的公开 affine/billboard 合同。

所有运算继续委托给 :mod:`effects_math` 的逐项 binary32 实现。可变输出参数
沿用上游 ``out`` 习惯；省略时直接返回新矩阵，便于 Python 调用方使用。
"""

from __future__ import annotations

from dataclasses import dataclass

from . import effects_math as _effects_math
from .effects_math import Matrix


@dataclass(frozen=True, slots=True)
class EffectCamera:
    """effect billboard 所需的相机位置与 up 向量。"""

    position: tuple[float, float, float] = (0.0, 0.0, 1000.0)
    up: tuple[float, float, float] = (0.0, 1.0, 0.0)


def _write_out(values: Matrix, out: Matrix | None) -> Matrix:
    if out is None:
        return values
    out[:] = values
    return out


def set_identity(out: Matrix | None = None) -> Matrix:
    """写入或返回 affine identity。"""
    return _write_out(_effects_math.identity(), out)


def multiply_affine(
    a: Matrix,
    b: Matrix,
    out: Matrix | None = None,
) -> Matrix:
    """返回 ``a`` 后应用 ``b`` 的 affine 乘积。"""
    return _write_out(_effects_math.multiply_affine(a, b), out)


def inverse_affine(a: Matrix, out: Matrix | None = None) -> Matrix:
    """返回 affine 逆矩阵；奇异线性部分写为零矩阵。"""
    return _write_out(_effects_math.inverse_affine(a), out)


def request_matrix(
    position: tuple[float, float, float],
    scale: tuple[float, float, float],
    mirror: bool,
    out: Matrix | None = None,
) -> Matrix:
    """构造先缩放、后平移的请求矩阵。"""
    return _write_out(
        _effects_math.request_matrix(position, scale, mirror),
        out,
    )


multiply_diagonal_translation = _effects_math.multiply_diagonal_translation
translate = _effects_math.translate
scale_by = _effects_math.scale
rotate_codes = _effects_math.rotate_codes
rotate_degrees = _effects_math.rotate_degrees
normalize3 = _effects_math.normalize3


def billboard(matrix: Matrix, camera: EffectCamera) -> None:
    """用相机位置与 up 向量替换矩阵旋转列。"""
    _effects_math.billboard(matrix, camera.position, camera.up)


def camera_facing(matrix: Matrix, camera: EffectCamera) -> None:
    """将局部 +Z 轴转向相机并合成到当前矩阵。"""
    _effects_math.camera_facing(matrix, camera.position)


__all__ = [
    "EffectCamera",
    "Matrix",
    "billboard",
    "camera_facing",
    "inverse_affine",
    "multiply_affine",
    "multiply_diagonal_translation",
    "normalize3",
    "request_matrix",
    "rotate_codes",
    "rotate_degrees",
    "scale_by",
    "set_identity",
    "translate",
]
