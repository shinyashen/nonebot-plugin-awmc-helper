"""通用 play camera 状态求值。

逐函数对应落雪 ``scene/camera.ts::evaluatePlayCamera``。它从 Field pack 的初始
快照、相机设置字和状态资源求出任意输出尺寸下的 view/projection/effect 参数，
不再依赖某个已观测 pack 的固定矩阵或哈希。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from collections.abc import Sequence

import numpy as np

from . import stage_x87 as x87
from .stage_camera_math import (
    FAR_MINIMUM_GAP,
    DEGREES_TO_RADIANS,
    ANGLE_CODE_TO_DEGREES,
    DEGREES_TO_ANGLE_CODE,
    Mat4,
    Vec3,
    FloatEnv,
    f32,
    look_at,
    perspective,
    wrap_degrees,
    float_to_bits,
    _bits_to_float,
    multiply_matrix,
    up_from_direction,
    _truncate_to_int32,
)

_MXCSR = 0x1F80
_MAX_DIMENSION = 0x7FFFFFFF
_SETTINGS_WORDS = 0x17
_TABLE_ENTRIES = 13
_MINIMUM_EPSILON = 1.1920928955078125e-7
_ORTHOGRAPHIC_MODE = 1
_IDENTITY = (
    1.0,
    0.0,
    0.0,
    0.0,
    0.0,
    1.0,
    0.0,
    0.0,
    0.0,
    0.0,
    1.0,
    0.0,
    0.0,
    0.0,
    0.0,
    1.0,
)


class PlayCameraError(ValueError):
    """Play camera 设置或状态不合法。"""


@dataclass(frozen=True, slots=True)
class PlayCameraState:
    id: int
    position: Vec3
    target: Vec3


@dataclass(frozen=True, slots=True)
class PlayCameraResource:
    settings: tuple[int, ...]
    states: tuple[PlayCameraState, ...]


@dataclass(slots=True)
class PlayCameraTable:
    words: list[list[int]]
    dirty: list[int]
    changed: int

    def copy(self) -> PlayCameraTable:
        return PlayCameraTable(
            [[value & 0xFFFFFFFF for value in row] for row in self.words],
            list(self.dirty),
            self.changed,
        )


@dataclass(frozen=True, slots=True)
class PlayCameraSnapshot:
    table: PlayCameraTable
    view: tuple[float, ...] | Sequence[float]
    projection: tuple[float, ...] | Sequence[float]
    view_projection: tuple[float, ...] | Sequence[float]


@dataclass(frozen=True, slots=True)
class PlayCameraInput:
    resource: PlayCameraResource
    initial: PlayCameraSnapshot
    state: int
    world: Vec3
    environment: FloatEnv


@dataclass(frozen=True, slots=True)
class StageCameraEnvironment:
    eye: Vec3
    target: Vec3
    up: Vec3
    fov_code: int
    near: float
    far: float
    aspect: float
    roll_code: int
    offset_x: float
    offset_y: float


@dataclass(frozen=True, slots=True)
class PlayCameraView:
    stage_environment: StageCameraEnvironment
    viewport: tuple[int, int]
    view: Mat4
    projection: Mat4
    view_projection: Mat4
    eye: Vec3
    up: Vec3


@dataclass(slots=True)
class _DisplayCamera:
    table: PlayCameraTable
    view: Mat4
    projection: Mat4
    view_projection: Mat4


@dataclass(frozen=True, slots=True)
class _CameraParameters:
    position: Vec3
    target: Vec3
    up: Vec3
    roll: int
    projection_mode: int
    field_of_view_code: int
    aspect: float
    offset_x: float
    offset_y: float
    near: float
    far: float


def _require_length(values: Sequence[object], length: int, label: str) -> None:
    if values is None or len(values) != length:
        raise PlayCameraError(f"{label} must have {length} entries")


def _require_environment(environment: FloatEnv) -> None:
    if not isinstance(environment, FloatEnv) or environment.mxcsr != _MXCSR:
        raise PlayCameraError(
            f"Unsupported SIMD control word {getattr(environment, 'mxcsr', None)}"
        )
    x87.precision_bits(environment.fpcw)


def _require_dimension(value: int, name: str) -> int:
    if type(value) is not int or value < 1 or value > _MAX_DIMENSION:
        raise PlayCameraError(
            f"The canvas {name} must be a positive integer, got {value}"
        )
    return value


def _float_at(table: PlayCameraTable, index: int) -> float:
    return _bits_to_float(table.words[index][0])


def _vec3_at(table: PlayCameraTable, index: int) -> Vec3:
    words = table.words[index]
    return (
        _bits_to_float(words[0]),
        _bits_to_float(words[1]),
        _bits_to_float(words[2]),
    )


def _mark_dirty(table: PlayCameraTable, index: int) -> None:
    table.dirty[index] = 1
    table.changed = 1


def _set_float(table: PlayCameraTable, index: int, value: float) -> None:
    if _bits_to_float(table.words[index][0]) == value:
        return
    _mark_dirty(table, index)
    table.words[index][0] = float_to_bits(value)


def _set_vec3(table: PlayCameraTable, index: int, value: Vec3) -> None:
    words = table.words[index]
    if (
        _bits_to_float(words[0]) == value[0]
        and _bits_to_float(words[1]) == value[1]
        and _bits_to_float(words[2]) == value[2]
    ):
        return
    _mark_dirty(table, index)
    for axis in range(3):
        words[axis] = float_to_bits(value[axis])


def _set_bool(table: PlayCameraTable, index: int, value: int) -> None:
    if table.words[index][0] == value:
        return
    _mark_dirty(table, index)
    table.words[index][0] = value


def _from_snapshot(snapshot: PlayCameraSnapshot) -> _DisplayCamera:
    _require_length(snapshot.table.words, _TABLE_ENTRIES, "The camera table")
    for word in snapshot.table.words:
        _require_length(word, 3, "A camera table entry")
    _require_length(snapshot.table.dirty, _TABLE_ENTRIES, "The camera dirty flags")
    _require_length(snapshot.view, 16, "The camera view")
    _require_length(snapshot.projection, 16, "The camera projection")
    _require_length(snapshot.view_projection, 16, "The camera view-projection")
    return _DisplayCamera(
        table=snapshot.table.copy(),
        view=np.asarray(snapshot.view, dtype=np.float32).copy(),
        projection=np.asarray(snapshot.projection, dtype=np.float32).copy(),
        view_projection=np.asarray(snapshot.view_projection, dtype=np.float32).copy(),
    )


def _translate_identity(value: Vec3) -> Vec3:
    # 按矩阵乘加顺序保留 translation 的 signed zero。
    matrix = _IDENTITY
    return (
        f32(
            f32(
                f32(f32(matrix[4] * value[1]) + f32(matrix[0] * value[0]))
                + f32(matrix[8] * value[2])
            )
            + matrix[12]
        ),
        f32(
            f32(
                f32(f32(matrix[1] * value[0]) + f32(matrix[5] * value[1]))
                + f32(matrix[9] * value[2])
            )
            + matrix[13]
        ),
        f32(
            f32(
                f32(f32(matrix[2] * value[0]) + f32(matrix[6] * value[1]))
                + f32(matrix[10] * value[2])
            )
            + matrix[14]
        ),
    )


def _add_world(world: Vec3, point: Vec3) -> Vec3:
    return f32(world[0] + point[0]), f32(world[1] + point[1]), f32(world[2] + point[2])


def _projection_from_table(table: PlayCameraTable, env: FloatEnv) -> Mat4:
    bits = x87.precision_bits(env.fpcw)
    fov = x87.to_float32(
        x87.multiply(
            x87.from_number(_float_at(table, 2)),
            x87.from_number(DEGREES_TO_RADIANS),
            bits,
        )
    )
    near = _float_at(table, 0)
    far = _float_at(table, 1)
    floor = f32(near + FAR_MINIMUM_GAP)
    limited_far = far if far > floor else floor
    matrix = perspective(fov, _float_at(table, 3), near, limited_far, env)
    matrix[2] = _float_at(table, 11)
    matrix[6] = _float_at(table, 12)
    return matrix


def _update_display_camera(camera: _DisplayCamera, env: FloatEnv) -> None:
    table = camera.table
    if table.changed:
        if any(table.dirty[index] for index in (0, 1, 2, 3, 4, 5, 6, 11, 12)):
            camera.projection = _projection_from_table(table, env)
            camera.view_projection = multiply_matrix(
                camera.projection, camera.view, env
            )
        if any(table.dirty[index] for index in (8, 9, 10)):
            eye = list(_vec3_at(table, 8))
            target = _vec3_at(table, 9)
            up = _vec3_at(table, 10)
            dx = f32(target[0] - eye[0])
            dy = f32(target[1] - eye[1])
            dz = f32(target[2] - eye[2])
            length = f32(
                math.sqrt(f32(f32(f32(dx * dx) + f32(dy * dy)) + f32(dz * dz)))
            )
            if _MINIMUM_EPSILON > length:
                eye[2] = f32(eye[2] + FAR_MINIMUM_GAP)
            camera.view = look_at((eye[0], eye[1], eye[2]), target, up, env)
            camera.view_projection = multiply_matrix(
                camera.projection, camera.view, env
            )
    keep = table.dirty[7]
    for index in range(len(table.dirty)):
        table.dirty[index] = 0
    if keep:
        _mark_dirty(table, 7)


def _divide_f32(left: float, right: float) -> float:
    with np.errstate(divide="ignore", invalid="ignore"):
        return f32(float(np.float32(left) / np.float32(right)))


def _set_aspect(camera: _DisplayCamera, width: int, height: int) -> None:
    _set_float(camera.table, 3, _divide_f32(f32(width), f32(height)))


def _read_back(
    table: PlayCameraTable, env: FloatEnv
) -> tuple[int, float, float, float, float, float]:
    return (
        _truncate_to_int32(
            f32(wrap_degrees(_float_at(table, 2), env) * DEGREES_TO_ANGLE_CODE)
        ),
        _float_at(table, 0),
        _float_at(table, 1),
        _float_at(table, 3),
        _float_at(table, 11),
        _float_at(table, 12),
    )


def _node_parameters(
    resource: PlayCameraResource,
    state: PlayCameraState,
    world: Vec3,
    base: tuple[int, float, float, float, float, float],
    env: FloatEnv,
) -> _CameraParameters:
    settings = resource.settings

    def word(offset: int) -> int:
        return settings[offset >> 2] & 0xFFFFFFFF

    def float_word(offset: int) -> float:
        return _bits_to_float(word(offset))

    if word(0x04) != 0:
        raise PlayCameraError("Relative camera paths are not supported")
    if x87_sign(word(0x44)) >= 0 or x87_sign(word(0x50)) >= 0:
        raise PlayCameraError("Cameras with reference nodes are not supported")
    position = _translate_identity(state.position)
    target = _translate_identity(state.target)
    if word(0x2C) == 0:
        position = _add_world(world, position)
        target = _add_world(world, target)
    field_of_view_code = base[0]
    near = base[1]
    far = base[2]
    aspect = base[3]
    offset_x = base[4]
    offset_y = base[5]
    if float_word(0x0C) >= 0:
        field_of_view_code = _truncate_to_int32(
            f32(wrap_degrees(float_word(0x0C), env) * DEGREES_TO_ANGLE_CODE)
        )
    if float_word(0x10) >= 0:
        near = float_word(0x10)
    if float_word(0x14) >= 0:
        far = float_word(0x14)
    if word(0x2C) != 0 and word(0x40) != 0:
        aspect = _divide_f32(float_word(0x38), float_word(0x3C))
    elif float_word(0x18) > 0:
        aspect = float_word(0x18)
    roll = 0
    if float_word(0x00) >= 0:
        roll = _truncate_to_int32(
            f32(wrap_degrees(float_word(0x00), env) * DEGREES_TO_ANGLE_CODE)
        )
    return _CameraParameters(
        position=position,
        target=target,
        up=up_from_direction(position, target, (0.0, 1.0, 0.0), None, env),
        roll=roll,
        projection_mode=x87_sign(word(0x08)),
        field_of_view_code=field_of_view_code,
        aspect=aspect,
        offset_x=offset_x,
        offset_y=offset_y,
        near=near,
        far=far,
    )


def x87_sign(value: int) -> int:
    """把 32 位字按 JS ``|0`` 转为 signed int32。"""
    value &= 0xFFFFFFFF
    return value - 0x100000000 if value >= 0x80000000 else value


def _effective_up(parameters: _CameraParameters, env: FloatEnv) -> Vec3:
    if parameters.roll == 0:
        return parameters.up
    return up_from_direction(
        parameters.position,
        parameters.target,
        (f32(parameters.up[0] * 0.0), parameters.up[1], f32(parameters.up[2] * 0.0)),
        parameters.roll,
        env,
    )


def _apply_parameters(
    parameters: _CameraParameters,
    camera: _DisplayCamera,
    env: FloatEnv,
) -> None:
    table = camera.table
    _set_vec3(table, 8, parameters.position)
    _set_vec3(table, 9, parameters.target)
    _set_vec3(table, 10, _effective_up(parameters, env))
    _set_float(table, 0, parameters.near)
    _set_float(table, 1, parameters.far)
    if table.words[6][0] == 0:
        _set_bool(table, 6, 1)
    _set_float(
        table,
        2,
        f32(f32(x87_sign(parameters.field_of_view_code)) * ANGLE_CODE_TO_DEGREES),
    )
    _set_float(table, 3, parameters.aspect)
    _set_float(table, 11, parameters.offset_x)
    _set_float(table, 12, parameters.offset_y)
    _update_display_camera(camera, env)


def evaluate_play_camera(
    camera_input: PlayCameraInput,
    width: int,
    height: int,
) -> PlayCameraView:
    """在给定画布尺寸上求一个 play camera 状态的完整快照。"""
    _require_environment(camera_input.environment)
    viewport = (
        _require_dimension(width, "width"),
        _require_dimension(height, "height"),
    )
    _require_length(
        camera_input.resource.settings, _SETTINGS_WORDS, "The camera settings"
    )
    state = next(
        (
            item
            for item in camera_input.resource.states
            if item.id == camera_input.state
        ),
        None,
    )
    if state is None:
        raise PlayCameraError(f"The camera resource has no state {camera_input.state}")
    camera = _from_snapshot(camera_input.initial)
    _set_aspect(camera, viewport[0], viewport[1])
    parameters = _node_parameters(
        camera_input.resource,
        state,
        camera_input.world,
        _read_back(camera.table, camera_input.environment),
        camera_input.environment,
    )
    if parameters.projection_mode == _ORTHOGRAPHIC_MODE:
        raise PlayCameraError("Orthographic play cameras are not supported")
    _apply_parameters(parameters, camera, camera_input.environment)
    effective_up = _effective_up(parameters, camera_input.environment)
    return PlayCameraView(
        stage_environment=StageCameraEnvironment(
            eye=parameters.position,
            target=parameters.target,
            up=effective_up,
            fov_code=parameters.field_of_view_code,
            near=parameters.near,
            far=parameters.far,
            aspect=parameters.aspect,
            roll_code=0,
            offset_x=parameters.offset_x,
            offset_y=parameters.offset_y,
        ),
        viewport=viewport,
        view=camera.view.copy(),
        projection=camera.projection.copy(),
        view_projection=camera.view_projection.copy(),
        eye=parameters.position,
        up=parameters.up,
    )


__all__ = [
    "PlayCameraError",
    "PlayCameraInput",
    "PlayCameraResource",
    "PlayCameraSnapshot",
    "PlayCameraState",
    "PlayCameraTable",
    "PlayCameraView",
    "StageCameraEnvironment",
    "evaluate_play_camera",
]
