"""落雪 ``notes/slideAssembler.ts`` 的 SLIDE 三层 band 组装。"""

from __future__ import annotations

from bisect import bisect_right
from typing import Any

from .pack import Pack, PackEntry
from .evaluate import depth_argument
from .band_frame import region_key_at, region_records
from .note_space import depth_at, select_hit_depth
from .draw_groups import sort_key
from .extap_clock import timeline_frames_at
from .note_matrix import NOTE_WIDTHS
from .note_timing import effective_time
from .bands_runtime import SlidePoint, slide_bands
from .record_fields import int_field, float_field, uint8_field
from .band_assembler import BandInstance, BandStateColumns
from .timeline_columns import timeline_column

FRAMES_PER_MS = 0.05999999865889549
RESOURCES = ((1, 2, 3), (0, -1, 3), (5, 6, 3))
PRIMITIVES = (4, 3, 3)
HOLD_VERTEX_BYTES = 24


def _f32(value: float) -> float:
    import numpy as np

    return float(np.float32(value))


def slide_columns_of(timeline: Any) -> BandStateColumns:
    return BandStateColumns(
        timeline_column(timeline, "slide", "time"),
        timeline_column(timeline, "slide", "note"),
        timeline_column(timeline, "slide", "mode"),
    )


class _ZeroCamera:
    def primitive(self, position, offset):
        return 0.0


class SlideBandAssembler:
    __slots__ = (
        "_events",
        "_manager",
        "_pack",
        "_plans",
        "_regions",
        "_score",
        "_timeline",
    )

    def __init__(self, *, score: Any, manager: Any, pack: Any, timeline: Any):
        self._score = score
        self._manager = manager
        self._pack = pack
        self._timeline = timeline
        self._regions = region_records(score)
        self._plans: dict[int, dict[str, Any]] = {}
        self._events: dict[int, list[tuple[float, int]]] = {}

        for index, record in enumerate(score.records):
            if int_field(record, 0x10, ("primary_type", "type")) != 2:
                continue
            joints = (
                score.slide_joints.get(index)
                if hasattr(score, "slide_joints")
                else None
            )
            if joints is None:
                raise ValueError(f"SLIDE record {index} has no joints")
            kind = min(
                2,
                max(
                    0,
                    int_field(
                        record,
                        0x98,
                        ("slide_kind", "kind"),
                    ),
                ),
            )
            profiles = tuple(
                (
                    None
                    if resource < 0
                    else f"note/band/slide/{PRIMITIVES[layer]}/{resource}"
                )
                for layer, resource in enumerate(RESOURCES[kind])
            )
            orders = tuple(
                (None if profile is None else self._order(profile))
                for profile in profiles
            )
            width = (
                NOTE_WIDTHS[
                    int_field(
                        record,
                        0x2C,
                        ("width_index",),
                    )
                ]
                if 0 <= int_field(record, 0x2C, ("width_index",)) < len(NOTE_WIDTHS)
                else 0
            )
            points = [
                (
                    record,
                    int_field(record, 0x28, ("lane",)),
                    width,
                    int_field(
                        record,
                        0x70,
                        ("head_key", "timeline_key", "key"),
                    ),
                    1,
                )
            ]
            for joint in joints:
                joint_lane = int_field(
                    joint,
                    0x10,
                    ("lane", "end_lane"),
                )
                raw_width_index = int_field(
                    joint,
                    0x20,
                    ("width_index", "end_width_index"),
                )
                joint_width = (
                    NOTE_WIDTHS[raw_width_index]
                    if 0 <= raw_width_index < len(NOTE_WIDTHS)
                    else 0
                )
                key = region_key_at(
                    self._regions,
                    joint,
                    joint_lane,
                    float(joint_width),
                )
                shown = uint8_field(
                    joint,
                    0x14,
                    ("closes_chain", "shown", "closes"),
                    default=0,
                )
                points.append(
                    (
                        joint,
                        joint_lane,
                        joint_width,
                        key,
                        shown,
                    )
                )
            self._plans[index] = {
                "points": points,
                "profiles": profiles,
                "layers": tuple(order.layer if order else 0 for order in orders),
                "initial_keys": tuple(
                    order.initial_key if order else 0 for order in orders
                ),
                "width": width,
            }
        columns = slide_columns_of(timeline)
        if not (len(columns.time) == len(columns.note) == len(columns.state)):
            raise ValueError("SLIDE timeline columns must be parallel")
        previous = float("-inf")
        for index, (time, note, mode) in enumerate(
            zip(
                columns.time,
                columns.note,
                columns.state,
                strict=True,
            )
        ):
            note = int(note)
            mode = int(mode)
            time = float(time)
            if (
                note not in self._plans
                or not __import__("math").isfinite(time)
                or mode > 3
                or (index > 0 and time < previous)
            ):
                raise ValueError(f"Invalid SLIDE event {index}")
            previous = time
            self._events.setdefault(note, []).append((time, mode))

    def _order(self, profile: str) -> Any:
        entry = self._pack.entries.get(profile)
        if entry is None:
            raise ValueError(f"缺少 SLIDE band profile {profile}")
        meta = entry.meta
        initial_key = meta.get("initialKey")
        layer = meta.get("layer")
        if type(initial_key) is not int or type(layer) is not int:
            raise ValueError(f"band profile {profile} 缺少 initial sort key")
        return type(
            "_Order",
            (),
            {
                "layer": layer,
                "initial_key": initial_key,
            },
        )()

    def _point(
        self,
        position: Any,
        *,
        lane: int,
        width: int,
        key: int,
        flag: int,
    ) -> SlidePoint:
        time_ms = float_field(
            position,
            0x08,
            ("time_ms", "time", "end_time_ms"),
        )
        time_frames = _f32(_f32(time_ms) * FRAMES_PER_MS)
        te = effective_time(
            self._manager,
            self._score,
            key,
            time_frames,
        )
        now_frames = float(self._manager.now_frames)
        z = depth_at(
            self._manager,
            depth_argument(te, now_frames),
            1,
            1,
            self._score.scroll,
        )
        return SlidePoint(
            lane=_f32(_f32(width * 0.5) + lane),
            width=_f32(width),
            z=z,
            time_ms=time_ms,
            flag=flag,
        )

    def append(self, record: int, time: float, mode: int) -> None:
        if record in self._plans:
            self._events.setdefault(record, []).append((float(time), int(mode)))

    def clear(self) -> None:
        self._events.clear()

    def assemble(
        self,
        step: int,
        now_frames: float,
        records: Any,
        count: int,
        buffer: Any,
        out: list[BandInstance],
    ) -> None:
        self._manager.now_frames = _f32(now_frames)
        now_ms = _f32(_f32(now_frames) * 16.66666603088379)
        now_seconds = step / 120.0
        for position in range(count):
            record = int(records[position])
            select_hit_depth(self._manager, record)
            plan = self._plans.get(record)
            if plan is None:
                continue
            events = self._events.get(record, ())
            # Keep the same stable ordering guarantee for live appends.
            events = sorted(events, key=lambda item: item[0])
            times = [item[0] for item in events]
            active = bisect_right(times, now_seconds) - 1
            if active < 0 or events[active][1] == 3:
                continue
            mode = events[active][1]
            # bands_runtime validates pass/sort metadata, while the assembler
            # contract only needs layer and initial key; fill neutral fields.
            entries = {}
            for profile in plan["profiles"]:
                if profile is None:
                    continue
                entry = self._pack.entries[profile]
                meta = dict(entry.meta)
                meta.setdefault("pass", 2)
                meta.setdefault("sortPosition", [0, 0, 0])
                meta.setdefault("sortDistanceOffset", 0)
                entries[profile] = PackEntry(
                    entry.name,
                    entry.kind,
                    entry.offset,
                    entry.length,
                    meta,
                )
            draw_pack = Pack(
                self._pack.version,
                self._pack.engine,
                entries,
                self._pack.data,
            )
            draws = slide_bands(
                pack=draw_pack,
                sort_depth_camera=_ZeroCamera(),  # type: ignore[arg-type]
                priority_width=plan["width"],
                points=tuple(
                    self._point(
                        position,
                        lane=lane,
                        width=width,
                        key=key,
                        flag=flag,
                    )
                    for position, lane, width, key, flag in plan["points"]
                ),
                now_ms=now_ms,
                mode=mode,
                phase=timeline_frames_at(self._manager, self._score),
                body_profile=plan["profiles"][0],
                centre_profile=plan["profiles"][1],
                pulse_profile=plan["profiles"][2],
            )
            layer_index = {"body": 0, "centre": 1, "pulse": 2}
            for draw in draws:
                if not draw.vertices:
                    continue
                layer = layer_index[draw.layer]
                first = buffer.commit(len(draw.vertices))
                start = first * HOLD_VERTEX_BYTES
                for vertex in draw.vertices:
                    from .hold_band import _write_vertex

                    start = _write_vertex(buffer.bytes(), start, vertex)
                out.append(
                    BandInstance(
                        record=record,
                        profile=draw.profile,
                        first=first,
                        vertices=len(draw.vertices),
                        key=sort_key(
                            plan["initial_keys"][layer],
                            plan["layers"][layer],
                            (16 - plan["width"]) & 255,
                        ),
                        scalar=draw.scalar,
                    )
                )


def create_slide_band_assembler(
    input: Any,
    manager: Any = None,
    pack: Any = None,
    timeline: Any = None,
) -> SlideBandAssembler:
    if manager is not None:
        return SlideBandAssembler(
            score=input,
            manager=manager,
            pack=pack,
            timeline=timeline,
        )
    if isinstance(input, dict):
        return SlideBandAssembler(**input)
    return SlideBandAssembler(
        score=input.score,
        manager=input.manager,
        pack=input.pack,
        timeline=input.timeline,
    )


__all__ = [
    "SlideBandAssembler",
    "create_slide_band_assembler",
    "slide_columns_of",
]
