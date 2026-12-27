"""AFB effect 使用的 binary32 数学原语。

逐项对应上游：

* ``math/trig.ts``：16-bit angle code 的多项式 sin/cos。
* ``math/matrix.ts``：affine 矩阵、欧拉旋转、billboard 与 camera-facing。

上游每一步 ``Math.fround`` 都可能改变后续分支，因此这里不把表达式合并成
Python 双精度公式。
"""

from __future__ import annotations

import math
import struct

Matrix = list[float]

DEGREES_TO_ANGLE_CODE = 182.04444885253906
_ANGLE_CODE_TO_RADIANS = 0.0000958738019107841
_SIN_LINEAR = 0.1666666716337204
_SIN_CUBIC = 0.008333333767950535
_COS_QUADRATIC = 0.0416666679084301
_COS_QUARTIC = 0.0013888889225199819
_EPSILON = 0.0000001


def f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _radians(value: int) -> float:
    return f32(f32(value) * _ANGLE_CODE_TO_RADIANS)


def _sin_polynomial(value: float) -> float:
    square = f32(value * value)
    return f32(
        f32(1 - f32(f32(_SIN_LINEAR - f32(square * _SIN_CUBIC)) * square)) * value
    )


def _cos_polynomial(value: float) -> float:
    square = f32(value * value)
    return f32(
        f32(
            f32(f32(f32(_COS_QUADRATIC - f32(square * _COS_QUARTIC)) * square) - 0.5)
            * square
        )
        + 1
    )


def sin_cos_angle_code(angle: int) -> tuple[float, float]:
    """上游 ``trig.ts::sinCosAngleCode``，返回 ``(sin, cos)``。"""
    value = int(angle)
    low = value & 0xFFFF
    quadrant = value & 0xE000
    if quadrant > 0x8000:
        if quadrant == 0xE000:
            x = _radians(low - 0x10000)
            return _sin_polynomial(x), _cos_polynomial(x)
        x = _radians(low - 0xC000)
        return -_cos_polynomial(x), _sin_polynomial(x)
    if quadrant in {0x8000, 0x6000}:
        x = _radians(low - 0x8000)
        return -_sin_polynomial(x), -_cos_polynomial(x)
    if quadrant in {0x2000, 0x4000}:
        x = _radians(low - 0x4000)
        return _cos_polynomial(x), -_sin_polynomial(x)
    x = _radians(low)
    return _sin_polynomial(x), _cos_polynomial(x)


def identity() -> Matrix:
    return [
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
    ]


def multiply_affine(a: Matrix, b: Matrix) -> Matrix:
    """返回 ``a`` 后应用 ``b`` 的上游 affine 乘积。"""
    out = [0.0] * 16
    out[15] = 1.0
    for column in range(4):
        for row in range(3):
            value = f32(
                f32(f32(a[row + 4] * b[column * 4 + 1]) + f32(a[row] * b[column * 4]))
                + f32(a[row + 8] * b[column * 4 + 2])
            )
            out[column * 4 + row] = f32(value + a[row + 12]) if column == 3 else value
    return out


def inverse_affine(a: Matrix) -> Matrix:
    c0 = f32(f32(a[10] * a[5]) - f32(a[6] * a[9]))
    c1 = f32(f32(a[2] * a[9]) - f32(a[10] * a[1]))
    c2 = f32(f32(a[6] * a[1]) - f32(a[2] * a[5]))
    determinant = f32(f32(f32(c1 * a[4]) + f32(c0 * a[0])) + f32(c2 * a[8]))
    if abs(determinant) < _EPSILON:
        return [0.0] * 16
    reciprocal = f32(1 / determinant)
    out = identity()
    out[0] = f32(reciprocal * c0)
    out[1] = f32(reciprocal * c1)
    out[2] = f32(reciprocal * c2)
    out[4] = -f32(f32(f32(a[10] * a[4]) - f32(a[6] * a[8])) * reciprocal)
    out[8] = f32(f32(f32(a[9] * a[4]) - f32(a[5] * a[8])) * reciprocal)
    out[5] = f32(f32(f32(a[10] * a[0]) - f32(a[2] * a[8])) * reciprocal)
    out[9] = -f32(f32(f32(a[9] * a[0]) - f32(a[1] * a[8])) * reciprocal)
    out[6] = -f32(f32(f32(a[6] * a[0]) - f32(a[2] * a[4])) * reciprocal)
    out[10] = f32(f32(f32(a[5] * a[0]) - f32(a[1] * a[4])) * reciprocal)
    for row in range(3):
        out[12 + row] = f32(
            f32(-f32(out[row] * a[12]) - f32(out[4 + row] * a[13]))
            - f32(out[8 + row] * a[14])
        )
    return out


def request_matrix(
    position: tuple[float, float, float],
    scale: tuple[float, float, float],
    mirror: bool,
) -> Matrix:
    out = identity()
    for row in range(3):
        out[12 + row] = f32(
            f32(
                f32(f32(out[row] * position[0]) + f32(out[row + 4] * position[1]))
                + f32(out[row + 8] * position[2])
            )
            + out[12 + row]
        )
    sx = f32(scale[0] * -1) if mirror else scale[0]
    for column in range(3):
        for row in range(3):
            out[column * 4 + row] = f32(
                out[column * 4 + row] * (sx if column == 0 else scale[column])
            )
    return out


def multiply_diagonal_translation(
    matrix: Matrix,
    x_scale: float,
    y_scale: float,
    z_scale: float,
    x: float,
    y: float,
    z: float,
) -> None:
    for row in range(3):
        mx = matrix[row]
        my = matrix[row + 4]
        mz = matrix[row + 8]
        translation = matrix[row + 12]
        x0 = f32(mx * 0)
        y0 = f32(my * 0)
        z0 = f32(mz * 0)
        matrix[row] = f32(f32(y0 + f32(mx * x_scale)) + z0)
        matrix[row + 4] = f32(f32(f32(my * y_scale) + x0) + z0)
        matrix[row + 8] = f32(f32(y0 + x0) + f32(mz * z_scale))
        matrix[row + 12] = f32(
            f32(f32(f32(my * y) + f32(mx * x)) + f32(mz * z)) + translation
        )
    matrix[3] = matrix[7] = matrix[11] = 0.0
    matrix[15] = 1.0


_multiply_diagonal_translation = multiply_diagonal_translation


def translate(matrix: Matrix, x: float, y: float, z: float) -> None:
    multiply_diagonal_translation(matrix, 1.0, 1.0, 1.0, x, y, z)


def scale(matrix: Matrix, x: float, y: float, z: float) -> None:
    multiply_diagonal_translation(matrix, x, y, z, 0.0, 0.0, 0.0)


def rotate_codes(matrix: Matrix, codes: tuple[int, int, int]) -> None:
    for axis in range(2, -1, -1):
        if codes[axis] == 0:
            continue
        sine, cosine = sin_cos_angle_code(codes[axis])
        a = 4 if axis == 0 else 0
        b = 4 if axis == 2 else 8
        for row in range(3):
            x = matrix[a + row]
            y = matrix[b + row]
            if axis == 1:
                matrix[a + row] = f32(f32(x * cosine) - f32(y * sine))
                matrix[b + row] = f32(f32(x * sine) + f32(y * cosine))
            else:
                matrix[a + row] = f32(f32(y * sine) + f32(x * cosine))
                matrix[b + row] = f32(f32(y * cosine) - f32(x * sine))


def rotate_degrees(matrix: Matrix, x: float, y: float, z: float) -> None:
    codes = tuple(
        int(f32(f32(value % 360) * DEGREES_TO_ANGLE_CODE)) for value in (x, y, z)
    )
    rotate_codes(matrix, codes)  # type: ignore[arg-type]


def normalize3(values: list[float]) -> None:
    squared = f32(
        f32(f32(values[0] * values[0]) + f32(values[1] * values[1]))
        + f32(values[2] * values[2])
    )
    if abs(squared) < _EPSILON or abs(f32(squared - 1)) < _EPSILON:
        return
    factor = f32(1 / f32(math.sqrt(squared)))
    for axis in range(3):
        values[axis] = f32(values[axis] * factor)


_normalize3 = normalize3


def billboard(
    matrix: Matrix, position: tuple[float, float, float], up: tuple[float, float, float]
) -> None:
    z = [f32(position[index] - matrix[12 + index]) for index in range(3)]
    normalize3(z)
    x = [
        f32(f32(up[1] * z[2]) - f32(up[2] * z[1])),
        f32(f32(up[2] * z[0]) - f32(up[0] * z[2])),
        f32(f32(up[0] * z[1]) - f32(up[1] * z[0])),
    ]
    normalize3(x)
    for index in range(3):
        matrix[index] = x[index]
        matrix[4 + index] = up[index]
        matrix[8 + index] = z[index]


def camera_facing(matrix: Matrix, position: tuple[float, float, float]) -> None:
    inverse = inverse_affine(matrix)
    dx = f32(position[0] - matrix[12])
    dy = f32(position[1] - matrix[13])
    dz = f32(position[2] - matrix[14])
    target = [
        f32(
            f32(f32(inverse[row + 4] * dy) + f32(inverse[row] * dx))
            + f32(inverse[row + 8] * dz)
        )
        for row in range(3)
    ]
    normalize3(target)
    rotation = identity()
    root = f32(math.sqrt(f32(f32(target[2] + target[2]) + 2)))
    if root >= f32(0.01):
        reciprocal = f32(1 / root)
        x = f32(reciprocal * f32(f32(target[1] * 1) - f32(target[2] * 0)))
        y = f32(reciprocal * f32(f32(0 * target[2]) - f32(target[0] * 1)))
        z = f32(reciprocal * f32(f32(target[0] * 0) - f32(0 * target[1])))
        w = f32(root * 0.5)
        xy = f32(y * x)
        zz2 = f32(f32(z * z) + f32(z * z))
        yy2 = f32(f32(y * y) + f32(y * y))
        xx2 = f32(f32(x * x) + f32(x * x))
        wz = f32(w * z)
        wy = f32(w * y)
        zx = f32(z * x)
        zy = f32(z * y)
        wx = f32(w * x)
        rotation[0] = f32(1 - f32(yy2 + zz2))
        rotation[1] = f32(f32(xy - wz) + f32(xy - wz))
        rotation[4] = f32(f32(wz + wz) + f32(xy + xy))
        rotation[2] = f32(f32(wy + wy) + f32(zx + zx))
        rotation[8] = f32(f32(zx - wy) + f32(zx - wy))
        rotation[5] = f32(1 - f32(xx2 + zz2))
        rotation[10] = f32(1 - f32(xx2 + yy2))
        rotation[6] = f32(f32(zy - wx) + f32(zy - wx))
        rotation[9] = f32(f32(wx + wx) + f32(zy + zy))
    else:
        rotation[5] = -1.0
        rotation[10] = -1.0
    composed = [0.0] * 9
    for column in range(3):
        for row in range(3):
            composed[column * 3 + row] = f32(
                f32(
                    f32(matrix[row + 4] * rotation[column * 4 + 1])
                    + f32(matrix[row] * rotation[column * 4])
                )
                + f32(matrix[row + 8] * rotation[column * 4 + 2])
            )
    for column in range(3):
        for row in range(3):
            matrix[column * 4 + row] = composed[column * 3 + row]


__all__ = [
    "DEGREES_TO_ANGLE_CODE",
    "Matrix",
    "billboard",
    "camera_facing",
    "f32",
    "identity",
    "inverse_affine",
    "multiply_affine",
    "multiply_diagonal_translation",
    "normalize3",
    "request_matrix",
    "rotate_codes",
    "rotate_degrees",
    "scale",
    "sin_cos_angle_code",
    "translate",
]
