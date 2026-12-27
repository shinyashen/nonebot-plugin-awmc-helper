"""落雪 ``notes/bakedSpeed.ts`` 的显示速度纪元校验。"""

from __future__ import annotations

from typing import Any
from collections.abc import Mapping

SPEED_BOUND_SEGMENTS = ("slide", "airband", "airmodel", "motion")


class BakedSpeedMismatchError(ValueError):
    """时间轴中的生命周期列不属于请求的显示速度行。"""

    def __init__(self, baked: int, requested: int) -> None:
        self.baked = baked
        self.requested = requested
        super().__init__(
            "The timeline's recorded lifecycle belongs to display speed row "
            f"{baked}, not {requested}"
        )


def _default_speed_row(timeline: Any) -> int:
    meta = getattr(timeline, "meta", None)
    value = getattr(meta, "default_speed_row", None)
    if value is None and isinstance(meta, Mapping):
        value = meta.get("default_speed_row", meta.get("defaultSpeedRow"))
    if value is None:
        value = getattr(timeline, "default_speed_row", None)
    if value is None and isinstance(timeline, Mapping):
        value = timeline.get("default_speed_row", timeline.get("defaultSpeedRow"))
    if type(value) is not int:
        raise ValueError("The timeline has no integer default speed row")
    return value


def _has_rows(timeline: Any, kind: str) -> bool:
    count = getattr(timeline, "count", None)
    if count is not None:
        return int(count(kind)) > 0
    events = getattr(timeline, "events", None)
    if isinstance(events, Mapping):
        return len(events.get(kind, ())) > 0
    if isinstance(timeline, Mapping):
        events = timeline.get("events")
        if isinstance(events, Mapping):
            return len(events.get(kind, ())) > 0
    return False


def assert_baked_speed(timeline: Any, speed_row: int) -> None:
    """没有速度相关列时允许任意速度；否则拒绝跨纪元查询。"""
    if type(speed_row) is not int:
        raise TypeError("The requested display speed row must be an integer")
    baked = _default_speed_row(timeline)
    if baked == speed_row:
        return
    if any(_has_rows(timeline, kind) for kind in SPEED_BOUND_SEGMENTS):
        raise BakedSpeedMismatchError(baked, speed_row)


__all__ = [
    "SPEED_BOUND_SEGMENTS",
    "BakedSpeedMismatchError",
    "assert_baked_speed",
]
