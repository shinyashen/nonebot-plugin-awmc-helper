"""查歌指令入口：查歌 / 是什么歌 / id 三个 matcher 及其 handler。

多游戏分派（D3/D5，C1）：复用指令 handler 内按会话生效游戏分派——中二
走 :mod:`.chu`（文本呈现），舞萌维持原渲染路径（D13 零破坏）。游戏前缀
「中二查歌」/「chu 查歌」/「mai id 123」等由正则头部的可选前缀组承接
（词表单源 ``GAME_PREFIX_HEADS`` 派生交替）；「是什么歌」不收前缀
（曲名歧义保护，registry 词表边界规则）。
"""

import re
from re import Match

from nonebot import on_regex
from nonebot.params import RegexMatched
from nonebot.adapters import Event
from nonebot_plugin_uninfo import Session, UniSession
from nonebot_plugin_alconna.uniseg import UniMessage

from . import chu as chu_query
from .render import (
    NOT_FOUND,
    _reply,
    _banquet_card,
    _render_query_result,
    _render_pending_result,
)
from .resolve import (
    _vote_hint,
    _split_page,
    parse_range_args,
)
from ...constants import DEFAULT_THEME, display_song_id
from ...core.help import CommandSpec, help_registry
from ...core.songs import song_service
from ...core.store import UserBinding
from ...core.utils import handle_errors, song_not_found_text
from ...core.render import song as song_render
from ...core.binding import SessionBinding
from ...core.chart_card import (
    JP_ONLY_NOTE,
    chart_card_bytes,
    resolve_card_view,
    song_lookup_reply,
)
from ...core.games.protocol import GAME_MAIMAI, GAME_CHUNITHM, GameId
from ...core.games.registry import GAME_PREFIX_HEADS, resolve_session_game

# 游戏前缀词交替（最长优先；词表单源 registry，勿手写副本）
_PREFIX_ALT = "|".join(
    re.escape(head) for head in sorted(GAME_PREFIX_HEADS, key=len, reverse=True)
)

# 前缀空白类在交替组**外**（组内拼接会把 [...]* 并进交替末分支——f-string
# 插值陷阱：「中二 查歌」空格形态全灭，仅末词分支恰好吃空白，2026-12-03 实测）
search = on_regex(
    rf"(?i)^({_PREFIX_ALT})?[\s·・]*(定数|bpm|曲师|谱师)?查歌\s?(.*)", block=True
)
# 无 ^ 锚是**有意沿用** Hoshino 功能基准的宽松形态（末尾「是什么歌」即触发，
# maimaiDX commands/mai_search.py 同式；本仓其余 matcher 均 ^$ 锚定，勿「顺手
# 收紧」破坏基准口径）。不收游戏前缀：曲名含「中二」等前缀词的查询保护
search_alias_song = on_regex(r"(.+)是(?:什么|啥)歌[？?]?([0-9]+)?$", block=True)
# 「id <数字>」查询形态（指令 matcher 与「是什么歌」入口共用单源；
# matcher 的 (?i) 前缀与调用侧 re.IGNORECASE 等价，勿单侧收紧）
_ID_PATTERN = r"^id\s?([0-9]+)$"
query_chart = on_regex(rf"(?i)^({_PREFIX_ALT})?[\s·・]*id\s?([0-9]+)$", block=True)


def _explicit_game(match: "Match[str]", index: int) -> "GameId | None":
    """前缀捕获组 → 显式游戏（词表归一；无前缀 None）。"""
    prefix = (match.group(index) or "").strip().lower()
    return GAME_PREFIX_HEADS.get(prefix) if prefix else None


@search.handle()
@handle_errors()
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    binding: UserBinding = SessionBinding(),
    match: Match[str] = RegexMatched(),
):
    game = await resolve_session_game(session, _explicit_game(match, 1))
    cmd = match.group(2)
    rest = (match.group(3) or "").strip()
    if game == GAME_CHUNITHM:
        # session/event 透传：单结果详情卡 best-effort 附 Ra 增益角标（Q72）
        if not cmd and not rest:
            await _reply(chu_query.NOT_FOUND).finish(at_sender=True)
        if cmd == "定数":
            a_list = rest.split()
            try:
                ds1, ds2, page = parse_range_args(a_list, "定数")
            except ValueError as e:
                await _reply(str(e)).finish(at_sender=True)
            await chu_query.search("ds", (ds1, ds2), page, session=session, event=event)
        elif cmd == "bpm":
            a_list = rest.split()
            try:
                b1, b2, page = parse_range_args(a_list, "bpm")
            except ValueError as e:
                await _reply(str(e)).finish(at_sender=True)
            await chu_query.search("bpm", (b1, b2), page, session=session, event=event)
        elif cmd == "曲师":
            if not rest:
                await _reply("曲师查歌「曲师」「页数」").finish(at_sender=True)
            name, page = _split_page(rest.split())
            await chu_query.search("artist", name, page, session=session, event=event)
        elif cmd == "谱师":
            if not rest:
                await _reply("谱师查歌「谱师」「页数」").finish(at_sender=True)
            name, page = _split_page(rest.split())
            await chu_query.search("designer", name, page, session=session, event=event)
        else:
            if not rest:
                await _reply(chu_query.NOT_FOUND).finish(at_sender=True)
            title, page = _split_page(rest.split())
            await chu_query.search("title", title, page, session=session, event=event)
        return
    if not cmd and not rest:
        await _reply(NOT_FOUND).finish(at_sender=True)
    a_list = rest.split()

    if cmd == "定数":
        try:
            ds1, ds2, page = parse_range_args(a_list, "定数")
        except ValueError as e:
            await _reply(str(e)).finish(at_sender=True)
        songs = await song_service.by_level_value(min(ds1, ds2), max(ds1, ds2))
        await _render_query_result(
            songs,
            lambda: song_service.jp_by_level_value(min(ds1, ds2), max(ds1, ds2)),
            page,
            binding,
            lambda: song_service.pending_by_level_value(min(ds1, ds2), max(ds1, ds2)),
        )
    elif cmd == "bpm":
        try:
            b1, b2, page = parse_range_args(a_list, "bpm")
        except ValueError as e:
            await _reply(str(e)).finish(at_sender=True)
        songs = await song_service.by_bpm(min(b1, b2), max(b1, b2))
        await _render_query_result(
            songs,
            lambda: song_service.jp_by_bpm(min(b1, b2), max(b1, b2)),
            page,
            binding,
        )
    elif cmd == "曲师":
        if not a_list:
            await _reply("曲师查歌「曲师」「页数」").finish(at_sender=True)
        name, page = _split_page(a_list)
        songs = await song_service.by_artist(name)
        await _render_query_result(
            songs,
            lambda: song_service.jp_by_artist(name),
            page,
            binding,
        )
    elif cmd == "谱师":
        if not a_list:
            await _reply("谱师查歌「谱师」「页数」").finish(at_sender=True)
        name, page = _split_page(a_list)
        songs = await song_service.by_note_designer(name)
        await _render_query_result(
            songs,
            lambda: song_service.jp_by_note_designer(name),
            page,
            binding,
        )
    else:
        if not a_list:
            await _reply(NOT_FOUND).finish(at_sender=True)
        title, page = _split_page(a_list)
        songs = await song_service.by_title_fuzzy(title)
        await _render_query_result(
            songs,
            lambda: song_service.jp_by_title_fuzzy(title),
            page,
            binding,
            lambda: song_service.pending_by_title_fuzzy(title),
        )


@search_alias_song.handle()
@handle_errors()
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    binding: UserBinding = SessionBinding(),
    match: Match[str] = RegexMatched(),
):
    name = match.group(1).strip()
    page = int(match.group(2) or 1)

    # 不收游戏前缀（曲名歧义保护）：按会话当前游戏分派
    if await resolve_session_game(session, None) == GAME_CHUNITHM:
        await chu_query.lookup_name(name, page, session=session, event=event)
        return

    error_msg = (
        f"未找到别名为「{name}」的歌曲\n"
        "※ 可以使用「添加别名」指令给该乐曲添加别名\n"
        "※ 如果是歌名的一部分，请使用「查歌」指令查询哦。"
    )
    # 条目 → 回复单源在 core song_lookup_reply（分数线无难度色回退共用）
    entries = await song_service.entries_for_name(name)
    if entries:
        await (await song_lookup_reply(entries, binding)).finish(at_sender=True)

    # 柚子投票中提示（网络失败静默跳过）
    vote_msg = await _vote_hint(name)
    if vote_msg:
        await _reply(vote_msg).finish(at_sender=True)

    # 纯数字 → ID（查分器 id 形状推断谱面类型：≤4 位 SD、5 位 DX、6 位宴）
    if name.isdigit():
        hit = await song_service.resolve_raw_chart(int(name))
        if hit is not None:
            song, prefer, jp, utage_diff = hit
            card_song, jp_card = await resolve_card_view(song, binding)
            png = (
                await _banquet_card(
                    card_song,
                    utage_diff,
                    jp,
                    theme=binding.theme or DEFAULT_THEME,
                )
                if utage_diff is not None
                else await chart_card_bytes(card_song, binding, prefer, jp or jp_card)
            )
            note = f"\n{JP_ONLY_NOTE}" if jp and utage_diff is None else ""
            await (
                UniMessage.image(raw=png)
                # QQ 里图片段自身换行，文本不加前导 \n（否则渲染出空行）
                .text(f"您要找的是不是这首？{note}")
                .finish(at_sender=True)
            )
    if idm := re.match(_ID_PATTERN, name, re.IGNORECASE):
        hit = await song_service.resolve_raw_chart(int(idm.group(1)))
        if hit is None:
            await _reply(song_not_found_text(idm.group(1))).finish(at_sender=True)
        song, prefer, jp_only, _utage_diff = hit
        card_song, jp_card = await resolve_card_view(song, binding)
        # 此别名入口不渲染宴会卡（与「id xxx」指令的口径差异属既有行为）
        png = await chart_card_bytes(card_song, binding, prefer, jp_only or jp_card)
        msg = _reply(JP_ONLY_NOTE) if jp_only else UniMessage()
        await msg.image(raw=png).text("您要找的是不是这首？").finish(at_sender=True)

    # pending 兜底：输入本身是新曲歌名（id 未收录，CN/JP 视图与
    # 别名索引均不可见）——别名投票提示之后、相似标题兜底之前出临时卡
    await _render_pending_result(
        await song_service.pending_by_title_fuzzy(name),
        theme=binding.theme or DEFAULT_THEME,
    )

    # 标题关键词兜底
    result = await song_service.by_title_fuzzy(name)
    if not result:
        await _reply(error_msg).finish(at_sender=True)
    # 两支共用的「未找到但相似标题命中」前缀（差异仅在列表 vs 整图发送形态）
    not_found_prefix = (
        f"未找到别名为「{name}」的歌曲，但找到「{len(result)}」个相似标题的曲目：\n"
    )
    if len(result) <= 5:
        msg = not_found_prefix
        msg += "".join(f"「{display_song_id(s)}」 {s.title}\n" for s in result)
        msg += "※ 请使用「id xxxxx」查询指定曲目"
        await _reply(msg.rstrip("\n")).finish(at_sender=True)
    # 列表图走条目展开（双谱曲 SD/DX 两行）；≤5 文本分支维持曲级行——
    # 前缀计数「找到 N 个」按曲计，展开会造成行数与计数错位
    await (
        _reply(not_found_prefix)
        .image(
            raw=song_render.song_list_bytes(
                song_render.list_entries(result),
                page,
                theme=binding.theme or DEFAULT_THEME,
            )
        )
        .finish(at_sender=True)
    )


@query_chart.handle()
@handle_errors()
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    binding: UserBinding = SessionBinding(),
    match: Match[str] = RegexMatched(),
):
    _id = match.group(2)
    # 显式游戏前缀（中二 id / chu id）单次执行（D3）；无前缀按当前游戏
    game = await resolve_session_game(session, _explicit_game(match, 1))
    if game == GAME_CHUNITHM:
        await chu_query.id_query(int(_id), session=session, event=event)
        return
    # 数字 id 解析单源 core ``resolve_raw_chart``（6 位宴 diff_id 定位 / DX 展示
    # id 回查 / 形状推类型，与「是什么歌」别名入口同口径）
    # 正则 ^id\s?([0-9]+)$ 保证恒为数字
    hit = await song_service.resolve_raw_chart(int(_id))
    if hit is None:
        await _reply(song_not_found_text(_id)).finish(at_sender=True)
    song, card_prefer, jp, utage_diff = hit
    card_song, jp_card = await resolve_card_view(song, binding)
    png = (
        await _banquet_card(
            card_song,
            utage_diff,
            jp,
            theme=binding.theme or DEFAULT_THEME,
        )
        if utage_diff is not None
        else await chart_card_bytes(card_song, binding, card_prefer, jp or jp_card)
    )
    reply = UniMessage.image(raw=png)
    if jp:
        # 图片段自身换行，前导 \n 会渲染出空行（用户实测）
        reply = reply.text(JP_ONLY_NOTE)
    await reply.finish(at_sender=True)


# ---------------------------------------------------------------- 帮助声明

_MULTI_GAME = frozenset({GAME_MAIMAI, GAME_CHUNITHM})
"""查歌族为跨游戏复用指令（D5）：同一 matcher 按当前游戏分派
（中二分派随 C1 落地，声明先行供帮助视角筛选）。"""

help_registry.declare(
    plugin="awmc.music_query",
    title="查歌",
    category="query",
    description="按标题/定数/BPM/曲师/谱师/别名/ID 查歌",
    commands=[
        CommandSpec(
            matcher=search,
            games=_MULTI_GAME,
            name="查歌",
            aliases=("定数查歌", "bpm查歌", "曲师查歌", "谱师查歌"),
            brief="按标题/定数/BPM/曲师/谱师查歌（舞萌 25/页、中二 24/页）",
            detail=(
                "格式：查歌 <标题> [页]｜定数查歌 <定数|最小-最大> [页]\n"
                "bpm查歌 <bpm|最小-最大> [页]（页码作第二参数，如 13.5-14.0 2）\n"
                "曲师查歌 <曲师> [页]（大小写不敏感）｜谱师查歌 <谱师> [页]\n"
                "标题支持简繁/异体与省略假名、符号后的连续汉字检索\n"
                "（列表图舞萌 25/页、中二 24/页）"
            ),
        ),
        CommandSpec(
            matcher=search_alias_song,
            games=_MULTI_GAME,
            name="<名称>是什么歌",
            brief="别名/标题/ID 反查曲目（别名优先，出谱面卡）",
            detail=(
                "格式：<名称>是什么歌 [页]；别名优先，其次 ID、最后标题关键词。\n"
                "【舞萌】支持别名、宴谱、纯数字 id 等形态；命中柚子投票中的曲目时"
                "给出提示；标准/DX 前缀区分谱面类型：候选仅一首双类型曲时直接"
                "命中该曲。\n"
                "【中二】支持别名、纯数字 id；别名未命中时依次按日服标题、"
                "相似标题兜底。"
            ),
        ),
        CommandSpec(
            matcher=query_chart,
            games=_MULTI_GAME,
            name="id <数字>",
            brief="按 ID 出谱面卡（舞萌兼容 DX 展示 id / 宴谱 diff_id）",
        ),
    ],
)
