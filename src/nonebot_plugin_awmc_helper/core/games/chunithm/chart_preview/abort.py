"""落雪 ``assets/abort.ts`` 的取消检查与组合作用域语义。"""

from __future__ import annotations

import asyncio
from typing import Any, Protocol
from dataclasses import dataclass
from collections.abc import Callable, Sequence


class AbortError(RuntimeError):
    """Python 侧对应 DOMException AbortError。"""

    name = "AbortError"

    def __init__(self, message: str = "Aborted") -> None:
        super().__init__(message)


class AbortSignal(Protocol):
    @property
    def aborted(self) -> bool: ...

    @property
    def reason(self) -> BaseException | None: ...

    def add_callback(self, callback: Callable[[], None]) -> Callable[[], None]: ...

    def remove_callback(self, callback: Callable[[], None]) -> None: ...


class AbortSignalState:
    """可等待、可订阅、可携带 reason 的取消信号。"""

    def __init__(self) -> None:
        self._event = asyncio.Event()
        self._callbacks: list[Callable[[], None]] = []
        self._reason: BaseException | None = None

    @property
    def aborted(self) -> bool:
        return self._event.is_set()

    @property
    def reason(self) -> BaseException | None:
        return self._reason

    async def wait(self) -> None:
        await self._event.wait()

    def throw_if_aborted(self) -> None:
        if self.aborted:
            raise self._reason or AbortError()

    def add_callback(self, callback: Callable[[], None]) -> Callable[[], None]:
        if self.aborted:
            callback()
            return lambda: None
        self._callbacks.append(callback)

        def remove() -> None:
            self.remove_callback(callback)

        return remove

    def remove_callback(self, callback: Callable[[], None]) -> None:
        if callback in self._callbacks:
            self._callbacks.remove(callback)

    def _abort(self, reason: BaseException | None = None) -> None:
        if self.aborted:
            return
        self._reason = reason or AbortError()
        self._event.set()
        callbacks = tuple(self._callbacks)
        self._callbacks.clear()
        for callback in callbacks:
            callback()


class AbortController:
    """创建一个信号并在需要时触发它。"""

    def __init__(self) -> None:
        self.signal = AbortSignalState()

    def abort(self, reason: BaseException | None = None) -> None:
        self.signal._abort(reason)


@dataclass(slots=True)
class AbortScope:
    """组合取消源的结果。"""

    signal: AbortSignalState
    _dispose: Callable[[], None]

    def dispose(self) -> None:
        self._dispose()


def _signal_aborted(signal: Any) -> bool:
    return bool(getattr(signal, "aborted", False)) or bool(
        getattr(signal, "is_set", lambda: False)()
    )


def throw_if_aborted(signal: Any) -> None:
    """已取消时抛出 signal.reason（无 reason 时使用 AbortError）。"""
    if not _signal_aborted(signal):
        return
    reason = getattr(signal, "reason", None)
    if isinstance(reason, BaseException):
        raise reason
    if isinstance(reason, str) and reason:
        raise AbortError(reason)
    raise AbortError()


def create_abort_scope(signals: Sequence[Any]) -> AbortScope:
    """把多个取消源组合成一个作用域，dispose 会移除全部监听。"""
    controller = AbortController()
    removers: list[Callable[[], None]] = []

    def make_remover(callback: Any) -> Callable[[], None]:
        def remove() -> None:
            callback()

        return remove

    def dispose() -> None:
        for remove in tuple(removers):
            remove()
        removers.clear()

    def abort() -> None:
        for source in signals:
            if _signal_aborted(source):
                reason = getattr(source, "reason", None)
                controller.abort(reason if isinstance(reason, BaseException) else None)
                break
        dispose()

    for source in signals:
        if _signal_aborted(source):
            abort()
            break
        add = getattr(source, "add_callback", None)
        if callable(add):
            remove = add(abort)
            if callable(remove):
                removers.append(make_remover(remove))
            continue
        add_listener = getattr(source, "add_listener", None)
        if callable(add_listener):
            remove = add_listener(abort)
            if callable(remove):
                removers.append(make_remover(remove))
            continue
        removers.append(
            getattr(source, "addEventListener", lambda *_args: lambda: None)(
                "abort",
                abort,
            )
        )
    return AbortScope(controller.signal, dispose)


__all__ = [
    "AbortController",
    "AbortError",
    "AbortScope",
    "AbortSignal",
    "AbortSignalState",
    "create_abort_scope",
    "throw_if_aborted",
]
