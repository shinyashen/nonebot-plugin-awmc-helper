"""渲染数据适配（ChuSongData 表行 → mint 版式 dict，中二查歌出图单源）。

渲染函数（chart_info/song_list）不触库不触网——曲绘与版本 Logo 以
PIL Image 注入；本模块负责表行 → 版式 dict 的**唯一**适配口径：

- ``diffs`` 固定 5 槽（BAS→ULT）：详情卡槽为
  ``{lv_str, const, charter, notes, has_chart}``（bas/adv 官方不公布定数，
  ``lv_str`` 只显标级；缺谱面槽 ``has_chart=False`` 走「没有该谱面」占位）；
  列表卡槽为定数串数组（bas/adv 无定数 → ``None`` 显 `-`）；
- WE 形态：WE-only 行出列表卡 ``is_we=True`` + ``we_label``（kanji☆star）；
  宿主行的 WE 谱面不进定数条（对齐搜索域排 WE 口径）；
- 版本 Logo：CN 批次码/JP 代名 → 22 代序号（显示映射，不做数据换算，D12）。
"""

import re

from PIL import Image

from ...games.chunithm.enums import ChuDifficulty
from ...games.chunithm.fusion import ChuSongData, ChuChartData


def _charts_by_diff(row: ChuSongData) -> "dict[ChuDifficulty, ChuChartData]":
    """非 WE 谱面按难度归槽（0–4；WE 谱面不进难度域）。"""
    return {c.difficulty: c for c in row.charts if not c.is_we}


def lv_str_of(chart: "ChuChartData | None") -> "str | None":
    """难度槽的标级行（``13+ (13.7)``；无具体定数 fallback 标级下限；
    标级都无（异常数据）只显标级串，不出 ``x (None)``）。"""
    if chart is None or not chart.level:
        return None
    const = const_of(chart)
    if const is None:
        return chart.level
    return f"{chart.level} ({format_const(const)})"


def const_of(chart: "ChuChartData | None") -> "float | None":
    """谱面有效定数：官方值优先，缺失 fallback 到**标级下限**（用户口径
    2026-12-03：`3` → 3.0、`7+` → 7.5——中二定数 n 级 = n.0 起、n+ = n.5 起；
    otoge 历史曲 EXP 段与官方未公布代实测）。Ra/容错计算与展示统一用它，
    不再出「未公布」占位。无标级（异常数据）返回 None。"""
    if chart is None:
        return None
    if chart.level_value:
        return chart.level_value
    m = re.fullmatch(r"(\d{1,2})(\+?)", chart.level)
    if m is None:
        return None
    return int(m.group(1)) + (0.5 if m.group(2) else 0.0)


def format_const(value: "float | None") -> "str | None":
    """定数显示串（详情卡 lv_str 与列表条共用的一位小数口径）。"""
    return f"{value:.1f}" if value is not None else None


def detail_dict(
    row: ChuSongData,
    jacket: Image.Image,
    ver_logo: "Image.Image | None",
    *,
    genre: "str | None" = None,
) -> dict:
    """详情卡（chart_info）版式 dict。"""
    charts = _charts_by_diff(row)
    diffs = []
    for diff in (
        ChuDifficulty.BASIC,
        ChuDifficulty.ADVANCED,
        ChuDifficulty.EXPERT,
        ChuDifficulty.MASTER,
        ChuDifficulty.ULTIMA,
    ):
        c = charts.get(diff)
        diffs.append(
            {
                "lv_str": lv_str_of(c),
                "const": const_of(c),
                "charter": (c.note_designer or None) if c else None,
                "notes": (c.notes.model_dump() if c and c.notes else None),
                "has_chart": c is not None,
            }
        )
    return {
        "id": str(row.id),
        "title": row.title,
        "artist": row.artist,
        "genre": genre or (row.genre_cn or row.genre_jp or "-"),
        "bpm": str(row.bpm),
        "ver_logo": ver_logo,
        "jacket": jacket,
        "diffs": diffs,
    }


def list_dict(
    row: ChuSongData,
    jacket: Image.Image,
    ver_logo: "Image.Image | None",
    *,
    genre: "str | None" = None,
) -> dict:
    """列表卡（song_card）版式 dict：``diffs`` = 5 定数串数组（None = `-`）。"""
    charts = _charts_by_diff(row)
    consts = []
    for diff in (
        ChuDifficulty.BASIC,
        ChuDifficulty.ADVANCED,
        ChuDifficulty.EXPERT,
        ChuDifficulty.MASTER,
        ChuDifficulty.ULTIMA,
    ):
        c = charts.get(diff)
        consts.append(format_const(const_of(c)))
    d = {
        "id": str(row.id),
        "title": row.title,
        "artist": row.artist,
        "genre": genre or (row.genre_cn or row.genre_jp or "-"),
        "bpm": str(row.bpm),
        "ver_logo": ver_logo,
        "jacket": jacket,
        "diffs": consts,
        "is_we": False,
        "we_label": "",
    }
    if row.charts and all(c.is_we for c in row.charts):
        # WE-only 行（宿主已删/从未以非 WE 形态在役）：柔彩全宽条
        we = row.charts[0]
        star = f"☆{we.star}" if we.star is not None else ""
        d["is_we"] = True
        d["we_label"] = f"WORLD'S END  {we.we_kanji} {star}".strip()
    return d


def we_label_of(row: ChuSongData) -> str:
    """WE 行的展示标签（kanji + star；详情卡侧暂不渲染 WE 槽——C1 只出
    普通难度域，WE 详情随 C2+ 成绩链路）。"""
    we = next((c for c in row.charts if c.is_we), None)
    if we is None:
        return ""
    star = f"☆{we.star}" if we.star is not None else ""
    return f"WORLD'S END  {we.we_kanji} {star}".strip()


_TIER_SCORES: "dict[str, int]" = {
    # Ra/容错表六档分数线（档位定义线 = 该档加成的下限分数；与
    # recommend._BONUS_TIERS 阈值同源，加分小标按「打到该分数线」取 Ra 值）
    "SSSp": 1_009_000,
    "SSS": 1_007_500,
    "SSp": 1_005_000,
    "SS": 1_000_000,
    "Sp": 990_000,
    "S": 975_000,
}

_B30_CAP, _N20_CAP = 30, 20
"""B30/N20 名单容量（加分小标的「侧满」判据，b50 渲染切片同口径）。"""

_RATING_DIVISOR = 50
"""官方显示 Rating = 名单合计 ÷ 50（B30 + 新曲 20 共 50 槽）——加分小标
折算显示增量的除数（合计差 ÷ 50）。"""


def score_gains_of(row: "ChuSongData", chu_bests) -> "dict[str, dict[str, float]]":
    """详情卡 Ra 加分小标表（Q72 v3，2026-12-05 用户定案，对齐舞萌 NB
    ``new_best_score`` 语义并折算到显示 Rating 尺度）：EXP/MAS/ULT × 六档
    分数线，增益 = 打到该分数线后**显示总分（Rating）的上涨量**（非单曲
    Ra 差）——先按名单合计差结算再 ÷ ``_RATING_DIVISOR``：

    - 谱面按登场版本落侧：当前批次（``version_cn == CN_CURRENT_VERSION``）
      → N20、旧版本 → B30，两侧独立结算（舞萌 b35/b15 分侧同构）；
    - 该谱面已在侧内 → 合计差 = 该档 Ra − 既有 Ra（打不平既有值 = 零）；
    - 未入侧且**侧未满** → 合计差 = 该档 Ra 全额；
    - 未入侧且侧满 → 合计差 = 该档 Ra − 侧内最低（顶替末位）；
    - 合计差 ÷ 50 折算显示增量，<0.01 不显示（负/零增益自然落入）。

    返回 ``{diff_key: {tier_key(=chu_rating_table 键): 增益}}``，消费方
    ``chart_info`` 在 Ra/容错表对应单元格 Ra 值右上角画 ``↑x.xx``。
    """
    from ...games.chunithm.combo import CN_CURRENT_VERSION
    from ...games.chunithm.enums import ChuDifficulty
    from ...games.chunithm.recommend import chart_rating_of

    gains: "dict[str, dict[str, float]]" = {}
    for c in row.charts:
        if (
            c.is_we
            or c.version_cn is None
            or c.level_value is None
            or c.difficulty
            not in (ChuDifficulty.EXPERT, ChuDifficulty.MASTER, ChuDifficulty.ULTIMA)
        ):
            continue
        # 当前批次谱面只在 N20 侧有意义（新曲分数不占 B30 池），反之亦然
        side_is_new = c.version_cn == CN_CURRENT_VERSION
        side = (chu_bests.new_bests if side_is_new else chu_bests.bests)[
            : (_N20_CAP if side_is_new else _B30_CAP)
        ]
        full = len(side) >= (_N20_CAP if side_is_new else _B30_CAP)
        key = (row.id, c.difficulty.value)
        old = next((s.rating for s in side if (s.id, s.level_index) == key), None)
        lowest = min((s.rating or 0.0 for s in side), default=0.0)
        tier_gains: "dict[str, float]" = {}
        for tier, tier_score in _TIER_SCORES.items():
            value = round(chart_rating_of(c.level_value, tier_score), 2)
            if old is not None:
                gain = value - old if value >= old else 0.0
            elif not full:
                gain = value
            else:
                gain = value - lowest
            gain = gain / _RATING_DIVISOR
            if gain < 0.01:  # 折算后的显示增量 <0.01 不显示（用户口径）
                continue
            tier_gains[tier] = round(gain, 2)
        if tier_gains:
            gains[c.difficulty.name.lower()] = tier_gains
    return gains


async def detail_png(row: ChuSongData) -> bytes:
    """行 → mint 详情卡 PNG bytes（曲绘缺失先 ensure，落雪 CDN 本地缓存）。

    猜歌揭晓 / 今日运势 / 随机曲等多个子插件的共享出图出口——子插件之间
    禁止互相 import（硬规则 2），共享下沉 core 单源（与查歌族
    ``plugins.music_query.chu._finish_detail`` 同一渲染链）。"""
    from . import assets as chu_assets
    from ..tools import image_to_bytes
    from .chart_info import render_chart_info

    await chu_assets.ensure_jacket(row.id, image_hash=row.image)
    d = detail_dict(
        row,
        chu_assets.jacket_image(row.id),
        chu_assets.version_logo_image(row),
    )
    return image_to_bytes(render_chart_info(d))


__all__ = [
    "detail_dict",
    "detail_png",
    "format_const",
    "list_dict",
    "lv_str_of",
    "score_gains_of",
    "we_label_of",
]
