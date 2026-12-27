"""Stage 时间倍率、状态切换、布局与擦除 motion 的纯求值。"""

from __future__ import annotations

import math
from typing import Any, NoReturn
from dataclasses import dataclass

import numpy as np

from .stage_runtime import StageRuntimeRangeError
from .stage_motion_math import (
    MOTION_EPSILON,
    f32,
    sine,
    angle_code,
    rotate_codes,
    set_identity,
    inverse_affine,
    multiply_affine,
    translate_local,
)
from .stage_motion_commands import COMMAND_BYTES, run_command, check_command


def _fail(label: str, message: str) -> NoReturn:
    raise StageRuntimeRangeError(f"Stage {label}: {message}")


@dataclass(slots=True)
class TimeRateMotion:
    scene: Any
    record: Any
    behavior: Any
    rate: float

    def __init__(self, scene: Any, record: Any, behavior: Any) -> None:
        data = record.data
        if data is None:
            _fail("time rate", "motion without data")
        self.scene = scene
        self.record = record
        self.behavior = behavior
        self.rate = scene.graph.f32(data)
        repeats = scene.graph.i32(data + 4)
        if repeats > 0:
            _fail("time rate", f"repeat count {repeats}")

    def update(self, node: Any, scratch: np.ndarray, accumulate: bool = True) -> bool:
        node.delta = f32(self.rate * node.delta)
        return False

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _TimeRateBehavior:
    type: int = 750

    def create(self, scene: Any, node: Any, record: Any) -> TimeRateMotion:
        return TimeRateMotion(scene, record, self)


time_rate_motion = _TimeRateBehavior()


@dataclass(slots=True)
class ChangeStateMotion:
    scene: Any
    record: Any
    behavior: Any
    data: int
    commands: int
    count: int
    elapsed: float = 0.0
    repeats: int = 0
    finished: bool = False

    def __init__(self, scene: Any, record: Any, behavior: Any) -> None:
        graph = scene.graph
        if record.data is None:
            _fail("state change", "motion without data")
        self.scene = scene
        self.record = record
        self.behavior = behavior
        self.data = record.data
        trigger = graph.u32(self.data + 4)
        if trigger != 0:
            _fail("state change", f"trigger {trigger}")
        self.count = graph.i32(self.data + 24)
        self.commands = graph.target(self.data + 20) if self.count > 0 else 0
        self.elapsed = 0.0
        self.repeats = 0
        self.finished = False
        for index in range(self.count):
            check_command(graph, self.commands + index * COMMAND_BYTES)

    def update(self, node: Any, scratch: np.ndarray, accumulate: bool = True) -> bool:
        if self.finished:
            return False
        graph = node.scene.graph
        duration = graph.i32(self.data + 8)
        fired = duration >= 0 and self.elapsed >= f32(float(duration))
        self.elapsed = f32(node.delta + self.elapsed)
        if not fired:
            return False
        for index in range(self.count):
            run_command(
                node,
                self.commands + index * COMMAND_BYTES,
                -1,
            )
        limit = graph.i32(self.data)
        if limit > 0:
            self.repeats += 1
            if self.repeats >= limit:
                self.finished = True
        return False

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _ChangeStateBehavior:
    type: int = 751

    def create(self, scene: Any, node: Any, record: Any) -> ChangeStateMotion:
        return ChangeStateMotion(scene, record, self)


change_state_motion = _ChangeStateBehavior()


@dataclass(slots=True)
class LinearPlacementMotion:
    scene: Any
    record: Any
    behavior: Any
    data: int
    position: np.ndarray
    placed: bool = False

    def __init__(self, scene: Any, record: Any, behavior: Any) -> None:
        if record.data is None:
            _fail("placement", "motion without data")
        self.scene = scene
        self.record = record
        self.behavior = behavior
        self.data = record.data
        self.position = np.asarray((0.0, 0.0, 0.0, 1.0), dtype=np.float32)
        self.placed = False

    def update(self, node: Any, scratch: np.ndarray, accumulate: bool = True) -> bool:
        graph = self.scene.graph
        position = self.position
        if not self.placed:
            count = node.count & 0xFFFFFFFF
            if count > 1:
                factor = f32((node.ordinal & 0xFFFFFFFF) / f32(float(count - 1)))
                for axis in range(3):
                    position[axis] = f32(
                        f32(graph.f32(self.data + axis * 4) * f32(1.0 - factor))
                        + f32(graph.f32(self.data + 16 + axis * 4) * factor)
                    )
            else:
                position[3] = 1.0
                for axis in range(3):
                    position[axis] = f32(
                        f32(
                            graph.f32(self.data + 16 + axis * 4)
                            + graph.f32(self.data + axis * 4)
                        )
                        * 0.5
                    )
            self.placed = True
        translate_local(
            node.world,
            float(position[0]),
            float(position[1]),
            float(position[2]),
        )
        translate_local(
            scratch,
            float(position[0]),
            float(position[1]),
            float(position[2]),
        )
        return True

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _LinearPlacementBehavior:
    type: int = 200

    def create(self, scene: Any, node: Any, record: Any) -> LinearPlacementMotion:
        return LinearPlacementMotion(scene, record, self)


linear_placement_motion = _LinearPlacementBehavior()


@dataclass(slots=True)
class FanPlacementMotion:
    scene: Any
    record: Any
    behavior: Any
    axis: int
    first: float
    last: float
    radius: float
    turning: bool
    position: np.ndarray
    code: int = 0
    placed: bool = False

    def __init__(self, scene: Any, record: Any, behavior: Any) -> None:
        graph = scene.graph
        if record.data is None:
            _fail("placement", "motion without data")
        data = record.data
        self.scene = scene
        self.record = record
        self.behavior = behavior
        self.axis = graph.u32(data)
        self.first = graph.f32(data + 4)
        self.last = graph.f32(data + 8)
        self.radius = graph.f32(data + 12)
        self.turning = graph.u32(data + 16) != 0
        self.position = np.asarray((0.0, 0.0, 0.0, 1.0), dtype=np.float32)
        self.code = 0
        self.placed = False
        if self.axis > 2:
            _fail("placement", f"axis {self.axis}")

    def _place(self, node: Any) -> None:
        count = node.count & 0xFFFFFFFF
        if count > 1:
            span = f32(self.last - self.first)
            degrees = 360.0
            if not (MOTION_EPSILON > abs(span)):
                count -= 1
                degrees = span
            step = f32((node.ordinal & 0xFFFFFFFF) * degrees)
            self.code = angle_code(
                f32(f32(1.0 / f32(float(count))) * step) + self.first
            )
        else:
            self.code = 0
        if not self.turning:
            s = f32(sine(self.code) * self.radius)
            c = f32(sine((self.code + 0x4000) & 0xFFFF) * self.radius)
            position = self.position
            if self.axis == 0:
                position[0], position[1], position[2] = 0.0, s, c
            elif self.axis == 1:
                position[0], position[1], position[2] = s, 0.0, c
            else:
                position[0], position[1], position[2] = c, s, 0.0
        self.placed = True

    def update(self, node: Any, scratch: np.ndarray, accumulate: bool = True) -> bool:
        if not self.placed:
            self._place(node)
        if not self.turning:
            position = self.position
            translate_local(
                node.world,
                float(position[0]),
                float(position[1]),
                float(position[2]),
            )
            translate_local(
                scratch,
                float(position[0]),
                float(position[1]),
                float(position[2]),
            )
            return True
        if self.code != 0:
            codes = [0, 0, 0]
            codes[self.axis] = self.code
            rotate_codes(scratch, codes)
        column = 0 if self.axis == 2 else 8
        radius = self.radius
        scratch[12] = f32(f32(scratch[column] * radius) + scratch[12])
        scratch[13] = f32(f32(scratch[column + 1] * radius) + scratch[13])
        scratch[15] = 1.0
        scratch[14] = f32(f32(scratch[column + 2] * radius) + scratch[14])
        product = np.empty(16, dtype=np.float32)
        multiply_affine(node.world, scratch, product)
        node.world[:] = product
        return True

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _FanPlacementBehavior:
    type: int = 201

    def create(self, scene: Any, node: Any, record: Any) -> FanPlacementMotion:
        return FanPlacementMotion(scene, record, self)


fan_placement_motion = _FanPlacementBehavior()


@dataclass(slots=True)
class TablePlacementMotion:
    scene: Any
    record: Any
    behavior: Any
    data: int
    matrix: np.ndarray
    built: bool = False

    def __init__(self, scene: Any, record: Any, behavior: Any) -> None:
        if record.data is None:
            _fail("placement", "motion without data")
        self.scene = scene
        self.record = record
        self.behavior = behavior
        self.data = record.data
        mode = scene.graph.u32(self.data)
        if mode != 0:
            _fail("placement", f"selection mode {mode}")
        self.matrix = np.eye(4, dtype=np.float32).reshape(-1)
        self.built = False

    def _build(self, node: Any) -> None:
        graph = self.scene.graph
        matrix = self.matrix
        set_identity(matrix)
        count = graph.i32(self.data + 4)
        index = node.spawn_index
        while index >= count and count > 0:
            index -= count
        at = graph.target(self.data + 8) + index * 48
        translate_local(
            matrix,
            graph.f32(at),
            graph.f32(at + 4),
            graph.f32(at + 8),
        )
        rotate_codes(
            matrix,
            [
                angle_code(graph.f32(at + 16)),
                angle_code(graph.f32(at + 20)),
                angle_code(graph.f32(at + 24)),
            ],
        )
        scale = np.eye(4, dtype=np.float32).reshape(-1)
        scale[0] = graph.f32(at + 32)
        scale[5] = graph.f32(at + 36)
        scale[10] = graph.f32(at + 40)
        product = np.empty(16, dtype=np.float32)
        multiply_affine(matrix, scale, product)
        matrix[:] = product
        self.built = True

    def update(self, node: Any, scratch: np.ndarray, accumulate: bool = True) -> bool:
        if not self.built:
            self._build(node)
        product = np.empty(16, dtype=np.float32)
        multiply_affine(node.world, self.matrix, product)
        node.world[:] = product
        multiply_affine(scratch, self.matrix, product)
        scratch[:] = product
        return True

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _TablePlacementBehavior:
    type: int = 202

    def create(self, scene: Any, node: Any, record: Any) -> TablePlacementMotion:
        return TablePlacementMotion(scene, record, self)


table_placement_motion = _TablePlacementBehavior()


@dataclass(slots=True)
class EraseMotion:
    scene: Any
    record: Any
    behavior: Any
    rotation: bool
    axes: tuple[bool, bool, bool]

    def __init__(self, scene: Any, record: Any, behavior: Any) -> None:
        if record.data is None:
            _fail("erase", "motion without data")
        graph = scene.graph
        self.scene = scene
        self.record = record
        self.behavior = behavior
        data = record.data
        self.rotation = graph.u32(data) != 0
        self.axes = tuple(graph.u32(data + axis * 4) != 0 for axis in range(1, 4))

    def update(self, node: Any, scratch: np.ndarray, accumulate: bool = True) -> bool:
        target = node.world
        produced = False
        if self.rotation:
            scratch[:12] = target[:12]
            produced = True
            x, y, z = target[12], target[13], target[14]
            set_identity(target)
            target[12], target[13], target[14] = x, y, z
        if any(self.axes):
            for axis in range(3):
                old = target[12 + axis]
                value = 0.0 if self.axes[axis] else old
                target[12 + axis] = value
                scratch[12 + axis] = f32(value - old)
            target[15] = 1.0
            scratch[15] = 1.0
            produced = True
        return produced

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _EraseBehavior:
    type: int = 105

    def create(self, scene: Any, node: Any, record: Any) -> EraseMotion:
        return EraseMotion(scene, record, self)


erase_motion = _EraseBehavior()


def _near_zero(value: float) -> bool:
    return abs(f32(value - 0.0)) <= MOTION_EPSILON


def _to_quaternion(transposed: np.ndarray, quaternion: np.ndarray) -> None:
    trace = f32(f32(transposed[0] + transposed[5]) + transposed[10])
    if trace >= 0:
        s = f32(math.sqrt(f32(trace + 1.0)))
        k = f32(-0.5 / s)
        quaternion[3] = f32(s * 0.5)
        quaternion[0] = f32(f32(transposed[6] - transposed[9]) * k)
        quaternion[1] = f32(f32(transposed[8] - transposed[2]) * k)
        quaternion[2] = f32(f32(transposed[1] - transposed[4]) * k)
        return
    axis = 0
    largest = transposed[0]
    if transposed[5] > largest:
        axis = 1
        largest = transposed[5]
    if transposed[10] > largest:
        axis = 2
    if axis == 0:
        s = f32(
            math.sqrt(
                f32(f32(f32(transposed[0] - transposed[5]) - transposed[10]) + 1.0)
            )
        )
        k = f32(0.5 / s)
        quaternion[0] = f32(s * 0.5)
        quaternion[1] = f32(f32(transposed[4] + transposed[1]) * k)
        quaternion[2] = f32(f32(transposed[8] + transposed[2]) * k)
        quaternion[3] = -f32(f32(transposed[6] - transposed[9]) * k)
    elif axis == 1:
        s = f32(
            math.sqrt(
                f32(f32(f32(transposed[5] - transposed[0]) - transposed[10]) + 1.0)
            )
        )
        k = f32(0.5 / s)
        quaternion[1] = f32(s * 0.5)
        quaternion[2] = f32(f32(transposed[9] + transposed[6]) * k)
        quaternion[0] = f32(f32(transposed[4] + transposed[1]) * k)
        quaternion[3] = -f32(f32(transposed[8] - transposed[2]) * k)
    else:
        s = f32(
            math.sqrt(
                f32(f32(transposed[10] - f32(transposed[0] + transposed[5])) + 1.0)
            )
        )
        k = f32(0.5 / s)
        quaternion[2] = f32(s * 0.5)
        quaternion[0] = f32(f32(transposed[8] + transposed[2]) * k)
        quaternion[1] = f32(f32(transposed[9] + transposed[6]) * k)
        quaternion[3] = -f32(f32(transposed[1] - transposed[4]) * k)


def _from_quaternion(quaternion: np.ndarray, transposed: np.ndarray) -> None:
    x, y, z, w = (float(value) for value in quaternion)
    xy = f32(y * x)
    yz = f32(z * y)
    zx = f32(x * z)
    wx = f32(w * x)
    wy = f32(w * y)
    wz = f32(w * z)
    xx = f32(x * x)
    yy = f32(y * y)
    zz = f32(z * z)
    transposed[0] = f32(1.0 - f32(f32(zz + yy) * 2.0))
    transposed[1] = f32(f32(xy - wz) * 2.0)
    transposed[2] = f32(f32(zx + wy) * 2.0)
    transposed[3] = 0.0
    transposed[4] = f32(f32(xy + wz) * 2.0)
    transposed[5] = f32(1.0 - f32(f32(xx + zz) * 2.0))
    transposed[6] = f32(f32(yz - wx) * 2.0)
    transposed[7] = 0.0
    transposed[8] = f32(f32(zx - wy) * 2.0)
    transposed[9] = f32(f32(yz + wx) * 2.0)
    transposed[10] = f32(1.0 - f32(f32(yy + xx) * 2.0))
    transposed[11] = 0.0
    transposed[12] = 0.0
    transposed[13] = 0.0
    transposed[14] = 0.0
    transposed[15] = 1.0


@dataclass(slots=True)
class SeparateEraseMotion:
    scene: Any
    record: Any
    behavior: Any
    flags: tuple[bool, ...]

    def __init__(self, scene: Any, record: Any, behavior: Any) -> None:
        if record.data is None:
            _fail("erase", "motion without data")
        graph = scene.graph
        self.scene = scene
        self.record = record
        self.behavior = behavior
        self.flags = tuple(
            graph.u32(record.data + index * 4) != 0 for index in range(7)
        )

    def update(self, node: Any, scratch: np.ndarray, accumulate: bool = True) -> bool:
        flags = self.flags
        if not any(flags):
            return False
        target = node.world
        original = target.copy()
        transposed = np.empty(16, dtype=np.float32)
        for row in range(4):
            for column in range(4):
                transposed[row * 4 + column] = target[column * 4 + row]
        tx, ty, tz = transposed[3], transposed[7], transposed[11]
        transposed[3] = transposed[7] = transposed[11] = 0.0
        lengths: list[float] = []
        for column in range(3):
            total = 0.0
            for position in range(3):
                a = transposed[position * 4]
                b = transposed[position * 4 + 1]
                d = transposed[position * 4 + 2]
                value = (
                    f32(f32(a + f32(b * 0.0)) + f32(d * 0.0))
                    if column == 0
                    else f32(f32(b + f32(a * 0.0)) + f32(d * 0.0))
                    if column == 1
                    else f32(f32(f32(a * 0.0) + f32(b * 0.0)) + d)
                )
                square = f32(value * value)
                total = square if position == 0 else f32(total + square)
            lengths.append(f32(math.sqrt(total)))
        if not any(_near_zero(length) for length in lengths):
            inverse = [f32(1.0 / length) for length in lengths]
            for row in range(4):
                for column in range(3):
                    transposed[row * 4 + column] = f32(
                        transposed[row * 4 + column] * inverse[column]
                    )
        quaternion = np.zeros(4, dtype=np.float32)
        _to_quaternion(transposed, quaternion)
        norm = f32(
            math.sqrt(
                f32(
                    f32(
                        f32(
                            f32(quaternion[0] * quaternion[0])
                            + f32(quaternion[1] * quaternion[1])
                        )
                        + f32(quaternion[2] * quaternion[2])
                    )
                    + f32(quaternion[3] * quaternion[3])
                )
            )
        )
        if not _near_zero(norm):
            factor = f32(1.0 / norm)
            for index in range(4):
                quaternion[index] = f32(factor * quaternion[index])
        if flags[0]:
            set_identity(transposed)
        else:
            _from_quaternion(quaternion, transposed)
        transposed[3] = 0.0 if flags[1] else tx
        transposed[7] = 0.0 if flags[2] else ty
        transposed[11] = 0.0 if flags[3] else tz
        scale = [1.0 if flags[index + 4] else lengths[index] for index in range(3)]
        for row in range(4):
            for column in range(3):
                transposed[row * 4 + column] = f32(
                    transposed[row * 4 + column] * scale[column]
                )
        for row in range(4):
            for column in range(4):
                target[column * 4 + row] = transposed[row * 4 + column]
        scratch[:] = original
        product = np.empty(16, dtype=np.float32)
        inverse_affine(scratch, product)
        scratch[:] = product
        multiply_affine(scratch, target, product)
        scratch[:] = product
        return True

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _SeparateEraseBehavior:
    type: int = 6002001

    def create(self, scene: Any, node: Any, record: Any) -> SeparateEraseMotion:
        return SeparateEraseMotion(scene, record, self)


separate_erase_motion = _SeparateEraseBehavior()


__all__ = [
    "ChangeStateMotion",
    "EraseMotion",
    "FanPlacementMotion",
    "LinearPlacementMotion",
    "SeparateEraseMotion",
    "TablePlacementMotion",
    "TimeRateMotion",
    "change_state_motion",
    "erase_motion",
    "fan_placement_motion",
    "linear_placement_motion",
    "separate_erase_motion",
    "table_placement_motion",
    "time_rate_motion",
]
