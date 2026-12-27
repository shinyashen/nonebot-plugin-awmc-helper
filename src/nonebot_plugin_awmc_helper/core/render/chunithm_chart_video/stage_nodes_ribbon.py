"""Stage 历史轨迹 ribbon（103）与双端点 ribbon（102）纯求值。"""

from __future__ import annotations

import math
import struct
from typing import Any, NoReturn
from dataclasses import dataclass

import numpy as np

from .stage_runtime import (
    StageRuntimeRangeError,
    apply_motions,
    compute_world,
    stage_node_drawable,
)
from .stage_elements import ColorElement, TextureElement, nth_element
from .stage_nodes_mesh import StageSimpleDraw, stage_simple_draw
from .stage_camera_math import DEGREES_TO_ANGLE_CODE, sin_cos_code
from .stage_motion_math import f32
from .stage_nodes_basic import vertex_colour
from .stage_scene_camera import scene_camera

RIBBON_TYPE = 103
RIBBON_102_TYPE = 102
_EPSILON = f32(0.0000001)
_PAIR_WORDS = 10


def _fail(reason: str) -> NoReturn:
    raise StageRuntimeRangeError(reason)


def _word_float(word: int) -> float:
    return struct.unpack("<f", struct.pack("<I", word & 0xFFFFFFFF))[0]


def _i32(value: int) -> int:
    return struct.unpack("<i", struct.pack("<I", value & 0xFFFFFFFF))[0]


def _normalise(vector: np.ndarray | list[float]) -> None:
    square = f32(
        f32(f32(vector[0] * vector[0]) + f32(vector[1] * vector[1]))
        + f32(vector[2] * vector[2])
    )
    if abs(square) < _EPSILON or abs(f32(square - 1.0)) < _EPSILON:
        return
    inverse = f32(1.0 / f32(math.sqrt(square)))
    for component in range(3):
        vector[component] = f32(vector[component] * inverse)


@dataclass(slots=True)
class RibbonState:
    capacity: int
    segments: int
    interpolation: int
    half_width: float
    half_width_end: float
    width_step: float
    alpha_start: float
    alpha_end: float
    alpha_step: float
    uv_length: float
    camera_bias: float
    follow_curve: bool
    distance_uv: bool
    history: np.ndarray
    centers: np.ndarray
    pairs: np.ndarray
    words: np.ndarray
    direction: np.ndarray
    first_direction: np.ndarray
    active: int
    vertices: int
    control: int
    time: float
    phase: float
    v: np.ndarray


def _update_ribbon_color(
    state: RibbonState, color: int, final_alpha: bool = True
) -> None:
    alpha = state.alpha_start
    for index in range(state.segments + 1):
        component = (
            state.alpha_end
            if final_alpha and index == state.segments
            else math.trunc(alpha)
        )
        state.words[index * _PAIR_WORDS + 9] = (
            (color & 0xFFFFFF) | (math.trunc(component * (color >> 24) / 255.0) << 24)
        ) & 0xFFFFFFFF
        alpha = f32(alpha + state.alpha_step)


def _update_ribbon_uv(state: RibbonState, rect: Any) -> None:
    u = float(rect[0])
    increment = f32(
        f32(f32(float(rect[2]) - u) / (state.vertices / 2 - 1)) * state.uv_length
    )
    for index in range(state.segments + 1):
        state.pairs[index * _PAIR_WORDS + 8] = u
        u = f32(u + increment)


def _spline_tangent(
    history: np.ndarray, count: int, index: int, component: int
) -> float:
    def point(source: int) -> float:
        return float(history[source * 3 + component])

    if count == 2:
        return f32(point(1) - point(0))
    if index == 0:
        full = f32(point(2) - point(0))
        half_value = f32(full * 0.5)
        return f32(
            f32(f32(f32(point(1) - point(0)) - half_value) * 1.5)
            + f32(0.0 * full)
            + half_value
        )
    if index == count - 1:
        full = f32(point(index) - point(index - 2))
        half_value = f32(full * 0.5)
        return f32(
            f32(f32(f32(point(index) - point(index - 1)) - half_value) * 1.5)
            + f32(0.0 * full)
            + half_value
        )
    return f32(f32(point(index + 1) - point(index - 1)) * 0.5)


def sample_ribbon_history(
    history: np.ndarray,
    centers: np.ndarray,
    segments: int,
    active: int,
    interpolation: int,
) -> None:
    step = f32((active - 1) / segments)
    curve_time = step
    for index in range(segments + 1):
        if index in {0, segments}:
            source = 0 if index == 0 else (active - 1) * 3
            centers[index * 3 : index * 3 + 3] = history[source : source + 3]
            continue
        time = (
            curve_time
            if interpolation == 1
            else f32(f32(index / segments) * f32(active - 1))
        )
        source_index = math.floor(time)
        amount = f32(time - source_index)
        for component in range(3):
            first = float(history[source_index * 3 + component])
            second = float(history[(source_index + 1) * 3 + component])
            if interpolation == 0:
                centers[index * 3 + component] = f32(
                    f32(second * amount) + f32(first * f32(1.0 - amount))
                )
            else:
                amount2 = f32(amount * amount)
                amount3 = f32(amount2 * amount)
                twice = f32(amount3 + amount3)
                three = f32(amount2 * 3.0)
                h0 = f32(f32(twice - three) + 1.0)
                h1 = f32(three - twice)
                h2 = f32(f32(amount3 - f32(amount2 + amount2)) + amount)
                h3 = f32(amount3 - amount2)
                m0 = _spline_tangent(history, active, source_index, component)
                m1 = _spline_tangent(history, active, source_index + 1, component)
                centers[index * 3 + component] = f32(
                    f32(f32(f32(second * h1) + f32(first * h0)) + f32(m0 * h2))
                    + f32(m1 * h3)
                )
        curve_time = f32(curve_time + step)


def create_ribbon(settings: Any, color: int) -> RibbonState:
    values = tuple(_word_float(int(word)) for word in settings)
    capacity = int(settings[2])
    interpolation = int(settings[1])
    if (
        int(settings[0]) > 1
        or interpolation not in {0, 1}
        or capacity < 2
        or int(settings[3]) < 1
        or not (values[8] >= _EPSILON)
        or int(settings[10]) > 1
        or int(settings[11]) > 1
    ):
        _fail("Stage ribbon: unsupported settings")
    segments = (
        min(int(settings[3]), capacity - 1) if interpolation == 0 else int(settings[3])
    )
    pairs = np.zeros((segments + 1) * _PAIR_WORDS, dtype=np.float32)
    state = RibbonState(
        capacity=capacity,
        segments=segments,
        interpolation=interpolation,
        half_width=max(f32(values[4] * 0.5), _EPSILON),
        half_width_end=f32(values[5] * 0.5),
        width_step=f32(f32(f32(values[5] - values[4]) * 0.5) / segments),
        alpha_start=float(settings[6]),
        alpha_end=float(settings[7]),
        alpha_step=f32(
            f32(float(settings[7]) - float(settings[6])) * f32(1.0 / segments)
        ),
        uv_length=values[8],
        camera_bias=values[9],
        follow_curve=int(settings[10]) != 0,
        distance_uv=int(settings[11]) != 0,
        history=np.zeros(capacity * 3, dtype=np.float32),
        centers=np.zeros((segments + 1) * 3, dtype=np.float32),
        pairs=pairs,
        words=pairs.view(np.uint32),
        direction=np.zeros(3, dtype=np.float32),
        first_direction=np.zeros(3, dtype=np.float32),
        active=0,
        vertices=(segments + 1) * 2,
        control=0,
        time=0.0,
        phase=0.0,
        v=np.asarray((0.0, 1.0), dtype=np.float32),
    )
    _update_ribbon_color(state, color, False)
    _update_ribbon_uv(state, (0.0, 0.0, 1.0, 1.0))
    return state


def advance_ribbon(
    state: RibbonState,
    position: Any,
    camera: Any,
    color: int,
    rect: Any,
    color_changed: bool = True,
    rect_changed: bool = False,
    camera_direction: Any | None = None,
) -> None:
    history, centers, pairs = state.history, state.centers, state.pairs
    direction = state.direction
    segments = state.segments
    state.time = f32(state.time + 1.0)
    if state.control == 0:
        state.active = 0
        for index in range(state.capacity):
            for component in range(3):
                history[index * 3 + component] = position[component]
        state.control = 1
    if state.control != 3:
        history[3:] = history[:-3].copy()
        state.active = min(state.active + 1, state.capacity)
        if state.control == 1:
            history[:3] = position[:3]
        if state.active >= 2:
            x = f32(history[3] - history[0])
            y = f32(history[4] - history[1])
            z = f32(history[5] - history[2])
            length = f32(math.sqrt(f32(f32(f32(y * y) + f32(x * x)) + f32(z * z))))
            phase = f32(state.phase + f32(length * f32(1.0 / state.uv_length)))
            state.phase = f32(phase - math.floor(phase))
    if state.active < 2:
        return
    direct = state.interpolation == 0 and state.capacity == segments + 1
    if direct:
        centers[:] = history
        state.vertices = state.active * 2
        inverse = f32(1.0 / (state.active - 1))
        state.width_step = f32(f32(state.half_width_end - state.half_width) * inverse)
        state.alpha_step = f32(f32(state.alpha_end - state.alpha_start) * inverse)
    else:
        sample_ribbon_history(
            history,
            centers,
            segments,
            state.active,
            state.interpolation,
        )
    if abs(state.camera_bias) > _EPSILON:
        if camera_direction is not None:
            direction[:] = camera_direction
        else:
            direction[:] = (
                f32(camera[0] - centers[0]),
                f32(camera[1] - centers[1]),
                f32(camera[2] - centers[2]),
            )
        _normalise(direction)
        for component in range(3):
            direction[component] = f32(direction[component] * state.camera_bias)
        for index in range(len(centers)):
            centers[index] = f32(centers[index] + direction[index % 3])
    width = state.half_width
    for index in range(state.vertices // 2):
        first = 0 if index == 0 else (index - 1) * 3
        second = 3 if index == 0 else index * 3
        at = index * 3
        x = f32(centers[first] - centers[second])
        y = f32(centers[first + 1] - centers[second + 1])
        z = f32(centers[first + 2] - centers[second + 2])
        length = f32(math.sqrt(f32(f32(f32(x * x) + f32(y * y)) + f32(z * z))))
        if (index == 0 or state.follow_curve) and length > _EPSILON:
            cx = (
                float(camera_direction[0])
                if camera_direction is not None
                else f32(camera[0] - centers[at])
            )
            cy = (
                float(camera_direction[1])
                if camera_direction is not None
                else f32(camera[1] - centers[at + 1])
            )
            cz = (
                float(camera_direction[2])
                if camera_direction is not None
                else f32(camera[2] - centers[at + 2])
            )
            direction[0] = f32(f32(y * cz) - f32(z * cy))
            direction[1] = f32(f32(z * cx) - f32(x * cz))
            direction[2] = f32(f32(x * cy) - f32(y * cx))
            _normalise(direction)
            for component in range(3):
                direction[component] = f32(direction[component] * width)
            if index == 0:
                state.first_direction[:] = direction
        elif index != 0:
            _normalise(direction)
            for component in range(3):
                direction[component] = f32(direction[component] * width)
        if index == 0 and length <= _EPSILON:
            direction[:] = state.first_direction
        pair = index * _PAIR_WORDS
        for component in range(3):
            pairs[pair + component] = f32(
                centers[at + component] + direction[component]
            )
            pairs[pair + 4 + component] = f32(
                centers[at + component] - direction[component]
            )
        width = f32(width + state.width_step)
    if color_changed or (direct and state.vertices != (segments + 1) * 2):
        _update_ribbon_color(state, color)
    if state.distance_uv:
        u = state.phase
        step = 0.0
        for index in range(segments + 1):
            pairs[index * _PAIR_WORDS + 8] = u
            if index == segments:
                pairs[index * _PAIR_WORDS + 8] = f32(u + step)
                continue

            def difference(component: int) -> float:
                at = index * _PAIR_WORDS + component
                return f32(
                    f32(
                        f32(f32(pairs[at] + pairs[at + 4]))
                        - f32(
                            f32(pairs[at + _PAIR_WORDS])
                            + f32(pairs[at + _PAIR_WORDS + 4])
                        )
                    )
                    * 0.5
                )

            x, y, z = difference(0), difference(1), difference(2)
            length = f32(math.sqrt(f32(f32(f32(y * y) + f32(x * x)) + f32(z * z))))
            step = f32(length * f32(-1.0 / state.uv_length))
            u = f32(u + step)
    elif rect_changed:
        _update_ribbon_uv(state, rect)
        step = f32(
            f32(f32(float(rect[2]) - float(rect[0])) / (state.vertices / 2 - 1))
            * state.uv_length
        )
        pairs[segments * _PAIR_WORDS + 8] = f32(
            pairs[segments * _PAIR_WORDS + 8] + step
        )
    if state.distance_uv or rect_changed:
        state.v[:] = (rect[1], rect[3])


@dataclass(slots=True)
class StageRibbonState:
    ribbon: RibbonState | None
    failure: str | None
    vertices: np.ndarray
    words: np.ndarray
    draw: StageSimpleDraw | None
    draw_world: np.ndarray | None
    endpoints: tuple[np.ndarray, np.ndarray] | None = None
    kind: int = RIBBON_TYPE


def set_ribbon_control(node: Any, value: float) -> None:
    state = node.extension
    if isinstance(state, StageRibbonState) and state.ribbon is not None:
        state.ribbon.control = math.trunc(value)


def _construct_ribbon(node: Any) -> None:
    graph = node.scene.graph
    settings = node.record.settings
    color = nth_element(node, 101, 0)
    texture = nth_element(node, 300, 0)
    try:
        if (
            settings is None
            or not isinstance(color, ColorElement)
            or not isinstance(texture, TextureElement)
            or texture.data is None
        ):
            _fail("missing settings or elements")
        textures = [
            element for element in node.elements if isinstance(element, TextureElement)
        ]
        if len(textures) > 3 or (
            len(textures) > 1 and any(item.textures == 0 for item in textures)
        ):
            _fail("ribbon texture slots must be dense and contain at most three images")
        words = tuple(graph.u32(settings + index * 4) for index in range(12))
        ribbon = create_ribbon(words, color.color)
        vertices = np.zeros(ribbon.vertices * 6, dtype=np.float32)
        draw_world = (
            np.eye(4, dtype=np.float32).reshape(-1) if int(words[0]) == 1 else None
        )
        node.extension = StageRibbonState(
            ribbon=ribbon,
            failure=None,
            vertices=vertices,
            words=vertices.view(np.uint32),
            draw=stage_simple_draw(
                node,
                ribbon.vertices,
                True,
                4,
                0 if texture.textures == 0 else len(textures),
            ),
            draw_world=draw_world,
        )
    except StageRuntimeRangeError as error:
        if not getattr(node.scene.options, "skip_unregistered", False):
            raise
        message = str(error)
        node.scene.missing.add(f"node {RIBBON_TYPE}: {message}")
        empty = np.zeros(0, dtype=np.float32)
        node.extension = StageRibbonState(
            ribbon=None,
            failure=message,
            vertices=empty,
            words=empty.view(np.uint32),
            draw=None,
            draw_world=None,
        )


def _update_ribbon(node: Any) -> None:
    state = node.extension
    assert isinstance(state, StageRibbonState)
    compute_world(node)
    if state.draw_world is not None:
        state.draw_world[:] = node.world
        node.world[:] = np.eye(4, dtype=np.float32).reshape(-1)
    ribbon = state.ribbon
    apply_motions(node)
    if ribbon is None or state.failure is not None:
        return
    position = (
        float(node.world[12]),
        float(node.world[13]),
        float(node.world[14]),
    )
    camera = scene_camera(node.scene)
    colour = nth_element(node, 101, 0)
    texture = nth_element(node, 300, 0)
    assert isinstance(colour, ColorElement)
    assert isinstance(texture, TextureElement)
    direction = (
        tuple(
            f32(float(camera["eye"][index]) - float(camera["at"][index]))
            for index in range(3)
        )
        if camera.get("parallel")
        else None
    )
    advance_ribbon(
        ribbon,
        position,
        camera["eye"],
        colour.color,
        texture.rect,
        colour.changed,
        texture.rect_changed,
        direction,
    )
    if ribbon.active < 2:
        return
    if state.draw is not None and state.draw.vertex_count != ribbon.vertices:
        state.draw = StageSimpleDraw(
            state.draw.material,
            state.draw.layout,
            state.draw.strip,
            ribbon.vertices,
            state.draw.sort_distance_offset,
        )
    colour.changed = False
    if not ribbon.distance_uv:
        texture.rect_changed = False
    for index in range(ribbon.segments + 1):
        pair = index * _PAIR_WORDS
        for side in range(2):
            at = (index * 2 + side) * 6
            state.vertices[at : at + 3] = ribbon.pairs[
                pair + side * 4 : pair + side * 4 + 3
            ]
            state.words[at + 3] = vertex_colour(int(ribbon.words[pair + 9]))
            state.vertices[at + 4] = ribbon.pairs[pair + 8]
            state.vertices[at + 5] = ribbon.v[side]


@dataclass(slots=True)
class RibbonNode:
    type: int = RIBBON_TYPE

    def construct(self, node: Any) -> None:
        _construct_ribbon(node)

    def update(self, node: Any) -> None:
        _update_ribbon(node)

    def set_control(self, node: Any, value: float) -> None:
        set_ribbon_control(node, value)


ribbon_node = RibbonNode()


def stage_ribbon(node: Any) -> StageRibbonState | None:
    if (
        node.record is None
        or node.record.type != RIBBON_TYPE
        or not isinstance(node.extension, StageRibbonState)
    ):
        return None
    state = node.extension
    return state if state.ribbon is not None and state.ribbon.active >= 2 else None


def stage_ribbon_live(node: Any) -> bool:
    state = stage_ribbon(node)
    return state is not None and state.failure is None and stage_node_drawable(node)


@dataclass(slots=True)
class Ribbon102Endpoint:
    mode: int
    id: int
    translation_only: bool
    joint: int


@dataclass(slots=True)
class Ribbon102State:
    capacity: int
    segments: int
    interpolation: int
    uv_length: float
    distance_uv: bool
    camera_offset: float
    edge_modes: tuple[int, int]
    edge_amounts: tuple[float, float]
    offsets: tuple[np.ndarray, np.ndarray]
    coordinates: tuple[Ribbon102Endpoint, Ribbon102Endpoint]
    coordinate_matrix: np.ndarray
    histories: tuple[np.ndarray, np.ndarray]
    sampled: tuple[np.ndarray, np.ndarray]
    vertices: np.ndarray
    words: np.ndarray
    colours: np.ndarray
    active: int
    phase: float
    time: float
    control: int


def create_ribbon102(settings: Any) -> Ribbon102State:
    values = tuple(_word_float(int(word)) for word in settings)
    interpolation = int(settings[0])
    capacity = int(settings[1])
    segments = (
        min(int(settings[2]), capacity - 1) if interpolation == 0 else int(settings[2])
    )
    if (
        interpolation not in {0, 1}
        or capacity < 2
        or segments < 1
        or not (values[5] >= _EPSILON)
        or any(int(settings[index]) > 4 for index in (7, 18))
        or any(int(settings[index]) > 1 for index in (9, 20))
        or any(int(settings[index]) > 2 for index in (11, 22))
        or int(settings[29]) > 1
    ):
        _fail("Stage ribbon 102: unsupported settings")
    vertices = np.zeros((segments + 1) * 12, dtype=np.float32)
    coordinate_matrix = np.eye(4, dtype=np.float32).reshape(-1)

    def coordinate(at: int) -> Ribbon102Endpoint:
        return Ribbon102Endpoint(
            int(settings[at]),
            int(settings[at + 1]),
            int(settings[at + 2]) == 1,
            _i32(int(settings[at + 3])),
        )

    colours = np.zeros((segments + 1) * 2, dtype=np.uint32)
    step = f32(1.0 / segments)
    for side in range(2):
        colour = int(settings[17 if side == 0 else 28])
        alpha = (colour >> 24) & 255
        start = f32(f32(float(settings[3]) * alpha) * f32(1.0 / 255.0))
        delta = f32(
            f32(
                f32(alpha * f32(float(settings[4]) - float(settings[3])))
                * f32(1.0 / 255.0)
            )
            * step
        )
        value = start
        for index in range(segments + 1):
            colours[index * 2 + side] = (
                (colour & 0xFFFFFF) | (math.trunc(value) << 24)
            ) & 0xFFFFFFFF
            value = f32(f32(index * delta) + start)
    words = vertices.view(np.uint32)
    u = 0.0
    uv_step = f32(values[5] * step)
    for index in range(segments + 1):
        for side in range(2):
            at = (index * 2 + side) * 6
            words[at + 3] = vertex_colour(int(colours[index * 2 + side]))
            vertices[at + 4] = u
            vertices[at + 5] = float(side)
        u = f32(u + uv_step)
    return Ribbon102State(
        capacity=capacity,
        segments=segments,
        interpolation=interpolation,
        uv_length=values[5],
        distance_uv=int(settings[29]) != 0,
        camera_offset=values[6],
        edge_modes=(int(settings[11]), int(settings[22])),
        edge_amounts=(values[12], values[23]),
        offsets=(
            np.asarray(values[13:16], dtype=np.float32),
            np.asarray(values[24:27], dtype=np.float32),
        ),
        coordinates=(coordinate(7), coordinate(18)),
        coordinate_matrix=coordinate_matrix,
        histories=(
            np.zeros(capacity * 3, dtype=np.float32),
            np.zeros(capacity * 3, dtype=np.float32),
        ),
        sampled=(
            np.zeros((segments + 1) * 3, dtype=np.float32),
            np.zeros((segments + 1) * 3, dtype=np.float32),
        ),
        vertices=vertices,
        words=words,
        colours=colours,
        active=0,
        phase=0.0,
        time=0.0,
        control=0,
    )


def _edge_center_difference(state: Ribbon102State, index: int, component: int) -> float:
    at = index * 3 + component
    current = f32(float(state.sampled[0][at]) + float(state.sampled[1][at]))
    following = f32(float(state.sampled[0][at + 3]) + float(state.sampled[1][at + 3]))
    return f32(f32(current - following) * 0.5)


def _deform_ribbon102(state: Ribbon102State, camera: Any | None) -> None:
    if abs(state.camera_offset) > _EPSILON:
        if camera is None:
            _fail("Stage ribbon 102: camera unavailable")
        x = f32(float(camera[0]) - float(state.sampled[0][0]))
        y = f32(float(camera[1]) - float(state.sampled[0][1]))
        z = f32(float(camera[2]) - float(state.sampled[0][2]))
        square = f32(f32(f32(y * y) + f32(x * x)) + f32(z * z))
        if abs(square) >= _EPSILON and abs(f32(square - 1.0)) >= _EPSILON:
            inverse = f32(1.0 / f32(math.sqrt(square)))
            x, y, z = f32(x * inverse), f32(y * inverse), f32(z * inverse)
        offset = (
            f32(x * state.camera_offset),
            f32(y * state.camera_offset),
            f32(z * state.camera_offset),
        )
        for edge in state.sampled:
            for index in range(len(edge)):
                edge[index] = f32(edge[index] + offset[index % 3])
    if state.edge_modes[0] == 0 and state.edge_modes[1] == 0:
        return
    angle_step = math.trunc(f32(f32(180.0 / state.segments) * DEGREES_TO_ANGLE_CODE))
    steps = (
        f32(state.edge_amounts[0] / state.segments),
        f32(state.edge_amounts[1] / state.segments),
    )
    amounts = [steps[0], steps[1]]
    for index in range(1, state.segments + 1):
        at = index * 3
        x = f32(state.sampled[0][at] - state.sampled[1][at])
        y = f32(state.sampled[0][at + 1] - state.sampled[1][at + 1])
        z = f32(state.sampled[0][at + 2] - state.sampled[1][at + 2])
        for side in range(2):
            mode = state.edge_modes[side]
            if mode == 0:
                continue
            amount = amounts[side]
            if mode == 2:
                sine, _ = sin_cos_code(_i32(angle_step * index))
                amount = f32(f32(sine) * state.edge_amounts[side])
            else:
                amounts[side] = f32(amount + steps[side])
            if side == 1:
                amount = f32(-amount)
            edge = state.sampled[side]
            edge[at] = f32(edge[at] + f32(x * amount))
            edge[at + 1] = f32(edge[at + 1] + f32(y * amount))
            edge[at + 2] = f32(edge[at + 2] + f32(z * amount))


def _write_ribbon102_vertex(
    state: Ribbon102State,
    index: int,
    side: int,
    color: int,
    u: float,
    rect: Any,
    color_changed: bool,
    rect_changed: bool,
) -> None:
    at = (index * 2 + side) * 6
    state.vertices[at : at + 3] = state.sampled[side][index * 3 : index * 3 + 3]
    if color_changed:
        source = int(state.colours[index * 2 + side])
        packed = 0
        for shift in range(0, 32, 8):
            packed |= (
                math.trunc(((source >> shift) & 255) * ((color >> shift) & 255) / 255.0)
                << shift
            )
        state.words[at + 3] = vertex_colour(packed)
    if state.distance_uv or rect_changed:
        state.vertices[at + 4] = u
        state.vertices[at + 5] = rect[1 if side == 0 else 3]


def advance_ribbon102(
    state: Ribbon102State,
    endpoints: tuple[Any, Any],
    color: int,
    rect: Any,
    delta: float = 1.0,
    color_changed: bool = True,
    rect_changed: bool = True,
    camera: Any | None = None,
) -> None:
    time = f32(state.time + delta)
    if state.control == 0:
        state.active = 0
        for side in range(2):
            for index in range(state.capacity):
                state.histories[side][index * 3 : index * 3 + 3] = endpoints[side]
        state.control = 1
    sample = f32(time - math.floor(state.time)) >= 1.0 and state.control != 3
    state.time = time
    if sample:
        for side in range(2):
            history = state.histories[side]
            history[3:] = history[:-3].copy()
            if state.control == 1:
                history[:3] = endpoints[side]
        state.active = min(state.active + 1, state.capacity)
        if state.active >= 2:

            def center_difference(component: int) -> float:
                current = f32(
                    float(state.histories[0][component])
                    + float(state.histories[1][component])
                )
                previous = f32(
                    float(state.histories[0][component + 3])
                    + float(state.histories[1][component + 3])
                )
                return f32(f32(current - previous) * 0.5)

            x = center_difference(0)
            y = center_difference(1)
            z = center_difference(2)
            distance = f32(math.sqrt(f32(f32(f32(y * y) + f32(x * x)) + f32(z * z))))
            state.phase = f32(state.phase + f32(distance * f32(1.0 / state.uv_length)))
    if state.active < 2:
        return
    for side in range(2):
        sample_ribbon_history(
            state.histories[side],
            state.sampled[side],
            state.segments,
            state.active,
            state.interpolation,
        )
    _deform_ribbon102(state, camera)
    u = state.phase if state.distance_uv else float(rect[0])
    uv_step = f32(
        f32(f32(float(rect[2]) - float(rect[0])) / state.segments) * state.uv_length
    )
    for index in range(state.segments + 1):
        for side in range(2):
            _write_ribbon102_vertex(
                state,
                index,
                side,
                color,
                u,
                rect,
                color_changed,
                rect_changed,
            )
        if state.distance_uv and index < state.segments:
            x = _edge_center_difference(state, index, 0)
            y = _edge_center_difference(state, index, 1)
            z = _edge_center_difference(state, index, 2)
            length = f32(math.sqrt(f32(f32(f32(y * y) + f32(x * x)) + f32(z * z))))
            u = f32(u + f32(length * f32(-1.0 / state.uv_length)))
        else:
            u = f32(u + uv_step)


def _find_ribbon_target(start: Any | None, identifier: int) -> Any | None:
    if start is None:
        return None
    siblings = start.parent.children if start.parent is not None else [start]
    first_index = next(
        (index for index, candidate in enumerate(siblings) if candidate is start),
        None,
    )
    if first_index is None:
        return None
    for index in range(first_index, len(siblings)):
        node = siblings[index]
        if node.flags & 1:
            continue
        if node.record is not None and node.record.id == identifier:
            return node
        child = (
            _find_ribbon_target(node.children[0], identifier) if node.children else None
        )
        if child is not None:
            return child
    return None


def update_ribbon102_endpoints(
    node: Any,
    state: Ribbon102State,
    endpoints: tuple[np.ndarray, np.ndarray],
) -> None:
    matrix = state.coordinate_matrix
    for side in range(2):
        coordinate = state.coordinates[side]
        offset = state.offsets[side]
        target = None
        if coordinate.mode == 0:
            for row in range(3):
                endpoints[side][row] = f32(
                    float(offset[row]) + float(node.world[row + 12])
                )
            continue
        if coordinate.mode == 1:
            target = node.parent
        elif coordinate.mode == 2:
            target = _find_ribbon_target(node, coordinate.id)
        elif coordinate.mode == 3:
            if node.parent is None:
                continue
            target = _find_ribbon_target(node.parent, coordinate.id)
        elif coordinate.mode == 4:
            top = node
            while top.parent is not None:
                top = top.parent
            target = _find_ribbon_target(top, coordinate.id)
        if target is not None:
            matrix[:] = target.world
            if coordinate.joint >= 0 and target.record is not None:
                behavior = node.scene.options.nodes.get(target.record.type)
                joint = getattr(behavior, "joint", None)
                if joint is not None:
                    joint(target, matrix, coordinate.joint, -1)
        for row in range(3):
            translation = f32(
                f32(
                    f32(f32(matrix[row] * offset[0]) + f32(matrix[row + 4] * offset[1]))
                    + f32(matrix[row + 8] * offset[2])
                )
                + matrix[row + 12]
            )
            endpoints[side][row] = (
                f32(f32(float(offset[row]) + matrix[row + 12]) + node.world[row + 12])
                if coordinate.translation_only
                else f32(
                    f32(
                        f32(
                            f32(matrix[row + 4] * node.world[13])
                            + f32(matrix[row] * node.world[12])
                        )
                        + f32(matrix[row + 8] * node.world[14])
                    )
                    + translation
                )
            )


@dataclass(slots=True)
class StageRibbon102State:
    ribbon: Ribbon102State | None
    failure: str | None
    vertices: np.ndarray
    words: np.ndarray
    draw: StageSimpleDraw | None
    endpoints: tuple[np.ndarray, np.ndarray]


def set_ribbon102_control(node: Any, value: float) -> None:
    state = node.extension
    if isinstance(state, StageRibbon102State) and state.ribbon is not None:
        state.ribbon.control = math.trunc(value)


def _construct_ribbon102(node: Any) -> None:
    settings = node.record.settings
    color = nth_element(node, 101, 0)
    texture = nth_element(node, 300, 0)
    endpoints = (
        np.zeros(3, dtype=np.float32),
        np.zeros(3, dtype=np.float32),
    )
    try:
        if (
            settings is None
            or not isinstance(color, ColorElement)
            or not isinstance(texture, TextureElement)
            or texture.data is None
        ):
            _fail("missing settings or elements")
        textures = [
            element for element in node.elements if isinstance(element, TextureElement)
        ]
        if len(textures) > 3 or (
            len(textures) > 1 and any(item.textures == 0 for item in textures)
        ):
            _fail("ribbon texture slots must be dense and contain at most three images")
        words = tuple(node.scene.graph.u32(settings + index * 4) for index in range(30))
        ribbon = create_ribbon102(words)
        node.extension = StageRibbon102State(
            ribbon=ribbon,
            failure=None,
            vertices=ribbon.vertices,
            words=ribbon.words,
            draw=stage_simple_draw(
                node,
                (ribbon.segments + 1) * 2,
                True,
                4,
                0 if texture.textures == 0 else len(textures),
            ),
            endpoints=endpoints,
        )
    except StageRuntimeRangeError as error:
        if not getattr(node.scene.options, "skip_unregistered", False):
            raise
        message = str(error)
        node.scene.missing.add(f"node {RIBBON_102_TYPE}: {message}")
        empty = np.zeros(0, dtype=np.float32)
        node.extension = StageRibbon102State(
            ribbon=None,
            failure=message,
            vertices=empty,
            words=empty.view(np.uint32),
            draw=None,
            endpoints=endpoints,
        )


def _update_ribbon102(node: Any) -> None:
    state = node.extension
    assert isinstance(state, StageRibbon102State)
    compute_world(node)
    apply_motions(node)
    ribbon = state.ribbon
    if ribbon is None or state.failure is not None:
        return
    if ribbon.control == 0 or (
        ribbon.control == 1
        and f32(f32(ribbon.time + node.delta) - math.floor(ribbon.time)) >= 1.0
    ):
        update_ribbon102_endpoints(node, ribbon, state.endpoints)
    colour = nth_element(node, 101, 0)
    texture = nth_element(node, 300, 0)
    assert isinstance(colour, ColorElement)
    assert isinstance(texture, TextureElement)
    camera = (
        scene_camera(node.scene)["eye"]
        if abs(ribbon.camera_offset) > _EPSILON
        else None
    )
    advance_ribbon102(
        ribbon,
        state.endpoints,
        colour.color,
        texture.rect,
        node.delta,
        colour.changed,
        texture.rect_changed,
        camera,
    )
    if ribbon.active >= 2 and not ribbon.distance_uv:
        texture.rect_changed = False


@dataclass(slots=True)
class Ribbon102Node:
    type: int = RIBBON_102_TYPE

    def construct(self, node: Any) -> None:
        _construct_ribbon102(node)

    def update(self, node: Any) -> None:
        _update_ribbon102(node)

    def set_control(self, node: Any, value: float) -> None:
        set_ribbon102_control(node, value)


ribbon102_node = Ribbon102Node()


def stage_ribbon102(node: Any) -> StageRibbon102State | None:
    if (
        node.record is None
        or node.record.type != RIBBON_102_TYPE
        or not isinstance(node.extension, StageRibbon102State)
    ):
        return None
    state = node.extension
    return state if state.ribbon is not None and state.ribbon.active >= 2 else None


def stage_ribbon102_live(node: Any) -> bool:
    state = stage_ribbon102(node)
    return state is not None and state.failure is None and stage_node_drawable(node)


__all__ = [
    "RIBBON_102_TYPE",
    "RIBBON_TYPE",
    "Ribbon102Endpoint",
    "Ribbon102Node",
    "Ribbon102State",
    "RibbonNode",
    "RibbonState",
    "StageRibbon102State",
    "StageRibbonState",
    "advance_ribbon",
    "advance_ribbon102",
    "create_ribbon",
    "create_ribbon102",
    "ribbon102_node",
    "ribbon_node",
    "sample_ribbon_history",
    "set_ribbon102_control",
    "set_ribbon_control",
    "stage_ribbon",
    "stage_ribbon102",
    "stage_ribbon102_live",
    "stage_ribbon_live",
    "update_ribbon102_endpoints",
]
