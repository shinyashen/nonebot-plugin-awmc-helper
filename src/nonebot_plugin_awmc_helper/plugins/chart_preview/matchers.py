"""谱面预览指令入口与帮助声明。"""

import re
import asyncio
from typing import NoReturn
from pathlib import Path

from nonebot import logger, on_command
from nonebot.params import CommandArg
from nonebot.adapters import Bot, Event
from nonebot.exception import ActionFailed as BaseActionFailed
from nonebot.exception import FinishedException
from nonebot_plugin_uninfo import Session, UniSession
from nonebot_plugin_filehost import FileHost
from nonebot_plugin_alconna.uniseg import UniMessage

from .preview import (
    _INDEX_NAMES,
    PreviewResult,
    cached_path,
    prepare_preview,
    render_prepared,
)
from ...config import plugin_config
from .chu_video import (
    ChuVideoPreview,
    ChuVideoRenderTimeout,
    chu_video_tips_text,
    format_chu_video_info,
    render_chu_video_target,
    resolve_chu_video_target,
)
from ...core.ext import ExtError
from .chu_static import (
    CHU_STATIC_USAGE,
    ChuStaticNotice,
    ChuStaticPreview,
    chu_static_tips_text,
    format_chu_static_info,
    prepare_chu_static_preview,
)
from ...constants import root_song_id
from ...core.help import CommandSpec, help_registry
from ...core.songs import song_service
from ...core.types import SongType, LevelIndex
from ...core.utils import handle_errors
from ...core.forward import is_ob11, try_send_forward
from ...core.chart_query import split_color_query
from ...core.games.protocol import GAME_MAIMAI, GAME_CHUNITHM
from ...core.games.registry import session_game
from ...core.render.chart_range import parse_range_token
from ...core.render.chart_stats import (
    format_chart_duration,
    format_note_distribution,
)
from ...core.render.chart_video import DEFAULT_HI_SPEED, normalize_hi_speed
from ...core.render.chunithm_chart_video.errors import (
    ChartVideoEnvironmentError,
    ChartVideoUnsupportedError,
)
from ...core.render.chunithm_chart_video.encoder import ChartVideoEncodingError
from ...core.render.chunithm_chart_video.resources import ChartVideoResourceError

# 共享入口：handler 按会话当前游戏视图分派，舞萌出动态视频、中二出静态叠图。
chart_preview = on_command("谱面预览", block=True)

_USAGE = (
    "用法：谱面预览 <难度色>+<歌名/别名/id> [谱面流速] [时间范围]\n"
    "难度色：绿/黄/红/紫/白（宴谱用 宴+<id>），缺省难度色按紫（MASTER）查询\n"
    "谱面流速：3–9.75、步长 0.25，默认 7.0（非法回退 7.0）\n"
    "时间范围：0:35-1:20 / -1:20 / 0:35-（- 前后可省略一侧）"
)

_SPEED_RE = re.compile(r"^\d+(?:\.\d+)?$")
_MAX_ONE_BOT_INLINE_BYTES = 8 * 1024 * 1024

_NOT_FOUND = (
    "未找到该歌曲，请确认曲名/别名，或先用「查歌」确认 id 后用"
    "「谱面预览 <难度色>+id」指定"
)

_NO_UTAGE_TEXT = " 该曲目没有宴谱；宴谱请用「谱面预览 宴+<6 位 diff_id>」指定"


async def _filehost_url(path: Path) -> str | None:
    """把大媒体临时托管成协议端可访问的 URL；失败时返回 None 走普通发送。"""
    try:
        return await FileHost(path, suffix=path.suffix).to_url()
    except Exception as exc:
        logger.warning(f"谱面预览 FileHost 托管失败（{exc!r}），回退普通发送")
        return None


async def _ensure_inline_fallback_allowed(
    bot: Bot,
    path: Path,
    *,
    media_name: str,
) -> None:
    """OneBot 大文件不得在 FileHost 失败后退回 Base64。"""
    if not is_ob11(bot):
        return
    size = (await asyncio.to_thread(path.stat)).st_size
    if size <= _MAX_ONE_BOT_INLINE_BYTES:
        return
    logger.warning(
        f"谱面预览 {media_name} FileHost 失败且文件过大"
        f"（{size} B > {_MAX_ONE_BOT_INLINE_BYTES} B），拒绝 Base64 降级"
    )
    await UniMessage.text(
        f" {media_name}文件过大，临时托管失败后无法安全降级发送，请稍后重试。"
    ).finish(at_sender=True)


def _parse_args(
    text: str,
) -> tuple[LevelIndex | None, bool, str, float, str | None]:
    """解析「<难度色>+<歌名/id/别名> [流速] [范围]」。

    返回 (难度色或 None, 是否宴, 查询键, 流速(已校验/回退), 范围 token)。
    缺色不再报错（2026-11-29 定案，与分数线/linfo 同规）：None 由调用方
    落紫（MASTER，index 3）。
    """
    range_token: str | None = None
    speed = DEFAULT_HI_SPEED
    parts = text.rsplit(maxsplit=1)
    if len(parts) == 2:
        tail = parts[1]
        if "-" in tail and any(ch.isdigit() for ch in tail):
            if parse_range_token(tail) is None:
                raise ValueError(
                    "时间范围格式应如 0:35-1:20 / -1:20 / 0:35-（- 前后可省一侧）"
                )
            text, range_token = parts[0], tail
    parts = text.rsplit(maxsplit=1)
    if len(parts) == 2 and _SPEED_RE.match(parts[1]):
        speed = normalize_hi_speed(float(parts[1]))
        text = parts[0]
    level, is_utage, query = split_color_query(text)
    if not query or "+" in query:
        raise ValueError("用法：谱面预览 <难度色>+<歌名/别名/id> [流速] [范围]")
    return level, is_utage, query, speed, range_token


def _dedupe_entries(entries: list) -> list:
    """按「根 id + 谱面类型」去重（CN/日服视图同曲会各出一条，展示 id 相同）。

    根 id = ``root_song_id(song.id)``：CN 视图曲 id 带 10000 段，日服视图不带；同一
    曲在别名链里可能同时命中两个视图对象，不去重就会在「请用 id 指定」列表里
    出现重复行。SD/DX 双谱曲 prefer 不同 → 两条都保留，由用户按 id 选择。
    """
    seen: set[tuple[object, ...]] = set()
    result: list = []
    for entry in entries:
        entry_id, song, prefer = entry
        # 根 id + 类型 + 条目 id：CN/日服同曲同谱面（展示 id 相同）去重；
        # 宴谱不同 diff_id 是不同谱面，必须保留（只按根 id+类型去重会把
        # 同宿主的多张宴谱吞掉）。
        key = (root_song_id(song.id), prefer, entry_id)
        if key in seen:
            continue
        seen.add(key)
        result.append(entry)
    return result


def _type_label(prefer) -> str:
    return "宴" if prefer is None else ("DX" if prefer is SongType.DX else "SD")


def _entry_label(entry) -> str:
    """列表行：条目 id + 曲名 + 类型（宴谱用 6 位 diff_id，避免与 SD/DX 撞）。"""
    entry_id, song, prefer = entry
    return f"「{entry_id}」{song.title}（{_type_label(prefer)}）"


def _song_info_text(entry, result: PreviewResult) -> str:
    """合并转发第 2 条：歌曲信息（谱面真实时长 + 各类型音符/EX 分布）。"""
    _display_id, song, prefer = entry
    stats = result.stats
    head = (
        f"【歌曲信息】{song.title}（{_type_label(prefer)}）\n"
        f"难度：{result.label}\n"
        f"谱面时长：{format_chart_duration(stats.chart_ms)}"
        "（谱面时间轴，非音源时长）\n"
    )
    if result.buddy_stats is not None:
        buddy = result.buddy_stats
        return (
            head
            + f"音符分布（1P）：{format_note_distribution(stats)}\n"
            + f"音符分布（2P）：{format_note_distribution(buddy)}\n"
            + f"总音符：1P {stats.total}（EX {stats.ex_total}） / "
            + f"2P {buddy.total}（EX {buddy.ex_total}）"
        )
    return (
        head
        + f"音符分布：{format_note_distribution(stats)}\n"
        + f"总音符：{stats.total}（EX {stats.ex_total}）"
    )


def _tips_text() -> str:
    """合并转发第 3 条：纯调参提示（不展示视频参数）。"""
    return (
        "【调整提示】\n"
        "· 谱面流速：3–9.75（步长 0.25，默认 7.0），在指令后加数值，如 7.5\n"
        "· 时间范围：如 0:35-1:20、-1:20（从头）、0:35-（到结尾）\n"
        "示例：谱面预览 紫+曲名 7.5 0:35-1:20"
    )


async def _deliver(
    bot: Bot,
    event: Event,
    entry,
    result: PreviewResult,
) -> NoReturn:
    """交付期间持有缓存租约，任何成功、失败或取消路径都释放。"""
    try:
        await _deliver_leased(bot, event, entry, result)
    finally:
        if result.lease is not None:
            result.lease.release()


async def _deliver_leased(
    bot: Bot,
    event: Event,
    entry,
    result: PreviewResult,
) -> NoReturn:
    """发送视频 + 歌曲信息 + 视频信息：优先合并转发，失败/不支持降级普通消息。

    两条发送路径均以 FinishedException 终止 matcher，故标注 NoReturn。

    OneBot 先经官方 FileHost 托管为临时 URL 交给协议端自行下载，避免大视频
    进入 WebSocket/Base64 载荷；托管或明确发送失败时保留 Base64 兼容回退。
    不能直接传 ``path``：NoneBot 与 LLBot 分容器部署时，后者看不到前者的
    localstore 缓存路径，合并转发和普通发送都会报「路径不存在」。
    """
    song_text = _song_info_text(entry, result)
    tips_text = _tips_text()
    info_text = f"{song_text}\n\n{tips_text}"

    http_url = await _filehost_url(result.path) if is_ob11(bot) else None
    if http_url is not None:
        video = UniMessage.video(url=http_url, name=result.path.name)
        group_id = getattr(event, "group_id", None)
        user_id = None if group_id is not None else getattr(event, "user_id", None)
        if await try_send_forward(
            bot,
            [video, song_text, tips_text],
            group_id=group_id,
            user_id=user_id,
        ):
            raise FinishedException
        try:
            await video.send()
        except BaseActionFailed as exc:
            logger.warning(f"谱面预览 FileHost 视频发送失败（{exc!r}），降级为 Base64")
        else:
            await UniMessage.text(info_text).send()
            raise FinishedException

    await _ensure_inline_fallback_allowed(
        bot,
        result.path,
        media_name="视频",
    )
    video = UniMessage.video(
        raw=await asyncio.to_thread(result.path.read_bytes),
        mimetype="video/mp4",
        name=result.path.name,
    )
    if is_ob11(bot):
        group_id = getattr(event, "group_id", None)
        user_id = None if group_id is not None else getattr(event, "user_id", None)
        if await try_send_forward(
            bot,
            [video, song_text, tips_text],
            group_id=group_id,
            user_id=user_id,
        ):
            raise FinishedException
    await video.send()
    await UniMessage.text(info_text).send()
    raise FinishedException


async def _deliver_chu_static(
    bot: Bot,
    event: Event,
    item: ChuStaticPreview,
    *,
    notice: str | None = None,
) -> NoReturn:
    """发送中二静态图 + 歌曲信息 + 使用提示，组成与舞萌侧一致。

    OneBot 优先用官方 FileHost 临时 URL 下载原分辨率 PNG，再尝试合并转发；
    协议端不支持或明确失败时降级为 Base64 图片 + 文本消息。成功发送不再额外
    ``at_sender``，仅错误/选择提示保留 ``at_sender``。
    """
    song_text = format_chu_static_info(item)
    tips_text = chu_static_tips_text()
    info_text = f"{song_text}\n\n{tips_text}"
    if notice:
        info_text = f"{notice}\n\n{info_text}"
    http_url = await _filehost_url(item.preview.path) if is_ob11(bot) else None
    if http_url is not None:
        image = UniMessage.image(url=http_url, name=item.preview.path.name)
        group_id = getattr(event, "group_id", None)
        user_id = None if group_id is not None else getattr(event, "user_id", None)
        if await try_send_forward(
            bot,
            [image, song_text, tips_text],
            group_id=group_id,
            user_id=user_id,
        ):
            raise FinishedException
        try:
            await image.send()
        except BaseActionFailed as exc:
            logger.warning(
                f"谱面预览 FileHost 静态图发送失败（{exc!r}），降级为 Base64"
            )
        else:
            await UniMessage.text(info_text).send()
            raise FinishedException

    await _ensure_inline_fallback_allowed(
        bot,
        item.preview.path,
        media_name="图片",
    )
    image = UniMessage.image(
        raw=await asyncio.to_thread(item.preview.path.read_bytes),
        mimetype="image/png",
        name=item.preview.path.name,
    )
    if is_ob11(bot):
        group_id = getattr(event, "group_id", None)
        user_id = None if group_id is not None else getattr(event, "user_id", None)
        if await try_send_forward(
            bot,
            [image, song_text, tips_text],
            group_id=group_id,
            user_id=user_id,
        ):
            raise FinishedException
    await image.send()
    await UniMessage.text(info_text).send()
    raise FinishedException


async def _deliver_chu_video(
    bot: Bot,
    event: Event,
    item: ChuVideoPreview,
) -> NoReturn:
    """交付期间持有缓存租约，防止并发淘汰删掉正在上传/读取的视频。"""
    try:
        await _deliver_chu_video_leased(bot, event, item)
    finally:
        if item.lease is not None:
            item.lease.release()


async def _deliver_chu_video_leased(
    bot: Bot,
    event: Event,
    item: ChuVideoPreview,
) -> NoReturn:
    """发送中二视频 + 歌曲信息 + 使用提示，与舞萌视频消息同构。"""
    song_text = format_chu_video_info(item)
    tips_text = chu_video_tips_text()
    info_text = f"{song_text}\n\n{tips_text}"
    http_url = await _filehost_url(item.result.path) if is_ob11(bot) else None
    if http_url is not None:
        video = UniMessage.video(url=http_url, name=item.result.path.name)
        group_id = getattr(event, "group_id", None)
        user_id = None if group_id is not None else getattr(event, "user_id", None)
        if await try_send_forward(
            bot,
            [video, song_text, tips_text],
            group_id=group_id,
            user_id=user_id,
        ):
            raise FinishedException
        try:
            await video.send()
        except BaseActionFailed as exc:
            logger.warning(f"中二视频 FileHost 发送失败（{exc!r}），降级 Base64")
        else:
            await UniMessage.text(info_text).send()
            raise FinishedException
    await _ensure_inline_fallback_allowed(
        bot,
        item.result.path,
        media_name="视频",
    )
    video = UniMessage.video(
        raw=await asyncio.to_thread(item.result.path.read_bytes),
        mimetype="video/mp4",
        name=item.result.path.name,
    )
    if is_ob11(bot):
        group_id = getattr(event, "group_id", None)
        user_id = None if group_id is not None else getattr(event, "user_id", None)
        if await try_send_forward(
            bot,
            [video, song_text, tips_text],
            group_id=group_id,
            user_id=user_id,
        ):
            raise FinishedException
    await video.send()
    await UniMessage.text(info_text).send()
    raise FinishedException


async def _deliver_chu_static_fallback(
    bot: Bot,
    event: Event,
    text: str,
    exc: Exception,
) -> NoReturn:
    """动态视频失败时复用 CP0 静态图；静态源也没有图时保留原错误。"""
    logger.warning(f"中二动态谱面渲染失败，尝试静态图降级：{exc!r}")
    try:
        static = await prepare_chu_static_preview(text)
    except (ChuStaticNotice, ValueError, ExtError):
        raise exc
    await _deliver_chu_static(
        bot,
        event,
        static,
        notice="动态视频生成失败，本次已降级为静态谱面图。",
    )


async def _resolve_normal_entry(name: str):
    """普通谱面定位：数字 id 直查，否则别名/标题链（多命中列 id）。"""
    entry = None
    if name.isdigit():
        hit = await song_service.resolve_raw_chart(int(name))
        if hit is not None:
            song, prefer, _jp, _utage = hit
            entry = (int(name), song, prefer)
    if entry is None:
        entries = _dedupe_entries(await song_service.entries_for_name(name))
        if not entries:
            await UniMessage.text(_NOT_FOUND).finish(at_sender=True)
        if len(entries) > 1:
            lines = "找到多首匹配曲目，请用 id 指定：\n" + "\n".join(
                _entry_label(entry) for entry in entries[:10]
            )
            await UniMessage.text(lines).finish(at_sender=True)
        entry = entries[0]
    return entry


def _utage_diffs(song) -> list:
    """曲目的宴谱难度列表（不 import maimai_py：按 duck typing 取字段）。"""
    try:
        diffs = song.get_difficulties(SongType.UTAGE)
    except (AttributeError, ValueError):
        return []
    return [d for d in diffs if getattr(d, "diff_id", None) is not None]


async def _resolve_utage_entry(name: str):
    """宴谱定位：6 位 diff_id 直查；否则找宿主曲再选宴谱（多张列 diff_id）。

    数字未命中 id 空间时回退名称链（与 :func:`_resolve_normal_entry` 同款
    双轨，2026-11-30 定案）：纯数字曲名也可达。全链路找不到 →「未找到」；
    找到曲但无宴谱 → 统一的「该曲目没有宴谱」。
    """
    if name.isdigit():
        hit = await song_service.resolve_raw_chart(int(name))
        if hit is not None:
            song, _prefer, _jp, utage_diff = hit
            if utage_diff is not None:
                return (int(name), song, None)
            uts = _utage_diffs(song)
            if len(uts) == 1:
                return (uts[0].diff_id, song, None)
            if len(uts) > 1:
                await _list_utage(uts, song)
            # 数字命中但该曲无宴谱：直接统一文案（不再当曲名找——数字
            # 在宴模式下语义就是 id）
            await UniMessage.text(_NO_UTAGE_TEXT).finish(at_sender=True)

    entries = _dedupe_entries(await song_service.entries_for_name(name))
    if not entries:
        await UniMessage.text(_NOT_FOUND).finish(at_sender=True)
    ut_entries = [entry for entry in entries if entry[2] is None]
    if len(ut_entries) == 1:
        return ut_entries[0]
    if len(ut_entries) > 1:
        lines = "找到多张宴谱，请用 6 位 diff_id 指定：\n" + "\n".join(
            _entry_label(entry) for entry in ut_entries[:10]
        )
        await UniMessage.text(lines).finish(at_sender=True)
    songs = {entry[1].id: entry[1] for entry in entries}
    if len(songs) == 1:
        song = next(iter(songs.values()))
        uts = _utage_diffs(song)
        if len(uts) == 1:
            return (uts[0].diff_id, song, None)
        if len(uts) > 1:
            await _list_utage(uts, song)
    await UniMessage.text(_NO_UTAGE_TEXT).finish(at_sender=True)


async def _list_utage(uts, song) -> None:
    lines = "找到多张宴谱，请用 6 位 diff_id 指定：\n" + "\n".join(
        f"「{d.diff_id}」{song.title}（宴·{getattr(d, 'kanji', '')}）" for d in uts[:10]
    )
    await UniMessage.text(lines).finish(at_sender=True)


@chart_preview.handle()
@handle_errors(
    except_with_message=(
        ValueError,
        ExtError,
        ChartVideoEncodingError,
        ChartVideoResourceError,
        ChartVideoEnvironmentError,
        ChartVideoUnsupportedError,
        ChuVideoRenderTimeout,
    )
)
async def _(
    bot: Bot,
    event: Event,
    session: Session = UniSession(),
    args=CommandArg(),
):
    if not plugin_config.awmc_chart_preview_enabled:
        await UniMessage.text(" 谱面预览功能未开启").finish(at_sender=True)
    text = args.extract_plain_text().strip()
    if await session_game(session) == GAME_CHUNITHM:
        if not text:
            await UniMessage.text(CHU_STATIC_USAGE).finish(at_sender=True)
        try:
            target = await resolve_chu_video_target(text, bot_self_id=bot.self_id)
            if target.cached is None:
                await UniMessage.text(" 中二动态谱面渲染中；完成后自动发送。").send(
                    at_sender=True
                )
            item = await render_chu_video_target(target)
        except (
            ChartVideoEncodingError,
            ChartVideoResourceError,
            ChartVideoEnvironmentError,
            ChartVideoUnsupportedError,
            ChuVideoRenderTimeout,
        ) as exc:
            await _deliver_chu_static_fallback(bot, event, text, exc)
        except ChuStaticNotice as notice:
            await UniMessage.text(notice.text).finish(at_sender=True)
        try:
            await _deliver_chu_video(bot, event, item)
        finally:
            if item.lease is not None:
                item.lease.release()
        return

    if not text:
        await UniMessage.text(_USAGE).finish(at_sender=True)
    level, is_utage, name, speed, range_token = _parse_args(text)
    # 缺色 → 紫（MASTER，2026-11-29 定案与分数线/linfo 同规）；宴谱查询
    # 本就无色，同落 index 3（宴条目按 diff_id 定位，index 不参与选谱）
    index = 3 if level is None else int(level.value)

    if is_utage:
        entry = await _resolve_utage_entry(name)
    else:
        entry = await _resolve_normal_entry(name)

    # 难度存在性是纯本地校验：提示之前快速回错（最常见的手滑不产生
    # 「提示 → 立刻报错」噪音）
    prefer = entry[2]
    if (
        prefer is not None
        and entry[1].get_difficulty(prefer, LevelIndex(index)) is None
    ):
        await UniMessage.text(f" 该曲目没有 {_INDEX_NAMES[index]} 难度").finish(
            at_sender=True
        )

    # 提示先于一切网络抓取（2026-12-06 用户口径：兜底源下载也算渲染必要
    # 前置过程，SimaiHub 单次可达 6.5MB / moant 音频 4.3MB，不让用户白等）；
    # 缓存已命中的快路径不提示直接发送。「素材站没有谱面」类失败在提示
    # 之后回错（代价 = 极罕见的多源全缺时多一条提示，收益 = 下载期有反馈）
    need_render = cached_path(entry, index, range_token, speed) is None
    if need_render:
        hint = (
            " 片段渲染中：约需 20–60 秒，完成后自动发送。"
            if range_token
            else " 谱面预览渲染中：约需 30–90 秒，完成后自动发送。"
        )
        await UniMessage.text(hint).send(at_sender=True)
    prepared = await prepare_preview(entry, index, range_token, speed)
    if isinstance(prepared, PreviewResult):
        try:
            await _deliver(bot, event, entry, prepared)
        finally:
            if prepared.lease is not None:
                prepared.lease.release()
        return
    result = await render_prepared(prepared)
    try:
        await _deliver(bot, event, entry, result)
    finally:
        if result.lease is not None:
            result.lease.release()


# ---------------------------------------------------------------- 帮助声明

_MULTI_GAMES = frozenset({GAME_MAIMAI, GAME_CHUNITHM})
"""共享入口按当前游戏视图分派（D5）；不再注册中二独立指令。"""

help_registry.declare(
    plugin="awmc.chart_preview",
    title="谱面预览",
    category="query",
    description="按当前游戏输出舞萌动态谱面预览视频或中二静态谱面图",
    commands=[
        CommandSpec(
            games=_MULTI_GAMES,
            matcher=chart_preview,
            name="谱面预览",
            brief="按当前游戏视图分派：舞萌/中二动态谱面视频",
            detail=(
                "格式：谱面预览 <难度色>+<歌名/别名/id>\n"
                "按当前游戏视图自动切换：舞萌与中二均输出动态谱面视频。\n"
                "舞萌难度色：绿/黄/红/紫/白（宴谱用 宴+<id>），缺省紫=MASTER；"
                "可选 [谱面流速] [时间范围]。\n"
                "谱面流速：3–9.75、步长 0.25，默认 7.0；非法值回退默认。\n"
                "时间范围：0:35-1:20 / -1:20 / 0:35-（- 前后可省略一侧），"
                "自动按小节对齐；片段会带 2 小节前置（音乐渐入、打击音效从内容"
                "起点开始）。\n"
                "宴谱用 宴+<6 位 diff_id>（也可 宴+宿主曲名/id 自动定位）。"
                "buddy 宴谱输出 1200×600：左侧 1P、右侧 2P，歌曲信息分别给 "
                "1P/2P 物量。\n"
                "国服先行曲等暂无谱面数据的曲目无法预览。\n"
                "中二难度色：绿/黄/红/紫/黑/WE（缺省紫=MASTER），输出关闭"
                "谱面背景与游玩模式的 720p 动态视频。\n"
                "同曲有多张 WORLD'S END 时，按返回列表使用"
                "「谱面预览 WE+<we_id>」指定。\n"
                "结果均为合并转发（视频 + 歌曲信息 + 使用提示）；协议端不支持"
                "时自动降级为普通消息。"
            ),
        ),
    ],
)
