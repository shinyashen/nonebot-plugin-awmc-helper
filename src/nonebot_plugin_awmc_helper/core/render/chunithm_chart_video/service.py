"""中二动态谱面视频的 CP1 单线程编排。

流程固定为：下载并校验资源 → 解析 lxchu → 120 Hz 生命周期 → 逐帧
headless GL → rawvideo 单 ffmpeg；音乐与自动播放音效先离线混音。
"""

from __future__ import annotations

import re
import shutil
import asyncio
import hashlib
import tempfile
from typing import Any, Protocol
from pathlib import Path
from dataclasses import replace, dataclass
from urllib.parse import urlparse
from collections.abc import Callable

import numpy as np

from .hud import HudChartInfo
from .sfx import SfxLibrary, autoplay_sfx
from .audio import (
    MIX_RATE,
    DEFAULT_SFX_GAIN,
    DEFAULT_MUSIC_GAIN,
    mix_audio_bytes,
    mix_audio_samples,
    decode_audio_to_samples,
)
from .errors import ChartVideoEnvironmentError, ChartVideoUnsupportedError
from .encoder import encode_rawvideo
from .resources import (
    ChartAssets,
    EngineAssets,
    ChartResourceStore,
    ChartVideoResourceError,
    build_video_source_revision,
)
from .effects_gl import EffectTexturePngSet, load_effect_texture_pngs
from .air_runtime import unsupported_air_semantics
from .gl_renderer import ChunithmGlRenderer
from .effect_scene import EffectScene, build_effect_scene_plan
from .stage_metadata import StageFieldMetadata, StageMetadataStore
from .stage_gpu_service import (
    STAGE_TEXTURE_TIERS,
    StoreStageFetch,
    StageUploaderFactory,
    StageResourceUploader,
    StageGpuPresentationScene,
    StageGpuBackendUnavailable,
    StageGpuPresentationDevice,
    read_stage_texture_signals,
    run_stage_gpu_presentation,
    prepare_stage_gpu_presentation,
    resolve_stage_uploader_factory,
    stage_texture_signals_for_tier,
)
from .stage_gpu_provider import StageGpuFrameProvider
from .stage_presentation import (
    StageTextureSignals,
    StagePresentationState,
    StageDiagnosticsSnapshot,
)
from ...games.chunithm.enums import ChuDifficulty
from .stage_presentation_runtime import StageAbortSignal
from ...games.chunithm.chart_preview import (
    LxchuScore,
    LxchuLifecycle,
    JudgeTimingConfig,
    LxchuRenderSettings,
    parse_lxchu,
    step_for_ms,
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
    mirror: bool = False
    show_stage_background: bool = True
    stage_texture_tier: str | None = None
    hud_player_name: str = ""
    hud_avatar_png: bytes | None = None


@dataclass(frozen=True, slots=True)
class ChartVideoResult:
    """完整视频与用于缓存/排错的确定性元数据。"""

    path: Path
    duration_seconds: float
    frames: int
    fingerprint: str
    object_count: int
    judgment_count: int
    source_revision: str = ""
    stage_diagnostics: StageDiagnosticsSnapshot | None = None


def _base_video_duration_ms(
    music_duration_ms: float | None,
    chart_end_ms: float,
) -> float:
    """有音乐取 music 时长；无音乐只使用显式产品 tail。"""
    if music_duration_ms is not None:
        return music_duration_ms
    return chart_end_ms + 1000.0


def _aligned_video_timing(duration_ms: float, fps: int) -> tuple[int, float]:
    """把精确 duration 对齐到整数帧，并让编码/混音共享同一最终值。"""
    frames = max(1, round(duration_ms / 1000.0 * fps))
    return frames, frames / fps * 1000.0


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
    *,
    mirror: bool,
) -> HudChartInfo:
    header = score.document.header
    level_key = "we_kanji" if difficulty == 5 else f"lv_{difficulty}"
    level = header.value(level_key) or ""
    raw_level = 0
    level_decimal = 0
    ex_type = 0
    star_dif_type: int | None = None
    worlds_end_tag: str | None = None
    if difficulty == 5:
        ex_type = 2
        worlds_end_tag = header.value("we_kanji")
        stars_text = header.value("we_star")
        stars = int(stars_text) if stars_text and stars_text.isdigit() else None
        if stars is not None and stars >= 1:
            star_dif_type = stars * 2 - 1
    else:
        level_match = re.fullmatch(r"(\d+)(\+?)", level)
        if level_match:
            raw_level = int(level_match.group(1))
            level_decimal = 50 if level_match.group(2) else 0
    return HudChartInfo(
        title=header.title or "",
        artist=header.artist or "",
        difficulty=_difficulty_label(difficulty),
        level=level,
        raw_level=raw_level,
        level_decimal=level_decimal,
        ex_type=ex_type,
        star_dif_type=star_dif_type,
        worlds_end_tag=worlds_end_tag,
        mirror=mirror,
    )


def _score_cache_key(
    score: LxchuScore,
    assets: EngineAssets,
    options: ChartVideoOptions,
    *,
    stage: StageFieldMetadata | None,
    chart_assets: ChartAssets | None = None,
    hud_font_sha256: str = "",
) -> str:
    digest = hashlib.sha256()
    digest.update(assets.fingerprint.encode())
    digest.update(score.document.difficulty.value.to_bytes(1, "little"))
    digest.update((score.document.header.title or "").encode())
    digest.update(
        repr(
            (
                stage.stage_id if stage is not None else None,
                stage.line_color_id if stage is not None else None,
                stage.core_url if stage is not None else None,
            )
        ).encode()
    )
    digest.update(
        "\n".join(" ".join(line.words) for line in score.document.lines).encode()
    )
    digest.update(
        (
            hashlib.sha256(chart_assets.audio).hexdigest()
            if chart_assets is not None and chart_assets.audio is not None
            else "audio=missing"
        ).encode()
    )
    digest.update(
        (
            hashlib.sha256(chart_assets.jacket).hexdigest()
            if chart_assets is not None and chart_assets.jacket is not None
            else "jacket=missing"
        ).encode()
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
                options.mirror,
                options.show_stage_background,
                options.stage_texture_tier,
                options.hud_player_name,
                (
                    hashlib.sha256(options.hud_avatar_png).hexdigest()
                    if options.hud_avatar_png is not None
                    else "avatar=fallback"
                ),
                hud_font_sha256,
            )
        ).encode()
    )
    return digest.hexdigest()[:16]


def _source_revision(
    *,
    engine_release: str,
    chart_text: str,
    effects_manifest_sha256: str | None,
    stage: StageFieldMetadata | None,
    resources_fingerprint: str | None = None,
    chart_assets: ChartAssets | None = None,
) -> str:
    """由已加载输入构造渲染与缓存验证共用的 revision。"""
    return build_video_source_revision(
        engine_release=engine_release,
        chart_sha256=hashlib.sha256(chart_text.encode()).hexdigest(),
        effects_manifest_sha256=effects_manifest_sha256,
        stage_id=stage.stage_id if stage is not None else None,
        line_color_id=stage.line_color_id if stage is not None else None,
        resources_fingerprint=resources_fingerprint,
        audio_sha256=(
            hashlib.sha256(chart_assets.audio).hexdigest()
            if chart_assets is not None and chart_assets.audio is not None
            else "missing"
        )
        if chart_assets is not None
        else None,
        jacket_sha256=(
            hashlib.sha256(chart_assets.jacket).hexdigest()
            if chart_assets is not None and chart_assets.jacket is not None
            else "missing"
        )
        if chart_assets is not None
        else None,
    )


def _load_stage_metadata(
    cache_dir: Path,
    stage_url: str,
    stage_id: int | None,
) -> StageFieldMetadata | None:
    if stage_id is None:
        return None
    with StageMetadataStore(cache_dir) as stage_store:
        return stage_store.field_metadata(
            stage_url + "stages.json",
            stage_id,
            revalidate=True,
        )


def current_source_revision(
    music_id: int,
    difficulty: int,
    cache_dir: Path,
) -> str:
    """条件复核远端输入，并按需读取 packs/effects/音频/曲绘摘要。"""
    with ChartResourceStore(cache_dir) as store:
        return store.source_revision(music_id, difficulty)


def prepare_mixed_audio(
    score: LxchuScore,
    lifecycle: LxchuLifecycle,
    assets: EngineAssets,
    music_wav: bytes | None,
    *,
    duration_ms: float,
    ffmpeg: str | None,
    options: ChartVideoOptions,
) -> bytes:
    """音乐与全部自动播放音效的离线 PCM16 混音。"""
    if music_wav is None:
        music_source = _silence_wav(duration_ms)
        music_gain = 0.0
    else:
        music_source = music_wav
        music_gain = options.music_gain
    library = SfxLibrary(assets.sfx, ffmpeg=ffmpeg or "ffmpeg")
    sfx = autoplay_sfx(score, lifecycle, library)
    return mix_audio_bytes(
        music_source,
        tuple((event.time_ms, event.wav, event.gain) for event in sfx),
        duration_ms=duration_ms,
        music_gain=music_gain,
        sfx_gain=options.sfx_gain,
    )


def prepare_mixed_audio_samples(
    score: LxchuScore,
    lifecycle: LxchuLifecycle,
    assets: EngineAssets,
    music_samples: np.ndarray | None,
    *,
    duration_ms: float,
    ffmpeg: str | None,
    options: ChartVideoOptions,
) -> bytes:
    """在 binary32 域混音，音效 voice 只在最终 WAV 编码时量化。"""
    library = SfxLibrary(assets.sfx, ffmpeg=ffmpeg or "ffmpeg")
    events = autoplay_sfx(score, lifecycle, library)
    clips: list[tuple[float, np.ndarray, float]] = []
    for event in events:
        if event.samples is not None:
            clips.append(
                (
                    event.time_ms,
                    event.samples,
                    event.samples_gain,
                )
            )
            continue
        import io
        import wave

        with wave.open(io.BytesIO(event.wav), "rb") as source:
            if source.getnchannels() != 2 or source.getsampwidth() != 2:
                raise ValueError("SFX 事件 WAV 必须是 PCM16 立体声")
            samples = np.frombuffer(
                source.readframes(source.getnframes()),
                dtype="<i2",
            ).astype("f4").reshape(-1, 2) / np.float32(32768.0)
        clips.append((event.time_ms, samples, event.gain))
    return mix_audio_samples(
        music_samples,
        tuple(clips),
        duration_ms=duration_ms,
        music_gain=options.music_gain if music_samples is not None else 0.0,
        sfx_gain=options.sfx_gain,
    )


def _invalidate_stage_device(renderer: Any) -> None:
    """Stage 上传或外部绑定变化后清空主 renderer 的固定功能状态缓存。"""
    device_state = getattr(renderer, "_device_state", None)
    invalidate = getattr(device_state, "invalidate", None)
    if callable(invalidate):
        invalidate()


def _resolve_stage_uploader(
    explicit: StageResourceUploader | None,
    factory: StageUploaderFactory | None,
) -> StageResourceUploader:
    if explicit is not None:
        if not callable(explicit):
            raise ChartVideoEnvironmentError("stage_upload_resources 必须可调用")
        return explicit
    selected = factory
    if selected is None:
        try:
            selected = resolve_stage_uploader_factory()
        except StageGpuBackendUnavailable as error:
            raise ChartVideoUnsupportedError(str(error)) from error
    try:
        uploader = selected()
    except StageGpuBackendUnavailable as error:
        raise ChartVideoUnsupportedError(str(error)) from error
    if not callable(uploader):
        raise ChartVideoEnvironmentError(
            "Stage uploader factory 必须返回可调用 uploader"
        )
    return uploader


def render_chunithm_chart_video(
    *,
    music_id: int,
    difficulty: int,
    cache_dir: Path,
    out_path: Path,
    options: ChartVideoOptions | None = None,
    font_path: Path | None = None,
    hud_font_path: Path | None = None,
    ffmpeg: str | None = None,
    progress: ProgressCallback | None = None,
    should_cancel: Callable[[], bool] | None = None,
    stage_upload_resources: StageResourceUploader | None = None,
    stage_upload_factory: StageUploaderFactory | None = None,
    stage_device_signals: Any = None,
) -> ChartVideoResult:
    """完整渲染一首中二谱面。

    ``stage_upload_resources`` 由 Stage GPU compiler 提供：在页面异步宿主给出
    的 GL 上下文上传纹理、创建 compiler，并通过
    ``StageUploadedPresentation`` 返回三者。``StageGpuFrameProvider``
    在此处真实构造并交给主 renderer，上传完成后挂载同一实例。
    ``stage_upload_factory`` 是可注入的默认工厂；缺省延迟解析生产
    ``stage_gpu_compiler``。``stage_device_signals`` 可传设备信号或读取回调，
    ``ChartVideoOptions.stage_texture_tier`` 可显式覆盖纹理档。
    """

    def check_cancel() -> None:
        if should_cancel is not None and should_cancel():
            raise RuntimeError("中二谱面视频渲染已取消")

    check_cancel()
    options = options or ChartVideoOptions()
    if options.width <= 0 or options.height <= 0 or options.fps <= 0:
        raise ValueError("视频尺寸与 FPS 必须为正")
    if (
        options.stage_texture_tier is not None
        and options.stage_texture_tier not in STAGE_TEXTURE_TIERS
    ):
        raise ValueError(
            "Stage texture tier 必须是 bc/astc/etc2/rgba8，"
            f"收到 {options.stage_texture_tier!r}"
        )
    if options.hud_player_name:
        if hud_font_path is None or not hud_font_path.is_file():
            raise ChartVideoEnvironmentError("找不到中二 HUD 玩家名字体")
        hud_font_sha256 = hashlib.sha256(hud_font_path.read_bytes()).hexdigest()
    else:
        hud_font_sha256 = ""
    if shutil.which(ffmpeg or "ffmpeg") is None:
        raise ChartVideoEnvironmentError("找不到 ffmpeg")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with ChartResourceStore(cache_dir) as store:
        # 先只加载生命周期必需 pack；effects bundle 等 possibleResources
        # 得出后再按需下载。
        assets = store.engine(effect_ids=(), revalidate=True)
        chart_text = store.chart(music_id)
        document = parse_lxchu(chart_text, _difficulty_enum(difficulty))
        origin_text = document.header.value("we_origin")
        we_origin = (
            int(origin_text)
            if origin_text is not None and origin_text.isdigit()
            else None
        )
        chart_assets = store.chart_assets(
            music_id,
            we_origin=we_origin,
            chart_text=chart_text,
        )
        stage = _load_stage_metadata(
            cache_dir,
            assets.manifest.stage_url,
            document.header.stage,
        )
        score = parse_lxchu_score(document, mirror=options.mirror)
        judge = JudgeTimingConfig.from_bytes(assets.judge_timing)
        lifecycle = LxchuLifecycle(
            score,
            LxchuRenderSettings(
                judge_config=judge,
                judge_lead_ms=judge.autoplay_threshold_ms,
            ),
        )
        score = lifecycle.score
        unsupported_air = unsupported_air_semantics(score)
        if unsupported_air:
            raise ChartVideoUnsupportedError(
                "中二 AIR 请求存在未覆盖语义：" + "；".join(unsupported_air)
            )
        effect_plan = build_effect_scene_plan(score, lifecycle)
        if effect_plan.requests.unsupported:
            raise ChartVideoUnsupportedError(
                "中二 effect 请求存在未覆盖语义："
                + "；".join(effect_plan.requests.unsupported)
            )
        effect_scene: EffectScene | None = None
        effect_textures: EffectTexturePngSet | None = None
        possible_resources = effect_plan.requests.possible_resources
        if possible_resources:
            effect_set = store.effect_bundles(assets, possible_resources)
            assets = replace(assets, effects=effect_set)
            effect_resources = {
                resource_id: effect_set.effect(resource_id)
                for resource_id in possible_resources
            }
            effect_scene = EffectScene(effect_plan, effect_resources)
            effect_textures = load_effect_texture_pngs(
                effect_set,
                possible_resources,
                fetch=store.fetch,
            )
        check_cancel()
        effects_manifest_sha256 = (
            assets.effects.manifest_sha256 if assets.effects is not None else None
        )
        source_revision = _source_revision(
            engine_release=assets.manifest.release,
            chart_text=chart_text,
            effects_manifest_sha256=effects_manifest_sha256,
            stage=stage,
            resources_fingerprint=assets.fingerprint,
            chart_assets=chart_assets,
        )
    chart_end_ms = max(
        (item.end_ms for item in lifecycle.timed),
        default=1000.0,
    )
    fingerprint = _score_cache_key(
        score,
        assets,
        options,
        stage=stage,
        chart_assets=chart_assets,
        hud_font_sha256=hud_font_sha256,
    )

    with tempfile.TemporaryDirectory(prefix="awmc-chu-video-") as raw_workspace:
        workspace = Path(raw_workspace)
        music_samples: np.ndarray | None = None
        music_duration_ms: float | None = None
        if chart_assets.audio is not None:
            music_input = workspace / "music.input"
            music_input.write_bytes(chart_assets.audio)
            music_samples = decode_audio_to_samples(
                music_input,
                ffmpeg=ffmpeg,
            )
            music_duration_ms = music_samples.shape[0] / MIX_RATE * 1000.0
        # 页面 transport 的 chart 0 就是音乐 0；AudioBuffer 两侧 padding 是内部
        # seek 余量，不进入最终视频时间轴。无音乐是显式产品降级，另留 1s tail。
        duration_ms = _base_video_duration_ms(music_duration_ms, chart_end_ms)
        if options.limit_seconds is not None:
            duration_ms = min(duration_ms, options.limit_seconds * 1000.0)
        total_frames, duration_ms = _aligned_video_timing(duration_ms, options.fps)
        check_cancel()
        mixed = prepare_mixed_audio_samples(
            score,
            lifecycle,
            assets,
            music_samples,
            duration_ms=duration_ms,
            ffmpeg=ffmpeg,
            options=options,
        )
        check_cancel()
        audio_path = workspace / "mix.wav"
        audio_path.write_bytes(mixed)
        stage_uploader = (
            _resolve_stage_uploader(stage_upload_resources, stage_upload_factory)
            if stage is not None
            else None
        )
        renderer_ref: list[Any] = [None]
        stage_state_ref: list[StagePresentationState | None] = [None]
        stage_frame_provider: StageGpuFrameProvider | None = None

        def stage_camera(_seconds: float, _width: int, _height: int) -> Any:
            renderer = renderer_ref[0]
            if renderer is None:
                raise RuntimeError("Stage camera callback 早于 renderer 初始化")
            return renderer._field_camera

        def stage_effect_position(
            _seconds: float,
            _width: int,
            _height: int,
        ) -> Any:
            return stage_camera(_seconds, 0, 0).eye

        def stage_field_options() -> Any:
            state = stage_state_ref[0]
            return () if state is None else state.field_options

        if stage is not None:
            stage_frame_provider = StageGpuFrameProvider(
                read_camera=stage_camera,
                read_effect_position=stage_effect_position,
                read_visible=lambda: bool(options.show_stage_background),
                read_field_value=lambda: "0",
                read_field_options=stage_field_options,
            )

        renderer = ChunithmGlRenderer(
            assets,
            score,
            width=options.width,
            height=options.height,
            hud_chart=_hud_info(score, difficulty, mirror=options.mirror),
            jacket=chart_assets.jacket,
            font_path=font_path,
            hud_identity_player_name=options.hud_player_name,
            hud_identity_avatar_png=options.hud_avatar_png,
            hud_identity_font_path=hud_font_path,
            line_color_id=stage.line_color_id if stage is not None else None,
            field_mask_shown=stage.field_mask_shown if stage is not None else True,
            effect_scene=effect_scene,
            effect_textures=effect_textures,
            lifecycle=lifecycle,
            stage_frame_provider=stage_frame_provider,
        )
        renderer_ref[0] = renderer
        stage_handle = None
        renderer_closed = False
        stage_diagnostics: StageDiagnosticsSnapshot | None = None

        try:
            if stage is not None:
                assert stage_frame_provider is not None
                assert stage_uploader is not None
                stage_state = StagePresentationState(
                    assets.manifest.stage_url,
                    show_background=options.show_stage_background,
                )
                stage_state_ref[0] = stage_state
                presentation_scene = StageGpuPresentationScene(
                    device=StageGpuPresentationDevice(
                        gl=renderer.ctx,
                        width=options.width,
                        height=options.height,
                        invalidate=lambda: _invalidate_stage_device(renderer),
                    )
                )

                def fetch_stage_bytes(url: str) -> bytes:
                    suffix = ".json" if urlparse(url).path.endswith(".json") else ".bin"
                    with ChartResourceStore(cache_dir) as stage_store:
                        return stage_store.fetch(
                            url,
                            suffix=suffix,
                            revalidate=True,
                        )

                detected_signals = (
                    stage_device_signals(renderer.ctx)
                    if callable(stage_device_signals)
                    else stage_device_signals
                    if stage_device_signals is not None
                    else read_stage_texture_signals(renderer.ctx)
                )
                if not isinstance(detected_signals, StageTextureSignals):
                    raise TypeError("stage_device_signals 必须产生 StageTextureSignals")
                signals = stage_texture_signals_for_tier(
                    detected_signals,
                    options.stage_texture_tier,
                )
                stage_abort = StageAbortSignal()
                cancelled = should_cancel is not None and should_cancel()
                if cancelled:
                    stage_abort.abort("cancelled")

                async def prepare_stage() -> Any:
                    task = asyncio.create_task(
                        prepare_stage_gpu_presentation(
                            state=stage_state,
                            scene=presentation_scene,
                            provider=stage_frame_provider,
                            stage=stage.stage_id,
                            signal=stage_abort,
                            fetch=StoreStageFetch(fetch_stage_bytes),
                            upload_resources=stage_uploader,
                            device_signals=signals,
                        )
                    )
                    if should_cancel is None:
                        return await task
                    try:
                        while not task.done():
                            if should_cancel():
                                stage_abort.abort("cancelled")
                            await asyncio.wait({task}, timeout=0.05)
                        return await task
                    finally:
                        if not task.done():
                            task.cancel()
                            await asyncio.gather(task, return_exceptions=True)

                stage_handle = run_stage_gpu_presentation(prepare_stage)
                if not stage_handle.ready:
                    if cancelled or stage_abort.aborted:
                        raise RuntimeError("中二谱面视频渲染已取消")
                    raise ChartVideoResourceError(
                        stage_state.error or "Stage 资源准备未完成"
                    )
                check_cancel()

            def frames():
                nonlocal renderer_closed
                try:
                    for index in range(total_frames):
                        check_cancel()
                        seconds = index / options.fps
                        step = step_for_ms(seconds * 1000.0)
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
                    renderer_closed = True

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
            if stage_frame_provider is not None:
                stage_diagnostics = stage_frame_provider.diagnostics.read()
        finally:
            if not renderer_closed:
                renderer.close()
                renderer_closed = True
            if stage_handle is not None:
                stage_handle.detach()
    return ChartVideoResult(
        path=out_path,
        duration_seconds=duration_ms / 1000.0,
        frames=total_frames,
        fingerprint=fingerprint,
        object_count=len(score.notes),
        judgment_count=len(lifecycle.hud_judgments),
        source_revision=source_revision,
        stage_diagnostics=stage_diagnostics,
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


def _wav_duration_ms(data: bytes) -> float:
    import io
    import wave

    with wave.open(io.BytesIO(data), "rb") as source:
        return source.getnframes() / source.getframerate() * 1000.0


__all__ = [
    "ChartVideoOptions",
    "ChartVideoResult",
    "current_source_revision",
    "prepare_mixed_audio",
    "prepare_mixed_audio_samples",
    "render_chunithm_chart_video",
]
