"""落雪 ``notes/render/instanceBuffer.ts`` 与 ``bandBuffer.ts`` 的容量缓冲。"""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Sequence

import numpy as np

INSTANCE_FLOATS = 12
INSTANCE_BYTES = INSTANCE_FLOATS * 4
HOLD_VERTEX_BYTES = 24


def write_instance_world(
    floats: np.ndarray,
    at: int,
    world: Sequence[float] | np.ndarray,
) -> None:
    """把 row-major 3×4 矩阵写成 shader 读取的四个 column-major vec3。"""
    if len(world) != 12:
        raise ValueError(f"A world transform is twelve floats, got {len(world)}")
    for row in range(3):
        for column in range(4):
            floats[at + 3 * column + row] = np.float32(world[row * 4 + column])


@dataclass(slots=True)
class InstanceBuffer:
    capacity: int
    _floats: np.ndarray
    _count: int = 0

    def count(self) -> int:
        return self._count

    def reset(self) -> None:
        self._count = 0

    def write(self, world: Sequence[float] | np.ndarray) -> int:
        if self._count >= self.capacity:
            raise ValueError(f"Instance buffer is full: capacity {self.capacity}")
        if len(world) != 12:
            raise ValueError(f"A world transform is twelve floats, got {len(world)}")
        write_instance_world(
            self._floats,
            self._count * INSTANCE_FLOATS,
            world,
        )
        slot = self._count
        self._count += 1
        return slot

    def floats(self) -> np.ndarray:
        return self._floats


def create_instance_buffer(capacity: int) -> InstanceBuffer:
    if type(capacity) is not int or capacity <= 0:
        raise ValueError(
            f"Instance capacity must be a positive integer, got {capacity}"
        )
    return InstanceBuffer(
        capacity,
        np.zeros(capacity * INSTANCE_FLOATS, dtype="f4"),
    )


@dataclass(slots=True)
class BandBuffer:
    capacity: int
    _bytes: bytearray
    _count: int = 0
    _view: memoryview | None = None

    def __post_init__(self) -> None:
        self._view = memoryview(self._bytes)

    def count(self) -> int:
        return self._count

    def reset(self) -> None:
        self._count = 0

    def bytes(self) -> memoryview:
        assert self._view is not None
        return self._view

    def offset(self) -> int:
        return self._count

    def commit(self, vertices: int) -> int:
        if type(vertices) is not int or vertices < 0:
            raise ValueError(
                f"A vertex count must be a non-negative integer, got {vertices}"
            )
        at = self._count
        if self._count + vertices > self.capacity:
            raise ValueError(
                f"Band buffer would hold {self._count + vertices} vertices, "
                f"capacity {self.capacity}"
            )
        self._count += vertices
        return at


def create_band_buffer(capacity: int) -> BandBuffer:
    if type(capacity) is not int or capacity <= 0:
        raise ValueError(
            f"Band vertex capacity must be a positive integer, got {capacity}"
        )
    return BandBuffer(
        capacity,
        bytearray(capacity * HOLD_VERTEX_BYTES),
    )


__all__ = [
    "HOLD_VERTEX_BYTES",
    "INSTANCE_BYTES",
    "INSTANCE_FLOATS",
    "BandBuffer",
    "InstanceBuffer",
    "create_band_buffer",
    "create_instance_buffer",
    "write_instance_world",
]
