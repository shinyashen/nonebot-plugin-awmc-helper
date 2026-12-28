"""中二 HUD pack 像素与动态布局契约。"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]


def test_hud_number_layout_preserves_digit_width_and_spacing():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        _layout_hud_digits,
    )

    profile = {
        "referenceCount": 11,
        "flags": 0,
        "layoutFlags": 20,
        "width": 88,
        "pivotX": 44,
        "pivotY": 16,
        "digitWidth": 24,
        "digitHeight": 32,
        "punctuationWidth": 18,
        "punctuationHeight": 32,
        "commaOffsetY": -2,
        "groupSize": 3,
        "digits": 7,
        "spacing": -4,
        "commaReference": 10,
    }
    run = _layout_hud_digits(profile, 217)
    assert run.references == (7, 1, 2)
    assert run.measured_width == 64
    assert [int(vertex[0, 0]) for vertex in run.vertices] == [8, -12, -32]
    assert all(int(vertex[2, 0] - vertex[0, 0]) == 24 for vertex in run.vertices)


def test_hud_gauge_projection_matches_normal_play_rules():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        _resolve_hud_gauge,
    )

    empty = _resolve_hud_gauge(0, 12000)
    assert empty.stock_count == 0
    assert empty.animation_frame == 0
    assert not empty.clear
    partial = _resolve_hud_gauge(2050, 12000)
    assert partial.stock_count == 0
    assert partial.animation_frame == pytest.approx(170.83333, abs=1e-4)
    full = _resolve_hud_gauge(12000, 12000)
    assert full.stock_count == 1
    assert full.animation_frame == 1000
    assert full.clear
    with pytest.raises(ValueError, match="gauge"):
        _resolve_hud_gauge(math.nan, 12000)


def test_hud_luminance_alpha_uses_red_and_alpha_channels():
    """RG8 luminance-alpha 在 CPU 路径按 shader ``rrrg`` 展开。"""
    import numpy as np

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        HudOverlay,
        _sample_texture,
    )

    overlay = object.__new__(HudOverlay)
    overlay._scene = bytes((10, 99, 88, 200))
    overlay._texture_files = {}
    overlay._meta = {
        "textures": [
            {
                "id": "font",
                "width": 1,
                "height": 1,
                "channels": "luminance-alpha",
                "source": {
                    "kind": "packed",
                    "offset": 0,
                    "length": 4,
                },
            }
        ]
    }
    texture = overlay._decode_textures(None)[0]
    assert texture is not None
    assert texture.pixels.tolist() == [[[10, 10, 10, 200]]]
    sampled = _sample_texture(
        texture,
        np.array([0.5], dtype="f4"),
        np.array([0.5], dtype="f4"),
        nearest=True,
        wrap_u=False,
        wrap_v=False,
    )
    np.testing.assert_allclose(
        sampled,
        [[10 / 255, 10 / 255, 10 / 255, 200 / 255]],
    )


def test_hud_material_decodes_min_and_mag_filters_independently():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        HudOverlay,
    )

    overlay = object.__new__(HudOverlay)
    overlay._meta = {
        "materials": [
            {
                "texture": 0,
                "blend": 0,
                "sampling": {
                    "minFilter": "nearest",
                    "magFilter": "linear",
                    "wrapS": "repeat",
                    "wrapT": "clamp",
                },
                "secondary": {
                    "texture": 1,
                    "blendMode": 12,
                    "sampling": {
                        "minFilter": "linear",
                        "magFilter": "nearest",
                        "wrapS": "clamp",
                        "wrapT": "repeat",
                    },
                },
            }
        ]
    }

    material = overlay._decode_materials()[0]
    assert material.min_nearest
    assert not material.mag_nearest
    assert material.secondary_min_nearest is False
    assert material.secondary_mag_nearest is True
    assert material.wrap_u
    assert not material.wrap_v
    assert not material.secondary_wrap_u
    assert material.secondary_wrap_v


@pytest.mark.parametrize(
    ("min_nearest", "mag_nearest", "footprint", "expected"),
    [
        (True, False, 2.0, 200 / 255),
        (True, False, 1.0, 100 / 255),
        (False, True, 2.0, 100 / 255),
        (False, True, 1.0, 200 / 255),
    ],
)
def test_hud_sampler_selects_min_and_mag_filters_from_footprint(
    min_nearest,
    mag_nearest,
    footprint,
    expected,
):
    import numpy as np

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        _HudTexture,
        _sample_texture,
    )

    texture = _HudTexture(
        np.array(
            [
                [
                    [0, 0, 0, 255],
                    [200, 0, 0, 255],
                ]
            ],
            dtype="u1",
        )
    )
    sampled = _sample_texture(
        texture,
        np.array([0.5], dtype="f4"),
        np.array([0.5], dtype="f4"),
        min_nearest=min_nearest,
        mag_nearest=mag_nearest,
        footprint=np.array([footprint], dtype="f4"),
        wrap_u=False,
        wrap_v=False,
    )
    assert float(sampled[0, 0]) == pytest.approx(expected)


def test_hud_file_texture_uses_prefetched_bytes():
    import io

    import numpy as np
    from PIL import Image

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        _load_texture_image,
    )

    buffer = io.BytesIO()
    Image.new("RGBA", (2, 1), (12, 34, 56, 78)).save(buffer, format="PNG")
    raw = buffer.getvalue()
    texture = _load_texture_image(
        {"kind": "file", "url": "textures/panel.png"},
        b"",
        {"textures/panel.png": raw},
        width=2,
        height=1,
        owner="panel",
    )
    np.testing.assert_array_equal(
        texture.pixels,
        [[[12, 34, 56, 78], [12, 34, 56, 78]]],
    )
    with pytest.raises(ValueError, match="发布文件未加载"):
        _load_texture_image(
            {"kind": "file", "url": "textures/missing.png"},
            b"",
            {},
            width=2,
            height=1,
            owner="missing",
        )


@pytest.mark.parametrize("blend", [3, 4])
def test_hud_triangle_uses_four_sample_multisample_coverage(blend):
    import numpy as np
    from PIL import Image

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        _Material,
        _draw_hud_triangle,
    )

    target = Image.new("RGBA", (1, 1))
    positions = np.array([[0.0, 0.0], [0.5, 0.0], [0.5, 1.0]], dtype="f4")
    uvs = np.zeros((3, 2), dtype="f4")
    colors = np.full((3, 4), 255, dtype="f4")
    adds = np.zeros((3, 4), dtype="f4")
    material = _Material(
        texture=-1,
        blend=blend,
        min_nearest=False,
        mag_nearest=False,
        wrap_u=False,
        wrap_v=False,
    )

    _draw_hud_triangle(
        target,
        positions,
        uvs,
        uvs,
        colors,
        adds,
        0,
        [material],
        (None,),
    )

    pixel = np.asarray(target, dtype="f4") / 255.0
    np.testing.assert_allclose(
        pixel,
        [[[0.25, 0.25, 0.25, 0.25]]],
        atol=1.0 / 255,
    )


def test_hud_quad_union_coverage_has_no_diagonal_seam():
    import numpy as np
    from PIL import Image

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        _Material,
        _draw_hud_quad,
    )

    target = Image.new("RGBA", (10, 10))
    positions = np.array(
        [[0.0, 0.0], [10.0, 0.0], [0.0, 10.0], [10.0, 10.0]],
        dtype="f4",
    )
    # 一对三角形共享从左下到右上的对角线；GPU MSAA 在 resolve 前按采样点
    # 合并覆盖，不能把两条三角形各自以整像素 alpha 连续混合两次。
    quad = np.asarray((0, 1, 2, 2, 1, 3))
    positions = positions[quad]
    uvs = np.zeros((6, 2), dtype="f4")
    colors = np.full((6, 4), 255, dtype="f4")
    adds = np.zeros((6, 4), dtype="f4")
    material = _Material(
        texture=-1,
        blend=3,
        min_nearest=False,
        mag_nearest=False,
        wrap_u=False,
        wrap_v=False,
    )

    _draw_hud_quad(
        target,
        positions,
        uvs,
        uvs,
        colors,
        adds,
        0,
        [material],
        (None,),
    )

    np.testing.assert_array_equal(
        np.asarray(target),
        np.full((10, 10, 4), 255, dtype=np.uint8),
    )


def test_hud_premultiplied_composite_preserves_additive_rgb():
    import numpy as np
    from PIL import Image

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        composite_hud_over,
    )

    background = np.array([[[100, 50, 0]]], dtype="u1")
    hud = Image.new("RGBA", (1, 1), (128, 128, 0, 128))
    np.testing.assert_array_equal(
        composite_hud_over(background, hud),
        [[[178, 153, 0]]],
    )


def test_production_renderer_uses_gl_hud_draw_and_composite():
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        ChunithmGlRenderer,
    )

    calls: list[str] = []

    class _Hud:
        def assemble_geometry(self, **_kwargs):
            calls.append("assemble")
            return "geometry"

    class _HudRenderer:
        def draw(self, geometry, revision):
            calls.append(f"draw:{geometry}:{revision}")

        def composite(self):
            calls.append("composite")

    renderer = object.__new__(ChunithmGlRenderer)
    renderer._hud = _Hud()
    renderer._hud_renderer = _HudRenderer()
    renderer._approximate_effects = False
    renderer._hud_revision = 0
    renderer._hud_score = 171763
    renderer._hud_combo = 217
    renderer.width = 2
    renderer.height = 2
    renderer.fbo = SimpleNamespace(use=lambda: calls.append("fbo"))
    renderer.ctx = SimpleNamespace(viewport=None)
    renderer._device_state = SimpleNamespace(
        invalidate=lambda: calls.append("invalidate"),
    )

    snapshot = SimpleNamespace(
        hud=SimpleNamespace(counts=(217, 0, 0, 0), gauge=2050.0),
    )
    assert renderer._draw_gpu_hud(snapshot, 20.0) is True

    assert calls == [
        "assemble",
        "draw:geometry:1",
        "fbo",
        "composite",
        "invalidate",
    ]
    renderer._approximate_effects = True
    calls.clear()
    assert renderer._draw_gpu_hud(snapshot, 20.0) is False
    assert calls == []
