"""落雪 ``notes/airBandAssembler.ts`` 的 AIR band 逐帧组装。"""

from __future__ import annotations

from types import SimpleNamespace
from bisect import bisect_right
from typing import Any

from .air_band import create_air_band
from .evaluate import depth_argument
from .note_space import select_hit_depth
from .air_runtime import AirBandStatics
from .draw_groups import sort_key
from .note_timing import effective_time
from .band_assembler import BandInstance, BandStateColumns
from .timeline_columns import timeline_column

HOLD_VERTEX_BYTES = 24


def air_band_columns_of(timeline: Any) -> BandStateColumns:
    return BandStateColumns(
        timeline_column(timeline, "airband", "time"),
        timeline_column(timeline, "airband", "note"),
        timeline_column(timeline, "airband", "mode"),
    )


class AirBandAssembler:
    __slots__ = (
        "_events",
        "_manager",
        "_plans",
        "_score",
        "_statics",
        "_writer",
    )

    def __init__(
        self,
        *,
        score: Any,
        manager: Any,
        timeline: Any,
        plans: dict[int, Any],
    ) -> None:
        self._score = score
        self._manager = manager
        self._plans = plans
        self._events = {record: [] for record in plans}
        self._writer = create_air_band()
        self._statics = AirBandStatics()
        columns = air_band_columns_of(timeline)
        if not (len(columns.time) == len(columns.note) == len(columns.state)):
            raise ValueError("AIR band timeline columns must be parallel")
        previous = float("-inf")
        for index, (time, note, mode) in enumerate(
            zip(
                columns.time,
                columns.note,
                columns.state,
                strict=True,
            )
        ):
            owner = int(note)
            if owner not in plans:
                continue
            time = float(time)
            mode = int(mode)
            if (
                not __import__("math").isfinite(time)
                or mode > 3
                or (index > 0 and time < previous)
            ):
                raise ValueError(f"Invalid AIR band event {index}")
            previous = time
            self._events[owner].append((time, mode))

    def append(self, record: int, time: float, mode: int) -> None:
        if record in self._plans:
            self._events[record].append((float(time), int(mode)))

    def clear(self) -> None:
        for events in self._events.values():
            events.clear()

    def assemble(
        self,
        step: int,
        now_frames: float,
        records: Any,
        count: int,
        buffer: Any,
        out: list[Any],
    ) -> None:
        now = float(__import__("numpy").float32(now_frames))
        now_seconds = step / 120.0
        for position in range(count):
            record = int(records[position])
            plan = self._plans.get(record)
            if plan is None:
                continue
            select_hit_depth(self._manager, record)
            events = sorted(
                self._events.get(record, ()),
                key=lambda item: item[0],
            )
            active = (
                bisect_right(
                    [item[0] for item in events],
                    now_seconds,
                )
                - 1
            )
            if active < 0 or events[active][1] == 3:
                continue
            mode = events[active][1]
            times = []
            depth_args = []
            for time_frames, key in zip(
                plan["times"],
                plan["keys"],
                strict=True,
            ):
                te = effective_time(
                    self._manager,
                    self._score,
                    key,
                    time_frames,
                )
                depth_args.append(depth_argument(te, now))
                times.append(float(__import__("numpy").float32(time_frames - now)))
            start = buffer.offset()
            result = self._writer.write_air_band(
                buffer.bytes(),
                start * HOLD_VERTEX_BYTES,
                SimpleNamespace(
                    mode=mode,
                    depth_args=depth_args,
                    times=times,
                    narrow=int(plan["narrow"]),
                    generator=plan["generator"],
                    elements=plan["elements"],
                    joints=tuple(
                        {"enabled": profile is not None} for profile in plan["profiles"]
                    ),
                    manager=self._manager,
                    score=self._score,
                    statics=self._statics,
                    x87="extended",
                ),
            )
            self._statics = result.statics
            if result.early:
                continue
            source = 0
            for layer, joint in enumerate(result.joints):
                vertices = 0 if joint.untouched else joint.count
                profile = plan["profiles"][layer]
                if profile is not None and vertices:
                    first = buffer.commit(vertices)
                    out.append(
                        BandInstance(
                            record=record,
                            profile=profile,
                            first=first,
                            vertices=vertices,
                            key=sort_key(
                                plan["initial_keys"][layer],
                                plan["layers"][layer],
                                plan["priority"],
                            ),
                            scalar=joint.scalar,
                        )
                    )
                source += vertices


def create_air_band_assembler(
    input: Any = None,
    *,
    score: Any = None,
    manager: Any = None,
    timeline: Any = None,
    plans: dict[int, Any] | None = None,
) -> AirBandAssembler:
    if score is not None:
        return AirBandAssembler(
            score=score,
            manager=manager,
            timeline=timeline,
            plans=plans or {},
        )
    if isinstance(input, dict):
        return AirBandAssembler(**input)
    return AirBandAssembler(
        score=input.score,
        manager=input.manager,
        timeline=input.timeline,
        plans=input.plans,
    )


__all__ = [
    "AirBandAssembler",
    "air_band_columns_of",
    "create_air_band_assembler",
]
