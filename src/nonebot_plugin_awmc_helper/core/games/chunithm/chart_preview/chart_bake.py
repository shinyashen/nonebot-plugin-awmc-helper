"""落雪 ``chart/bake/bake.ts`` 的通用 source event → timeline 语义。"""

from __future__ import annotations

from typing import Any
from dataclasses import dataclass
from collections.abc import Mapping, Iterable, Sequence

APPEAR_LEAD_SECONDS = 10.0
_SEGMENTS = (
    "judge",
    "score",
    "effect",
    "band",
    "slide",
    "airband",
    "motion",
    "airmodel",
    "cue",
    "cuestop",
)


@dataclass(frozen=True, slots=True)
class BakeRecord:
    type: int


@dataclass(frozen=True, slots=True)
class BakeContext:
    music_id: int
    default_speed_row: int = 0
    measure_times_ms: tuple[float, ...] | None = None


@dataclass(frozen=True, slots=True)
class BakeMeta:
    duration_seconds: float
    measure_times_ms: tuple[float, ...] | None
    note_count: int
    unsupported: tuple[Mapping[str, Any], ...]
    default_speed_row: int
    appear_is_placeholder: bool


@dataclass(frozen=True, slots=True)
class BakedTimeline:
    events: Mapping[str, tuple[Mapping[str, Any], ...]]
    notes: tuple[Mapping[str, Any], ...]
    duration: float
    meta: BakeMeta

    def count(self, kind: str) -> int:
        if kind == "note":
            return len(self.notes)
        return len(self.events.get(kind, ()))

    def column(self, kind: str, field: str) -> tuple[Any, ...]:
        if kind == "note":
            return tuple(note[field] for note in self.notes)
        return tuple(event[field] for event in self.events.get(kind, ()))


def bake_events(
    records: Sequence[BakeRecord],
    source: Iterable[Mapping[str, Any]],
    context: BakeContext,
    *,
    unsupported: Sequence[Mapping[str, Any]] = (),
) -> BakedTimeline:
    """稳定按时间排序、丢弃 rng，并为每段和有主判定的记录生成规范行。"""
    sorted_events = sorted(
        enumerate(source),
        key=lambda pair: (float(pair[1]["time"]), pair[0]),
    )
    segments: dict[str, list[Mapping[str, Any]]] = {kind: [] for kind in _SEGMENTS}
    duration = 0.0
    judge_times: dict[int, float] = {}
    for _order, raw in sorted_events:
        kind = raw.get("kind")
        if kind == "rng":
            continue
        if kind not in segments:
            raise ValueError(f"Unknown bake event {kind!r}")
        event = dict(raw)
        event.pop("kind", None)
        time = float(event["time"])
        segments[str(kind)].append(event)
        duration = max(duration, time)
        if (
            kind == "judge"
            and event.get("phase") == 0
            and event.get("part") != 2
            and event["note"] not in judge_times
        ):
            judge_times[int(event["note"])] = time
    note_rows: list[tuple[float, int, Mapping[str, Any]]] = []
    for index, record in enumerate(records):
        time = judge_times.get(index)
        if time is None:
            continue
        note_rows.append(
            (
                time,
                index,
                {
                    "appear": time - APPEAR_LEAD_SECONDS,
                    "judgeTime": time,
                    "end": time,
                    "record": index,
                    "type": record.type,
                },
            )
        )
    note_rows.sort(key=lambda row: (row[0], row[1]))
    measure_times = None
    if context.measure_times_ms is not None:
        measure_times = tuple(
            value for value in context.measure_times_ms if value <= duration * 1000.0
        )
    return BakedTimeline(
        events={kind: tuple(events) for kind, events in segments.items()},
        notes=tuple(row[2] for row in note_rows),
        duration=duration,
        meta=BakeMeta(
            duration_seconds=duration,
            measure_times_ms=measure_times,
            note_count=len(records),
            unsupported=tuple(dict(item) for item in unsupported),
            default_speed_row=context.default_speed_row,
            appear_is_placeholder=True,
        ),
    )


__all__ = [
    "APPEAR_LEAD_SECONDS",
    "BakeContext",
    "BakeMeta",
    "BakeRecord",
    "BakedTimeline",
    "bake_events",
]
