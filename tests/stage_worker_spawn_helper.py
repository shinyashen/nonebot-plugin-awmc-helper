"""独立 spawn worker 中验证 Stage 默认上传链路的 import-safe 任务。"""
# ruff: noqa: E501

from __future__ import annotations

import os
import json
import time
from types import SimpleNamespace
from typing import Any
from pathlib import Path
from typing_extensions import Self

STAGE_INDEX_URL = "https://assets.test/stage-indexes/stages.json"
STAGE_CORE_URL = "https://assets.test/stage-objects/11.bin"
STAGE_TEXTURE_URL = "https://assets.test/stage-indexes/11-textures.bin"


def _write_marker(path: str, **values: object) -> None:
    target = Path(path)
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    temporary.write_text(
        json.dumps(values, ensure_ascii=False, sort_keys=True),
        encoding="utf-8",
    )
    temporary.replace(target)


def _patch_stage_worker(
    facts: dict[str, Any],
    *,
    core_pack: bytes,
    texture_pack: bytes,
    index_pack: bytes,
) -> Any:
    """把默认工厂链的真实模块接到无 GL 的合同 executor。"""

    import awmc_chu_worker

    awmc_chu_worker._install_core_package_stubs()
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        service,
        stage_gpu_texture,
        stage_gpu_compiler,
        stage_gpu_executor,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu import (
        StageGpuFrame,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_provider import (
        StageFrameResult,
    )

    facts["default_factory"] = (
        stage_gpu_compiler.create_stage_resource_uploader()
        is stage_gpu_compiler._upload_stage_resources
    )

    class TextureSet:
        def __init__(self) -> None:
            self.textures: dict[str, Any] = {}
            self.cube_textures: tuple[Any, ...] = ()

        def dispose(self) -> None:
            facts["textures_disposed"] = int(facts.get("textures_disposed", 0)) + 1

    class Executor:
        def __init__(
            self,
            pack: Any,
            textures: Any,
            cubes: Any,
        ) -> None:
            facts["executor_constructed"] = True
            facts["executor_textures"] = textures == {}
            facts["executor_cubes"] = cubes == ()

        def bind_context(self, **kwargs: Any) -> None:
            facts["executor_bound"] = True
            facts["bind_width"] = int(kwargs["width"])
            facts["bind_height"] = int(kwargs["height"])

        def resolve_draw_binding(self, _packet: Any) -> Any:
            return lambda _packet, _context: None

        def execute(self, plan: Any) -> Any:
            facts["executed"] = True
            facts["base_role"] = plan.base.role
            facts["field_role"] = plan.field.role
            facts["draw_count"] = len(plan.base.draws) + len(plan.field.draws)
            return StageFrameResult(frame=StageGpuFrame(()), skipped={})

        def dispose(self) -> None:
            facts["executor_disposed"] = int(facts.get("executor_disposed", 0)) + 1

    stage_gpu_texture.create_native_stage_texture_gl = lambda: object()
    stage_gpu_texture.upload_stage_texture_pack = lambda _gl, _pack: TextureSet()
    stage_gpu_executor.StageGlExecutor = Executor

    class Store:
        def __init__(self, _cache_dir: Path) -> None:
            pass

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def engine(self, **_kwargs: Any) -> Any:
            return SimpleNamespace(
                manifest=SimpleNamespace(
                    release="test",
                    base_url="https://assets.test/engine/",
                    stage_url="https://assets.test/stage-indexes/",
                ),
                judge_timing=b"",
                effects=None,
                fingerprint="spawn-stage-fingerprint",
            )

        def chart(self, _music_id: int) -> str:
            return """
&format=lxchu/1
&title=STAGE SPAWN TEST
&artist=TEST
&lv_3=1
&stage=11
&chart_3=
bpm 0 120
tap 384 0-3
""".lstrip()

        def chart_assets(self, *_args: Any, **_kwargs: Any) -> Any:
            return SimpleNamespace(audio=None, jacket=None)

        def fetch(self, url: str, **_kwargs: Any) -> bytes:
            facts.setdefault("fetched", []).append(url)
            if url == STAGE_INDEX_URL:
                return index_pack
            if url == STAGE_CORE_URL:
                return core_pack
            if url == STAGE_TEXTURE_URL:
                return texture_pack
            raise AssertionError(f"unexpected Stage URL: {url}")

    class MetadataStore:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            pass

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def field_metadata(self, *_args: Any, **_kwargs: Any) -> Any:
            return SimpleNamespace(
                stage_id=11,
                line_color_id=7,
                field_mask_shown=False,
                core_url=STAGE_CORE_URL,
            )

    class Judge:
        autoplay_threshold_ms = 0.0

        @classmethod
        def from_bytes(cls, _raw: bytes) -> "Judge":
            return cls()

    class Lifecycle:
        def __init__(self, score: Any, _settings: Any) -> None:
            self.score = score
            self.hud_judgments = ()
            self.timed = ()

        def snapshot(self, _step: int) -> Any:
            return SimpleNamespace(hud=SimpleNamespace(score=0, combo=0))

    class DeviceState:
        def invalidate(self) -> None:
            facts["device_invalidations"] = (
                int(facts.get("device_invalidations", 0)) + 1
            )

    class Renderer:
        def __init__(self, *_args: Any, **kwargs: Any) -> None:
            self.provider = kwargs["stage_frame_provider"]
            self._device_state = DeviceState()
            self._field_camera = SimpleNamespace(
                camera_a=__import__("numpy").eye(4, dtype="float32").reshape(-1),
                camera_b=__import__("numpy").eye(4, dtype="float32").reshape(-1),
                view_projection=__import__("numpy")
                .eye(
                    4,
                    dtype="float32",
                )
                .reshape(-1),
                stage_environment={
                    "eye": (2.0, 3.0, 4.0),
                    "target": (0.0, 0.0, 0.0),
                    "up": (0.0, 1.0, 0.0),
                    "roll_code": 0,
                    "fov_code": 8192,
                    "near": 1.0,
                    "far": 10000.0,
                    "aspect": 16 / 9,
                    "offset_x": 0.0,
                    "offset_y": 0.0,
                },
                eye=(2.0, 3.0, 4.0),
            )
            self.ctx = SimpleNamespace(
                extensions={"GL_EXT_texture_compression_s3tc"},
                version_code=450,
            )
            facts["renderer_constructed"] = True
            self.provider.bind_context(
                context=self.ctx,
                framebuffer="fbo",
                gpu_gl="gpu-gl",
                device_state=self._device_state,
                sampler_cache="samplers",
                width=16,
                height=9,
            )

        def set_hud(self, **_kwargs: Any) -> None:
            return None

        def render(self, seconds: float) -> bytes:
            facts["provider_ready"] = bool(self.provider.ready)
            facts["compiler_type"] = type(self.provider.compiler).__name__
            facts["executor_type"] = type(
                getattr(self.provider.compiler, "executor", None)
            ).__name__
            frame = self.provider(seconds)
            facts["frame_returned"] = frame is not None
            return b"\x01"

        def close(self) -> None:
            facts["renderer_closed"] = True
            self.provider.dispose()

    service.ChartResourceStore = Store
    service.StageMetadataStore = MetadataStore
    service.JudgeTimingConfig = Judge
    service.LxchuLifecycle = Lifecycle
    service.ChunithmGlRenderer = Renderer
    service.unsupported_air_semantics = lambda _score: ()
    service.build_effect_scene_plan = lambda _score, _lifecycle: SimpleNamespace(
        requests=SimpleNamespace(unsupported=(), possible_resources=())
    )
    service.prepare_mixed_audio_samples = lambda *_args, **_kwargs: b"mixed"
    service.encode_rawvideo = lambda frames, out_path, **_kwargs: (
        [None for _ in frames],
        Path(out_path).write_bytes(b"spawn-video"),
    )
    service.shutil.which = lambda _name: "/fake/ffmpeg"
    return stage_gpu_compiler


def stage_worker_default_chain(
    out_path: str,
    core_pack: bytes,
    texture_pack: bytes,
    index_pack: bytes,
) -> dict[str, Any]:
    """spawn worker 内跑通默认工厂、真实 compiler、service/provider 与 executor。"""

    import awmc_chu_worker

    facts: dict[str, Any] = {"pid": os.getpid()}
    _patch_stage_worker(
        facts,
        core_pack=core_pack,
        texture_pack=texture_pack,
        index_pack=index_pack,
    )
    result = awmc_chu_worker.render_job(
        awmc_chu_worker.RenderJob(
            music_id=3,
            difficulty=3,
            cache_dir=str(Path(out_path).with_suffix(".cache")),
            out_path=out_path,
            width=16,
            height=9,
            fps=60,
            music_gain=0.8,
            sfx_gain=0.6,
            crf=20,
            preset="ultrafast",
            limit_seconds=1 / 60,
            font_path=None,
            ffmpeg="/fake/ffmpeg",
            show_stage_background=True,
            stage_texture_tier="rgba8",
            stage_uploader_factory="default",
        )
    )
    facts["video_bytes"] = Path(out_path).read_bytes()
    facts["frames"] = int(result.frames)
    facts["stage_id"] = (
        None if result.stage_diagnostics is None else result.stage_diagnostics.stage_id
    )
    facts["diagnostic_messages"] = (
        () if result.stage_diagnostics is None else result.stage_diagnostics.messages
    )
    return facts


def stage_worker_cancel_default_upload(
    marker: str,
    core_pack: bytes,
    texture_pack: bytes,
    index_pack: bytes,
) -> None:
    """在 spawn worker 内解析默认工厂并创建真实 compiler/executor 后挂起。"""

    import awmc_chu_worker

    facts: dict[str, Any] = {"pid": os.getpid()}
    _patch_stage_worker(
        facts,
        core_pack=core_pack,
        texture_pack=texture_pack,
        index_pack=index_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_service import (
        deferred_stage_uploader_factory,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation_runtime import (
        StageCleanupStack,
    )

    awmc_chu_worker._install_core_package_stubs()
    uploader = deferred_stage_uploader_factory("default")()
    cleanup = StageCleanupStack()
    uploaded = uploader(
        SimpleNamespace(
            pack=object(),
            textures=object(),
            cleanup=cleanup,
            tier="rgba8",
        )
    )
    facts["compiler_type"] = type(uploaded.stage_compiler).__name__
    facts["executor_type"] = type(
        getattr(uploaded.stage_compiler, "executor", None)
    ).__name__
    facts["executor_constructed"] = bool(facts.get("executor_constructed"))
    _write_marker(marker, **facts)
    while True:
        time.sleep(60.0)
