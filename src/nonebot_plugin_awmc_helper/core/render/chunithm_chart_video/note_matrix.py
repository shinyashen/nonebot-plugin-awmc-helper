"""落雪 ``notes/matrix.ts`` 的 Note 4×3 f32 显示矩阵。"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

NOTE_WIDTHS = tuple(range(1, 17))


def _f(value: Any) -> np.float32:
    return np.float32(value)


def bits_of(value: float | np.float32) -> int:
    return int(np.array([value], dtype="<f4").view("<u4")[0])


def from_bits(bits: int) -> float:
    return float(np.array([bits & 0xFFFFFFFF], dtype="<u4").view("<f4")[0])


def width_of(index: int) -> int:
    return NOTE_WIDTHS[index] if 0 <= index < len(NOTE_WIDTHS) else 0


def _to_int32(value: float) -> int:
    if not math.isfinite(value):
        return 0
    integer = math.trunc(value)
    unsigned = integer & 0xFFFFFFFF
    return unsigned - 0x100000000 if unsigned >= 0x80000000 else unsigned


def width_index(raw: float) -> int:
    value = _to_int32(raw - 1)
    return 0 if value < 0 else 15 if value >= 15 else value


def write_matrix(
    output: np.ndarray,
    offset: int,
    x: float,
    y: float,
    z: float,
    sx: float,
    sy: float,
    sz: float,
) -> None:
    x0 = _f(x * 0)
    y0 = _f(y * 0)
    z0 = _f(z * 0)
    output[offset : offset + 12] = np.asarray(
        (
            sx,
            _f(sy * 0),
            _f(sz * 0),
            _f(_f(y0 + x) + z0),
            _f(sx * 0),
            sy,
            _f(sz * 0),
            _f(_f(x0 + y) + z0),
            _f(sx * 0),
            _f(sy * 0),
            sz,
            _f(_f(x0 + y0) + z),
        ),
        dtype="f4",
    )


def write_position_matrix(
    output: np.ndarray,
    offset: int,
    x: float,
    y: float,
    z: float,
    sx: float,
    sy: float,
    sz: float,
) -> None:
    matrix = [
        _f(1),
        _f(0),
        _f(0),
        _f(0),
        _f(0),
        _f(1),
        _f(0),
        _f(0),
        _f(0),
        _f(0),
        _f(1),
        _f(0),
    ]
    matrix[3] = _f(
        _f(
            _f(_f(matrix[0] * x) + _f(matrix[1] * y))
            + _f(matrix[2] * z)
        )
        + matrix[3]
    )
    matrix[7] = _f(
        _f(
            _f(_f(matrix[4] * x) + _f(matrix[5] * y))
            + _f(matrix[6] * z)
        )
        + matrix[7]
    )
    matrix[11] = _f(
        _f(
            _f(_f(matrix[8] * x) + _f(matrix[9] * y))
            + _f(matrix[10] * z)
        )
        + matrix[11]
    )
    for column, scale in ((0, sx), (1, sy), (2, sz)):
        for row in (0, 4, 8):
            matrix[row + column] = _f(matrix[row + column] * scale)
    output[offset : offset + 12] = np.asarray(matrix, dtype="f4")


def write_slide_head_matrix(
    output: np.ndarray,
    offset: int,
    x: float,
    z: float,
    sx: float,
    sy: float,
    sz: float,
) -> None:
    m3 = _f(
        _f(_f(_f(x * 1) + _f(0 * 0)) + _f(z * 0)) + _f(0)
    )
    m7 = _f(
        _f(_f(_f(x * 0) + _f(1 * 0)) + _f(z * 0)) + _f(0)
    )
    m11 = _f(
        _f(_f(_f(x * 0) + _f(0 * 0)) + _f(z * 1)) + _f(0)
    )
    output[offset : offset + 12] = np.asarray(
        (
            _f(sx * 1),
            _f(sy * 0),
            _f(sz * 0),
            m3,
            _f(sx * 0),
            _f(sy * 1),
            _f(sz * 0),
            m7,
            _f(sx * 0),
            _f(sy * 0),
            _f(sz * 1),
            m11,
        ),
        dtype="f4",
    )


def write_joint_matrix(
    output: np.ndarray,
    offset: int,
    x: float,
    z: float,
    sx: float,
    sy: float,
    sz: float,
) -> None:
    x0 = _f(x * 0)
    z0 = _f(z * 0)
    output[offset : offset + 12] = np.asarray(
        (
            sx,
            _f(sy * 0),
            _f(sz * 0),
            _f(x + z0),
            _f(sx * 0),
            sy,
            _f(sz * 0),
            _f(x0 + z0),
            _f(sx * 0),
            _f(sy * 0),
            sz,
            _f(z + x0),
        ),
        dtype="f4",
    )


def _model_table(family: str) -> tuple[int, ...]:
    from . import note_runtime

    return {
        "tap": note_runtime.TAP_MODELS,
        "tapAlt0": note_runtime.TAP_ALT0_MODELS,
        "tapAlt1": note_runtime.TAP_ALT1_MODELS,
        "flick": note_runtime.FLICK_MODELS,
        "mine": note_runtime.MINE_MODELS,
    }[family]


def model_for(family: str, raw_width: float) -> int:
    return _model_table(family)[width_index(raw_width)]


def tap_model_for(
    raw_width: float,
    variant: int,
    alternate: bool,
) -> int:
    if variant == 0:
        return _model_table("tap")[width_index(raw_width)]
    return _model_table("tapAlt1" if alternate else "tapAlt0")[
        width_index(raw_width)
    ]


__all__ = [
    "NOTE_WIDTHS",
    "bits_of",
    "from_bits",
    "model_for",
    "tap_model_for",
    "width_index",
    "width_of",
    "write_joint_matrix",
    "write_matrix",
    "write_position_matrix",
    "write_slide_head_matrix",
]
