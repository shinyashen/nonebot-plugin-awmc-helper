"""查歌族中二分派（C1）：中二态下的查歌/是什么歌/id 查询与 mint 出图。

呈现形态**逐分支对齐舞萌查歌族**（2026-12-04 真机反馈修正）：
- 查歌：1 首详情卡（mint C4 1200×1300；日服兜底命中的限定标注在图前，
  对齐舞萌 ``_render_jp_result``）/ 2–5 首**文本列表** / >5 首列表图
  （mint C7 曲卡双列 24/页，页脚页码按全量曲数计 + 图后翻页提示）；
- 是什么歌（含数字入口）：1 首详情卡 +「您要找的是不是这首？」
  （日服标注在图前，对齐舞萌 ``song_lookup_reply``）/ 多首**文本列表
  全列**（「找到N首曲目」+※ id 提示，不分页——对齐舞萌多条目形态）；
- id 指令：详情卡（日服标注在图后，对齐舞萌 ``query_chart``）。
曲绘经落雪 CDN 本地缓存预取（并发 8，缺失回占位图）；日服限定措辞复用
舞萌单源（``SINGLE_JP_NOTE``/``list_jp_note``）。

本模块无注册副作用（指令 matcher 与 handler 在 :mod:`.matchers`，此处只
提供分派函数）；数据出口 = core.chunithm_songs（CN/JP 双视图 + 别名继承
索引），WE 搜索域排除在该服务内收口；渲染版式 = core.render.chu（数据
适配单源 core.render.chu.adapt）。
"""

import asyncio

from nonebot_plugin_alconna.uniseg import UniMessage

from ...core.songs import SINGLE_JP_NOTE, list_jp_note
from ...core.render.chu import adapt
from ...core.render.chu import assets as chu_assets
from ...core.render.tools import image_to_bytes
from ...core.chunithm_songs import chu_song_service, chu_entries_list_text
from ...core.render.chu.song_list import PER_PAGE, draw_song_list
from ...core.games.chunithm.fusion import ChuSongData
from ...core.render.chu.chart_info import render_chart_info

PAGE_SIZE = PER_PAGE
"""中二查歌列表每页曲卡数（C7 双列网格 12 行）。"""

NOT_FOUND = "没有找到这样的乐曲。\n※ 如果是别名请使用「XXX是什么歌」指令进行查询哦。"
"""查歌 miss 文案（与舞萌 ``plugins.music_query.render.NOT_FOUND`` 逐字一致）。"""


def _lookup_not_found(name: str) -> str:
    """是什么歌 miss 文案（对齐舞萌专属 error_msg；「添加别名」→「添加本地
    别名」——中二无柚子申请通道）。"""
    return (
        f"未找到别名为「{name}」的歌曲\n"
        "※ 可以使用「添加本地别名」指令给该乐曲添加别名\n"
        "※ 如果是歌名的一部分，请使用「查歌」指令进行查询哦。"
    )


_JACKET_CONCURRENCY = 8
"""曲绘预取并发上限（落雪 CDN 频控约束，单页 24 张 8 并发秒级）。"""


def reply_text(text: str) -> UniMessage:
    """at 前导空格统一出口（对齐舞萌 ``plugins.music_query.render`` 口径）。"""
    return UniMessage.text(f" {text}")


async def detail_gains(
    session, event, row: "ChuSongData"
) -> "dict[str, dict[str, float]] | None":
    """详情卡 Ra 增益角标的数据侧（Q72，2026-12-05）：只读解析绑定（不建行
    不门禁），有中二查询凭据时 best-effort 拉全量成绩 → adapt 增益表；
    未绑定 / 数据源不支持 / 成绩链路失败一律 None（卡面版式零变化）。"""
    from ...core.binding import peek_query_binding_game
    from ...core.games.protocol import GAME_CHUNITHM

    binding, profile = await peek_query_binding_game(session, event, GAME_CHUNITHM)
    if binding is None or profile is None:
        return None
    from ...core.sources import ChuSourceBase, source_for

    src = source_for(GAME_CHUNITHM, profile.service)
    if not isinstance(src, ChuSourceBase):
        return None
    try:
        # 总 Rating 净增益模拟需要 B30/N20 侧列表 → 拉 b50（与 scores_all
        # 同端点量级；可选增强路径——任何失败（凭据/网络/解析）一律静默
        # 丢角标，绝不影响详情卡主输出）
        result = await src.chu_b50(binding, profile)
    except Exception:  # noqa: BLE001——best-effort，见上
        return None
    return adapt.score_gains_of(row, result.bests)


async def _hint_jackets(rows: "list[ChuSongData]") -> None:
    """页内任一曲绘未落盘 → 发「生成中」提示（曲绘下载期有反馈）。

    时序对齐舞萌谱面预览（2026-12-06 用户口径：网络获取也算出卡必要
    前置，不让用户白等）；仅查歌族入口调用——random_song/fortune/guess
    的出卡流有自己的前置输出，不加提示。
    """
    if any(not chu_assets.jacket_path(r.id).exists() for r in rows):
        await UniMessage.text(" 中二查歌生成中：完成后自动发送。").send(at_sender=True)


async def _prefetch_jackets(rows: "list[ChuSongData]") -> None:
    """页内曲绘批量预取（best-effort：失败回占位图，不影响出图）。"""
    sem = asyncio.Semaphore(_JACKET_CONCURRENCY)

    async def _one(row: ChuSongData) -> None:
        async with sem:
            await chu_assets.ensure_jacket(row.id, image_hash=row.image)

    await asyncio.gather(*(_one(r) for r in rows))


async def _finish_detail(
    row: ChuSongData,
    jp: bool,
    *,
    header: str = "",
    hint: str = "",
    jp_before: bool = False,
    gains: "dict[str, dict[str, float]] | None" = None,
) -> None:
    """单结果出详情卡（对齐舞萌单结果分支）。

    ``gains``：Ra 增益角标表（:func:`detail_gains`，Q72）；None = 未绑定/
    静默失败，卡面保持纯谱面信息形态。

    ``jp_before``：日服限定标注位置——是什么歌在图前（舞萌
    ``song_lookup_reply`` 形态）、id 指令在图后（舞萌 ``query_chart``
    形态）。``hint``：图后提示（是什么歌的「您要找的是不是这首？」）。
    文本段一律**不带前导 \n**（图片段自身换行，带前导会渲染空行）。
    """
    await chu_assets.ensure_jacket(row.id, image_hash=row.image)
    d = adapt.detail_dict(
        row,
        chu_assets.jacket_image(row.id),
        chu_assets.version_logo_image(row),
    )
    if gains:
        d["score_gains"] = gains
    png = image_to_bytes(render_chart_info(d))
    pre = [
        part for part in (header, SINGLE_JP_NOTE if jp and jp_before else "") if part
    ]
    msg = UniMessage()
    if pre:
        # 图前文本紧跟 at 段，前导空格口径同 ``reply_text``
        msg = msg.text(" " + "\n".join(pre))
    msg = msg.image(raw=png)
    post = [
        part for part in (SINGLE_JP_NOTE if jp and not jp_before else "", hint) if part
    ]
    if post:
        msg = msg.text("\n".join(post))
    await msg.finish(at_sender=True)


async def _finish_list(
    rows: "list[ChuSongData]",
    page: int,
    *,
    jp_flags: "list[bool] | None" = None,
    header: str = "",
    header_before: bool = False,
    page_hint: bool = False,
) -> None:
    """多结果出列表图（24/页）；日服限定按本页 flags 附列表级说明。

    flags 与**全量行**对齐（JP 判定发生在定位层），翻页切片后仅统计本页
    命中（对齐舞萌 list_jp_note 的「列表中包含/均为」口径）。``page_hint``：
    确有下一页时图后附翻页提示（查歌列表分支，对齐舞萌 ``_render_result``；
    相似标题兜底的列表图无翻页语义，不附）。"""
    total = len(rows)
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
    # 全量曲数必须传给渲染层：只传本页 dict 时页脚按本页条数算，翻页后
    # 恒显「第 1/1 页 · 共 24 首」
    png = image_to_bytes(draw_song_list(dicts, page, total=total, jp_note=jp_note))
    msg = UniMessage()
    if header and header_before:
        # 前缀文本在**图前**（舞萌相似标题分支 _reply(prefix).image() 形态）
        msg = msg.text(f" {header}")
    msg = msg.image(raw=png)
    if header and not header_before:
        msg = msg.text(header)  # 图片段自身换行，勿加前导 \n
    if page_hint and page < -(-total // PAGE_SIZE):
        # 翻页提示对齐舞萌 _render_result 列表分支（图后文本，图片段自身换行）；
        # 仅在确有下一页时附（末页页脚已含页码/总数；舞萌末页仍提示翻页属其
        # 既有口径，未跟随）
        msg = msg.text(
            f"第 {page} 页，共 {total} 首，可用「查歌 <标题> {page + 1}」翻页"
        )
    await msg.finish(at_sender=True)


def _text_lines(
    rows: "list[ChuSongData]",
    flags: "list[bool]",
    *,
    form: str,
    header: "str | None" = None,
) -> str:
    """多结果文本列表（对齐舞萌两形态）。

    - ``form="search"``：舞萌 ``_render_result``/``_render_jp_result`` 的
      ≤5 文本（逐行「id」标题，日服 fallback 逐条后缀 + 列表级说明）；
    - ``form="lookup"``：舞萌 ``song_lookup_reply`` 多条目形态（「找到N个
      谱面」→ 曲级改「N首曲目」+※ id 提示）；``header`` 可覆写首行
      （标题兜底用「未找到别名…但找到N个相似标题」前缀，对齐舞萌该分支
      文案——但中二统一出文本而非 >5 图，用户口径 2026-12-04）。
    """
    if form == "lookup":
        # 列表格式单源 core（查分 minfo 歧义提示同格式，各持副本曾漂移）
        return chu_entries_list_text(
            rows, flags, hint="※ 请使用「id xxxxx」查询指定曲目", header=header
        )
    else:
        lines = [
            f"「{r.id}」 {r.title}{'（日服限定）' if f else ''}"
            for r, f in zip(rows, flags)
        ]
    if note := list_jp_note(flags):
        lines.append(note)
    return "\n".join(lines)


async def render_rows(
    rows: "list[ChuSongData]",
    page: int,
    *,
    jp_flags: "list[bool] | None" = None,
    header: str = "",
    form: str = "search",
    session=None,
    event=None,
) -> None:
    """多结果分档出口（逐分支对齐舞萌）：1 首详情卡 / 是什么歌多首文本
    全列 / 查歌 2–5 首文本 / 查歌 >5 首列表图（24/页）；空列表交调用方。

    ``session``/``event`` 提供时单结果分支 best-effort 取 Ra 增益角标（Q72，
    未绑定零开销）。"""
    if not rows:
        return
    flags = jp_flags or [False] * len(rows)
    if len(rows) == 1:
        # 单结果的日服限定标注一律在图前：是什么歌对齐舞萌 song_lookup_reply，
        # 查歌日服兜底对齐舞萌 _render_jp_result（同为 _reply(标注).image() 形态）
        gains = (
            await detail_gains(session, event, rows[0]) if session is not None else None
        )
        await _finish_detail(
            rows[0],
            flags[0],
            header=header,
            hint="您要找的是不是这首？" if form == "lookup" else "",
            jp_before=True,
            gains=gains,
        )
        return
    if form == "lookup" or len(rows) <= 5:
        text = _text_lines(rows, flags, form=form)
        if header:
            text += f"\n{header}"
        await reply_text(text).finish(at_sender=True)
        return
    await _finish_list(
        rows, page, jp_flags=flags, header=header, page_hint=form == "search"
    )


async def search(kind: str, query, page: int = 1, *, session=None, event=None) -> None:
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
        await _hint_jackets(rows)
        await render_rows(rows, page, session=session, event=event)
        return
    if jp_rows:
        flags = [not r.is_cn for r in jp_rows]
        await _hint_jackets(jp_rows)
        await render_rows(jp_rows, page, jp_flags=flags, session=session, event=event)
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
            await _hint_jackets(rows)
            await render_rows(
                rows, page, jp_flags=flags, header=header, session=session, event=event
            )
            return
    await reply_text(NOT_FOUND).finish(at_sender=True)


async def lookup_name(name: str, page: int = 1, *, session=None, event=None) -> None:
    """「是什么歌」中二链：CN 别名 → JP 别名 → 标题兜底（两视图）→ id。

    柚子投票提示为舞萌专属，不在此链（柚子源仅舞萌语境）；数字 id 走
    ``resolve_id``（CN 优先、JP 打标）。
    """
    if name.isdigit():
        # 数字入口 = 是什么歌语义：单结果带「您要找的是不是这首？」+
        # 日服标注图前（舞萌 search_alias_song 数字分支同款）
        hit = await chu_song_service.resolve_id(int(name))
        if hit is None:
            await reply_text(f"未找到ID为「{name}」的乐曲").finish(at_sender=True)
        row, jp = hit
        gains = await detail_gains(session, event, row) if session is not None else None
        await _hint_jackets([row])
        await _finish_detail(
            row, jp, hint="您要找的是不是这首？", jp_before=True, gains=gains
        )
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
        await _hint_jackets(rows)
        await render_rows(
            rows,
            page,
            jp_flags=jp_flags,
            header=header,
            form="lookup",
            session=session,
            event=event,
        )
        return
    # 别名 miss → **JP 视图标题兜底**（精确对齐舞萌 entries_for_name：
    # 是什么歌不查 CN 标题，JP 标题命中即按 song_lookup_reply 形态出——
    # 多条目文本列表/单条目卡，无前缀。2026-12-04「星是什么歌」实测：
    # 舞萌正是此路径给文字列表）
    rows = await chu_song_service.search_title(name, "jp")
    if rows:
        await _hint_jackets(rows)
        await render_rows(
            rows,
            page,
            jp_flags=[not r.is_cn for r in rows],
            form="lookup",
            session=session,
            event=event,
        )
        return
    # 全 miss → CN 相似标题兜底（对齐舞萌 search_alias_song 尾部：
    # 「未找到别名…但找到N个相似标题」前缀，≤5 文本 / >5 列表图[前缀在图前]）
    rows = await chu_song_service.search_title(name)
    if not rows:
        await reply_text(_lookup_not_found(name)).finish(at_sender=True)
    prefix = f"未找到别名为「{name}」的歌曲，但找到「{len(rows)}」个相似标题的曲目："
    if len(rows) <= 5:
        lines = [prefix]
        lines += [f"「{r.id}」 {r.title}" for r in rows]
        lines.append("※ 请使用「id xxxxx」查询指定曲目")
        await reply_text("\n".join(lines)).finish(at_sender=True)
    await _hint_jackets(rows)
    await _finish_list(rows, page, header=prefix, header_before=True)


async def id_query(song_id: int, *, session=None, event=None) -> None:
    """id 查询：CN 优先命中直出；JP-only 命中出日服限定标注详情。"""
    hit = await chu_song_service.resolve_id(song_id)
    if hit is None:
        await reply_text(f"未找到ID为「{song_id}」的乐曲").finish(at_sender=True)
    row, jp = hit
    gains = await detail_gains(session, event, row) if session is not None else None
    await _hint_jackets([row])
    await _finish_detail(row, jp, gains=gains)
