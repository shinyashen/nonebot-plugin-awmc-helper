# ruff: noqa: E501
"""Stage material 参数布局、纹理角色与 UV transform 测试。"""

from __future__ import annotations

import math
import struct
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest


def _bits(value: float) -> int:
    return struct.unpack("<I", struct.pack("<f", value))[0]


def _word(value: int) -> dict[str, int]:
    return {"u32": value & 0xFFFFFFFF}


def _integer(name: str, value: int) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        value={
            "_variantType": _word(1),
            "_valueS32": _word(value),
        },
    )


def _scalar(name: str, value: float) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        value={
            "_variantType": _word(0),
            "_valueF32": _word(_bits(value)),
        },
    )


def _colour(name: str, *values: float) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        value={
            "_variantType": _word(2),
            "_valueColor": {"words": [_bits(value) for value in values]},
        },
    )


def _shape(
    parameters: list[Any] | tuple[Any, ...] = (),
    *,
    lighting: str = "phong",
    fill: int = 0,
    alpha_ref: int = 0,
    layout: list[dict[str, int]] | None = None,
    textures: list[dict[str, Any]] | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        state={
            "_lighting": lighting,
            "_shaderName": "",
            "_fillType": _word(fill),
            "_alphaRef": _word(alpha_ref),
        },
        layout=[] if layout is None else layout,
        textures=[] if textures is None else textures,
        parameters=tuple(parameters),
    )


def _texture(
    ordinal: int,
    role: str,
    *,
    flag: int = 0,
    uv_index: int = 0,
) -> dict[str, Any]:
    return {
        "ordinal": ordinal,
        "texture": {
            "_textureType": role,
            "_flag": _word(flag),
            "_uvSetIndex": _word(uv_index),
        },
    }


def test_material_light_model_fresnel_and_parameter_order():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_material import (
        stage_material,
    )

    for lighting in ("constant", "lambert", "phong"):
        for shader_type, expected in (
            (0, 0),
            (6, 1),
            (9, 2),
            (11, 0),
            (15, 0),
        ):
            material = stage_material(
                _shape([_integer("seaShaderType", shader_type)], lighting=lighting)
            )
            assert material.lighting == lighting
            assert material.light_model == expected
    with pytest.raises(ValueError, match="seaShaderType"):
        stage_material(_shape([_integer("seaShaderType", 2)]))

    assert stage_material(_shape()).fresnel is None
    enable = _integer("seaUseFresnel", 1)
    assert stage_material(_shape([enable])).fresnel == (1.0, 0.0, 4.0)
    for scale in (-1.0, 0.0, 1.1920928955078125e-7):
        assert (
            stage_material(_shape([enable, _scalar("tsFresnelScale", scale)])).fresnel
            is None
        )
    assert stage_material(
        _shape([enable, _scalar("tsFresnelScale", 2.384185791015625e-7)])
    ).fresnel == (2.384185791015625e-7, 0.0, 4.0)
    assert stage_material(_shape([_scalar("tsFresnelScale", 0.5)])).fresnel is None

    for power in (-2, 0, 2, 7):
        material = stage_material(
            _shape(
                [
                    enable,
                    _scalar("tsFresnelScale", 0.5),
                    _scalar("tsFresnelBias", 0.125),
                    _integer("tsFresnelPower", power),
                ]
            )
        )
        assert material.fresnel == (0.5, 0.125, float(power if power > 0 else 4))

    explicit = _colour("fresnel", 0.75, 0.25, 3.0, 0.0)
    parameters = [
        enable,
        _scalar("tsFresnelScale", 0.5),
        _scalar("tsFresnelBias", 0.125),
        _integer("tsFresnelPower", 2),
    ]
    assert stage_material(_shape([explicit, *parameters])).fresnel == (
        0.75,
        0.25,
        3.0,
    )
    assert stage_material(_shape([*parameters, explicit])).fresnel == (
        0.75,
        0.25,
        3.0,
    )
    with pytest.raises(ValueError, match="non-finite value"):
        stage_material(_shape([enable, _scalar("tsFresnelScale", math.nan)]))


@pytest.mark.parametrize("sets", [[], [0], [1], [0, 1]])
def test_material_retains_uv_declarations_without_base_textures(sets):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_material import (
        stage_material,
    )

    shape = _shape(
        lighting="constant",
        fill=2,
        alpha_ref=25,
        layout=[{"semantic": 5, "index": index, "type": 1} for index in sets],
    )
    material = stage_material(shape)
    assert material.has_texcoords is bool(sets)
    assert material.layers == ()
    assert material.pixel_alpha_test
    assert material.pixel_alpha_ref == pytest.approx(25 / 255)


def test_material_texture_roles_uv_transform_and_normal_decoding():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_material import (
        stage_material,
    )

    transform = [0.25, -0.5, 2.0, 3.0]
    layout = [
        {"semantic": 5, "index": 0, "type": 1},
        {"semantic": 3, "index": 0, "type": 1},
        {"semantic": 6, "index": 0, "type": 8},
    ]
    textures = [
        _texture(0, "base"),
        _texture(1, "specular"),
        _texture(2, "normal"),
        _texture(3, "incandescence"),
    ]
    parameters = [
        _integer("tsEnableUVOffset", 0),
        *(
            _colour(name, *transform)
            for name in (
                "tsUVScrollUV0",
                "tsUVScrollSpecular",
                "tsUVScrollNormal",
                "tsUVScrollIncandescence",
            )
        ),
    ]
    material = stage_material(
        _shape(
            parameters,
            lighting="constant",
            layout=layout,
            textures=textures,
        )
    )
    assert material.uv_offset_mask == 0
    assert material.layers[0].offset_scale == tuple(transform)
    assert material.specular_map is not None
    assert material.specular_map.offset_scale == tuple(transform)
    assert material.normal_map is not None
    assert material.normal_map.offset_scale == tuple(transform)
    assert material.incandescence_map is not None
    assert material.incandescence_map.offset_scale == tuple(transform)

    plain = stage_material(
        _shape((), lighting="constant", layout=layout, textures=textures)
    )
    assert plain.layers[0].offset_scale == (0.0, 0.0, 1.0, 1.0)

    for flag in (0, 0x10):
        normal = stage_material(
            _shape(
                (),
                layout=[
                    {"semantic": 5, "index": 1, "type": 1},
                    {"semantic": 3, "index": 0, "type": 8},
                    {"semantic": 6, "index": 0, "type": 8},
                ],
                textures=[_texture(0, "normal", flag=flag, uv_index=1)],
            )
        )
        assert normal.normal_map is not None
        assert (
            normal.normal_map.slot,
            normal.normal_map.uv,
            normal.normal_map.compressed,
        ) == (0, 1, flag == 0x10)
    with pytest.raises(ValueError, match="texture role normal/8"):
        stage_material(
            _shape(
                (),
                layout=[
                    {"semantic": 5, "index": 0, "type": 1},
                    {"semantic": 3, "index": 0, "type": 8},
                    {"semantic": 6, "index": 0, "type": 8},
                ],
                textures=[_texture(0, "normal", flag=8)],
            )
        )


def test_material_fog_scattering_and_specular_modes():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_material import (
        stage_material,
    )

    assert stage_material(_shape((), lighting="constant")).fog_rate == 0.0
    for value in (0.0, 0.35, 1.0, 1.5, -1.0):
        assert stage_material(
            _shape([_scalar("tsScatteringScale", value)], lighting="constant")
        ).fog_rate == pytest.approx(value)
    for mode in range(4):
        material = stage_material(
            _shape(
                [_integer("seaSpecularMapType", mode)],
                layout=[{"semantic": 5, "index": 1, "type": 1}],
                textures=[_texture(0, "specular", uv_index=1)],
            )
        )
        assert material.specular_map is not None
        assert material.specular_map.map_type == mode
        assert material.specular_map.uv == 1


def _material(blend_maps=None):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_material import (
        IDENTITY_TRANSFORM,
        StageMaterial,
        StageSpecularMap,
        StageMaterialLayer,
    )

    return StageMaterial(
        lighting="phong",
        light_model=0,
        has_normals=False,
        has_texcoords=True,
        blend_maps=blend_maps,
        uv_offset_mask=(1 << 0) | (1 << 2),
        diffuse_base=(1, 1, 1, 1),
        specular_base=(1, 1, 1, 20),
        incandescence_base=(0, 0, 0),
        layers=(
            StageMaterialLayer(0, 0, (0.5, 0.25, 2, 3)),
            StageMaterialLayer(1, 1, IDENTITY_TRANSFORM),
        ),
        environment=None,
        reflection_override=True,
        shadow_caster=False,
        shadow_receiver=False,
        specular_map=StageSpecularMap(2, 0, (0.1, 0.2, 4, 5), 0),
        normal_map=None,
        incandescence_map=None,
        layer_blend=(2, 3, 0),
        base_map_type=0,
        pixel_alpha_test=False,
        pixel_alpha_ref=0.0001,
        rim_rate=0,
        fog_rate=0,
        edge_alpha=None,
        fresnel=None,
        vertex_shake=False,
    )


def test_uv_transforms_offsets_animation_and_blend_map_routing():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (
        UvTrack,
        UvAnimation,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_material import (
        StageBlendMap,
        StageUvTransforms,
        stage_uv_transforms,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_material_uv import (
        StageUvBinding,
        StageMaterialUvState,
    )

    material = _material()
    plain = stage_uv_transforms(material, None)
    assert plain.layers == [[0.5, 0.25, 2.0, 3.0], [0.0, 0.0, 1.0, 1.0]]
    assert plain.specular == [0.1, 0.2, 4.0, 5.0]
    offsets = np.arange(28, dtype=np.float32)
    replaced = stage_uv_transforms(material, offsets)
    assert replaced.layers == [[0.0, 1.0, 1.0, 1.0], [2.0, 3.0, 1.0, 1.0]]
    assert replaced.specular == [4.0, 5.0, 1.0, 1.0]
    absent = stage_uv_transforms(
        _material_without_maps(),
        None,
    )
    assert absent.layers == [[0.0, 0.0, 1.0, 1.0], [0.0, 0.0, 1.0, 1.0]]
    assert absent.specular == [0.0, 0.0, 1.0, 1.0]
    output = StageUvTransforms()
    reused = stage_uv_transforms(material, offsets, out=output)
    layer = reused.layers[0]
    stage_uv_transforms(material, None, draw_mask=0, out=reused)
    assert reused.layers[0] is layer
    assert reused.layers == [[0.0, 0.0, 1.0, 1.0], [0.0, 0.0, 1.0, 1.0]]
    assert reused.specular == [0.0, 0.0, 1.0, 1.0]
    stage_uv_transforms(
        material,
        None,
        draw_mask=material.uv_offset_mask,
        out=reused,
    )
    assert reused.layers[0] is layer
    fresh = stage_uv_transforms(material, None)
    assert reused.layers == fresh.layers
    assert reused.specular == fresh.specular

    animation = UvAnimation(
        1,
        (
            UvTrack(
                "image", "Others", "material", 1, (0.25, 0.5, 1.7, 2.5), (None,) * 4
            ),
        ),
    )
    state = StageMaterialUvState(1)
    binding = StageUvBinding((2,), ((0,),))
    state.apply(animation, binding, 0)
    cells = {"state": state, "draw": 0}
    overlay = stage_uv_transforms(material, None, cells)
    assert overlay.layers[0] == [0.5, 0.25, 2.0, 3.0]
    assert overlay.specular == pytest.approx([0.25, 0.5, 1.7, 2.5])
    with_offsets = stage_uv_transforms(material, offsets, cells)
    assert with_offsets.layers[0] == [0.0, 1.0, 1.0, 1.0]
    assert with_offsets.specular == pytest.approx([0.25, 0.5, 1.7, 2.5])

    blend = _material(tuple(StageBlendMap(slot + 1, 0) for slot in range(7)))
    blend_material = _replace_material(blend, uv_offset_mask=0)
    blend_state = StageMaterialUvState(1)
    blend_state.apply(animation, StageUvBinding((12,), ((0,),)), 0)
    blend_state.publish_offsets(offsets)
    blend_state.apply(animation, StageUvBinding((12,), ((0,),)), 0)
    values = stage_uv_transforms(
        blend_material,
        offsets,
        {"state": blend_state, "draw": 0},
    ).blend
    assert values is not None
    expected = [
        component
        for index in range(7)
        for component in (
            float(offsets[(index + 6) * 2]),
            float(offsets[(index + 6) * 2 + 1]),
            1.0,
            1.0,
        )
    ]
    expected[24:28] = [0.25, 0.5, 1.7, 2.5]
    assert values.tolist() == pytest.approx(expected)
    assert stage_uv_transforms(
        blend_material,
        None,
        {"state": blend_state, "draw": 0},
    ).blend.tolist() == pytest.approx(expected)

    latent_state = StageMaterialUvState(1)
    latent = {"state": latent_state, "draw": 0}
    latent_material = _replace_material(material, uv_offset_mask=0)
    before = stage_uv_transforms(latent_material, None, latent)
    assert before.layers == [[0.0, 0.0, 1.0, 1.0], [0.0, 0.0, 1.0, 1.0]]
    assert before.specular == [0.0, 0.0, 1.0, 1.0]
    latent_offsets = np.arange(1, 29, dtype=np.float32)
    latent_state.publish_offsets(latent_offsets)
    after = stage_uv_transforms(latent_material, None, latent)
    assert after.layers == [[1.0, 2.0, 1.0, 1.0], [3.0, 4.0, 1.0, 1.0]]
    assert after.specular == [5.0, 6.0, 1.0, 1.0]
    after_offsets = stage_uv_transforms(
        latent_material,
        latent_offsets,
        latent,
    )
    assert after_offsets.layers == after.layers
    assert after_offsets.specular == after.specular


def _replace_material(material, **changes):
    from dataclasses import replace

    return replace(material, **changes)


def _material_without_maps():
    from dataclasses import replace

    return replace(_material(), layers=(), specular_map=None)
