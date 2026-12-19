"""中二动态谱面视频的 CP1 单线程编排。

流程固定为：下载并校验资源 → 解析 lxchu → 120 Hz 生命周期 → 逐帧
headless GL → rawvideo 单 ffmpeg；音乐与自动播放音效先离线混音。
"""

from __future__ import annotations

import shutil
import hashlib
import tempfile
from typing import Protocol
from pathlib import Path
from dataclasses import dataclass
from collections.abc import Callable

from .hud import HudChartInfo
from .sfx import SfxLibrary, autoplay_sfx
from .audio import (
    DEFAULT_SFX_GAIN,
    DEFAULT_MUSIC_GAIN,
    mix_audio_bytes,
    decode_audio_to_wav,
)
from .encoder import encode_rawvideo
from .resources import EngineAssets, ChartResourceStore
from .gl_renderer import ChunithmGlRenderer
from ...games.chunithm.enums import ChuDifficulty
from ...games.chunithm.chart_preview import (
    MUSIC_PADDING_SECONDS,
    LxchuScore,
    LxchuLifecycle,
    JudgeTimingConfig,
    LxchuRenderSettings,
    parse_lxchu,
    parse_lxchu_score,
)


class DifficultyLike(Protocol):
    """中二难度枚举的最小接口。"""

    @property
    def value(self) -> int: ...

    def __int__(self) -> int: ...


class ProgressCallback(Protocol):
    def __call__(self, done: int, total: int) -> None: ...


@dataclass(frozen=True, slots=True)
class ChartVideoOptions:
    """中二视频输出参数。"""

    width: int = 1280
    height: int = 720
    fps: int = 60
    music_gain: float = DEFAULT_MUSIC_GAIN
    sfx_gain: float = DEFAULT_SFX_GAIN
    crf: int = 20
    preset: str = "ultrafast"
    limit_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class ChartVideoResult:
    """完整视频与用于缓存/排错的确定性元数据。"""

    path: Path
    duration_seconds: float
    frames: int
    fingerprint: str
    object_count: int
    judgment_count: int


def _difficulty_number(difficulty: DifficultyLike | int) -> int:
    if isinstance(difficulty, int):
        return difficulty
    return int(difficulty)


def _difficulty_label(difficulty: int) -> str:
    return ("BASIC", "ADVANCED", "EXPERT", "MASTER", "ULTIMA", "WORLD'S END")[
        max(0, min(5, difficulty))
    ]


def _hud_info(
    score: LxchuScore,
    difficulty: int,
) -> HudChartInfo:
    header = score.document.header
    level_key = "we_kanji" if difficulty == 5 else f"lv_{difficulty}"
    level = header.value(level_key) or ""
    return HudChartInfo(
        title=header.title or "",
        artist=header.artist or "",
        difficulty=_difficulty_label(difficulty),
        level=level,
    )


def _score_cache_key(
    score: LxchuScore,
    assets: EngineAssets,
    options: ChartVideoOptions,
) -> str:
    digest = hashlib.sha256()
    digest.update(assets.fingerprint.encode())
    digest.update(score.document.difficulty.value.to_bytes(1, "little"))
    digest.update((score.document.header.title or "").encode())
    digest.update(
        "\n".join(" ".join(line.words) for line in score.document.lines).encode()
    )
    digest.update(
        repr(
            (
                options.width,
                options.height,
                options.fps,
                options.music_gain,
                options.sfx_gain,
                options.crf,
                options.preset,
                options.limit_seconds,
            )
        ).encode()
    )
    return digest.hexdigest()[:16]


def prepare_mixed_audio(
    score: LxchuScore,
    lifecycle: LxchuLifecycle,
    assets: EngineAssets,
    music: bytes | None,
    *,
    duration_ms: float,
    ffmpeg: str | None,
    options: ChartVideoOptions,
    workspace: Path,
    music_delay_ms: float = MUSIC_PADDING_SECONDS * 1000.0,
) -> bytes:
    """音乐与全部自动播放音效的离线 PCM16 混音。"""
    if music is None:
        music_wav = _silence_wav(duration_ms)
        music_gain = 0.0
    else:
        music_input = workspace / "music.input"
        music_input.write_bytes(music)
        music_wav_path = decode_audio_to_wav(
            music_input,
            workspace / "music.wav",
            ffmpeg=ffmpeg,
        )
        music_wav = _pad_wav(
            music_wav_path.read_bytes(),
            music_delay_ms,
        )
        music_gain = options.music_gain
    library = SfxLibrary(assets.sfx, ffmpeg=ffmpeg or "ffmpeg")
    sfx = autoplay_sfx(score, lifecycle.judgments, library)
    return mix_audio_bytes(
        music_wav,
        tuple((event.time_ms + music_delay_ms, event.wav, event.gain) for event in sfx),
        duration_ms=duration_ms,
        music_gain=music_gain,
        sfx_gain=options.sfx_gain,
    )


def render_chunithm_chart_video(
    *,
    music_id: int,
    difficulty: int,
    cache_dir: Path,
    out_path: Path,
    options: ChartVideoOptions | None = None,
    font_path: Path | None = None,
    ffmpeg: str | None = None,
    progress: ProgressCallback | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> ChartVideoResult:
    """完整渲染一首中二谱面。"""
    options = options or ChartVideoOptions()
    if options.width <= 0 or options.height <= 0 or options.fps <= 0:
        raise ValueError("视频尺寸与 FPS 必须为正")
    if shutil.which(ffmpeg or "ffmpeg") is None:
        raise RuntimeError("找不到 ffmpeg")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with ChartResourceStore(cache_dir) as store:
        assets = store.engine()
        chart_assets = store.chart_assets(music_id)
    document = parse_lxchu(chart_assets.chart_text, _difficulty_enum(difficulty))
    score = parse_lxchu_score(document)
    lifecycle = LxchuLifecycle(score)
    judge = JudgeTimingConfig.from_bytes(assets.judge_timing)
    lifecycle = LxchuLifecycle(
        score,
        LxchuRenderSettings(judge_lead_ms=judge.autoplay_threshold_ms),
    )
    chart_end_ms = max(
        (item.end_ms for item in lifecycle.timed),
        default=1000.0,
    )
    duration_ms = (
        chart_end_ms
        + MUSIC_PADDING_SECONDS * 1000.0
        + max(0.0, 1000.0 + judge.autoplay_threshold_ms)
    )
    if options.limit_seconds is not None:
        duration_ms = min(duration_ms, options.limit_seconds * 1000.0)
    total_frames = max(1, round(duration_ms / 1000.0 * options.fps))
    duration_ms = total_frames / options.fps * 1000.0
    fingerprint = _score_cache_key(score, assets, options)

    with tempfile.TemporaryDirectory(prefix="awmc-chu-video-") as raw_workspace:
        workspace = Path(raw_workspace)
        mixed = prepare_mixed_audio(
            score,
            lifecycle,
            assets,
            chart_assets.audio,
            duration_ms=duration_ms,
            ffmpeg=ffmpeg,
            options=options,
            workspace=workspace,
        )
        audio_path = workspace / "mix.wav"
        audio_path.write_bytes(mixed)
        renderer = ChunithmGlRenderer(
            assets,
            score,
            width=options.width,
            height=options.height,
            hud_chart=_hud_info(score, difficulty),
            jacket=chart_assets.jacket,
            font_path=font_path,
        )

        def frames():
            try:
                for index in range(total_frames):
                    if should_cancel is not None and should_cancel():
                        raise RuntimeError("中二谱面视频渲染已取消")
                    seconds = index / options.fps
                    step = round(seconds * 120)
                    snapshot = lifecycle.snapshot(step)
                    renderer.set_hud(
                        score=snapshot.hud.score,
                        combo=snapshot.hud.combo,
                    )
                    yield renderer.render(seconds)
                    if progress is not None and (
                        index % max(1, options.fps // 2) == 0
                        or index + 1 == total_frames
                    ):
                        progress(index + 1, total_frames)
            finally:
                renderer.close()

        encode_rawvideo(
            frames(),
            out_path,
            width=options.width,
            height=options.height,
            fps=options.fps,
            audio=audio_path,
            ffmpeg=ffmpeg,
            crf=options.crf,
            preset=options.preset,
        )
    return ChartVideoResult(
        path=out_path,
        duration_seconds=duration_ms / 1000.0,
        frames=total_frames,
        fingerprint=fingerprint,
        object_count=len(score.notes),
        judgment_count=len(lifecycle.hud_judgments),
    )


def _difficulty_enum(difficulty: int) -> ChuDifficulty:
    return ChuDifficulty(difficulty)


def _silence_wav(duration_ms: float) -> bytes:
    import io
    import wave

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(48_000)
        target.writeframes(b"\0\0" * round(duration_ms / 1000 * 48_000))
    return buffer.getvalue()


def _pad_wav(data: bytes, delay_ms: float) -> bytes:
    import io
    import wave

    if delay_ms <= 0:
        return data
    with wave.open(io.BytesIO(data), "rb") as source:
        params = source.getparams()
        frames = source.readframes(source.getnframes())
    silence = b"\0\0" * round(delay_ms / 1000.0 * params.framerate) * params.nchannels
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setparams(params)
        target.writeframes(silence + frames)
    return output.getvalue()


__all__ = [
    "ChartVideoOptions",
    "ChartVideoResult",
    "prepare_mixed_audio",
    "render_chunithm_chart_video",
]
