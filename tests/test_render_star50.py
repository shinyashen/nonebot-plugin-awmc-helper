"""star50 渲染测试：段位牌头部（含星档/PLUS 角标/右对齐数字）、6★/7★ 合成
图标、帮助图。断言以渲染可执行 + PNG 头 + 合成图几何为主，视觉细节靠本地
人工预览（与牌子/分数线渲染同口径）。"""

import pytest
from mocks import requires_assets
from maimai_py import RateType, SongType, LevelIndex, ScoreExtend


def _row(song_id=1, *, dx=2900, dx_max=3000, const=13.5, dx_star=None):
    from nonebot_plugin_awmc_helper.core.star_rate import stars_of

    return ScoreExtend(
        id=song_id,
        level="13+",
        level_index=LevelIndex.MASTER,
        achievements=100.0,
        fc=None,
        fs=None,
        dx_score=dx,
        dx_rating=None,
        play_count=None,
        play_time=None,
        rate=RateType.SSSP,
        type=SongType.DX,
        title="t",
        level_value=const,
        level_dx_score=dx_max,
        dx_star=dx_star if dx_star is not None else stars_of(dx, dx_max) or None,
        version=25500,
    )


@requires_assets
def test_dx_star67_icon_geometry():
    """6★/7★ 合成图：槽位尺寸、非空、数字与✦取金黄系（1★ 形状 5★ 色）。"""
    from nonebot_plugin_awmc_helper.core.render.star_rate import dx_star67_icon

    for star in (6, 7):
        sp = dx_star67_icon(star, "prism_plus")
        assert sp is not None
        assert sp.size == (47, 26)
        opaque = [
            (x, y) for x in range(47) for y in range(26) if sp.getpixel((x, y))[3] > 200
        ]
        assert opaque, f"☆{star} 合成图全透明"
        # 数字本体（左半）取金黄系：r、g 显著高于 b（字形内首个不透明像素）
        digit_px = [sp.getpixel((x, y)) for x, y in opaque if x < 20]
        assert digit_px, f"☆{star} 左半无数字笔迹"
        r, g, b, _ = digit_px[len(digit_px) // 2]
        assert r > b
        assert g > b


@requires_assets
def test_dx_star67_icon_official_path_untouched():
    """1-5★ 走官方素材：合成函数不接管官方档（assets.dx_star_icon 未动）。"""
    from nonebot_plugin_awmc_helper.core.render.assets import assets

    icon = assets.dx_star_icon(5, "prism_plus")
    assert icon is not None
    assert icon.size == (60, 36)  # 官方原尺寸（调用侧再缩）
    assert assets.dx_star_icon(6, "prism_plus") is None  # 官方无 6★ 素材 → None


@requires_assets
@pytest.mark.asyncio
async def test_star50_card_render_silver():
    """银牌档（<7.0，无星位牌）与金牌档（≥8.0 带星位+PLUS 角标）渲染可执行。"""
    from nonebot_plugin_awmc_helper.core import star_rate

    rows_low = [_row(i, dx=2900, dx_max=3000) for i in range(55)]  # 全 ☆4.8 → cap5 <7.0
    png = await star_rate.star50_card(
        rows_low, 5, player_name="预览", qqid=None, service=None, theme="prism_plus"
    )
    assert png[:8] == b"\x89PNG\r\n\x1a\n"

    rows_high = [
        _row(i, dx=3000, dx_max=3000, const=15.0) for i in range(55)
    ]  # 满 ☆7 → cap5 顶格
    png = await star_rate.star50_card(
        rows_high, 5, player_name="预览", qqid=None, service=None, theme="prism_plus"
    )
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


@requires_assets
def test_star50_help_render():
    """帮助说明图（prism_plus 主题）渲染可执行。"""
    from nonebot_plugin_awmc_helper.core.render.star_rate import star50_help

    png = star50_help("prism_plus")
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
