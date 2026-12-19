"""中二 HUD pack 像素与动态布局契约。"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).parents[1]
SCRATCH = ROOT / "local/scratch/chu_chart_video_poc"
HUD_PACK = SCRATCH / "cache_packs/chunithm-hud.bin"
JACKET = (
    SCRATCH
    / "service-cache"
    / "82508c13202717aa17885d2011d4ea6ab5b847ae71e263bfa46fa949b6eb95b6.png"
)
GOLDEN = SCRATCH / "ref/golden_2862/2862_master_t20_1080p.png"


def _hud_overlay():
    if any(not path.exists() for path in (HUD_PACK, JACKET, GOLDEN)):
        pytest.skip("缺少本地 HUD pack 或 golden")
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        HudOverlay,
        HudChartInfo,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )

    return HudOverlay(
        read_pack(HUD_PACK.read_bytes()),
        HudChartInfo(
            "スパイダーダンス",
            "Toby Fox「UNDERTALE」",
            "MASTER",
            "14",
            28,
            mirror=False,
        ),
        jacket=JACKET.read_bytes(),
        width=1920,
        height=1080,
    )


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


def test_hud_packed_player_texture_and_peak_parity():
    hud = _hud_overlay()
    assert hud._choices["mirror"] == "false"
    packed = hud._textures[16]
    assert packed is not None
    assert packed.pixels.shape == (58, 226, 4)
    alpha = packed.pixels[..., 3]
    assert int((alpha > 0).sum()) > 2_000
    # packed raster 是透明底上的玩家名，不能再被手写游客卡覆盖。
    assert int(alpha.max()) == 255
    assert any(len(layout.glyphs) > 0 for layout in hud._text_layouts.values())

    actual = hud.render(
        score=171763,
        combo=217,
        counts=(217, 0, 0, 0),
        gauge=2050,
        text_seconds=18,
    ).crop((0, 0, 1920, 180))
    background = Image.new("RGBA", actual.size, (0, 0, 0, 255))
    background.alpha_composite(actual)
    expected = Image.open(GOLDEN).convert("RGB").crop((0, 0, 1920, 180))
    delta = np.abs(
        np.asarray(background.convert("RGB"), dtype="f4")
        - np.asarray(expected, dtype="f4")
    )
    assert float(delta.mean()) < 3.0
    assert float(np.sqrt((delta * delta).mean())) < 25.0
    empty = hud.render(score=0, combo=0, counts=(0, 0, 0, 0), gauge=0)
    cleared = hud.render(
        score=1010000,
        combo=1276,
        counts=(1276, 0, 0, 0),
        gauge=12000,
    )
    assert not np.array_equal(np.asarray(empty), np.asarray(cleared))


def test_hud_material_secondary_texture_contract():
    hud = _hud_overlay()
    material = hud._materials[12]
    assert material.texture == 0
    assert material.nearest
    assert material.secondary_texture == 0
    assert material.secondary_blend_mode == 12
    assert material.secondary_nearest


def test_hud_720p_mapping_is_close_to_scaled_golden():
    if any(not path.exists() for path in (HUD_PACK, JACKET, GOLDEN)):
        pytest.skip("缺少本地 HUD pack 或 golden")
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        HudOverlay,
        HudChartInfo,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )

    hud = HudOverlay(
        read_pack(HUD_PACK.read_bytes()),
        HudChartInfo(
            "スパイダーダンス",
            "Toby Fox「UNDERTALE」",
            "MASTER",
            "14",
            28,
        ),
        jacket=JACKET.read_bytes(),
        width=1280,
        height=720,
    )
    actual = hud.render(
        score=171763,
        combo=217,
        counts=(217, 0, 0, 0),
        gauge=2050,
        text_seconds=18,
    ).crop((0, 0, 1280, 120))
    background = Image.new("RGBA", actual.size, (0, 0, 0, 255))
    background.alpha_composite(actual)
    expected = (
        Image.open(GOLDEN)
        .convert("RGB")
        .crop((0, 0, 1920, 180))
        .resize((1280, 120), Image.Resampling.LANCZOS)
    )
    delta = np.abs(
        np.asarray(background.convert("RGB"), dtype="f4")
        - np.asarray(expected, dtype="f4")
    )
    assert float(delta.mean()) < 7.0


def test_hud_registered_title_scrolls_after_one_second():
    if any(not path.exists() for path in (HUD_PACK, JACKET)):
        pytest.skip("缺少本地 HUD pack")
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        HudOverlay,
        HudChartInfo,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )

    title = "長いタイトル" * 8
    hud = HudOverlay(
        read_pack(HUD_PACK.read_bytes()),
        HudChartInfo(title, "Toby Fox「UNDERTALE」", "MASTER", "14", 28),
        jacket=JACKET.read_bytes(),
        width=1920,
        height=1080,
    )
    title_layout = next(
        layout for slot_index, layout in hud._text_layouts.items() if slot_index == 17
    )
    assert title_layout.scroll_period is not None
    first = np.asarray(hud.render(score=0, combo=0, gauge=0, text_seconds=1))
    later = np.asarray(hud.render(score=0, combo=0, gauge=0, text_seconds=3))
    assert not np.array_equal(first, later)


def test_hud_worlds_end_level_and_tag_variants():
    if not HUD_PACK.exists():
        pytest.skip("缺少本地 HUD pack")
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        HudOverlay,
        HudChartInfo,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )

    hud = HudOverlay(
        read_pack(HUD_PACK.read_bytes()),
        HudChartInfo(
            "WE SAMPLE",
            "artist",
            "WORLD'S END",
            "止",
            ex_type=2,
            star_dif_type=3,
            worlds_end_tag="止",
        ),
        width=1920,
        height=1080,
    )
    assert hud._level_mode == "worlds-end:3"
    assert any(layout.glyphs for layout in hud._text_layouts.values())
