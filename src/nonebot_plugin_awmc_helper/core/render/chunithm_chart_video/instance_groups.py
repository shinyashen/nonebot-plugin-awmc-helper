"""落雪 ``notes/instanceGroups.ts`` 的实例组相机距离排序。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from collections.abc import Sequence

import numpy as np

PROBE_STEP = float(np.array([0x3F350BF3], dtype="<u4").view("<f4")[0])


@dataclass(frozen=True, slots=True)
class InstanceGroup:
    sphere: tuple[float, float, float, float]
    capacity: int


def _f(value: float) -> float:
    return float(np.float32(value))


def member_distance(
    placement: Sequence[float] | np.ndarray,
    group: InstanceGroup,
    camera: Sequence[float] | np.ndarray,
) -> float:
    if len(placement) != 12 or len(camera) != 3:
        raise ValueError("placement 需要 12 项，camera 需要 3 项")
    cx, cy, cz, radius = group.sphere
    matrix = placement
    qx = _f(cx + PROBE_STEP)
    qy = _f(cy + PROBE_STEP)
    qz = _f(cz + PROBE_STEP)

    def transform(x: float, y: float, z: float, row: int) -> float:
        offset = row * 4
        return _f(
            _f(
                _f(_f(matrix[offset] * x) + _f(matrix[offset + 1] * y))
                + _f(matrix[offset + 2] * z)
            )
            + matrix[offset + 3]
        )

    x = transform(cx, cy, cz, 0)
    y = transform(cx, cy, cz, 1)
    z = transform(cx, cy, cz, 2)
    px = transform(qx, qy, qz, 0)
    py = transform(qx, qy, qz, 1)
    pz = transform(qx, qy, qz, 2)
    sx = _f(x - px)
    sy = _f(y - py)
    sz = _f(z - pz)
    scale = _f(math.sqrt(_f(_f(_f(sx * sx) + _f(sy * sy)) + _f(sz * sz))))
    dx = _f(x - camera[0])
    dy = _f(y - camera[1])
    dz = _f(z - camera[2])
    distance = _f(math.sqrt(_f(_f(_f(dx * dx) + _f(dy * dy)) + _f(dz * dz))))
    return _f(distance - _f(scale * radius))


__all__ = [
    "PROBE_STEP",
    "InstanceGroup",
    "member_distance",
]
