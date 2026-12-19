"""中二动态谱面视频的插件编排。"""

from __future__ import annotations

import json
import asyncio
import hashlib
from pathlib import Path
from dataclasses import dataclass

from nonebot import logger

from .preview import cache_dir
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
    render_chunithm_chart_video,
)
from ...core.games.chunithm.chart_preview import parse_static_chart_query
from ...core.render.chunithm_chart_video.service import current_source_revision
from ...core.render.chunithm_chart_video.resources import ChartVideoResourceError

_CACHE_PREFIX = "chunithm"


@dataclass(frozen=True, slots=True)
class ChuVideoPreview:
    """动态视频完成态。"""

    row: ChuSongData
    chart: ChuChartData
    difficulty: ChuDifficulty
    result: ChartVideoResult


@dataclass(frozen=True, slots=True)
class ChuVideoTarget:
    """已完成选谱和缓存定位、尚可直接渲染或命中的任务。"""

    row: ChuSongData
    chart: ChuChartData
    difficulty: ChuDifficulty
    path: Path
    cached: ChartVideoResult | None


def _renderer_revision() -> str:
    """新渲染器源码内容指纹；开发期改一帧逻辑即自动失效旧视频。"""
    digest = hashlib.sha256()
    core = Path(__file__).resolve().parents[2] / "core" / "render"
    chart_domain = (
        Path(__file__).resolve().parents[2]
        / "core"
        / "games"
        / "chunithm"
        / "chart_preview"
    )
    for directory in (core / "chunithm_chart_video", chart_domain):
        for path in sorted(directory.glob("*.py")):
            digest.update(path.name.encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def _video_path(
    row: ChuSongData,
    chart: ChuChartData,
    difficulty: ChuDifficulty,
    *,
    fps: int,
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
        path.unlink(missing_ok=True)
        sidecar.unlink(missing_ok=True)
        return None


def _write_sidecar(result: ChartVideoResult, chart: ChuChartData) -> None:
    _stats_path(result.path).write_text(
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
        encoding="utf-8",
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
    path.unlink(missing_ok=True)
    _stats_path(path).unlink(missing_ok=True)
    return None


async def resolve_chu_video_target(text: str) -> ChuVideoTarget:
    """解析难度/曲目、计算缓存键并查询命中。"""
    difficulty, name = parse_static_chart_query(text)
    row, chart = (
        await _select_we_chart(name, require_static=False)
        if difficulty == ChuDifficulty.WORLDS_END
        else await _select_normal_chart(name, difficulty, require_static=False)
    )
    fps = 60 if plugin_config.awmc_chunithm_chart_preview_fps == 60 else 30
    out = _video_path(row, chart, difficulty, fps=fps)
    result = _cached_result(
        out,
        object_count=chart.notes.total if chart.notes else 0,
        judgment_count=0,
    )
    if result is not None:
        try:
            current_revision = await asyncio.to_thread(
                _current_source_revision,
                row.id,
                difficulty.value,
            )
        except ChartVideoResourceError as exc:
            # Network failure is not evidence that the cached media is current.
            # Old/incomplete sidecars are rejected; a verified sidecar may still
            # serve offline.
            current_revision = None
            logger.warning(f"中二谱面视频缓存版本复核失败：{exc}")
        result = _cache_result_for_revision(out, result, current_revision)
    return ChuVideoTarget(
        row=row,
        chart=chart,
        difficulty=difficulty,
        path=out,
        cached=result,
    )


def _current_source_revision(music_id: int, difficulty: int) -> str:
    return current_source_revision(
        music_id,
        difficulty,
        cache_dir() / "chunithm-engine",
    )


async def render_chu_video_target(target: ChuVideoTarget) -> ChuVideoPreview:
    """缓存未命中时在工作线程渲染 720p 视频。"""
    result = target.cached
    if result is not None:
        return ChuVideoPreview(
            row=target.row,
            chart=target.chart,
            difficulty=target.difficulty,
            result=result,
        )
    fps = 60 if plugin_config.awmc_chunithm_chart_preview_fps == 60 else 30
    limit = plugin_config.awmc_chart_preview_limit_seconds or None
    options = ChartVideoOptions(
        width=1280,
        height=720,
        fps=fps,
        limit_seconds=float(limit) if limit is not None else None,
    )
    font = Path(plugin_config.awmc_static_path) / "font" / "Torus SemiBold.otf"
    result = await asyncio.to_thread(
        render_chunithm_chart_video,
        music_id=target.row.id,
        difficulty=target.chart.difficulty.value,
        cache_dir=cache_dir() / "chunithm-engine",
        out_path=target.path,
        options=options,
        font_path=font,
        ffmpeg=plugin_config.awmc_chart_preview_ffmpeg,
    )
    _write_sidecar(result, target.chart)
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
