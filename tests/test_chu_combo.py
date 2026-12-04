"""中二条件组合查询纯库测试（D16：纯 pytest，禁 nonebot/nonebug/fake.py）。

覆盖 multigame-architecture §6 定案面：词表全集（版本枚举推导/世代/分类/
侧别/难度/标级/定数/谱师/WE/连击/CLEAR/评级/寸名刀）、形态二分（纯成绩拆分
30+20 ↔ 含谱面平铺 top50）、误触发防护（纯数字静默/未匹配汉字静默/裸数字
邻接）、空集点破。曲行取材 ``chu_fixtures`` 真实快照目录；成绩数值按
「真实曲目 + 合理值（构造）」口径；侧别「舞萌侧」原型快照缺席以（构造）
行补位。导入放函数内：顶层 import 会在 nonebug 初始化前触发插件包加载
（见 conftest）。
"""

import pytest
import chu_fixtures

# ---------------------------------------------------------------------------
# 样例数据（曲行 = 真实快照；成绩 = 真实曲目 + 合理值（构造））
# 快照锚（2026-12-03）：id 3 B.B.K.K.B.K.K.[其他游戏/10000/五难度+WE 戻
# (we_id 8020)]、id 6 Reach For The Stars[其他游戏/10000]、id 27
# タイガーランペイジ[niconico/10000/ULTIMA 15]、id 304 In The Blue Sky
# '01[11000]、id 982 The Metaverse[原创/14500]、id 2175 シル・ヴ・
# プレジデント[流行 & 动漫/20500]、id 2605 優勝Princess♡[原创/22500]、
# id 2816 RE Aoharu[其他游戏/24000 当前批次]、WE 宿主补建 608 GEMINI -M- /
# 408 Starlight Disco[音击舞萌/12500，仅 WE 谱]、805 コーチンズカップ
# ・クラシック[其他游戏/13500 仅 WE]
# ---------------------------------------------------------------------------


@pytest.fixture
def catalog():
    """快照并集 catalog（与 test_chu_fusion 同源，本文件只读 CN 视图）。"""
    return chu_fixtures.make_chu_catalog()


def _rows(catalog):
    """CN 视图曲行（run_chu_combo 消费口径：is_cn 行全量，含 WE 挂宿主）。"""
    return [r for r in catalog.values() if r.is_cn]


def _score(
    song_id: int,
    level_index: int,
    score: int,
    rating: "float | None" = None,
    *,
    full_combo=None,
    clear=None,
    id: "int | None" = None,
):
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuScore

    return ChuScore(
        id=song_id if id is None else id,
        level_index=level_index,
        score=score,
        rating=rating,
        full_combo=full_combo,
        clear=clear,
    )


# ---------------------------------------------------------------------------
# 词表：版本枚举推导（§6.22）
# ---------------------------------------------------------------------------


def test_version_keywords_derived_from_enum():
    """版本词由 CN_VERSION_NAMES 推导：x+ / xplus 双形态、lost 双词、
    无印与裸 plus 不收、X-VERSE 可达。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import CN_VERSION_NAMES

    words = combo._version_keywords()
    # x+/xplus 双形态同码同显示名
    assert words["air+"] == (11500, "AIR PLUS") == words["airplus"]
    assert words["air"] == (11000, "AIR")
    assert words["sun+"][0] == words["sunplus"][0] == 21500
    assert words["sun"] == (21000, "SUN")
    assert words["new+"][0] == words["newplus"][0] == 20500
    assert words["new"] == (20000, "NEW")
    assert words["luminous+"] == (22500, "LUMINOUS PLUS")
    # PARADISE LOST：lost / paradiselost 双词同码
    assert words["lost"] == (15500, "PARADISE LOST") == words["paradiselost"]
    # X-VERSE 可达（x-verse 剥连字符归一 xverse；xvx = 社区简称
    # 2026-12-04 真机缺口收录）
    assert words["xverse"] == (24000, "X-VERSE")
    # xvx = X-VERSE-X 缩写（日服领先代），不是 X-VERSE 简称——不进 CN
    # 批次词表（初版误收致「xvx将完成表」出正牌表，真机纠正）
    assert "xvx" not in words
    # 无印（初代剥前缀为空）与裸 plus（CHUNITHM PLUS）不收
    assert "" not in words
    assert "plus" not in words
    # 全部码值都在枚举值域（推导不出界外词）
    assert {v[0] for v in words.values()} <= set(CN_VERSION_NAMES)


def test_parse_version_words():
    """版本词解析：英文代名大小写不敏感、连写多版本同型 OR、
    xverse 整词先于 verse 命中（FMM 最长优先）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    conds = combo.parse_chu_combo("sun")
    assert conds is not None
    assert len(conds) == 1
    assert conds[0].ctype is combo.ChuCondType.VERSION
    assert conds[0].value == frozenset({21000})
    # sun xverse 连写 → 同型 OR（两 VERSION 条件，键不同不去重）
    conds = combo.parse_chu_combo("sun xverse")
    assert conds is not None
    assert len(conds) == 2
    assert {c.value for c in conds} == {frozenset({21000}), frozenset({24000})}
    # xverse 不被 verse 前缀吞噬
    conds = combo.parse_chu_combo("xverse")
    assert conds is not None
    assert conds[0].value == frozenset({24000})
    # x+ 形态 = PLUS 代（sun+ = SUN PLUS 21500，非 SUN）
    conds = combo.parse_chu_combo("sun+")
    assert conds is not None
    assert conds[0].value == frozenset({21500})
    # lost / paradiselost
    assert combo.parse_chu_combo("lost")[0].value == frozenset({15500})
    assert combo.parse_chu_combo("paradiselost")[0].value == frozenset({15500})
    # 大小写不敏感
    assert combo.parse_chu_combo("XVerse")[0].value == frozenset({24000})


def test_parse_generation_and_newness_distinct_types():
    """世代/新曲与版本分型：新框 + 新曲 AND 不并集；无印 = 单版本条件
    （舞萌 S-1/S-3/S-5 分型同规）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    conds = combo.parse_chu_combo("新框新曲")
    assert [c.ctype for c in conds] == [
        combo.ChuCondType.GENERATION,
        combo.ChuCondType.NEWNESS,
    ]
    # 无印 = VERSION 10000，与「新框」跨型 AND
    conds = combo.parse_chu_combo("无印新框")
    assert [c.ctype for c in conds] == [
        combo.ChuCondType.VERSION,
        combo.ChuCondType.GENERATION,
    ]
    assert conds[0].value == frozenset({10000})


# ---------------------------------------------------------------------------
# 词表：分类 / 侧别 / 难度 / 标级 / 定数（§6.21）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "group"),
    [
        ("原创", "原创"),
        ("东方", "东方"),
        ("東方", "东方"),
        ("niconico", "niconico"),
        ("NICONICO", "niconico"),
        ("术力口", "niconico"),
        ("vocaloid", "niconico"),
        ("流行动漫", "流行动漫"),
        ("流行&动漫", "流行动漫"),
        ("二次元", "流行动漫"),
        ("动漫", "流行动漫"),
        ("其他游戏", "其他游戏"),
        ("游戏", "其他游戏"),
    ],
)
def test_parse_genre_words(text: str, group: str):
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    conds = combo.parse_chu_combo(text)
    assert conds is not None
    assert [c.ctype for c in conds] == [combo.ChuCondType.GENRE]
    assert conds[0].value == group


def test_parse_side_words():
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    conds = combo.parse_chu_combo("音击")
    assert conds is not None
    assert conds[0].value == "ongeki"
    conds = combo.parse_chu_combo("舞萌")
    assert conds is not None
    assert conds[0].value == "maimai"


@pytest.mark.parametrize(
    ("text", "diff"),
    [
        ("绿", "BASIC"),
        ("黄", "ADVANCED"),
        ("红", "EXPERT"),
        ("紫", "MASTER"),
        ("黑", "ULTIMA"),
        ("basic", "BASIC"),
        ("BASIC", "BASIC"),
        ("advanced", "ADVANCED"),
        ("expert", "EXPERT"),
        ("master", "MASTER"),
        ("ultima", "ULTIMA"),
    ],
)
def test_parse_diff_words(text: str, diff: str):
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    conds = combo.parse_chu_combo(text)
    assert conds is not None
    assert [c.ctype for c in conds] == [combo.ChuCondType.DIFF]
    assert conds[0].value.name == diff


def test_parse_level_and_ds_bare_numbers():
    """裸数字标级 / 裸小数定数（§6.21 裸形态）；混写语境命中、
    纯数字整串静默（§6.20 继承舞萌）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    # 混写：紫13（难度 + 标级跨型 AND）
    conds = combo.parse_chu_combo("紫13")
    assert [c.ctype for c in conds] == [combo.ChuCondType.DIFF, combo.ChuCondType.LEVEL]
    assert conds[1].key == "level:13"
    # 13+ 尾缀形态
    conds = combo.parse_chu_combo("紫13+")
    assert conds[1].key == "level:13+"
    # 裸小数整串静默（「13.50 类均属纯数字」舞萌 §11.1 同规——定数条件
    # 需与其他条件词混写，如「紫14.5」）
    assert combo.parse_chu_combo("14.5") is None
    # 小数紧贴条件词
    conds = combo.parse_chu_combo("紫14.5")
    assert [c.ctype for c in conds] == [combo.ChuCondType.DIFF, combo.ChuCondType.DS]
    assert conds[1].value == 14.5

    # 纯数字整串静默（1350/650/13.50/13+ 类）
    assert combo.parse_chu_combo("13") is None
    assert combo.parse_chu_combo("13.5") is None
    assert combo.parse_chu_combo("13+") is None


def test_parse_number_adjacency_discipline():
    """裸数字邻接纪律（舞萌 §12.5 同规）：数字串中段 / ASCII 字母后不成立，
    串首 / 汉字后 / 加号（PLUS 形态词尾）后成立。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    # 纯英文残渣里的数字不成条件（z13 的 z 是残片、13 紧贴字母被跳过；
    # 「b13」的 b 是评级 B 档条件——单字母评级词的既有边界，见 §6.20）
    assert combo.parse_chu_combo("z13") is None
    assert combo.parse_chu_combo("b13") is not None
    assert [c.ctype for c in combo.parse_chu_combo("b13")] == [combo.ChuCondType.RATE]
    # PLUS 形态词尾 + 标级（sun+13 = SUN PLUS ∩ 13级）
    conds = combo.parse_chu_combo("sun+13")
    assert [c.ctype for c in conds] == [
        combo.ChuCondType.VERSION,
        combo.ChuCondType.LEVEL,
    ]


def test_ds_cond_chart_predicate(catalog):
    """定数谓词：一位小数整位比较；BAS/ADV 恒 NULL、WE 为 0 自然过滤。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    cond = combo._ds_cond(14.5)
    rows = _rows(catalog)
    hits = [
        (r.id, c.difficulty.name)
        for r in rows
        for c in r.charts
        if not c.is_we and cond.chart(r, c)
    ]
    # 快照真实锚：2175 シル・ヴ・プレジデント ULTIMA 定数 14.5
    assert hits == [(2175, "ULTIMA")]
    # 幂等整位比较：取快照任一真值谱面对拍（id 27 EXPERT 9+），相邻一位小数
    # 不误命中
    row27 = next(r for r in rows if r.id == 27)
    probe = next(c for c in row27.charts if c.difficulty.name == "EXPERT")
    assert probe.level_value is not None
    assert combo._ds_cond(probe.level_value).chart(row27, probe)
    assert not combo._ds_cond(probe.level_value + 0.1).chart(row27, probe)


# ---------------------------------------------------------------------------
# 词表：连击 / CLEAR / 评级（包含式，§6.21/§6.23）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "key", "label"),
    [
        ("fc", "fc_all", "FC"),
        ("全连", "fc_all", "FC"),
        ("aj", "aj_all", "AJ"),
        ("AJ", "aj_all", "AJ"),
        ("ajc", "ajc", "AJC"),
    ],
)
def test_parse_combo_words(text: str, key: str, label: str):
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    conds = combo.parse_chu_combo(text)
    assert conds is not None
    assert [c.ctype for c in conds] == [combo.ChuCondType.COMBO]
    assert conds[0].key == key
    assert conds[0].label == label


def test_combo_family_inclusive():
    """连击包含式：fc 族有值即算（AJ/AJC 必然也是 FC）、aj 族 ⊃ AJC。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuFullComboType

    fc_cond = combo.parse_chu_combo("fc")[0]
    aj_cond = combo.parse_chu_combo("aj")[0]
    ajc_cond = combo.parse_chu_combo("ajc")[0]
    none = _score(3, 3, 1_000_000)
    fc = _score(3, 3, 1_000_000, full_combo=ChuFullComboType.FC)
    aj = _score(3, 3, 1_005_000, full_combo=ChuFullComboType.AJ)
    ajc = _score(3, 3, 1_010_000, full_combo=ChuFullComboType.AJC)
    assert not fc_cond.record(none)
    assert fc_cond.record(fc)
    assert fc_cond.record(aj)
    assert fc_cond.record(ajc)
    assert not aj_cond.record(fc)
    assert aj_cond.record(aj)
    assert aj_cond.record(ajc)
    assert ajc_cond.record(ajc)
    assert not ajc_cond.record(aj)


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("天地", "catastrophy"),
        ("绝", "absolute"),
        ("絶", "absolute"),
        ("绝对", "absolute"),
        ("勇", "brave"),
        ("hard", "hard"),
        ("HARD", "hard"),
    ],
)
def test_parse_clear_words(text: str, kind: str):
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    conds = combo.parse_chu_combo(text)
    assert conds is not None
    assert [c.ctype for c in conds] == [combo.ChuCondType.CLEAR]
    assert conds[0].value.value == kind


def test_clear_failed_words_not_registered():
    """clear/failed 不做（§6.21 拍板）——两词不产生 CLEAR 条件（ASCII 残片
    落到评级单字母条件是 §6.20 既有边界，非 CLEAR 型即守成立）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    for word in ("clear", "failed"):
        parsed = combo.parse_chu_combo(word)
        assert parsed is None or all(
            c.ctype is not combo.ChuCondType.CLEAR for c in parsed
        )


def test_clear_family_inclusive():
    """CLEAR 包含式 严到宽：天地 ⊇ 绝 ⊇ 勇 ⊇ hard（徽章汉字锚定 §6.23）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuClearType

    tian = combo.parse_chu_combo("天地")[0]
    jue = combo.parse_chu_combo("绝")[0]
    yong = combo.parse_chu_combo("勇")[0]
    hard = combo.parse_chu_combo("hard")[0]
    cat = _score(3, 3, 1_000_000, clear=ChuClearType.CATASTROPHY)
    ab = _score(3, 3, 1_000_000, clear=ChuClearType.ABSOLUTE)
    br = _score(3, 3, 1_000_000, clear=ChuClearType.BRAVE)
    ha = _score(3, 3, 1_000_000, clear=ChuClearType.HARD)
    cl = _score(3, 3, 900_000, clear=ChuClearType.CLEAR)
    fail = _score(3, 3, 500_000, clear=ChuClearType.FAILED)
    # 天地 = 仅 CATASTROPHY
    assert tian.record(cat)
    assert not tian.record(ab)
    # 绝 ⊇ 天地；勇 ⊇ 绝；hard ⊇ 勇；clear/failed 不入任何档
    assert jue.record(cat)
    assert jue.record(ab)
    assert not jue.record(br)
    assert yong.record(cat)
    assert yong.record(br)
    assert not yong.record(ha)
    assert hard.record(ha)
    assert not hard.record(cl)
    assert not hard.record(fail)
    assert not jue.record(fail)


@pytest.mark.parametrize(
    ("text", "rank"),
    [
        ("sss+", "SSSP"),
        ("sssp", "SSSP"),
        ("ss+", "SSP"),
        ("ssp", "SSP"),
        ("sss", "SSS"),
        ("ss", "SS"),
        ("s+", "SP"),
        ("sp", "SP"),
        ("s", "S"),
        ("aaa", "AAA"),
        ("aa", "AA"),
        ("a", "A"),
        ("bbb", "BBB"),
        ("bb", "BB"),
        ("b", "B"),
        ("c", "C"),
        ("d", "D"),
    ],
)
def test_parse_rate_words(text: str, rank: str):
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    conds = combo.parse_chu_combo(text)
    assert conds is not None
    assert [c.ctype for c in conds] == [combo.ChuCondType.RATE]
    assert conds[0].value[0].name == rank
    assert conds[0].value[1] is False  # 默认 ≥ 档


def test_parse_rate_exact_modifier():
    """纯/仅绑定紧邻评级词 → 精确档（== 档）；落单残片忽略。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    conds = combo.parse_chu_combo("纯sss")
    assert conds is not None
    assert len(conds) == 1
    assert conds[0].value == (combo.parse_chu_combo("sss")[0].value[0], True)
    assert conds[0].label == "SSS纯"
    conds = combo.parse_chu_combo("仅d")
    assert conds is not None
    assert conds[0].value[1] is True
    # 落单「纯」无评级词 → 残片忽略（零条件静默）
    assert combo.parse_chu_combo("纯") is None


def test_rate_inclusive_by_official_thresholds():
    """评级 ≥ 档按官方阈值（enums.rank_of_score 单源）：s = score ≥ 975000。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    s_cond = combo.parse_chu_combo("s")[0]
    assert s_cond.record(_score(3, 3, 975_000))
    assert not s_cond.record(_score(3, 3, 974_999))
    sssp_cond = combo.parse_chu_combo("sss+")[0]
    assert sssp_cond.record(_score(3, 3, 1_009_000))
    assert not sssp_cond.record(_score(3, 3, 1_008_999))
    # 纯 sss：恰好 SSS（1007500 ≤ score < 1009000）
    pure = combo.parse_chu_combo("纯sss")[0]
    assert pure.record(_score(3, 3, 1_007_500))
    assert not pure.record(_score(3, 3, 1_009_000))
    assert not pure.record(_score(3, 3, 1_007_499))


def test_rate_display_matches_render_table():
    """评级显示名与渲染层 ``b50._RANK_DISPLAY`` 同表（两处本地维护的一致性
    守护——纯库不 import 渲染）。"""
    from nonebot_plugin_awmc_helper.core.render.chu import b50
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    assert combo.RATE_DISPLAY == b50._RANK_DISPLAY


# ---------------------------------------------------------------------------
# 误触发防护（§6.20 继承舞萌）
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["1350", "650", "13.50", "13.550", "2024", "13+"])
def test_parse_pure_numbers_silent(text: str):
    """纯数字整串（含小数与 +）一律静默——以 50 结尾的数字不是查询。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    assert combo.parse_chu_combo(text) is None


@pytest.mark.parametrize("text", ["", "干饭去不吃50", "你把所有版本打一遍"])
def test_parse_zero_conditions_or_unmatched_han_silent(text: str):
    """零条件与含未识别汉字整串静默（整串条件词口径）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    assert combo.parse_chu_combo(text) is None


def test_parse_ascii_fragment_tolerated():
    """英文/数字残渣不拒（「aj 」尾随空格类）——ASCII 未匹配跳过；
    matcher 剥尾缀后的条件串不含 50（松匹配捕获组边界）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    conds = combo.parse_chu_combo("aj ")
    assert conds is not None
    assert [c.key for c in conds] == ["aj_all"]
    conds = combo.parse_chu_combo("z aj")
    assert conds is not None
    assert [c.key for c in conds] == ["aj_all"]


def test_suffix_like_digits_become_level_cond():
    """条件串内意外数字（如双写 50 的「紫5050」误剥形态）按标级条件处理 →
    谱面集空文案终止（标级域 1–15 无 50，不静默不改语义——与舞萌
    「99级→空集」同规）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    conds = combo.parse_chu_combo("紫50")
    assert conds is not None
    assert [c.ctype for c in conds] == [combo.ChuCondType.DIFF, combo.ChuCondType.LEVEL]


# ---------------------------------------------------------------------------
# 侧别（§6.24 复用 ongeki_titles 机制）
# ---------------------------------------------------------------------------


@pytest.fixture
def ongeki_titles(monkeypatch):
    """注入音击标题集（真实原型：GEMINI -M- / Starlight Disco 为音击出身
    ——快照音击舞萌分类两条宿主行；归一算法与 core.songdb.norm_title 同规）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    combo.set_ongeki_titles(frozenset({"gemini-m-", "starlightdisco"}))
    yield
    combo.set_ongeki_titles(frozenset())


def test_side_predicate_split(ongeki_titles, catalog):
    """音击舞萌大类二分：norm_title ∈ 集合 → 音击，否则舞萌（（构造）舞萌侧
    行补位——快照音击舞萌两条均为音击出身、无舞萌侧原型）；非大类分类两侧
    都不命中。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo
    from nonebot_plugin_awmc_helper.core.games.chunithm.fusion import ChuSongData

    ong = combo.parse_chu_combo("音击")[0]
    mai = combo.parse_chu_combo("舞萌")[0]

    # 快照真实原型：608 GEMINI -M- / 408 Starlight Disco（音击舞萌、WE 宿主行）
    rows = _rows(catalog)
    assert {r.id for r in rows if ong.chart(r, r.charts[0])} == {608, 408}
    assert not any(mai.chart(r, r.charts[0]) for r in rows)

    # （构造）舞萌侧行：大类内未命中集合 → 舞萌侧
    mai_row = ChuSongData(
        id=99001, title="Test Mai Song（构造）", artist="（构造）", genre_cn="音击舞萌"
    )
    ong_row = ChuSongData(
        id=99002, title="GEMINI -M-", artist="（构造）", genre_cn="音击舞萌"
    )
    other_row = ChuSongData(
        id=99003, title="B.B.K.K.B.K.K.", artist="（构造）", genre_cn="其他游戏"
    )
    assert mai.chart(mai_row, [])
    assert not ong.chart(mai_row, [])
    assert ong.chart(ong_row, [])
    assert not mai.chart(ong_row, [])
    assert not mai.chart(other_row, [])
    assert not ong.chart(other_row, [])


def test_side_empty_set_degrades(catalog):
    """集合未注入（冷启动断网）：音击 = 空集、舞萌 = 大类全部
    （舞萌 combo 断网降级同规）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    combo.set_ongeki_titles(frozenset())
    ong = combo.parse_chu_combo("音击")[0]
    mai = combo.parse_chu_combo("舞萌")[0]
    gy_rows = [
        r
        for r in _rows(catalog)
        if combo.norm_text(r.genre_cn or r.genre_jp or "") in combo._ONGEKI_GENRE
    ]
    assert gy_rows
    assert all(not ong.chart(r, r.charts[0]) for r in gy_rows)
    assert all(mai.chart(r, r.charts[0]) for r in gy_rows)


# ---------------------------------------------------------------------------
# 执行器：形态二分 / 键集过滤 / 空集点破
# ---------------------------------------------------------------------------


def test_run_combo_chart_cond_flat(catalog):
    """含谱面类条件 → 平铺：难度切片只列对应难度成绩、「有多少成就列多少」
    （谱面键集只过滤成绩，绝不产生未游玩行）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    rows = _rows(catalog)
    scores = [
        _score(3, 3, 1_008_000, rating=16.05),
        _score(3, 2, 1_005_000, rating=15.15),
        _score(6, 3, 1_000_000, rating=14.32),
    ]
    # 红（EXPERT）切片：键集 = 全库 EXPERT 谱 → 成绩只留 level_index 2
    result = combo.run_chu_combo(combo.parse_chu_combo("红"), rows, scores)
    assert isinstance(result, combo.ChuComboResult)
    assert result.flat is True
    assert [(s.id, s.level_index) for s in result.scores] == [(3, 2)]

    # 紫（MASTER）切片 + 新曲（24000）：跨型 AND → 只有 2816 的 MASTER 键
    result = combo.run_chu_combo(combo.parse_chu_combo("新曲紫"), rows, scores)
    assert isinstance(result, combo.ChuComboResult)
    assert result.scores == []  # 成绩没打 2816 → 空组装（空槽卡，非错误）

    scores2 = [
        _score(2816, 3, 1_008_500, rating=16.35),
        _score(2816, 2, 1_006_000, rating=15.75),
        _score(3, 3, 1_008_000, rating=16.05),  # 旧曲不在新曲键集
    ]
    # 新曲紫 = 2816 的 MASTER 键（单键）——EXPERT 成绩不在此键集
    result = combo.run_chu_combo(combo.parse_chu_combo("新曲紫"), rows, scores2)
    assert isinstance(result, combo.ChuComboResult)
    assert [(s.id, s.level_index) for s in result.scores] == [(2816, 3)]
    assert result.total_rating == pytest.approx(16.35)
    # 新曲（无难度）→ 2816 两张谱面成绩按 rating 降序
    result = combo.run_chu_combo(combo.parse_chu_combo("新曲"), rows, scores2)
    assert isinstance(result, combo.ChuComboResult)
    assert [s.level_index for s in result.scores] == [3, 2]  # rating 降序
    assert result.total_rating == pytest.approx(16.35 + 15.75)


def test_run_combo_record_only_split(catalog):
    """纯成绩类条件 → 拆分旧30+新20：新侧 = 当前批次（24000）、不足留白。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    rows = _rows(catalog)
    # id 2816（RE Aoharu）= 24000 新批次；id 3 = 10000 旧曲
    scores = [
        _score(2816, 3, 1_009_500, rating=17.05),
        _score(3, 3, 1_007_600, rating=15.55),
        _score(3, 2, 1_005_000, rating=14.85),  # S 线下，sss 条件不命中
    ]
    conds = combo.parse_chu_combo("sss")
    result = combo.run_chu_combo(conds, rows, scores)
    assert isinstance(result, combo.ChuComboResult)
    assert result.flat is False
    assert [s.id for s in result.new_scores] == [2816]
    assert [s.id for s in result.old_scores] == [3]
    # 合计 = 所列成绩 rating 和
    assert result.total_rating == pytest.approx(17.05 + 15.55)


def test_run_combo_record_only_split_caps(catalog):
    """拆分上限：旧 30 / 新 20，超量截断按 rating 降序留前。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuFullComboType

    rows = _rows(catalog)
    old_scores = [
        _score(
            3, 2, 1_000_000 + i, rating=10.0 + i / 100, full_combo=ChuFullComboType.FC
        )
        for i in range(35)
    ]
    new_scores = [
        _score(
            2816,
            2,
            1_000_000 + i,
            rating=12.0 + i / 100,
            full_combo=ChuFullComboType.FC,
        )
        for i in range(25)
    ]
    conds = combo.parse_chu_combo("fc")
    result = combo.run_chu_combo(conds, rows, old_scores + new_scores)
    assert isinstance(result, combo.ChuComboResult)
    assert len(result.old_scores) == 30
    assert len(result.new_scores) == 20
    # 留的是 rating 最高的前段
    assert result.old_scores[0].rating == pytest.approx(10.0 + 34 / 100)
    assert result.new_scores[0].rating == pytest.approx(12.0 + 24 / 100)


def test_run_combo_empty_charts_hint(catalog):
    """谱面集空：版本∩世代/新曲矛盾点破；无静态矛盾 → 素文案。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    rows = _rows(catalog)
    # 无印 ∩ 新曲 = 空集且可静态点破
    result = combo.run_chu_combo(combo.parse_chu_combo("无印新曲"), rows, [])
    assert isinstance(result, combo.ChuComboEmpty)
    assert "无印" in result.message
    assert "新曲" in result.message
    # SUN（新框版本）∩ 旧框 = 空集点破
    result = combo.run_chu_combo(combo.parse_chu_combo("sun旧框"), rows, [])
    assert isinstance(result, combo.ChuComboEmpty)
    assert "SUN" in result.message
    assert "旧框" in result.message
    # 无静态矛盾的一般空集（新曲 ∩ 黑——快照 2816 无 ULTIMA）：素文案
    result = combo.run_chu_combo(combo.parse_chu_combo("新曲黑"), rows, [])
    assert isinstance(result, combo.ChuComboEmpty)
    assert result.message == "没有符合条件的谱面"


def test_run_combo_we_cond(catalog):
    """WE 条件：默认排除 WE 成绩、we 在场 = 仅 WE（谱面键 we_id/宿主双注册）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    rows = _rows(catalog)
    # 快照 id 3 有 WE「戻」谱（we_id 8020 挂宿主）
    normal = _score(3, 3, 1_008_000, rating=16.05)
    we = _score(3, 5, 1_005_000, rating=0.0, id=8020)
    we_host_key = _score(3, 5, 1_005_000, rating=0.0)  # 成绩 id = 宿主 id 形态

    # 纯成绩条件：WE 成绩默认排除
    result = combo.run_chu_combo(combo.parse_chu_combo("sss"), rows, [normal, we])
    assert isinstance(result, combo.ChuComboResult)
    assert all(s.level_index != 5 for s in result.scores)

    # we 条件：仅 WE 成绩（we_id 形态）
    result = combo.run_chu_combo(combo.parse_chu_combo("we"), rows, [normal, we])
    assert isinstance(result, combo.ChuComboResult)
    assert result.flat is True  # we 是谱面类 → 平铺
    assert [s.id for s in result.scores] == [8020]

    # we 条件：宿主 id 形态成绩键同样命中（双注册防御）
    result = combo.run_chu_combo(
        combo.parse_chu_combo("we"), rows, [normal, we_host_key]
    )
    assert isinstance(result, combo.ChuComboResult)
    assert [s.level_index for s in result.scores] == [5]


def test_run_combo_cross_type_and(catalog):
    """跨型 AND：紫 + sss+（难度 ∩ 评级档）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    rows = _rows(catalog)
    scores = [
        _score(3, 2, 1_009_500, rating=17.05),  # sss+ 但难度不匹配（EXPERT）
        _score(3, 3, 1_009_500, rating=17.05),  # 紫 sss+（命中）
        _score(3, 3, 999_000, rating=13.85),  # 紫 但不到 sss+
    ]
    conds = combo.parse_chu_combo("紫sss+")
    result = combo.run_chu_combo(conds, rows, scores)
    assert isinstance(result, combo.ChuComboResult)
    assert [s.score for s in result.scores] == [1_009_500]


def test_cun_kill_disjoint_cross_and(catalog):
    """寸 ∧ 名刀区间构造性不交（距线侧 ↔ 过线侧）→ 组合查询成绩集空、
    照常出空槽卡（非错误；舞萌两条件同构不交）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    rows = _rows(catalog)
    scores = [_score(3, 3, 999_950), _score(3, 3, 1_000_050)]
    result = combo.run_chu_combo(combo.parse_chu_combo("寸名刀"), rows, scores)
    assert isinstance(result, combo.ChuComboResult)
    assert result.scores == []


# ---------------------------------------------------------------------------
# 寸 / 名刀（§6.25）
# ---------------------------------------------------------------------------


def test_cun_ranges_and_sort():
    """寸三段：距百万/SSS+/AJC 不足 100（上端开——AJC 不归寸）；分数降序。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    cond = combo.parse_chu_combo("寸")[0]
    assert cond.sort_key is not None
    in_range = [
        _score(3, 3, 999_900),  # 百万寸下界（含）
        _score(3, 3, 999_899),  # 不足
        _score(3, 3, 1_000_000),  # 线值不归寸（归名刀）
        _score(3, 3, 1_008_900),  # SSS+ 寸
        _score(3, 3, 1_008_899),
        _score(3, 3, 1_009_000),  # 归名刀
        _score(3, 3, 1_009_900),  # 理论寸
        _score(3, 3, 1_009_899),
        _score(3, 3, 1_010_000),  # AJC 本身不归寸（上端开）
    ]
    hits = [s for s in in_range if cond.record(s)]
    assert [s.score for s in hits] == [999_900, 1_008_900, 1_009_900]
    # 排序覆盖：分数降序
    ordered = sorted(hits, key=cond.sort_key, reverse=True)
    assert [s.score for s in ordered] == [1_009_900, 1_008_900, 999_900]


def test_kill_ranges_and_sort():
    """名刀两段：刚过线不足 100；AJC 不归刀；超出量升序。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    cond = combo.parse_chu_combo("名刀")[0]
    in_range = [
        _score(3, 3, 1_000_000),  # 百万刀（超出 0）
        _score(3, 3, 1_000_099),  # 百万刀（超出 99）
        _score(3, 3, 1_000_100),  # 超出 100 → 出段
        _score(3, 3, 999_999),  # 未过线（归寸）
        _score(3, 3, 1_009_000),  # SSS+ 刀（超出 0）
        _score(3, 3, 1_009_100),  # 出段
        _score(3, 3, 1_010_000),  # AJC 不归刀
    ]
    hits = [s for s in in_range if cond.record(s)]
    assert [s.score for s in hits] == [1_000_000, 1_000_099, 1_009_000]
    # 排序覆盖：超出量升序（统一「越大越前」取负 → 超出小者在前）
    ordered = sorted(hits, key=cond.sort_key, reverse=True)
    assert [s.score for s in ordered] == [1_000_000, 1_009_000, 1_000_099]


def test_sort_override_last_declared_wins():
    """排序覆盖取最后声明者（舞萌 §9.0 同规）：寸名刀同写 → 名刀排序生效。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    conds = combo.parse_chu_combo("寸名刀")
    assert [c.ctype for c in conds] == [combo.ChuCondType.CUN, combo.ChuCondType.KILL]
    sort_key = next(
        (c.sort_key for c in reversed(conds) if c.sort_key is not None), None
    )
    # 名刀键 = -超出量（1_000_050 超出 50）
    assert sort_key(_score(3, 3, 1_000_050)) == -50
    assert sort_key(_score(3, 3, 1_009_000)) == 0


def test_cun_kill_score_query_end_to_end(catalog):
    """寸50 端到端：纯成绩类 → 拆分形态、区间过滤、默认线宽 100。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    rows = _rows(catalog)
    scores = [
        _score(3, 3, 999_950, rating=15.0),
        _score(3, 2, 1_008_950, rating=14.8),
        _score(3, 3, 999_000, rating=13.9),  # 非寸
    ]
    result = combo.run_chu_combo(combo.parse_chu_combo("寸"), rows, scores)
    assert isinstance(result, combo.ChuComboResult)
    assert result.flat is False
    assert sorted(s.score for s in result.scores) == [999_950, 1_008_950]


# ---------------------------------------------------------------------------
# 谱师动态注册（复用舞萌 designer 机制）
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _bare_designer_rules():
    """本文件全部用例在**裸谱师规则表**上起步（对齐 test_core_combo 同名
    fixture——``_EXTRA_RULES`` 是进程级状态，xdist 按用例交错分派）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    combo.set_designer_rules(())
    yield
    combo.set_designer_rules(())


def test_designer_rules_and_match(catalog):
    """谱师实名动态注册：归一包含式、合作符 ×/✕ 拆分、≥2 字才注册。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    # 快照谱师：ロシェ＠ペンギン / Jack / Techno Kitchen / チャン@DP皆伝 …
    designers = {
        c.note_designer for r in _rows(catalog) for c in r.charts if c.note_designer
    }
    combo.set_designer_rules(combo.designer_rules_of(designers))
    for name in ("Jack", "jack", "JACK"):
        conds = combo.parse_chu_combo(name)
        assert conds is not None
        assert conds[0].ctype is combo.ChuCondType.DESIGNER

    # 合作符拆分注册（（构造）合作串演示机制）：「A×B」拆出原子各自可达
    combo.set_designer_rules(combo.designer_rules_of({"ロシェ＠ペンギン×下田榴"}))
    conds = combo.parse_chu_combo("下田榴")
    assert conds is not None
    assert conds[0].ctype is combo.ChuCondType.DESIGNER

    # 单字实名不注册（与难度色/评级单字词碰撞）；未注册名不产生 DESIGNER
    # 条件（「Jack」退化为评级单字母条件是 §6.20 既有边界，非 DESIGNER 即守成立）
    assert combo.designer_rules_of({"翠"}) == ()
    combo.set_designer_rules(())
    parsed = combo.parse_chu_combo("Jack")
    assert parsed is None or all(
        c.ctype is not combo.ChuCondType.DESIGNER for c in parsed
    )


def test_designer_chart_predicate(catalog):
    """谱师谓词：归一包含式，命中实名所在谱面。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    cond = combo._designer_cond("Techno Kitchen")
    row = next(r for r in _rows(catalog) if r.id == 3)
    chart_roche = next(c for c in row.charts if c.note_designer == "ロシェ＠ペンギン")
    chart_tk = next(c for c in row.charts if c.note_designer == "Techno Kitchen")
    assert not cond.chart(row, chart_roche)
    assert cond.chart(row, chart_tk)


# ---------------------------------------------------------------------------
# 组装细节与展示
# ---------------------------------------------------------------------------


def test_conds_title_normalized():
    """条件显示串：label 规范化名 · 连接（絶→绝、二次元→流行动漫）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    conds = combo.parse_chu_combo("絶二次元")
    assert conds is not None
    assert combo.conds_title(conds) == "绝·流行动漫"


def test_parse_dedup_same_type():
    """同型同键去重保持解析顺序（sun sun → 单条）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    conds = combo.parse_chu_combo("sun sun")
    assert conds is not None
    assert len(conds) == 1


def test_parse_we_word():
    """we 词只收英文双字母（§6.21）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    conds = combo.parse_chu_combo("we")
    assert conds is not None
    assert [c.ctype for c in conds] == [combo.ChuCondType.WE]
    conds = combo.parse_chu_combo("WE")
    assert conds is not None
    assert conds[0].ctype is combo.ChuCondType.WE


def test_default_sort_rating_desc_and_flat_cap(catalog):
    """默认排序 = 单曲 rating 降序；平铺 top50 满卡上限 50。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    rows = _rows(catalog)
    # we 条件平铺 + 60 条 WE 成绩（we_id 8020 挂宿主 id 3）
    scores = [
        _score(3, 5, 900_000 + i, rating=1.0 + i / 100, id=8020) for i in range(60)
    ]
    result = combo.run_chu_combo(combo.parse_chu_combo("we"), rows, scores)
    assert isinstance(result, combo.ChuComboResult)
    assert len(result.scores) == 50
    ratings = [s.rating for s in result.scores]
    assert ratings == sorted(ratings, reverse=True)


def test_norm_text_matches_songdb_norm_title():
    """文字归一与 core.songdb.norm_title 同算法（侧别集逐键对齐的依据）。"""
    from nonebot_plugin_awmc_helper.core.songdb import norm_title
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo

    for title in (
        "GEMINI -M-",
        "Starlight Disco",
        "Ｂ．Ｂ．Ｋ．Ｋ．",
        "タイガーランペイジ",
    ):
        assert combo.norm_text(title) == norm_title(title)
