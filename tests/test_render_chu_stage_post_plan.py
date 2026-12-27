"""落雪 Stage post 纯计划与 MLAA 查表迁移。

来源：maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``，
``stage/render/post/{bloom2Plan,bloomPlan,mlaaArea}.test.ts``。
"""

from __future__ import annotations

import math
import struct
from typing import Any

import numpy as np
import pytest

_COMMIT = "c51d089593d211e877a6deaa283f2fc13ae2f739"
_POST = "packages/chunithm-chart-engine/src/stage/render/post"


def _bits(values: Any) -> tuple[int, ...]:
    array = np.asarray(values, dtype=np.float32)
    return tuple(
        value
        for value in struct.unpack(
            f"<{array.size}I",
            array.tobytes(),
        )
    )


def _bloom2() -> dict[str, Any]:
    return {
        "pass": 17,
        "toneMode": 4,
        "blueShift": True,
        "starCount": 4,
        "starRotation": 45,
        "starLength": 1.5,
        "starRetinaRatio": 0.1,
        "starRange": 1,
        "starIntensity": 1,
        "starOffset": 0.1,
        "starShift": (0.0, 0.0, 0.0),
        "bloomRetinaRatio": 0.1,
        "bloomRange": 1.5,
        "bloomLevelRange": 0.25,
        "bloomIntensity": 0.8,
        "bloomOffset": 0.1,
        "bloomShift": (2.0, 0.0, -2.0),
        "toneRetinaRatio": 0.5,
        "toneRetinaSpeed": 0.2,
        "toneMiddleGray": 0.5,
        "shoulderStrength": 0.22,
        "linearStrength": 0.3,
        "linearAngle": 0.1,
        "toeStrength": 0.2,
        "toeNumerator": 0.01,
        "toeDenominator": 0.3,
        "whitePoint": 11.2,
    }


def _bloom() -> dict[str, Any]:
    return {
        "glow": True,
        "range": 0.5,
        "intensity": 2,
        "attenuation": 1,
        "shift": (0.0, 0.0, 0.0),
        "starCount": 4,
        "starRotation": 45,
        "starRange": 1,
        "starIntensity": 1,
        "starLength": 0,
        "starAttenuation": 1.8,
        "starShift": (0.0, 0.0, 0.0),
    }


def test_bloom2_reduces_by_four_until_minimum():
    """来源：bloom2Plan.test.ts，reduces by four..."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_plan import (  # noqa: E501
        bloom2_level_sizes,
    )

    assert [
        (item["width"], item["height"]) for item in bloom2_level_sizes(1920, 1080)
    ] == [(480, 270), (120, 68), (30, 17), (8, 5)]
    assert [
        (item["width"], item["height"]) for item in bloom2_level_sizes(960, 540)
    ] == [(240, 135), (60, 34), (15, 9)]
    assert bloom2_level_sizes(16, 16) == ()


def test_bloom2_chooses_exact_reduction_for_quarter_steps():
    """来源：bloom2Plan.test.ts，chooses exact reduction..."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_plan import (  # noqa: E501
        Bloom2Image,
        build_bloom2_plan,
    )

    plan = build_bloom2_plan(_bloom2(), 1920, 1080)
    assert [step.shader for step in plan.reduction] == [
        "reduce",
        "reduce16",
        "reduce",
        "reduce16",
    ]
    assert plan.reduction[0].inputs == (Bloom2Image("scene"),)
    assert plan.reduction[3].inputs == (Bloom2Image("level", 2),)


def test_bloom2_builds_coarse_to_fine_blurred_levels():
    """来源：bloom2Plan.test.ts，builds bloom levels from coarsest..."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_plan import (  # noqa: E501
        Bloom2Image,
        build_bloom2_plan,
    )

    plan = build_bloom2_plan(_bloom2(), 1920, 1080)
    assert [step.shader for step in plan.bloom] == [
        name for _ in range(4) for name in ("lumExt", "gaussW", "gaussH")
    ] + ["copy"]
    lum = [step for step in plan.bloom if step.shader == "lumExt"]
    assert [step.target.index for step in lum] == [3, 2, 1, 0]
    assert [step.argument[0] for step in lum] == [
        pytest.approx(0.75),
        pytest.approx(0.5),
        pytest.approx(0.25),
        pytest.approx(0.0),
    ]
    assert lum[0].inputs[2] == Bloom2Image("none")
    assert lum[1].inputs == (
        Bloom2Image("level", 2),
        Bloom2Image("tone"),
        Bloom2Image("result", 3),
    )
    assert plan.final.shader == "toneBright"
    assert plan.final.target == "output"
    assert plan.final.inputs == (
        Bloom2Image("scene"),
        Bloom2Image("result", 0),
        Bloom2Image("star", 2),
        Bloom2Image("tone"),
    )


def test_bloom2_packs_shader_parameter_layout():
    """来源：bloom2Plan.test.ts，packs shader parameters..."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_plan import (  # noqa: E501
        lum_ext_params,
        build_bloom2_plan,
    )

    bloom = _bloom2()
    params = lum_ext_params(bloom, 1920)
    assert list(params[:4]) == pytest.approx([1.5, 0.1, 0.8, 0.1])
    assert params[4] == pytest.approx(2 / 1920, abs=1e-8)
    assert params[5] == 0
    assert params[7] == 0.5
    final = build_bloom2_plan(bloom, 1920, 1080).final.params
    assert list(final[2:4]) == pytest.approx([0.5, 0.5])
    assert [round(float(value), 2) for value in final[4:8]] == [
        0.22,
        0.3,
        0.1,
        0.2,
    ]
    assert [round(float(value), 2) for value in final[8:11]] == [
        0.01,
        0.3,
        11.2,
    ]


_ZERO36 = (0,) * 36
_SHIFT_RGB = (
    1065353216,
    1065353216,
    1065353216,
    1065353216,
    3212836864,
    3212836864,
    3212836864,
    3212836864,
    0,
    0,
    0,
    0,
    1199570688,
    1199570688,
    1199570688,
    1199570688,
    0,
    0,
    0,
    1065353216,
    *((0,) * 16),
)
_BLUR_H = (
    1065353216,
    0,
    0,
    0,
    1053573674,
    1053573674,
    1053573674,
    1053573674,
    1048037165,
    1048037165,
    1048037165,
    1048037165,
    1029514658,
    1029514658,
    1029514658,
    1029514658,
    999373066,
    999373066,
    999373066,
    999373066,
    957109447,
    957109447,
    957109447,
    957109447,
    *((0,) * 12),
)
_BLUR_V = (0, 1065353216, *((0,) * 2), *_BLUR_H[4:])
_SHIFT_MAX = (
    1065353216,
    1065353216,
    1065353216,
    1065353216,
    3204448256,
    3204448256,
    3204448256,
    3204448256,
    *((0,) * 4),
    1199570688,
    1199570688,
    1199570688,
    1199570688,
    0,
    0,
    0,
    1065353216,
    *((0,) * 16),
)
_STAR = (
    990414985,
    997374422,
    0,
    0,
    1046672430,
    1046672430,
    1046672430,
    1046672430,
    1044545452,
    1044545452,
    1044545452,
    1044545452,
    1039456088,
    1039456088,
    1039456088,
    1039456088,
    1029856673,
    1029856673,
    1029856673,
    1029856673,
    1016706342,
    1016706342,
    1016706342,
    1016706342,
    999903022,
    999903022,
    999903022,
    999903022,
    979410000,
    979410000,
    979410000,
    979410000,
    *((0,) * 4),
)
_COMBINE = (
    1073741824,
    1065353216,
    *((0,) * 34),
)
_NEG_ZERO = 2147483648


def test_bloom_reproduces_recorded_draw_sequence_fixture():
    """来源：bloomPlan.test.ts，reproduces recorded draw sequence..."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_plan import (  # noqa: E501
        BloomClear,
        build_bloom_plan,
    )

    plan = build_bloom_plan(_bloom(), 1920, 1080)
    expected = (
        ("reduceDeComp", 0, ("scene",), "replace", _ZERO36, (0, 0, 0, 0)),
        ("reduce", 5, (0,), "replace", _ZERO36, (0, 0, 0, 0)),
        ("shiftRgb", 4, (5,), "replace", _SHIFT_RGB, (0, 0, 0, 0)),
        ("blur", 5, (4,), "replace", _BLUR_H, (0, 0, 0, 0)),
        ("blur", 4, (5,), "replace", _BLUR_V, (0, 0, 0, 0)),
        ("shiftMax", 3, (0, 4), "replace", _SHIFT_MAX, (0, 0, 0, 0)),
        ("blur", 2, (3,), "replace", _BLUR_H, (0, 0, 0, 0)),
        ("blur", 3, (2,), "replace", _BLUR_V, (0, 0, 0, 0)),
        ("clear", 1, (), "replace", (), ()),
        ("shiftRgb", 2, (0,), "replace", _SHIFT_RGB, (0, 0, 0, 0)),
        ("starLong", 0, (2,), "replace", _STAR, (0, _NEG_ZERO, 0, 0)),
        ("starShort", 1, (0,), "max", _STAR, (0, _NEG_ZERO, 0, 0)),
        ("starLong", 0, (2,), "replace", _STAR, (0, 0, 0, 0)),
        ("starShort", 1, (0,), "max", _STAR, (0, 0, 0, 0)),
        ("starLong", 0, (2,), "replace", _STAR, (_NEG_ZERO, 0, 0, 0)),
        ("starShort", 1, (0,), "max", _STAR, (_NEG_ZERO, 0, 0, 0)),
        ("starLong", 0, (2,), "replace", _STAR, (_NEG_ZERO, _NEG_ZERO, 0, 0)),
        ("starShort", 1, (0,), "max", _STAR, (_NEG_ZERO, _NEG_ZERO, 0, 0)),
        ("combine", "scene", (1, 3), "add", _COMBINE, (0, 0, 0, 0)),
    )
    assert len(plan) == len(expected)
    for step, want in zip(plan, expected, strict=True):
        if isinstance(step, BloomClear):
            assert ("clear", step.target) == want[:2]
            continue
        assert (
            step.shader,
            step.target,
            step.inputs,
            step.blend,
            _bits(step.params),
            _bits(step.argument),
        ) == want


def test_bloom_sizes_six_targets():
    """来源：bloomPlan.test.ts，sizes the six targets."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_plan import (  # noqa: E501
        bloom_target_sizes,
    )

    assert [
        (item["width"], item["height"]) for item in bloom_target_sizes(1920, 1080)
    ] == [
        (480, 270),
        (480, 270),
        (480, 270),
        (480, 270),
        (120, 67),
        (120, 67),
    ]


def test_bloom_weights_normalised_half_kernel():
    """来源：bloomPlan.test.ts，weights normalised half-kernel."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_plan import (  # noqa: E501
        bloom_weights,
    )

    weights = bloom_weights(1, 5)
    assert weights[0] == pytest.approx(0.3989423, abs=1e-6)
    assert weights[1] == pytest.approx(0.2419707, abs=1e-6)
    assert bloom_weights(0, 3)[0] == pytest.approx(
        1 / (0.01 * math.sqrt(2 * math.pi)),
        abs=1e-3,
    )


def test_bloom_streak_sine_cosine_track_real_functions():
    """来源：bloomPlan.test.ts，streak direction sine/cosine."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_plan import (  # noqa: E501
        bloom_sine,
        bloom_cosine,
    )

    angle = -7.0
    while angle <= 7.0:
        f = np.float32(angle)
        assert abs(bloom_sine(float(f)) - math.sin(float(f))) < 2e-7
        assert abs(bloom_cosine(float(f)) - math.cos(float(f))) < 2e-7
        angle += 0.013


def test_bloom_disabled_glow_clears_and_skips_blur():
    """来源：bloomPlan.test.ts，without glow clears/skips blur."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_plan import (  # noqa: E501
        BloomDraw,
        BloomClear,
        build_bloom_plan,
    )

    plan = build_bloom_plan({**_bloom(), "glow": False}, 1280, 720)
    assert [step.target for step in plan if isinstance(step, BloomClear)] == [4, 3, 1]
    assert not [
        step for step in plan if isinstance(step, BloomDraw) and step.shader == "blur"
    ]
    last = plan[-1]
    assert isinstance(last, BloomDraw)
    assert (last.shader, last.target, last.blend) == (
        "combine",
        "scene",
        "add",
    )


def test_bloom_star_draws_follow_count_and_rotation():
    """来源：bloomPlan.test.ts，star count and rotation."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_plan import (  # noqa: E501
        BloomDraw,
        build_bloom_plan,
    )

    plan = build_bloom_plan(
        {**_bloom(), "starCount": 3, "starLength": 1.5},
        1280,
        720,
    )
    long = [
        step
        for step in plan
        if isinstance(step, BloomDraw) and step.shader == "starLong"
    ]
    assert len(long) == 3
    angles = [math.atan2(step.argument[0], -step.argument[1]) for step in long]
    assert math.hypot(long[0].argument[0], long[0].argument[1]) == pytest.approx(
        1.5,
        abs=1e-5,
    )
    assert ((angles[1] - angles[0] + 2 * math.pi) % (2 * math.pi)) == pytest.approx(
        math.radians(120), abs=1e-4
    )


def _mlaa_texel(area, tile: int, k: int, y: int, x: int) -> tuple[int, int]:
    at = ((math.floor(k / 5) * tile + y) * area.size + (k % 5) * tile + x) * 2
    return area.texels[at], area.texels[at + 1]


def test_mlaa_area_is_5x5_tiles_one_texel_wider():
    """来源：mlaaArea.test.ts，5x5 grid tile size."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_plan import (  # noqa: E501
        MLAA_DISTANCES,
        build_mlaa_area,
    )

    for distance in MLAA_DISTANCES:
        area = build_mlaa_area(distance)
        assert area.size == (distance + 1) * 5
        assert len(area.texels) == area.size * area.size * 2


def test_mlaa_area_empty_tiles_and_half_limit():
    """来源：mlaaArea.test.ts，empty tiles/max half."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_plan import (  # noqa: E501
        build_mlaa_area,
    )

    distance = 33
    tile = distance + 1
    area = build_mlaa_area(distance)
    for k in (0, 2, 4, 7, 10, 11, 12, 13, 14, 17, 20, 22, 24):
        for y in range(tile):
            for x in range(tile):
                assert _mlaa_texel(area, tile, k, y, x) == (0, 0)
    assert max(area.texels) <= 127


def test_mlaa_area_first_row_closed_form():
    """来源：mlaaArea.test.ts，first-row closed form."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_plan import (  # noqa: E501
        build_mlaa_area,
    )

    tile = 34
    area = build_mlaa_area(33)
    assert _mlaa_texel(area, tile, 5, 0, 0) == (0, 32)
    for j in range(1, tile):
        value = np.float32(np.float32(0.5 * j) / (j + 1))
        expected = math.trunc(float(np.float32(float(value) * 255.0 + 0.5)))
        assert _mlaa_texel(area, tile, 5, 0, j)[1] == expected
    assert _mlaa_texel(area, tile, 15, 0, 3) == (96, 0)


def test_mlaa_area_is_transpose_sum_of_triangle():
    """来源：mlaaArea.test.ts，transpose-sum tile identity."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_plan import (  # noqa: E501
        build_mlaa_area,
    )

    tile = 10
    area = build_mlaa_area(9)
    for y in range(tile):
        for x in range(tile):
            _, a = _mlaa_texel(area, tile, 6, y, x)
            _, b = _mlaa_texel(area, tile, 5, y, x)
            _, c = _mlaa_texel(area, tile, 5, x, y)
            assert a <= b + c + 1
            assert a >= b + c - 1


def test_mlaa_area_avoids_reciprocal_rounding_boundaries():
    """来源：mlaaArea.test.ts，rounding-boundary margin."""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_plan import (  # noqa: E501
        MLAA_DISTANCES,
    )

    def near(value: float) -> bool:
        scaled = value * 255.0 + 0.5
        fraction = scaled - math.floor(scaled)
        return fraction < 2e-4 or fraction > 1.0 - 2e-4

    def f32(value: float) -> float:
        return float(np.float32(value))

    for distance in MLAA_DISTANCES:
        tile = distance + 1
        for i in range(tile):
            assert not near(f32(0.125 / (2 * i + 1)))
            for j in range(i + 1, tile):
                if i == 0:
                    value = f32(f32(f32(f32(j - 1) * 0.25) / (j + 1)) + 0.25)
                else:
                    value = f32(f32(f32(2 * (j - i)) * 0.25) * f32(1.0 / (j + i + 1)))
                assert not near(value)
