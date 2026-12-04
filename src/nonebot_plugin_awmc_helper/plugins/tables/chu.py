"""中二定数表 / 成绩列表 / 完成表 / 版本进度（tables 复用指令的中二分支）。

定数表：标级过滤定数域 + 成绩染色（C3，行尾玩家达成标）；成绩列表（C3）：
全量/条件化成绩文本列表（rating 降序）；完成表（C3）：条件谱面集 + 中二
章法盖章；版本进度（C3）：CN 批次分区游玩进度。条件解析复用条件组合查询
纯库（``filter_chu_scores``/``chart_chu_entries``——谱面键集只过滤成绩，
不排序不截断）。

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


# ---------------------------------------------------------------------------
# 成绩染色共用件（C3：定数表染色 / 完成表盖章 / 版本进度，判定=中二章法
# 天地/绝/勇/hard/clear/rank——成绩侧优先 CLEAR 徽章、缺席回落评级档）
# ---------------------------------------------------------------------------


async def _score_map_of(binding: UserBinding, profile: UserGameProfile):
    """玩家成绩键表 ``{(id, level_index): ChuScore}``（染色/盖章/进度共用）。"""
    from ...core.utils import slow_notice
    from ...core.sources import ChuSourceBase, source_for
    from ...core.games.protocol import GAME_CHUNITHM

    src = source_for(GAME_CHUNITHM, profile.service)
    if not isinstance(src, ChuSourceBase):
        await UniMessage.text(" 当前中二数据源暂不支持该指令").finish(at_sender=True)
    scores = await src.chu_scores_all(binding, profile, notify_slow=slow_notice())
    return {(s.id, s.level_index): s for s in scores}


def _stamp_of(score) -> str:
    """成绩 → 达成标（中二章法）：CLEAR 徽章汉字优先，缺席回落评级档。"""
    if score is None:
        return "未游玩"
    if score.clear is not None:
        label = _CLEAR_DISPLAY.get(score.clear.value)
        if label:
            return label
    rank = score.rank or rank_of_score(score.score)
    return chu_combo.RATE_DISPLAY.get(rank, "已游玩")


async def chunithm_ds_table(
    cond_text: str, page: int, binding: UserBinding, profile: UserGameProfile
) -> None:
    """中二定数表：`<标级>` 过滤谱面定数域 → 文本列表（定数降序）+ **成绩
    染色**（行尾追加玩家成绩标，C3）。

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
    score_map = await _score_map_of(binding, profile)
    diff_enum = {c.name: c for c in ChuDifficulty}
    lines = [
        f"{value:.1f}｜{song_id}｜{title}｜{diff}｜"
        + _stamp_of(score_map.get((song_id, diff_enum[diff].value)))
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


async def chunithm_sheet(
    conds: "list", page: int, binding: UserBinding, profile: UserGameProfile
) -> None:
    """中二完成表（C3）：条件/标级谱面集 → 全量清单 + 中二章法盖章。

    行 ``难度 标级｜id｜曲名｜达标标``；头部完成度 已达标/总数（达标 =
    有成绩即计入，标位展示 CLEAR/评级——与舞萌「13fc完成表」按条件盖章
    不同，中二 v1 不做条件判型收敛，直接展示谱面达成标）。谱面集空 →
    空集文案（版本∩世代矛盾点破同条件50）。
    """
    from ...core.chunithm_score import cn_rows_of, prepare_chu_combo_env
    from ...core.chunithm_songs import CHU_DIFF_DISPLAY

    if conds:
        await prepare_chu_combo_env()
    catalog = await chu_song_service.ensure_loaded()
    entries = chu_combo.chart_chu_entries(conds, cn_rows_of(catalog))
    if isinstance(entries, chu_combo.ChuComboEmpty):
        await UniMessage.text(f" {entries.message}").finish(at_sender=True)
    score_map = await _score_map_of(binding, profile)
    entries = sorted(entries, key=lambda rc: (rc[0].id, rc[1].difficulty.value))
    played = sum(1 for row, chart in entries if _has_score(score_map, row, chart))
    head = (
        f"中二 完成表（{chu_combo.conds_title(conds) if conds else '全库'}）"
        f"：{played}/{len(entries)}（{played / len(entries):.1%}）"
    )
    lines = []
    for row, chart in entries:
        score = _score_of(score_map, row, chart)
        lv = (
            f"{chart.we_kanji}☆{chart.star}".strip()
            if chart.is_we
            else chart.level or "-"
        )
        lines.append(
            f"{CHU_DIFF_DISPLAY[chart.difficulty]} {lv}｜{row.id}｜{row.title}"
            f"｜{_stamp_of(score if score is not None else None)}"
        )
    start = max(page - 1, 0) * PER_PAGE
    shown = lines[start : start + PER_PAGE]
    text = head + "\n" + "\n".join(shown)
    if len(lines) > PER_PAGE:
        text += f"\n第 {page} 页，可带页码翻页"
    await UniMessage.text(" " + text).finish(at_sender=True)


def _has_score(score_map, row, chart) -> bool:
    return _score_of(score_map, row, chart) is not None


def _score_of(score_map, row, chart):
    """谱面 → 玩家成绩（WE 键 we_id/宿主 id 双形态；普通谱 id+难度）。"""
    if chart.is_we:
        return score_map.get((chart.we_id, chart.difficulty.value)) or score_map.get(
            (row.id, chart.difficulty.value)
        )
    return score_map.get((row.id, chart.difficulty.value))


async def chunithm_progress(
    conds: "list", binding: UserBinding, profile: UserGameProfile
) -> None:
    """中二版本进度（C3）：条件谱面集按 **CN 批次分区** 的游玩进度。

    行 ``批次名（码） 已游玩/总数（百分比）``，码降序（新批次在前）；
    头部合计。批次归属取谱面级 ``version_cn``（落雪口径）；WE 随条件
    （默认排除）。条件谱面集空 → 空集文案。
    """
    from ...core.chunithm_score import cn_rows_of, prepare_chu_combo_env
    from ...core.games.chunithm.enums import cn_version_name

    if conds:
        await prepare_chu_combo_env()
    catalog = await chu_song_service.ensure_loaded()
    entries = chu_combo.chart_chu_entries(conds, cn_rows_of(catalog))
    if isinstance(entries, chu_combo.ChuComboEmpty):
        await UniMessage.text(f" {entries.message}").finish(at_sender=True)
    score_map = await _score_map_of(binding, profile)
    buckets: "dict[int, tuple[int, int]]" = {}
    for row, chart in entries:
        code = chart.version_cn or 0
        total, played = buckets.get(code, (0, 0))
        played += 1 if _has_score(score_map, row, chart) else 0
        buckets[code] = (total + 1, played)
    total_all = sum(t for t, _ in buckets.values())
    played_all = sum(p for _, p in buckets.values())
    lines = [
        f"{cn_version_name(code) or str(code)}（{code}）{p}/{t}（{p / t:.1%}）"
        for code, (t, p) in sorted(buckets.items(), reverse=True)
    ]
    head = (
        f"中二 版本进度（{chu_combo.conds_title(conds) if conds else '全库'}）"
        f"：{played_all}/{total_all}（{played_all / total_all:.1%}）"
    )
    text = head + "\n" + "\n".join(lines)
    await UniMessage.text(" " + text).finish(at_sender=True)
