# ruff: noqa: E501
"""Stage 205/209 authored particle 模拟、发射与 draw 数据测试。"""

from __future__ import annotations

import math
import struct
from types import SimpleNamespace

import numpy as np
import pytest


class _Graph:
    def __init__(self) -> None:
        self.data = bytearray(0x8000)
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


def _write_tables(
    graph: _Graph,
    count_base: int,
    path_pointer: int,
) -> None:
    # color key: kind 0, fixed 0x80402010.
    graph.set_u32(count_base, 1)
    graph.pointers[count_base + 4] = 0x500
    graph.set_i32(0x500, 0)
    graph.set_u32(0x504, 0x80402010)
    graph.set_u32(0x508, 0x80402010)
    graph.set_i32(0x50C, 0)
    graph.set_f32(0x510, 0.0)
    graph.set_f32(0x514, 0.0)
    graph.set_f32(0x518, 0.0)

    # size key: kind 0, x 2, y 4.
    graph.set_u32(count_base + 8, 1)
    graph.pointers[count_base + 12] = 0x520
    graph.set_i32(0x520, 0)
    graph.set_f32(0x524, 2.0)
    graph.set_f32(0x528, 4.0)

    # One constant-speed path key; no force keys.
    graph.set_u32(count_base + 16, 0)
    graph.set_u32(count_base + 24, 1)
    graph.pointers[count_base + 28] = path_pointer
    graph.set_f32(path_pointer, 1.0)
    graph.set_f32(path_pointer + 4, 0.0)
    graph.set_f32(path_pointer + 8, 0.0)
    graph.set_f32(path_pointer + 16, 1.0)
    graph.set_f32(path_pointer + 20, 0.0)
    graph.set_f32(path_pointer + 24, 0.0)
    graph.set_f32(path_pointer + 32, 1.0)
    graph.set_i32(path_pointer + 36, 1)

    # One curve key, scaling force accumulation by one.
    graph.set_u32(count_base + 32, 1)
    graph.pointers[count_base + 36] = 0x560
    graph.set_f32(0x560, 1.0)
    graph.set_f32(0x564, 1.0)


def _node_fixture(screen: bool, *, point: bool = False):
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
    node_type = 209 if screen else 205
    _write_tables(graph, settings, 0x540)
    graph.set_i32(settings + 0, 1)
    graph.set_i32(settings + 8, 1)
    graph.set_i32(settings + 16, 0)
    graph.set_i32(settings + 24, 1)
    graph.set_i32(settings + 32, 1)

    if screen:
        graph.set_i32(settings + 40, 2)  # source word 10: emitter shape
        graph.set_i32(settings + 60, 0)  # source word 15: coordinate mode
        graph.set_i32(settings + 64, 0)  # source word 16: random mode
        graph.set_i32(settings + 68, 2)  # source word 17: capacity
        graph.set_i32(settings + 72, 1)  # source word 18: emit state
        graph.set_i32(settings + 76, 0)  # source word 19: warmup
        graph.set_f32(settings + 80, 1.0)  # source word 20: since emit
        graph.set_f32(settings + 84, -1.0)  # source word 21: wait minimum
        graph.set_i32(settings + 88, 2)  # source word 22: emission count
        graph.set_i32(settings + 92, -1)  # source word 23: count range
        graph.set_i32(settings + 96, 0)  # source word 24: limit mode
        graph.set_f32(settings + 100, 1.0)  # source word 25: limit
        graph.set_i32(settings + 104, 0)  # source word 26: death condition
        graph.set_f32(settings + 108, 1.0)  # source word 27: threshold
        for word in range(28, 32):
            graph.set_f32(settings + word * 4, 2.0)
        # source 36: align angle, 37: blend mode, 38: colour loop,
        # 39: scaled size, 40: size loop.
        graph.set_i32(settings + 36 * 4, 0)
        graph.set_i32(settings + 37 * 4, 0)
        graph.set_i32(settings + 38 * 4, 0)
        graph.set_i32(settings + 39 * 4, 0)
        graph.set_i32(settings + 40 * 4, 0)
        graph.set_i32(settings + 41 * 4, 1)  # frame columns
        graph.set_i32(settings + 42 * 4, 1)  # frame rows
        graph.set_i32(settings + 43 * 4, 0)  # frame mode
        graph.set_i32(settings + 44 * 4, 1)  # frame count
        graph.set_f32(settings + 45 * 4, 1.0)  # frame duration
        graph.set_i32(settings + 46 * 4, 0)  # frame loop
        graph.set_i32(settings + 47 * 4, 0)  # curve loop
        graph.set_i32(settings + 48 * 4, 2)  # screen trail count
        bounds = (-1.0, -1.0, -1.0, 0.0, 1.0, 1.0, 1.0)
        for index, value in enumerate(bounds, 49):
            graph.set_f32(settings + index * 4, value)
    else:
        graph.set_i32(settings + 12 * 4, 0)  # shape
        graph.set_i32(settings + 17 * 4, 0)  # coordinate mode
        graph.set_i32(settings + 18 * 4, 0)  # random mode
        graph.set_i32(settings + 19 * 4, 7 if point else 5)  # draw type
        graph.set_i32(settings + 21 * 4, 2)  # capacity
        graph.set_i32(settings + 22 * 4, 1)  # emit state
        graph.set_i32(settings + 23 * 4, 0)  # warmup
        graph.set_f32(settings + 24 * 4, 1.0)  # since emit
        graph.set_f32(settings + 25 * 4, -1.0)  # wait minimum
        graph.set_i32(settings + 26 * 4, 2)  # emission count
        graph.set_i32(settings + 27 * 4, -1)  # count range
        graph.set_i32(settings + 28 * 4, 0)  # limit mode
        graph.set_f32(settings + 29 * 4, 1.0)  # limit
        graph.set_i32(settings + 30 * 4, 0)  # death condition
        graph.set_f32(settings + 31 * 4, 1.0)  # threshold
        for word in range(32, 36):
            graph.set_f32(settings + word * 4, 2.0)
        graph.set_i32(settings + 40 * 4, 0)  # scaled size
        graph.set_i32(settings + 41 * 4, 0)  # order by placement
        graph.set_i32(settings + 42 * 4, 0)  # align angle
        graph.set_i32(settings + 43 * 4, 0)  # blend mode
        graph.set_i32(settings + 44 * 4, 0)  # colour loop
        graph.set_i32(settings + 45 * 4, 0)  # scaled size
        graph.set_i32(settings + 46 * 4, 0)  # size loop
        graph.set_i32(settings + 47 * 4, 1)  # frame columns
        graph.set_i32(settings + 48 * 4, 1)  # frame rows
        graph.set_i32(settings + 49 * 4, 0)  # frame mode
        graph.set_i32(settings + 50 * 4, 1)  # frame count
        graph.set_f32(settings + 51 * 4, 1.0)  # frame duration
        graph.set_i32(settings + 52 * 4, 0)  # frame loop
        graph.set_i32(settings + 53 * 4, 0)  # curve loop
        graph.set_i32(settings + 54 * 4, 0)  # trails

    color_record = StageElementRecord(0x200, 101)
    texture_record = StageElementRecord(0x220, 300)
    graph.pointers[0x214] = 0x300
    graph.set_u32(0x300, 0xFF112233)
    graph.set_u32(0x22C, 1)
    graph.pointers[0x228] = 0x400
    graph.set_u32(0x400, 9)
    graph.set_u32(0x404, 23)
    graph.pointers[0x234] = 0x320
    for index in range(13):
        graph.set_u32(0x320 + index * 4, index)

    scene = SimpleNamespace(
        graph=graph,
        random=StageRandom(0x12345678, 0x9ABCDEF0),
        missing=set(),
        class_state={},
        options=SimpleNamespace(
            skip_unregistered=True,
            maximum_particles=10,
            nodes={},
            generic_nodes=False,
        ),
    )
    record = SimpleNamespace(
        offset=0x80,
        type=node_type,
        settings=settings,
        elements=(color_record, texture_record),
        flags=0,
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
        world=_identity(),
        local=_identity(),
        before=[],
        state_motions=[],
        after=[],
        pending=[],
        offset=None,
        carry=None,
        ordinal=0,
        birth=0.0,
    )
    node.elements = list(create_elements(node))
    return graph, settings, node


def test_star_particle_emits_simulates_and_caches_quad_draw_data():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_runtime import (
        NODE_UPDATED,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_star import (
        PARTICLE_WORDS,
        _angle_of,
        star_particle_node,
        star_particle_state,
        star_particle_drawable,
        star_particle_draw_data,
    )

    _graph, _settings, node = _node_fixture(screen=False)
    star_particle_node.construct(node)
    state = star_particle_state(node)
    assert state is not None
    assert state.capacity == 2
    assert state.path_velocity.tolist() == [1.0, 0.0, 0.0]
    assert star_particle_draw_data(state, _identity()).size == 0

    star_particle_node.update(node)
    assert state.spawned == 2
    assert state.live_head == 1
    first = state.live_head
    base = first * PARTICLE_WORDS
    assert state.pool.f[base + 5 : base + 7].tolist() == [2.0, 4.0]
    assert state.pool.u[base + 4] == 0x80402010
    assert state.pool.f[base + 30] == 1.0

    data = star_particle_draw_data(state, _identity())
    words = data.view(np.uint32)
    assert data.size == 22
    assert data[4:6].tolist() == [4.0, 8.0]
    assert words[3] == 0x80402010
    assert words[6:11].tolist() == state.pool.u[base + 7 : base + 12].tolist()
    assert star_particle_draw_data(state, np.zeros((16,), dtype=np.float32)) is data
    node.flags |= NODE_UPDATED
    assert star_particle_drawable(node)
    assert _angle_of(1.000001) == -2147483648
    assert _angle_of(-1.000001) == -2147483648


def test_star_particle_point_payload_and_screen_instances_include_trails():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_star import (
        star_particle_node,
        star_particle_state,
        screen_particle_node,
        star_particle_draw_data,
        screen_particle_instances,
    )

    _graph, _settings, point_node = _node_fixture(screen=False, point=True)
    star_particle_node.construct(point_node)
    star_particle_node.update(point_node)
    point_state = star_particle_state(point_node)
    assert point_state is not None
    point_data = star_particle_draw_data(point_state, _identity())
    assert point_data.size == 10
    assert point_data[4] == 2.0

    graph, settings, screen_node = _node_fixture(screen=True)
    screen_particle_node.construct(screen_node)
    screen_state = star_particle_state(screen_node)
    assert screen_state is not None
    assert screen_state.trails.size == 2 * 2 * 4
    assert graph.u32(settings + 41 * 4) == 1
    screen_particle_node.update(screen_node)
    assert screen_state.spawned == 2
    assert screen_state.live_head == 1
    instances = screen_particle_instances(screen_node, screen_state)
    assert instances.size == 2 * 3 * 15
    assert instances[3:7].tolist() == pytest.approx(
        [0x10 / 255, 0x20 / 255, 0x40 / 255, 0x80 / 255]
    )
    assert instances[7:11].tolist() == pytest.approx([2.0, 2.0, 4.0, 4.0])
    assert instances[11:14].tolist() == pytest.approx([0.0, 0.0, 1.0])


def test_star_particle_validation_and_focal_math_follow_js_numeric_semantics():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_star import (
        Words,
        StarParticleSettings,
        _focal_length,
        _validate_force_tables,
    )

    forces = Words(13)
    forces.i[8] = 0
    forces.u[11] = 0xFFFFFFFF  # -1 作为 i32，0xffffffff 作为 u32。
    settings = StarParticleSettings(
        w=Words(62),
        color_keys=Words(0),
        size_keys=Words(0),
        forces=forces,
        path=Words(0),
        curve=Words(0),
    )
    _validate_force_tables(settings, False)
    with pytest.raises(ValueError, match="2D particle force kind or frame"):
        _validate_force_tables(settings, True)
    assert math.isinf(_focal_length(0))
