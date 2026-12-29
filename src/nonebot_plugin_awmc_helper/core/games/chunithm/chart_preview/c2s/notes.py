"""C2S 音符命令到落雪领域对象的语义规范化。

对应落雪 ``c2s/score/production.ts``、``laneFit.ts`` 与 ``postProcess.ts``
中对象构造、slide/crush 合并和 AIR/AIR-HOLD/AIR-SLIDE 挂接部分。
"""

from __future__ import annotations

import struct
from dataclasses import field, dataclass

from .commands import (
    CommandRecord,
    token,
    c_string,
    read_float,
    read_integer,
)
from .timeline import tick384, certified_beat, positions_equal
from ..lxchu_events import (
    LxchuAir,
    LxchuNote,
    LxchuAirHold,
    LxchuSegment,
    LxchuAirSlide,
    LxchuAttachment,
    LxchuObjectKind,
)

_RESOLUTION = 384
_MIRROR_BASE = 16
_LANE_MIN = -16
_LANE_END = 32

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
_CHR_DIRECTION_CODES = ("UP", "DW", "CE", "RC", "LC", "RS", "LS", "BS")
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
_CRUSH_COLOR_CODES = (
    "DEF",
    "RED",
    "ORN",
    "YEL",
    "LIM",
    "GRN",
    "AQA",
    "CYN",
    "DGR",
    "BLU",
    "PPL",
    "VLT",
    "PNK",
    "GRY",
    "BLK",
    "NON",
)
_PLAIN_AIR_DIRECTION = {
    "AIR": ("up", "up"),
    "AUR": ("upright", "upleft"),
    "AUL": ("upleft", "upright"),
    "ADW": ("down", "down"),
    "ADR": ("downright", "downleft"),
    "ADL": ("downleft", "downright"),
}
_NOTE_TYPES = {
    "TAP": 0,
    "CHR": 4,
    "FLK": 6,
    "MNE": 11,
    "HLD": 1,
    "HXD": 1,
    "SLD": 2,
    "SXD": 2,
    "SLC": 2,
    "SXC": 2,
    "AIR": 3,
    "AUR": 3,
    "AUL": 3,
    "ADW": 3,
    "ADR": 3,
    "ADL": 3,
    "AHD": 5,
    "AHX": 5,
    "ASD": 8,
    "ASC": 8,
    "ALD": 9,
    "ASO": 10,
    "SLA": 12,
}
_PRIMARY_KINDS = {
    0: LxchuObjectKind.TAP,
    1: LxchuObjectKind.HOLD,
    2: LxchuObjectKind.SLIDE,
    4: LxchuObjectKind.TAP,
    6: LxchuObjectKind.FLICK,
    9: LxchuObjectKind.CRUSH,
    10: LxchuObjectKind.CRUSH,
    11: LxchuObjectKind.MINE,
    12: LxchuObjectKind.SLA,
}


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _clamp_width(value: int) -> int:
    return 16 if value > 16 else 1 if value < 1 else value


def _mirror_lane(lane: int, width: int, mirror: bool) -> int:
    return _MIRROR_BASE - width - lane if mirror else lane


def _fit_lane(lane: int, width: int) -> tuple[int, int, bool]:
    before = (lane, width)
    if lane >= _LANE_MIN and lane + width < _LANE_END:
        return lane, width, False
    left = _LANE_MIN - lane
    if left > 0:
        width = max(1, width - left)
        lane = 0
    if lane + width - _LANE_END > 0:
        width = max(1, _LANE_END - lane)
        lane = _LANE_END - width
    return lane, width, (lane, width) != before


def _fit_joint_lane(lane: int, width: int) -> int:
    if lane < _LANE_MIN:
        return _LANE_MIN
    if lane + width >= _LANE_END and lane > _LANE_END - width:
        return _LANE_END - width
    return lane


def _enum_index(values: tuple[str, ...], raw: bytes) -> int:
    if not raw:
        return 0
    text = raw.decode("ascii", "replace")
    try:
        return values.index(text)
    except ValueError:
        return 0


def _chr_direction(raw: bytes) -> str:
    return _CHR_DIRECTIONS[_enum_index(_CHR_DIRECTION_CODES, raw)]


def _note_type(record_name: bytes | str) -> int:
    if isinstance(record_name, bytes):
        if not record_name:
            return -1
        name = record_name.decode("ascii", "replace")
    else:
        name = record_name
    return _NOTE_TYPES.get(name, -1)


def _scaled10(record: CommandRecord, index: int) -> int:
    value = read_float(record, index)
    rounded = _f32(_f32(_f32(value) * _f32(10.0)) + _f32(0.5))
    return (
        int(rounded) if rounded > -2147483649 and rounded < 2147483648 else -(1 << 31)
    )


def _command_name(record: CommandRecord) -> str:
    return record.name


def _start_position(record: CommandRecord) -> tuple[int, float]:
    measure = read_integer(record, 1)
    tick = read_integer(record, 2)
    return (
        tick384(measure, tick, _RESOLUTION),
        certified_beat(measure, tick, _RESOLUTION),
    )


def _end_position(
    record: CommandRecord,
    duration_column: int,
) -> tuple[int, float]:
    measure = read_integer(record, 1)
    tick = read_integer(record, 2) + read_integer(record, duration_column)
    return (
        tick384(measure, tick, _RESOLUTION),
        certified_beat(measure, tick, _RESOLUTION),
    )


@dataclass(slots=True)
class _PendingNote:
    type_code: int
    kind: LxchuObjectKind
    start_tick: int
    start_beat: float
    body_end_tick: int
    body_end_beat: float
    end_tick: int
    end_beat: float
    lane: int
    width: int
    ex_effect: str | None = None
    sla_count: int | None = None
    crush_height: int | None = None
    crush_height2: int | None = None
    crush_color: str | None = None
    crush_every: int = 0
    segments: list[LxchuSegment] = field(default_factory=list)
    segment_heights2: list[int] = field(default_factory=list)
    attachments: list[LxchuAttachment] = field(default_factory=list)
    attachment_heights2: list[int] = field(default_factory=list)
    secondary_type: int = -1
    air_end_tick: int = 0
    air_end_beat: float = 0.0
    air_height: int = 0
    air_color: str = "default"
    air_direction: str = "up"
    air_shown: bool = False
    slide_group: int = 0

    def tail(self) -> tuple[int, int]:
        if self.type_code in {2, 9, 10} and self.segments:
            last = self.segments[-1]
            return last.lane, last.width
        return self.lane, self.width

    def domain_note(self) -> LxchuNote:
        return LxchuNote(
            kind=self.kind,
            start_tick=self.start_tick,
            end_tick=self.end_tick,
            lane=self.lane,
            width=self.width,
            body_end_tick=self.body_end_tick,
            ex_effect=self.ex_effect,
            sla_count=self.sla_count,
            crush_height_tenths=self.crush_height,
            crush_color=self.crush_color,
            crush_every=self.crush_every,
            segments=tuple(self.segments),
            attachments=tuple(self.attachments),
        )

    def canonical_record(self) -> "C2sNoteRecord":
        color = self.crush_color if self.crush_color is not None else self.air_color
        return C2sNoteRecord(
            type_code=self.type_code,
            secondary_type=self.secondary_type,
            start_tick=self.start_tick,
            end_tick=self.end_tick,
            air_end_tick=self.air_end_tick,
            lane=self.lane,
            width=self.width,
            ex_effect=self.ex_effect,
            air_direction=self.air_direction,
            color=color,
            slide_group=self.slide_group,
            height=self.crush_height if self.crush_height is not None else 50,
            height2=(
                self.crush_height2
                if self.crush_height2 is not None
                else self.crush_height
                if self.crush_height is not None
                else 50
            ),
            sample_step=self.crush_every,
            segments=tuple(self.segments),
            segment_heights2=tuple(self.segment_heights2),
            attachments=tuple(self.attachments),
            attachment_heights2=tuple(self.attachment_heights2),
        )


@dataclass(frozen=True, slots=True)
class C2sNoteRecord:
    """保留 C2S 类型码及领域模型未承载字段的规范音符记录。"""

    type_code: int
    secondary_type: int
    start_tick: int
    end_tick: int
    air_end_tick: int
    lane: int
    width: int
    ex_effect: str | None
    air_direction: str
    color: str
    slide_group: int
    height: int
    height2: int
    sample_step: int
    segments: tuple[LxchuSegment, ...]
    segment_heights2: tuple[int, ...]
    attachments: tuple[LxchuAttachment, ...]
    attachment_heights2: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class C2sNoteResult:
    notes: tuple[LxchuNote, ...]
    records: tuple[C2sNoteRecord, ...]
    diagnostics: tuple[str, ...]
    consumed: int


def _new_note(
    record: CommandRecord,
    *,
    type_code: int,
    mirror: bool,
) -> _PendingNote:
    kind = _PRIMARY_KINDS[type_code]
    start_tick, start_beat = _start_position(record)
    raw_width = _clamp_width(read_integer(record, 4))
    lane = _mirror_lane(
        read_integer(record, 3),
        raw_width,
        mirror,
    )
    return _PendingNote(
        type_code=type_code,
        kind=kind,
        start_tick=start_tick,
        start_beat=start_beat,
        body_end_tick=start_tick,
        body_end_beat=start_beat,
        end_tick=start_tick,
        end_beat=start_beat,
        lane=lane,
        width=raw_width,
    )


def _set_interval(
    pending: _PendingNote,
    end_tick: int,
    end_beat: float,
) -> None:
    pending.body_end_tick = end_tick
    pending.body_end_beat = end_beat
    pending.end_tick = end_tick
    pending.end_beat = end_beat


def parse_notes(
    records: tuple[CommandRecord, ...],
    *,
    mirror: bool,
) -> C2sNoteResult:
    """按源顺序展开 C2S 对象族、链合并与 AIR 挂接。"""
    notes: list[_PendingNote] = []
    diagnostics: list[str] = []
    consumed = 0

    def parse_slide(record: CommandRecord) -> bool:
        name = _command_name(record)
        start_tick, start_beat = _start_position(record)
        end_tick, end_beat = _end_position(record, 5)
        raw_width = _clamp_width(read_integer(record, 4))
        lane = _mirror_lane(read_integer(record, 3), raw_width, mirror)
        destination_lane = read_integer(record, 6)
        destination_width = (
            _clamp_width(read_integer(record, 7))
            if len(record.tokens) > 7
            else raw_width
        )
        destination_lane = _mirror_lane(
            destination_lane,
            destination_width,
            mirror,
        )
        group = 1 if c_string(token(record, 8)) == b"NCL" else 0
        shown = name in {"SLD", "SXD"}
        direction = _chr_direction(token(record, 9)) if name in {"SXD", "SXC"} else None
        for existing in notes:
            if (
                existing.type_code != 2
                or not existing.segments
                or existing.slide_group != group
            ):
                continue
            last = existing.segments[-1]
            if (
                last.lane != lane
                or last.width != raw_width
                or not positions_equal(existing.end_beat, start_beat)
            ):
                continue
            existing.segments.append(
                LxchuSegment(
                    start_tick=existing.end_tick,
                    end_tick=end_tick,
                    lane=destination_lane,
                    width=destination_width,
                    height_tenths=0,
                    shown=shown,
                )
            )
            existing.segment_heights2.append(50)
            existing.end_tick = end_tick
            existing.end_beat = end_beat
            existing.body_end_tick = end_tick
            existing.body_end_beat = end_beat
            return True

        pending = _PendingNote(
            type_code=2,
            kind=LxchuObjectKind.SLIDE,
            start_tick=start_tick,
            start_beat=start_beat,
            body_end_tick=end_tick,
            body_end_beat=end_beat,
            end_tick=end_tick,
            end_beat=end_beat,
            lane=lane,
            width=raw_width,
            ex_effect=direction,
            segments=[
                LxchuSegment(
                    start_tick=start_tick,
                    end_tick=end_tick,
                    lane=destination_lane,
                    width=destination_width,
                    height_tenths=0,
                    shown=shown,
                )
            ],
            segment_heights2=[50],
            slide_group=group,
        )
        notes.append(pending)
        return True

    def parse_crush(record: CommandRecord) -> bool:
        name = _command_name(record)
        type_code = 9 if name == "ALD" else 10
        start_tick, start_beat = _start_position(record)
        end_tick, end_beat = _end_position(record, 7)
        raw_width = _clamp_width(read_integer(record, 4))
        lane = _mirror_lane(read_integer(record, 3), raw_width, mirror)
        destination_lane = _mirror_lane(
            read_integer(record, 8),
            _clamp_width(read_integer(record, 9)),
            mirror,
        )
        destination_width = _clamp_width(read_integer(record, 9))
        start_height = _scaled10(record, 6 if type_code == 9 else 5)
        destination_height = _scaled10(record, 10)
        height2 = _scaled10(record, 6) if type_code == 10 else 50
        destination_height2 = _scaled10(record, 11) if type_code == 10 else 50
        color = _CRUSH_COLORS[
            _enum_index(
                _CRUSH_COLOR_CODES,
                token(
                    record,
                    11 if type_code == 9 else 12,
                ),
            )
        ]
        step = read_integer(record, 5) if type_code == 9 else 0
        for existing in notes:
            if (
                existing.type_code != type_code
                or not existing.segments
                or existing.crush_every != step
                or existing.crush_color != color
            ):
                continue
            last = existing.segments[-1]
            if (
                last.lane != lane
                or last.width != raw_width
                or not positions_equal(existing.end_beat, start_beat)
                or last.height_tenths != start_height
                or (type_code == 10 and existing.segment_heights2[-1] != height2)
            ):
                continue
            existing.segments.append(
                LxchuSegment(
                    start_tick=existing.end_tick,
                    end_tick=end_tick,
                    lane=destination_lane,
                    width=destination_width,
                    height_tenths=destination_height,
                    shown=True,
                )
            )
            existing.segment_heights2.append(destination_height2)
            existing.end_tick = end_tick
            existing.end_beat = end_beat
            existing.body_end_tick = end_tick
            existing.body_end_beat = end_beat
            return True

        notes.append(
            _PendingNote(
                type_code=type_code,
                kind=LxchuObjectKind.CRUSH,
                start_tick=start_tick,
                start_beat=start_beat,
                body_end_tick=end_tick,
                body_end_beat=end_beat,
                end_tick=end_tick,
                end_beat=end_beat,
                lane=lane,
                width=raw_width,
                crush_height=start_height,
                crush_height2=height2,
                crush_color=color,
                crush_every=step,
                segments=[
                    LxchuSegment(
                        start_tick=start_tick,
                        end_tick=end_tick,
                        lane=destination_lane,
                        width=destination_width,
                        height_tenths=destination_height,
                        shown=True,
                    )
                ],
                segment_heights2=[destination_height2],
            )
        )
        return True

    def attach_plain_air(record: CommandRecord) -> bool:
        name = _command_name(record)
        _, start_beat = _start_position(record)
        raw_width = _clamp_width(read_integer(record, 4))
        lane = _mirror_lane(read_integer(record, 3), raw_width, mirror)
        parent_type = _note_type(token(record, 5))
        for existing in notes:
            if existing.secondary_type >= 0 and existing.secondary_type < 13:
                continue
            tail_lane, tail_width = existing.tail()
            if (
                tail_lane != lane
                or tail_width != raw_width
                or not positions_equal(existing.body_end_beat, start_beat)
                or existing.type_code != parent_type
            ):
                continue
            color = _AIR_COLORS[
                _enum_index(
                    tuple(name.upper() for name in ("DEF", "GRN", "PNK")),
                    token(record, 6),
                )
            ]
            normal, mirrored = _PLAIN_AIR_DIRECTION[name]
            existing.secondary_type = 3
            existing.air_color = color
            existing.air_direction = mirrored if mirror else normal
            existing.attachments.append(
                LxchuAir(
                    direction=existing.air_direction,
                    color=color,
                )
            )
            return True
        diagnostics.append("air-parent-missing")
        return False

    def attach_air_hold(record: CommandRecord) -> bool:
        name = _command_name(record)
        _, start_beat = _start_position(record)
        end_tick, end_beat = _end_position(record, 6)
        raw_width = _clamp_width(read_integer(record, 4))
        lane = _mirror_lane(read_integer(record, 3), raw_width, mirror)
        parent_name = c_string(token(record, 5))
        parent_type = _note_type(parent_name)
        shown = name == "AHD"
        color = _AIR_COLORS[
            _enum_index(
                tuple(name.upper() for name in ("DEF", "GRN", "PNK")),
                token(record, 7),
            )
        ]
        for existing in notes:
            tail_lane, tail_width = existing.tail()
            if tail_lane != lane or tail_width != raw_width:
                continue
            if existing.secondary_type == 5 and parent_type == 5:
                if not positions_equal(existing.air_end_beat, start_beat):
                    continue
                existing.attachments.append(
                    LxchuAirHold(
                        start_tick=existing.air_end_tick,
                        end_tick=end_tick,
                        shown=shown,
                        color="default",
                    )
                )
                existing.air_end_tick = end_tick
                existing.air_end_beat = end_beat
                existing.end_tick = end_tick
                existing.end_beat = end_beat
                return True
            if (
                existing.type_code != parent_type
                or not positions_equal(existing.body_end_beat, start_beat)
                or (existing.secondary_type >= 0 and existing.secondary_type < 13)
            ):
                continue
            existing.secondary_type = 5
            existing.air_color = color
            existing.air_shown = shown
            existing.air_end_tick = end_tick
            existing.air_end_beat = end_beat
            existing.end_tick = end_tick
            existing.end_beat = end_beat
            existing.attachments.append(
                LxchuAirHold(
                    start_tick=existing.body_end_tick,
                    end_tick=end_tick,
                    shown=shown,
                    color=color,
                )
            )
            return True
        diagnostics.append("air-hold-parent-missing")
        return False

    def attach_air_slide(record: CommandRecord) -> bool:
        name = _command_name(record)
        _, start_beat = _start_position(record)
        end_tick, end_beat = _end_position(record, 7)
        raw_width = _clamp_width(read_integer(record, 4))
        lane = _mirror_lane(read_integer(record, 3), raw_width, mirror)
        destination_width = _clamp_width(read_integer(record, 9))
        destination_lane = _mirror_lane(
            read_integer(record, 8),
            destination_width,
            mirror,
        )
        parent_name = c_string(token(record, 5))
        parent_type = _note_type(parent_name)
        chain_flag = (
            True if parent_name == b"ASD" else False if parent_name == b"ASC" else None
        )
        start_height = _scaled10(record, 6)
        destination_height = _scaled10(record, 10)
        shown = name == "ASD"
        color = _AIR_COLORS[
            _enum_index(
                tuple(name.upper() for name in ("DEF", "GRN", "PNK")),
                token(record, 11),
            )
        ]
        if chain_flag is not None:
            for existing in notes:
                if existing.secondary_type != 8 or not existing.attachments:
                    continue
                attachment = existing.attachments[-1]
                if not isinstance(attachment, LxchuAirSlide) or not attachment.segments:
                    continue
                last = attachment.segments[-1]
                if (
                    last.lane != lane
                    or last.width != raw_width
                    or not positions_equal(existing.air_end_beat, start_beat)
                    or last.height_tenths != start_height
                    or last.shown != chain_flag
                ):
                    continue
                updated_segments = (
                    *attachment.segments,
                    LxchuSegment(
                        start_tick=existing.air_end_tick,
                        end_tick=end_tick,
                        lane=destination_lane,
                        width=destination_width,
                        height_tenths=destination_height,
                        shown=shown,
                    ),
                )
                existing.attachment_heights2.append(50)
                existing.attachments[-1] = LxchuAirSlide(
                    height_tenths=attachment.height_tenths,
                    color=attachment.color,
                    segments=updated_segments,
                )
                existing.air_end_tick = end_tick
                existing.air_end_beat = end_beat
                existing.end_tick = end_tick
                existing.end_beat = end_beat
                return True
            diagnostics.append("air-slide-parent-missing")
            return False

        for existing in notes:
            tail_lane, tail_width = existing.tail()
            if (
                existing.type_code != parent_type
                or not positions_equal(existing.body_end_beat, start_beat)
                or tail_lane != lane
                or tail_width != raw_width
                or (existing.secondary_type >= 0 and existing.secondary_type < 13)
            ):
                continue
            existing.secondary_type = 8
            existing.air_height = start_height
            existing.air_color = color
            existing.air_end_tick = end_tick
            existing.air_end_beat = end_beat
            existing.end_tick = end_tick
            existing.end_beat = end_beat
            existing.attachments.append(
                LxchuAirSlide(
                    height_tenths=start_height,
                    color=color,
                    segments=(
                        LxchuSegment(
                            start_tick=existing.body_end_tick,
                            end_tick=end_tick,
                            lane=destination_lane,
                            width=destination_width,
                            height_tenths=destination_height,
                            shown=shown,
                        ),
                    ),
                )
            )
            existing.attachment_heights2.append(50)
            return True
        diagnostics.append("air-slide-parent-missing")
        return False

    for record in records:
        if record.id in {21, 22, 23, 24}:
            type_code = _note_type(record.name)
            pending = _new_note(record, type_code=type_code, mirror=mirror)
            if record.id == 22:
                pending.ex_effect = _chr_direction(token(record, 5))
            notes.append(pending)
            consumed += 1
        elif record.id in {25, 26}:
            type_code = _note_type(record.name)
            pending = _new_note(record, type_code=type_code, mirror=mirror)
            end_tick, end_beat = _end_position(record, 5)
            _set_interval(pending, end_tick, end_beat)
            if record.id == 26:
                pending.ex_effect = _chr_direction(token(record, 6))
            notes.append(pending)
            consumed += 1
        elif record.id in {27, 28, 29, 30}:
            if parse_slide(record):
                consumed += 1
        elif record.id == 43:
            pending = _new_note(
                record,
                type_code=12,
                mirror=mirror,
            )
            end_tick, end_beat = _end_position(record, 5)
            _set_interval(pending, end_tick, end_beat)
            pending.sla_count = read_integer(record, 6)
            notes.append(pending)
            consumed += 1
        elif record.id in {41, 42}:
            if parse_crush(record):
                consumed += 1
        elif record.id in {31, 32, 33, 34, 35, 36}:
            if attach_plain_air(record):
                consumed += 1
        elif record.id in {37, 38}:
            if attach_air_hold(record):
                consumed += 1
        elif record.id in {39, 40}:
            if attach_air_slide(record):
                consumed += 1

    # postProcess.ts::fitLanes 在全部挂接完成后才改 lane/width，因此不能提前做，
    # 否则会破坏 AIR 按原始尾端查找父对象的语义。
    for pending in notes:
        lane_before, width_before = pending.lane, pending.width
        pending.lane, pending.width, changed = _fit_lane(
            pending.lane,
            pending.width,
        )
        if changed:
            diagnostics.append(
                "note-position-fixed:"
                f"{lane_before}>{pending.lane}:"
                f"{width_before}>{pending.width}"
            )
        if pending.type_code in {2, 9, 10}:
            pending.segments = [
                LxchuSegment(
                    start_tick=segment.start_tick,
                    end_tick=segment.end_tick,
                    lane=_fit_joint_lane(segment.lane, segment.width),
                    width=segment.width,
                    height_tenths=segment.height_tenths,
                    shown=segment.shown,
                )
                for segment in pending.segments
            ]
        if pending.secondary_type == 8 and pending.attachments:
            attachment = pending.attachments[-1]
            if isinstance(attachment, LxchuAirSlide):
                pending.attachments[-1] = LxchuAirSlide(
                    height_tenths=attachment.height_tenths,
                    color=attachment.color,
                    segments=tuple(
                        LxchuSegment(
                            start_tick=segment.start_tick,
                            end_tick=segment.end_tick,
                            lane=(
                                _fit_joint_lane(segment.lane, segment.width)
                                if segment.shown
                                else segment.lane
                            ),
                            width=segment.width,
                            height_tenths=segment.height_tenths,
                            shown=segment.shown,
                        )
                        for segment in attachment.segments
                    ),
                )

    return C2sNoteResult(
        notes=tuple(pending.domain_note() for pending in notes),
        records=tuple(pending.canonical_record() for pending in notes),
        diagnostics=tuple(diagnostics),
        consumed=consumed,
    )


__all__ = ["C2sNoteRecord", "C2sNoteResult", "parse_notes"]
