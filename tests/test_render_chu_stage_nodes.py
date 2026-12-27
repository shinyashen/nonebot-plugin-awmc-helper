# ruff: noqa: E501
"""Stage 基础节点、灯光与 primitive 纯数据求值测试。"""

from __future__ import annotations

import struct
from types import SimpleNamespace

import numpy as np
import pytest


class _Graph:
    def __init__(self, size: int = 0x10000) -> None:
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

    def text(self, at: int) -> str:
        end = self.data.index(0, at)
        return bytes(self.data[at:end]).decode("latin1")

    def set_u32(self, at: int, value: int) -> None:
        struct.pack_into("<I", self.data, at, value & 0xFFFFFFFF)

    def set_i32(self, at: int, value: int) -> None:
        struct.pack_into("<i", self.data, at, value)

    def set_f32(self, at: int, value: float) -> None:
        struct.pack_into("<f", self.data, at, value)


def _bits(value: float) -> int:
    return struct.unpack("<I", struct.pack("<f", value))[0]


def test_key_track_matches_upstream_boundary_and_loop_rules():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_basic import (
        TrackKey,
        create_key_track,
        evaluate_key_track,
    )

    def key(duration: float, *values: float) -> TrackKey:
        return TrackKey(
            duration,
            np.asarray([*values, *([0.0] * (4 - len(values)))], dtype=np.float32),
        )

    def at(keys: list[TrackKey], loop: bool, time: float) -> list[float]:
        out = np.empty(4, dtype=np.float32)
        evaluate_key_track(create_key_track(keys, loop), time, out)
        return [float(value) for value in out]

    assert at([], False, 5) == [0, 0, 0, 0]
    assert at([key(0, 3, 4, 5, 6)], True, 123) == [3, 4, 5, 6]
    for loop in (False, True):
        for time in (0, 2, 5, 11.5):
            assert at([key(5, 7, 1, 2, 3)], loop, time) == [7, 1, 2, 3]
    keys = [key(10, 10, 0), key(10, 20, 100), key(10, 0, 50)]
    assert at(keys, False, 0) == [0, 50, 0, 0]
    assert at(keys, False, 5) == [5, 25, 0, 0]
    assert at(keys, False, 15) == [15, 50, 0, 0]
    assert at(keys, False, 25) == [10, 75, 0, 0]
    assert at(keys, False, 30) == [0, 50, 0, 0]
    looped = [key(10, 10), key(10, 20)]
    assert at(looped, True, 25) == at(looped, False, 5)
    assert at(looped, True, 40) == at(looped, False, 0)
    zero = [key(10, 10), key(0, 99), key(10, 20)]
    assert at(zero, False, 5)[0] == 15
    assert at(zero, False, 10)[0] == 99
    value = at([key(3, 1), key(7, 0.1)], False, 4)[0]
    assert value == float(np.float32(value))


def test_time_rate_node_validates_bounded_settings_and_restores_descendants():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_basic import (
        time_rate_node,
    )

    def node(words: list[int]) -> SimpleNamespace:
        graph = _Graph(128)
        for index, word in enumerate(words):
            graph.set_u32(index * 4, word)
        graph.pointers[16] = 32
        scene = SimpleNamespace(graph=graph)
        record = SimpleNamespace(settings=0)
        return SimpleNamespace(
            scene=scene,
            record=record,
            extension=None,
            delta=1.0,
        )

    valid = [0, 1, 16, 0, 0, _bits(0.7), 0]
    host = node(valid)
    time_rate_node.construct(host)
    assert len(host.extension.keys) == 1
    assert (
        time_rate_node.construct(
            node([0, 2, 16, 0, _bits(4), _bits(0.7), 0, _bits(2), _bits(1), 0])
        )
        is None
    )
    for index, value in [
        (1, 0),
        (2, 0),
        (4, _bits(-1)),
        (4, _bits(float("nan"))),
        (5, _bits(float("nan"))),
    ]:
        invalid = [*valid]
        invalid[index] = value
        with pytest.raises(ValueError, match="unsupported curve"):
            time_rate_node.construct(node(invalid))
    with pytest.raises(ValueError, match="unsupported curve"):
        time_rate_node.construct(
            node(
                [
                    1,
                    2,
                    16,
                    0,
                    _bits(3e38),
                    _bits(1),
                    0,
                    _bits(3e38),
                    _bits(1),
                    0,
                ]
            )
        )

    host = node([0, 1, 16, 0, 0, _bits(0.7), 0])
    time_rate_node.construct(host)
    host.delta = 2.0
    host.before = []
    host.state_motions = []
    host.after = []
    host.pending = []
    host.flags = 0
    host.controller = SimpleNamespace(age=0.0)
    host.record = None
    host.local = np.eye(4, dtype=np.float32).reshape(-1)
    host.world = np.eye(4, dtype=np.float32).reshape(-1)
    host.fixed_world = None
    host.offset = None
    host.carry = None
    host.coordinate_parent = None
    host.coordinate_mode = 0
    host.translation_only = 0
    time_rate_node.update(host)
    assert _bits(float(host.delta)) == _bits(np.float32(2 * np.float32(0.7)))
    time_rate_node.after_children(host)
    assert host.delta == 2.0


def test_wind_state_binds_scenes_and_computes_shader_phases():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_basic import (
        stage_wind,
        bind_stage_wind,
        stage_wind_phases,
    )

    base = SimpleNamespace(class_state={})
    field = SimpleNamespace(class_state={})
    bind_stage_wind([field, base])
    assert stage_wind(field) is stage_wind(base)
    other = SimpleNamespace(class_state={})
    with pytest.raises(RuntimeError, match="already initialized"):
        bind_stage_wind([other, base])
    assert "wind" not in other.class_state
    phases = stage_wind_phases(stage_wind(base), 60.0)
    assert phases[0].shape == (3,)
    assert phases[1].shape == (3,)


def test_primitive_geometry_colour_fill_and_order():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_basic import (
        StagePrimitiveSettings,
        vertex_colour,
        fill_positions,
        primitive_geometry,
    )

    def settings(mode: int, anchor: int = 16) -> StagePrimitiveSettings:
        return StagePrimitiveSettings(
            values=(mode, 10, 20, 0, 100, 40, 0, 0, 0, 0, 0, 0, 0, 0, anchor, 0, 0),
            mode=mode,
            depth=-1.0,
            rect=(0, 0, 1, 1),
            anchor=anchor,
            transform=1,
            texture_mode=0,
        )

    corners, pivot = primitive_geometry(settings(0))
    assert corners.tolist() == [10, 20, 10, 60, 110, 20, 110, 60]
    assert pivot.tolist() == [60, 40]
    corners, pivot = primitive_geometry(settings(2))
    assert corners.tolist() == [-50, -20, -50, 20, 50, -20, 50, 20]
    assert pivot.tolist() == [0, 0]
    with pytest.raises(ValueError, match="rectangle mode 9"):
        primitive_geometry(settings(9))
    assert vertex_colour(0xFF39BDE5) == 0xFFE5BD39
    fill = fill_positions(1920, 1080)
    assert fill[:6].tolist() == [0, 0, 0, 1920, 0, 0]
    assert fill[15:18].tolist() == [1920, 1080, 0]


def test_fog_ramps_colours_and_group_lighting_match_reference_bits():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_light import (
        light_color,
        stage_fog_range,
        stage_fog_height,
        lighting_for_group,
        light_reaches_group,
        point_falloff_scale,
    )

    assert [
        _bits(value)
        for value in stage_fog_range(2, 0, 800, np.float32(0.25), np.float32(0.95))
    ] == [
        1145569280,
        979722305,
        1061158912,
        1028443344,
    ]
    assert stage_fog_range(1, 10, 10, 0, 0)[1] == np.float32(1 / np.float32(0.001))
    assert stage_fog_height(10, -10, 50, 150) == [10, -10, 150, np.float32(1 / 100)]
    assert light_color(0xFF000000) == [0, 0, 0]
    assert point_falloff_scale(10, 20) == np.float32(0.1)
    assert point_falloff_scale(30, 20) == 3.4028234663852886e38
    assert light_reaches_group(0x84, 2)
    assert light_reaches_group(0x84, 7)
    assert not light_reaches_group(0x84, 0)
    assert not light_reaches_group(0xFFFFFFFF, 31)
    assert light_reaches_group(0x3FF, 33)
    lighting = {
        "lights": [
            {"kind": "ambient", "mask": 2, "color": [1, 1, 1]},
            {
                "kind": "parallel",
                "mask": 3,
                "direction": [0, 0, 1],
                "diffuse": [1, 1, 1, 1],
                "specular": [1, 1, 1, 1],
            },
            {
                "kind": "parallel",
                "mask": 1,
                "direction": [0, 1, 0],
                "diffuse": [2, 2, 2, 1],
                "specular": [0, 0, 0, 1],
            },
        ]
    }
    assert lighting_for_group(lighting, 0)["ambient"] is None
    assert [
        item["direction"] for item in lighting_for_group(lighting, 0)["parallel"]
    ] == [[0, 0, 1], [0, 1, 0]]
    assert lighting_for_group(lighting, 1)["ambient"] == [1, 1, 1]
    assert len(lighting_for_group(lighting, 1)["parallel"]) == 1

    counted = {
        "lights": [
            {"kind": "ambient", "mask": 1, "color": [1, 0, 0]},
            {"kind": "ambient", "mask": 2, "color": [2, 0, 0]},
            {"kind": "ambient", "mask": 1, "color": [3, 0, 0]},
            {"kind": "ambient", "mask": 1, "color": [4, 0, 0]},
            {
                "kind": "hemisphere",
                "mask": 3,
                "direction": [0, 1, 0],
                "sky": [1, 1, 1],
                "ground": [0, 0, 0],
            },
            {
                "kind": "hemisphere",
                "mask": 1,
                "direction": [0, -1, 0],
                "sky": [1, 1, 1],
                "ground": [0, 0, 0],
            },
        ]
    }
    zero = lighting_for_group(counted, 0)
    assert zero["ambient"] == [4, 0, 0]
    assert zero["hemisphere"] is None
    one = lighting_for_group(counted, 1)
    assert one["ambient"] == [2, 0, 0]
    assert one["hemisphere"]["direction"] == [0, 1, 0]
    assert lighting_for_group(counted, 2)["ambient"] is None
    assert lighting_for_group(counted, 2)["hemisphere"] is None


def test_reflection_settings_ownership_and_draw_index_routing():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_elements import (
        ColorElement,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_light import (
        reflection_node,
        stage_reflection,
        bind_stage_reflections,
        stage_reflection_scenes,
        reflection_settings_error,
    )

    words = [0x4131, 1, 0xFFFFFFFF, 1, 512, 512, 0, 0, 0, 1]
    graph = SimpleNamespace(
        u32=lambda at: words[at // 4],
        f32=lambda at: struct.unpack("<f", struct.pack("<I", words[at // 4]))[0],
    )
    assert "missing" in (reflection_settings_error(graph, None) or "")
    assert reflection_settings_error(graph, 0) is None
    words[3], words[6] = 2, 0x3E4CCCCD
    assert reflection_settings_error(graph, 0) is None
    words[8], words[6] = 0, 0x7F800000
    assert "settings" in (reflection_settings_error(graph, 0) or "")

    def make(
        draw_index: int,
        explicit: int,
        enabled: int = 1,
        hdr: int = 1,
        clip: int = 0,
    ):
        raw = _Graph(0x1000)
        values = [0, enabled, explicit, 0, 37, 9, 0, hdr, 0, clip]
        for index, value in enumerate(values):
            raw.set_u32(index * 4, value)
        raw.data[0x300:0x307] = b"Mirror\0"
        raw.pointers[0] = 0x300
        scene = SimpleNamespace(
            options=SimpleNamespace(draw_index=draw_index),
            class_state={},
            missing=set(),
            graph=raw,
        )
        node = SimpleNamespace(
            scene=scene,
            parent=None,
            record=SimpleNamespace(type=6001107, settings=0),
            flags=0,
            world=np.eye(4, dtype=np.float32).reshape(-1),
            elements=[],
            extension=None,
        )
        color = ColorElement(SimpleNamespace(offset=0x80, type=101), node)
        color.color = 0xFFFFFFFF
        node.elements = [color]
        return scene, node

    field, field_node = make(0, 16)
    base, base_node = make(16, -1)
    bind_stage_reflections([field, base])
    reflection_node.construct(base_node)
    assert stage_reflection_scenes(stage_reflection(base), [field, base]) == (
        base,
        base,
    )
    reflection_node.construct(field_node)
    light = stage_reflection(base)
    assert light["source_draw_index"] == 0
    assert light["draw_index"] == 16
    assert light["size_mode"] == 0
    assert light["width"] == 37
    assert light["height"] == 9
    assert light["request_hdr"] is True
    assert light["clip_plane"] is False
    assert stage_reflection_scenes(light, [field, base]) == (field, base)
    reflection_node.dispose(field_node)
    assert stage_reflection(base) is light
    with pytest.raises(ValueError, match="unavailable draw index 0"):
        stage_reflection_scenes(light, [base])
    disabled, disabled_node = make(0, -1, 0)
    reflection_node.construct(disabled_node)
    assert stage_reflection(disabled) is None
    assert not disabled.missing
