"""Stage send-param motion 的 key 曲线、目标路由与参数投递。"""

from __future__ import annotations

import math
import struct
from typing import Any, NoReturn
from dataclasses import dataclass

import numpy as np

from .stage_runtime import StageRuntimeRangeError
from .stage_camera_math import sin_cos_code
from .stage_motion_math import MOTION_EPSILON, f32, node_clock

_KEY_BYTES = 24
_NULL_NODE = 3
_CAMERA_NODE = 6000001
_RIBBON_TYPE = 6001017
_RIBBON_102_TYPE = 6001018
_DEGREES_TO_ANGLE_CODE = f32(65536.0 / 360.0)


def _fail(message: str) -> NoReturn:
    raise StageRuntimeRangeError(f"Stage send-param: {message}")


def _i32(value: int) -> int:
    return struct.unpack("<i", struct.pack("<I", value & 0xFFFFFFFF))[0]


def _sine_of_degrees(degrees: float) -> float:
    value = degrees
    if value > 360.0:
        value = f32(value - f32(math.trunc(math.trunc(value) / 360.0) * 360.0))
    return f32(sin_cos_code(math.trunc(f32(value * _DEGREES_TO_ANGLE_CODE)))[0])


@dataclass(slots=True)
class SendParamMotion:
    scene: Any
    record: Any
    node: Any
    behavior: Any
    data: int | None
    disabled: bool
    elapsed: float = 0.0
    total: float = 0.0
    current: float = 0.0
    start: float = 0.0
    amplitude: float = 0.0
    rate: float = 0.0
    key: int = 0
    previous: int = 0
    started: bool = False
    finished: bool = False
    holding: bool = False
    random_value: float = 0.0
    clock_offset: float = 0.0

    def __init__(self, scene: Any, node: Any, record: Any, behavior: Any) -> None:
        graph = scene.graph
        self.scene = scene
        self.node = node
        self.record = record
        self.behavior = behavior
        data = record.data
        self.data = data
        self.disabled = data is None
        self.elapsed = 0.0
        self.total = 0.0
        self.current = 0.0
        self.start = 0.0
        self.amplitude = 0.0
        self.rate = 0.0
        self.key = 0
        self.previous = 0
        self.started = False
        self.finished = False
        self.holding = False
        self.random_value = 0.0
        self.clock_offset = 0.0
        if data is not None and graph.u32(data + 56) == 2:
            span = f32(graph.f32(data + 60) - graph.f32(data + 64))
            self.disabled = span < 0.0 or span < MOTION_EPSILON
        if self.disabled:
            return
        assert data is not None
        order = graph.i32(data + 48)
        if 1 <= order <= 3:
            self.key = scene.random.int_below(graph.i32(data + 16) - 1)
        elif order not in {0, -1}:
            _fail(f"key order {order}")
        self.previous = graph.i32(data + 16) - 1
        self.start = self._key_value(self.previous)
        self.current = self._key_value(self.key)
        self.clock_offset = node_clock(node, graph.u32(data), 0.0)

    def _key_at(self, index: int) -> int:
        graph = self.scene.graph
        assert self.data is not None
        at = graph.target(self.data + 20) + index * _KEY_BYTES
        kind = graph.u32(at)
        if kind > 13:
            _fail(f"key kind {kind}")
        return at

    def _key_value(self, index: int) -> float:
        graph = self.scene.graph
        at = self._key_at(index)
        first = graph.f32(at + 4)
        kind = graph.u32(at)
        if kind == 0:
            return self.start if first < -100000.0 else first
        if kind in {1, 2}:
            return self.start
        if kind == 9:
            return 0.0
        if kind in {4, 10, 11}:
            self.random_value = self.scene.random.float_range(graph.f32(at + 8), first)
            self.amplitude = 0.0
            return 0.0
        if kind != 3:
            second = graph.f32(at + 8)
            return (
                first
                if second < -100000.0
                else self.scene.random.float_range(second, first)
            )
        middle = f32(f32(graph.f32(at + 8) + first) * 0.5)
        self.rate = 0.0
        self.amplitude = f32(first - middle)
        period = graph.f32(at + 12)
        if abs(period) > MOTION_EPSILON:
            self.rate = f32(65536.0 / period)
        return middle

    def update(
        self, node: Any, scratch: np.ndarray | None = None, accumulate: bool = True
    ) -> bool:
        if self.disabled or self.finished:
            return False
        if not self.started:
            assert self.data is not None
            lead = f32(self.scene.graph.f32(self.data + 4) + self.clock_offset)
            while lead > self.total:
                self._step(node)
                if self.finished or self.holding:
                    break
            self.started = True
        self._step(node)
        return False

    def _blend(self, factor: float) -> float:
        return f32(f32(f32(1.0 - factor) * self.start) + f32(self.current * factor))

    def _step(self, node: Any) -> None:
        graph = self.scene.graph
        assert self.data is not None
        data = self.data
        if self.holding:
            self._send(node, self.start)
            return
        at = self._key_at(self.key)
        kind = graph.u32(at)
        duration = graph.f32(at + 20)
        whole = graph.u32(data + 52) != 0
        value = self.current
        if kind == 1:
            self.current = f32(graph.f32(at + 8) * self.elapsed)
            value = f32(self.start + self.current)
        elif kind == 2:
            value = f32(
                f32(f32(graph.f32(at + 4) * 0.5) * f32(math.pow(self.elapsed, 2)))
                + self.start
            )
            self.current = value
        elif kind == 3:
            degrees = graph.f32(at + 16)
            if degrees > 360.0:
                degrees = f32(
                    degrees - f32(math.trunc(math.trunc(degrees) / 360.0) * 360.0)
                )
            code = (
                math.trunc(f32(self.rate * self.elapsed))
                - math.trunc(f32(degrees * -_DEGREES_TO_ANGLE_CODE))
                if graph.f32(at + 12) >= MOTION_EPSILON
                else math.trunc(f32(degrees * _DEGREES_TO_ANGLE_CODE))
            )
            value = f32(self.current + f32(f32(sin_cos_code(code)[0]) * self.amplitude))
        elif kind in {4, 10, 11}:
            period = graph.f32(at + 12)
            if period > -1.0 and self.amplitude >= period:
                if kind == 11:
                    self.start = f32(self.start + self.current)
                    self.current = 0.0
                self.random_value = self.scene.random.float_range(
                    graph.f32(at + 8), graph.f32(at + 4)
                )
                self.amplitude = f32(self.amplitude - period)
            if kind == 4:
                value = self.random_value
            self.amplitude = f32(self.amplitude + (1.0 if whole else node.delta))
            if kind == 10:
                self.current = f32(f32(node.delta * self.random_value) + self.current)
                value = f32(self.start + self.current)
            elif kind == 11:
                self.current = f32(
                    f32(self.random_value * 0.5) * f32(math.pow(self.amplitude, 2))
                )
                value = f32(self.start + self.current)
        elif kind in {5, 6, 7, 8, 12, 13}:
            if duration > 0.0:
                factor = f32(self.elapsed / duration)
                if kind == 6:
                    factor = _sine_of_degrees(f32(f32(self.elapsed * 90.0) / duration))
                elif kind == 7:
                    factor = f32(
                        _sine_of_degrees(
                            f32(f32(f32(self.elapsed * 90.0) / duration) + 270.0)
                        )
                        + 1.0
                    )
                elif kind != 5:
                    exponent = (
                        f32(1.0 / graph.f32(at + 12))
                        if kind == 12
                        else graph.f32(at + 12)
                    )
                    factor = f32(math.pow(factor, exponent))
                value = self.current if factor > 1.0 else self._blend(factor)
        elif kind == 9:
            value = (
                f32(
                    f32(
                        f32(graph.f32(at + 4) - graph.f32(at + 8))
                        * f32(node.ordinal & 0xFFFFFFFF)
                    )
                    / f32(node.count - 1)
                )
                + graph.f32(at + 8)
                if node.count > 1
                else f32(f32(graph.f32(at + 8) + graph.f32(at + 4)) * 0.5)
            )
        clamp = graph.u32(data + 56)
        if clamp == 1:
            value = min(
                graph.f32(data + 60),
                max(graph.f32(data + 64), value),
            )
        elif clamp == 2:
            high = graph.f32(data + 60)
            low = graph.f32(data + 64)
            span = f32(high - low)
            if value > high:
                value = f32(f32(math.fmod(f32(value - high), span)) + low)
            elif value < low:
                value = f32(high - f32(math.fmod(f32(abs(f32(low + value))), span)))
        self._send(node, value)
        length = graph.f32(data + 8)
        if length >= 0.0 and self.total > f32(
            f32(f32(graph.f32(data + 4) + self.clock_offset) + length) - 1.0
        ):
            self.previous = self.key
            self.start = value
            if graph.u32(data + 12) == 0:
                self.finished = True
                return
            self.holding = True
        if duration > -1.0 and self.elapsed >= duration:
            self.previous = self.key
            self.start = value
            self.elapsed = f32(self.elapsed - duration)
            order = graph.i32(data + 48)
            if order in {0, 1}:
                self.key += 1
            elif order == 3:
                self.key = self.scene.random.int_below(graph.i32(data + 16) - 1)
            if self.key < graph.i32(data + 16):
                self.current = self._key_value(self.key)
            else:
                end = graph.u32(data + 44)
                if end == 1:
                    self.holding = True
                elif end == 2:
                    self.key = 0
                    self.current = self._key_value(0)
                    return
                else:
                    self.finished = True
                    return
        advance = 1.0 if whole else f32(node.delta)
        self.elapsed = f32(advance + self.elapsed)
        self.total = f32(advance + self.total)

    def _send(self, node: Any, value: float) -> None:
        graph = self.scene.graph
        assert self.data is not None
        data = self.data
        receiver = graph.u32(data + 24)
        delivery = graph.u32(data + 32)
        if delivery > 2:
            _fail(f"delivery {delivery}")
        tree = None
        if receiver == 0:
            tree = node.children[0] if node.children else None
        elif receiver == 1:
            parent = node.parent
            tree = (
                parent.children[0] if parent is not None and parent.children else None
            )
        elif receiver == 2:
            tree = node
            while tree.parent is not None:
                tree = tree.parent
        elif receiver == 3:
            self._deliver(node, value)
        elif receiver == 4:
            if node.parent is not None:
                self._deliver(node.parent, value)
        elif receiver == 5:
            self._deliver(node, value)
            tree = node.children[0] if node.children else None
        else:
            _fail(f"receiver {receiver}")
        if tree is None:
            return
        targets: list[Any] = []
        identifier = graph.u32(data + 28)

        def collect(first: Any) -> None:
            siblings = first.parent.children if first.parent is not None else [first]
            start = next(
                (
                    index
                    for index, candidate in enumerate(siblings)
                    if candidate is first
                ),
                None,
            )
            if start is None:
                return
            for index in range(start, len(siblings)):
                target = siblings[index]
                if target.flags & 1:
                    continue
                if target.record is not None and target.record.id == identifier:
                    targets.append(target)
                if target.children:
                    collect(target.children[0])

        collect(tree)
        for target in targets:
            self._deliver(target, value)

    def _deliver(self, node: Any, value: float) -> None:
        graph = self.scene.graph
        assert self.data is not None
        data = self.data
        delivery = graph.u32(data + 32)
        if delivery == 1:
            motion_type = graph.u32(data + 36)
            for motion_list in (
                node.before,
                node.state_motions,
                node.after,
            ):
                slot = next(
                    (
                        entry
                        for entry in motion_list
                        if entry.record.type == motion_type
                    ),
                    None,
                )
                if slot is None:
                    continue
                if slot.instance is None:
                    return
                setter = getattr(slot.instance, "set_parameter", None)
                if setter is None:
                    _fail(f"parameter receiver of motion type {motion_type}")
                setter(graph.u32(data + 40), value)
                return
            return
        if delivery == 2:
            ordinal = graph.u32(data + 36)
            if ordinal < len(node.elements):
                element = node.elements[ordinal]
                setter = (
                    getattr(element, "set_parameter", None)
                    if element is not None
                    else None
                )
                if setter is not None:
                    setter(graph.u32(data + 40), value)
                elif element is not None:
                    _fail(f"element parameter receiver of type {element.type}")
            return
        parameter_index = graph.u32(data + 40)
        record_type = node.record.type if node.record is not None else -1
        behavior = (
            node.scene.options.nodes.get(record_type)
            if node.record is not None
            else None
        )
        if record_type == _CAMERA_NODE:
            from .stage_view import (
                stage_camera_node,
                set_stage_camera_parameter,
            )

            if behavior is stage_camera_node and parameter_index < 5:
                set_stage_camera_parameter(node, parameter_index, value)
                return
        if record_type in {_RIBBON_TYPE, _RIBBON_102_TYPE} and parameter_index == 0:
            from .stage_nodes_ribbon import ribbon_node, ribbon102_node

            expected = ribbon_node if record_type == _RIBBON_TYPE else ribbon102_node
            if behavior is expected:
                setter = getattr(expected, "set_control")
                setter(node, value)
                return
        transform = (
            getattr(node.scene.options, "generic_nodes", False)
            and node is not node.scene.root
        ) or record_type == _NULL_NODE
        if not transform:
            setter = getattr(behavior, "set_parameter", None)
            if setter is not None:
                setter(node, parameter_index, value)
                return
            _fail(f"parameter {parameter_index} of node type {record_type}")

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _SendParamBehavior:
    type: int = 900

    def create(self, scene: Any, node: Any, record: Any) -> SendParamMotion:
        return SendParamMotion(scene, node, record, self)


send_param_motion = _SendParamBehavior()


__all__ = ["SendParamMotion", "send_param_motion"]
