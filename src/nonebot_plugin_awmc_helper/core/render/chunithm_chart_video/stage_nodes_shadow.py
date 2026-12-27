"""Stage 阴影设置、剔除、视锥与 LSPSM 相机纯求值。"""

from __future__ import annotations

import math
from typing import Any
from dataclasses import replace, dataclass

import numpy as np

from . import stage_x87 as x87
from .stage_runtime import (
    NODE_VISIBLE,
    StageRuntimeRangeError,
    scene_state,
    apply_motions,
    compute_world,
)
from .stage_elements import ColorElement, nth_element
from .stage_camera_math import (
    FAR_MINIMUM_GAP,
    DEGREES_TO_RADIANS,
    FloatEnv,
    perspective,
    invert_matrix,
    scene_look_at,
    multiply_matrix,
    normalized_look_at,
)
from .stage_motion_math import f32
from .stage_nodes_light import (
    light_color,
    stage_light_name,
    stage_light_scope,
    parallel_direction,
    light_reaches_group,
    set_stage_light_parameter,
)

SHADOW_PARALLEL_TYPE = 6001114
_SHADOW_STATE = "shadow.scene"
_ENV = FloatEnv(fpcw=0x37F, mxcsr=0x1F80)
_EPSILON = f32(1.1920929e-7)
_PLANE_TOLERANCE = f32(1.1920929e-5)
_TEXTURE_TRANSFORM = np.asarray(
    (
        0.5,
        0.0,
        0.0,
        0.5,
        0.0,
        -0.5,
        0.0,
        0.5,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
    ),
    dtype=np.float32,
)
_CORNERS = (
    (1.0, 1.0, 0.0),
    (1.0, 1.0, 1.0),
    (1.0, -1.0, 0.0),
    (1.0, -1.0, 1.0),
    (-1.0, 1.0, 0.0),
    (-1.0, 1.0, 1.0),
    (-1.0, -1.0, 0.0),
    (-1.0, -1.0, 1.0),
)
_FRUSTUM_CORNERS = (
    (-1.0, -1.0, 0.0),
    (-1.0, 1.0, 0.0),
    (1.0, -1.0, 0.0),
    (1.0, 1.0, 0.0),
    (-1.0, -1.0, 1.0),
    (-1.0, 1.0, 1.0),
    (1.0, -1.0, 1.0),
    (1.0, 1.0, 1.0),
)
_FRUSTUM_FACES = (
    (0, 1, 3, 2),
    (4, 6, 7, 5),
    (0, 4, 5, 1),
    (2, 3, 7, 6),
    (0, 2, 6, 4),
    (1, 5, 7, 3),
)


@dataclass(frozen=True, slots=True)
class StageShadowSettings:
    draw_index: int
    width: int
    height: int
    type: int
    softness: int
    edge_hide: bool
    color_shadow: int
    cascade_count: int
    cascade_depths: tuple[float, float, float, float]
    length: float
    bias: int
    slope: float
    alpha_reference: int
    diffuse: int
    specular: int
    shadow_color: int


def shadow_cascade_count(requested: int) -> int:
    return min(max(requested & 0xFFFFFFFF, 1), 3)


def read_shadow_settings(node: Any, inherited_draw_index: int) -> StageShadowSettings:
    graph = node.scene.graph
    at = node.record.settings
    if at is None:
        raise StageRuntimeRangeError("Stage shadow: no settings")

    def color(index: int) -> int:
        element = nth_element(node, 101, index)
        if not isinstance(element, ColorElement):
            raise StageRuntimeRangeError(f"Stage shadow: colour component {index}")
        return element.color

    draw_index = graph.i32(at + 8)
    return StageShadowSettings(
        draw_index=inherited_draw_index if draw_index < 0 else draw_index,
        width=graph.i32(at + 12),
        height=graph.i32(at + 16),
        type=graph.i32(at + 20),
        softness=graph.i32(at + 24),
        edge_hide=graph.u32(at + 28) != 0,
        color_shadow=graph.i32(at + 32),
        cascade_count=graph.i32(at + 36),
        cascade_depths=(
            graph.f32(at + 40),
            graph.f32(at + 44),
            graph.f32(at + 48),
            graph.f32(at + 52),
        ),
        length=graph.f32(at + 56),
        bias=graph.i32(at + 60),
        slope=graph.f32(at + 64),
        alpha_reference=graph.i32(at + 68),
        diffuse=color(0),
        specular=color(1),
        shadow_color=color(2),
    )


def shadow_cull_box(
    center: tuple[float, float, float] | np.ndarray,
    size: tuple[float, float, float] | np.ndarray,
    world: np.ndarray | tuple[float, ...],
    scale: float,
    result: np.ndarray | None = None,
) -> np.ndarray:
    output = np.empty(16, dtype=np.float32) if result is None else result
    output[:] = world
    for axis in range(3):
        row = axis * 4
        output[row + 3] = f32(
            f32(
                f32(f32(world[row + 1] * center[1]) + f32(world[row] * center[0]))
                + f32(world[row + 2] * center[2])
            )
            + world[row + 3]
        )
    hx, hy, hz = (
        f32(size[0] * 0.5),
        f32(size[1] * 0.5),
        f32(size[2] * 0.5),
    )
    x = f32(f32(f32(world[1] * hy) + f32(world[0] * hx)) + f32(world[2] * hz))
    y = f32(f32(f32(world[5] * hy) + f32(world[4] * hx)) + f32(world[6] * hz))
    z = f32(f32(f32(world[9] * hy) + f32(world[8] * hx)) + f32(world[10] * hz))
    radius = f32(math.sqrt(f32(f32(f32(x * x) + f32(y * y)) + f32(z * z))))
    output[12] = f32(hx * scale)
    output[13] = f32(hy * scale)
    output[14] = f32(hz * scale)
    output[15] = radius
    return output


def _plane_sphere(plane: Any, box: np.ndarray) -> int:
    a, b, c, d = plane
    x, y, z, radius = box[3], box[7], box[11], box[15]
    distance = f32(f32(f32(f32(b * y) + f32(a * x)) + f32(c * z)) + d)
    normal_squared = f32(f32(f32(f32(a * a) + f32(b * b)) + f32(c * c)) + f32(d * d))
    center_squared = f32(f32(f32(x * x) + f32(y * y)) + f32(z * z))
    tolerance = -f32(
        f32(f32(radius * radius) + f32(center_squared + normal_squared))
        * _PLANE_TOLERANCE
    )
    if distance > tolerance:
        return 2
    return 1 if f32(radius + distance) > tolerance else 0


def _plane_box(plane: Any, box: np.ndarray) -> bool:
    a, b, c, d = plane
    hx = (
        -box[12]
        if f32(f32(f32(box[4] * b) + f32(box[0] * a)) + f32(box[8] * c)) < 0.0
        else box[12]
    )
    hy = (
        -box[13]
        if f32(f32(f32(box[5] * b) + f32(box[1] * a)) + f32(box[9] * c)) < 0.0
        else box[13]
    )
    hz = (
        -box[14]
        if f32(f32(f32(box[6] * b) + f32(box[2] * a)) + f32(box[10] * c)) < 0.0
        else box[14]
    )
    x = f32(f32(f32(box[3] + f32(box[0] * hx)) + f32(box[1] * hy)) + f32(box[2] * hz))
    y = f32(f32(f32(box[7] + f32(box[4] * hx)) + f32(box[5] * hy)) + f32(box[6] * hz))
    z = f32(f32(f32(box[11] + f32(box[8] * hx)) + f32(box[9] * hy)) + f32(box[10] * hz))
    distance = f32(f32(f32(f32(a * x) + f32(b * y)) + f32(c * z)) + d)
    normal_squared = f32(f32(f32(f32(a * a) + f32(b * b)) + f32(c * c)) + f32(d * d))
    corner_squared = f32(f32(f32(y * y) + f32(x * x)) + f32(z * z))
    return distance > -f32(f32(normal_squared + corner_squared) * _PLANE_TOLERANCE)


def shadow_box_visible(box: np.ndarray, planes: Any) -> bool:
    if len(planes) == 0:
        return False
    intersects = False
    for plane in planes:
        result = _plane_sphere(plane, box)
        if result == 0:
            return False
        intersects = intersects or result == 1
    if intersects:
        for plane in planes:
            if not _plane_box(plane, box):
                return False
    return True


def shadow_cull_mesh(
    sphere: Any,
    center: Any,
    size: Any,
    world: Any,
    camera: Any,
    planes: Any,
    thresholds: Any,
    lod_mask: int,
    scale: float,
    cull_disabled: bool,
) -> bool:
    if not cull_disabled:
        box = shadow_cull_box(center, size, world, scale)
        if box[15] > _EPSILON and not shadow_box_visible(box, planes):
            return False
    x = f32(camera[0] - sphere[0])
    y = f32(camera[1] - sphere[1])
    z = f32(camera[2] - sphere[2])
    distance = f32(
        f32(math.sqrt(f32(f32(f32(x * x) + f32(y * y)) + f32(z * z)))) - sphere[3]
    )
    band = 0
    while band < 4 and not (thresholds[band] > distance):
        band += 1
    return (lod_mask & (1 << band)) != 0


_FRUSTUM_CULL_CORNERS = (
    (1.0, 1.0, 0.0),
    (1.0, -1.0, 0.0),
    (-1.0, 1.0, 0.0),
    (-1.0, -1.0, 0.0),
    (1.0, 1.0, 1.0),
    (1.0, -1.0, 1.0),
    (-1.0, 1.0, 1.0),
    (-1.0, -1.0, 1.0),
)
_FRUSTUM_CULL_FACES = ((0, 1, 2), (0, 1, 4), (0, 2, 4), (7, 6, 5), (7, 6, 3), (7, 5, 3))


def shadow_frustum_planes(view_projection: np.ndarray) -> list[list[float]]:
    inverse = invert_matrix(view_projection)
    center = [0.0, 0.0, 0.0]
    points: list[list[float]] = []
    for x, y, z in _FRUSTUM_CULL_CORNERS:

        def transform(row: int) -> float:
            return f32(
                f32(
                    f32(f32(inverse[row + 1] * y) + f32(inverse[row] * x))
                    + f32(inverse[row + 2] * z)
                )
                + inverse[row + 3]
            )

        reciprocal = f32(1.0 / transform(12))
        point = []
        for axis, row in enumerate((0, 4, 8)):
            value = f32(transform(row) * reciprocal)
            finite = value if math.isfinite(value) else 0.0
            center[axis] = f32(center[axis] + finite)
            point.append(finite)
        points.append(point)
    for axis in range(3):
        center[axis] = f32(center[axis] * 0.125)
    result: list[list[float]] = []
    for first, second, third in _FRUSTUM_CULL_FACES:
        a, b, c = points[first], points[second], points[third]

        def normal() -> list[float]:
            bx, by, bz = f32(b[0] - a[0]), f32(b[1] - a[1]), f32(b[2] - a[2])
            cx, cy, cz = f32(c[0] - a[0]), f32(c[1] - a[1]), f32(c[2] - a[2])
            return [
                f32(f32(cz * by) - f32(cy * bz)),
                f32(f32(cx * bz) - f32(cz * bx)),
                f32(f32(cy * bx) - f32(cx * by)),
            ]

        n = normal()
        side = f32(
            f32(f32(f32(center[1] - a[1]) * n[1]) + f32(f32(center[0] - a[0]) * n[0]))
            + f32(f32(center[2] - a[2]) * n[2])
        )
        if side < 0.0:
            b, c = c, b
            n = normal()
        length = f32(
            math.sqrt(f32(f32(f32(n[0] * n[0]) + f32(n[1] * n[1])) + f32(n[2] * n[2])))
        )
        inverse_length = f32(1.0 / length)
        n = [f32(value * inverse_length) for value in n]
        result.append(
            [
                n[0],
                n[1],
                n[2],
                -f32(f32(f32(n[1] * a[1]) + f32(n[0] * a[0])) + f32(n[2] * a[2])),
            ]
        )
    return result


def _transform4(
    matrix: np.ndarray, vector: tuple[float, float, float, float]
) -> tuple[float, float, float, float]:
    output = []
    for index in range(4):
        offset = 4 * index
        x = f32(matrix[offset] * vector[0])
        y = f32(matrix[offset + 1] * vector[1])
        z = f32(matrix[offset + 2] * vector[2])
        w = f32(matrix[offset + 3] * vector[3])
        output.append(f32(f32(f32(y + x) + z) + w))
    inverse = f32(1.0 / output[3])
    return (
        f32(output[0] * inverse),
        f32(output[1] * inverse),
        f32(output[2] * inverse),
        f32(output[3] * inverse),
    )


def _normalize(vector: tuple[float, float, float]) -> tuple[float, float, float]:
    length = f32(
        math.sqrt(
            f32(
                f32(f32(vector[0] * vector[0]) + f32(vector[1] * vector[1]))
                + f32(vector[2] * vector[2])
            )
        )
    )
    if length <= _EPSILON:
        return vector
    scale = f32(1.0 / length)
    return (
        f32(vector[0] * scale),
        f32(vector[1] * scale),
        f32(vector[2] * scale),
    )


def _normalize_or(
    vector: tuple[float, float, float],
    fallback: tuple[float, float, float],
) -> tuple[float, float, float]:
    length = f32(
        math.sqrt(
            f32(
                f32(f32(vector[0] * vector[0]) + f32(vector[1] * vector[1]))
                + f32(vector[2] * vector[2])
            )
        )
    )
    if length <= _EPSILON:
        return fallback
    scale = f32(1.0 / length)
    return (
        f32(vector[0] * scale),
        f32(vector[1] * scale),
        f32(vector[2] * scale),
    )


def _cross(
    first: tuple[float, float, float],
    second: tuple[float, float, float],
) -> tuple[float, float, float]:
    return (
        f32(f32(first[1] * second[2]) - f32(first[2] * second[1])),
        f32(f32(first[2] * second[0]) - f32(first[0] * second[2])),
        f32(f32(first[0] * second[1]) - f32(first[1] * second[0])),
    )


def _dot(
    first: tuple[float, float, float],
    second: tuple[float, float, float],
) -> float:
    return f32(
        f32(f32(first[1] * second[1]) + f32(first[0] * second[0]))
        + f32(first[2] * second[2])
    )


def _vec3(values: Any) -> tuple[float, float, float]:
    return (float(values[0]), float(values[1]), float(values[2]))


def shadow_frustum_points(
    source_view: np.ndarray,
    fov_degrees: float,
    aspect: float,
    depth0: float,
    depth1: float,
    direction: tuple[float, float, float],
    length: float,
) -> list[tuple[float, float, float]]:
    low = min(depth0, depth1)
    high = max(depth0, depth1)
    near = max(low, FAR_MINIMUM_GAP)
    far = max(f32(low + FAR_MINIMUM_GAP), high)
    projection = perspective(
        f32(fov_degrees * DEGREES_TO_RADIANS), aspect, near, far, _ENV
    )
    inverse = multiply_matrix(
        invert_matrix(source_view), invert_matrix(projection), _ENV
    )
    corners = [_transform4(inverse, (*point, 1.0))[:3] for point in _FRUSTUM_CORNERS]
    points = [corners[index] for face in _FRUSTUM_FACES for index in face]
    center_list = []
    for axis in range(3):
        total = f32(
            f32(f32(points[0][axis] + points[1][axis]) + points[2][axis])
            + points[3][axis]
        )
        center_list.append(f32(f32(direction[axis] * length) + f32(total * 0.25)))
    return [*points, (center_list[0], center_list[1], center_list[2])]


def shadow_caster_bounds(
    spheres: Any,
    matrix: np.ndarray | None,
) -> dict[str, tuple[float, float, float]] | None:
    if len(spheres) == 0:
        return None

    def point(sphere: Any, first: bool) -> tuple[float, float, float]:
        if matrix is None:
            return (sphere[0], sphere[1], sphere[2])
        result = []
        for axis in range(3):
            at = axis * 4
            x = f32(matrix[at] * sphere[0])
            y = f32(matrix[at + 1] * sphere[1])
            z = f32(matrix[at + 2] * sphere[2])
            translation = f32(matrix[at + 3] * sphere[3]) if first else matrix[at + 3]
            result.append(f32(f32(f32(y + x) + z) + translation))
        return (result[0], result[1], result[2])

    minimum = point(spheres[0], True)
    maximum = minimum
    min_list = list(minimum)
    max_list = list(maximum)
    for sphere in spheres[1:]:
        center = point(sphere, False)
        for axis in range(3):
            low = f32(center[axis] - sphere[3])
            high = f32(center[axis] + sphere[3])
            if min_list[axis] > low:
                min_list[axis] = low
            if high > max_list[axis]:
                max_list[axis] = high
    return {
        "min": (min_list[0], min_list[1], min_list[2]),
        "max": (max_list[0], max_list[1], max_list[2]),
    }


def shadow_point_bounds(
    points: Any, matrix: np.ndarray
) -> dict[str, tuple[float, float, float]] | None:
    if len(points) == 0:
        return None

    def project(point: Any, first: bool) -> tuple[float, float, float]:
        components = []
        for axis in range(4):
            row = axis * 4
            components.append(
                f32(
                    f32(
                        f32(
                            f32(matrix[row + 1] * point[1])
                            + f32(matrix[row] * point[0])
                        )
                        + f32(matrix[row + 2] * point[2])
                    )
                    + matrix[row + 3]
                )
            )
        if first:
            return (components[0], components[1], components[2])
        inverse = f32(1.0 / components[3])
        return (
            f32(components[0] * inverse),
            f32(components[1] * inverse),
            f32(components[2] * inverse),
        )

    minimum = project(points[0], True)
    max_list = list(minimum)
    min_list = list(minimum)
    for point in points[1:]:
        projected = project(point, False)
        for axis in range(3):
            if projected[axis] < min_list[axis]:
                min_list[axis] = projected[axis]
            if projected[axis] > max_list[axis]:
                max_list[axis] = projected[axis]
    return {
        "min": (min_list[0], min_list[1], min_list[2]),
        "max": (max_list[0], max_list[1], max_list[2]),
    }


def _apply_matrix(
    matrix: np.ndarray, vector: tuple[float, float, float]
) -> tuple[float, float, float]:
    result = []
    for axis in range(3):
        row = axis * 4
        result.append(
            f32(
                f32(
                    f32(f32(matrix[row + 1] * vector[1]) + f32(matrix[row] * vector[0]))
                    + f32(matrix[row + 2] * vector[2])
                )
                + matrix[row + 3]
            )
        )
    return (result[0], result[1], result[2])


def shadow_initial_pose(
    points: Any,
    caster_spheres: Any,
    source_position: tuple[float, float, float],
    source_target: tuple[float, float, float],
    source_up: tuple[float, float, float],
    direction: tuple[float, float, float],
    length: float,
) -> dict[str, Any]:
    forward = _normalize_or(
        (
            f32(source_target[0] - source_position[0]),
            f32(source_target[1] - source_position[1]),
            f32(source_target[2] - source_position[2]),
        ),
        (0.0, 0.0, 1.0),
    )
    up_scale = f32(
        1.0
        / f32(
            math.sqrt(
                f32(
                    f32(f32(source_up[0] ** 2) + f32(source_up[1] ** 2))
                    + f32(source_up[2] ** 2)
                )
            )
        )
    )
    camera_up = (
        f32(source_up[0] * up_scale),
        f32(source_up[1] * up_scale),
        f32(source_up[2] * up_scale),
    )
    if abs(_dot(forward, direction)) > f32(0.99):
        forward = camera_up
    if abs(_dot(forward, direction)) > f32(0.99):
        forward = (0.0, -1.0, 0.0)
    if abs(_dot(forward, direction)) > f32(0.99):
        forward = (0.0, 0.0, 1.0)
    right = _normalize_or(_cross(direction, forward), (1.0, 0.0, 0.0))
    up = _normalize_or(_cross(right, direction), (0.0, 1.0, 0.0))
    light_view = normalized_look_at((0.0, 0.0, 0.0), direction, up, _ENV)
    bounds = shadow_point_bounds(points, light_view)
    if bounds is None:
        raise StageRuntimeRangeError("LSPSM requires frustum points")
    caster_bounds = shadow_caster_bounds(caster_spheres, light_view)
    minimum = bounds["min"]
    maximum = bounds["max"]
    if (
        caster_bounds is not None
        and all(caster_bounds["max"][axis] > minimum[axis] for axis in range(3))
        and all(maximum[axis] > caster_bounds["min"][axis] for axis in range(3))
    ):
        minimum = _vec3(
            tuple(max(minimum[axis], caster_bounds["min"][axis]) for axis in range(3))
        )
        maximum = _vec3(
            tuple(min(maximum[axis], caster_bounds["max"][axis]) for axis in range(3))
        )
    inverse_view = invert_matrix(light_view)
    low_world = _apply_matrix(inverse_view, minimum)
    high_world = _apply_matrix(inverse_view, maximum)
    target = _vec3(
        tuple(
            f32(f32(f32(high_world[axis] - low_world[axis]) * 0.5) + low_world[axis])
            for axis in range(3)
        )
    )
    center = _apply_matrix(light_view, target)
    origin = _apply_matrix(
        inverse_view,
        (center[0], center[1], f32(minimum[2] - length)),
    )
    delta = _vec3(tuple(f32(target[axis] - origin[axis]) for axis in range(3)))
    delta_length = f32(
        math.sqrt(
            f32(f32(f32(delta[0] ** 2) + f32(delta[1] ** 2)) + f32(delta[2] ** 2))
        )
    )
    unit = (
        delta
        if delta_length <= _EPSILON
        else tuple(f32(value * f32(1.0 / delta_length)) for value in delta)
    )
    position = tuple(
        f32(origin[axis] + f32(f32(unit[axis] * length) * 0.5)) for axis in range(3)
    )
    half = tuple(
        f32(
            maximum[axis]
            - f32(f32(f32(maximum[axis] - minimum[axis]) * 0.5) + minimum[axis])
        )
        for axis in range(3)
    )
    return {
        "position": position,
        "target": target,
        "up": up,
        "ortho": (
            f32(half[0] * 2.0),
            f32(half[1] * 2.0),
            0.0,
            f32(f32(half[2] * 2.0) + length),
        ),
    }


def shadow_lspsm_bounds(
    points: dict[str, tuple[float, float, float]],
    casters: dict[str, tuple[float, float, float]] | None,
) -> dict[str, tuple[float, float, float]]:
    if (
        casters is None
        or not all(casters["min"][axis] > points["max"][axis] for axis in range(3))
        or not all(points["min"][axis] > casters["max"][axis] for axis in range(3))
    ):
        return points
    return {
        "min": _vec3(
            tuple(min(points["min"][axis], casters["max"][axis]) for axis in range(3))
        ),
        "max": _vec3(
            tuple(max(points["max"][axis], casters["min"][axis]) for axis in range(3))
        ),
    }


def shadow_fit_projection(
    minimum: tuple[float, float, float],
    maximum: tuple[float, float, float],
) -> np.ndarray:
    x = f32(1.0 / f32(maximum[0] - minimum[0]))
    y = f32(1.0 / f32(maximum[1] - minimum[1]))
    z = f32(1.0 / f32(maximum[2] - minimum[2]))
    return np.asarray(
        (
            f32(x + x),
            0.0,
            0.0,
            -f32(f32(minimum[0] + maximum[0]) * x),
            0.0,
            f32(y + y),
            0.0,
            -f32(f32(minimum[1] + maximum[1]) * y),
            0.0,
            0.0,
            z,
            -f32(z * minimum[2]),
            0.0,
            0.0,
            0.0,
            1.0,
        ),
        dtype=np.float32,
    )


def shadow_warp_camera(
    source_position: tuple[float, float, float],
    source_target: tuple[float, float, float],
    light_direction: tuple[float, float, float],
    light_up: tuple[float, float, float],
    light_minimum: tuple[float, float, float],
    light_maximum: tuple[float, float, float],
    extra_near: float,
    extra_far: float,
) -> dict[str, Any] | None:
    camera_direction = _normalize(
        _vec3(
            tuple(f32(source_target[axis] - source_position[axis]) for axis in range(3))
        )
    )
    light = _vec3(tuple(-value for value in light_direction))
    dot = f32(
        f32(f32(camera_direction[1] * light[1]) + f32(camera_direction[2] * light[2]))
        + f32(camera_direction[0] * light[0])
    )
    if abs(dot) > f32(0.97):
        return None
    span = abs(f32(light_maximum[1] - light_minimum[1]))
    cutoff = f32(0.4)
    extent = f32(100000.0)
    if dot < cutoff:
        extent = f32(f32(f32(cutoff - dot) * f32(1000000.0)) + extent)
    offset = f32(0.5)
    if dot < 0.0:
        offset = f32(f32(f32(1.0 - dot) * cutoff) + f32(0.1))
    extent = max(extent, span)
    near_offset = f32(f32(extra_near + offset) - 1.0)
    depth = f32(f32(extent + extra_far) - 1.0)
    sine = f32(math.sqrt(f32(1.0 - f32(dot * dot))))
    inverse_sine = f32(1.0 / sine)
    scaled_offset = f32(inverse_sine * near_offset)
    near = f32(
        f32(
            f32(math.sqrt(f32(f32(f32(sine * depth) + scaled_offset) * scaled_offset)))
            + scaled_offset
        )
        * inverse_sine
    )
    far = f32(near + depth)
    shift = f32(near + near_offset)
    eye = _vec3(
        tuple(
            f32(source_position[axis] - f32(light_up[axis] * shift))
            for axis in range(3)
        )
    )
    target = _vec3(tuple(f32(eye[axis] + light[axis]) for axis in range(3)))
    view = normalized_look_at(eye, target, light_up, _ENV)
    projection = np.asarray(
        (
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            f32(far / f32(far - near)),
            0.0,
            f32(f32(far * near) / f32(near - far)),
            0.0,
            0.0,
            -1.0,
            0.0,
            0.0,
            1.0,
            0.0,
            0.0,
        ),
        dtype=np.float32,
    )
    return {"view": view, "projection": projection, "near": near}


def shadow_fit_warp(
    points: Any, light_view: np.ndarray, warp_projection: np.ndarray
) -> dict[str, np.ndarray]:
    warp_view_projection = multiply_matrix(warp_projection, light_view, _ENV)
    bounds = shadow_point_bounds(points, warp_view_projection)
    if bounds is None:
        raise StageRuntimeRangeError("LSPSM requires frustum points")
    projection = multiply_matrix(
        shadow_fit_projection(bounds["min"], bounds["max"]),
        warp_projection,
        _ENV,
    )
    return {"view": light_view, "projection": projection}


def shadow_lspsm_camera(
    points: Any,
    caster_spheres: Any,
    initial_view: np.ndarray,
    source_position: tuple[float, float, float],
    source_target: tuple[float, float, float],
    light_direction: tuple[float, float, float],
    light_up: tuple[float, float, float],
    extra_near: float,
    extra_far: float,
) -> dict[str, np.ndarray] | None:
    points_bounds = shadow_point_bounds(points, initial_view)
    if points_bounds is None:
        raise StageRuntimeRangeError("LSPSM requires frustum points")
    bounds = shadow_lspsm_bounds(
        points_bounds, shadow_caster_bounds(caster_spheres, initial_view)
    )
    warp = shadow_warp_camera(
        source_position,
        source_target,
        light_direction,
        light_up,
        bounds["min"],
        bounds["max"],
        extra_near,
        extra_far,
    )
    if warp is None:
        return None
    return shadow_fit_warp(points, warp["view"], warp["projection"])


def shadow_frustum_sphere(
    inverse_view_projection: np.ndarray,
) -> dict[str, Any]:
    points = [
        _transform4(inverse_view_projection, (*point, 1.0))[:3] for point in _CORNERS
    ]
    center = [0.0, 0.0, 0.0]
    for point in points:
        for axis in range(3):
            center[axis] = f32(center[axis] + point[axis])
    inverse_count = f32(1.0 / len(points))
    for axis in range(3):
        center[axis] = f32(center[axis] * inverse_count)
    radius = 0.0
    for point in points:
        x = f32(center[0] - point[0])
        y = f32(center[1] - point[1])
        z = f32(center[2] - point[2])
        radius = max(
            radius,
            f32(math.sqrt(f32(f32(f32(x * x) + f32(y * y)) + f32(z * z)))),
        )
    return {
        "points": points,
        "center": (center[0], center[1], center[2]),
        "radius": radius,
    }


def shadow_cached_radius(
    radius: float, previous: float, near: float, far: float
) -> float:
    difference = f32(previous - radius)
    magnitude = -difference if difference < 0.0 else difference
    return previous if magnitude <= f32(f32(far - near) * f32(0.1)) else radius


def shadow_uniform_pose(
    center: tuple[float, float, float],
    radius: float,
    direction: tuple[float, float, float],
    length: float,
) -> dict[str, Any]:
    normal = _normalize(direction)
    offset = f32(0.02)
    light = _normalize(
        (
            f32(normal[0] + offset),
            f32(normal[1] + offset),
            f32(normal[2] + offset),
        )
    )
    distance = f32(radius + length)
    position = tuple(
        f32(f32(light[axis] * distance) + center[axis]) for axis in range(3)
    )
    target = tuple(f32(position[axis] - light[axis]) for axis in range(3))
    width = f32(radius * 2.0)
    far = f32(f32(length + length) + f32(radius * 4.0))
    return {
        "direction": light,
        "position": position,
        "target": target,
        "up": (0.0, 0.0, 1.0),
        "ortho": (width, width, 0.0, far),
    }


def shadow_align_uniform_pose(
    position: tuple[float, float, float],
    direction: tuple[float, float, float],
    view_projection: np.ndarray,
    inverse_view_projection: np.ndarray,
    width: int,
    height: int,
) -> dict[str, tuple[float, float, float]]:
    projected = _transform4(view_projection, (0.0, 0.0, 0.0, 1.0))
    size = (f32(width * 0.5), f32(height * 0.5))
    bits = x87.precision_bits(_ENV.fpcw)
    aligned = []
    for axis in range(2):
        pixel = f32(projected[axis] * size[axis])
        aligned.append(
            x87.to_float32(
                x87.divide(
                    x87.from_number(math.ceil(pixel)),
                    x87.from_number(size[axis]),
                    bits,
                )
            )
        )
    origin = _transform4(
        inverse_view_projection,
        (aligned[0], aligned[1], projected[2], projected[3]),
    )
    shifted = _vec3(tuple(f32(position[axis] - origin[axis]) for axis in range(3)))
    return {
        "position": shifted,
        "target": _vec3(
            tuple(f32(shifted[axis] - direction[axis]) for axis in range(3))
        ),
    }


def shadow_uniform_view(
    position: tuple[float, float, float],
    target: tuple[float, float, float],
) -> np.ndarray:
    return scene_look_at(position, target, (0.0, 0.0, 1.0), _ENV)


def shadow_uniform_projection(
    width: float, height: float, near: float, far: float
) -> np.ndarray:
    left, right = f32(width * -0.5), f32(width * 0.5)
    bottom, top = f32(height * -0.5), f32(height * 0.5)
    x = f32(1.0 / f32(right - left))
    y = f32(1.0 / f32(top - bottom))
    z = f32(1.0 / f32(far - near))
    return np.asarray(
        (
            f32(x + x),
            0.0,
            0.0,
            -f32(f32(left + right) * x),
            0.0,
            f32(y + y),
            0.0,
            -f32(f32(bottom + top) * y),
            0.0,
            0.0,
            -z,
            -f32(z * near),
            0.0,
            0.0,
            0.0,
            1.0,
        ),
        dtype=np.float32,
    )


def shadow_cull_projection(
    width: float, height: float, near: float, far: float
) -> np.ndarray:
    near_value, far_value = f32(near), f32(far)
    return shadow_uniform_projection(
        width,
        height,
        near_value,
        max(far_value, f32(near_value + FAR_MINIMUM_GAP)),
    )


def shadow_uniform_camera(
    source_view: np.ndarray,
    projection_input: np.ndarray,
    parallel: bool,
    near: float,
    far: float,
    direction: tuple[float, float, float],
    length: float,
    width: int,
    height: int,
    previous_radius: float,
) -> dict[str, Any]:
    source_projection = projection_input.copy()
    far_clip = max(far, f32(near + FAR_MINIMUM_GAP))
    if parallel:
        depth = shadow_cull_projection(1.0, 1.0, near, far_clip)
        source_projection[10] = depth[10]
        source_projection[11] = depth[11]
    else:
        depth = f32(1.0 / f32(near - far_clip))
        source_projection[10] = f32(depth * far_clip)
        source_projection[11] = f32(f32(near * far_clip) * depth)
    sphere = shadow_frustum_sphere(
        invert_matrix(multiply_matrix(source_projection, source_view, _ENV))
    )
    radius = shadow_cached_radius(sphere["radius"], previous_radius, near, far)
    pose = shadow_uniform_pose(sphere["center"], radius, direction, length)
    projection = shadow_uniform_projection(*pose["ortho"])
    view_projection = multiply_matrix(
        projection,
        shadow_uniform_view(pose["position"], pose["target"]),
        _ENV,
    )
    aligned = shadow_align_uniform_pose(
        pose["position"],
        pose["direction"],
        view_projection,
        invert_matrix(view_projection),
        width,
        height,
    )
    return {
        "view": shadow_uniform_view(aligned["position"], aligned["target"]),
        "projection": projection,
        "cull_projection": shadow_cull_projection(*pose["ortho"]),
        "source_projection": source_projection,
        "radius": radius,
    }


def shadow_texture_matrix(view: np.ndarray, projection: np.ndarray) -> np.ndarray:
    return multiply_matrix(
        multiply_matrix(_TEXTURE_TRANSFORM, projection, _ENV),
        view,
        _ENV,
    )


@dataclass(slots=True)
class _CascadeState:
    radius: float = 0.0
    pose: dict[str, Any] | None = None
    view: np.ndarray | None = None


class StageShadowCameras:
    def __init__(self) -> None:
        self.cascades: list[_CascadeState] = []

    def resize(self, count: int) -> None:
        del self.cascades[count:]

    def _update_cascade(
        self,
        index: int,
        settings: StageShadowSettings,
        source: Any,
        direction: tuple[float, float, float],
        casters: Any,
    ) -> dict[str, np.ndarray]:
        while len(self.cascades) <= index:
            self.cascades.append(_CascadeState())
        state = self.cascades[index]
        near = settings.cascade_depths[index]
        far = settings.cascade_depths[index + 1]
        if index == 0 and settings.type == 1:
            points = shadow_frustum_points(
                source["view"],
                source["fov_degrees"],
                source["aspect"],
                near,
                far,
                direction,
                settings.length,
            )
            pose = shadow_initial_pose(
                points,
                casters,
                source["position"],
                source["target"],
                source["up"],
                direction,
                settings.length,
            )
            changed = state.pose is None or any(
                any(pose[key][axis] != state.pose[key][axis] for axis in range(3))
                for key in ("position", "target", "up")
            )
            initial_view = (
                scene_look_at(pose["position"], pose["target"], pose["up"], _ENV)
                if changed or state.view is None
                else state.view
            )
            initial_projection = shadow_cull_projection(*pose["ortho"])
            warped = shadow_lspsm_camera(
                points,
                casters,
                initial_view,
                source["position"],
                source["target"],
                direction,
                pose["up"],
                1.0,
                1.0,
            )
            view = warped["view"] if warped is not None else initial_view
            projection = (
                warped["projection"] if warped is not None else initial_projection
            )
            cull_projection = initial_projection
            sort_projection = source["projection"]
            state.pose = pose
            state.view = view
        else:
            uniform = shadow_uniform_camera(
                source["view"],
                source["projection"],
                source["parallel"],
                near,
                far,
                direction,
                settings.length,
                settings.width,
                settings.height,
                state.radius,
            )
            state.radius = uniform["radius"]
            view = uniform["view"]
            projection = uniform["projection"]
            cull_projection = uniform["cull_projection"]
            sort_projection = uniform["source_projection"]
        return {
            "view": view,
            "projection": projection,
            "view_projection": multiply_matrix(projection, view, _ENV),
            "cull_view_projection": multiply_matrix(cull_projection, view, _ENV),
            "sort_projection": sort_projection,
            "texture_matrix": shadow_texture_matrix(view, projection),
        }

    def update(
        self,
        settings: StageShadowSettings,
        source: Any,
        direction: tuple[float, float, float],
        casters: Any,
    ) -> list[dict[str, np.ndarray]]:
        count = shadow_cascade_count(settings.cascade_count)
        self.resize(count)
        return [
            self._update_cascade(index, settings, source, direction, casters)
            for index in range(count)
        ]


def create_stage_shadow_cameras() -> StageShadowCameras:
    return StageShadowCameras()


def _scene_shadows(scene: Any) -> dict[str, dict[str, Any]]:
    return scene_state(scene, _SHADOW_STATE, dict)


def bind_stage_shadows(scenes: tuple[Any, ...] | list[Any]) -> None:
    for scene in scenes:
        if _SHADOW_STATE in scene.class_state:
            raise RuntimeError("Stage shadow: scenes were already initialized")
    if not scenes:
        return
    shared = _scene_shadows(scenes[0])
    for scene in scenes[1:]:
        scene.class_state[_SHADOW_STATE] = shared


def stage_shadow_keys(scene: Any) -> set[str]:
    return set(_scene_shadows(scene))


def _publish_shadow(node: Any, owner: dict[str, Any]) -> None:
    if not owner["enabled"]:
        owner["entry"]["light"] = None
        return
    draw_index = getattr(node.scene.options, "draw_index", 0)
    if draw_index is None:
        draw_index = 0
    settings = read_shadow_settings(node, draw_index)
    settings = replace(
        settings,
        cascade_count=shadow_cascade_count(settings.cascade_count),
    )
    owner["entry"]["light"] = {
        "key": owner["key"],
        "source_scene": node.scene,
        "settings": settings,
        "direction": parallel_direction(node.world),
        "diffuse": light_color(settings.diffuse),
        "specular": light_color(settings.specular),
        "color": light_color(settings.shadow_color),
        "mask": stage_light_scope(node).mask,
    }


@dataclass(slots=True)
class ShadowNode:
    type: int = SHADOW_PARALLEL_TYPE

    def set_parameter(self, node: Any, index: int, value: float) -> None:
        set_stage_light_parameter(node, index, value)

    def construct(self, node: Any) -> None:
        node.flags |= NODE_VISIBLE
        settings = node.record.settings
        if settings is None:
            raise StageRuntimeRangeError("Stage shadow: no settings")
        graph = node.scene.graph
        key = stage_light_name(node)
        shadows = _scene_shadows(node.scene)
        entry = shadows.get(key)
        if entry is None:
            entry = {"owners": 0, "light": None}
            shadows[key] = entry
        entry["owners"] += 1
        owner = {
            "key": key,
            "entry": entry,
            "enabled": graph.u32(settings + 4) != 0,
        }
        node.extension = owner
        _publish_shadow(node, owner)

    def update(self, node: Any) -> None:
        compute_world(node)
        apply_motions(node)
        _publish_shadow(node, node.extension)

    def dispose(self, node: Any) -> None:
        owner = node.extension
        owner["entry"]["owners"] -= 1
        if owner["entry"]["owners"] == 0:
            _scene_shadows(node.scene).pop(owner["key"], None)


shadow_node = ShadowNode()


def stage_shadows(scene: Any) -> list[dict[str, Any]]:
    lights: list[dict[str, Any]] = []
    for entry in _scene_shadows(scene).values():
        light = entry["light"]
        if light is None:
            continue
        settings = light["settings"]
        if (
            settings.width < 16
            or settings.height < 16
            or settings.type not in {0, 1}
            or settings.softness < 0
            or settings.softness > 4
            or settings.color_shadow < 0
            or settings.color_shadow > 3
            or not all(
                math.isfinite(value)
                for value in (
                    *settings.cascade_depths,
                    settings.length,
                    settings.slope,
                )
            )
        ):
            raise StageRuntimeRangeError("Stage shadow: unsupported settings")
        lights.append(light)
    return lights


def stage_shadow(scene: Any, group: int | None = None) -> dict[str, Any] | None:
    for light in stage_shadows(scene):
        if group is None or light_reaches_group(light["mask"], group):
            return light
    return None


def stage_shadow_caster_scene(
    light: dict[str, Any], scenes: tuple[Any, ...] | list[Any]
) -> Any:
    draw_index = light["settings"].draw_index
    for scene in scenes:
        index = getattr(scene.options, "draw_index", 0)
        if (0 if index is None else index) == draw_index:
            return scene
    raise StageRuntimeRangeError(f"Stage shadow: unavailable draw index {draw_index}")


__all__ = [
    "SHADOW_PARALLEL_TYPE",
    "ShadowNode",
    "StageShadowCameras",
    "StageShadowSettings",
    "bind_stage_shadows",
    "create_stage_shadow_cameras",
    "read_shadow_settings",
    "shadow_align_uniform_pose",
    "shadow_box_visible",
    "shadow_cached_radius",
    "shadow_caster_bounds",
    "shadow_cull_box",
    "shadow_cull_mesh",
    "shadow_cull_projection",
    "shadow_fit_projection",
    "shadow_fit_warp",
    "shadow_frustum_planes",
    "shadow_frustum_points",
    "shadow_frustum_sphere",
    "shadow_initial_pose",
    "shadow_lspsm_bounds",
    "shadow_lspsm_camera",
    "shadow_node",
    "shadow_point_bounds",
    "shadow_texture_matrix",
    "shadow_uniform_camera",
    "shadow_uniform_pose",
    "shadow_uniform_projection",
    "shadow_uniform_view",
    "shadow_warp_camera",
    "stage_shadow",
    "stage_shadow_caster_scene",
    "stage_shadow_keys",
    "stage_shadows",
]
