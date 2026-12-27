"""Stage 矩阵、镜头朝向与坐标绑定 motion 的纯求值。"""

from __future__ import annotations

import math
import struct
from typing import Any, NoReturn
from dataclasses import dataclass

import numpy as np

from .stage_random import seeded_value
from .stage_runtime import (
    NODE_KILLED,
    NODE_FIXED_WORLD,
    NODE_COORDINATE_TARGET,
    StageRuntimeRangeError,
    stage_transform_required,
)
from .stage_camera_math import FloatEnv, atan2_float32, up_from_direction
from .stage_motion_math import (
    MOTION_EPSILON,
    f32,
    node_seed,
    translate,
    node_clock,
    rotate_codes,
    set_identity,
    inverse_affine,
    find_node_by_id,
    multiply_affine,
)
from .stage_scene_camera import (
    scene_camera,
    coordinate_camera,
    bind_stage_coordinate_camera,
)

_ENV = FloatEnv(fpcw=0x37F, mxcsr=0x1F80)
_DEGREES_TO_ANGLE_CODE = f32(65536.0 / 360.0)
_ANGLE_CODES_PER_RADIAN = f32(10430.378)
_FACING_LIMIT = f32(0.01)


def _fail(label: str, message: str) -> NoReturn:
    raise StageRuntimeRangeError(f"Stage {label}: {message}")


def _int32(value: int) -> int:
    return struct.unpack("<i", struct.pack("<I", value & 0xFFFFFFFF))[0]


def _seed_of(node: Any, source: int) -> int:
    if source == 0:
        return node_seed(node, False)
    if source == 1:
        return node_seed(node, True)
    return 0


def _randomized(operation: int) -> bool:
    return 4 <= operation <= 7


def _scalar(
    scene: Any,
    record: Any,
    minimum_at: int,
    maximum_at: int,
    seed: int,
) -> float:
    graph = scene.graph
    minimum = graph.f32(minimum_at)
    if not _randomized(record.op):
        return minimum
    maximum = graph.f32(maximum_at)
    return (
        scene.random.float_range(minimum, maximum)
        if record.source > 1
        else seeded_value(seed, minimum, maximum)
    )


def _vector(
    scene: Any,
    record: Any,
    minimum_at: int,
    maximum_at: int,
    seed: int,
    first: bool,
    output: np.ndarray,
) -> None:
    graph = scene.graph
    if not _randomized(record.op):
        for index in range(4):
            output[index] = graph.f32(minimum_at + index * 4)
        return
    offset = 0 if first else 3
    if record.uniform:
        value = _scalar(scene, record, minimum_at, maximum_at, seed + offset)
        output[0] = output[1] = output[2] = value
    else:
        for index in range(3):
            output[index] = _scalar(
                scene,
                record,
                minimum_at + index * 4,
                maximum_at + index * 4,
                seed + offset + index,
            )
    output[3] = 1.0


@dataclass(slots=True)
class _MatrixRecord:
    at: int
    op: int
    channel: int
    mode: int
    source: int
    clock: int
    uniform: bool
    start: float
    end: float
    keep: bool
    current: np.ndarray
    base: np.ndarray
    second: np.ndarray
    rate: float = 0.0
    phase: float = 0.0


def _initialize(scene: Any, node: Any, record: _MatrixRecord, seed: int) -> None:
    at = record.at
    _vector(scene, record, at + 0x34, at + 0x44, seed, True, record.base)
    if record.op in {2, 6, 3, 7}:
        _vector(scene, record, at + 0x54, at + 0x64, seed, False, record.second)
    if record.op in {3, 7}:
        record.rate = f32(
            360.0
            / max(
                _scalar(scene, record, at + 0x24, at + 0x28, seed + 6),
                MOTION_EPSILON,
            )
        )
        record.phase = _scalar(scene, record, at + 0x2C, at + 0x30, seed + 7)
    del node


def _translate_matrix(
    target: np.ndarray, value: np.ndarray, mode: int, output: np.ndarray
) -> None:
    if mode == 1:
        output[12:15] = value[:3]
        output[15] = 1.0
        target[12:15] = value[:3]
        target[15] = 1.0
        return
    if mode == 2:
        x = f32(value[0] + target[12])
        y = f32(value[1] + target[13])
        z = f32(value[2] + target[14])
        output[12], output[13], output[14], output[15] = x, y, z, 1.0
        target[12], target[13], target[14], target[15] = x, y, z, 1.0
        return
    if mode != 0:
        _fail("matrix", f"screen translation mode {mode}")
    for row in range(3):
        output[12 + row] = f32(
            f32(
                f32(f32(output[4 + row] * value[1]) + f32(output[row] * value[0]))
                + f32(output[8 + row] * value[2])
            )
            + output[12 + row]
        )
    output[15] = 1.0
    from .stage_motion_math import multiply_diagonal_translation

    multiply_diagonal_translation(
        target,
        1.0,
        1.0,
        1.0,
        float(output[12]),
        float(output[13]),
        float(output[14]),
    )


def _rotate_matrix(
    target: np.ndarray,
    value: np.ndarray,
    output: np.ndarray,
    accumulate: bool,
) -> None:
    codes = [0, 0, 0]
    for axis in range(3):
        degrees = f32(math.fmod(float(value[axis]), 360.0))
        value[axis] = degrees
        if degrees > 360.0:
            degrees = f32(
                degrees - f32(math.trunc(math.trunc(degrees) / 360.0) * 360.0)
            )
        codes[axis] = math.trunc(f32(degrees * _DEGREES_TO_ANGLE_CODE))
    rotate_codes(target, codes)
    if accumulate:
        rotate_codes(output, codes)


def _scale_matrix(
    target: np.ndarray,
    value: np.ndarray,
    operation: int,
    output: np.ndarray,
    accumulate: bool,
) -> None:
    plus = operation in {1, 2, 5, 6}
    x = f32(value[0] + 1.0) if plus else value[0]
    y = f32(value[1] + 1.0) if plus else value[1]
    z = f32(value[2] + 1.0) if plus else value[2]
    from .stage_motion_math import multiply_diagonal_translation

    multiply_diagonal_translation(target, x, y, z, 0.0, 0.0, 0.0)
    if accumulate:
        multiply_diagonal_translation(output, x, y, z, 0.0, 0.0, 0.0)


@dataclass(slots=True)
class MatrixMotion:
    scene: Any
    node: Any
    record: Any
    behavior: Any
    elapsed: float
    records: list[_MatrixRecord]
    element_ordinal: int

    def __init__(self, scene: Any, node: Any, record: Any, behavior: Any) -> None:
        graph = scene.graph
        self.scene = scene
        self.node = node
        self.record = record
        self.behavior = behavior
        self.elapsed = 0.0
        self.records = []
        data = record.data
        if data is None:
            _fail("matrix", "motion without data")
        self.element_ordinal = graph.u32(data)
        count = graph.u32(data + 4)
        head = graph.target(data + 8)
        for index in range(count):
            at = head + index * 116
            operation = graph.u32(at)
            if operation == 100:
                _fail("matrix", "screen-relative record")
            item = _MatrixRecord(
                at=at,
                op=operation,
                channel=graph.u32(at + 4),
                mode=graph.u32(at + 8),
                source=graph.u32(at + 0xC),
                clock=graph.u32(at + 0x10),
                uniform=graph.u32(at + 0x14) != 0,
                start=graph.f32(at + 0x18),
                end=graph.f32(at + 0x1C),
                keep=graph.u32(at + 0x20) != 0,
                current=np.asarray((0.0, 0.0, 0.0, 1.0), dtype=np.float32),
                base=np.zeros(4, dtype=np.float32),
                second=np.zeros(4, dtype=np.float32),
            )
            _initialize(
                scene,
                node,
                item,
                _seed_of(node, item.source) + index,
            )
            self.records.append(item)

    def update(self, node: Any, scratch: np.ndarray, accumulate: bool = True) -> bool:
        if not stage_transform_required(node):
            self.elapsed = f32(node.delta + self.elapsed)
            return True
        from .stage_motion_math import element_matrix

        produced = False
        if self.record.ordinal >= 0:
            target = element_matrix(node, 100, self.record.ordinal)
            produced = True
        elif self.element_ordinal == 0:
            target = node.world
            produced = True
        else:
            target = element_matrix(node, 100, self.element_ordinal)
        if target is None:
            return produced
        output = np.empty(16, dtype=np.float32)
        product = np.empty(16, dtype=np.float32)
        for record in self.records:
            ended = record.end >= 0.0 and self.elapsed > record.end
            if not (record.start <= self.elapsed and (not ended or record.keep)):
                continue
            if record.channel >= 100:
                _fail("matrix", f"element channel {record.channel}")
            if not ended:
                seed = _seed_of(node, record.source) if record.source == 3 else 0
                current = record.current
                if record.op == 0:
                    current[:] = record.base
                elif record.op == 1:
                    delta = f32(
                        node_clock(node, record.clock, self.elapsed) - record.start
                    )
                    current[3] = 1.0
                    current[0] = f32(delta * record.base[0])
                    current[1] = f32(record.base[1] * delta)
                    current[2] = f32(record.base[2] * delta)
                elif record.op in {2, 6}:
                    if record.op == 6 and record.source == 3:
                        _vector(
                            self.scene,
                            record,
                            record.at + 52,
                            record.at + 68,
                            seed,
                            True,
                            record.base,
                        )
                        _vector(
                            self.scene,
                            record,
                            record.at + 84,
                            record.at + 100,
                            seed,
                            False,
                            record.second,
                        )
                    delta = node.delta
                    elapsed = self.elapsed
                    coefficient = f32(
                        f32(
                            f32(f32(delta + elapsed) * f32(delta + elapsed))
                            - f32(elapsed * elapsed)
                        )
                        * 0.5
                    )
                    x = f32(record.second[0] * coefficient)
                    z = f32(
                        f32(record.base[2] * delta)
                        + f32(record.second[2] * coefficient)
                    )
                    y = f32(
                        f32(record.base[1] * delta)
                        + f32(record.second[1] * coefficient)
                    )
                    current[0] = f32(f32(f32(record.base[0] * delta) + x) + current[0])
                    current[1] = f32(current[1] + y)
                    current[2] = f32(current[2] + z)
                elif record.op in {3, 7}:
                    if record.op == 7 and record.source == 3:
                        _vector(
                            self.scene,
                            record,
                            record.at + 52,
                            record.at + 68,
                            seed,
                            True,
                            record.base,
                        )
                        _vector(
                            self.scene,
                            record,
                            record.at + 84,
                            record.at + 100,
                            seed,
                            False,
                            record.second,
                        )
                        record.rate = f32(
                            360.0
                            / max(
                                _scalar(
                                    self.scene,
                                    record,
                                    record.at + 36,
                                    record.at + 40,
                                    seed + 6,
                                ),
                                MOTION_EPSILON,
                            )
                        )
                        record.phase = _scalar(
                            self.scene,
                            record,
                            record.at + 44,
                            record.at + 48,
                            seed + 7,
                        )
                    clock = node_clock(node, record.clock, self.elapsed)
                    half_y = f32(f32(record.base[1] - record.second[1]) * 0.5)
                    half_z = f32(f32(record.base[2] - record.second[2]) * 0.5)
                    half_x = f32(f32(record.base[0] - record.second[0]) * 0.5)
                    middle_y = f32(f32(record.second[1] + record.base[1]) * 0.5)
                    degrees = f32(f32(record.rate * clock) + record.phase)
                    middle_z = f32(f32(record.second[2] + record.base[2]) * 0.5)
                    middle_x = f32(f32(record.base[0] + record.second[0]) * 0.5)
                    if degrees > 360.0:
                        degrees = f32(
                            degrees
                            - f32(math.trunc(math.trunc(degrees) / 360.0) * 360.0)
                        )
                    sine = f32(
                        _sin_cos(math.trunc(f32(degrees * _DEGREES_TO_ANGLE_CODE)))[0]
                    )
                    current[3] = 1.0
                    current[0] = f32(f32(half_x * sine) + middle_x)
                    current[1] = f32(f32(half_y * sine) + middle_y)
                    current[2] = f32(f32(half_z * sine) + middle_z)
                elif record.op == 4:
                    if record.source == 3:
                        _vector(
                            self.scene,
                            record,
                            record.at + 52,
                            record.at + 68,
                            seed,
                            True,
                            record.base,
                        )
                    current[:] = record.base
                elif record.op == 5:
                    if record.source == 3:
                        _vector(
                            self.scene,
                            record,
                            record.at + 52,
                            record.at + 68,
                            seed,
                            True,
                            record.base,
                        )
                    delta = node.delta
                    record.second[3] = 1.0
                    record.second[2] = f32(record.base[2] * delta)
                    record.second[0] = f32(record.base[0] * delta)
                    record.second[1] = f32(record.base[1] * delta)
                    current[0] = f32(record.second[0] + current[0])
                    current[1] = f32(record.second[1] + current[1])
                    current[2] = f32(record.second[2] + current[2])
            if accumulate or record.channel == 0:
                set_identity(output)
            if record.channel == 0:
                _translate_matrix(target, record.current, record.mode, output)
            elif record.channel == 1:
                _rotate_matrix(target, record.current, output, accumulate)
            elif record.channel == 2:
                _scale_matrix(
                    target,
                    record.current,
                    record.op,
                    output,
                    accumulate,
                )
            if accumulate:
                multiply_affine(scratch, output, product)
                scratch[:] = product
        self.elapsed = f32(node.delta + self.elapsed)
        return produced

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


def _sin_cos(code: int) -> tuple[float, float]:
    from .stage_camera_math import sin_cos_code

    return sin_cos_code(code)


@dataclass(slots=True)
class _MatrixBehavior:
    type: int = 100

    def create(self, scene: Any, node: Any, record: Any) -> MatrixMotion:
        return MatrixMotion(scene, node, record, self)


matrix_motion = _MatrixBehavior()


def _normalize(vector: np.ndarray) -> None:
    squared = f32(
        f32(f32(vector[1] * vector[1]) + f32(vector[0] * vector[0]))
        + f32(vector[2] * vector[2])
    )
    if MOTION_EPSILON > abs(squared) or MOTION_EPSILON > abs(f32(squared - 1.0)):
        return
    factor = f32(1.0 / f32(math.sqrt(squared)))
    vector[0] = f32(factor * vector[0])
    vector[1] = f32(factor * vector[1])
    vector[2] = f32(factor * vector[2])


def _rotation_from_z(vector: np.ndarray, output: np.ndarray) -> bool:
    a0, a1, a2 = 0.0, 0.0, 1.0
    cx = f32(f32(vector[1] * a2) - f32(vector[2] * a1))
    cy = f32(f32(a0 * vector[2]) - f32(vector[0] * a2))
    cz = f32(f32(vector[0] * a1) - f32(a0 * vector[1]))
    dot = f32(f32(f32(vector[0] * a0) + f32(a1 * vector[1])) + f32(vector[2] * a2))
    root = f32(math.sqrt(f32(f32(dot + dot) + 2.0)))
    set_identity(output)
    if _FACING_LIMIT > root:
        return False
    reciprocal = f32(1.0 / root)
    w = f32(root * 0.5)
    x = f32(reciprocal * cx)
    y = f32(reciprocal * cy)
    z = f32(reciprocal * cz)
    yy2 = f32(f32(y * y) + f32(y * y))
    zz2 = f32(f32(z * z) + f32(z * z))
    xx2 = f32(f32(x * x) + f32(x * x))
    xy = f32(y * x)
    wz = f32(w * z)
    zx = f32(z * x)
    wy = f32(w * y)
    zy = f32(z * y)
    wx = f32(w * x)
    output[0] = f32(1.0 - f32(yy2 + zz2))
    output[1] = f32(f32(xy - wz) + f32(xy - wz))
    output[4] = f32(f32(wz + wz) + f32(xy + xy))
    output[2] = f32(f32(wy + wy) + f32(zx + zx))
    output[8] = f32(f32(zx - wy) + f32(zx - wy))
    output[10] = f32(1.0 - f32(xx2 + yy2))
    output[5] = f32(1.0 - f32(xx2 + zz2))
    output[6] = f32(f32(zy - wx) + f32(zy - wx))
    output[9] = f32(f32(wx + wx) + f32(zy + zy))
    return True


@dataclass(slots=True)
class TurnCameraMotion:
    scene: Any
    record: Any
    behavior: Any
    mode: int
    distance: float

    def __init__(self, scene: Any, record: Any, behavior: Any) -> None:
        graph = scene.graph
        if record.data is None:
            _fail("turn camera", "motion without data")
        self.scene = scene
        self.record = record
        self.behavior = behavior
        self.mode = graph.u32(record.data)
        if self.mode > 4:
            _fail("turn camera", f"mode {self.mode}")
        self.distance = graph.f32(record.data + 4)

    def update(self, node: Any, scratch: np.ndarray, accumulate: bool = True) -> bool:
        camera = scene_camera(self.scene)
        target = node.world
        eye = camera["eye"]
        px, py, pz = float(target[12]), float(target[13]), float(target[14])
        if self.mode != 1:
            dx = f32(eye[0] - px)
            dy = f32(eye[1] - py)
            dz = f32(eye[2] - pz)
            inverse = np.empty(16, dtype=np.float32)
            inverse_affine(target, inverse)
            toward = np.empty(3, dtype=np.float32)
            for row in range(3):
                toward[row] = f32(
                    f32(f32(inverse[4 + row] * dy) + f32(inverse[row] * dx))
                    + f32(inverse[8 + row] * dz)
                )
            _normalize(toward)
            turn = np.empty(16, dtype=np.float32)
            if self.mode == 0:
                if not _rotation_from_z(toward, turn):
                    rotate_codes(turn, [0, 0x8000, 0])
                product = np.empty(16, dtype=np.float32)
                multiply_affine(scratch, turn, product)
                scratch[:] = product
                multiply_affine(target, turn, product)
                target[:] = product
            else:
                axis = self.mode - 2
                if axis == 0:
                    angle = f32(
                        atan2_float32(float(toward[1]), float(toward[2]))
                        * -_ANGLE_CODES_PER_RADIAN
                    )
                elif axis == 1:
                    angle = f32(
                        atan2_float32(float(toward[0]), float(toward[2]))
                        * _ANGLE_CODES_PER_RADIAN
                    )
                else:
                    angle = f32(
                        atan2_float32(float(toward[1]), float(toward[0]))
                        * _ANGLE_CODES_PER_RADIAN
                    )
                codes = [0, 0, 0]
                codes[axis] = math.trunc(angle)
                rotate_codes(target, codes)
                rotate_codes(scratch, codes)
            self._offset(target, scratch, eye, px, py, pz)
            return True
        position = (float(eye[0]), float(eye[1]), float(eye[2]))
        at = (
            float(camera["at"][0]),
            float(camera["at"][1]),
            float(camera["at"][2]),
        )
        source_up = camera["up"]
        roll = int(camera["roll"])
        up_values = (
            up_from_direction(
                position,
                at,
                (
                    f32(source_up[0] * 0.0),
                    float(source_up[1]),
                    f32(source_up[2] * 0.0),
                ),
                roll,
                _ENV,
            )
            if roll != 0
            else (
                float(source_up[0]),
                float(source_up[1]),
                float(source_up[2]),
            )
        )
        up = np.asarray(up_values, dtype=np.float32)
        toward = np.asarray(
            (f32(eye[0] - px), f32(eye[1] - py), f32(eye[2] - pz)),
            dtype=np.float32,
        )
        _normalize(toward)
        side = np.asarray(
            (
                f32(f32(up[1] * toward[2]) - f32(up[2] * toward[1])),
                f32(f32(up[2] * toward[0]) - f32(up[0] * toward[2])),
                f32(f32(up[0] * toward[1]) - f32(up[1] * toward[0])),
            ),
            dtype=np.float32,
        )
        _normalize(side)
        for matrix in (target, scratch):
            matrix[0:3] = side
            matrix[4:7] = up
            matrix[8:11] = toward
            matrix[12:15] = (px, py, pz)
            matrix[15] = 1.0
        self._offset(target, scratch, eye, px, py, pz)
        return True

    def _offset(
        self,
        target: np.ndarray,
        scratch: np.ndarray,
        eye: np.ndarray,
        x: float,
        y: float,
        z: float,
    ) -> None:
        if abs(self.distance) <= MOTION_EPSILON:
            return
        toward = np.asarray(
            (f32(eye[0] - x), f32(eye[1] - y), f32(eye[2] - z)),
            dtype=np.float32,
        )
        _normalize(toward)
        for matrix in (target, scratch):
            matrix[12] = f32(f32(toward[0] * self.distance) + x)
            matrix[13] = f32(f32(toward[1] * self.distance) + y)
            matrix[14] = f32(f32(toward[2] * self.distance) + z)
            matrix[15] = 1.0

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _TurnCameraBehavior:
    type: int = 120

    def create(self, scene: Any, node: Any, record: Any) -> TurnCameraMotion:
        return TurnCameraMotion(scene, record, self)


turn_camera_motion = _TurnCameraBehavior()


def _bind_coordinate(node: Any, target: Any | None) -> None:
    node.coordinate_parent = target
    if target is None:
        return
    node.flags &= ~NODE_FIXED_WORLD
    target.flags |= NODE_COORDINATE_TARGET


def _keep_translation(matrix: np.ndarray) -> None:
    x, y, z = matrix[12], matrix[13], matrix[14]
    matrix.fill(0.0)
    matrix[0] = matrix[5] = matrix[10] = matrix[15] = 1.0
    matrix[12], matrix[13], matrix[14] = x, y, z


def _freeze_world(node: Any) -> None:
    node.flags |= NODE_FIXED_WORLD
    if node.fixed_world is not None:
        node.fixed_world[:] = node.world
    else:
        node.fixed_world = node.world.copy()


@dataclass(slots=True)
class CoordinateMotion:
    scene: Any
    node: Any
    record: Any
    behavior: Any
    entry: int
    finished: bool = False

    def __init__(self, scene: Any, node: Any, record: Any, behavior: Any) -> None:
        graph = scene.graph
        self.scene = scene
        self.node = node
        self.record = record
        self.behavior = behavior
        data = record.data
        if data is None:
            _fail("coordinate", "motion without data")
        count = graph.i32(data)
        index = 0
        if (node.count & 0xFFFFFFFF) > 1 and count > node.ordinal:
            index = node.ordinal
        if count <= index:
            _fail("coordinate", "no entry for the instance")
        self.entry = graph.target(data + 4) + index * 20
        kind = graph.i32(self.entry)
        if kind not in {0, -3, -2}:
            _fail("coordinate", f"target kind {kind}")
        self.finished = False
        if kind in {-3, -2}:
            coordinate_camera(scene)

    def update(self, node: Any, scratch: np.ndarray, accumulate: bool = True) -> bool:
        if self.finished:
            return False
        graph = node.scene.graph
        kind = graph.i32(self.entry)
        if kind in {-3, -2}:
            camera = coordinate_camera(node.scene)
            vector = camera["eye"] if kind == -3 else camera["target"]
            _freeze_world(node)
            set_identity(node.world)
            node.world[12:15] = vector
            translate(
                scratch,
                float(vector[0]),
                float(vector[1]),
                float(vector[2]),
            )
            return True
        target = find_node_by_id(node.scene, graph.i32(self.entry + 4))
        if target is None or node.record is None:
            return False
        _bind_coordinate(node, target)
        node.world[:] = target.world
        produced = False
        if graph.i32(self.entry + 8) == 1:
            scratch[:12] = node.world[:12]
            produced = True
            _keep_translation(node.world)
        node.coordinate_mode = 0
        node.translation_only = 0
        self.finished = True
        return produced

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _CoordinateBehavior:
    type: int = 250

    def create(self, scene: Any, node: Any, record: Any) -> CoordinateMotion:
        return CoordinateMotion(scene, node, record, self)


coordinate_motion = _CoordinateBehavior()


def _jointless(node: Any) -> bool:
    if node.scene.options.generic_nodes:
        return True
    return node.record is not None and node.record.type in {2, 3}


@dataclass(slots=True)
class MultiCoordinateMotion:
    scene: Any
    node: Any
    record: Any
    behavior: Any
    data: int
    joint: int = 0
    target: Any | None = None

    def __init__(self, scene: Any, node: Any, record: Any, behavior: Any) -> None:
        graph = scene.graph
        if record.data is None:
            _fail("coordinate", "motion without data")
        self.scene = scene
        self.node = node
        self.record = record
        self.behavior = behavior
        self.joint = 0
        self.target = None
        self.data = record.data
        kind = graph.i32(self.data + 8)
        mode = graph.i32(self.data + 16)
        if mode < 0 or mode > 2:
            _fail("coordinate", f"multi-coordinate joint mode {mode}")
        if kind in {-3, -2}:
            coordinate_camera(scene)
        self.select(node)

    def select(self, node: Any) -> None:
        if self.target is not None:
            return
        graph = node.scene.graph
        kind = graph.i32(self.data + 8)
        if -4 < kind < 0:
            return
        target = node.parent if kind == -4 else find_node_by_id(node.scene, kind)
        self.target = target
        _bind_coordinate(node, target)
        if target is None:
            return

        def named(site: int) -> int:
            name = graph.pointer(site)
            if name is None or _jointless(target):
                return -1
            behavior = node.scene.options.nodes.get(target.record.type)
            joint_index = getattr(behavior, "joint_index", None)
            return joint_index(target, name) if joint_index is not None else -1

        mode = graph.i32(self.data + 16)
        if mode == 0:
            self.joint = _int32(node.spawn_index + graph.i32(self.data + 20))
        elif mode == 1:
            self.joint = _int32(node.spawn_index + named(self.data + 24))
        else:
            if node.spawn_index > graph.i32(self.data):
                self.joint = -1
                return
            entry = graph.target(self.data + 4) + node.spawn_index * 12
            self.joint = (
                graph.i32(entry + 4) if graph.i32(entry) == 0 else named(entry + 8)
            )

    def update(self, node: Any, scratch: np.ndarray, accumulate: bool = True) -> bool:
        graph = node.scene.graph
        kind = graph.i32(self.data + 8)
        if -4 < kind < 0:
            _freeze_world(node)
            if kind in {-3, -2}:
                camera = coordinate_camera(node.scene)
                vector = camera["eye"] if kind == -3 else camera["target"]
                set_identity(node.world)
                node.world[12:15] = vector
            return False
        self.select(node)
        target = self.target
        if target is None:
            return False
        node.world[:] = target.world
        resolved = False
        if self.joint >= 0 and not _jointless(target):
            behavior = node.scene.options.nodes.get(target.record.type)
            joint = getattr(behavior, "joint", None)
            if joint is None:
                _fail("coordinate", f"joint matrix of node type {target.record.type}")
            resolved = bool(joint(target, node.world, self.joint, -1))
        if graph.i32(self.data + 12) == 1:
            _keep_translation(node.world)
        if graph.u32(self.data + 28) != 0 and not resolved:
            node.flags |= NODE_KILLED
        return False

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _MultiCoordinateBehavior:
    type: int = 6002002

    def create(self, scene: Any, node: Any, record: Any) -> MultiCoordinateMotion:
        return MultiCoordinateMotion(scene, node, record, self)


multi_coordinate_motion = _MultiCoordinateBehavior()


__all__ = [
    "CoordinateMotion",
    "MatrixMotion",
    "MultiCoordinateMotion",
    "TurnCameraMotion",
    "bind_stage_coordinate_camera",
    "coordinate_motion",
    "matrix_motion",
    "multi_coordinate_motion",
    "turn_camera_motion",
]
