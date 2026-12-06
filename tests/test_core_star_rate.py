"""star_rate 纯函数单测：☆分档/小数部/三档 rate（上游 README 数值表钉住）/
段位与星档边界/top50 聚合与跳过规则。

数值基准：dxscore-tools README 单曲 rate 表（13.8/15.0 × ☆6.0/6.4/6.9/7.0），
与上游实现逐值对齐（本地克隆 local/repos/dxscore-tools）。导入放函数内：
顶层 import 会在 nonebug 初始化前触发插件包加载（见 conftest）。
"""

import pytest
from maimai_py import RateType, SongType, LevelIndex, ScoreExtend


def _row(song_id=1, *, dx=2900, dx_max=3000, const=13.5, st=SongType.DX):
    """star50 计算用的最小成绩行（字段口径同 maimai_py _get_extended）。"""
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
        type=st,
        title="t",
        level_value=const,
        level_dx_score=dx_max,
        dx_star=None,
        version=25500,
    )


# ---- ☆ 分档（0-7 刻度；1-5 档与官方游戏口径同阈值） ----


def test_stars_of_bands():
    from nonebot_plugin_awmc_helper.core.star_rate import stars_of

    assert stars_of(8499, 10000) == 0  # <85% 不参与计算
    for pct, star in ((85, 1), (90, 2), (93, 3), (95, 4), (97, 5), (99, 6)):
        assert stars_of(pct, 100) == star
    assert stars_of(100, 100) == 7


def test_tenths_of_band_progress():
    from nonebot_plugin_awmc_helper.core.star_rate import tenths_of

    # ☆6 区间（99-100%）内 99.48% → ☆6.4（上游 README 同例）
    assert tenths_of(9948, 10000) == 64
    assert tenths_of(9990, 10000) == 69  # 向下取整：99.9% 仍是 6.9
    assert tenths_of(10000, 10000) == 70  # 最高档无上邻阈值
    assert tenths_of(8000, 10000) == 0  # <85% 记 0


# ---- 单曲 rate（上游 README 数值表钉住） ----


@pytest.mark.parametrize(
    ("const", "tenths", "cap", "expected"),
    [
        (13.8, 60, 7, 11.4264),
        (13.8, 64, 7, 11.80728),
        (13.8, 69, 7, 12.28338),
        (13.8, 70, 7, 13.4308),
        (15.0, 60, 7, 13.5),
        (15.0, 64, 7, 13.95),
        (15.0, 69, 7, 14.5125),
        (15.0, 70, 7, 15.85),
    ],
)
def test_rate_of_matches_upstream_table(const, tenths, cap, expected):
    from nonebot_plugin_awmc_helper.core.star_rate import rate_of

    assert rate_of(const, tenths, cap) == pytest.approx(expected, abs=1e-9)


def test_rate_of_cap_truncation():
    from nonebot_plugin_awmc_helper.core.star_rate import rate_of

    # ☆7 的行在 cap5/cap6 下一律按平值计（含上限 +0.1）
    assert rate_of(15.0, 70, 5) == rate_of(15.0, 50, 5) == pytest.approx(11.35)
    assert rate_of(15.0, 70, 6) == rate_of(15.0, 60, 6) == pytest.approx(13.6)
    assert rate_of(15.0, 70, 7) == pytest.approx(15.85)


# ---- 段位与星档 ----


def test_rank_of_cap5_thresholds():
    from nonebot_plugin_awmc_helper.core.star_rate import rank_of

    assert rank_of(10.5, 5)[0] == "LEGEND"
    assert rank_of(10.499, 5)[0] == "RAINBOW PLUS"
    assert rank_of(5.49, 5)[0] == "WAKABA"
    assert rank_of(5.50, 5)[0] == "BRONZE"
    # 判定按显示值（四舍五入小数 3 位，上游口径）
    assert rank_of(10.4996, 5)[0] == "LEGEND"


def test_rank_of_shift_per_cap():
    from nonebot_plugin_awmc_helper.core.star_rate import rank_of

    assert rank_of(12.0, 7)[0] == "LEGEND"
    assert rank_of(11.5, 6)[0] == "LEGEND"
    assert rank_of(10.5, 5)[0] == "LEGEND"


def test_star_tier_band_quarters():
    from nonebot_plugin_awmc_helper.core.star_rate import star_tier_of

    assert star_tier_of(10.5, 10.5) == 1
    assert star_tier_of(10.63, 10.5) == 2  # 带内 26% → ★2
    assert star_tier_of(10.76, 10.5) == 3
    assert star_tier_of(10.88, 10.5) == 4
    assert star_tier_of(10.9, 10.5) == 4
    assert star_tier_of(12.9, 12.0) == 4  # LEGEND 顶端开放，钳 ★4


# ---- compute_star50 聚合与跳过 ----


def test_compute_star50_top50_and_always_divide_50():
    from nonebot_plugin_awmc_helper.core.star_rate import (
        rate_of,
        tenths_of,
        compute_star50,
    )

    rows = [_row(i, const=10.0 + i * 0.1) for i in range(60)]
    res = compute_star50(rows, 5)
    assert len(res.top) == 50
    # 全库 60 行取值最高的 50 行（同 dx 比例 → 值随定数单调）
    assert res.top[0].level_value == pytest.approx(15.9)
    assert res.top[-1].level_value == pytest.approx(11.0)
    assert res.rating == pytest.approx(
        sum(
            rate_of(s.level_value, tenths_of(s.dx_score, s.level_dx_score), 5)
            for s in res.top
        )
        / 50
    )


def test_compute_star50_under_50_still_divides_50():
    from nonebot_plugin_awmc_helper.core.star_rate import (
        rate_of,
        tenths_of,
        compute_star50,
    )

    rows = [_row(i) for i in range(30)]  # 30 行同值
    res = compute_star50(rows, 5)
    assert len(res.top) == 30
    # ÷50（不足不补位）：30 × 单值 ÷ 50 ＝ 单值 × 0.6
    single = rate_of(13.5, tenths_of(2900, 3000), 5)
    assert res.rating == pytest.approx(single * 30 / 50)


def test_compute_star50_skip_rules():
    from nonebot_plugin_awmc_helper.core.star_rate import compute_star50

    rows = [
        _row(1, const=15.0),
        _row(2, const=15.0, st=SongType.UTAGE),  # 宴谱无 DX 分数语义 → 跳过
        _row(3, const=15.0, dx=0),  # dxScore 缺失/0 → 跳过（≠按 0 分摊）
        _row(4, const=15.0, dx=9999),  # 超物量上限的数据不一致行 → 跳过
    ]
    res = compute_star50(rows, 5)
    assert [s.id for s in res.top] == [1]


def test_compute_star50_unknown_cap():
    from nonebot_plugin_awmc_helper.core.star_rate import compute_star50

    with pytest.raises(ValueError, match="档位"):
        compute_star50([], 4)


# ------------------------------------------------- 2fRATE 排行榜（board 视图）


def _entry(idx, *, full=10.0, cap6=9.0, cap5=8.0, formula="v3", version="magical"):
    """榜单条目（two_frate.RankEntry，raw dict 直构）。"""
    from nonebot_plugin_awmc_helper.core.ext.two_frate import RankEntry

    return RankEntry(
        id=f"id{idx}",
        name=f"p{idx}",
        icon=None,
        anonymous=False,
        rate_full=full,
        rate_cap6=cap6,
        rate_cap5=cap5,
        has_top50=True,
        updated_at="",
        raw={
            "id": f"id{idx}",
            "name": f"p{idx}",
            "formulaVersion": formula,
            "constVersion": version,
        },
    )


def test_board_of_filter_sort_positions():
    """榜单视图：formula/const 双过滤不混排 + 降序 + 竞争排名（同分并列同
    位次、后续跳号——与站上 ranking.html 口径一致）。"""
    from nonebot_plugin_awmc_helper.core.star_rate import board_of

    entries = [
        _entry(1, full=12.0),
        _entry(2, full=11.5),
        _entry(3, full=11.5),  # 并列第 2
        _entry(4, full=11.0),  # 跳号后为第 4
        _entry(5, full=9.9, formula="v2"),  # 旧公式 → 滤除
        _entry(6, full=9.8, version="circleplus"),  # 异定数表 → 滤除
        _entry(7, full=None),  # 未登记该档 → 滤除
    ]
    board = board_of(entries, 7)
    assert [e.name for e in board.entries] == ["p1", "p2", "p3", "p4"]
    assert board.positions == [1, 2, 2, 4]
    # 名次→行映射：rk2/rk3 命中并列组内首位/次位，rk 不存在跳号
    assert board.entries[1].name == "p2"
    assert board.positions[1] == 2


def test_entry_rate_and_cap_columns():
    """entry_rate 按档取列（榜单三列各自独立成榜）。"""
    from nonebot_plugin_awmc_helper.core.star_rate import entry_rate

    e = _entry(1, full=13.324, cap6=12.288, cap5=11.037)
    assert entry_rate(e, 7) == 13.324
    assert entry_rate(e, 6) == 12.288
    assert entry_rate(e, 5) == 11.037
    assert entry_rate(_entry(2), 5) == 8.0


@pytest.mark.asyncio
async def test_rank_rows_same_title_distinct_value(monkeypatch):
    """同一曲白谱/紫谱同时在帧：单曲 rate 逐行携带，不许按曲名查表。

    实测 rank2 玩家 "Can Do" ST MASTER（13.4/12.669）与 Re:MASTER
    （13.7/13.238）同入 top50；按曲名建映射时紫谱值覆盖白谱值，白谱行
    显示成「13.7 -> 12.67」（2026-12-06 用户实测）。
    """
    from nonebot_plugin_awmc_helper.core import star_rate
    from nonebot_plugin_awmc_helper.core.render import best50

    frame = [
        {
            "name": "Can Do",
            "kind": "ST",
            "diff": "Re:MASTER",
            "level": "13+",
            "const": 13.7,
            "estimated": False,
            "score": 1842,
            "max": 1842,
            "star": 7,
            "value": 13.238,
            "rare": 0,
        },
        {
            "name": "Can Do",
            "kind": "ST",
            "diff": "MASTER",
            "level": "13",
            "const": 13.4,
            "estimated": False,
            "score": 1743,
            "max": 1743,
            "star": 7,
            "value": 12.669,
            "rare": 0,
        },
    ]

    async def _index():
        return {
            ("Can Do", "sd", 3): [(1001, 13.4)],
            ("Can Do", "sd", 4): [(1001, 13.7)],
        }

    captured = {}

    async def _fake_draw(player_name, rows, **kwargs):
        captured["rows"] = rows
        captured["sub_of"] = kwargs["sub_of"]
        return b""

    monkeypatch.setattr(star_rate, "_rank_chart_index", _index)
    monkeypatch.setattr(best50, "star50_bytes", _fake_draw)

    await star_rate.rank50_card(_entry(1, full=12.944), frame, 7, 2, theme="prism_plus")

    rows = captured["rows"]
    assert [r.id for r in rows] == [1001, 1001]
    # 副行各自取本行的 value，定数与 rate 必须对得上
    assert [captured["sub_of"](r) for r in rows] == [
        "13.7 -> 13.24",
        "13.4 -> 12.67",
    ]
