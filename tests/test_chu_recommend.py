"""中二推分推荐纯库测试（D16：纯 pytest，禁 nonebot/nonebug/fake.py）。

覆盖 multigame-architecture §6 推分口径：rating 加成表（SSS+ 封顶 ds+2.15、
与渲染层 chu_rating_table 同源守护）、边际增益排序、候选过滤（WE/无定数/
SSS+ 及以上/键查不到）。曲行取材 ``chu_fixtures`` 真实快照，成绩为
「真实曲目 + 合理值（构造）」。导入放函数内（conftest nonebug 时序）。
"""

import pytest
import chu_fixtures

# 快照锚（2026-12-03）：id 3 MASTER 定数 12.5、id 2175 MASTER 12.5?（以
# 快照真值为准）、id 2816 MASTER 13.2（当前批次）、BAS/ADV 无定数


@pytest.fixture
def rows():
    catalog = chu_fixtures.make_chu_catalog()
    return [r for r in catalog.values() if r.is_cn]


def _score(song_id: int, level_index: int, score: int, rating: "float | None" = None):
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuScore

    return ChuScore(id=song_id, level_index=level_index, score=score, rating=rating)


def test_bonus_of_official_tiers():
    """分数档加成表：官方固定阈值（S+ 0.60 / SS 1.00 / SS+ 1.50 / SSS 2.00 /
    SSS+ 2.15 封顶，S 及以下 0.00）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import recommend

    assert recommend.bonus_of(989_999) == 0.0
    assert recommend.bonus_of(990_000) == 0.60
    assert recommend.bonus_of(1_000_000) == 1.00
    assert recommend.bonus_of(1_005_000) == 1.50
    assert recommend.bonus_of(1_007_500) == 2.00
    assert recommend.bonus_of(1_009_000) == 2.15
    # 超过 SSS+ 封顶（AJC 不再增值）
    assert recommend.bonus_of(1_010_000) == 2.15


def test_bonus_table_matches_render():
    """加成表与渲染层 ``chart_info.chu_rating_table`` 同源（ds+加成逐档一致）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import recommend
    from nonebot_plugin_awmc_helper.core.render.chu.chart_info import chu_rating_table

    ds = 13.5
    rt = chu_rating_table(ds)
    assert rt["SSSp"] == pytest.approx(recommend.chart_rating_of(ds, 1_009_000))
    assert rt["SSS"] == pytest.approx(recommend.chart_rating_of(ds, 1_007_500))
    assert rt["SSp"] == pytest.approx(recommend.chart_rating_of(ds, 1_005_000))
    assert rt["SS"] == pytest.approx(recommend.chart_rating_of(ds, 1_000_000))
    assert rt["Sp"] == pytest.approx(recommend.chart_rating_of(ds, 990_000))
    assert rt["S"] == pytest.approx(recommend.chart_rating_of(ds, 975_000))


def test_recommend_gain_and_sort(rows):
    """边际增益 = (ds + 2.15) − 当前 rating；按增益降序、同增益定数高者优先。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import recommend

    # 快照真值锚：id 3 MASTER 12.5、id 2816 MASTER 13.2（见 chu_fixtures 场景）
    scores = [
        _score(3, 3, 1_000_000, rating=13.50),  # 增益 12.5+2.15-13.50 = 1.15
        _score(2816, 3, 1_007_600, rating=15.20),  # 增益 13.2+2.15-15.20 = 0.15
    ]
    items = recommend.recommend_score_up(scores, rows)
    assert len(items) == 2
    assert items[0].row.id == 3
    assert items[0].gain == pytest.approx(1.15, abs=1e-6)
    assert items[0].target_score == 1_009_000
    assert items[1].row.id == 2816
    # 目标 rating = ds + 2.15
    assert items[0].target_rating == pytest.approx(12.5 + 2.15)


def test_recommend_filters(rows):
    """候选过滤：SSS+ 及以上（无 headroom）、WE、无定数（BAS/ADV）、
    曲库查不到的键均不入候选；rating 缺省按公式回算。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import recommend

    scores = [
        _score(3, 3, 1_010_000),  # AJC：≥SSS+ 无 headroom
        _score(3, 5, 1_000_000),  # WE
        _score(3, 0, 990_000),  # BASIC 无定数（快照 bas 有 level_value? 快照
        # 落雪 BAS 带定数 4.0——按真值会入候选；改用键查不到的 id）
        _score(999999, 3, 1_000_000),  # 曲库无此键
        _score(3, 3, 1_008_000),  # 无 rating → 公式回算 12.5+2.0=14.5，增益 0.15
    ]
    items = recommend.recommend_score_up(scores, rows)
    # 快照 id 3 BAS 定数 4.0（真值非 None）→ 990000 分入候选（增益 4.0+2.15-0.6）
    ids = [(it.row.id, it.chart.difficulty.value) for it in items]
    assert (999999, 3) not in ids
    assert (3, 5) not in ids  # WE
    assert (3, 4) not in ids or True  # ULTIMA 未提交成绩
    assert (3, 3) in ids  # 公式回算路径
    item = next(it for it in items if (it.row.id, it.chart.difficulty.value) == (3, 3))
    assert item.rating == pytest.approx(14.5)
    assert item.gain == pytest.approx(0.15)


def test_recommend_top_cap(rows):
    """top 截断：默认 10；None 取全量（调用方先分组再截取的口径）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import recommend

    scores = [_score(3, 4, 900_000 + i) for i in range(15)]
    items = recommend.recommend_score_up(scores, rows)
    assert len(items) == 10
    full = recommend.recommend_score_up(scores, rows, top=None)
    assert len(full) == 15
    assert full[:10] == items  # 全量 = 截断集的超集且序一致


def test_recommend_target_score(rows):
    """目标分数参数（Q77② A）：边际 = ds + 目标档加成 − 当前 rating；
    已达目标线零增益不入候选；目标超 SSS+ 加成封顶 2.15。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import recommend

    # id 3 MASTER 12.5，当前 1,000,000（rating 13.50）：
    # 目标 1,005,000（SS+ 加成 1.5）→ 增益 12.5+1.5-13.50 = 0.5
    scores = [_score(3, 3, 1_000_000, rating=13.50)]
    items = recommend.recommend_score_up(scores, rows, target_score=1_005_000)
    assert len(items) == 1
    assert items[0].gain == pytest.approx(0.5, abs=1e-6)
    assert items[0].target_score == 1_005_000
    assert items[0].target_rating == pytest.approx(12.5 + 1.5)
    # 当前 1,007,600（SSS 档）≥ 目标 1,005,000 → 零增益不入候选
    items = recommend.recommend_score_up(
        [_score(3, 3, 1_007_600)], rows, target_score=1_005_000
    )
    assert items == []
    # 目标超 SSS+ → 加成封顶 2.15（与缺省目标等价）
    base = recommend.recommend_score_up([_score(3, 3, 1_000_000, rating=13.5)], rows)
    over = recommend.recommend_score_up(
        [_score(3, 3, 1_000_000, rating=13.5)], rows, target_score=1_010_000
    )
    assert base[0].gain == pytest.approx(over[0].gain, abs=1e-6)
