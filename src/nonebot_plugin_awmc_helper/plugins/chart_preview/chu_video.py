"""中二动态谱面视频的插件编排。"""

from __future__ import annotations

import os
import sys
import json
import signal
import asyncio
import hashlib
import weakref
import tempfile
from pathlib import Path
from dataclasses import field, replace, dataclass

from nonebot import logger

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
from ...config import plugin_config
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
    ChartVideoUnsupportedError,
)
from ...core.games.chunithm.chart_preview import parse_static_chart_query
from ...core.render.chunithm_chart_video.encoder import ChartVideoEncodingError
from ...core.render.chunithm_chart_video.resources import ChartVideoResourceError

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
    return digest.hexdigest()[:12]


def _video_path(
    row: ChuSongData,
    chart: ChuChartData,
    difficulty: ChuDifficulty,
    *,
    fps: int,
    limit_seconds: float | None,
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
) -> ChartVideoResult | None:
    """丢弃缺少 revision 或与当前远端输入不一致的缓存。"""
    if result is None:
        return None
    if result.source_revision and (
        current_revision is None or result.source_revision == current_revision
    ):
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


def _render_worker_command() -> list[str]:
    """返回隔离子进程命令；测试可替换为阻塞桩验证硬超时。"""
    worker = Path(__file__).resolve().parents[2] / "_chu_render_worker.py"
    return [sys.executable, "-B", str(worker)]


async def _terminate_render_process(
    process: asyncio.subprocess.Process,
) -> None:
    """杀掉 worker 整个进程组，连同其中仍存活的 ffmpeg 子进程。"""
    if process.returncode is None:
        if os.name == "posix":
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            process.kill()
    try:
        await process.wait()
    except ProcessLookupError:
        pass


async def _run_worker_message(
    job: dict[str, object],
    *,
    timeout: float | None,
    operation: str,
) -> dict[str, object]:
    """在独立进程执行任务；超时/取消时 SIGKILL 整个进程组后立即返回。"""
    payload = json.dumps(job, ensure_ascii=False).encode()
    with tempfile.TemporaryDirectory(prefix="awmc-chu-job-") as workspace:
        environment = os.environ.copy()
        environment.update(
            {
                "TMPDIR": workspace,
                "TEMP": workspace,
                "TMP": workspace,
            }
        )
        process = await asyncio.create_subprocess_exec(
            *_render_worker_command(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=environment,
            start_new_session=os.name == "posix",
        )
        try:
            communicate = process.communicate(payload)
            stdout, stderr = (
                await communicate
                if timeout is None
                else await asyncio.wait_for(communicate, max(0.0, timeout))
            )
        except asyncio.TimeoutError as exc:
            await _terminate_render_process(process)
            raise ChuVideoRenderTimeout(
                f"中二{operation}超时，已停止本次任务。"
            ) from exc
        except asyncio.CancelledError:
            await _terminate_render_process(process)
            raise
        except BaseException:
            await _terminate_render_process(process)
            raise
    if process.returncode != 0:
        detail = stderr.decode("utf-8", errors="replace").strip()[-2000:]
        raise RuntimeError(
            f"中二{operation}子进程异常退出：{detail or process.returncode}"
        )
    try:
        message = json.loads(stdout)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("中二视频渲染子进程没有返回合法结果") from exc
    if not isinstance(message, dict):
        raise RuntimeError("中二视频渲染子进程返回格式错误")
    if not message.get("ok"):
        error_type = str(message.get("error_type") or "RuntimeError")
        detail = str(message.get("message") or "")
        if error_type == ChartVideoEncodingError.__name__:
            raise ChartVideoEncodingError(detail)
        if error_type == ChartVideoResourceError.__name__:
            status = message.get("status_code")
            raise ChartVideoResourceError(
                detail,
                status_code=status if type(status) is int else None,
            )
        if error_type == ChartVideoEnvironmentError.__name__:
            raise ChartVideoEnvironmentError(detail)
        if error_type in {
            ChartVideoUnsupportedError.__name__,
            "UnsupportedEffectProgram",
        }:
            raise ChartVideoUnsupportedError(detail)
        if error_type == "ValueError":
            raise ValueError(detail)
        raise RuntimeError(f"{error_type}: {detail}")
    raw_result = message.get("result")
    if not isinstance(raw_result, dict):
        raise RuntimeError(f"中二{operation}子进程缺少 result")
    return raw_result


async def _run_render_worker(
    job: dict[str, object],
    *,
    timeout: float | None,
) -> ChartVideoResult:
    """在隔离子进程渲染整曲，并把返回字段还原为强类型结果。"""
    raw_result = await _run_worker_message(
        job,
        timeout=timeout,
        operation="视频渲染",
    )
    return ChartVideoResult(
        path=Path(str(raw_result["path"])),
        duration_seconds=float(raw_result["duration_seconds"]),
        frames=int(raw_result["frames"]),
        fingerprint=str(raw_result["fingerprint"]),
        object_count=int(raw_result["object_count"]),
        judgment_count=int(raw_result["judgment_count"]),
        source_revision=str(raw_result.get("source_revision", "")),
    )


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
        result = await _run_worker_message(
            {
                "action": "revision",
                "music_id": music_id,
                "difficulty": difficulty,
                "cache_dir": str(cache_dir() / "chunithm-engine"),
            },
            timeout=remaining,
            operation="资源版本复核",
        )
    finally:
        semaphore.release()
    revision = result.get("source_revision")
    if not isinstance(revision, str):
        raise RuntimeError("中二资源版本复核子进程缺少 source_revision")
    return revision


async def resolve_chu_video_target(text: str) -> ChuVideoTarget:
    """解析难度/曲目、计算缓存键并查询命中。"""
    loop = asyncio.get_running_loop()
    started = loop.time()
    timeout = _render_timeout_seconds()
    deadline = None if timeout is None else started + timeout
    difficulty, name = parse_static_chart_query(text)
    row, chart = (
        await _select_we_chart(name, require_static=False)
        if difficulty == ChuDifficulty.WORLDS_END
        else await _select_normal_chart(name, difficulty, require_static=False)
    )
    fps, limit = _configured_video_params()
    out = _video_path(row, chart, difficulty, fps=fps, limit_seconds=limit)
    lease: CacheLease | None = None
    result: ChartVideoResult | None = None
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
        try:
            current_revision = await _run_revision_worker(
                _chart_resource_id(row, chart),
                difficulty.value,
                timeout=(
                    None if deadline is None else max(0.0, deadline - loop.time())
                ),
            )
        except (ChartVideoResourceError, ChuVideoRenderTimeout) as exc:
            # Network failure is not evidence that the cached media is current.
            # Old/incomplete sidecars are rejected; a verified sidecar may still
            # serve offline.
            current_revision = None
            logger.warning(f"中二谱面视频缓存版本复核失败：{exc}")
        result = _cache_result_for_revision(out, result, current_revision)
        if result is None:
            lease.release()
            lease = None
            discard_cache_files(out, _stats_path(out))
    return ChuVideoTarget(
        row=row,
        chart=chart,
        difficulty=difficulty,
        path=out,
        cached=result,
        lease=lease,
        deadline=deadline,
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
    )
    font = Path(plugin_config.awmc_static_path) / "font" / "Torus SemiBold.otf"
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
        if target.path.exists():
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
                {
                    "music_id": _chart_resource_id(target.row, target.chart),
                    "difficulty": target.chart.difficulty.value,
                    "cache_dir": str(cache_dir() / "chunithm-engine"),
                    "out_path": str(staged_video),
                    "options": {
                        "width": options.width,
                        "height": options.height,
                        "fps": options.fps,
                        "music_gain": options.music_gain,
                        "sfx_gain": options.sfx_gain,
                        "crf": options.crf,
                        "preset": options.preset,
                        "limit_seconds": options.limit_seconds,
                    },
                    "font_path": str(font),
                    "ffmpeg": plugin_config.awmc_chart_preview_ffmpeg,
                },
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


async def prepare_chu_video(text: str) -> ChuVideoPreview:
    """选谱、缓存查询与渲染的组合入口。"""
    return await render_chu_video_target(await resolve_chu_video_target(text))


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
