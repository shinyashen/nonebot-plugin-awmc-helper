"""Stage motion 共用矩阵、角度和节点查询语义。"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .stage_camera_math import sin_cos_code

EPSILON = float(np.float32(1.1920929e-7))
MOTION_EPSILON = float(np.float32(0.0000001))


def f32(value: float) -> float:
    with np.errstate(over="ignore", invalid="ignore"):
        return float(np.float32(value))


def set_identity(matrix: np.ndarray) -> None:
    matrix.fill(0.0)
    matrix[0] = matrix[5] = matrix[10] = matrix[15] = 1.0


def multiply_affine(left: np.ndarray, right: np.ndarray, output: np.ndarray) -> None:
    """按上游固定 float32 求和顺序计算 ``left * right``。"""
    output[3] = output[7] = output[11] = 0.0
    output[15] = 1.0
    for column in range(4):
        for row in range(3):
            value = f32(
                f32(
                    f32(left[row + 4] * right[column * 4 + 1])
                    + f32(left[row] * right[column * 4])
                )
                + f32(left[row + 8] * right[column * 4 + 2])
            )
            output[column * 4 + row] = (
                f32(value + left[row + 12]) if column == 3 else value
            )


def inverse_affine(matrix: np.ndarray, output: np.ndarray) -> None:
    c0 = f32(f32(matrix[10] * matrix[5]) - f32(matrix[6] * matrix[9]))
    c1 = f32(f32(matrix[2] * matrix[9]) - f32(matrix[10] * matrix[1]))
    c2 = f32(f32(matrix[6] * matrix[1]) - f32(matrix[2] * matrix[5]))
    determinant = f32(
        f32(f32(c1 * matrix[4]) + f32(c0 * matrix[0])) + f32(c2 * matrix[8])
    )
    if abs(determinant) < EPSILON:
        output.fill(0.0)
        return
    reciprocal = f32(1.0 / determinant)
    set_identity(output)
    output[0] = f32(reciprocal * c0)
    output[1] = f32(reciprocal * c1)
    output[2] = f32(reciprocal * c2)
    output[4] = -f32(
        f32(f32(matrix[10] * matrix[4]) - f32(matrix[6] * matrix[8])) * reciprocal
    )
    output[8] = f32(
        f32(f32(matrix[9] * matrix[4]) - f32(matrix[5] * matrix[8])) * reciprocal
    )
    output[5] = f32(
        f32(f32(matrix[10] * matrix[0]) - f32(matrix[2] * matrix[8])) * reciprocal
    )
    output[9] = -f32(
        f32(f32(matrix[9] * matrix[0]) - f32(matrix[1] * matrix[8])) * reciprocal
    )
    output[6] = -f32(
        f32(f32(matrix[6] * matrix[0]) - f32(matrix[2] * matrix[4])) * reciprocal
    )
    output[10] = f32(
        f32(f32(matrix[5] * matrix[0]) - f32(matrix[1] * matrix[4])) * reciprocal
    )
    for row in range(3):
        output[12 + row] = f32(
            f32(-f32(output[row] * matrix[12]) - f32(output[4 + row] * matrix[13]))
            - f32(output[8 + row] * matrix[14])
        )


def multiply_diagonal_translation(
    matrix: np.ndarray,
    sx: float,
    sy: float,
    sz: float,
    tx: float,
    ty: float,
    tz: float,
) -> None:
    for row in range(3):
        x = matrix[row]
        y = matrix[row + 4]
        z = matrix[row + 8]
        translation = matrix[row + 12]
        x0 = f32(x * 0.0)
        y0 = f32(y * 0.0)
        z0 = f32(z * 0.0)
        matrix[row] = f32(f32(y0 + f32(x * sx)) + z0)
        matrix[row + 4] = f32(f32(f32(y * sy) + x0) + z0)
        matrix[row + 8] = f32(f32(y0 + x0) + f32(z * sz))
        matrix[row + 12] = f32(
            f32(f32(f32(y * ty) + f32(x * tx)) + f32(z * tz)) + translation
        )
    matrix[3] = matrix[7] = matrix[11] = 0.0
    matrix[15] = 1.0


def translate(matrix: np.ndarray, x: float, y: float, z: float) -> None:
    multiply_diagonal_translation(matrix, 1.0, 1.0, 1.0, x, y, z)


def rotate_codes(
    matrix: np.ndarray, axis_codes: tuple[int, int, int] | list[int]
) -> None:
    for axis in range(2, -1, -1):
        code = axis_codes[axis]
        if code == 0:
            continue
        sine, cosine = sin_cos_code(code)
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


def request_matrix(
    position: tuple[float, float, float] | list[float],
    scale: tuple[float, float, float] | list[float],
    mirror: bool,
    output: np.ndarray,
) -> None:
    set_identity(output)
    for row in range(3):
        output[12 + row] = f32(
            f32(
                f32(f32(output[row] * position[0]) + f32(output[row + 4] * position[1]))
                + f32(output[row + 8] * position[2])
            )
            + output[12 + row]
        )
    sx = f32(scale[0] * -1.0) if mirror else scale[0]
    for column in range(3):
        for row in range(3):
            output[column * 4 + row] = f32(
                output[column * 4 + row] * (sx if column == 0 else scale[column])
            )


def translate_local(matrix: np.ndarray, x: float, y: float, z: float) -> None:
    for row in range(3):
        matrix[12 + row] = f32(
            f32(
                f32(f32(matrix[4 + row] * y) + f32(matrix[row] * x))
                + f32(matrix[8 + row] * z)
            )
            + matrix[12 + row]
        )
    matrix[15] = 1.0


def angle_code(degrees: float) -> int:
    value = degrees
    if value > 360.0:
        value = f32(value - f32(math.trunc(math.trunc(value) / 360.0) * 360.0))
    return math.trunc(f32(value * f32(65536.0 / 360.0)))


def sine(code: int) -> float:
    return f32(sin_cos_code(code)[0])


def node_seed(node: object, by_birth: bool) -> int:
    record = getattr(node, "record", None)
    if record is None:
        return 0
    scene = getattr(node, "scene")
    seed = scene.graph.u32(record.offset + 0x24)
    value = math.trunc(getattr(node, "birth")) if by_birth else getattr(node, "ordinal")
    return (seed + (value & 0xFFFFFFFF)) & 0xFFFFFFFF


def node_clock(node: object, selector: int, elapsed: float) -> float:
    controller = getattr(node, "controller", None)
    parent = getattr(node, "parent", None)
    if selector == 0:
        return elapsed
    if selector == 1:
        return controller.age if controller is not None else 0.0
    if selector == 2:
        return (
            f32(getattr(node, "birth") + controller.age)
            if controller is not None
            else 0.0
        )
    if selector == 3:
        if parent is not None and getattr(parent, "controller", None) is not None:
            return parent.controller.age
        return 0.0
    return 0.0


def element_matrix(node: object, element_type: int, index: int) -> np.ndarray | None:
    from .stage_elements import nth_element

    element = nth_element(node, element_type, index)  # type: ignore[arg-type]
    return getattr(element, "matrix", None)


def find_node_by_id(scene: Any, identifier: int) -> Any | None:
    top = getattr(scene, "top", None)

    def visit(node: Any) -> Any | None:
        record = getattr(node, "record", None)
        flags = getattr(node, "flags")
        if (
            record is not None
            and getattr(record, "id") == identifier
            and not (flags & 1)
        ):
            return node
        if flags & 1:
            return None
        for child in getattr(node, "children"):
            found = visit(child)
            if found is not None and not (getattr(found, "flags") & 1):
                return found
        return None

    return visit(top) if top is not None else None


__all__ = [
    "EPSILON",
    "MOTION_EPSILON",
    "angle_code",
    "element_matrix",
    "f32",
    "find_node_by_id",
    "inverse_affine",
    "multiply_affine",
    "multiply_diagonal_translation",
    "node_clock",
    "node_seed",
    "request_matrix",
    "rotate_codes",
    "set_identity",
    "sine",
    "translate",
    "translate_local",
]
