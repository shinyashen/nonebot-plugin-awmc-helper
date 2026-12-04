"""中二定数表 / 成绩列表（tables 复用指令的中二分支）：文本列表族。

定数表（C1）：仅曲库不依赖成绩；成绩染色 C3 随 ``chu_score_list`` 的
成绩链路接入。成绩列表（C3）：全量/条件化成绩文本列表（rating 降序），
条件解析复用条件组合查询纯库（``filter_chu_scores``——谱面键集只过滤
成绩，不排序不截断）。

空条件/非标级条件静默返回（对齐解析失败静默惯例：「紫谱」「东方」等舞萌
combo 条件不适用中二；「中二定数表」裸形态在舞萌侧是 combo 类别语义，
本分支静默不夺走，D13）。
"""

import re

from nonebot_plugin_alconna.uniseg import UniMessage

from ...core.store import UserBinding, UserGameProfile
from ...core.chunithm_songs import CHU_DIFF_DISPLAY, chu_song_service
from ...core.games.chunithm import combo as chu_combo
from ...core.games.chunithm.enums import (
    ChuDifficulty,
    ChuFullComboType,
    rank_of_score,
)

_LEVEL_RE = re.compile(r"^[0-9]{1,2}\+?$")
"""中二标级形态：整数 + 可选「+」（otoge/落雪标级词表口径，1–15）。"""

USAGE = " 用法：chu <标级>定数表（如 chu 14定数表 / chu 13+定数表 2）"
"""无标级条件的穿透形态提示（显式前缀已是明确指令意图，给用法而非静默）。"""

_CONST_DOMAIN = frozenset(
    {ChuDifficulty.EXPERT, ChuDifficulty.MASTER, ChuDifficulty.ULTIMA}
)
"""定数表过滤的难度域（bas/adv 无定数、WE 无定数，不参与）。"""

PER_PAGE = 40
"""文本列表每页行数（单屏可读上限）。"""

_FC_DISPLAY: "dict[str, str]" = {
    ChuFullComboType.FC.value: "FC",
    ChuFullComboType.AJ.value: "AJ",
    ChuFullComboType.AJC.value: "AJC",
}

_CLEAR_DISPLAY: "dict[str, str]" = {
    "catastrophy": "天地",
    "absolute": "绝",
    "brave": "勇",
    "hard": "hard",
    "clear": "clear",
    "failed": "failed",
}


async def chunithm_ds_table(cond_text: str, page: int) -> None:
    """中二定数表：`<标级>` 过滤谱面定数域 → 文本列表（定数降序）。

    无条件/非标级条件静默 return；「chu/chunithm + 空白」前缀形态由
    matchers 的专属 matcher 接管，进本函数的是中二态 active_game 路径
    （如「14定数表」）。
    """
    level = cond_text.strip()
    if not level or not _LEVEL_RE.fullmatch(level):
        return
    rows: list[tuple[float, int, str, str]] = []
    catalog = await chu_song_service.ensure_loaded()
    for song in catalog.values():
        if not song.is_cn:
            continue
        for chart in song.charts:
            if (
                chart.difficulty in _CONST_DOMAIN
                and chart.level == level
                and chart.level_value is not None
            ):
                rows.append(
                    (chart.level_value, song.id, song.title, chart.difficulty.name)
                )
    if not rows:
        await UniMessage.text(f" 中二曲库没有标级 {level} 的定数谱面").finish(
            at_sender=True
        )
    rows.sort(key=lambda item: (-item[0], item[1], item[3]))
    lines = [
        f"{value:.1f}｜{song_id}｜{title}｜{diff}"
        for value, song_id, title, diff in rows
    ]
    start = max(page - 1, 0) * PER_PAGE
    shown = lines[start : start + PER_PAGE]
    text = f"中二 标级 {level} 定数表（{len(rows)} 谱面，按定数降序）\n" + "\n".join(
        shown
    )
    if len(rows) > PER_PAGE:
        text += f"\n第 {page} 页，可「chu {level}定数表 {page + 1}」翻页"
    await UniMessage.text(" " + text).finish(at_sender=True)


async def chunithm_score_list(
    conds: "list | None",
    page: int,
    binding: UserBinding,
    profile: UserGameProfile,
) -> None:
    """中二成绩列表（C3）：全量（conds=None）/条件化成绩文本列表。

    rating 降序（缺 rating 尾置）；行格式
    ``rating｜score 评级 连击 CLEAR｜难度｜id｜曲名``；WE 成绩随 has_we
    条件出入（默认排除，与条件组合查询同口径）。谱面集空
    （ChuComboEmpty）文案终止；成绩集空提示不终止翻页口径。
    """
    from ...core.utils import slow_notice
    from ...core.sources import ChuSourceBase, source_for
    from ...core.chunithm_score import cn_rows_of, prepare_chu_combo_env
    from ...core.games.protocol import GAME_CHUNITHM

    src = source_for(GAME_CHUNITHM, profile.service)
    if not isinstance(src, ChuSourceBase):
        await UniMessage.text(" 当前中二数据源暂不支持成绩列表").finish(at_sender=True)
    if conds:
        await prepare_chu_combo_env()
    catalog = await chu_song_service.ensure_loaded()
    scores = await src.chu_scores_all(binding, profile, notify_slow=slow_notice())
    # 过滤统一走 filter_chu_scores（conds=[] = 无条件全量，WE 默认排除——
    # 与条件组合查询同口径；谱面集空仅在带条件时可能出现）
    filtered = chu_combo.filter_chu_scores(conds or [], cn_rows_of(catalog), scores)
    if isinstance(filtered, chu_combo.ChuComboEmpty):
        await UniMessage.text(f" {filtered.message}").finish(at_sender=True)
    scores = filtered
    scores = sorted(scores, key=lambda s: s.rating or 0.0, reverse=True)

    def _title_of(score) -> str:
        if score.song_name:
            return score.song_name
        row = catalog.get(score.id)
        return row.title if row is not None else f"ID {score.id}"

    lines = []
    for s in scores:
        rank = chu_combo.RATE_DISPLAY.get(s.rank or rank_of_score(s.score), "-")
        badges = [f"{s.score:,}", rank]
        if s.full_combo is not None:
            badges.append(_FC_DISPLAY.get(s.full_combo.value, s.full_combo.value))
        if s.clear is not None:
            badges.append(_CLEAR_DISPLAY.get(s.clear.value, s.clear.value))
        diff = CHU_DIFF_DISPLAY.get(ChuDifficulty(s.level_index), str(s.level_index))
        lines.append(
            f"{s.rating:.2f}｜{' '.join(badges)}｜{diff}｜{s.id}｜{_title_of(s)}"
            if s.rating is not None
            else f"-｜{' '.join(badges)}｜{diff}｜{s.id}｜{_title_of(s)}"
        )
    head = "中二 成绩列表"
    if conds:
        head = f"中二 成绩列表（{chu_combo.conds_title(conds)}）"
    if not scores:
        await UniMessage.text(f" {head}：没有符合条件的成绩").finish(at_sender=True)
    start = max(page - 1, 0) * PER_PAGE
    shown = lines[start : start + PER_PAGE]
    text = f"{head}（共 {len(scores)} 条，rating 降序）\n" + "\n".join(shown)
    if len(lines) > PER_PAGE:
        text += f"\n第 {page} 页，可带页码翻页（如「chu 成绩列表 {page + 1}」）"
    await UniMessage.text(" " + text).finish(at_sender=True)
