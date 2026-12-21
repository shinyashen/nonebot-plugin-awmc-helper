"""中二谱面静态分支：由共享 ``谱面预览`` 按当前游戏视图调用。

不再注册单独指令；本模块只负责中二难度前缀解析后的选谱、WE 定位辅助信息、
静态图准备与合并转发文案组装。舞萌分支仍走原有动态渲染链路。
"""

from __future__ import annotations

from typing import NoReturn
from dataclasses import dataclass

from ...core.ext.sdvx import SdvxChartNotAvailableError
from ...core.chunithm_songs import chu_song_service
from ...core.games.chunithm.enums import ChuDifficulty
from ...core.games.chunithm.fusion import ChuSongData, ChuChartData
from ...core.render.chu.sdvx_chart import SdvxPreview, load_sdvx_preview
from ...core.games.chunithm.chart_preview import (
    CHART_PREVIEW_DIFFICULTY_LABELS,
    we_charts_of,
    select_static_chart,
    parse_static_chart_query,
)

CHU_STATIC_USAGE = (
    "用法：谱面预览 [难度色]+<歌名/别名/id>\n"
    "难度色：绿/黄/红/紫/黑/WE（缺省紫=MASTER）；优先输出动态视频，"
    "失败时自动尝试静态谱面图。\n"
    "多张 WE 用「谱面预览 WE+<we_id>」指定。"
)

_NOT_FOUND = (
    "未找到该中二曲目，请确认曲名/别名，或先用「中二查歌」确认 id 后使用"
    "「谱面预览 紫+id」指定"
)

_NO_STATIC_IMAGE = "该谱面暂无静态图片预览。"

_USE_TIPS = (
    "【使用提示】\n"
    "· 切换难度：绿/黄/红/紫/黑/WE，缺省紫=MASTER；优先动态视频，"
    "失败时降级静态图\n"
    "· WORLD'S END：用「谱面预览 WE+<we_id>」直达；同曲多张按返回列表指定\n"
    "示例：谱面预览 红+曲名 / 谱面预览 WE+8020"
)


class ChuStaticNotice(Exception):
    """需要直接以文本回复的业务提示（交由共享 matcher 发送）。"""

    def __init__(self, text: str) -> None:
        self.text = text
        super().__init__(text)


@dataclass(frozen=True)
class ChuStaticPreview:
    """中二静态预览完成态：曲目、谱面、叠图结果与用户所选难度。"""

    row: ChuSongData
    chart: ChuChartData
    preview: SdvxPreview
    difficulty: ChuDifficulty


def _jp_suffix(jp: bool) -> str:
    return "（日服限定）" if jp else ""


def _finish_song_choices(
    rows: list[tuple[ChuSongData, bool]],
) -> NoReturn:
    lines = ["找到多首匹配曲目，请用 id 指定："]
    lines.extend(f"{row.id}：{row.title}{_jp_suffix(jp)}" for row, jp in rows[:10])
    raise ChuStaticNotice("\n".join(lines))


def _we_label(chart: ChuChartData) -> str:
    star = f"☆{chart.star}" if chart.star is not None else ""
    return f"{chart.we_kanji}{star}".strip() or f"WE {chart.we_id}"


async def _select_normal_chart(
    name: str,
    difficulty: ChuDifficulty,
    *,
    require_static: bool = True,
) -> tuple[ChuSongData, ChuChartData]:
    rows = await chu_song_service.preview_candidates(name)
    if not rows:
        raise ChuStaticNotice(_NOT_FOUND)
    if len(rows) > 1:
        _finish_song_choices(rows)
    row, _jp = rows[0]
    label = CHART_PREVIEW_DIFFICULTY_LABELS[difficulty]
    chart = select_static_chart(row, difficulty)
    if chart is None:
        raise ChuStaticNotice(f"该曲目没有 {label} 难度。")
    if require_static and not chart.chart_link:
        raise ChuStaticNotice(_NO_STATIC_IMAGE)
    return row, chart


async def _select_we_chart(
    name: str,
    *,
    require_static: bool = True,
) -> tuple[ChuSongData, ChuChartData]:
    # 直接给 WE 条目 id 时优先解析：WE-only 行（不在普通搜索域）也能定位。
    if name.isdigit():
        hit = await chu_song_service.find_we_chart(int(name))
        if hit is not None:
            row, chart, _jp = hit
            if require_static and not chart.chart_link:
                raise ChuStaticNotice(_NO_STATIC_IMAGE)
            return row, chart

    rows = await chu_song_service.preview_candidates(name)
    if not rows:
        raise ChuStaticNotice(_NOT_FOUND)
    matches = [(row, chart, jp) for row, jp in rows for chart in we_charts_of(row)]
    if not matches:
        raise ChuStaticNotice("该曲目没有 WORLD'S END 谱。")
    if len(matches) == 1:
        row, chart, _jp = matches[0]
        if require_static and not chart.chart_link:
            raise ChuStaticNotice(_NO_STATIC_IMAGE)
        return row, chart

    lines = ["找到多张 WORLD'S END 谱，请用「谱面预览 WE+<we_id>」指定："]
    deduped: set[tuple[int, int]] = set()
    for row, chart, jp in matches:
        key = (row.id, chart.we_id)
        if key in deduped:
            continue
        deduped.add(key)
        suffix = "（无静态图）" if not chart.chart_link else ""
        lines.append(
            f"WE+{chart.we_id}：{row.title}{_jp_suffix(jp)} {_we_label(chart)}{suffix}"
        )
    raise ChuStaticNotice("\n".join(lines))


async def prepare_chu_static_preview(text: str) -> ChuStaticPreview:
    """解析中二难度前缀、定位谱面并加载/叠合 sdvx 静态图。"""
    difficulty, name = parse_static_chart_query(text)
    row, chart = (
        await _select_we_chart(name)
        if difficulty == ChuDifficulty.WORLDS_END
        else await _select_normal_chart(name, difficulty)
    )
    try:
        preview = await load_sdvx_preview(
            chart.chart_link,
            title=row.title,
            designer=chart.note_designer,
            we_kanji=chart.we_kanji,
        )
    except SdvxChartNotAvailableError as exc:
        raise ChuStaticNotice(_NO_STATIC_IMAGE) from exc
    return ChuStaticPreview(
        row=row,
        chart=chart,
        preview=preview,
        difficulty=difficulty,
    )


def _difficulty_label(chart: ChuChartData) -> str:
    label = CHART_PREVIEW_DIFFICULTY_LABELS[chart.difficulty]
    if chart.is_we:
        badge = _we_label(chart)
        if chart.we_kanji or chart.star is not None:
            return f"{label} {badge}"
        return label
    level = chart.level.strip()
    return f"{label} {level}" if level else label


def format_chu_static_info(item: ChuStaticPreview) -> str:
    """合并转发第 2 条：曲目、难度、谱师与物量分布。"""
    lines = [
        f"【歌曲信息】{item.row.title}",
        f"难度：{_difficulty_label(item.chart)}",
    ]
    if item.chart.note_designer:
        lines.append(f"谱师：{item.chart.note_designer}")
    notes = item.chart.notes
    if notes is not None:
        lines.extend(
            [
                "音符分布："
                f"TAP {notes.tap} · HOLD {notes.hold} · SLIDE {notes.slide} · "
                f"AIR {notes.air} · FLICK {notes.flick}",
                f"总音符：{notes.total}",
            ]
        )
    return "\n".join(lines)


def chu_static_tips_text() -> str:
    """合并转发第 3 条：中二静态谱面的操作提示。"""
    return _USE_TIPS
