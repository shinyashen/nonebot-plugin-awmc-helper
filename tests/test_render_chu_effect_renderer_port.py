"""落雪 ``effects/render.test.ts`` 的轻量 packet/shader 合同移植。

不创建 GL 上下文：这里只验证数据布局、program key、sampler 映射和 prepare
期约束。真实 shader 编译与像素提交位于本地验收套件。
"""

from __future__ import annotations

import struct
from types import SimpleNamespace
from dataclasses import replace

import numpy as np
import pytest

IDENTITY = (
    1.0,
    0.0,
    0.0,
    0.0,
    0.0,
    1.0,
    0.0,
    0.0,
    0.0,
    0.0,
    1.0,
    0.0,
    0.0,
    0.0,
    0.0,
    1.0,
)


def _material_context(*, feature96: int = 0x4020, flags: int = 0x2DE004) -> bytes:
    context = bytearray(112)
    struct.pack_into("<I", context, 0, flags)
    struct.pack_into("<I", context, 96, feature96)
    struct.pack_into("<f", context, 28, 0.25)
    struct.pack_into("<f", context, 32, 0.75)
    return bytes(context)


def _draw(*, layout: int = 4, texture_count: int = 1, environment: int = 0):
    return SimpleNamespace(
        layout=layout,
        strip=False,
        vertex_count=3,
        sort_distance_offset=0.0,
        material=SimpleNamespace(
            context=_material_context(),
            source_flags=0x2DE004,
            feature_word96=0x4020,
            feature_word100=0,
            material_key=(0x42000000, 0),
            environment_index=environment,
            fixed_param0=(1.0, 1.0, 1.0, 0.0),
        ),
        bindings=(),
        bindingCount=texture_count,
    )


def _primitive(
    vertices: tuple[float | int, ...],
    *,
    layout: int = 4,
    bindings=(),
    indices=None,
    **kwargs,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        PrimitivePacket,
    )

    return PrimitivePacket(
        resource_id=25,
        instance_id=1,
        interpolation_key="a",
        node=SimpleNamespace(),  # type: ignore[arg-type]
        draw=_draw(layout=layout, texture_count=0),  # type: ignore[arg-type]
        world_matrix=IDENTITY,
        sort_position=(0.0, 0.0, 0.0),
        vertices=vertices,
        texture_offsets=(0.0,) * 6,
        secondary_uv=(),
        bindings=tuple(bindings),
        layer=5,
        priority=0,
        order_key=0x8105,
        pass_index=16,
        indices=indices,
        **kwargs,
    )


def _camera():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sort_depth import (
        SortDepthEnvironment,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_camera import (  # noqa: E501
        FIELD_CAMERA_A,
        FIELD_CAMERA_B,
        FIELD_CAMERA_UP,
        FIELD_CAMERA_EYE,
        FIELD_VIEW_PROJECTION,
        FieldCameraFrame,
    )

    return FieldCameraFrame(
        FIELD_CAMERA_A,
        FIELD_CAMERA_B,
        FIELD_VIEW_PROJECTION,
        FIELD_CAMERA_EYE,
        FIELD_CAMERA_UP,
        SortDepthEnvironment(0x037F, 0x1F80),
        "sample",
        "initial",
    )


def _frame(**kwargs):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlFrame,
    )

    depth = SimpleNamespace(
        primitive=lambda position, offset: float(position[0] + offset + 1.0),
        model=lambda world, offset: float(world[3] + offset + 2.0),
    )
    return EffectGlFrame((1280, 720), _camera(), depth, **kwargs)


def _layout10_vertices(normals: tuple[float, ...] | None = None):
    positions = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    source_normals = normals or (0.0, 0.0, 1.0) * 3
    word = 0xFFFF0000
    values: list[float | int] = []
    for index, position in enumerate(positions):
        values.extend(position)
        values.extend(source_normals[index * 3 : index * 3 + 3])
        values.extend((word, 0.25, 0.75))
    return tuple(values)


def test_layout_10_decodes_normals_and_applies_exact_interpolated_normals():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        _primitive_attributes,
    )

    packet = _primitive(_layout10_vertices(), layout=10)
    positions, colors, uvs, secondary, normals = _primitive_attributes(packet)
    assert positions.shape == (3, 3)
    assert colors.shape == (3, 4)
    assert uvs.shape == (3, 2)
    assert secondary is None
    np.testing.assert_array_equal(normals, np.tile([0.0, 0.0, 1.0], (3, 1)))

    interpolated = _primitive(
        _layout10_vertices(),
        layout=10,
        interpolated_normals=(1.0, 0.0, 0.0) * 3,
    )
    _p, _c, _uv, _secondary, normals = _primitive_attributes(interpolated)
    np.testing.assert_array_equal(normals, np.tile([1.0, 0.0, 0.0], (3, 1)))


def test_program_key_tracks_every_renderer_feature_without_leaking():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectFog,
        _primitive_program_key,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        ParallelLight,
    )

    fog = EffectFog(2, (1.0, 2.0, 3.0, 4.0), (5.0, 6.0, 7.0, 8.0), (0.2, 0.3, 0.4))
    frame = _frame(fog=fog)
    plain = _primitive((0.0, 0.0, 0.0, 0xFFFFFFFF, 0.0, 0.0) * 3)
    base = _primitive_program_key(
        plain,
        frame,
        uniform_color=True,
        parallel_lights=0,
    )
    # feature bit 0x4000 表示该 draw 明确关闭 fog；默认 runtime feature 即如此。
    assert base.fog is False
    assert base.refraction is False
    assert base.soft_edge is False

    fog_draw = _draw()
    fog_draw.material.context = _material_context(feature96=0x0020)
    fogged = SimpleNamespace(
        draw=fog_draw,
        texture_offsets=(0.0,) * 6,
        bindings=(),
        shadow=False,
        interpolated_material_context=None,
        topology=None,
    )
    assert (
        _primitive_program_key(
            fogged,
            frame,
            uniform_color=False,
            parallel_lights=0,
        ).fog
        is True
    )

    context_draw = _draw(environment=2)
    context_draw.material.context = _material_context(feature96=0x4008)
    refraction = SimpleNamespace(
        draw=context_draw,
        texture_offsets=(0.0,) * 6,
        bindings=(),
        shadow=True,
        interpolated_material_context=None,
        topology=None,
    )
    key = _primitive_program_key(
        refraction,
        frame,
        uniform_color=False,
        parallel_lights=2,
    )
    assert key.refraction is True
    assert key.shadow is True
    assert key.soft_edge is False
    assert key.parallel_lights == 2
    assert key.fog is False

    point = _primitive(
        (0.0, 0.0, 0.0, 0.5, 0.5, 0.0, 0xFFFFFFFF, 0.0, 0.0) * 3,
        layout=10,
        topology="points",
        point_size=7.0,
        normal_lights=(ParallelLight((0.0, 0.0, 1.0), (1.0, 0.5, 0.25)),),
    )
    point_key = _primitive_program_key(
        point,
        frame,
        uniform_color=True,
        parallel_lights=1,
    )
    assert point_key.points is True
    assert point_key.parallel_lights == 1
    assert point_key.billboard is False


@pytest.mark.parametrize(
    ("flags", "features", "expected"),
    [
        (0x2DE004, 0x4020, (True, 1)),
        (0x2DE004, 0x4420, (True, 1)),
        (0x2DE184, 0x4020, (True, 1)),
        (0x2DE003, 0x4020, (False, 1)),
    ],
)
def test_all_primitive_render_state_classes_and_rejections(flags, features, expected):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlRenderer,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_program import (  # noqa: E501
        UnsupportedEffectProgram,
    )

    packet = _primitive((0.0, 0.0, 0.0, 0xFFFFFFFF, 0.0, 0.0) * 3)
    packet.draw.material.context = _material_context(
        flags=flags,
        feature96=features,
    )
    assert EffectGlRenderer._material_state(packet) == expected

    assert EffectGlRenderer._material_state(
        SimpleNamespace(
            state=None,
            draw=SimpleNamespace(source_flags=0x2DE004),
        )
    ) == (True, 0)
    packet.draw.material.context = _material_context(
        flags=0x2DE005,
        feature96=0x4020,
    )
    with pytest.raises(UnsupportedEffectProgram, match="不在上游支持集"):
        EffectGlRenderer._material_state(packet)
    with pytest.raises(UnsupportedEffectProgram, match="不在上游支持集"):
        EffectGlRenderer._material_state(
            SimpleNamespace(
                state=None,
                draw=SimpleNamespace(source_flags=0x2DE003),
            )
        )


def test_billboard_instance_layouts_and_parallel_lights_match_upstream():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        _billboard_instances,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        ParallelLight,
        BillboardPacket,
    )

    common = {
        "resource_id": 1,
        "instance_id": 2,
        "interpolation_key": "b",
        "node": SimpleNamespace(),  # type: ignore[arg-type]
        "draw": _draw(),
        "world_matrix": (1.0,) * 16,
        "sort_position": (0.0, 0.0, 0.0),
        "texture_offsets": (0.0,) * 6,
        "bindings": (),
        "layer": 5,
        "priority": 0,
        "order_key": 0x8102,
        "pass_index": 16,
    }
    plain = BillboardPacket(instances=(0.0,) * 30, **common)
    instances, lights, stride = _billboard_instances(plain)
    assert instances.shape == (2, 15)
    assert lights == 0
    assert stride == 15

    lit = BillboardPacket(
        instances=(0.0,) * 36,
        normal_lights=(ParallelLight((1.0, 0.0, 0.0), (0.7, 0.5, 0.2)),),
        **common,
    )
    instances, lights, stride = _billboard_instances(lit)
    assert instances.shape == (2, 18)
    assert lights == 1
    assert stride == 18
    with pytest.raises(ValueError, match="vertex layout"):
        _billboard_instances(BillboardPacket(instances=(0.0,) * 29, **common))


def test_public_particle_packet_accepts_external_tangent_and_sliced_birth_streams():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlRenderer,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        ParticlePacket,
    )

    tangents = tuple(
        float(value)
        for particle in range(2)
        for value in range(particle * 100, particle * 100 + 16)
    )
    packet = ParticlePacket(
        resource_id=1,
        instance_id=1,
        interpolation_key="particle",
        node=SimpleNamespace(),  # type: ignore[arg-type]
        draw=SimpleNamespace(),  # type: ignore[arg-type]
        world_matrix=IDENTITY,
        parameters=(0.0,) * 236,
        births=(7.0, 8.0, 9.0, 0.0, 0.0, 0.0, 1.0),
        start=1,
        count=1,
        ring_index=999,
        layer=5,
        priority=0,
        order_key=0x8102,
        pass_index=16,
        tangents=tangents,
    )
    instances = EffectGlRenderer(None)._particle_instances(packet)
    np.testing.assert_array_equal(instances[0, :4], [100.0, 101.0, 102.0, 103.0])
    np.testing.assert_array_equal(instances[0, 4:], [7.0, 8.0, 9.0, 0.0, 0.0, 0.0, 1.0])


@pytest.mark.parametrize(
    ("sampler", "expected", "error"),
    [
        (
            SimpleNamespace(
                wrap_u=0,
                wrap_v=2,
                min_filter=0,
                mag_filter=0,
                mip_filter=0,
                aniso_number=1,
            ),
            (1, 3, "NEAREST_MIPMAP_NEAREST", "NEAREST", 1.0),
            None,
        ),
        (
            SimpleNamespace(
                wrap_u=1,
                wrap_v=0,
                min_filter=1,
                mag_filter=1,
                mip_filter=1,
                aniso_number=1,
            ),
            (2, 1, "LINEAR_MIPMAP_LINEAR", "LINEAR", 1.0),
            None,
        ),
        (
            SimpleNamespace(
                wrap_u=2,
                wrap_v=2,
                min_filter=2,
                mag_filter=1,
                mip_filter=2,
                aniso_number=8,
            ),
            (3, 3, "LINEAR_MIPMAP_LINEAR", "LINEAR", 8.0),
            None,
        ),
        (
            SimpleNamespace(
                wrap_u=0,
                wrap_v=0,
                min_filter=0,
                mag_filter=2,
                mip_filter=0,
                aniso_number=1,
            ),
            None,
            "magnification filter 2",
        ),
        (
            SimpleNamespace(
                wrap_u=3,
                wrap_v=0,
                min_filter=0,
                mag_filter=0,
                mip_filter=0,
                aniso_number=1,
            ),
            None,
            "address mode 3",
        ),
    ],
)
def test_effect_sampler_mapping_supports_mips_and_anisotropy(sampler, expected, error):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        _effect_sampler_state,
    )

    if error:
        with pytest.raises(Exception, match=error):
            _effect_sampler_state(sampler)
    else:
        assert _effect_sampler_state(sampler) == expected


def test_prepare_sets_snapshot_flags_applies_scene_mask_and_validates_points():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlRenderer,
    )

    renderer = EffectGlRenderer(None)
    frame = _frame(scene_mask=1)
    plain = _primitive((0.0, 0.0, 0.0, 0xFFFFFFFF, 0.0, 0.0) * 3)
    point = _primitive(
        (0.0, 0.0, 0.0, 0xFFFFFFFF, 0.0, 0.0) * 3,
        topology="points",
        point_size=7.0,
    )
    hidden = _primitive(
        (0.0, 0.0, 0.0, 0xFFFFFFFF, 0.0, 0.0) * 3,
        scene_mask=2,
    )
    entries = renderer.prepare((point, hidden, plain), frame)
    assert [(entry.source, entry.depth) for entry in entries] == [
        (point, 1.0),
        (plain, 1.0),
    ]
    assert all(not entry.requires_depth_snapshot for entry in entries)
    assert all(not entry.requires_color_snapshot for entry in entries)

    with pytest.raises(ValueError, match="pixel diameter"):
        renderer.prepare((_primitive(plain.vertices, topology="points"),), frame)

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_program import (  # noqa: E501
        Sampler,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        ParticlePacket,
    )

    packet = ParticlePacket(
        resource_id=1,
        instance_id=1,
        interpolation_key="particle",
        node=SimpleNamespace(),  # type: ignore[arg-type]
        draw=SimpleNamespace(
            particle=True,
            feature_word144=0x4020,
            source_flags=0x2DE004,
            binding=SimpleNamespace(resource_index=0, sampler=Sampler()),
        ),  # type: ignore[arg-type]
        world_matrix=(1.0,) * 16,
        parameters=(0.0,) * 236,
        births=None,
        start=0,
        count=1,
        ring_index=0,
        layer=5,
        priority=0,
        order_key=0x8102,
        pass_index=16,
        refraction_mode=1,
        refraction_parameter=1.0,
    )
    entries = renderer.prepare((packet,), frame)
    assert entries[0].requires_color_snapshot is True
    assert entries[0].requires_depth_snapshot is False

    shadow_particle = replace(
        packet,
        shadow=True,
        refraction_mode=None,
    )
    with pytest.raises(ValueError, match="shadow"):
        renderer.prepare((shadow_particle,), frame)
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectShadow,
    )

    shadow_frame = _frame(
        shadow=EffectShadow((IDENTITY,), (object(),), (0.2, 0.3, 0.4))
    )
    assert renderer.prepare((shadow_particle,), shadow_frame)


def test_prepare_keeps_point_sprite_point_size_and_camera_wireframe_topology():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlRenderer,
    )

    renderer = EffectGlRenderer(None)
    frame = _frame()
    vertices = (0.0, 0.0, 0.0, 0xFFFFFFFF, 0.0, 0.0) * 3
    points_small = _primitive(
        vertices,
        topology="points",
        point_size=7.0,
    )
    triangle = _primitive(vertices)
    points_large = _primitive(
        vertices,
        topology="points",
        point_size=13.5,
    )
    camera_wireframe = _primitive(vertices, topology="lines")
    entries = renderer.prepare(
        (points_small, triangle, points_large, camera_wireframe),
        frame,
    )
    assert [entry.source for entry in entries] == [
        points_small,
        triangle,
        points_large,
        camera_wireframe,
    ]
    assert [getattr(entry.source, "topology", None) for entry in entries] == [
        "points",
        None,
        "points",
        "lines",
    ]
    assert [getattr(entry.source, "point_size", None) for entry in entries] == [
        7.0,
        None,
        13.5,
        None,
    ]


def test_shadow_binding_maps_one_and_three_cascades_without_stale_units():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectShadow,
        EffectGlRenderer,
        _EffectProgramKey,
    )

    class Texture:
        def __init__(self, label, calls):
            self.label = label
            self.calls = calls

        def use(self, unit):
            self.calls.append((self.label, unit))

    class Sampler:
        def __init__(self, calls):
            self.calls = calls

        def use(self, unit):
            self.calls.append(("sampler", unit))

    calls = []
    renderer = object.__new__(EffectGlRenderer)
    renderer._shadow_sampler = None
    renderer._owned = []
    renderer.ctx = SimpleNamespace(
        sampler=lambda **_kwargs: Sampler(calls),
    )
    key = _EffectProgramKey(
        textures=0,
        blend0=0,
        blend1=0,
        separate_uv=False,
        shadow=True,
    )
    for textures in (
        (Texture("near", calls),),
        (
            Texture("near", calls),
            Texture("middle", calls),
            Texture("far", calls),
        ),
    ):
        calls.clear()
        frame = _frame(
            shadow=EffectShadow(
                matrices=(IDENTITY,),
                textures=textures,
                color=(0.2, 0.3, 0.4),
            )
        )
        renderer._bind_scene_and_shadow(key, frame, None)
        expected = [
            item
            for index, unit in enumerate((11, 12, 14))
            for item in (
                (textures[min(index, len(textures) - 1)].label, unit),
                ("sampler", unit),
            )
        ]
        assert calls == expected


def test_packet_frame_changes_depth_but_outer_scene_mask_still_controls_skip():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlFrame,
        EffectGlRenderer,
    )

    renderer = EffectGlRenderer(None)
    camera = _camera()
    special_depth = SimpleNamespace(
        primitive=lambda position, offset: 42.0,
        model=lambda world, offset: 43.0,
    )
    special_frame = EffectGlFrame(
        (640, 360),
        camera,
        special_depth,
        scene_mask=0,
    )
    packet = _primitive(
        (0.0, 0.0, 0.0, 0xFFFFFFFF, 0.0, 0.0) * 3,
        frame=special_frame,
        scene_mask=2,
    )
    # 外层 frame.sceneMask=2 命中；packet.frame 自己的 sceneMask=0 不参与筛选。
    entries = renderer.prepare((packet,), _frame(scene_mask=2))
    assert len(entries) == 1
    assert entries[0].frame is special_frame
    assert entries[0].depth == 42.0

    # 外层 mask 不命中时，即使 packet.frame 的 mask 允许也不能绕过 skip。
    assert renderer.prepare((packet,), _frame(scene_mask=1)) == []


def test_explicit_indices_material_state_binding_validation_expiry_and_dispose():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlRenderer,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_program import (  # noqa: E501
        UnsupportedEffectProgram,
    )

    renderer = EffectGlRenderer(None)
    frame = _frame()
    vertices = (0.0, 0.0, 0.0, 0xFFFFFFFF, 0.0, 0.0) * 3
    indexed = _primitive(vertices, indices=(0, 2, 1))
    entries = renderer.prepare((indexed,), frame)
    assert entries[0].source is indexed
    with pytest.raises(ValueError, match="顶点范围"):
        renderer.prepare((_primitive(vertices, indices=(0, 1, 3)),), frame)

    bad_sampler = SimpleNamespace(
        resource_index=0,
        sampler=SimpleNamespace(
            wrap_u=3,
            wrap_v=0,
            min_filter=0,
            mag_filter=0,
            mip_filter=0,
            aniso_number=1,
        ),
    )
    with pytest.raises(UnsupportedEffectProgram, match="address mode 3"):
        renderer.prepare((_primitive(vertices, bindings=(bad_sampler,)),), frame)

    bad_material = _primitive(vertices)
    bad_context = bytearray(_material_context())
    bad_context[0:4] = (0xDEADBEEF).to_bytes(4, "little")
    bad_material.draw.material.context = bytes(bad_context)
    with pytest.raises(UnsupportedEffectProgram, match="不在上游支持集"):
        renderer.prepare((bad_material,), frame)

    # packet 的 material context 覆盖优先于 draw 上的源 context。
    overridden = _primitive(
        vertices,
        interpolated_material_context=_material_context(),
    )
    overridden.draw.material.context = bytes(bad_context)
    assert renderer.prepare((overridden,), frame)[0].source is overridden

    stale = renderer.prepare((_primitive(vertices),), frame)[0]
    renderer.prepare((), frame)
    with pytest.raises(RuntimeError, match="已失效"):
        stale.draw()

    renderer.close()
    with pytest.raises(RuntimeError, match="已关闭"):
        renderer.prepare((), frame)


def test_explicit_device_state_validates_upstream_legal_ranges():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        EffectDeviceState,
    )

    state = EffectDeviceState(
        additive=False,
        alpha_reference=128,
        depth_test=False,
        depth_write=True,
        alpha_test=True,
        depth_func=8,
        blend=False,
        source_rgb=4,
        destination_rgb=6,
        separate_alpha=True,
        source_alpha=1,
        destination_alpha=1,
        blend_equation_rgb=5,
        blend_equation_alpha=1,
        cull=3,
        color_mask=0,
        alpha_func=4,
        depth_bias_bits=0x80000000,
    )
    assert state.destination_blend == 6
    with pytest.raises(ValueError, match="cull mode"):
        EffectDeviceState(True, 1, cull=4)
    with pytest.raises(ValueError, match="alpha_reference"):
        EffectDeviceState(True, alpha_reference=256)


def test_packet_accepts_compiled_device_state_set_as_source_override():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlRenderer,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_device_state import (  # noqa: E501
        ALPHA_REF,
        DST_BLEND,
        DeviceStateSet,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_render_state import (  # noqa: E501
        primitive_effect_state,
    )

    state = primitive_effect_state(0x2DE003, 0x4020)
    packet = _primitive(
        (0.0, 0.0, 0.0, 0xFFFFFFFF, 0.0, 0.0) * 3,
        state=state,
    )
    resolved, additive, alpha_reference = EffectGlRenderer._resolved_material_state(
        packet
    )
    assert resolved is state
    assert isinstance(resolved, DeviceStateSet)
    assert additive is (state.values[DST_BLEND] == 2)
    assert alpha_reference == state.values[ALPHA_REF]
    assert len(EffectGlRenderer(None).prepare((packet,), _frame())) == 1


def test_depth_particle_and_primitive_blend_rows_match_render_state_table():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        depth_particle_effect_state,
        depth_primitive_effect_state,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_device_state import (  # noqa: E501
        BLEND_OP,
        ALPHA_REF,
        DST_BLEND,
        ALPHA_TEST,
        COLOR_MASK,
        DEPTH_TEST,
        DEPTH_WRITE,
        DeviceStateSet,
    )

    particle = depth_particle_effect_state(0x2DE004)
    assert isinstance(particle, DeviceStateSet)
    assert particle.values[DST_BLEND] == 2
    assert particle.values[DEPTH_TEST] == 1
    assert particle.values[DEPTH_WRITE] == 0
    assert particle.values[ALPHA_TEST] == 0
    assert particle.values[COLOR_MASK] == 15

    primitive = depth_primitive_effect_state(0x2DE003)
    assert primitive.values[DST_BLEND] == 6
    assert primitive.values[ALPHA_REF] == 1

    # blend=5 用 subtract；flags 控制 depth 与 color mask。
    state = depth_particle_effect_state(0x20000 | 0x40000 | (0x3 << 13) | 5)
    assert state.values[BLEND_OP] == 3
    assert state.values[ALPHA_TEST] == 0
    assert state.values[DEPTH_WRITE] == 1
    assert state.values[DEPTH_TEST] == 1
    assert state.values[COLOR_MASK] == 3
    assert depth_particle_effect_state(0x2DE001).values[ALPHA_TEST] == 1

    with pytest.raises(ValueError, match="blend mode 0"):
        depth_particle_effect_state(0x2DE000)
    with pytest.raises(ValueError, match="blend mode 8"):
        depth_particle_effect_state(0x2DE008)
    with pytest.raises(ValueError, match="blend mode"):
        depth_primitive_effect_state(0x2DE008)


def test_fog_shadow_and_refraction_packet_contracts_reject_only_invalid_scopes():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectFog,
        EffectShadow,
        EffectGlRenderer,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        EffectMaterialState,
    )

    renderer = EffectGlRenderer(None)
    vertices = (0.0, 0.0, 0.0, 0xFFFFFFFF, 0.0, 0.0) * 3
    fogged = _primitive(vertices)
    fogged.draw.material.context = _material_context(feature96=0x0020)
    with pytest.raises(ValueError, match="fog"):
        renderer.prepare(
            (fogged,),
            _frame(fog=EffectFog(2, (1.0, 2.0), (1.0, 2.0, 3.0, 4.0), (0.1, 0.2, 0.3))),
        )

    shadow_packet = _primitive(
        vertices,
        shadow=True,
        state=EffectMaterialState(True, 1),
    )
    shadow_packet.draw.material.context = _material_context(feature96=0x4028)
    with pytest.raises(ValueError, match="shadow"):
        renderer.prepare((shadow_packet,), _frame())
    with pytest.raises(ValueError, match="cascade"):
        renderer.prepare(
            (shadow_packet,),
            _frame(shadow=EffectShadow((), (), (0.2, 0.3, 0.4))),
        )

    # shadow bit 未置位的 primitive 即使 packet.shadow=True，也不要求 shadow maps。
    no_shadow_receiver = _primitive(vertices, shadow=True)
    assert len(renderer.prepare((no_shadow_receiver,), _frame())) == 1

    with pytest.raises(ValueError, match="matrix"):
        renderer.prepare(
            _primitive(vertices),
            _frame(
                shadow=EffectShadow(
                    ((1.0, 2.0),),
                    (object(),),
                    (0.2, 0.3, 0.4),
                )
            ),
        )


def test_fragment_shader_contains_the_compiled_branch_contracts():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        _EffectProgramKey,
        _primitive_shaders,
    )

    base = _EffectProgramKey(
        textures=0,
        blend0=0,
        blend1=0,
        separate_uv=False,
    )
    _vertex, fragment = _primitive_shaders(base)
    assert "vec4 color = vec4(1.0)" in fragment
    assert "effectSoftEdge(color" not in fragment

    full = _EffectProgramKey(
        textures=2,
        blend0=6,
        blend1=3,
        separate_uv=True,
        points=True,
        soft_edge=True,
        refraction=True,
        uniform_color=True,
        parallel_lights=2,
        shadow=True,
        fog=True,
    )
    vertex, fragment = _primitive_shaders(full)
    assert "gl_PointCoord" in fragment
    assert "multiTexBlend(texture(uTexture1" in fragment
    assert "texture(uSceneColor" in fragment
    assert "effectShadow()" in fragment
    assert "uFogColor" in fragment
    assert "uParallelDirection[2]" in vertex
    assert "dot(normal, uParallelDirection[i])" in vertex
    assert "mat3(uWorld) * aNormal" in vertex
