"""推分推荐（C3，中二口径）：定数 × 分数增量对单曲 rating 的边际。

中二单曲 rating = 定数 + 分数档加成（官方固定加成表：SSS+ ds+2.15 封顶、
SSS +2.00、SS+ +1.50、SS +1.00、S+ +0.60、S 及以下 +0.00——与渲染层
``render/chu/chart_info.chu_rating_table`` 同源口径，纯库本地同表维护、
test_chu_recommend 守护一致）。**推分边际 = 推到 SSS+（1,009,000）的
rating 增益**，按增益降序推荐；SSS+ 及以上（含 AJC）谱面无 headroom、
定数缺失谱面（BAS/ADV 恒 NULL）无边际可算，均不入候选。

纯库零 IO（D1）：成绩/曲库由调用方装配（CN 视图曲行 + 全量成绩）。
"""

from dataclasses import dataclass

from .enums import ChuDifficulty
from .fusion import ChuSongData, ChuChartData
from .models import ChuScore

SSS_PLUS_SCORE = 1_009_000
"""SSS+ 分数线（rating 加成封顶点；推分目标线）。"""

WE_LEVEL_INDEX = ChuDifficulty.WORLDS_END.value

_BONUS_TIERS: "tuple[tuple[int, float], ...]" = (
    (1_009_000, 2.15),
    (1_007_500, 2.00),
    (1_005_000, 1.50),
    (1_000_000, 1.00),
    (990_000, 0.60),
)
"""分数档 → rating 加成（降序阈值取首个命中；S 及以下 +0.00）。

与 ``render/chu/chart_info.chu_rating_table`` 同源（SSSp ds+2.15 / SSS
+2.00 / SSp +1.50 / SS +1.00 / Sp +0.60 / S +0.00），纯库不 import 渲染。
"""


def bonus_of(score: int) -> float:
    """分数 → 档位加成（S 及以下 0.0）。"""
    for threshold, bonus in _BONUS_TIERS:
        if score >= threshold:
            return bonus
    return 0.0


def chart_rating_of(ds: float, score: int) -> float:
    """定数 × 分数 → 单曲 rating（SSS+ 封顶——超过 1,009,000 不再增值）。"""
    return ds + bonus_of(min(score, SSS_PLUS_SCORE))


@dataclass(frozen=True)
class RecommendItem:
    """单条推分候选：当前成绩 → 推到 SSS+ 的边际增益。"""

    row: ChuSongData
    chart: ChuChartData
    ds: float
    """谱面定数（EXP+ 域；BAS/ADV 恒 None 不入候选）。"""
    score: int
    """当前分数（成绩下发值）。"""
    rating: float
    """当前单曲 rating（源值优先，缺省按 :func:`chart_rating_of` 回算）。"""
    target_score: int
    """目标分数（恒 SSS+ 1,009,000）。"""
    gain: float
    """边际增益 = (ds + 2.15) − 当前 rating。"""

    @property
    def target_rating(self) -> float:
        """目标分数档的单曲 rating = 定数 + 该分数档加成（缺省目标 SSS+ 时
        = ds + 2.15 封顶）。"""
        return self.ds + bonus_of(self.target_score)

    @property
    def diff_name(self) -> str:
        return self.chart.difficulty.name


def recommend_score_up(
    scores: "list[ChuScore]",
    rows: "list[ChuSongData]",
    *,
    top: "int | None" = 10,
    target_score: int = SSS_PLUS_SCORE,
) -> "list[RecommendItem]":
    """推分候选集：全量成绩 ∩ CN 视图曲库 → 有 headroom 的谱面按边际增益
    降序（增益同则定数高者优先、分数低者居前——确定性排序）。

    - WE 成绩不入（无 rating 域）；键查不到（曲库缺档/脏数据）跳过；
    - 定数缺失（BAS/ADV）跳过——无边际可算，不猜标级下限（避免把入门谱
      推成「高增益」假象）；
    - SSS+ 及以上跳过（rating 封顶、零增益）。

    ``top`` 截断条数；**调用方要先分组再截取时必须传 None 取全量**——
    先全局截 top10 再拆旧/新版本两栏，会让其中一侧凑不满（舞萌
    ``rise_recommend`` 即「每侧各取 per_side」口径，2026-12-05 对齐）。

    ``target_score``：推分目标分数线（Q77② A，2026-12-05 用户定案加参数；
    缺省 = SSS+ 1,009,000）——边际改为推到该分数档的 rating 增益
    （``ds + bonus_of(target) − 当前 rating``；目标线超 SSS+ 时加成按封顶
    2.15 计），当前成绩已 ≥ 目标线的谱面零增益不入候选。目标线合法性
    （975,000–1,009,000 档位区间）由调用方校验。
    """
    index: "dict[tuple[int, int], tuple[ChuSongData, ChuChartData]]" = {}
    for row in rows:
        if not row.is_cn:
            continue
        for chart in row.charts:
            if chart.is_we or chart.version_cn is None:
                continue
            index[(row.id, chart.difficulty.value)] = (row, chart)
    target_bonus = bonus_of(target_score)
    items: "list[RecommendItem]" = []
    for s in scores:
        if s.level_index == WE_LEVEL_INDEX or s.score >= target_score:
            continue
        hit = index.get((s.id, s.level_index))
        if hit is None:
            continue
        row, chart = hit
        if chart.level_value is None:
            continue
        ds = chart.level_value
        rating = s.rating if s.rating is not None else chart_rating_of(ds, s.score)
        gain = ds + target_bonus - rating
        if gain <= 0:
            continue
        items.append(
            RecommendItem(
                row=row,
                chart=chart,
                ds=ds,
                score=s.score,
                rating=rating,
                target_score=target_score,
                gain=round(gain, 2),
            )
        )
    items.sort(key=lambda it: (-it.gain, -it.ds, it.score))
    return items if top is None else items[:top]
