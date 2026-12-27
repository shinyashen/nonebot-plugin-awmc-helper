"""C2S 原始内存 score 的公开读取视图。"""

from __future__ import annotations

from typing import Any
from dataclasses import dataclass

from .header import (
    HEADER_VERSION_OFFSETS,
    header_field,
    header_version_numbers,
)
from .commands import command_id, normalize_line_endings
from .document import read_document_lines_result
from .score.common import (
    J40,
    J50,
    T148,
    T158,
    SAMPLES,
    f32,
    i32,
    u32,
    real_width,
)
from .score.loader import (
    POST_PROCESS_STEP_COUNT,
    ScoreLoadResult,
    ScoreLoadOptions,
    load_score,
)
from .score.tables import PK, STATS, LAYOUT, K
from .score.storage import NoteRecord
from .score.canonical import RawCanonicalScore, canonicalize_score
from .score.post_process import POST_PROCESS_STEP_INDEX


def _field_offset(name: str, column: int) -> int:
    identifier = command_id(name.encode("ascii"))
    field = header_field(identifier, column)
    if field is None:
        raise RuntimeError(f"头部命令 {name} 第 {column} 列没有写入字段")
    return int(field["offset"])


_MUSIC = _field_offset("MUSIC", 1)
_SEQUENCE_ID = _field_offset("SEQUENCEID", 1)
_DIFFICULT = _field_offset("DIFFICULT", 1)
_LEVEL = _field_offset("LEVEL", 1)
_CREATOR = _field_offset("CREATOR", 1)
_BPM_DEF = tuple(_field_offset("BPM_DEF", column) for column in range(1, 5))
_MET_DEF = tuple(_field_offset("MET_DEF", column) for column in (1, 2))
_CLK_DEF = _field_offset("CLK_DEF", 1)
_PROG_JUDGE_BPM = _field_offset("PROGJUDGE_BPM", 1)
_PROG_JUDGE_AER = _field_offset("PROGJUDGE_AER", 1)
_TUTORIAL = _field_offset("TUTORIAL", 1)


@dataclass(frozen=True, slots=True)
class C2sPosition:
    measure: float
    beat: float
    time_ms: float


@dataclass(frozen=True, slots=True)
class C2sRawHeader:
    version: tuple[bytes, bytes]
    version_numbers: tuple[tuple[int, int, int], tuple[int, int, int]]
    music: int
    sequence_id: int
    difficult: bytes
    level: float
    creator: bytes
    bpm_def: tuple[float, float, float, float]
    met_def: tuple[int, int]
    resolution: int
    clk_def: int
    prog_judge_bpm: float
    prog_judge_aer: float
    tutorial: bool


@dataclass(frozen=True, slots=True)
class C2sRawBpm:
    position: C2sPosition
    sequence: int
    bpm: float


@dataclass(frozen=True, slots=True)
class C2sRawMeter:
    position: C2sPosition
    sequence: int
    lower: int
    upper: int


@dataclass(frozen=True, slots=True)
class C2sRawIntervalEvent:
    start: C2sPosition
    end: C2sPosition
    sequence: int
    value: float


@dataclass(frozen=True, slots=True)
class C2sRawIntervalGroup:
    key: int
    events: tuple[C2sRawIntervalEvent, ...]


@dataclass(frozen=True, slots=True)
class C2sRawClock:
    position: C2sPosition
    sequence: int


@dataclass(frozen=True, slots=True)
class C2sRawLine:
    position: C2sPosition
    index: int
    sub_index: int


@dataclass(frozen=True, slots=True)
class C2sRawJoint:
    position: C2sPosition
    serial: int
    lane: int
    flag: int
    height: int
    height2: int
    width_index: int
    width: float | int


@dataclass(frozen=True, slots=True)
class C2sRawSample:
    position: C2sPosition
    lane: float
    height: float
    width: float
    flag: int


@dataclass(frozen=True, slots=True)
class C2sRawTick:
    position: C2sPosition
    kind: int
    judged: bool
    center: float
    height: float


@dataclass(frozen=True, slots=True)
class C2sRawNote:
    type_code: int
    secondary_type: int
    start: C2sPosition
    end: C2sPosition
    air_end: C2sPosition
    lane: int
    width_index: int
    width: float | int
    sequence: int
    counter_7c: int
    counter_80: int
    counter_84: int
    chr_direction: int
    air_direction: int
    color: int
    slide_group: int
    height: int
    height2: int
    sample_step: int
    sla_at_start: int
    sla_at_end: int
    flag_24: int
    flag_8c: int
    primary_joints: tuple[C2sRawJoint, ...]
    secondary_joints: tuple[C2sRawJoint, ...]
    samples: tuple[C2sRawSample, ...]
    primary_ticks: tuple[C2sRawTick, ...]
    secondary_ticks: tuple[C2sRawTick, ...]
    record: NoteRecord


@dataclass(frozen=True, slots=True)
class C2sRawBpmSummary:
    first: float
    minimum: float
    maximum: float
    mode: float


@dataclass(slots=True)
class ParsedC2sChart:
    """与上游 ``parseChart(c2s)`` 返回值对应的完整对象。"""

    header: C2sRawHeader
    bpm: tuple[C2sRawBpm, ...]
    meters: tuple[C2sRawMeter, ...]
    interval_events: tuple[C2sRawIntervalGroup, ...]
    dcm: tuple[C2sRawIntervalEvent, ...]
    clocks: tuple[C2sRawClock, ...]
    clock_lines: tuple[C2sRawClock, ...]
    lines: tuple[
        tuple[C2sRawLine, ...],
        tuple[C2sRawLine, ...],
        tuple[C2sRawLine, ...],
        tuple[C2sRawLine, ...],
    ]
    notes: tuple[C2sRawNote, ...]
    last_note: C2sPosition | None
    last_event: C2sPosition | None
    bpm_summary: C2sRawBpmSummary | None
    statistics: tuple[int, ...]
    diagnostics: tuple[dict[str, Any], ...]
    next_sequence: int
    serial: int
    score: ScoreLoadResult
    canonical: RawCanonicalScore


def _position(view: bytearray, offset: int) -> C2sPosition:
    return C2sPosition(
        measure=f32(view, offset),
        beat=f32(view, offset + 4),
        time_ms=f32(view, offset + 8),
    )


def _joint(view: bytearray) -> C2sRawJoint:
    width_index = i32(view, 0x20)
    return C2sRawJoint(
        position=_position(view, 0),
        serial=u32(view, 0x0C),
        lane=i32(view, 0x10),
        flag=view[0x14],
        height=i32(view, 0x18),
        height2=i32(view, 0x1C),
        width_index=width_index,
        width=real_width(width_index),
    )


def _sample(view: bytearray) -> C2sRawSample:
    return C2sRawSample(
        position=_position(view, 0),
        lane=f32(view, 0x10),
        height=f32(view, 0x14),
        width=f32(view, 0x18),
        flag=view[0x1C],
    )


def _tick(view: bytearray) -> C2sRawTick:
    return C2sRawTick(
        position=_position(view, 0),
        kind=i32(view, 0x10),
        judged=view[0x14] != 0,
        center=f32(view, 0x18),
        height=f32(view, 0x1C),
    )


def read_score_note(note: NoteRecord) -> C2sRawNote:
    view = note.view
    width_index = i32(view, 0x2C)
    return C2sRawNote(
        type_code=i32(view, 0x10),
        secondary_type=i32(view, 0x14),
        start=_position(view, 0),
        end=_position(view, 0x30),
        air_end=_position(view, 0x18),
        lane=i32(view, 0x28),
        width_index=width_index,
        width=real_width(width_index),
        sequence=u32(view, 0x78),
        counter_7c=i32(view, 0x7C),
        counter_80=i32(view, 0x80),
        counter_84=i32(view, 0x84),
        chr_direction=i32(view, 0x88),
        air_direction=i32(view, 0x90),
        color=i32(view, 0x94),
        slide_group=i32(view, 0x98),
        height=i32(view, 0x9C),
        height2=i32(view, 0xA0),
        sample_step=i32(view, 0x6C),
        sla_at_start=i32(view, 0x70),
        sla_at_end=i32(view, 0x74),
        flag_24=view[0x24],
        flag_8c=view[0x8C],
        primary_joints=tuple(_joint(item) for item in note.vectors[J40].items),
        secondary_joints=tuple(_joint(item) for item in note.vectors[J50].items),
        samples=tuple(_sample(item) for item in note.vectors[SAMPLES].items),
        primary_ticks=tuple(_tick(item) for item in note.vectors[T148].items),
        secondary_ticks=tuple(_tick(item) for item in note.vectors[T158].items),
        record=note,
    )


def _interval(view: bytearray) -> C2sRawIntervalEvent:
    return C2sRawIntervalEvent(
        start=_position(view, 0),
        end=_position(view, 0x14),
        sequence=u32(view, 0x0C),
        value=f32(view, 0x10),
    )


def _clock(view: bytearray) -> C2sRawClock:
    return C2sRawClock(position=_position(view, 0), sequence=u32(view, 0x0C))


def _line(view: bytearray) -> C2sRawLine:
    return C2sRawLine(
        position=_position(view, 0),
        index=i32(view, 0x10),
        sub_index=i32(view, 0x14),
    )


def _read_header(
    header_view: bytearray,
    strings: dict[int, bytes],
) -> C2sRawHeader:
    def string(offset: int) -> bytes:
        return bytes(strings.get(offset, b""))

    return C2sRawHeader(
        version=(
            string(HEADER_VERSION_OFFSETS[0]),
            string(HEADER_VERSION_OFFSETS[1]),
        ),
        version_numbers=(
            header_version_numbers(header_view, 0),
            header_version_numbers(header_view, 1),
        ),
        music=i32(header_view, _MUSIC),
        sequence_id=i32(header_view, _SEQUENCE_ID),
        difficult=string(_DIFFICULT),
        level=f32(header_view, _LEVEL),
        creator=string(_CREATOR),
        bpm_def=(
            f32(header_view, _BPM_DEF[0]),
            f32(header_view, _BPM_DEF[1]),
            f32(header_view, _BPM_DEF[2]),
            f32(header_view, _BPM_DEF[3]),
        ),
        met_def=(i32(header_view, _MET_DEF[0]), i32(header_view, _MET_DEF[1])),
        resolution=u32(header_view, K["resolutionOffset"]),
        clk_def=i32(header_view, _CLK_DEF),
        prog_judge_bpm=f32(header_view, _PROG_JUDGE_BPM),
        prog_judge_aer=f32(header_view, _PROG_JUDGE_AER),
        tutorial=header_view[_TUTORIAL] != 0,
    )


def parse_c2s_chart(
    data: bytes,
    *,
    mirror: bool = False,
    serial_base: int = 0,
    mode: int = 0,
    path: bytes = b"",
    post_process_steps: int | None = None,
) -> ParsedC2sChart:
    """执行完整 C2S 命令流、原始布局、后处理与 canonical 输出。"""
    records = read_document_lines_result(normalize_line_endings(bytes(data))).records
    calls = (
        POST_PROCESS_STEP_COUNT if post_process_steps is None else post_process_steps
    )
    score = load_score(
        records,
        ScoreLoadOptions(
            mode=mode,
            mirror=mirror,
            serial_base=serial_base,
            path=bytes(path),
            post_calls=calls,
        ),
    )
    run = score.run
    stride = int(LAYOUT["bpm"]["size"])
    bpm = tuple(
        C2sRawBpm(
            position=_position(run.bpm, offset),
            sequence=u32(run.bpm, offset + 0x0C),
            bpm=f32(run.bpm, offset + 0x10),
        )
        for offset in range(0, len(run.bpm), stride)
    )
    has_last = score.post_processed > POST_PROCESS_STEP_INDEX["findLastPositions"]
    summary: C2sRawBpmSummary | None = None
    if score.post_processed > POST_PROCESS_STEP_INDEX["bpmStatistics"] and bpm:
        owner = run.owner
        summary = C2sRawBpmSummary(
            first=f32(owner, PK["bpmStatOffsets"][3]),
            minimum=f32(owner, PK["bpmMinOffset"]),
            maximum=f32(owner, PK["bpmMaxOffset"]),
            mode=f32(owner, PK["bpmModeOffset"]),
        )
    owner = run.owner
    statistics = tuple(
        i32(owner, offset)
        for offset in range(
            int(STATS["clear"]["begin"]),
            int(STATS["clear"]["end"]),
            4,
        )
    )
    return ParsedC2sChart(
        header=_read_header(score.header, run.strings),
        bpm=bpm,
        meters=tuple(
            C2sRawMeter(
                position=_position(item, 0),
                sequence=u32(item, 0x0C),
                lower=u32(item, 0x10),
                upper=u32(item, 0x14),
            )
            for item in run.timeline.met.items
        ),
        interval_events=tuple(
            C2sRawIntervalGroup(
                key=key,
                events=tuple(_interval(item) for item in run.timeline.map[key].items),
            )
            for key in sorted(run.timeline.map)
        ),
        dcm=tuple(_interval(item) for item in run.timeline.dcm.items),
        clocks=tuple(_clock(item) for item in run.timeline.clk.items),
        clock_lines=tuple(_clock(item) for item in run.clock_lines.items),
        lines=tuple(
            tuple(_line(item) for item in vector.items) for vector in run.lines
        ),  # type: ignore[arg-type]
        notes=tuple(read_score_note(note) for note in run.notes.items),
        last_note=_position(owner, PK["lastNoteOffset"]) if has_last else None,
        last_event=(_position(owner, PK["lastEventOffset"]) if has_last else None),
        bpm_summary=summary,
        statistics=statistics,
        diagnostics=tuple(dict(item) for item in run.diagnostics),
        next_sequence=score.next_sequence,
        serial=score.serial,
        score=score,
        canonical=canonicalize_score(run),
    )


ParsedChart = ParsedC2sChart
parse_chart = parse_c2s_chart


__all__ = [
    "C2sPosition",
    "C2sRawBpm",
    "C2sRawBpmSummary",
    "C2sRawClock",
    "C2sRawHeader",
    "C2sRawIntervalEvent",
    "C2sRawIntervalGroup",
    "C2sRawJoint",
    "C2sRawLine",
    "C2sRawMeter",
    "C2sRawNote",
    "C2sRawSample",
    "C2sRawTick",
    "ParsedC2sChart",
    "ParsedChart",
    "parse_c2s_chart",
    "parse_chart",
    "read_score_note",
]
