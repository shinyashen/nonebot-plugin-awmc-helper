"""中二节奏条件组合查询（「AJ50」「东方50」「寸50」类）：解析与执行纯库。

设计定案：``local/reference/multigame-architecture.md`` §6（2026-12-04，定案
19–26）；语义权威对标舞萌 ``core/combo.py``（设计权威
``local/reference/karenbot-combo-notes.md`` §8/§9），差异仅限中二数据字段面。
四段管线：matcher 剥尾缀 → :func:`parse_chu_combo`（分层 FMM 词法扫描 +
线性条件装配）→ :func:`run_chu_combo`（曲库谱面键集 → 全量成绩过滤 → 组装）
→ 渲染层（mint 卡拆分 30+20 / flat top50 版式）。

- **纯库纪律（D1）**：禁 nonebot/sqlmodel/maimai_py——谱师词表与音击侧别集
  经 :func:`set_designer_rules` / :func:`set_ongeki_titles` 注入（NoneBot 侧
  胶水装配，core 侧补齐机制本体）；文字归一本地实现（与 ``core.songdb.norm_title``
  同算法：NFKC + 去空白 + 小写，侧别集按同函数产出对齐）。
- **形态二分（§6.20，与舞萌逐条对应）**：条件集含谱面类 → **平铺** top50
  满卡（库切片语义）；纯成绩类 → **拆分** 旧30+新20（b50 变体，不足留白
  不回退）。「有多少成就列多少」——谱面键集只过滤成绩，绝不产生未游玩行。
- **组合语义**：同 CondType OR、跨型 AND；版本/世代（旧框新框）/新曲三分型
  （「新曲无印50」= 空集点破，非并集——舞萌 S-1/S-3/S-5 分型同规）。
- **包含式（§6.21/§6.23/§6.25）**：连击 fc 族 = full_combo 有值（AJ/AJC 必然
  也是 FC）、aj 族 ⊂ fc 族、ajc 最严；CLEAR 严到宽 天地 > 绝 > 勇 > hard
  （徽章汉字锚定，failed/clear 不做）；评级 ≥ 档按官方阈值表。
- **寸/名刀（§6.25）**：线 = 百万 1,000,000 + SSS+ 1,009,000 + 理论寸
  （距 AJC 1,010,000 不足线宽，上端开）；线宽**绝对值 100 分**；名刀 =
  超出量升序、寸 = 分数降序；分数直接用成绩下发值。
- **误触发防护（继承舞萌 §6.20）**：整串锚定 + 纯数字整串（含小数与 +）
  静默不回话 + 出现未匹配汉字即静默（舞萌 2026-10-01 整串条件词口径）；
  裸数字/裸小数仅「串首或紧贴中文/加号」成立（舞萌 §12.5 邻接纪律同规）。
- **WE**：中二「宴谱」对应（§3.2），默认排除、``we`` 条件在场 = 仅 WE；
  谱面键 WE 用 we_id（8xxx 条目 id）与宿主 id 双注册（成绩 id 上游语义
  以落雪下发为准，双键覆盖两种形态）。
"""

import re
import unicodedata
from enum import Enum
from typing import Any
from dataclasses import dataclass
from collections.abc import Callable

from .enums import (
    CN_VERSION_NAMES,
    ChuRankType,
    ChuClearType,
    ChuDifficulty,
    ChuFullComboType,
    rank_of_score,
)
from .fusion import ChuSongData, ChuChartData
from .models import ChuScore

# ---------------------------------------------------------------- 常量与归一

CN_CURRENT_VERSION = max(CN_VERSION_NAMES)
"""CN 视图现行版本码（国服当前批次，2026-12 时点 = 24000 X-VERSE；新曲侧/
拆分新旧分界。国服跟进新代后随 CN_VERSION_NAMES 续表自动推进）。"""

_CN_NEW_BOX = 20000
"""新框下界（旧框 10000–15500 / 新框 20000–24000，enums 模块 docstring 口径）。"""

WE_LEVEL_INDEX = ChuDifficulty.WORLDS_END.value
"""WE 成绩/谱面的难度序号（5）。"""

THEORY_SCORE = 1_010_000
"""理论值分数（AJC，全 JC）。"""

SSS_PLUS_SCORE = 1_009_000
"""SSS+ 分数线（寸/名刀第二判定线）。"""

MILLION_SCORE = 1_000_000
"""百万线（全 J 锚点，寸/名刀第一判定线）。"""

_LINE_WIDTH = 100
"""寸/名刀线宽（绝对值 100 分，§6.25 用户拍板——否决 J 制带宽方案）。"""


def norm_text(text: str) -> str:
    """文字归一（标题/谱师/分类共用）：NFKC + 去空白 + 小写。

    与 ``core.songdb.norm_title`` 同算法——音击侧别集由该函数产出，本库
    以同函数消费保证逐键对齐（纯库不 import 上游模块，本地实现同规）。
    """
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lower()


# ---------------------------------------------------------------- 模型


class ChuCondType(Enum):
    """条件类型：同型 OR、跨型 AND；版本/世代/新曲分型（AND 语义）见模块
    docstring。"""

    # 谱面类（库切片；形态二分 → 平铺 top50）
    VERSION = "version"  # 版本（CN_VERSION_NAMES 枚举推导词，§6.22）
    GENERATION = "generation"  # 世代：旧框 / 新框
    NEWNESS = "newness"  # 新曲（= 当前批次 CN_CURRENT_VERSION）
    GENRE = "genre"  # 分类五组（§6.21）
    SIDE = "side"  # 侧别：音击 / 舞萌（音击舞萌大类二分，§6.24）
    DIFF = "diff"  # 难度（绿黄红紫黑 + 英文五档，无白）
    LEVEL = "level"  # 标级裸数字精确匹配
    DS = "ds"  # 定数裸小数精确匹配
    DESIGNER = "designer"  # 谱师（实名动态注册，归一包含式）
    WE = "we"  # 仅 WE 谱（默认排除的反向条件）
    # 成绩类（质量过滤；形态二分 → 拆分 30+20）
    COMBO = "combo"  # 连击族 fc / aj / ajc（包含式）
    CLEAR = "clear"  # CLEAR 天地 / 绝 / 勇 / hard（包含式）
    RATE = "rate"  # 评级档（≥ 档 / 纯·仅 == 档）
    CUN = "cun"  # 寸（距线不足 100，排序覆盖：分数降序）
    KILL = "kill"  # 名刀（刚过线不足 100，排序覆盖：超出量升序）


CHART_COND_TYPES = frozenset(
    {
        ChuCondType.VERSION,
        ChuCondType.GENERATION,
        ChuCondType.NEWNESS,
        ChuCondType.GENRE,
        ChuCondType.SIDE,
        ChuCondType.DIFF,
        ChuCondType.LEVEL,
        ChuCondType.DS,
        ChuCondType.DESIGNER,
        ChuCondType.WE,
    }
)
"""谱面类条件集（条件集含任一 → 平铺 top50，§6.20 形态二分）。"""


@dataclass(frozen=True)
class ChuCond:
    """单条条件（声明式）：谓词 + 展示名 + 可选排序覆盖。

    ``key`` 为同型去重键（规范化载荷）；``chart`` 谓词作用于 CN 视图
    ``(ChuSongData, ChuChartData)``、``record`` 谓词作用于 :class:`ChuScore`。
    ``value`` 保留原始载荷（空集点破的静态矛盾检测读它）。
    """

    ctype: ChuCondType
    key: str
    label: str
    chart: "Callable[[ChuSongData, ChuChartData], bool] | None" = None
    record: "Callable[[ChuScore], bool] | None" = None
    sort_key: "Callable[[ChuScore], Any] | None" = None
    value: Any = None


@dataclass
class ChuComboEmpty:
    """谱面集空（§6.20/舞萌 §9.4 同规）：条件语法合法但曲库无交集，文案终止
    （版本∩世代等可静态判定的矛盾附点破提示）。"""

    message: str


@dataclass
class ChuComboResult:
    """执行产物：渲染层消费的组装结果。

    ``flat=True``（含谱面类条件）：全部入选成绩位于 ``old_scores``（平铺
    top50，新侧置空）；``flat=False``（纯成绩类）为拆分 旧30 + 新20。
    ``total_rating`` = 所列成绩单曲 rating 合计（两源直下发，无 rating 计算
    表——§6.20），不是玩家 rating。
    """

    title: str  # 条件显示串（称号条「条件 · 条数 · 合计」口径的条件段）
    flat: bool
    old_scores: "list[ChuScore]"
    new_scores: "list[ChuScore]"
    total_rating: float

    @property
    def scores(self) -> "list[ChuScore]":
        """所列成绩全集（平铺 = top50；拆分 = 旧30 + 新20）。"""
        return self.old_scores + self.new_scores


# ---------------------------------------------------------------- 词表（纯数据）
# 分层 FMM：逐位置扫描，层号小者优先、同层命中长者赢；未匹配字符跳过
# （对齐舞萌 contains 语义）。层 1 = 谱师实名（动态注册）；层 2 = 全部内置词。
#
# 版本词（§6.22 用户拍板）：由 CN_VERSION_NAMES 枚举推导——剥 CHUNITHM 前缀
# → 小写 → 去空格/连字符；PLUS 代 →「x+」「xplus」双形态；PARADISE LOST →
# 「lost」「paradiselost」；无印（初代 CHUNITHM 剥前缀为空）走世代词「无印」、
# 裸「plus」（CHUNITHM PLUS，初代+）不收。国服跟进新代 → 枚举加一行词表
# 自动跟上，零手写。


def _version_keywords() -> "dict[str, tuple[int, str]]":
    """CN_VERSION_NAMES → 版本关键词表（``词 → (码, 规范显示名)``；推导规则
    见模块注释）。显示名 = 剥前缀官方名大写（AIR / SUN+ / X-VERSE /
    PARADISE LOST——lost/paradiselost 双词同显）。"""
    words: "dict[str, tuple[int, str]]" = {}
    # 初代（CHUNITHM 剥前缀为空）：按 §6.21 世代行收「无印」（按单版本条件
    # 处理——与新曲/世代跨型 AND，非同型并集）；裸「plus」（CHUNITHM PLUS）
    # 不收（§6.21）
    words["无印"] = (10000, "无印")
    for code, name in CN_VERSION_NAMES.items():
        stripped = re.sub(r"[\s\-]", "", name.removeprefix("CHUNITHM").lower())
        if stripped in ("", "plus"):
            continue
        display = name.removeprefix("CHUNITHM").strip().upper()
        if name == "CHUNITHM PARADISE LOST":
            words["lost"] = (code, display)
            words["paradiselost"] = (code, display)
        elif stripped.endswith("plus"):
            words[stripped] = (code, display)  # xplus 形态
            words[stripped[:-4] + "+"] = (code, display)  # x+ 形态
        else:
            words[stripped] = (code, display)
    return words


_VERSION_WORDS = _version_keywords()

VERSION_WORDS = _VERSION_WORDS
"""版本关键词表公开别名（词 → (码, 规范显示名)；制霸完成表解析复用）。"""

_GENERATION_WORDS: "dict[str, str]" = {
    "旧框": "old",
    "新框": "new",
}
"""世代词（旧框 ≤15500 / 新框 ≥20000；独立 CondType 与版本 AND，§6.21）。"""

_NEWNESS_WORDS: "dict[str, str]" = {
    "新曲": "new",
}
"""新曲词（= 当前批次 24000）；「无印」按单版本词处理（VERSION 10000，
与新曲跨型 AND → 空集点破，舞萌 S-1/S-5 分型同规）。"""

# 分类五组（§6.21，落雪中文分类直译；匹配值 = genre_cn 归一，JP catname
# 作 JP 行兜底。彩绿/音击舞萌两类不在词表——后者经侧别词二分，§6.24）
_GENRE_GROUPS: "dict[str, frozenset[str]]" = {
    "原创": frozenset({"原创", "original"}),
    "东方": frozenset({"东方project", "東方project"}),
    "niconico": frozenset({"niconico"}),
    "流行动漫": frozenset({"流行&动漫", "pops&anime"}),
    "其他游戏": frozenset({"其他游戏", "variety"}),
}

_GENRE_WORDS: "dict[str, str]" = {
    "其他游戏": "其他游戏",
    "niconico": "niconico",
    "vocaloid": "niconico",
    "流行动漫": "流行动漫",
    "原创": "原创",
    "术力口": "niconico",
    "流行&动漫": "流行动漫",
    "二次元": "流行动漫",
    "东方": "东方",
    "東方": "东方",
    "动漫": "流行动漫",
    "游戏": "其他游戏",
}
"""分类条件词 → 组名（长词在 tokenizer 的 FMM 同层最长匹配自然先命中）。"""

GENRE_WORDS = _GENRE_WORDS
"""分类词表公开别名（随机曲「随个<分类>」的词表解析复用，勿另行维护）。"""


def genre_group_members(group: str) -> "frozenset[str]":
    """分类组名 → 归一匹配值集（随机曲按分类过滤复用；未知组名返回空集）。"""
    return _GENRE_GROUPS.get(group, frozenset())


_SIDE_WORDS: "dict[str, str]" = {
    "音击": "ongeki",
    "舞萌": "maimai",
}
"""侧别词（音击舞萌大类二分，§6.24；中二曲库无 maimai 分类，「舞萌」无冲突）。"""

# 难度词：官方配色 + 英文五档（无「白」——REMASTER 舞萌专属，§6.21）
_COLOR_WORDS: "dict[str, ChuDifficulty]" = {
    "绿": ChuDifficulty.BASIC,
    "黄": ChuDifficulty.ADVANCED,
    "红": ChuDifficulty.EXPERT,
    "紫": ChuDifficulty.MASTER,
    "黑": ChuDifficulty.ULTIMA,
}
_EN_DIFF_WORDS: "dict[str, ChuDifficulty]" = {
    "basic": ChuDifficulty.BASIC,
    "advanced": ChuDifficulty.ADVANCED,
    "expert": ChuDifficulty.EXPERT,
    "master": ChuDifficulty.MASTER,
    "ultima": ChuDifficulty.ULTIMA,
}

DIFF_WORDS: "dict[str, ChuDifficulty]" = {**_COLOR_WORDS, **_EN_DIFF_WORDS}
"""难度词公开表（官方配色 + 英文五档；随机曲难度词解析复用，勿另行维护）。"""

# 连击族词（包含式：fc 族 = 有值即算 ⊃ aj 族 ⊃ ajc；§6.21）
_COMBO_WORDS: "dict[str, str]" = {
    "全连": "fc_all",
    "fc": "fc_all",
    "aj": "aj_all",
    "ajc": "ajc",
}

# CLEAR 词（包含式 天地 ⊇ 绝 ⊇ 勇 ⊇ hard；徽章汉字锚定 §6.23；
# clear/failed 不做——2026-12-04 用户拍板）
_CLEAR_WORDS: "dict[str, str]" = {
    "天地": "catastrophy",
    "绝对": "absolute",
    "絶": "absolute",
    "绝": "absolute",
    "勇": "brave",
    "hard": "hard",
}

# 评级词（≥ 语义；十四档 + 别名 sssp/ssp/sp；alternation 长度降序防前缀
# 吞噬——sss+ 先于 sss 先于 ss 先于 s；大小写不敏感）
_RATE_GE_WORDS: "dict[str, ChuRankType]" = {
    "sss+": ChuRankType.SSSP,
    "sssp": ChuRankType.SSSP,
    "ss+": ChuRankType.SSP,
    "ssp": ChuRankType.SSP,
    "sss": ChuRankType.SSS,
    "ss": ChuRankType.SS,
    "s+": ChuRankType.SP,
    "sp": ChuRankType.SP,
    "s": ChuRankType.S,
    "aaa": ChuRankType.AAA,
    "aa": ChuRankType.AA,
    "a": ChuRankType.A,
    "bbb": ChuRankType.BBB,
    "bb": ChuRankType.BB,
    "b": ChuRankType.B,
    "c": ChuRankType.C,
    "d": ChuRankType.D,
}

RATE_DISPLAY: "dict[ChuRankType, str]" = {
    ChuRankType.SSSP: "SSS+",
    ChuRankType.SSS: "SSS",
    ChuRankType.SSP: "SS+",
    ChuRankType.SS: "SS",
    ChuRankType.SP: "S+",
    ChuRankType.S: "S",
    ChuRankType.AAA: "AAA",
    ChuRankType.AA: "AA",
    ChuRankType.A: "A",
    ChuRankType.BBB: "BBB",
    ChuRankType.BB: "BB",
    ChuRankType.B: "B",
    ChuRankType.C: "C",
    ChuRankType.D: "D",
}
"""评级档显示名（与渲染层 ``render/chu/b50.py::_RANK_DISPLAY`` 同值；纯库
不 import 渲染，本地同表维护，test_chu_combo 守护一致；成绩列表等文本面
公开消费）。"""

_RANK_FLOOR: "dict[ChuRankType, int]" = {
    ChuRankType.SSSP: 1_009_000,
    ChuRankType.SSS: 1_007_500,
    ChuRankType.SSP: 1_005_000,
    ChuRankType.SS: 1_000_000,
    ChuRankType.SP: 990_000,
    ChuRankType.S: 975_000,
    ChuRankType.AAA: 950_000,
    ChuRankType.AA: 925_000,
    ChuRankType.A: 900_000,
    ChuRankType.BBB: 800_000,
    ChuRankType.BB: 700_000,
    ChuRankType.B: 600_000,
    ChuRankType.C: 500_000,
    ChuRankType.D: 0,
}
"""评级档位下限分数（enums._RANK_THRESHOLDS 同值域；≥ 档比较用）。"""

_CLEAR_ORDER: "dict[ChuClearType, int]" = {
    ChuClearType.CATASTROPHY: 0,
    ChuClearType.ABSOLUTE: 1,
    ChuClearType.BRAVE: 2,
    ChuClearType.HARD: 3,
    ChuClearType.CLEAR: 4,
    ChuClearType.FAILED: 5,
}
"""CLEAR 严到宽序（容 MISS 数从严到宽：天地 > 绝 > 勇 > hard > clear >
failed，§6.23；包含式 = 序号 ≤ 目标）。"""

_CLEAR_LABEL: "dict[str, str]" = {
    "catastrophy": "天地",
    "absolute": "绝",
    "brave": "勇",
    "hard": "hard",
}

_DIFF_LABEL: "dict[ChuDifficulty, str]" = {
    ChuDifficulty.BASIC: "绿",
    ChuDifficulty.ADVANCED: "黄",
    ChuDifficulty.EXPERT: "红",
    ChuDifficulty.MASTER: "紫",
    ChuDifficulty.ULTIMA: "黑",
    ChuDifficulty.WORLDS_END: "WE",
}

_PURE_NUMBER = re.compile(r"[\d.]+\+?")
"""纯数字整串（含小数点与 13+ 尾缀形态）：一律静默（§6.20 继承舞萌——
「1350」类以 50 结尾的数字不是查询；「13.550」剥尾缀后的裸小数串同口径，
与混写形态「紫14.5」区分）。"""

_LEVEL_NUM = re.compile(r"(\d{1,2}\+?)(?![\d.])")
r"""裸数字标级 token（13 / 13+）；``(?![\d.])`` 后随数字/小数点不吞
（1350 不成等级、13.5 归定数）。邻接纪律见 :func:`tokenize`。"""

_DS_NUM = re.compile(r"(\d{1,2})\.(\d)(?![\d.])")
"""裸小数定数 token（14.5；一位小数域）。邻接纪律同上。"""


# ---------------------------------------------------------------- 谓词工厂


def _version_cond(code: int, label: str) -> ChuCond:
    codes = frozenset({code})
    return ChuCond(
        ChuCondType.VERSION,
        key=f"version:{code}",
        label=label,
        chart=lambda s, d, _c=codes: d.version_cn in _c,
        value=codes,
    )


def _generation_cond(which: str) -> ChuCond:
    """世代条件：旧框（≤15500）/ 新框（≥20000）。"""
    if which == "old":
        return ChuCond(
            ChuCondType.GENERATION,
            key="gen:old",
            label="旧框",
            chart=lambda s, d: (d.version_cn or 0) < _CN_NEW_BOX,
            value="old",
        )
    return ChuCond(
        ChuCondType.GENERATION,
        key="gen:new",
        label="新框",
        chart=lambda s, d: (d.version_cn or 0) >= _CN_NEW_BOX,
        value="new",
    )


def _newness_cond() -> ChuCond:
    """新曲条件（= 当前批次 CN_CURRENT_VERSION）。"""
    return ChuCond(
        ChuCondType.NEWNESS,
        key="new",
        label="新曲",
        chart=lambda s, d: d.version_cn == CN_CURRENT_VERSION,
    )


def _genre_cond(group: str) -> ChuCond:
    members = _GENRE_GROUPS[group]
    return ChuCond(
        ChuCondType.GENRE,
        key=f"genre:{group}",
        label=group,
        chart=lambda s, d, _g=members: norm_text(s.genre_cn or s.genre_jp or "") in _g,
        value=group,
    )


_ONGEKI_GENRE = frozenset({"音击舞萌", "ゲキマイ"})
"""音击舞萌大类的两侧分类原值（CN 中文译名 / JP catname；norm 后比对）。"""

_ongeki_titles_set: "frozenset[str]" = frozenset()
"""音击原创栏归一标题集（进程态；:func:`set_ongeki_titles` 注入，缺省空集
——「音击」得空集、「舞萌」=大类全部，对齐舞萌 combo 断网降级语义）。"""


def set_ongeki_titles(titles: "frozenset[str]") -> None:
    """注入音击原创栏标题集（NoneBot 侧胶水在谓词求值前调用，幂等）。"""
    global _ongeki_titles_set
    _ongeki_titles_set = titles


def _side_match(row: ChuSongData, which: str) -> bool:
    """侧别判定（§6.24，复用舞萌 combo 的 ongeki_titles 机制）：音击舞萌
    大类内，norm_title ∈ 音击标题集 → 音击，否则舞萌。集合未注入时音击 =
    空集、舞萌 = 大类全部（断网降级同规）。"""
    if norm_text(row.genre_cn or row.genre_jp or "") not in _ONGEKI_GENRE:
        return False
    in_ongeki = norm_text(row.title) in _ongeki_titles_set
    return in_ongeki if which == "ongeki" else not in_ongeki


def _side_cond(which: str) -> ChuCond:
    return ChuCond(
        ChuCondType.SIDE,
        key=f"side:{which}",
        label="音击" if which == "ongeki" else "舞萌",
        chart=lambda s, d, _w=which: _side_match(s, _w),
        value=which,
    )


def _diff_cond(diff: ChuDifficulty) -> ChuCond:
    return ChuCond(
        ChuCondType.DIFF,
        key=f"diff:{diff.name}",
        label=_DIFF_LABEL[diff],
        chart=lambda s, d, _v=diff: d.difficulty == _v,
        record=lambda s, _v=diff.value: s.level_index == _v,
        value=diff,
    )


def _level_cond(level: str) -> ChuCond:
    """标级精确条件（裸数字 13 / 13+；chart.level 串精确匹配）。"""
    return ChuCond(
        ChuCondType.LEVEL,
        key=f"level:{level}",
        label=f"{level}级",
        chart=lambda s, d, _lv=level: d.level == _lv,
        value=level,
    )


def _ds_cond(v: float) -> ChuCond:
    """定数精确条件（裸小数；万分位整位比较防浮点表示误差。BAS/ADV 恒
    NULL、WE 为 0——自然过滤为空，§6.21）。"""
    return ChuCond(
        ChuCondType.DS,
        key=f"ds:{round(v * 10)}",
        label=f"{v:.1f}定数",
        chart=lambda s, d, _v=v: (
            d.level_value is not None and round(d.level_value * 10) == round(_v * 10)
        ),
        value=v,
    )


def _designer_cond(name: str) -> ChuCond:
    """谱师条件（归一包含式；合作串「A×B」内任一实名命中整串）。"""
    needle = norm_text(name)
    return ChuCond(
        ChuCondType.DESIGNER,
        key=f"designer:{name}",
        label=name,
        chart=lambda s, d, _n=needle: _n in norm_text(d.note_designer or ""),
        value=name,
    )


def _we_cond() -> ChuCond:
    """仅 WE 谱（默认排除的反向条件；谱面键 we_id/宿主 id 双注册见
    :func:`run_chu_combo`）。"""
    return ChuCond(
        ChuCondType.WE,
        key="we",
        label="WE",
        chart=lambda s, d: d.is_we,
    )


def _combo_cond(kind: str) -> ChuCond:
    """连击族条件（包含式）：fc 族（有值即算）⊃ aj 族 ⊃ ajc。"""
    if kind == "fc_all":
        label, key = "FC", "fc_all"

        def record(s: ChuScore) -> bool:
            return s.full_combo is not None

    elif kind == "aj_all":
        label, key = "AJ", "aj_all"

        def record(s: ChuScore) -> bool:
            return s.full_combo in (ChuFullComboType.AJ, ChuFullComboType.AJC)

    else:
        label, key = "AJC", "ajc"

        def record(s: ChuScore) -> bool:
            return s.full_combo == ChuFullComboType.AJC

    return ChuCond(ChuCondType.COMBO, key=key, label=label, record=record)


def _clear_cond(kind: str) -> ChuCond:
    """CLEAR 条件（包含式 天地 ⊇ 绝 ⊇ 勇 ⊇ hard；序号 ≤ 目标）。"""
    target = ChuClearType(kind)
    label = _CLEAR_LABEL[kind]

    def record(s: ChuScore, _t: int = _CLEAR_ORDER[target]) -> bool:
        return s.clear is not None and _CLEAR_ORDER[s.clear] <= _t

    return ChuCond(
        ChuCondType.CLEAR,
        key=f"clear:{kind}",
        label=label,
        record=record,
        value=target,
    )


def _rate_cond(spec: "str | ChuRankType", *, exact: bool = False) -> ChuCond:
    """评级档条件（≥ 档默认 / == 档纯·仅）；档位经官方阈值表派生
    （:func:`enums.rank_of_score` 单源，水鱼缺 rank 字段同口径兜底）。"""
    target = spec if isinstance(spec, ChuRankType) else _RATE_GE_WORDS[spec]
    label = RATE_DISPLAY[target] + ("纯" if exact else "")
    floor = _RANK_FLOOR[target]

    def record(
        s: ChuScore, _t: ChuRankType = target, _eq: bool = exact, _f: int = floor
    ) -> bool:
        rank = rank_of_score(s.score)
        return rank == _t if _eq else s.score >= _f

    return ChuCond(
        ChuCondType.RATE,
        key=f"rate:{'eq' if exact else 'ge'}:{target.name}",
        label=label,
        record=record,
        value=(target, exact),
    )


def _cun_cond() -> ChuCond:
    """寸（§6.25）：距线不足 100 的三段——百万 [999900,1000000)、SSS+
    [1008900,1009000)、理论寸 [1009900,1010000)（上端开，AJC 本身不归寸，
    同舞萌「理论值不归寸」裁定）。排序 = **分数降序**（并入理论寸后「距线
    升序」不再良定义，同舞萌 2026-10-05 裁定）。中二寸为纯分数区间（分数
    直接用成绩下发值，无舞萌 100落/物量依赖），谓词解析期即可完整挂接。"""
    return ChuCond(
        ChuCondType.CUN,
        key="cun",
        label="寸",
        record=_cun_record(),
        sort_key=lambda s: s.score,
    )


def _kill_cond() -> ChuCond:
    """名刀（§6.25）：刚过线不足 100 的两段——[1000000,1000100) ∪
    [1009000,1009100)；AJC（理论值）不归刀。排序 = **超出量升序**
    （统一「越大越前」排序约定取负）。"""
    return ChuCond(
        ChuCondType.KILL,
        key="kill",
        label="名刀",
        record=_kill_record(),
        sort_key=lambda s: -_kill_overshoot(s.score),
    )


def _kill_overshoot(score: int) -> int:
    """名刀：超出所属线（百万 / SSS+）的分数。"""
    return score - SSS_PLUS_SCORE if score >= SSS_PLUS_SCORE else score - MILLION_SCORE


def _cun_record():
    """寸谓词（成绩侧；谱面无关——中二寸为纯分数区间，无舞萌 100落 依赖）。"""

    def record(s: ChuScore) -> bool:
        score = s.score
        return (
            MILLION_SCORE - _LINE_WIDTH <= score < MILLION_SCORE
            or SSS_PLUS_SCORE - _LINE_WIDTH <= score < SSS_PLUS_SCORE
            or THEORY_SCORE - _LINE_WIDTH <= score < THEORY_SCORE
        )

    return record


def _kill_record():
    """名刀谓词（成绩侧；上端不封 AJC——理论值不归刀）。"""

    def record(s: ChuScore) -> bool:
        score = s.score
        return (
            MILLION_SCORE <= score < MILLION_SCORE + _LINE_WIDTH
            or SSS_PLUS_SCORE <= score < SSS_PLUS_SCORE + _LINE_WIDTH
        )

    return record


# ---------------------------------------------------------------- 词法规则表

_CM = re.IGNORECASE


def _words_rule(words: "dict[str, Any]", kind: str, lower: bool = True) -> "_Rule":
    """词表 → 单条正则规则（同层最长匹配由 FMM 保证，alternation 长度降序
    只为正则引擎的首次命中顺序正确）。"""
    ordered = sorted(words, key=len, reverse=True)
    pattern = re.compile("|".join(re.escape(w) for w in ordered), _CM if lower else 0)

    def load(m: "re.Match[str]", _w=words):
        return _w[m.group().lower()] if lower else _w[m.group()]

    return _Rule(2, pattern, kind, load)


@dataclass(frozen=True)
class _Rule:
    layer: int
    pattern: "re.Pattern[str]"
    kind: str
    load: "Callable[[re.Match[str]], Any]"


def _const(value: Any):
    return lambda m: value


_RULES: "tuple[_Rule, ...]" = (
    # ---- 层 2：全部内置词（谱师实名动态注册为层 1，先于内置词命中）----
    _words_rule(_GENRE_WORDS, "genre"),
    _words_rule(_SIDE_WORDS, "side"),
    _words_rule(_CLEAR_WORDS, "clear"),
    _words_rule(_COMBO_WORDS, "combo"),
    _words_rule(_RATE_GE_WORDS, "rate"),
    _words_rule(_COLOR_WORDS, "diff"),
    _words_rule(_EN_DIFF_WORDS, "diff"),
    _words_rule(_GENERATION_WORDS, "generation"),
    _words_rule(_NEWNESS_WORDS, "newness"),
    _words_rule(_VERSION_WORDS, "version"),
    _Rule(2, re.compile(r"寸"), "cun", _const(None)),
    _Rule(2, re.compile(r"名刀"), "kill", _const(None)),
    _Rule(2, re.compile(r"we", _CM), "we", _const(None)),
    _Rule(2, re.compile(r"纯|仅"), "rate_mod", _const(None)),
    # 裸数字标级 / 裸小数定数（邻接纪律在 tokenize 内判定）
    _Rule(2, _LEVEL_NUM, "level", lambda m: m.group(1)),
    _Rule(2, _DS_NUM, "ds", lambda m: int(m.group(1)) + int(m.group(2)) / 10),
)

_EXTRA_RULES: "tuple[_Rule, ...]" = ()
"""动态注册的额外词法规则（谱师实名，层 1；:func:`set_designer_rules` 注入）。"""

_COMBINED_RULES: "tuple[_Rule, ...]" = ()
_COMBINED_NO_NUM_RULES: "tuple[_Rule, ...]" = ()
"""合并规则表进程缓存；带/不带裸数字规则两套（邻接纪律切换用）。"""


def _rebuild_combined_rules() -> None:
    global _COMBINED_RULES, _COMBINED_NO_NUM_RULES
    _COMBINED_RULES = (*_EXTRA_RULES, *_RULES)
    _COMBINED_NO_NUM_RULES = tuple(
        r for r in _COMBINED_RULES if r.kind not in ("level", "ds")
    )


_rebuild_combined_rules()


def set_designer_rules(rules: "tuple[_Rule, ...]") -> None:
    """整体替换谱师词法规则（NoneBot 侧胶水从曲库实名构建后注入；测试同门）。"""
    global _EXTRA_RULES
    _EXTRA_RULES = rules
    _rebuild_combined_rules()


def designer_rules_of(designers: "set[str]") -> "tuple[_Rule, ...]":
    """谱师实名集 → 层 1 动态规则（归一去重、长度降序 alternation）。

    注册口径对齐舞萌 ``core.combo._designer_rules_of``：合作谱串按合作符
    ×/✕ 拆原子实名一并注册（包含式覆盖「A×B」内任意相邻实名）；归一后
    ≥2 字符才注册（单字实名与难度色/评级单字词碰撞且误触发面大）。
    """
    names: "set[str]" = set()
    for designer in designers:
        normalized = norm_text(designer)
        names.add(normalized)
        for part in re.split(r"[×✕]", normalized):
            if len(part) >= 2:
                names.add(part.strip())
    ordered = sorted((n for n in names if len(n) >= 2), key=len, reverse=True)
    if not ordered:
        return ()
    return (
        _Rule(
            1,
            # 大小写不敏感（英文名「Jack」/「jack」双形态可达；谓词侧归一匹配）
            re.compile("|".join(re.escape(n) for n in ordered), re.IGNORECASE),
            "designer",
            lambda m: m.group(),
        ),
    )


@dataclass(frozen=True)
class Token:
    kind: str
    value: Any
    text: str
    pos: int


def tokenize(text: str) -> "list[Token]":
    """分层 FMM 扫描：层号小者优先、同层命中长者赢，未匹配字符跳过。

    裸数字/裸小数邻接纪律（舞萌 §12.5 同规）：仅在**串首**或前邻为汉字
    「或加号」（中二版本词「sun+」等 PLUS 形态尾——中二词表英文版本文本
    与标级连写是自然形态，加号只出现在条件词尾，闲聊数字串不含）时成立；
    数字串中段（1350→50）、ASCII 字母/空格后（b50→50）一律不成立。
    """
    tokens: list[Token] = []
    i = 0
    while i < len(text):
        numeric_ok = i == 0 or "\u4e00" <= text[i - 1] <= "\u9fff" or text[i - 1] == "+"
        rules = _COMBINED_RULES if numeric_ok else _COMBINED_NO_NUM_RULES
        best: "tuple[int, int, re.Match[str], _Rule] | None" = None
        for rule in rules:
            m = rule.pattern.match(text, i)
            if m is None:
                continue
            # 层号小者优先；同层 m.end() 更大（命中更长）者赢
            if (
                best is None
                or rule.layer < best[0]
                or (rule.layer == best[0] and m.end() > best[1])
            ):
                best = (rule.layer, m.end(), m, rule)
        if best is None:
            i += 1
            continue
        _, end, m, rule = best
        tokens.append(Token(rule.kind, rule.load(m), m.group(), i))
        i = end
    return tokens


# ---------------------------------------------------------------- 装配


def _asm_rate_mod(t: Token, nxt: "Token | None"):
    """纯/仅：绑定紧邻评级词 → 精确档变体；落单残片忽略。"""
    if nxt is not None and nxt.kind == "rate":
        return [_rate_cond(nxt.value, exact=True)], 2
    return [], 1


def _asm_rate(t: Token, nxt: "Token | None"):
    return [_rate_cond(t.value)], 1


def _asm_level(t: Token, nxt: "Token | None"):
    return [_level_cond(t.value)], 1


def _asm_ds(t: Token, nxt: "Token | None"):
    return [_ds_cond(t.value)], 1


def _asm_designer(t: Token, nxt: "Token | None"):
    return [_designer_cond(t.value)], 1


def _asm_default(t: Token, nxt: "Token | None"):
    """内置词通用装配：kind → 工厂单映射（无邻接规则的条件型；label 取
    规范化名——「二次元」归一显「流行动漫」、「絶」归一显「绝」）。"""
    factory = _SIMPLE_KINDS[t.kind]
    return [factory(t.value)], 1


_SIMPLE_KINDS: "dict[str, Callable[[Any], ChuCond]]" = {
    "version": lambda pair: _version_cond(pair[0], pair[1]),
    "generation": _generation_cond,
    "newness": lambda _v: _newness_cond(),
    "genre": _genre_cond,
    "side": _side_cond,
    "diff": _diff_cond,
    "we": lambda _v: _we_cond(),
    "combo": _combo_cond,
    "clear": _clear_cond,
    "cun": lambda _v: _cun_cond(),
    "kill": lambda _v: _kill_cond(),
}

_ASSEMBLERS: "dict[str, Callable[..., tuple[list[ChuCond], int]]]" = {
    "rate_mod": _asm_rate_mod,
    "rate": _asm_rate,
    "level": _asm_level,
    "ds": _asm_ds,
    "designer": _asm_designer,
    **dict.fromkeys(_SIMPLE_KINDS, _asm_default),
}


def _assemble(tokens: "list[Token]") -> "list[ChuCond] | None":
    conds: "list[ChuCond]" = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        nxt = tokens[i + 1] if i + 1 < len(tokens) else None
        asm = _ASSEMBLERS.get(t.kind)
        if asm is None:
            i += 1  # 词法新增 kind 未接装配时的兜底：残片忽略
            continue
        out, advance = asm(t, nxt)
        conds.extend(out)
        i += advance
    # 同型同键去重（舞萌 §9.0：同一 Cond 不重复计入），保持解析顺序
    seen: "set[tuple[ChuCondType, str]]" = set()
    deduped: "list[ChuCond]" = []
    for c in conds:
        if (k := (c.ctype, c.key)) not in seen:
            seen.add(k)
            deduped.append(c)
    return deduped or None


def parse_chu_combo(
    text: str, *, numeric_level: bool = False
) -> "list[ChuCond] | None":
    """条件串 → 条件表 / None（零条件或含未识别汉字——静默不回话）。

    ``numeric_level``：中文尾缀语境（完成表/进度等，尾缀本身排除纯数字
    闲聊）下裸数字（13/13+）解析为标级、裸小数（14.5）解析为定数——
    对齐舞萌 ``parse_combo`` 同名口径（数字尾缀 50 语境默认 False）。

    中二词表无舞萌式歧义字（紫在侧即难度、无白无宴版本二义），四态收敛为
    两态：出图 / 静默（§6.20 误触发防护继承舞萌：整串锚定 + 纯数字整串
    静默 + 整串条件词口径——出现第一个未匹配汉字即静默，闲聊长句偶然含
    条件字如「你把所有版本打一遍+50」不出图；英文/数字残渣不拒）。
    """
    text = text.strip()
    if not text:
        return None
    if _PURE_NUMBER.fullmatch(text):
        # 纯数字整串：50 尾缀语境一律静默（「1350」不是查询）；中文尾缀
        # 语境（完成表/进度等，numeric_level=True）排除纯数字闲聊后裸数字
        # 即条件——标级域 1–16 外（「2024」类年份）静默
        if not numeric_level:
            return None
        if "." in text:
            return [_ds_cond(float(text.rstrip("+")))]
        if not 1 <= int(text.rstrip("+")) <= 16:
            return None
        return [_level_cond(text)]
    tokens = tokenize(text)
    covered = [False] * len(text)
    for t in tokens:
        for i in range(t.pos, t.pos + len(t.text)):
            covered[i] = True
    for i, ch in enumerate(text):
        if not covered[i] and "\u4e00" <= ch <= "\u9fff":
            return None
    return _assemble(tokens)


def conds_title(conds: "list[ChuCond]") -> str:
    """条件的规范化显示串（label 以 · 连接）——称号条条件段单源。"""
    return "·".join(c.label for c in conds)


_PLAN_TYPES: "frozenset[ChuCondType]" = frozenset(
    {
        ChuCondType.COMBO,
        ChuCondType.CLEAR,
        ChuCondType.RATE,
        ChuCondType.CUN,
        ChuCondType.KILL,
    }
)
"""达标型条件（成绩类判型五族；谱面类不参与判型）。"""


def plan_checker_of(
    conds: "list[ChuCond] | None",
) -> "Callable[[ChuScore | None], bool]":
    """表格判型（舞萌 ``plan_of`` 同构）：条件集**首个达标型**（连击/CLEAR/
    评级/寸/名刀）条件的成绩谓词；无达标型条件 → 通关（clear ≠ FAILED，
    中二章法默认——舞萌默认达成率 ≥80% 的中二对应口径）。

    返回谓词统一 None 安全（未游玩 → False）。完成表/进度三态（达标白罩 /
    有成绩未达标黑罩 / 未打无罩）的单源判据。
    """
    for c in conds or []:
        if c.ctype in _PLAN_TYPES and c.record is not None:
            record = c.record

            def checker(score: "ChuScore | None", _rec=record) -> bool:
                return score is not None and _rec(score)

            return checker

    def _default_checker(score: "ChuScore | None") -> bool:
        return score is not None and score.clear != ChuClearType.FAILED

    return _default_checker


# ---------------------------------------------------------------- 执行器


def _group_by_type(
    conds: "list[ChuCond]", attr: str
) -> "dict[ChuCondType, list[ChuCond]]":
    """条件按 ChuCondType 分组（同型 OR、跨型 AND——舞萌 §9.0 分组语义）。"""
    groups: "dict[ChuCondType, list[ChuCond]]" = {}
    for c in conds:
        if getattr(c, attr) is not None:
            groups.setdefault(c.ctype, []).append(c)
    return groups


def _chart_key(row: ChuSongData, chart: ChuChartData) -> "tuple[int, int]":
    """谱面键（与成绩 id 口径对齐）：普通谱 = (曲 id, 难度)；WE 谱 =
    (we_id, 难度)——宿主 id 同难度双注册在键集构建处完成（成绩 id 的 WE
    语义以落雪下发为准，双键覆盖 we_id 与宿主 id 两种形态）。"""
    if chart.is_we:
        return (chart.we_id, chart.difficulty.value)
    return (row.id, chart.difficulty.value)


def _empty_message(conds: "list[ChuCond]") -> str:
    """谱面集空文案：可静态判定的版本∩世代/新曲矛盾附点破提示
    （舞萌 ``core.combo._empty_message`` 同规）。"""
    ver = next((c for c in conds if c.ctype is ChuCondType.VERSION), None)
    if ver is None:
        return "没有符合条件的谱面"
    codes: "frozenset[int]" = ver.value
    gen = next((c for c in conds if c.ctype is ChuCondType.GENERATION), None)
    if gen is not None:
        if gen.value == "new" and all(code < _CN_NEW_BOX for code in codes):
            return f"没有符合条件的谱面（{ver.label} 为旧框版本，与「新框」无交集）"
        if gen.value == "old" and all(code >= _CN_NEW_BOX for code in codes):
            return f"没有符合条件的谱面（{ver.label} 为新框版本，与「旧框」无交集）"
    new = next((c for c in conds if c.ctype is ChuCondType.NEWNESS), None)
    if new is not None and all(code != CN_CURRENT_VERSION for code in codes):
        return f"没有符合条件的谱面（{ver.label} 非当前批次，与「新曲」无交集）"
    return "没有符合条件的谱面"


def _version_map_of(
    rows: "list[ChuSongData]",
) -> "dict[tuple[int, int], int | None]":
    """谱面键 → CN 批次码（拆分新旧侧判定用；WE 键 we_id/宿主 id 双注册）。"""
    ver_map: "dict[tuple[int, int], int | None]" = {}
    for row in rows:
        for chart in row.charts:
            if chart.version_cn is None:
                continue
            key = _chart_key(row, chart)
            ver_map[key] = chart.version_cn
            if chart.is_we:
                ver_map[(row.id, chart.difficulty.value)] = chart.version_cn
    return ver_map


def _walk_charts(
    conds: "list[ChuCond]",
    rows: "list[ChuSongData]",
    has_we: bool,
    chart_groups: "dict[ChuCondType, list[ChuCond]]",
) -> "list[tuple[ChuSongData, ChuChartData]]":
    """CN 视图表集上游走命中谱面（同型 OR/跨型 AND + WE 口径）；键集过滤
    （filter_chu_scores）与谱面集枚举（chart_chu_entries）共用单源。"""
    out: "list[tuple[ChuSongData, ChuChartData]]" = []
    for row in rows:
        if not row.is_cn:
            continue
        for chart in row.charts:
            if chart.version_cn is None:
                continue  # CN 视图表集（otoge 先发谱面不混入）
            if chart.is_we != has_we:
                continue  # WE 默认排除 / we 条件在场 = 仅 WE
            if all(
                any(c.chart(row, chart) for c in group if c.chart)
                for group in chart_groups.values()
            ):
                out.append((row, chart))
    return out


def chart_chu_entries(
    conds: "list[ChuCond]",
    rows: "list[ChuSongData]",
) -> "list[tuple[ChuSongData, ChuChartData]] | ChuComboEmpty":
    """条件 → 谱面集（完成表/进度消费；不收缩不选代表，全量命中）。

    ``conds`` 为空 → CN 视图全库谱面（WE 默认排除）；谱面集空 →
    :class:`ChuComboEmpty`（可点破矛盾同 :func:`filter_chu_scores`）。
    """
    chart_groups = _group_by_type(conds, "chart")
    has_we = any(c.ctype is ChuCondType.WE for c in conds)
    if not chart_groups:
        return [
            (row, chart)
            for row in rows
            if row.is_cn
            for chart in row.charts
            if chart.version_cn is not None and chart.is_we == has_we
        ]
    entries = _walk_charts(conds, rows, has_we, chart_groups)
    if not entries:
        return ChuComboEmpty(_empty_message(conds))
    return entries


def filter_chu_scores(
    conds: "list[ChuCond]",
    rows: "list[ChuSongData]",
    scores: "list[ChuScore]",
) -> "list[ChuScore] | ChuComboEmpty":
    """条件 → 成绩集（不排序不截断；成绩列表消费，:func:`run_chu_combo`
    的过滤前段单源）。

    谱面类条件在 **CN 视图曲库**（``rows`` 限定 ``is_cn`` 行、谱面限定
    ``version_cn`` 非空）上产出谱面键集 → 成绩键集过滤 → 成绩谓词。
    谱面集空 → :class:`ChuComboEmpty`；成绩集空 → 空列表（列表自行出
    空态文案）。``conds`` 为空 → 全量成绩（WE 同样默认排除）。
    """
    chart_groups = _group_by_type(conds, "chart")
    has_we = any(c.ctype is ChuCondType.WE for c in conds)

    keys: "set[tuple[int, int]] | None" = None
    if chart_groups:
        keys = set()
        for row, chart in _walk_charts(conds, rows, has_we, chart_groups):
            keys.add(_chart_key(row, chart))
            if chart.is_we:
                # WE 宿主 id 双注册（成绩 id 的 WE 语义以落雪下发为准）
                keys.add((row.id, chart.difficulty.value))
        if not keys:
            return ChuComboEmpty(_empty_message(conds))

    filtered = []
    for s in scores:
        if (s.level_index == WE_LEVEL_INDEX) != has_we:
            continue
        if keys is not None and (s.id, s.level_index) not in keys:
            continue
        filtered.append(s)
    record_groups = _group_by_type(conds, "record")
    return [
        s
        for s in filtered
        if all(
            any(c.record(s) for c in group if c.record)
            for group in record_groups.values()
        )
    ]


def run_chu_combo(
    conds: "list[ChuCond]",
    rows: "list[ChuSongData]",
    scores: "list[ChuScore]",
) -> "ChuComboResult | ChuComboEmpty":
    """执行条件组合（舞萌 ``run_combo`` 同构，纯函数零 IO）：

    过滤（:func:`filter_chu_scores`）→ 排序覆盖（最后声明者）→ 形态二分
    组装（含谱面类 → 平铺 top50 / 纯成绩类 → 拆分旧30+新20，不足留白）。
    成绩集空 → 照常返回空组装（渲染空槽卡，对齐两上游）。
    """
    filtered = filter_chu_scores(conds, rows, scores)
    if isinstance(filtered, ChuComboEmpty):
        return filtered

    # 排序覆盖：取最后声明者（寸=分数降序 / 名刀=超出量升序；舞萌 §9.0 同规）；
    # 默认单曲 rating 降序（两源直下发，缺 0 兜底）
    sort_key = next(
        (c.sort_key for c in reversed(conds) if c.sort_key is not None),
        lambda s: s.rating or 0.0,
    )

    flat = any(c.ctype in CHART_COND_TYPES for c in conds)
    title = conds_title(conds)
    if flat:
        ordered = sorted(filtered, key=sort_key, reverse=True)[:50]
        total = sum(s.rating or 0.0 for s in ordered)
        return ChuComboResult(
            title=title,
            flat=True,
            old_scores=ordered,
            new_scores=[],
            total_rating=total,
        )

    # 拆分：旧 30（版本 ≠ 当前批次）+ 新 20（= 当前批次），不足留白不回退
    ver_map = _version_map_of(rows)
    old: "list[ChuScore]" = []
    new: "list[ChuScore]" = []
    for s in filtered:
        version = ver_map.get((s.id, s.level_index))
        (new if version == CN_CURRENT_VERSION else old).append(s)
    old.sort(key=sort_key, reverse=True)
    new.sort(key=sort_key, reverse=True)
    old, new = old[:30], new[:20]
    total = sum(s.rating or 0.0 for s in old) + sum(s.rating or 0.0 for s in new)
    return ChuComboResult(
        title=title, flat=False, old_scores=old, new_scores=new, total_rating=total
    )
