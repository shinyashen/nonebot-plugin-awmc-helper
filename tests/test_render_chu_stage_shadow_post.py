# ruff: noqa: E501
"""Stage shadow、模型层级与 post filter 纯数据求值测试。"""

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


def _words(*values: float) -> dict[str, list[int]]:
    return {
        "words": [struct.unpack("<I", struct.pack("<f", value))[0] for value in values]
    }


def test_stage_shadow_frustum_sphere_cull_and_uniform_camera():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_shadow import (
        shadow_cull_box,
        shadow_cull_mesh,
        shadow_cached_radius,
        shadow_cascade_count,
        shadow_frustum_planes,
        shadow_frustum_sphere,
        shadow_texture_matrix,
        shadow_uniform_camera,
    )

    assert [shadow_cascade_count(value) for value in (0, 1, 4, -1)] == [1, 1, 3, 3]
    identity = np.eye(4, dtype=np.float32).reshape(-1)
    sphere = shadow_frustum_sphere(identity)
    assert sphere["center"] == (0.0, 0.0, 0.5)
    assert sphere["radius"] == 1.5
    planes = shadow_frustum_planes(identity)
    assert len(planes) == 6
    assert all(np.isfinite(plane).all() for plane in planes)
    box = shadow_cull_box((0, 0, 0), (2, 2, 2), identity, 1.0)
    assert box[12] == 1.0
    assert box[13] == 1.0
    assert box[14] == 1.0
    assert box[15] == np.float32(np.sqrt(3.0))
    assert shadow_cull_mesh(
        (0, 0, 5, 0),
        (0, 0, 0),
        (1, 1, 1),
        identity,
        (0, 0, 0),
        planes,
        (10, 20, 30, 40),
        1,
        1.0,
        True,
    )
    assert not shadow_cull_mesh(
        (0, 0, 5, 0),
        (0, 0, 0),
        (1, 1, 1),
        identity,
        (0, 0, 0),
        planes,
        (10, 20, 30, 40),
        2,
        1.0,
        True,
    )
    assert shadow_cached_radius(10, 10.5, 1, 100) == 10.5
    assert shadow_cached_radius(10, 20, 1, 100) == 10
    camera = shadow_uniform_camera(
        identity,
        identity,
        True,
        1.0,
        100.0,
        (0.0, -1.0, 0.0),
        10.0,
        512,
        512,
        0.0,
    )
    assert camera["projection"].shape == (16,)
    assert camera["view"].shape == (16,)
    assert camera["radius"] > 0
    assert shadow_texture_matrix(identity, identity).tolist() == [
        0.5,
        0.0,
        0.0,
        0.5,
        0.0,
        -0.5,
        0.0,
        0.5,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
    ]


def test_model_provivider_hierarchy_rest_pose_and_animation_curve():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_pack import (
        StageModel,
        StageModelNode,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_model import (
        KeyedCurve,
        SampledCurve,
        slerp,
        sample_curve,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_model_skin import (
        rest_pose,
        invert_affine,
        compose_affine,
        provider_local,
        stage_provider_nodes,
    )

    def model() -> StageModel:
        def node(
            ref: int, name: str, parent: int, child: int, sibling: int
        ) -> StageModelNode:
            return StageModelNode(
                ref,
                {
                    "_name": name,
                    "_fullName": name,
                    "_parent": {"ref": parent},
                    "_child": {"ref": child},
                    "_sibling": {"ref": sibling},
                    "_translation": _words(0, 0, 0),
                    "_quaternion": _words(0, 0, 0, 1),
                    "_scale": _words(1, 1, 1),
                },
            )

        return StageModel(
            "fixture",
            (
                node(1, "root", 0, 3, 0),
                node(2, "left", 1, 0, 0),
                node(3, "right", 1, 0, 2),
            ),
            (),
        )

    assert stage_provider_nodes(model()) == (0, 2, 1)
    shared = model()
    shared.nodes[2].fields["_name"] = "left"
    assert stage_provider_nodes(shared) == (0, 2)
    roots = model()
    roots.nodes[2].fields["_parent"] = {"ref": 0}
    with pytest.raises(ValueError, match="ambiguous scene roots"):
        stage_provider_nodes(roots)
    disconnected = model()
    disconnected.nodes[0].fields["_child"] = {"ref": 2}
    with pytest.raises(ValueError, match="disconnected scene nodes"):
        stage_provider_nodes(disconnected)
    cycle = model()
    cycle.nodes[1].fields["_sibling"] = {"ref": 3}
    with pytest.raises(ValueError, match="invalid scene hierarchy"):
        stage_provider_nodes(cycle)
    invalid_parent = model()
    invalid_parent.nodes[1].fields["_parent"] = {"ref": 3}
    with pytest.raises(ValueError, match="invalid scene hierarchy"):
        stage_provider_nodes(invalid_parent)

    local = provider_local((2, 3, 4), (0, 0, 0, 1), (1, 1, 1))
    assert local[3] == 2
    assert local[7] == 3
    assert local[11] == 4
    inverse = invert_affine(local)
    world = np.empty(12, dtype=np.float32)
    compose_affine(local, inverse, world)
    assert np.allclose(world, np.eye(3, 4, dtype=np.float32).reshape(-1))
    rest = rest_pose(model())
    assert len(rest) == 3
    assert np.array_equal(rest[0], rest[1])
    assert np.array_equal(rest[0], rest[2])

    sampled = SampledCurve(2, np.asarray((10, 20), dtype=np.float32))
    assert sample_curve(sampled, 0.5) == 15.0
    keyed = KeyedCurve(
        0,
        np.asarray((0, 10), dtype=np.int32),
        np.asarray((0, 0), dtype=np.uint8),
        np.asarray((0, 10), dtype=np.float32),
        np.asarray((0, 0), dtype=np.float32),
    )
    assert sample_curve(keyed, 5.0) == 5.0
    quaternion = slerp(
        np.asarray((0, 0, 0, 1), dtype=np.float32),
        np.asarray((0, 0, 0, 1), dtype=np.float32),
        0.5,
    )
    assert np.allclose(quaternion, (0, 0, 0, 1))


def test_instance_motion_half_float_and_visibility_helpers():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_instance_motion import (
        InstanceMotionSamples,
        decode_half,
        encode_half,
        instance_cull_sphere,
        pack_instance_motion,
        instance_group_sphere,
        decode_instance_motion,
        encode_instance_motion,
        sample_instance_motion,
        instance_sphere_visible,
    )

    for value in (0.0, 0.5, 1.0, -2.0, 65504.0):
        assert abs(decode_half(encode_half(value)) - value) <= max(
            abs(value) * 0.001, 0.001
        )
    matrix = np.asarray(
        (1, 0, 0, 2, 0, 1, 0, 3, 0, 0, 1, 4),
        dtype=np.float32,
    )
    records = np.zeros(8, dtype=np.uint16)
    encode_instance_motion(matrix, records, 0)
    decoded = np.zeros(12, dtype=np.float32)
    decode_instance_motion(records, 0, decoded)
    assert decoded[3] == 2.0
    assert decoded[7] == 3.0
    assert decoded[11] == 4.0
    assert np.allclose(decoded[:3], (1, 0, 0), atol=0.01)
    frame_records = np.concatenate((records, records))
    clip = InstanceMotionSamples(2, 1, frame_records)
    sampled = np.zeros(12, dtype=np.float32)
    sample_instance_motion(clip, 0, 1, sampled)
    assert sampled[11] == 4.0
    packed = pack_instance_motion([clip])
    assert packed["width"] == 4
    assert packed["height"] == 2
    assert len(packed["pixels"]) == 32

    group = instance_group_sphere([{"sphere": (0, 0, 0, 2), "world": matrix}])
    assert group[3] > 0
    cull = instance_cull_sphere(
        (0, 0, 0, 1),
        np.asarray(
            (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0),
            dtype=np.float32,
        ),
        1.0,
    )
    assert cull.shape == (4,)
    assert instance_sphere_visible(
        (0, 0, 0, 1),
        [
            (1, 0, 0, 2),
            (-1, 0, 0, 2),
            (0, 1, 0, 2),
            (0, -1, 0, 2),
        ],
    )


def test_bloom_registry_key_tracks_and_post_filter_state():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_post import (
        read_dof,
        read_mlaa,
        bloom_node,
        node_bloom,
        read_bloom,
        read_fxaa3,
        read_color2,
        bind_stage_blooms,
    )

    graph = _Graph()
    at = 0x100
    graph.pointers[at] = 0x300
    graph.data[0x300:0x306] = b"glow\0"
    graph.set_u32(at + 4, 1)
    graph.set_u32(at + 8, 20)
    graph.set_u32(at + 12, 0)
    graph.set_u32(at + 16, 1)
    graph.set_i32(at + 20, 2)
    graph.set_i32(at + 24, 2)
    graph.pointers[at + 28] = 0x400
    for index in range(2):
        key = 0x400 + index * 68
        graph.set_f32(key, 5.0)
        graph.set_f32(key + 4, 2.0 + index)
        graph.set_f32(key + 8, 3.0 + index)
    node = SimpleNamespace(
        scene=SimpleNamespace(
            graph=graph,
            class_state={},
            missing=set(),
            options=SimpleNamespace(target_scene=""),
            random=None,
        ),
        record=SimpleNamespace(settings=at, offset=0, flags=0),
        flags=0,
        extension=None,
        controller=SimpleNamespace(age=0.0),
        world=np.eye(4, dtype=np.float32).reshape(-1),
        fixed_world=None,
        offset=None,
        carry=None,
        coordinate_parent=None,
        coordinate_mode=0,
        translation_only=0,
        before=[],
        state_motions=[],
        after=[],
        pending=[],
    )
    state = read_bloom(node)
    assert state["enabled"] is True
    assert state["tracks"][0].total == 10.0
    assert state["bloom"]["range"] == 3.0
    bloom_node.construct(node)
    assert node.flags & 0x400
    assert node_bloom(node)["range"] == 3.0
    bloom_node.update(node)
    assert node_bloom(node)["range"] == 3.0
    other = SimpleNamespace(
        scene=node.scene,
        record=node.record,
        flags=0,
        extension=None,
        controller=node.controller,
    )
    bloom_node.construct(other)
    assert node.extension["entry"] is other.extension["entry"]
    bind_second = SimpleNamespace(class_state={})
    bind_first = SimpleNamespace(class_state={})
    bind_stage_blooms([bind_first, bind_second])
    assert (
        bind_first.class_state["filters.bloom"]
        is bind_second.class_state["filters.bloom"]
    )
    with pytest.raises(RuntimeError, match="already initialized"):
        bind_stage_blooms([SimpleNamespace(class_state={}), bind_first])
    bloom_node.dispose(other)
    assert len(node.scene.class_state["filters.bloom"]) == 1
    bloom_node.dispose(node)
    assert not node.scene.class_state["filters.bloom"]

    fxaa = SimpleNamespace(
        scene=SimpleNamespace(graph=graph),
        record=SimpleNamespace(settings=0x500),
    )
    graph.set_u32(0x504, 1)
    graph.set_u32(0x508, 11)
    graph.set_u32(0x50C, 1)
    assert read_fxaa3(fxaa)["fxaa3"] == {"pass": 11, "repeat": True}

    graph.set_u32(0x604, 1)
    graph.set_u32(0x608, 8)
    graph.set_u32(0x60C, 0)
    graph.set_i32(0x610, 1)
    graph.set_i32(0x614, 2)
    graph.set_i32(0x618, 1)
    graph.pointers[0x61C] = 0x700
    graph.set_f32(0x700, 4.0)
    graph.set_f32(0x704, 0.25)
    mlaa = SimpleNamespace(
        scene=SimpleNamespace(graph=graph),
        record=SimpleNamespace(settings=0x600),
    )
    state = read_mlaa(mlaa)
    assert state["distance"] == 33
    assert state["threshold"].total == 4.0

    graph.set_u32(0x804, 1)
    graph.set_u32(0x808, 20)
    graph.set_u32(0x80C, 0)
    graph.set_u32(0x810, 1)
    graph.set_u32(0x814, 1)
    graph.set_i32(0x818, 3)
    graph.set_i32(0x81C, 1)
    graph.pointers[0x820] = 0x900
    graph.set_f32(0x900, 2.0)
    graph.set_f32(0x904, 0.1)
    dof = SimpleNamespace(
        scene=SimpleNamespace(graph=graph),
        record=SimpleNamespace(settings=0x800),
    )
    state = read_dof(dof)
    assert state["enabled"]
    assert state["divisor"] == 4
    assert state["tracks"][0].total == 2.0

    graph.set_u32(0xA04, 1)
    graph.set_u32(0xA08, 20)
    graph.set_u32(0xA0C, 0)
    graph.set_i32(0xA10, 1)
    graph.pointers[0xA14] = 0xB00
    graph.set_f32(0xB00, 2.0)
    graph.set_u32(0xB04, 0xFF336699)
    for index in range(5):
        graph.set_f32(0xB08 + index * 4, float(index))
    color = SimpleNamespace(
        scene=SimpleNamespace(graph=graph),
        record=SimpleNamespace(settings=0xA00),
    )
    state = read_color2(color)
    assert state["color"].total == 2.0
    assert state["scalars"][4].total == 2.0
