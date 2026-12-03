"""查歌族中二分派（C1）：中二态下的查歌/是什么歌/id 查询与文本渲染。

呈现形态：中二侧 C1 无成绩与渲染（C2 起接成绩、C2 起接主题渲染），全部
**文本回复**——单曲详情（各难度标级+定数）/ 列表 25 行分页；日服 fallback
与「日服限定」标注对齐舞萌查歌五路径的措辞（core.songs 单源复用）。

本模块无注册副作用（指令 matcher 与 handler 在 :mod:`.matchers`，此处只
提供分派函数）；数据出口 = core.chunithm_songs（CN/JP 双视图 + 别名继承
索引），WE 搜索域排除在该服务内收口。
"""

from nonebot_plugin_alconna.uniseg import UniMessage

from ...core.songs import SINGLE_JP_NOTE, list_jp_note
from ...core.chunithm_songs import (
    chart_line,
    version_display,
    category_display,
    chu_song_service,
)
from ...core.games.chunithm.fusion import ChuSongData

PAGE_SIZE = 25
"""中二查歌列表每页行数（对齐舞萌查歌列表口径）。"""

NOT_FOUND = "没有找到这样的乐曲。\n※ 中二侧别名可用「添加本地别名 <id> <别名>」补充。"


def reply_text(text: str) -> UniMessage:
    """at 前导空格统一出口（对齐舞萌 ``plugins.music_query.render`` 口径）。"""
    return UniMessage.text(f" {text}")


def _detail_lines(row: ChuSongData) -> str:
    """单曲详情文本（ID/曲名/曲师/分类/版本/BPM + 各谱面行）。

    谱面行按难度序（BAS→ULT→WE）；分类为「-」时不占行（JP-only 行可能
    两侧分类皆缺）。"""
    lines = [f"「{row.id}」{row.title}"]
    lines.append(f"曲师：{row.artist}")
    lines.append(f"分类：{category_display(row)}｜版本：{version_display(row)}")
    if row.bpm:
        lines.append(f"BPM：{row.bpm}")
    lines.extend(chart_line(c) for c in sorted(row.charts, key=lambda c: c.difficulty))
    return "\n".join(lines)


def _list_lines(rows: "list[ChuSongData]", flags: list[bool]) -> str:
    """列表行（id 标题 版本，逐条日服限定标注对齐舞萌）。"""
    return "\n".join(
        f"「{r.id}」 {r.title}（{version_display(r)}）{'（日服限定）' if f else ''}"
        for r, f in zip(rows, flags)
    )


async def _finish_detail(row: ChuSongData, jp: bool, *, header: str = "") -> None:
    """单结果出详情文本；日服限定附标注（单结果从简，任务边界）。"""
    text = _detail_lines(row)
    if header:
        text = f"{header}\n{text}"
    if jp:
        text += f"\n{SINGLE_JP_NOTE}"
    await reply_text(text).finish(at_sender=True)


async def _finish_list(
    rows: "list[ChuSongData]",
    flags: "list[bool] | None",
    page: int,
    *,
    header: str = "",
) -> None:
    """多结果列表文本（25/页；flags 与本页行对齐后附列表级日服说明）。"""
    page_rows, _total = _page_rows(rows, page)
    shown = page_rows
    if flags is None:
        flags = [False] * len(shown)
    else:
        start = (page - 1) * PAGE_SIZE
        flags = flags[start : start + PAGE_SIZE]
    head = f"{header}\n" if header else ""
    note = list_jp_note([bool(f) for f in flags])
    text = head + _list_lines(shown, flags)
    if note:
        text += f"\n{note}"
    if len(rows) > PAGE_SIZE:
        text += (
            f"\n第 {page} 页（共 {len(rows)} 首），"
            f"可「中二查歌 <关键词> {page + 1}」翻页"
        )
    await reply_text(text).finish(at_sender=True)


def _page_rows(rows: "list[ChuSongData]", page: int) -> "tuple[list[ChuSongData], int]":
    start = max(page - 1, 0) * PAGE_SIZE
    return rows[start : start + PAGE_SIZE], max(1, -(-len(rows) // PAGE_SIZE))


async def render_rows(
    rows: "list[ChuSongData]",
    page: int,
    *,
    jp_flags: "list[bool] | None" = None,
    header: str = "",
) -> None:
    """1 首详情、多首列表（25/页）的统一出口；空列表交调用方兜底。"""
    if not rows:
        return
    if len(rows) == 1:
        jp = bool(jp_flags and jp_flags[0])
        await _finish_detail(rows[0], jp, header=header)
    await _finish_list(rows, jp_flags, page, header=header)


async def search(kind: str, query, page: int = 1) -> None:
    """五路查歌中二分派：CN 视图未命中 → JP 视图兜底 + 日服限定标注。

    ``kind`` ∈ {"title", "artist", "bpm", "ds", "designer"}；``query`` 为
    关键词（bpm/ds 传 (min, max) 闭区间）。pending 兜底不适用（中二无
    pending 概念，落雪/otoge 双源日更）。
    """
    if kind == "title":
        rows = await chu_song_service.search_title(query)
        jp_rows = await chu_song_service.search_title(query, "jp")
    elif kind == "artist":
        rows = await chu_song_service.search_artist(query)
        jp_rows = await chu_song_service.search_artist(query, "jp")
    elif kind == "bpm":
        rows = await chu_song_service.search_bpm(*query)
        jp_rows = await chu_song_service.search_bpm(query[0], query[1], "jp")
    elif kind == "designer":
        rows = await chu_song_service.search_designer(query)
        jp_rows = await chu_song_service.search_designer(query, "jp")
    else:
        lo, hi = min(query), max(query)
        rows = await chu_song_service.search_level_value(lo, hi)
        jp_rows = await chu_song_service.search_level_value(lo, hi, "jp")
    if rows:
        await render_rows(rows, page)
        return
    if jp_rows:
        flags = [not r.is_cn for r in jp_rows]
        await render_rows(jp_rows, page, jp_flags=flags)
        return
    await reply_text(NOT_FOUND).finish(at_sender=True)


async def lookup_name(name: str, page: int = 1) -> None:
    """「是什么歌」中二链：CN 别名 → JP 别名 → 标题兜底（两视图）→ id。

    柚子投票提示为舞萌专属，不在此链（柚子源仅舞萌语境）；数字 id 走
    ``resolve_id``（CN 优先、JP 打标）。
    """
    if name.isdigit():
        await id_query(int(name))
        return
    rows, strip_info = await chu_song_service.by_alias_detail(name)
    if not rows:
        rows, strip_info = await chu_song_service.by_alias_detail(name, "jp")
    if rows:
        jp_flags = [not r.is_cn for r in rows]
        header = ""
        if strip_info:
            _stripped, matched, kind = strip_info
            pos = "后缀" if kind == "suffix" else "前缀"
            header = (
                f"提示：别名库已合并谱面形态别名，无需添加「{matched}」{pos}，"
                f"直接搜索「{_stripped}」即可。"
            )
        await render_rows(rows, page, jp_flags=jp_flags, header=header)
        return
    await search("title", name, page)


async def id_query(song_id: int) -> None:
    """id 查询：CN 优先命中直出；JP-only 命中出日服限定标注详情。"""
    hit = await chu_song_service.resolve_id(song_id)
    if hit is None:
        await reply_text(f"未找到ID为「{song_id}」的乐曲").finish(at_sender=True)
    row, jp = hit
    await _finish_detail(row, jp)
