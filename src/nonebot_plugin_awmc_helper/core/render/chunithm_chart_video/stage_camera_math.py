"""Stage/play camera 的 binary32 与 x87 扩展精度数学。

逐函数对应落雪 ``math/trig.ts``、``stage/camera/extended.ts``、
``stage/camera/arctangent.ts``、``stage/camera/math.ts`` 与
``stage/camera/inverse.ts``。
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass

import numpy as np

from . import stage_x87 as x87

DEGREES_TO_ANGLE_CODE = 182.04444885253906
ANGLE_CODE_TO_DEGREES = 0.0054931640625
DEGREES_TO_RADIANS = 0.01745329238474369
FAR_MINIMUM_GAP = 0.00009999999747378752

_EPSILON = 1.1920928955078125e-7
_LENGTH_TOLERANCE = 1.0000000116860974e-7
_ANGLE_CODE_TO_RADIANS = 0.0000958738019107841
_YAW_TO_ANGLE_CODE = 10430.3779296875
_PITCH_TO_ANGLE_CODE = -10430.3779296875
_SIN_CUBIC = 0.008333333767950535
_SIN_LINEAR = 0.1666666716337204
_COS_QUARTIC = 0.0013888889225199819
_COS_QUADRATIC = 0.0416666679084301
_TANGENT_INVERSE_PI = 0.3183098861837907
_TANGENT_PI = 3.141592653589793
_TANGENT_SPLIT = (0.0, 0.5, 0.25, 0.75, -0.5, -0.25, -0.75)
_TANGENT_COEFFICIENTS = (
    0.00003927832388331683,
    0.00009691537956929451,
    0.00023912911424355248,
    0.000590027440945586,
    0.0014558343870513183,
    0.003592128036572481,
    0.008863235529902197,
    0.021869488536155203,
    0.05396825396825397,
    0.13333333333333333,
    0.3333333333333333,
)
_IDENTITY = (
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
)


class StageCameraMathError(ValueError):
    """Stage 相机浮点环境或几何输入不合法。"""


@dataclass(frozen=True, slots=True)
class FloatEnv:
    fpcw: int
    mxcsr: int


Vec3 = tuple[float, float, float]
Mat4 = np.ndarray


def f32(value: float) -> float:
    with np.errstate(over="ignore", invalid="ignore"):
        return float(np.float32(value))


def _bits_to_float(bits: int) -> float:
    return struct.unpack("<f", struct.pack("<I", bits & 0xFFFFFFFF))[0]


def float_to_bits(value: float) -> int:
    return struct.unpack("<I", struct.pack("<f", f32(value)))[0]


def _to_int32(value: int) -> int:
    value &= 0xFFFFFFFF
    return value - 0x100000000 if value >= 0x80000000 else value


def _truncate_to_int32(value: float) -> int:
    if not (-2147483649.0 < value < 2147483648.0):
        return -2147483648
    return _to_int32(math.trunc(value))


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


def sin_cos_code(angle: int) -> tuple[float, float]:
    """计算 16 位角度码的 binary32 sine/cosine。"""
    value = _to_int32(angle)
    low = value & 0xFFFF
    quadrant = value & 0xE000

    def radians(number: int) -> float:
        return f32(f32(number) * _ANGLE_CODE_TO_RADIANS)

    if quadrant > 0x8000:
        if quadrant == 0xE000:
            argument = radians(low - 65536)
            return _sin_polynomial(argument), _cos_polynomial(argument)
        argument = radians(low - 49152)
        return -_cos_polynomial(argument), _sin_polynomial(argument)
    if quadrant in {0x8000, 0x6000}:
        argument = radians(low - 32768)
        return -_sin_polynomial(argument), -_cos_polynomial(argument)
    if quadrant in {0x2000, 0x4000}:
        argument = radians(low - 16384)
        return _cos_polynomial(argument), -_sin_polynomial(argument)
    argument = radians(low)
    return _sin_polynomial(argument), _cos_polynomial(argument)


def _isqrt(number: int) -> int:
    if number < 2:
        return number
    current = 1 << ((number.bit_length() >> 1) + 1)
    while True:
        following = (current + number // current) >> 1
        if following >= current:
            return current
        current = following


_ATAN_PRECISION = 448
_ATAN_SCALE = 1 << _ATAN_PRECISION


def _atan_small(value: int) -> int:
    square = (value * value) >> _ATAN_PRECISION
    term = value
    accumulator = 0
    index = 0
    while term:
        quotient = term // (2 * index + 1)
        accumulator += -quotient if index & 1 else quotient
        term = (term * square) >> _ATAN_PRECISION
        index += 1
    return accumulator


_PI = 16 * _atan_small(_ATAN_SCALE // 5) - 4 * _atan_small(_ATAN_SCALE // 239)


def _atan_unit(value: int) -> int:
    for _ in range(3):
        value = (value << _ATAN_PRECISION) // (
            _ATAN_SCALE + _isqrt(_ATAN_SCALE * _ATAN_SCALE + value * value)
        )
    return 8 * _atan_small(value)


def _decompose_float(value: float) -> tuple[int, int]:
    bits = struct.unpack("<Q", struct.pack("<d", abs(value)))[0]
    exponent = bits >> 52
    fraction = bits & ((1 << 52) - 1)
    return (
        (fraction, -1074) if exponent == 0 else (fraction | (1 << 52), exponent - 1075)
    )


def _shift(value: int, amount: int) -> int:
    return value << amount if amount >= 0 else value >> -amount


def _atan2_exact(y: float, x: float) -> tuple[int, int]:
    mantissa_y, exponent_y = _decompose_float(y)
    mantissa_x, exponent_x = _decompose_float(x)
    tangent = (
        _shift(mantissa_y, _ATAN_PRECISION + exponent_y - exponent_x) // mantissa_x
    )
    if tangent > _ATAN_SCALE:
        angle = _PI // 2 - _atan_unit(
            _shift(mantissa_x, _ATAN_PRECISION + exponent_x - exponent_y) // mantissa_y
        )
    else:
        angle = _atan_unit(tangent)
    if x < 0:
        angle = _PI - angle
    return int(y < 0), angle


def _float32_neighbours(value: float) -> tuple[float, float]:
    bits = float_to_bits(value)
    return _bits_to_float(bits - 1), _bits_to_float(bits + 1)


def atan2_float32(y: float, x: float) -> float:
    """单精度参数的处理器 atan2 单精度结果。"""
    if not math.isnan(y) and f32(y) != y:
        raise TypeError("y must be a float32 value")
    if not math.isnan(x) and f32(x) != x:
        raise TypeError("x must be a float32 value")
    if math.isnan(y) or math.isnan(x):
        return math.nan
    if y == 0 or x == 0 or not math.isfinite(y) or not math.isfinite(x):
        return f32(math.atan2(y, x))
    double = math.atan2(y, x)
    result = f32(double)
    absolute_result = abs(result)
    if absolute_result > 0 and math.isfinite(result):
        low, high = _float32_neighbours(absolute_result)
        margin = abs(double) * (2.0**-40)
        absolute_double = abs(double)
        midpoint_low = (absolute_result + low) / 2
        midpoint_high = (absolute_result + high) / 2
        if (
            abs(absolute_double - midpoint_low) > margin
            and abs(absolute_double - midpoint_high) > margin
        ):
            return result
    sign, angle = _atan2_exact(y, x)
    error = (1 << 8) + (angle >> 60)
    low = x87.to_float32(
        x87.ExtendedValue("fin", sign, angle - error, -_ATAN_PRECISION)
    )
    high = x87.to_float32(
        x87.ExtendedValue("fin", sign, angle + error, -_ATAN_PRECISION)
    )
    if low != high:
        raise ValueError(f"atan2({y}, {x}) is too close to a rounding midpoint")
    return low


def _precision(env: FloatEnv, extended: bool) -> int:
    if not isinstance(env, FloatEnv) or env.mxcsr != 0x1F80:
        raise StageCameraMathError(
            f"Unsupported SIMD control word {getattr(env, 'mxcsr', None)}"
        )
    return x87.precision_bits(env.fpcw) if extended else 0


def _tangent_core(value: float) -> float:
    product = value * _TANGENT_PI
    square = product * product
    polynomial = square * _TANGENT_COEFFICIENTS[0]
    for coefficient in _TANGENT_COEFFICIENTS[1:]:
        polynomial = (polynomial + coefficient) * square
    return (polynomial + 1) * product


def tangent_extended(value: float, env: FloatEnv) -> x87.ExtendedValue:
    """float32 参数的扩展精度 tangent。"""
    bits = _precision(env, True)
    if not math.isnan(value) and f32(value) != value:
        raise TypeError("The argument must be a float32 value")
    split = _TANGENT_SPLIT
    quotient = value * _TANGENT_INVERSE_PI
    integer = (
        -2147483648
        if not (-2147483649 < quotient < 2147483648)
        else _to_int32(math.trunc(quotient))
    )
    reduced = quotient - integer
    one = x87.from_number(1.0)

    def core(argument: float) -> x87.ExtendedValue:
        return x87.from_number(_tangent_core(argument))

    def reciprocal(argument: float) -> x87.ExtendedValue:
        return x87.divide(one, core(argument), bits)

    def negative_reciprocal(argument: float) -> x87.ExtendedValue:
        return x87.divide(x87.from_number(-1.0), core(argument), bits)

    if reduced >= split[0]:
        if split[1] >= reduced:
            return (
                core(reduced) if split[2] >= reduced else reciprocal(split[1] - reduced)
            )
        return (
            negative_reciprocal(reduced - split[1])
            if split[3] >= reduced
            else core(reduced - 1)
        )
    if reduced >= split[4]:
        return core(reduced) if reduced >= split[5] else reciprocal(split[4] - reduced)
    if reduced >= split[6]:
        return negative_reciprocal(reduced + split[1])
    return core(reduced + 1)


def perspective(
    fov: float,
    aspect: float,
    near: float,
    far: float,
    env: FloatEnv,
) -> Mat4:
    bits = _precision(env, True)
    matrix = np.zeros(16, dtype=np.float32)
    half_fov = f32(fov * 0.5)
    ys = x87.to_float32(
        x87.divide(
            x87.from_number(1.0),
            tangent_extended(half_fov, env),
            bits,
        )
    )
    matrix[14] = -1.0
    matrix[5] = ys
    matrix[0] = f32(ys / aspect)
    reciprocal = f32(1.0 / f32(near - far))
    matrix[11] = f32(f32(near * far) * reciprocal)
    matrix[10] = f32(reciprocal * far)
    return matrix


def orthographic(
    left: float,
    right: float,
    top: float,
    bottom: float,
    near: float,
    far: float,
) -> Mat4:
    matrix = np.zeros(16, dtype=np.float32)
    horizontal = f32(1.0 / f32(right - left))
    vertical = f32(1.0 / f32(top - bottom))
    depth = f32(1.0 / f32(far - near))
    matrix[0] = f32(horizontal + horizontal)
    matrix[3] = -f32(f32(left + right) * horizontal)
    matrix[5] = f32(vertical + vertical)
    matrix[7] = -f32(f32(top + bottom) * vertical)
    matrix[10] = -depth
    matrix[11] = f32(1.0 - f32(depth * far))
    matrix[15] = 1.0
    return matrix


def _camera_view_matrix(
    eye: Vec3,
    at: Vec3,
    up: Vec3,
    env: FloatEnv,
    preserve_short_axes: bool,
) -> Mat4:
    _precision(env, False)
    if _EPSILON > abs(up[0]) and _EPSILON > abs(up[1]) and _EPSILON > abs(up[2]):
        ux, uy, uz = 0.0, 1.0, 0.0
    else:
        ux, uy, uz = up
    dx = f32(eye[0] - at[0])
    dy = f32(eye[1] - at[1])
    dz = f32(eye[2] - at[2])
    length = f32(f32(f32(dx * dx) + f32(dy * dy)) + f32(dz * dz))
    inverse = (
        1.0
        if preserve_short_axes
        and (
            abs(length) < _LENGTH_TOLERANCE
            or abs(f32(length - 1.0)) < _LENGTH_TOLERANCE
        )
        else f32(1.0 / f32(math.sqrt(length)))
    )
    zz = f32(inverse * dz)
    zy = f32(inverse * dy)
    zx = f32(inverse * dx)
    cx = f32(f32(zz * uy) - f32(zy * uz))
    cy = f32(f32(zx * uz) - f32(zz * ux))
    cz = f32(f32(zy * ux) - f32(zx * uy))
    cross_length = f32(f32(f32(cx * cx) + f32(cy * cy)) + f32(cz * cz))
    inverse2 = (
        1.0
        if preserve_short_axes
        and (
            abs(cross_length) < _LENGTH_TOLERANCE
            or abs(f32(cross_length - 1.0)) < _LENGTH_TOLERANCE
        )
        else f32(1.0 / f32(math.sqrt(cross_length)))
    )
    xx = f32(inverse2 * cx)
    xz = f32(inverse2 * cz)
    xy = f32(inverse2 * cy)
    yx = f32(f32(zy * xz) - f32(zz * xy))
    yy = f32(f32(zz * xx) - f32(zx * xz))
    yz = f32(f32(zx * xy) - f32(zy * xx))
    matrix = np.zeros(16, dtype=np.float32)
    matrix[0], matrix[1], matrix[2] = xx, xy, xz
    matrix[3] = f32(f32(f32(-xy * eye[1]) + f32(-xx * eye[0])) + f32(-xz * eye[2]))
    matrix[4], matrix[5], matrix[6] = yx, yy, yz
    matrix[7] = f32(f32(f32(-yy * eye[1]) + f32(-yx * eye[0])) + f32(-yz * eye[2]))
    matrix[8], matrix[9], matrix[10] = zx, zy, zz
    matrix[11] = f32(f32(f32(-zy * eye[1]) + f32(-zx * eye[0])) + f32(-zz * eye[2]))
    matrix[15] = 1.0
    return matrix


def look_at(eye: Vec3, at: Vec3, up: Vec3, env: FloatEnv) -> Mat4:
    return _camera_view_matrix(eye, at, up, env, True)


def normalized_look_at(eye: Vec3, at: Vec3, up: Vec3, env: FloatEnv) -> Mat4:
    return _camera_view_matrix(eye, at, up, env, False)


def scene_look_at(eye: Vec3, at: Vec3, up: Vec3, env: FloatEnv) -> Mat4:
    delta = tuple(f32(eye[axis] - at[axis]) for axis in range(3))
    length = f32(
        math.sqrt(
            f32(
                f32(f32(delta[0] * delta[0]) + f32(delta[1] * delta[1]))
                + f32(delta[2] * delta[2])
            )
        )
    )
    position = (
        (eye[0], eye[1], f32(eye[2] + FAR_MINIMUM_GAP)) if length < _EPSILON else eye
    )
    return normalized_look_at(position, at, up, env)


def multiply_matrix(left: Mat4, right: Mat4, env: FloatEnv) -> Mat4:
    """按上游固定求和顺序计算 row-major ``left * right``。"""
    _precision(env, False)
    output = np.zeros(16, dtype=np.float32)
    for row in range(4):
        for column in range(4):
            high = f32(
                f32(left[4 * row + 3] * right[12 + column])
                + f32(left[4 * row + 2] * right[8 + column])
            )
            low = f32(
                f32(left[4 * row + 1] * right[4 + column])
                + f32(left[4 * row] * right[column])
            )
            output[4 * row + column] = f32(high + low)
    return output


def up_from_direction(
    position: Vec3,
    target: Vec3,
    source: Vec3,
    roll: int | None,
    env: FloatEnv,
) -> Vec3:
    _precision(env, False)
    dx = f32(target[0] - position[0])
    dz = f32(target[2] - position[2])
    dy = f32(target[1] - position[1])
    yaw = _truncate_to_int32(f32(atan2_float32(dx, dz) * _YAW_TO_ANGLE_CODE))
    horizontal = f32(math.sqrt(f32(f32(dz * dz) + f32(dx * dx))))
    pitch = _truncate_to_int32(
        f32(atan2_float32(dy, horizontal) * _PITCH_TO_ANGLE_CODE)
    )
    r00, r01, r02, r10, r11, r12, r20, r21, r22 = (
        _IDENTITY[0],
        _IDENTITY[1],
        _IDENTITY[2],
        _IDENTITY[4],
        _IDENTITY[5],
        _IDENTITY[6],
        _IDENTITY[8],
        _IDENTITY[9],
        _IDENTITY[10],
    )
    if yaw != 0:
        sine, cosine = sin_cos_code(yaw)
        r00, r20 = (
            f32(f32(r00 * cosine) - f32(r20 * sine)),
            f32(f32(r00 * sine) + f32(r20 * cosine)),
        )
        r01, r21 = (
            f32(f32(r01 * cosine) - f32(r21 * sine)),
            f32(f32(r21 * cosine) + f32(r01 * sine)),
        )
        r02, r22 = (
            f32(f32(r02 * cosine) - f32(r22 * sine)),
            f32(f32(r02 * sine) + f32(r22 * cosine)),
        )
    if pitch != 0:
        sine, cosine = sin_cos_code(pitch)
        r20, r10 = (
            f32(f32(r20 * cosine) - f32(r10 * sine)),
            f32(f32(r20 * sine) + f32(r10 * cosine)),
        )
        r21, r11 = (
            f32(f32(r21 * cosine) - f32(r11 * sine)),
            f32(f32(r21 * sine) + f32(r11 * cosine)),
        )
        r12, r22 = (
            f32(f32(r22 * sine) + f32(r12 * cosine)),
            f32(f32(r22 * cosine) - f32(r12 * sine)),
        )
    if roll is not None:
        sine, cosine = sin_cos_code(roll)
        r00, r10 = (
            f32(f32(r00 * cosine) + f32(r10 * sine)),
            f32(f32(r10 * cosine) - f32(r00 * sine)),
        )
        r01, r11 = (
            f32(f32(r01 * cosine) + f32(r11 * sine)),
            f32(f32(r11 * cosine) - f32(r01 * sine)),
        )
        r02, r12 = (
            f32(f32(r02 * cosine) + f32(r12 * sine)),
            f32(f32(r12 * cosine) - f32(r02 * sine)),
        )
    a0, a1, a2 = source
    y_value = f32(f32(f32(f32(r11 * a1) + f32(r01 * a0)) + f32(r21 * a2)) + 0.0)
    z_value = f32(f32(f32(f32(r12 * a1) + f32(r02 * a0)) + f32(r22 * a2)) + 0.0)
    x_value = f32(f32(f32(f32(r10 * a1) + f32(r00 * a0)) + f32(r20 * a2)) + 0.0)
    squared = f32(
        f32(f32(x_value * x_value) + f32(y_value * y_value)) + f32(z_value * z_value)
    )
    if _LENGTH_TOLERANCE > abs(squared) or _LENGTH_TOLERANCE > abs(f32(squared - 1.0)):
        return x_value, y_value, z_value
    inverse = f32(1.0 / f32(math.sqrt(squared)))
    return f32(x_value * inverse), f32(y_value * inverse), f32(z_value * inverse)


def wrap_degrees(value: float, env: FloatEnv) -> float:
    if not (value > 360.0):
        return value
    integer = _truncate_to_int32(value)
    high = _to_int32((integer * 3054198967) >> 32)
    estimate = _to_int32((high + integer) >> 8)
    quotient = _to_int32(estimate + ((estimate & 0xFFFFFFFF) >> 31))
    multiple = f32(f32(quotient) * 360.0)
    return x87.to_float32(
        x87.subtract(
            x87.from_number(value),
            x87.from_number(multiple),
            x87.precision_bits(env.fpcw),
        )
    )


def invert_matrix(matrix: Mat4) -> Mat4:
    """scaled partial-pivot LU 求逆；奇异矩阵原样复制。"""
    rows = [
        [float(matrix[row * 4 + column]) for column in range(4)] for row in range(4)
    ]
    scales: list[float] = []
    for row in rows:
        maximum = max(abs(value) for value in row)
        scales.append(0.0 if maximum == 0 else f32(1.0 / maximum))
    if any(value == 0 for value in scales):
        return np.asarray(matrix, dtype=np.float32).copy()
    order = [0, 1, 2, 3]
    for column in range(4):
        pivot = column
        largest = abs(f32(rows[order[column]][column] * scales[order[column]]))
        for row in range(column + 1, 4):
            value = abs(f32(rows[order[row]][column] * scales[order[row]]))
            if value > largest:
                largest = value
                pivot = row
        order[column], order[pivot] = order[pivot], order[column]
        active = rows[order[column]]
        if active[column] == 0:
            return np.asarray(matrix, dtype=np.float32).copy()
        for row in range(column + 1, 4):
            target = rows[order[row]]
            target[column] = f32(target[column] / active[column])
            for following in range(column + 1, 4):
                target[following] = f32(
                    target[following] - f32(active[following] * target[column])
                )
    result = np.zeros(16, dtype=np.float32)
    for column in range(4):
        rhs = [1.0 if index == column else 0.0 for index in order]
        for row in range(4):
            for following in range(row + 1, 4):
                rhs[following] = f32(
                    rhs[following] - f32(rows[order[following]][row] * rhs[row])
                )
        for row in range(3, -1, -1):
            for following in range(row + 1, 4):
                rhs[row] = f32(
                    rhs[row] - f32(rows[order[row]][following] * rhs[following])
                )
            rhs[row] = f32(rhs[row] / rows[order[row]][row])
            result[row * 4 + column] = rhs[row]
    return result


__all__ = [
    "ANGLE_CODE_TO_DEGREES",
    "DEGREES_TO_ANGLE_CODE",
    "DEGREES_TO_RADIANS",
    "FAR_MINIMUM_GAP",
    "FloatEnv",
    "Mat4",
    "StageCameraMathError",
    "Vec3",
    "atan2_float32",
    "f32",
    "float_to_bits",
    "invert_matrix",
    "look_at",
    "multiply_matrix",
    "normalized_look_at",
    "orthographic",
    "perspective",
    "scene_look_at",
    "sin_cos_code",
    "tangent_extended",
    "up_from_direction",
    "wrap_degrees",
]
