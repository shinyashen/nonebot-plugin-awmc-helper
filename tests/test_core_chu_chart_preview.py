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


def test_parse_lxchu_header_and_body():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_header,
    )

    text = """\
&format=lxchu/1.13
&id=2862
&title=スパイダーダンス
&artist=Toby Fox「UNDERTALE」
&stage=11
&lv_0=2
&chart_0=
bpm 0 115
&lv_3=15
&base_3=15.0
&chart_3=
bpm 0 115
beat 0 4/4
tap 384 8-15 ex up
hold 768..960 0-7
  air up
"""
    header = parse_lxchu_header(text)
    assert header.format_version == "1.13"
    assert header.song_id == 2862
    assert header.title == "スパイダーダンス"
    assert header.stage == 11
    assert [chart.difficulty for chart in header.charts] == [
        ChuDifficulty.BASIC,
        ChuDifficulty.MASTER,
    ]
    assert header.charts[1].display_name == "MASTER 15"

    document = parse_lxchu(text, ChuDifficulty.MASTER)
    assert document.difficulty is ChuDifficulty.MASTER
    assert [line.name for line in document.lines] == [
        "bpm",
        "beat",
        "tap",
        "hold",
        "air",
    ]
    assert document.lines[-1].indent == 2


def test_parse_lxchu_accepts_we_header_without_level():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuChartInfo,
        parse_lxchu_header,
    )

    header = parse_lxchu_header(
        """\
&format=lxchu/1
&id=8000
&we_origin=1086
&we_kanji=止
&we_star=3
&chart_5=
bpm 0 150
"""
    )
    assert header.value("we_origin") == "1086"
    assert header.value("we_star") == "3"
    assert header.charts == (
        LxchuChartInfo(
            difficulty=ChuDifficulty.WORLDS_END,
            level="止",
            display_name="WORLD'S END 止",
        ),
    )


def test_parse_lxchu_keeps_tutorial_and_combo_tempo_from_selected_body():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )

    text = """\
&format=lxchu/1
&chart_2=
bpm 0 120
&tutorial_2=1
&combo_bpm_2=1200
&chart_3=
bpm 0 240
"""
    document = parse_lxchu(text, ChuDifficulty.EXPERT)
    assert document.tutorial is True
    assert document.combo_bpm == pytest.approx(1200.0)
    assert parse_lxchu_score(document).document.combo_bpm == pytest.approx(1200.0)
    other = parse_lxchu(text, ChuDifficulty.MASTER)
    assert other.tutorial is False
    assert other.combo_bpm is None


def test_parse_lxchu_ignores_keyed_fields_of_unselected_difficulties():
    """上游 ``selectChart`` 只校验请求难度，未选难度的坏字段与正文须忽略。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu import (
        is_lxchu,
        parse_lxchu_bytes,
    )

    text = """\
&format=lxchu/1
&tutorial_3=not-a-flag
&combo_bpm_3=not-a-tempo
&chart_3=
nonsense
&chart_2=
bpm 0 120
tap 0 1-4
"""
    document = parse_lxchu(text, ChuDifficulty.EXPERT)
    assert document.tutorial is False
    assert document.combo_bpm is None
    assert [line.name for line in document.lines] == ["bpm", "tap"]
    assert len(parse_lxchu_score(document).notes) == 1

    with pytest.raises(ValueError, match="tutorial"):
        parse_lxchu(text, ChuDifficulty.MASTER)
    assert is_lxchu(text.encode())
    assert not is_lxchu(b"BPM\t0\t0\t120")
    assert parse_lxchu_bytes(text.encode(), ChuDifficulty.EXPERT).lines
    with pytest.raises(ValueError, match="UTF-8"):
        parse_lxchu_bytes(b"\xff\xfe", ChuDifficulty.EXPERT)


def test_lxchu_rejects_header_text_before_first_chart_marker():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuFormatError,
        parse_lxchu_header,
    )

    with pytest.raises(LxchuFormatError, match="line 2"):
        parse_lxchu_header("&format=lxchu/1\nstray\n&chart_3=\nbpm 0 120\n")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "为空"),
        ("&format=lxchu/2\n", "首行"),
        ("&format=lxchu/1\n&chart_3=x\n", "下一行"),
        ("&format=lxchu/1\n&chart_3=\n&chart_3=\n", "重复"),
    ],
)
def test_parse_lxchu_rejects_invalid_headers(text, message):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuFormatError,
        parse_lxchu_header,
    )

    with pytest.raises(LxchuFormatError, match=message):
        parse_lxchu_header(text)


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
