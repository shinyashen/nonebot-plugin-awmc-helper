"""Stage 基础节点、key track、time-rate 与 primitive 纯数据节点。"""

from __future__ import annotations

import math
import struct
from typing import Any, NoReturn
from dataclasses import dataclass

import numpy as np

from .stage_runtime import (
    NODE_VISIBLE,
    StageRuntimeRangeError,
    scene_state,
    apply_motions,
    compute_world,
    stage_node_drawable,
)
from .stage_elements import ColorElement, TextureElement, nth_element
from .stage_motion_math import f32

MIN_TOTAL = f32(2.384185791015625e-7)
KEY_TRACK_EPSILON = f32(1.1920929e-7)
TIME_RATE_EPSILON = f32(1.1920929e-7)


@dataclass(slots=True)
class RootNode:
    type: int = 2

    def construct(self, node: Any) -> None:
        node.flags |= NODE_VISIBLE

    def update(self, node: Any) -> None:
        compute_world(node)

    def joint(self, node: Any, world: np.ndarray, index: int, name: int) -> bool:
        return False

    def joint_index(self, node: Any, name: int) -> int:
        return -1


@dataclass(slots=True)
class NullNode:
    type: int = 3

    def construct(self, node: Any) -> None:
        node.flags |= NODE_VISIBLE

    def update(self, node: Any) -> None:
        compute_world(node)
        apply_motions(node)

    def joint(self, node: Any, world: np.ndarray, index: int, name: int) -> bool:
        return False

    def joint_index(self, node: Any, name: int) -> int:
        return -1


root_node = RootNode()
null_node = NullNode()


@dataclass(frozen=True, slots=True)
class TrackKey:
    duration: float
    values: np.ndarray


@dataclass(frozen=True, slots=True)
class KeyTrack:
    loop: bool
    keys: tuple[TrackKey, ...]
    total: float


def create_key_track(
    keys: tuple[TrackKey, ...] | list[TrackKey], loop: bool
) -> KeyTrack:
    total = 0.0
    for key in keys:
        total = f32(total + key.duration)
    return KeyTrack(loop, tuple(keys), total)


def evaluate_key_track(track: KeyTrack, time: float, output: np.ndarray) -> np.ndarray:
    keys = track.keys
    output.fill(0.0)
    if not keys:
        return output
    last = keys[-1]
    previous = last.values
    remaining = f32(time)
    if track.loop:
        total = MIN_TOTAL if abs(track.total) <= KEY_TRACK_EPSILON else track.total
        remaining = f32(math.fmod(remaining, total))
    for key in keys:
        remaining = f32(remaining - key.duration)
        if remaining < 0.0:
            if key.duration > KEY_TRACK_EPSILON:
                factor = f32(f32(key.duration + remaining) / key.duration)
                for channel in range(4):
                    source = previous[channel]
                    output[channel] = f32(
                        f32(f32(key.values[channel] - source) * factor) + source
                    )
            else:
                output[:] = key.values
            return output
        previous = key.values
    output[:] = last.values
    return output


@dataclass(frozen=True, slots=True)
class _TimeRateKey:
    duration: float
    rate: float
    integrated: bool


@dataclass(slots=True)
class TimeRateState:
    keys: tuple[_TimeRateKey, ...]
    repeat: bool
    period: float
    saved_delta: float = 0.0
    accumulated: float = 0.0
    first_update: bool = True
    initial_rate: float = 0.0


def _time_rate_fail() -> NoReturn:
    raise StageRuntimeRangeError("Stage time rate node: unsupported curve")


@dataclass(slots=True)
class TimeRateNode:
    type: int = 6001016

    def construct(self, node: Any) -> None:
        graph = node.scene.graph
        settings = node.record.settings
        if settings is None:
            raise StageRuntimeRangeError("Stage time rate node: missing settings")
        count = graph.u32(settings + 4)
        table = graph.pointer(settings + 8)
        if count == 0 or table is None:
            _time_rate_fail()
        keys: list[_TimeRateKey] = []
        period = 0.0
        for index in range(count):
            entry = table + index * 12
            duration = graph.f32(entry)
            rate = graph.f32(entry + 4)
            if not math.isfinite(duration) or duration < 0.0 or not math.isfinite(rate):
                _time_rate_fail()
            keys.append(_TimeRateKey(duration, rate, graph.u32(entry + 8) != 0))
            period = f32(period + duration)
        if not math.isfinite(period):
            _time_rate_fail()
        last = keys[-1]
        node.extension = TimeRateState(
            keys=tuple(keys),
            repeat=graph.u32(settings) != 0,
            period=period,
            initial_rate=0.0 if last.integrated else last.rate,
        )

    def update(self, node: Any) -> None:
        state = node.extension
        assert isinstance(state, TimeRateState)
        state.saved_delta = node.delta
        compute_world(node)
        apply_motions(node)
        time = node.controller.age
        if state.repeat:
            time = f32(
                math.fmod(
                    time,
                    2.0 * TIME_RATE_EPSILON
                    if state.period <= TIME_RATE_EPSILON
                    else state.period,
                )
            )
        previous = state.initial_rate
        rate = 0.0
        index = 0
        while index < len(state.keys):
            key = state.keys[index]
            time = f32(time - key.duration)
            rate = 0.0 if key.integrated else key.rate
            if time < 0.0:
                if key.duration > TIME_RATE_EPSILON:
                    position = f32(f32(key.duration + time) / key.duration)
                    rate = f32(f32(f32(rate - previous) * position) + previous)
                else:
                    index = len(state.keys) - 1
                    last = state.keys[index]
                    rate = 0.0 if last.integrated else last.rate
                break
            previous = rate
            index += 1
        node.delta = f32(node.delta * rate)
        index = min(index, len(state.keys) - 1)
        if state.keys[index].integrated:
            area = 0.0
            previous = 1.0
            for key_index in range(index + 1):
                key = state.keys[key_index]
                actual = 0.0 if key.integrated else key.rate
                segment = f32(f32(f32(previous + actual) * key.duration) * 0.5)
                area = f32(area + segment)
                previous = actual
            node.delta = min(max(f32(area - state.accumulated), 0.0), state.saved_delta)
        if state.first_update:
            state.first_update = False
        else:
            state.accumulated = f32(state.accumulated + node.delta)

    def after_children(self, node: Any) -> None:
        node.delta = node.extension.saved_delta


time_rate_node = TimeRateNode()


_WIND_STATE = "wind"


@dataclass(slots=True)
class StageWind:
    enabled: bool
    vector: np.ndarray
    matrix: np.ndarray
    direction: np.ndarray


def _wind_of(scene: Any) -> StageWind:
    return scene_state(
        scene,
        _WIND_STATE,
        lambda: StageWind(
            enabled=False,
            vector=np.asarray((1.0, 0.0, 0.0), dtype=np.float32),
            matrix=np.asarray(
                (200.0, 0.2, 0.4, 200.0, 0.2, 0.4, 200.0, 0.2, 0.4),
                dtype=np.float32,
            ),
            direction=np.asarray((200.0, 200.0, 200.0), dtype=np.float32),
        ),
    )


def bind_stage_wind(scenes: tuple[Any, ...] | list[Any]) -> None:
    for scene in scenes:
        if _WIND_STATE in scene.class_state:
            raise RuntimeError("Stage wind: scenes were already initialized")
    if not scenes:
        return
    shared = _wind_of(scenes[0])
    for scene in scenes[1:]:
        scene.class_state[_WIND_STATE] = shared


def _publish_wind(node: Any) -> None:
    graph = node.scene.graph
    at = node.record.settings
    if at is None:
        return
    wind = _wind_of(node.scene)
    wind.enabled = graph.u32(at) != 0
    for index in range(3):
        wind.vector[index] = graph.f32(at + 4 + index * 4)
    for index in range(9):
        wind.matrix[index] = graph.f32(at + (5 + index) * 4)
    for row in range(3):
        wind.direction[row] = wind.matrix[row * 3]


@dataclass(slots=True)
class WindNode:
    type: int = 6001019

    def update(self, node: Any) -> None:
        compute_world(node)
        apply_motions(node)
        _publish_wind(node)


wind_node = WindNode()


def stage_wind(scene: Any) -> StageWind:
    return _wind_of(scene)


def stage_wind_phases(
    wind: StageWind, graphics_clock: float
) -> tuple[np.ndarray, np.ndarray]:
    seconds = f32(f32(graphics_clock) * f32(1.0 / 60.0))
    phases = (
        np.zeros(3, dtype=np.float32),
        np.zeros(3, dtype=np.float32),
    )
    for axis in range(3):
        for frequency in range(2):
            angle = f32(
                f32(seconds * wind.matrix[axis * 3 + frequency + 1]) * f32(math.pi)
            )
            phases[frequency][axis] = f32(angle + angle)
    return phases


PRIMITIVE_TYPE = 200
FILL_TYPE = 6001020
_COLOR_ELEMENT = 101
_TEXTURE_ELEMENT = 300
_SETTINGS_WORDS = 17
_IDENTITY = np.eye(4, dtype=np.float32).reshape(-1)
_QUAD_ORDER = (0, 1, 2, 2, 1, 3)
_FILL_ORDER = (0, 1, 2, 2, 1, 3)
_FILL_UVS = np.asarray(
    (0.0, 0.0, 1.0, 0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 0.0, 1.0, 1.0),
    dtype=np.float32,
)


@dataclass(frozen=True, slots=True)
class StagePrimitiveSettings:
    values: tuple[int, ...]
    mode: int
    depth: float
    rect: tuple[float, float, float, float]
    anchor: int
    transform: int
    texture_mode: int


@dataclass(slots=True)
class StagePrimitive:
    kind: str
    failure: str | None
    positions: np.ndarray
    uvs: np.ndarray
    colour: int
    settings: StagePrimitiveSettings | None
    corners: np.ndarray | None = None
    transformed: np.ndarray | None = None
    pivot: np.ndarray | None = None
    saved: np.ndarray | None = None


def _float_of(word: int) -> float:
    return struct.unpack("<f", struct.pack("<I", word & 0xFFFFFFFF))[0]


def vertex_colour(packed: int) -> int:
    return (
        (packed & 0xFF00FF00) | ((packed >> 16) & 0xFF) | ((packed & 0xFF) << 16)
    ) & 0xFFFFFFFF


def fill_positions(
    width: int, height: int, output: np.ndarray | None = None
) -> np.ndarray:
    w, h = f32(float(width)), f32(float(height))
    corners = (0.0, 0.0, w, 0.0, 0.0, h, w, h)
    result = np.zeros(18, dtype=np.float32) if output is None else output
    for index in range(6):
        corner = _FILL_ORDER[index]
        result[index * 3] = corners[corner * 2]
        result[index * 3 + 1] = corners[corner * 2 + 1]
        result[index * 3 + 2] = 0.0
    return result


def _i32(value: int) -> int:
    return struct.unpack("<i", struct.pack("<I", value & 0xFFFFFFFF))[0]


def primitive_geometry(
    settings: StagePrimitiveSettings,
) -> tuple[np.ndarray, np.ndarray]:
    values = settings.values
    corners = np.zeros(8, dtype=np.float32)
    pivot = np.zeros(2, dtype=np.float32)

    def half(value: int) -> int:
        return math.trunc(value / 2)

    def add(left: int, right: int) -> int:
        return _i32(left + right)

    def sub(left: int, right: int) -> int:
        return _i32(left - right)

    right = add(values[1], values[4])
    bottom = add(values[2], values[5])
    if settings.mode == 0:
        corners[:] = (
            values[1],
            values[2],
            values[1],
            bottom,
            right,
            values[2],
            right,
            bottom,
        )
    elif settings.mode == 1:
        corners[:] = (
            values[1],
            values[2],
            values[4],
            values[5],
            values[10],
            values[11],
            values[12],
            values[13],
        )
    elif settings.mode == 2:
        cx, cy = half(right), half(bottom)
        corners[:] = (
            sub(values[1], cx),
            sub(values[2], cy),
            sub(values[1], cx),
            sub(bottom, cy),
            sub(right, cx),
            sub(values[2], cy),
            sub(right, cx),
            sub(bottom, cy),
        )
    elif settings.mode == 3:
        cx, cy = half(values[4]), half(values[5])
        corners[:] = (
            sub(values[1], cx),
            sub(values[2], cy),
            sub(values[4], cx),
            sub(values[5], cy),
            sub(values[10], cx),
            sub(values[11], cy),
            sub(values[12], cx),
            sub(values[13], cy),
        )
    else:
        raise StageRuntimeRangeError(f"rectangle mode {settings.mode}")
    anchor = settings.anchor
    if anchor & 0x49:
        pivot[0] = corners[0]
    if anchor & 0x92:
        pivot[0] = f32(f32(f32(corners[4] - corners[0]) * 0.5) + corners[0])
    if anchor & 0x124:
        pivot[0] = corners[4]
    if anchor & 7:
        pivot[1] = corners[1]
    if anchor & 0x38:
        pivot[1] = f32(f32(f32(corners[7] - corners[1]) * 0.5) + corners[1])
    if anchor & 0x1C0:
        pivot[1] = corners[7]
    if settings.mode in {2, 3}:
        for index in range(4):
            corners[index * 2] = f32(corners[index * 2] - pivot[0])
            corners[index * 2 + 1] = f32(corners[index * 2 + 1] - pivot[1])
        pivot.fill(0.0)
    return corners, pivot


def _read_primitive_settings(node: Any) -> StagePrimitiveSettings | None:
    graph = node.scene.graph
    at = node.record.settings
    if at is None:
        return None
    values = tuple(graph.i32(at + index * 4) for index in range(_SETTINGS_WORDS))

    def word(index: int) -> int:
        return values[index] & 0xFFFFFFFF

    return StagePrimitiveSettings(
        values=values,
        mode=values[0],
        depth=_float_of(word(3)),
        rect=(
            _float_of(word(6)),
            _float_of(word(7)),
            _float_of(word(8)),
            _float_of(word(9)),
        ),
        anchor=word(14),
        transform=word(15),
        texture_mode=values[16],
    )


def _publish_uvs(state: StagePrimitive, texture: TextureElement) -> None:
    rect = texture.rect
    corners = (
        rect[0],
        rect[1],
        rect[0],
        rect[3],
        rect[2],
        rect[1],
        rect[2],
        rect[3],
    )
    assert state.uvs is not None
    for index in range(6):
        corner = _QUAD_ORDER[index]
        state.uvs[index * 2] = corners[corner * 2]
        state.uvs[index * 2 + 1] = corners[corner * 2 + 1]


def _publish_positions(state: StagePrimitive, tx: float, ty: float) -> None:
    assert state.transformed is not None
    assert state.settings is not None
    for index in range(6):
        corner = _QUAD_ORDER[index]
        state.positions[index * 3] = f32(state.transformed[corner * 2] + tx)
        state.positions[index * 3 + 1] = f32(state.transformed[corner * 2 + 1] + ty)
        state.positions[index * 3 + 2] = state.settings.depth


def _refuse(node: Any, state: StagePrimitive, reason: str) -> None:
    state.failure = reason
    node.scene.missing.add(f"node {PRIMITIVE_TYPE}: {reason}")


def _construct_quad(node: Any) -> None:
    settings = _read_primitive_settings(node)
    color = nth_element(node, _COLOR_ELEMENT, 0)
    texture = nth_element(node, _TEXTURE_ELEMENT, 0)
    state = StagePrimitive(
        kind="quad",
        failure=None,
        positions=np.zeros(18, dtype=np.float32),
        uvs=np.zeros(12, dtype=np.float32),
        colour=0xFFFFFFFF,
        settings=settings,
        corners=np.zeros(8, dtype=np.float32),
        transformed=np.zeros(8, dtype=np.float32),
        pivot=np.zeros(2, dtype=np.float32),
        saved=_IDENTITY.copy(),
    )
    node.extension = state
    if (
        settings is None
        or not isinstance(color, ColorElement)
        or not isinstance(texture, TextureElement)
    ):
        state.failure = "missing settings or element"
        return
    if nth_element(node, _TEXTURE_ELEMENT, 1) is not None:
        _refuse(node, state, "second texture element")
        return
    if settings.texture_mode != 0:
        _refuse(node, state, f"viewport texture mode {settings.texture_mode}")
        return
    try:
        corners, pivot = primitive_geometry(settings)
    except StageRuntimeRangeError as error:
        _refuse(node, state, str(error))
        return
    assert state.corners is not None
    assert state.pivot is not None
    assert state.transformed is not None
    state.corners[:] = corners
    state.pivot[:] = pivot
    state.transformed[:] = state.corners
    texture.rect[:] = settings.rect
    texture.rect_changed = False
    state.colour = vertex_colour(color.color)
    _publish_uvs(state, texture)
    _publish_positions(state, 0.0, 0.0)


def _update_quad(node: Any) -> None:
    state = node.extension
    assert isinstance(state, StagePrimitive)
    if state.failure:
        return
    compute_world(node)
    apply_motions(node)
    color = nth_element(node, _COLOR_ELEMENT, 0)
    texture = nth_element(node, _TEXTURE_ELEMENT, 0)
    assert isinstance(color, ColorElement)
    assert isinstance(texture, TextureElement)
    if color.changed:
        state.colour = vertex_colour(color.color)
        color.changed = False
    world = node.world
    moved = texture.rect_changed
    assert state.saved is not None
    for index in range(16):
        if state.saved[index] != world[index]:
            moved = True
    if moved:
        if texture.rect_changed:
            _publish_uvs(state, texture)
            texture.rect_changed = False
        assert state.settings is not None
        assert state.corners is not None
        assert state.transformed is not None
        assert state.pivot is not None
        carried = state.settings.transform != 0
        m0 = world[0] if carried else 1.0
        m1 = world[1] if carried else 0.0
        m4 = world[4] if carried else 0.0
        m5 = world[5] if carried else 1.0
        for index in range(4):
            dx = f32(state.corners[index * 2] - state.pivot[0])
            dy = f32(state.corners[index * 2 + 1] - state.pivot[1])
            state.transformed[index * 2] = f32(
                f32(f32(dx * m0) + f32(dy * m4)) + state.pivot[0]
            )
            state.transformed[index * 2 + 1] = f32(
                f32(f32(dx * m1) + f32(dy * m5)) + state.pivot[1]
            )
        _publish_positions(state, float(world[12]), float(world[13]))
    state.saved[:] = world


@dataclass(slots=True)
class PrimitiveNode:
    type: int = PRIMITIVE_TYPE

    def construct(self, node: Any) -> None:
        _construct_quad(node)

    def update(self, node: Any) -> None:
        _update_quad(node)


primitive_node = PrimitiveNode()


def _construct_fill(node: Any) -> None:
    failed = (
        nth_element(node, _COLOR_ELEMENT, 0) is None
        or nth_element(node, _TEXTURE_ELEMENT, 0) is None
    )
    node.extension = StagePrimitive(
        kind="fill",
        failure="missing element" if failed else None,
        positions=np.zeros(18, dtype=np.float32),
        uvs=_FILL_UVS.copy(),
        colour=0xFFFFFFFF,
        settings=None,
    )


def _update_fill(node: Any) -> None:
    state = node.extension
    assert isinstance(state, StagePrimitive)
    if state.failure:
        return
    compute_world(node)
    apply_motions(node)
    color = nth_element(node, _COLOR_ELEMENT, 0)
    assert isinstance(color, ColorElement)
    if color.changed:
        state.colour = vertex_colour(color.color)
        color.changed = False


@dataclass(slots=True)
class FillNode:
    type: int = FILL_TYPE

    def construct(self, node: Any) -> None:
        _construct_fill(node)

    def update(self, node: Any) -> None:
        _update_fill(node)


fill_node = FillNode()


def stage_primitive(node: Any) -> StagePrimitive | None:
    node_type = node.record.type if node.record is not None else -1
    if node_type not in {PRIMITIVE_TYPE, FILL_TYPE}:
        return None
    return node.extension if isinstance(node.extension, StagePrimitive) else None


def stage_primitive_live(node: Any) -> bool:
    state = stage_primitive(node)
    return state is not None and state.failure is None and stage_node_drawable(node)


__all__ = [
    "FILL_TYPE",
    "PRIMITIVE_TYPE",
    "FillNode",
    "KeyTrack",
    "NullNode",
    "PrimitiveNode",
    "RootNode",
    "StagePrimitive",
    "StagePrimitiveSettings",
    "StageWind",
    "TimeRateNode",
    "TimeRateState",
    "TrackKey",
    "bind_stage_wind",
    "create_key_track",
    "evaluate_key_track",
    "fill_node",
    "fill_positions",
    "null_node",
    "primitive_geometry",
    "primitive_node",
    "root_node",
    "stage_primitive",
    "stage_primitive_live",
    "stage_wind",
    "stage_wind_phases",
    "time_rate_node",
    "vertex_colour",
    "wind_node",
]
