# ruff: noqa: E501
"""Stage 运行时、controller、排序与 element 状态测试。"""

from __future__ import annotations

import struct
from types import SimpleNamespace

import numpy as np
import pytest


def _graph() -> SimpleNamespace:
    data = bytearray(0x10000)
    pointers: dict[int, int] = {}

    def pointer(at: int) -> int | None:
        if at in pointers:
            return pointers[at]
        value = struct.unpack_from("<I", data, at)[0]
        return None if value == 0 else value

    return SimpleNamespace(
        data=data,
        pointers=pointers,
        u32=lambda at: struct.unpack_from("<I", data, at)[0],
        i32=lambda at: struct.unpack_from("<i", data, at)[0],
        f32=lambda at: struct.unpack_from("<f", data, at)[0],
        pointer=pointer,
        target=lambda at: pointer(at),
        text=lambda at: bytes(data[at : data.index(0, at)]).decode("latin1"),
    )


def _u32(graph: SimpleNamespace, at: int, value: int) -> None:
    struct.pack_into("<I", graph.data, at, value & 0xFFFFFFFF)


def _i32(graph: SimpleNamespace, at: int, value: int) -> None:
    struct.pack_into("<i", graph.data, at, value)


def _f32(graph: SimpleNamespace, at: int, value: float) -> None:
    struct.pack_into("<f", graph.data, at, value)


def test_stage_blend_clock_order_and_random_snapshot():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_blend import (
        StageBlend,
        stage_node_blend,
        stage_blend_sort_flags,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_clock import (
        STAGE_LEAD_IN_TICKS,
        stage_frame_for_seconds,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_order import (
        stage_draw_key,
        stage_mesh_pass,
        stage_node_layer,
        stage_model_depth,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_random import (
        StageRandom,
        floor_f32,
        seeded_value,
    )

    assert stage_node_blend(17, 0) is None
    assert stage_node_blend(17, 6) == StageBlend(1, 1, 3, 1, 0, 1, 0)
    assert stage_node_blend(49, 4) == StageBlend(1, 5, 2, 1, 0, 0, 0)
    assert stage_node_blend(1, 1) == StageBlend(0, 5, 6, 1, 1, 1, 1)
    assert stage_blend_sort_flags(stage_node_blend(1, 1)) == 0x40
    assert stage_blend_sort_flags(stage_node_blend(17, 6)) == 0x20
    with pytest.raises(ValueError, match="blend row"):
        stage_node_blend(1, 9)
    with pytest.raises(ValueError, match="blend row"):
        stage_node_blend(1, -1)

    assert STAGE_LEAD_IN_TICKS == 223
    assert stage_frame_for_seconds(0) == 224
    assert stage_frame_for_seconds(1) == 284
    assert stage_frame_for_seconds(-3) == 224
    assert stage_frame_for_seconds(150.25) == 150.25 * 60 + 224

    root = SimpleNamespace(record=None, parent=None)
    child = SimpleNamespace(record=SimpleNamespace(layer=-1, priority=1), parent=root)
    assert stage_node_layer(child) == 5
    assert (
        stage_draw_key(
            SimpleNamespace(record=SimpleNamespace(layer=0, priority=0x7F), parent=None)
        )
        == 0xFF
    )
    assert (
        stage_draw_key(
            SimpleNamespace(record=SimpleNamespace(layer=1, priority=1), parent=None)
        )
        == 0x8181
    )
    assert stage_mesh_pass(0x20, 0, 0) == 16
    assert stage_mesh_pass(0x40, 0, 0) == 12
    assert stage_mesh_pass(0x80, 0, 0) == 4
    assert stage_mesh_pass(0, 1, 0) is None
    assert stage_model_depth(
        np.eye(4, dtype=np.float32).reshape(-1),
        np.eye(4, dtype=np.float32).reshape(-1),
        np.eye(4, dtype=np.float32).reshape(-1),
        0.124,
    ) == np.float32(0.124)

    random = StageRandom(0, 0)
    state = random.snapshot()
    draws = [random.int_below(100) for _ in range(4)]
    random.restore(state)
    assert [random.int_below(100) for _ in range(4)] == draws
    assert floor_f32(1.9) == 1.0
    assert seeded_value(0, 10, 20) == np.float32(
        np.float32(np.float32(6 * np.float32(0.0039215689)) * np.float32(10)) + 10
    )


def test_runtime_controller_schedules_child_and_state_machine_steps():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_graph import (
        StageNodeRecord,
        StageStateRecord,
        StageControllerRecord,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_random import (
        StageRandom,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_runtime import (
        StageHeldState,
        StageSceneOptions,
        set_state,
        live_nodes,
        resolve_state,
        step_stage_scenes,
        create_stage_scene,
    )

    graph = _graph()
    spawn_parameters = 0x300
    _f32(graph, spawn_parameters + 8, 0.0)
    _u32(graph, spawn_parameters + 48, 99)
    child_record = StageNodeRecord(
        offset=0x100,
        index=1,
        parent=None,
        type=6001010,
        id=21,
        flags=1 | 8,
        coordinate_mode=1,
        translation_only=1,
        default_state=0,
        controller=StageControllerRecord(0x200, 4, spawn_parameters),
        states=(
            StageStateRecord(0x400, 0, 0, 0, 0, -1, -1, ()),
            StageStateRecord(0x420, 1, 5, 1, 0, 0, -1, ()),
        ),
    )
    root_record = StageNodeRecord(
        offset=0x80,
        index=0,
        parent=None,
        type=3,
        id=1,
        flags=8,
        coordinate_mode=0,
        translation_only=0,
        default_state=0,
        controller=StageControllerRecord(0x180, 2, 0x280),
        states=(StageStateRecord(0x380, 0, 0, 0, 0, -1, -1, ()),),
        children=[child_record],
    )
    child_record.parent = root_record
    graph.root = root_record
    options = StageSceneOptions(
        graph=graph,
        random=StageRandom(0, 0),
        motions={},
        nodes={},
        generic_nodes=True,
        held_states={21: StageHeldState(5, -1)},
    )
    scene = create_stage_scene(options)
    assert scene.root is not None
    assert resolve_state(scene.root, -2, True) == 0
    step_stage_scenes([scene])
    assert len(scene.root.children) == 1
    child = scene.root.children[0]
    assert child.birth == 0.0
    assert child.state_index == 1
    set_state(child, 0, False)
    assert child.state_index == 0
    assert len(live_nodes(scene)) == 2
    assert scene.tick == 1


def test_elements_keep_zero_count_lists_lazy_and_publish_camera_animation_words():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_graph import (
        StageElementRecord,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_elements import (
        ModelElement,
        CameraElement,
        AnimationElement,
        create_elements,
    )

    calls: list[int] = []

    class LazyGraph:
        def pointer(self, at: int) -> int | None:
            calls.append(at)
            return 0xFFFFFFFC

        def u32(self, at: int) -> int:
            return 0

    scene = SimpleNamespace(graph=LazyGraph(), class_state={})
    node = SimpleNamespace(
        scene=scene,
        record=SimpleNamespace(
            elements=(
                StageElementRecord(0, 200),
                StageElementRecord(32, 600),
                StageElementRecord(64, 400),
            )
        ),
        elements=[],
    )
    node.elements = create_elements(node)
    assert isinstance(node.elements[0], ModelElement)
    assert isinstance(node.elements[1], CameraElement)
    assert node.elements[1].count == 0
    assert isinstance(node.elements[2], AnimationElement)
    assert node.elements[2].count == 0
    assert calls == []

    animation = node.elements[2]
    animation.set_frame(3.5)
    animation.select(0, 7)
    animation.finish()
    animation.pause()
    words = dict(animation.words())
    assert words[2] == 0xFFFF0030
    assert words[6] == 0
    assert words[10] == 7
    animation.resume()
    assert animation.flags == 0x10


def test_material_element_initializes_property_order_and_avoids_partial_register():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_graph import (
        StageElementRecord,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_elements import (
        MaterialElement,
        CollisionElement,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_collision import (
        bind_stage_collisions,
        run_collision_queries,
    )

    graph = _graph()
    graph.pointers[0x114] = 0x400
    for word, value in ((1, 1.0), (2, 2.0), (3, 3.0), (4, 4.0), (5, 5.0), (7, 7.0)):
        _f32(graph, 0x400 + word * 4, value)
    scene_a = SimpleNamespace(graph=graph, class_state={})
    scene_b = SimpleNamespace(graph=graph, class_state={})
    bind_stage_collisions((scene_a, scene_b))
    node = SimpleNamespace(scene=scene_a, elements=[], record=None)
    material = MaterialElement(StageElementRecord(0x100, 6003002), node)
    assert material.values.tolist() == [1, 2, 3, 4, 5, 7]
    material.set_parameter(2, 9.0)
    assert material.values[2] == 9.0
    _u32(graph, 0x400, 3)
    _f32(graph, 0x404, 0.0)
    _f32(graph, 0x408, 0.0)
    _f32(graph, 0x40C, 0.0)
    _f32(graph, 0x410, 2.0)
    graph.pointers[0x114] = 0x400
    _u32(graph, 0x400 + 32, 1)
    sphere = CollisionElement(StageElementRecord(0x100, 1001), node)
    assert sphere.registered
    assert sphere.world.tolist() == [0, 0, 0, 0, 2]
    sphere.dispose()
    assert not sphere.registered
    run_collision_queries(scene_a)


def test_stage_scene_options_reject_invalid_light_groups():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_graph import (
        StageNodeRecord,
        StageStateRecord,
        StageControllerRecord,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_random import (
        StageRandom,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_runtime import (
        StageLightGroups,
        StageSceneOptions,
        StageRuntimeRangeError,
        create_stage_scene,
    )

    graph = _graph()
    root = StageNodeRecord(
        0x80,
        0,
        None,
        type=3,
        id=1,
        controller=StageControllerRecord(0x180, 4, 0x280),
        states=(StageStateRecord(0x380, 0, 0, 0, 0, -1, -1, ()),),
    )
    graph.root = root
    options = StageSceneOptions(
        graph=graph,
        random=StageRandom(),
        motions={},
        nodes={},
        generic_nodes=True,
        light_groups=StageLightGroups((0, 1, 2, 3, 4, 5, 6, 7, 8, 32)),
    )
    with pytest.raises(StageRuntimeRangeError, match="light-group"):
        create_stage_scene(options)


def test_sibling_state_search_starts_at_the_identity_not_the_first_sibling():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_graph import (
        StageNodeRecord,
        StageStateRecord,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_runtime import (
        StageNode,
        _search_siblings,
    )

    scene = SimpleNamespace(class_state={})

    def node(record, parent):
        return StageNode(
            scene=scene,
            record=record,
            parent=parent,
            coordinate_parent=parent,
            coordinate_mode=0,
            translation_only=0,
            children=[],
            id=record.id if record is not None else 0,
            ordinal=0,
            count=1,
            spawn_index=0,
            birth=0.0,
            end=-1.0,
            state_index=0,
            flags=0,
            delta=1.0,
            half_rate_phase=0,
            world=np.eye(4, dtype=np.float32).reshape(-1),
            local=np.eye(4, dtype=np.float32).reshape(-1),
        )

    states = (
        StageStateRecord(0, 0, 0, 0, 0, -1, -1, ()),
        StageStateRecord(0x20, 1, 9, 0, 0, 0, -1, ()),
    )
    root = node(None, None)
    first_record = StageNodeRecord(
        0,
        1,
        None,
        type=200,
        id=42,
        states=states,
    )
    first = node(first_record, root)
    start = node(None, root)
    root.children = [first, start]
    _search_siblings(start, 42, 9, -1)
    assert first.state_index == 0
