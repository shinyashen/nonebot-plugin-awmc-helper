"""sdvx 静态谱面查询参数与选谱纯函数（不触网、不依赖 NoneBot）。"""

from __future__ import annotations

from ..enums import ChuDifficulty
from ..fusion import ChuSongData, ChuChartData

CHART_PREVIEW_DIFFICULTY_LABELS: dict[ChuDifficulty, str] = {
    ChuDifficulty.BASIC: "BASIC",
    ChuDifficulty.ADVANCED: "ADVANCED",
    ChuDifficulty.EXPERT: "EXPERT",
    ChuDifficulty.MASTER: "MASTER",
    ChuDifficulty.ULTIMA: "ULTIMA",
    ChuDifficulty.WORLDS_END: "WORLD'S END",
}

_DIFFICULTY_WORDS: dict[str, ChuDifficulty] = {
    "绿": ChuDifficulty.BASIC,
    "黄": ChuDifficulty.ADVANCED,
    "红": ChuDifficulty.EXPERT,
    "紫": ChuDifficulty.MASTER,
    "黑": ChuDifficulty.ULTIMA,
    "we": ChuDifficulty.WORLDS_END,
    "world's end": ChuDifficulty.WORLDS_END,
    "basic": ChuDifficulty.BASIC,
    "advanced": ChuDifficulty.ADVANCED,
    "expert": ChuDifficulty.EXPERT,
    "master": ChuDifficulty.MASTER,
    "ultima": ChuDifficulty.ULTIMA,
}


def parse_static_chart_query(text: str) -> tuple[ChuDifficulty, str]:
    """解析 ``[难度]+<查询>``，也兼容空格分隔的 ``[难度] <查询>``。

    未给难度时按紫（MASTER）查询，与舞萌谱面预览及其他难度色指令一致。
    只有前缀完整命中词表才剥离；不认识的 ``xxx+yyy`` 整串当曲名查询，避免
    吃掉带加号的真实曲名。
    """
    raw = text.replace("＋", "+").strip()
    if not raw:
        raise ValueError("用法：谱面预览 [难度]+<歌名/别名/id>")
    if "+" in raw:
        head, tail = raw.split("+", 1)
        difficulty = _DIFFICULTY_WORDS.get(head.strip().lower())
        if difficulty is not None:
            query = tail.strip()
            if not query:
                raise ValueError("用法：谱面预览 [难度]+<歌名/别名/id>")
            return difficulty, query
    head, sep, tail = raw.partition(" ")
    if sep:
        difficulty = _DIFFICULTY_WORDS.get(head.strip().lower())
        if difficulty is not None and tail.strip():
            return difficulty, tail.strip()
    return ChuDifficulty.MASTER, raw


def select_static_chart(
    row: ChuSongData, difficulty: ChuDifficulty
) -> ChuChartData | None:
    """普通难度选谱（不混入 WE 行；同难度 PK 唯一）。"""
    if difficulty == ChuDifficulty.WORLDS_END:
        return None
    return next(
        (
            chart
            for chart in row.charts
            if chart.difficulty == difficulty and not chart.is_we
        ),
        None,
    )


def we_charts_of(row: ChuSongData) -> list[ChuChartData]:
    """曲目名下全部 WE 谱（按 WE 条目 id 升序，供多谱消歧）。"""
    return sorted(
        (chart for chart in row.charts if chart.is_we),
        key=lambda chart: chart.we_id,
    )
