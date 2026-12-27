"""Notes 纯层读取 baked timeline 列的兼容适配。"""

from __future__ import annotations

from typing import Any
from collections.abc import Mapping


def timeline_column(timeline: Any, kind: str, name: str) -> tuple[Any, ...]:
    """接受 ``column`` 方法、列字典或 ``BakedTimeline`` 事件行。"""
    column = getattr(timeline, "column", None)
    if column is not None:
        value = column(kind, name)
        return tuple(value)
    columns = getattr(timeline, "columns", None)
    if isinstance(columns, Mapping):
        value = columns.get(f"{kind}.{name}")
        if value is not None:
            return tuple(value)
        rows = columns.get(kind)
        if isinstance(rows, Mapping):
            return tuple(rows.get(name, ()))
    events = getattr(timeline, "events", None)
    if isinstance(events, Mapping):
        rows = events.get(kind, ())
        if isinstance(rows, Mapping):
            return tuple(rows.get(name, ()))
        if all(isinstance(row, Mapping) for row in rows):
            return tuple(row.get(name) for row in rows)
    if isinstance(timeline, Mapping):
        rows = timeline.get(kind, ())
        if isinstance(rows, Mapping):
            return tuple(rows.get(name, ()))
        if all(isinstance(row, Mapping) for row in rows):
            return tuple(row.get(name) for row in rows)
    return ()


def timeline_count(timeline: Any, kind: str) -> int:
    count = getattr(timeline, "count", None)
    if count is not None:
        return int(count(kind))
    events = getattr(timeline, "events", None)
    if isinstance(events, Mapping):
        return len(events.get(kind, ()))
    if isinstance(timeline, Mapping):
        return len(timeline.get(kind, ()))
    return len(timeline_column(timeline, kind, "time"))


__all__ = ["timeline_column", "timeline_count"]
