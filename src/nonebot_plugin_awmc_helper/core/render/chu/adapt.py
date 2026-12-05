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


def score_gains_of(row: "ChuSongData", scores: "list") -> "dict[str, float]":
    """详情卡 Ra 角标增益表（Q72，2026-12-05 用户定案）：EXP/MAS/ULT 逐谱面
    「推到 SSS+ 的 Ra 增益」（与推分纯库同口径：ds + 2.15 − 当前 rating，
    缺 rating 按公式回算）；未游玩 / 已达 SSS+ / 无增益不入表。键 = diff_key
    （difficulty.name.lower()），消费方 ``chart_info`` 的 Ra/容错表 SSS+ 列
    右上角角标。"""
    from ...games.chunithm.enums import ChuDifficulty
    from ...games.chunithm.recommend import SSS_PLUS_SCORE, chart_rating_of

    gains: "dict[str, float]" = {}
    for c in row.charts:
        if c.is_we or c.difficulty is ChuDifficulty.WORLDS_END or c.level_value is None:
            continue
        s = next(
            (
                x
                for x in scores
                if x.id == row.id and x.level_index == c.difficulty.value
            ),
            None,
        )
        if s is None or s.score >= SSS_PLUS_SCORE:
            continue
        rating = (
            s.rating
            if s.rating is not None
            else chart_rating_of(c.level_value, s.score)
        )
        gain = round(c.level_value + 2.15 - rating, 2)
        if gain > 0:
            gains[c.difficulty.name.lower()] = gain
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
