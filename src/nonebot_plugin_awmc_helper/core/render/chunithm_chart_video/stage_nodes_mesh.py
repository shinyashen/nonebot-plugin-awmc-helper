"""Stage 3D primitive、程序化 solid 与 strip mesh 的纯求值。"""

from __future__ import annotations

import math
import struct
from typing import Any
from dataclasses import dataclass

import numpy as np

from .stage_runtime import (
    StageRuntimeRangeError,
    apply_motions,
    compute_world,
    stage_node_drawable,
)
from .stage_elements import (
    ColorElement,
    TextureElement,
    MaterialElement,
    nth_element,
)
from .effects_program import (
    SimpleMaterial,
    TextureBinding,
    _plain_material,
    element_sampler,
    draw_source_flags,
    _apply_simple_material,
)
from .stage_camera_math import DEGREES_TO_ANGLE_CODE, sin_cos_code
from .stage_motion_math import f32
from .stage_nodes_basic import vertex_colour
from .stage_scene_camera import coordinate_camera

PRIMITIVE_3D_TYPE = 100
SOLID_TYPE = 106
MULTI_PRIMITIVE_TYPE = 204
BLANK_TEXTURE = -1
_COLOR_ELEMENT = 101
_TEXTURE_ELEMENT = 300
_GEOMETRY_ELEMENT = 102
_MATERIAL_ELEMENT = 6003002
_VERTICES = 6
_FLOATS = 6
_EPSILON = f32(0.0000001)
_CORNERS = (
    (-1, 1, 0, 0),
    (-1, -1, 0, 1),
    (1, 1, 1, 0),
    (1, 1, 1, 0),
    (-1, -1, 0, 1),
    (1, -1, 1, 1),
)
_SINGLE_TEXTURE_LAYOUT = 4


def _float_of(word: int) -> float:
    return struct.unpack("<f", struct.pack("<I", word & 0xFFFFFFFF))[0]


def _divide_f32(numerator: float, denominator: float) -> float:
    """按 JavaScript 数值语义处理零分母，再落到 float32。"""
    if denominator == 0.0:
        if numerator == 0.0 or math.isnan(numerator):
            return math.nan
        sign = math.copysign(1.0, numerator) * math.copysign(1.0, denominator)
        return math.copysign(math.inf, sign)
    return f32(numerator / denominator)


@dataclass(frozen=True, slots=True)
class StageSimpleDraw:
    material: SimpleMaterial
    layout: int
    strip: bool
    vertex_count: int
    sort_distance_offset: int


@dataclass(slots=True)
class StagePrimitive3d:
    failure: str | None
    vertices: np.ndarray
    words: np.ndarray
    draw: StageSimpleDraw | None = None
    normal_vertices: np.ndarray | None = None
    normal_words: np.ndarray | None = None
    holder_colour: int = 0xFFFFFFFF
    count: int = 0
    source: np.ndarray | None = None
    source_uv: np.ndarray | None = None
    planar: bool = False
    last_colour: int = 0


@dataclass(frozen=True, slots=True)
class StageMeshPacket:
    kind: int
    vertices: np.ndarray
    words: np.ndarray
    draw: StageSimpleDraw | None
    bindings: tuple[TextureBinding, ...]
    normal_vertices: np.ndarray | None = None
    normal_words: np.ndarray | None = None
    holder_colour: int = 0xFFFFFFFF


def stage_simple_material(
    node: Any,
    material: SimpleMaterial,
    layout: int,
    texture_count: int,
) -> SimpleMaterial:
    for element in node.elements:
        if element is None or element.type != _MATERIAL_ELEMENT:
            continue
        if not isinstance(element, MaterialElement):
            continue
        if element.data is None:
            raise StageRuntimeRangeError("Stage material element without settings")
        settings = tuple(
            node.scene.graph.u32(element.data + index * 4) for index in range(12)
        )
        material = _apply_simple_material(
            material,
            settings,
            tuple(float(value) for value in element.values),
            layout,
            texture_count,
        )
    return material


def stage_simple_draw(
    node: Any,
    vertex_count: int,
    strip: bool,
    layout: int = _SINGLE_TEXTURE_LAYOUT,
    texture_count: int | None = None,
) -> StageSimpleDraw:
    graph = node.scene.graph
    record = node.record
    texture_blends: list[int | None] = []
    for element in record.elements:
        if element.type != _TEXTURE_ELEMENT:
            continue
        data = graph.pointer(element.offset + 0x14)
        texture_blends.append(None if data is None else graph.u32(data + 8))
    flags = draw_source_flags(
        graph.i32(record.offset + 12),
        record.flags,
        tuple(texture_blends),
    )
    texture = nth_element(node, _TEXTURE_ELEMENT, 0)
    if not isinstance(texture, TextureElement):
        raise StageRuntimeRangeError("Stage primitive: missing texture element")
    count = (
        texture_count
        if texture_count is not None
        else 0
        if texture.textures == 0
        else 1
    )
    return StageSimpleDraw(
        material=_plain_material(
            flags,
            record.priority,
            record.draw_coordinate_mode,
            layout,
            count,
        ),
        layout=layout,
        strip=strip,
        vertex_count=vertex_count,
        sort_distance_offset=-record.priority,
    )


def stage_texture_binding(node: Any, index: int = 0) -> TextureBinding | None:
    texture = nth_element(node, _TEXTURE_ELEMENT, index)
    if not isinstance(texture, TextureElement) or texture.data is None:
        return None
    graph = node.scene.graph
    words = tuple(graph.u32(texture.data + offset * 4) for offset in range(13))
    if texture.textures == 0:
        return TextureBinding(
            texture.record.offset,
            0,
            BLANK_TEXTURE,
            0,
            words,
            element_sampler(words),
        )
    references = graph.pointer(texture.record.offset + 8)
    if references is None or texture.texture >= texture.textures:
        return None
    return TextureBinding(
        texture.record.offset,
        texture.texture,
        graph.u32(references + texture.texture * 8),
        graph.u32(references + texture.texture * 8 + 4),
        words,
        element_sampler(words),
    )


def _refuse(node: Any, state: StagePrimitive3d, reason: str) -> StagePrimitive3d:
    state.failure = reason
    node.scene.missing.add(f"node {PRIMITIVE_3D_TYPE}: {reason}")
    return state


def _publish_colour(state: StagePrimitive3d, colour: int) -> None:
    packed = vertex_colour(colour)
    for index in range(len(state.vertices) // _FLOATS):
        state.words[index * _FLOATS + 3] = packed


def _publish_uvs(state: StagePrimitive3d, texture: TextureElement) -> None:
    rect = texture.rect
    for index in range(len(state.vertices) // _FLOATS):
        corner = _CORNERS[index % _VERTICES]
        state.vertices[index * _FLOATS + 4] = rect[0] if corner[2] == 0 else rect[2]
        state.vertices[index * _FLOATS + 5] = rect[1] if corner[3] == 0 else rect[3]


def _publish_normal_uvs(state: StagePrimitive3d, rect: Any) -> None:
    assert state.normal_vertices is not None
    for index in range(len(state.normal_vertices) // 9):
        corner = _CORNERS[index % _VERTICES]
        state.normal_vertices[index * 9 + 7] = rect[0] if corner[2] == 0 else rect[2]
        state.normal_vertices[index * 9 + 8] = rect[1] if corner[3] == 0 else rect[3]


def _construct_primitive3d(node: Any) -> None:
    graph = node.scene.graph
    settings = node.record.settings
    colour = nth_element(node, _COLOR_ELEMENT, 0)
    texture = nth_element(node, _TEXTURE_ELEMENT, 0)
    primitive_count = 0 if settings is None else graph.u32(settings + 12)
    vertex_count = primitive_count * _VERTICES
    vertices = np.zeros(vertex_count * _FLOATS, dtype=np.float32)
    state = StagePrimitive3d(
        failure=None,
        vertices=vertices,
        words=vertices.view(np.uint32),
    )
    node.extension = state
    if (
        settings is None
        or not isinstance(colour, ColorElement)
        or not isinstance(texture, TextureElement)
    ):
        state.failure = "missing settings or element"
        return
    words = tuple(graph.u32(settings + index * 4) for index in range(13))
    if nth_element(node, _TEXTURE_ELEMENT, 1) is not None:
        _refuse(node, state, "second texture element")
        return
    if words[0] > 4:
        _refuse(node, state, f"placement mode {words[0]}")
        return
    if primitive_count == 0:
        _refuse(node, state, "0 primitives")
        return
    width = _float_of(words[4])
    width_minimum = _float_of(words[5])
    height = _float_of(words[6])
    height_minimum = _float_of(words[7])
    aspect = _divide_f32(height, width) if words[8] != 0 else 1.0
    angle_first = graph.i32(settings + 40)
    angle_last = graph.i32(settings + 36)
    for primitive in range(primitive_count):
        radius = node.scene.random.float_range(_float_of(words[2]), _float_of(words[1]))
        if words[0] <= 1:
            centre = [
                f32(node.scene.random.float_range(0.0, 2.0) - 1.0) for _ in range(3)
            ]
            squared = f32(
                f32(f32(centre[0] * centre[0]) + f32(centre[1] * centre[1]))
                + f32(centre[2] * centre[2])
            )
            if abs(squared) >= _EPSILON and abs(f32(squared - 1.0)) >= _EPSILON:
                inverse = f32(1.0 / f32(math.sqrt(squared)))
                centre = [f32(value * inverse) for value in centre]
            centre = [f32(value * radius) for value in centre]
            if words[0] == 1:
                centre[1] = abs(centre[1])
        else:
            sine, cosine = sin_cos_code(node.scene.random.int_below(65534))
            sin_value = f32(sine * radius)
            cos_value = f32(cosine * radius)
            centre = (
                [cos_value, sin_value, 0.0]
                if words[0] == 2
                else [0.0, cos_value, sin_value]
                if words[0] == 3
                else [sin_value, 0.0, cos_value]
            )
        half_width = f32(
            (
                node.scene.random.float_range(width_minimum, width)
                if width_minimum >= 0.0
                else width
            )
            * 0.5
        )
        half_height = (
            f32(half_width * aspect)
            if words[8] != 0
            else f32(
                (
                    node.scene.random.float_range(height, height_minimum)
                    if height_minimum >= 0.0
                    else height
                )
                * 0.5
            )
        )
        angle = (
            angle_first
            if angle_first == angle_last
            else angle_first
            + node.scene.random.int_below(abs(angle_last - angle_first))
        )
        horizontal = half_width
        vertical = half_height
        opposite_horizontal = half_width
        opposite_vertical = half_height
        if angle != 0:
            sine, cosine = sin_cos_code(angle)
            horizontal = f32(f32(cosine * half_width) + f32(sine * half_height))
            vertical = f32(f32(cosine * half_height) - f32(sine * half_width))
            opposite_horizontal = f32(
                f32(cosine * half_width) - f32(sine * half_height)
            )
            opposite_vertical = f32(f32(sine * half_width) + f32(cosine * half_height))
        corners = (
            [(f32(x * half_width), f32(y * half_height)) for x, y, _, _ in _CORNERS]
            if angle == 0
            else [
                (-horizontal, vertical),
                (-opposite_horizontal, -opposite_vertical),
                (opposite_horizontal, opposite_vertical),
                (opposite_horizontal, opposite_vertical),
                (-opposite_horizontal, -opposite_vertical),
                (horizontal, -vertical),
            ]
        )
        for vertex in range(_VERTICES):
            at = (primitive * _VERTICES + vertex) * _FLOATS
            vertices[at] = f32(centre[0] + corners[vertex][0])
            vertices[at + 1] = f32(centre[1] + corners[vertex][1])
            vertices[at + 2] = centre[2]
    if words[12] not in {0, 1}:
        _refuse(node, state, f"layout kind {words[12]}")
        return
    if words[12] == 1:
        normal_vertices = np.zeros(vertex_count * 9, dtype=np.float32)
        state.draw = stage_simple_draw(node, vertex_count, False, 10)
        state.normal_vertices = normal_vertices
        state.normal_words = normal_vertices.view(np.uint32)
        state.holder_colour = 0xFFFFFFFF
        for index in range(vertex_count):
            normal_vertices[index * 9 : index * 9 + 3] = vertices[
                index * _FLOATS : index * _FLOATS + 3
            ]
            normal_vertices[index * 9 + 5] = 1.0
            state.normal_words[index * 9 + 6] = 0xFFFFFFFF
        _publish_normal_uvs(state, (0.0, 0.0, 1.0, 1.0))
        node.scene.missing.add(
            f"node {PRIMITIVE_3D_TYPE}: normal layout light environment"
        )
        return
    state.draw = stage_simple_draw(node, vertex_count, False)
    _publish_colour(state, colour.color)
    _publish_uvs(state, texture)


def _update_primitive3d(node: Any) -> None:
    state = node.extension
    assert isinstance(state, StagePrimitive3d)
    normal = state.normal_vertices is not None
    if state.failure is not None and not normal:
        return
    compute_world(node)
    apply_motions(node)
    distance = node.scene.graph.f32(node.record.settings + 44)
    if abs(distance) > _EPSILON:
        eye = coordinate_camera(node.scene)["eye"]
        x, y, z = float(eye[0]), float(eye[1]), float(eye[2])
        squared = f32(f32(f32(y * y) + f32(x * x)) + f32(z * z))
        if abs(squared) >= _EPSILON and abs(f32(squared - 1.0)) >= _EPSILON:
            inverse = f32(1.0 / f32(math.sqrt(squared)))
            x, y, z = f32(x * inverse), f32(y * inverse), f32(z * inverse)
        x, y, z = f32(x * distance), f32(y * distance), f32(z * distance)
        world = node.world
        for row in range(3):
            world[12 + row] = f32(
                f32(f32(world[4 + row] * y) + f32(world[row] * x))
                + f32(world[8 + row] * z)
                + world[12 + row]
            )
        world[15] = 1.0
    colour = nth_element(node, _COLOR_ELEMENT, 0)
    assert isinstance(colour, ColorElement)
    if colour.changed:
        if normal:
            state.holder_colour = vertex_colour(colour.color)
        else:
            _publish_colour(state, colour.color)
        colour.changed = False
    texture = nth_element(node, _TEXTURE_ELEMENT, 0)
    assert isinstance(texture, TextureElement)
    if texture.rect_changed:
        if normal:
            _publish_normal_uvs(state, texture.rect)
        else:
            _publish_uvs(state, texture)
        texture.rect_changed = False


@dataclass(slots=True)
class Primitive3dNode:
    type: int = PRIMITIVE_3D_TYPE

    def construct(self, node: Any) -> None:
        _construct_primitive3d(node)

    def update(self, node: Any) -> None:
        _update_primitive3d(node)


primitive3d_node = Primitive3dNode()


def _sin_code(code: int) -> float:
    return f32(sin_cos_code(code)[0])


def _cos_code(code: int) -> float:
    return f32(sin_cos_code(code)[1])


def _sphere_vertices(radius: float, stacks: int, slices: int) -> np.ndarray:
    per_slice = 2 * stacks
    output = np.zeros(slices * per_slice * _FLOATS, dtype=np.float32)
    u_step = f32(1.0 / slices)
    longitude_step = math.trunc(f32(f32(u_step * 360.0) * DEGREES_TO_ANGLE_CODE))
    v_step = f32(1.0 / stacks)
    latitude_step = math.trunc(f32(f32(v_step * 180.0) * DEGREES_TO_ANGLE_CODE))

    def put(
        index: int,
        x: float,
        y: float,
        z: float,
        u: float,
        v: float,
    ) -> None:
        at = index * _FLOATS
        output[at] = x
        output[at + 1] = y
        output[at + 2] = z
        output[at + 4] = u
        output[at + 5] = v

    longitude = 0
    u_base = 0.0
    up = True
    for slice_index in range(slices):
        first = slice_index * per_slice
        last = first + per_slice - 1
        u_centre = f32(f32(u_step * 0.5) + u_base)
        if up:
            put(first, 0.0, radius, 0.0, u_centre, 0.0)
            angle = 0
            v = 0.0
            for at in range(first + 1, last, 2):
                angle += latitude_step
                ring = f32(_sin_code(angle) * radius)
                y = f32(_cos_code(angle) * radius)
                v = f32(v + v_step)
                put(
                    at,
                    f32(_sin_code(longitude) * ring),
                    y,
                    f32(_cos_code(longitude) * ring),
                    u_base,
                    v,
                )
                put(
                    at + 1,
                    f32(_sin_code(longitude + longitude_step) * ring),
                    y,
                    f32(_cos_code(longitude + longitude_step) * ring),
                    f32(u_base + u_step),
                    v,
                )
            put(last, 0.0, -radius, 0.0, u_centre, 1.0)
        else:
            put(first, 0.0, -radius, 0.0, u_centre, 1.0)
            angle = 0x10000
            v = 1.0
            for at in range(first + 1, last, 2):
                angle -= latitude_step
                ring = -f32(_sin_code(angle) * radius)
                y = -f32(_cos_code(angle) * radius)
                v = f32(v - v_step)
                put(
                    at,
                    f32(_sin_code(longitude + longitude_step) * ring),
                    y,
                    f32(_cos_code(longitude + longitude_step) * ring),
                    f32(u_base + u_step),
                    v,
                )
                put(
                    at + 1,
                    f32(_sin_code(longitude) * ring),
                    y,
                    f32(_cos_code(longitude) * ring),
                    u_base,
                    v,
                )
            put(last, 0.0, radius, 0.0, u_centre, 0.0)
        up = not up
        longitude += longitude_step
        u_base = f32(u_base + u_step)
    return output


def _ring_vertices(
    inner: float, outer: float, segments: int, repeats: float
) -> np.ndarray:
    output = np.zeros(segments * 6 * _FLOATS, dtype=np.float32)
    angle_step = math.trunc(
        f32(f32(f32(1.0 / segments) * 360.0) * DEGREES_TO_ANGLE_CODE)
    )
    uv_step = f32(repeats * f32(1.0 / segments))

    def point(index: int, radius: float, angle: int) -> None:
        output[index * _FLOATS] = f32(_sin_code(angle) * radius)
        output[index * _FLOATS + 2] = f32(_cos_code(angle) * radius)

    for index in range(segments):
        first = index * 6
        if index == 0:
            point(first, inner, 0)
            point(first + 1, outer, 0)
        else:
            output[first * _FLOATS : (first + 2) * _FLOATS] = output[
                (first - 2) * _FLOATS : first * _FLOATS
            ]
        if index == segments - 1:
            output[(first + 4) * _FLOATS : (first + 6) * _FLOATS] = output[
                0 : 2 * _FLOATS
            ]
        else:
            point(first + 4, inner, angle_step * (index + 1))
            point(first + 5, outer, angle_step * (index + 1))
        for side in range(2):
            start = (first + side) * _FLOATS
            middle = (first + 2 + side) * _FLOATS
            end = (first + 4 + side) * _FLOATS
            output[middle] = f32(f32(output[start] + output[end]) * 0.5)
            output[middle + 2] = f32(f32(output[start + 2] + output[end + 2]) * 0.5)
        for pair in range(3):
            u = f32(f32(index + pair * 0.5) * uv_step)
            for side in range(2):
                at = (first + pair * 2 + side) * _FLOATS
                output[at + 4] = u
                output[at + 5] = float(side)
    return output


def _update_ring_uvs(
    state: StagePrimitive3d, repeats: float, texture: TextureElement
) -> None:
    segments = len(state.vertices) // (6 * _FLOATS)
    rect = texture.rect
    step = f32(f32(math.trunc(repeats) * f32(rect[2] - rect[0])) / segments)
    half_step = f32(step * 0.5)
    for index in range(segments):
        start = f32(f32(index * step) + rect[0])
        end = f32(f32((index + 1) * step) + rect[0])
        for pair in range(3):
            u = start if pair == 0 else f32(start + half_step) if pair == 1 else end
            for side in range(2):
                at = (index * 6 + pair * 2 + side) * _FLOATS
                state.vertices[at + 4] = u
                state.vertices[at + 5] = rect[1 if side == 0 else 3]
    texture.rect_changed = False


def _cylinder_vertices(radius: float, height: float, segments: int) -> np.ndarray:
    output = np.zeros(segments * 6 * _FLOATS, dtype=np.float32)
    half_height = f32(height * 0.5)
    step = f32(1.0 / segments)
    angle_step = math.trunc(f32(f32(step * 360.0) * DEGREES_TO_ANGLE_CODE))
    x, z, u = 0.0, radius, 0.0
    layout = (
        (0, False, False),
        (1, False, True),
        (2, True, False),
        (3, True, False),
        (4, False, True),
        (5, True, True),
    )
    for index in range(segments):
        next_x = (
            0.0
            if index == segments - 1
            else f32(_sin_code(angle_step * (index + 1)) * radius)
        )
        next_z = (
            radius
            if index == segments - 1
            else f32(_cos_code(angle_step * (index + 1)) * radius)
        )
        next_u = 1.0 if index == segments - 1 else f32(u + step)
        for corner, is_next, bottom in layout:
            at = (index * 6 + corner) * _FLOATS
            output[at] = next_x if is_next else x
            output[at + 1] = -half_height if bottom else half_height
            output[at + 2] = next_z if is_next else z
            output[at + 4] = next_u if is_next else u
            output[at + 5] = 1.0 if bottom else 0.5
        x, z, u = next_x, next_z, f32(u + step)
    return output


def _box_vertices(width: float, height: float, depth: float) -> np.ndarray:
    x, y, z = f32(width * 0.5), f32(height * 0.5), f32(depth * 0.5)
    faces = (
        ((-x, y, -z), (-x, y, z), (x, y, -z), (x, y, z)),
        ((-x, y, z), (-x, -y, z), (x, y, z), (x, -y, z)),
        ((-x, -y, z), (-x, -y, -z), (x, -y, z), (x, -y, -z)),
        ((-x, y, -z), (-x, -y, -z), (-x, y, z), (-x, -y, z)),
        ((x, y, -z), (x, -y, -z), (-x, y, -z), (-x, -y, -z)),
        ((x, y, z), (x, -y, z), (x, y, -z), (x, -y, -z)),
    )
    corners = (0, 1, 2, 2, 1, 3)
    uvs = ((0.0, 0.0), (0.0, 1.0), (1.0, 0.0), (1.0, 1.0))
    output = np.zeros(36 * _FLOATS, dtype=np.float32)
    for face_index, face in enumerate(faces):
        for vertex, corner in enumerate(corners):
            at = (face_index * 6 + vertex) * _FLOATS
            output[at : at + 3] = face[corner]
            output[at + 4 : at + 6] = uvs[corner]
    return output


def _update_box_uvs(state: StagePrimitive3d, texture: TextureElement) -> None:
    rect = texture.rect
    for vertex in range(24):
        corner = vertex % 4
        at = vertex * _FLOATS
        state.vertices[at + 4] = rect[0] if corner < 2 else rect[2]
        state.vertices[at + 5] = rect[3] if corner in {1, 2} else rect[1]
    texture.rect_changed = False


def _update_cylinder_uvs(state: StagePrimitive3d, texture: TextureElement) -> None:
    segments = len(state.vertices) // (6 * _FLOATS)
    rect = texture.rect
    step = f32(f32(rect[2] - rect[0]) / segments)
    layout = (
        (0, False, False),
        (1, False, True),
        (2, True, False),
        (3, True, False),
        (4, False, True),
        (5, True, True),
    )
    for index in range(segments):
        left = f32(f32(index * step) + rect[0])
        right = (
            rect[2] if index == segments - 1 else f32(f32((index + 1) * step) + rect[0])
        )
        for corner, is_next, bottom in layout:
            at = (index * 6 + corner) * _FLOATS
            state.vertices[at + 4] = right if is_next else left
            state.vertices[at + 5] = rect[3] if bottom else f32(rect[1] + 0.5)
    texture.rect_changed = False


def _refuse_solid(node: Any, state: StagePrimitive3d, reason: str) -> None:
    state.failure = reason
    node.scene.missing.add(f"node {SOLID_TYPE}: {reason}")


def _construct_solid(node: Any) -> None:
    graph = node.scene.graph
    settings = node.record.settings
    colour = nth_element(node, _COLOR_ELEMENT, 0)
    texture = nth_element(node, _TEXTURE_ELEMENT, 0)
    vertices = np.zeros(0, dtype=np.float32)
    state = StagePrimitive3d(
        failure=None,
        vertices=vertices,
        words=vertices.view(np.uint32),
    )
    node.extension = state
    if (
        settings is None
        or not isinstance(colour, ColorElement)
        or not isinstance(texture, TextureElement)
    ):
        state.failure = "missing settings or element"
        return
    words = tuple(graph.u32(settings + index * 4) for index in range(13))
    if words[0] != 5:
        _refuse_solid(node, state, f"vertex form {words[0]}")
        return
    kind = words[1]
    if kind == 0:
        stacks = math.trunc(_float_of(words[3]))
        slices = math.trunc(_float_of(words[4]))
        if stacks < 1 or slices < 1:
            _refuse_solid(node, state, "solid without divisions")
            return
        vertices = _sphere_vertices(_float_of(words[2]), stacks, slices)
    elif kind == 1:
        if words[9] != 0:
            _refuse_solid(node, state, f"box texture mode {words[9]}")
            return
        if nth_element(node, _TEXTURE_ELEMENT, 1) is not None:
            _refuse_solid(node, state, "box second texture element")
            return
        vertices = _box_vertices(
            _float_of(words[2]), _float_of(words[3]), _float_of(words[4])
        )
    elif kind == 4:
        if words[9] != 1:
            _refuse_solid(node, state, f"ring texture mode {words[9]}")
            return
        if nth_element(node, _TEXTURE_ELEMENT, 1) is not None:
            _refuse_solid(node, state, "ring second texture element")
            return
        inner, outer = _float_of(words[2]), _float_of(words[3])
        segments = math.trunc(_float_of(words[4]))
        if segments < 1 or outer < _EPSILON or inner >= outer:
            _refuse_solid(node, state, "invalid ring dimensions")
            return
        vertices = _ring_vertices(inner, outer, segments, _float_of(words[5]))
    elif kind == 3:
        if (
            words[7] != 255
            or words[8] != 255
            or words[9] != 2
            or words[11] != 0
            or words[12] != 0
        ):
            _refuse_solid(node, state, "cylinder settings")
            return
        if nth_element(node, _TEXTURE_ELEMENT, 1) is not None:
            _refuse_solid(node, state, "cylinder second texture element")
            return
        segments = math.trunc(_float_of(words[4]))
        if segments < 1:
            _refuse_solid(node, state, "solid without divisions")
            return
        vertices = _cylinder_vertices(
            _float_of(words[2]), _float_of(words[3]), segments
        )
    else:
        _refuse_solid(node, state, f"solid kind {kind}")
        return
    state.vertices = vertices
    state.words = vertices.view(np.uint32)
    state.draw = stage_simple_draw(node, len(vertices) // _FLOATS, kind not in {3, 1})
    _publish_colour(state, 0xFFFFFFFF if kind == 1 else colour.color)


def _update_solid(node: Any) -> None:
    state = node.extension
    assert isinstance(state, StagePrimitive3d)
    if state.failure:
        return
    compute_world(node)
    apply_motions(node)
    colour = nth_element(node, _COLOR_ELEMENT, 0)
    assert isinstance(colour, ColorElement)
    if colour.changed:
        _publish_colour(state, colour.color)
        colour.changed = False
    texture = nth_element(node, _TEXTURE_ELEMENT, 0)
    assert isinstance(texture, TextureElement)
    settings = node.record.settings
    if texture.rect_changed:
        kind = node.scene.graph.u32(settings + 4)
        if kind == 1:
            _update_box_uvs(state, texture)
        elif kind == 4:
            _update_ring_uvs(
                state,
                node.scene.graph.f32(settings + 20),
                texture,
            )
        elif kind == 3:
            _update_cylinder_uvs(state, texture)


@dataclass(slots=True)
class SolidNode:
    type: int = SOLID_TYPE

    def construct(self, node: Any) -> None:
        _construct_solid(node)

    def update(self, node: Any) -> None:
        _update_solid(node)


solid_node = SolidNode()


def _multiply_colours(original: int, colour: int) -> int:
    output = 0
    for shift in range(0, 32, 8):
        output |= (
            math.trunc(((original >> shift) & 255) * ((colour >> shift) & 255) / 255.0)
            << shift
        )
    return output & 0xFFFFFFFF


def _publish_strip_colour(state: StagePrimitive3d, colour: int) -> None:
    assert state.source is not None
    for index in range(state.count):
        argb = _multiply_colours(int(state.source[index]), colour)
        state.words[index * _FLOATS + 3] = vertex_colour(argb)


def _construct_strip(node: Any) -> None:
    graph = node.scene.graph
    record = node.record
    settings = record.settings
    geometry = next(
        (element for element in record.elements if element.type == _GEOMETRY_ELEMENT),
        None,
    )
    colour = nth_element(node, _COLOR_ELEMENT, 0)
    texture = nth_element(node, _TEXTURE_ELEMENT, 0)
    empty = np.zeros(0, dtype=np.float32)
    state = StagePrimitive3d(
        failure=None,
        vertices=empty,
        words=empty.view(np.uint32),
        source=np.zeros(0, dtype=np.uint32),
        source_uv=np.zeros(0, dtype=np.float32),
    )
    node.extension = state
    data = None if geometry is None else graph.pointer(geometry.offset + 0x14)
    if (
        settings is None
        or geometry is None
        or data is None
        or not isinstance(colour, ColorElement)
        or not isinstance(texture, TextureElement)
    ):
        state.failure = "missing settings or element"
        return
    words = tuple(graph.u32(settings + index * 4) for index in range(7))
    if words[0] != 0:
        _refuse_strip(node, state, f"strip mode {words[0]}")
        return
    if words[1] != 0:
        _refuse_strip(node, state, "strip vertex count override")
        return
    if nth_element(node, _TEXTURE_ELEMENT, 1) is not None:
        _refuse_strip(node, state, "second texture element")
        return
    count = graph.u32(data)
    head = graph.pointer(data + 4)
    if count < 3 or head is None:
        _refuse_strip(node, state, f"strip of {count} vertices")
        return
    vertices = np.zeros(count * _FLOATS, dtype=np.float32)
    source = np.zeros(count, dtype=np.uint32)
    source_uv = np.zeros(count * 2, dtype=np.float32)
    for index in range(count):
        at = head + index * 24
        source_uv[index * 2] = graph.f32(at)
        source_uv[index * 2 + 1] = graph.f32(at + 4)
        source[index] = graph.u32(at + 8)
        vertices[index * _FLOATS] = graph.f32(at + 12)
        vertices[index * _FLOATS + 1] = graph.f32(at + 16)
        vertices[index * _FLOATS + 2] = graph.f32(at + 20)
    state.vertices = vertices
    state.words = vertices.view(np.uint32)
    state.draw = stage_simple_draw(node, count, True)
    state.count = count
    state.source = source
    state.source_uv = source_uv
    state.planar = words[2] != 0
    if state.planar:
        bounds = [math.inf, math.inf, -math.inf, -math.inf]
        for index in range(count):
            x = vertices[index * _FLOATS]
            y = vertices[index * _FLOATS + 1]
            bounds[0] = min(bounds[0], x)
            bounds[1] = min(bounds[1], y)
            bounds[2] = max(bounds[2], x)
            bounds[3] = max(bounds[3], y)
        span_x = abs(f32(bounds[2] - bounds[0]))
        span_y = abs(f32(bounds[3] - bounds[1]))
        u0, v0 = _float_of(words[3]), _float_of(words[4])
        u1, v1 = _float_of(words[5]), _float_of(words[6])
        for index in range(count):
            vertices[index * _FLOATS + 4] = f32(
                f32(
                    _divide_f32(
                        f32(vertices[index * _FLOATS] - bounds[0]),
                        span_x,
                    )
                    * f32(u1 - u0)
                )
                + u0
            )
            vertices[index * _FLOATS + 5] = f32(
                f32(
                    f32(
                        1.0
                        - _divide_f32(
                            f32(vertices[index * _FLOATS + 1] - bounds[1]),
                            span_y,
                        )
                    )
                    * f32(v1 - v0)
                )
                + v0
            )
    else:
        for index in range(count):
            vertices[index * _FLOATS + 4] = source_uv[index * 2]
            vertices[index * _FLOATS + 5] = source_uv[index * 2 + 1]
    for index in range(count):
        state.words[index * _FLOATS + 3] = vertex_colour(int(source[index]))


def _refuse_strip(node: Any, state: StagePrimitive3d, reason: str) -> None:
    state.failure = reason
    node.scene.missing.add(f"node {MULTI_PRIMITIVE_TYPE}: {reason}")


def _update_strip(node: Any) -> None:
    state = node.extension
    assert isinstance(state, StagePrimitive3d)
    if state.failure:
        return
    compute_world(node)
    apply_motions(node)
    colour = nth_element(node, _COLOR_ELEMENT, 0)
    texture = nth_element(node, _TEXTURE_ELEMENT, 0)
    assert isinstance(colour, ColorElement)
    assert isinstance(texture, TextureElement)
    assert state.source_uv is not None
    if not state.planar:
        for index in range(state.count):
            state.vertices[index * _FLOATS + 4] = f32(
                state.source_uv[index * 2] + texture.rect[0]
            )
            state.vertices[index * _FLOATS + 5] = f32(
                state.source_uv[index * 2 + 1] + texture.rect[1]
            )
    if state.last_colour != colour.color:
        _publish_strip_colour(state, colour.color)
        state.last_colour = colour.color


@dataclass(slots=True)
class MultiPrimitiveNode:
    type: int = MULTI_PRIMITIVE_TYPE

    def construct(self, node: Any) -> None:
        _construct_strip(node)

    def update(self, node: Any) -> None:
        _update_strip(node)


multi_primitive_node = MultiPrimitiveNode()


def stage_solid(node: Any) -> StagePrimitive3d | None:
    node_type = node.record.type if node.record is not None else -1
    if node_type not in {
        PRIMITIVE_3D_TYPE,
        SOLID_TYPE,
        MULTI_PRIMITIVE_TYPE,
    }:
        return None
    return node.extension if isinstance(node.extension, StagePrimitive3d) else None


def stage_solid_live(node: Any) -> bool:
    state = stage_solid(node)
    return state is not None and state.failure is None and stage_node_drawable(node)


def stage_primitive3d(node: Any) -> StagePrimitive3d | None:
    if node.record is None or node.record.type != PRIMITIVE_3D_TYPE:
        return None
    return node.extension if isinstance(node.extension, StagePrimitive3d) else None


def stage_primitive3d_live(node: Any) -> bool:
    state = stage_primitive3d(node)
    return state is not None and state.failure is None and stage_node_drawable(node)


def stage_mesh_packet(node: Any) -> StageMeshPacket | None:
    state = stage_solid(node)
    if state is None:
        return None
    kind = node.record.type
    texture_elements = [
        element for element in node.elements if isinstance(element, TextureElement)
    ]
    bindings = tuple(
        binding
        for index in range(len(texture_elements))
        if (binding := stage_texture_binding(node, index)) is not None
    )
    packet = StageMeshPacket(
        kind=kind,
        vertices=state.vertices.copy(),
        words=state.words.copy(),
        draw=state.draw,
        bindings=bindings,
        normal_vertices=(
            state.normal_vertices.copy() if state.normal_vertices is not None else None
        ),
        normal_words=(
            state.normal_words.copy() if state.normal_words is not None else None
        ),
        holder_colour=state.holder_colour,
    )
    return packet


__all__ = [
    "BLANK_TEXTURE",
    "MULTI_PRIMITIVE_TYPE",
    "PRIMITIVE_3D_TYPE",
    "SOLID_TYPE",
    "MultiPrimitiveNode",
    "Primitive3dNode",
    "SolidNode",
    "StageMeshPacket",
    "StagePrimitive3d",
    "StageSimpleDraw",
    "multi_primitive_node",
    "primitive3d_node",
    "solid_node",
    "stage_mesh_packet",
    "stage_primitive3d",
    "stage_primitive3d_live",
    "stage_simple_draw",
    "stage_simple_material",
    "stage_solid",
    "stage_solid_live",
    "stage_texture_binding",
]
