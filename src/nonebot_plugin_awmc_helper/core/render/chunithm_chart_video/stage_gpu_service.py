"""Stage 异步资源宿主与 ``StageGpuFrameProvider`` 的主线桥接。

此模块只连接生命周期和资源所有权，不实现 Stage shader、VAO、skin 或 render
target。上传回调负责在 ``StageUploadContext`` 所给 GL 上下文上创建纹理与具体
``StageFrameCompiler``，并通过 ``StageUploadedPresentation`` 把结果交回：

* ``stage_compiler``：已绑定上传资源的帧编译器；
* ``uploaded_textures``：逻辑纹理名到 GL texture 的映射；
* ``cube_textures``：其中属于 cubemap 的 texture 集合。

离线 ``ChunithmGlRenderer`` 没有浏览器 canvas dataset，因此公开诊断保留在
``StageGpuFrameProvider.diagnostics`` 与 ``StageDiagnosticsSnapshot`` 中。
"""

from __future__ import annotations

import json
import asyncio
import inspect
import importlib
from typing import Any, cast
from dataclasses import replace, dataclass
from collections.abc import Callable, Awaitable, Coroutine

from .stage_gpu_provider import StageGpuFrameProvider
from .stage_presentation import StageTextureSignals, StageDiagnosticsSnapshot
from .stage_presentation_runtime import (
    StageFetch,
    StageAbortSignal,
    StageUploadContext,
    StagePresentationError,
    StagePresentationState,
    StagePreparedPresentation,
    StageUploadedPresentation,
    prepare_stage_presentation,
)

StageResourceUploader = Callable[
    [StageUploadContext],
    StageUploadedPresentation | Awaitable[StageUploadedPresentation],
]
StageUploaderFactory = Callable[[], StageResourceUploader]

STAGE_TEXTURE_TIERS = ("bc", "astc", "etc2", "rgba8")
DEFAULT_STAGE_UPLOADER_FACTORY_NAME = "create_stage_resource_uploader"

_STAGE_UPLOADER_FACTORY: StageUploaderFactory | None = None


class StageGpuBackendUnavailable(RuntimeError):
    """当前安装尚未提供生产 Stage compiler 上传后端。"""


def install_stage_uploader_factory(
    factory: StageUploaderFactory | None,
) -> StageUploaderFactory | None:
    """安装进程内默认工厂，并返回旧值供测试/嵌入方恢复。"""
    global _STAGE_UPLOADER_FACTORY
    if factory is not None and not callable(factory):
        raise TypeError("Stage uploader factory 必须可调用")
    previous = _STAGE_UPLOADER_FACTORY
    _STAGE_UPLOADER_FACTORY = factory
    return previous


def _checked_factory(factory: StageUploaderFactory) -> StageUploaderFactory:
    def create() -> StageResourceUploader:
        uploader = factory()
        if not callable(uploader):
            raise TypeError("Stage uploader factory 必须返回可调用 uploader")
        return uploader

    return create


def resolve_stage_uploader_factory(
    spec: str | None = None,
) -> StageUploaderFactory:
    """解析生产或显式 ``module:attribute`` Stage uploader 工厂。

    ``None``/``"default"`` 先采用进程内注入；否则延迟导入 semantic
    ``stage_gpu_compiler`` 模块的 ``create_stage_resource_uploader``。该接口
    不在无 Stage 谱面上调用，因此 compiler 尚未安装不会影响普通谱面视频。
    """
    if spec is not None and spec != "default":
        if spec.count(":") != 1:
            raise ValueError("Stage uploader factory spec 必须为 module:attribute")
        module_name, attribute = spec.split(":", 1)
        if not module_name or not attribute:
            raise ValueError("Stage uploader factory spec 不能为空")
        try:
            module = importlib.import_module(module_name)
        except ImportError as error:
            raise StageGpuBackendUnavailable(
                f"无法导入 Stage uploader 工厂模块 {module_name}"
            ) from error
        factory = getattr(module, attribute, None)
        if not callable(factory):
            raise StageGpuBackendUnavailable(
                f"Stage uploader 工厂 {spec} 不存在或不可调用"
            )
        return _checked_factory(cast(StageUploaderFactory, factory))

    registered = _STAGE_UPLOADER_FACTORY
    if registered is not None:
        return _checked_factory(registered)
    module_name = f"{__package__}.stage_gpu_compiler"
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as error:
        if error.name == module_name:
            raise StageGpuBackendUnavailable(
                "StageFrameCompiler 生产后端尚未安装："
                f"缺少 {module_name}::{DEFAULT_STAGE_UPLOADER_FACTORY_NAME}"
            ) from error
        raise
    registered = _STAGE_UPLOADER_FACTORY
    if registered is not None:
        return _checked_factory(registered)
    factory = getattr(module, DEFAULT_STAGE_UPLOADER_FACTORY_NAME, None)
    if not callable(factory):
        raise StageGpuBackendUnavailable(
            f"{module_name} 缺少可调用的 {DEFAULT_STAGE_UPLOADER_FACTORY_NAME}()"
        )
    return _checked_factory(cast(StageUploaderFactory, factory))


def deferred_stage_uploader_factory(
    spec: str | None = None,
) -> StageUploaderFactory:
    """供 Pebble worker 传递的轻量闭包；只在真实 Stage 渲染时解析模块。"""

    def create() -> StageResourceUploader:
        return resolve_stage_uploader_factory(spec)()

    return create


def read_stage_texture_signals(gl: Any) -> StageTextureSignals:
    """从 WebGL2 或 ModernGL context 读取 BC/ASTC/ETC2 能力。"""
    get_extension = getattr(gl, "get_extension", None)
    if callable(get_extension):
        return StageTextureSignals(
            s3tc=bool(get_extension("WEBGL_compressed_texture_s3tc")),
            astc=bool(get_extension("WEBGL_compressed_texture_astc")),
            etc2=bool(get_extension("WEBGL_compressed_texture_etc")),
        )
    raw_extensions: Any = getattr(gl, "extensions", ())
    if callable(raw_extensions):
        raw_extensions = raw_extensions()
    extensions = {str(item).upper() for item in (raw_extensions or ())}
    version_code = getattr(gl, "version_code", 0)
    try:
        version = int(version_code)
    except (TypeError, ValueError):
        version = 0
    # OpenGL 4.3 核心纳入 ETC2/EAC；ARB_ES3_compatibility 提供相同兼容能力。
    etc2 = (
        version >= 430
        or any("ES3_COMPATIBILITY" in item for item in extensions)
        or any("TEXTURE_COMPRESSION_ETC" in item for item in extensions)
        or any("COMPRESSED_ETC2" in item for item in extensions)
    )
    return StageTextureSignals(
        s3tc=any(
            "TEXTURE_COMPRESSION_S3TC" in item or item == "GL_S3_S3TC"
            for item in extensions
        ),
        astc=any("TEXTURE_COMPRESSION_ASTC" in item for item in extensions),
        etc2=etc2,
    )


def stage_texture_signals_for_tier(
    signals: StageTextureSignals,
    tier: str | None,
) -> StageTextureSignals:
    """应用 caller 的显式纹理档；未指定时保留设备探测结果。"""
    if tier is None:
        return signals
    if tier not in STAGE_TEXTURE_TIERS:
        raise ValueError(f"Stage texture tier 必须是 bc/astc/etc2/rgba8，收到 {tier!r}")
    return StageTextureSignals(
        s3tc=tier == "bc",
        astc=tier == "astc",
        etc2=tier == "etc2",
    )


@dataclass(frozen=True, slots=True)
class StageFetchResponse:
    """同步资源存储适配到页面 fetch 协议的响应。"""

    status: int
    body: bytes

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    async def json(self) -> Any:
        return json.loads(self.body)

    async def array_buffer(self) -> bytes:
        return self.body


class StoreStageFetch:
    """用 ``ChartResourceStore.fetch`` 的同步缓存实现异步 ``StageFetch``。

    ``ChartResourceStore`` 是同步 I/O；每次请求放进工作线程，保持 Stage core 与
    纹理档并发下载。取消信号在进入和离开工作线程时都检查，但正在执行的同步
    HTTP 请求不能被强制中断。
    """

    def __init__(
        self,
        fetch: Callable[[str], bytes],
    ) -> None:
        self._fetch = fetch

    async def __call__(
        self,
        url: str,
        *,
        signal: StageAbortSignal,
    ) -> StageFetchResponse:
        from .resources import ChartVideoResourceError

        signal.throw_if_aborted()
        try:
            body = await asyncio.to_thread(self._fetch, url)
        except ChartVideoResourceError as error:
            if error.status_code is None:
                raise
            signal.throw_if_aborted()
            return StageFetchResponse(error.status_code, b"")
        signal.throw_if_aborted()
        return StageFetchResponse(200, bytes(body))


@dataclass(slots=True)
class _StageCanvas:
    width: int
    height: int


@dataclass(slots=True)
class StageGpuPresentationDevice:
    """把主 renderer 的 GL 上下文适配为 ``with_presentation`` 设备。"""

    gl: Any
    width: int
    height: int
    invalidate: Callable[[], None] | None = None

    @property
    def canvas(self) -> _StageCanvas:
        return _StageCanvas(self.width, self.height)

    def mark_resources_unknown(self) -> None:
        if self.invalidate is not None:
            self.invalidate()


@dataclass(slots=True)
class StageGpuPresentationScene:
    """页面 ``prepareStagePresentation`` 所需的最小 FrameSurface 场景适配。"""

    device: StageGpuPresentationDevice
    background_renderer: Any | None = None

    def with_presentation(self, action: Callable[[Any], Any]) -> Any:
        return action(self.device)

    def set_background_renderer(self, renderer: Any | None) -> None:
        self.background_renderer = renderer


@dataclass(frozen=True, slots=True)
class StageGpuBackgroundRenderer:
    """页面 FrameHost 背景回调；离线 renderer 直接调用 provider。"""

    provider: StageGpuFrameProvider

    def __call__(
        self,
        seconds: float,
        device: Any | None = None,
        reset_history: bool = False,
        take_field_effects: Callable[[], Any] | None = None,
    ) -> bool:
        if reset_history:
            self.provider.reset_history()
        frame = self.provider(float(seconds))
        return bool(frame is not None and (frame.draws or frame.mirror is not None))


@dataclass(slots=True)
class StageGpuPresentationHandle:
    """一次已上传 Stage 会话；detach 同步释放 compiler 与上传资源。"""

    prepared: StagePreparedPresentation
    provider: StageGpuFrameProvider
    _detached: bool = False

    @property
    def ready(self) -> bool:
        return self.prepared.ready and self.provider.ready

    @property
    def stage_id(self) -> int | None:
        return self.prepared.stage_id

    @property
    def background_renderer(self) -> Any | None:
        return self.prepared.background_renderer

    @property
    def diagnostics(self) -> StageDiagnosticsSnapshot:
        return self.provider.diagnostics.read()

    def detach(self) -> None:
        if self._detached:
            return
        self._detached = True
        try:
            self.provider.detach_presentation()
        finally:
            self.prepared.detach()

    def dispose(self) -> None:
        self.detach()


async def prepare_stage_gpu_presentation(
    *,
    state: StagePresentationState,
    scene: StageGpuPresentationScene,
    provider: StageGpuFrameProvider,
    stage: Any,
    signal: StageAbortSignal,
    fetch: StageFetch,
    upload_resources: StageResourceUploader,
    current_url: str = "https://preview.test/",
    device_signals: Any = None,
    set_divider_color: Callable[[int], None] | None = None,
    read_stage_pack: Callable[[bytes], Any] | None = None,
    read_texture_pack: Callable[[bytes, str], Any] | None = None,
) -> StageGpuPresentationHandle:
    """加载并上传 Stage，再把上传返回的 compiler/纹理挂到真实 provider。"""
    background = StageGpuBackgroundRenderer(provider)

    async def upload(
        context: StageUploadContext,
    ) -> StageUploadedPresentation:
        uploaded = upload_resources(context)
        if inspect.isawaitable(uploaded):
            uploaded = await uploaded
        if uploaded is None:
            uploaded = StageUploadedPresentation()
        if not isinstance(uploaded, StageUploadedPresentation):
            raise TypeError("Stage 上传回调必须返回 StageUploadedPresentation")
        if uploaded.background_renderer is None:
            uploaded = replace(
                uploaded,
                background_renderer=background,
            )
        return uploaded

    kwargs: dict[str, Any] = {
        "state": state,
        "scene": scene,
        "stage": stage,
        "signal": signal,
        "fetch": fetch,
        "current_url": current_url,
        "device_signals": device_signals,
        "set_divider_color": set_divider_color,
        "upload_resources": upload,
    }
    if read_stage_pack is not None:
        kwargs["read_stage_pack"] = read_stage_pack
    if read_texture_pack is not None:
        kwargs["read_texture_pack"] = read_texture_pack
    prepared = await prepare_stage_presentation(**kwargs)
    handle = StageGpuPresentationHandle(prepared=prepared, provider=provider)
    if not prepared.ready:
        return handle
    if prepared.pack is None or prepared.uploaded_textures is None:
        prepared.detach()
        raise StagePresentationError("Stage 上传缺少 pack 或纹理映射")
    if prepared.stage_compiler is None:
        prepared.detach()
        raise StagePresentationError("Stage 上传回调未返回 StageFrameCompiler")
    try:
        provider.attach_presentation(
            pack=prepared.pack,
            textures=prepared.uploaded_textures,
            compiler=prepared.stage_compiler,
            cube_textures=prepared.cube_textures,
        )
    except BaseException:
        prepared.detach()
        raise
    return handle


def run_stage_gpu_presentation(
    coroutine_factory: Callable[
        [],
        Coroutine[Any, Any, StageGpuPresentationHandle],
    ],
) -> StageGpuPresentationHandle:
    """在同步 worker 中运行异步 Stage 上传。

    GL 上下文属于创建它的线程；若当前线程已有运行中的事件循环，不能用
    ``asyncio.run`` 或搬到工作线程，否则上传回调会访问错误线程的 GL 状态。
    此入口因此显式拒绝嵌套事件循环。
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine_factory())
    raise RuntimeError("Stage 同步上传不能在线程已有事件循环时运行")


__all__ = [
    "DEFAULT_STAGE_UPLOADER_FACTORY_NAME",
    "STAGE_TEXTURE_TIERS",
    "StageFetchResponse",
    "StageGpuBackendUnavailable",
    "StageGpuBackgroundRenderer",
    "StageGpuPresentationDevice",
    "StageGpuPresentationHandle",
    "StageGpuPresentationScene",
    "StageResourceUploader",
    "StageUploaderFactory",
    "StoreStageFetch",
    "deferred_stage_uploader_factory",
    "install_stage_uploader_factory",
    "prepare_stage_gpu_presentation",
    "read_stage_texture_signals",
    "resolve_stage_uploader_factory",
    "run_stage_gpu_presentation",
    "stage_texture_signals_for_tier",
]
