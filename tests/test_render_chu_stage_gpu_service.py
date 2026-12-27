# ruff: noqa: E501
"""Stage 异步上传桥接与 ``service.py`` 主线接线回归。"""

from __future__ import annotations

import json
import struct
import asyncio
from types import SimpleNamespace
from typing import Any, ClassVar
from pathlib import Path
from collections.abc import Callable
from typing_extensions import Self

import numpy as np
import pytest

STAGE_INDEX_URL = "https://assets.test/stage-indexes/stages.json"
STAGE_CORE_URL = "https://assets.test/stage-objects/11.bin"
STAGE_TEXTURE_URL = "https://assets.test/stage-indexes/11-textures.bin"


def _graph_container() -> bytes:
    virtual_size = 0x200
    virtual = bytearray(virtual_size)

    def u32(offset: int, value: int) -> None:
        struct.pack_into("<I", virtual, offset, value & 0xFFFFFFFF)

    def i32(offset: int, value: int) -> None:
        struct.pack_into("<i", virtual, offset, value)

    virtual[0:4] = b"AFNC"
    u32(4, 0)
    u32(8, 0x20)
    payload = 0x20
    u32(payload, 0x77ED9BB9)
    u32(payload + 4, 0x80)
    u32(payload + 12, 1)
    root = 0x80
    u32(root, 3)
    i32(root + 4, 1)
    u32(root + 8, 8)
    i32(root + 0x14, 1)
    i32(root + 0x18, 1)
    i32(root + 0x1C, 4)
    i32(root + 0x20, 9)
    i32(root + 0x28, -1)
    i32(root + 0x2C, 6)
    i32(root + 0x30, 2)
    i32(root + 0x34, 0)
    u32(root + 0x44, 0)
    controller = 0x100
    parameters = 0x120
    u32(controller, 3)
    u32(parameters, 0)
    pointers = {
        0x24: root,
        payload + 4: root,
        root + 0x38: controller,
        controller + 4: parameters,
    }
    span_count = 1
    pointer_items = sorted(pointers.items())
    payload_offset = 24 + span_count * 8 + len(pointer_items) * 8
    output = bytearray(payload_offset + len(virtual))
    output[:8] = b"CHSTGR01"
    struct.pack_into("<III", output, 8, virtual_size, span_count, len(pointer_items))
    struct.pack_into("<II", output, 24, 0, virtual_size)
    at = 24 + span_count * 8
    for site, target in pointer_items:
        struct.pack_into("<II", output, at, site, target)
        at += 8
    output[payload_offset:] = virtual
    return bytes(output)


def _chunpack(
    engine: str, entries: list[dict[str, Any]], payloads: list[bytes]
) -> bytes:
    payload_offset = 12
    index_entries: list[dict[str, Any]] = []
    index = b""
    for _ in range(4):
        index_entries = []
        at = payload_offset
        for item, payload in zip(entries, payloads):
            index_entries.append(
                {
                    **item,
                    "offset": at,
                    "length": len(payload),
                }
            )
            at += len(payload)
        index = json.dumps(
            {
                "version": 1,
                "engine": engine,
                "entries": index_entries,
            },
            separators=(",", ":"),
        ).encode()
        next_offset = 12 + len(index)
        if next_offset == payload_offset:
            break
        payload_offset = next_offset
    body = bytearray().join(payloads)
    return b"CHUNPACK" + struct.pack("<I", len(index)) + index + bytes(body)


def _stage_core_pack() -> bytes:
    graph = _graph_container()
    meta = {
        "id": 11,
        "dataName": "stage000011",
        "name": "TEST STAGE",
        "notesFieldLine": {"id": 7, "str": "SkyBlue"},
        "files": [
            {
                "role": "base",
                "name": "base",
                "bytes": len(graph),
                "graph": "graphs/base",
                "resources": [],
            },
            {
                "role": "field",
                "name": "field",
                "bytes": len(graph),
                "graph": "graphs/field",
                "resources": [],
            },
        ],
        "textures": {},
        "nodeTypes": [],
        "motionTypes": [],
    }
    meta_bytes = json.dumps(meta, separators=(",", ":")).encode()
    return _chunpack(
        "chunithm-stage",
        [
            {"name": "meta", "kind": "stage"},
            {"name": "graphs/base", "kind": "stage"},
            {"name": "graphs/field", "kind": "stage"},
        ],
        [meta_bytes, graph, graph],
    )


def _stage_texture_pack() -> bytes:
    return _chunpack("chunithm-stage", [], [])


def _stage_index() -> bytes:
    return json.dumps(
        {
            "engine": "chunithm-stage",
            "fieldOptions": [{"label": "0", "state": 1}],
            "stages": {
                "11": {
                    "name": "TEST STAGE",
                    "core": STAGE_CORE_URL,
                    "bytes": len(_stage_core_pack()),
                    "tiers": {"rgba8": "11-textures.bin"},
                }
            },
        }
    ).encode()


class _Compiler:
    def __init__(self, events: list[str], name: str = "compiler") -> None:
        self.events = events
        self.name = name
        self.bindings: list[dict[str, Any]] = []
        self.disposed = 0

    def bind_context(self, **kwargs: Any) -> None:
        self.bindings.append(kwargs)
        self.events.append(f"{self.name}:bind")

    def compile_frame(self, _request: Any) -> Any:
        raise AssertionError("测试只验证 provider 生命周期，不进入 GPU 编译")

    def dispose(self) -> None:
        self.disposed += 1
        self.events.append(f"{self.name}:dispose")


def _pending_provider(
    *,
    visible: bool = True,
    camera: Any = None,
    effect_position: Any = None,
) -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_provider import (
        StageGpuFrameProvider,
    )

    camera = camera or SimpleNamespace(
        camera_a=np.eye(4, dtype=np.float32).reshape(-1),
        camera_b=np.eye(4, dtype=np.float32).reshape(-1),
        view_projection=np.eye(4, dtype=np.float32).reshape(-1),
        stage_environment={
            "eye": (0.0, 57.0, 44.0),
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
        eye=(0.0, 57.0, 44.0),
    )
    effect_position = effect_position or camera.eye
    provider = StageGpuFrameProvider(
        read_camera=lambda _seconds, _width, _height: camera,
        read_effect_position=lambda _seconds, _width, _height: effect_position,
        read_visible=lambda: visible,
        read_field_value=lambda: "0",
        read_field_options=lambda: (),
    )
    provider.bind_context(
        context=object(),
        framebuffer=object(),
        gpu_gl=object(),
        device_state=object(),
        sampler_cache=object(),
        width=16,
        height=9,
    )
    return provider


def _uploader(
    events: list[str],
    compiler: _Compiler,
) -> Callable[[Any], Any]:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation_runtime import (
        StageUploadedPresentation,
    )

    def upload(context: Any) -> StageUploadedPresentation:
        events.append("upload")
        assert context.pack.meta.id == 11
        assert context.tier == "rgba8"
        assert context.textures.engine == "chunithm-stage"
        context.cleanup.push(lambda: events.append("textures:release"))
        return StageUploadedPresentation(
            stage_compiler=compiler,
            uploaded_textures={"tex/background": object()},
            cube_textures=(),
        )

    return upload


@pytest.mark.asyncio
async def test_prepare_stage_gpu_presentation_attaches_provider_after_upload():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_service import (
        StageFetchResponse,
        StageGpuPresentationScene,
        StageGpuBackgroundRenderer,
        StageGpuPresentationDevice,
        prepare_stage_gpu_presentation,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StageTextureSignals,
        StagePresentationState,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation_runtime import (
        StageAbortSignal,
    )

    events: list[str] = []
    invalidated: list[str] = []
    compiler = _Compiler(events)
    provider = _pending_provider()
    scene = StageGpuPresentationScene(
        StageGpuPresentationDevice(
            gl=object(),
            width=16,
            height=9,
            invalidate=lambda: (invalidated.append("mark"), events.append("mark")),
        )
    )
    state = StagePresentationState(
        "https://assets.test/stage-indexes/",
        show_background=True,
    )
    pack = _stage_core_pack()
    texture_pack = _stage_texture_pack()
    uploader = _uploader(events, compiler)

    async def fetch(url: str, *, signal: StageAbortSignal) -> StageFetchResponse:
        if url == STAGE_INDEX_URL:
            return StageFetchResponse(200, _stage_index())
        if url == STAGE_CORE_URL:
            return StageFetchResponse(200, pack)
        if url == STAGE_TEXTURE_URL:
            return StageFetchResponse(200, texture_pack)
        raise AssertionError(url)

    handle = await prepare_stage_gpu_presentation(
        state=state,
        scene=scene,
        provider=provider,
        stage=11,
        signal=StageAbortSignal(),
        fetch=fetch,
        upload_resources=uploader,
        current_url="https://assets.test/",
        device_signals=StageTextureSignals(),
        read_stage_pack=lambda _data: __import__(
            "nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_pack",
            fromlist=["read_stage_pack"],
        ).read_stage_pack(pack),
        read_texture_pack=lambda _data, _engine: __import__(
            "nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack",
            fromlist=["read_pack"],
        ).read_pack(texture_pack, expected_engine="chunithm-stage"),
    )

    assert handle.ready, state.error
    assert handle.stage_id == 11
    assert provider.ready
    assert provider.diagnostics.read().stage_id == 11
    assert isinstance(handle.background_renderer, StageGpuBackgroundRenderer)
    assert scene.background_renderer is handle.background_renderer
    assert invalidated == ["mark"]
    assert events == ["upload", "mark", "compiler:bind"]
    assert compiler.bindings[0]["width"] == 16
    assert compiler.bindings[0]["height"] == 9

    handle.detach()
    assert not handle.ready
    assert not provider.ready
    assert compiler.disposed == 1
    assert events == [
        "upload",
        "mark",
        "compiler:bind",
        "compiler:dispose",
        "textures:release",
        "mark",
    ]
    handle.dispose()
    assert compiler.disposed == 1


@pytest.mark.asyncio
async def test_prepare_stage_gpu_presentation_cancel_does_not_upload_or_attach():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_service import (
        StageFetchResponse,
        StageGpuPresentationScene,
        StageGpuPresentationDevice,
        prepare_stage_gpu_presentation,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StageTextureSignals,
        StagePresentationState,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation_runtime import (
        StageAbortSignal,
    )

    events: list[str] = []
    provider = _pending_provider()
    scene = StageGpuPresentationScene(
        StageGpuPresentationDevice(gl=object(), width=16, height=9)
    )
    state = StagePresentationState("https://assets.test/stage-indexes/")
    signal = StageAbortSignal()
    started = asyncio.Event()
    uploads = 0

    async def fetch(url: str, *, signal: StageAbortSignal) -> StageFetchResponse:
        nonlocal uploads
        if url == STAGE_INDEX_URL:
            return StageFetchResponse(200, _stage_index())
        started.set()
        await signal.wait()
        raise asyncio.CancelledError

    def uploader(_context: Any) -> Any:
        nonlocal uploads
        uploads += 1
        raise AssertionError("cancelled Stage must not upload")

    task = asyncio.create_task(
        prepare_stage_gpu_presentation(
            state=state,
            scene=scene,
            provider=provider,
            stage=11,
            signal=signal,
            fetch=fetch,
            upload_resources=uploader,
            device_signals=StageTextureSignals(),
            read_stage_pack=lambda _data: _stage_core_pack(),
            read_texture_pack=lambda _data, _engine: _stage_texture_pack(),
        )
    )
    await asyncio.wait_for(started.wait(), 1)
    signal.abort()
    handle = await task
    assert not handle.ready
    assert uploads == 0
    assert not provider.ready
    assert provider.diagnostics.read().messages == ()
    assert scene.background_renderer is None
    assert events == []


@pytest.mark.asyncio
async def test_prepare_stage_gpu_presentation_rejects_missing_compiler_and_cleans_up():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_service import (
        StageFetchResponse,
        StageGpuPresentationScene,
        StageGpuPresentationDevice,
        prepare_stage_gpu_presentation,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StagePresentationError,
        StagePresentationState,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation_runtime import (
        StageAbortSignal,
        StageUploadedPresentation,
    )

    events: list[str] = []
    provider = _pending_provider()
    scene = StageGpuPresentationScene(
        StageGpuPresentationDevice(gl=object(), width=16, height=9)
    )
    state = StagePresentationState("https://assets.test/stage-indexes/")

    async def fetch(url: str, *, signal: StageAbortSignal) -> StageFetchResponse:
        if url == STAGE_INDEX_URL:
            return StageFetchResponse(200, _stage_index())
        if url == STAGE_CORE_URL:
            return StageFetchResponse(200, _stage_core_pack())
        return StageFetchResponse(200, _stage_texture_pack())

    def uploader(context: Any) -> StageUploadedPresentation:
        context.cleanup.push(lambda: events.append("upload:cleanup"))
        return StageUploadedPresentation(uploaded_textures={})

    with pytest.raises(StagePresentationError, match="StageFrameCompiler"):
        await prepare_stage_gpu_presentation(
            state=state,
            scene=scene,
            provider=provider,
            stage=11,
            signal=StageAbortSignal(),
            fetch=fetch,
            upload_resources=uploader,
            read_stage_pack=lambda _data: _stage_core_pack(),
            read_texture_pack=lambda _data, _engine: _stage_texture_pack(),
        )
    assert not provider.ready
    assert scene.background_renderer is None
    assert events == ["upload:cleanup"]


class _Store:
    core = _stage_core_pack()
    texture = _stage_texture_pack()
    fetched: ClassVar[list[str]] = []
    instances: ClassVar[list["_Store"]] = []

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir
        self.closed = 0
        self.__class__.instances.append(self)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        self.closed += 1

    def engine(self, **_kwargs: Any) -> Any:
        return SimpleNamespace(
            manifest=SimpleNamespace(
                release="test",
                base_url="https://assets.test/engine/",
                stage_url="https://assets.test/stage-indexes/",
            ),
            judge_timing=b"",
            effects=None,
            fingerprint="assets-fingerprint",
        )

    def chart(self, _music_id: int) -> str:
        return """
&format=lxchu/1
&title=STAGE TEST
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
        self.__class__.fetched.append(url)
        if url == STAGE_INDEX_URL:
            return _stage_index()
        if url == STAGE_CORE_URL:
            return self.__class__.core
        if url == STAGE_TEXTURE_URL:
            return self.__class__.texture
        raise AssertionError(url)


def test_service_wires_real_provider_under_show_stage_background(monkeypatch, tmp_path):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import service
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_provider import (
        StageGpuFrameProvider,
    )

    _Store.fetched = []
    _Store.instances = []
    events: list[str] = []
    renderer_records: list[Any] = []

    class _DeviceState:
        def invalidate(self) -> None:
            events.append("device-state:invalidate")

    class _Renderer:
        def __init__(self, *_args: Any, **kwargs: Any) -> None:
            self.provider = kwargs.get("stage_frame_provider")
            self.ctx = object()
            self._device_state = _DeviceState()
            self._field_camera = SimpleNamespace(
                camera_a=np.eye(4, dtype=np.float32).reshape(-1),
                camera_b=np.eye(4, dtype=np.float32).reshape(-1),
                view_projection=np.eye(4, dtype=np.float32).reshape(-1),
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
            self.closed = 0
            renderer_records.append(self)
            if self.provider is not None:
                self.provider.bind_context(
                    context=self.ctx,
                    framebuffer="fbo",
                    gpu_gl="gpu-gl",
                    device_state=self._device_state,
                    sampler_cache="sampler-cache",
                    width=16,
                    height=9,
                )

        def set_hud(self, **_kwargs: Any) -> None:
            return None

        def render(self, seconds: float) -> bytes:
            provider = self.provider
            assert isinstance(provider, StageGpuFrameProvider)
            assert provider.ready
            incoming = provider.camera_input(seconds, 16, 9)
            assert np.array_equal(incoming["view"], self._field_camera.camera_a)
            assert np.array_equal(
                incoming["projection"],
                self._field_camera.camera_b,
            )
            assert np.array_equal(
                incoming["view_projection"],
                self._field_camera.view_projection,
            )
            assert incoming["position"] == (2.0, 3.0, 4.0)
            assert incoming["environment"]["eye"] == (2.0, 3.0, 4.0)
            events.append(f"render:{provider.visible}")
            return b"\x01"

        def close(self) -> None:
            self.closed += 1
            events.append("renderer:close")
            if self.provider is not None:
                self.provider.dispose()

    compiler = _Compiler(events, "service-compiler")
    uploader = _uploader(events, compiler)

    class _MetadataStore:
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

    class _Judge:
        autoplay_threshold_ms = 0.0

        @classmethod
        def from_bytes(cls, _raw: bytes) -> "_Judge":
            return cls()

    class _Lifecycle:
        def __init__(self, score: Any, _settings: Any) -> None:
            self.score = score
            self.hud_judgments = ()
            self.timed = ()

        def snapshot(self, _step: int) -> Any:
            return SimpleNamespace(
                hud=SimpleNamespace(score=0, combo=0),
            )

    monkeypatch.setattr(service, "ChartResourceStore", _Store)
    monkeypatch.setattr(service, "StageMetadataStore", _MetadataStore)
    monkeypatch.setattr(service, "JudgeTimingConfig", _Judge)
    monkeypatch.setattr(service, "LxchuLifecycle", _Lifecycle)
    monkeypatch.setattr(service, "ChunithmGlRenderer", _Renderer)
    monkeypatch.setattr(service, "unsupported_air_semantics", lambda _score: ())
    monkeypatch.setattr(
        service,
        "build_effect_scene_plan",
        lambda _score, _lifecycle: SimpleNamespace(
            requests=SimpleNamespace(unsupported=(), possible_resources=())
        ),
    )
    monkeypatch.setattr(
        service,
        "prepare_mixed_audio_samples",
        lambda *_args, **_kwargs: b"mixed",
    )

    def encode(frames: Any, out_path: Path, **_kwargs: Any) -> None:
        count = 0
        for _frame in frames:
            count += 1
        assert count == 2
        out_path.write_bytes(b"video")

    monkeypatch.setattr(service, "encode_rawvideo", encode)
    monkeypatch.setattr(service.shutil, "which", lambda _name: "/fake/ffmpeg")

    result = service.render_chunithm_chart_video(
        music_id=1,
        difficulty=3,
        cache_dir=tmp_path / "cache",
        out_path=tmp_path / "out.mp4",
        options=service.ChartVideoOptions(
            width=16,
            height=9,
            limit_seconds=2 / 60,
            show_stage_background=True,
        ),
        stage_upload_resources=uploader,
    )

    assert result.path.exists()
    assert result.stage_diagnostics is not None
    assert result.stage_diagnostics.stage_id == 11
    assert result.stage_diagnostics.messages == ()
    assert len(renderer_records) == 1
    assert isinstance(renderer_records[0].provider, StageGpuFrameProvider)
    assert renderer_records[0].closed == 1
    assert compiler.bindings[0]["context"] is renderer_records[0].ctx
    assert compiler.disposed == 1
    assert _Store.fetched == [
        STAGE_INDEX_URL,
        STAGE_CORE_URL,
        STAGE_TEXTURE_URL,
    ]
    assert events.index("upload") < events.index("device-state:invalidate")
    assert events.index("device-state:invalidate") < events.index(
        "service-compiler:bind"
    )
    assert events.index("service-compiler:bind") < events.index("render:True")
    assert events[-4:] == [
        "renderer:close",
        "service-compiler:dispose",
        "textures:release",
        "device-state:invalidate",
    ]


def test_service_show_stage_background_false_keeps_upload_lifecycle_without_draw(
    monkeypatch,
    tmp_path,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import service
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_provider import (
        StageGpuFrameProvider,
    )

    events: list[str] = []
    renderer_records: list[Any] = []

    class _DeviceState:
        def invalidate(self) -> None:
            return None

    class _Renderer:
        def __init__(self, *_args: Any, **kwargs: Any) -> None:
            self.provider = kwargs["stage_frame_provider"]
            self.ctx = object()
            self._device_state = _DeviceState()
            self._field_camera = SimpleNamespace(
                eye=(2.0, 3.0, 4.0),
                camera_a=np.eye(4, dtype=np.float32).reshape(-1),
                camera_b=np.eye(4, dtype=np.float32).reshape(-1),
                view_projection=np.eye(4, dtype=np.float32).reshape(-1),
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
            )
            renderer_records.append(self)
            self.provider.bind_context(
                context=self.ctx,
                framebuffer="fbo",
                gpu_gl="gpu",
                device_state=self._device_state,
                sampler_cache="samplers",
                width=16,
                height=9,
            )

        def set_hud(self, **_kwargs: Any) -> None:
            return None

        def render(self, seconds: float) -> bytes:
            assert isinstance(self.provider, StageGpuFrameProvider)
            assert self.provider.ready
            assert not self.provider.visible
            assert self.provider(seconds) is None
            events.append("render:hidden")
            return b"\x02"

        def close(self) -> None:
            events.append("renderer:close")
            self.provider.dispose()

    compiler = _Compiler(events, "hidden-compiler")
    uploader = _uploader(events, compiler)
    _Store.fetched = []
    _Store.instances = []

    class _MetadataStore:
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

    class _Judge:
        autoplay_threshold_ms = 0.0

        @classmethod
        def from_bytes(cls, _raw: bytes) -> "_Judge":
            return cls()

    class _Lifecycle:
        def __init__(self, score: Any, _settings: Any) -> None:
            self.score = score
            self.hud_judgments = ()
            self.timed = ()

        def snapshot(self, _step: int) -> Any:
            return SimpleNamespace(
                hud=SimpleNamespace(score=0, combo=0),
            )

    monkeypatch.setattr(service, "ChartResourceStore", _Store)
    monkeypatch.setattr(service, "StageMetadataStore", _MetadataStore)
    monkeypatch.setattr(service, "JudgeTimingConfig", _Judge)
    monkeypatch.setattr(service, "LxchuLifecycle", _Lifecycle)
    monkeypatch.setattr(service, "ChunithmGlRenderer", _Renderer)
    monkeypatch.setattr(service, "unsupported_air_semantics", lambda _score: ())
    monkeypatch.setattr(
        service,
        "build_effect_scene_plan",
        lambda _score, _lifecycle: SimpleNamespace(
            requests=SimpleNamespace(unsupported=(), possible_resources=())
        ),
    )
    monkeypatch.setattr(
        service,
        "prepare_mixed_audio_samples",
        lambda *_args, **_kwargs: b"mixed",
    )
    monkeypatch.setattr(
        service,
        "encode_rawvideo",
        lambda frames, out_path, **_kwargs: (
            [None for _ in frames],
            out_path.write_bytes(b"hidden-video"),
        ),
    )
    monkeypatch.setattr(service.shutil, "which", lambda _name: "/fake/ffmpeg")

    result = service.render_chunithm_chart_video(
        music_id=1,
        difficulty=3,
        cache_dir=tmp_path / "cache",
        out_path=tmp_path / "hidden.mp4",
        options=service.ChartVideoOptions(
            width=16,
            height=9,
            limit_seconds=1 / 60,
            show_stage_background=False,
        ),
        stage_upload_resources=uploader,
    )

    assert result.stage_diagnostics is not None
    assert result.stage_diagnostics.messages == ()
    assert events.count("render:hidden") == 1
    assert compiler.disposed == 1
    assert "upload" in events
    assert "textures:release" in events
