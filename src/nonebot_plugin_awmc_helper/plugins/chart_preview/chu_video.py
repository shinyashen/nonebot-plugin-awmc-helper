"""中二动态谱面视频的插件编排。"""

from __future__ import annotations

import os
import json
import signal
import asyncio
import hashlib
import weakref
import tempfile
import multiprocessing
import concurrent.futures
from io import BytesIO
from typing import Any, cast
from pathlib import Path
from dataclasses import field, replace, dataclass
from collections.abc import Callable, Awaitable
from concurrent.futures.process import BrokenProcessPool

from pebble import ProcessPool, ProcessExpired
from nonebot import logger

from awmc_chu_worker import (
    RenderJob,
    RevisionJob,
    run_job,
    render_job,
    revision_job,
)

from .preview import (
    CacheLease,
    cache_dir,
    sweep_cache,
    atomic_write_text,
    cache_lease_count,
    acquire_cache_lease,
    discard_cache_files,
    publish_cache_bundle,
)
from ...config import NICKNAME, plugin_config
from .chu_static import (
    CHU_STATIC_USAGE,
    _we_label,
    _select_we_chart,
    _select_normal_chart,
)
from ...core.games.chunithm.enums import ChuDifficulty
from ...core.games.chunithm.fusion import ChuSongData, ChuChartData
from ...core.render.chunithm_chart_video import (
    ChartVideoResult,
    ChartVideoOptions,
    ChartVideoEnvironmentError,
)
from ...core.games.chunithm.chart_preview import parse_static_chart_query
from ...core.render.chunithm_chart_video.resources import ChartVideoResourceError
from ...core.render.chunithm_chart_video.hud_identity import AUTOPLAY_PLAYER_NAME

_CACHE_PREFIX = "chunithm"
_RENDER_LOCKS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop,
    asyncio.Lock,
] = weakref.WeakKeyDictionary()
_REVISION_SEMAPHORES: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop,
    asyncio.Semaphore,
] = weakref.WeakKeyDictionary()


class ChuVideoRenderTimeout(RuntimeError):
    """中二视频在排队或渲染阶段超过应用层时限。"""


@dataclass(frozen=True, slots=True)
class ChuVideoPreview:
    """动态视频完成态。"""

    row: ChuSongData
    chart: ChuChartData
    difficulty: ChuDifficulty
    result: ChartVideoResult
    lease: CacheLease | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True, slots=True)
class ChuVideoTarget:
    """已完成选谱和缓存定位、尚可直接渲染或命中的任务。"""

    row: ChuSongData
    chart: ChuChartData
    difficulty: ChuDifficulty
    path: Path
    cached: ChartVideoResult | None
    lease: CacheLease | None = field(default=None, compare=False, repr=False)
    deadline: float | None = field(default=None, compare=False, repr=False)
    hud_player_name: str = ""
    hud_avatar_png: bytes | None = field(default=None, compare=False, repr=False)
    hud_identity_revision: str = ""
    cache_invalidated: bool = field(default=False, compare=False, repr=False)


def _renderer_revision() -> str:
    """新渲染器源码内容指纹；开发期改一帧逻辑即自动失效旧视频。"""
    digest = hashlib.sha256()
    digest.update(Path(__file__).read_bytes())
    core = Path(__file__).resolve().parents[2] / "core" / "render"
    chart_domain = (
        Path(__file__).resolve().parents[2]
        / "core"
        / "games"
        / "chunithm"
        / "chart_preview"
    )
    for directory in (core / "chunithm_chart_video", chart_domain):
        for path in sorted(directory.rglob("*.py")):
            digest.update(path.name.encode())
            digest.update(path.read_bytes())
    worker_domain = Path(__file__).resolve().parents[3] / "awmc_chu_worker"
    for path in sorted(worker_domain.rglob("*.py")):
        digest.update(path.relative_to(worker_domain).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def _video_path(
    row: ChuSongData,
    chart: ChuChartData,
    difficulty: ChuDifficulty,
    *,
    fps: int,
    limit_seconds: float | None,
    hud_identity_revision: str = "",
) -> Path:
    we = f"_we{chart.we_id}" if chart.is_we else ""
    content = hashlib.sha256(
        json.dumps(
            {
                "row": {
                    "id": row.id,
                    "title": row.title,
                    "artist": row.artist,
                    "version_cn": row.version_cn,
                    "version_jp": row.version_jp,
                },
                "chart": {
                    "difficulty": chart.difficulty.value,
                    "we_id": chart.we_id if chart.is_we else 0,
                    "we_kanji": chart.we_kanji,
                    "level": chart.level,
                    "level_value": chart.level_value,
                    "note_designer": chart.note_designer,
                    "version_cn": chart.version_cn,
                    "release_date_cn": chart.release_date_cn,
                    "star": chart.star,
                    "origin_id": chart.origin_id,
                    "notes": (
                        chart.notes.model_dump(mode="json")
                        if chart.notes is not None
                        else None
                    ),
                },
                "output": {
                    "width": 1280,
                    "height": 720,
                    "fps": fps,
                    "limit_seconds": limit_seconds,
                },
                "hud_identity": hud_identity_revision,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()[:8]
    return cache_dir() / (
        f"{_CACHE_PREFIX}_{row.id}_{chart.difficulty.value}"
        f"{we}_c{content}_r{_renderer_revision()}_720p{fps}.mp4"
    )


def _stats_path(video: Path) -> Path:
    return video.with_suffix(".json")


def _cached_result(
    path: Path,
    *,
    object_count: int,
    judgment_count: int,
) -> ChartVideoResult | None:
    sidecar = _stats_path(path)
    if not path.exists() or not sidecar.exists():
        return None
    try:
        raw = json.loads(sidecar.read_text(encoding="utf-8"))
        return ChartVideoResult(
            path=path,
            duration_seconds=float(raw["duration_seconds"]),
            frames=int(raw["frames"]),
            fingerprint=str(raw["fingerprint"]),
            object_count=int(raw.get("object_count", object_count)),
            judgment_count=int(raw.get("judgment_count", judgment_count)),
            source_revision=str(raw.get("source_revision", "")),
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return None


def _write_sidecar(result: ChartVideoResult, chart: ChuChartData) -> None:
    atomic_write_text(
        _stats_path(result.path),
        json.dumps(
            {
                "duration_seconds": result.duration_seconds,
                "frames": result.frames,
                "fingerprint": result.fingerprint,
                "object_count": result.object_count,
                "judgment_count": result.judgment_count,
                "source_revision": result.source_revision,
                "difficulty": chart.difficulty.value,
                "we_id": chart.we_id if chart.is_we else None,
                "note_designer": chart.note_designer,
            },
            ensure_ascii=False,
        ),
    )


def _cache_result_for_revision(
    path: Path,
    result: ChartVideoResult | None,
    current_revision: str | None,
    *,
    allow_offline: bool = False,
) -> ChartVideoResult | None:
    """按远端复核结果决定是否保留缓存。

    瞬态复核失败时，只有完整 sidecar 且带非空 revision 的旧缓存才可离线复用；
    明确 404/410 表示输入已不存在，不得继续返回旧视频。
    """
    if result is None:
        return None
    if (
        result.source_revision
        and current_revision is not None
        and (result.source_revision == current_revision)
    ):
        return result
    if result.source_revision and current_revision is None and allow_offline:
        return result
    # 调用方通常正持有租约；此处最多只清理没有并发读者的残留。
    discard_cache_files(path, _stats_path(path))
    return None


def _chart_resource_id(row: ChuSongData, chart: ChuChartData) -> int:
    """返回谱面文件、谱面缓存校验使用的 CHUNITHM 资源号。

    WE 条目在规范表里挂在宿主行下；``row.id`` 是宿主曲，真正的谱面文件由
    ``chart/{we_id}.txt`` 提供，只有音频/曲绘改经该文件头的 ``we_origin``。
    """
    return chart.we_id if chart.is_we else row.id


def _configured_video_params() -> tuple[int, float | None]:
    fps = 60 if plugin_config.awmc_chunithm_chart_preview_fps == 60 else 30
    limit = plugin_config.awmc_chart_preview_limit_seconds
    return fps, float(limit) if limit > 0 else None


def _configured_hud_player_name() -> str:
    return NICKNAME.strip() or AUTOPLAY_PLAYER_NAME


def _hud_identity_font_path() -> Path:
    return (
        Path(plugin_config.awmc_static_path) / "chu" / "font" / "FOT-RodinNTLGPro-B.otf"
    )


async def _bot_avatar_png(bot_self_id: str | int | None) -> bytes | None:
    """下载当前 bot 的 QQ 头像；任何缺失均返回 None，渲染层保留原头像。"""
    if bot_self_id is None or not str(bot_self_id).strip().isdigit():
        return None
    from ...core.render.chu.assets import fetch_qq_avatar

    avatar = await fetch_qq_avatar(int(str(bot_self_id).strip()))
    if avatar is None:
        return None
    try:
        output = BytesIO()
        avatar.save(output, format="PNG")
        return output.getvalue()
    except OSError:
        return None


def _hud_identity_revision(player_name: str, avatar_png: bytes | None) -> str:
    digest = hashlib.sha256()
    digest.update(player_name.encode())
    digest.update(b"\0")
    digest.update(
        hashlib.sha256(avatar_png).digest()
        if avatar_png is not None
        else b"avatar=fallback"
    )
    font_path = _hud_identity_font_path()
    digest.update(
        hashlib.sha256(font_path.read_bytes()).digest()
        if font_path.is_file()
        else b"font=missing"
    )
    return digest.hexdigest()[:12]


def _render_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _RENDER_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _RENDER_LOCKS[loop] = lock
    return lock


def _render_timeout_seconds() -> float | None:
    timeout = plugin_config.awmc_chunithm_chart_preview_timeout_seconds
    return float(timeout) if timeout > 0 else None


def _remaining_deadline(deadline: float | None, operation: str) -> float | None:
    """把统一 deadline 换算成当前阶段剩余预算。"""
    if deadline is None:
        return None
    remaining = deadline - asyncio.get_running_loop().time()
    if remaining <= 0:
        raise ChuVideoRenderTimeout(f"中二{operation}超时，已停止本次任务。")
    return remaining


async def _await_before_deadline(
    factory: Callable[[], Awaitable[Any]],
    *,
    deadline: float | None,
    operation: str,
) -> Any:
    """以同一个绝对 deadline 约束前置异步步骤。"""
    remaining = _remaining_deadline(deadline, operation)
    if remaining is None:
        return await factory()
    try:
        return await asyncio.wait_for(factory(), timeout=remaining)
    except asyncio.TimeoutError as exc:
        raise ChuVideoRenderTimeout(f"中二{operation}超时，已停止本次任务。") from exc


def _kill_job_process_group(marker: Path) -> None:
    """Pebble 只杀 Python worker；这里补杀其独立进程组中的 ffmpeg。"""
    if os.name != "posix":
        return
    try:
        raw = json.loads(marker.read_text(encoding="utf-8"))
        pid = int(raw["pid"])
        pgid = int(raw["pgid"])
        isolated = bool(raw["isolated"])
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        return
    if not isolated or pgid != pid:
        return
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError as exc:
        logger.warning(f"无法清理中二渲染进程组 {pgid}：{exc!r}")


def _stop_process_pool(pool: ProcessPool) -> None:
    try:
        pool.stop()
    except BaseException as exc:
        logger.warning(f"停止 Pebble 渲染进程池失败：{exc!r}")
    try:
        pool.join(timeout=10.0)
    except TimeoutError:
        logger.warning("Pebble 渲染进程池未在 10 秒内完全退出")
    except BaseException as exc:
        logger.warning(f"等待 Pebble 渲染进程池退出失败：{exc!r}")


async def _finish_cleanup(cleanup_task: asyncio.Task[None]) -> None:
    """清理期间即使再次收到取消，也先等独立线程完成 stop/join。"""
    cancelled = False
    while not cleanup_task.done():
        try:
            await asyncio.shield(cleanup_task)
        except asyncio.CancelledError:
            cancelled = True
    if cancelled:
        raise asyncio.CancelledError
    cleanup_task.result()


async def _run_pebble_job(function, args: tuple[object, ...], *, timeout, operation):
    """用一任务一 worker 的 Pebble 池执行可 pickle 任务并回收进程组。"""
    with tempfile.TemporaryDirectory(prefix="awmc-chu-worker-") as workspace:
        marker = Path(workspace) / "process.json"
        context = multiprocessing.get_context("spawn")
        # typeshed 的 PipeConnection 与 Pebble 声明的 multiprocessing 协议不兼容。
        pool = ProcessPool(
            max_workers=1,
            max_tasks=1,
            context=cast(Any, context),
        )
        future = None
        try:
            future = pool.schedule(
                run_job,
                args=(str(marker), function, *args),
                timeout=timeout,
            )
            return await asyncio.wrap_future(future)
        except asyncio.CancelledError:
            if future is not None:
                future.cancel()
            raise
        # Python 3.10 中 asyncio 与 concurrent.futures 的 TimeoutError 尚未统一；
        # wrap_future 会抛 asyncio.TimeoutError，两个版本都要归一为任务超时。
        except (concurrent.futures.TimeoutError, asyncio.TimeoutError) as exc:
            raise ChuVideoRenderTimeout(
                f"中二{operation}超时，已停止本次任务。"
            ) from exc
        except (ProcessExpired, BrokenProcessPool) as exc:
            raise ChartVideoEnvironmentError(
                f"中二{operation} worker 异常退出：{exc}"
            ) from exc
        finally:
            _kill_job_process_group(marker)
            cleanup = asyncio.create_task(asyncio.to_thread(_stop_process_pool, pool))
            await _finish_cleanup(cleanup)


async def _run_render_worker(
    job: RenderJob,
    *,
    timeout: float | None,
) -> ChartVideoResult:
    """由 Pebble 在无 NoneBot 初始化的 worker 中渲染整曲。"""
    result = await _run_pebble_job(
        render_job,
        (job,),
        timeout=timeout,
        operation="视频渲染",
    )
    if not isinstance(result, ChartVideoResult):
        raise RuntimeError("中二视频渲染 worker 返回类型错误")
    return result


async def _run_revision_worker(
    music_id: int,
    difficulty: int,
    *,
    timeout: float | None,
) -> str:
    """把缓存命中的远端复核也隔离到进程，并限制同时复核数。"""
    loop = asyncio.get_running_loop()
    semaphore = _REVISION_SEMAPHORES.get(loop)
    if semaphore is None:
        semaphore = asyncio.Semaphore(2)
        _REVISION_SEMAPHORES[loop] = semaphore
    started = loop.time()
    if timeout is None:
        await semaphore.acquire()
    else:
        try:
            await asyncio.wait_for(semaphore.acquire(), timeout)
        except asyncio.TimeoutError as exc:
            raise ChuVideoRenderTimeout("中二资源版本复核排队超时") from exc
    try:
        remaining = (
            None if timeout is None else max(0.0, timeout - (loop.time() - started))
        )
        revision = await _run_pebble_job(
            revision_job,
            (
                RevisionJob(
                    music_id=music_id,
                    difficulty=difficulty,
                    cache_dir=str(cache_dir() / "chunithm-engine"),
                ),
            ),
            timeout=remaining,
            operation="资源版本复核",
        )
    finally:
        semaphore.release()
    if not isinstance(revision, str):
        raise RuntimeError("中二资源版本复核 worker 返回类型错误")
    return revision


async def resolve_chu_video_target(
    text: str,
    *,
    bot_self_id: str | int | None = None,
) -> ChuVideoTarget:
    """解析难度/曲目、计算缓存键并查询命中。"""
    loop = asyncio.get_running_loop()
    started = loop.time()
    timeout = _render_timeout_seconds()
    deadline = None if timeout is None else started + timeout
    difficulty, name = parse_static_chart_query(text)
    row, chart = await _await_before_deadline(
        lambda: (
            _select_we_chart(name, require_static=False)
            if difficulty == ChuDifficulty.WORLDS_END
            else _select_normal_chart(name, difficulty, require_static=False)
        ),
        deadline=deadline,
        operation="选曲",
    )
    fps, limit = _configured_video_params()
    player_name = _configured_hud_player_name()
    avatar_png = await _await_before_deadline(
        lambda: _bot_avatar_png(bot_self_id),
        deadline=deadline,
        operation="头像抓取",
    )
    identity_revision = _hud_identity_revision(player_name, avatar_png)
    out = _video_path(
        row,
        chart,
        difficulty,
        fps=fps,
        limit_seconds=limit,
        hud_identity_revision=identity_revision,
    )
    lease: CacheLease | None = None
    result: ChartVideoResult | None = None
    cache_invalidated = False
    try:
        if out.exists():
            lease = acquire_cache_lease(out)
            result = _cached_result(
                out,
                object_count=chart.notes.total if chart.notes else 0,
                judgment_count=0,
            )
            if result is None:
                lease.release()
                lease = None
                discard_cache_files(out, _stats_path(out))
        if result is not None:
            allow_offline = False
            try:
                current_revision = await _run_revision_worker(
                    _chart_resource_id(row, chart),
                    difficulty.value,
                    timeout=_remaining_deadline(deadline, "资源版本复核"),
                )
            except ChuVideoRenderTimeout as exc:
                # 排队/渲染预算耗尽不等于资源失效；已完整校验的旧视频可离线复用，
                # 但后续渲染仍受同一 deadline 限制。
                current_revision = None
                allow_offline = True
                logger.warning(f"中二谱面视频缓存版本复核超时：{exc}")
            except ChartVideoResourceError as exc:
                # 明确 404/410 表示谱面或必需资源已不存在，旧缓存必须失效；
                # 5xx、超时和空响应属于瞬态故障，可保留已校验的离线缓存。
                gone = exc.status_code in {404, 410}
                current_revision = None
                allow_offline = not gone
                logger.warning(f"中二谱面视频缓存版本复核失败：{exc}")
            result = _cache_result_for_revision(
                out,
                result,
                current_revision,
                allow_offline=allow_offline,
            )
            if result is None:
                cache_invalidated = True
                if lease is not None:
                    lease.release()
                lease = None
                discard_cache_files(out, _stats_path(out))
    except BaseException:
        if lease is not None:
            lease.release()
        raise
    return ChuVideoTarget(
        row=row,
        chart=chart,
        difficulty=difficulty,
        path=out,
        cached=result,
        lease=lease,
        deadline=deadline,
        hud_player_name=player_name,
        hud_avatar_png=avatar_png,
        hud_identity_revision=identity_revision,
        cache_invalidated=cache_invalidated,
    )


async def render_chu_video_target(target: ChuVideoTarget) -> ChuVideoPreview:
    """缓存未命中时在隔离进程渲染 720p 视频。"""
    result = target.cached
    if result is not None:
        return ChuVideoPreview(
            row=target.row,
            chart=target.chart,
            difficulty=target.difficulty,
            result=result,
            lease=target.lease,
        )
    fps, limit = _configured_video_params()
    options = ChartVideoOptions(
        width=1280,
        height=720,
        fps=fps,
        limit_seconds=limit,
        hud_player_name=target.hud_player_name,
        hud_avatar_png=target.hud_avatar_png,
    )
    font = Path(plugin_config.awmc_static_path) / "font" / "Torus SemiBold.otf"
    hud_font = _hud_identity_font_path()
    loop = asyncio.get_running_loop()
    started = loop.time()
    deadline = target.deadline
    if deadline is None:
        timeout = _render_timeout_seconds()
        if timeout is not None:
            deadline = started + timeout
    remaining_total = None if deadline is None else max(0.0, deadline - loop.time())
    lock = _render_lock()
    try:
        if remaining_total is None:
            await lock.acquire()
        else:
            await asyncio.wait_for(lock.acquire(), remaining_total)
    except asyncio.TimeoutError as exc:
        raise ChuVideoRenderTimeout("中二视频渲染排队超时，请稍后重试。") from exc
    lease: CacheLease | None = None
    staged_video: Path | None = None
    staged_sidecar: Path | None = None
    staged_video_lease: CacheLease | None = None
    staged_sidecar_lease: CacheLease | None = None
    try:
        # 排队期间另一个同键请求可能已经完成；持锁后复查可避免重复重渲。
        if not target.cache_invalidated and target.path.exists():
            lease = acquire_cache_lease(target.path)
            existing = _cached_result(
                target.path,
                object_count=target.chart.notes.total if target.chart.notes else 0,
                judgment_count=0,
            )
            if existing is not None:
                return ChuVideoPreview(
                    row=target.row,
                    chart=target.chart,
                    difficulty=target.difficulty,
                    result=existing,
                    lease=lease,
                )
            lease.release()
            lease = None
        remaining = None if deadline is None else max(0.0, deadline - loop.time())
        staging_dir = cache_dir() / ".staging"
        staging_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=staging_dir,
            prefix=".render-",
            suffix=".mp4",
            delete=False,
        ) as staged:
            staged_video = Path(staged.name)
        staged_sidecar = _stats_path(staged_video)
        staged_video_lease = acquire_cache_lease(staged_video)
        staged_sidecar_lease = acquire_cache_lease(staged_sidecar)
        lease = acquire_cache_lease(target.path)
        try:
            result = await _run_render_worker(
                RenderJob(
                    music_id=_chart_resource_id(target.row, target.chart),
                    difficulty=target.chart.difficulty.value,
                    cache_dir=str(cache_dir() / "chunithm-engine"),
                    out_path=str(staged_video),
                    width=options.width,
                    height=options.height,
                    fps=options.fps,
                    music_gain=options.music_gain,
                    sfx_gain=options.sfx_gain,
                    crf=options.crf,
                    preset=options.preset,
                    limit_seconds=options.limit_seconds,
                    font_path=str(font),
                    hud_player_name=options.hud_player_name,
                    hud_avatar_png=options.hud_avatar_png,
                    hud_font_path=str(hud_font),
                    ffmpeg=plugin_config.awmc_chart_preview_ffmpeg,
                    show_stage_background=options.show_stage_background,
                    stage_texture_tier=options.stage_texture_tier,
                    stage_uploader_factory="default",
                ),
                timeout=remaining,
            )
            staged_result = replace(result, path=staged_video)
            _write_sidecar(staged_result, target.chart)
            while cache_lease_count(target.path) > 1:
                if deadline is not None and loop.time() >= deadline:
                    raise ChuVideoRenderTimeout(
                        "中二视频渲染超时，等待旧缓存读者释放失败"
                    )
                delay = 0.05
                if deadline is not None:
                    delay = min(delay, max(0.0, deadline - loop.time()))
                await asyncio.sleep(delay)
            if not publish_cache_bundle(
                staged_video,
                staged_sidecar,
                target.path,
                _stats_path(target.path),
                owner=lease,
            ):
                raise RuntimeError("中二视频缓存发布时租约状态发生变化")
            result = replace(result, path=target.path)
            sweep_cache(
                plugin_config.awmc_chart_preview_cache_mb,
                protect=result.path,
            )
        except BaseException:
            if lease is not None:
                lease.release()
                lease = None
            raise
    finally:
        if staged_video is not None:
            staged_video.unlink(missing_ok=True)
        if staged_sidecar is not None:
            staged_sidecar.unlink(missing_ok=True)
        if staged_video_lease is not None:
            staged_video_lease.release()
        if staged_sidecar_lease is not None:
            staged_sidecar_lease.release()
        lock.release()
    logger.info(
        "中二谱面视频完成："
        f"{target.row.title} {target.chart.difficulty.name} "
        f"{result.frames} 帧 / {result.duration_seconds:.2f}s"
    )
    return ChuVideoPreview(
        row=target.row,
        chart=target.chart,
        difficulty=target.difficulty,
        result=result,
        lease=lease,
    )


async def prepare_chu_video(
    text: str,
    *,
    bot_self_id: str | int | None = None,
) -> ChuVideoPreview:
    """选谱、缓存查询与渲染的组合入口。"""
    return await render_chu_video_target(
        await resolve_chu_video_target(text, bot_self_id=bot_self_id)
    )


def format_chu_video_info(item: ChuVideoPreview) -> str:
    """合并转发第二条：歌曲、难度、谱师和物量。"""
    chart = item.chart
    difficulty = chart.difficulty.name
    if chart.is_we:
        difficulty = f"WORLD'S END {_we_label(chart)}"
    elif chart.level.strip():
        difficulty = f"{difficulty} {chart.level.strip()}"
    lines = [
        f"【歌曲信息】{item.row.title}",
        f"难度：{difficulty}",
    ]
    if chart.note_designer:
        lines.append(f"谱师：{chart.note_designer}")
    notes = chart.notes
    if notes is not None:
        lines.extend(
            (
                "音符分布："
                f"TAP {notes.tap} · HOLD {notes.hold} · SLIDE {notes.slide} · "
                f"AIR {notes.air} · FLICK {notes.flick}",
                f"总音符：{notes.total}",
            )
        )
    lines.append(
        f"视频：{item.result.duration_seconds:.1f}s / "
        f"{item.result.frames} 帧 / 自动判定 {item.result.judgment_count}"
    )
    return "\n".join(lines)


def chu_video_tips_text() -> str:
    return (
        "【使用提示】\n"
        "· 当前关闭谱面背景与游玩模式，只保留 Field、HUD、自动播放判定与音效\n"
        "· 切换难度：绿/黄/红/紫/黑/WE，缺省紫=MASTER\n"
        "· 同曲多张 WE 用「谱面预览 WE+<we_id>」指定\n"
        f"· {CHU_STATIC_USAGE.splitlines()[0]}"
    )


__all__ = [
    "ChuVideoPreview",
    "ChuVideoTarget",
    "chu_video_tips_text",
    "format_chu_video_info",
    "prepare_chu_video",
    "render_chu_video_target",
    "resolve_chu_video_target",
]
