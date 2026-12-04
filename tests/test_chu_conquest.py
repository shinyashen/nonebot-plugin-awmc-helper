"""中二版本制霸纯库测试（D16：纯 pytest，禁 nonebot/nonebug/fake.py）。

覆盖 multigame-architecture 决策 36：制霸指令形状解析（档位词 银/将/神 +
金/彩别名 + S/SSS/AJ、版本字必带、条件链零回归）、批次曲集过滤（官方
MASTER 及以下四难度，ULTIMA/WE 不参与）、三档达成判定（S/SSS 分数线、
AJ 连击字段 + 分数兜底、FAILED 一票否决、圆章文件键大写命名）。曲行取材
``chu_fixtures`` 真实快照；成绩为「真实曲目 + 合理值（构造）」。导入放
函数内（conftest nonebug 时序）。
"""

import pytest
import chu_fixtures

# 快照锚（2026-12-03）：id 2816 RE Aoharu = 24000 当前批次（MAS 13.2）、
# id 3 B.B.K.K.B.K.K. = 10000 初代批次（五难度 + WE 戻 we_id 8020）、
# id 27 タイガーランペイジ ULTIMA 15、id 2175 シル・ヴ・プレジデント =
# 20500 批次


@pytest.fixture
def rows():
    catalog = chu_fixtures.make_chu_catalog()
    return [r for r in catalog.values() if r.is_cn]


def _score(
    song_id: int,
    level_index: int,
    score: int,
    *,
    clear=None,
    full_combo=None,
    rank=None,
):
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuScore

    return ChuScore(
        id=song_id,
        level_index=level_index,
        score=score,
        clear=clear,
        full_combo=full_combo,
        rank=rank,
    )


# ---------------------------------------------------------------- 指令形状解析


@pytest.mark.parametrize(
    ("text", "code", "tier_key", "char"),
    [
        ("X-VERSE银", 24000, "spirit", "银"),
        ("xverse s", 24000, "spirit", "银"),
        ("X-VERSE AJ", 24000, "legend", "神"),
        ("verse金", 23000, "tribute", "将"),
        ("verse神", 23000, "legend", "神"),
        ("sun+将", 21500, "tribute", "将"),
        ("sunplus 彩", 21500, "legend", "神"),
        ("无印s", 10000, "spirit", "银"),
        ("lost 彩", 15500, "legend", "神"),
        ("paradiselost sss", 15500, "tribute", "将"),
        ("crystal s", 14000, "spirit", "银"),
        ("air+银", 11500, "spirit", "银"),
    ],
)
def test_parse_conquest_query_shapes(text, code, tier_key, char):
    """档位词（银/将/神 + 金/彩别名 + 英文词）× 版本词（词表归一口径：
    小写/剥空格连字符）全命中。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import conquest

    q = conquest.parse_conquest_query(text)
    assert q is not None
    assert q.code == code
    assert q.tier.key == tier_key
    assert q.tier.char == char


@pytest.mark.parametrize(
    "text",
    [
        "",  # 空
        "银",  # 裸档位字（版本字必带）
        "s",
        "sss",
        "aj",
        "13sss",  # 标级 + 评级 → 条件完成表（零回归）
        "13s",
        "ajc",  # AJC 是连击条件词不是制霸档位
        "xversess",  # 余部非法（xverses 不在词表）→ 条件链
        "新曲银",  # 世代词不是版本词
        "版本",  # 进度全库形态
        "ss50",  # 组合查询形态
        "sun50",
    ],
)
def test_parse_conquest_query_rejects(text):
    """版本字必带：裸档位字/条件链文本/组合查询形态一律不命中（落回条件
    链，「S完成表」维持评级条件完成表不变）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import conquest

    assert conquest.parse_conquest_query(text) is None


def test_parse_preview_gens():
    """日服领先代（xversex = Mate 前代 / mate = 现行）→ **预览查询**
    （code=None + 日服代序/状态，版本名确定故无舞萌式占位代替字）；
    连字符归一后命中（xverse-x ≡ xversex）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import conquest

    q = conquest.parse_conquest_query("xverse-x银")
    assert q is not None
    assert q.is_preview
    assert q.code is None
    assert q.version_display == "X-VERSE-X"
    assert q.tier.key == "spirit"
    assert q.logo_nn == 21
    assert q.jp_status == "前代"
    assert q.plate_rel is None  # 官方牌未发放（隔代发放）
    q1 = conquest.parse_conquest_query("xvx将")
    assert q1 is not None
    assert q1.is_preview
    assert q1.code is None
    assert q1.version_display == "X-VERSE-X"
    assert q1.tier.key == "tribute"
    q2 = conquest.parse_conquest_query("mate神")
    assert q2 is not None
    assert q2.is_preview
    assert q2.version_display == "Mate"
    assert q2.logo_nn == 22
    assert q2.jp_status == "现行"
    assert q2.tier.key == "legend"


def test_query_plate_and_cond_text():
    """牌素材路径 / trophy id / 条件行文案（定稿场景②：「官方图片称号
    (ID nnnn) · X-VERSE 全曲 BASIC~MASTER 谱面 RANK xx」）/ Logo 代序。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import conquest

    q = conquest.parse_conquest_query("xverse AJ")
    assert q is not None
    assert q.trophy_id == 9717
    assert q.plate_rel == "version_conquest/09717_legend_of_x_verse.png"
    assert q.gen is not None
    assert q.gen.gen_no == 20
    assert q.cond_text == (
        "官方图片称号 (ID 9717) · X-VERSE 全曲 BASIC~MASTER 谱面 RANK AJ"
    )
    spirit = conquest.parse_conquest_query("verse s")
    assert spirit is not None
    assert spirit.trophy_id == 9705
    assert spirit.plate_rel == "version_conquest/09705_spirit_of_verse.png"
    assert spirit.cond_text.endswith("RANK S")


# ---------------------------------------------------------------- 批次曲集过滤


def test_conquest_entries_scope(rows):
    """批次曲集 = CN 视图 ∩ 批次码 ∩ MASTER 及以下：ULTIMA/WE 不参与
    （官方口径），跨批次曲目不入。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty

    cur = conquest_entries(rows, 24000)
    assert cur, "快照 24000 批次应有谱面（锚 id 2816 RE Aoharu）"
    for row, chart in cur:
        assert chart.version_cn == 24000
        assert not chart.is_we
        assert chart.difficulty in (
            ChuDifficulty.BASIC,
            ChuDifficulty.ADVANCED,
            ChuDifficulty.EXPERT,
            ChuDifficulty.MASTER,
        )
    # 锚：id 2816 RE Aoharu 的 MASTER 谱面在集内
    assert any(
        row.id == 2816 and chart.difficulty == ChuDifficulty.MASTER
        for row, chart in cur
    )

    first = conquest_entries(rows, 10000)
    assert first, "快照 10000 初代批次应有谱面（锚 id 3 B.B.K.K.B.K.K.）"
    for row, chart in first:
        assert chart.version_cn == 10000
        assert chart.difficulty is not ChuDifficulty.ULTIMA
        assert not chart.is_we
    # 锚：id 3 的 MASTER 入集、ULTIMA/WE 不入
    id3 = {(c.difficulty, c.is_we) for r, c in first if r.id == 3}
    assert (ChuDifficulty.MASTER, False) in id3
    assert (ChuDifficulty.ULTIMA, False) not in id3
    assert not any(we for _, we in id3)


def conquest_entries(rows, code):
    from nonebot_plugin_awmc_helper.core.games.chunithm import conquest

    return conquest.conquest_entries(rows, code)


# ---------------------------------------------------------------- 三档达成判定


def test_achieved_spirit_and_tribute():
    """银 ≥975,000 / 将 ≥1,007,500（官方分数线）；显式 rank 字段优先于
    分数回算。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import conquest
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuRankType

    assert conquest.conquest_achieved(_score(2816, 3, 975_000), "spirit")
    assert not conquest.conquest_achieved(_score(2816, 3, 974_999), "spirit")
    assert conquest.conquest_achieved(_score(2816, 3, 1_007_500), "tribute")
    assert not conquest.conquest_achieved(_score(2816, 3, 1_007_499), "tribute")
    assert not conquest.conquest_achieved(_score(2816, 3, 1_000_000), "tribute")
    # 显式 rank 优先（构造：低分带 S 评级——落雪 rank 字段直下发口径）
    assert conquest.conquest_achieved(
        _score(2816, 3, 600_000, rank=ChuRankType.S), "spirit"
    )
    assert conquest.conquest_achieved(None, "spirit") is False


def test_achieved_legend_and_failed_veto():
    """神 = AJ/AJC 连击；字段缺席按 ≥1,010,000 兜底；显式 FC 不兜底；
    FAILED 一票否决（与档位无关）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import conquest
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import (
        ChuClearType,
        ChuFullComboType,
    )

    assert conquest.conquest_achieved(
        _score(2816, 3, 1_010_000, full_combo=ChuFullComboType.AJ), "legend"
    )
    assert conquest.conquest_achieved(
        _score(2816, 3, 1_010_500, full_combo=ChuFullComboType.AJC), "legend"
    )
    # 字段缺席兜底（水鱼无连击字段口径）
    assert conquest.conquest_achieved(_score(2816, 3, 1_010_000), "legend")
    assert not conquest.conquest_achieved(_score(2816, 3, 1_009_999), "legend")
    # 显式 FC 档不按分数兜底
    assert not conquest.conquest_achieved(
        _score(2816, 3, 1_010_000, full_combo=ChuFullComboType.FC), "legend"
    )
    # FAILED 一票否决
    failed = _score(2816, 3, 1_010_000, clear=ChuClearType.FAILED)
    assert not conquest.conquest_achieved(failed, "legend")
    assert not conquest.conquest_achieved(failed, "spirit")
    assert not conquest.conquest_achieved(None, "legend")


def test_legend_circle_key():
    """神档圆章文件键（badges_circle 大写命名）：实际连击档 AJ/AJC；
    分数兜底归 AJ；未达成/显式 FC → None（plain）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import conquest
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuFullComboType

    assert (
        conquest.legend_circle_key(
            _score(2816, 3, 1_010_000, full_combo=ChuFullComboType.AJC)
        )
        == "AJC"
    )
    assert (
        conquest.legend_circle_key(_score(2816, 3, 1_010_000, full_combo=None)) == "AJ"
    )
    assert conquest.legend_circle_key(_score(2816, 3, 999_999)) is None
    assert (
        conquest.legend_circle_key(
            _score(2816, 3, 1_010_000, full_combo=ChuFullComboType.FC)
        )
        is None
    )
    assert conquest.legend_circle_key(None) is None


def test_conquest_versions_table():
    """20 代冻结表边界锚（mate 档案 §2.2）：ORIGIN 8754-8756、VERSE
    9705-9707、X-VERSE 9715-9717；码域恰为国服 500 步进两段。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import conquest

    gens = conquest.CONQUEST_VERSIONS
    assert len(gens) == 20
    assert gens[0].code == 10000
    assert gens[0].spirit_id == 8754
    assert gens[11].code == 15500
    assert gens[11].slug == "paradise_lost"
    assert gens[18].code == 23000
    assert gens[18].tribute_id == 9706
    assert gens[19].code == 24000
    assert gens[19].legend_id == 9717
    assert conquest.conquest_gen(24500) is None  # X-VERSE-X 无国服码


def test_conquest_song_entries_and_dots(rows):
    """每曲一槽视图（舞萌牌单同构，排列取 MASTER）：24000 批次恰 id 2816
    一曲四难度；达成点按各难度独立判定（构造：仅 BAS/MAS 达标 → 槽 [0,3]）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import conquest
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty

    songs = conquest.conquest_song_entries(rows, 24000)
    assert len(songs) == 1
    row, charts = songs[0]
    assert row.id == 2816
    assert set(charts) == {
        ChuDifficulty.BASIC,
        ChuDifficulty.ADVANCED,
        ChuDifficulty.EXPERT,
        ChuDifficulty.MASTER,
    }

    scores = {
        (2816, 0): _score(2816, 0, 980_000),
        (2816, 3): _score(2816, 3, 1_007_600),
    }
    dots = conquest.song_conquest_dots(
        charts, lambda c: scores.get((row.id, c.difficulty.value)), "spirit"
    )
    assert dots == [0, 3]  # BAS/MAS 达标、ADV/EXP 未游玩
    # 10000 批次：锚 id 3（MASTER 12+ 在集）、ULTIMA/WE 不入槽
    first = conquest.conquest_song_entries(rows, 10000)
    ids = {r.id for r, _ in first}
    assert 3 in ids
    for _, cs in first:
        assert ChuDifficulty.MASTER in cs
        assert ChuDifficulty.ULTIMA not in cs
