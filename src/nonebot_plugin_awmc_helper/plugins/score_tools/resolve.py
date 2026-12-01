"""分数线指令解析：参数拆分、难度色/宴前缀候选生成与共用解析链。

「难度色与别名连写」（紫琪露诺 / 紫799）在本插件自行解析。⚠️ 别名本身可能
以颜色字开头（如「白雪」「绿9」「白银」），首字符是颜色字**不等于**难度色——
归属判定在 :func:`resolve_color_chart`：剥色/整串两候选都解析后按根 id
交集反推（交集=色、仅整串=色字属于别名），本模块只负责拆线与产出候选列表。

缺色（含「色字属于别名」的等效缺色）不再提示补色：统一按紫（MASTER）
出信息（2026-11-29 定案）；数字候选未命中 id 空间时回退名称链
（纯数字曲名 39）。

「宴」前缀同理（宴蛸 → 查该曲的宴谱）：宴谱的 6 位 diff_id 本身即完整
规格（曲 + 谱面），无需难度色补位——宴模式下候选列表只列 diff_id。
"""

import re
from typing import TypeAlias

from nonebot_plugin_alconna.uniseg import UniMessage

from ...constants import UTAGE_ID_BASE, DIFF_DISPLAY_NAMES
from ...core.songs import (
    ChartEntry,
    cn_song_map,
    song_service,
    chart_of_color,
    entries_list_with_flags,
)
from ...core.types import (
    Song,
    SongType,
    LevelIndex,
    SongDifficulty,
    SongDifficultyUtage,
)
from ...core.binding import UserBinding
from ...core.chart_card import resolve_card_view
from ...core.chart_query import split_color_query

_LINE_RE = re.compile(r"^-?[0-9]+(\.[0-9]+)?$")

_Resolved: TypeAlias = "tuple[Song, SongDifficulty, bool]"
"""解析链命中结果：(曲（已按绑定换视图对象）, **已定谱面**（宴谱为其子类
实例）, 日服)。谱面在解析链内定死（:func:`_finalize`），调用方不再自行
选谱——类型偏好是内部中间态，不出现在返回值里（曾以元组字段外泄给两个
handler 各自拼装，丢字段即错谱：分数线 363 出 10363、ginfo 同病）。"""


def split_args(
    args: str,
) -> tuple[LevelIndex | None, bool, list[str], float | None]:
    """参数拆分 → (暂定难度色或 None, 宴前缀, 查询候选列表, 线或 None)。

    ``args`` 形如「紫799 100.5」「紫 琪露诺 100」「宴蛸 100」「琪露诺 100」：

    - 末个 token 为数字时视为分数线（100.5% 一类小数均可），否则线为 None
      （调用方提示格式错误）；
    - 剩余部分首字符为难度色（绿黄红紫白）时产出候选 ``[剥色查询键, 整串]``
      （剥色为空只剩整串），``暂定难度色`` 的生效与否由调用方按候选命中与
      根 id 交集判定；无色前缀则候选仅整串、难度色恒 None；
    - 首字符为「宴」时置 ``宴前缀``（宴谱查询模式，无难度色），候选产出
      规则与颜色相同（颜色优先——首字符不可能同属两者）。
    """
    tokens = args.split()
    line: float | None = None
    if tokens and _LINE_RE.match(tokens[-1]):
        line = float(tokens[-1])
        tokens = tokens[:-1]
    query = " ".join(tokens).strip()
    level_index, is_utage, stripped = split_color_query(query)
    if stripped != query:
        candidates = [stripped, query]
    else:
        candidates = [query] if query else []
    return level_index, is_utage, candidates, line


_PICK_HINT = "※ 请使用「分数线 <难度色><id> <线>」指定谱面"
_UTAGE_HINT = "※ 请使用「分数线 宴<id> <线>」指定谱面"


async def resolve_color_chart(
    level_index: LevelIndex | None,
    is_utage: bool,
    candidates: list[str],
    *,
    binding: UserBinding,
    command: str = "分数线",
) -> "_Resolved | None":
    """分数线 / linfo 共用的「难度色/宴 + 曲」解析链（定谱单源）。

    返回 ``(曲, 谱面, 日服)``（:data:`_Resolved`）；未命中返回 None（由调用
    方按 candidates 组织未找到回复），歧义/无该色谱面等情形直接 finish 回复
    （FinishedException 穿透 handler，与既有行为一致）。谱面在 :func:`_finalize`
    定死：换绑定视图对象 → 缺色落紫（2026-11-29 定案，含「色字属于别名」的
    等效缺色）→ 按类型口径选谱——**缺色裸数字 id** 按 id 形状（≤4 位 SD、
    5 位 DX，缺色时形状是唯一的类型信号，363 形事故）；**带色/名称命中**
    查分惯例 DX 优先（紫199 测试口径）；选不出谱面 finish「没有X谱」。

    ``command`` 为提示语里的指令名（分数线 / linfo），列表提示随指令取对
    应文案；多曲命中列条目引导指定 id。

    难度色归属决策（服务器合并别名库实证：358 条颜色开头别名中 22 条剥色
    后命中异曲，如 绿9→ケロ⑨destiny、白银→銀のめぐり——剥色命中不可盲
    信）：剥色/整串两候选都解析后按根 id 交集判定——都命中且有交集 →
    首字符是难度色，用剥色结果按色过滤谱面；都命中但无交集 / 仅整串命中
    → 首字符属于别名（如 白雪、绿9），等效缺色 → 缺色路径（紫，见上）；
    仅剥色命中 → 首字符是难度色（紫琪露诺 形态）。数字候选
    （紫799）按 id 解析优先（旧「色+id」格式兼容，id 无别名歧义）；id 未
    命中回退名称链——先整串（绿9 类真别名）、再剥色数字当名称（紫39 →
    曲名 39）。宴前缀同理但无难度色：宴谱 6 位 diff_id 本身即完整规格
    （曲+谱面），返回的谱面即 :class:`SongDifficultyUtage` 实例。
    """
    if command == "分数线":
        pick_hint, utage_hint = _PICK_HINT, _UTAGE_HINT
    else:
        pick_hint = f"※ 请使用「{command} <难度色><id>」指定谱面"
        utage_hint = f"※ 请使用「{command} 宴<id>」指定谱面"

    async def _finalize(
        song: Song,
        prefer: SongType | None,
        jp: bool,
        utage_diff: SongDifficultyUtage | None,
        level: LevelIndex | None,
    ) -> "_Resolved":
        """定谱收口（全部解析出口的唯一汇合点）：宴谱直出；普通曲换绑定
        视图对象后，缺色落紫、按类型口径选谱。``prefer``/``level`` 是内部
        中间态（形状偏好 / 归属判明后的生效色），不外泄。"""
        if utage_diff is not None:
            return song, utage_diff, jp
        # NET 等日服视图换日服曲对象（定数/版本口径一致，与查歌卡同路由）
        card_song, jp_card = await resolve_card_view(song, binding)
        # 缺色 → 紫（MASTER，2026-11-29 定案）
        level = level or LevelIndex.MASTER
        prefer_type = SongType.STANDARD if prefer == SongType.STANDARD else None
        diff = chart_of_color(card_song, level, prefer=prefer_type or SongType.DX)
        if diff is None:
            await UniMessage.text(
                f" 该乐曲没有{DIFF_DISPLAY_NAMES[level.value]}谱"
            ).finish(at_sender=True)
        return card_song, diff, jp or jp_card

    resolved: tuple | None = None

    async def _is_exact_alias(name: str) -> bool:
        """名称是否为别名库的精确命中（区分 白雪=别名 与 白+阳炎=色前缀）。"""
        songs, info = await song_service.by_alias_detail(name)
        if songs and info is None:
            return True
        songs, info = await song_service.jp_by_alias_detail(name)
        return bool(songs) and info is None

    async def _pick_chart(entries, line_index):
        """条目按难度色过滤 → (唯一谱面或 None, 列表文案, 是否有该色谱面)。

        列表文案仅在多谱命中（has=True）时非空；空谱面（has=False）时调用方
        再判色字是否属于别名（白雪 类）。"""
        by_key: dict[tuple, tuple] = {}
        for entry_id, entry_song, entry_type in entries:
            if entry_id >= UTAGE_ID_BASE:
                continue  # 宴谱条目不参与（无难度色）
            prefer = entry_type or SongType.DX
            if chart_of_color(entry_song, line_index, prefer=prefer) is None:
                continue  # 该类型无此难度的谱面
            by_key.setdefault(
                (entry_song.id, entry_type), (entry_song, entry_type, False, None)
            )
        if len(by_key) == 1:
            song, entry_type, *_ = next(iter(by_key.values()))
            return (song, entry_type, False, None, line_index), "", True
        if by_key:
            return None, await entries_list_with_flags(entries, hint=pick_hint), True
        return None, "", False

    async def _default_master(entries):
        """缺色 → 紫（MASTER）谱面（2026-11-29 定案，替代原缺色提示）：
        唯一曲交调用方按 MASTER 出信息（谱面类型由 handler 侧查分惯例
        DX 优先，生效色返 None 由调用方落默认）；多曲命中列条目引导指定
        id。"""
        if len({s.id for _, s, _ in entries}) > 1:
            await UniMessage.text(
                " " + await entries_list_with_flags(entries, hint=pick_hint)
            ).finish(at_sender=True)
        return (next(s for _, s, _ in entries), None, False, None, None)

    async def _same_song(entries_a, entries_b) -> bool:
        """两组条目是否存在同曲（根 id 交集，别名按根 id 合并）。"""
        ids_a = {s.id for _, s, _ in entries_a}
        ids_b = {s.id for _, s, _ in entries_b}
        return bool(ids_a & ids_b)

    async def _no_chart_hint():
        """色前缀命中但该难度谱面不存在（如无白谱）。"""
        assert level_index is not None  # 仅色路径调用
        await UniMessage.text(
            f" 该乐曲没有{DIFF_DISPLAY_NAMES[level_index.value]}谱"
        ).finish(at_sender=True)

    async def _resolve_song_utage(song: Song, jp: bool):
        """曲对象 → 宴谱解析：唯一宴谱直出，多宴谱列 diff_id，无宴谱提示。"""
        uts = [
            d
            for d in song.get_difficulties(SongType.UTAGE)
            if isinstance(d, SongDifficultyUtage)
        ]
        if not uts:
            await UniMessage.text(" 该乐曲没有宴谱").finish(at_sender=True)
        if len(uts) == 1:
            return (song, None, jp, uts[0], None)
        entries: list[ChartEntry] = [(d.diff_id, song, None) for d in uts]
        entries.sort(key=lambda e: e[0])
        await UniMessage.text(
            " " + await entries_list_with_flags(entries, hint=utage_hint)
        ).finish(at_sender=True)

    if is_utage:
        # 宴模式：剥色/整串候选 → 曲 → 宴谱组（唯一直出 / 多谱列 diff_id）
        stripped, full = candidates[0], candidates[-1]
        if stripped.isdigit():
            found = await song_service.resolve_raw_chart(int(stripped))
            if found is None:
                # 「对应乐曲 + 查歌提示」本地变体：键可带色/宴前缀非纯 id，
                # 不套 core.utils.song_not_found_text 的「ID为」标准句（措辞单源见彼处）
                await UniMessage.text(
                    f" 未找到「{full}」对应的乐曲，可用「查歌」确认后再试"
                ).finish(at_sender=True)
            song, _shape, jp, utage_diff = found
            if utage_diff is not None:
                resolved = (song, None, jp, utage_diff, None)
            else:
                resolved = await _resolve_song_utage(song, jp)
        else:
            entries_stripped = (
                await song_service.entries_for_name(stripped, cn_title=False)
                if stripped
                else []
            )
            chosen = None
            if entries_stripped:
                ut = [e for e in entries_stripped if e[0] >= UTAGE_ID_BASE]
                if ut:
                    chosen = ut
            if chosen is None:
                entries_full = await song_service.entries_for_name(full, cn_title=False)
                if entries_full:
                    ut = [e for e in entries_full if e[0] >= UTAGE_ID_BASE]
                    if ut:
                        chosen = ut
                    else:
                        # 命中曲但无宴谱
                        await UniMessage.text(" 该乐曲没有宴谱").finish(at_sender=True)
                elif entries_stripped:
                    # 剥色候选命中但无宴谱
                    await UniMessage.text(" 该乐曲没有宴谱").finish(at_sender=True)
                else:
                    await UniMessage.text(
                        f" 未找到「{'」或「'.join(candidates)}」对应的乐曲，"
                        "可用「查歌」确认后再试"
                    ).finish(at_sender=True)
            if len(chosen) == 1:
                entry_id, song, _ = chosen[0]
                utage_diff = next(
                    (
                        d
                        for d in song.get_difficulties(SongType.UTAGE)
                        if getattr(d, "diff_id", None) == entry_id
                    ),
                    None,
                )
                cn_songs = await cn_song_map([song])
                resolved = (song, None, cn_songs[song.id] is None, utage_diff, None)
            else:
                await UniMessage.text(
                    " " + await entries_list_with_flags(chosen, hint=utage_hint)
                ).finish(at_sender=True)
    elif level_index is not None and candidates and candidates[0]:
        stripped, full = candidates[0], candidates[-1]
        if stripped.isdigit():
            # 数字候选按 id 解析优先（旧「色+id」格式兼容）；id 未命中回退
            # 名称链——先整串（绿9 类真别名），再剥色数字当名称（紫39 → 曲名
            # 39）；色字属于别名的命中等效缺色 → 紫
            found = await song_service.resolve_raw_chart(int(stripped))
            if found is not None:
                song, _shape, jp, utage_diff = found
                resolved = (song, None, jp, utage_diff, level_index)
            elif full != stripped and (
                entries := await song_service.entries_for_name(full, cn_title=False)
            ):
                # 整串是真别名（绿9 形态）：色字属于别名 → 缺色
                resolved = await _default_master(entries)
            elif stripped_entries := await song_service.entries_for_name(
                stripped, cn_title=True
            ):
                # 剥色数字当名称（紫39 → 曲名 39）：数字未命中即可能是曲名，
                # 按曲名主输入口径查国服标题
                resolved = await _default_master(stripped_entries)
        else:
            stripped_entries = await song_service.entries_for_name(
                stripped, cn_title=False
            )
            full_entries = await song_service.entries_for_name(full, cn_title=False)
            if stripped_entries and full_entries:
                if await _same_song(stripped_entries, full_entries):
                    # 同曲：首字符是难度色（白阳炎 → 阳+白），按色过滤谱面
                    chart, list_msg, has = await _pick_chart(
                        stripped_entries, level_index
                    )
                    if chart is not None:
                        resolved = chart
                    elif has:
                        # 双谱歧义：列条目引导指定 id
                        await UniMessage.text(" " + list_msg).finish(at_sender=True)
                    elif await _is_exact_alias(stripped):
                        # 剥色后是精确别名但无该色谱面（如无白谱）
                        await _no_chart_hint()
                    else:
                        # 色字属于别名（白雪：整串精确别名、剥色仅模糊命中）
                        resolved = await _default_master(full_entries)
                else:
                    # 色字属于别名（绿9/白银 类冲突）：整串优先、缺色 → 紫
                    resolved = await _default_master(full_entries)
            elif stripped_entries:
                chart, list_msg, has = await _pick_chart(stripped_entries, level_index)
                if chart is not None:
                    resolved = chart
                elif has:
                    await UniMessage.text(" " + list_msg).finish(at_sender=True)
                else:
                    await _no_chart_hint()
            elif full_entries:
                # 剥色未命中、整串命中（色字属于别名）：缺色 → 紫
                resolved = await _default_master(full_entries)
    else:
        full = candidates[-1] if candidates else ""
        if full.isdigit():
            # 无色前缀数字：宴谱 diff_id 自带完整规格可直出；普通曲 id 命中
            # 亦直出（缺色 → 紫），**谱面类型按 id 形状透传**（≤4 位 SD、
            # 5 位 DX）——双谱曲 SD/DX 同槽都在，丢形状会让 chart_of_color
            # 的 DX 兜底胜出：分数线 363 出 10363 的 DX 谱数据（2026-12-01
            # 修）；未命中回退名称链（纯数字曲名 39——数字未命中即可能是
            # 曲名，按曲名主输入口径查国服标题）
            found = await song_service.resolve_raw_chart(int(full))
            if found is not None:
                song, shape, jp, utage_diff = found
                resolved = (song, shape, jp, utage_diff, None)
            elif entries := await song_service.entries_for_name(full, cn_title=True):
                resolved = await _default_master(entries)
        else:
            # 缺色不再静默/提示（2026-11-29 定案）：名称按曲名主输入口径
            # （cn_title），解析成功即缺色默认紫
            entries = (
                await song_service.entries_for_name(full, cn_title=True) if full else []
            )
            if entries:
                resolved = await _default_master(entries)
    if resolved is None:
        return None
    return await _finalize(*resolved)
