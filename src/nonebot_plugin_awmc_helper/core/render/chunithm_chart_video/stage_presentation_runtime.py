"""Stage 页面资源加载与 warm 节流的无 GL 宿主实现。

对应落雪页面 ``rendering/stage.ts::prepareStagePresentation`` 及
``useStagePresentation`` 中可独立测试的生命周期。网络、presentation device、
纹理上传和后端资源创建全部通过参数注入，从而生产环境可接 httpx/ModernGL，
默认测试不依赖网络与 GL。
"""

from __future__ import annotations

import math
import asyncio
import inspect
from typing import Any, Protocol
from dataclasses import dataclass
from collections.abc import Mapping, Callable, Sequence, Awaitable

from .pack import Pack, read_pack
from .stage_pack import STAGE_ENGINE, StagePack, read_stage_pack
from .stage_clock import stage_frame_for_seconds
from .stage_presentation import (
    StageIndex,
    StageIndexEntry,
    StageTextureSignals,
    StagePresentationError,
    StagePresentationState,
    stage_asset_url,
    parse_stage_index,
    select_stage_record,
    stage_asset_request,
    stage_pack_http_error,
    stage_index_http_error,
)


class StageAbortSignal:
    """最小 AbortSignal 语义，供 fetch 注入层监听与等待取消。"""

    __slots__ = (
        "_aborted",
        "_listeners",
        "_next_id",
        "_reason",
        "_waiters",
    )

    def __init__(self) -> None:
        self._aborted = False
        self._reason: object | None = None
        self._listeners: dict[int, Callable[[], None]] = {}
        self._waiters: list[asyncio.Future[object | None]] = []
        self._next_id = 0

    @property
    def aborted(self) -> bool:
        return self._aborted

    @property
    def reason(self) -> object | None:
        return self._reason

    def subscribe(self, callback: Callable[[], None]) -> Callable[[], None]:
        if self._aborted:
            callback()
            return lambda: None
        identifier = self._next_id
        self._next_id += 1
        self._listeners[identifier] = callback

        def unsubscribe() -> None:
            self._listeners.pop(identifier, None)

        return unsubscribe

    def abort(self, reason: object | None = None) -> None:
        if self._aborted:
            return
        self._aborted = True
        self._reason = reason
        callbacks = tuple(self._listeners.values())
        self._listeners.clear()
        for callback in callbacks:
            callback()
        waiters = tuple(self._waiters)
        self._waiters.clear()
        for waiter in waiters:
            if not waiter.done():
                waiter.set_result(reason)

    def throw_if_aborted(self) -> None:
        if self._aborted:
            raise StagePresentationAborted(self._reason)

    async def wait(self) -> object | None:
        if self._aborted:
            return self._reason
        loop = asyncio.get_running_loop()
        waiter: asyncio.Future[object | None] = loop.create_future()
        self._waiters.append(waiter)
        try:
            return await waiter
        finally:
            try:
                self._waiters.remove(waiter)
            except ValueError:
                pass


@dataclass(frozen=True, slots=True)
class _FetchResponse:
    status: int
    body: Any

    async def json(self) -> Any:
        return self.body

    async def array_buffer(self) -> bytes:
        return bytes(self.body)


class StageAbortError(RuntimeError):
    """fetch 实现可抛出的标准取消异常。"""


class StagePresentationAborted(StageAbortError):
    """宿主内部把取消与普通加载错误区分开。"""


class StageFetchResponse(Protocol):
    def json(self) -> Awaitable[Mapping[str, Any]]: ...

    def array_buffer(self) -> Awaitable[bytes]: ...


StageFetch = Callable[..., Awaitable[Any]]


def _response_status(response: Any) -> int:
    value = getattr(response, "status", None)
    if value is None:
        value = getattr(response, "status_code", 0)
    return int(value)


def _response_ok(response: Any) -> bool:
    value = getattr(response, "ok", None)
    if isinstance(value, bool):
        return value
    if callable(value):
        return bool(value())
    status = _response_status(response)
    return 200 <= status < 300


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


class StageCleanupStack:
    """后进先出资源释放栈；与页面释放闭包的包裹顺序一致。"""

    __slots__ = ("_items", "_released")

    def __init__(self) -> None:
        self._items: list[Callable[[], None]] = []
        self._released = False

    def push(self, callback: Callable[[], None]) -> None:
        if self._released:
            raise RuntimeError("Stage cleanup stack 已释放")
        self._items.append(callback)

    def __len__(self) -> int:
        return len(self._items)

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        failure: Exception | None = None
        while self._items:
            callback = self._items.pop()
            try:
                callback()
            except Exception as error:
                if failure is None:
                    failure = error
        if failure is not None:
            raise failure


@dataclass(frozen=True, slots=True)
class StageUploadContext:
    """上传阶段拿到的已解析资源与资源释放栈。"""

    device: Any
    gl: Any
    index: StageIndex
    record: StageIndexEntry
    tier: str
    pack: StagePack
    textures: Pack
    cleanup: StageCleanupStack


@dataclass(frozen=True, slots=True)
class StageUploadedPresentation:
    """上传回调的返回值；资源释放由 ``StageUploadContext.cleanup`` 管理。"""

    background_renderer: Callable[..., Any] | None = None
    stage_compiler: Any | None = None
    uploaded_textures: Mapping[str, Any] | None = None
    cube_textures: tuple[Any, ...] = ()


@dataclass(slots=True)
class StagePreparedPresentation:
    stage_id: int | None = None
    tier: str | None = None
    pack: StagePack | None = None
    textures: Pack | None = None
    device: Any | None = None
    background_renderer: Any | None = None
    stage_compiler: Any | None = None
    uploaded_textures: Mapping[str, Any] | None = None
    cube_textures: tuple[Any, ...] = ()
    _ready: bool = False
    _detach: Callable[[], None] = lambda: None

    @property
    def ready(self) -> bool:
        return self._ready

    def detach(self) -> None:
        self._detach()

    def __call__(self) -> None:
        self.detach()


async def _await_tasks(
    factories: Sequence[Callable[[], Awaitable[Any]]],
    *,
    abort_signal: StageAbortSignal,
    abort_loading: Callable[[], None],
) -> list[Any]:
    tasks = [asyncio.ensure_future(factory()) for factory in factories]
    abort_waiter = asyncio.ensure_future(abort_signal.wait())
    pending: set[asyncio.Future[Any]] = set(tasks)
    pending.add(abort_waiter)
    try:
        while not all(task.done() for task in tasks):
            if abort_signal.aborted:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                raise StagePresentationAborted(abort_signal.reason)
            done, _ = await asyncio.wait(
                pending,
                return_when=asyncio.FIRST_COMPLETED,
            )
            pending.difference_update(done)
            if abort_waiter in done:
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                raise StagePresentationAborted(abort_signal.reason)
            for task in tasks:
                if not task.done():
                    continue
                if task.cancelled():
                    continue
                error = task.exception()
                if error is None:
                    continue
                abort_loading()
                for other in tasks:
                    if other is not task and not other.done():
                        other.cancel()
                await asyncio.gather(
                    *(other for other in tasks if other is not task),
                    return_exceptions=True,
                )
                raise error
        for task in tasks:
            if task.cancelled():
                raise StagePresentationAborted(abort_signal.reason)
        return [task.result() for task in tasks]
    finally:
        if not abort_waiter.done():
            abort_waiter.cancel()
        await asyncio.gather(abort_waiter, return_exceptions=True)


def _with_presentation(scene: Any, action: Callable[[Any], Any]) -> Any:
    method = getattr(scene, "with_presentation", None)
    if method is None:
        method = getattr(scene, "withPresentation", None)
    if not callable(method):
        raise StagePresentationError("Stage scene 缺少 presentation 接口")
    return method(action)


def _set_background_renderer(scene: Any, renderer: Any) -> None:
    method = getattr(scene, "set_background_renderer", None)
    if method is None:
        method = getattr(scene, "setBackgroundRenderer", None)
    if not callable(method):
        raise StagePresentationError("Stage scene 缺少 background renderer 接口")
    method(renderer)


def _mark_resources_unknown(scene: Any) -> None:
    _with_presentation(
        scene,
        lambda device: (
            getattr(device, "mark_resources_unknown")()
            if hasattr(device, "mark_resources_unknown")
            else getattr(device, "markResourcesUnknown")()
        ),
    )


async def prepare_stage_presentation(
    *,
    state: StagePresentationState,
    scene: Any,
    stage: Any,
    signal: StageAbortSignal,
    fetch: StageFetch,
    current_url: str = "https://preview.test/",
    device_signals: (
        StageTextureSignals | Callable[[Any], StageTextureSignals] | None
    ) = None,
    set_divider_color: Callable[[int], None] | None = None,
    read_stage_pack: Callable[[bytes], StagePack] = read_stage_pack,
    read_texture_pack: Callable[[bytes, str], Pack] = lambda data, engine: read_pack(
        data,
        expected_engine=engine,
    ),
    upload_resources: (
        Callable[[StageUploadContext], StageUploadedPresentation] | None
    ) = None,
) -> StagePreparedPresentation:
    """准备 Stage 页面资源；返回可同步 detach 的会话句柄。"""
    base = state.base
    if base is None:
        raise StagePresentationError("Stage assets are not configured")
    token = state.begin_load()
    loading = StageAbortSignal()
    request = StageAbortSignal()
    loading.subscribe(request.abort)
    unsubscribe_parent = signal.subscribe(loading.abort)
    if signal.aborted:
        request.abort(signal.reason)
    cleanup = StageCleanupStack()
    disposed = False
    prepared = StagePreparedPresentation()

    def detach() -> None:
        nonlocal disposed
        if disposed:
            return
        disposed = True
        unsubscribe_parent()
        loading.abort()
        if not signal.aborted and state.is_current(token):
            _set_background_renderer(scene, None)
        cleanup.release()

    prepared._detach = detach

    def clear_prepared() -> None:
        prepared.stage_id = None
        prepared.tier = None
        prepared.pack = None
        prepared.textures = None
        prepared.device = None
        prepared.background_renderer = None
        prepared.stage_compiler = None
        prepared.uploaded_textures = None
        prepared.cube_textures = ()
        prepared._ready = False

    async def fetch_index() -> StageIndex:
        url = stage_asset_url(current_url, base, "stages.json")
        response = await fetch(url, signal=request)
        if not _response_ok(response):
            raise StagePresentationError(
                stage_index_http_error(_response_status(response))
            )
        body = await _maybe_await(response.json())
        return parse_stage_index(body)

    async def fetch_stage_id() -> int | None:
        value = await _maybe_await(stage)
        if value is not None and type(value) is not int:
            raise StagePresentationError("Stage id 必须是整数或 null")
        return value

    try:
        index, stage_id = await _await_tasks(
            (fetch_index, fetch_stage_id),
            abort_signal=request,
            abort_loading=loading.abort,
        )
        if signal.aborted or not state.is_current(token):
            detach()
            return prepared
        record = select_stage_record(index, stage_id)
        assert stage_id is not None
        state.update_options(index.field_options, token=token)
        device = _with_presentation(scene, lambda value: value)
        gl = getattr(device, "gl", None)
        if callable(device_signals):
            signals = device_signals(gl)
        else:
            signals = device_signals or StageTextureSignals()
        request_plan = stage_asset_request(
            index,
            stage_id,
            base,
            current_url,
            signals,
        )

        async def fetch_core() -> bytes:
            response = await fetch(
                request_plan.core_url,
                signal=request,
            )
            if not _response_ok(response):
                raise StagePresentationError(
                    stage_pack_http_error(
                        request_plan.core_url,
                        _response_status(response),
                    )
                )
            return bytes(await _maybe_await(response.array_buffer()))

        async def fetch_textures() -> bytes:
            response = await fetch(
                request_plan.texture_url,
                signal=request,
            )
            if not _response_ok(response):
                raise StagePresentationError(
                    stage_pack_http_error(
                        request_plan.texture_url,
                        _response_status(response),
                    )
                )
            return bytes(await _maybe_await(response.array_buffer()))

        core_bytes, texture_bytes = await _await_tasks(
            (fetch_core, fetch_textures),
            abort_signal=request,
            abort_loading=loading.abort,
        )
        if signal.aborted or not state.is_current(token):
            detach()
            return prepared
        pack = read_stage_pack(core_bytes)
        if set_divider_color is not None:
            set_divider_color(int(pack.meta.notes_field_line["id"]))
        textures = read_texture_pack(
            texture_bytes,
            STAGE_ENGINE,
        )
        prepared.pack = pack
        prepared.textures = textures
        prepared.tier = request_plan.tier
        prepared.device = device
        if upload_resources is not None:
            cleanup.push(
                lambda original_signal=signal: (
                    None if original_signal.aborted else _mark_resources_unknown(scene)
                )
            )
            uploaded = await _maybe_await(
                upload_resources(
                    StageUploadContext(
                        device=device,
                        gl=gl,
                        index=index,
                        record=record,
                        tier=request_plan.tier,
                        pack=pack,
                        textures=textures,
                        cleanup=cleanup,
                    )
                )
            )
            if signal.aborted or not state.is_current(token):
                detach()
                return prepared
            if uploaded is None:
                uploaded = StageUploadedPresentation()
            _mark_resources_unknown(scene)
            prepared.background_renderer = uploaded.background_renderer
            prepared.stage_compiler = uploaded.stage_compiler
            prepared.uploaded_textures = uploaded.uploaded_textures
            prepared.cube_textures = uploaded.cube_textures
            if uploaded.background_renderer is not None:
                _set_background_renderer(
                    scene,
                    uploaded.background_renderer,
                )
        prepared.stage_id = stage_id
        state.finish_load(index, stage_id, token=token)
        prepared._ready = True
        return prepared
    except (StagePresentationAborted, asyncio.CancelledError):
        detach()
        clear_prepared()
        return prepared
    except Exception as error:
        if not signal.aborted:
            state.fail_load(error, token=token)
        detach()
        clear_prepared()
        return prepared
    finally:
        unsubscribe_parent()


@dataclass(slots=True)
class StageWarmState:
    playing: bool = False
    busy: bool = False
    blocked_until_ms: float = 0.0


class StagePresentationScheduler(Protocol):
    """浏览器 timer/rAF/idleCallback 的最小可注入抽象。"""

    def now_ms(self) -> float: ...

    def set_timeout(
        self,
        delay_ms: float,
        callback: Callable[[], None],
    ) -> Any: ...

    def cancel_timeout(self, handle: Any) -> None: ...

    def request_animation_frame(
        self,
        callback: Callable[[], None],
    ) -> Any: ...

    def cancel_animation_frame(self, handle: Any) -> None: ...

    def request_idle_callback(
        self,
        callback: Callable[[float], None],
    ) -> Any | None: ...

    def cancel_idle_callback(self, handle: Any) -> None: ...


class AsyncioStageScheduler:
    """headless 环境下的默认调度器（毫秒 API）。"""

    def __init__(self, loop: asyncio.AbstractEventLoop | None = None) -> None:
        self.loop = loop or asyncio.get_running_loop()

    def now_ms(self) -> float:
        return self.loop.time() * 1000.0

    def set_timeout(
        self,
        delay_ms: float,
        callback: Callable[[], None],
    ) -> asyncio.TimerHandle:
        return self.loop.call_later(max(0.0, delay_ms) / 1000.0, callback)

    def cancel_timeout(self, handle: asyncio.TimerHandle) -> None:
        handle.cancel()

    def request_animation_frame(
        self,
        callback: Callable[[], None],
    ) -> asyncio.TimerHandle:
        return self.loop.call_later(0.001, callback)

    def cancel_animation_frame(
        self,
        handle: asyncio.TimerHandle,
    ) -> None:
        handle.cancel()

    def request_idle_callback(
        self,
        callback: Callable[[float], None],
    ) -> asyncio.TimerHandle:
        return self.loop.call_later(
            0.001,
            lambda: callback(10.0),
        )

    def cancel_idle_callback(
        self,
        handle: asyncio.TimerHandle,
    ) -> None:
        handle.cancel()


class StageWarmController:
    """按播放/忙碌状态节流 Stage rewind 预热。"""

    def __init__(
        self,
        scheduler: StagePresentationScheduler,
        read_state: Callable[[], StageWarmState],
        read_show_background: Callable[[], bool],
        *,
        on_error: Callable[[Exception], None] | None = None,
    ) -> None:
        self.scheduler = scheduler
        self._read_state = read_state
        self._read_show_background = read_show_background
        self._on_error = on_error
        self._rewind: Any | None = None
        self._warm_target = 0
        self._warmed = False
        self._timer: Any | None = None
        self._frame: Any | None = None
        self._idle: Any | None = None
        self._disposed = False

    def set_duration_seconds(self, seconds: float) -> None:
        self._warm_target = math.ceil(stage_frame_for_seconds(seconds))
        if not self._disposed and self._warm_target > 0 and self._rewind is not None:
            self.schedule()

    def bind_rewind(
        self,
        rewind: Any,
        *,
        schedule: bool = False,
    ) -> None:
        self._rewind = rewind
        if schedule:
            self.schedule()

    def schedule(self) -> None:
        if (
            self._warmed
            or self._frame is not None
            or self._idle is not None
            or self._timer is not None
            or not self._warm_target
            or self._disposed
            or self._rewind is None
        ):
            return
        state = self._read_state()
        now = self.scheduler.now_ms()
        delay = (
            50.0
            if state.busy
            else max(50.0, state.blocked_until_ms - now)
            if state.playing
            else 0.0
        )
        self._timer = self.scheduler.set_timeout(
            delay,
            self._timer_done,
        )

    def _timer_done(self) -> None:
        self._timer = None
        if self._disposed:
            return
        self._frame = self.scheduler.request_animation_frame(self._frame_done)

    def _frame_done(self) -> None:
        self._frame = None
        if self._disposed:
            return
        self._idle = self.scheduler.request_idle_callback(self._idle_done)
        if self._idle is None:
            self._idle_done(1.0)

    def _idle_done(self, remaining_ms: float) -> None:
        self._idle = None
        if (
            self._disposed
            or not self._read_show_background()
            or self._rewind is None
            or not self._warm_target
        ):
            return
        try:
            state = self._read_state()
            now = self.scheduler.now_ms()
            available = remaining_ms - 1.0
            budget = min(1.0 if state.playing else 3.0, available)
            if (
                not state.busy
                and (not state.playing or now >= state.blocked_until_ms)
                and budget > 0.0
            ):
                self._warmed = bool(
                    self._rewind.warm(
                        self._warm_target,
                        now + budget,
                    )
                )
            if not self._warmed:
                self.schedule()
        except Exception as error:
            self.dispose()
            if self._on_error is not None:
                self._on_error(error)
            else:
                raise

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        if self._timer is not None:
            self.scheduler.cancel_timeout(self._timer)
        if self._frame is not None:
            self.scheduler.cancel_animation_frame(self._frame)
        if self._idle is not None:
            self.scheduler.cancel_idle_callback(self._idle)
        self._timer = self._frame = self._idle = None


__all__ = [
    "AsyncioStageScheduler",
    "StageAbortError",
    "StageAbortSignal",
    "StageCleanupStack",
    "StageFetch",
    "StageFetchResponse",
    "StagePreparedPresentation",
    "StagePresentationAborted",
    "StagePresentationScheduler",
    "StageUploadContext",
    "StageUploadedPresentation",
    "StageWarmController",
    "StageWarmState",
    "prepare_stage_presentation",
]
