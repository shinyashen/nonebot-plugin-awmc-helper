"""跨游戏枢纽（架构定案 D7，NoneBot 侧编排层）。

三层职责：

- **同曲挂接重算**（:func:`rebuild_music_work`）：舞萌/中二曲库 → 纯算法匹配
  （``core.games.chunithm.work``：norm_title 相等 **且** 曲师归一交集，宁可漏
  合绝不误合）→ ``music_work``/``music_work_member`` 重建；``locked=True``
  （人工覆写）成员与所在作品永不撤销。触发点 = 舞萌全量刷新末尾 + 中二刷新
  末尾（:func:`schedule_rebuild` 后台轻量执行，失败只记日志不阻塞刷新，D14）。
- **别名读时继承**（:func:`aliases_of`）：当前游戏原生 > 跨游戏继承；继承经
  ``strip_chart_prefix`` 剥谱面类型前后缀（舞萌宴汉字动态集）+ 黑名单过滤。
  「有什么别名」展示按 native/inherited 分开标注（C1 接入）。
- **黑名单**（``work_alias_exclude``）：游戏专属别名不跨游戏的收口，CRUD
  在 :mod:`core.store`（``add_alias_exclude``/``remove_alias_exclude``）。

本地别名跨游戏共享写入（D7 拍板项）在 ``store.add_local_alias``（写入侧内联
``music_work_member`` 查询，避免 store → work 循环 import）；写入后的双游戏
索引热更新见 :func:`reload_alias_indexes`。
"""

import asyncio

from nonebot import logger

from . import store
from ..constants import normalize_text, strip_chart_prefix
from .games.chunithm.work import MATCH_AUTO, WorkCandidate, match_pairs

GAME_MAIMAI = store.GAME_MAIMAI
GAME_CHUNITHM = store.GAME_CHUNITHM

_rebuild_task: asyncio.Task | None = None


def schedule_rebuild() -> None:
    """刷新完成后异步轻量重算挂接（D14 独立容错：失败只记日志）。

    防重入：已有进行中的重算任务则跳过（刷新完成事件短时间内的重复触发
    合并为一次重算）。
    """
    global _rebuild_task
    if _rebuild_task is not None and not _rebuild_task.done():
        logger.debug("music_work 重算已在进行，跳过本次触发")
        return
    _rebuild_task = asyncio.get_running_loop().create_task(_rebuild_safe())


async def _rebuild_safe() -> None:
    try:
        result = await rebuild_music_work()
    except Exception:
        logger.exception("music_work 重算失败（保留旧挂接，不影响曲库刷新）")
        return
    logger.info(
        f"music_work 重算完成：自动挂接 {result['auto_pairs']} 对"
        f"（manual 保留 {result['manual_kept']}），作品 {result['works']} 个"
        f"（清理孤儿 {result['orphan_works']}）"
    )


async def rebuild_music_work() -> dict:
    """全量重算跨游戏同曲挂接（幂等；locked/manual 行保留）。

    auto 行每次全量重建：旧 auto 行删除后按本次匹配结果重插——双条件不再
    满足的对自然拆除（宁缺勿滥）；两侧分别在**不同**人工作品中的对跳过
    （宁可漏合绝不误合，D7）。
    """
    mai_entries = await store.list_game_song_entries(GAME_MAIMAI)
    chu_entries = await store.list_game_song_entries(GAME_CHUNITHM)
    mai_cands = [WorkCandidate(GAME_MAIMAI, i, t, a) for i, t, a in mai_entries]
    chu_cands = [WorkCandidate(GAME_CHUNITHM, i, t, a) for i, t, a in chu_entries]
    pairs = match_pairs(mai_cands, chu_cands)

    members = await store.load_music_work_members()
    manual = [m for m in members if m.match_method != MATCH_AUTO or m.locked]
    manual_of: dict[tuple[str, int], store.MusicWorkMember] = {
        (m.game, m.song_id): m for m in manual
    }
    titles: dict[tuple[str, int], tuple[str, str]] = {}
    for game, entries in (
        (GAME_MAIMAI, mai_entries),
        (GAME_CHUNITHM, chu_entries),
    ):
        for song_id, title, artist in entries:
            titles[(game, song_id)] = (title, artist)

    # work_id 分配：manual 所在作品优先；否则本轮确定性分配（先 sort pairs，
    # 相同输入产出相同集合；新 id 从现有最大值 +1 起）
    next_id = max((m.work_id for m in members), default=0) + 1
    pending: dict[tuple[str, int], int] = {}
    auto_members: list[store.MusicWorkMember] = []
    auto_pairs = 0
    for a, b in sorted(pairs, key=lambda p: (p[0].song_id, p[1].song_id)):
        wa = manual_of.get((a.game, a.song_id))
        wb = manual_of.get((b.game, b.song_id))
        if wa is not None and wb is not None and wa.work_id != wb.work_id:
            continue  # 两侧人工挂接在不同作品：同名不同曲的人工裁定优先
        if wa is not None:
            work_id = wa.work_id
        elif wb is not None:
            work_id = wb.work_id
        elif (a.game, a.song_id) in pending:
            work_id = pending[(a.game, a.song_id)]
        elif (b.game, b.song_id) in pending:
            work_id = pending[(b.game, b.song_id)]
        else:
            work_id = next_id
            next_id += 1
        for cand in (a, b):
            key = (cand.game, cand.song_id)
            if manual_of.get(key) is not None:
                # manual/locked 成员已在库（rebuild_work_tables 不删不重建），
                # 只记 work 归属供后续 pair 分配，不重复建 auto 行（同 PK 脏写）
                pending[key] = work_id
                continue
            if key not in pending:
                pending[key] = work_id
                auto_members.append(
                    store.MusicWorkMember(
                        work_id=work_id,
                        game=cand.game,
                        song_id=cand.song_id,
                        match_method=MATCH_AUTO,
                        locked=False,
                    )
                )
        auto_pairs += 1

    # canonical：人工成员优先，否则 (game, song_id) 排序首个成员
    work_members: dict[int, list[store.MusicWorkMember]] = {}
    for m in manual + auto_members:
        work_members.setdefault(m.work_id, []).append(m)
    canonicals: dict[int, tuple[str, str]] = {}
    for work_id, group in work_members.items():
        chosen = next(
            (m for m in group if m.match_method != MATCH_AUTO or m.locked),
            min(group, key=lambda m: (m.game, m.song_id)),
        )
        canonicals[work_id] = titles.get((chosen.game, chosen.song_id), ("", ""))
    orphan_works = await store.rebuild_work_tables(auto_members, canonicals)
    result = {
        "auto_pairs": auto_pairs,
        "manual_kept": len(manual),
        "works": len(canonicals),
        "orphan_works": orphan_works,
    }
    # 挂接变化会改变两端继承别名。这里直接刷新已加载索引；未加载侧由
    # reload_alias_indexes 保持不拉起，等下次自然加载时再读取新挂接。
    await reload_alias_indexes()
    return result


# ---------------------------------------------------------------------------
# 别名读时继承（D7：当前游戏原生 > 跨游戏继承）
# ---------------------------------------------------------------------------


async def _native_aliases_many(
    game: str,
    song_ids: set[int],
    *,
    override: "dict[int, list[str]] | None" = None,
) -> dict[int, list[str]]:
    """批量读取游戏原生别名，并按需叠加调用方已持有的合并视图。

    ``override`` 供曲库服务传入运行时曲对象上的别名，避免 provider 刚从远端
    合并、尚未写库的短暂窗口漏别名；本地别名仍从库内追加。
    """
    if not song_ids:
        return {}
    if game == GAME_CHUNITHM:
        base = await store.load_chu_aliases(["lxns"]) if override is None else {}
    else:
        from .provider import ALIAS_SOURCES

        base = (
            await store.load_song_aliases(list(ALIAS_SOURCES))
            if override is None
            else {}
        )
    source = override if override is not None else base
    result = {song_id: list(source.get(song_id, [])) for song_id in song_ids}
    for la in await store.get_local_aliases(game):
        aliases = result.get(la.song_id)
        if aliases is not None and la.alias not in aliases:
            aliases.append(la.alias)
    return result


async def alias_groups_many(
    game: str,
    song_ids: "list[int] | set[int]",
    *,
    native_override: "dict[int, list[str]] | None" = None,
) -> dict[int, tuple[list[str], list[str]]]:
    """批量返回 ``(native, inherited)``，供曲库索引与展示共用同一口径。

    继承规则（D7）：同 ``music_work`` 其他游戏成员的别名经 ``strip_chart_prefix``
    剥一层谱面类型前后缀（舞萌宴汉字动态集，剥自**对方曲**的谱面形态）→
    ``normalize_text`` 归一 → 黑名单过滤 → 与原生归一去重保序。别名与歌名
    同形（如「标准39」剥后与曲名相同）交由展示层过滤，此处不裁（原生组
    同口径）。
    """
    wanted = set(song_ids)
    if not wanted:
        return {}
    native_by_game = {
        game: await _native_aliases_many(game, wanted, override=native_override)
    }
    members = await store.load_music_work_members()
    by_work: dict[int, list[store.MusicWorkMember]] = {}
    for member in members:
        by_work.setdefault(member.work_id, []).append(member)

    peers_by_song: dict[int, list[store.MusicWorkMember]] = {}
    peer_ids_by_game: dict[str, set[int]] = {}
    for member in members:
        if member.game != game or member.song_id not in wanted:
            continue
        peers = [peer for peer in by_work[member.work_id] if peer.game != game]
        peers_by_song[member.song_id] = peers
        for peer in peers:
            peer_ids_by_game.setdefault(peer.game, set()).add(peer.song_id)
    for peer_game, peer_ids in peer_ids_by_game.items():
        native_by_game[peer_game] = await _native_aliases_many(peer_game, peer_ids)

    utage_kanji = await store.get_utage_kanji()
    excludes_by_song = await store.load_alias_excludes(game)
    result: dict[int, tuple[list[str], list[str]]] = {}
    for song_id in wanted:
        native = list(native_by_game.get(game, {}).get(song_id, []))
        seen = {normalize_text(a) for a in native}
        seen.discard("")
        inherited: list[str] = []
        excluded = excludes_by_song.get(song_id, set())
        for peer in peers_by_song.get(song_id, []):
            peer_aliases = native_by_game.get(peer.game, {}).get(peer.song_id, [])
            extra = utage_kanji.get(peer.song_id, set())
            for alias in peer_aliases:
                stripped = strip_chart_prefix(alias, extra_prefixes=extra)
                text = stripped[0] if stripped else alias
                norm = normalize_text(text)
                if not norm or norm in seen or norm in excluded:
                    continue
                seen.add(norm)
                inherited.append(text)
        result[song_id] = (native, inherited)
    return result


async def aliases_of(game: str, song_id: int) -> tuple[list[str], list[str]]:
    """读时继承单曲出口；批量计算口径见 :func:`alias_groups_many`。"""
    return (await alias_groups_many(game, [song_id]))[song_id]


async def excluded_norms(game: str, song_id: int) -> set[str]:
    """该曲的继承黑名单归一键集（展示层提示用）。"""
    return (await store.load_alias_excludes(game)).get(song_id, set())


async def reload_alias_indexes() -> None:
    """本地别名写入后**双游戏**别名索引热更新（共享写入的读侧收口，D7）。

    ``store.add_local_alias`` 对已挂接同曲默认给对方游戏一并写行，而两个
    曲库服务各持一份内存索引：只重建当前游戏会让对方侧（原生组与继承组）
    滞后到下次全量重建——「添加本地别名」两个分支统一调本函数。对方曲库
    未加载时不触发加载：舞萌侧只幂等追加本地别名，中二侧按就绪态跳过；
    已加载侧则按最新挂接与别名快照全量重建索引。
    """
    from .songs import song_service
    from .chunithm_songs import chu_song_service

    await song_service.reload_alias_index()
    if chu_song_service.is_loaded():
        await chu_song_service.reload_aliases()
