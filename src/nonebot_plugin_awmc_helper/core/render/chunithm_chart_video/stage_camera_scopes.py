"""Stage 场景相机的深度优先作用域与命名反射相机发布。

逐函数对应落雪 ``stage/camera/scopes.ts``；只计算相机选择与投影，不创建
GL 资源。
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .stage_view import CAMERA_TYPE, stage_camera_node_view
from .stage_runtime import StageNode, StageScene
from .stage_camera_math import FAR_MINIMUM_GAP, FloatEnv, multiply_matrix
from .stage_motion_math import f32
from .stage_nodes_light import stage_reflection_context

_ENV = FloatEnv(fpcw=0x37F, mxcsr=0x1F80)


def _ratio(numerator: float, denominator: float) -> float:
    if denominator == 0.0:
        if numerator == 0.0 or math.isnan(numerator):
            return math.nan
        sign = math.copysign(1.0, numerator) * math.copysign(1.0, denominator)
        return math.copysign(math.inf, sign)
    return f32(numerator / denominator)


def stage_camera_scopes(
    scene: StageScene,
    incoming: dict[str, Any],
    far_scale: float = 1.0,
    published: dict[str, dict[str, Any]] | None = None,
) -> dict[StageNode, dict[str, Any]]:
    """返回每个节点的生效相机；按需发布并复用命名反射相机。"""
    cameras: dict[StageNode, dict[str, Any]] = {}
    scaled_cameras: dict[int, dict[str, Any]] = {}

    def scale_depth(camera: dict[str, Any]) -> dict[str, Any]:
        if far_scale == 1.0:
            return camera
        cached = scaled_cameras.get(id(camera))
        if cached is not None:
            return cached
        environment = camera["environment"]
        near = float(environment["near"])
        far = float(environment["far"])
        far_clip = max(
            f32(far * far_scale),
            f32(near + FAR_MINIMUM_GAP),
        )
        projection = np.asarray(camera["projection"], dtype=np.float32).copy()
        if float(projection[15]) == 1.0:
            depth = _ratio(1.0, f32(far_clip - near))
            projection[10] = f32(-depth)
            projection[11] = f32(1.0 - f32(depth * far_clip))
        else:
            depth = _ratio(1.0, f32(near - far_clip))
            projection[10] = f32(depth * far_clip)
            projection[11] = f32(f32(near * far_clip) * depth)
        view = np.asarray(camera["view"], dtype=np.float32)
        value = {
            **camera,
            "projection": projection,
            "view_projection": multiply_matrix(projection, view, _ENV),
        }
        scaled_cameras[id(camera)] = value
        scaled_cameras[id(value)] = value
        return value

    current = scale_depth(incoming)
    scene_cameras: dict[str, dict[str, Any]] = {}

    def visit(node: StageNode) -> None:
        nonlocal current
        if node.flags & 0x25:
            return
        previous_camera = current
        reflection = stage_reflection_context(node)
        if reflection is not None:
            seed = scene_cameras.get(reflection)
            if seed is None:
                if published is not None:
                    seed = published.get(reflection)
                    if seed is None:
                        target = getattr(scene.options, "target_scene", None) or ""
                        seed = published.get(target)
                if seed is None:
                    seed = incoming
            current = scale_depth(seed)
        previous = current
        record = node.record
        visible = (node.flags & 0xC00400) == 0 and (node.flags & 0x80000) != 0
        camera = (
            visible
            and record is not None
            and record.type == CAMERA_TYPE
            and (record.flags & 0x80000000) == 0
        )
        if camera:
            assert record is not None
            environment = current["environment"]
            current = stage_camera_node_view(
                node,
                float(environment["aspect"]),
                float(environment["offset_x"]),
                float(environment["offset_y"]),
                int(environment["roll_code"]),
                far_scale,
                environment,
            )
            scaled_cameras[id(current)] = current
        cameras[node] = current
        for child in node.children:
            visit(child)
        if camera and record is not None and (node.flags & 0x400C00) == 0:
            assert record.settings is not None
            if scene.graph.u32(record.settings + 4) != 0:
                current = previous
        if reflection is not None:
            scene_cameras[reflection] = current
            if published is not None:
                published[reflection] = current
            current = previous_camera

    if scene.root is not None:
        visit(scene.root)
    return cameras


__all__ = ["stage_camera_scopes"]
