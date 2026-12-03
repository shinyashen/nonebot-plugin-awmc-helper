"""中二 mint 渲染冒烟：真实快照 ChuSongData → adapt → 详情/列表出图（素材包依赖）。"""

from pathlib import Path

import pytest
from mocks import requires_assets


@pytest.fixture
def chu_assets_ready():
    """素材包 static/chu 就位断言（渲染冒烟前置）。"""
    from nonebot_plugin_awmc_helper.config import plugin_config

    root = Path(plugin_config.awmc_static_path) / "chu"
    assert (root / "mint" / "chart_info.png").exists(), "mint 主题包未落位"
    assert (root / "font" / "FOT-RodinNTLGPro-B.otf").exists()
    assert (
        root / "version" / "19_verse.png".replace("19_verse.png", "19.png")
    ).exists()
    return root


@requires_assets
@pytest.mark.asyncio
async def test_chu_chart_info_smoke(chu_assets_ready, tmp_path):
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core.render.chu import adapt
    from nonebot_plugin_awmc_helper.core.render.chu import assets as chu_assets
    from nonebot_plugin_awmc_helper.core.games.chunithm.fusion import ChuSongData
    from nonebot_plugin_awmc_helper.core.render.chu.chart_info import render_chart_info

    catalog = chu_fixtures.make_chu_catalog()
    row = catalog[3]  # B.B.K.K.B.K.K.（五难度 + WE 宿主）
    assert isinstance(row, ChuSongData)
    jacket = chu_assets.jacket_image(row.id, theme="mint")  # 无缓存 → 占位图
    logo = chu_assets.version_logo_image(row)
    d = adapt.detail_dict(row, jacket, logo)
    assert d["diffs"][3]["has_chart"]
    im = render_chart_info(d)
    out = tmp_path / "chu_chart_info.png"
    im.convert("RGB").save(out)
    data = out.read_bytes()
    assert data[:4] == b"\x89PNG"
    assert len(data) > 100_000


@requires_assets
@pytest.mark.asyncio
async def test_chu_song_list_smoke(chu_assets_ready, tmp_path):
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core.render.chu import adapt
    from nonebot_plugin_awmc_helper.core.render.chu import assets as chu_assets
    from nonebot_plugin_awmc_helper.core.render.chu.song_list import draw_song_list

    catalog = chu_fixtures.make_chu_catalog()
    rows = sorted(catalog.values(), key=lambda r: r.id)[:10]
    dicts = [
        adapt.list_dict(
            r,
            chu_assets.jacket_image(r.id, theme="mint"),
            chu_assets.version_logo_image(r),
        )
        for r in rows
    ]
    im = draw_song_list(dicts, 1)
    out = tmp_path / "chu_song_list.png"
    im.convert("RGB").save(out)
    data = out.read_bytes()
    assert data[:4] == b"\x89PNG"
    assert len(data) > 100_000
