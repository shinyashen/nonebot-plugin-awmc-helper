"""融合管线测试（纯 pytest，快照驱动；导入放函数内）。

场景矩阵对齐 ``docs/chunithm-songdb.md`` §4/§5：WE 归原曲（落雪 origin_id /
otoge 宿主匹配）、CN∪JP 并集、区服双轨、单源缺档语义、指纹与 CN 视图。
"""

import chu_fixtures

# 快照口径（2026-12-03 实测；落雪上游更新后连断言重算）
LXNS_SONGS = 14
WE_ENTRIES = 6  # 快照内落雪 WE 条目（8000/8020/8024/8123/8129/8159）
# 8 普通 + WE 原曲补建 ×5（163/242/608/408/805——原曲均不在落雪快照）
CN_SONG_ROWS = 13
OTLIVE_ENTRIES = 16


def _fuse(otoge_live=True, with_intl=True, with_deleted=False):
    from nonebot_plugin_awmc_helper.core.games.chunithm import otoge, fusion, models

    songs = [
        models.ChuSong.model_validate(s)
        for s in chu_fixtures.make_chu_lxns_songs()["songs"]
    ]
    data = None
    if otoge_live:
        intl = chu_fixtures.make_otoge_intl() if with_intl else None
        deleted = chu_fixtures.make_otoge_deleted() if with_deleted else None
        data = otoge.parse_music_ex(chu_fixtures.make_otoge_live(), intl, deleted)
    return fusion.fuse(songs, data)


def test_fuse_cn_rows_and_we_attachment():
    """CN 行数与 WE 归挂：WE 条目不建行、谱面归 origin_id 宿主。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty

    cat = _fuse()
    cn = [r for r in cat.values() if r.is_cn]
    assert len(cn) == CN_SONG_ROWS
    # B.B.K.K.B.K.K. WE「戻」挂原曲 id=3；WE 条目 8020 不建行
    bkk = cat[3]
    we = [c for c in bkk.charts if c.difficulty == ChuDifficulty.WORLDS_END]
    assert len(we) == 1
    assert we[0].we_kanji == "戻"
    assert we[0].star == 4
    assert we[0].version_cn == 10500
    assert we[0].song_id == 3
    assert 8020 not in cat
    assert 8000 not in cat
    # WE origin 原曲未收录国服（163/242/608/408/805）→ 以 WE 条目元数据
    # 补建原曲行 ×5
    for origin, kanji in (
        (242, "改"),
        (163, "止"),
        (608, "舞"),
        (408, "舞"),
        (805, "！"),
    ):
        rebuilt = cat[origin]
        assert rebuilt.is_cn
        assert any(c.is_we and c.we_kanji == kanji for c in rebuilt.charts)
    assert not {8024, 8000, 8123, 8129, 8159} & set(cat)  # WE 条目不建行


def test_fuse_chart_links_for_intersection_and_we():
    """otoge chart_link 回填交集 CN 谱面，并进入 JP-only WE。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty

    cat = _fuse()
    bkk = cat[3]
    charts = {c.difficulty: c for c in bkk.charts if not c.is_we}
    assert charts[ChuDifficulty.EXPERT].chart_link == "01/01046exp"
    assert charts[ChuDifficulty.MASTER].chart_link == "01/01046mst"
    assert charts[ChuDifficulty.ULTIMA].chart_link == "ult/01046ult"
    rnd_we = [
        c
        for c in cat[2267].charts
        if c.difficulty == ChuDifficulty.WORLDS_END and c.we_id == 8244
    ]
    assert rnd_we[0].chart_link == "end/08014end"
    # 落雪已归挂的 WE 条目也要由 otoge 同 we_id 补上静态图链接。
    gemini = cat[608]
    gemini_we = next(c for c in gemini.charts if c.we_id == 8123)
    assert gemini_we.chart_link == "end/03163end"


def test_fuse_jp_fields_and_jp_only_rows():
    """otoge 交集回填 JP 字段（CN 数据不动）+ JP-only 建行。"""
    cat = _fuse()
    # 交集：B.B.K.K.B.K.K.（otoge id=3 同曲）→ image/version_jp/date_jp 回填
    # （哈希名从快照取值断言，避免源数据字面量散落测试代码）
    expected_image = next(
        x["image"] for x in chu_fixtures.make_otoge_live() if x["id"] == "3"
    )
    bkk = cat[3]
    assert bkk.version_cn == 10000  # CN 侧不动
    assert bkk.version_jp == "無印"
    assert bkk.image == expected_image
    assert bkk.genre_cn == "其他游戏"
    assert bkk.genre_jp == "VARIETY"
    # 交集曲补 JP 独有难度谱（2175 otoge 有 Ult、落雪快照无）
    silv = cat[2175]
    assert silv.version_cn == 20500
    assert silv.version_jp == "NEW+"
    ults = [c for c in silv.charts if c.difficulty.value == 4]
    assert len(ults) == 1
    assert ults[0].version_cn is None  # JP 来源行
    # JP-only：ALIVE（newflag=1、intl=0）、Mate 代 SOMA TONE
    alive = cat[2490]
    assert not alive.is_cn
    assert alive.version_jp == "LUMINOUS"
    assert alive.is_new
    assert not alive.intl
    assert alive.date_jp == 20231214
    assert alive.genre_cn is None
    assert alive.genre_jp == "POPS & ANIME"
    soma = cat[3024]
    assert soma.version_jp == "Mate"
    assert soma.version_cn is None


def test_fuse_otoge_we_dedup_and_orphan():
    """otoge WE：宿主匹配同 we_id 跳过（CN 为准）；无宿主且 CN 无 → 独立行。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty

    cat = _fuse()
    # Random WE ×6：宿主 2267 匹配成功，落雪无 Random WE → JP 数据挂宿主 6 行
    rnd = cat[2267]
    rnd_we = [c for c in rnd.charts if c.difficulty == ChuDifficulty.WORLDS_END]
    assert len(rnd_we) == 6  # Random ×6 同 kanji 同 star，仅 we_id（条目 id）各异
    assert sorted(c.we_id for c in rnd_we) == [8244, 8245, 8246, 8247, 8248, 8249]
    assert all(c.version_cn is None for c in rnd_we)  # JP 来源行
    assert all(c.origin_id == 2267 for c in rnd_we)
    assert all(c.we_kanji == "分" for c in rnd_we)
    # 无宿主 WE：8123/8129/8159 同 we_id 在落雪有归挂 → 跳过；8090（Title
    # 招）落雪无此 WE 条目 → 独立建 JP 行（真实原型）
    assert [r for r in cat if 8000 <= r < 9000] == [8090]
    orphan = cat[8090]
    assert not orphan.is_cn
    assert orphan.is_jp
    assert orphan.charts[0].we_kanji == "招"
    assert orphan.charts[0].origin_id is None


def test_fuse_single_source_semantics():
    """单源缺档语义：lxns=None 整轮放弃；otoge=None 仅 CN 行。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import fusion

    assert fusion.fuse(None, None) == {}
    cat = _fuse(otoge_live=False)
    assert len(cat) == CN_SONG_ROWS  # 快照 14 条落雪
    assert all(r.genre_jp is None for r in cat.values())
    assert all(r.version_jp is None for r in cat.values())
    assert all(r.is_cn for r in cat.values())


def test_fingerprint_and_cn_view():
    """指纹确定性（同输入同值、增行变化）与 CN 视图物化口径。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import fusion

    cat = _fuse()
    fp1 = fusion.fingerprint(cat)
    assert fp1 == fusion.fingerprint(_fuse())  # 幂等
    mutated = dict(cat)
    mutated[2490].title = "ALIVE!!"
    assert fusion.fingerprint(mutated) != fp1

    view = fusion.to_cn_view(cat)
    assert [s.id for s in view] == sorted(s.id for s in view)
    by_id = {s.id: s for s in view}
    assert 2490 not in by_id  # JP-only 不物化
    assert by_id[3].version == 10000
    assert by_id[3].difficulties[0].note_designer == "ロシェ＠ペンギン"
    # JP 独有难度谱不混入 CN 视图（2175 只有落雪 4 难度）
    assert not any(d.difficulty.value == 4 for d in by_id[2175].difficulties)


# ---------------------------------------------------------------------------
# chuni-const HDD 观察值补充源（2026-12-03 用户口径：无具体定数先查历史/
# 观察真值，仍无才 fallback 标级下限）
# ---------------------------------------------------------------------------


def _load_chuniconst_snapshot():
    """快照 → 解析表（parse_catalog 收 gz 或 dict；gzip 包装走 bytes 分支）。"""
    import gzip
    import json
    from pathlib import Path

    from nonebot_plugin_awmc_helper.core.games.chunithm import chuniconst

    raw = Path(__file__).parent / "data/snapshots/chu_chuniconst_catalog.json"
    data = json.loads(raw.read_text())
    return chuniconst.parse_catalog(gzip.compress(json.dumps(data).encode()))


def test_chuniconst_parse_catalog():
    """catalog 解析：官方未公布谱面出 HDD 观察值（ALIVE EXP 9.0），
    已公布谱面与落雪一致（RE Aoharu EXP 10.2）。"""
    table = _load_chuniconst_snapshot()
    assert table[2490] == {0: 3.0, 1: 6.0, 2: 9.0, 3: 12.6}
    assert table[2816][2] == 10.2
    assert table[2816][3] == 13.2
    assert table[2816].get(4) is None  # 无 ULTIMA 谱面无值


def test_fuse_chuniconst_backfills_jp_only():
    """回填作用域：仅 JP 侧无定数谱面（version_cn None）；CN 谱面（落雪）
    与已公布值一律不覆盖。"""
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core.games.chunithm import otoge, fusion
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuSong

    songs = [
        ChuSong.model_validate(s) for s in chu_fixtures.make_chu_lxns_songs()["songs"]
    ]
    otoge = otoge.parse_music_ex(
        chu_fixtures.make_otoge_live(),
        chu_fixtures.make_otoge_intl(),
        chu_fixtures.make_otoge_deleted(),
    )
    table = _load_chuniconst_snapshot()
    catalog = fusion.fuse(songs, otoge, table)

    alive = catalog[2490]
    assert not alive.is_cn  # JP-only
    by_diff = {c.difficulty: c for c in alive.charts if not c.is_we}
    # EXP：otoge 无定数 → HDD 观察值 9.0（不再落渲染层标级下限）
    assert by_diff[ChuDifficulty.EXPERT].level_value == 9.0
    # MAS：otoge 已公布 12.6，值一致（不覆盖口径的幂等形态）
    assert by_diff[ChuDifficulty.MASTER].level_value == 12.6

    bbbkk = catalog[3]
    assert bbbkk.is_cn  # CN 行
    for c in bbbkk.charts:
        # CN 谱面恒落雪口径（chuni-const 同值也不经回填路径——D12 区服独立）
        assert c.version_cn is not None


def test_fuse_chuniconst_missing_is_noop():
    """chuni-const 缺档（None）：主数据不受影响（CN/JP 与 C0 形态一致）。"""
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core.games.chunithm import otoge, fusion
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuSong

    songs = [
        ChuSong.model_validate(s) for s in chu_fixtures.make_chu_lxns_songs()["songs"]
    ]
    data = otoge.parse_music_ex(
        chu_fixtures.make_otoge_live(),
        chu_fixtures.make_otoge_intl(),
        chu_fixtures.make_otoge_deleted(),
    )
    catalog = fusion.fuse(songs, data, None)
    alive = catalog[2490]
    by_diff = {c.difficulty: c for c in alive.charts if not c.is_we}
    assert by_diff[ChuDifficulty.EXPERT].level_value is None  # 渲染层标级下限兜底
