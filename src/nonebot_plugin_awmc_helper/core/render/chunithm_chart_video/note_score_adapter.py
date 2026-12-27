"""把 ``LxchuScore`` / ``LxchuLifecycle`` 接到上游 shaped Notes 输入。

上游 Notes 层消费的是 ``NoteScore``、baked timeline、``MotionTracks`` 与对象生命期，
而不是 Python 领域对象。本模块只做形状与数值转换；两条谱面路径都保留同一份语义：

- C2S 直接复用 postProcess 后的记录与 canonical vectors，避免二次构造；
- ``lxchu/1`` 从领域对象重建相同的 32/36/356-byte 行布局与区域 key；
- 生命周期、judge、band 与 AIR 观测统一落到 bake timeline；
- ``MotionTrackSet`` 转成上游 ``motionFramesOf`` 消费的并行数组。
"""

from __future__ import annotations

import struct
from types import SimpleNamespace
from typing import Any, cast
from dataclasses import dataclass
from collections.abc import Mapping, Sequence

import numpy as np

from .score import (
    JOINT_BYTES,
    SAMPLE_BYTES,
    EventTable,
    NoteScoreView,
)
from .note_space import ScrollRow, ScrollTable
from .note_matrix import width_index
from .live_playback import LivePlaybackData
from .lifecycle_model import (
    PRIMARY_CLASSES,
    SECONDARY_CLASSES,
    ObjectRun,
    NoteObject,
    JudgeEmission,
    ModelEmission,
)
from ...games.chunithm.chart_preview.chart_bake import (
    BakeMeta,
    BakedTimeline,
    bake_events,
)
from ...games.chunithm.chart_preview.lxchu_events import (
    RESOLUTION,
    LxchuAir,
    LxchuNote,
    LxchuScore,
    LxchuAirHold,
    LxchuAirSlide,
    LxchuTimeline,
    LxchuObjectKind,
    barline_ticks,
    region_key_at,
    chart_last_tick,
)
from ...games.chunithm.chart_preview.lxchu_lifecycle import (
    LxchuJudgePart,
    LxchuLifecycle,
)

NOTE_BYTES = 0x164
TICK_BYTES = 0x20
_STEP_SECONDS = 1.0 / 120.0
_EX_EFFECTS = (
    "up",
    "down",
    "center",
    "rcircle",
    "lcircle",
    "rside",
    "lside",
    "both",
)
_AIR_DIRECTIONS = (
    "up",
    "upright",
    "upleft",
    "down",
    "downright",
    "downleft",
)
_AIR_COLOURS = ("default", "green", "pink")
_CRUSH_COLOURS = (
    "default",
    "red",
    "orange",
    "yellow",
    "lime",
    "green",
    "aqua",
    "cyan",
    "darkgreen",
    "blue",
    "purple",
    "violet",
    "pink",
    "gray",
    "black",
    "none",
)
_TYPE = {
    LxchuObjectKind.TAP: 0,
    LxchuObjectKind.HOLD: 1,
    LxchuObjectKind.SLIDE: 2,
    LxchuObjectKind.FLICK: 6,
    LxchuObjectKind.CRUSH: 9,
    LxchuObjectKind.MINE: 11,
    LxchuObjectKind.SLA: 12,
}
_LONG_PATH = {1: "tail", 2: "joint"}
_SAMPLE_HEIGHT_SCALE = np.float32(0.1)


def _value(value: Any, *names: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
        return default
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _timeline_view(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray, memoryview)):
        from ...games.chunithm.chart_preview.chart_timeline import Timeline

        return Timeline.from_bytes(value)
    return value


def _normalized_timeline(value: Any) -> Any:
    timeline = _timeline_view(value)
    events = getattr(timeline, "events", None)
    if not isinstance(events, Mapping):
        return timeline
    return BakedTimeline(
        events={
            kind: tuple(_normalized_event(kind, row) for row in rows)
            for kind, rows in events.items()
        },
        notes=tuple(getattr(timeline, "notes", ())),
        duration=float(getattr(timeline, "duration", 0.0)),
        meta=getattr(timeline, "meta"),
    )


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", float(value)))[0]


def _pack_u8(buffer: bytearray, offset: int, value: int) -> None:
    buffer[offset] = int(value) & 0xFF


def _pack_i32(buffer: bytearray, offset: int, value: int) -> None:
    struct.pack_into("<i", buffer, offset, int(value))


def _pack_f32(buffer: bytearray, offset: int, value: float) -> None:
    struct.pack_into("<f", buffer, offset, float(value))


def _write_tick_position(
    buffer: bytearray,
    offset: int,
    tick: int,
    time_ms: float,
) -> None:
    """按 C2S ``writePosition`` 的行布局写 measure/beat/time。"""
    from ...games.chunithm.chart_preview.c2s.position import write_position

    measure, remainder = divmod(int(tick), RESOLUTION)
    position = bytearray(12)
    write_position(position, measure, remainder, RESOLUTION)
    buffer[offset : offset + 12] = position
    _pack_f32(buffer, offset + 8, time_ms)


@dataclass(frozen=True, slots=True)
class ShapedNoteRecord:
    """带原始 getter 与上游属性别名的 356-byte note 行。"""

    raw: EventTable

    def get_int32(self, offset: int, little: bool = True) -> int:
        return self.raw.get_int32(offset, little)

    def get_uint8(self, offset: int, little: bool = False) -> int:
        return self.raw.get_uint8(offset)

    def get_float32(self, offset: int, little: bool = True) -> float:
        return self.raw.get_float32(offset, little)

    @property
    def time_ms(self) -> float:
        return self.raw.get_float32(0x08)

    @property
    def primary_type(self) -> int:
        return self.raw.get_int32(0x10)

    @property
    def type(self) -> int:
        return self.primary_type

    @property
    def secondary_type(self) -> int:
        return self.raw.get_int32(0x14)

    @property
    def primary_end_time_ms(self) -> float:
        return self.raw.get_float32(0x38)

    @property
    def secondary_end_time_ms(self) -> float:
        return self.raw.get_float32(0x20)

    @property
    def head_key(self) -> int:
        return self.raw.get_int32(0x70)

    @property
    def tail_key(self) -> int:
        return self.raw.get_int32(0x74)

    @property
    def timeline_key(self) -> int:
        return self.head_key

    @property
    def lane(self) -> int:
        return self.raw.get_int32(0x28)

    @property
    def width_index(self) -> int:
        return self.raw.get_int32(0x2C)

    @property
    def tail_time_ms(self) -> float:
        return self.secondary_end_time_ms

    @property
    def hold_tail_time_ms(self) -> float:
        return self.primary_end_time_ms

    @property
    def tail_element(self) -> int:
        return self.raw.get_uint8(0x24)

    @property
    def air_direction(self) -> int:
        return self.raw.get_int32(0x90)

    @property
    def air_colour(self) -> int:
        return self.raw.get_int32(0x94)

    @property
    def slide_kind(self) -> int:
        return self.raw.get_int32(0x98)

    @property
    def air_height_tenths(self) -> int:
        return self.raw.get_int32(0x9C)

    @property
    def marker(self) -> int:
        return self.raw.get_uint8(0x8C)

    @property
    def group(self) -> float:
        return self.raw.get_float32(0x00)

    @property
    def beat(self) -> float:
        return self.raw.get_float32(0x04)


@dataclass(frozen=True, slots=True)
class ShapedMotionTracks:
    """``notes/motionFrames.ts`` 的 ``MotionTracks`` 字段集。"""

    speed_row: int
    records: tuple[int, ...]
    parts: tuple[int, ...]
    models: tuple[int, ...]
    firsts: tuple[int, ...]
    offsets: tuple[int, ...]
    frames: tuple[float, ...]

    @property
    def speedRow(self) -> int:
        return self.speed_row


@dataclass(frozen=True, slots=True)
class AdaptedNoteChart:
    """一种谱面输入格式统一后的完整 Notes 构造输入。"""

    score: NoteScoreView
    timeline: Any
    motion: Any = None
    lifetimes: Any = None
    live_playback: Any = None
    effects: Any = None
    mirrored: Any = None

    @property
    def livePlayback(self) -> Any:
        return self.live_playback


def _event(hex_string: str, size: int) -> EventTable:
    if len(hex_string) != size * 2:
        raise ValueError(f"A canonical row must be {size} bytes")
    raw = bytearray(size)
    for index in range(size):
        pair = hex_string[index * 2 : index * 2 + 2]
        raw[index] = 0 if pair == "--" else int(pair, 16)
    return EventTable(bytes(raw))


def _rows(items: Any, size: int) -> tuple[EventTable, ...]:
    if items is None:
        return ()
    output: list[EventTable] = []
    for item in items:
        if isinstance(item, str):
            output.append(_event(item, size))
        elif isinstance(item, Mapping) and isinstance(item.get("hex"), str):
            output.append(_event(item["hex"], size))
        else:
            raise TypeError("A canonical row must be masked hex")
    return tuple(output)


def _note_vectors(canonical: Any, index: int) -> Mapping[str, Any]:
    notes = _value(_value(canonical, "vectors", default={}), "0x15c", default={})
    items = _value(notes, "items", default=())
    if index >= len(items):
        return {}
    return _value(items[index], "vectors", default={}) or {}


def _canonical_rows(
    canonical: Any,
    index: int,
    key: str,
    size: int,
) -> tuple[EventTable, ...]:
    vector = _value(_note_vectors(canonical, index), key, default={})
    return _rows(_value(vector, "items", default=None), size)


def _scroll_table(timeline: LxchuTimeline) -> ScrollTable:
    rows = tuple(
        ScrollRow(
            start=_f32(timeline.ms_at_tick(event.start_tick)),
            end=_f32(timeline.ms_at_tick(event.end_tick)),
            value=_f32(event.value),
        )
        for event in sorted(timeline.scrolls, key=lambda item: item.start_tick)
    )
    table = ScrollTable(rows=rows)
    table.register_immutable()
    return table


def _keyed_timeline(
    timeline: LxchuTimeline,
) -> dict[int, tuple[tuple[float, float, float], ...]]:
    grouped: dict[int, list[tuple[float, float, float]]] = {}
    for event in sorted(timeline.speeds, key=lambda item: item.start_tick):
        grouped.setdefault(event.layer, []).append(
            (
                _f32(timeline.ms_at_tick(event.start_tick)),
                _f32(timeline.ms_at_tick(event.end_tick)),
                _f32(event.value),
            )
        )
    return {key: tuple(rows) for key, rows in sorted(grouped.items())}


def _bar_times(score: LxchuScore) -> tuple[float, ...]:
    binding = getattr(score, "c2s", None)
    if binding is not None:
        return tuple(_f32(float(line.position.time_ms)) for line in binding.lines[2])
    last = chart_last_tick(score)
    return tuple(
        _f32(score.timeline.ms_at_tick(tick))
        for tick in barline_ticks(score.timeline, last)
    )


def _canonical_score(score: LxchuScore, mirror: bool) -> NoteScoreView:
    binding = score.c2s
    assert binding is not None
    records = tuple(
        ShapedNoteRecord(EventTable(bytes(raw.record.view)))
        for raw in binding.raw_notes
    )
    canonical = binding.canonical
    slide_joints: dict[int, tuple[EventTable, ...]] = {}
    air_slides: dict[int, tuple[EventTable, ...]] = {}
    air_holds: dict[int, tuple[EventTable, ...]] = {}
    ladders: dict[int, Any] = {}
    ticks: dict[int, tuple[EventTable, ...]] = {}
    secondary_ticks: dict[int, tuple[EventTable, ...]] = {}
    for index, raw in enumerate(binding.raw_notes):
        record_ticks = _canonical_rows(canonical, index, "0x148", TICK_BYTES)
        if record_ticks:
            ticks[index] = record_ticks
        attached = _canonical_rows(canonical, index, "0x158", TICK_BYTES)
        if attached:
            secondary_ticks[index] = attached
        if raw.secondary_type == 8:
            joints = _canonical_rows(canonical, index, "0x50", JOINT_BYTES)
            if not joints:
                raise ValueError(f"AIR slide record {index} has no joints")
            air_slides[index] = joints
        elif raw.secondary_type == 5:
            elements = _canonical_rows(canonical, index, "0x50", JOINT_BYTES)
            air_holds[index] = elements
        if raw.type_code == 2:
            joints = _canonical_rows(canonical, index, "0x40", JOINT_BYTES)
            if joints:
                slide_joints[index] = joints
        elif raw.type_code == 9:
            joints = _canonical_rows(canonical, index, "0x40", JOINT_BYTES)
            if joints:
                samples = _canonical_rows(canonical, index, "0x60", SAMPLE_BYTES)
                ladders[index] = SimpleNamespace(joints=joints, samples=samples)
    return NoteScoreView(
        records=records,
        timeline=_keyed_timeline(score.timeline),
        scroll=_scroll_table(score.timeline),
        mirror=bool(_value(binding.chart.score.run, "mirror", default=mirror)),
        bar_times=_bar_times(score),
        slide_joints=slide_joints,
        air_slides=air_slides,
        air_holds=air_holds,
        ladders=ladders,
        ticks=ticks,
        secondary_ticks=secondary_ticks,
    )


def _enum_or_zero(values: Sequence[str], value: str | None) -> int:
    if value is None:
        return 0
    try:
        return tuple(values).index(value)
    except ValueError:
        return 0


def _kind_type(note: LxchuNote) -> int:
    if note.kind is LxchuObjectKind.TAP and note.ex_effect is not None:
        return 4
    return _TYPE[note.kind]


def _tail_lane_width(note: LxchuNote) -> tuple[int, int]:
    if note.kind is LxchuObjectKind.SLIDE and note.segments:
        tail = note.segments[-1]
        return tail.lane, width_index(tail.width)
    return note.lane, width_index(note.width)


def _joint_table(
    tick: int,
    time_ms: float,
    lane: int,
    width: int,
    *,
    height: int = 0,
    closes: bool = False,
    serial: int = 0,
) -> EventTable:
    raw = bytearray(JOINT_BYTES)
    _write_tick_position(raw, 0, tick, time_ms)
    _pack_i32(raw, 0x0C, serial)
    _pack_i32(raw, 0x10, lane)
    _pack_u8(raw, 0x14, int(closes))
    _pack_i32(raw, 0x18, height)
    _pack_i32(raw, 0x20, width_index(width))
    return EventTable(bytes(raw))


def _sample_table(
    tick: int,
    time_ms: float,
    lane: float,
    height: float,
    width: float,
    flag: int = 1,
) -> EventTable:
    raw = bytearray(SAMPLE_BYTES)
    _write_tick_position(raw, 0, tick, time_ms)
    _pack_f32(raw, 0x10, lane)
    _pack_f32(raw, 0x14, height)
    _pack_f32(raw, 0x18, width)
    _pack_u8(raw, 0x1C, flag)
    return EventTable(bytes(raw))


def _sample_joints(
    note: LxchuNote,
    timeline: LxchuTimeline,
) -> tuple[EventTable, ...]:
    """按上游 ``sampleJoints`` 在 CRUSH 主链上生成采样行。"""
    if note.kind is not LxchuObjectKind.CRUSH or note.crush_every <= 0:
        return ()
    joints = list(note.segments)
    if not joints:
        return ()
    step = int(note.crush_every)
    end_tick = joints[-1].end_tick
    if end_tick <= note.start_tick:
        return ()
    previous_lane = float(note.lane)
    previous_height = float(note.crush_height_tenths or 0) * 0.1
    previous_width = float(note.width)
    previous_tick = note.start_tick
    tick = note.start_tick
    joint_index = 0
    output: list[EventTable] = []
    while tick < end_tick:
        emitted = False
        while joint_index < len(joints):
            joint = joints[joint_index]
            joint_tick = joint.end_tick
            if tick < joint_tick and previous_tick != joint_tick:
                ratio = np.float32(tick - previous_tick) / np.float32(
                    joint_tick - previous_tick
                )
                lane = float(
                    np.float32(
                        np.float32(np.float32(joint.lane) - np.float32(previous_lane))
                        * ratio
                    )
                    + np.float32(previous_lane)
                )
                height = float(
                    np.float32(
                        np.float32(
                            np.float32(joint.height_tenths) * _SAMPLE_HEIGHT_SCALE
                        )
                        - np.float32(previous_height)
                    )
                    * ratio
                    + np.float32(previous_height)
                )
                width = float(
                    np.float32(
                        np.float32(np.float32(joint.width) - np.float32(previous_width))
                        * ratio
                    )
                    + np.float32(previous_width)
                )
                output.append(
                    _sample_table(
                        tick,
                        timeline.ms_at_tick(tick),
                        lane,
                        height,
                        width,
                    )
                )
                tick += step
                emitted = True
                break
            previous_lane = float(joint.lane)
            previous_tick = joint_tick
            previous_height = float(joint.height_tenths) * 0.1
            previous_width = float(joint.width)
            joint_index += 1
        if not emitted and joint_index >= len(joints):
            break
    if tick != end_tick:
        return tuple(output)
    last = joints[-1]
    output.append(
        _sample_table(
            end_tick,
            timeline.ms_at_tick(end_tick),
            float(last.lane),
            float(last.height_tenths) * 0.1,
            float(last.width),
        )
    )
    return tuple(output)


def _domain_score(
    score: LxchuScore, mirror: bool
) -> tuple[
    NoteScoreView,
    dict[int, tuple[EventTable, ...]],
    dict[int, tuple[EventTable, ...]],
    dict[int, tuple[EventTable, ...]],
    dict[int, Any],
]:
    timeline = score.timeline
    records: list[ShapedNoteRecord] = []
    slide_joints: dict[int, tuple[EventTable, ...]] = {}
    air_slides: dict[int, tuple[EventTable, ...]] = {}
    air_holds: dict[int, tuple[EventTable, ...]] = {}
    ladders: dict[int, Any] = {}
    for index, note in enumerate(score.notes):
        raw = bytearray(NOTE_BYTES)
        start_time = _f32(timeline.ms_at_tick(note.start_tick))
        body_end_tick = (
            note.body_end_tick if note.body_end_tick is not None else note.end_tick
        )
        end_time = _f32(timeline.ms_at_tick(body_end_tick))
        _write_tick_position(raw, 0x00, note.start_tick, start_time)
        _write_tick_position(raw, 0x30, body_end_tick, end_time)
        primary = _kind_type(note)
        _pack_i32(raw, 0x10, primary)
        _pack_i32(raw, 0x14, 0)
        # ``LxchuScore`` 已由绑定阶段完成镜像；这里只记录最终 lane。
        _pack_i32(raw, 0x28, note.lane)
        _pack_i32(raw, 0x2C, width_index(note.width))
        _pack_i32(raw, 0x78, index)
        if note.ex_effect is not None:
            _pack_i32(raw, 0x88, _enum_or_zero(_EX_EFFECTS, note.ex_effect))
            _pack_u8(raw, 0x8C, 1)
        if note.kind is LxchuObjectKind.SLA:
            _pack_i32(raw, 0x70, int(note.sla_count or 0))
        else:
            _pack_i32(
                raw,
                0x70,
                region_key_at(score.notes, note.start_tick, note.lane, note.width),
            )
        if note.kind is LxchuObjectKind.HOLD:
            _pack_i32(
                raw,
                0x74,
                region_key_at(score.notes, body_end_tick, note.lane, note.width),
            )
        elif note.kind is LxchuObjectKind.SLIDE and note.segments:
            last = note.segments[-1]
            _pack_i32(
                raw,
                0x74,
                region_key_at(
                    score.notes,
                    last.end_tick,
                    last.lane,
                    last.width,
                ),
            )
        if note.kind is LxchuObjectKind.SLIDE:
            _pack_i32(raw, 0x98, 0)
            slide_joints[index] = tuple(
                _joint_table(
                    segment.end_tick,
                    timeline.ms_at_tick(segment.end_tick),
                    segment.lane,
                    segment.width,
                    closes=segment.shown,
                    serial=segment_index,
                )
                for segment_index, segment in enumerate(note.segments)
            )
        elif note.kind is LxchuObjectKind.CRUSH:
            _pack_i32(
                raw,
                0x94,
                _enum_or_zero(_CRUSH_COLOURS, note.crush_color),
            )
            _pack_i32(raw, 0x9C, int(note.crush_height_tenths or 0))
            _pack_i32(raw, 0x6C, int(note.crush_every))
            joints = tuple(
                _joint_table(
                    segment.end_tick,
                    timeline.ms_at_tick(segment.end_tick),
                    segment.lane,
                    segment.width,
                    height=segment.height_tenths,
                    closes=False,
                    serial=segment_index,
                )
                for segment_index, segment in enumerate(note.segments)
            )
            ladders[index] = SimpleNamespace(
                joints=joints,
                samples=_sample_joints(note, timeline),
            )
        for attachment in note.attachments:
            if isinstance(attachment, LxchuAir):
                _pack_i32(raw, 0x14, 3)
                _pack_i32(
                    raw,
                    0x90,
                    _enum_or_zero(_AIR_DIRECTIONS, attachment.direction),
                )
                _pack_i32(raw, 0x94, _enum_or_zero(_AIR_COLOURS, attachment.color))
            elif isinstance(attachment, LxchuAirHold):
                pass
        air_hold = next(
            (item for item in note.attachments if isinstance(item, LxchuAirHold)),
            None,
        )
        air_slide = next(
            (item for item in note.attachments if isinstance(item, LxchuAirSlide)),
            None,
        )
        if air_hold is not None:
            _pack_i32(raw, 0x14, 5)
            _pack_i32(raw, 0x94, _enum_or_zero(_AIR_COLOURS, air_hold.color))
            holds = [
                item for item in note.attachments if isinstance(item, LxchuAirHold)
            ]
            _write_tick_position(
                raw,
                0x18,
                holds[-1].end_tick,
                timeline.ms_at_tick(holds[-1].end_tick),
            )
            _pack_u8(raw, 0x24, int(holds[-1].shown))
            tail_lane, tail_width = _tail_lane_width(note)
            air_holds[index] = tuple(
                _joint_table(
                    item.end_tick,
                    timeline.ms_at_tick(item.end_tick),
                    tail_lane,
                    tail_width,
                    closes=True,
                    serial=element_index,
                )
                for element_index, item in enumerate(holds[:-1])
                if item.shown
            )
        elif air_slide is not None:
            _pack_i32(raw, 0x14, 8)
            _pack_i32(raw, 0x94, _enum_or_zero(_AIR_COLOURS, air_slide.color))
            _pack_i32(raw, 0x9C, int(air_slide.height_tenths))
            _write_tick_position(
                raw,
                0x18,
                air_slide.segments[-1].end_tick,
                timeline.ms_at_tick(air_slide.segments[-1].end_tick),
            )
            air_slides[index] = tuple(
                _joint_table(
                    segment.end_tick,
                    timeline.ms_at_tick(segment.end_tick),
                    segment.lane,
                    segment.width,
                    height=segment.height_tenths,
                    closes=segment.shown,
                    serial=element_index,
                )
                for element_index, segment in enumerate(air_slide.segments)
            )
        records.append(ShapedNoteRecord(EventTable(bytes(raw))))
    view = NoteScoreView(
        records=tuple(records),
        timeline=_keyed_timeline(timeline),
        scroll=_scroll_table(timeline),
        mirror=mirror,
        bar_times=_bar_times(score),
        slide_joints=slide_joints,
        air_slides=air_slides,
        air_holds=air_holds,
        ladders=ladders,
    )
    return view, slide_joints, air_slides, air_holds, ladders


def adapt_note_score(score: LxchuScore, *, mirror: bool | None = None) -> NoteScoreView:
    """把两种谱面绑定结果转换为上游 ``NoteScore`` 形状。"""
    binding = getattr(score, "c2s", None)
    if binding is not None:
        selected = bool(binding.chart.score.run.mirror) if mirror is None else mirror
        return _canonical_score(score, selected)
    return _domain_score(score, bool(mirror))[0]


def _lifecycle_events(lifecycle: LxchuLifecycle) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = [
        {
            "kind": "judge",
            "time": item.step * _STEP_SECONDS,
            "note": item.note_index,
            "result": item.result,
            "phase": int(item.phase),
            "part": int(item.part),
        }
        for item in lifecycle.judgments
    ]
    for item in lifecycle.score.air_model_events:
        events.append(
            {
                "kind": "airmodel",
                "time": item.time_seconds,
                "note": item.note,
                "part": item.part,
                "shown": int(item.shown),
            }
        )
    for item in lifecycle.score.band_events:
        events.append(
            {
                "kind": "band",
                "time": item.time_seconds,
                "note": item.note,
                "state": item.state,
            }
        )
    for item in lifecycle.score.slide_events:
        events.append(
            {
                "kind": "slide",
                "time": item.time_seconds,
                "note": item.note,
                "mode": item.mode,
            }
        )
    for item in lifecycle.score.air_band_events:
        events.append(
            {
                "kind": "airband",
                "time": item.time_seconds,
                "note": item.note,
                "mode": item.mode,
            }
        )
    return events


def _merged_timeline(
    primary: Any | None,
    state: Any | None,
    records: Sequence[ShapedNoteRecord],
    *,
    default_speed_row: int,
) -> BakedTimeline:
    primary = _timeline_view(primary)
    state = _timeline_view(state)
    primary_events = _timeline_events(primary)
    state_events = _timeline_events(state)
    state_kinds = set(state_events) if isinstance(state_events, Mapping) else set()
    events: dict[str, tuple[Mapping[str, Any], ...]] = {}
    if isinstance(primary_events, Mapping):
        for kind, rows in primary_events.items():
            if kind not in state_kinds:
                events[kind] = tuple(_normalized_event(kind, row) for row in rows)
    if isinstance(state_events, Mapping):
        for kind, rows in state_events.items():
            events[kind] = tuple(_normalized_event(kind, row) for row in rows)
    meta = getattr(primary, "meta", None)
    notes = _timeline_notes(primary)
    if not notes:
        notes = _timeline_notes(state)
    duration = max(
        (float(row.get("time", 0.0)) for rows in events.values() for row in rows),
        default=float(
            getattr(primary, "duration", 0.0) if primary is not None else 0.0
        ),
    )
    return BakedTimeline(
        events={kind: tuple(rows) for kind, rows in events.items()},
        notes=notes,
        duration=duration,
        meta=BakeMeta(
            duration_seconds=duration,
            measure_times_ms=getattr(meta, "measure_times_ms", None),
            note_count=len(records),
            unsupported=tuple(getattr(meta, "unsupported", ())),
            default_speed_row=int(
                getattr(
                    meta,
                    "default_speed_row",
                    default_speed_row,
                )
            ),
            appear_is_placeholder=False,
        ),
    )


def _timeline_events(timeline: Any) -> Mapping[str, tuple[Mapping[str, Any], ...]]:
    events = getattr(timeline, "events", None)
    if isinstance(events, Mapping):
        return events
    if timeline is None or not hasattr(timeline, "column"):
        return {}
    from ...games.chunithm.chart_preview.chart_timeline import SEGMENTS

    output: dict[str, tuple[Mapping[str, Any], ...]] = {}
    for segment, (columns, _order) in SEGMENTS.items():
        if segment == "note":
            continue
        count = int(timeline.count(segment))
        if count == 0:
            continue
        names = tuple(name for name, _kind in columns)
        values = {name: tuple(timeline.column(segment, name)) for name in names}
        output[segment] = tuple(
            {name: values[name][index] for name in names} for index in range(count)
        )
    return output


def _timeline_notes(timeline: Any) -> tuple[Mapping[str, Any], ...]:
    notes = getattr(timeline, "notes", None)
    if notes is not None:
        return tuple(notes)
    if timeline is None or not hasattr(timeline, "column"):
        return ()
    from ...games.chunithm.chart_preview.chart_timeline import SEGMENTS

    count = int(timeline.count("note"))
    if count == 0:
        return ()
    names = tuple(name for name, _kind in SEGMENTS["note"][0])
    return tuple(
        {name: timeline.column("note", name)[index] for name in names}
        for index in range(count)
    )


def _normalized_event(
    kind: str,
    row: Mapping[str, Any],
) -> Mapping[str, Any]:
    if kind != "judge" or "kind" in row:
        return row
    value = dict(row)
    value["kind"] = int(value.get("phase", 0))
    return value


@dataclass(frozen=True, slots=True)
class _ObjectLifetimes:
    records: tuple[int, ...]
    spawns: tuple[int, ...]
    removals: tuple[int, ...]


def _lifecycle_lifetimes(lifecycle: LxchuLifecycle) -> _ObjectLifetimes:
    return _ObjectLifetimes(
        records=tuple(item.index for item in lifecycle.timed),
        spawns=tuple(item.spawn_step for item in lifecycle.timed),
        removals=tuple(item.remove_step for item in lifecycle.timed),
    )


def _model_emissions(
    score: LxchuScore,
    record: int,
) -> tuple[ModelEmission, ...]:
    return tuple(
        ModelEmission(
            step=round(item.time_seconds * 120.0),
            phase=0,
            part=int(item.part),
            shown=int(item.shown),
        )
        for item in score.air_model_events
        if item.note == record
    )


def _lifecycle_runs(lifecycle: LxchuLifecycle) -> tuple[ObjectRun, ...]:
    score = lifecycle.score
    runs: list[ObjectRun] = []
    for index, note in enumerate(score.notes):
        spawn = lifecycle.timed[index].spawn_step
        removal = lifecycle.timed[index].remove_step
        models = _model_emissions(score, index)
        primary_name = PRIMARY_CLASSES.get(_kind_type(note))
        secondary_name = SECONDARY_CLASSES.get(
            3
            if any(isinstance(x, LxchuAir) for x in note.attachments)
            else 5
            if any(isinstance(x, LxchuAirHold) for x in note.attachments)
            else 8
            if any(isinstance(x, LxchuAirSlide) for x in note.attachments)
            else 0
        )
        if primary_name is not None and note.kind is not LxchuObjectKind.SLA:
            order = lifecycle._object_ranks.get((index, 8), index * 2)
            runs.append(
                ObjectRun(
                    object=NoteObject(index, primary_name, 8, spawn, order),
                    removal=removal,
                    judges=[
                        JudgeEmission(
                            item.step,
                            0,
                            item.result,
                            item.phase,
                            1 if item.part is LxchuJudgePart.PRIMARY else 2,
                            item.element,
                        )
                        for item in lifecycle.judgments
                        if item.note_index == index
                        and item.part is LxchuJudgePart.PRIMARY
                    ],
                    models=list(models),
                )
            )
        if secondary_name is not None and not (
            score.c2s is not None and note.kind is LxchuObjectKind.SLA
        ):
            order = lifecycle._object_ranks.get((index, 9), index * 2 + 1)
            runs.append(
                ObjectRun(
                    object=NoteObject(index, secondary_name, 9, spawn, order),
                    removal=removal,
                    judges=[
                        JudgeEmission(
                            item.step,
                            0,
                            item.result,
                            item.phase,
                            2,
                            item.element,
                        )
                        for item in lifecycle.judgments
                        if item.note_index == index
                        and item.part is LxchuJudgePart.SECONDARY
                    ],
                    models=list(models),
                )
            )
    return tuple(runs)


def _convert_runs(
    raw_runs: Sequence[Any],
    score: LxchuScore,
) -> tuple[ObjectRun, ...]:
    runs: list[ObjectRun] = []
    for run in raw_runs:
        obj = _value(run, "object", default=run)
        record = int(_value(obj, "record"))
        spawn = int(_value(obj, "spawn"))
        order = int(_value(obj, "order", default=record))
        slot = int(_value(obj, "slot", default=8))
        class_name = str(
            _value(
                obj,
                "class_name",
                "className",
                default=PRIMARY_CLASSES.get(primary_type_of(score, record), "Unknown"),
            )
        )
        converted = NoteObject(record, class_name, slot, spawn, order)
        judges = [
            JudgeEmission(
                int(_value(item, "step")),
                0,
                int(_value(item, "result", default=4)),
                int(
                    _value(
                        item,
                        "judge_phase",
                        default=_value(item, "phase", default=0),
                    )
                ),
                int(_value(item, "part", default=2 if slot == 9 else 1)),
                bool(_value(item, "element", default=False)),
            )
            for item in _value(run, "judges", default=())
        ]
        supplied_models = tuple(_value(run, "models", default=()))
        models = (
            tuple(
                ModelEmission(
                    int(_value(item, "step")),
                    int(_value(item, "phase", default=0)),
                    int(_value(item, "part")),
                    int(_value(item, "shown")),
                )
                for item in supplied_models
            )
            if supplied_models
            else _model_emissions(score, record)
        )
        runs.append(
            ObjectRun(
                object=converted,
                removal=int(_value(run, "removal")),
                judges=judges,
                models=list(models),
            )
        )
    return tuple(runs)


def primary_type_of(score: LxchuScore, record: int) -> int:
    c2s = getattr(score, "c2s", None)
    if c2s is not None:
        return int(c2s.raw_notes[record].type_code)
    return _kind_type(score.notes[record])


def adapt_motion_tracks(motion: Any, speed_row: int | None = None) -> Any:
    """把 ``MotionTrackSet`` 转为 ``motionFramesOf`` 的列式 ``MotionTracks``。"""
    if motion is None:
        return None
    if hasattr(motion, "tracks") and not hasattr(motion, "records"):
        if speed_row is None:
            speed_row = _value(motion, "speed_row", "speedRow", default=None)
        motion = motion.tracks
        if motion is None:
            return None
    if all(
        hasattr(motion, name)
        for name in (
            "speed_row",
            "records",
            "parts",
            "models",
            "firsts",
            "offsets",
            "frames",
        )
    ):
        return motion
    baked_speed = _value(motion, "speedRow", "speed_row", default=speed_row)
    if baked_speed is None:
        raise ValueError("Motion tracks do not record their speed row")
    raw = getattr(motion, "_tracks", None)
    if raw is None:
        raw = getattr(motion, "tracks", None)
    if not isinstance(raw, Mapping):
        from .motion_tracks import MotionTrackSet

        if not isinstance(motion, MotionTrackSet):
            raise TypeError("Motion input is neither MotionTracks nor MotionTrackSet")
        raw = motion._tracks
    records: list[int] = []
    parts: list[int] = []
    models: list[int] = []
    firsts: list[int] = []
    offsets: list[int] = [0]
    frames: list[float] = []
    for (record, part, model), entry in sorted(raw.items()):
        first, values = entry
        records.append(int(record))
        parts.append(int(part))
        models.append(int(model))
        firsts.append(int(first))
        frames.extend(float(value) for value in values)
        offsets.append(len(frames))
    return ShapedMotionTracks(
        speed_row=int(baked_speed),
        records=tuple(records),
        parts=tuple(parts),
        models=tuple(models),
        firsts=tuple(firsts),
        offsets=tuple(offsets),
        frames=tuple(frames),
    )


def adapt_note_chart(
    source: Any,
    lifecycle: LxchuLifecycle | None = None,
    *,
    timeline: Any | None = None,
    live_playback: Any | None = None,
    motion: Any | None = None,
    lifetimes: Any | None = None,
    mirror: bool | None = None,
    speed_row: int | None = None,
) -> AdaptedNoteChart:
    """从 ``LxchuScore``/``LxchuLifecycle`` 或已加载 worker 结果构造 Notes 输入。"""
    play_score = None
    if hasattr(source, "records") and hasattr(source, "source"):
        play_score = source
        source_score = play_score.source
    elif hasattr(source, "score") and hasattr(source.score, "source"):
        play_score = source.score
        source_score = play_score.source
    else:
        source_score = (
            source.score
            if hasattr(source, "score") and not hasattr(source, "notes")
            else source
        )

    if lifecycle is None and hasattr(source, "timed") and hasattr(source, "judgments"):
        lifecycle = cast(LxchuLifecycle, source)
        source_score = lifecycle.score
    if lifecycle is None and not isinstance(source_score, LxchuScore):
        if hasattr(source, "score") and isinstance(source.score, LxchuScore):
            source_score = source.score
    if not isinstance(source_score, LxchuScore):
        raise TypeError(
            "adapt_note_chart expects LxchuScore, LxchuLifecycle or loaded chart"
        )

    selected_mirror = bool(
        mirror if mirror is not None else _value(play_score, "mirror", default=False)
    )
    shaped_score = adapt_note_score(source_score, mirror=selected_mirror)
    effective_lifecycle = lifecycle
    if effective_lifecycle is None and timeline is None:
        effective_lifecycle = LxchuLifecycle(source_score)
    if speed_row is None:
        if effective_lifecycle is not None:
            speed_row = int(effective_lifecycle.settings.speed_row)
        else:
            motion_value = motion if motion is not None else _value(source, "motion")
            speed_row = int(
                _value(
                    motion_value,
                    "speed_row",
                    "speedRow",
                    default=0,
                )
            )

    state_timeline = None
    raw_runs: Sequence[Any] = ()
    if live_playback is not None:
        state_timeline = _timeline_view(
            _value(live_playback, "timeline", "live_timeline")
        )
        raw_runs = _value(live_playback, "runs", default=())
    elif hasattr(source, "livePlayback"):
        value = _value(source, "livePlayback", "live_playback")
        if value is not None:
            state_timeline = _timeline_view(_value(value, "timeline"))
            raw_runs = _value(value, "runs", default=())
    if state_timeline is None and effective_lifecycle is not None:
        state_timeline = bake_events(
            tuple(shaped_score.records),
            _lifecycle_events(effective_lifecycle),
            __import__(
                "nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_bake",
                fromlist=["BakeContext"],
            ).BakeContext(
                music_id=0,
                default_speed_row=int(speed_row),
            ),
        )
    state_timeline = _normalized_timeline(state_timeline)
    merged = _merged_timeline(
        timeline if timeline is not None else _value(source, "timeline"),
        state_timeline,
        shaped_score.records,
        default_speed_row=int(speed_row),
    )

    if lifetimes is None:
        lifetimes = _value(source, "lifetimes")
    if lifetimes is None and effective_lifecycle is not None:
        lifetimes = _lifecycle_lifetimes(effective_lifecycle)

    if raw_runs:
        runs = _convert_runs(raw_runs, source_score)
    elif effective_lifecycle is not None:
        runs = _lifecycle_runs(effective_lifecycle)
    else:
        runs = ()
    live_data = (
        LivePlaybackData(timeline=state_timeline, runs=runs)
        if state_timeline is not None
        else None
    )
    if motion is None:
        motion = _value(source, "motion")
    shaped_motion = adapt_motion_tracks(motion, int(speed_row))
    raw_mirror = _value(source, "mirrored")
    adapted_mirror = None
    if raw_mirror is not None:
        mirror_play_score = _value(raw_mirror, "score")
        mirror_source = (
            _value(mirror_play_score, "source")
            if hasattr(mirror_play_score, "source")
            else mirror_play_score
        )
        if isinstance(mirror_source, LxchuScore):
            adapted_mirror = AdaptedNoteChart(
                score=adapt_note_score(
                    mirror_source,
                    mirror=not selected_mirror,
                ),
                timeline=merged,
                motion=shaped_motion,
                lifetimes=lifetimes,
                live_playback=live_data,
                effects=_value(raw_mirror, "effects"),
            )
        else:
            adapted_mirror = raw_mirror
    return AdaptedNoteChart(
        score=shaped_score,
        timeline=merged,
        motion=shaped_motion,
        lifetimes=lifetimes,
        live_playback=live_data,
        effects=_value(source, "effects"),
        mirrored=adapted_mirror,
    )


def adapt_loaded_note_chart(
    loaded: Any,
    *,
    speed_row: int | None = None,
) -> AdaptedNoteChart:
    """适配 ``ChartReply`` / ``WorkerLoaded`` 的 worker 输出。"""
    motion = _value(loaded, "motion")
    if speed_row is None:
        speed_row = int(_value(motion, "speed_row", "speedRow", default=0))
    return adapt_note_chart(
        loaded,
        timeline=_value(loaded, "timeline"),
        live_playback=_value(loaded, "livePlayback", "live_playback"),
        lifetimes=_value(loaded, "lifetimes"),
        motion=motion,
        speed_row=speed_row,
    )


__all__ = [
    "NOTE_BYTES",
    "AdaptedNoteChart",
    "ShapedMotionTracks",
    "ShapedNoteRecord",
    "adapt_loaded_note_chart",
    "adapt_motion_tracks",
    "adapt_note_chart",
    "adapt_note_score",
]
