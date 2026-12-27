"""落雪 HUD bitmap font 文本布局与 registered 滚动周期测试。"""

from __future__ import annotations


def _font(advance: int = 12):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_text_layout import (  # noqa: E501
        HUD_NO_PAGE,
        HudFont,
    )

    return HudFont(
        pixel_size=16,
        ascent=12,
        descent=4,
        pages=((64, 64), (64, 64)),
        codepoints=(32, 65, 66, 0x3000),
        origin_x=(0, 0, 0, 0),
        origin_y=(0, 0, 0, 0),
        advance=(4, advance, advance, 16),
        source_x=(0, 2, 56, 0),
        source_y=(0, 2, 2, 0),
        source_w=(0, 8, 8, 0),
        source_h=(0, 8, 8, 0),
        page=(HUD_NO_PAGE, 0, 1, HUD_NO_PAGE),
    )


def _profile(width: float = 100):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_text_layout import (  # noqa: E501
        HudTextProfile,
    )

    return HudTextProfile(
        flags=32,
        width=width,
        height=16,
        pivot_x=0,
        pivot_y=0,
        scale_x=1,
        scale_y=1,
    )


def test_hud_text_layout_batches_disjoint_glyphs_across_page_changes():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_text_layout import (  # noqa: E501
        layout_hud_tag_line,
        layout_hud_text_line,
    )

    result = layout_hud_text_line(_profile(), _font(), "AB A", True)
    assert result.status == "ready"
    assert [glyph.page for glyph in result.glyphs] == [1, 0, 0]
    assert [float(glyph.vertices[1, 0]) for glyph in result.glyphs] == [
        11.0,
        -1.0,
        27.0,
    ]
    assert layout_hud_tag_line(_profile(), _font(), "ABA", 12).status == "ready"


def test_hud_text_layout_keeps_fitted_pages_and_builds_registered_scroll_period():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_text_layout import (  # noqa: E501
        layout_hud_tag_line,
        layout_hud_text_line,
    )

    text = layout_hud_text_line(_profile(), _font(4), "ABA", True)
    assert text.status == "ready"
    assert [glyph.page for glyph in text.glyphs] == [1, 0, 0]
    assert [float(glyph.vertices[1, 0]) for glyph in text.glyphs] == [
        3.0,
        -1.0,
        7.0,
    ]
    tag = layout_hud_tag_line(_profile(), _font(4), "ABA", 4)
    assert tag.status == "ready"
    assert [glyph.page for glyph in tag.glyphs] == [1, 0, 0]
    fitted = layout_hud_text_line(_profile(), _font(4), "ABA", False)
    assert fitted.status == "ready"
    assert [glyph.page for glyph in fitted.glyphs] == [0, 1, 0]
    narrow = layout_hud_text_line(_profile(15), _font(4), "ABA", True)
    assert narrow.status == "ready"
    assert narrow.registered is True
    assert narrow.scroll_period == 76
    missing = layout_hud_text_line(_profile(), _font(), "C", True)
    assert missing.status == "unsupported"
    assert missing.reason == "missing glyph U+43"
