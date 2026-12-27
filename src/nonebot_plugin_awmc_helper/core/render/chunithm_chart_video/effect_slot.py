"""落雪页面 ``rendering/effects.ts`` 的异步 Effect host 槽语义。"""

from __future__ import annotations

import asyncio
import inspect
from typing import Any, Protocol
from collections.abc import Callable, Sequence, Awaitable


class EffectHost(Protocol):
    """可接收帧输入并返回 pass draw 列表的外部 Effect host。"""

    def draws(self, input: Any) -> Sequence[Any]: ...

    def dispose(self) -> None: ...


class EffectSlot:
    """Promise/Future host 与同步帧路径之间的加载状态机。"""

    def __init__(
        self,
        pending: Awaitable[EffectHost],
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self._host: EffectHost | None = None
        self._failure: BaseException | None = None
        self._disposed = False
        self._on_change = on_change
        self._task = asyncio.ensure_future(pending)
        self._task.add_done_callback(self._settle)

    def _settle(self, task: asyncio.Task[EffectHost]) -> None:
        try:
            host = task.result()
        except BaseException as error:
            if not self._disposed:
                self._failure = error
                if self._on_change is not None:
                    self._on_change()
            return
        if self._disposed:
            host.dispose()
            return
        self._host = host
        if self._on_change is not None:
            self._on_change()

    def frame(self, input: Any) -> Sequence[Any]:
        """加载中返回空列表；失败时抛出加载错误；就绪后转发给 host。"""
        if self._failure is not None:
            raise self._failure
        if self._host is None:
            return ()
        return self._host.draws(input)

    def dispose(self) -> None:
        """释放当前 host；迟到的加载结果也会被立即释放。"""
        if self._disposed:
            return
        self._disposed = True
        host = self._host
        self._host = None
        if host is not None:
            host.dispose()


def create_effect_slot(
    pending: Awaitable[EffectHost],
    on_change: Callable[[], None] | None = None,
) -> EffectSlot:
    """接受 Future/Task/协程创建槽。"""
    if not inspect.isawaitable(pending):
        raise TypeError("Effect slot input must be awaitable")
    return EffectSlot(pending, on_change)


__all__ = [
    "EffectHost",
    "EffectSlot",
    "create_effect_slot",
]
