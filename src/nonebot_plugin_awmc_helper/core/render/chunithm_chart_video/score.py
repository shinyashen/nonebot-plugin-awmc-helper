"""落雪 ``notes/score.ts`` 的 canonical score 投影。"""

from __future__ import annotations

import struct
from types import SimpleNamespace
from typing import Any
from dataclasses import field, dataclass
from collections.abc import Mapping, Sequence

from .record_fields import get_int32

EVENT_BYTES = 32
JOINT_BYTES = 36
SAMPLE_BYTES = 32
SLIDE_TYPE = 2
LADDER_TYPE = 9
AIR_SLIDE_SECONDARY = 8
AIR_HOLD_SECONDARY = 5


class CanonicalScoreError(ValueError):
    """canonical 行或绑定分数不符合 Notes 读取契约。"""


@dataclass(frozen=True, slots=True)
class EventTable:
    """按 32-byte 事件行保存的小端字节表。"""

    data: bytes

    @property
    def byte_length(self) -> int:
        return len(self.data)

    def __len__(self) -> int:
        return len(self.data)

    def __bytes__(self) -> bytes:
        return self.data

    def get_uint32(self, offset: int, little: bool = True) -> int:
        return struct.unpack_from(
            "<I" if little else ">I",
            self.data,
            offset,
        )[0]

    def get_int32(self, offset: int, little: bool = True) -> int:
        return struct.unpack_from(
            "<i" if little else ">i",
            self.data,
            offset,
        )[0]

    def get_float32(self, offset: int, little: bool = True) -> float:
        return struct.unpack_from(
            "<f" if little else ">f",
            self.data,
            offset,
        )[0]

    def get_uint8(self, offset: int, little: bool = True) -> int:
        del little
        return self.data[offset]

    def get_uint8_at(self, offset: int) -> int:
        return self.data[offset]


@dataclass(frozen=True, slots=True)
class NoteScoreView:
    records: Sequence[Any]
    timeline: Mapping[int, Any]
    scroll: Any
    mirror: bool = False
    bar_times: tuple[float, ...] = ()
    slide_joints: Mapping[int, Sequence[EventTable]] = field(default_factory=dict)
    air_slides: Mapping[int, Sequence[EventTable]] = field(default_factory=dict)
    air_holds: Mapping[int, Sequence[EventTable]] = field(default_factory=dict)
    ladders: Mapping[int, Any] = field(default_factory=dict)
    ticks: Mapping[int, Sequence[EventTable]] = field(default_factory=dict)
    secondary_ticks: Mapping[int, Sequence[EventTable]] = field(default_factory=dict)
    _immutable: bool = field(default=False, init=False, repr=False, compare=False)
    _indexed: dict[int, tuple[tuple[float, float, float], ...] | None] = field(
        default_factory=dict,
        init=False,
        repr=False,
        compare=False,
    )


def _value(item: Any, name: str, default: Any = None) -> Any:
    if isinstance(item, Mapping):
        return item.get(name, default)
    return getattr(item, name, default)


def _hex_view(hex_string: str, size: int) -> EventTable:
    if len(hex_string) != size * 2:
        raise CanonicalScoreError(f"A canonical row must be {size} bytes")
    output = bytearray(size)
    for index in range(size):
        pair = hex_string[index * 2 : index * 2 + 2]
        output[index] = 0 if pair == "--" else int(pair, 16)
    return EventTable(bytes(output))


def _rows(items: Any, size: int) -> tuple[EventTable, ...] | None:
    if items is None:
        return None
    output = []
    for item in items:
        if not isinstance(item, str):
            raise TypeError("A row must be canonical hex")
        output.append(_hex_view(item, size))
    return tuple(output)


def _concat(items: Sequence[Any]) -> bytes:
    output = bytearray(len(items) * EVENT_BYTES)
    for index, item in enumerate(items):
        raw = bytes(item)
        if len(raw) != EVENT_BYTES:
            raise CanonicalScoreError(f"Timeline event must be {EVENT_BYTES} bytes")
        output[index * EVENT_BYTES : (index + 1) * EVENT_BYTES] = raw
    return bytes(output)


def note_score_of(bound: Any) -> NoteScoreView:
    """把绑定后的 records/timeline/vectors 投影为 Notes 分数。"""
    records = tuple(bound.records)
    canonical = bound.parsed.canonical
    run = bound.parsed.run
    vectors = _value(canonical, "vectors", {}) or {}
    run_timeline = run.timeline
    keyed: dict[int, EventTable] = {}
    for key, vector in run_timeline.map.items():
        items = _value(vector, "items", ())
        if items:
            keyed[int(key)] = EventTable(_concat(items))
    scroll_items = _value(run_timeline.dcm, "items", ())
    scroll = EventTable(_concat(scroll_items))
    notes_items = _value(
        _value(vectors, "0x15c", None),
        "items",
        (),
    )
    slide_joints: dict[int, tuple[EventTable, ...]] = {}
    air_slides: dict[int, tuple[EventTable, ...]] = {}
    air_holds: dict[int, tuple[EventTable, ...]] = {}
    ladders: dict[int, Any] = {}
    ticks: dict[int, tuple[EventTable, ...]] = {}
    secondary_ticks: dict[int, tuple[EventTable, ...]] = {}
    for index, record in enumerate(records):
        note = notes_items[index] if index < len(notes_items) else None
        note_vectors = _value(note, "vectors", {}) if note is not None else {}
        record_ticks = _rows(
            _value(_value(note_vectors, "0x148", None), "items", None),
            EVENT_BYTES,
        )
        if record_ticks:
            ticks[index] = record_ticks
        attached_ticks = _rows(
            _value(_value(note_vectors, "0x158", None), "items", None),
            EVENT_BYTES,
        )
        if attached_ticks:
            secondary_ticks[index] = attached_ticks
        secondary = get_int32(record, 0x14)
        if secondary == AIR_SLIDE_SECONDARY:
            chain = _rows(
                _value(_value(note_vectors, "0x50", None), "items", None),
                JOINT_BYTES,
            )
            if not chain:
                raise CanonicalScoreError(f"AIR slide record {index} has no joints")
            air_slides[index] = chain
        if secondary == AIR_HOLD_SECONDARY:
            elements = _rows(
                _value(_value(note_vectors, "0x50", None), "items", None),
                JOINT_BYTES,
            )
            if elements is None:
                raise CanonicalScoreError(
                    f"AIR HOLD record {index} has no element vector"
                )
            air_holds[index] = elements
        primary = get_int32(record, 0x10)
        if primary not in {SLIDE_TYPE, LADDER_TYPE}:
            continue
        joints = _rows(
            _value(_value(note_vectors, "0x40", None), "items", None),
            JOINT_BYTES,
        )
        if joints is None:
            continue
        if primary == SLIDE_TYPE:
            slide_joints[index] = joints
        else:
            ladders[index] = SimpleNamespace(
                joints=joints,
                samples=(
                    _rows(
                        _value(_value(note_vectors, "0x60", None), "items", None),
                        SAMPLE_BYTES,
                    )
                    or ()
                ),
            )
    lines = run.lines
    measure_line = lines[2] if len(lines) > 2 else None
    bar_times = tuple(
        float(item.get_float32(8, True)) for item in _value(measure_line, "items", ())
    )
    score = NoteScoreView(
        records=records,
        timeline=keyed,
        scroll=scroll,
        mirror=bool(getattr(bound, "mirror", False)),
        bar_times=bar_times,
        slide_joints=slide_joints,
        air_slides=air_slides,
        air_holds=air_holds,
        ladders=ladders,
        ticks=ticks,
        secondary_ticks=secondary_ticks,
    )
    from .note_timing import register_immutable_timeline

    register_immutable_timeline(score)
    return score


__all__ = [
    "AIR_HOLD_SECONDARY",
    "AIR_SLIDE_SECONDARY",
    "EVENT_BYTES",
    "CanonicalScoreError",
    "EventTable",
    "NoteScoreView",
    "note_score_of",
]
