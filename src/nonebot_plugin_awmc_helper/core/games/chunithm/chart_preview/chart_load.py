"""落雪 ``chart/worker/loadChart.ts`` 的 Python 异步宿主协议。

这里不伪装浏览器 ``Worker``；调用方通过 ``create_worker`` 提供满足协议的
异步 worker，测试或服务端可用内存/进程实现。宿主完整保留请求 id、输入缓冲
复制、取消、超时、worker 生命周期与 session 队列合同。
"""

from __future__ import annotations

import asyncio
from typing import Any, Protocol
from dataclasses import dataclass
from collections.abc import Mapping, Callable

from .chart_timeline import Timeline

DEFAULT_TIMEOUT_MS = 30_000
MAX_TIMEOUT_MS = 0x7FFF_FFFF
_MAX_SAFE_INTEGER = (1 << 53) - 1


class WorkerLoadError(Exception):
    """带浏览器侧错误名的加载失败；解析错误另携带源行号。"""

    def __init__(
        self,
        message: str,
        *,
        name: str = "Error",
        line: int | None = None,
    ) -> None:
        super().__init__(message)
        self.name = name
        self.line = line


class AbortError(WorkerLoadError):
    def __init__(self, message: str = "Chart load aborted") -> None:
        super().__init__(message, name="AbortError")


class ChartLoadRangeError(WorkerLoadError):
    def __init__(self, message: str) -> None:
        super().__init__(message, name="RangeError")


class _ListenerSignal:
    """最小 AbortSignal：只保留宿主所需的 aborted 与监听生命周期。"""

    def __init__(self) -> None:
        self._aborted = False
        self._listeners: list[Callable[[], None]] = []

    @property
    def aborted(self) -> bool:
        return self._aborted

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        if self._aborted:
            listener()
            return lambda: None
        self._listeners.append(listener)

        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    def remove_listener(self, listener: Callable[[], None]) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    # 与浏览器 AbortSignal 的命名保持可直接替换。
    addEventListener = add_listener
    removeEventListener = remove_listener

    def _abort(self) -> None:
        if self._aborted:
            return
        self._aborted = True
        for listener in tuple(self._listeners):
            listener()
        self._listeners.clear()


class AbortController:
    """宿主侧的取消控制器；``signal`` 与 JS ``AbortSignal`` 合同一致。"""

    def __init__(self) -> None:
        self.signal = _ListenerSignal()

    def abort(self) -> None:
        self.signal._abort()


AbortSignal = _ListenerSignal


class WorkerProtocol(Protocol):
    """``loadChart.ts`` 依赖的最小 Worker 面。"""

    onmessage: Callable[[Any], None] | None
    onerror: Callable[[Any], None] | None
    onmessageerror: Callable[[Any], None] | None

    def post_message(
        self,
        message: "ChartRequest",
        transfer: list[bytearray] | None = None,
    ) -> None: ...

    def terminate(self) -> None: ...


@dataclass(slots=True)
class ChartRequest:
    """``protocol.ts::ChartRequest``；字段名保留 JSON 协议原名。"""

    id: int
    difficulty: int
    mirror: bool
    musicId: int
    includeScore: bool | None = None
    includeMirror: bool | None = None
    bytes: bytearray | None = None
    config: bytearray | None = None
    speedRow: int | None = None
    judgeTimingRow: int | None = None

    # Python 调用方常用 snake_case；两个面引用同一字段。
    @property
    def include_score(self) -> bool | None:
        return self.includeScore

    @property
    def include_mirror(self) -> bool | None:
        return self.includeMirror

    @property
    def music_id(self) -> int:
        return self.musicId

    @property
    def speed_row(self) -> int | None:
        return self.speedRow

    @property
    def judge_timing_row(self) -> int | None:
        return self.judgeTimingRow


@dataclass(frozen=True, slots=True)
class ChartReplyError:
    name: str
    message: str
    line: int | None = None


@dataclass(frozen=True, slots=True)
class ChartReply:
    """``computeChart.ts`` 返回给 worker 的消息。"""

    id: int
    ok: bool
    timeline: Any = None
    score: Any = None
    motion: Any = None
    lifetimes: Any = None
    effects: Any = None
    livePlayback: Any = None
    mirrored: Any = None
    error: ChartReplyError | Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class ChartAnswer:
    message: ChartReply
    transfer: tuple[bytearray, ...] = ()


@dataclass(frozen=True, slots=True)
class LoadChartOptions:
    """``LoadChartOptions``；``config`` 接受 bytes 或带 ``data`` 的配置对象。"""

    difficulty: int
    mirror: bool
    config: Any = b""
    musicId: int = 0
    includeScore: bool | None = None
    includeMirror: bool | None = None
    music_id: int | None = None
    include_score: bool | None = None
    include_mirror: bool | None = None
    speedRow: int | None = None
    judgeTimingRow: int | None = None
    speed_row: int | None = None
    judge_timing_row: int | None = None
    signal: Any = None
    timeoutMs: int | None = None
    timeout_ms: int | None = None
    createWorker: Callable[[], Any] | None = None
    create_worker: Callable[[], Any] | None = None

    def normalized_music_id(self) -> int:
        return self.musicId if self.music_id is None else self.music_id

    def normalized_include_score(self) -> bool:
        if self.include_score is not None:
            return bool(self.include_score)
        return bool(self.includeScore)

    def normalized_include_mirror(self) -> bool:
        if self.include_mirror is not None:
            return bool(self.include_mirror)
        return bool(self.includeMirror)

    def normalized_speed_row(self) -> int | None:
        return self.speedRow if self.speed_row is None else self.speed_row

    def normalized_judge_timing_row(self) -> int | None:
        return (
            self.judgeTimingRow
            if self.judge_timing_row is None
            else self.judge_timing_row
        )

    def normalized_timeout(self) -> Any:
        value = self.timeout_ms if self.timeoutMs is None else self.timeoutMs
        return DEFAULT_TIMEOUT_MS if value is None else value

    def normalized_factory(self) -> Callable[[], Any] | None:
        return self.createWorker if self.create_worker is None else self.create_worker


@dataclass(frozen=True, slots=True)
class LoadedChart:
    timeline: Any
    score: Any
    motion: Any
    lifetimes: Any
    effects: Any
    livePlayback: Any
    mirrored: Any = None

    @property
    def live_playback(self) -> Any:
        return self.livePlayback


@dataclass(frozen=True, slots=True)
class _SessionOptions:
    difficulty: int
    mirror: bool
    musicId: int
    config: Any
    includeMirror: bool | None
    judgeTimingRow: int | None
    timeoutMs: Any
    createWorker: Callable[[], Any] | None


@dataclass(slots=True)
class _Pending:
    speed_row: int
    judge_timing_row: int | None
    timer: asyncio.TimerHandle
    future: asyncio.Future[LoadedChart]
    removal: Callable[[], None] | None = None


_next_id = 1


def _allocate_id() -> int:
    global _next_id
    value = _next_id
    _next_id += 1
    return value


def _is_safe_integer(value: Any) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, int)
        and abs(value) <= _MAX_SAFE_INTEGER
    )


def _timeout_seconds_text(timeout_ms: int) -> str:
    return f"{timeout_ms / 1000:.15g}"


def _validate_timeout(timeout_ms: Any) -> int:
    if (
        not _is_safe_integer(timeout_ms)
        or timeout_ms <= 0
        or timeout_ms > MAX_TIMEOUT_MS
    ):
        raise ChartLoadRangeError(
            "Chart load timeout must be a positive timer duration"
        )
    return int(timeout_ms)


def _validate_speed_row(speed_row: Any) -> int:
    if not _is_safe_integer(speed_row) or speed_row < 0:
        raise ChartLoadRangeError("Chart speed row must be a non-negative row index")
    return int(speed_row)


def _copy_buffer(value: Any) -> bytearray:
    if hasattr(value, "data"):
        value = value.data
    if isinstance(value, memoryview):
        value = value.tobytes()
    if isinstance(value, (bytes, bytearray)):
        return bytearray(value)
    raise TypeError("Chart buffers must be bytes-like")


def _config_bytes(config: Any) -> bytearray:
    return _copy_buffer(config)


def _get(value: Any, *names: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
        return default
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _event_data(event: Any) -> Any:
    return _get(event, "data", default=event)


def _set_callback(worker: Any, name: str, callback: Any) -> None:
    setattr(worker, name, callback)


def _post_message(
    worker: Any,
    request: ChartRequest,
    transfer: list[bytearray],
) -> None:
    method = getattr(worker, "post_message", None)
    if method is None:
        method = getattr(worker, "postMessage", None)
    if method is None:
        raise TypeError("Chart worker must implement post_message")
    method(request, transfer)


def _terminate(worker: Any) -> None:
    worker.terminate()


def _signal_add(signal: Any, callback: Callable[[], None]) -> Callable[[], None]:
    if signal is None:
        return lambda: None
    add = getattr(signal, "add_listener", None)
    if add is None:
        add = getattr(signal, "addEventListener", None)
    if add is None:
        raise TypeError("Abort signal must expose add_listener or addEventListener")

    def listener(*_args: Any) -> None:
        callback()

    result = add(listener)
    if callable(result):

        def remove_result() -> None:
            result()

        return remove_result

    def remove() -> None:
        remover = getattr(signal, "remove_listener", None)
        if remover is None:
            remover = getattr(signal, "removeEventListener", None)
        if remover is not None:
            remover(listener)

    return remove


def _reply_error(message: Any) -> WorkerLoadError:
    detail = _get(message, "error", default={})
    name = _get(detail, "name", default="Error")
    text = _get(detail, "message", default="")
    line = _get(detail, "line", default=None)
    return WorkerLoadError(
        str(text),
        name=str(name) if name is not None else "Error",
        line=line if isinstance(line, int) and not isinstance(line, bool) else None,
    )


def _parse_timeline_payload(message: Any) -> Timeline:
    raw = _get(message, "timeline")
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise ChartLoadRangeError("Timeline.from requires a buffer")
    return Timeline.from_bytes(raw)


def _render_fields(message: Any) -> tuple[Any, Any, Any, Any, Any, Any]:
    score = _get(message, "score", "score_obj")
    motion = _get(message, "motion")
    lifetimes = _get(message, "lifetimes")
    effects = _get(message, "effects")
    live_playback = _get(message, "livePlayback", "live_playback")
    mirrored = _get(message, "mirrored", default=None)
    if (
        score is None
        or motion is None
        or lifetimes is None
        or effects is None
        or live_playback is None
    ):
        raise ChartLoadRangeError(
            "Chart worker returned no render score, motion, lifetimes or effects"
        )
    return (
        score,
        motion,
        lifetimes,
        effects,
        live_playback,
        mirrored,
    )


def _make_request(
    request_id: int,
    *,
    include_score: bool | None,
    include_mirror: bool | None,
    difficulty: int,
    mirror: bool,
    music_id: int,
    speed_row: int | None,
    judge_timing_row: int | None,
    chart: bytearray | None,
    config: bytearray | None,
) -> ChartRequest:
    return ChartRequest(
        id=request_id,
        includeScore=include_score,
        includeMirror=include_mirror,
        difficulty=difficulty,
        mirror=mirror,
        musicId=music_id,
        bytes=chart,
        config=config,
        speedRow=speed_row,
        judgeTimingRow=judge_timing_row,
    )


def _default_worker() -> Any:
    raise RuntimeError(
        "A Python chart worker factory is required; browser Worker is not fabricated"
    )


async def load_chart(
    data: bytes | bytearray | memoryview,
    options: LoadChartOptions,
) -> Any:
    """加载一张谱面；等价于 ``loadChart`` 的单次请求生命周期。

    ``include_score`` 为真时返回 :class:`LoadedChart`，否则只返回 worker 的
    timeline。调用方缓冲在发送前复制，不会被消费。
    """

    timeout_ms = _validate_timeout(options.normalized_timeout())
    speed_row = options.normalized_speed_row()
    if speed_row is not None:
        speed_row = _validate_speed_row(speed_row)
    factory = options.normalized_factory() or _default_worker
    worker = factory()
    request_id = _allocate_id()
    loop = asyncio.get_running_loop()
    future: asyncio.Future[Any] = loop.create_future()
    settled = False
    timer: asyncio.TimerHandle | None = None

    def remove_abort() -> None:
        return None

    def done(callback: Callable[[], None]) -> None:
        nonlocal settled
        if settled:
            return
        settled = True
        if timer is not None:
            timer.cancel()
        remove_abort()
        _set_callback(worker, "onmessage", None)
        _set_callback(worker, "onerror", None)
        _set_callback(worker, "onmessageerror", None)
        _terminate(worker)
        callback()

    def reject(error: BaseException) -> None:
        if not future.done():
            future.set_exception(error)

    def resolve(value: Any) -> None:
        if not future.done():
            future.set_result(value)

    def on_abort(*_args: Any) -> None:
        done(lambda: reject(AbortError()))

    def on_timeout() -> None:
        done(
            lambda: reject(
                WorkerLoadError(
                    f"Chart load exceeded {_timeout_seconds_text(timeout_ms)}s"
                )
            )
        )

    timer = loop.call_later(timeout_ms / 1000.0, on_timeout)
    signal = options.signal
    if signal is not None and bool(_get(signal, "aborted", default=False)):
        on_abort()
        return await future

    def on_worker_error(event: Any) -> None:
        failure = _get(event, "error", default=None)
        if isinstance(failure, BaseException):
            error: BaseException = failure
        else:
            message = _get(event, "message", default="")
            error = WorkerLoadError(
                str(message)
                if message
                else "Chart worker failed without reporting a reason"
            )
        done(lambda: reject(error))

    def on_message_error(_event: Any) -> None:
        done(
            lambda: reject(
                WorkerLoadError("Chart worker message could not be deserialized")
            )
        )

    def on_message(event: Any) -> None:
        nonlocal settled
        message = _event_data(event)
        if _get(message, "id") != request_id:
            return
        if not bool(_get(message, "ok", default=False)):
            error = _reply_error(message)
            done(lambda: reject(error))
            return

        def finish_reply() -> None:
            try:
                parsed_timeline = _parse_timeline_payload(message)
                if options.normalized_include_score():
                    (
                        score,
                        motion,
                        lifetimes,
                        effects,
                        live_playback,
                        mirrored,
                    ) = _render_fields(message)
                    resolve(
                        LoadedChart(
                            timeline=parsed_timeline,
                            score=score,
                            motion=motion,
                            lifetimes=lifetimes,
                            effects=effects,
                            livePlayback=live_playback,
                            mirrored=mirrored,
                        )
                    )
                else:
                    resolve(parsed_timeline)
            except BaseException as exc:
                reject(exc)

        # done() invokes callback synchronously; status is settled before resolving.
        done(finish_reply)

    if not settled:
        try:
            if signal is not None:
                remove_abort = _signal_add(signal, on_abort)
            _set_callback(worker, "onerror", on_worker_error)
            _set_callback(worker, "onmessageerror", on_message_error)
            _set_callback(worker, "onmessage", on_message)
            chart = _copy_buffer(data)
            config = _config_bytes(options.config)
            request = _make_request(
                request_id,
                include_score=options.normalized_include_score(),
                include_mirror=options.normalized_include_mirror(),
                difficulty=options.difficulty,
                mirror=options.mirror,
                music_id=options.normalized_music_id(),
                speed_row=speed_row,
                judge_timing_row=options.normalized_judge_timing_row(),
                chart=chart,
                config=config,
            )
            _post_message(worker, request, [chart, config])
        except BaseException as exc:
            done(lambda error=exc: reject(error))
    return await future


@dataclass(slots=True)
class _Active:
    id: int
    timer: asyncio.TimerHandle


class ChartSession:
    """一个 worker 上按队列执行多行 lifecycle 的 ``ChartSession``。"""

    def __init__(
        self,
        chart: bytearray,
        config: bytearray,
        *,
        difficulty: int,
        mirror: bool,
        music_id: int,
        include_mirror: bool | None,
        judge_timing_row: int | None,
        timeout_ms: Any,
        create_worker: Callable[[], Any],
    ) -> None:
        self._chart = chart
        self._config = config
        self._difficulty = difficulty
        self._mirror = mirror
        self._music_id = music_id
        self._include_mirror = include_mirror
        self._default_judge_timing_row = judge_timing_row
        self._timeout_ms = timeout_ms
        self._create_worker = create_worker
        self._pending: dict[int, _Pending] = {}
        self._queued: list[int] = []
        self._active: _Active | None = None
        self._worker: Any | None = None
        self._disposed = False

    def _fail(self, error: BaseException) -> None:
        if self._active is not None:
            self._active.timer.cancel()
        self._active = None
        self._queued.clear()
        worker = self._worker
        self._worker = None
        if worker is not None:
            _set_callback(worker, "onmessage", None)
            _set_callback(worker, "onerror", None)
            _set_callback(worker, "onmessageerror", None)
            _terminate(worker)
        waiting = tuple(self._pending.values())
        self._pending.clear()
        for entry in waiting:
            if entry.removal is not None:
                entry.removal()
                entry.removal = None
            entry.timer.cancel()
            if not entry.future.done():
                entry.future.set_exception(error)

    def _start(self) -> Any:
        worker = self._create_worker()

        def on_error(event: Any) -> None:
            failure = _get(event, "error", default=None)
            if isinstance(failure, BaseException):
                error: BaseException = failure
            else:
                message = _get(event, "message", default="")
                error = WorkerLoadError(
                    str(message)
                    if message
                    else "Chart worker failed without reporting a reason"
                )
            self._fail(error)

        def on_message_error(_event: Any) -> None:
            self._fail(
                WorkerLoadError("Chart worker message could not be deserialized")
            )

        def on_message(event: Any) -> None:
            message = _event_data(event)
            active = self._active
            if active is None or _get(message, "id") != active.id:
                return
            active.timer.cancel()
            self._active = None
            entry = self._pending.pop(active.id, None)
            if entry is not None:
                if entry.removal is not None:
                    entry.removal()
                    entry.removal = None
                try:
                    parsed_timeline = _parse_timeline_payload(message)
                    if not bool(_get(message, "ok", default=False)):
                        raise _reply_error(message)
                    (
                        score,
                        motion,
                        lifetimes,
                        effects,
                        live_playback,
                        mirrored,
                    ) = _render_fields(message)
                    loaded = LoadedChart(
                        timeline=parsed_timeline,
                        score=score,
                        motion=motion,
                        lifetimes=lifetimes,
                        effects=effects,
                        livePlayback=live_playback,
                        mirrored=mirrored,
                    )
                except BaseException as exc:
                    if not entry.future.done():
                        entry.future.set_exception(exc)
                else:
                    if not entry.future.done():
                        entry.future.set_result(loaded)
            self._dispatch()

        _set_callback(worker, "onerror", on_error)
        _set_callback(worker, "onmessageerror", on_message_error)
        _set_callback(worker, "onmessage", on_message)
        return worker

    def _dispatch(self) -> None:
        if self._active is not None:
            return
        while self._queued:
            request_id = self._queued.pop(0)
            entry = self._pending.get(request_id)
            if entry is None:
                continue
            try:
                fresh = self._worker is None
                if fresh:
                    self._worker = self._start()
                assert self._worker is not None
                request = _make_request(
                    request_id,
                    include_score=True,
                    include_mirror=self._include_mirror,
                    difficulty=self._difficulty,
                    mirror=self._mirror,
                    music_id=self._music_id,
                    speed_row=entry.speed_row,
                    judge_timing_row=entry.judge_timing_row,
                    chart=None,
                    config=None,
                )
                transfer: list[bytearray] = []
                if fresh:
                    request.bytes = bytearray(self._chart)
                    request.config = bytearray(self._config)
                    transfer.extend((request.bytes, request.config))
                self._active = _Active(id=request_id, timer=entry.timer)
                _post_message(self._worker, request, transfer)
            except BaseException as exc:
                self._fail(exc)
            return

    def compute(
        self,
        speed_row: int,
        signal: Any = None,
        judge_timing_row: int | None = None,
    ) -> Any:
        loop = asyncio.get_running_loop()

        def rejected(error: BaseException) -> asyncio.Future[LoadedChart]:
            future: asyncio.Future[LoadedChart] = loop.create_future()
            future.set_exception(error)
            return future

        if self._disposed:
            return rejected(WorkerLoadError("The chart session has been disposed"))
        try:
            speed_row = _validate_speed_row(speed_row)
            _validate_timeout(self._timeout_ms)
        except BaseException as exc:
            return rejected(exc)
        if signal is not None and bool(_get(signal, "aborted", default=False)):
            return rejected(AbortError())
        request_id = _allocate_id()
        future: asyncio.Future[LoadedChart] = loop.create_future()
        timer: asyncio.TimerHandle | None = None

        def settle(keep_timer: bool = False) -> None:
            if not keep_timer and timer is not None:
                timer.cancel()
            if entry.removal is not None:
                entry.removal()
                entry.removal = None

        def on_abort(*_args: Any) -> None:
            self._pending.pop(request_id, None)
            if request_id in self._queued:
                self._queued.remove(request_id)
            settle(self._active is not None and self._active.id == request_id)
            if not future.done():
                future.set_exception(AbortError())

        def on_timeout() -> None:
            self._fail(
                WorkerLoadError(
                    f"Chart load exceeded {_timeout_seconds_text(self._timeout_ms)}s"
                )
            )

        timer = loop.call_later(self._timeout_ms / 1000.0, on_timeout)
        entry = _Pending(
            speed_row=speed_row,
            judge_timing_row=(
                self._default_judge_timing_row
                if judge_timing_row is None
                else judge_timing_row
            ),
            timer=timer,
            future=future,
        )
        self._pending[request_id] = entry
        if signal is not None:
            entry.removal = _signal_add(signal, on_abort)
        self._queued.append(request_id)
        self._dispatch()
        return future

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self._fail(AbortError("The chart session has been disposed"))


def open_chart_session(
    data: bytes | bytearray | memoryview,
    options: LoadChartOptions,
) -> ChartSession:
    """打开一个延迟启动 worker 的会话；输入在打开时复制，首次 ``compute`` 才启动。"""

    timeout_ms = options.timeout_ms if options.timeoutMs is None else options.timeoutMs
    timeout_ms = DEFAULT_TIMEOUT_MS if timeout_ms is None else timeout_ms
    factory = options.normalized_factory() or _default_worker
    return ChartSession(
        bytearray(data),
        _config_bytes(options.config),
        difficulty=options.difficulty,
        mirror=options.mirror,
        music_id=options.normalized_music_id(),
        include_mirror=options.normalized_include_mirror(),
        judge_timing_row=options.normalized_judge_timing_row(),
        timeout_ms=timeout_ms,
        create_worker=factory,
    )


# 上游导出名的直接别名。
loadChart = load_chart
openChartSession = open_chart_session


__all__ = [
    "DEFAULT_TIMEOUT_MS",
    "AbortController",
    "AbortError",
    "AbortSignal",
    "ChartAnswer",
    "ChartLoadRangeError",
    "ChartReply",
    "ChartReplyError",
    "ChartRequest",
    "ChartSession",
    "LoadChartOptions",
    "LoadedChart",
    "WorkerLoadError",
    "WorkerProtocol",
    "loadChart",
    "load_chart",
    "openChartSession",
    "open_chart_session",
]
