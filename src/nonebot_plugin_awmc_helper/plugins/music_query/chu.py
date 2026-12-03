"""查歌族中二分派（C1）：中二态下的查歌/是什么歌/id 查询与 mint 出图。

呈现形态：单曲命中出**谱面详情卡**（mint C4 定稿版式 1200×1300）、多曲
命中出**曲目列表图**（mint C7 曲卡双列网格 24/页）；日服 fallback 与
「日服限定」标注对齐舞萌查歌五路径的措辞（core.songs 单源复用），标注以
文本段附于图后。曲绘经落雪 CDN 本地缓存预取（并发 8，缺失回占位图）。

本模块无注册副作用（指令 matcher 与 handler 在 :mod:`.matchers`，此处只
提供分派函数）；数据出口 = core.chunithm_songs（CN/JP 双视图 + 别名继承
索引），WE 搜索域排除在该服务内收口；渲染版式 = core.render.chu（数据
适配单源 core.render.chu.adapt）。
"""

import asyncio

from nonebot_plugin_alconna.uniseg import UniMessage

from ...core.songs import SINGLE_JP_NOTE
from ...core.render.chu import adapt
from ...core.render.chu import assets as chu_assets
from ...core.render.tools import image_to_bytes
from ...core.chunithm_songs import chu_song_service
from ...core.render.chu.song_list import PER_PAGE, draw_song_list
from ...core.games.chunithm.fusion import ChuSongData
from ...core.render.chu.chart_info import render_chart_info

PAGE_SIZE = PER_PAGE
"""中二查歌列表每页曲卡数（C7 双列网格 12 行）。"""

NOT_FOUND = "没有找到这样的乐曲。\n※ 中二侧别名可用「添加本地别名 <id> <别名>」补充。"

_JACKET_CONCURRENCY = 8
"""曲绘预取并发上限（落雪 CDN 频控约束，单页 24 张 8 并发秒级）。"""


def reply_text(text: str) -> UniMessage:
    """at 前导空格统一出口（对齐舞萌 ``plugins.music_query.render`` 口径）。"""
    return UniMessage.text(f" {text}")


async def _prefetch_jackets(rows: "list[ChuSongData]") -> None:
    """页内曲绘批量预取（best-effort：失败回占位图，不影响出图）。"""
    sem = asyncio.Semaphore(_JACKET_CONCURRENCY)

    async def _one(row: ChuSongData) -> None:
        async with sem:
            await chu_assets.ensure_jacket(row.id, image_hash=row.image)

    await asyncio.gather(*(_one(r) for r in rows))


async def _finish_detail(row: ChuSongData, jp: bool, *, header: str = "") -> None:
    """单结果出详情卡；日服限定附标注文本段（单结果从简，任务边界）。"""
    await chu_assets.ensure_jacket(row.id, image_hash=row.image)
    d = adapt.detail_dict(
        row,
        chu_assets.jacket_image(row.id),
        chu_assets.version_logo_image(row),
    )
    png = image_to_bytes(render_chart_info(d))
    msg = UniMessage.image(raw=png)
    suffix = "".join(
        part
        for part in (
            f"\n{header}" if header else "",
            f"\n{SINGLE_JP_NOTE}" if jp else "",
        )
        if part
    )
    if suffix:
        msg = msg.text(suffix)
    await msg.finish(at_sender=True)


async def _finish_list(
    rows: "list[ChuSongData]",
    page: int,
    *,
    jp_flags: "list[bool] | None" = None,
    header: str = "",
) -> None:
    """多结果出列表图（24/页）；日服限定按本页 flags 附列表级说明。

    flags 与**全量行**对齐（JP 判定发生在定位层），翻页切片后仅统计本页
    命中（对齐舞萌 list_jp_note 的「列表中包含/均为」口径）。"""
    start = (page - 1) * PAGE_SIZE
    page_rows = rows[start : start + PAGE_SIZE]
    if not page_rows:
        page = max(1, -(-len(rows) // PAGE_SIZE))
        start = (page - 1) * PAGE_SIZE
        page_rows = rows[start : start + PAGE_SIZE]
    await _prefetch_jackets(page_rows)
    page_flags = [bool(f) for f in (jp_flags or [])[start : start + PAGE_SIZE]]
    jp_note = ""
    if page_flags and any(page_flags):
        jp_note = (
            "列表中曲目均为日服限定歌曲"
            if all(page_flags)
            else "列表中包含日服限定歌曲"
        )
    dicts = [
        adapt.list_dict(
            r, chu_assets.jacket_image(r.id), chu_assets.version_logo_image(r)
        )
        for r in page_rows
    ]
    png = image_to_bytes(draw_song_list(dicts, page, jp_note=jp_note))
    msg = UniMessage.image(raw=png)
    if header:
        msg = msg.text(f"\n{header}")
    await msg.finish(at_sender=True)


async def render_rows(
    rows: "list[ChuSongData]",
    page: int,
    *,
    jp_flags: "list[bool] | None" = None,
    header: str = "",
) -> None:
    """1 首详情卡、多首列表图（24/页）的统一出口；空列表交调用方兜底。"""
    if not rows:
        return
    if len(rows) == 1:
        jp = bool(jp_flags and jp_flags[0])
        await _finish_detail(rows[0], jp, header=header)
    await _finish_list(rows, page, jp_flags=jp_flags, header=header)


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
    if kind == "title":
        # 标题（两视图）全 miss → 别名兜底（用户实测口径 2026-12-03：
        # 「中二查歌 祝福荣光」应命中别名——与「是什么歌」共用定位链；
        # lookup_name 尾部的标题兜底再进本分支时别名必已 miss，无递归）
        rows, strip_info = await chu_song_service.by_alias_detail(query)
        if not rows:
            rows, strip_info = await chu_song_service.by_alias_detail(query, "jp")
        if rows:
            header = ""
            if strip_info:
                _stripped, matched, pos_kind = strip_info
                pos = "后缀" if pos_kind == "suffix" else "前缀"
                header = (
                    f"提示：别名库已合并谱面形态别名，无需添加「{matched}」{pos}，"
                    f"直接搜索「{_stripped}」即可。"
                )
            flags = [not r.is_cn for r in rows]
            await render_rows(rows, page, jp_flags=flags, header=header)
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
