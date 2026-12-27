"""落雪 ``notes/modelStates.ts`` 的时间轴模型/AIR band 状态视图。"""

from __future__ import annotations

from bisect import bisect_right
from typing import Any

from .ground_runs import is_ground_part
from .timeline_columns import timeline_column
from ...games.chunithm.chart_preview.lxchu_note_visibility import (
    seconds_for_step,
)

BAND_ENDED = 3


class TimelineModelStates:
    """按 record/part 与 step 查询 ``airmodel`` 和 ``airband`` 列。"""

    __slots__ = ("_bands", "_parts", "_records")

    def __init__(
        self,
        parts: dict[int, tuple[tuple[float, ...], tuple[int, ...]]],
        records: set[int],
        bands: dict[int, tuple[tuple[float, ...], tuple[int, ...]]],
    ) -> None:
        self._parts = parts
        self._records = frozenset(records)
        self._bands = bands

    def has(self, record: int, part: int | None = None) -> bool:
        if part is None:
            return record in self._records
        return record * 0x10000 + part in self._parts

    def shown_at(self, record: int, part: int, step: int) -> bool:
        entry = self._parts.get(record * 0x10000 + part)
        if entry is None:
            return False
        times, shown = entry
        index = bisect_right(times, seconds_for_step(step)) - 1
        return index >= 0 and shown[index] == 1

    def mode_at(self, record: int, step: int) -> int:
        entry = self._bands.get(record)
        if entry is None:
            return BAND_ENDED
        times, modes = entry
        index = bisect_right(times, seconds_for_step(step)) - 1
        return modes[index] if index >= 0 else BAND_ENDED


def create_model_states(timeline: Any, record_count: int) -> TimelineModelStates:
    """校验并索引 airmodel/airband 列。"""
    times = timeline_column(timeline, "airmodel", "time")
    notes = timeline_column(timeline, "airmodel", "note")
    parts = timeline_column(timeline, "airmodel", "part")
    shown_values = timeline_column(timeline, "airmodel", "shown")
    if not (len(times) == len(notes) == len(parts) == len(shown_values)):
        raise ValueError("Model state columns must be parallel")
    indexed: dict[int, tuple[list[float], list[int]]] = {}
    records: set[int] = set()
    for index, (raw_time, raw_note, raw_part, raw_shown) in enumerate(
        zip(times, notes, parts, shown_values, strict=True)
    ):
        record = int(raw_note)
        part = int(raw_part)
        shown = int(raw_shown)
        if record < 0 or record >= record_count:
            raise ValueError(
                f"Model event {index} names record {record} of {record_count}"
            )
        if index > 0 and float(raw_time) < float(times[index - 1]):
            raise ValueError(f"Model event {index} is out of time order")
        if shown > 1:
            raise ValueError(f"Model event {index} has invalid state {shown}")
        entry = indexed.setdefault(record * 0x10000 + part, ([], []))
        entry[0].append(float(raw_time))
        entry[1].append(shown)
        if not is_ground_part(part):
            records.add(record)

    band_time = timeline_column(timeline, "airband", "time")
    band_note = timeline_column(timeline, "airband", "note")
    band_mode = timeline_column(timeline, "airband", "mode")
    if not (len(band_time) == len(band_note) == len(band_mode)):
        raise ValueError("AIR band columns must be parallel")
    bands: dict[int, tuple[list[float], list[int]]] = {}
    for index, (raw_time, raw_note, raw_mode) in enumerate(
        zip(band_time, band_note, band_mode, strict=True)
    ):
        record = int(raw_note)
        mode = int(raw_mode)
        if record < 0 or record >= record_count:
            raise ValueError(
                f"Band event {index} names record {record} of {record_count}"
            )
        if index > 0 and float(raw_time) < float(band_time[index - 1]):
            raise ValueError(f"Band event {index} is out of time order")
        if mode > BAND_ENDED:
            raise ValueError(f"Band event {index} has invalid mode {mode}")
        entry = bands.setdefault(record, ([], []))
        entry[0].append(float(raw_time))
        entry[1].append(mode)
    return TimelineModelStates(
        {key: (tuple(value[0]), tuple(value[1])) for key, value in indexed.items()},
        records,
        {key: (tuple(value[0]), tuple(value[1])) for key, value in bands.items()},
    )


__all__ = ["BAND_ENDED", "TimelineModelStates", "create_model_states"]
