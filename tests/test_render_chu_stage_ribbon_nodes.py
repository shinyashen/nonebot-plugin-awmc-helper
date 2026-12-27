# ruff: noqa: E501
"""Stage 103/102 ribbon 历史采样、几何更新与端点解析测试。"""

from __future__ import annotations

import struct
from types import SimpleNamespace

import numpy as np
import pytest


def _bits(value: float) -> int:
    return struct.unpack("<I", struct.pack("<f", value))[0]


def _identity() -> np.ndarray:
    return np.eye(4, dtype=np.float32).reshape(-1).copy()


def _translated(x: float, y: float, z: float) -> np.ndarray:
    matrix = _identity()
    matrix[12:15] = (x, y, z)
    return matrix


class _Graph:
    def __init__(self) -> None:
        self.data = bytearray(0x4000)
        self.pointers: dict[int, int] = {}

    def u32(self, at: int) -> int:
        return struct.unpack_from("<I", self.data, at)[0]

    def i32(self, at: int) -> int:
        return struct.unpack_from("<i", self.data, at)[0]

    def f32(self, at: int) -> float:
        return struct.unpack_from("<f", self.data, at)[0]

    def pointer(self, at: int) -> int | None:
        if at in self.pointers:
            return self.pointers[at]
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


def _behavior_fixture(node_type: int, words: list[int]):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_graph import (
        StageElementRecord,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_random import (
        StageRandom,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_elements import (
        create_elements,
    )

    graph = _Graph()
    settings = 0x100
    for index, word in enumerate(words):
        graph.set_u32(settings + index * 4, word)
    graph.set_i32(0x8C, 1)
    color_record = StageElementRecord(0x200, 101)
    texture_record = StageElementRecord(0x220, 300)
    graph.pointers[0x214] = 0x300
    graph.set_u32(0x300, 0xFF336699)
    graph.set_u32(0x22C, 1)
    graph.pointers[0x228] = 0x400
    graph.set_u32(0x400, 11)
    graph.set_u32(0x404, 7)
    graph.pointers[0x234] = 0x320
    for index in range(13):
        graph.set_u32(0x320 + index * 4, index)
    scene = SimpleNamespace(
        graph=graph,
        random=StageRandom(1, 2),
        missing=set(),
        class_state={},
        options=SimpleNamespace(skip_unregistered=True, nodes={}, generic_nodes=False),
    )
    record = SimpleNamespace(
        offset=0x80,
        type=node_type,
        settings=settings,
        elements=(color_record, texture_record),
        priority=0,
        flags=0,
        draw_coordinate_mode=0,
        layer=0,
    )
    node = SimpleNamespace(
        scene=scene,
        record=record,
        elements=[],
        parent=None,
        coordinate_parent=None,
        coordinate_mode=0,
        translation_only=0,
        flags=0x1A80,
        delta=1.0,
        fixed_world=None,
        offset=None,
        carry=None,
        world=_identity(),
        local=_identity(),
        before=[],
        state_motions=[],
        after=[],
        pending=[],
        ordinal=0,
    )
    node.elements = list(create_elements(node))
    return node


def _ribbon_settings(
    *,
    interpolation: int = 0,
    mode: int = 0,
    distance_uv: bool = True,
    capacity: int = 4,
    segments: int = 3,
) -> tuple[int, ...]:
    words = [0] * 12
    words[0] = mode
    words[1] = interpolation
    words[2] = capacity
    words[3] = segments
    words[4] = _bits(2.0)
    words[5] = _bits(2.0)
    words[6] = 255
    words[7] = 0
    words[8] = _bits(1.0)
    words[9] = 0
    words[10] = 0
    words[11] = 1 if distance_uv else 0
    return tuple(words)


def test_ribbon_history_sampling_and_camera_facing_strip_match_upstream():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_ribbon import (
        create_ribbon,
        advance_ribbon,
        sample_ribbon_history,
    )

    history = np.zeros(12, dtype=np.float32)
    history[3] = 1.0
    history[6] = 4.0
    history[9] = 9.0
    centers = np.zeros(9, dtype=np.float32)
    sample_ribbon_history(history, centers, 2, 4, 0)
    assert centers.tolist() == [0.0, 0.0, 0.0, 2.5, 0.0, 0.0, 9.0, 0.0, 0.0]
    sample_ribbon_history(history, centers, 2, 4, 1)
    assert centers.tolist() == [0.0, 0.0, 0.0, 2.25, 0.0, 0.0, 9.0, 0.0, 0.0]

    state = create_ribbon(
        _ribbon_settings(distance_uv=True),
        0xFF112233,
    )
    camera = (0.0, 0.0, 10.0)
    rect = (0.0, 0.0, 1.0, 1.0)
    advance_ribbon(state, (0.0, 0.0, 0.0), camera, 0xFF112233, rect)
    assert state.active == 1
    assert state.control == 1
    advance_ribbon(state, (2.0, 0.0, 0.0), camera, 0xFF112233, rect)
    assert state.active == 2
    assert state.vertices == 4
    assert state.pairs[0:3].tolist() == [2.0, -1.0, 0.0]
    assert state.pairs[4:7].tolist() == [2.0, 1.0, 0.0]
    assert state.pairs[10:13].tolist() == [0.0, -1.0, 0.0]
    assert state.pairs[14:17].tolist() == [0.0, 1.0, 0.0]
    assert state.pairs[8] == 0.0
    assert state.pairs[18] == -2.0
    assert state.pairs[38] == -2.0
    assert state.words[9] == 0xFF112233
    # 上游在 direct 模式下按 active-1 重算 alphaStep，随后逐项累加。
    assert state.words[[9, 19, 29, 39]].tolist() == [
        0xFF112233,
        0x00112233,
        0x01112233,
        0x00112233,
    ]

    advance_ribbon(state, (4.0, 0.0, 0.0), camera, 0xFF112233, rect)
    assert state.active == 3
    assert state.vertices == 6
    state.control = 3
    before = state.history.copy()
    advance_ribbon(state, (8.0, 2.0, 0.0), camera, 0xFF112233, rect)
    assert np.array_equal(state.history, before)


def test_ribbon102_samples_both_edges_colours_and_stops_when_control_is_three():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_ribbon import (
        create_ribbon102,
        advance_ribbon102,
    )

    words = [0] * 30
    words[0] = 0  # interpolation
    words[1] = 4  # capacity
    words[2] = 3  # segments
    words[3] = 32
    words[4] = 224
    words[5] = _bits(1.0)
    words[6] = _bits(0.0)
    words[7] = 0  # endpoint mode 0
    words[8] = 0
    words[9] = 0
    words[10] = 0
    words[11] = 0
    words[12] = _bits(0.0)
    words[13] = _bits(0.0)
    words[14] = _bits(0.0)
    words[15] = _bits(0.0)
    words[17] = 0xFF00FF00
    words[18] = 0
    words[19] = 0
    words[20] = 0
    words[21] = 0
    words[22] = 0
    words[23] = _bits(0.0)
    words[24] = _bits(0.0)
    words[25] = _bits(0.0)
    words[26] = _bits(0.0)
    words[28] = 0xFFFF0000
    words[29] = 0

    state = create_ribbon102(tuple(words))
    assert state.vertices.size == (3 + 1) * 2 * 6
    assert state.colours.tolist() == [
        0x2000FF00,
        0x20FF0000,
        0x2000FF00,
        0x20FF0000,
        0x6000FF00,
        0x60FF0000,
        0xA000FF00,
        0xA0FF0000,
    ]
    rect = (0.0, 0.0, 1.0, 1.0)
    advance_ribbon102(
        state,
        (
            np.asarray((0.0, 0.0, 0.0), dtype=np.float32),
            np.asarray((0.0, 2.0, 0.0), dtype=np.float32),
        ),
        0xFFFFFFFF,
        rect,
    )
    assert state.active == 1
    advance_ribbon102(
        state,
        (
            np.asarray((3.0, 0.0, 0.0), dtype=np.float32),
            np.asarray((3.0, 2.0, 0.0), dtype=np.float32),
        ),
        0xFFFFFFFF,
        rect,
    )
    assert state.active == 2
    assert state.vertices[0:3].tolist() == [3.0, 0.0, 0.0]
    assert state.vertices[6:9].tolist() == [3.0, 2.0, 0.0]
    assert state.vertices[12:15].tolist() == pytest.approx([2.0, 0.0, 0.0])
    assert state.vertices[18:21].tolist() == pytest.approx([2.0, 2.0, 0.0])
    assert state.vertices[30:33].tolist() == pytest.approx([1.0, 2.0, 0.0])
    assert state.words[3] == 0x2000FF00
    assert state.vertices[4:6].tolist() == [0.0, 0.0]

    state.control = 3
    before = state.histories[0].copy()
    advance_ribbon102(
        state,
        (
            np.asarray((99.0, 0.0, 0.0), dtype=np.float32),
            np.asarray((99.0, 2.0, 0.0), dtype=np.float32),
        ),
        0xFFFFFFFF,
        rect,
    )
    assert np.array_equal(state.histories[0], before)


def test_ribbon102_resolves_a_non_first_sibling_without_dataclass_array_equality():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_random import (
        StageRandom,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_runtime import (
        StageNode,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_ribbon import (
        create_ribbon102,
        update_ribbon102_endpoints,
    )

    scene = SimpleNamespace(
        random=StageRandom(0, 0),
        options=SimpleNamespace(nodes={}),
        class_state={},
    )

    def node(identifier: int, world: np.ndarray, parent=None):
        return StageNode(
            scene=scene,
            record=SimpleNamespace(id=identifier, type=999),
            parent=parent,
            coordinate_parent=parent,
            coordinate_mode=0,
            translation_only=0,
            children=[],
            id=identifier,
            ordinal=0,
            count=1,
            spawn_index=0,
            birth=0.0,
            end=-1.0,
            state_index=0,
            flags=0,
            delta=1.0,
            half_rate_phase=0,
            world=world,
            local=_identity(),
        )

    root = node(1, _identity())
    first = node(21, _translated(1.0, 0.0, 0.0), root)
    start = node(23, _translated(1.0, 1.0, 1.0), root)
    target = node(22, _translated(5.0, 6.0, 7.0), root)
    root.children = [first, start, target]

    words = [0] * 30
    words[0] = 0
    words[1] = 4
    words[2] = 3
    words[3] = 255
    words[4] = 0
    words[5] = _bits(1.0)
    words[6] = _bits(0.0)
    words[7] = 2  # 从当前节点之后查找 id
    words[8] = 22
    words[9] = 0
    words[10] = -1
    words[11] = 0
    words[17] = 0xFFFFFFFF
    words[18] = 0
    words[28] = 0xFFFFFFFF
    state = create_ribbon102(tuple(words))
    endpoints = (
        np.zeros(3, dtype=np.float32),
        np.zeros(3, dtype=np.float32),
    )
    update_ribbon102_endpoints(start, state, endpoints)
    assert endpoints[0].tolist() == [6.0, 7.0, 8.0]
    assert endpoints[1].tolist() == [1.0, 1.0, 1.0]


def test_ribbon_behavior_nodes_update_draw_state_and_register_all_new_types():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_runtime import (
        NODE_UPDATED,
        NODE_FIXED_WORLD,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_registry import (
        STAGE_NODES,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_mesh import (
        stage_texture_binding,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_ribbon import (
        ribbon_node,
        stage_ribbon,
        ribbon102_node,
        stage_ribbon102,
        stage_ribbon_live,
        stage_ribbon102_live,
    )

    ribbon = _behavior_fixture(
        103,
        list(_ribbon_settings(mode=1, distance_uv=False)),
    )
    ribbon.flags |= NODE_FIXED_WORLD
    ribbon.fixed_world = _translated(2.0, 3.0, 4.0)
    ribbon_node.construct(ribbon)
    assert ribbon.extension.draw_world is not None
    assert ribbon.extension.draw_world.tolist() == _identity().tolist()
    assert stage_ribbon(ribbon) is None
    ribbon_node.update(ribbon)
    assert stage_ribbon(ribbon) is None
    ribbon_node.update(ribbon)
    ribbon_state = stage_ribbon(ribbon)
    assert ribbon_state is ribbon.extension
    assert ribbon_state.ribbon.active == 2
    assert ribbon_state.draw.vertex_count == 4
    assert ribbon_state.draw_world[12:15].tolist() == [2.0, 3.0, 4.0]
    assert ribbon.world[12:15].tolist() == [0.0, 0.0, 0.0]
    ribbon.flags |= NODE_UPDATED
    assert stage_ribbon_live(ribbon)
    ribbon_node.set_control(ribbon, 3)
    assert ribbon_state.ribbon.control == 3

    words = [0] * 30
    words[0] = 0
    words[1] = 4
    words[2] = 3
    words[3] = 255
    words[4] = 0
    words[5] = _bits(1.0)
    words[6] = 0
    words[7] = 0
    words[8] = 0
    words[9] = 0
    words[10] = 0
    words[11] = 0
    words[12] = 0
    words[13] = 0
    words[14] = 0
    words[15] = 0
    words[17] = 0xFFFFFFFF
    words[18] = 0
    words[19] = 0
    words[20] = 0
    words[21] = 0
    words[22] = 0
    words[23] = 0
    words[24] = 0
    words[25] = 0
    words[26] = 0
    words[28] = 0xFFFFFFFF
    words[29] = 0
    ribbon_102 = _behavior_fixture(102, words)
    ribbon102_node.construct(ribbon_102)
    assert stage_ribbon102(ribbon_102) is None
    ribbon102_node.update(ribbon_102)
    assert stage_ribbon102(ribbon_102) is None
    ribbon102_node.update(ribbon_102)
    ribbon_102_state = stage_ribbon102(ribbon_102)
    assert ribbon_102_state is ribbon_102.extension
    assert ribbon_102_state.ribbon.active == 2
    assert ribbon_102_state.draw.vertex_count == 8
    ribbon_102.flags |= NODE_UPDATED
    assert stage_ribbon102_live(ribbon_102)
    ribbon102_node.set_control(ribbon_102, 3)
    assert ribbon_102_state.ribbon.control == 3

    binding = stage_texture_binding(ribbon)
    assert binding is not None
    assert binding.resource_index == 11
    assert STAGE_NODES[103] is ribbon_node
    assert STAGE_NODES[102] is ribbon102_node
    assert STAGE_NODES[6001008].type == 6001008
    assert STAGE_NODES[205].type == 205
    assert STAGE_NODES[209].type == 209
    assert STAGE_NODES[100].type == 100
    assert STAGE_NODES[106].type == 106
    assert STAGE_NODES[204].type == 204
