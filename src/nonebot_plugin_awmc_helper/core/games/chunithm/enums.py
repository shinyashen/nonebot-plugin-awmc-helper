"""中二节奏枚举与常量（值域对照落雪 API / Rikka ``_schema.py``，勿自造）。

区服版本双轨（D12 定案，CN/JP 不做舞萌式 carry-forward 推导）：

- **CN 版本码**：落雪数字码，500 步进两段（旧框 10000–15500、新框 20000–24000），
  语义 = 国服批次码；谱面级 ``version`` 与歌级同空间；
- **JP 版本代名**：otoge-db ``version`` 字符串 = 曲**初登场代**（22 代，2026-12
  时点止于 Mate）；
- 两轨独立推进（国服当前 X-VERSE、落后日服约 2 代），映射表仅作**显示用**
  （按码取该批次主流日服代名），不是数据换算依据——逐曲对拍实测（2026-12-03，
  落雪 1466 曲 × otoge 现役 id join）：22000 批主流 LUMINOUS、24000 批主流
  X-VERSE，批次与日服首发代存在少量混入（每批 1–2 曲），显示按主流归属。
"""

import enum


class ChuDifficulty(enum.IntEnum):
    """谱面难度（落雪 ``difficulty`` 0–5）。"""

    BASIC = 0
    ADVANCED = 1
    EXPERT = 2
    MASTER = 3
    ULTIMA = 4
    WORLDS_END = 5


class ChuClearType(str, enum.Enum):
    """CLEAR 类型（落雪 ``clear`` 值域）。

    ``str`` 双继承而非 ``enum.StrEnum``（后者 3.11+，项目下限 3.10）。
    """

    CATASTROPHY = "catastrophy"
    ABSOLUTE = "absolute"
    BRAVE = "brave"
    HARD = "hard"
    CLEAR = "clear"
    FAILED = "failed"


class ChuFullComboType(str, enum.Enum):
    """FULL COMBO 类型（落雪 ``full_combo`` 值域）。"""

    AJC = "alljusticecritical"
    """ALL JUSTICE CRITICAL"""
    AJ = "alljustice"
    """ALL JUSTICE"""
    FC = "fullcombo"
    """FULL COMBO"""


class ChuFullChainType(str, enum.Enum):
    """FULL CHAIN 类型（落雪 ``full_chain`` 值域）。"""

    FULLCHAIN = "fullchain"
    """铂 FULL CHAIN"""
    FULLCHAIN2 = "fullchain2"
    """金 FULL CHAIN"""


class ChuRankType(str, enum.Enum):
    """评级类型（落雪 ``rank`` 值域）。"""

    SSSP = "sssp"
    SSS = "sss"
    SSP = "ssp"
    SS = "ss"
    SP = "sp"
    S = "s"
    AAA = "aaa"
    AA = "aa"
    A = "a"
    BBB = "bbb"
    BB = "bb"
    B = "b"
    C = "c"
    D = "d"


_RANK_THRESHOLDS: tuple[tuple[int, ChuRankType], ...] = (
    (1_009_000, ChuRankType.SSSP),
    (1_007_500, ChuRankType.SSS),
    (1_005_000, ChuRankType.SSP),
    (1_000_000, ChuRankType.SS),
    (990_000, ChuRankType.SP),
    (975_000, ChuRankType.S),
    (950_000, ChuRankType.AAA),
    (925_000, ChuRankType.AA),
    (900_000, ChuRankType.A),
    (800_000, ChuRankType.BBB),
    (700_000, ChuRankType.BB),
    (600_000, ChuRankType.B),
    (500_000, ChuRankType.C),
)


def rank_of_score(score: int) -> ChuRankType:
    """中二分数（0–1,010,000）→ 评级（官方固定阈值表）。

    水鱼成绩记录不带 rank 字段，由本函数按分数推导；落雪成绩缺省时同口径兜底。
    """
    for threshold, rank in _RANK_THRESHOLDS:
        if score >= threshold:
            return rank
    return ChuRankType.D


# ---------------------------------------------------------------------------
# rating 色档（10 档阈值；对照 Rikka painters/chunithm/_config.py 实测口径，
# 降序自上而下取首个 ``rating >= threshold`` 的档位）
# ---------------------------------------------------------------------------

RATING_COLOR_THRESHOLDS: tuple[tuple[float, str], ...] = (
    (17.00, "rainbow"),
    (16.00, "platinum"),
    (15.25, "gold"),
    (14.50, "silver"),
    (13.25, "bronze"),
    (12.00, "murasaki"),
    (10.00, "red"),
    (7.00, "orange"),
    (4.00, "green"),
    (0.00, "green"),
)


def rating_color(rating: float) -> str:
    """rating → 色档名（低于全部阈值回落 green）。"""
    for threshold, color in RATING_COLOR_THRESHOLDS:
        if rating >= threshold:
            return color
    return "green"


# ---------------------------------------------------------------------------
# 版本表（区服双轨，显示用映射；依据见模块 docstring）
# ---------------------------------------------------------------------------

CN_VERSION_NAMES: dict[int, str] = {
    10000: "CHUNITHM",
    10500: "CHUNITHM PLUS",
    11000: "CHUNITHM AIR",
    11500: "CHUNITHM AIR PLUS",
    12000: "CHUNITHM STAR",
    12500: "CHUNITHM STAR PLUS",
    13000: "CHUNITHM AMAZON",
    13500: "CHUNITHM AMAZON PLUS",
    14000: "CHUNITHM CRYSTAL",
    14500: "CHUNITHM CRYSTAL PLUS",
    15000: "CHUNITHM PARADISE",
    15500: "CHUNITHM PARADISE LOST",
    20000: "CHUNITHM NEW",
    20500: "CHUNITHM NEW PLUS",
    21000: "CHUNITHM SUN",
    21500: "CHUNITHM SUN PLUS",
    22000: "CHUNITHM LUMINOUS",
    22500: "CHUNITHM LUMINOUS PLUS",
    23000: "CHUNITHM VERSE",
    24000: "CHUNITHM X-VERSE",
}
"""CN 版本码 → 显示名（该批次主流日服代名，2026-12-03 逐曲对拍定案）。

日服 X-VERSE-X / Mate 尚未进入国服，码待国服跟进时按 500 步进续表。
"""

JP_VERSION_ORDER: tuple[str, ...] = (
    "無印",
    "PLUS",
    "AIR",
    "AIR+",
    "STAR",
    "STAR+",
    "AMAZON",
    "AMAZON+",
    "CRYSTAL",
    "CRYSTAL+",
    "PARADISE",
    "PARADISE×",
    "NEW",
    "NEW+",
    "SUN",
    "SUN+",
    "LUMINOUS",
    "LUMINOUS+",
    "VERSE",
    "X-VERSE",
    "X-VERSE-X",
    "Mate",
)
"""日服 22 代代名（初登场时间序；otoge-db ``version`` 值域全集，2026-12-03
实测：各代 date_added 时间带严格单调不交错）。"""


def cn_version_name(code: int | None) -> str | None:
    """CN 版本码 → 显示名；未知码返回 None（禁猜，调用方自行兜底）。"""
    if code is None:
        return None
    return CN_VERSION_NAMES.get(code)


def jp_version_index(name: str | None) -> int | None:
    """日服代名 → 序号（``JP_VERSION_ORDER`` 下标）；未知代名返回 None。"""
    if name is None:
        return None
    try:
        return JP_VERSION_ORDER.index(name)
    except ValueError:
        return None
