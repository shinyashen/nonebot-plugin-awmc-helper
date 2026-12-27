"""Stage motion set 动画、镜头和 UV 选择和播放状态机。"""

from __future__ import annotations

import math
from typing import Any, NoReturn
from dataclasses import field, dataclass

import numpy as np

from .stage_model import cvu_frame_count
from .stage_random import SEEDED_TABLE
from .stage_runtime import StageRuntimeRangeError
from .stage_elements import (
    CameraElement,
    AnimationElement,
    motion_element,
)
from .stage_camera_math import atan2_float32
from .stage_motion_math import (
    f32,
    node_seed,
    rotate_codes,
    multiply_affine,
)
from .stage_motion_commands import COMMAND_BYTES, run_command, check_command

_ANIMATION_ELEMENT = 400
_UV_ELEMENT = 402
_RECORD_BYTES = 92
_KIND_ANIMATION = 0
_KIND_CAMERA = 1
_KIND_UV = 3
_SELECT_SEQUENTIAL = 0
_SELECT_RANDOM = 1
_SELECT_HOLD = 2
_PICK_RANDOM = 2
_UNSET = -1
_BY_ORDINAL = -2
_ANGLE_CODES_PER_RADIAN = f32(10430.378)
_RECORD_DEGREES_TO_CODE = 182


def _fail(message: str) -> NoReturn:
    raise StageRuntimeRangeError(f"Stage motion set: {message}")


@dataclass(slots=True)
class MotionSet:
    scene: Any
    node: Any
    record: Any
    behavior: Any
    ordinal_select: bool
    data: int
    kind: int
    mode: int
    selection_source: int
    matrix_joint: int
    matrix: np.ndarray
    records: int
    record_count: int
    receiver: AnimationElement | CameraElement | None
    primary: AnimationElement | None
    camera: CameraElement | None
    blend_enabled: bool
    blend_rate: float
    record_index: int = 0
    passes: int = 0
    current: int = -1
    phase: float = 0.0
    lower: float = 0.0
    upper: float = 0.0
    loops: int = 0
    hold_loop: float = 0.0
    hold_end: float = 0.0
    rate: float = 0.0
    parameters: np.ndarray = field(
        default_factory=lambda: np.full(5, -1.0, dtype=np.float32)
    )
    initialized: bool = False
    finished: bool = False
    blending: bool = False
    blend_weight: float = 0.0
    blend_source: float = -1.0

    def __init__(
        self,
        scene: Any,
        node: Any,
        record: Any,
        behavior: Any,
        ordinal_select: bool,
    ) -> None:
        graph = scene.graph
        if record.data is None:
            _fail("motion without data")
        self.scene = scene
        self.node = node
        self.record = record
        self.behavior = behavior
        self.ordinal_select = ordinal_select
        self.data = record.data
        self.record_index = 0
        self.current = -1
        self.phase = 0.0
        self.lower = 0.0
        self.upper = 0.0
        self.loops = 0
        self.hold_loop = 0.0
        self.hold_end = 0.0
        self.rate = 0.0
        self.parameters = np.full(5, -1.0, dtype=np.float32)
        self.initialized = False
        self.finished = False
        self.blending = False
        self.blend_weight = 0.0
        self.blend_source = -1.0
        self.kind = graph.i32(self.data)
        self.mode = graph.i32(self.data + 4)
        self.selection_source = graph.i32(self.data + 12)
        self.matrix_joint = graph.i32(self.data + 24)
        self.matrix = np.eye(4, dtype=np.float32).reshape(-1)
        self.passes = graph.i32(self.data + 8)
        self.record_count = graph.i32(self.data + 28)
        if self.record_count <= 0:
            _fail("no records")
        self.records = graph.target(self.data + 32)
        if self.kind not in {_KIND_ANIMATION, _KIND_CAMERA, _KIND_UV}:
            _fail(f"receiver kind {self.kind}")
        self.blend_enabled = graph.u32(self.data + 16) != 0
        blend_frames = graph.i32(self.data + 20)
        self.blend_rate = (
            f32(1.0 / f32(float(blend_frames))) if blend_frames > 0 else 0.0
        )
        if (
            self.mode < _SELECT_SEQUENTIAL
            or self.mode > _SELECT_HOLD
            or (
                self.mode != _SELECT_SEQUENTIAL
                and (self.selection_source < 0 or self.selection_source > _PICK_RANDOM)
            )
        ):
            _fail(f"record selection {self.mode}/{self.selection_source}")
        for index in range(self.record_count):
            self._check(self.records + index * _RECORD_BYTES)
        primary_element = motion_element(node, record, _ANIMATION_ELEMENT)
        camera_element = motion_element(node, record, 600)
        self.primary = (
            primary_element if isinstance(primary_element, AnimationElement) else None
        )
        self.camera = (
            camera_element if isinstance(camera_element, CameraElement) else None
        )
        if self.kind == _KIND_CAMERA:
            self.receiver = self.camera
        elif self.kind == _KIND_UV:
            uv = motion_element(node, record, _UV_ELEMENT)
            self.receiver = uv if isinstance(uv, AnimationElement) else None
        else:
            self.receiver = self.primary
        if not scene.options.generic_nodes:
            if (
                self.receiver is not None
                and self.receiver.count > 0
                and getattr(scene.options, "animation", None) is None
            ):
                _fail("animation resources are not available")

    def set_parameter(self, index: int, value: float) -> None:
        if index >= len(self.parameters):
            return
        self.parameters[index] = value
        if index == 2:
            self.rate = float(self.parameters[2])

    def _check(self, at: int) -> None:
        graph = self.scene.graph
        if graph.u32(at + 44) > 7 or graph.u32(at + 60) > 6:
            _fail("record transform mode")
        if graph.u32(at + 80) != 0:
            commands = graph.target(at + 84)
            for index in range(graph.i32(at + 88)):
                check_command(graph, commands + index * COMMAND_BYTES)

    def _frame_count(self) -> int:
        receiver = self.receiver
        if isinstance(receiver, CameraElement):
            animation = receiver.animation()
            return animation.last_frame if animation is not None else 0
        resolve = getattr(self.scene.options, "animation", None)
        if (
            not isinstance(receiver, AnimationElement)
            or resolve is None
            or receiver.index >= receiver.count
        ):
            return 0
        data = resolve(receiver.ordinals[receiver.index])
        if not data:
            _fail("animation resource is not a container")
        frames = cvu_frame_count(data)
        return frames if receiver.type == _ANIMATION_ELEMENT else frames - 1

    def _next(self, node: Any) -> None:
        graph = self.scene.graph
        if self.initialized:
            ended = self.records + self.current * _RECORD_BYTES
            if graph.u32(ended + 80) != 0:
                commands = graph.target(ended + 84)
                for index in range(graph.i32(ended + 88)):
                    run_command(
                        node,
                        commands + index * COMMAND_BYTES,
                        -1,
                    )
        if self.mode == _SELECT_RANDOM or (
            self.mode == _SELECT_HOLD and not self.initialized
        ):
            self.record_index = (
                self.scene.random.int_below(self.record_count - 1)
                if self.selection_source == _PICK_RANDOM
                else SEEDED_TABLE[node_seed(node, self.selection_source == 1) & 0xFF]
                % self.record_count
            )
        elif self.initialized:
            if self.record_index == self.record_count - 1:
                if self.passes == 0:
                    self.finished = True
                    if self.primary is not None:
                        self.primary.finish()
                    if self.camera is not None:
                        self.camera.finish()
                    return
                if self.passes > 0:
                    self.passes -= 1
                self.record_index = 0
            else:
                self.record_index += 1
        if self.initialized and self.matrix_joint >= 0:
            self._accumulate(node)
        self._begin(node)

    def _begin(self, node: Any) -> None:
        graph = self.scene.graph
        random = self.scene.random
        at = self.records + self.record_index * _RECORD_BYTES
        self.blend_source = graph.f32(
            self.records
            + (self.current if self.current >= 0 else 0) * _RECORD_BYTES
            + 76
        )
        self.blending = self.blend_enabled
        self.blend_weight = 0.0
        self.current = self.record_index
        receiver = self.receiver
        selection = float(self.parameters[0])
        animation = graph.i32(at) if selection == _UNSET else math.trunc(selection)
        if selection == _UNSET and animation == _UNSET:
            animation = (
                random.int_below(receiver.count - 1)
                if receiver is not None and receiver.count > 0
                else 0
            )
        if selection == _UNSET and animation == _BY_ORDINAL and self.ordinal_select:
            animation = node.ordinal
        if isinstance(receiver, CameraElement):
            receiver.select(animation)
        elif isinstance(receiver, AnimationElement):
            second = (
                _UNSET
                if self.kind == _KIND_UV
                else (
                    graph.i32(at + 4)
                    if float(self.parameters[1]) == _UNSET
                    else math.trunc(float(self.parameters[1]))
                )
            )
            receiver.select(animation, second)
        self.rate = graph.f32(at + 8)
        self.parameters[2] = self.rate
        frames = self._frame_count()
        start = (
            graph.f32(at + 12)
            if float(self.parameters[3]) == _UNSET
            else float(self.parameters[3])
        )
        end = (
            graph.f32(at + 16)
            if float(self.parameters[4]) == _UNSET
            else float(self.parameters[4])
        )
        from_start = graph.u32(at + 40) == 0
        if self.rate < 0.0:
            self.phase = start
            if self.phase < 0.0:
                self.phase = float(frames)
            self.lower = self.phase if from_start else float(frames)
            self.upper = (
                0.0 if float(self.parameters[4]) == _UNSET and end < 0.0 else end
            )
        else:
            self.phase = (
                start if start != _UNSET else random.float_range(0.0, float(frames))
            )
            if self.phase < 0.0:
                self.phase = 0.0
            self.lower = self.phase if from_start else 0.0
            self.upper = (
                float(frames)
                if float(self.parameters[4]) == _UNSET and end < 0.0
                else end
            )
        self.loops = graph.i32(at + 20)
        self.hold_loop = graph.f32(at + 32)
        self.hold_end = graph.f32(at + 36)
        if graph.u32(at + 28) != 0 and self.loops < 0:
            self.loops = 0
            self.phase = self.upper

    def update(self, node: Any, scratch: np.ndarray, accumulate: bool = True) -> bool:
        delta = node.delta
        if not self.finished:
            if self.initialized:
                self.phase = f32(self.phase + f32(self.rate * delta))
            else:
                self._next(node)
                self.initialized = True
            if self.loops == 0:
                self._once(node, delta)
            else:
                self._loop(node, delta)
            if self.receiver is not None:
                self.receiver.set_frame(self.phase)
        product = np.empty(16, dtype=np.float32)
        for target in (node.world, scratch):
            multiply_affine(target, self.matrix, product)
            target[:] = product
        if self.primary is not None:
            self.primary.resume()
            self.primary.blending = self.blending
            if self.blending:
                self.primary.blend_source = self.blend_source
                self.primary.blend_weight = self.blend_weight
                self.blend_weight = f32(
                    self.blend_weight + f32(self.blend_rate * delta)
                )
                if self.blend_weight > 1.0:
                    self.primary.blending = False
                    self.blending = False
        return True

    def dispose(self, node: Any) -> None:
        if self.primary is not None:
            self.primary.pause()

    def _once(self, node: Any, delta: float) -> None:
        if self.rate < 0.0:
            if self.upper <= self.phase:
                return
        elif self.phase <= self.upper and self.lower != self.upper:
            return
        self.phase = self.upper
        if self.hold_end <= 0.0:
            if self.mode != _SELECT_HOLD:
                self._next(node)
        else:
            self.hold_end = f32(self.hold_end - delta)

    def _loop(self, node: Any, delta: float) -> None:
        span = abs(f32(self.upper - self.lower))
        if self.rate < 0.0:
            if self.upper <= self.phase:
                return
        elif not (self.phase > self.upper):
            return
        if self.hold_loop > 0.0:
            self.phase = self.upper
            self.hold_loop = f32(self.hold_loop - delta)
            return
        if self.rate >= 0.0 and self.matrix_joint >= 0:
            self._accumulate(node)
        self.phase = (
            f32(span + self.phase) if self.rate < 0.0 else f32(self.phase - span)
        )
        if self.loops > 0:
            self.loops -= 1
        self.hold_loop = self.scene.graph.f32(
            self.records + self.current * _RECORD_BYTES + 32
        )

    def _accumulate(self, node: Any) -> None:
        if node.record is not None and not self.scene.options.generic_nodes:
            behavior = self.scene.options.nodes.get(node.record.type)
            joint = getattr(behavior, "joint", None)
            if joint is not None:
                joint(node, self.matrix, self.matrix_joint, -1)
        graph = self.scene.graph
        at = self.records + self.current * _RECORD_BYTES
        position_mode = graph.u32(at + 44)
        rotation_mode = graph.u32(at + 60)
        if position_mode == 0 and rotation_mode == 0:
            return
        x = f32(
            f32(f32(self.matrix[0] + self.matrix[4]) * 0.0)
            + f32(self.matrix[8] * 100.0)
        )
        y = f32(
            f32(f32(self.matrix[1] + self.matrix[5]) * 0.0)
            + f32(self.matrix[9] * 100.0)
        )
        z = f32(
            f32(f32(self.matrix[2] + self.matrix[6]) * 0.0)
            + f32(self.matrix[10] * 100.0)
        )
        yaw = math.trunc(f32(atan2_float32(x, z) * _ANGLE_CODES_PER_RADIAN))
        pitch = math.trunc(
            f32(
                atan2_float32(
                    y,
                    f32(math.sqrt(f32(f32(z * z) + f32(x * x)))),
                )
                * -_ANGLE_CODES_PER_RADIAN
            )
        )
        codes = [0, 0, 0]
        if rotation_mode != 0:
            codes[0] = (
                pitch
                if rotation_mode in {2, 3, 6}
                else math.trunc(f32(graph.f32(at + 64) * _RECORD_DEGREES_TO_CODE))
            )
            codes[1] = (
                yaw
                if rotation_mode in {1, 3, 5}
                else math.trunc(f32(graph.f32(at + 68) * _RECORD_DEGREES_TO_CODE))
            )
            codes[2] = (
                0
                if rotation_mode <= 2 or rotation_mode == 4
                else math.trunc(f32(graph.f32(at + 72) * _RECORD_DEGREES_TO_CODE))
            )
            rotate_codes(self.matrix, codes)
        if position_mode in {0, 1, 4, 5}:
            self.matrix[12] = graph.f32(at + 48)
        if position_mode in {0, 2, 4, 6}:
            self.matrix[13] = graph.f32(at + 52)
        if position_mode in {0, 3, 5, 6}:
            self.matrix[14] = graph.f32(at + 56)


@dataclass(slots=True)
class _MotionSetBehavior:
    type: int = 600
    ordinal_select: bool = False

    def create(self, scene: Any, node: Any, record: Any) -> MotionSet:
        return MotionSet(scene, node, record, self, self.ordinal_select)


motion_set_motion = _MotionSetBehavior(600, False)
camera_motion_set_motion = _MotionSetBehavior(6000002, True)
ordinal_motion_set_motion = _MotionSetBehavior(6000003, True)


__all__ = [
    "MotionSet",
    "camera_motion_set_motion",
    "motion_set_motion",
    "ordinal_motion_set_motion",
]
