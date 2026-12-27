"""Stage 2D/3D authored particle 节点模拟与 draw 数据纯求值。"""

from __future__ import annotations

import math
import struct
from typing import Any, NoReturn
from dataclasses import dataclass

import numpy as np

from .stage_random import seeded_value
from .stage_runtime import (
    StageRuntimeRangeError,
    scene_state,
    apply_motions,
    compute_world,
    stage_node_drawable,
)
from .stage_elements import ColorElement, TextureElement, nth_element
from .stage_camera_math import sin_cos_code
from .stage_motion_math import f32
from .stage_scene_camera import scene_camera, display_camera_matrix

STAR_PARTICLE_TYPE = 205
SCREEN_PARTICLE_TYPE = 209
_COLOR_ELEMENT = 101
_TEXTURE_ELEMENT = 300
_EPSILON = f32(0.0000001)
_SETTINGS_WORDS = 62
PARTICLE_WORDS = 49
_COLOR_KEY_WORDS = 7
_SIZE_KEY_WORDS = 8
_FORCE_WORDS = 13
_PATH_WORDS = 10
_FORCE_SLOT_WORDS = 8
_DEGREES_TO_CODE = f32(182.04445)
_DEAD = 1
_FRESH_COLOR = 0x10000
_POSITION = 0
_COLOR = 4
_SIZE_X = 5
_SIZE_Y = 6
_UV_U0 = 7
_UV_V0 = 8
_UV_U1 = 9
_UV_V1 = 10
_ANGLE = 11
_OFFSET = 16
_START = 20
_PREVIOUS = 24
_NEXT = 25
_SCALE_X = 28
_SCALE_Y = 29
_AGE = 30
_SPIN = 31
_BASE_COLOR = 32
_PREVIOUS_COLOR = 33
_COLOR_TIME = 34
_COLOR_INDEX = 35
_SIZE_X_NOW = 36
_SIZE_X_PREVIOUS = 37
_SIZE_Y_NOW = 38
_SIZE_Y_PREVIOUS = 39
_SIZE_TIME = 40
_SIZE_INDEX = 41
_FRAME_TIME = 42
_FRAME_INDEX = 43
_CURVE_TIME = 44
_CURVE_INDEX = 45
_FLAGS = 47
_SLOT = 48
_SCREEN_WIDTH = 1920.0
_SCREEN_HEIGHT = 1080.0
_ANGLE_CODE_TO_RADIANS = f32(9.58738019107841e-5)
_DEFAULT_FIELD_OF_VIEW_CODE = 10922
_RADIANS_TO_CODE = f32(10430.378)
_VIEW_KEY = "starParticle.view"


def _fail(reason: str) -> NoReturn:
    raise StageRuntimeRangeError(reason)


def _i32(value: float) -> int:
    return struct.unpack("<i", struct.pack("<I", int(value) & 0xFFFFFFFF))[0]


def _u32(value: int) -> int:
    return value & 0xFFFFFFFF


def _sin(angle: int) -> float:
    return f32(sin_cos_code(angle)[0])


def _cos(angle: int) -> float:
    return f32(sin_cos_code(angle)[1])


def _ratio(numerator: float, denominator: float) -> float:
    if denominator == 0.0:
        if numerator == 0.0 or math.isnan(numerator):
            return math.nan
        sign = math.copysign(1.0, numerator) * math.copysign(1.0, denominator)
        return math.copysign(math.inf, sign)
    return f32(numerator / denominator)


@dataclass(slots=True)
class Words:
    u: np.ndarray
    i: np.ndarray
    f: np.ndarray

    def __init__(self, count: int) -> None:
        self.u = np.zeros(count, dtype=np.uint32)
        self.i = self.u.view(np.int32)
        self.f = self.u.view(np.float32)


@dataclass(slots=True)
class StarParticleSettings:
    w: Words
    color_keys: Words
    size_keys: Words
    forces: Words
    path: Words
    curve: Words
    screen_space: bool = False
    screen_trails_count: int = 0
    screen_trails_bounds: np.ndarray | None = None


@dataclass(slots=True)
class StarParticleState:
    settings: StarParticleSettings
    capacity: int
    pool: Words
    forces: np.ndarray
    trails: np.ndarray
    free_head: int
    live_head: int
    draw_data: np.ndarray | None
    spawned: int
    age: float
    seed: int
    since_emit: float
    emit_wait: float
    fraction: float
    emit_state: int
    warmed: bool
    path_velocity: np.ndarray
    path_previous: np.ndarray
    path_delta: np.ndarray
    path_index: int
    path_time: float
    frame_columns: int
    frame_rows: int
    frame_count: int
    frame_duration: float
    frame_step_u: float
    frame_step_v: float
    size_half: np.ndarray
    emitter_history: np.ndarray | None
    emitter_tangent: np.ndarray | None
    emitter_samples: int


def _table(node: Any, settings: int, count_word: int, stride: int) -> Words:
    graph = node.scene.graph
    count = graph.u32(settings + count_word * 4)
    head = None if count == 0 else graph.pointer(settings + count_word * 4 + 4)
    if count != 0 and head is None:
        _fail("particle node with a missing key table")
    words = Words(count * stride)
    assert head is not None or count == 0
    for index in range(count * stride):
        words.u[index] = graph.u32(head + index * 4)  # type: ignore[operator]
    return words


def _validate_force_tables(settings: StarParticleSettings, screen: bool) -> None:
    forces = settings.forces
    for index in range(len(forces.u) // _FORCE_WORDS):
        at = index * _FORCE_WORDS
        kind = int(forces.i[at + 8])
        force_frame = int(forces.u[at + 11]) if screen else int(forces.i[at + 11])
        if (
            kind < 0
            or kind > 3
            or (kind == 0 and force_frame > 1)
            or (kind == 3 and int(forces.u[at + 11]) > 2)
            or (
                kind == 3
                and not (
                    float(forces.f[at + 12]) > _EPSILON
                    and math.isfinite(float(forces.f[at + 12]))
                )
            )
        ):
            _fail(
                "2D particle force kind or frame" if screen else "particle force frame"
            )


def read_star_particle_settings(node: Any) -> StarParticleSettings:
    graph = node.scene.graph
    at = node.record.settings
    if at is None:
        _fail("particle node without settings")
    w = Words(_SETTINGS_WORDS)
    for index in range(_SETTINGS_WORDS):
        w.u[index] = graph.u32(at + index * 4)
    settings = StarParticleSettings(
        w=w,
        color_keys=_table(node, at, 0, _COLOR_KEY_WORDS),
        size_keys=_table(node, at, 2, _SIZE_KEY_WORDS),
        forces=_table(node, at, 4, _FORCE_WORDS),
        path=_table(node, at, 6, _PATH_WORDS),
        curve=_table(node, at, 8, 2),
    )
    if int(w.u[0]) < 1 or int(w.u[2]) < 1 or int(w.u[8]) < 1:
        _fail("particle node without key tables")
    if int(w.u[18]) > 2:
        _fail(f"particle random mode {int(w.i[18])}")
    if int(w.i[19]) not in {5, 6, 7}:
        _fail(f"particle draw type {int(w.i[19])}")
    if int(w.i[12]) not in {0, 1, 2, 3, 6}:
        _fail(f"particle emitter shape {int(w.i[12])}")
    if int(w.u[6]) < 1:
        _fail("particle emitter without a path key")
    if int(w.i[22]) not in {0, 1}:
        _fail(f"particle initial emit state {int(w.i[22])}")
    if int(w.u[30]) > 11:
        _fail(f"particle death condition {int(w.i[30])}")
    if int(w.i[28]) < 0 or int(w.i[28]) > 2:
        _fail(f"particle limit mode {int(w.i[28])}")
    if int(w.i[21]) < 1:
        _fail("particle node without capacity")
    for index in range(int(w.u[0])):
        kind = int(settings.color_keys.i[index * _COLOR_KEY_WORDS])
        if kind not in {0, 1, 4}:
            _fail(f"particle colour key kind {kind}")
    for index in range(int(w.u[2])):
        kind = int(settings.size_keys.i[index * _SIZE_KEY_WORDS])
        if kind not in {0, 4}:
            _fail(f"particle size key kind {kind}")
    _validate_force_tables(settings, False)
    return settings


def read_screen_particle_settings(node: Any) -> StarParticleSettings:
    graph = node.scene.graph
    at = node.record.settings
    if at is None:
        _fail("particle node without settings")
    source = Words(56)
    for index in range(56):
        source.u[index] = graph.u32(at + index * 4)
    w = Words(_SETTINGS_WORDS)
    w.u[0:10] = source.u[0:10]
    w.u[12:19] = source.u[10:17]
    w.i[21] = source.i[17]
    w.i[22] = source.i[18]
    w.u[23:40] = source.u[19:36]
    w.u[42:55] = source.u[36:49]
    w.i[18] = source.i[16]
    settings = StarParticleSettings(
        w=w,
        color_keys=_table(node, at, 0, _COLOR_KEY_WORDS),
        size_keys=_table(node, at, 2, _SIZE_KEY_WORDS),
        forces=_table(node, at, 4, _FORCE_WORDS),
        path=_table(node, at, 6, _PATH_WORDS),
        curve=_table(node, at, 8, 2),
        screen_space=True,
        screen_trails_count=int(source.u[48]),
        screen_trails_bounds=source.f[49:56].copy(),
    )
    if int(w.u[0]) < 1 or int(w.u[2]) < 1 or int(w.u[8]) < 1 or int(w.u[6]) < 1:
        _fail("2D particle node with unsupported key tables")
    if int(w.u[18]) > 2:
        _fail(f"2D particle random mode {int(w.i[18])}")
    if int(w.i[12]) not in {2, 3, 6}:
        _fail(f"2D particle emitter shape {int(w.i[12])}")
    if int(w.u[17]) > 2:
        _fail(f"2D particle coordinate mode {int(w.i[17])}")
    if int(w.u[30]) > 11:
        _fail(f"2D particle death condition {int(w.i[30])}")
    if int(w.u[28]) > 2 or int(w.u[22]) > 1 or int(w.i[21]) < 1:
        _fail("2D particle node with unsupported emission limits")
    for index in range(int(w.u[0])):
        kind = int(settings.color_keys.i[index * _COLOR_KEY_WORDS])
        if kind not in {0, 1, 4}:
            _fail("2D particle colour key kind")
    for index in range(int(w.u[2])):
        kind = int(settings.size_keys.i[index * _SIZE_KEY_WORDS])
        if kind not in {0, 4}:
            _fail("2D particle size key kind")
    if int(w.i[49]) not in {0, 1, 10} or int(w.i[47]) < 1:
        _fail("2D particle node with unsupported frame animation")
    _validate_force_tables(settings, True)
    return settings


def _focal_length(field_of_view_code: int) -> float:
    half = f32(
        f32(math.trunc(f32(f32(field_of_view_code) * 0.5))) * _ANGLE_CODE_TO_RADIANS
    )
    tangent = f32(math.tan(half))
    return _ratio(_SCREEN_HEIGHT, f32(tangent + tangent))


def set_star_particle_view(
    scene: Any,
    view: np.ndarray | None,
    field_of_view_code: int = _DEFAULT_FIELD_OF_VIEW_CODE,
) -> None:
    held = scene_state(
        scene,
        _VIEW_KEY,
        lambda: {"view": None, "focal": 0.0},
    )
    held["view"] = view
    held["focal"] = _focal_length(field_of_view_code)


def _view_of(scene: Any) -> dict[str, Any]:
    held = scene_state(
        scene,
        _VIEW_KEY,
        lambda: {"view": None, "focal": 0.0},
    )
    if held["view"] is not None:
        return {"view": held["view"], "focal": held["focal"]}
    camera = scene_camera(scene)
    return {
        "view": display_camera_matrix(scene),
        "focal": _focal_length(camera.get("fov_code", _DEFAULT_FIELD_OF_VIEW_CODE)),
        "parallel": camera.get("parallel", False),
    }


def _angle_of(cosine: float) -> int:
    try:
        value = f32(f32(math.acos(cosine)) * _RADIANS_TO_CODE)
    except ValueError:
        # JavaScript Math.acos 对定义域外输入返回 NaN；上游把该值折成 Int32 最小值。
        return -2147483648
    return -2147483648 if math.isnan(value) else math.trunc(value)


def _screen_aligned_angle(vx: float, vy: float) -> int:
    x = f32(vx)
    y = f32(-vy)
    length = f32(f32(y * y) + f32(x * x))
    if abs(length) >= _EPSILON and abs(f32(length - 1.0)) >= _EPSILON:
        inverse = f32(1.0 / f32(math.sqrt(length)))
        x = f32(x * inverse)
        y = f32(y * inverse)
    return _i32(_angle_of(y) + 0x8000) if x <= 0.0 else _angle_of(f32(-y))


def _aligned_angle(
    state: StarParticleState,
    world: np.ndarray,
    camera: dict[str, Any],
    position: np.ndarray,
    at: int,
    vx: float,
    vy: float,
    vz: float,
) -> int:
    x, y, z = (
        float(position[at]),
        float(position[at + 1]),
        float(position[at + 2]),
    )
    dx, dy, dz = vx, vy, vz
    if int(state.settings.w.i[17]) < 2:
        matrix = world
        wy = f32(
            f32(f32(f32(matrix[1] * x) + f32(matrix[5] * y)) + f32(matrix[9] * z))
            + matrix[13]
        )
        wz = f32(
            f32(f32(f32(matrix[2] * x) + f32(matrix[6] * y)) + f32(matrix[10] * z))
            + matrix[14]
        )
        wx = f32(
            f32(f32(f32(matrix[4] * y) + f32(x * matrix[0])) + f32(matrix[8] * z))
            + matrix[12]
        )
        ty = f32(f32(f32(matrix[1] * vx) + f32(matrix[5] * vy)) + f32(matrix[9] * vz))
        tz = f32(f32(f32(matrix[2] * vx) + f32(matrix[6] * vy)) + f32(matrix[10] * vz))
        tx = f32(
            f32(f32(f32(matrix[4] * vy) + f32(vx * matrix[0])) + f32(matrix[8] * vz))
        )
        x, y, z, dx, dy, dz = wx, wy, wz, tx, ty, tz
    view = camera["view"]

    def project(px: float, py: float, pz: float) -> tuple[float, float]:
        vxp = f32(
            f32(f32(f32(view[4] * py) + f32(view[0] * px)) + f32(view[8] * pz))
            + view[12]
        )
        vyp = f32(
            f32(f32(f32(view[1] * px) + f32(view[5] * py)) + f32(view[9] * pz))
            + view[13]
        )
        vzp = f32(
            f32(f32(f32(view[2] * px) + f32(view[6] * py)) + f32(view[10] * pz))
            + view[14]
        )
        inverse = 0.0 if abs(vzp) <= _EPSILON else f32(-1.0 / vzp)
        scale = 1.0 if camera.get("parallel") else f32(inverse * camera["focal"])
        return (
            f32(f32(vxp * scale) + f32(_SCREEN_WIDTH * 0.5)),
            f32(_SCREEN_HEIGHT * 0.5 + f32(vyp * f32(-scale))),
        )

    behind = project(f32(x - dx), f32(y - dy), f32(z - dz))
    ahead = project(x, y, z)
    ox = f32(ahead[0] - behind[0])
    oy = f32(ahead[1] - behind[1])
    length = f32(f32(ox * ox) + f32(oy * oy))
    if abs(length) >= _EPSILON and abs(f32(length - 1.0)) >= _EPSILON:
        inverse = f32(1.0 / f32(math.sqrt(length)))
        ox = f32(ox * inverse)
        oy = f32(oy * inverse)
    return _angle_of(f32(-oy)) if ox <= 0.0 else _i32(_angle_of(oy) + 0x8000)


def _int_range(
    node: Any,
    first: int,
    second: int,
    state: StarParticleState,
    slot: int,
) -> int:
    if int(state.settings.w.i[18]) != 0:
        return math.trunc(seeded_value(state.seed + slot, f32(first), f32(second)))
    if first == second:
        return first
    return _i32(first + node.scene.random.int_below(abs(_i32(second - first))))


def _float_range(
    node: Any,
    first: float,
    second: float,
    state: StarParticleState,
    slot: int,
) -> float:
    return (
        node.scene.random.float_range(first, second)
        if int(state.settings.w.i[18]) == 0
        else seeded_value(state.seed + slot, first, second)
    )


def _particle_seed(node: Any, settings: StarParticleSettings) -> int:
    mode = int(settings.w.i[18])
    if mode == 0:
        return 0
    base = node.scene.graph.u32(node.record.offset + 36)
    return (
        base + (int(node.ordinal) if mode == 1 else math.trunc(float(node.birth)))
    ) & 0xFFFFFFFF


def _lerp(first: float, second: float, amount: float) -> float:
    return f32(f32(f32(1.0 - amount) * first) + f32(second * amount))


def _channel(color: int, byte: int) -> int:
    return (_u32(color) >> (byte * 8)) & 255


def _lerp_color(first: int, second: int, amount: float) -> int:
    if _u32(first) == _u32(second):
        return second
    output = 0
    for byte in range(4):
        value = _i32(
            _lerp(
                float(_channel(first, byte)),
                float(_channel(second, byte)),
                amount,
            )
        )
        output |= (value & 255) << (byte * 8)
    return _u32(output)


def _random_color(node: Any, first: int, second: int) -> int:
    def pick(byte: int) -> int:
        x, y = _channel(first, byte), _channel(second, byte)
        low, high = min(x, y), max(x, y)
        return low if low == high else low + node.scene.random.int_below(high - low)

    c2, c1, c0, c3 = pick(2), pick(1), pick(0), pick(3)
    return _u32(c0 | (c1 << 8) | (c2 << 16) | (c3 << 24))


def _blend_color(node_color: int, key: int, mode: int) -> int:
    def per_byte(operation: Any) -> int:
        output = 0
        for byte in range(4):
            output |= (
                operation(_channel(node_color, byte), _channel(key, byte)) & 255
            ) << (byte * 8)
        return _u32(output)

    if mode == 0:
        return key
    if mode == 1:
        return per_byte(lambda a, b: min(a + b, 255))
    if mode == 2:
        return per_byte(lambda a, b: max(a - b, 0))
    if mode == 3:
        return per_byte(lambda a, b: (a + b) >> 1)
    if mode == 4:
        return per_byte(lambda a, b: math.floor(a * b / 255.0))
    if mode == 5:
        return node_color
    if mode == 6:
        return _u32((node_color & 0xFFFFFF) | (key & 0xFF000000))
    if mode == 7:
        return _u32((key & 0xFFFFFF) | (node_color & 0xFF000000))
    return 0xFFFFFFFF


def _color_of(node: Any) -> int:
    colour = nth_element(node, _COLOR_ELEMENT, 0)
    return colour.color if isinstance(colour, ColorElement) else 0xFFFFFFFF


def _half_rate_emitter(node: Any) -> bool:
    flags = int(node.record.flags)
    if node.parent is not None and node.parent.record is not None:
        flags |= int(node.parent.record.flags)
    return (flags & 0x800) != 0


def _select_path_velocity(node: Any, state: StarParticleState) -> None:
    path = state.settings.path.f
    at = state.path_index * _PATH_WORDS
    slot = 19 if state.settings.screen_space else 20
    z = _float_range(node, float(path[at + 2]), float(path[at + 6]), state, slot + 2)
    y = _float_range(node, float(path[at + 1]), float(path[at + 5]), state, slot + 1)
    x = _float_range(node, float(path[at]), float(path[at + 4]), state, slot)
    state.path_velocity[state.path_index * 3 : state.path_index * 3 + 3] = (x, y, z)


def _create_state(node: Any, settings: StarParticleSettings) -> StarParticleState:
    w = settings.w
    size_scale = 1.0 if settings.screen_space else 0.5
    capacity = int(w.i[21]) * (
        2 if not settings.screen_space and _half_rate_emitter(node) else 1
    )
    force_count = int(w.u[4])
    pool = Words(capacity * PARTICLE_WORDS)
    forces = np.zeros(capacity * force_count * _FORCE_SLOT_WORDS, dtype=np.float32)
    for particle in range(capacity):
        pool.u[particle * PARTICLE_WORDS + _SLOT] = particle
        for word in (3, 15, 19, 23):
            pool.f[particle * PARTICLE_WORDS + word] = 1.0
        for index in range(force_count):
            at = (particle * force_count + index) * _FORCE_SLOT_WORDS
            forces[at + 3] = 1.0
            forces[at + 4] = settings.forces.f[index * _FORCE_WORDS + 12]
        pool.i[particle * PARTICLE_WORDS + _NEXT] = (
            particle + 1 if particle + 1 < capacity else -1
        )
    frame_columns = int(w.i[47])
    frame_rows = frame_columns if int(w.i[48]) < 1 else int(w.i[48])
    frame_count = int(w.i[50])
    if frame_count > frame_rows * frame_columns or frame_count < 0:
        frame_count = frame_rows * frame_columns - 1
    frame_duration = float(w.f[51])
    if frame_duration < 0.0:
        frame_duration = 0.0 if frame_count < 1 else f32(float(w.f[31]) / frame_count)
    state = StarParticleState(
        settings=settings,
        capacity=capacity,
        pool=pool,
        forces=forces,
        trails=np.zeros(
            capacity
            * (
                settings.screen_trails_count
                if settings.screen_trails_count
                else int(w.u[54])
            )
            * 4,
            dtype=np.float32,
        ),
        free_head=0,
        live_head=-1,
        draw_data=None,
        spawned=0,
        age=0.0,
        seed=_particle_seed(node, settings),
        since_emit=float(w.f[24]),
        emit_wait=0.0,
        fraction=0.0,
        emit_state=int(w.i[22]),
        warmed=int(w.i[23]) <= 0,
        path_velocity=np.zeros(int(w.u[6]) * 3, dtype=np.float32),
        path_previous=np.zeros(3, dtype=np.float32),
        path_delta=np.zeros(3, dtype=np.float32),
        path_index=0,
        path_time=float(settings.path.f[8]),
        frame_columns=frame_columns,
        frame_rows=frame_rows,
        frame_count=frame_count,
        frame_duration=frame_duration,
        frame_step_u=_ratio(1.0, float(frame_columns)),
        frame_step_v=_ratio(1.0, float(frame_rows)),
        size_half=np.asarray(
            [
                f32(float(w.f[32]) * size_scale),
                f32(float(w.f[33]) * size_scale),
                f32(float(w.f[34]) * size_scale),
                f32(float(w.f[35]) * size_scale),
            ],
            dtype=np.float32,
        ),
        emitter_history=(np.zeros(9, dtype=np.float32) if int(w.i[12]) == 6 else None),
        emitter_tangent=(np.zeros(3, dtype=np.float32) if int(w.i[12]) == 6 else None),
        emitter_samples=0,
    )
    state.emit_wait = (
        float(w.f[24])
        if float(w.f[25]) <= -1.0
        else _float_range(node, float(w.f[25]), float(w.f[24]), state, 0)
    )
    for at in range(3, len(state.trails), 4):
        state.trails[at] = 1.0
    if settings.screen_space and settings.screen_trails_bounds is not None:
        bounds = settings.screen_trails_bounds
        for particle in range(capacity):
            for trail in range(settings.screen_trails_count):
                at = (particle * settings.screen_trails_count + trail) * 4
                slot = particle + trail + 1
                state.trails[at + 2] = _float_range(
                    node, float(bounds[6]), float(bounds[2]), state, slot + 2
                )
                state.trails[at + 1] = _float_range(
                    node, float(bounds[5]), float(bounds[1]), state, slot + 1
                )
                state.trails[at] = _float_range(
                    node, float(bounds[4]), float(bounds[0]), state, slot
                )
                state.trails[at + 3] = 1.0
    _select_path_velocity(node, state)
    state.path_previous[:3] = state.path_velocity[:3]
    return state


def _path_step(node: Any, state: StarParticleState, output: np.ndarray) -> None:
    delta = float(node.delta)
    if int(state.settings.w.u[6]) == 1:
        for axis in range(3):
            output[axis] = f32(float(state.path_velocity[axis]) * delta)
        return
    at = state.path_index * _PATH_WORDS
    path = state.settings.path
    duration = float(path.f[at + 8])
    if int(path.i[at + 9]) == 0:
        weight = (
            min(f32(state.path_time / duration), 1.0) if duration > _EPSILON else 1.0
        )
        velocity = state.path_index * 3
        for axis in range(3):
            previous = f32(float(state.path_previous[axis]) * f32(1.0 - weight))
            current = f32(float(state.path_velocity[velocity + axis]) * weight)
            output[axis] = (
                f32(current + previous) if axis == 0 else f32(previous + current)
            )
    if state.path_time >= duration:
        state.path_index = (state.path_index + 1) % int(state.settings.w.u[6])
        state.path_time = 0.0
        state.path_previous[:] = output
        _select_path_velocity(node, state)
    for axis in range(3):
        output[axis] = f32(float(output[axis]) * delta)
    state.path_time = f32(state.path_time + delta)


def _normalise(vector: np.ndarray, at: int) -> None:
    length = f32(
        f32(f32(vector[at] * vector[at]) + f32(vector[at + 1] * vector[at + 1]))
        + f32(vector[at + 2] * vector[at + 2])
    )
    if not (abs(length) >= _EPSILON) or not (abs(f32(length - 1.0)) >= _EPSILON):
        return
    inverse = f32(1.0 / f32(math.sqrt(length)))
    vector[at] = f32(inverse * vector[at])
    vector[at + 1] = f32(inverse * vector[at + 1])
    vector[at + 2] = f32(inverse * vector[at + 2])


def _oscillating_color(first: int, second: int, angle: int) -> int:
    sine = _sin(angle)
    color = 0
    for shift in range(0, 32, 8):
        low = (first >> shift) & 255
        high = (second >> shift) & 255
        value = math.trunc(
            f32(f32(f32((high - low) * 0.5) * sine) + f32((low + high) * 0.5))
        )
        color |= (value & 255) << shift
    return _u32(color)


def _eval_color_key(
    node: Any, state: StarParticleState, particle: int, key: int
) -> None:
    pool, settings = state.pool, state.settings
    keys = settings.color_keys
    base = particle * PARTICLE_WORDS
    at = key * _COLOR_KEY_WORDS
    if int(keys.i[at]) == 1:
        if int(pool.u[base + _FLAGS]) & _FRESH_COLOR:
            pool.u[base + _BASE_COLOR] = _random_color(
                node,
                int(keys.u[key * _COLOR_KEY_WORDS + 2]),
                int(keys.u[key * _COLOR_KEY_WORDS + 1]),
            )
            pool.u[base + _FLAGS] &= 0xFFFFFFFF ^ _FRESH_COLOR
    elif int(keys.i[at]) == 4:
        period = f32(max(float(keys.f[at + 5]), 0.0))
        phase = 0.0
        if abs(period) > _EPSILON:
            phase = f32(
                f32(math.fmod(float(pool.f[base + _COLOR_TIME]), period)) / period
            )
        total = f32(float(keys.f[at + 6]) + f32(phase * 360.0))
        degrees = (
            total
            if total <= 360.0
            else f32(total - f32(math.trunc(math.trunc(total) / 360.0) * 360.0))
        )
        angle = math.trunc(f32(degrees * _DEGREES_TO_CODE))
        pool.u[base + _BASE_COLOR] = _oscillating_color(
            int(keys.u[at + 2]), int(keys.u[at + 1]), angle
        )
    else:
        pool.u[base + _BASE_COLOR] = keys.u[at + 1]


def _eval_size_key(state: StarParticleState, particle: int, key: int) -> None:
    pool = state.pool
    keys = state.settings.size_keys
    base = particle * PARTICLE_WORDS
    at = key * _SIZE_KEY_WORDS
    if int(keys.i[at]) == 4:
        dx = f32(float(keys.f[at + 1]) - float(keys.f[at + 3]))
        dy = f32(float(keys.f[at + 2]) - float(keys.f[at + 4]))
        period = f32(max(float(keys.f[at + 6]), 0.0))
        phase = 0.0
        if abs(period) > _EPSILON:
            phase = f32(
                f32(math.fmod(float(pool.f[base + _SIZE_TIME]), period)) / period
            )
        total = f32(float(keys.f[at + 7]) + f32(phase * 360.0))
        degrees = (
            total
            if total <= 360.0
            else f32(total - f32(math.trunc(math.trunc(total) / 360.0) * 360.0))
        )
        angle = math.trunc(f32(degrees * _DEGREES_TO_CODE))
        wave = f32(_sin(angle) + 1.0)
        pool.f[base + _SIZE_X_NOW] = f32(f32(f32(wave * dx) * 0.5) + keys.f[at + 3])
        pool.f[base + _SIZE_Y_NOW] = f32(f32(f32(wave * dy) * 0.5) + keys.f[at + 4])
    else:
        pool.f[base + _SIZE_X_NOW] = keys.f[at + 1]
        pool.f[base + _SIZE_Y_NOW] = keys.f[at + 2]


def _update_color(
    node: Any, state: StarParticleState, particle: int, node_color: int
) -> None:
    pool, settings = state.pool, state.settings
    keys, w = settings.color_keys, settings.w
    base = particle * PARTICLE_WORDS
    count = int(w.u[0])
    key = int(pool.i[base + _COLOR_INDEX])
    color: int
    if count > 1:
        time = float(pool.f[base + _COLOR_TIME])
        duration = float(keys.f[key * _COLOR_KEY_WORDS + 4])
        if time >= duration:
            pool.u[base + _FLAGS] |= _FRESH_COLOR
            pool.u[base + _PREVIOUS_COLOR] = pool.u[base + _BASE_COLOR]
            pool.i[base + _COLOR_INDEX] = key + 1
            pool.f[base + _COLOR_TIME] = f32(time - duration)
            if key + 1 >= count:
                if int(w.i[44]) != 0:
                    pool.i[base + _COLOR_INDEX] = 0
                else:
                    pool.f[base + _COLOR_TIME] = duration
                    pool.i[base + _COLOR_INDEX] = count - 1
            key = int(pool.i[base + _COLOR_INDEX])
        _eval_color_key(node, state, particle, key)
        color = int(pool.u[base + _BASE_COLOR])
        if int(keys.i[key * _COLOR_KEY_WORDS + 3]) == 1:
            span = f32(float(keys.f[key * _COLOR_KEY_WORDS + 4]))
            if span <= _EPSILON:
                color = int(pool.u[base + _PREVIOUS_COLOR])
            else:
                amount = f32(float(pool.f[base + _COLOR_TIME]) / span)
                if amount < 1.0:
                    color = _lerp_color(
                        int(pool.u[base + _PREVIOUS_COLOR]),
                        int(pool.u[base + _BASE_COLOR]),
                        amount,
                    )
    else:
        _eval_color_key(node, state, particle, key)
        color = int(pool.u[base + _BASE_COLOR])
    pool.u[base + _COLOR] = _blend_color(node_color, color, int(w.i[43]))


def _update_size(state: StarParticleState, particle: int) -> None:
    pool, settings = state.pool, state.settings
    keys, w = settings.size_keys, settings.w
    base = particle * PARTICLE_WORDS
    count = int(w.u[2])
    key = int(pool.i[base + _SIZE_INDEX])
    if count <= 1:
        _eval_size_key(state, particle, key)
        pool.f[base + _SIZE_X] = f32(
            float(pool.f[base + _SIZE_X_NOW]) * float(pool.f[base + _SCALE_X])
        )
        pool.f[base + _SIZE_Y] = f32(
            float(pool.f[base + _SIZE_Y_NOW]) * float(pool.f[base + _SCALE_Y])
        )
        return
    time = float(pool.f[base + _SIZE_TIME])
    duration = float(keys.f[key * _SIZE_KEY_WORDS + 5])
    if time >= duration:
        pool.f[base + _SIZE_X_PREVIOUS] = pool.f[base + _SIZE_X_NOW]
        pool.f[base + _SIZE_Y_PREVIOUS] = pool.f[base + _SIZE_Y_NOW]
        pool.i[base + _SIZE_INDEX] = key + 1
        pool.f[base + _SIZE_TIME] = f32(time - duration)
        if key + 1 >= count:
            if int(w.i[46]) != 0:
                pool.i[base + _SIZE_INDEX] = 0
            else:
                pool.f[base + _SIZE_TIME] = duration
                pool.i[base + _SIZE_INDEX] = count - 1
        key = int(pool.i[base + _SIZE_INDEX])
    _eval_size_key(state, particle, key)
    span = f32(float(keys.f[key * _SIZE_KEY_WORDS + 5]))
    if span <= _EPSILON:
        amount = 0.0
    else:
        ratio = f32(float(pool.f[base + _SIZE_TIME]) / span)
        amount = f32(max(ratio, 0.0)) if ratio <= 1.0 else 1.0
    pool.f[base + _SIZE_X] = f32(
        _lerp(
            float(pool.f[base + _SIZE_X_PREVIOUS]),
            float(pool.f[base + _SIZE_X_NOW]),
            amount,
        )
        * float(pool.f[base + _SCALE_X])
    )
    pool.f[base + _SIZE_Y] = f32(
        _lerp(
            float(pool.f[base + _SIZE_Y_PREVIOUS]),
            float(pool.f[base + _SIZE_Y_NOW]),
            amount,
        )
        * float(pool.f[base + _SCALE_Y])
    )


def _set_frame_rect(state: StarParticleState, particle: int) -> None:
    pool = state.pool
    base = particle * PARTICLE_WORDS
    index = int(pool.i[base + _FRAME_INDEX])
    u0 = f32(f32(index % state.frame_columns) * state.frame_step_u)
    v0 = f32(f32(math.trunc(index / state.frame_columns)) * state.frame_step_v)
    pool.f[base + _UV_U0] = u0
    pool.f[base + _UV_V0] = v0
    pool.f[base + _UV_U1] = f32(state.frame_step_u + u0)
    pool.f[base + _UV_V1] = f32(state.frame_step_v + v0)


def _step_frame(node: Any, state: StarParticleState, particle: int) -> None:
    pool, w = state.pool, state.settings.w
    base = particle * PARTICLE_WORDS
    time = float(pool.f[base + _FRAME_TIME])
    if not (time >= state.frame_duration):
        return
    pool.f[base + _FRAME_TIME] = f32(time - state.frame_duration)
    mode = int(w.i[49])
    if mode >= 0:
        reset = True
        if mode <= 1:
            index = int(pool.i[base + _FRAME_INDEX]) + 1
            pool.i[base + _FRAME_INDEX] = index
            if index <= state.frame_count:
                reset = False
            elif int(w.i[52]) == 0:
                pool.i[base + _FRAME_INDEX] = index - 1
                reset = False
        elif mode == 10:
            current = int(pool.i[base + _FRAME_INDEX])
            if state.frame_count > 0 if state.settings.screen_space else current > 0:
                pick = node.scene.random.int_below(state.frame_count - 1)
                pool.i[base + _FRAME_INDEX] = pick
                if pick < current:
                    reset = False
                else:
                    pool.i[base + _FRAME_INDEX] = pick + 1
                    if pick + 1 <= state.frame_count:
                        reset = False
        else:
            reset = False
        if reset:
            pool.i[base + _FRAME_INDEX] = 0
    _set_frame_rect(state, particle)


def _retire(state: StarParticleState) -> None:
    pool = state.pool
    particle = state.live_head
    while particle >= 0:
        base = particle * PARTICLE_WORDS
        following = int(pool.i[base + _NEXT])
        if int(pool.u[base + _FLAGS]) & _DEAD:
            previous = int(pool.i[base + _PREVIOUS])
            if previous >= 0:
                pool.i[previous * PARTICLE_WORDS + _NEXT] = following
            if following >= 0:
                pool.i[following * PARTICLE_WORDS + _PREVIOUS] = previous
            if particle == state.live_head:
                state.live_head = following
            pool.i[base + _NEXT] = state.free_head
            state.free_head = particle
        particle = following


def _update_particles(node: Any, state: StarParticleState) -> None:
    pool, settings = state.pool, state.settings
    w = settings.w
    delta = float(node.delta)
    node_color = _color_of(node)
    world = node.world
    force_count = int(w.u[4])
    path = state.path_delta
    path.fill(0.0)
    if int(w.u[6]) > 0:
        _path_step(node, state, path)
    scale_x = 1.0
    scale_y = 1.0
    scaled = int(w.i[45]) != 0
    if scaled:
        scale_x = f32(
            math.sqrt(
                f32(
                    f32(f32(world[0] * world[0]) + f32(world[1] * world[1]))
                    + f32(world[2] * world[2])
                )
            )
        )
        scale_y = f32(
            math.sqrt(
                f32(
                    f32(f32(world[4] * world[4]) + f32(world[5] * world[5]))
                    + f32(world[6] * world[6])
                )
            )
        )
    pf = pool.f
    aligned = (
        _view_of(node.scene)
        if not settings.screen_space and int(w.i[42]) != 0 and int(w.i[40]) != 0
        else None
    )
    particle = state.live_head
    while particle >= 0:
        base = particle * PARTICLE_WORDS
        pf[base : base + 3] = (0.0, 0.0, 0.0)
        pf[base + 3] = 1.0
        ax = ay = az = 0.0
        age = float(pf[base + _AGE])
        for index in range(force_count):
            start = float(settings.forces.f[index * _FORCE_WORDS + 9])
            gate_age = float(pf[_AGE]) if settings.screen_space else age
            if not (start <= gate_age):
                continue
            at = (particle * force_count + index) * _FORCE_SLOT_WORDS
            kind = int(settings.forces.i[index * _FORCE_WORDS + 8])
            if kind in {0, 2}:
                ax = f32(ax + f32(float(state.forces[at]) * delta))
                ay = f32(ay + f32(float(state.forces[at + 1]) * delta))
                az = f32(az + f32(float(state.forces[at + 2]) * delta))
            elif kind == 1:
                elapsed = f32(age - start)
                ax = f32(ax + f32(float(state.forces[at]) * elapsed))
                ay = f32(ay + f32(float(state.forces[at + 1]) * elapsed))
                az = f32(az + f32(float(state.forces[at + 2]) * elapsed))
            else:
                period = float(state.forces[at + 4])
                elapsed = f32(age - start)
                while elapsed >= period:
                    elapsed = f32(elapsed - period)
                phase = f32(f32(elapsed / period) * 360.0)
                for axis in range(3):
                    degrees = f32(float(state.forces[at + 5 + axis]) + phase)
                    if degrees > 360.0:
                        degrees = f32(
                            degrees
                            - f32(math.trunc(math.trunc(degrees) / 360.0) * 360.0)
                        )
                    angle = math.trunc(f32(degrees * _DEGREES_TO_CODE))
                    pf[base + axis] = f32(
                        float(pf[base + axis])
                        + f32(_sin(angle) * float(state.forces[at + axis]))
                    )
        for axis in range(3):
            pf[base + axis] = f32(
                float(pf[base + axis]) + float(pf[base + _START + axis])
            )
        curve = settings.curve
        if int(w.u[8]) < 2:
            scale = float(curve.f[0])
        else:
            curve_index = int(pool.i[base + _CURVE_INDEX])
            curve_time = float(pf[base + _CURVE_TIME])
            if curve_time > float(curve.f[2 * curve_index + 1]):
                while True:
                    curve_time = f32(curve_time - float(curve.f[2 * curve_index + 1]))
                    curve_index += 1
                    pool.i[base + _CURVE_INDEX] = curve_index
                    pf[base + _CURVE_TIME] = curve_time
                    if curve_index >= int(w.u[8]):
                        if int(w.i[53]) != 0:
                            curve_index = 1
                            pool.i[base + _CURVE_INDEX] = 1
                        else:
                            curve_index = int(w.u[8]) - 1
                            pool.i[base + _CURVE_INDEX] = curve_index
                            curve_time = float(curve.f[2 * curve_index + 1])
                            pf[base + _CURVE_TIME] = curve_time
                    if not (curve_time > float(curve.f[2 * curve_index + 1])):
                        break
            scale = _lerp(
                float(curve.f[2 * curve_index - 2]),
                float(curve.f[2 * curve_index]),
                _ratio(
                    float(pf[base + _CURVE_TIME]),
                    float(curve.f[2 * curve_index + 1]),
                ),
            )
        vx, vy, vz = f32(ax * scale), f32(ay * scale), f32(az * scale)
        pf[base + _OFFSET] = f32(vx + float(pf[base + _OFFSET]))
        pf[base + _OFFSET + 1] = f32(float(pf[base + _OFFSET + 1]) + vy)
        pf[base + _OFFSET + 2] = f32(float(pf[base + _OFFSET + 2]) + vz)
        if int(w.u[6]) > 0:
            pf[base + _OFFSET] = f32(float(path[0]) + float(pf[base + _OFFSET]))
            pf[base + _OFFSET + 1] = f32(float(path[1]) + float(pf[base + _OFFSET + 1]))
            pf[base + _OFFSET + 2] = f32(float(path[2]) + float(pf[base + _OFFSET + 2]))
        pf[base] = f32(float(pf[base]) + float(pf[base + _OFFSET]))
        pf[base + 1] = f32(float(pf[base + _OFFSET + 1]) + float(pf[base + 1]))
        pf[base + 2] = f32(float(pf[base + _OFFSET + 2]) + float(pf[base + 2]))
        _update_color(node, state, particle, node_color)
        _update_size(state, particle)
        if scaled:
            pf[base + _SIZE_X] = f32(float(pf[base + _SIZE_X]) * scale_x)
            pf[base + _SIZE_Y] = f32(float(pf[base + _SIZE_Y]) * scale_y)
        if state.frame_count > 1:
            _step_frame(node, state, particle)
        death = int(w.i[30])
        threshold = float(w.f[31])
        expired = False
        if death == 1:
            expired = not (float(pf[base + _AGE]) < threshold)
        elif 4 <= death <= 9:
            position = float(pf[base + math.floor((death - 4) / 2)])
            expired = (
                not (position < threshold)
                if death % 2 == 0
                else not (threshold < position)
            )
        elif death in {10, 11}:
            distance = f32(
                f32(
                    f32(
                        f32(
                            f32(float(pf[base]) * float(pf[base])) + float(pf[base + 1])
                        )
                        + float(pf[base + 1])
                    )
                    + float(pf[base + 2])
                )
                + float(pf[base + 2])
            )
            limit = f32(threshold * threshold)
            expired = not (distance < limit) if death == 10 else not (limit < distance)
        if expired:
            pool.u[base + _FLAGS] |= _DEAD
        if settings.screen_space and int(w.i[42]) != 0:
            pool.i[base + _ANGLE] = _screen_aligned_angle(vx, vy)
        elif aligned is not None:
            pool.i[base + _ANGLE] = _aligned_angle(
                state,
                world,
                aligned,
                pf,
                base,
                vx,
                vy,
                vz,
            )
        else:
            pool.i[base + _ANGLE] = _i32(
                int(pool.i[base + _ANGLE])
                + math.trunc(f32(f32(int(pool.i[base + _SPIN])) * delta))
            )
        pf[base + _AGE] = f32(delta + float(pf[base + _AGE]))
        pf[base + _COLOR_TIME] = f32(delta + float(pf[base + _COLOR_TIME]))
        pf[base + _SIZE_TIME] = f32(delta + float(pf[base + _SIZE_TIME]))
        pf[base + _FRAME_TIME] = f32(delta + float(pf[base + _FRAME_TIME]))
        pf[base + _CURVE_TIME] = f32(delta + float(pf[base + _CURVE_TIME]))
        particle = int(pool.i[base + _NEXT])


def _spawn(
    node: Any,
    state: StarParticleState,
    ordinal: int,
    count: int,
) -> bool:
    pool, settings = state.pool, state.settings
    w = settings.w
    particle = state.free_head
    if particle < 0:
        return False
    base = particle * PARTICLE_WORDS
    state.free_head = int(pool.i[base + _NEXT])
    pf = pool.f
    delta = float(node.delta)
    if float(w.f[33]) >= 0.0:
        pf[base + _SCALE_X] = _float_range(
            node,
            float(state.size_half[1]),
            float(state.size_half[0]),
            state,
            ordinal + 5,
        )
    else:
        pf[base + _SCALE_X] = state.size_half[0]
    if float(w.f[34]) >= 0.0:
        if float(w.f[35]) >= 0.0:
            pf[base + _SCALE_Y] = _float_range(
                node,
                float(state.size_half[3]),
                float(state.size_half[2]),
                state,
                ordinal + 6,
            )
        else:
            pf[base + _SCALE_Y] = state.size_half[2]
    else:
        pf[base + _SCALE_Y] = pf[base + _SCALE_X]
    shape = int(w.i[12])
    direction = pf[base + _START : base + _START + 3]
    scratch = np.zeros(3, dtype=np.float32)
    if shape in {0, 1, 6}:
        pf[base + 23] = 0.0
        x = _float_range(node, -1.0, 1.0, state, ordinal + 7)
        y = _float_range(node, -1.0, 1.0, state, ordinal + 8)
        z = (
            0.0
            if settings.screen_space
            else _float_range(node, -1.0, 1.0, state, ordinal + 9)
        )
        scratch[:] = (x, y, z)
        _normalise(scratch, 0)
        speed = _float_range(node, float(w.f[14]), float(w.f[13]), state, ordinal + 10)
        direction[0] = f32(speed * scratch[0])
        direction[1] = f32(speed * scratch[1])
        direction[2] = f32(speed * scratch[2])
        if shape == 1:
            direction[1] = f32(abs(float(direction[1])))
    elif shape == 2:
        pf[base + 23] = 0.0
        direction[0] = f32(
            _float_range(node, 0.0, float(w.f[13]), state, ordinal + 7)
            - f32(float(w.f[13]) * 0.5)
        )
        direction[1] = f32(
            _float_range(node, 0.0, float(w.f[14]), state, ordinal + 8)
            - f32(float(w.f[14]) * 0.5)
        )
        direction[2] = (
            -1.0
            if settings.screen_space
            else f32(
                _float_range(node, 0.0, float(w.f[15]), state, ordinal + 9)
                - f32(float(w.f[15]) * 0.5)
            )
        )
    else:
        pf[base + 23] = 0.0
        radius = _float_range(node, float(w.f[14]), float(w.f[13]), state, ordinal + 10)
        angle = _int_range(node, 0, 0xFFFF, state, ordinal + 11)
        cosine = _sin(_i32(angle + 0x4000))
        direction[0] = f32(cosine * radius)
        direction[1 if settings.screen_space else 2] = f32(_sin(angle) * radius)
        direction[2 if settings.screen_space else 1] = (
            -1.0 if settings.screen_space else 0.0
        )
    if settings.screen_space:
        direction[2] = -1.0
    pf[base + _OFFSET : base + _OFFSET + 4] = (0.0, 0.0, 0.0, 1.0)
    pf[base + 12 : base + 16] = (0.0, 0.0, 0.0, 1.0)
    force_count = int(w.u[4])
    world = node.world
    for index in range(force_count):
        e = index * _FORCE_WORDS
        at = (particle * force_count + index) * _FORCE_SLOT_WORDS
        fr = settings.forces.f
        state.forces[at] = _float_range(
            node, float(fr[e]), float(fr[e + 4]), state, ordinal + 12 + index
        )
        state.forces[at + 1] = _float_range(
            node, float(fr[e + 1]), float(fr[e + 5]), state, ordinal + 13 + index
        )
        state.forces[at + 2] = (
            0.0
            if settings.screen_space
            else _float_range(
                node,
                float(fr[e + 2]),
                float(fr[e + 6]),
                state,
                ordinal + 14 + index,
            )
        )
        state.forces[at + 3] = 0.0
        kind = int(settings.forces.i[e + 8])
        if kind == 2:
            original = float(state.forces[at])
            state.forces[at] = pf[base + _START]
            state.forces[at + 1] = pf[base + _START + 1]
            state.forces[at + 2] = (
                0.0 if settings.screen_space else pf[base + _START + 2]
            )
            state.forces[at + 3] = pf[base + 23]
            unit = state.forces[at : at + 3]
            _normalise(unit, 0)
            state.forces[at] = f32(float(state.forces[at]) * original)
            state.forces[at + 1] = f32(float(state.forces[at + 1]) * original)
            state.forces[at + 2] = f32(float(state.forces[at + 2]) * original)
            pf[base + _OFFSET] = f32(
                float(pf[base + _OFFSET]) + f32(delta * float(state.forces[at]))
            )
            pf[base + _OFFSET + 1] = f32(
                float(pf[base + _OFFSET + 1]) + f32(float(state.forces[at + 1]) * delta)
            )
            pf[base + _OFFSET + 2] = f32(
                float(pf[base + _OFFSET + 2]) + f32(float(state.forces[at + 2]) * delta)
            )
        elif kind == 3:
            phase = int(settings.forces.i[e + 11])
            slot = ordinal + (14 if settings.screen_space else 15) + index
            if phase == 0:
                state.forces[at + 5 : at + 8] = 0.0
            elif phase == 1:
                degrees = _float_range(node, 0.0, 360.0, state, slot)
                state.forces[at + 5 : at + 8] = degrees
            else:
                for axis in range(3):
                    state.forces[at + 5 + axis] = _float_range(
                        node, 0.0, 360.0, state, slot + axis
                    )
        elif kind == 0:
            if int(settings.forces.i[e + 11]) == 1:
                x, y, z = (
                    float(state.forces[at]),
                    float(state.forces[at + 1]),
                    float(state.forces[at + 2]),
                )
                state.forces[at] = f32(
                    f32(f32(world[0] * x) + f32(world[4] * y)) + f32(world[8] * z)
                )
                state.forces[at + 1] = f32(
                    f32(f32(x * world[1]) + f32(y * world[5])) + f32(world[9] * z)
                )
                state.forces[at + 2] = f32(
                    f32(f32(world[2] * x) + f32(world[6] * y)) + f32(world[10] * z)
                )
            pf[base + _OFFSET] = f32(
                float(pf[base + _OFFSET]) + f32(delta * float(state.forces[at]))
            )
            pf[base + _OFFSET + 1] = f32(
                f32(float(state.forces[at + 1]) * delta) + float(pf[base + _OFFSET + 1])
            )
            pf[base + _OFFSET + 2] = f32(
                f32(float(state.forces[at + 2]) * delta) + float(pf[base + _OFFSET + 2])
            )
    if shape == 6:
        history = state.emitter_history
        assert history is not None
        if state.emitter_samples == 1:
            for axis in range(3):
                direction[axis] = f32(float(direction[axis]) + history[axis])
        else:
            ratio = f32(f32(ordinal + 1) / count)
            curve = f32(0.25 - f32(f32(ratio - 0.5) * f32(ratio - 0.5)))
            assert state.emitter_tangent is not None
            for axis in range(3):
                position = f32(
                    f32(float(history[axis]) * ratio)
                    + f32(float(history[axis + 3]) * f32(1.0 - ratio))
                )
                direction[axis] = f32(float(direction[axis]) + position)
                if curve > 0.0:
                    direction[axis] = f32(
                        float(direction[axis])
                        + f32(state.emitter_tangent[axis] * curve)
                    )
    elif int(w.i[17]) >= 2:
        y = float(pf[base + _START + 1])
        x = float(pf[base + _START])
        z = float(pf[base + _START + 2])
        nz = f32(f32(f32(world[2] * x) + f32(world[6] * y)) + f32(world[10] * z))
        nx = f32(f32(f32(world[4] * y) + f32(x * world[0])) + f32(world[8] * z))
        pf[base + _START + 1] = f32(
            f32(f32(f32(world[1] * x) + f32(world[5] * y)) + f32(world[9] * z))
            + world[13]
        )
        pf[base + _START + 2] = f32(nz + world[14])
        pf[base + _START] = f32(nx + world[12])
    pf[base : base + 3] = pf[base + _START : base + _START + 3]
    if settings.screen_space:
        pf[base + 3] = 1.0
    if settings.screen_space and int(w.i[42]) != 0:
        pool.i[base + _ANGLE] = _screen_aligned_angle(
            float(pf[base + _OFFSET]), float(pf[base + _OFFSET + 1])
        )
    elif int(w.i[42]) != 0 and int(w.i[40]) != 0:
        pool.i[base + _ANGLE] = _aligned_angle(
            state,
            world,
            _view_of(node.scene),
            pf,
            base,
            float(pf[base + _OFFSET]),
            float(pf[base + _OFFSET + 1]),
            float(pf[base + _OFFSET + 2]),
        )
    else:
        slot = 17 if settings.screen_space else 18
        pool.i[base + _ANGLE] = _int_range(
            node, int(w.i[37]), int(w.i[36]), state, ordinal + slot
        )
        pool.i[base + _SPIN] = _int_range(
            node, int(w.i[39]), int(w.i[38]), state, ordinal + slot + 1
        )
    pf[base + _OFFSET : base + _OFFSET + 4] = (0.0, 0.0, 0.0, 1.0)
    pf[base + 35] = 0.0
    pool.u[base + _SIZE_INDEX] = 0
    pf[base + _AGE] = delta
    pf[base + _COLOR_TIME] = delta
    pf[base + _SIZE_TIME] = 0.0
    pf[base + _FRAME_TIME] = delta
    pf[base + _CURVE_TIME] = 0.0
    pool.u[base + _CURVE_INDEX] = 1
    pool.u[base + _FLAGS] = _FRESH_COLOR
    keys = settings.color_keys
    color_count = int(w.u[0])
    node_color = _color_of(node)
    if color_count <= 1:
        _eval_color_key(node, state, particle, 0)
        color = int(pool.u[base + _BASE_COLOR])
    else:
        last = (color_count - 1) * _COLOR_KEY_WORDS
        if int(keys.i[last]) == 1:
            previous = _random_color(node, int(keys.u[last + 2]), int(keys.u[last + 1]))
        elif int(keys.i[last]) == 4:
            previous = (
                _lerp_color(int(keys.u[last + 2]), int(keys.u[last + 1]), 0.5)
                if settings.screen_space
                else _oscillating_color(
                    int(keys.u[last + 2]), int(keys.u[last + 1]), 0x8000
                )
            )
        else:
            previous = int(keys.u[last + 1])
        pool.u[base + _PREVIOUS_COLOR] = previous
        _eval_color_key(node, state, particle, 0)
        color = int(pool.u[base + _BASE_COLOR])
        if int(keys.i[3]) == 1:
            span = float(keys.f[4])
            if span > _EPSILON:
                color = _lerp_color(
                    int(pool.u[base + _PREVIOUS_COLOR]),
                    int(pool.u[base + _BASE_COLOR]),
                    f32(float(pf[base + _COLOR_TIME]) / span),
                )
    pool.u[base + _COLOR] = _blend_color(node_color, color, int(w.i[43]))
    sizes = settings.size_keys
    size_count = int(w.u[2])
    done = False
    if size_count > 1:
        pf[base + _SIZE_TIME] = sizes.f[(size_count - 1) * _SIZE_KEY_WORDS + 5]
        _eval_size_key(state, particle, size_count - 1)
        pool.f[base + _SIZE_X_PREVIOUS] = pool.f[base + _SIZE_X_NOW]
        pool.f[base + _SIZE_Y_PREVIOUS] = pool.f[base + _SIZE_Y_NOW]
        pf[base + _SIZE_TIME] = 0.0
        _eval_size_key(state, particle, 0)
        span = float(sizes.f[5])
        if span > _EPSILON:
            amount = f32(float(pf[base + _COLOR_TIME]) / span)
            pf[base + _SIZE_X] = f32(
                _lerp(
                    float(pf[base + _SIZE_X_PREVIOUS]),
                    float(pf[base + _SIZE_X_NOW]),
                    amount,
                )
                * float(pf[base + _SCALE_X])
            )
            pf[base + _SIZE_Y] = f32(
                _lerp(
                    float(pf[base + _SIZE_Y_PREVIOUS]),
                    float(pf[base + _SIZE_Y_NOW]),
                    amount,
                )
                * float(pf[base + _SCALE_Y])
            )
            done = True
    else:
        _eval_size_key(state, particle, 0)
    if not done:
        pf[base + _SIZE_X] = f32(
            float(pf[base + _SIZE_X_NOW]) * float(pf[base + _SCALE_X])
        )
        pf[base + _SIZE_Y] = f32(
            float(pf[base + _SIZE_Y_NOW]) * float(pf[base + _SCALE_Y])
        )
    pf[base + _SIZE_TIME] = delta
    if state.frame_count > 1 and int(w.i[49]) in {1, 10}:
        pool.i[base + _FRAME_INDEX] = node.scene.random.int_below(state.frame_count)
        _set_frame_rect(state, particle)
    else:
        pool.i[base + _FRAME_INDEX] = 0
        pf[base + _UV_U0] = 0.0
        pf[base + _UV_V0] = 0.0
        pf[base + _UV_U1] = state.frame_step_u
        pf[base + _UV_V1] = state.frame_step_v
    pool.i[base + _PREVIOUS] = -1
    pool.i[base + _NEXT] = state.live_head
    if state.live_head >= 0:
        pool.i[state.live_head * PARTICLE_WORDS + _PREVIOUS] = particle
    state.live_head = particle
    state.spawned += 1
    if int(w.i[28]) == 1 and state.spawned >= math.trunc(float(w.f[29])):
        state.emit_state = 0
    elif not settings.screen_space:
        matrix = node.world
        for trail in range(int(w.u[54])):
            at = (particle * int(w.u[54]) + trail) * 4
            x = node.scene.random.float_range(float(w.f[59]), float(w.f[55]))
            y = node.scene.random.float_range(float(w.f[60]), float(w.f[56]))
            z = node.scene.random.float_range(float(w.f[61]), float(w.f[57]))
            state.trails[at] = (
                f32(f32(f32(x * matrix[0]) + f32(y * matrix[4])) + f32(z * matrix[8]))
                if int(w.i[17]) == 2
                else x
            )
            state.trails[at + 1] = (
                f32(f32(f32(x * matrix[1]) + f32(y * matrix[5])) + f32(z * matrix[9]))
                if int(w.i[17]) == 2
                else y
            )
            state.trails[at + 2] = (
                f32(f32(f32(x * matrix[2]) + f32(y * matrix[6])) + f32(z * matrix[10]))
                if int(w.i[17]) == 2
                else z
            )
    return state.emit_state != 0


def _can_emit(node: Any, state: StarParticleState) -> bool:
    w = state.settings.w
    if (
        state.free_head < 0
        or not (state.emit_wait < state.since_emit)
        or float(node.delta) < _EPSILON
        or state.emit_state == 0
    ):
        return False
    if int(w.i[28]) == 2 and state.age >= 0.0 and state.age >= float(w.f[29]):
        state.emit_state = 0
        return False
    return True


def _emit(node: Any, state: StarParticleState) -> None:
    w = state.settings.w
    state.since_emit = f32(state.since_emit + float(node.delta))
    history = state.emitter_history
    if not _can_emit(node, state):
        if history is not None:
            history[:3] = node.world[12:15]
        return
    if history is not None:
        x = f32(float(history[0]) - float(node.world[12]))
        y = f32(float(history[1]) - float(node.world[13]))
        z = f32(float(history[2]) - float(node.world[14]))
        distance = f32(math.sqrt(f32(f32(f32(y * y) + f32(x * x)) + f32(z * z))))
        if (
            float(w.f[16]) >= _EPSILON
            and distance < float(w.f[16])
            and state.emitter_samples != 0
        ):
            count = 0
        else:
            history[3:9] = history[0:6].copy()
            history[:3] = node.world[12:15]
            state.emitter_samples = min(state.emitter_samples + 1, 3)
            if state.emitter_samples == 1:
                count = 1
            else:
                count = (
                    int(w.i[26])
                    if int(w.i[27]) < 0
                    else _int_range(node, int(w.i[27]), int(w.i[26]), state, 4)
                )
                if float(w.f[16]) > _EPSILON:
                    count = math.trunc(
                        f32(f32(f32(count) * distance) / f32(float(w.f[16])))
                    )
                tangent = state.emitter_tangent
                assert tangent is not None
                for axis in range(3):
                    tangent[axis] = f32(
                        float(history[axis + 3]) - float(history[axis + 6])
                    )
                _normalise(tangent, 0)
                dx = f32(float(history[0]) - float(history[3]))
                dy = f32(float(history[1]) - float(history[4]))
                dz = f32(float(history[2]) - float(history[5]))
                span = f32(
                    math.sqrt(f32(f32(f32(dy * dy) + f32(dx * dx)) + f32(dz * dz)))
                )
                scale = f32(float(w.f[15]) * span)
                for axis in range(3):
                    tangent[axis] = f32(float(tangent[axis]) * scale)
    else:
        count = (
            int(w.i[26])
            if int(w.i[27]) < 0
            else _int_range(node, int(w.i[27]), int(w.i[26]), state, 4)
        )
    delta = float(node.delta)
    if delta >= 1.0:
        emission_delta = (
            f32(delta * 0.5)
            if not state.settings.screen_space and _half_rate_emitter(node)
            else delta
        )
        spawn_count = math.trunc(f32(f32(count) * emission_delta))
    elif state.fraction < 1.0:
        state.fraction = f32(state.fraction + delta)
        spawn_count = 0
    else:
        held = state.fraction
        state.fraction = 0.0
        spawn_count = math.trunc(f32(f32(count) * held))
    for index in range(spawn_count):
        if not _spawn(node, state, index, spawn_count):
            break
    if float(w.f[25]) < 0.0:
        state.emit_wait = float(w.f[24])
        state.since_emit = 0.0
        return
    state.emit_wait = _float_range(node, float(w.f[25]), float(w.f[24]), state, 0)
    state.since_emit = 0.0


def _step(node: Any, state: StarParticleState) -> None:
    state.draw_data = None
    state.seed = _particle_seed(node, state.settings)
    _retire(state)
    _update_particles(node, state)
    _emit(node, state)
    if state.settings.screen_space:
        pool = state.pool
        particle = state.live_head
        while particle >= 0:
            base = particle * PARTICLE_WORDS
            pool.u[base + 12 : base + 16] = pool.u[base : base + 4]
            particle = int(pool.i[base + _NEXT])
    state.age = f32(state.age + float(node.delta))


@dataclass(slots=True)
class StarParticleNode:
    type: int
    screen_space: bool = False

    def construct(self, node: Any) -> None:
        node_type = self.type
        try:
            if not isinstance(
                nth_element(node, _TEXTURE_ELEMENT, 0),
                TextureElement,
            ) or not isinstance(
                nth_element(node, _COLOR_ELEMENT, 0),
                ColorElement,
            ):
                _fail("particle node without colour or texture element")
            settings = (
                read_screen_particle_settings(node)
                if self.screen_space
                else read_star_particle_settings(node)
            )
            node.extension = _create_state(node, settings)
        except StageRuntimeRangeError as error:
            if not getattr(node.scene.options, "skip_unregistered", False):
                raise
            message = str(error)
            node.scene.missing.add(f"node {node_type}: {message}")
            node.extension = {"unsupported": message}

    def update(self, node: Any) -> None:
        state = star_particle_state(node)
        if state is None:
            compute_world(node)
            apply_motions(node)
            return
        try:
            if not state.warmed:
                state.warmed = True
                delta = node.delta
                node.delta = 1.0
                for _ in range(int(state.settings.w.i[23])):
                    compute_world(node)
                    apply_motions(node)
                    _step(node, state)
                node.delta = delta
            compute_world(node)
            apply_motions(node)
            _step(node, state)
        except StageRuntimeRangeError as error:
            if not getattr(node.scene.options, "skip_unregistered", False):
                raise
            message = str(error)
            node.scene.missing.add(f"node {self.type}: {message}")
            node.extension = {"unsupported": message}


star_particle_node = StarParticleNode(STAR_PARTICLE_TYPE, False)
screen_particle_node = StarParticleNode(SCREEN_PARTICLE_TYPE, True)


def star_particle_state(node: Any) -> StarParticleState | None:
    return node.extension if isinstance(node.extension, StarParticleState) else None


def screen_particle_instances(node: Any, state: StarParticleState) -> np.ndarray:
    pool, settings = state.pool, state.settings
    count = 0
    particle = state.live_head
    while particle >= 0:
        count += 1
        particle = int(pool.i[particle * PARTICLE_WORDS + _NEXT])
    trails = settings.screen_trails_count
    instances = np.zeros(count * (trails + 1) * 15, dtype=np.float32)
    matrix = node.world
    transformed = int(settings.w.i[17]) != 2 and int(settings.w.i[12]) != 6
    at = 0
    particle = state.live_head
    while particle >= 0:
        base = particle * PARTICLE_WORDS
        for copy in range(trails + 1):
            offset = (particle * trails + copy - 1) * 4
            x = (
                float(pool.f[base])
                if copy == 0
                else f32(float(state.trails[offset]) + float(pool.f[base]))
            )
            y = (
                float(pool.f[base + 1])
                if copy == 0
                else f32(float(state.trails[offset + 1]) + float(pool.f[base + 1]))
            )
            z = float(pool.f[base + 2])
            px = (
                f32(
                    f32(
                        f32(f32(matrix[4] * y) + f32(matrix[0] * x))
                        + f32(matrix[8] * z)
                    )
                    + matrix[12]
                )
                if transformed
                else x
            )
            py = (
                f32(
                    f32(
                        f32(f32(matrix[5] * y) + f32(matrix[1] * x))
                        + f32(matrix[9] * z)
                    )
                    + matrix[13]
                )
                if transformed
                else y
            )
            pz = (
                f32(
                    f32(
                        f32(f32(matrix[6] * y) + f32(matrix[2] * x))
                        + f32(matrix[10] * z)
                    )
                    + matrix[14]
                )
                if transformed
                else z
            )
            half_x = f32(float(pool.f[base + _SIZE_X]) * 0.5)
            half_y = f32(float(pool.f[base + _SIZE_Y]) * 0.5)
            a = bb = half_x
            c = d = half_y
            angle = int(pool.i[base + _ANGLE])
            if angle != 0:
                sine, cosine = sin_cos_code(angle)
                sine, cosine = f32(sine), f32(cosine)
                a = f32(f32(cosine * half_x) + f32(sine * half_y))
                bb = f32(f32(cosine * half_x) - f32(sine * half_y))
                c = f32(f32(sine * half_x) + f32(cosine * half_y))
                d = f32(f32(cosine * half_y) - f32(sine * half_x))
            color = int(pool.u[base + _COLOR])
            instances[at : at + 3] = (px, py, pz)
            for channel in range(4):
                instances[at + 3 + channel] = f32(
                    ((color >> (channel * 8)) & 255) * f32(1.0 / 255.0)
                )
            instances[at + 7 : at + 15] = (
                a,
                bb,
                c,
                d,
                pool.f[base + _UV_U0],
                pool.f[base + _UV_V0],
                pool.f[base + _UV_U1],
                pool.f[base + _UV_V1],
            )
            at += 15
        particle = int(pool.i[base + _NEXT])
    return instances


def _prepare_draw_order(state: StarParticleState, placement: Any) -> None:
    pool, w = state.pool, state.settings.w
    if int(w.i[41]) == 0 or int(w.i[40]) == 0:
        return
    live: list[int] = []
    particle = state.live_head
    while particle >= 0:
        base = particle * PARTICLE_WORDS
        for axis in range(3):
            pool.f[base + 12 + axis] = f32(
                f32(
                    f32(
                        f32(pool.f[base] * placement[axis])
                        + f32(pool.f[base + 1] * placement[4 + axis])
                    )
                    + f32(pool.f[base + 2] * placement[8 + axis])
                )
                + placement[12 + axis]
            )
        live.append(particle)
        particle = int(pool.i[base + _NEXT])
    live.sort(key=lambda index: float(pool.f[index * PARTICLE_WORDS + 14]))
    state.live_head = live[0] if live else -1
    for index, particle in enumerate(live):
        base = particle * PARTICLE_WORDS
        pool.i[base + _PREVIOUS] = -1 if index == 0 else live[index - 1]
        pool.i[base + _NEXT] = -1 if index + 1 == len(live) else live[index + 1]


def star_particle_draw_data(state: StarParticleState, placement: Any) -> np.ndarray:
    if state.draw_data is not None:
        return state.draw_data
    _prepare_draw_order(state, placement)
    pool = state.pool
    count = 0
    particle = state.live_head
    while particle >= 0:
        count += 1
        particle = int(pool.i[particle * PARTICLE_WORDS + _NEXT])
    trails = int(state.settings.w.u[54])
    point = int(state.settings.w.i[19]) == 7
    stride = 5 if point else 11
    data = np.zeros(count * (trails + 1) * stride, dtype=np.float32)
    words = data.view(np.uint32)
    at = 0
    particle = state.live_head
    while particle >= 0:
        base = particle * PARTICLE_WORDS
        for copy in range(trails + 1):
            for axis in range(3):
                data[at + axis] = (
                    pool.f[base + axis]
                    if copy == 0
                    else f32(
                        pool.f[base + axis]
                        + state.trails[(particle * trails + copy - 1) * 4 + axis]
                    )
                )
            words[at + 3] = pool.u[base + _COLOR]
            if point:
                data[at + 4] = (
                    1.0 if trails > 0 and copy == 0 else pool.f[base + _SIZE_X]
                )
                at += stride
                continue
            data[at + 4] = f32(pool.f[base + _SIZE_X] + pool.f[base + _SIZE_X])
            data[at + 5] = f32(pool.f[base + _SIZE_Y] + pool.f[base + _SIZE_Y])
            words[at + 6 : at + 11] = pool.u[base + _UV_U0 : base + _ANGLE + 1]
            at += 11
        particle = int(pool.i[base + _NEXT])
    state.draw_data = data
    return data


def star_particle_drawable(node: Any) -> bool:
    return stage_node_drawable(node)


def star_particle_color(node: Any) -> int:
    return _color_of(node)


__all__ = [
    "PARTICLE_WORDS",
    "SCREEN_PARTICLE_TYPE",
    "STAR_PARTICLE_TYPE",
    "StarParticleNode",
    "StarParticleSettings",
    "StarParticleState",
    "Words",
    "read_screen_particle_settings",
    "read_star_particle_settings",
    "screen_particle_instances",
    "screen_particle_node",
    "set_star_particle_view",
    "star_particle_color",
    "star_particle_draw_data",
    "star_particle_drawable",
    "star_particle_node",
    "star_particle_state",
]
