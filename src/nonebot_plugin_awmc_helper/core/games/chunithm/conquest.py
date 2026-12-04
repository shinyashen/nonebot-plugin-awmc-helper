"""版本制霸称号（バージョンコンプリート称号，C3 表格域补做）：版本完成表
与进度总览的纯库口径。

三档制霸（官方 ``<completeData>`` 条件，mate v2.50.00 dump 档案 §2）：
**SPIRIT OF**（银，全谱面 RANK S）、**TRIBUTE OF**（将，全谱面 RANK SSS）、
**LEGEND OF**（神，全谱面 ALL JUSTICE）——官方精绘横牌 608×72 × ORIGIN~
X-VERSE 20 代共 60 张（``static/chu/ui/version_conquest/``，档位字与
金/彩别名 2026-12-04 用户拍板）。达成范围按官方口径 = **MASTER 及以下
四难度**（BAS/ADV/EXP/MAS，不含 ULTIMA/WE——官方公告「各バージョンの
MASTER 以下全譜面で…」，中二 Fandom/攻略 Wiki 同口径）。

指令形态对齐舞萌牌单（``<版本><牌种>完成表/进度``）：**版本字必带**
（「中二X-VERSE银完成表」「中二verse神进度」）；裸档位字（如「S完成表」）
不命中、落回既有评级条件完成表，行为零回归。

纯库零 IO（D1）：成绩/曲库由调用方装配（CN 视图曲行 + 全量成绩键表）。
"""

from dataclasses import dataclass

from .combo import VERSION_WORDS
from .enums import (
    ChuRankType,
    ChuClearType,
    ChuDifficulty,
    ChuFullComboType,
    rank_of_score,
)
from .fusion import ChuSongData, ChuChartData
from .models import ChuScore

MASTER_AND_BELOW: "frozenset[ChuDifficulty]" = frozenset(
    {
        ChuDifficulty.BASIC,
        ChuDifficulty.ADVANCED,
        ChuDifficulty.EXPERT,
        ChuDifficulty.MASTER,
    }
)
"""制霸达成范围（官方口径）：MASTER 及以下四难度，不含 ULTIMA/WE。"""


# ---------------------------------------------------------------- 20 代冻结表
# ORIGIN~X-VERSE 与 CN 版本码一一对应（国服当前止于 X-VERSE；X-VERSE-X/Mate
# 尚无国服码，官方亦未出制霸牌）。trophy id / 文件名_slug 取自 mate dump
# ``version_complete_catalog.json``（chunithm-mate-assets.md §2.2 全量档案，
# 2026-12-03 逐张核验无占位图）——新世代制霸牌按同档案增量续表。


@dataclass(frozen=True)
class ConquestGen:
    """单代制霸档案：CN 批次码 ↔ 官方三档 trophy id / 牌文件。"""

    code: int
    """CN 批次码（谱面级 ``version_cn`` 同空间）。"""

    gen_no: int
    """代序号（1–20；版本 Logo ``static/chu/version/{nn:02d}.png`` 同序）。"""

    slug: str
    """牌文件名代名段（``{id:05d}_{tier}_of_{slug}.png``）。"""

    spirit_id: int
    """SPIRIT OF（银）trophy id。"""

    tribute_id: int
    """TRIBUTE OF（将）trophy id。"""

    legend_id: int
    """LEGEND OF（神）trophy id。"""


CONQUEST_VERSIONS: "tuple[ConquestGen, ...]" = (
    ConquestGen(10000, 1, "origin", 8754, 8755, 8756),
    ConquestGen(10500, 2, "origin_plus", 8757, 8758, 8759),
    ConquestGen(11000, 3, "air", 8760, 8761, 8762),
    ConquestGen(11500, 4, "air_plus", 8763, 8764, 8765),
    ConquestGen(12000, 5, "star", 8766, 8767, 8768),
    ConquestGen(12500, 6, "star_plus", 8769, 8770, 8771),
    ConquestGen(13000, 7, "amazon", 8772, 8773, 8774),
    ConquestGen(13500, 8, "amazon_plus", 8775, 8776, 8777),
    ConquestGen(14000, 9, "crystal", 8778, 8779, 8780),
    ConquestGen(14500, 10, "crystal_plus", 8781, 8782, 8783),
    ConquestGen(15000, 11, "paradise", 8784, 8785, 8786),
    ConquestGen(15500, 12, "paradise_lost", 8787, 8788, 8789),
    ConquestGen(20000, 13, "new", 8790, 8791, 8792),
    ConquestGen(20500, 14, "new_plus", 8793, 8794, 8795),
    ConquestGen(21000, 15, "sun", 8796, 8797, 8798),
    ConquestGen(21500, 16, "sun_plus", 8799, 8800, 8801),
    ConquestGen(22000, 17, "luminous", 8802, 8803, 8804),
    ConquestGen(22500, 18, "luminous_plus", 8805, 8806, 8807),
    ConquestGen(23000, 19, "verse", 9705, 9706, 9707),
    ConquestGen(24000, 20, "x_verse", 9715, 9716, 9717),
)

_GEN_BY_CODE: "dict[int, ConquestGen]" = {g.code: g for g in CONQUEST_VERSIONS}


def conquest_gen(code: int) -> ConquestGen | None:
    """CN 批次码 → 代档案（未知码 None——国服跟进新代前无牌可贴）。"""
    return _GEN_BY_CODE.get(code)


# ---------------------------------------------------------------- 三档定义


@dataclass(frozen=True)
class ConquestTier:
    """制霸档位：档位字/英文 label/官方条件词（条件行文案）+ 判定键。"""

    key: str
    """判定键（spirit / tribute / legend）。"""

    char: str
    """档位字（用户拍板 2026-12-04：银 / 将 / 神）。"""

    label: str
    """官方称号档名（SPIRIT / TRIBUTE / LEGEND）。"""

    official_rank: str
    """官方条件词（条件行「…谱面 RANK xx」；神档为 AJ）。"""


SPIRIT = ConquestTier("spirit", "银", "SPIRIT", "S")
TRIBUTE = ConquestTier("tribute", "将", "TRIBUTE", "SSS")
LEGEND = ConquestTier("legend", "神", "LEGEND", "AJ")

_CONQUEST_TIERS: "dict[str, ConquestTier]" = {
    t.key: t for t in (SPIRIT, TRIBUTE, LEGEND)
}

_TIER_WORDS: "dict[str, str]" = {
    "s": "spirit",
    "银": "spirit",
    "sss": "tribute",
    "将": "tribute",
    "金": "tribute",
    "aj": "legend",
    "神": "legend",
    "彩": "legend",
}
"""档位词 → 判定键（英文词 + 档位字 + 金/彩别名，2026-12-04 用户拍板）。"""


# ---------------------------------------------------------------- 指令解析


@dataclass(frozen=True)
class ConquestQuery:
    """制霸指令解析产物：版本 × 档位。

    ``code=None`` = 日服领先代**预览查询**（国服未开代、官方制霸牌未出，
    舞萌「未」牌同构——出日服视图 0 完成预览、不计达成；中二版本名确定，
    无需舞萌式占位代替字）。
    """

    code: "int | None"
    """CN 批次码（预览查询 None——落雪无该代码）。"""

    version_display: str
    """版本显示名（词表规范名，如 X-VERSE / PARADISE LOST / 无印）。"""

    tier: ConquestTier
    """制霸档位。"""

    jp_gen_no: "int | None" = None
    """日服代序（预览查询用——版本 Logo ``{nn:02d}.png`` 直取）。"""

    jp_status: "str | None" = None
    """日服世代状态（预览查询通知文案：前代 / 现行）。"""

    @property
    def is_preview(self) -> bool:
        return self.code is None

    @property
    def gen(self) -> "ConquestGen | None":
        return conquest_gen(self.code) if self.code is not None else None

    @property
    def logo_nn(self) -> "int | None":
        """版本 Logo 代序（正牌 = 代档案；预览 = 日服代序）。"""
        if self.code is None:
            return self.jp_gen_no
        gen = self.gen
        return gen.gen_no if gen is not None else None

    @property
    def trophy_id(self) -> "int | None":
        gen = self.gen
        if gen is None:
            return None
        return {
            "spirit": gen.spirit_id,
            "tribute": gen.tribute_id,
            "legend": gen.legend_id,
        }[self.tier.key]

    @property
    def plate_rel(self) -> "str | None":
        """制霸牌素材相对路径（``static/chu/ui/`` 下；牌未发放/未知代
        None——调用方转色字纯文本称号）。"""
        tid = self.trophy_id
        gen = self.gen
        if tid is None or gen is None:
            return None
        return f"version_conquest/{tid:05d}_{self.tier.key}_of_{gen.slug}.png"

    @property
    def cond_text(self) -> str:
        """条件行文案（定稿场景②：「官方图片称号 (ID nnnn) · VERSE 全曲
        BASIC~MASTER 谱面 RANK SSS」）。"""
        tid = self.trophy_id
        tid_part = f" (ID {tid})" if tid is not None else ""
        return (
            f"官方图片称号{tid_part} · {self.version_display} "
            f"全曲 BASIC~MASTER 谱面 RANK {self.tier.official_rank}"
        )


UNRELEASED_GEN_WORDS: "dict[str, tuple[str, str, int]]" = {
    "xvx": ("X-VERSE-X", "前代", 21),
    "xversex": ("X-VERSE-X", "前代", 21),
    "mate": ("Mate", "现行", 22),
}
"""日服领先代词 → (代显示名, 日服世代状态, 日服代序)（2026-12-04 用户
确认：Mate 的前一版本就是 X-VERSE-X；xvx = X-VERSE-X 缩写——初版曾误
收为 X-VERSE 简称致「xvx将完成表」出正牌表，真机纠正）。国服未开该代（落雪全量实勘：最大
码 24000 无 24500，24000 批仅混入 2 曲 X-VERSE-X 首发曲），官方制霸牌亦
未出——**牌随版本完结隔代发放**（v2.45 xversex 基座最新只到 VERSE 牌，
mate v2.50 新增的恰是上上代 X-VERSE 牌；X-VERSE-X 牌待 Mate 之后版本入
库）。命中 → 预览查询（日服视图 0 完成预览、不计达成；版本名确定故无需
舞萌式占位代替字，2026-12-04 真机缺口「xversex银完成表」不响应）。"""


def _norm_query(text: str) -> str:
    """指令形状归一（小写、剥空格/连字符/中点）。"""
    return (
        text.strip()
        .lower()
        .replace(" ", "")
        .replace("-", "")
        .replace("·", "")
        .replace("・", "")
    )


def parse_conquest_query(text: str) -> ConquestQuery | None:
    """制霸指令形状解析：``<版本词><档位词>``（版本字必带）。

    归一（小写、剥空格/连字符/中点）后**尾 token 最长优先**匹配档位词，
    余部查版本词——可查批次（:data:`~.combo.VERSION_WORDS`）出正牌表；
    日服领先代（xvx/xversex/mate，:data:`UNRELEASED_GEN_WORDS`）出
    ``code=None`` 预览查询；「13sss」「ajc」「裸银」等不命中返回 None，
    调用方落回条件链（零回归）。
    """
    norm = _norm_query(text)
    for word in sorted(_TIER_WORDS, key=len, reverse=True):
        if not norm.endswith(word):
            continue
        ver = norm[: -len(word)]
        if not ver:
            continue
        tier = _CONQUEST_TIERS[_TIER_WORDS[word]]
        if ver in VERSION_WORDS:
            code, display = VERSION_WORDS[ver]
            return ConquestQuery(code=code, version_display=display, tier=tier)
        hit = UNRELEASED_GEN_WORDS.get(ver)
        if hit is not None:
            display, status, gen_no = hit
            return ConquestQuery(
                code=None,
                version_display=display,
                tier=tier,
                jp_gen_no=gen_no,
                jp_status=status,
            )
    return None


# ---------------------------------------------------------------- 曲集与判定


def conquest_entries(
    rows: "list[ChuSongData]", code: int
) -> "list[tuple[ChuSongData, ChuChartData]]":
    """版本制霸曲集（逐谱面视图，页头四难度格统计用）：CN 视图 ∩ 批次码
    ∩ MASTER 及以下（官方口径，ULTIMA/WE 不参与）。"""
    out: "list[tuple[ChuSongData, ChuChartData]]" = []
    for row in rows:
        if not row.is_cn:
            continue
        for chart in row.charts:
            if chart.is_we or chart.difficulty not in MASTER_AND_BELOW:
                continue
            if chart.version_cn == code:
                out.append((row, chart))
    return out


def conquest_song_entries(
    rows: "list[ChuSongData]", code: int
) -> "list[tuple[ChuSongData, dict[ChuDifficulty, ChuChartData]]]":
    """版本制霸曲集（**每曲一槽**，舞萌牌单完成表同构——排列取 MASTER）：
    CN 视图 ∩ 批次码，谱面域 = MASTER 及以下四难度；格的分组（MASTER
    标级）/排序（MASTER 定数降序）/盖章代表均为 MASTER 槽，四难度达成
    态由页头难度格与格内达成点表达。"""
    out: "list[tuple[ChuSongData, dict[ChuDifficulty, ChuChartData]]]" = []
    for row in rows:
        if not row.is_cn:
            continue
        charts = {
            c.difficulty: c
            for c in row.charts
            if not c.is_we and c.difficulty in MASTER_AND_BELOW and c.version_cn == code
        }
        if ChuDifficulty.MASTER in charts:
            out.append((row, charts))
    return out


def song_conquest_dots(
    charts: "dict[ChuDifficulty, ChuChartData]",
    score_of,
    tier_key: str,
) -> "list[int]":
    """单曲四难度达成点槽位（舞萌牌单同构：达标的每个难度槽一枚点）；
    ``score_of(chart) -> ChuScore | None`` 由调用方注入查表。"""
    return [
        diff.value
        for diff in (
            ChuDifficulty.BASIC,
            ChuDifficulty.ADVANCED,
            ChuDifficulty.EXPERT,
            ChuDifficulty.MASTER,
        )
        if diff in charts and conquest_achieved(score_of(charts[diff]), tier_key)
    ]


def conquest_achieved(score: "ChuScore | None", tier_key: str) -> bool:
    """单谱面制霸达成判定（FAILED 一票否决）。

    - 银：评级 ≥ S（≥975,000，官方 ``scoreRank=8``）；
    - 将：评级 ≥ SSS（≥1,007,500，``scoreRank=10``）；
    - 神：ALL JUSTICE（``full_combo`` AJ/AJC；字段缺席按 ≥1,010,000 兜底
      ——水鱼口径成绩无连击字段的防窄）。
    """
    if score is None or score.clear == ChuClearType.FAILED:
        return False
    if tier_key == "legend":
        if score.full_combo in (ChuFullComboType.AJ, ChuFullComboType.AJC):
            return True
        return score.full_combo is None and score.score >= 1_010_000
    rank = score.rank or rank_of_score(score.score)
    order = list(ChuRankType)
    tier_rank = ChuRankType.SSS if tier_key == "tribute" else ChuRankType.S
    return order.index(rank) <= order.index(tier_rank)


def legend_circle_key(score: "ChuScore | None") -> "str | None":
    """神档圆章文件键（badges_circle 大写命名 ``circle_AJ/AJC.png``）：
    达成 AJ/AJC → 实际连击档；否则 None（未达成 plain，定稿场景②语义）。"""
    if score is None:
        return None
    if score.full_combo in (ChuFullComboType.AJ, ChuFullComboType.AJC):
        return "AJC" if score.full_combo is ChuFullComboType.AJC else "AJ"
    if score.full_combo is None and score.score >= 1_010_000:
        return "AJ"
    return None
