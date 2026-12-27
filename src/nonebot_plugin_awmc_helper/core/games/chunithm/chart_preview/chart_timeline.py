"""落雪 ``chart/timeline/{layout,writer,reader}.ts`` 的二进制时间线。"""

from __future__ import annotations

import json
import math
import bisect
import struct
from typing import Any
from dataclasses import dataclass
from collections.abc import Mapping

TIMELINE_MAGIC = 0x4C544843
TIMELINE_VERSION = 5
TIMELINE_MIN_VERSION = 4

SEGMENTS: dict[str, tuple[tuple[tuple[str, str], ...], str]] = {
    "judge": (
        (
            ("time", "f64"),
            ("note", "u32"),
            ("result", "u8"),
            ("kind", "u8"),
            ("part", "u8"),
        ),
        "time",
    ),
    "score": (
        (
            ("time", "f64"),
            ("score", "u32"),
            ("combo", "u32"),
            ("gauge", "f64"),
            ("judgeCounts0", "u32"),
            ("judgeCounts1", "u32"),
            ("judgeCounts2", "u32"),
            ("judgeCounts3", "u32"),
        ),
        "time",
    ),
    "effect": (
        (
            ("time", "f64"),
            ("resource", "u16"),
            ("note", "u32"),
            ("lane", "i32"),
            ("width", "u8"),
            ("rngLow", "u32"),
            ("rngHigh", "u32"),
            ("crt", "u32"),
        ),
        "time",
    ),
    "band": ((("time", "f64"), ("note", "u32"), ("state", "u8")), "time"),
    "slide": ((("time", "f64"), ("note", "u32"), ("mode", "u8")), "time"),
    "airband": ((("time", "f64"), ("note", "u32"), ("mode", "u8")), "time"),
    "motion": (
        (
            ("time", "f64"),
            ("note", "u32"),
            ("part", "u16"),
            ("model", "u16"),
            ("frame", "f32"),
        ),
        "time",
    ),
    "airmodel": (
        (("time", "f64"), ("note", "u32"), ("part", "u16"), ("shown", "u8")),
        "time",
    ),
    "cue": (
        (("time", "f64"), ("cue", "u16"), ("channel", "u8"), ("gain", "f32")),
        "time",
    ),
    "note": (
        (
            ("appear", "f64"),
            ("judgeTime", "f64"),
            ("end", "f64"),
            ("record", "u32"),
            ("type", "u8"),
        ),
        "appear",
    ),
    "cuestop": (
        (("time", "f64"), ("row", "u32"), ("reason", "u8")),
        "time",
    ),
}
SEGMENT_SINCE = {"cuestop": 5}
BYTES = {"f64": 8, "f32": 4, "u32": 4, "i32": 4, "u16": 2, "u8": 1}
_FORMAT = {
    "f64": "<d",
    "f32": "<f",
    "u32": "<I",
    "i32": "<i",
    "u16": "<H",
    "u8": "<B",
}
_INTEGER_RANGE = {
    "u8": (0, 0xFF),
    "u16": (0, 0xFFFF),
    "u32": (0, 0xFFFFFFFF),
    "i32": (-0x80000000, 0x7FFFFFFF),
}


class TimelineRangeError(ValueError):
    """与浏览器侧 ``RangeError`` 对应的时间线格式/值错误。"""

    name = "RangeError"


def _align8(value: int) -> int:
    return (value + 7) & ~7


@dataclass(frozen=True, slots=True)
class TimelineMeta:
    duration_seconds: float
    note_count: int
    unsupported: tuple[Mapping[str, Any], ...]
    default_speed_row: int
    appear_is_placeholder: bool
    measure_times_ms: tuple[float, ...] | None = None

    @property
    def durationSeconds(self) -> float:
        return self.duration_seconds

    @property
    def measureTimesMs(self) -> tuple[float, ...] | None:
        return self.measure_times_ms

    @property
    def noteCount(self) -> int:
        return self.note_count

    @property
    def defaultSpeedRow(self) -> int:
        return self.default_speed_row

    @property
    def appearIsPlaceholder(self) -> bool:
        return self.appear_is_placeholder

    def as_json_object(self) -> dict[str, Any]:
        result: dict[str, Any] = {"durationSeconds": self.duration_seconds}
        if self.measure_times_ms is not None:
            result["measureTimesMs"] = list(self.measure_times_ms)
        result.update(
            {
                "noteCount": self.note_count,
                "unsupported": [dict(item) for item in self.unsupported],
                "defaultSpeedRow": self.default_speed_row,
                "appearIsPlaceholder": self.appear_is_placeholder,
            }
        )
        return result

    @classmethod
    def from_json_object(cls, value: Mapping[str, Any]) -> "TimelineMeta":
        measure = value.get("measureTimesMs")
        return cls(
            duration_seconds=float(value["durationSeconds"]),
            measure_times_ms=(
                tuple(float(item) for item in measure) if measure is not None else None
            ),
            note_count=int(value["noteCount"]),
            unsupported=tuple(dict(item) for item in value.get("unsupported", ())),
            default_speed_row=int(value["defaultSpeedRow"]),
            appear_is_placeholder=bool(value["appearIsPlaceholder"]),
        )


def _normalize_meta(meta: TimelineMeta | Mapping[str, Any] | Any) -> TimelineMeta:
    if isinstance(meta, TimelineMeta):
        return meta
    if isinstance(meta, Mapping):
        return TimelineMeta(
            duration_seconds=float(meta["durationSeconds"]),
            measure_times_ms=(
                tuple(float(item) for item in meta["measureTimesMs"])
                if meta.get("measureTimesMs") is not None
                else None
            ),
            note_count=int(meta["noteCount"]),
            unsupported=tuple(dict(item) for item in meta.get("unsupported", ())),
            default_speed_row=int(meta["defaultSpeedRow"]),
            appear_is_placeholder=bool(meta["appearIsPlaceholder"]),
        )
    return TimelineMeta(
        duration_seconds=float(meta.duration_seconds),
        measure_times_ms=(
            tuple(float(item) for item in meta.measure_times_ms)
            if meta.measure_times_ms is not None
            else None
        ),
        note_count=int(meta.note_count),
        unsupported=tuple(dict(item) for item in meta.unsupported),
        default_speed_row=int(meta.default_speed_row),
        appear_is_placeholder=bool(meta.appear_is_placeholder),
    )


class TimelineColumn(tuple):
    """带 ``length`` 与 ``tolist`` 的只读列，兼容 TypedArray 使用方式。"""

    @property
    def length(self) -> int:
        return len(self)

    def tolist(self) -> list[Any]:
        return list(self)


class TimelineWriter:
    def __init__(self) -> None:
        self._rows: dict[str, list[list[int | float]]] = {}

    def push(self, segment: str, row: Mapping[str, int | float]) -> None:
        definition = SEGMENTS.get(segment)
        if definition is None:
            raise TimelineRangeError(f"Unknown segment {segment}")
        columns, order_name = definition
        names = [name for name, _type in columns]
        for key in row:
            if key not in names:
                raise TimelineRangeError(f"Unknown column {segment}.{key}")
        types = dict(columns)
        values: list[int | float] = []
        for name in names:
            if name not in row:
                if segment == "judge" and name == "part":
                    value: int | float = 0
                else:
                    raise TimelineRangeError(f"Missing column {segment}.{name}")
            else:
                value = row[name]
            value_type = types[name]
            if type(value) is bool or not isinstance(value, (int, float)):
                raise TimelineRangeError(
                    f"Column {segment}.{name} value {value} outside {value_type}"
                )
            if math.isnan(float(value)):
                raise TimelineRangeError(f"Missing column {segment}.{name}")
            integer_range = _INTEGER_RANGE.get(value_type)
            if integer_range is not None:
                if (
                    type(value) is not int
                    or value < integer_range[0]
                    or value > integer_range[1]
                ):
                    raise TimelineRangeError(
                        f"Column {segment}.{name} value {value} outside {value_type}"
                    )
            elif not math.isfinite(float(value)):
                raise TimelineRangeError(
                    f"Column {segment}.{name} value {value} outside {value_type}"
                )
            values.append(value)
        rows = self._rows.setdefault(segment, [])
        order_index = names.index(order_name)
        if rows and values[order_index] < rows[-1][order_index]:
            raise TimelineRangeError(f"{segment} rows out of order")
        rows.append(values)

    def finish(self, meta: TimelineMeta | Mapping[str, Any] | Any) -> bytes:
        normalized_meta = _normalize_meta(meta)
        meta_bytes = json.dumps(
            normalized_meta.as_json_object(),
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        segments = tuple(SEGMENTS)
        header_size = _align8(
            16 + sum(4 + 4 * len(SEGMENTS[segment][0]) for segment in segments)
        )
        cursor = _align8(header_size + len(meta_bytes))
        plan: list[tuple[str, int, tuple[tuple[str, str, int], ...]]] = []
        for segment in segments:
            rows = self._rows.get(segment, [])
            count = len(rows)
            columns = []
            for name, value_type in SEGMENTS[segment][0]:
                at = cursor
                cursor = _align8(cursor + count * BYTES[value_type])
                columns.append((name, value_type, at))
            plan.append((segment, count, tuple(columns)))
        buffer = bytearray(cursor)
        struct.pack_into(
            "<IIII",
            buffer,
            0,
            TIMELINE_MAGIC,
            TIMELINE_VERSION,
            len(meta_bytes),
            len(segments),
        )
        header = 16
        for _segment, count, columns in plan:
            struct.pack_into("<I", buffer, header, count)
            header += 4
            for _name, _type, at in columns:
                struct.pack_into("<I", buffer, header, at)
                header += 4
        buffer[header_size : header_size + len(meta_bytes)] = meta_bytes
        for segment, count, columns in plan:
            rows = self._rows.get(segment, [])
            if not rows:
                continue
            for column_index, (_name, value_type, at) in enumerate(columns):
                pack = struct.Struct(_FORMAT[value_type]).pack_into
                for row_index in range(count):
                    pack(
                        buffer,
                        at + row_index * BYTES[value_type],
                        rows[row_index][column_index],
                    )
        return bytes(buffer)


@dataclass(frozen=True, slots=True)
class Timeline:
    buffer: bytes
    meta: TimelineMeta
    _counts: Mapping[str, int]
    _columns: Mapping[str, TimelineColumn]

    @classmethod
    def from_bytes(cls, buffer: bytes | bytearray | memoryview) -> "Timeline":
        raw = bytes(buffer.tobytes() if isinstance(buffer, memoryview) else buffer)
        if len(raw) < 16:
            raise TimelineRangeError("Timeline header out of range")
        magic, version, meta_length, segment_count = struct.unpack_from(
            "<IIII",
            raw,
            0,
        )
        if magic != TIMELINE_MAGIC:
            raise TimelineRangeError("Not a timeline buffer")
        if not TIMELINE_MIN_VERSION <= version <= TIMELINE_VERSION:
            raise TimelineRangeError("Unsupported timeline version")
        all_segments = tuple(SEGMENTS)
        segments = tuple(
            segment
            for segment in all_segments
            if SEGMENT_SINCE.get(segment, 0) <= version
        )
        if segment_count != len(segments):
            raise TimelineRangeError("Timeline segment table mismatch")
        table_end = 16 + sum(4 + 4 * len(SEGMENTS[segment][0]) for segment in segments)
        if table_end > len(raw):
            raise TimelineRangeError("Timeline header out of range")
        counts: dict[str, int] = {}
        columns: dict[str, TimelineColumn] = {}
        header = 16
        for segment in segments:
            count = struct.unpack_from("<I", raw, header)[0]
            header += 4
            counts[segment] = count
            for name, value_type in SEGMENTS[segment][0]:
                at = struct.unpack_from("<I", raw, header)[0]
                header += 4
                size = BYTES[value_type]
                if at % size != 0 or at + count * size > len(raw):
                    raise TimelineRangeError(
                        f"Timeline column {segment}.{name} out of range"
                    )
                unpack = struct.Struct(_FORMAT[value_type]).unpack_from
                columns[f"{segment}.{name}"] = TimelineColumn(
                    unpack(raw, at + index * size)[0] for index in range(count)
                )
        for segment in all_segments:
            if segment in segments:
                continue
            counts[segment] = 0
            for name, _value_type in SEGMENTS[segment][0]:
                columns[f"{segment}.{name}"] = TimelineColumn(())
        header_size = _align8(header)
        if header_size + meta_length > len(raw):
            raise TimelineRangeError("Timeline metadata out of range")
        decoded = json.loads(
            raw[header_size : header_size + meta_length].decode("utf-8")
        )
        return cls(
            buffer=raw,
            meta=TimelineMeta.from_json_object(decoded),
            _counts=counts,
            _columns=columns,
        )

    from_buffer = from_bytes

    @property
    def duration(self) -> float:
        return self.meta.duration_seconds

    def count(self, segment: str) -> int:
        return self._counts.get(segment, 0)

    def column(self, segment: str, name: str) -> TimelineColumn:
        key = f"{segment}.{name}"
        values = self._columns.get(key)
        if values is None:
            raise TimelineRangeError(f"Unknown column {key}")
        return values

    def lower_bound(self, segment: str, name: str, target: float) -> int:
        values = self.column(segment, name)
        if math.isnan(target):
            return 0
        return bisect.bisect_left(values, target)

    lowerBound = lower_bound

    def range(
        self,
        segment: str,
        name: str,
        lower: float,
        upper: float,
    ) -> tuple[int, int]:
        if math.isnan(lower) or math.isnan(upper):
            return (0, 0)
        start = self.lower_bound(segment, name, lower)
        return start, max(start, self.lower_bound(segment, name, upper))


def timeline_from_baked(baked: Any) -> bytes:
    """把领域 ``BakedTimeline`` 编码成上游二进制 timeline payload。"""
    writer = TimelineWriter()
    for segment, events in baked.events.items():
        for event in events:
            if segment == "judge":
                row = dict(event)
                row["kind"] = row.pop("phase", row.get("kind", 0))
                if "part" not in row:
                    row["part"] = 0
            else:
                row = dict(event)
                row.pop("kind", None)
            writer.push(segment, row)
    for note in baked.notes:
        writer.push("note", dict(note))
    if hasattr(baked, "meta"):
        meta = baked.meta
        if hasattr(meta, "duration_seconds"):
            normalized = TimelineMeta(
                duration_seconds=float(meta.duration_seconds),
                measure_times_ms=(
                    tuple(float(item) for item in meta.measure_times_ms)
                    if meta.measure_times_ms is not None
                    else None
                ),
                note_count=int(meta.note_count),
                unsupported=tuple(dict(item) for item in meta.unsupported),
                default_speed_row=int(meta.default_speed_row),
                appear_is_placeholder=bool(meta.appear_is_placeholder),
            )
        else:
            normalized = _normalize_meta(meta)
    else:
        normalized = TimelineMeta(
            duration_seconds=float(baked.duration),
            note_count=len(baked.notes),
            unsupported=(),
            default_speed_row=0,
            appear_is_placeholder=True,
        )
    return writer.finish(normalized)


__all__ = [
    "BYTES",
    "SEGMENTS",
    "SEGMENT_SINCE",
    "TIMELINE_MAGIC",
    "TIMELINE_MIN_VERSION",
    "TIMELINE_VERSION",
    "Timeline",
    "TimelineColumn",
    "TimelineMeta",
    "TimelineRangeError",
    "TimelineWriter",
    "timeline_from_baked",
]
