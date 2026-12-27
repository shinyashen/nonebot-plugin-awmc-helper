# ruff: noqa: E501
"""Stage 相机节点、视口和场景相机发布接口测试。"""

from __future__ import annotations

import struct
from types import SimpleNamespace

import numpy as np


class _Graph:
    def __init__(self, size: int = 0x2000) -> None:
        self.data = bytearray(size)

    def u32(self, at: int) -> int:
        return struct.unpack_from("<I", self.data, at)[0]

    def i32(self, at: int) -> int:
        return struct.unpack_from("<i", self.data, at)[0]

    def f32(self, at: int) -> float:
        return struct.unpack_from("<f", self.data, at)[0]

    def pointer(self, at: int) -> int | None:
        value = self.u32(at)
        return None if value == 0 else value

    def target(self, at: int) -> int:
        value = self.pointer(at)
        assert value is not None
        return value

    def set_u32(self, at: int, value: int) -> None:
        struct.pack_into("<I", self.data, at, value & 0xFFFFFFFF)

    def set_i32(self, at: int, value: int) -> None:
        struct.pack_into("<i", self.data, at, value)

    def set_f32(self, at: int, value: float) -> None:
        struct.pack_into("<f", self.data, at, value)


def test_stage_camera_node_view_retained_environment_and_viewport():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_view import (
        stage_camera_viewport,
        stage_camera_node_view,
        stage_scene_camera_view,
        bind_stage_scene_cameras,
        stage_scene_camera_from_display,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_graph import (
        StageElementRecord,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_elements import (
        MatrixElement,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_motion_math import (
        set_identity,
    )

    graph = _Graph()
    settings = 0x300
    graph.set_f32(settings, -1.0)
    graph.set_u32(settings + 4, 0)
    graph.set_u32(settings + 8, 0)
    graph.set_f32(settings + 12, 30.0)
    graph.set_f32(settings + 16, 1.0)
    graph.set_f32(settings + 20, 1000.0)
    graph.set_f32(settings + 24, -1.0)
    graph.set_i32(settings + 68, -1)
    graph.set_i32(settings + 80, -1)
    graph.set_i32(settings + 92, -1)
    graph.set_u32(settings + 44, 1)
    graph.set_f32(settings + 48, 10.0)
    graph.set_f32(settings + 52, 20.0)
    graph.set_f32(settings + 56, 640.0)
    graph.set_f32(settings + 60, 360.0)
    graph.set_u32(settings + 64, 1)
    node = SimpleNamespace(
        scene=SimpleNamespace(
            graph=graph,
            options=SimpleNamespace(
                viewport=(1280, 720),
                generic_nodes=True,
                nodes={},
                target_scene="",
                model=None,
                animation=None,
            ),
            class_state={},
            missing=set(),
        ),
        record=SimpleNamespace(type=6000001, flags=0, settings=settings),
        flags=0,
        world=np.eye(4, dtype=np.float32).reshape(-1),
        parent=None,
        children=[],
        elements=[],
        controller=SimpleNamespace(age=0.0),
        delta=1.0,
        before=[],
        state_motions=[],
        after=[],
        pending=[],
        fixed_world=None,
        offset=None,
        carry=None,
        coordinate_parent=None,
        coordinate_mode=0,
        translation_only=0,
        extension=None,
    )
    node.world[12:15] = (5, 6, 0)
    unused = MatrixElement(StageElementRecord(0, 100))
    eye = MatrixElement(StageElementRecord(0, 100))
    target = MatrixElement(StageElementRecord(16, 100))
    set_identity(unused.matrix)
    set_identity(eye.matrix)
    set_identity(target.matrix)
    eye.matrix[12:15] = (0, 0, 200)
    node.elements = [unused, eye, target]
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_view import (
        stage_camera_node,
    )

    stage_camera_node.construct(node)
    stage_camera_node.update(node)
    eye.matrix[12:15] = (0, 0, 200)
    node.world[12:15] = (5, 6, 0)
    view = stage_camera_node_view(node, 16 / 9)
    assert abs(view["fov_degrees"] - 30.0) < 0.01
    assert view["aspect"] == np.float32(16 / 9)
    assert view["projection"].shape == (16,)
    assert view["view_projection"].shape == (16,)
    assert stage_camera_viewport(node) == {
        "left": 15,
        "top": 26,
        "right": 655,
        "bottom": 386,
    }

    environment = stage_scene_camera_from_display(
        {
            "eye": (0, 0, 200),
            "target": (0, 0, 0),
            "up": (0, 1, 0),
            "fov_code": 10922,
            "near": 1.0,
            "far": 1000.0,
            "aspect": 16 / 9,
            "roll_code": 0,
            "offset_x": 0.0,
            "offset_y": 0.0,
        }
    )
    assert environment["view_projection"].shape == (16,)
    scene_a = node.scene
    scene_b = SimpleNamespace(class_state={}, options=node.scene.options)
    bind_stage_scene_cameras([scene_a, scene_b], environment["environment"])
    scene_a.class_state["camera.scene-publication"]["targets"][""] = {
        **environment,
        "display_bounds": (1280, 720),
    }
    assert stage_scene_camera_view(scene_a)["view_projection"].shape == (16,)
