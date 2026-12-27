"""落雪 ``stage/render/stageShader.ts`` 的源码合同。"""

from __future__ import annotations


def test_stage_model_shader_preserves_layout_and_all_material_branches():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_model_shader import (  # noqa: E501
        STAGE_MAX_BONES,
        STAGE_ATTRIBUTES,
        STAGE_MODEL_VERTEX,
        BLEND_TEXTURE_UNITS,
        STAGE_MODEL_FRAGMENT,
        STAGE_MODEL_UNIFORMS,
    )

    assert STAGE_ATTRIBUTES == {
        "position": 0,
        "uv0": 1,
        "color": 2,
        "uv1": 3,
        "normal": 4,
        "weight0": 5,
        "weight1": 6,
        "tangent": 7,
        "color1": 15,
    }
    assert STAGE_MAX_BONES == 64
    assert BLEND_TEXTURE_UNITS == (0, 1, 2, 3, 5, 9, 10)
    assert "layout(location=8) in mat4 batchWorld;" in STAGE_MODEL_VERTEX
    assert "layout(location=14) in vec3 batchFrames;" in STAGE_MODEL_VERTEX
    assert "instanceMotionSkinAt(weight0,weight1,frames)" in STAGE_MODEL_VERTEX
    assert "stageFogVisibility(" in STAGE_MODEL_VERTEX
    assert "shadowCascades(shadowImage0,shadowImage1,shadowImage2," in (
        STAGE_MODEL_FRAGMENT
    )
    assert "stageBlendNormal(" in STAGE_MODEL_FRAGMENT
    assert "reflectionNormalRefractive" in STAGE_MODEL_FRAGMENT
    assert "instanceColorAdd" in STAGE_MODEL_FRAGMENT
    assert "rimMaskImage" in STAGE_MODEL_FRAGMENT
    assert "gl_FragDepth=gl_FragCoord.z+uDepthBias;" in STAGE_MODEL_FRAGMENT
    assert {
        "world",
        "viewProjection",
        "skinRows",
        "shadowMomentImage",
        "reflectionImage",
        "environmentCube",
        "uDepthBias",
        "uAlphaRef",
    }.issubset(STAGE_MODEL_UNIFORMS)
