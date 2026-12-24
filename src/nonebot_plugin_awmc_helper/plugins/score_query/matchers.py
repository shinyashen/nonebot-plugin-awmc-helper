"""查分指令入口：b50 / b40 / ap50 / minfo / ginfo / 中二条件50。"""

import re
import asyncio
from typing import TYPE_CHECKING
from dataclasses import replace

from nonebot import on_regex, on_command
from nonebot.params import CommandArg, RegexGroup
from nonebot.adapters import Event, Message
from nonebot_plugin_uninfo import Session, UniSession
from nonebot_plugin_alconna.uniseg import UniMessage

from ...core import star_rate  # core.star_rate：DX 分数☆自制 rating 计算口径
from .render import _ginfo_image
from ...constants import (
    DEFAULT_THEME,
    UTAGE_ID_BASE,
    DEFAULT_CHU_THEME,
    SERVICE_DIVINGFISH,
    COLOR_TO_LEVEL_INDEX,
)
from ...core.help import CommandSpec, help_registry
from ...core.combo import (
    B40_DAN_SCORE,
    ComboEmpty,
    OutputKind,
    ComboAmbiguity,
    run_combo,
    parse_combo,
    inapplicable,
    ensure_designer_rules,
)
from ...core.score import UserScoreError, score_service
from ...core.songs import (
    SINGLE_JP_NOTE,
    ChartEntry,
    song_service,
    utage_diff_of,
    chart_of_color,
    chart_entries_many,
    entries_list_with_flags,
    prefer_type_from_raw_id,
)
from ...core.types import SongType, LevelIndex
from ...core.utils import (
    slow_notice,
    handle_errors,
    player_display_name,
)
from ...core.render import info as info_render
from ...core.render import stats as stats_render
from ...core.render import best50 as b50_render
from ...core.render import jp_cover, nb_chart

# render.star_rate：同名不同物，star50 帮助图绘制（别名保留区分）
from ...core.render import star_rate as star_rate_render
from ...core.songdb import Scope
from ...core.binding import (
    UserBinding,
    SessionQueryBinding,
    at_tolerant,
    session_keys,
    query_binding,
    binding_service,
    strip_at_segments,
    resolve_session_query,
    resolve_query_binding_game,
)

if TYPE_CHECKING:
    from ...core.store import UserGameProfile
    from ...core.games.chunithm.fusion import ChuSongData
from ...core.ext import ExtError, two_frate
from ...core.maxbest import max_bests
from ...core.sources import (
    Capability,
    ChuSourceBase,
    ChuDivingFishSource,
    source_for,
)
from ...core.net_score import net_best50_card
from ...core.render.chu import b50 as chu_b50_render
from ...core.render.chu import assets as chu_assets
from ...core.render.chu import score_info as chu_score_info
from ...core.chunithm_score import (
    cn_rows_of,
    strip_chu_cond_head,
    prepare_chu_combo_env,
)
from ...core.chunithm_songs import chu_song_service, chu_entries_list_text
from ...core.games.chunithm import combo as chu_combo
from ...core.games.protocol import GAME_MAIMAI, GAME_CHUNITHM
from ...core.games.registry import (
    CHU_GATE,
    MAI_GATE,
    session_game,
    group_game_enabled,
)
from ...core.games.chunithm.recommend import (
    SSS_PLUS_SCORE,
    recommend_score_up,
)

# b50 双游戏复用（C2，D5/D11）：handler 按发起人会话生效游戏分派
# （舞萌 B35+B15 ↔ 中二 B30+N20），绝不跨游戏返回；其余查分族暂维持
# MAI_GATE（中二态静默，D3，随 C3 逐步接入）
b50 = on_command("b50", aliases={"B50"}, block=True)
# 中二 b50 显式前缀单次执行（D3）：chu/chunithm + b50（无舞萌语义冲突）
chu_b50_prefix = on_regex(
    at_tolerant(r"^(?:chunithm|chu)\s+[bB]50(?:\s+(.+))?$"), block=True
)
# 舞萌前缀穿透（Q76，2026-12-05 补对称；D3 示例「mai minfo」）：priority 1
# 缺省先于 priority 5 的 combo50/combo 松匹配（冲突分析见 multigame-architecture
# §4.10——「mai」非两游戏条件词、中二侧别词只有汉字「舞萌」，英文头零冲突）；
# 只收英文头 + 必带空白（「maimai」曲名等自由关键词不受影响）
mai_b50_prefix = on_regex(
    at_tolerant(r"^(?:maimai|mai)\s+[bB]50(?:\s+(.+))?$"), block=True
)
mai_minfo_prefix = on_regex(at_tolerant(r"^(?:maimai|mai)\s+minfo\s+(.+)$"), block=True)
# star50 系同样接入舞萌前缀穿透（2026-12-06 用户实测「mai 7star50 rank2」
# 中二态静默）：星档可省（mai star50 = 5star50），参数同原指令（帮助/rkN/无）
mai_star50_prefix = on_regex(
    at_tolerant(r"^(?i:(?:maimai|mai)\s+([567])?star50(?:\s+(.+))?)$"), block=True
)
chu_minfo_prefix = on_regex(
    at_tolerant(r"^(?:chunithm|chu)\s+minfo\s+(.+)$"), block=True
)
# 中二态「中二50 / 中二b50」字面语义（Q70 拍板）：舞萌态由 CHU_GATE 静默
# 让给 combo50（中二类别 best50，D13 红线零破坏），中二态触发中二 b50
chu_50_cmd = on_regex(
    at_tolerant(r"^中二[bB]?50(?:\s+(.+))?$"), block=True, rule=CHU_GATE
)
b40 = on_command("b40", aliases={"B40"}, block=True, rule=MAI_GATE)
# 理论最大卡（b50max/b40max）：曲库上界、与用户成绩无关，无需绑定；
# priority 1（on_command 缺省）先于 combo50 松匹配（max50/max40 否则会被当
# 作条件串「max」吸收），NoneBot Trie 最长前缀匹配使 b50max 不被 b50 截胡
b50max = on_command(
    "b50max",
    aliases={"B50MAX", "max50", "MAX50", "b50maxscore", "B50MAXSCORE"},
    block=True,
    rule=MAI_GATE,
)
b40max = on_command(
    "b40max",
    aliases={"B40MAX", "max40", "MAX40", "b40maxscore", "B40MAXSCORE"},
    block=True,
    rule=MAI_GATE,
)
ap50 = on_command("ap50", aliases={"AP50"}, block=True, rule=MAI_GATE)
# star50 系（DX 分数☆驱动自制 rating，core.star_rate）：priority 1 精确命中
# 压住 combo50 松匹配（star50/5star50 等不会被当条件串吸收，b50max 同机制）
star5_cmd = on_command(
    "5star50",
    aliases={"5STAR50", "5Star50", "star50", "Star50", "STAR50"},
    block=True,
    rule=MAI_GATE,
)
star6_cmd = on_command(
    "6star50", aliases={"6STAR50", "6Star50"}, block=True, rule=MAI_GATE
)
star7_cmd = on_command(
    "7star50", aliases={"7STAR50", "7Star50"}, block=True, rule=MAI_GATE
)
# 条件组合查询（辉50/紫谱50/神50/dx2024b40 类）：`^(.+?)(40|50)$` 松匹配，
# 「b40」的 b 由 tokenizer 未识别残片跳过自然吸收（nb40=牛逼、dx2024b40=回到
# 过去，零歧义）；priority 必须低于全部既有指令（b50/13fc完成表 等先命中即
# block，杜绝被本 matcher 吞掉）
combo50 = on_regex(
    at_tolerant(r"^(.+?)(40|50)$"), block=True, priority=5, rule=MAI_GATE
)
# 中二条件组合查询（C3 §6.20）：`^(.+?)(50)$` 松匹配 + CHU_GATE（对位舞萌
# combo50——只收 50 尾缀，中二无旧系数 b40 语义）；「中二50/中二b50」裸 b50
# 由 chu_50_cmd（priority 1）先命中不进 combo，AJ50 = aj 条件 + 50 旗舰形态
chu_combo50 = on_regex(
    at_tolerant(r"^(.+?)(50)$"), block=True, priority=5, rule=CHU_GATE
)
# 中二推分推荐（C3）：按「定数×分数增量对 rating 的边际」推荐候选谱面
# （纯库 core/games/chunithm/recommend）；推分 = 推到 SSS+（rating 封顶点）
chu_recommend_cmd = on_command(
    "中二推分", aliases={"chu推分", "chunithm推分"}, block=True, rule=CHU_GATE
)
minfo = on_command(
    "minfo",
    aliases={"Minfo", "MINFO", "info", "Info", "INFO"},
    block=True,
)
ginfo = on_regex(
    r"^[gG]info\s?(?:([绿黄红紫白])(?=\s|\d))?(.+)$", block=True, rule=MAI_GATE
)


async def _resolve_song(key: str):
    """按 ID/别名/标题 解析曲目（ginfo 用）。

    返回 ``(曲, 谱面类型偏好)``：裸数字 id 的偏好按 id 形状透传（≤4 位 SD、
    5 位 DX——ginfo 363 形同款事故：双谱曲丢形状会让 DX 兜底胜出出 DX 侧
    统计）；别名/标题命中无形状，交调用方按查分惯例 DX 优先。同一曲的
    多条谱面按所选难度定类型。"""
    key = key.strip()
    if key.isdigit():
        # 数字 id 单源解析（与查歌同口径）：6 位宴谱 diff_id 命中即文本终止
        # ——宴谱没有游玩统计，且 by_id 对 6 位 id 取模会错配同号普通曲
        # （提示语引导输入 6 位 id，却渲染宿主曲统计卡的矛盾收口）；
        # 其余获得日服兜底（JP-only 曲不再直接「未找到」）
        hit = await song_service.resolve_raw_chart(int(key))
        if hit is not None:
            song, prefer, jp, utage_diff = hit
            if utage_diff is not None:
                await UniMessage.text(" 宴谱没有游玩统计").finish(at_sender=True)
            if jp:
                # JP-only 曲封面不在本地素材包：与查歌卡同口径在线兜底落盘
                await jp_cover.get_cover_path(song.id)
            return song, prefer
        # 数字未命中不终止：id 空间无此号时回退名称链（纯数字曲名 39，
        # 2026-11-29）——与谱面预览 _resolve_normal_entry 同款双轨
    songs = await song_service.by_alias(key)
    if len(songs) == 1:
        return songs[0], None
    if not songs:
        # 标题兜底保持宴可见（2026-11-14 拍板）：查分名称定位与「是什么歌」
        # 同为别名流，曲名可列出宴条目 id
        songs = await song_service.by_title_fuzzy(key, include_utage=True)
    if not songs:
        await UniMessage.text(f" 没有找到「{key}」对应的乐曲").finish(at_sender=True)
    if len(songs) > 1:
        # 多命中列表与查歌「是什么歌」同源（core entries_list_text：谱面 id +
        # 日服限定标注 + 截断说明；曾手拼曲级 id 列表与 core 格式漂移）
        entries = chart_entries_many(songs)
        text = await entries_list_with_flags(
            entries, hint="※ 请使用「ginfo <ID>」指定曲目", limit=10
        )
        await UniMessage.text(f" {text}").finish(at_sender=True)
    return songs[0], None


async def _minfo_entries(key: str, scope: Scope) -> "list[ChartEntry]":
    """minfo 曲目定位 → 谱面类型条目（数字 id 单条目 / 名称走 core 条目链）。

    数字 id 按其形状定类型（≤4 位 SD、5 位 DX）；6 位宴谱 diff_id 经
    core ``by_utage_id`` 定位宿主（``by_id`` 折根会错配同号普通曲，
    100199→曲 1199）——宴条目交调用方按宿主出成绩卡（prefer None，任一
    类型有成绩即算玩过，见 ``get_minfo``）；名称命中 SD/DX 双条目时不猜
    主类型（交调用方列出 id 让用户指定，与「是什么歌」同格式同语义，对齐
    Hoshino 基准 info 的多 id 分支）；带谱面前缀（dx/标准/标）时条目收敛到
    该类型。数字 id 未命中时不终止——回退名称链（纯数字曲名 39 /
    别名 985211，2026-11-29）；名称也未命中时才以文案终止。
    """
    if key.isdigit():
        raw_id = int(key)
        if raw_id >= UTAGE_ID_BASE:
            utage_hit = await song_service.by_utage_id(raw_id)
            if utage_hit is not None:
                host, _utage_diff = utage_hit
                if scope == "jp" and (jp_host := await song_service.jp_by_id(host.id)):
                    host = jp_host  # JP 口径换日服曲对象（定数/版本一致）
                return [(raw_id, host, None)]
            # 宴 id 未命中 → 名称链回退（985211 类纯数字别名/曲名）
        else:
            song = (
                await song_service.jp_by_id(raw_id)
                if scope == "jp"
                else await song_service.by_id(raw_id)
            )
            if song is not None:
                return [(raw_id, song, prefer_type_from_raw_id(raw_id))]
        # 数字未命中不终止：回退名称链（id 空间无此号 ≠ 没有这首曲）
    entries = await song_service.entries_for_name(
        key, scope=scope, cn_title=scope == "cn"
    )
    if not entries:
        await UniMessage.text(f" 没有找到「{key}」对应的乐曲").finish(at_sender=True)
    return entries


async def _finish_entry_list(entries: "list[ChartEntry]") -> None:
    """多条目歧义提示：列出谱面 id 并终止（附逐条日服限定标注）。

    提示指回 minfo 自身（``minfo <ID>`` 直出对应谱面成绩卡）：2026-09-28
    一致性整理（9dbfd95）改 ginfo 歧义提示时误伤过这里——ginfo 是全服
    游玩统计，minfo 用户按它走会到另一个功能上（2026-11-29 回滚）。"""
    text = await entries_list_with_flags(
        entries, hint="※ 请使用「minfo <ID>」查询指定谱面", limit=10
    )
    await UniMessage.text(f" {text}").finish(at_sender=True)


async def _send_play_card(song, info, binding: UserBinding, prefer) -> None:
    """minfo 单曲成绩卡渲染与发送出口（NET/CN 两链共用，行为零变化）。

    按基准 info.py 版式渲染真实成绩卡（主类型在定位时定好：数字 id 按形状、
    唯一命中条目按其类型；双条目/多曲已由调用方列出 id 终止）。绑定恒非空
    （matcher 门禁保证），数据源署名与主题随绑定。
    """
    png = info_render.song_play_data(
        song,
        info.scores,
        service=binding.service,
        theme=binding.theme or DEFAULT_THEME,
        prefer_type=prefer,
    )
    await UniMessage.image(raw=png).finish(at_sender=True)


async def _minfo_utage_card(entry: ChartEntry, binding: UserBinding) -> None:
    """minfo 宴条目 → 宴成绩卡（CN/NET 两链共用收尾，2026-11-30 新增）。

    宴谱一个 kanji 只对应一张谱面，成绩行按 diff_id 精确匹配（宿主挂多张
    宴谱时，玩过他张不算玩过本张）；唯一谱面无成绩 → 纯文本「尚未游玩」
    （普通曲「任一难度玩过即渲染」的口径对单谱宴条目无对应物，用户拍板）。
    未绑定在 matcher 门禁（SessionQueryBinding）出引导，不入本分支。
    """
    entry_id, song, _ = entry
    diff = utage_diff_of(song, entry_id)
    if diff is None:  # 防御：条目派生自该谱面，正常不可达
        await UniMessage.text(" 没有找到该宴谱").finish(at_sender=True)
    jp = score_service.view_of(binding.service) == "jp"
    if jp:
        await score_service.notify_fetch_if_needed(binding)
    info = await score_service.get_minfo(
        song, binding, SongType.UTAGE, notify_slow=slow_notice()
    )
    score = (
        next(
            (s for s in info.scores if s.type == SongType.UTAGE and s.id == entry_id),
            None,
        )
        if info is not None
        else None
    )
    if score is None:
        await UniMessage.text(" 尚未游玩过该曲目").finish(at_sender=True)
    if jp:  # 日服宿主封面在线兜底（与 _minfo_net 同口径）
        await jp_cover.get_cover_path(song.id)
    png = info_render.song_play_banquet_data(
        song,
        score,
        diff,
        service=binding.service,
        jp=jp,
        theme=binding.theme or DEFAULT_THEME,
    )
    await UniMessage.image(raw=png).finish(at_sender=True)


async def _minfo_net(key: str, binding) -> None:
    """日服 minfo：JP 视图曲解析 + NET 窗口缓存成绩 + 日服谱面卡。

    与 CN minfo 的差异：曲走 JP 视图（数字 id 折根/别名/标题）、成绩来自
    NET 抓取缓存（窗口内 b50/minfo 共享一份）、渲染前补拉日服曲绘。
    """
    entries = await _minfo_entries(key, "jp")
    if len(entries) == 1 and entries[0][2] is None:  # 单条目宴谱 → 宴成绩卡
        await _minfo_utage_card(entries[0], binding)
    song_ids = {s.id for _, s, _ in entries}
    if len(song_ids) > 1:  # 关键词命中多曲：列 id 供用户指定（不查成绩）
        await _finish_entry_list(entries)
    prefer = entries[0][2] if len(entries) == 1 else None
    await score_service.notify_fetch_if_needed(binding)
    info = await score_service.get_minfo(entries[0][1], binding, prefer)
    if info is None:  # 该谱面类型无成绩（或整曲未游玩）→ 文本提示，不画空卡
        await UniMessage.text(" 尚未游玩过该曲目").finish(at_sender=True)
    if len(entries) > 1:  # 双谱曲且玩过：列 id 让用户指定看哪张
        await _finish_entry_list(entries)
    song = entries[0][1]
    await jp_cover.get_cover_path(song.id)
    await _send_play_card(song, info, binding, prefer)


async def _render_b50(
    player,
    bests,
    *,
    service: str,
    qqid: int | None = None,
    theme: str = DEFAULT_THEME,
) -> bytes:
    """b50 渲染收敛：水鱼代查与绑定分支 9 实参中 7 个相同，仅身份可选参数
    分流（代查无 qqid；theme 调用方自定，缺省即默认主题）。"""
    return await b50_render.best50_bytes(
        player_name=player_display_name(player),
        rating=bests.rating,
        rating_b35=bests.rating_b35,
        rating_b15=bests.rating_b15,
        scores_b35=bests.scores_b35,
        scores_b15=bests.scores_b15,
        player=player,
        qqid=qqid,
        service=service,
        theme=theme,
    )


async def _chu_b50(session: Session, event: Event | None, username: str) -> None:
    """中二节奏 b50（B30 + N20）查分收口（b50 / chu b50 / 中二50 共用）：

    - 带用户名参数：水鱼中二公开代查（无需绑定、跳过绑定解析，对齐
      ``b50 <水鱼用户名>`` 形态）；
    - 无参 / @某人：复用 ``resolve_query_binding_game``（D11/§1.15——
      目标行与档案只读不建行，QQ 平台未绑定回退临时水鱼档案按 QQ 公开查，
      凭据门禁按 ``profile(chunithm)`` 判定）；
    - 按 ``source_for(GAME_CHUNITHM, profile.service)`` 分派落雪/水鱼双源，
      渲染薄荷（或用户中二主题）b50 卡。
    """
    clean_user = strip_at_segments(username).strip() if username else ""
    catalog = await chu_song_service.ensure_loaded()
    if clean_user:
        df_src = source_for(GAME_CHUNITHM, SERVICE_DIVINGFISH)
        assert isinstance(df_src, ChuDivingFishSource)
        res = await df_src.get_b50_public(clean_user)
        png = await chu_b50_render.chu_b50_bytes(
            res,
            catalog=catalog,
            service=SERVICE_DIVINGFISH,
            theme=DEFAULT_CHU_THEME,
        )
    else:
        binding, profile = await resolve_query_binding_game(
            session,
            event,
            GAME_CHUNITHM,
            unbound_hint=(
                "对方尚未绑定中二查分器，无法代查"
                "（水鱼可使用「b50 <水鱼用户名>」公开代查）"
            ),
        )
        src = source_for(GAME_CHUNITHM, profile.service)
        if not isinstance(src, ChuSourceBase):
            raise UserScoreError("当前中二数据源暂不支持 b50 查询")
        res = await src.chu_b50(binding, profile, notify_slow=slow_notice())
        png = await chu_b50_render.chu_b50_bytes(
            res,
            catalog=catalog,
            service=profile.service,
            theme=profile.theme or DEFAULT_CHU_THEME,
        )
    await UniMessage.image(raw=png).finish(at_sender=True)


@chu_b50_prefix.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError,))
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    groups: tuple = RegexGroup(),
):
    if not await group_game_enabled(session, GAME_CHUNITHM):
        return
    await _chu_b50(session, event, groups[0] or "")


@mai_b50_prefix.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError,))
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    groups: tuple = RegexGroup(),
):
    """「mai b50 [水鱼用户名]」任意游戏态单次穿透执行舞萌 b50（Q76）。"""
    await _mai_b50(session, event, groups[0] or "")


@mai_minfo_prefix.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError,))
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    groups: tuple = RegexGroup(),
):
    """「mai minfo <键>」任意游戏态单次穿透执行舞萌单曲成绩卡（Q76）。"""
    await _mai_minfo(session, event, groups[0])


@chu_minfo_prefix.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError,))
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    groups: tuple = RegexGroup(),
):
    """「chu minfo <键>」任意游戏态单次穿透执行中二单曲成绩卡（Q76 对称）。"""
    if not await group_game_enabled(session, GAME_CHUNITHM):
        return
    await _chu_minfo(session, event, groups[0])


@chu_50_cmd.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError,))
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    groups: tuple = RegexGroup(),
):
    await _chu_b50(session, event, groups[0] or "")


async def _mai_b50(session: Session, event: "Event | None", username: str) -> None:
    """舞萌 b50 主体（on_command 与「mai b50」前缀穿透共用，Q76）。"""
    if username:  # 水鱼公开代查：b50 <水鱼用户名>（extract_plain_text 丢弃 at 段，
        # 纯 at 触发下方绑定链；对齐 Hoshino 的参数取法）
        player, bests = await score_service.get_b50_by_username(username)
        png = await _render_b50(player, bests, service="divingfish")
    else:
        binding = await query_binding(
            session,
            event,
            unbound_hint=(
                "对方尚未绑定查分器，无法代查（水鱼可使用「b50 <水鱼用户名>」公开代查）"
            ),
        )
        if score_service.view_of(binding.service) == "jp":
            # 日服 NET：窗口缓存优先（首次/过期时真实抓取，约 5-15 秒）；
            # 身份卡（玩家名/称号/头像/徽章）经 core 共用链路装配
            await score_service.notify_fetch_if_needed(binding)
            bests = await score_service.get_b50(binding)
            png = await net_best50_card(bests, binding)
        else:
            notify_slow = slow_notice()
            player = await score_service.get_player(binding, notify_slow=notify_slow)
            bests = await score_service.get_b50(binding, notify_slow=notify_slow)
            png = await _render_b50(
                player,
                bests,
                service=binding.service,
                qqid=binding_service.qq_of(binding),
                theme=binding.theme or DEFAULT_THEME,
            )
    await UniMessage.image(raw=png).finish(at_sender=True)


@b50.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError,))
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    message: Message = CommandArg(),
):
    username = message.extract_plain_text().strip()
    # D11：以发起人的会话生效游戏为准（只读不建行，带参公开代查同样生效）
    if await session_game(session) == GAME_CHUNITHM:
        await _chu_b50(session, event, username)
    await _mai_b50(session, event, username)


@ap50.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError,))
async def _(
    binding: UserBinding = SessionQueryBinding(
        unbound_hint=(
            "对方尚未绑定查分器，无法代查（水鱼可使用「b50 <水鱼用户名>」公开代查）"
        )
    ),
):
    """AP50（用户口径）：b50 的 AP 判型特例，已合并进条件管线——等价
    「神50」（AP 族包含式：AP/AP+ 全算），组装/渲染与条件卡同链路。

    maimai_py 无 AP50 端点：全量成绩本地过滤经公共 build_bests 组装
    （Hoshino 落雪 ap50 端点 → Best50 → draw_best50 同构）。
    """
    # ap50 无谱师语境，无需 ensure_designer_rules
    await _combo_query(parse_combo("ap"), binding, OutputKind.B50)


@star5_cmd.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError, ExtError))
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    message: Message = CommandArg(),
):
    await _star_query(5, session, event, message.extract_plain_text().strip())


@star6_cmd.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError, ExtError))
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    message: Message = CommandArg(),
):
    await _star_query(6, session, event, message.extract_plain_text().strip())


@star7_cmd.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError, ExtError))
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    message: Message = CommandArg(),
):
    await _star_query(7, session, event, message.extract_plain_text().strip())


_RK_PATTERN = re.compile(r"(?:rk|rank)\s*(\d{1,4})\Z", re.IGNORECASE)
"""排行榜位次参数（``rk/rank`` + ASCII 数字；全角数字不收——用户拍板）。"""

_RANK_NOTE = " 图内达成率为非官方达成率（DX 分比例计算）"
"""排行榜卡图前固定口径说明（API 无官方达成率，行大数字为 DX 分取得率）。"""


async def _star_query(
    cap: int, session: Session, event: Event | None, args: str
) -> None:
    """star50 系共享收尾：帮助图分支 → 排行榜分支 → 全量成绩 → flat 卡出图。

    数据链与条件卡同源（``score_service.get_scores_all``，三源 ScoreExtend
    均带 dx_score/物量上限/定数）；帮助与排行榜分支不触成绩（帮助渲染成
    主题说明图；排行榜为公开数据，未绑定也可查——绑定仅在 rk 分支取主题）。
    玩家缺失时身份走渲染层默认链。
    """
    if args in ("帮助", "help"):
        theme = (await resolve_session_query(session, event))[0]
        await UniMessage.image(
            raw=star_rate_render.star50_help(
                (theme.theme if theme is not None else None) or DEFAULT_THEME
            )
        ).finish(at_sender=True)
    if (m := _RK_PATTERN.fullmatch(args)) is not None:
        await _rank_query(cap, session, event, int(m.group(1)))
    binding = await query_binding(
        session, event, unbound_hint="对方尚未绑定查分器，无法代查"
    )
    theme = binding.theme or DEFAULT_THEME
    await score_service.notify_fetch_if_needed(binding)
    notify_slow = slow_notice()
    player = await score_service.get_player(binding, notify_slow=notify_slow)
    result = await score_service.get_scores_all(binding, notify_slow)
    # 视图规范表 id 集：剔除数据源曲库仍在册而视图已删的曲（如国服删除曲
    # 11639——成绩行残留于数据源，但国服视图不应参与）
    songs = (
        await song_service.jp_all()
        if score_service.view_of(binding.service) == "jp"
        else await song_service.get_all()
    )
    png = await star_rate.star50_card(
        result.scores,
        cap,
        player_name=player_display_name(player) if player is not None else "PLAYER",
        player=player,
        qqid=binding_service.qq_of(binding),
        service=binding.service,
        theme=theme,
        view_ids={s.id for s in songs},
    )
    await UniMessage.image(raw=png).finish(at_sender=True)


@mai_star50_prefix.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError, ExtError))
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    groups: tuple = RegexGroup(),
):
    """「mai [5/6/7]star50 [帮助|rkN]」任意游戏态单次执行舞萌 star50（D3/Q76 对称）。"""
    cap_text = groups[0] if len(groups) > 0 else None
    args = groups[1] if len(groups) > 1 else None
    await _star_query(
        int(cap_text) if cap_text else 5, session, event, (args or "").strip()
    )


async def _rank_query(cap: int, session: Session, event: Event | None, n: int) -> None:
    """2fRATE 排行榜分支：rk 位次 → 榜单视图 → 单人帧 → 排行榜卡出图。

    公开数据不要求绑定（未绑定可查，主题取发送者绑定缺失落默认）；位次
    语义=站上位次（同分并列同位次、后续跳号）——跳号/越界/未公开 b50 均
    文本说明收口。卡面口径定案见 dxscore-tools-notes.md §8.3。
    """
    if n < 1:
        await UniMessage.text(" 位次从 1 起：如「7star50 rk1」查榜上第 1 名").finish(
            at_sender=True
        )
    board = star_rate.board_of(await two_frate.fetch_ranking_list(), cap)
    if n > len(board.entries):
        await UniMessage.text(
            f" ☆{cap}まで 榜当前共 {len(board.entries)} 人登记，无第 {n} 位"
        ).finish(at_sender=True)
    pos = board.positions[n - 1]
    if pos != n:
        await UniMessage.text(f" 第 {n} 位因并列不存在（同分并列第 {pos} 位）").finish(
            at_sender=True
        )
    entry = board.entries[n - 1]
    if not entry.has_top50:
        metric = star_rate.entry_rate(entry, cap)
        # board 视图已滤除该档无值条目，此处窄化只为类型（理论不可达分支）
        if not isinstance(metric, int | float):
            await UniMessage.text(" 该条目无此档数值").finish(at_sender=True)
        rank, _ = star_rate.rank_of(metric, cap)
        rates = " ／ ".join(
            f"☆{c}まで {r:.2f}"
            for c in reversed(star_rate.CAPS)  # 主查档（7）在前
            if isinstance((r := star_rate.entry_rate(entry, c)), int | float)
        )
        await UniMessage.text(
            f"「{entry.name}」☆{cap}まで 榜第 {pos} 位（{rank}）\n"
            f"rating：{rates}\n该玩家未公开 b50（自行登记快照，非实时）"
        ).finish(at_sender=True)
    frame = (await two_frate.fetch_player_top50(entry.id)).get(
        "full" if cap == 7 else f"cap{cap}"
    )
    if not frame:
        await UniMessage.text(
            f" 该玩家登记较早，无「☆{cap}まで」b50 数据（重新登记后可见）"
        ).finish(at_sender=True)
    binding, _ = await resolve_session_query(session, event)
    png = await star_rate.rank50_card(
        entry,
        frame,
        cap,
        pos,
        tied=board.positions[n - 2] == pos if n > 1 else False,
        theme=(binding.theme if binding is not None else None) or DEFAULT_THEME,
    )
    msg = UniMessage()
    msg += UniMessage.text(_RANK_NOTE + "\n")
    msg += UniMessage.image(raw=png)
    await msg.finish(at_sender=True)


@b40.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError,))
async def _(
    binding: UserBinding = SessionQueryBinding(
        unbound_hint="对方尚未绑定查分器，无法代查"
    ),
):
    """无条件全量 b40（旧系数口径）：全部成绩 FiNALE 系数重算 + 恒拆分 25/15。

    松匹配下裸「b40」条件串只剩残片「b」、零条件静默
    （karenbot-combo-notes.md §13.2 松匹配残片已知边界），无条件
    全量卡由此独立指令承担（priority 1 先于 combo50；nb40/dx2024b40 等带
    条件的仍走松匹配，不以 b40 开头不冲突）。
    """
    await _combo_query([], binding, OutputKind.B40, suffix="40")


@b50max.handle()
@handle_errors("查询失败，请稍后再试")
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
):
    await _max_query(session, event, legacy=False)


@b40max.handle()
@handle_errors("查询失败，请稍后再试")
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
):
    await _max_query(session, event, legacy=True)


async def _max_query(session: Session, event: Event | None, *, legacy: bool) -> None:
    """理论最大卡共享收尾（b50max/b40max）：宽松视图解析 → 组装 → 出图。

    通用卡与用户成绩无关：不要求绑定（未绑定不终止），绑定仅用于视图
    路由（NET → 日服池，其余 CN 池）；头部身份走渲染层默认素材链
    （player=None），QQ 适配器下传 qqid=bot 使头像取 bot 头像
    （``_qq_avatar`` 回退，非数字 id/取图失败自然落默认素材）。
    """
    binding, _ = await resolve_session_query(session, event)
    bests = await max_bests(binding, legacy=legacy)
    if legacy:
        name, layout = "理论最大B40", "b40"
        label = f"底分: {bests.rating} + 段位分: {B40_DAN_SCORE}"
        head_rating = bests.rating + B40_DAN_SCORE
    else:
        name, layout, label, head_rating = "理论最大B50", "b50", None, bests.rating
    self_id = session.self_id
    theme = (binding.theme if binding is not None else None) or DEFAULT_THEME
    png = await b50_render.best50_bytes(
        name,
        head_rating,
        bests.rating_b35,
        bests.rating_b15,
        bests.scores_b35,
        bests.scores_b15,
        qqid=int(self_id) if self_id.isdigit() else None,
        theme=theme,
        trophy_name=label,
        force_trophy_name=label is not None,
        layout=layout,
    )
    await UniMessage.image(raw=png).finish(at_sender=True)


async def _render_combo(result, binding, output=None) -> bytes:
    """条件50/40 结果渲染：flat（条件50）走 flat 版式，拆分沿用标准 35/15
    版式（b40=25/15 旧系数，同版式卡面）。

    头部 rating 位两种模式均为所列成绩 RA 合计（不是玩家 rating）；b40 为
    FiNALE 旧口径——旧 rating = 底分 + 段位 Rating，段位分按最高 2100 定值
    计入头部合计，称号条如实拆出「底分 + 段位分」（B40_DAN_SCORE，2026-10-02）。
    条件50 的称号条以「条件 · 条数 · 合计RA」口径标注防误读，条件口径强制
    覆盖数据源称号（2026-10-01 QoL：flat 版式曾漏传 force 标记，落雪称号
    压过条件串）；NET 源身份卡与 b50 共用 core 链路。
    """
    if output is OutputKind.B40:
        head = f"{result.title}·" if result.title else ""
        label = f"{head}底分: {result.total_ra} + 段位分: {B40_DAN_SCORE}"
    else:
        label = f"{result.title} · {len(result.scores)} 条 · 合计 RA {result.total_ra}"
    dan = B40_DAN_SCORE if output is OutputKind.B40 else 0
    head_rating = result.bests.rating + dan
    render_layout = "b40" if output is OutputKind.B40 else "b50"
    if score_service.view_of(binding.service) == "jp":
        bests = result.bests
        if dan:
            bests = replace(bests, rating=head_rating)
        return await net_best50_card(
            bests, binding, flat=result.flat, label=label, layout=render_layout
        )
    player = await score_service.get_player(binding)
    if result.flat:
        return await b50_render.best50_flat_bytes(
            player_display_name(player),
            result.total_ra,
            result.bests.scores_b35,
            label=label,
            player=player,
            qqid=binding_service.qq_of(binding),
            service=binding.service,
            theme=binding.theme or DEFAULT_THEME,
        )
    return await b50_render.best50_bytes(
        player_display_name(player),
        head_rating,
        result.bests.rating_b35,
        result.bests.rating_b15,
        result.bests.scores_b35,
        result.bests.scores_b15,
        player=player,
        qqid=binding_service.qq_of(binding),
        service=binding.service,
        theme=binding.theme or DEFAULT_THEME,
        trophy_name=label,
        force_trophy_name=True,  # 条件口径覆盖数据源称号（QoL）
        layout=render_layout,
    )


async def _combo_query(
    parsed, binding: UserBinding, output: OutputKind, suffix: str = "50"
) -> None:
    """条件查询共享收尾（combo50 与 ap50 共用）：适用矩阵 → 抓取提示 →
    执行 → 四态出图。"""
    if bad := inapplicable(parsed, output):
        # karenbot-combo-notes.md §9.7 适用矩阵（era_year/ideal/fit 等 D/C 类仅 b50/40）
        await UniMessage.text(
            f" {'、'.join(c.label for c in bad)} 不适用于条件{suffix}"
        ).finish(at_sender=True)
    await score_service.notify_fetch_if_needed(binding)
    result = await run_combo(parsed, binding, output=output, notify_slow=slow_notice())
    if isinstance(result, ComboEmpty):
        await UniMessage.text(f" {result.message}").finish(at_sender=True)
    png = await _render_combo(result, binding, output)
    await UniMessage.image(raw=png).finish(at_sender=True)


@combo50.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError,))
async def _(
    groups: tuple = RegexGroup(),
    binding: UserBinding = SessionQueryBinding(
        unbound_hint="对方尚未绑定查分器，无法代查"
    ),
):
    """条件组合查询（解析/执行全在 core.combo，子插件只消费四态结果）：

    出图（50=b50 / 40=旧系数 b40）/ 歧义提示（裸紫白）/ 谱面集空文案 /
    静默（零条件——松匹配下以 40/50 结尾的闲聊不是查询，绝不回话防刷屏）。
    """
    # 谱师实名词随曲库动态注册（幂等；曲库未就绪时跳过——冷启动窗口暂不
    # 生效，任一查询加载曲库后下一条起生效，不在闲聊路径上触发加载）
    await ensure_designer_rules()
    cond_text, suffix = groups
    output = OutputKind.B40 if suffix == "40" else OutputKind.B50
    parsed = parse_combo(cond_text)
    if parsed is None:
        return
    if isinstance(parsed, ComboAmbiguity):
        await UniMessage.text(f" {parsed.message}").finish(at_sender=True)
    await _combo_query(parsed, binding, output, suffix)


async def _chu_combo_query(
    parsed, binding: UserBinding, profile: "UserGameProfile"
) -> None:
    """中二条件查询共享收尾（§6.20/§6.26）：成绩+玩家并行拉取 → 执行 →
    出图（拆分 30+20 / flat top50 双版式装配在渲染层单源）。"""
    src = source_for(GAME_CHUNITHM, profile.service)
    if not isinstance(src, ChuSourceBase):
        raise UserScoreError("当前中二数据源暂不支持条件查询")
    notify_slow = slow_notice()
    catalog = await chu_song_service.ensure_loaded()
    scores, player = await asyncio.gather(
        src.chu_scores_all(binding, profile, notify_slow=notify_slow),
        src.chu_player(binding, profile, notify_slow=notify_slow),
    )
    result = chu_combo.run_chu_combo(parsed, cn_rows_of(catalog), scores)
    if isinstance(result, chu_combo.ChuComboEmpty):
        await UniMessage.text(f" {result.message}").finish(at_sender=True)
    png = await chu_b50_render.chu_combo_bytes(
        result,
        player=player,
        player_name=player.name if player is not None else "PLAYER",
        qqid=binding_service.qq_of(binding),
        catalog=catalog,
        service=profile.service,
        theme=profile.theme or DEFAULT_CHU_THEME,
    )
    await UniMessage.image(raw=png).finish(at_sender=True)


RISE_PER_SIDE = 5
"""中二推分双栏每侧行数（render_rise_sections 每栏 5 行版式）。"""


RISE_TARGET_MIN = 900_000
"""推分目标分数下限（低于 S+ 线的档位无加成语义；用法校验用）。"""
RISE_TARGET_MAX = SSS_PLUS_SCORE
"""推分目标分数上限（= SSS+ 线；更高的目标等价封顶，直接拒）。"""


def _parse_rise_args(text: str):
    """推分参数解析（Q77② A+B，2026-12-05）：裸标级/裸定数 = 过滤（B）、
    ≥6 位整数 = 目标分数（A）；至多各一，非法形态返回错误文案（None =
    无参数）。过滤条件经 parse_chu_combo 数词条（仅收标级/定数两种）。"""
    from ...core.games.chunithm import combo as chu_combo

    tokens = text.split()
    cond = None
    target = None
    for tok in tokens:
        if tok.isdigit() and len(tok) >= 6:
            if target is not None:
                return None, "目标分数只能给一个"
            value = int(tok)
            if not RISE_TARGET_MIN <= value <= RISE_TARGET_MAX:
                return None, (
                    f"目标分数应在 {RISE_TARGET_MIN:,}–{RISE_TARGET_MAX:,}"
                    "（有加成档位的分数线）"
                )
            target = value
            continue
        parsed = chu_combo.parse_chu_combo(tok, numeric_level=True)
        if (
            parsed is None
            or len(parsed) != 1
            or parsed[0].ctype
            not in (
                chu_combo.ChuCondType.LEVEL,
                chu_combo.ChuCondType.DS,
            )
        ):
            return None, (
                f"「{tok}」不是标级/定数过滤（如 13+ / 14.5）或目标分数（如 1005000）"
            )
        if cond is not None:
            return None, "标级/定数过滤只能给一个"
        cond = parsed[0]
    return (cond, target), None


@chu_recommend_cmd.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError,))
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    message: Message = CommandArg(),
):
    """中二推分推荐（C3）：全量成绩 × CN 曲库 → 边际增益双栏出图。

    边际 = 推到目标分数线的 rating 增益（定数 + 目标档加成 − 当前 rating，
    缺省目标 SSS+）；参数（Q77② A+B）：裸标级/裸定数过滤候选（中二推分
    13+ / 中二推分 14.5）、≥6 位整数目标分数线（中二推分 1005000），可组合
    （中二推分 13+ 1005000）。候选装配在纯库 recommend_score_up，子插件只
    消费结果（硬规则 1/2）。"""
    args, err = _parse_rise_args(message.extract_plain_text().strip())
    if err:
        await UniMessage.text(
            f" {err}\n 用法：中二推分 [标级|定数] [目标分数]"
            "（如 中二推分 / 中二推分 13+ / 中二推分 14.5 1005000）"
        ).finish(at_sender=True)
    assert args is not None  # err 为真必已 finish；无参时 args = (None, None)
    cond, target = args
    binding, profile = await resolve_query_binding_game(session, event, GAME_CHUNITHM)
    src = source_for(GAME_CHUNITHM, profile.service)
    if not isinstance(src, ChuSourceBase):
        raise UserScoreError("当前中二数据源暂不支持推分推荐")
    scores, catalog = await asyncio.gather(
        src.chu_scores_all(binding, profile, notify_slow=slow_notice()),
        chu_song_service.ensure_loaded(),
    )
    rows = cn_rows_of(catalog)
    if cond is not None:
        # 过滤（Q77② B）：条件谓词套在谱面组上（浅拷贝行、只留命中谱面；
        # chart 谓词按库内两参调用惯例——条件值经默认参绑定，显式传第三
        # 参会被值绑定型条件误当条件值，见 combo 1060 行）
        filtered = []
        for row in rows:
            predicate = cond.chart  # ChuCond.chart 可空（本条件恒非空）
            charts = [
                c
                for c in row.charts
                if not c.is_we and predicate is not None and predicate(row, c)
            ]
            if charts:
                filtered.append(replace(row, charts=charts))
        rows = filtered
    # 取全量候选、按版本拆栏后每侧各取前 5（先全局截 top10 再拆栏会凑不满
    # 一侧；舞萌 rise_recommend 的 per_side 口径，2026-12-05 对齐）
    items = recommend_score_up(
        scores, rows, top=None, target_score=target or SSS_PLUS_SCORE
    )
    if not items:
        target_note = (
            f"（目标 {target:,}）"
            if target
            else "（SSS+ 及以上无边际，BAS/ADV 无定数不入候选）"
        )
        await UniMessage.text(f" 没有可推分的谱面{target_note}").finish(at_sender=True)
    # 双栏推荐（舞萌 draw_rise 同构：旧/新版本各 5 行；title.png 栏头）
    from ...core.render.chu import tables as chu_tables_render
    from ...core.render.tools import image_to_bytes
    from ...core.games.chunithm.combo import RATE_DISPLAY, CN_CURRENT_VERSION
    from ...core.games.chunithm.enums import rank_of_score

    def _rise_item(it) -> dict:
        return {
            "diff_key": it.chart.difficulty.name.lower(),
            "diff_label": it.chart.difficulty.name,
            "song_id": it.row.id,
            "title": it.row.title,
            # 中二成绩惯用分数显示（Q77①，2026-12-05；舞萌达成率%写法不平移）
            "old_ach": f"{it.score:,}",
            "old_ra": f"{it.rating:.2f}",
            "new_ach": f"{it.target_score:,}",
            "new_ra": f"{it.target_rating:.2f}",
            "old_rank": RATE_DISPLAY.get(rank_of_score(it.score), ""),
            "new_rank": RATE_DISPLAY.get(rank_of_score(it.target_score), "SSS+"),
            "ds": it.ds,
            "gain": it.gain,
        }

    old_items = [
        _rise_item(it) for it in items if it.chart.version_cn != CN_CURRENT_VERSION
    ][:RISE_PER_SIDE]
    new_items = [
        _rise_item(it) for it in items if it.chart.version_cn == CN_CURRENT_VERSION
    ][:RISE_PER_SIDE]
    await chu_assets.ensure_jackets(
        [
            (it["song_id"], r.image if (r := catalog.get(it["song_id"])) else None)
            for it in (*old_items, *new_items)
        ]
    )
    png = chu_tables_render.render_rise_sections(
        old_items,
        new_items,
        service=profile.service,
        theme=profile.theme or DEFAULT_CHU_THEME,
    )
    raw = image_to_bytes(png.convert("RGB"))
    await UniMessage.image(raw=raw).finish(at_sender=True)


@chu_combo50.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError,))
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    groups: tuple = RegexGroup(),
):
    """中二条件组合查询（解析/执行全在 core.games.chunithm.combo 纯库）：

    出图（含谱面类条件平铺 top50 / 纯成绩类拆分 30+20）/ 谱面集空文案 /
    静默（零条件、纯数字串、含未识别汉字——松匹配下以 50 结尾的闲聊不是
    查询，绝不回话防刷屏）。@代查经 resolve_query_binding_game（D11：
    发起人已由 CHU_GATE 定为中二态，目标只读不建行）。
    """
    await prepare_chu_combo_env()  # 谱师词表 + 音击侧别集注入（幂等，core 单源）
    # 中二态「中二东方50」字面语义（Q70）：剥「中二/中二节奏」头（舞萌态
    # 的「中二50」由 MAI_GATE combo50 承接，不经本 matcher）
    cond_text = strip_chu_cond_head(strip_at_segments(groups[0])).strip()
    parsed = chu_combo.parse_chu_combo(cond_text)
    if parsed is None:
        return
    binding, profile = await resolve_query_binding_game(
        session,
        event,
        GAME_CHUNITHM,
        unbound_hint="对方尚未绑定中二查分器，无法代查",
    )
    await _chu_combo_query(parsed, binding, profile)


async def _mai_minfo(session: Session, event: "Event | None", key: str) -> None:
    """舞萌 minfo 主体（on_command 与「mai minfo」前缀穿透共用，Q76）。"""
    binding = await query_binding(session, event)
    if score_service.view_of(binding.service) == "jp":
        # 数据源为日服视图（现即 NET）：曲走 JP 视图解析 + NET 成绩链路
        await _minfo_net(key, binding)
    entries = await _minfo_entries(key, "cn")
    if (
        len(entries) == 1 and entries[0][2] is None and entries[0][0] >= UTAGE_ID_BASE
    ):  # 单条目宴谱（6 位 diff_id、无主类型偏好）→ 宴成绩卡
        await _minfo_utage_card(entries[0], binding)
    if len({s.id for _, s, _ in entries}) > 1:  # 关键词命中多曲：列 id（不查成绩）
        await _finish_entry_list(entries)
    prefer = entries[0][2] if len(entries) == 1 else None
    info = await score_service.get_minfo(
        entries[0][1], binding, prefer, notify_slow=slow_notice()
    )
    if info is None:  # 该谱面类型无成绩（或整曲未游玩）→ 文本提示，不画空卡
        await UniMessage.text(" 尚未游玩过该曲目").finish(at_sender=True)
    if len(entries) > 1:  # 双谱曲且玩过：列 id 让用户指定看哪张
        await _finish_entry_list(entries)
    song = entries[0][1]
    await _send_play_card(song, info, binding, prefer)


async def _resolve_chu_song(key: str) -> "tuple[ChuSongData, bool]":
    """中二 minfo 曲定位（CN 优先 JP 兜底打标，对齐舞萌 resolve_raw_chart
    口径）：数字 id 直查（8xxx WE 条目 id 经 we_id 归宿主行——「WE 谱归原曲
    展示」）；名称键走 CN 别名 → JP 别名 → CN 标题 → JP 标题四级（对齐舞萌
    ``entries_for_name(cn_title=True)``，minfo 以曲名为主要输入）；多命中
    列 id 终止（格式与「是什么歌」同源 core ``chu_entries_list_text``）。"""
    catalog = await chu_song_service.ensure_loaded()
    if key.isdigit():
        hit = await chu_song_service.resolve_id(int(key))
        if hit is not None:
            return hit
        # WE 条目自身 id（8xxx）不建行 → 宿主行归原曲（落雪 origin_id 口径）
        we_id = int(key)
        host = next(
            (
                row
                for row in catalog.values()
                if any(c.is_we and c.we_id == we_id for c in row.charts)
            ),
            None,
        )
        if host is not None:
            return host, not host.is_cn
    rows, _ = await chu_song_service.by_alias_detail(key)
    if not rows:
        rows, _ = await chu_song_service.by_alias_detail(key, "jp")
    if not rows:
        # 曲名兜底（CN 标题 → JP 标题）：别名未收录的曲名此前直接「没有
        # 找到」，与 docstring 不符——2026-12-05 对齐舞萌 minfo 的曲名定位
        rows = await chu_song_service.search_title(key)
    if not rows:
        rows = await chu_song_service.search_title(key, "jp")
    if not rows:
        await UniMessage.text(f" 没有找到「{key}」对应的乐曲").finish(at_sender=True)
    if len(rows) > 1:  # 多命中列 id（对齐舞萌 minfo 歧义形态，前 10 条）
        # 日服限定按行的事实属性判定（别名/标题可能来自 JP 视图的 JP-only 曲）
        text = chu_entries_list_text(
            rows,
            [not r.is_cn for r in rows],
            hint="※ 请使用「minfo <ID>」查询指定曲目",
            limit=10,
        )
        await UniMessage.text(f" {text}").finish(at_sender=True)
    return rows[0], not rows[0].is_cn


async def _chu_minfo(session: Session, event: Event | None, key: str) -> None:
    """中二单曲成绩卡（C3）：曲定位 → chu_scores_all → 逐谱面配对出图。

    WE 谱归原曲展示（谱面挂宿主行、成绩按 we_id/宿主 id 双键匹配，
    render/chu/score_info 单源）；全部谱面无成绩 → 文本「尚未游玩过该
    曲目」（对齐舞萌口径，不画空卡）。卡面署名带数据源（service 随
    profile，品牌名映射在 chu_credit_text 单点）。"""
    binding, profile = await resolve_query_binding_game(session, event, GAME_CHUNITHM)
    src = source_for(GAME_CHUNITHM, profile.service)
    if not isinstance(src, ChuSourceBase):
        raise UserScoreError("当前中二数据源暂不支持单曲成绩查询")
    row, jp = await _resolve_chu_song(key)
    scores = await src.chu_scores_all(binding, profile, notify_slow=slow_notice())
    pairs = chu_score_info.match_song_scores(row, scores)
    if not chu_score_info.has_any_score(pairs):
        await UniMessage.text(" 尚未游玩过该曲目").finish(at_sender=True)
    png = await chu_score_info.song_scores_bytes(
        row, pairs, theme=profile.theme or DEFAULT_CHU_THEME, service=profile.service
    )
    msg = UniMessage()
    if jp:
        # 标注措辞单源 SINGLE_JP_NOTE（勿各持副本）；图前文本紧跟 at 段，
        # 前导空格口径同各回复文本
        msg += UniMessage.text(f" {SINGLE_JP_NOTE}\n")
    msg += UniMessage.image(raw=png)
    await msg.finish(at_sender=True)


@minfo.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError,))
async def _(
    session: Session = UniSession(),
    event: Event | None = None,
    message: Message = CommandArg(),
):
    # extract_plain_text 丢弃 at 段：minfo 231 @某人 → 代查某人该曲成绩。
    # 绑定门禁对齐 Hoshino GetUserAndAuth：无法装配凭据（非 QQ 平台未绑定
    # 等）出绑定引导，而不是画全「未游玩」的纯谱面卡——QQ 平台 user_id 本
    # 就可作水鱼公开键，门禁照常放行走真实查询。
    # 双游戏分派（C3）：中二态走中二单曲成绩卡（resolve_query_binding_game
    # 按 profile(chunithm) 门禁）；舞萌态分支与原 MAI_GATE 版行为一致
    # （query_binding 即原 SessionQueryBinding 的 handler 内等价形态）。
    key = message.extract_plain_text().strip()
    if not key:
        await UniMessage.text(" 用法：minfo <曲目ID|曲名|别名>").finish(at_sender=True)
    if await session_game(session) == GAME_CHUNITHM:
        await _chu_minfo(session, event, key)
        return
    await _mai_minfo(session, event, key)


@ginfo.handle()
@handle_errors("查询失败，请稍后再试", except_with_message=(UserScoreError,))
async def _(
    groups: tuple = RegexGroup(),
    session: Session = UniSession(),
):
    color, key = groups
    platform, user_id = session_keys(session)
    binding = await binding_service.get(platform, user_id)
    theme = (binding.theme if binding is not None else None) or DEFAULT_THEME
    song, shape = await _resolve_song(key.strip())
    # 默认紫谱（MASTER）；谱面类型：裸数字 id 按 id 形状（SD/DX，363 形
    # 事故同款），带色/名称命中查分惯例 DX 优先
    level_index = COLOR_TO_LEVEL_INDEX.get(color or "", LevelIndex.MASTER)
    prefer_type = SongType.STANDARD if shape == SongType.STANDARD else None
    diff = chart_of_color(song, level_index, prefer=prefer_type or SongType.DX)
    if diff is None:
        await UniMessage.text(" 该曲目没有此难度谱面").finish(at_sender=True)
    if diff.curve is None:
        await UniMessage.text(
            "该谱面暂无游玩统计（新谱样本不足或曲线数据未加载）"
        ).finish(at_sender=True)
    # 与查歌同源富谱面卡（渲染器在 core/render，无跨插件问题）；
    # 卡片主类型跟随所选谱面（选 SD 色谱显示 SD 卡）
    prefer = SongType.STANDARD if diff.type == SongType.STANDARD else None
    card = nb_chart.song_chart_info(song, False, False, [], theme, prefer)
    # 统计信息画入双环统计卡（样本/拟合/均值/σ/DX + 全连与评级分布）
    stats_png = stats_render.song_global_data(song, diff)
    png = _ginfo_image(card, stats_png)
    await UniMessage.image(raw=png).finish(at_sender=True)


# ---------------------------------------------------------------- 帮助声明

_MAI_GAMES = frozenset({GAME_MAIMAI})
_CHU_GAMES = frozenset({GAME_CHUNITHM})
_MULTI_GAMES = frozenset({GAME_MAIMAI, GAME_CHUNITHM})
"""指令归属游戏集（D5）：b50 双游戏复用，其余舞萌专属维持 MAI_GATE 静默。"""

help_registry.declare(
    plugin="awmc.score_query",
    title="查分",
    category="score",
    description="b50 / ap50 / 单曲成绩 / 谱面统计",
    commands=[
        CommandSpec(
            games=_MULTI_GAMES,
            matcher=b50,
            name="b50",
            aliases=("B50",),
            capability=Capability.B50,
            brief="B50 成绩大图（舞萌 B35+B15 / 中二 B30+N20，带参数或 @代查）",
            detail=(
                "查询 B50 成绩大图（按当前游戏自动切换："
                "舞萌 B35+B15 / 中二 B30+N20）。\n"
                "格式：b50 [@某人|水鱼用户名]\n"
                "带参数=水鱼公开代查（无需绑定）；@某人 代查以发起人当前游戏为准，"
                "优先用对方该游戏绑定，对方未绑定时 QQ 平台回退水鱼按 QQ 公开查询。\n"
                "水鱼公开查询凭据优先级：绑定用户名 > QQ 号。\n"
                "舞萌数据源为日服 NET 时按日服定数与现行版本组装。\n"
                "「chu b50」「mai b50」为显式前缀穿透：任意游戏态单次执行对应"
                "游戏的 b50（不切换当前游戏）。"
            ),
        ),
        CommandSpec(
            games=_CHU_GAMES,
            matcher=chu_b50_prefix,
            name="chu b50",
            aliases=("chunithm b50",),
            capability=Capability.B50,
            brief="单次穿透查中二节奏 B50（B30+N20）成绩卡",
            detail=(
                "无需切换游戏，单次查询中二节奏 B50（B30+N20）成绩大图。\n"
                "格式：chu b50 [@某人|水鱼用户名]"
            ),
        ),
        CommandSpec(
            games=_CHU_GAMES,
            matcher=chu_50_cmd,
            name="中二50",
            aliases=("中二b50",),
            capability=Capability.B50,
            brief="中二态查中二节奏 B50（舞萌态保持中二类别条件50）",
            detail=(
                "中二节奏状态下查询中二 B50（B30+N20）成绩卡；\n"
                "舞萌状态下「中二50 / 中二b50」保持舞萌中二类别条件50 语义。"
            ),
        ),
        CommandSpec(
            games=_MAI_GAMES,
            matcher=b40,
            name="b40",
            aliases=("B40",),
            capability=Capability.SCORES_ALL,
            brief="无条件全量 b40（旧系数 FiNALE 口径，头部含段位分 2100）",
            detail=(
                "裸 b40 = 全部成绩按旧系数（FiNALE 口径）重算（恒拆 25+15），"
                "头部称号条固定「底分 + 段位分 2100」；\n"
                "带条件的旧系数卡（nb40、dx2022b40 等）见「条件50」。"
            ),
        ),
        CommandSpec(
            games=_MAI_GAMES,
            matcher=b50max,
            name="b50max",
            aliases=("B50MAX", "max50", "MAX50", "b50maxscore", "B50MAXSCORE"),
            brief="理论最大 B50（曲库上界卡，与个人成绩无关，无需绑定）",
            detail=(
                "格式：b50max（无参数，无需绑定）\n"
                "当前视图曲库全部已上线谱面按满分计的理论上界：达成率 "
                "101.0000%（SSS+，RA 按 100.5 封顶）、AP+ / 舞舞 / "
                "DX 分满 → DX 星满；\n"
                "35+15 拆分与版本分界跟真实 b50 同口径（跟随绑定数据源视图，"
                "未绑定=国服；日服绑定按日服现行版本）。"
            ),
        ),
        CommandSpec(
            games=_MAI_GAMES,
            matcher=b40max,
            name="b40max",
            aliases=("B40MAX", "max40", "MAX40", "b40maxscore", "B40MAXSCORE"),
            brief="理论最大 B40（旧系数 FiNALE 口径上界卡，无需绑定）",
            detail=(
                "格式：b40max（无参数，无需绑定）\n"
                "全部已上线谱面按旧系数（FiNALE 口径）满档重算的理论上界，"
                "恒拆 25+15，头部称号条固定「底分 + 段位分 2100」。"
            ),
        ),
        CommandSpec(
            games=_MAI_GAMES,
            matcher=ap50,
            name="ap50",
            aliases=("AP50",),
            capability=Capability.SCORES_ALL,
            brief="AP-only best50（全 AP 成绩组装出图）",
            detail=(
                "格式：ap50 [@某人]；等价「神50」，"
                "只统计 AP/AP+ 的 best50（全 AP 成绩组装出图）。"
            ),
        ),
        CommandSpec(
            games=_MAI_GAMES,
            matcher=combo50,
            name="条件50",
            capability=Capability.SCORES_ALL,
            brief="条件组合查分：辉50 / 紫谱50 / dx2024b40 / 寸50 等（@某人=代查）",
            detail=(
                "格式：<条件串>50，条件可任意叠加（同类「或」、跨类「且」），"
                "末尾以 50 结尾即触发。条件词：\n"
                "谱面：版本字（辉/雪辉/真超檄…可多代连写）、dx/旧框、标准/dx谱、"
                "新版本/旧版本、分类（东方/中二/音击/音击中二/流行动漫/其他游戏/maimai）、"
                "紫谱/白谱/绿/黄/红、13级、14.5定数、谱师名、宴谱\n"
                "成绩：fc/全连/极、ap/神、理论/ap+、舞舞/fdx、将/鸟/sss、"
                "大将/鸟加/sss+、纯<档>/仅<档>、牛逼、越级、一星~五星、寸、"
                "锁/名刀\n"
                "修改：理想（升一档重算）、拟合（拟合定数重算）\n"
                "回到过去：dx2024/舞萌dx2024/dx无印（分界移到该年，定数取时点值）\n"
                "输出：尾缀 50=b50、40=旧系数 b40（25+15，头部含段位分 2100）；"
                "裸 b40=无条件全量旧系数卡\n"
                "例：东方50、雪辉dx50、紫谱将50、dx2024b50、拟合理想50、nb40"
            ),
        ),
        CommandSpec(
            games=_CHU_GAMES,
            matcher=chu_combo50,
            name="中二条件50",
            capability=Capability.SCORES_ALL,
            brief="中二版条件组合查分：AJ50 / 东方50 / 寸50 / 新曲50 等（@某人=代查）",
            detail=(
                "格式：<条件串>50，条件可任意叠加（同类「或」、跨类「且」），"
                "末尾以 50 结尾即触发（中二态专属；仅收 50 尾缀，无旧系数 b40）。\n"
                "谱面：版本（sun/new+/xverse/lost…由国服版本表推导）、旧框/新框/新曲/无印、"
                "分类（原创/东方/niconico/术力口/流行动漫/二次元/其他游戏/游戏）、"
                "音击/舞萌（音击舞萌大类拆侧别）、绿/黄/红/紫/黑、"
                "basic~ultima、裸数字标级（13/13+）、裸小数定数（14.5）、谱师名、we\n"
                "成绩：fc/全连、aj、ajc、天地/绝/絶/绝对/勇/hard、"
                "sss+~d 十四档、纯<档>/仅<档>、寸、名刀\n"
                "输出：含谱面类条件=平铺 top50 满卡（有多少成就列多少）；"
                "纯成绩类=拆分旧曲 top30+新曲 top20（b50 同构）\n"
                "寸/名刀：判定线 百万/SSS+/理论值，线宽 100 分；\n"
                "寸=分数降序、名刀=超出量升序\n"
                "例：AJ50、东方50、新曲50、紫sss+50、寸50、sun xverse50"
            ),
        ),
        CommandSpec(
            games=_CHU_GAMES,
            matcher=chu_recommend_cmd,
            name="中二推分",
            capability=Capability.SCORES_ALL,
            brief="推分推荐：定数×分数增量对 rating 的边际（@某人=代查）",
            detail=(
                "格式：中二推分 [标级|定数] [目标分数]（chu推分 同效）\n"
                "边际 = 推到目标分数线的 rating 增益（定数 + 目标档加成 − 当前"
                "rating），按增益降序推荐；\n"
                "【参数】（Q77②）裸标级/裸定数过滤候选（如 中二推分 13+ / "
                "中二推分 14.5）；≥6 位整数为目标分数线（如 中二推分 1005000，"
                "900000–1009000）；可组合（中二推分 13+ 1005000）；\n"
                "缺省目标 SSS+（1,009,000）；已达目标线无边际、BAS/ADV 无定数"
                "不入候选；每侧各取 5 出双栏图。"
            ),
            example="中二推分 / 中二推分 13+ / 中二推分 14.5 1005000",
        ),
        CommandSpec(
            matcher=mai_b50_prefix,
            games=_MULTI_GAMES,
            name="mai b50",
            capability=Capability.B50,
            brief="「mai b50」显式前缀穿透（任意游戏态单次执行舞萌 b50）",
            detail=(
                "格式：mai b50 [水鱼用户名]——任意游戏态（含中二态）单次执行"
                "舞萌 b50，不切换当前游戏；参数与 @代查语义同 b50。"
                "群关闭中二时中二态用户的「chu b50」静默（D9）。"
            ),
        ),
        CommandSpec(
            matcher=mai_minfo_prefix,
            games=_MULTI_GAMES,
            name="mai minfo",
            capability=Capability.MINFO,
            brief="「mai minfo」显式前缀穿透（任意游戏态单次执行舞萌单曲成绩卡）",
            detail=(
                "格式：mai minfo <ID|曲名|别名> [@某人]——任意游戏态单次执行"
                "舞萌 minfo，不切换当前游戏；解析与代查语义同 minfo。"
            ),
        ),
        CommandSpec(
            matcher=mai_star50_prefix,
            games=_MULTI_GAMES,
            name="mai star50",
            capability=Capability.SCORES_ALL,
            brief="「mai [5/6/7]star50」显式前缀穿透（任意游戏态单次执行舞萌 star50）",
            detail=(
                "格式：mai star50 / mai 5star50 / mai 6star50 / mai 7star50 "
                "[帮助|rkN|@某人]——任意游戏态（含中二态）单次执行对应档位"
                "star50，不切换当前游戏；参数与 @代查语义同原指令。"
            ),
        ),
        CommandSpec(
            matcher=chu_minfo_prefix,
            games=_CHU_GAMES,
            name="chu minfo",
            capability=Capability.MINFO,
            brief="「chu minfo」显式前缀穿透（任意游戏态单次执行中二单曲成绩卡）",
            detail=(
                "格式：chu minfo <ID|曲名|别名> [@某人]——任意游戏态单次执行"
                "中二 minfo（曲名定位走 CN/JP 别名与标题），不切换当前游戏；"
                "群关闭中二时静默（D9）。"
            ),
        ),
        CommandSpec(
            games=_MULTI_GAMES,
            matcher=minfo,
            name="minfo",
            aliases=("Minfo", "MINFO", "info", "Info", "INFO"),
            capability=Capability.MINFO,
            brief="单曲成绩卡（ID/曲名/别名定位，@某人代查；按当前游戏分派）",
            detail=(
                "格式：minfo <ID|曲名|别名> [@某人]（舞萌/中二按当前游戏分派）\n"
                "【舞萌】曲名/别名同时命中标准谱与 DX 谱时列出两条 id，"
                "写 minfo dx<别名> 可直接看 DX 谱；\n"
                "6 位 id（宴谱 diff_id）出宴谱成绩卡：buddy 双人谱的达成率为\n"
                "左右两机台合计（上限 202%），评级章按 ÷2 档位（SSS+=201）；\n"
                "【中二】8xxx WE 条目 id 归原曲展示（WE 谱随宿主出卡）；"
                "全部谱面无成绩提示「尚未游玩过该曲目」。\n"
                "「chu minfo」「mai minfo」为显式前缀穿透：任意游戏态单次执行"
                "对应游戏的单曲成绩卡（不切换当前游戏）。"
            ),
        ),
        CommandSpec(
            games=_MAI_GAMES,
            matcher=ginfo,
            name="ginfo",
            brief="谱面游玩统计（样本/拟合/评级分布）",
            detail=(
                "格式：ginfo <[难度色]曲目>；输出游玩统计（样本/拟合）与评级分布图。"
            ),
        ),
        CommandSpec(
            games=_MAI_GAMES,
            matcher=star5_cmd,
            name="star50",
            aliases=("5star50", "5STAR50", "5Star50", "Star50", "STAR50"),
            capability=Capability.SCORES_ALL,
            brief="star50：DX 分数☆驱动的自制 rating（☆5 まで 口径，默认）",
            detail=(
                "社区 2fRATE 体系（dxscore-tools v3 口径）：以 DX 分数取得率分档\n"
                "（☆）替代达成率驱动，衡量全音符精度，top50 平均，无新旧谱配额。\n"
                "格式：star50 [@某人]（＝ 5star50，☆5 まで 口径）。\n"
                "头部同时显示三档数值与段位牌（LEGEND→WAKABA，金以上带星档，\n"
                "PLUS 加「+」角标）；行内为「定数 -> 单曲 rate」。\n"
                "日服希少ボーナス加成国服不适用。发送「star50 帮助」查看计算说明图。"
            ),
            example="star50",
        ),
        CommandSpec(
            games=_MAI_GAMES,
            matcher=star6_cmd,
            name="6star50",
            aliases=("6STAR50", "6Star50"),
            capability=Capability.SCORES_ALL,
            brief="star50 ☆6 まで 口径（☆6 以上一律按 ☆6.0 计）",
            detail=(
                "格式：6star50 [@某人]；star50 的 ☆6 まで 档位，头部另显示\n"
                "☆5 まで / ☆7 まで 两档数值。"
            ),
        ),
        CommandSpec(
            games=_MAI_GAMES,
            matcher=star7_cmd,
            name="7star50",
            aliases=("7STAR50", "7Star50"),
            capability=Capability.SCORES_ALL,
            brief="star50 ☆7 まで 口径（按实际 ☆ 原值计算）",
            detail=(
                "格式：7star50 [@某人]；star50 的 ☆7 まで 档位（原值口径），\n"
                "头部另显示 ☆5 まで / ☆6 まで 两档数值。"
            ),
        ),
    ],
)
