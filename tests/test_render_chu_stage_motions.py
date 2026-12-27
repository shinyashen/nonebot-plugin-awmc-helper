# ruff: noqa: E501
"""Stage motion 纯求值与状态机测试。"""

from __future__ import annotations

import struct
from types import SimpleNamespace

import numpy as np
import pytest


class _Graph:
    def __init__(self, size: int = 0x10000) -> None:
        self.data = bytearray(size)
        self.pointers: dict[int, int] = {}
        self.pointer_calls: list[int] = []

    def u32(self, at: int) -> int:
        return struct.unpack_from("<I", self.data, at)[0]

    def i32(self, at: int) -> int:
        return struct.unpack_from("<i", self.data, at)[0]

    def f32(self, at: int) -> float:
        return struct.unpack_from("<f", self.data, at)[0]

    def pointer(self, at: int) -> int | None:
        self.pointer_calls.append(at)
        if at in self.pointers:
            return self.pointers[at]
        value = self.u32(at)
        return None if value == 0 else value

    def target(self, at: int) -> int:
        value = self.pointer(at)
        assert value is not None
        return value

    def text(self, at: int) -> str:
        end = self.data.index(0, at)
        return bytes(self.data[at:end]).decode("latin1")

    def set_u32(self, at: int, value: int) -> None:
        struct.pack_into("<I", self.data, at, value & 0xFFFFFFFF)

    def set_i32(self, at: int, value: int) -> None:
        struct.pack_into("<i", self.data, at, value)

    def set_f32(self, at: int, value: float) -> None:
        struct.pack_into("<f", self.data, at, value)


def _identity() -> np.ndarray:
    return np.eye(4, dtype=np.float32).reshape(-1)


def test_placement_erase_and_change_state_motion_contracts():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_motions_transform import (
        erase_motion,
        change_state_motion,
        fan_placement_motion,
        table_placement_motion,
        linear_placement_motion,
    )

    graph = _Graph()
    scene = SimpleNamespace(
        graph=graph, random=SimpleNamespace(int_range=lambda a, b: a)
    )
    node = SimpleNamespace(
        scene=scene,
        world=_identity(),
        local=_identity(),
        count=3,
        ordinal=1,
        spawn_index=1,
        parent=None,
        flags=0,
        children=[],
        controller=None,
        record=SimpleNamespace(id=7),
        delta=1.0,
    )
    for axis, value in enumerate((10, 20, 30)):
        graph.set_f32(axis * 4, value)
        graph.set_f32(16 + axis * 4, value * 2)
    placement = linear_placement_motion.create(
        scene,
        node,
        SimpleNamespace(type=200, data=0, ordinal=-1, start=0, length=-1),
    )
    scratch = _identity()
    assert placement.update(node, scratch)
    assert node.world[12:15].tolist() == [15, 30, 45]
    assert scratch[12:15].tolist() == [15, 30, 45]

    graph.set_u32(0x100, 1)
    graph.set_u32(0x104, 1)
    for axis in range(1, 4):
        graph.set_u32(0x100 + axis * 4, 1 if axis == 1 else 0)
    erase_node = SimpleNamespace(
        world=np.eye(4, dtype=np.float32).reshape(-1),
    )
    erase_node.world[12:15] = (4, 5, 6)
    erase_node.world[0] = 2
    erase = erase_motion.create(
        scene,
        erase_node,
        SimpleNamespace(type=105, data=0x100, ordinal=-1, start=0, length=-1),
    )
    scratch = _identity()
    assert erase.update(erase_node, scratch)
    assert erase_node.world.tolist() == [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 5, 6, 1]
    assert scratch[0] == 2
    assert scratch[12:15].tolist() == [-4, 0, 0]

    graph.set_u32(0x200, 0)
    graph.set_u32(0x204, 0)
    graph.set_i32(0x200 + 8, 0)
    graph.set_i32(0x200 + 24, 0)
    change = change_state_motion.create(
        scene,
        node,
        SimpleNamespace(type=751, data=0x200, ordinal=-1, start=0, length=-1),
    )
    assert change.update(node, _identity()) is False
    assert change.elapsed == 1.0

    graph.set_f32(0x300, 0.0)
    graph.set_f32(0x304, 10.0)
    graph.set_f32(0x308, 0.0)
    graph.set_u32(0x300, 0)
    fan = fan_placement_motion.create(
        scene,
        node,
        SimpleNamespace(type=201, data=0x300, ordinal=-1, start=0, length=-1),
    )
    assert fan.update(node, _identity())

    graph.set_u32(0x400, 0)
    graph.set_i32(0x404, 1)
    graph.pointers[0x408] = 0x500
    graph.set_f32(0x500 + 32, 2.0)
    graph.set_f32(0x500 + 36, 3.0)
    graph.set_f32(0x500 + 40, 4.0)
    graph.set_f32(0x500 + 16, 0.0)
    graph.set_f32(0x500 + 20, 0.0)
    graph.set_f32(0x500 + 24, 0.0)
    table = table_placement_motion.create(
        scene,
        node,
        SimpleNamespace(type=202, data=0x400, ordinal=-1, start=0, length=-1),
    )
    assert table.update(node, _identity())
    assert node.world[0] == 2.0
    assert node.world[5] == 3.0
    assert node.world[10] == 4.0


def test_matrix_and_goal_motion_accumulate_float32_transforms():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_motions_goal import (
        goal_motion,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_motions_matrix import (
        matrix_motion,
    )

    graph = _Graph()
    scene = SimpleNamespace(
        graph=graph,
        random=SimpleNamespace(float_range=lambda a, b: a),
        options=SimpleNamespace(generic_nodes=True),
    )
    node = SimpleNamespace(
        scene=scene,
        world=_identity(),
        local=_identity(),
        record=None,
        elements=[],
        delta=1.0,
        flags=0,
        controller=SimpleNamespace(age=0.0),
        transform_epoch=0,
    )
    graph.set_u32(0x100, 0)
    graph.set_u32(0x104, 1)
    graph.pointers[0x108] = 0x200
    record = 0x200
    graph.set_u32(record, 0)
    graph.set_u32(record + 4, 0)
    graph.set_u32(record + 8, 2)
    graph.set_u32(record + 12, 0)
    graph.set_u32(record + 16, 0)
    graph.set_u32(record + 20, 0)
    graph.set_f32(record + 24, 0.0)
    graph.set_f32(record + 28, -1.0)
    graph.set_u32(record + 32, 0)
    for axis, value in enumerate((1.0, 2.0, 3.0, 1.0)):
        graph.set_f32(record + 0x34 + axis * 4, value)
    matrix = matrix_motion.create(
        scene,
        node,
        SimpleNamespace(type=100, data=0x100, ordinal=-1, start=0, length=-1),
    )
    scratch = _identity()
    assert matrix.update(node, scratch)
    assert node.world[12:15].tolist() == [1, 2, 3]
    assert scratch[12:15].tolist() == [1, 2, 3]

    goal_node = SimpleNamespace(
        scene=scene,
        world=_identity(),
        local=_identity(),
        record=None,
        elements=[],
        delta=1.0,
        flags=0,
        controller=SimpleNamespace(age=0.0),
        transform_epoch=0,
    )
    data = 0x600
    goal_record = 0x800
    graph.pointers[data] = goal_record
    graph.set_i32(data + 4, 1)
    graph.set_i32(data + 8, -1)
    graph.set_u32(data + 12, 0)
    graph.set_i32(data + 16, 1)
    graph.set_u32(data + 20, 0)
    graph.set_u32(data + 24, 0)
    graph.set_u32(data + 28, 0)
    graph.set_f32(data + 32, 0.0)
    graph.set_f32(data + 36, -1.0)
    graph.set_u32(goal_record + 0x24, 0)
    graph.set_u32(goal_record + 0x28, 0)
    graph.set_f32(goal_record + 0x20, 0.0)
    graph.set_f32(goal_record + 0x2C, 2.0)
    graph.set_f32(goal_record + 0x30, -1.0)
    graph.set_u32(goal_record + 0x34, 0)
    graph.set_u32(goal_record + 0x38, 0)
    graph.set_f32(goal_record + 0x3C, 1.0)
    graph.set_u32(goal_record + 0x40, 0)
    graph.set_u32(goal_record + 0x4C, 0)
    graph.set_u32(goal_record + 0x54, 0)
    graph.set_u32(goal_record + 0x58, 0)
    for axis, value in enumerate((10.0, 0.0, 0.0, 0.0)):
        graph.set_f32(goal_record + axis * 4, value)
    goal = goal_motion.create(
        scene,
        goal_node,
        SimpleNamespace(type=106, data=data, ordinal=-1, start=0, length=-1),
    )
    scratch = _identity()
    assert goal.update(goal_node, scratch)
    assert goal_node.world[12] == 0.0
    goal_node.world[:] = _identity()
    scratch[:] = _identity()
    assert goal.update(goal_node, scratch)
    assert goal_node.world[12] == 5.0
    goal_node.world[:] = _identity()
    scratch[:] = _identity()
    assert goal.update(goal_node, scratch)
    assert goal_node.world[12] == 10.0
    assert goal.reset_transform is True


def test_material_colour_composition_and_uv_motion_writes():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_random import (
        StageRandom,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_elements import (
        ColorElement,
        TextureElement,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_motions_fx import (
        lerp_colors,
        uv_set_motion,
        combine_colors,
        material_motion,
        uv_scroll_motion,
        texture_pattern_motion,
    )

    assert combine_colors(0x10203040, 0x50607080, 1) == 0x6080A0C0
    assert combine_colors(0x10203040, 0x05010102, 2) == 0x0B1F2F3E
    assert combine_colors(0x11223344, 0xAABBCCDD, 3) == 0x5D6E7F90
    assert combine_colors(0x11223344, 0xAABBCCDD, 4) == 0x0B18283A
    assert combine_colors(0x11223344, 0xAABBCCDD, 6) == 0xAA223344
    assert lerp_colors(0x00000000, 0xFFFFFFFF, 0.5) == 0x7F7F7F7F

    graph = _Graph()
    scene = SimpleNamespace(
        graph=graph,
        random=StageRandom(),
        options=SimpleNamespace(generic_nodes=True),
        global_color=0,
        class_state={},
    )
    node = SimpleNamespace(
        scene=scene,
        world=_identity(),
        local=_identity(),
        record=None,
        elements=[],
        delta=1.0,
        flags=0,
        controller=SimpleNamespace(age=0.0, state_age=0.0),
        translucent=False,
        parent=None,
        children=[],
    )
    graph.pointers[0xB4] = 0x40
    graph.set_u32(0x40, 0xFFFFFFFF)
    graph.set_u32(0x100, 0)
    graph.pointers[0x110] = 0x300
    rule = 0x300
    graph.set_u32(rule, 0xFFFF0000)
    graph.set_u32(rule + 4, 0xFF000000)
    graph.set_u32(rule + 8, 0)
    graph.set_u32(rule + 12, 0)
    graph.set_f32(rule + 16, 1.0)
    graph.set_f32(rule + 20, -1.0)
    graph.set_u32(rule + 24, 0)
    graph.set_f32(rule + 32, 1.0)
    graph.set_f32(rule + 36, -1.0)
    graph.set_f32(0x104, 0.0)
    graph.set_f32(0x108, -1.0)
    graph.set_u32(0x10C, 1)
    graph.set_u32(0x114, 0)
    graph.set_u32(0x11C, 0)
    graph.set_u32(0x120, 0)
    graph.set_u32(0x124, 0)
    graph.set_u32(0x128, 0)
    graph.set_u32(0x12C, 0)
    graph.set_u32(0x128, 0xF)
    color = ColorElement(SimpleNamespace(offset=0xA0, type=101), node)
    node.elements = [color]
    material = material_motion.create(
        scene,
        node,
        SimpleNamespace(type=300, data=0x100, ordinal=-1, start=0, length=-1),
    )
    assert material.update(node, _identity()) is False
    assert color.color == 0xFFFF0000
    assert node.translucent is False

    graph.pointers[0x60] = 0
    graph.set_u32(0x34, 2)
    texture = TextureElement(SimpleNamespace(offset=0x60, type=300), node)
    node.elements = [texture]
    graph.set_u32(0x200, 0)
    graph.set_i32(0x204, -1)
    graph.set_f32(0x200 + 16, 0.25)
    graph.set_f32(0x200 + 20, 0.75)
    scroll = uv_scroll_motion.create(
        scene,
        node,
        SimpleNamespace(type=403, data=0x200, ordinal=-1, start=0, length=-1),
    )
    assert scroll.update(node) is False
    assert texture.offset.tolist() == [0.25, 0.75]
    assert texture.offset_changed

    graph.set_u32(0x240, 0)
    graph.set_u32(0x244, 0)
    graph.set_f32(0x248, 0.1)
    graph.set_f32(0x24C, 0.2)
    graph.set_f32(0x250, 0.5)
    graph.set_f32(0x254, 0.6)
    graph.set_u32(0x264, 0)
    uvset = uv_set_motion.create(
        scene,
        node,
        SimpleNamespace(type=402, data=0x240, ordinal=-1, start=0, length=-1),
    )
    assert uvset.update(node) is False
    assert texture.rect.tolist() == list(
        np.asarray([0.1, 0.2, 0.5, 0.6], dtype=np.float32)
    )

    graph.set_u32(0x280, 0)
    graph.set_i32(0x284, 0)
    graph.set_u32(0x288, 0)
    graph.set_i32(0x28C, 0)
    graph.set_i32(0x290, 0)
    graph.set_i32(0x294, 0)
    graph.set_i32(0x298, 2)
    graph.set_i32(0x29C, -1)
    graph.set_f32(0x2A0, 0.5)
    graph.set_i32(0x2A4, 0)
    graph.set_i32(0x2A8, 2)
    graph.set_i32(0x2AC, 0)
    graph.set_u32(0x2B0, 0)
    graph.set_u32(0x2B4, 0)
    graph.set_i32(0x2B8, 5)
    pattern = texture_pattern_motion.create(
        scene,
        node,
        SimpleNamespace(type=401, data=0x280, ordinal=-1, start=0, length=-1),
    )
    assert pattern.update(node) is False
    assert texture.rect.tolist() == [0.0, 0.0, 0.5, 0.5]
    node.delta = 0.0
    assert pattern.update(node) is False
    assert texture.rect.tolist() == [0.0, 0.5, 0.5, 1.0]


def test_camera_motion_set_upstream_receiver_regressions():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_random import (
        StageRandom,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_elements import (
        CameraElement,
        AnimationElement,
        create_elements,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_motions_set import (
        motion_set_motion,
        camera_motion_set_motion,
        ordinal_motion_set_motion,
    )

    data = 128
    record_offset = 256

    def fixture(changes: dict[int, int] | None = None, camera_count: int = 0):
        graph = _Graph(0x1000)
        graph.set_i32(12, camera_count)
        graph.set_i32(data, 1)
        graph.set_i32(data + 24, -1)
        graph.set_i32(data + 28, 1)
        graph.pointers[data + 32] = record_offset
        graph.set_i32(record_offset + 4, -1)
        graph.set_f32(record_offset + 8, 1.0)
        graph.set_f32(record_offset + 16, -1.0)
        if camera_count:
            graph.pointers[8] = 512
            graph.set_u32(512, 0)
        for offset, value in (changes or {}).items():
            if offset in {0, 4, 20}:
                graph.set_i32(record_offset + offset, value)
            elif offset == -1:
                graph.set_i32(data, value)
            else:
                graph.set_f32(record_offset + offset, float(value))
        scene = SimpleNamespace(
            graph=graph,
            random=StageRandom(0, 0),
            options=SimpleNamespace(generic_nodes=False, animation=None, nodes={}),
            class_state={},
            missing=set(),
        )
        node = SimpleNamespace(
            scene=scene,
            delta=1.0,
            world=_identity(),
            ordinal=0,
            record=SimpleNamespace(
                elements=(
                    SimpleNamespace(offset=0, type=600),
                    SimpleNamespace(offset=32, type=400),
                )
            ),
            elements=[],
            record_id=1,
        )
        node.elements = create_elements(node)
        record = SimpleNamespace(
            type=6000002, data=data, ordinal=-1, start=0, length=-1
        )
        return scene, node, record, graph

    scene, node, _, _ = fixture(camera_count=1)
    camera = node.elements[0]
    assert isinstance(camera, CameraElement)
    assert camera.ordinals == [0]
    with pytest.raises(ValueError, match="missing animation resource 0"):
        camera.animation()
    scene, node, _, graph = fixture()
    graph.set_u32(8, 0xFFFFFFFC)
    graph.pointer_calls.clear()
    assert create_elements(node)
    assert graph.pointer_calls == []
    for offset, value in [(-1, 2), (44, 8), (60, 7)]:
        scene, node, record, _ = fixture({offset: value})
        with pytest.raises(ValueError, match="Stage motion set"):
            camera_motion_set_motion.create(scene, node, record)
    for behavior in (
        motion_set_motion,
        ordinal_motion_set_motion,
        camera_motion_set_motion,
    ):
        for kind in (0, 3):
            scene, node, record, graph = fixture({-1: kind})
            uv = AnimationElement(SimpleNamespace(offset=64, type=402), node, 402)
            node.elements.append(uv)
            motion = behavior.create(
                scene,
                node,
                SimpleNamespace(
                    type=behavior.type,
                    data=data,
                    ordinal=-1,
                    start=0,
                    length=-1,
                ),
            )
            assert motion.update(node, _identity())
            assert node.elements[1].flags == 0x10
            assert node.elements[0].flags == 0x10
            assert uv.flags == 0


def test_send_param_writes_key_value_to_element_receiver():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_motions_param import (
        send_param_motion,
    )

    graph = _Graph()
    data = 0x200
    key = 0x400
    graph.pointers[data + 20] = key
    graph.set_u32(data, 0)
    graph.set_f32(data + 4, 0.0)
    graph.set_f32(data + 8, -1.0)
    graph.set_u32(data + 12, 0)
    graph.set_i32(data + 16, 1)
    graph.set_u32(data + 24, 3)
    graph.set_u32(data + 28, 1)
    graph.set_u32(data + 32, 2)
    graph.set_u32(data + 36, 0)
    graph.set_u32(data + 40, 2)
    graph.set_u32(data + 44, 0)
    graph.set_i32(data + 48, 0)
    graph.set_u32(data + 52, 0)
    graph.set_u32(data + 56, 0)
    graph.set_u32(data + 60, 0)
    graph.set_u32(data + 64, 0)
    graph.set_u32(key, 0)
    graph.set_f32(key + 4, 7.0)
    graph.set_f32(key + 8, 0.0)
    graph.set_f32(key + 12, 0.0)
    graph.set_f32(key + 16, 0.0)
    graph.set_f32(key + 20, 1.0)
    received: list[tuple[int, float]] = []
    element = SimpleNamespace(
        type=6003002,
        set_parameter=lambda index, value: received.append((index, value)),
    )
    node = SimpleNamespace(
        scene=SimpleNamespace(
            graph=graph,
            options=SimpleNamespace(nodes={}, generic_nodes=True),
            root=None,
        ),
        record=SimpleNamespace(type=9),
        elements=[element],
        children=[],
        parent=None,
        delta=1.0,
        count=1,
        ordinal=0,
        flags=0,
    )
    motion = send_param_motion.create(
        node.scene,
        node,
        SimpleNamespace(type=900, data=data, ordinal=-1, start=0, length=-1),
    )
    assert motion.update(node) is False
    assert received == [(2, 7.0)]
    assert motion.finished is False
