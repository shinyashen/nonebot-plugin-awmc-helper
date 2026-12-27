"""落雪 ``notes/camera.ts`` 的 Note 相机模板与 view-projection。"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True, slots=True)
class CameraTemplate:
    base: tuple[float, ...]
    aspect_entry: int


NOTE_CAMERA = CameraTemplate(
    base=(
        4.086851119995117,
        0.0,
        0.0,
        0.0,
        0.0,
        3.9319334030151367,
        -1.1145637035369873,
        -175.0793914794922,
        0.0,
        -0.27290138602256775,
        -0.9627354741096497,
        56.915069580078125,
        0.0,
        -0.27271944284439087,
        -0.9620936512947083,
        57.87712860107422,
    ),
    aspect_entry=0,
)


def camera_view_projection(
    template: CameraTemplate = NOTE_CAMERA,
    width: float = 1024,
    height: float = 1024,
    out: np.ndarray | None = None,
) -> np.ndarray:
    """按 square 模板生成 view-projection；仅宽画布时除法缩放 aspect entry。"""
    if (
        not math.isfinite(width)
        or not math.isfinite(height)
        or width <= 0
        or height <= 0
    ):
        raise ValueError(
            f"A canvas size must be positive and finite, got {width}x{height}"
        )
    if out is None:
        matrix = np.empty(16, dtype="f4")
    else:
        matrix = out
        if matrix.shape != (16,):
            raise ValueError(f"A matrix is sixteen floats, got {matrix.shape} entries")
    for index in range(16):
        matrix[index] = np.float32(template.base[index])
    if template.aspect_entry >= 0 and width > height:
        aspect = np.float32(np.float32(width) / np.float32(height))
        matrix[template.aspect_entry] = np.float32(
            np.float32(template.base[template.aspect_entry]) / aspect
        )
    return matrix


__all__ = [
    "NOTE_CAMERA",
    "CameraTemplate",
    "camera_view_projection",
]
