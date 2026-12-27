# ruff: noqa: E501
"""Stage 100/106/204 网格节点的纯求值与 draw packet 测试。"""

from __future__ import annotations

import math
import struct
from types import SimpleNamespace

import numpy as np
import pytest


class _Graph:
    def __init__(self, size: int = 0x4000) -> None:
        self.data = bytearray(size)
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


def _bits(value: float) -> int:
    return struct.unpack("<I", struct.pack("<f", value))[0]


def _identity() -> np.ndarray:
    return np.eye(4, dtype=np.float32).reshape(-1).copy()


def _node(graph: _Graph, node_type: int, settings: int):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_random import (
        StageRandom,
    )

    scene = SimpleNamespace(
        graph=graph,
        random=StageRandom(3, 7),
        missing=set(),
        class_state={},
        options=SimpleNamespace(skip_unregistered=True, nodes={}, generic_nodes=False),
    )
    record = SimpleNamespace(
        offset=0x80,
        type=node_type,
        settings=settings,
        elements=(),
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
        birth=0.0,
    )
    return node


def _attach_color_and_texture(
    node: SimpleNamespace,
    graph: _Graph,
    *,
    color: int,
    resource: int,
    textures: int = 1,
) -> tuple[SimpleNamespace, SimpleNamespace]:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_graph import (
        StageElementRecord,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_elements import (
        create_elements,
    )

    color_record = StageElementRecord(0x200, 101)
    texture_record = StageElementRecord(0x220, 300)
    graph.pointers[0x214] = 0x300
    graph.set_u32(0x300, color)
    graph.set_u32(0x22C, textures)
    graph.pointers[0x228] = 0x400
    graph.set_u32(0x400, resource)
    graph.set_u32(0x404, 17)
    graph.pointers[0x234] = 0x320
    for index in range(13):
        graph.set_u32(0x320 + index * 4, index)
    node.record.elements = (color_record, texture_record)
    node.elements = create_elements(node)
    return color_record, texture_record


def _mesh_node(
    node_type: int,
    *,
    color: int = 0xFF112233,
    resource: int = 7,
    textures: int = 1,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_elements import (
        ColorElement,
        TextureElement,
        create_elements,
    )

    graph = _Graph()
    settings = 0x100
    node = _node(graph, node_type, settings)
    _attach_color_and_texture(
        node,
        graph,
        color=color,
        resource=resource,
        textures=textures,
    )
    assert isinstance(node.elements[0], ColorElement)
    assert isinstance(node.elements[1], TextureElement)
    assert create_elements(node)
    return graph, settings, node


def test_primitive3d_builds_quads_rewrites_uvs_and_exports_a_stable_packet():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_runtime import (
        NODE_UPDATED,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_mesh import (
        BLANK_TEXTURE,
        PRIMITIVE_3D_TYPE,
        StageMeshPacket,
        primitive3d_node,
        stage_solid_live,
        stage_mesh_packet,
        stage_primitive3d,
        stage_texture_binding,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_basic import (
        vertex_colour,
    )

    graph, settings, node = _mesh_node(PRIMITIVE_3D_TYPE)
    node.record.priority = -4
    graph.set_u32(settings, 4)  # placement mode
    graph.set_f32(settings + 4, 0.0)  # 半径下界
    graph.set_f32(settings + 8, 0.0)  # 半径上界
    graph.set_f32(settings + 16, 2.0)  # width
    graph.set_f32(settings + 20, -1.0)  # width minimum disabled
    graph.set_f32(settings + 24, 4.0)  # height
    graph.set_f32(settings + 28, -1.0)  # height minimum disabled
    graph.set_f32(settings + 32, 0.0)
    graph.set_u32(settings + 12, 2)  # 两个四边形
    graph.set_u32(settings + 48, 0)  # 单纹理 layout

    primitive3d_node.construct(node)
    state = node.extension
    assert state.failure is None
    assert len(state.vertices) == 12 * 6
    assert state.draw.vertex_count == 12
    assert state.draw.layout == 4
    assert state.draw.strip is False
    assert state.draw.sort_distance_offset == 4
    assert state.words[3] == vertex_colour(0xFF112233)
    assert state.vertices[0:3].tolist() == [-1.0, 2.0, 0.0]
    assert state.vertices[4:6].tolist() == [0.0, 0.0]
    assert state.vertices[16:18].tolist() == [1.0, 0.0]

    binding = stage_texture_binding(node)
    assert binding is not None
    assert binding.resource_index == 7
    assert binding.reference_value == 17
    assert len(binding.parameter_words) == 13
    assert stage_primitive3d(node) is state

    packet = stage_mesh_packet(node)
    assert isinstance(packet, StageMeshPacket)
    assert packet.kind == PRIMITIVE_3D_TYPE
    assert packet.draw is state.draw
    assert len(packet.bindings) == 1
    packet.vertices[0] = 99.0
    assert state.vertices[0] == -1.0

    node.elements[1].rect[:] = (0.25, 0.5, 0.75, 1.0)
    node.elements[1].rect_changed = True
    node.elements[0].set_color(0xFF00FF00)
    primitive3d_node.update(node)
    assert state.words[3] == vertex_colour(0xFF00FF00)
    assert state.vertices[4:6].tolist() == [0.25, 0.5]
    assert state.vertices[16:18].tolist() == [0.75, 0.5]

    node.flags = NODE_UPDATED
    assert stage_solid_live(node)
    assert stage_texture_binding(node, 1) is None
    blank = _mesh_node(PRIMITIVE_3D_TYPE, textures=0)[2]
    blank_binding = stage_texture_binding(blank)
    assert blank_binding is not None
    assert blank_binding.resource_index == BLANK_TEXTURE

    zero_width_graph, zero_width_settings, zero_width = _mesh_node(PRIMITIVE_3D_TYPE)
    zero_width_graph.set_u32(zero_width_settings, 4)
    zero_width_graph.set_u32(zero_width_settings + 12, 1)
    zero_width_graph.set_f32(zero_width_settings + 16, 0.0)
    zero_width_graph.set_f32(zero_width_settings + 20, -1.0)
    zero_width_graph.set_f32(zero_width_settings + 24, 2.0)
    zero_width_graph.set_f32(zero_width_settings + 28, -1.0)
    zero_width_graph.set_u32(zero_width_settings + 32, _bits(1.0))
    zero_width_graph.set_u32(zero_width_settings + 48, 0)
    primitive3d_node.construct(zero_width)
    assert math.isnan(float(zero_width.extension.vertices[1]))


def test_primitive3d_normal_layout_tracks_holder_colour_and_uvs():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_mesh import (
        PRIMITIVE_3D_TYPE,
        primitive3d_node,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_basic import (
        vertex_colour,
    )

    graph, settings, node = _mesh_node(PRIMITIVE_3D_TYPE)
    graph.set_u32(settings, 4)
    graph.set_f32(settings + 4, 0.0)
    graph.set_f32(settings + 8, 0.0)
    graph.set_f32(settings + 16, 2.0)
    graph.set_f32(settings + 20, -1.0)
    graph.set_f32(settings + 24, 2.0)
    graph.set_f32(settings + 28, -1.0)
    graph.set_u32(settings + 12, 1)
    graph.set_u32(settings + 48, 1)
    primitive3d_node.construct(node)
    state = node.extension
    assert state.draw.layout == 10
    assert state.normal_vertices is not None
    assert state.normal_vertices[5] == 1.0
    assert state.normal_words[6] == 0xFFFFFFFF
    assert "node 100: normal layout light environment" in node.scene.missing

    node.elements[1].rect[:] = (0.1, 0.2, 0.3, 0.4)
    node.elements[1].rect_changed = True
    node.elements[0].set_color(0xFF010203)
    primitive3d_node.update(node)
    assert state.holder_colour == vertex_colour(0xFF010203)
    assert state.normal_vertices[7:9].tolist() == pytest.approx([0.1, 0.2])


def test_solid_builds_sphere_box_ring_and_cylinder_and_deferred_uvs():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_mesh import (
        SOLID_TYPE,
        solid_node,
        stage_primitive3d,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_basic import (
        vertex_colour,
    )

    cases = [
        (0, 2, 2, True, 8 * 6, 0xFF0000FF),
        (1, 0, 0, False, 36 * 6, 0xFFFFFFFF),
        (4, 0, 0, True, 18 * 6, 0xFF0000FF),
        (3, 0, 0, False, 12 * 6, 0xFF0000FF),
    ]
    for kind, stacks, slices, strip, length, expected_colour in cases:
        graph, settings, node = _mesh_node(SOLID_TYPE, color=0xFF0000FF)
        graph.set_u32(settings, 5)
        graph.set_u32(settings + 4, kind)
        graph.set_f32(settings + 8, 2.0 if kind in {0, 3} else 1.0)
        if kind == 0:
            graph.set_f32(settings + 12, float(stacks))
            graph.set_f32(settings + 16, float(slices))
        elif kind == 1:
            graph.set_f32(settings + 12, 2.0)
            graph.set_f32(settings + 16, 2.0)
            graph.set_u32(settings + 36, 0)
        elif kind == 4:
            graph.set_f32(settings + 12, 2.0)
            graph.set_f32(settings + 16, 3.0)
            graph.set_u32(settings + 20, _bits(2.0))
            graph.set_u32(settings + 36, 1)
        else:
            graph.set_f32(settings + 12, 3.0)
            graph.set_f32(settings + 16, 2.0)
            for word in (7, 8):
                graph.set_u32(settings + word * 4, 255)
            graph.set_u32(settings + 36, 2)
            graph.set_u32(settings + 44, 0)
            graph.set_u32(settings + 48, 0)
        solid_node.construct(node)
        state = node.extension
        assert state.failure is None, kind
        assert len(state.vertices) == length
        assert state.draw.strip is strip
        assert state.words[3] == vertex_colour(expected_colour)

    # Ring 的 rect 更新是延迟的，并且按重复次数展开。
    ring_graph, ring_settings, ring = _mesh_node(SOLID_TYPE)
    ring_graph.set_u32(ring_settings, 5)
    ring_graph.set_u32(ring_settings + 4, 4)
    ring_graph.set_f32(ring_settings + 8, 1.0)
    ring_graph.set_f32(ring_settings + 12, 2.0)
    ring_graph.set_f32(ring_settings + 16, 3.0)
    ring_graph.set_u32(ring_settings + 20, _bits(2.0))
    ring_graph.set_u32(ring_settings + 36, 1)
    solid_node.construct(ring)
    ring.elements[1].rect[:] = (0.1, 0.2, 0.7, 0.8)
    ring.elements[1].rect_changed = True
    solid_node.update(ring)
    assert ring.extension.vertices[4:6].tolist() == pytest.approx([0.1, 0.2])
    assert not ring.elements[1].rect_changed
    assert stage_primitive3d(ring) is None


def test_multi_primitive_uses_authored_strip_colours_and_planar_bounds():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_graph import (
        StageElementRecord,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_elements import (
        create_elements,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_mesh import (
        MULTI_PRIMITIVE_TYPE,
        multi_primitive_node,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_basic import (
        vertex_colour,
    )

    graph, settings, node = _mesh_node(MULTI_PRIMITIVE_TYPE)
    geometry_record = StageElementRecord(0x240, 102)
    node.record.elements = (*node.record.elements, geometry_record)
    node.elements = create_elements(node)
    graph.set_u32(settings, 0)
    graph.set_u32(settings + 4, 0)
    graph.set_u32(settings + 8, 0)
    graph.pointers[0x254] = 0x500
    graph.set_u32(0x500, 3)
    graph.pointers[0x504] = 0x600
    authored = [
        (0.1, 0.2, 0xFF112233, 0.0, 0.0, 0.0),
        (0.4, 0.5, 0xFF445566, 2.0, 0.0, 0.0),
        (0.8, 0.9, 0xFF778899, 0.0, 4.0, 0.0),
    ]
    for index, (u, v, colour, x, y, z) in enumerate(authored):
        at = 0x600 + index * 24
        graph.set_f32(at, u)
        graph.set_f32(at + 4, v)
        graph.set_u32(at + 8, colour)
        graph.set_f32(at + 12, x)
        graph.set_f32(at + 16, y)
        graph.set_f32(at + 20, z)

    multi_primitive_node.construct(node)
    state = node.extension
    assert state.failure is None
    assert state.count == 3
    assert state.draw.strip is True
    assert state.vertices[4:6].tolist() == pytest.approx([0.1, 0.2])
    assert state.words[3] == vertex_colour(0xFF112233)

    node.elements[1].rect[:] = (0.25, 0.5, 1.0, 1.0)
    node.elements[1].rect_changed = True
    node.elements[0].set_color(0x80FFFFFF)
    multi_primitive_node.update(node)
    assert state.vertices[4:6].tolist() == pytest.approx([0.35, 0.7])
    assert state.words[3] == vertex_colour(0x80112233)

    graph.set_u32(settings + 8, 1)
    graph.set_u32(settings + 12, _bits(0.0))
    graph.set_u32(settings + 16, _bits(0.0))
    graph.set_u32(settings + 20, _bits(2.0))
    graph.set_u32(settings + 24, _bits(2.0))
    multi_primitive_node.construct(node)
    planar = node.extension
    assert planar.planar is True
    assert planar.vertices[4:6].tolist() == [0.0, 2.0]
    assert planar.vertices[10:12].tolist() == [2.0, 2.0]
    assert planar.vertices[16:18].tolist() == [0.0, 0.0]

    for index in range(3):
        graph.set_f32(0x600 + index * 24 + 12, 0.0)
    multi_primitive_node.construct(node)
    assert math.isnan(float(node.extension.vertices[4]))
