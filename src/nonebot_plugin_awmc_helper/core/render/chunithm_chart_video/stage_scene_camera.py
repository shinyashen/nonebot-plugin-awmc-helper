"""Stage motion 使用的场景相机与显示相机状态。"""

from __future__ import annotations

from typing import Any

import numpy as np

from .stage_runtime import scene_state
from .stage_camera_math import FloatEnv, look_at, up_from_direction
from .stage_motion_math import f32

CAMERA_KEY = "turnCamera.camera"
COORDINATE_CAMERA_KEY = "coordinate.camera"
_ENV = FloatEnv(fpcw=0x37F, mxcsr=0x1F80)


def scene_camera(scene: Any) -> dict[str, Any]:
    def create() -> dict[str, Any]:
        return {
            "eye": np.asarray((0.0, 0.0, 200.0), dtype=np.float32),
            "at": np.zeros(3, dtype=np.float32),
            "up": np.asarray((0.0, 1.0, 0.0), dtype=np.float32),
            "roll": 0,
        }

    return scene_state(scene, CAMERA_KEY, create)


def coordinate_camera(scene: Any) -> dict[str, np.ndarray]:
    def create() -> dict[str, np.ndarray]:
        return {
            "eye": np.asarray((0.0, 0.0, 200.0), dtype=np.float32),
            "target": np.zeros(3, dtype=np.float32),
        }

    return scene_state(scene, COORDINATE_CAMERA_KEY, create)


def bind_stage_coordinate_camera(
    scenes: tuple[Any, ...] | list[Any],
    environment: dict[str, Any] | None = None,
) -> None:
    """共享并可选初始化两组镜头状态，保证 scene 首步之前已有一致相机。"""
    for scene in scenes:
        if (
            COORDINATE_CAMERA_KEY in scene.class_state
            or CAMERA_KEY in scene.class_state
        ):
            raise ValueError("Stage coordinate camera: scenes were already initialized")
    if not scenes:
        return
    camera = coordinate_camera(scenes[0])
    facing = scene_camera(scenes[0])
    if environment is not None:
        camera["eye"][:] = environment["eye"]
        camera["target"][:] = environment["target"]
        facing["eye"][:] = environment["eye"]
        facing["at"][:] = environment["target"]
        facing["up"][:] = environment["up"]
        facing["roll"] = int(
            environment.get(
                "roll_code",
                environment.get("rollCode", 0),
            )
        )
        facing["fov_code"] = int(
            environment.get(
                "fov_code",
                environment.get("fovCode", 0),
            )
        )
        facing["parallel"] = False
    for scene in scenes[1:]:
        scene.class_state[COORDINATE_CAMERA_KEY] = camera
        scene.class_state[CAMERA_KEY] = facing


def display_camera_matrix(scene: Any) -> np.ndarray:
    camera = scene_camera(scene)
    eye = (
        float(camera["eye"][0]),
        float(camera["eye"][1]),
        float(camera["eye"][2]),
    )
    at = (
        float(camera["at"][0]),
        float(camera["at"][1]),
        float(camera["at"][2]),
    )
    up = (
        float(camera["up"][0]),
        float(camera["up"][1]),
        float(camera["up"][2]),
    )
    roll = int(camera["roll"])
    effective = (
        up
        if roll == 0
        else up_from_direction(
            eye,
            at,
            (f32(up[0] * 0.0), up[1], f32(up[2] * 0.0)),
            roll,
            _ENV,
        )
    )
    view = look_at(eye, at, effective, _ENV)
    matrix = np.zeros(16, dtype=np.float32)
    for row in range(3):
        for column in range(3):
            matrix[column * 4 + row] = view[row * 4 + column]
        matrix[12 + row] = -f32(
            f32(f32(eye[0] * view[row * 4]) + f32(eye[1] * view[row * 4 + 1]))
            + f32(eye[2] * view[row * 4 + 2])
        )
    matrix[15] = 1.0
    return matrix


__all__ = [
    "CAMERA_KEY",
    "COORDINATE_CAMERA_KEY",
    "bind_stage_coordinate_camera",
    "coordinate_camera",
    "display_camera_matrix",
    "scene_camera",
]
