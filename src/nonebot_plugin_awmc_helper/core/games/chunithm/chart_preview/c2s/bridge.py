"""把完整 C2S raw score 无损接到现有 lifecycle/renderer 领域结构。"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from .notes import C2sNoteRecord
from ..lxchu import LxchuHeader, LxchuDocument
from ...enums import ChuDifficulty
from .position import write_position, lookup_position_time
from .timeline import C2sHeader
from .raw_chart import (
    C2sRawNote,
    C2sPosition,
    C2sRawJoint,
    ParsedC2sChart,
)
from ..lxchu_events import (
    LxchuAir,
    LxchuNote,
    LxchuScore,
    LxchuAirHold,
    LxchuSegment,
    LxchuAirSlide,
    LxchuBpmEvent,
    LxchuTimeline,
    LxchuMeterEvent,
    LxchuObjectKind,
    LxchuSpeedEvent,
    LxchuScrollEvent,
)
from .score.canonical import RawCanonicalScore

_RESOLUTION = 384
_CHR_DIRECTIONS = (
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
_AIR_COLORS = ("default", "green", "pink")
_CRUSH_COLORS = (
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


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def position_tick(position: C2sPosition) -> int:
    """把 raw position 的两个 binary32 坐标还原为 384-tick 规范值。"""
    value = _f32(_f32(_f32(position.beat * 0.25) + _f32(position.measure)) * 384.0)
    return int(value)


@dataclass(frozen=True, slots=True)
class C2sTimeLookup:
    """用 raw BPM 记录复刻 ``lookupPositionTime`` 的精确 tick→毫秒查询。"""

    bpm_records: bytes

    def __call__(self, tick: int) -> float:
        if type(tick) is not int or tick < 0:
            raise ValueError("tick 必须是非负整数")
        measure, remainder = divmod(tick, _RESOLUTION)
        query = bytearray(12)
        write_position(query, measure, remainder, _RESOLUTION)
        return lookup_position_time(query, self.bpm_records)


@dataclass(frozen=True, slots=True)
class C2sScoreBinding:
    """随 ``LxchuScore`` 传递的完整 C2S raw/canonical 状态。"""

    chart: ParsedC2sChart
    owner: bytes
    bpm_records: bytes
    combo_bpm_configured: bool

    @property
    def canonical(self) -> RawCanonicalScore:
        return self.chart.canonical

    @property
    def owner_canonical(self) -> str:
        return self.chart.canonical.hex

    @property
    def statistics(self) -> tuple[int, ...]:
        return self.chart.statistics

    @property
    def lines(self):
        return self.chart.lines

    @property
    def clock_lines(self):
        return self.chart.clock_lines

    @property
    def interval_events(self):
        return self.chart.interval_events

    @property
    def dcm(self):
        return self.chart.dcm

    @property
    def clocks(self):
        return self.chart.clocks

    @property
    def last_note(self) -> C2sPosition | None:
        return self.chart.last_note

    @property
    def last_event(self) -> C2sPosition | None:
        return self.chart.last_event

    @property
    def bpm_summary(self):
        return self.chart.bpm_summary

    @property
    def raw_notes(self) -> tuple[C2sRawNote, ...]:
        return self.chart.notes

    @property
    def note_sequences(self) -> tuple[int, ...]:
        return tuple(note.sequence for note in self.chart.notes)

    @property
    def next_sequence(self) -> int:
        return self.chart.next_sequence

    @property
    def serial(self) -> int:
        return self.chart.serial

    @property
    def diagnostics(self):
        return self.chart.diagnostics


def _enum_value(values: tuple[str, ...], index: int, fallback: int = 0) -> str:
    return values[index if 0 <= index < len(values) else fallback]


def _kind(type_code: int) -> LxchuObjectKind:
    if type_code == 1:
        return LxchuObjectKind.HOLD
    if type_code == 2:
        return LxchuObjectKind.SLIDE
    if type_code == 4:
        return LxchuObjectKind.TAP
    if type_code == 6:
        return LxchuObjectKind.FLICK
    if type_code in {9, 10}:
        return LxchuObjectKind.CRUSH
    if type_code == 11:
        return LxchuObjectKind.MINE
    if type_code == 12:
        return LxchuObjectKind.SLA
    return LxchuObjectKind.TAP


def _ex_effect(raw: C2sRawNote) -> str | None:
    if raw.type_code == 4 or raw.flag_8c:
        return _enum_value(_CHR_DIRECTIONS, raw.chr_direction)
    return None


def _segment_from_joint(
    start_tick: int,
    joint: C2sRawJoint,
    *,
    height: int,
    shown: bool | None = None,
) -> LxchuSegment:
    return LxchuSegment(
        start_tick=start_tick,
        end_tick=position_tick(joint.position),
        lane=joint.lane,
        width=int(joint.width),
        height_tenths=height,
        shown=joint.flag != 0 if shown is None else shown,
    )


def _segments(
    raw: C2sRawNote,
    start_tick: int,
    kind: LxchuObjectKind,
) -> tuple[LxchuSegment, ...]:
    if kind not in {LxchuObjectKind.SLIDE, LxchuObjectKind.CRUSH}:
        return ()
    result: list[LxchuSegment] = []
    previous = start_tick
    for joint in raw.primary_joints:
        segment = _segment_from_joint(
            previous,
            joint,
            height=joint.height if kind is LxchuObjectKind.CRUSH else 0,
            shown=True if kind is LxchuObjectKind.CRUSH else None,
        )
        result.append(segment)
        previous = segment.end_tick
    return tuple(result)


def _attachments(
    raw: C2sRawNote,
    body_end_tick: int,
    kind: LxchuObjectKind,
) -> tuple[
    tuple[LxchuAir | LxchuAirHold | LxchuAirSlide, ...],
    tuple[int, ...],
]:
    secondary = raw.secondary_type
    if secondary == 3:
        return (
            (
                LxchuAir(
                    direction=_enum_value(_AIR_DIRECTIONS, raw.air_direction),
                    color=_enum_value(_AIR_COLORS, raw.color),
                ),
            ),
            (),
        )
    if secondary == 5:
        joints = raw.secondary_joints
        end_tick = position_tick(raw.air_end)
        starts = [body_end_tick, *(position_tick(joint.position) for joint in joints)]
        ends = [*(position_tick(joint.position) for joint in joints), end_tick]
        shown = [True] * len(joints) + [raw.flag_24 != 0]
        color = _enum_value(_AIR_COLORS, raw.color)
        return (
            tuple(
                LxchuAirHold(
                    start_tick=start,
                    end_tick=end,
                    shown=is_shown,
                    color=color if index == 0 else "default",
                )
                for index, (start, end, is_shown) in enumerate(
                    zip(starts, ends, shown, strict=True)
                )
            ),
            (),
        )
    if secondary == 8:
        segments: list[LxchuSegment] = []
        previous = body_end_tick
        for joint in raw.secondary_joints:
            segment = _segment_from_joint(
                previous,
                joint,
                height=joint.height,
            )
            segments.append(segment)
            previous = segment.end_tick
        return (
            (
                LxchuAirSlide(
                    height_tenths=raw.height,
                    color=_enum_value(_AIR_COLORS, raw.color),
                    segments=tuple(segments),
                ),
            ),
            tuple(50 for _ in segments),
        )
    return (), ()


def _domain_note(
    raw: C2sRawNote,
) -> tuple[
    LxchuNote,
    C2sNoteRecord,
]:
    kind = _kind(raw.type_code)
    start_tick = position_tick(raw.start)
    body_end_tick = position_tick(raw.end)
    air_end_tick = position_tick(raw.air_end)
    end_tick = air_end_tick if raw.secondary_type in {5, 8} else body_end_tick
    segments = _segments(raw, start_tick, kind)
    attachments, attachment_heights2 = _attachments(
        raw,
        body_end_tick,
        kind,
    )
    crush_color = (
        _enum_value(_CRUSH_COLORS, raw.color) if kind is LxchuObjectKind.CRUSH else None
    )
    air_direction = _enum_value(_AIR_DIRECTIONS, raw.air_direction)
    note = LxchuNote(
        kind=kind,
        start_tick=start_tick,
        end_tick=end_tick,
        lane=raw.lane,
        width=int(raw.width),
        body_end_tick=body_end_tick,
        ex_effect=_ex_effect(raw),
        sla_count=raw.sla_at_start if kind is LxchuObjectKind.SLA else None,
        crush_height_tenths=(raw.height if kind is LxchuObjectKind.CRUSH else None),
        crush_color=crush_color,
        crush_every=raw.sample_step if kind is LxchuObjectKind.CRUSH else 0,
        segments=segments,
        attachments=attachments,
    )
    record = C2sNoteRecord(
        type_code=raw.type_code,
        secondary_type=raw.secondary_type,
        start_tick=start_tick,
        end_tick=end_tick,
        air_end_tick=air_end_tick,
        lane=note.lane,
        width=note.width,
        ex_effect=note.ex_effect,
        air_direction=air_direction,
        color=crush_color
        if crush_color is not None
        else _enum_value(_AIR_COLORS, raw.color),
        slide_group=raw.slide_group,
        height=raw.height,
        height2=raw.height2,
        sample_step=raw.sample_step,
        segments=segments,
        segment_heights2=tuple(joint.height2 for joint in raw.primary_joints),
        attachments=attachments,
        attachment_heights2=attachment_heights2,
    )
    return note, record


def _difficulty(value: int | ChuDifficulty) -> ChuDifficulty:
    if isinstance(value, ChuDifficulty):
        return value
    try:
        return ChuDifficulty(value)
    except ValueError:
        return ChuDifficulty.MASTER


def c2s_header(
    chart: ParsedC2sChart,
    *,
    combo_bpm_configured: bool,
) -> C2sHeader:
    """从 raw header 还原既有 ``C2sHeader`` 兼容视图。"""
    raw = chart.header
    version = tuple(item.decode("utf-8", "replace") for item in raw.version)
    return C2sHeader(
        version=version,  # type: ignore[arg-type]
        version_numbers=raw.version_numbers,
        music=raw.music,
        sequence_id=raw.sequence_id,
        difficult=raw.difficult.decode("utf-8", "replace"),
        level=raw.level,
        creator=raw.creator.decode("utf-8", "replace"),
        bpm_def=raw.bpm_def,
        met_def=raw.met_def,
        resolution=raw.resolution,
        clock_def=raw.clk_def,
        prog_judge_bpm=raw.prog_judge_bpm,
        prog_judge_aer=raw.prog_judge_aer,
        tutorial=raw.tutorial,
        combo_bpm_configured=combo_bpm_configured,
    )


def _timeline(chart: ParsedC2sChart) -> LxchuTimeline:
    bpms = tuple(
        LxchuBpmEvent(tick=position_tick(item.position), bpm=item.bpm)
        for item in chart.bpm
    )
    meters = tuple(
        LxchuMeterEvent(
            tick=position_tick(item.position),
            upper=item.upper,
            lower=item.lower,
        )
        for item in chart.meters
    )
    speeds: list[LxchuSpeedEvent] = []
    for group in chart.interval_events:
        speeds.extend(
            LxchuSpeedEvent(
                start_tick=position_tick(item.start),
                end_tick=position_tick(item.end),
                value=item.value,
                layer=group.key,
            )
            for item in group.events
        )
    speeds.sort(key=lambda item: item.start_tick)
    scrolls = sorted(
        (
            LxchuScrollEvent(
                start_tick=position_tick(item.start),
                end_tick=position_tick(item.end),
                value=item.value,
            )
            for item in chart.dcm
        ),
        key=lambda item: item.start_tick,
    )
    return LxchuTimeline(
        bpms=bpms,
        meters=meters,
        speeds=tuple(speeds),
        scrolls=tuple(scrolls),
        time_lookup=C2sTimeLookup(bytes(chart.score.run.bpm)),
        canonical_barline_ticks=tuple(
            position_tick(line.position) for line in chart.lines[2]
        ),
    )


def _document(
    chart: ParsedC2sChart,
    difficulty: int | ChuDifficulty,
    *,
    combo_bpm_configured: bool,
) -> LxchuDocument:
    selected = _difficulty(difficulty)
    raw = chart.header
    number = int(selected)
    values = {
        "id": str(raw.music),
        "sequence_id": str(raw.sequence_id),
        "difficult": raw.difficult.decode("utf-8", "replace"),
        "creator": raw.creator.decode("utf-8", "replace"),
        f"lv_{number}": str(raw.level),
        f"tutorial_{number}": "1" if raw.tutorial else "0",
    }
    if combo_bpm_configured:
        values[f"combo_bpm_{number}"] = str(raw.prog_judge_bpm)
    header = LxchuHeader(
        format_version="c2s",
        values=values,
        charts=(),
        tutorials={number: raw.tutorial},
        combo_bpms=({number: raw.prog_judge_bpm} if combo_bpm_configured else {}),
    )
    return LxchuDocument(
        header=header,
        difficulty=selected,
        tutorial=raw.tutorial,
        combo_bpm=raw.prog_judge_bpm if combo_bpm_configured else None,
        lines=(),
    )


def lxchu_score_from_c2s(
    chart: ParsedC2sChart,
    *,
    difficulty: int | ChuDifficulty = 3,
    combo_bpm_configured: bool,
) -> tuple[
    LxchuScore,
    C2sHeader,
    tuple[C2sNoteRecord, ...],
    tuple[str, ...],
]:
    """由完整 raw postProcess 输出生成 lifecycle/renderer 可消费的 score。"""
    domain_notes: list[LxchuNote] = []
    records: list[C2sNoteRecord] = []
    for raw_note in chart.notes:
        note, record = _domain_note(raw_note)
        domain_notes.append(note)
        records.append(record)
    owner = bytes(chart.score.run.owner)
    binding = C2sScoreBinding(
        chart=chart,
        owner=owner,
        bpm_records=bytes(chart.score.run.bpm),
        combo_bpm_configured=combo_bpm_configured,
    )
    score = LxchuScore(
        document=_document(
            chart,
            difficulty,
            combo_bpm_configured=combo_bpm_configured,
        ),
        timeline=_timeline(chart),
        notes=tuple(domain_notes),
        c2s=binding,
    )
    diagnostics = tuple(
        (
            "note-position-fixed:"
            f"{item['laneBefore']}>{item['laneAfter']}:"
            f"{item['widthBefore']}>{item['widthAfter']}"
        )
        if item.get("kind") == "note-position-fixed"
        else str(item.get("kind", item))
        for item in chart.diagnostics
    )
    return (
        score,
        c2s_header(chart, combo_bpm_configured=combo_bpm_configured),
        tuple(records),
        diagnostics,
    )


__all__ = [
    "C2sScoreBinding",
    "C2sTimeLookup",
    "c2s_header",
    "lxchu_score_from_c2s",
    "position_tick",
]
