"""Stage goal 变换 motion 的纯求值。"""

from __future__ import annotations

import math
from typing import Any, NoReturn
from dataclasses import dataclass

import numpy as np

from .stage_runtime import StageRuntimeRangeError, stage_transform_required
from .stage_elements import MatrixElement, nth_element
from .stage_camera_math import sin_cos_code
from .stage_motion_math import (
    MOTION_EPSILON,
    f32,
    sine,
    angle_code,
    node_clock,
    rotate_codes,
    set_identity,
    inverse_affine,
    multiply_affine,
    translate_local,
)
from .stage_scene_camera import scene_camera, display_camera_matrix

_RECORD_BYTES = 92


def _fail(message: str) -> NoReturn:
    raise StageRuntimeRangeError(f"Stage goal: {message}")


def _divide_f32(numerator: float, denominator: float) -> float:
    with np.errstate(divide="ignore", invalid="ignore"):
        return float(np.float32(numerator) / np.float32(denominator))


def _fraction(value: float) -> float:
    return (
        f32(value - math.floor(value))
        if value >= 0.0
        else f32(value - math.ceil(value))
    )


@dataclass(frozen=True, slots=True)
class _GoalRecord:
    at: int
    start: float
    channel: int
    duration: float
    duration_limit: float
    kind: int
    curve: int
    exponent: float
    randomized: bool
    linked: bool
    sourced: bool
    coordinate: int


@dataclass(slots=True)
class GoalMotion:
    scene: Any
    node: Any
    record: Any
    behavior: Any
    records: list[_GoalRecord]
    values: np.ndarray
    durations: np.ndarray
    times: np.ndarray
    states: np.ndarray
    starts: np.ndarray
    base: np.ndarray
    current: np.ndarray
    loop_limit: int
    keep: bool
    restart: bool
    element_index: int
    mode: int
    total_duration: float
    clock: int
    lead: float
    duration_origin: float = 0.0
    skipped_start: bool = False
    began: bool = False
    loops: int = 0
    elapsed: float = 0.0
    initialized: bool = False
    finished: bool = False
    reset_transform: bool = False

    def __init__(self, scene: Any, node: Any, record: Any, behavior: Any) -> None:
        graph = scene.graph
        self.scene = scene
        self.node = node
        self.record = record
        self.behavior = behavior
        self.duration_origin = 0.0
        self.skipped_start = False
        self.began = False
        self.elapsed = 0.0
        self.initialized = False
        self.finished = False
        self.reset_transform = False
        data = record.data
        if data is None:
            _fail("motion without data")
        self.element_index = graph.i32(data + 8)
        self.mode = graph.u32(data + 12)
        if self.mode > 3:
            _fail(f"target mode {self.mode}")
        self.clock = graph.u32(data + 28)
        if self.clock > 3:
            _fail(f"start clock {self.clock}")
        self.lead = graph.f32(data + 32)
        self.total_duration = graph.f32(data + 36)
        self.loop_limit = graph.i32(data + 16)
        self.loops = self.loop_limit
        self.keep = graph.u32(data + 20) != 0
        self.restart = graph.u32(data + 24) != 0
        count = graph.i32(data + 4)
        head = graph.target(data) if count > 0 else 0
        records: list[_GoalRecord] = []
        for index in range(count):
            at = head + index * _RECORD_BYTES
            kind = graph.u32(at + 0x28)
            if kind > 2:
                _fail(f"interpolation kind {kind}")
            sourced = graph.u32(at + 0x40) != 0
            if sourced and graph.u32(at + 0x4C) > 2:
                _fail(f"source scope {graph.u32(at + 0x4C)}")
            channel = graph.u32(at + 0x24)
            if channel > 2:
                _fail(f"channel {channel}")
            coordinate = graph.u32(at + 0x34)
            if self.mode == 3 and channel == 0 and coordinate > 4:
                _fail(f"target coordinate {coordinate}")
            curve = graph.u32(at + 0x38)
            if curve > 5:
                _fail(f"curve {curve}")
            records.append(
                _GoalRecord(
                    at=at,
                    start=graph.f32(at + 0x20),
                    channel=channel,
                    duration=graph.f32(at + 0x2C),
                    duration_limit=graph.f32(at + 0x30),
                    kind=kind,
                    curve=curve,
                    exponent=graph.f32(at + 0x3C),
                    randomized=graph.u32(at + 0x54) != 0,
                    linked=graph.u32(at + 0x58) != 0,
                    sourced=sourced,
                    coordinate=coordinate,
                )
            )
        self.records = records
        self.values = np.zeros(count * 4, dtype=np.float32)
        self.durations = np.zeros(count, dtype=np.float32)
        self.times = np.zeros(count, dtype=np.float32)
        self.states = np.zeros(count, dtype=np.uint8)
        self.starts = np.asarray([item.start for item in records], dtype=np.float32)
        self.base = np.eye(4, dtype=np.float32).reshape(-1)
        self.current = np.eye(4, dtype=np.float32).reshape(-1)
        self._begin(node)

    def _duration(self, record: _GoalRecord) -> float:
        return (
            self.scene.random.float_range(record.duration_limit, record.duration)
            if record.duration_limit >= 0.0
            else record.duration
        )

    def _begin(self, node: Any) -> None:
        self.duration_origin = max(node_clock(node, self.clock, 0.0), 0.0)
        lead = f32(self.lead + self.duration_origin)
        if lead > 0.0:
            self.skipped_start = True
        if lead < 0.0:
            return
        self.elapsed = f32(self.elapsed + lead)
        remaining = lead
        for index, record in enumerate(self.records):
            self.times[index] = 0.0
            self.states[index] = 0
            duration = self._duration(record)
            self.durations[index] = duration
            if self.skipped_start:
                start = self.starts[index]
                if start >= 0.0:
                    if f32(lead - start) < duration:
                        if start <= lead:
                            self.times[index] = f32(lead - start)
                        elif not self.began:
                            self.starts[index] = f32(start - lead)
                    else:
                        self.times[index] = duration
                    remaining = max(f32(f32(lead - self.starts[index]) - duration), 0.0)
                elif remaining < duration:
                    self.times[index] = remaining
                    remaining = 0.0
                else:
                    self.times[index] = duration
                    remaining = f32(remaining - duration)
                self.states[index] = 1
        self.began = True

    def _initialize(self, node: Any) -> None:
        graph = self.scene.graph
        random = self.scene.random
        previous = np.zeros(3, dtype=np.float32)
        for index, record in enumerate(self.records):
            at = record.at
            value = self.values[index * 4 : index * 4 + 4]
            self.durations[index] = self._duration(record)
            if record.randomized:
                if record.linked:
                    low = graph.f32(at + 0x10)
                    high = graph.f32(at)
                    value[0] = random.float_range(low, high)
                    amount = _divide_f32(f32(float(value[0]) - low), f32(high - low))
                    for axis in range(1, 3):
                        value[axis] = f32(
                            f32(f32(1.0 - amount) * graph.f32(at + 0x10 + axis * 4))
                            + f32(graph.f32(at + axis * 4) * amount)
                        )
                else:
                    for axis in range(3):
                        value[axis] = random.float_range(
                            graph.f32(at + 0x10 + axis * 4),
                            graph.f32(at + axis * 4),
                        )
            else:
                for axis in range(4):
                    value[axis] = graph.f32(at + axis * 4)
            value[3] = 0.0
            if self.mode == 3 and record.channel == 0:
                if record.coordinate == 0:
                    for axis in range(3):
                        value[axis] = f32(previous[axis] + value[axis])
                else:
                    matrix = self._target(node)
                    if matrix is None:
                        return
                    x, y, z = float(value[0]), float(value[1]), float(value[2])
                    if record.coordinate == 1:
                        inverse = np.empty(16, dtype=np.float32)
                        inverse_affine(matrix, inverse)
                        for axis in range(3):
                            value[axis] = f32(
                                f32(
                                    f32(
                                        f32(inverse[axis + 4] * y)
                                        + f32(inverse[axis] * x)
                                    )
                                    + f32(inverse[axis + 8] * z)
                                )
                                + inverse[axis + 12]
                            )
                        value[3] = 1.0
                    else:
                        converted = np.asarray((x, y, z), dtype=np.float32)
                        if record.coordinate >= 3:
                            camera = display_camera_matrix(self.scene)
                            if record.coordinate == 3:
                                inverse = np.empty(16, dtype=np.float32)
                                inverse_affine(camera, inverse)
                                for axis in range(3):
                                    converted[axis] = f32(
                                        f32(
                                            f32(
                                                f32(inverse[axis] * x)
                                                + f32(inverse[axis + 4] * y)
                                            )
                                            + f32(inverse[axis + 8] * z)
                                        )
                                        + inverse[axis + 12]
                                    )
                            else:
                                for axis in range(3):
                                    converted[axis] = f32(
                                        f32(
                                            f32(camera[axis * 4 + 1] * y)
                                            + f32(camera[axis * 4] * x)
                                        )
                                        + f32(camera[axis * 4 + 2] * z)
                                    )
                        roll = int(scene_camera(self.scene)["roll"])
                        if roll > 0:
                            sin_value, cos_value = sin_cos_code(-roll)
                            cx, cy = float(converted[0]), float(converted[1])
                            converted[0] = f32(
                                f32(cx * cos_value) - f32(cy * sin_value)
                            )
                            converted[1] = f32(
                                f32(cx * sin_value) + f32(cy * cos_value)
                            )
                        for axis in range(3):
                            result = f32(
                                f32(
                                    f32(matrix[axis * 4] * converted[0])
                                    + f32(matrix[axis * 4 + 1] * converted[1])
                                )
                                + f32(matrix[axis * 4 + 2] * converted[2])
                            )
                            value[axis] = (
                                result
                                if record.coordinate == 3
                                else f32(result + previous[axis])
                            )
                previous[:] = value[:3]
        self.initialized = True

    def _target(self, node: Any) -> np.ndarray | None:
        if self.element_index >= 0:
            element = nth_element(node, 100, self.element_index)
            return element.matrix if isinstance(element, MatrixElement) else None
        return node.world

    def _approach(self, index: int, accumulator: np.ndarray, value: np.ndarray) -> bool:
        record = self.records[index]
        time = float(self.times[index])
        duration = float(self.durations[index])
        if record.kind == 2:
            running = time < duration
            span = time if running else duration
            for axis in range(3):
                accumulator[axis] = f32(accumulator[axis] + f32(value[axis] * span))
            if not running:
                self.states[index] = 2
            return not running
        if record.kind == 1:
            dx = f32(value[0] - accumulator[0])
            dy = f32(value[1] - accumulator[1])
            dz = f32(value[2] - accumulator[2])
            squared = f32(f32(f32(dx * dx) + f32(dy * dy)) + f32(dz * dz))
            reciprocal = (
                1.0
                if abs(squared) < MOTION_EPSILON
                or abs(f32(squared - 1.0)) < MOTION_EPSILON
                else f32(1.0 / f32(math.sqrt(squared)))
            )
            span = f32(time * duration)
            accumulator[0] = f32(accumulator[0] + f32(f32(dx * reciprocal) * span))
            accumulator[1] = f32(accumulator[1] + f32(f32(dy * reciprocal) * span))
            accumulator[2] = f32(accumulator[2] + f32(f32(dz * reciprocal) * span))
            remaining = f32(
                f32(
                    f32(f32(value[0] - accumulator[0]) * dx)
                    + f32(f32(value[1] - accumulator[1]) * dy)
                )
                + f32(f32(value[2] - accumulator[2]) * dz)
            )
            if remaining >= MOTION_EPSILON:
                return False
            accumulator[:3] = value[:3]
            self.states[index] = 2
            return True
        if not (time < duration):
            accumulator[:3] = value[:3]
            self.states[index] = 2
            return True
        dx = f32(value[0] - accumulator[0])
        dy = f32(value[1] - accumulator[1])
        dz = f32(value[2] - accumulator[2])
        factor = 0.0
        if duration > MOTION_EPSILON:
            if record.curve == 0:
                factor = f32(time / duration)
            elif record.curve == 1:
                factor = sine(angle_code(f32(f32(time * 90.0) / duration)))
            elif record.curve == 2:
                factor = f32(
                    sine(angle_code(f32(f32(f32(time * 90.0) / duration) + 270.0)))
                    + 1.0
                )
            else:
                exponent = (
                    f32(1.0 / record.exponent) if record.curve == 4 else record.exponent
                )
                factor = f32(math.pow(f32(time / duration), exponent))
        accumulator[0] = f32(accumulator[0] + f32(dx * factor))
        accumulator[1] = f32(accumulator[1] + f32(dy * factor))
        accumulator[2] = f32(accumulator[2] + f32(dz * factor))
        return False

    def _source(self, node: Any, record: _GoalRecord) -> np.ndarray:
        graph = self.scene.graph
        scope = graph.u32(record.at + 76)
        first = node.parent if scope == 1 else node
        if scope == 2:
            while first is not None and first.parent is not None:
                first = first.parent
        identifier = graph.u32(record.at + 72)

        def find(start: Any) -> Any | None:
            siblings = start.parent.children if start.parent is not None else [start]
            first_index = next(
                (
                    index
                    for index, candidate in enumerate(siblings)
                    if candidate is start
                ),
                None,
            )
            if first_index is None:
                return None
            for index in range(first_index, len(siblings)):
                current = siblings[index]
                if current.flags & 1:
                    continue
                if current.record is not None and current.record.id == identifier:
                    return current
                child = current.children[0] if current.children else None
                found = find(child) if child is not None else None
                if found is not None:
                    return found
            return None

        target = find(first) if first is not None else None
        value = np.zeros(4, dtype=np.float32)
        if target is None:
            return value
        matrix = np.eye(4, dtype=np.float32).reshape(-1)
        for axis in range(3):
            matrix[12 + axis] = graph.f32(record.at + axis * 4)
        joint = graph.i32(record.at + 80)
        if joint < 0:
            product = np.empty(16, dtype=np.float32)
            multiply_affine(matrix, target.world, product)
            matrix[:] = product
        elif not self.scene.options.generic_nodes and target.record is not None:
            behavior = self.scene.options.nodes.get(target.record.type)
            callback = getattr(behavior, "joint", None)
            if callback is not None:
                callback(target, matrix, joint, -1)
        value[:3] = matrix[12:15]
        return value

    def update(self, node: Any, scratch: np.ndarray, accumulate: bool = True) -> bool:
        if not self.initialized:
            self._initialize(node)
        target = self._target(node)
        if target is None:
            return False
        if self.reset_transform:
            node.transform_epoch += 1
            self.reset_transform = False
        if self.finished:
            if not stage_transform_required(node):
                return True
            if self.mode == 1:
                target[12:15] = 0.0
                target[15] = 1.0
            product = np.empty(16, dtype=np.float32)
            multiply_affine(target, self.base, product)
            target[:] = product
            multiply_affine(scratch, self.base, product)
            scratch[:] = product
            return True
        delta = node.delta
        translation = np.asarray((0.0, 0.0, 0.0, 1.0), dtype=np.float32)
        rotation = np.asarray((0.0, 0.0, 0.0, 1.0), dtype=np.float32)
        scale = np.ones(4, dtype=np.float32)
        translated = self.mode == 1
        if translated:
            translation[:3] = target[12:15]
            target[12:15] = 0.0
            target[15] = 1.0
        rotated = False
        scaled = False
        done = True
        current = self.current
        current[:] = self.base
        deferred = not stage_transform_required(node)
        product = np.empty(16, dtype=np.float32)
        for index, record in enumerate(self.records):
            start = self.starts[index]
            if start >= 0.0:
                if self.elapsed < start:
                    done = False
                    continue
                if self.states[index] == 0:
                    self.times[index] = f32(self.elapsed - start)
                    self.states[index] = 1
            elif index > 0:
                if self.states[index - 1] != 2:
                    done = False
                    continue
                if self.states[index] == 0:
                    carried = _fraction(float(self.durations[index - 1]))
                    if carried > MOTION_EPSILON:
                        self.times[index] = f32(delta - carried)
                    elif not self.skipped_start:
                        self.times[index] = 0.0
                    self.states[index] = 1
            accumulator = (
                translation
                if record.channel == 0
                else rotation
                if record.channel == 1
                else scale
            )
            if deferred:
                if self.times[index] < self.durations[index]:
                    done = False
                else:
                    self.states[index] = 2
            else:
                value = (
                    self._source(node, record)
                    if record.channel == 0 and record.sourced
                    else self.values[index * 4 : index * 4 + 4]
                )
                if not self._approach(index, accumulator, value):
                    done = False
            if record.channel == 0:
                translated = True
            elif record.channel == 1:
                rotated = True
            else:
                scaled = True
            self.times[index] = f32(self.times[index] + delta)
        if deferred and not done:
            self.elapsed = f32(self.elapsed + delta)
            return True
        if deferred and done:
            scale.fill(1.0)
            for index in range(len(self.records)):
                self._approach(index, scale, self.values[index * 4 : index * 4 + 4])
        if translated:
            if self.mode == 2:
                inverse = np.empty(16, dtype=np.float32)
                inverse_affine(display_camera_matrix(self.scene), inverse)
                x, y, z = (
                    float(translation[0]),
                    float(translation[1]),
                    float(translation[2]),
                )
                for axis in range(3):
                    translation[axis] = f32(
                        f32(
                            f32(f32(inverse[axis + 4] * y) + f32(inverse[axis] * x))
                            + f32(inverse[axis + 8] * z)
                        )
                        + inverse[axis + 12]
                    )
            translate_local(
                current,
                float(translation[0]),
                float(translation[1]),
                float(translation[2]),
            )
        if rotated:
            rotate_codes(
                current,
                [
                    angle_code(float(rotation[0])),
                    angle_code(float(rotation[1])),
                    angle_code(float(rotation[2])),
                ],
            )
        if scaled:
            diagonal = np.empty(16, dtype=np.float32)
            set_identity(diagonal)
            diagonal[0] = scale[0]
            diagonal[5] = scale[1]
            diagonal[10] = scale[2]
            multiply_affine(current, diagonal, product)
            current[:] = product
        multiply_affine(target, current, product)
        target[:] = product
        scratch[:] = current
        if self.total_duration >= 0.0 and self.elapsed >= f32(
            self.duration_origin + self.total_duration
        ):
            if self.restart:
                done = True
            else:
                self.finished = True
                self.skipped_start = False
                self.base[:] = current
        if done:
            if self.keep:
                self.base[:] = current
            self.loops -= 1
            if self.loop_limit < 0 or self.loops >= 0:
                self.reset_transform = not self.keep
                self.times.fill(0.0)
                self.states.fill(0)
                self.elapsed = 0.0
                if self.restart:
                    self._begin(node)
            else:
                self.finished = True
                self.base[:] = current
        else:
            self.elapsed = f32(self.elapsed + delta)
        return True

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _GoalBehavior:
    type: int = 106

    def create(self, scene: Any, node: Any, record: Any) -> GoalMotion:
        return GoalMotion(scene, node, record, self)


goal_motion = _GoalBehavior()


__all__ = ["GoalMotion", "goal_motion"]
