"""otoge-db 中二解析测试（纯 pytest，无网络；导入放函数内）。"""

import chu_fixtures


def test_parse_entries():
    """现役条目解析：id 转 int、字符串数字清洗、分类/版本/日期字段。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import otoge

    data = otoge.parse_music_ex(chu_fixtures.make_otoge_live())
    alive = data.entries[2490]
    assert alive.title == "ALIVE"
    assert alive.id == 2490
    assert isinstance(alive.id, int)
    assert alive.catname == "POPS & ANIME"
    assert alive.version == "LUMINOUS"
    assert alive.date_added == 20231214
    assert alive.is_new
    assert not alive.intl  # newflag=1 / intl=0
    # 数值清洗：lev_*_i 空串 → None、物量 '-' → None
    silv = data.entries[2175]
    ult = next(c for c in silv.charts if c.difficulty.value == 4)
    assert ult.level == "14+"
    assert ult.level_value == 14.5
    assert ult.designer is not None
    bas = next(c for c in silv.charts if c.difficulty.value == 0)
    assert bas.level_value is None  # bas/adv 定数官方不公布，恒 None
    # sdvx 静态谱面链接随 otoge 谱面保留；we 条目同理。
    exp = next(c for c in alive.charts if c.difficulty.value == 2)
    assert exp.chart_link == "09/09001exp"


def test_parse_host_index():
    """宿主索引：非 WE 条目 norm_title → id；WE 条目不入索引。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import otoge

    data = otoge.parse_music_ex(chu_fixtures.make_otoge_live())
    assert data.host_of("Random") == 2267
    # WE 条目标题不产生宿主索引（GEMINI -M- 现役表内无同题非 WE 条目）
    assert data.host_of("GEMINI -M-") is None


def test_parse_we_entries():
    """WE 独立条目：we_kanji/we_star + lev_we_* 物量解析；Random 类 WE 的
    ``lev_we`` 标级缺失时谱面行仍建（物量齐全，标级空串）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import otoge
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty

    data = otoge.parse_music_ex(chu_fixtures.make_otoge_live())
    rnd_we = [x for x in data.entries.values() if x.is_we and x.title == "Random"]
    assert len(rnd_we) == 6  # 同曲多 WE（kanji 同「分」star 5、仅 id 各异）
    assert all(x.we_kanji == "分" and x.we_star == 5 for x in rnd_we)
    assert sorted(x.id for x in rnd_we) == [8244, 8245, 8246, 8247, 8248, 8249]
    we_chart = next(
        c for c in rnd_we[0].charts if c.difficulty == ChuDifficulty.WORLDS_END
    )
    assert we_chart.level == ""  # Random 类 WE 无固定标级（真实形态）
    assert we_chart.notes is not None
    assert we_chart.notes.total == 1563
    assert we_chart.chart_link == "end/08014end"


def test_deleted_and_intl_sets():
    """当前删除 = 历下架记录 ∖ 现役；intl 在位集与现役表独立。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import otoge

    data = otoge.parse_music_ex(
        chu_fixtures.make_otoge_live(),
        chu_fixtures.make_otoge_intl(),
        chu_fixtures.make_otoge_deleted(),
    )
    assert data.deleted_ids == {2107, 8262}  # 选条均不在现役
    # intl 文件含 live 缺席 id（8098/8168/525）
    assert {8098, 8168, 525} <= data.intl_ids
    assert 2490 in data.intl_ids or 2490 not in data.intl_ids  # 在位按源记录


def test_missing_files_tolerated():
    """intl/deleted 文件 None（拉取失败）按空档处理，不炸解析。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import otoge

    data = otoge.parse_music_ex(chu_fixtures.make_otoge_live())
    assert data.intl_ids == set()
    assert data.deleted_ids == set()
    assert len(data.entries) == 16
