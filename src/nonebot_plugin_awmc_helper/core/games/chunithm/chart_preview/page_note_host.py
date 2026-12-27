"""落雪页面 ``rendering/notes`` 的异步加载宿主合同。

浏览器 ``Worker`` 与 NoteLayer 资源由调用方注入；本模块只负责“加载成功才建层”以及
取消/dispose 后绝不迟到建层、只释放一次的生命周期。
"""

from __future__ import annotations

from typing import Any
from dataclasses import dataclass
from collections.abc import Mapping, Callable

from .chart_load import (
    AbortError,
    LoadedChart,
    LoadChartOptions,
    load_chart,
)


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


@dataclass(frozen=True, slots=True)
class NoteHostOptions:
    chart: Any
    build_layer: Callable[[LoadedChart], Any]
    speed_row: int = 0
    signal: Any = None
    timeout_ms: int | None = None
    create_worker: Callable[[], Any] | None = None
    speedRow: int | None = None
    timeoutMs: int | None = None
    createWorker: Callable[[], Any] | None = None

    def resolved_speed_row(self) -> int:
        return self.speed_row if self.speedRow is None else self.speedRow

    def resolved_timeout(self) -> int | None:
        return self.timeout_ms if self.timeoutMs is None else self.timeoutMs

    def resolved_factory(self) -> Callable[[], Any] | None:
        return self.create_worker if self.createWorker is None else self.createWorker


class NoteHost:
    """已加载并建层的页面宿主；``dispose`` 幂等。"""

    def __init__(self, loaded: LoadedChart, layer: Any) -> None:
        self.loaded = loaded
        self.layer = layer
        self._disposed = False

    @property
    def disposed(self) -> bool:
        return self._disposed

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        dispose = _get(self.layer, "dispose", default=None)
        if callable(dispose):
            dispose()


async def create_note_host(options: NoteHostOptions) -> NoteHost:
    """异步加载谱面，仅在成功且未取消时构造 layer。"""
    signal = options.signal
    if signal is not None and bool(_get(signal, "aborted", default=False)):
        raise AbortError()
    chart = options.chart
    load_options = LoadChartOptions(
        difficulty=int(_get(chart, "difficulty")),
        mirror=bool(_get(chart, "mirror")),
        musicId=int(_get(chart, "musicId", "music_id")),
        config=_get(chart, "config"),
        include_score=True,
        includeScore=True,
        speed_row=options.resolved_speed_row(),
        timeout_ms=options.resolved_timeout(),
        signal=signal,
        create_worker=options.resolved_factory(),
    )
    loaded = await load_chart(_get(chart, "bytes"), load_options)
    if signal is not None and bool(_get(signal, "aborted", default=False)):
        raise AbortError()
    layer = options.build_layer(loaded)
    result = NoteHost(loaded, layer)
    if signal is not None:
        add = getattr(signal, "add_listener", None)
        if add is None:
            add = getattr(signal, "addEventListener", None)
        if add is not None:
            add(lambda *_args: result.dispose())
    return result


__all__ = ["NoteHost", "NoteHostOptions", "create_note_host"]
