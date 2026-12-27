"""落雪页面 ``runtime/liveState.ts`` 的已提交画面快照语义。"""

from __future__ import annotations

import math
from typing import Any, Generic, TypeVar
from dataclasses import field, dataclass
from collections.abc import Callable

_T = TypeVar("_T")
Listener = Callable[[], None]


@dataclass(frozen=True, slots=True)
class PreviewFrameStats:
    fps: float
    callbacks_per_second: float
    average_work_ms: float
    maximum_work_ms: float
    width: int
    height: int

    def as_snapshot(self) -> dict[str, float | int]:
        """返回页面快照的 camelCase 字段。"""
        return {
            "fps": self.fps,
            "callbacksPerSecond": self.callbacks_per_second,
            "averageWorkMs": self.average_work_ms,
            "maximumWorkMs": self.maximum_work_ms,
            "width": self.width,
            "height": self.height,
        }


@dataclass(slots=True)
class _Subscription:
    listeners: set[Listener] = field(default_factory=set)

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        self.listeners.add(listener)

        def unsubscribe() -> None:
            self.listeners.discard(listener)

        return unsubscribe

    def notify(self) -> None:
        for listener in tuple(self.listeners):
            if listener in self.listeners:
                listener()


@dataclass(slots=True)
class LiveValue(Generic[_T]):
    _value: _T
    _subscription: _Subscription

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        return self._subscription.subscribe(listener)

    def get_snapshot(self) -> _T:
        return self._value


def _same_value(left: object, right: object) -> bool:
    """对应 JavaScript ``Object.is``。"""
    if (
        not isinstance(left, bool)
        and isinstance(left, (int, float))
        and not isinstance(right, bool)
        and isinstance(right, (int, float))
    ):
        left_number = float(left)
        right_number = float(right)
        if math.isnan(left_number) and math.isnan(right_number):
            return True
        if left_number == 0.0 and right_number == 0.0:
            return math.copysign(1.0, left_number) == math.copysign(1.0, right_number)
        return left_number == right_number
    return type(left) is type(right) and left == right


class PreviewLiveState:
    """已提交画面 UI 快照；无计时、节流或内部调度。"""

    def __init__(self) -> None:
        self._time = LiveValue(0.0, _Subscription())
        self._chart = LiveValue[Any](None, _Subscription())
        self._play = LiveValue[Any](None, _Subscription())
        self._frame_stats = LiveValue[PreviewFrameStats | None](
            None,
            _Subscription(),
        )

    @property
    def time(self) -> LiveValue[float]:
        return self._time

    @property
    def chart(self) -> LiveValue[Any]:
        return self._chart

    @property
    def play(self) -> LiveValue[Any]:
        return self._play

    @property
    def frame_stats(self) -> LiveValue[PreviewFrameStats | None]:
        return self._frame_stats

    def set_frame_stats(self, value: PreviewFrameStats | None) -> None:
        if value is self._frame_stats._value:
            return
        self._frame_stats._value = value
        self._frame_stats._subscription.notify()

    def set_chart(self, value: Any) -> None:
        self._chart._value = value
        self._chart._subscription.notify()

    def set_play_stats(self, value: Any) -> None:
        if value is self._play._value:
            return
        self._play._value = value
        self._play._subscription.notify()

    def set_seconds(self, value: float) -> None:
        if _same_value(self._time._value, value):
            return
        self._time._value = float(value)
        self._time._subscription.notify()


def create_preview_live_state() -> PreviewLiveState:
    """创建页面共享的已提交画面快照。"""
    return PreviewLiveState()


__all__ = [
    "Listener",
    "LiveValue",
    "PreviewFrameStats",
    "PreviewLiveState",
    "create_preview_live_state",
]
