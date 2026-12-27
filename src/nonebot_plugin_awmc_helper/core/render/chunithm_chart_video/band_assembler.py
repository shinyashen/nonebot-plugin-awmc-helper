"""落雪 ``notes/bandAssembler.ts`` 的 HOLD band 逐帧组装。"""

from __future__ import annotations

from bisect import bisect_right
from typing import Any
from dataclasses import dataclass

from .hold_band import HOLD_VERTEX_BYTES, ZeroDepthState
from .band_frame import (
    plan_band,
    region_records,
    write_band_frame_words,
)
from .note_space import select_hit_depth
from .band_writer import create_band_writer
from .draw_groups import sort_key
from .timeline_columns import timeline_column

BAND_ENDED = 3
WIDEST = 16


@dataclass(frozen=True, slots=True)
class BandStateColumns:
    time: tuple[float, ...]
    note: tuple[int, ...]
    state: tuple[int, ...]


def band_columns_of(timeline: Any) -> BandStateColumns:
    return BandStateColumns(
        timeline_column(timeline, "band", "time"),
        timeline_column(timeline, "band", "note"),
        timeline_column(timeline, "band", "state"),
    )


class BandStates:
    __slots__ = ("_entries", "_record_count", "note", "state", "time")

    def __init__(
        self,
        table: BandStateColumns,
        record_count: int,
    ) -> None:
        if not (len(table.time) == len(table.note) == len(table.state)):
            raise ValueError(
                "Band columns must be parallel: "
                f"{len(table.time)} times, {len(table.note)} notes, "
                f"{len(table.state)} states"
            )
        self._record_count = record_count
        grouped: dict[int, tuple[list[float], list[int]]] = {}
        previous = float("-inf")
        for index, (time, note, state) in enumerate(
            zip(table.time, table.note, table.state, strict=True)
        ):
            note = int(note)
            if note < 0 or note >= record_count:
                raise ValueError(
                    f"Band event {index} names record {note} of {record_count}"
                )
            time = float(time)
            if index > 0 and time < previous:
                raise ValueError(f"Band event {index} is out of time order")
            previous = time
            entry = grouped.setdefault(note, ([], []))
            entry[0].append(time)
            entry[1].append(int(state))
        self._entries = {
            record: (tuple(values[0]), tuple(values[1]))
            for record, values in grouped.items()
        }

    def has(self, record: int) -> bool:
        return record in self._entries

    def state_at(self, record: int, step: int) -> int:
        if record < 0 or record >= self._record_count:
            return 0
        entry = self._entries.get(record)
        if entry is None:
            return 0
        times, states = entry
        index = bisect_right(times, step / 120.0) - 1
        return states[index] if index >= 0 else 0


def create_band_states(
    columns: BandStateColumns,
    record_count: int,
) -> BandStates:
    return BandStates(columns, record_count)


@dataclass(frozen=True, slots=True)
class BandInstance:
    record: int
    profile: str
    first: int
    vertices: int
    key: int
    scalar: float


class BandAssembler:
    __slots__ = (
        "_initial_key",
        "_layer",
        "_manager",
        "_plans",
        "_profile",
        "_regions",
        "_score",
        "_states",
        "_writer",
        "_zero_depths",
    )

    def __init__(
        self,
        *,
        score: Any,
        manager: Any,
        states: Any,
        profile: str,
        layer: int,
        initial_key: int,
        x87: str,
        writer: Any = None,
    ) -> None:
        self._score = score
        self._manager = manager
        self._states = states
        self._profile = profile
        self._layer = layer
        self._initial_key = initial_key
        self._writer = writer or create_band_writer()
        self._regions = region_records(score)
        self._plans: dict[int, Any] = {}
        self._zero_depths: dict[int, ZeroDepthState] = {}

    def assemble(
        self,
        step: int,
        now_frames: float,
        records: Any,
        count: int,
        buffer: Any,
        out: list[Any],
    ) -> None:
        buffer.reset()
        out.clear()
        for position in range(count):
            record = int(records[position])
            select_hit_depth(self._manager, record)
            if not self._states.has(record):
                continue
            band_state = self._states.state_at(record, step)
            if band_state == BAND_ENDED:
                continue
            plan = self._plans.get(record)
            if plan is None:
                plan = plan_band(
                    self._score.records[record],
                    self._regions,
                )
                self._plans[record] = plan
            args = [0] * 6
            write_band_frame_words(
                args,
                plan,
                self._manager,
                self._score,
                now_frames,
                band_state,
            )
            zero = self._zero_depths.get(
                record,
                ZeroDepthState(),
            )
            result = self._writer.write(
                buffer.bytes(),
                buffer.offset() * HOLD_VERTEX_BYTES,
                type(
                    "_Input",
                    (),
                    {
                        "args": list(args),
                        "lane": plan.lane,
                        "width": plan.width,
                        "manager": self._manager,
                        "score": self._score,
                        "zero_depth": zero,
                        "x87": "extended",
                    },
                )(),
            )
            result_any: Any = result
            next_zero = (
                result_any.zero_depth
                if hasattr(result_any, "zero_depth")
                else result_any.get("zeroDepth", zero)
            )
            self._zero_depths[record] = next_zero
            if getattr(result, "cleared", False):
                continue
            vertices = int(getattr(result_any, "vertices"))
            first = buffer.commit(vertices)
            out.append(
                BandInstance(
                    record=record,
                    profile=self._profile,
                    first=first,
                    vertices=vertices,
                    key=sort_key(
                        self._initial_key,
                        self._layer,
                        (WIDEST - plan.width) & 255,
                    ),
                    scalar=float(getattr(result_any, "scalar")),
                )
            )


def create_band_assembler(input: Any) -> BandAssembler:
    if isinstance(input, dict):
        return BandAssembler(**input)
    return BandAssembler(
        score=input.score,
        manager=input.manager,
        states=input.states,
        profile=input.profile,
        layer=input.layer,
        initial_key=(
            input.initial_key if hasattr(input, "initial_key") else input.initialKey
        ),
        x87=getattr(input, "x87", "extended"),
        writer=getattr(input, "writer", None),
    )


__all__ = [
    "BAND_ENDED",
    "BandAssembler",
    "BandInstance",
    "BandStateColumns",
    "BandStates",
    "band_columns_of",
    "create_band_assembler",
    "create_band_states",
]
