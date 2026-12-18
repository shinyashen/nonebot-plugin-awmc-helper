"""中二静态谱面预览纯库测试：参数解析、选谱和查询候选。"""

import pytest
import chu_fixtures


def test_parse_static_chart_query():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_static_chart_query,
    )

    assert parse_static_chart_query("红+曲名") == (
        ChuDifficulty.EXPERT,
        "曲名",
    )
    assert parse_static_chart_query("WE+8244") == (
        ChuDifficulty.WORLDS_END,
        "8244",
    )
    assert parse_static_chart_query("WE+3") == (
        ChuDifficulty.WORLDS_END,
        "3",
    )
    assert parse_static_chart_query("黑+3") == (
        ChuDifficulty.ULTIMA,
        "3",
    )
    assert parse_static_chart_query("绿+3") == (
        ChuDifficulty.BASIC,
        "3",
    )
    assert parse_static_chart_query("黄+3") == (
        ChuDifficulty.ADVANCED,
        "3",
    )
    assert parse_static_chart_query("黑 曲名") == (
        ChuDifficulty.ULTIMA,
        "曲名",
    )
    assert parse_static_chart_query("曲名") == (ChuDifficulty.MASTER, "曲名")
    # 未命中的前缀不剥离（避免误伤真实含 + 的标题）。
    assert parse_static_chart_query("FUTURE+曲名") == (
        ChuDifficulty.MASTER,
        "FUTURE+曲名",
    )
    with pytest.raises(ValueError, match="用法"):
        parse_static_chart_query("紫+  ")


@pytest.mark.asyncio
async def test_preview_candidates_and_we_lookup(tmp_path):
    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    await store.save_chu_aliases(
        "lxns",
        {
            item["song_id"]: item["aliases"]
            for item in chu_fixtures.make_chu_lxns_aliases()["aliases"]
        },
    )
    await chu_song_service.inject(chu_fixtures.make_chu_catalog())
    try:
        hit = await chu_song_service.resolve_id(3)
        assert hit is not None
        c = await chu_song_service.preview_candidates("3")
        assert [row.id for row, _jp in c] == [3]
        c = await chu_song_service.preview_candidates("bbkkbkk")
        assert [row.id for row, _jp in c] == [3]
        c = await chu_song_service.preview_candidates("Aoharu")
        assert [row.id for row, _jp in c] == [2816]
        assert await chu_song_service.preview_candidates("不存在的曲名zzz") == []

        we = await chu_song_service.find_we_chart(8020)
        assert we is not None
        row, chart, jp = we
        assert row.id == 3
        assert chart.is_we
        assert chart.we_id == 8020
        assert jp is False
        assert await chu_song_service.find_we_chart(999999) is None
    finally:
        chu_song_service._catalog = None
        chu_song_service._fingerprint = None
        chu_song_service._alias_index = {}
        chu_song_service._ready.clear()
        store.set_db_file(None)
