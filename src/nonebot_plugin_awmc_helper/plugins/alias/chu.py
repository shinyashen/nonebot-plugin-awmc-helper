"""别名族中二复用（C1）：「有什么别名」与「添加本地别名」的中二分支。

- **有什么别名**：native（chu_alias + 本地）/ inherited（跨游戏继承）
  分开标注展示（D7）；定位链 = CN 别名 → JP 别名 → 标题兜底，多曲命中
  逐曲分组展示（中二 id 唯一，无舞萌条目展开形态）；
- **添加本地别名**：写 ``store.add_local_alias(game="chunithm")``（已挂接
  跨游戏同曲共享写入就绪，D7 拍板项），写入后经 ``core.work.
  reload_alias_indexes`` 双游戏索引一并热更新；柚子判重/申请为舞萌专属，
  不在此分支。
"""

from nonebot.adapters import Bot, Message
from nonebot_plugin_uninfo import Session
from nonebot_plugin_alconna.uniseg import UniMessage

from ...core import work, store
from ...core.chunithm_songs import chu_song_service
from ...core.games.protocol import GAME_CHUNITHM

NOT_FOUND_ALIAS = " 未找到此乐曲\n可以使用「添加本地别名 <id> <别名>」给该乐曲添加别名"


async def _parse_args(message: Message, usage: str) -> "tuple[int, str] | None":
    """参数拆分 + id 在中二曲库（CN∪JP）的存在性校验；失败已 finish。"""
    args = message.extract_plain_text().strip().split(maxsplit=1)
    if len(args) < 2:
        await UniMessage.text(f" 参数错误：{usage}").finish(at_sender=True)
    song_id_raw, alias_name = args[0], args[1].strip()
    if not song_id_raw.isdigit():
        await UniMessage.text(" 请输入正确的ID").finish(at_sender=True)
    song_id = int(song_id_raw)
    hit = await chu_song_service.resolve_id(song_id)
    if hit is None:
        await UniMessage.text(f" 未找到ID为「{song_id_raw}」的乐曲").finish(
            at_sender=True
        )
    return song_id, alias_name


async def add_local_alias(message: Message, user_id: str) -> None:
    """「添加本地别名」中二分支：判存在 → 写本地库（game=chunithm）→ 双游戏
    索引热更新（共享写入的对方侧同步生效）。"""
    hit = await _parse_args(message, "添加本地别名 <id> <别名>")
    if hit is None:  # pragma: no cover —— _parse_args 失败必 finish
        return
    song_id, alias_name = hit
    if await store.add_local_alias(song_id, alias_name, user_id, game=GAME_CHUNITHM):
        await work.reload_alias_indexes()
        await UniMessage.text(
            f" 已成功为ID「{song_id}」添加别名「{alias_name}」到本地别名库"
            "（已挂接的跨游戏同曲将同步生效）"
        ).finish(at_sender=True)
    await UniMessage.text(" 本地别名库已存在该别名").finish(at_sender=True)


def _aliases_block(native: "list[str]", inherited: "list[str]") -> "str | None":
    """native/inherited 分组文本（D7 分开标注）；两组皆空返回 None。"""
    sections: list[str] = []
    if native:
        sections.append("◆ 本游戏别名：\n" + "\n".join(f"- {a}" for a in native))
    if inherited:
        sections.append(
            "◆ 跨游戏共用（继承自同曲挂接）：\n"
            + "\n".join(f"- {a}" for a in inherited)
        )
    return "\n".join(sections) if sections else None


async def send_song_aliases(song_id: int, hint: str = "") -> None:
    """按 id 发送某曲全部别名（native/inherited 分开标注）。"""
    row = await chu_song_service.by_id(song_id, "cn")
    jp_note = ""
    if row is None:
        row = await chu_song_service.by_id(song_id, "jp")
        jp_note = "（日服限定）" if row is not None else ""
    if row is None:
        await UniMessage.text(NOT_FOUND_ALIAS).finish(at_sender=True)
    native, inherited = await chu_song_service.aliases_of(song_id)
    block = _aliases_block(native, inherited)
    if block is None:
        await UniMessage.text(" 该曲目没有别名").finish(at_sender=True)
    suffix = f"\n{hint}" if hint else ""
    await UniMessage.text(
        f" 该曲目有以下别名：\nID：{row.id}{jp_note}\n{block}{suffix}"
    ).finish(at_sender=True)


async def lookup(
    name: str, *, bot: Bot | None = None, session: Session | None = None
) -> None:
    """「有什么别名」中二链：CN 别名 → JP 别名 → 标题兜底 → 纯数字 id。

    多曲命中逐曲分组（中二 id 唯一、无条目展开）；柚子投票与推送不适用
    （舞萌专属）。
    """
    if name.isdigit():
        await send_song_aliases(int(name))
        return
    rows, strip_info = await chu_song_service.by_alias_detail(name)
    if not rows:
        rows, strip_info = await chu_song_service.by_alias_detail(name, "jp")
    hint = ""
    if strip_info:
        _stripped, matched, kind = strip_info
        pos = "后缀" if kind == "suffix" else "前缀"
        hint = (
            f"提示：别名库已合并谱面形态别名，无需添加「{matched}」{pos}，"
            f"直接搜索「{_stripped}」即可。"
        )
    if not rows:
        rows = await chu_song_service.search_title(name, "cn")
    if not rows:
        rows = await chu_song_service.search_title(name, "jp")
    if not rows:
        await UniMessage.text(NOT_FOUND_ALIAS).finish(at_sender=True)
    if len(rows) == 1:
        await send_song_aliases(rows[0].id, hint)
        return
    blocks = []
    for row in rows:
        native, inherited = await chu_song_service.aliases_of(row.id)
        block = _aliases_block(native, inherited) or "（无别名）"
        jp = "" if row.is_cn else "（日服限定）"
        blocks.append(f"ID：{row.id}{jp}\n{block}")
    if hint:
        # 前后缀剥离提示并入末节点（对齐舞萌多曲分支；转发节点单独成条会
        # 丢失与命中结果的从属关系，此前转发路径下提示被整条丢弃）
        blocks[-1] += f"\n{hint}"
    header = f"找到{len(rows)}个相同别名的曲目："
    # 多曲命中合并转发（对齐舞萌 alias_song 多曲分支：OB11 转发，失败降级
    # 普通文本）；中二分组块（本游戏/跨游戏共用）随 blocks 原样进节点
    if bot is not None and session is not None:
        from ...core.forward import try_send_forward_session

        if await try_send_forward_session(bot, [header, *blocks], session):
            return
    msg = header + "\n" + "\n======\n".join(blocks)
    await UniMessage.text(msg).finish(at_sender=True)
