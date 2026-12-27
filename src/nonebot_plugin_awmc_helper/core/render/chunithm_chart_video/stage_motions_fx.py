"""Stage 贴图、材质、碰撞与资源选择 motion 的纯求值。"""

from __future__ import annotations

import math
import struct
from typing import Any, NoReturn
from dataclasses import dataclass

import numpy as np

from .stage_random import SEEDED_TABLE
from .stage_runtime import (
    StageRuntimeRangeError,
    scene_state,
)
from .stage_elements import (
    ColorElement,
    ModelElement,
    TextureElement,
    AnimationElement,
    CollisionElement,
    nth_element,
    motion_element,
)
from .stage_collision import (
    collision_hit,
    collision_distance,
    collision_plane_side,
    enqueue_collision_query,
    cancel_collision_queries,
)
from .stage_camera_math import sin_cos_code
from .stage_motion_math import (
    MOTION_EPSILON,
    f32,
    node_seed,
    node_clock,
    find_node_by_id,
)
from .stage_scene_camera import coordinate_camera
from .stage_motion_commands import COMMAND_BYTES, run_command, check_command

_DEGREES_TO_ANGLE_CODE = f32(65536.0 / 360.0)


def _fail(label: str, message: str) -> NoReturn:
    raise StageRuntimeRangeError(f"Stage {label}: {message}")


def _u32(value: int) -> int:
    return value & 0xFFFFFFFF


def _channel(color: int, shift: int) -> int:
    return (_u32(color) >> shift) & 255


def texture_elements(node: Any) -> list[TextureElement | None]:
    return [nth_element(node, 300, index) for index in range(3)]  # type: ignore[list-item]


def stage_uv_offsets(node: Any) -> np.ndarray | None:
    element = nth_element(node, 300, 0)
    if (
        isinstance(element, TextureElement)
        and element.slots is not None
        and element.offset_changed
    ):
        return element.slots
    return None


def sine_of_degrees(degrees: float) -> float:
    value = degrees
    if value > 360.0:
        value = f32(value - f32(math.trunc(math.trunc(value) / 360.0) * 360.0))
    return f32(sin_cos_code(math.trunc(f32(value * _DEGREES_TO_ANGLE_CODE)))[0])


@dataclass(slots=True)
class UvScrollMotion:
    scene: Any
    record: Any
    behavior: Any
    data: int
    elements: list[TextureElement | None]
    disabled: bool
    elapsed: float = 0.0
    countdown: float = 0.0

    def __init__(self, scene: Any, node: Any, record: Any, behavior: Any) -> None:
        graph = scene.graph
        self.scene = scene
        self.record = record
        self.behavior = behavior
        self.data = record.data if record.data is not None else 0
        self.elements = []
        self.elapsed = 0.0
        self.countdown = 0.0
        if record.data is None:
            self.disabled = True
            return
        self.elements = texture_elements(node)
        self.disabled = self.elements[0] is None
        if self.disabled:
            return
        self.countdown = -1.0 if graph.u32(self.data) == 4 else graph.f32(self.data + 8)

    def _write(self, u: float, v: float, add: bool) -> None:
        first = self.elements[0]
        assert first is not None
        channel = self.scene.graph.i32(self.data + 4)

        def apply(element: TextureElement | None, slot: int) -> None:
            if element is None:
                return
            if add:
                element.add_offset(u, v, slot)
            else:
                element.set_offset(u, v, slot)

        if first.slots is not None:
            apply(first, channel)
        elif channel == -1:
            for element in self.elements:
                apply(element, -1)
        elif channel < 0:
            _fail("UV scroll", f"element channel {channel}")
        elif channel < 3:
            apply(self.elements[channel], -1)

    def update(
        self, node: Any, scratch: np.ndarray | None = None, accumulate: bool = True
    ) -> bool:
        if self.disabled:
            return False
        graph = self.scene.graph
        data = self.data
        delta = node.delta
        u = graph.f32(data + 16)
        v = graph.f32(data + 20)
        mode = graph.u32(data)
        if mode == 0:
            self._write(u, v, False)
        elif mode == 1:
            period = graph.f32(data + 8)
            if not (period > 0.0):
                self._write(f32(u * delta), f32(v * delta), True)
            else:
                self.countdown = f32(self.countdown - delta)
                if self.countdown < 0.0:
                    while True:
                        factor = min(f32(abs(self.countdown)), 1.0)
                        self._write(f32(u * factor), f32(v * factor), True)
                        if not (self.countdown <= -1.0):
                            break
                        self.countdown = f32(
                            f32(self.countdown + 1.0) + graph.f32(data + 8)
                        )
                        if not (self.countdown < 0.0):
                            break
        elif mode == 2:
            u1 = graph.f32(data + 24)
            v1 = graph.f32(data + 28)
            half_u = f32(f32(u1 - u) * 0.5)
            half_v = f32(f32(v1 - v) * 0.5)
            mid_u = f32(f32(u + u1) * 0.5)
            mid_v = f32(f32(v + v1) * 0.5)
            period = graph.f32(data + 8)
            rate = f32(360.0 / period) if f32(abs(period)) > MOTION_EPSILON else 0.0
            s = sine_of_degrees(f32(f32(self.elapsed * rate) + graph.f32(data + 12)))
            self._write(
                f32(f32(half_u * s) + mid_u),
                f32(f32(half_v * s) + mid_v),
                False,
            )
        elif mode == 3:
            if self.countdown < 0.0:
                self._write(u, v, True)
                self.countdown = 1.0
        elif mode == 4:
            self._write(u, v, True)
        self.elapsed = f32(self.elapsed + delta)
        return False

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _UvScrollBehavior:
    type: int = 403

    def create(self, scene: Any, node: Any, record: Any) -> UvScrollMotion:
        return UvScrollMotion(scene, node, record, self)


uv_scroll_motion = _UvScrollBehavior()


@dataclass(slots=True)
class UvSetMotion:
    scene: Any
    record: Any
    behavior: Any
    data: int
    elements: list[TextureElement | None]
    disabled: bool
    values: np.ndarray
    half: np.ndarray
    mid: np.ndarray
    rate: float = 0.0
    clock: float = 0.0

    def __init__(self, scene: Any, node: Any, record: Any, behavior: Any) -> None:
        graph = scene.graph
        self.scene = scene
        self.record = record
        self.behavior = behavior
        self.elements = texture_elements(node)
        self.data = record.data if record.data is not None else 0
        self.disabled = self.elements[0] is None or record.data is None
        self.values = np.zeros(4, dtype=np.float32)
        self.half = np.zeros(2, dtype=np.float32)
        self.mid = np.zeros(2, dtype=np.float32)
        self.rate = 0.0
        self.clock = 0.0
        if self.disabled:
            return
        data = self.data
        if graph.u32(data + 4) == 2:
            self.half[0] = f32(f32(graph.f32(data + 16) - graph.f32(data + 8)) * 0.5)
            self.half[1] = f32(f32(graph.f32(data + 20) - graph.f32(data + 12)) * 0.5)
            self.mid[0] = f32(f32(graph.f32(data + 16) + graph.f32(data + 8)) * 0.5)
            self.mid[1] = f32(f32(graph.f32(data + 20) + graph.f32(data + 12)) * 0.5)
            period = graph.f32(data + 24)
            if period > MOTION_EPSILON:
                self.rate = f32(360.0 / period)
            self.values[:] = (0.0, 0.0, 1.0, 1.0)
        else:
            for index in range(4):
                self.values[index] = graph.f32(data + 8 + index * 4)
        if graph.u32(data + 4) == 1:
            self.clock = graph.f32(data + 32)

    def _apply(self, node: Any, element: TextureElement) -> None:
        graph = self.scene.graph
        data = self.data
        operation = graph.u32(data + 4)
        flags = graph.u32(data + 36)
        values = self.values
        output = np.zeros(4, dtype=np.float32)
        if operation == 0:
            output[0] = values[0]
            output[1] = values[1]
            output[2] = f32(values[2] + values[0]) if flags & 1 else values[2]
            output[3] = f32(values[3] + values[1]) if flags & 2 else values[3]
            element.rect[:] = output
            element.rect_changed = True
            return
        delta = node.delta
        if operation == 1:
            du = graph.f32(data + 24)
            dv = graph.f32(data + 28)
            period = graph.f32(data + 32)
            if not (period > MOTION_EPSILON):
                values[0] = f32(values[0] + f32(du * delta))
                values[1] = f32(values[1] + f32(dv * delta))
                values[2] = f32(values[2] + f32(du * delta))
                values[3] = f32(values[3] + f32(dv * delta))
            else:
                self.clock = f32(self.clock - delta)
                if self.clock <= 0.0:
                    values[0] = f32(values[0] + du)
                    values[1] = f32(values[1] + dv)
                    values[2] = f32(values[2] + du)
                    values[3] = f32(values[3] + dv)
                    self.clock = f32(period + self.clock)
            output[:] = values
        elif operation == 2:
            s = sine_of_degrees(f32(f32(self.rate * self.clock) + graph.f32(data + 32)))
            a = f32(f32(self.half[0] * s) + self.mid[0])
            b = f32(f32(self.half[1] * s) + self.mid[1])
            self.clock = f32(self.clock + delta)
            output[0] = f32(values[0] + a)
            output[1] = f32(values[1] + b)
            output[2] = f32(values[2] + a)
            output[3] = f32(values[3] + b)
        else:
            return
        if flags & 4:
            for index in range(4):
                output[index] = f32(element.rect[index] + output[index])
        element.rect[:] = output
        element.rect_changed = True

    def update(
        self, node: Any, scratch: np.ndarray | None = None, accumulate: bool = True
    ) -> bool:
        if self.disabled:
            return False
        selector = self.scene.graph.i32(self.data)
        if selector == -1:
            for element in self.elements:
                if element is not None:
                    self._apply(node, element)
            return False
        if selector < 0 or selector > 2:
            _fail("UV set", f"element {selector}")
        element = self.elements[selector]
        if element is not None:
            self._apply(node, element)
        return False

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _UvSetBehavior:
    type: int = 402

    def create(self, scene: Any, node: Any, record: Any) -> UvSetMotion:
        return UvSetMotion(scene, node, record, self)


uv_set_motion = _UvSetBehavior()


_LAST_TEXTURES = "texturePattern.lastTextures"


def _last_textures(scene: Any) -> dict[int, int]:
    return scene_state(scene, _LAST_TEXTURES, dict)


def _last_texture(scene: Any, data: int) -> int:
    value = _last_textures(scene).get(data)
    return int(scene.graph.i32(data + 4) if value is None else value)


@dataclass(slots=True)
class TexturePatternMotion:
    scene: Any
    node: Any
    record: Any
    behavior: Any
    data: int
    element: TextureElement | None
    disabled: bool
    elapsed: float = 0.0
    step_u: float = 0.0
    step_v: float = 0.0
    rows: int = 0
    frame: int = 0
    texture: int = 0
    group: int = 0

    def __init__(self, scene: Any, node: Any, record: Any, behavior: Any) -> None:
        graph = scene.graph
        self.scene = scene
        self.node = node
        self.record = record
        self.behavior = behavior
        self.data = record.data if record.data is not None else 0
        element = None if record.data is None else motion_element(node, record, 300)
        self.element = element if isinstance(element, TextureElement) else None
        self.disabled = self.element is None
        self.elapsed = 0.0
        self.step_u = 0.0
        self.step_v = 0.0
        self.rows = 0
        self.frame = 0
        self.texture = 0
        self.group = 0
        if self.disabled:
            return
        element = self.element
        assert element is not None
        data = self.data
        mode = graph.u32(data + 20)
        if mode not in {0, 1}:
            _fail("texture pattern", f"table mode {mode}")
        columns = graph.i32(data + 24)
        self.step_u = f32(1.0 / f32(float(columns)))
        rows = graph.i32(data + 28)
        self.rows = columns if rows < 1 else rows
        self.step_v = self.step_u if rows < 1 else f32(1.0 / f32(float(rows)))
        self.texture = (
            scene.random.int_below(element.selectable(node) - 1)
            if graph.u32(data + 8) != 0
            else graph.i32(data)
        )
        if _last_texture(scene, data) == 0:
            _last_textures(scene)[data] = self.texture
        start = graph.i32(data + 48)
        if start >= 0:
            self.group = graph.i32(data + 12)
            self.frame = min(start, graph.i32(data + 40))
        else:
            self.group = scene.random.int_range(
                graph.i32(data + 12), graph.i32(data + 16)
            )
            self.frame = scene.random.int_range(
                graph.i32(data + 36), graph.i32(data + 40)
            )
        element.pattern = graph.i32(data + 56)

    def _advance(self) -> None:
        graph = self.scene.graph
        data = self.data
        first_texture = graph.i32(data)
        last_texture = _last_texture(self.scene, data)
        first_group = graph.i32(data + 12)
        last_group = graph.i32(data + 16)
        first_frame = graph.i32(data + 36)
        last_frame = graph.i32(data + 40)
        loop = graph.u32(data + 52) != 0
        texture = self.texture
        group = self.group
        frame = self.frame
        mode = graph.u32(data + 44)
        if mode == 0:
            self.frame += 1
            if self.frame <= last_frame:
                return
            self.group += 1
            if self.group <= last_group:
                self.frame = first_frame
                return
            self.texture += 1
            if self.texture <= last_texture or loop:
                if self.texture > last_texture:
                    self.texture = first_texture
                self.group = first_group
                self.frame = first_frame
                return
            self.texture = last_texture
            self.group = last_group
            self.frame = last_frame
        elif mode == 1:
            self.frame -= 1
            if self.frame >= first_frame:
                return
            self.group -= 1
            if self.group >= first_group:
                self.frame = last_frame
                return
            self.texture -= 1
            if self.texture >= first_texture or loop:
                if self.texture < first_texture:
                    self.texture = last_texture
                self.group = last_group
                self.frame = last_frame
                return
            self.texture = first_texture
            self.group = first_group
            self.frame = first_frame
        elif mode == 2:
            random = self.scene.random
            self.texture = random.int_range(first_texture, last_texture)
            self.group = random.int_range(first_group, last_group)
            self.frame = random.int_range(first_frame, last_frame)
            if self.texture == texture and self.group == group and self.frame == frame:
                self.frame += 1
                if self.frame > last_frame:
                    self.frame = first_frame

    def update(
        self, node: Any, scratch: np.ndarray | None = None, accumulate: bool = True
    ) -> bool:
        if self.disabled:
            return False
        graph = self.scene.graph
        data = self.data
        element = self.element
        assert element is not None
        divisor = graph.i32(data + 24) if graph.u32(data + 20) == 0 else self.rows
        if divisor == 0:
            _fail("texture pattern", "no columns")
        major = math.trunc(self.frame / divisor)
        minor = self.frame % divisor
        if graph.u32(data + 20) == 0:
            column, row = minor, major
        else:
            column, row = major, minor
        u = f32(column * self.step_u)
        v = f32(row * self.step_v)
        element.rect[0] = u
        element.rect[1] = v
        element.rect[2] = f32(self.step_u + u)
        element.rect[3] = f32(self.step_v + v)
        element.rect_changed = True
        element.select_texture(self.texture)
        self.elapsed = f32(node.delta + self.elapsed)
        interval = graph.f32(data + 32)
        while interval >= 0.0 and self.elapsed >= interval:
            if interval == 0.0:
                _fail("texture pattern", "zero interval")
            self._advance()
            self.elapsed = f32(self.elapsed - interval)
        return False

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _TexturePatternBehavior:
    type: int = 401

    def create(self, scene: Any, node: Any, record: Any) -> TexturePatternMotion:
        return TexturePatternMotion(scene, node, record, self)


texture_pattern_motion = _TexturePatternBehavior()


def combine_colors(first: int, second: int, operation: int) -> int:
    first = _u32(first)
    second = _u32(second)
    if operation == 0:
        return second
    if operation in {1, 2}:
        output = 0
        for shift in (0, 8, 16, 24):
            x = _channel(first, shift)
            y = _channel(second, shift)
            value = min(x + y, 255) if operation == 1 else max(x - y, 0)
            output |= value << shift
        return _u32(output)
    if operation == 3:
        output = 0
        for shift in (0, 8, 16, 24):
            output |= ((_channel(first, shift) + _channel(second, shift)) >> 1) << shift
        return _u32(output)
    if operation == 4:
        output = 0
        for shift in (0, 8, 16, 24):
            output |= (
                math.trunc((_channel(first, shift) * _channel(second, shift)) / 255.0)
                << shift
            )
        return _u32(output)
    if operation == 5:
        return first
    if operation == 6:
        return (first & 0xFFFFFF) | (second & 0xFF000000)
    if operation == 7:
        return (second & 0xFFFFFF) | (first & 0xFF000000)
    return 0xFFFFFFFF


def lerp_colors(first: int, second: int, amount: float) -> int:
    first = _u32(first)
    second = _u32(second)
    if first == second:
        return second
    output = 0
    for shift in (16, 8, 0, 24):
        value = f32(
            f32(f32(1.0 - amount) * _channel(first, shift))
            + f32(_channel(second, shift) * amount)
        )
        output |= (math.trunc(value) & 255) << shift
    return _u32(output)


def _seeded_channel(seed: int, low: int, high: int) -> int:
    if low == high:
        return low
    return (low + SEEDED_TABLE[seed & 0xFF] % (high - low + 1)) & 255


@dataclass(slots=True)
class MaterialMotion:
    scene: Any
    node: Any
    record: Any
    behavior: Any
    data: int
    element: ColorElement | None
    parent: ColorElement | None = None
    elapsed: float = 0.0
    duration: float = 0.0
    phase: float = 0.0
    period: float = 0.0
    index: int = 0
    previous_index: int = -1
    cached: int = 0xFFFFFFFF
    previous: int = 0xFFFFFFFF
    finished: bool = False

    def __init__(self, scene: Any, node: Any, record: Any, behavior: Any) -> None:
        graph = scene.graph
        self.scene = scene
        self.node = node
        self.record = record
        self.behavior = behavior
        self.parent = None
        self.elapsed = 0.0
        self.duration = 0.0
        self.phase = 0.0
        self.period = 0.0
        self.index = 0
        self.previous_index = -1
        self.cached = 0xFFFFFFFF
        self.previous = 0xFFFFFFFF
        self.finished = False
        element = motion_element(node, record, 101)
        self.element = element if isinstance(element, ColorElement) else None
        self.data = record.data if record.data is not None else 0
        if self.element is None or not record.data:
            return
        rules = self._rules()
        first = graph.u32(rules + 12)
        if first not in {0, 5, 6}:
            self.cached = self._rule_color(node, 0, 0)
        self.previous = (
            self._rule_color(node, self._count() - 1, 1)
            if graph.f32(rules + 32) >= MOTION_EPSILON
            else self._rule_color(node, 0, 1)
        )
        self._retime()
        self._resolve_parent(node)
        lead = graph.f32(self.data + 4)
        selector = graph.u32(self.data)
        if selector != 0:
            lead = f32(node_clock(node, selector, 0.0) + lead)
        if lead > self.elapsed:
            while True:
                color = self._rule_color(node, self.index, 0)
                self.elapsed = f32(self.elapsed + node.delta)
                duration = self.duration
                if self.elapsed > duration:
                    self.elapsed = node.delta
                    self.previous = color
                    self.previous_index = self.index
                    self.index += 1
                    lead = f32(lead - duration)
                    if self.index >= self._count():
                        if graph.u32(self.data + 24) != 0:
                            self.index = 0
                            self.elapsed = 0.0
                        else:
                            self.finished = True
                            self.index = self._count() - 1
                    self._retime()
                if not (lead > self.elapsed):
                    break

    def _rules(self) -> int:
        return self.scene.graph.target(self.data + 16)

    def _count(self) -> int:
        return self.scene.graph.u32(self.data + 12)

    def _rule(self, index: int) -> int:
        return self._rules() + index * 40

    def _retime(self) -> None:
        graph = self.scene.graph
        at = self._rule(self.index)
        period_low = graph.f32(at + 20)
        self.period = (
            graph.f32(at + 16)
            if period_low <= -1.0
            else self.scene.random.float_range(period_low, graph.f32(at + 16))
        )
        duration_low = graph.f32(at + 36)
        self.duration = (
            graph.f32(at + 32)
            if duration_low <= -1.0
            else self.scene.random.float_range(duration_low, graph.f32(at + 32))
        )

    def _resolve_parent(self, node: Any) -> None:
        graph = self.scene.graph
        if graph.u32(self.data + 28) == 0:
            return
        identifier = graph.i32(self.data + 32)
        target = (
            node.parent if identifier < 0 else find_node_by_id(self.scene, identifier)
        )
        if target is not None:
            element = nth_element(target, 101, 0)
            self.parent = element if isinstance(element, ColorElement) else None

    def _rule_color(self, node: Any, index: int, salt: int) -> int:
        graph = self.scene.graph
        at = self._rule(index)
        first = graph.u32(at)
        second = graph.u32(at + 4)
        kind = graph.u32(at + 12)
        if kind == 0:
            self.cached = first
            return first
        if kind in {1, 2}:
            if self.previous_index == self.index:
                return self.cached
            seed = (salt + node_seed(node, kind == 2)) & 0xFF
            self.cached = _u32(
                _seeded_channel(seed + 2, _channel(second, 0), _channel(first, 0))
                | (
                    _seeded_channel(seed + 1, _channel(second, 8), _channel(first, 8))
                    << 8
                )
                | (
                    _seeded_channel(seed, _channel(second, 16), _channel(first, 16))
                    << 16
                )
                | (
                    _seeded_channel(seed + 3, _channel(second, 24), _channel(first, 24))
                    << 24
                )
            )
            self.previous_index = self.index
            return self.cached
        if kind == 3:
            if self.previous_index == self.index:
                return self.cached
            return self._draw_color(first, second)
        if kind == 4:
            if self.period <= self.phase:
                self.phase = 0.0
                return self._draw_color(first, second)
            self.phase = f32(node.delta + self.phase)
            return self.cached
        if kind == 5:
            code = 0
            if abs(self.period) > MOTION_EPSILON:
                degrees = f32(f32(self.phase / self.period) * 360.0)
                if degrees > 360.0:
                    degrees = f32(
                        degrees - f32(math.trunc(math.trunc(degrees) / 360.0) * 360.0)
                    )
                code = math.trunc(f32(degrees * _DEGREES_TO_ANGLE_CODE))
            s = f32(sin_cos_code(code)[0])
            output = 0
            for shift in (8, 16, 24, 0):
                first_channel = _channel(second, shift)
                last_channel = _channel(first, shift)
                value = f32(
                    f32(f32(f32(last_channel - first_channel) * 0.5) * s)
                    + f32(f32(first_channel + last_channel) * 0.5)
                )
                output |= (math.trunc(value) & 255) << shift
            self.cached = _u32(output)
            self.phase = f32(node.delta + self.phase)
            if abs(self.period) > MOTION_EPSILON:
                self.phase = f32(math.fmod(self.phase, self.period))
            return self.cached
        if kind == 6:
            assert self.element is not None
            return self.element.color
        return 0xFFFFFFFF

    def _draw_color(self, first: int, second: int) -> int:
        random = self.scene.random

        def color_range(shift: int) -> tuple[int, int]:
            x = _channel(second, shift)
            y = _channel(first, shift)
            return (y, x) if x >= y else (x, y)

        rl, rh = color_range(16)
        gl, gh = color_range(8)
        bl, bh = color_range(0)
        al, ah = color_range(24)
        r = random.int_range(rl, rh)
        g = random.int_range(gl, gh)
        b = random.int_range(bl, bh)
        alpha = random.int_range(al, ah)
        self.cached = _u32(
            (b & 255) | ((g & 255) << 8) | ((r & 255) << 16) | ((alpha & 255) << 24)
        )
        self.previous_index = self.index
        return self.cached

    def _ease(self, at: int, previous: int, next_value: int) -> int:
        graph = self.scene.graph
        kind = graph.u32(at + 24)
        if kind == 0 or kind > 6:
            return previous
        if graph.f32(at + 32) <= MOTION_EPSILON:
            return next_value
        if kind == 1:
            amount = f32(self.elapsed / self.duration)
        elif kind in {2, 3}:
            degrees = f32(f32(self.elapsed / self.duration) * 90.0)
            if kind == 3:
                degrees = f32(degrees + 270.0)
            if degrees > 360.0:
                degrees = f32(
                    degrees - f32(math.trunc(math.trunc(degrees) / 360.0) * 360.0)
                )
            amount = f32(
                sin_cos_code(math.trunc(f32(degrees * _DEGREES_TO_ANGLE_CODE)))[0]
            )
            if kind == 3:
                amount = f32(amount + 1.0)
        else:
            exponent = (
                f32(1.0 / graph.f32(at + 28)) if kind == 5 else graph.f32(at + 28)
            )
            amount = f32(math.pow(f32(self.elapsed / self.duration), exponent))
        return lerp_colors(previous, next_value, min(amount, 1.0))

    def _timed(self, node: Any) -> int:
        graph = self.scene.graph
        if self.finished:
            if graph.u32(self._rule(self.index) + 12) == 4:
                return self._rule_color(node, self.index, 0)
            return self.previous
        target = self._rule_color(node, self.index, 0)
        color = self._ease(self._rule(self.index), self.previous, target)
        selector = graph.u32(self.data)
        clock = node_clock(node, selector, 0.0) if 1 <= selector <= 3 else 0.0
        limit = graph.f32(self.data + 8)
        if (
            limit < 0.0
            or f32(f32(graph.f32(self.data + 4) + clock) + self.elapsed) <= limit
        ):
            self.elapsed = f32(node.delta + self.elapsed)
        if self.elapsed > self.duration:
            if limit >= 0.0:
                _fail("material", "a time-limited colour track")
            self.elapsed = node.delta
            self.previous_index = self.index
            self.previous = target
            self.index += 1
            if self.index >= self._count():
                if graph.u32(self.data + 24) != 0:
                    self.index = 0
                    self.elapsed = 0.0
                    self._retime()
                    return color
                self.finished = True
                self.index = self._count() - 1
            self._retime()
        return color

    def update(
        self, node: Any, scratch: np.ndarray | None = None, accumulate: bool = True
    ) -> bool:
        element = self.element
        if element is None or not self.record.data:
            return False
        graph = self.scene.graph
        index = self.index
        current = element.color
        if self._count() == 1:
            color = self._rule_color(node, 0, 0)
            self.previous_index = self.index
        else:
            color = self._timed(node)
        blended = combine_colors(current, color, graph.u32(self._rule(index) + 8))
        self._resolve_parent(node)
        if self.parent is not None:
            blended = combine_colors(
                self.parent.color, blended, graph.u32(self.data + 36)
            )
        mask = graph.u32(self.data + 40)
        output = current
        if (mask & 0xF) == 0xF:
            output = blended
        else:
            if mask & 1:
                output = (blended & 0xFF0000) | (output & 0xFF00FFFF)
            if mask & 2:
                output = (blended & 0xFF00) | (output & 0xFFFF00FF)
            if mask & 4:
                output = (blended & 0xFF) | (output & 0xFFFFFF00)
            if mask & 8:
                output = (blended & 0xFF000000) | (output & 0xFFFFFF)
            output = _u32(output)
        destination = graph.u32(self.data + 20)
        if destination == 0:
            element.set_color(output)
            node.translucent = (output >> 24) != 0xFF
        elif destination == 10:
            element.set_color(output)
            self.scene.global_color = output
        return False

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _MaterialBehavior:
    type: int = 300

    def create(self, scene: Any, node: Any, record: Any) -> MaterialMotion:
        return MaterialMotion(scene, node, record, self)


material_motion = _MaterialBehavior()


def _keyed_color(scene: Any, data: int, value: float) -> int:
    graph = scene.graph
    count = graph.i32(data)
    keys = graph.target(data + 4)

    def color(index: int) -> int:
        return graph.u32(keys + index * 8)

    def at(index: int) -> float:
        return graph.f32(keys + index * 8 + 4)

    if at(0) >= value:
        return color(0)
    if value >= at(count - 1):
        return color(count - 1)
    for index in range(1, count):
        if not (at(index) > value):
            continue
        if MOTION_EPSILON > abs(f32(at(index) - at(index - 1))):
            return color(index - 1)
        amount = f32(f32(value - at(index - 1)) / f32(at(index) - at(index - 1)))
        return lerp_colors(color(index - 1), color(index), amount)
    return 0xFFFFFFFF


@dataclass(slots=True)
class MaterialInterlockedMotion:
    scene: Any
    record: Any
    behavior: Any
    element: ColorElement | None

    def __init__(self, scene: Any, node: Any, record: Any, behavior: Any) -> None:
        self.scene = scene
        self.record = record
        self.behavior = behavior
        element = motion_element(node, record, 101)
        self.element = element if isinstance(element, ColorElement) else None

    def update(
        self, node: Any, scratch: np.ndarray | None = None, accumulate: bool = True
    ) -> bool:
        element = self.element
        data = self.record.data
        if element is None or data is None:
            return False
        graph = self.scene.graph
        source = graph.u32(data + 8)
        if source != 4:
            _fail("interlocked material", f"source {source}")
        keyed = _keyed_color(self.scene, data, float(node.world[14]))
        color = combine_colors(element.color, keyed, graph.u32(data + 12))
        element.set_color(color)
        node.translucent = (color >> 24) != 0xFF
        return False

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _MaterialInterlockedBehavior:
    type: int = 302

    def create(self, scene: Any, node: Any, record: Any) -> MaterialInterlockedMotion:
        return MaterialInterlockedMotion(scene, node, record, self)


material_interlocked_motion = _MaterialInterlockedBehavior()


@dataclass(slots=True)
class CollisionMotion:
    scene: Any
    node: Any
    record: Any
    behavior: Any
    element: CollisionElement | None
    mode: int
    action: int
    commands: int
    count: int
    finished: bool = False
    matched: bool = False

    def __init__(self, scene: Any, node: Any, record: Any, behavior: Any) -> None:
        graph = scene.graph
        self.scene = scene
        self.node = node
        self.record = record
        self.behavior = behavior
        element = None if record.data is None else motion_element(node, record, 1001)
        self.element = (
            element
            if isinstance(element, CollisionElement)
            and (element.kind == 11 or element.local is not None)
            else None
        )
        data = record.data
        self.mode = -1 if data is None else graph.i32(data + 8)
        self.action = 0 if data is None or self.mode == -1 else graph.i32(data + 16)
        self.count = 0 if data is None or self.mode == -1 else graph.i32(data + 4)
        self.commands = graph.target(data) if self.count > 0 and data is not None else 0
        self.finished = False
        self.matched = False
        if self.mode != -1 and (self.mode < 0 or self.mode > 5):
            _fail("collision", f"query mode {self.mode} against the scene's shapes")
        if self.mode != -1:
            if self.action < 0 or self.action > 2:
                _fail("collision", f"action {self.action}")
            for index in range(self.count):
                check_command(graph, self.commands + index * COMMAND_BYTES)

    def update(
        self, node: Any, scratch: np.ndarray | None = None, accumulate: bool = True
    ) -> bool:
        element = self.element
        if element is None or self.finished:
            return False
        if element.kind not in {1, 3}:
            _fail("collision", f"shape kind {element.kind}")
        matrix = node.world
        local = element.local
        world = element.world
        assert local is not None
        assert world is not None
        world[0] = f32(
            f32(
                f32(f32(matrix[4] * local[1]) + f32(matrix[0] * local[0]))
                + f32(matrix[8] * local[2])
            )
            + matrix[12]
        )
        world[1] = f32(
            f32(
                f32(f32(matrix[5] * local[1]) + f32(matrix[1] * local[0]))
                + f32(matrix[9] * local[2])
            )
            + matrix[13]
        )
        world[2] = f32(
            f32(
                f32(f32(matrix[6] * local[1]) + f32(matrix[2] * local[0]))
                + f32(matrix[10] * local[2])
            )
            + matrix[14]
        )
        if node.record.flags & 0x80000000:
            _fail("collision", "shape drawing")
        if self.mode != -1:
            enqueue_collision_query(self.scene, self, node)
        return False

    def evaluate(self, node: Any) -> None:
        element = self.element
        data = self.record.data
        if element is None or data is None:
            return
        graph = self.scene.graph
        mask = graph.u32(data + 20)
        if self.mode < 2:
            matches = collision_hit(self.scene, element, mask) == (self.mode == 0)
        elif self.mode < 4:
            distance = collision_distance(self.scene, element, mask)
            threshold = graph.f32(data + 12)
            matches = distance < threshold if self.mode == 2 else distance >= threshold
        else:
            side = collision_plane_side(self.scene, element, mask)
            matches = side >= 0 if self.mode == 4 else side < 0
        if not matches:
            self.matched = False
            return
        if self.action == 0 and self.matched:
            return
        if self.action != 0:
            self.finished = True
        if self.action == 2:
            element.dispose()
        for index in range(self.count):
            run_command(node, self.commands + index * COMMAND_BYTES, -1)
        self.matched = True

    def dispose(self, node: Any) -> None:
        cancel_collision_queries(self.scene, self)

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _CollisionBehavior:
    type: int = 1000

    def create(self, scene: Any, node: Any, record: Any) -> CollisionMotion:
        return CollisionMotion(scene, node, record, self)


collision_motion = _CollisionBehavior()


_ESSENCE_ANY = 0xFFFFFFFF


@dataclass(slots=True)
class EssenceSetMotion:
    scene: Any
    record: Any
    behavior: Any
    element: TextureElement | AnimationElement | ModelElement | None = None
    mode: int = 0

    def __init__(self, scene: Any, node: Any, record: Any, behavior: Any) -> None:
        self.scene = scene
        self.record = record
        self.behavior = behavior
        self.element = None
        self.mode = 0
        data = record.data
        if data is None:
            return
        graph = scene.graph
        element = motion_element(node, record, graph.u32(data))
        if element is None:
            return
        if not isinstance(element, (TextureElement, AnimationElement, ModelElement)):
            _fail("essence set", f"element type {element.type}")
        self.element = element
        self.mode = graph.u32(data + 8)
        index = graph.u32(data + 4)
        count = (
            element.textures if isinstance(element, TextureElement) else element.count
        )
        if self.mode == 0:
            if index != _ESSENCE_ANY:
                self._select(index)
            elif count != 0:
                self._select(scene.random.int_below(count - 1))
        elif self.mode == 1:
            selected = node.spawn_index
            if selected != 0 and index != 0 and count != 0:
                selected = math.floor(selected / index)
                if count < selected:
                    period = (index * count) & 0xFFFFFFFF
                    selected = math.floor((node.spawn_index % period) / index)
            self._select(selected)
        elif self.mode == 2:
            self._select(0)
            self.update(node)
        else:
            _fail("essence set", f"mode {self.mode}")

    def _select(self, index: int) -> None:
        element = self.element
        if isinstance(element, TextureElement):
            element.select_texture(index)
        elif isinstance(element, ModelElement):
            element.select(index)
        elif isinstance(element, AnimationElement):
            element.select(index, -1)

    def update(
        self, node: Any, scratch: np.ndarray | None = None, accumulate: bool = True
    ) -> bool:
        if self.mode != 2 or self.element is None:
            return False
        graph = self.scene.graph
        data = self.record.data
        assert data is not None
        eye = coordinate_camera(self.scene)["eye"]
        dx = f32(node.world[12] - eye[0])
        dy = f32(node.world[13] - eye[1])
        dz = f32(node.world[14] - eye[2])
        distance = f32(math.sqrt(f32(f32(f32(dy * dy) + f32(dx * dx)) + f32(dz * dz))))
        count = graph.i32(data + 12)
        entries = graph.target(data + 16) if count > 0 else 0
        for index in range(count):
            at = entries + index * 12
            start = graph.f32(at + 4)
            end = graph.f32(at + 8)
            if distance >= start and (end == -1.0 or distance < end):
                self._select(graph.u32(at))
                break
        return False

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


@dataclass(slots=True)
class _EssenceSetBehavior:
    type: int = 700

    def create(self, scene: Any, node: Any, record: Any) -> EssenceSetMotion:
        return EssenceSetMotion(scene, node, record, self)


essence_set_motion = _EssenceSetBehavior()


@dataclass(slots=True)
class TextureChangeMotion:
    scene: Any
    node: Any
    record: Any
    behavior: Any
    element: TextureElement | None
    disabled: bool
    base: int = 0

    def __init__(self, scene: Any, node: Any, record: Any, behavior: Any) -> None:
        graph = scene.graph
        self.scene = scene
        self.node = node
        self.record = record
        self.behavior = behavior
        data = record.data
        element = None if data is None else motion_element(node, record, 300)
        self.element = element if isinstance(element, TextureElement) else None
        self.disabled = self.element is None or data is None
        self.base = 0
        if self.disabled or data is None or graph.u32(data + 24) == 0:
            return
        low = graph.i32(data + 16)
        high = graph.i32(data + 20)
        if high < 0:
            high = low
        elif high < low:
            low, high = high, low
        value = scene.random.int_range(low, _i32(high + 1))
        self.base = _i32(value)

    def update(
        self, node: Any, scratch: np.ndarray | None = None, accumulate: bool = True
    ) -> bool:
        if self.disabled:
            return False
        scene = self.scene
        hosted = (
            getattr(scene.options, "generic_nodes", False) and node is not scene.root
        )
        if hosted or node.record is None or node.record.type != 6001001:
            return False
        from .stage_nodes_model import stage_model_state

        state = stage_model_state(node)
        if state is None:
            return False
        graph = scene.graph
        data = self.record.data
        if data is None:
            return False
        element = self.element
        assert element is not None
        start = graph.i32(data + 16)
        low = start
        high = graph.i32(data + 20)
        if high >= 0:
            if high < low:
                low, high = high, low
        else:
            high = low
        rate = graph.f32(data + 8)
        state_age = node.controller.state_age if node.controller is not None else 0.0
        time = f32(f32(self.base * rate) + state_age)
        quotient = f32(time / (rate if rate > f32(0.0001) else f32(0.0001)))
        steps = (
            math.trunc(quotient)
            if math.isfinite(quotient) and abs(quotient) < 2**31
            else -(2**31)
        )
        span = high - low
        index = low
        if graph.u32(data + 12) == 0:
            index += min(span, steps)
        else:
            index += int(math.fmod(steps, span + 1))
        if index < 0 or index >= element.textures:
            return False
        pairs = graph.pointer(element.record.offset + 8)
        if pairs is None:
            return False
        swap = {
            "record": self.record.offset,
            "name": graph.text(graph.target(data + 4)),
            "ordinal": graph.u32(pairs + index * 8),
        }
        for position, existing in enumerate(state.texture_swaps):
            if existing.record == swap["record"]:
                from .stage_nodes_model import StageTextureSwap

                state.texture_swaps[position] = StageTextureSwap(
                    swap["record"], swap["name"], swap["ordinal"]
                )
                break
        else:
            from .stage_nodes_model import StageTextureSwap

            state.texture_swaps.append(
                StageTextureSwap(swap["record"], swap["name"], swap["ordinal"])
            )
        return False

    def dispose(self, node: Any) -> None:
        return None

    def set_parameter(self, index: int, value: float) -> None:
        return None


def _i32(value: int) -> int:
    return struct.unpack("<i", struct.pack("<I", value & 0xFFFFFFFF))[0]


@dataclass(slots=True)
class _TextureChangeBehavior:
    type: int = 6002003

    def create(self, scene: Any, node: Any, record: Any) -> TextureChangeMotion:
        return TextureChangeMotion(scene, node, record, self)


texture_change_motion = _TextureChangeBehavior()


__all__ = [
    "CollisionMotion",
    "EssenceSetMotion",
    "MaterialInterlockedMotion",
    "MaterialMotion",
    "TextureChangeMotion",
    "TexturePatternMotion",
    "UvScrollMotion",
    "UvSetMotion",
    "collision_motion",
    "combine_colors",
    "essence_set_motion",
    "lerp_colors",
    "material_interlocked_motion",
    "material_motion",
    "sine_of_degrees",
    "stage_uv_offsets",
    "texture_change_motion",
    "texture_elements",
    "texture_pattern_motion",
    "uv_scroll_motion",
    "uv_set_motion",
]
