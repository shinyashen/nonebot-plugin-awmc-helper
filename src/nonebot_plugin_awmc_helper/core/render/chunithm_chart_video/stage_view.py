"""Stage 相机节点、场景相机发布与视口投影纯求值。"""

from __future__ import annotations

import math
from typing import Any, NoReturn
from dataclasses import dataclass
from collections.abc import Mapping

import numpy as np

from .stage_runtime import (
    StageRuntimeRangeError,
    live_nodes,
    scene_state,
    apply_motions,
    compute_world,
)
from .stage_elements import CameraElement, MatrixElement, nth_element
from .stage_camera_math import (
    FAR_MINIMUM_GAP,
    DEGREES_TO_RADIANS,
    ANGLE_CODE_TO_DEGREES,
    DEGREES_TO_ANGLE_CODE,
    FloatEnv,
    look_at,
    perspective,
    orthographic,
    wrap_degrees,
    scene_look_at,
    multiply_matrix,
    up_from_direction,
)
from .stage_motion_math import f32, inverse_affine, find_node_by_id
from .stage_nodes_light import stage_reflection_context
from .stage_scene_camera import scene_camera, coordinate_camera

CAMERA_TYPE = 6000001
_DEFAULT_FOV_CODE = 10922
_DEFAULT_NEAR = 1.0
_DEFAULT_FAR = 10000.0
_ENV = FloatEnv(fpcw=0x37F, mxcsr=0x1F80)
_SCENE_CAMERAS = "camera.scene-publication"
_CAMERA_PARAMETERS = (
    "parameter_fov",
    "parameter_near",
    "parameter_far",
    "parameter_aspect",
    "parameter_roll",
)


def _fail(message: str) -> NoReturn:
    raise StageRuntimeRangeError(f"Stage camera: {message}")


def _vec3(values: Any) -> tuple[float, float, float]:
    return (float(values[0]), float(values[1]), float(values[2]))


def _publication(scene: Any) -> dict[str, Any]:
    return scene_state(
        scene,
        _SCENE_CAMERAS,
        lambda: {"display": None, "targets": {}},
    )


def bind_stage_scene_cameras(
    scenes: tuple[Any, ...] | list[Any], environment: Any
) -> None:
    publication = {"display": environment, "targets": {}}
    for scene in scenes:
        scene.class_state[_SCENE_CAMERAS] = publication


@dataclass(slots=True)
class StageCameraState:
    parameter_fov: float
    parameter_near: float
    parameter_far: float
    parameter_aspect: float
    parameter_roll: float
    fov_code: int
    near: float
    far: float
    aspect: float | None
    roll: float


def set_stage_camera_parameter(node: Any, index: int, value: float) -> None:
    if index >= len(_CAMERA_PARAMETERS):
        _fail(f"parameter {index}")
    setattr(node.extension, _CAMERA_PARAMETERS[index], value)


def _transform_retained_camera(
    camera: tuple[Any, Any, Any, int], matrix: np.ndarray
) -> tuple[
    tuple[float, float, float],
    tuple[float, float, float],
    tuple[float, float, float],
    int,
]:
    eye, target, up, fov = camera

    def vector(
        value: tuple[float, float, float], position: bool
    ) -> tuple[float, float, float]:
        result = []
        for row in range(3):
            computed = f32(
                f32(f32(matrix[row] * value[0]) + f32(matrix[row + 4] * value[0]))
                + f32(matrix[row + 8] * value[2])
            )
            result.append(f32(computed + matrix[row + 12]) if position else computed)
        return (result[0], result[1], result[2])

    return (
        vector(eye, True),
        vector(target, True),
        vector(up, False),
        fov,
    )


def stage_camera_viewport(node: Any) -> dict[str, int] | None:
    graph = node.scene.graph
    at = node.record.settings
    if at is None:
        _fail("missing settings")
    if graph.u32(at + 44) == 0:
        return None
    left = f32(graph.f32(at + 48) + node.world[12])
    top = f32(graph.f32(at + 52) + node.world[13])
    return {
        "left": math.trunc(left) & 0xFFFFFFFF,
        "top": math.trunc(top) & 0xFFFFFFFF,
        "right": math.trunc(f32(graph.f32(at + 56) + left)) & 0xFFFFFFFF,
        "bottom": math.trunc(f32(graph.f32(at + 60) + top)) & 0xFFFFFFFF,
    }


def _identity() -> np.ndarray:
    return np.eye(4, dtype=np.float32).reshape(-1)


def _translation(matrix: Any) -> tuple[float, float, float]:
    return (
        float(matrix[12]),
        float(matrix[13]),
        float(matrix[14]),
    )


def _rebuild_component(node: Any, element: int, reference: int) -> None:
    component = nth_element(node, 100, element)
    if not isinstance(component, MatrixElement):
        _fail("missing matrix component")
    component.matrix[:] = _identity()
    graph = node.scene.graph
    at = node.record.settings
    identifier = graph.i32(at + reference * 4)
    if identifier < 0:
        return
    mode = graph.i32(at + (reference + 1) * 4)
    joint = graph.i32(at + (reference + 2) * 4)
    target = find_node_by_id(node.scene, identifier)
    if target is None:
        return
    component.matrix[:] = target.world
    if (
        joint >= 0
        and target.record is not None
        and not node.scene.options.generic_nodes
    ):
        behavior = node.scene.options.nodes.get(target.record.type)
        callback = getattr(behavior, "joint", None)
        if callback is not None:
            callback(target, component.matrix, joint, -1)
    if mode == 1:
        matrix = component.matrix
        x, y, z = matrix[12], matrix[13], matrix[14]
        matrix[:] = _identity()
        matrix[12], matrix[13], matrix[14] = x, y, z


def _sample_camera_animation(playback: CameraElement, world: np.ndarray) -> Any | None:
    animation = playback.animation()
    return animation.sample(playback.frame, world) if animation is not None else None


def _camera_projection(
    camera: dict[str, Any],
    parallel: bool,
    viewport: tuple[int, int] | None,
    far_scale: float,
) -> np.ndarray:
    near, far, fov_code, aspect = (
        camera["near"],
        camera["far"],
        camera["fov_code"],
        camera["aspect"],
    )
    offset_x, offset_y = camera["offset_x"], camera["offset_y"]
    far_clip = max(f32(far * far_scale), f32(near + FAR_MINIMUM_GAP))
    if parallel and viewport is None:
        _fail("parallel projection requires display dimensions")
    if parallel:
        assert viewport is not None
        projection = orthographic(
            0.0,
            float(viewport[0]),
            0.0,
            float(viewport[1]),
            near,
            far_clip,
        )
    else:
        projection = perspective(
            f32(f32(f32(fov_code) * ANGLE_CODE_TO_DEGREES) * DEGREES_TO_RADIANS),
            aspect,
            near,
            far_clip,
            _ENV,
        )
    if parallel:
        projection[3] = f32(projection[3] + offset_x)
        projection[7] = f32(projection[7] + offset_y)
    else:
        projection[2] = offset_x
        projection[6] = offset_y
    return projection


def _scene_projection(
    camera: dict[str, Any],
    parallel: bool,
    viewport: tuple[int, int] | None,
    far_scale: float,
) -> np.ndarray:
    if not parallel:
        return _camera_projection(camera, False, viewport, far_scale)
    if viewport is None:
        _fail("parallel projection requires display dimensions")
    near = camera["near"]
    far = max(f32(camera["far"] * far_scale), f32(near + FAR_MINIMUM_GAP))
    x = f32(viewport[0] * 0.5)
    y = f32(viewport[1] * 0.5)
    projection = orthographic(-x, x, y, -y, near, far)
    projection[2] = camera["offset_x"]
    projection[6] = camera["offset_y"]
    projection[11] = -f32(f32(1.0 / f32(far - near)) * near)
    return projection


def _camera_look(
    environment: dict[str, Any],
    parallel: bool,
    display_bounds: tuple[int, int] | None,
    far_scale: float,
    viewport: dict[str, int] | None = None,
) -> dict[str, Any]:
    eye, target, up = environment["eye"], environment["target"], environment["up"]
    roll_code = int(environment["roll_code"])
    effective = (
        up
        if (roll_code & 0xFFFFFFFF) == 0
        else up_from_direction(
            eye,
            target,
            (f32(up[0] * 0.0), up[1], f32(up[2] * 0.0)),
            roll_code,
            _ENV,
        )
    )
    view = look_at(eye, target, effective, _ENV)
    projection = _camera_projection(environment, parallel, display_bounds, far_scale)
    return {
        "environment": environment,
        "viewport": viewport,
        "view": view,
        "projection": projection,
        "view_projection": multiply_matrix(projection, view, _ENV),
        "position": eye,
        "target": target,
        "up": effective,
        "fov_degrees": f32(f32(environment["fov_code"]) * ANGLE_CODE_TO_DEGREES),
        "aspect": environment["aspect"],
        "parallel": parallel,
    }


def _referenced(
    node: Any, reference: int, own: tuple[float, float, float]
) -> tuple[float, float, float]:
    graph = node.scene.graph
    settings = node.record.settings
    assert settings is not None
    identifier = graph.i32(settings + reference * 4)
    target = find_node_by_id(node.scene, identifier) if identifier >= 0 else None
    return (
        (
            f32(own[0] + target.world[12]),
            f32(own[1] + target.world[13]),
            f32(own[2] + target.world[14]),
        )
        if target is not None
        else own
    )


def stage_camera_node_view(
    node: Any,
    aspect: float,
    offset_x: float = 0.0,
    offset_y: float = 0.0,
    roll: int = 0,
    far_scale: float = 1.0,
    environment: dict[str, Any] | None = None,
) -> dict[str, Any]:
    scene = node.scene
    graph = scene.graph
    at = node.record.settings
    if at is None:
        _fail("missing settings")

    def word(index: int) -> int:
        return graph.u32(at + index * 4)

    def value(index: int) -> float:
        return graph.f32(at + index * 4)

    retained = word(1) != 0 and (node.record.flags & 0x80000000) == 0
    if retained and environment is None:
        _fail("retained camera requires the incoming display environment")
    projection_kind = word(2)
    if projection_kind > 1:
        _fail(f"projection mode {projection_kind}")

    def vector(element: int) -> tuple[float, float, float]:
        component = nth_element(node, 100, element)
        if not isinstance(component, MatrixElement):
            _fail("missing matrix component")
        return _translation(component.matrix)

    world = node.world

    def moved(point: tuple[float, float, float]) -> tuple[float, float, float]:
        return (
            point
            if word(11) != 0
            else (
                f32(f32(point[0]) + f32(world[12])),
                f32(f32(point[1]) + f32(world[13])),
                f32(f32(point[2]) + f32(world[14])),
            )
        )

    state = node.extension
    assert isinstance(state, StageCameraState)
    playback = nth_element(node, 600, 0)
    camera_playback = playback if isinstance(playback, CameraElement) else None
    animation = camera_playback.animation() if camera_playback is not None else None
    sample = (
        animation.sample(camera_playback.frame, world)
        if animation is not None and camera_playback is not None
        else None
    )
    position = _vec3(sample.eye) if sample is not None else moved(vector(1))
    target = _vec3(sample.target) if sample is not None else moved(vector(2))
    if sample is None and all(position[axis] == target[axis] for axis in range(3)):
        position = moved(_referenced(node, 17, vector(1)))
        target = moved(_referenced(node, 20, vector(2)))
    up = (
        _vec3(sample.up)
        if sample is not None
        else up_from_direction(position, target, (0.0, 1.0, 0.0), None, _ENV)
    )
    camera_roll = state.roll
    roll_code = (
        math.trunc(f32(wrap_degrees(camera_roll, _ENV) * DEGREES_TO_ANGLE_CODE))
        if value(0) >= 0.0
        else roll
    )
    fov_code = sample.fov_code if sample is not None else state.fov_code
    near, far = state.near, state.far
    camera_aspect = state.aspect or aspect
    if retained:
        assert environment is not None
        if animation is not None:
            initial = animation.sample(0, world)
            initial_eye, initial_target, initial_up = (
                _vec3(initial.eye),
                _vec3(initial.target),
                _vec3(initial.up),
            )
            initial_fov = initial.fov_code
        else:
            inverse = np.empty(16, dtype=np.float32)
            inverse_affine(world, inverse)
            local = _transform_retained_camera(
                (position, target, up, fov_code), inverse
            )
            (
                initial_eye,
                initial_target,
                initial_up,
                initial_fov,
            ) = _transform_retained_camera(local, world)

        def delta(
            current: tuple[float, float, float],
            original: tuple[float, float, float],
            incoming: tuple[float, float, float],
        ) -> tuple[float, float, float]:
            return _vec3(
                tuple(
                    f32(f32(current[axis] - original[axis]) + incoming[axis])
                    for axis in range(3)
                )
            )

        position = delta(position, initial_eye, environment["eye"])
        target = delta(target, initial_target, environment["target"])
        up = delta(up, initial_up, environment["up"])
        fov_code = _signed32(fov_code + environment["fov_code"] - initial_fov)
        near = environment["near"]
        far = environment["far"]
        camera_aspect = environment["aspect"]
        roll_code = environment["roll_code"]
        offset_x = environment["offset_x"]
        offset_y = environment["offset_y"]
    if (projection_kind == 0 and (fov_code == 0 or near <= 0.0)) or far <= near:
        _fail("field of view or depth range")
    published = {
        "eye": position,
        "target": target,
        "up": up,
        "fov_code": fov_code,
        "near": near,
        "far": far,
        "aspect": camera_aspect,
        "roll_code": roll_code,
        "offset_x": offset_x,
        "offset_y": offset_y,
    }
    return _camera_look(
        published,
        projection_kind == 1,
        getattr(scene.options, "viewport", None),
        far_scale,
        stage_camera_viewport(node),
    )


def _signed32(value: int) -> int:
    value &= 0xFFFFFFFF
    return value - 0x100000000 if value & 0x80000000 else value


@dataclass(slots=True)
class StageCameraNode:
    type: int = CAMERA_TYPE

    def construct(self, node: Any) -> None:
        graph = node.scene.graph
        at = node.record.settings
        node.extension = StageCameraState(
            parameter_fov=graph.f32(at + 12),
            parameter_near=graph.f32(at + 16),
            parameter_far=graph.f32(at + 20),
            parameter_aspect=graph.f32(at + 24),
            parameter_roll=graph.f32(at),
            fov_code=_DEFAULT_FOV_CODE,
            near=_DEFAULT_NEAR,
            far=_DEFAULT_FAR,
            aspect=None,
            roll=graph.f32(at),
        )

    def update(self, node: Any) -> None:
        compute_world(node)
        if node.record.settings is not None:
            _rebuild_component(node, 1, 17)
            _rebuild_component(node, 2, 20)
        apply_motions(node)
        state = node.extension
        assert isinstance(state, StageCameraState)
        graph = node.scene.graph
        at = node.record.settings
        if at is None:
            _fail("missing settings")
        playback = nth_element(node, 600, 0)
        camera_playback = playback if isinstance(playback, CameraElement) else None
        animation = camera_playback.animation() if camera_playback is not None else None
        eye_component = nth_element(node, 100, 1)
        target_component = nth_element(node, 100, 2)
        if not isinstance(eye_component, MatrixElement) or not isinstance(
            target_component, MatrixElement
        ):
            _fail("missing matrix component")
        sampled = (
            animation.sample(camera_playback.frame, eye_component.matrix)
            if animation is not None and camera_playback is not None
            else None
        )
        if sampled is not None:
            state.fov_code = sampled.fov_code
        if graph.f32(at) >= 0.0:
            state.roll = state.parameter_roll
        if graph.f32(at + 12) >= 0.0:
            state.fov_code = math.trunc(
                f32(wrap_degrees(state.parameter_fov, _ENV) * DEGREES_TO_ANGLE_CODE)
            )
        if graph.f32(at + 16) >= 0.0:
            state.near = state.parameter_near
        if graph.f32(at + 20) >= 0.0:
            state.far = state.parameter_far
        screen = graph.u32(at + 44) != 0
        if screen and graph.u32(at + 64) != 0:
            state.aspect = f32(graph.f32(at + 56) / graph.f32(at + 60))
        elif graph.f32(at + 24) > 0.0:
            state.aspect = state.parameter_aspect
        camera = coordinate_camera(node.scene)
        world = node.world
        for ordinal, output in ((1, camera["eye"]), (2, camera["target"])):
            component = nth_element(node, 100, ordinal)
            assert isinstance(component, MatrixElement)
            for axis in range(3):
                if sampled is not None:
                    sampled_vector = sampled.eye if ordinal == 1 else sampled.target
                    output[axis] = f32(
                        f32(sampled_vector[axis] + component.matrix[12 + axis])
                        + world[12 + axis]
                    )
                elif screen:
                    output[axis] = component.matrix[12 + axis]
                else:
                    output[axis] = f32(component.matrix[12 + axis] + world[12 + axis])
        if not (node.record.flags & 0x80000000):
            facing = scene_camera(node.scene)
            facing["eye"][:] = camera["eye"]
            facing["at"][:] = camera["target"]
            facing["up"][:] = (
                sampled.up
                if sampled is not None and sampled.up is not None
                else up_from_direction(
                    (
                        float(facing["eye"][0]),
                        float(facing["eye"][1]),
                        float(facing["eye"][2]),
                    ),
                    (
                        float(facing["at"][0]),
                        float(facing["at"][1]),
                        float(facing["at"][2]),
                    ),
                    (0.0, 1.0, 0.0),
                    None,
                    _ENV,
                )
            )
            facing["parallel"] = graph.u32(at + 8) == 1
            facing["fov_code"] = state.fov_code
            if graph.f32(at) >= 0.0:
                facing["roll"] = math.trunc(
                    f32(wrap_degrees(state.roll, _ENV) * DEGREES_TO_ANGLE_CODE)
                )
            target_scene = getattr(node.scene.options, "target_scene", None)
            target_name = "" if target_scene is None else target_scene
            parent = node.parent
            while parent is not None:
                reflection = stage_reflection_context(parent)
                if reflection is not None:
                    target_name = reflection
                    break
                parent = parent.parent
            publication = _publication(node.scene)
            viewport = getattr(node.scene.options, "viewport", None)
            incoming = publication["display"]
            aspect = (
                incoming["aspect"]
                if incoming is not None
                else f32(viewport[0] / viewport[1])
                if viewport is not None
                else f32(16.0 / 9.0)
            )
            published = (
                stage_camera_node_view(
                    node,
                    aspect,
                    incoming["offset_x"] if incoming is not None else 0.0,
                    incoming["offset_y"] if incoming is not None else 0.0,
                    incoming["roll_code"] if incoming is not None else 0,
                    1.0,
                    incoming,
                )
                if graph.u32(at + 4) != 0
                else _camera_look(
                    {
                        "eye": tuple(float(v) for v in facing["eye"]),
                        "target": tuple(float(v) for v in facing["at"]),
                        "up": tuple(float(v) for v in facing["up"]),
                        "fov_code": state.fov_code,
                        "near": state.near,
                        "far": state.far,
                        "aspect": state.aspect or aspect,
                        "roll_code": facing["roll"],
                        "offset_x": (
                            incoming["offset_x"] if incoming is not None else 0.0
                        ),
                        "offset_y": (
                            incoming["offset_y"] if incoming is not None else 0.0
                        ),
                    },
                    bool(facing.get("parallel")),
                    viewport,
                    1.0,
                    stage_camera_viewport(node),
                )
            )
            publication["display"] = published["environment"]
            projection = _scene_projection(
                published["environment"],
                published["parallel"],
                viewport,
                1.0,
            )
            view = scene_look_at(
                published["position"],
                published["target"],
                published["up"],
                _ENV,
            )
            publication["targets"][target_name] = {
                **published,
                "view": view,
                "projection": projection,
                "view_projection": multiply_matrix(projection, view, _ENV),
                "display_bounds": viewport,
            }


stage_camera_node = StageCameraNode()


def camera_node(scene: Any) -> Any | None:
    for node in live_nodes(scene):
        if (
            node.record is None
            or node.record.type != CAMERA_TYPE
            or node.record.flags & 0x80000000
        ):
            continue
        parent = node.parent
        while parent is not None:
            if stage_reflection_context(parent) is not None:
                break
            parent = parent.parent
        if parent is None:
            return node
    return None


def stage_camera_view(
    scene: Any,
    aspect: float,
    offset_x: float = 0.0,
    offset_y: float = 0.0,
    roll: int = 0,
    far_scale: float = 1.0,
    environment: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    node = camera_node(scene)
    if node is None or node.record.settings is None:
        return None
    return stage_camera_node_view(
        node,
        aspect,
        offset_x,
        offset_y,
        roll,
        far_scale,
        environment,
    )


def stage_scene_camera_view(
    scene: Any,
    far_scale: float = 1.0,
    target: str | None = None,
) -> dict[str, Any] | None:
    target_name = (
        getattr(scene.options, "target_scene", None) or "" if target is None else target
    )
    publication = scene.class_state.get(_SCENE_CAMERAS)
    if publication is None:
        return None
    published = publication["targets"].get(target_name)
    if published is None:
        return None
    viewport = getattr(scene.options, "viewport", None)
    resized = viewport != published.get("display_bounds")
    if far_scale == 1.0 and not resized:
        return published
    projection = _scene_projection(
        published["environment"],
        published["parallel"],
        viewport,
        far_scale,
    )
    return {
        **published,
        "projection": projection,
        "view_projection": multiply_matrix(projection, published["view"], _ENV),
    }


def stage_scene_camera_from_display(
    display: Any, far_scale: float = 1.0
) -> dict[str, Any]:
    if isinstance(display, Mapping):
        source = dict(display)
    else:
        source = {
            "eye": display.eye,
            "target": display.target,
            "up": display.up,
            "fov_code": display.fov_code,
            "near": display.near,
            "far": display.far,
            "aspect": display.aspect,
            "roll_code": display.roll_code,
            "offset_x": display.offset_x,
            "offset_y": display.offset_y,
        }
    environment = {
        **source,
        "eye": _vec3(source["eye"]),
        "target": _vec3(source["target"]),
        "up": _vec3(source["up"]),
    }
    eye, target, up = (
        environment["eye"],
        environment["target"],
        environment["up"],
    )
    effective = (
        up
        if _signed32(environment["roll_code"]) == 0
        else up_from_direction(
            eye,
            target,
            (f32(up[0] * 0.0), up[1], f32(up[2] * 0.0)),
            environment["roll_code"],
            _ENV,
        )
    )
    view = scene_look_at(eye, target, effective, _ENV)
    projection = _scene_projection(environment, False, None, far_scale)
    return {
        "environment": environment,
        "view": view,
        "projection": projection,
        "view_projection": multiply_matrix(projection, view, _ENV),
        "position": eye,
        "target": target,
        "up": effective,
        "fov_degrees": f32(f32(environment["fov_code"]) * ANGLE_CODE_TO_DEGREES),
        "aspect": environment["aspect"],
        "parallel": False,
    }


__all__ = [
    "CAMERA_TYPE",
    "StageCameraNode",
    "StageCameraState",
    "bind_stage_scene_cameras",
    "camera_node",
    "set_stage_camera_parameter",
    "stage_camera_node",
    "stage_camera_node_view",
    "stage_camera_view",
    "stage_camera_viewport",
    "stage_scene_camera_from_display",
    "stage_scene_camera_view",
]
