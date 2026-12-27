"""落雪 ``notes/score`` 与绑定窗口在交互播放层的只读适配。

Python 领域谱面以 ``LxchuNote``/attachment 表示，C2S 路径则保留完整 raw
records。本模块把两条路径统一成 ``chart/play/player.ts`` 消费的字段集，
并单独复刻 ``bindScore`` 的逐 lane 判定窗收紧，避免交互判定只拿到聚合窗口。
"""

from __future__ import annotations

import math
import struct
from typing import Any
from itertools import pairwise
from dataclasses import dataclass
from collections.abc import Sequence

from .lxchu_bind import _scaled_gap, _note_position
from .judge_timing import JudgeTimingConfig
from .lxchu_events import (
    LxchuAir,
    LxchuNote,
    LxchuScore,
    LxchuAirHold,
    LxchuAirSlide,
    LxchuObjectKind,
    is_speed_stop_at,
)
from .judge_timing_config import (
    JudgeBindRow,
    bind_rows_from_config,
    compile_judge_timing_ini,
)

STEPS_PER_SECOND = 120
STEP_SECONDS = 1.0 / STEPS_PER_SECOND
ACTIVE_AFTER = 2
DEFAULT_JUDGE_TIMING_ROW = 20
DEFAULT_COMBO_BPM = 240.0
RESOLUTION = 384
NOTE_WIDTHS = tuple(range(1, 17))
_LANE_COUNT = 16
_FRAMES_PER_MS = struct.unpack("<f", struct.pack("<f", 0.06))[0]
_POSITION_EPSILON = struct.unpack("<f", struct.pack("<f", 0.0052083335))[0]
_SCALE = struct.unpack("<f", struct.pack("<f", 0.06))[0]
_DEFAULT_PROG_JUDGE_AER = struct.unpack("<f", struct.pack("<f", 0.9990000128746033))[0]

JUDGE_TIMING_OFFSETS = tuple(
    struct.unpack("<f", struct.pack("<f", -2.0 + 0.1 * index))[0] for index in range(41)
)

_EFFECTS = ("up", "down", "center", "rcircle", "lcircle", "rside", "lside", "both")
_AIR_DIRECTIONS = ("up", "upright", "upleft", "down", "downright", "downleft")
_AIR_DIRECTION_NUMBER = {name: index for index, name in enumerate(_AIR_DIRECTIONS)}


def f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", float(value)))[0]


def step_frames(step: int) -> float:
    return f32(step * 0.5)


def lane_mask(lane: int, width: int) -> int:
    mask = 0
    for at in range(max(0, lane), min(_LANE_COUNT, lane + width)):
        mask |= 1 << at
    return mask


def _config_data(config: bytes | bytearray | JudgeTimingConfig) -> bytes:
    if isinstance(config, JudgeTimingConfig):
        return config.data
    return bytes(config)


def _config_float(data: bytes, offset: int) -> float:
    return struct.unpack_from("<f", data, offset)[0]


@dataclass(frozen=True, slots=True)
class PlayContext:
    """``LifecycleContext`` 在播放层的字段集。"""

    config: bytes
    difficulty: int
    offset: float
    threshold: float
    judge_timing_row: int


def create_play_context(
    config: bytes | bytearray | JudgeTimingConfig | None,
    difficulty: int,
    judge_timing_row: int = DEFAULT_JUDGE_TIMING_ROW,
) -> PlayContext:
    """构造与 ``lifecycleContext`` 相同的 timing offset 与 autoplay threshold。"""
    if type(difficulty) is not int:
        raise TypeError("difficulty must be an integer")
    if type(judge_timing_row) is not int:
        raise TypeError("judge_timing_row must be an integer")
    if judge_timing_row < 0 or judge_timing_row >= len(JUDGE_TIMING_OFFSETS):
        raise ValueError("Invalid judge timing option")
    data = compile_judge_timing_ini(b"") if config is None else _config_data(config)
    if len(data) != 0xB0C:
        raise ValueError("judge timing configuration must be 0xb0c bytes")
    option = f32(JUDGE_TIMING_OFFSETS[judge_timing_row])
    return PlayContext(
        config=data,
        difficulty=difficulty,
        offset=option,
        threshold=f32(option + _config_float(data, 0xB04)),
        judge_timing_row=judge_timing_row,
    )


@dataclass(frozen=True, slots=True)
class PlayTick:
    tick: int
    time_ms: float
    frames: float
    kind: int
    judged: bool
    center: float
    height: float


@dataclass(frozen=True, slots=True)
class PlayJoint:
    """一条 joint；``time_ms`` 是该 joint 在 raw score 中的位置时间。"""

    tick: int
    time_ms: float
    frames: float
    lane: int
    width_index: int
    width: int
    flag: int
    height: int


@dataclass(frozen=True, slots=True)
class PlaySample:
    time_ms: float
    frames: float
    lane: float
    height: float
    width: float
    flag: int


@dataclass(frozen=True, slots=True)
class PlayBounds:
    """逐 lane 的收紧窗口，索引为 lane*2 与 lane*2+1。"""

    bounds: tuple[float, ...]
    early: float
    late: float


@dataclass(frozen=True, slots=True)
class PlayRecord:
    index: int
    class_name: str
    type_code: int
    secondary_type: int
    start_tick: int
    end_tick: int
    air_end_tick: int
    start_time_ms: float
    end_time_ms: float
    air_end_time_ms: float
    start_frames: float
    end_frames: float
    air_end_frames: float
    lane: int
    width_index: int
    width: int
    flag_24: int
    flag_8c: int
    chr_direction: int
    air_direction: int
    color: int
    primary_ticks: tuple[PlayTick, ...]
    secondary_ticks: tuple[PlayTick, ...]
    primary_joints: tuple[PlayJoint, ...]
    secondary_joints: tuple[PlayJoint, ...]
    samples: tuple[PlaySample, ...]
    bounds: PlayBounds
    note: LxchuNote | None

    @property
    def mask(self) -> int:
        return lane_mask(self.lane, self.width)

    @property
    def ladder_end_frames(self) -> float:
        if self.primary_joints:
            return self.primary_joints[-1].frames
        return self.end_frames


@dataclass(frozen=True, slots=True)
class PlayObject:
    record: int
    class_name: str
    slot: int
    spawn: int
    order: int


@dataclass(frozen=True, slots=True)
class PlayScore:
    """交互播放和 score keeper 共同消费的只读 score 视图。"""

    source: LxchuScore
    records: tuple[PlayRecord, ...]
    steps: int
    mirror: bool
    context: PlayContext
    unsupported: tuple[dict[str, int], ...] = ()

    def ticks(self, record: int) -> tuple[PlayTick, ...]:
        return self.records[record].primary_ticks

    def secondary_ticks(self, record: int) -> tuple[PlayTick, ...]:
        return self.records[record].secondary_ticks

    def slide_joints(self, record: int) -> tuple[PlayJoint, ...]:
        return self.records[record].primary_joints

    def air_slides(self, record: int) -> tuple[PlayJoint, ...]:
        return self.records[record].secondary_joints

    def air_holds(self, record: int) -> tuple[PlayJoint, ...]:
        return self.records[record].secondary_joints

    def ladders(self, record: int):
        row = self.records[record]
        return (row.primary_joints, row.samples)


@dataclass(slots=True)
class _Participant:
    index: int
    note: LxchuNote
    row: JudgeBindRow
    config_row: int
    position: float
    lane: int
    width: int
    time_ms: float
    scaled: float
    early: list[float]
    late: list[float]
    early_flags: list[bool]
    late_flags: list[bool]


def _row_for(
    note: LxchuNote,
    rows: Sequence[JudgeBindRow],
    difficulty: int,
) -> tuple[JudgeBindRow, int] | None:
    hard = 1 if difficulty >= 2 else 0
    config_rows = (hard, 2 + hard, 4, 6)
    if note.kind is LxchuObjectKind.TAP:
        if note.ex_effect is not None:
            row_index = 1
        else:
            row_index = 0
    elif note.kind in {LxchuObjectKind.HOLD, LxchuObjectKind.SLIDE}:
        row_index = 1 if note.ex_effect is not None else 0
    elif note.kind is LxchuObjectKind.FLICK:
        row_index = 2
    elif note.kind is LxchuObjectKind.MINE:
        row_index = 3
    else:
        return None
    row = rows[row_index]
    return (row, config_rows[row_index]) if row.enable else None


def _tighten(
    participant: _Participant,
    value: float,
    first: int,
    last: int,
    *,
    late: bool,
) -> None:
    lo = max(0, first)
    hi = min(_LANE_COUNT - 1, last)
    floor = participant.row.late_floor if late else participant.row.early_floor
    limit = participant.row.late_limit if late else participant.row.early_limit
    values = participant.late if late else participant.early
    flags = participant.late_flags if late else participant.early_flags
    tightened = max(floor, value)
    for lane in range(lo, hi + 1):
        current = values[lane] if flags[lane] else limit
        if not (tightened > current):
            values[lane] = tightened
            flags[lane] = True


def _pair(left: _Participant, right: _Participant) -> None:
    if not (f32(right.position + _POSITION_EPSILON) >= left.position):
        return
    if (
        f32(left.position + _POSITION_EPSILON) >= right.position
        and f32(right.position + _POSITION_EPSILON) >= left.position
    ):
        return
    if not (
        right.width + right.lane > left.lane and left.width + left.lane > right.lane
    ):
        return
    lo = max(left.lane, right.lane)
    hi = min(left.lane + left.width - 1, right.lane + right.width - 1)
    if lo > hi:
        return
    gap = _scaled_gap(right.scaled, left.time_ms)
    if gap >= f32(right.row.early_limit + left.row.late_limit):
        return
    half = f32(gap * 0.5)
    _tighten(left, half, lo, hi, late=True)
    _tighten(right, half, lo, hi, late=False)


def _participant_bounds(
    score: LxchuScore,
    context: PlayContext,
) -> list[PlayBounds]:
    rows = bind_rows_from_config(context.config, context.difficulty)
    participants: list[_Participant] = []
    for index, note in enumerate(score.notes):
        selected = _row_for(note, rows, context.difficulty)
        if selected is None:
            continue
        row, config_row = selected
        time_ms = f32(score.timeline.ms_at_tick(note.start_tick))
        participants.append(
            _Participant(
                index=index,
                note=note,
                row=row,
                config_row=config_row,
                position=_note_position(note),
                lane=note.lane,
                width=note.width,
                time_ms=time_ms,
                scaled=f32(time_ms * _SCALE),
                early=[row.early_limit] * _LANE_COUNT,
                late=[row.late_limit] * _LANE_COUNT,
                early_flags=[False] * _LANE_COUNT,
                late_flags=[False] * _LANE_COUNT,
            )
        )
    ordered = sorted(participants, key=lambda item: (item.position, item.time_ms))
    monotonic = all(
        not current.time_ms < previous.time_ms
        for previous, current in pairwise(ordered)
    )
    if not monotonic:
        for index, left in enumerate(participants):
            for right in participants[index + 1 :]:
                _pair(left, right)
    else:
        earliest = max(row.early_limit for row in rows)
        start = 0
        for left in ordered:
            while (
                start < len(ordered)
                and f32(left.position + _POSITION_EPSILON) >= ordered[start].position
            ):
                start += 1
            reach = f32(earliest + left.row.late_limit)
            for right in ordered[start:]:
                if not (_scaled_gap(right.scaled, left.time_ms) < reach):
                    break
                _pair(left, right)
    for participant in participants:
        if not participant.row.unify:
            continue
        any_early = False
        any_late = False
        min_early = 9999.0
        min_late = 9999.0
        for lane in range(
            participant.note.lane,
            participant.note.lane + participant.note.width,
        ):
            if not 0 <= lane < _LANE_COUNT:
                continue
            if participant.early_flags[lane]:
                any_early = True
                min_early = min(participant.early[lane], min_early)
            if participant.late_flags[lane]:
                any_late = True
                min_late = min(participant.late[lane], min_late)
        if any_early:
            _tighten(participant, min_early, 0, _LANE_COUNT - 1, late=False)
        if any_late:
            _tighten(participant, min_late, 0, _LANE_COUNT - 1, late=True)

    result = [
        PlayBounds(bounds=(0.0,) * (2 * _LANE_COUNT), early=0.0, late=0.0)
        for _ in score.notes
    ]
    data = context.config
    offset = context.offset
    for participant in participants:
        row = participant.row
        base = 0x588 + 56 * participant.config_row
        window_early = f32(_config_float(data, base) + offset)
        window_late = f32(_config_float(data, base + 24) + offset)
        bounds = [0.0] * (2 * _LANE_COUNT)
        aggregate_early = math.inf
        aggregate_late = -math.inf
        first = max(participant.note.lane, 0)
        end = min(first + participant.width, _LANE_COUNT)
        for lane in range(first, end):
            lane_early = window_early
            lane_late = window_late
            if participant.early_flags[lane]:
                limit = min(
                    f32(offset - participant.early[lane]),
                    f32(_config_float(data, base + 20) + offset),
                    offset,
                )
                lane_early = max(limit, lane_early)
            if participant.late_flags[lane]:
                limit = max(
                    f32(participant.late[lane] + offset),
                    f32(_config_float(data, base + 44) + offset),
                    offset,
                )
                lane_late = min(limit, lane_late)
            bounds[lane * 2] = lane_early
            bounds[lane * 2 + 1] = lane_late
            aggregate_early = min(aggregate_early, lane_early)
            aggregate_late = max(aggregate_late, lane_late)
        if not math.isfinite(aggregate_early):
            aggregate_early = 0.0
        if not math.isfinite(aggregate_late):
            aggregate_late = 0.0
        result[participant.index] = PlayBounds(
            bounds=tuple(bounds),
            early=aggregate_early,
            late=aggregate_late,
        )
    return result


def _bpm_at_tick(score: LxchuScore, tick: int) -> float:
    bpm = 0.0
    for event in score.timeline.bpms:
        if event.tick > tick:
            break
        bpm = event.bpm
    return f32(bpm)


def _judge_interval_at(score: LxchuScore, tick: int) -> int:
    combo_bpm = score.document.combo_bpm
    target = DEFAULT_COMBO_BPM if combo_bpm is None else f32(combo_bpm)
    limit = f32(target * f32(4.0))
    bpm = _bpm_at_tick(score, tick)
    interval = RESOLUTION
    while limit > bpm:
        next_bpm = f32(bpm + bpm)
        if next_bpm == bpm:
            raise ValueError("判定间隔减半循环无法结束")
        bpm = next_bpm
        interval //= 2
    return max(1, interval)


def _late_tick_suppressed(score: LxchuScore, tick: int, threshold: int) -> bool:
    interval = _judge_interval_at(score, tick)
    advance = math.floor(f32(f32(float(interval)) * _DEFAULT_PROG_JUDGE_AER))
    return tick + advance >= threshold


def _center(lane: int, width: int) -> float:
    return f32(f32(float(lane)) + f32(float(width) * 0.5))


def _tick_from(
    score: LxchuScore,
    tick: int,
    kind: int,
    judged: bool,
    center: float,
    height: float,
) -> PlayTick:
    time_ms = f32(score.timeline.ms_at_tick(tick))
    return PlayTick(
        tick=tick,
        time_ms=time_ms,
        frames=f32(time_ms * _FRAMES_PER_MS),
        kind=kind,
        judged=judged,
        center=center,
        height=height,
    )


def _hold_ticks(score: LxchuScore, note: LxchuNote) -> list[tuple[int, int]]:
    start = note.start_tick
    end = note.body_end_tick if note.body_end_tick is not None else note.end_tick
    length = end - start
    result: list[tuple[int, int]] = []
    accumulated = _judge_interval_at(score, start)
    while True:
        if accumulated < length:
            tick = start + accumulated
            result.append((tick, 0))
            accumulated += _judge_interval_at(score, tick)
        else:
            result.append((end, 1))
            break
    return result


def _slide_ticks_and_centers(
    score: LxchuScore,
    note: LxchuNote,
) -> list[tuple[int, int, float]]:
    result: list[tuple[int, int, float]] = []
    previous_end = note.start_tick
    current = note.start_tick
    previous_center = _center(note.lane, note.width)
    for index, segment in enumerate(note.segments):
        interval = _judge_interval_at(score, previous_end)
        if index == 0:
            current = previous_end + interval
        elif note.segments[index - 1].shown:
            result.append((previous_end, 3, previous_center))
            current = previous_end + interval
        current_center = _center(segment.lane, segment.width)
        span = segment.end_tick - previous_end
        inverse = f32(f32(1.0) / f32(float(span))) if span else math.inf
        while current < segment.end_tick:
            a = f32(f32(float(segment.end_tick - current)) * previous_center)
            b = f32(f32(float(current - previous_end)) * current_center)
            result.append((current, 2, f32(f32(f32(b + a)) * inverse)))
            current += _judge_interval_at(score, current)
        previous_end = segment.end_tick
        previous_center = current_center
    result.append((previous_end, 4, previous_center))
    return result


def _slide_ticks(score: LxchuScore, note: LxchuNote) -> list[tuple[int, int]]:
    return [(tick, kind) for tick, kind, _ in _slide_ticks_and_centers(score, note)]


def _slide_tick_centers(
    score: LxchuScore,
    note: LxchuNote,
) -> list[float]:
    result: list[float] = []
    previous_tick = note.start_tick
    current_tick = note.start_tick
    previous_lane = note.lane
    previous_width = note.width
    for index, segment in enumerate(note.segments):
        interval = _judge_interval_at(score, previous_tick)
        if index == 0:
            current_tick = previous_tick + interval
        elif note.segments[index - 1].shown:
            result.append(_center(previous_lane, previous_width))
            current_tick = previous_tick + interval
        first_center = _center(previous_lane, previous_width)
        second_center = _center(segment.lane, segment.width)
        span = segment.end_tick - previous_tick
        inverse = f32(f32(1.0) / f32(float(span))) if span else math.inf
        while current_tick < segment.end_tick:
            a = f32(f32(float(segment.end_tick - current_tick)) * first_center)
            b = f32(f32(float(current_tick - previous_tick)) * second_center)
            result.append(f32(f32(f32(b + a)) * inverse))
            current_tick += _judge_interval_at(score, current_tick)
        previous_tick = segment.end_tick
        previous_lane = segment.lane
        previous_width = segment.width
    result.append(_center(previous_lane, previous_width))
    if note.attachments:
        result.pop()
    return result


def _air_hold_ticks(
    score: LxchuScore,
    note: LxchuNote,
    joints: Sequence[PlayJoint],
) -> list[tuple[int, int, bool]]:
    start = note.body_end_tick if note.body_end_tick is not None else note.end_tick
    starts = [start, *(joint.tick for joint in joints)]
    ends = [*(joint.tick for joint in joints), note.end_tick]
    result: list[tuple[int, int, bool]] = []
    for index, (start, end) in enumerate(zip(starts, ends, strict=True)):
        if index != 0:
            result.append((start, 6, False))
        length = end - start
        accumulated = _judge_interval_at(score, start)
        first = True
        while accumulated < length:
            tick = start + accumulated
            result.append((tick, 5, not first))
            accumulated += _judge_interval_at(score, tick)
            first = False
    result.append((note.end_tick, 7, False))
    return result


def _air_slide_tick_ticks(
    score: LxchuScore,
    note: LxchuNote,
    attachment: LxchuAirSlide,
) -> list[tuple[int, int, bool, float, float]]:
    if not attachment.segments:
        return []
    result: list[tuple[int, int, bool, float, float]] = []
    previous_end = (
        note.body_end_tick if note.body_end_tick is not None else note.end_tick
    )
    current = previous_end
    previous_center = (
        _center(note.segments[-1].lane, note.segments[-1].width)
        if note.kind is LxchuObjectKind.SLIDE and note.segments
        else _center(note.lane, note.width)
    )
    previous_height = float(attachment.height_tenths)
    first = True
    for index, segment in enumerate(attachment.segments):
        interval = _judge_interval_at(score, previous_end)
        current_center = _center(segment.lane, segment.width)
        current_height = float(segment.height_tenths)
        if index == 0:
            current = previous_end + interval
        elif attachment.segments[index - 1].shown:
            result.append((previous_end, 6, False, previous_center, previous_height))
            current = previous_end + interval
            first = True
        span = segment.end_tick - previous_end
        inverse = f32(f32(1.0) / f32(float(span))) if span else math.inf
        deliver = first
        while current < segment.end_tick:
            a = f32(float(segment.end_tick - current))
            b = f32(float(current - previous_end))
            center = f32(
                f32(f32(b * current_center) + f32(previous_center * a)) * inverse
            )
            height = f32(
                f32(f32(b * current_height) + f32(previous_height * a)) * inverse
            )
            result.append((current, 5, not deliver, center, height))
            current += _judge_interval_at(score, current)
            deliver = False
        first = deliver
        previous_end = segment.end_tick
        previous_center = current_center
        previous_height = current_height
    last = attachment.segments[-1]
    result.append(
        (
            previous_end,
            7,
            False,
            _center(last.lane, last.width),
            float(last.height_tenths),
        )
    )
    return result


def _tick_judged_flags(
    score: LxchuScore,
    note: LxchuNote,
    primary: Sequence[tuple[int, bool]],
    secondary: Sequence[tuple[int, bool]],
) -> tuple[list[bool], list[bool]]:
    primary_flags = [flag for _tick, flag in primary]
    secondary_flags = [flag for _tick, flag in secondary]
    primary_ticks = [tick for tick, _flag in primary]
    secondary_ticks = [tick for tick, _flag in secondary]
    secondary_type = (
        3
        if any(isinstance(item, LxchuAir) for item in note.attachments)
        else 5
        if any(isinstance(item, LxchuAirHold) for item in note.attachments)
        else 8
        if any(isinstance(item, LxchuAirSlide) for item in note.attachments)
        else -1
    )
    tutorial = score.document.tutorial

    def late(tick: int, threshold: int) -> bool:
        return _late_tick_suppressed(score, tick, threshold)

    if secondary_type in {3, 5, 8}:
        if tutorial:
            primary_flags = [False] * len(primary)
        if primary_ticks:
            threshold = primary_ticks[-1]
            primary_flags = [
                flag and not late(tick, threshold)
                for tick, flag in zip(
                    primary_ticks,
                    primary_flags,
                    strict=True,
                )
            ]
    if secondary_type == 5:
        holds = [item for item in note.attachments if isinstance(item, LxchuAirHold)]
        open_air = bool(holds) and not holds[-1].shown
        if open_air and note.attachments:
            threshold = holds[-1].end_tick
            secondary_flags = [
                flag and not late(tick, threshold)
                for tick, flag in zip(
                    secondary_ticks,
                    secondary_flags,
                    strict=True,
                )
            ]
    elif secondary_type == 8:
        attachment = next(
            item for item in note.attachments if isinstance(item, LxchuAirSlide)
        )
        open_air = bool(attachment.segments) and not attachment.segments[-1].shown
        if open_air and attachment.segments:
            threshold = attachment.segments[-1].start_tick
            secondary_flags = [
                flag and not late(tick, threshold)
                for tick, flag in zip(
                    secondary_ticks,
                    secondary_flags,
                    strict=True,
                )
            ]
    if tutorial:
        primary_flags = [
            flag
            and not is_speed_stop_at(
                score.timeline,
                score.timeline.ms_at_tick(tick),
            )
            for tick, flag in zip(
                primary_ticks,
                primary_flags,
                strict=True,
            )
        ]
        secondary_flags = [
            flag
            and not is_speed_stop_at(
                score.timeline,
                score.timeline.ms_at_tick(tick),
            )
            for tick, flag in zip(
                secondary_ticks,
                secondary_flags,
                strict=True,
            )
        ]
    return primary_flags, secondary_flags


def _class_from_lxchu(note: LxchuNote) -> str | None:
    if note.kind is LxchuObjectKind.TAP:
        return "CharaTapNote" if note.ex_effect is not None else "TapNote"
    if note.kind is LxchuObjectKind.HOLD:
        return "HoldNote"
    if note.kind is LxchuObjectKind.SLIDE:
        return "SlideNote"
    if note.kind is LxchuObjectKind.FLICK:
        return "FlickNote"
    if note.kind is LxchuObjectKind.MINE:
        return "MineNote"
    if note.kind is LxchuObjectKind.CRUSH:
        return "AirLadderNote"
    return None  # SLA (type 12) has no primary object in upstream PRIMARY.


def _class_from_c2s(type_code: int, secondary_type: int) -> tuple[str, str | None]:
    primary = {
        0: "TapNote",
        1: "HoldNote",
        2: "SlideNote",
        4: "CharaTapNote",
        6: "FlickNote",
        9: "AirLadderNote",
        10: "AirSolidNote",
        11: "MineNote",
    }.get(type_code)
    if primary is None:
        primary = "SLA"
    secondary = {
        3: "AirNote",
        5: "AirHoldNote",
        8: "AirSlideNote",
    }.get(secondary_type)
    return primary, secondary


def unsupported_note_type_counts(
    records: Sequence[Any],
) -> tuple[dict[str, int], ...]:
    """对应 ``bindScore`` 对不可绘制 note type 的保序计数。"""
    counts: dict[int, int] = {}
    for record in records:
        type_code = int(record.type_code)
        if type_code not in {0, 1, 2, 4, 6, 9, 11, 12}:
            counts[type_code] = counts.get(type_code, 0) + 1
    return tuple(
        {"type": type_code, "count": count} for type_code, count in counts.items()
    )


def _lxchu_joint(
    score: LxchuScore,
    tick: int,
    lane: int,
    width: int,
    flag: int,
    height: int,
) -> PlayJoint:
    time_ms = f32(score.timeline.ms_at_tick(tick))
    return PlayJoint(
        tick=tick,
        time_ms=time_ms,
        frames=f32(time_ms * _FRAMES_PER_MS),
        lane=lane,
        width_index=max(0, width - 1),
        width=width,
        flag=flag,
        height=height,
    )


def _lxchu_joints_for_note(
    score: LxchuScore,
    note: LxchuNote,
) -> tuple[tuple[PlayJoint, ...], tuple[PlayJoint, ...]]:
    primary: list[PlayJoint] = []
    secondary: list[PlayJoint] = []
    if note.kind in {LxchuObjectKind.SLIDE, LxchuObjectKind.CRUSH}:
        for segment in note.segments:
            primary.append(
                _lxchu_joint(
                    score,
                    segment.end_tick,
                    segment.lane,
                    segment.width,
                    1 if segment.shown else 0,
                    segment.height_tenths,
                )
            )
    air_slide = next(
        (item for item in note.attachments if isinstance(item, LxchuAirSlide)),
        None,
    )
    if air_slide is not None:
        for segment in air_slide.segments:
            secondary.append(
                _lxchu_joint(
                    score,
                    segment.end_tick,
                    segment.lane,
                    segment.width,
                    1 if segment.shown else 0,
                    segment.height_tenths,
                )
            )
    air_holds = tuple(
        item for item in note.attachments if isinstance(item, LxchuAirHold)
    )
    if air_holds:
        for previous, current in pairwise(air_holds):
            if previous.shown:
                secondary.append(
                    _lxchu_joint(
                        score,
                        current.start_tick,
                        note.lane,
                        note.width,
                        0,
                        0,
                    )
                )
    return tuple(primary), tuple(secondary)


def _lxchu_samples(
    score: LxchuScore,
    note: LxchuNote,
) -> tuple[PlaySample, ...]:
    if note.kind is not LxchuObjectKind.CRUSH or note.crush_every <= 0:
        return ()
    end_tick = note.body_end_tick if note.body_end_tick is not None else note.end_tick
    ticks: list[int] = []
    current = note.start_tick
    while current < end_tick:
        ticks.append(current)
        current += note.crush_every
    if current == end_tick:
        ticks.append(end_tick)
    result: list[PlaySample] = []
    for tick in ticks:
        segment = next(
            (
                item
                for item in note.segments
                if item.start_tick <= tick <= item.end_tick
            ),
            note.segments[-1] if note.segments else None,
        )
        lane = float(segment.lane if segment is not None else note.lane)
        width = float(segment.width if segment is not None else note.width)
        height = float(
            f32(f32(float(segment.height_tenths)) * f32(0.1))
            if segment is not None and note.kind is LxchuObjectKind.CRUSH
            else f32(f32(float(note.crush_height_tenths or 0)) * f32(0.1))
        )
        time_ms = f32(score.timeline.ms_at_tick(tick))
        result.append(
            PlaySample(
                time_ms=time_ms,
                frames=f32(time_ms * _FRAMES_PER_MS),
                lane=lane,
                height=height,
                width=width,
                flag=0,
            )
        )
    return tuple(result)


def _adapt_lxchu_record(
    index: int,
    score: LxchuScore,
    context: PlayContext,
    bounds: PlayBounds,
) -> PlayRecord:
    note = score.notes[index]
    class_name = _class_from_lxchu(note)
    body_end_tick = (
        note.body_end_tick if note.body_end_tick is not None else note.end_tick
    )
    start_ms = f32(score.timeline.ms_at_tick(note.start_tick))
    end_ms = f32(score.timeline.ms_at_tick(body_end_tick))
    air_end_ms = f32(score.timeline.ms_at_tick(note.end_tick))
    plain_air = next(
        (item for item in note.attachments if isinstance(item, LxchuAir)),
        None,
    )
    air_holds = tuple(
        item for item in note.attachments if isinstance(item, LxchuAirHold)
    )
    air_slide = next(
        (item for item in note.attachments if isinstance(item, LxchuAirSlide)),
        None,
    )
    secondary_type = (
        3
        if plain_air is not None
        else 5
        if air_holds
        else 8
        if air_slide is not None
        else -1
    )
    type_code = {
        LxchuObjectKind.TAP: 4 if note.ex_effect is not None else 0,
        LxchuObjectKind.HOLD: 1,
        LxchuObjectKind.SLIDE: 2,
        LxchuObjectKind.FLICK: 6,
        LxchuObjectKind.CRUSH: 9,
        LxchuObjectKind.MINE: 11,
        LxchuObjectKind.SLA: 12,
    }[note.kind]
    primary_joints, secondary_joints = _lxchu_joints_for_note(score, note)

    slide_ticks: list[tuple[int, int, float]] = []
    if note.kind is LxchuObjectKind.HOLD:
        raw_primary = [(tick, kind, True) for tick, kind in _hold_ticks(score, note)]
    elif note.kind is LxchuObjectKind.SLIDE:
        slide_ticks = _slide_ticks_and_centers(score, note)
        raw_primary = [(tick, kind, True) for tick, kind, _center_value in slide_ticks]
    else:
        raw_primary = []
    raw_secondary: list[tuple[int, int, bool, float, float]] = []
    if air_holds:
        raw_secondary = [
            *(
                (tick, kind, judged, _center(note.lane, note.width), 0.0)
                for tick, kind, judged in _air_hold_ticks(
                    score,
                    note,
                    secondary_joints,
                )
            ),
        ]
    elif air_slide is not None:
        raw_secondary = _air_slide_tick_ticks(score, note, air_slide)
    primary_flags, secondary_flags = _tick_judged_flags(
        score,
        note,
        [(item[0], item[2]) for item in raw_primary],
        [(item[0], item[2]) for item in raw_secondary],
    )
    primary_ticks = tuple(
        _tick_from(
            score,
            tick,
            kind,
            flag,
            slide_ticks[position][2]
            if note.kind is LxchuObjectKind.SLIDE and position < len(slide_ticks)
            else _center(note.lane, note.width),
            0.0,
        )
        for position, ((tick, kind, _judged), flag) in enumerate(
            zip(raw_primary, primary_flags, strict=True)
        )
    )
    secondary_ticks = tuple(
        _tick_from(
            score,
            tick,
            kind,
            flag,
            center,
            height,
        )
        for (tick, kind, _judged, center, height), flag in zip(
            raw_secondary,
            secondary_flags,
            strict=True,
        )
    )
    flag_24 = int(air_holds[-1].shown) if air_holds else 0
    chr_direction = _EFFECTS.index(note.ex_effect) if note.ex_effect in _EFFECTS else 8
    air_direction = (
        _AIR_DIRECTION_NUMBER[plain_air.direction] if plain_air is not None else 0
    )
    return PlayRecord(
        index=index,
        class_name=class_name or "SLA",
        type_code=type_code,
        secondary_type=secondary_type,
        start_tick=note.start_tick,
        end_tick=body_end_tick,
        air_end_tick=note.end_tick,
        start_time_ms=start_ms,
        end_time_ms=end_ms,
        air_end_time_ms=air_end_ms,
        start_frames=f32(start_ms * _FRAMES_PER_MS),
        end_frames=f32(end_ms * _FRAMES_PER_MS),
        air_end_frames=f32(air_end_ms * _FRAMES_PER_MS),
        lane=note.lane,
        width_index=max(0, note.width - 1),
        width=note.width,
        flag_24=flag_24,
        flag_8c=int(
            note.ex_effect is not None
            and note.kind in {LxchuObjectKind.HOLD, LxchuObjectKind.SLIDE}
        ),
        chr_direction=chr_direction,
        air_direction=air_direction,
        color=0,
        primary_ticks=primary_ticks,
        secondary_ticks=secondary_ticks,
        primary_joints=primary_joints,
        secondary_joints=secondary_joints,
        samples=_lxchu_samples(score, note),
        bounds=bounds,
        note=note,
    )


def _c2s_tick(item) -> PlayTick:
    frames = f32(item.position.time_ms * _FRAMES_PER_MS)
    return PlayTick(
        tick=-1,
        time_ms=item.position.time_ms,
        frames=frames,
        kind=item.kind,
        judged=item.judged,
        center=item.center,
        height=item.height,
    )


def _c2s_joint(item) -> PlayJoint:
    return PlayJoint(
        tick=-1,
        time_ms=item.position.time_ms,
        frames=f32(item.position.time_ms * _FRAMES_PER_MS),
        lane=item.lane,
        width_index=item.width_index,
        width=int(item.width),
        flag=item.flag,
        height=item.height,
    )


def _adapt_c2s_record(
    index: int,
    score: LxchuScore,
    raw_note,
    context: PlayContext,
    bounds: PlayBounds,
    mirror: bool,
) -> PlayRecord:
    primary_class, _ = _class_from_c2s(
        raw_note.type_code,
        raw_note.secondary_type,
    )
    if raw_note.type_code == 10:
        primary_class = "AirSolidNote"
    start_ms = raw_note.start.time_ms
    end_ms = raw_note.end.time_ms
    air_end_ms = raw_note.air_end.time_ms
    return PlayRecord(
        index=index,
        class_name=primary_class,
        type_code=raw_note.type_code,
        secondary_type=raw_note.secondary_type,
        start_tick=-1,
        end_tick=-1,
        air_end_tick=-1,
        start_time_ms=start_ms,
        end_time_ms=end_ms,
        air_end_time_ms=air_end_ms,
        start_frames=f32(start_ms * _FRAMES_PER_MS),
        end_frames=f32(end_ms * _FRAMES_PER_MS),
        air_end_frames=f32(air_end_ms * _FRAMES_PER_MS),
        lane=raw_note.lane,
        width_index=raw_note.width_index,
        width=int(raw_note.width),
        flag_24=raw_note.flag_24,
        flag_8c=raw_note.flag_8c,
        chr_direction=raw_note.chr_direction,
        air_direction=raw_note.air_direction,
        color=raw_note.color,
        primary_ticks=tuple(_c2s_tick(item) for item in raw_note.primary_ticks),
        secondary_ticks=tuple(_c2s_tick(item) for item in raw_note.secondary_ticks),
        primary_joints=tuple(_c2s_joint(item) for item in raw_note.primary_joints),
        secondary_joints=tuple(_c2s_joint(item) for item in raw_note.secondary_joints),
        samples=tuple(
            PlaySample(
                time_ms=item.position.time_ms,
                frames=f32(item.position.time_ms * _FRAMES_PER_MS),
                lane=item.lane,
                height=item.height,
                width=item.width,
                flag=item.flag,
            )
            for item in raw_note.samples
        ),
        bounds=bounds,
        note=score.notes[index] if index < len(score.notes) else None,
    )


def _chart_steps(records: Sequence[PlayRecord]) -> int:
    end_ms = 0.0
    for record in records:
        last = record.start_time_ms
        if record.type_code in {1, 2, 9, 10, 12}:
            last = max(last, record.end_time_ms)
        if record.secondary_type in {5, 8}:
            last = max(last, record.air_end_time_ms)
        if not math.isfinite(last):
            raise ValueError("A record has no finite end")
        end_ms = max(end_ms, last)
    return math.floor((end_ms / 1000.0 + 2.0) * STEPS_PER_SECOND + 0.5)


def adapt_play_score(
    score: LxchuScore,
    config: bytes | bytearray | JudgeTimingConfig | None = None,
    *,
    difficulty: int | None = None,
    judge_timing_row: int = DEFAULT_JUDGE_TIMING_ROW,
    mirror: bool = False,
) -> PlayScore:
    """把统一谱面适配成 Player 与 score keeper 的字段集。"""
    if difficulty is None:
        difficulty = int(score.document.difficulty.value)
    context = create_play_context(config, difficulty, judge_timing_row)
    bounds = _participant_bounds(score, context)
    c2s = getattr(score, "c2s", None)
    if c2s is not None:
        records = tuple(
            _adapt_c2s_record(
                index,
                score,
                raw_note,
                context,
                bounds[index],
                mirror,
            )
            for index, raw_note in enumerate(c2s.raw_notes)
        )
    else:
        records = tuple(
            _adapt_lxchu_record(index, score, context, bounds[index])
            for index in range(len(score.notes))
        )
    return PlayScore(
        source=score,
        records=records,
        steps=_chart_steps(records),
        mirror=mirror,
        context=context,
        unsupported=unsupported_note_type_counts(records),
    )


def play_note_objects(
    play_score: PlayScore,
    spawns: Sequence[int],
) -> tuple[PlayObject, ...]:
    """按 ``lifecycle/objects.ts::noteObjects`` 构造对象 live-list。"""
    built: list[tuple[int, str, int, int]] = []
    for index, record in enumerate(play_score.records):
        spawn = int(spawns[index])
        if spawn < 0:
            continue
        if record.type_code not in {0, 1, 2, 4, 6, 9, 10, 11}:
            continue
        secondary = {
            3: "AirNote",
            5: "AirHoldNote",
            8: "AirSlideNote",
        }.get(record.secondary_type)
        if secondary is not None:
            built.append((spawn, secondary, 9, index))
        built.append((spawn, record.class_name, 8, index))
    built.sort(key=lambda item: (item[0], item[3], -item[2]))
    return tuple(
        PlayObject(
            record=record_index,
            class_name=class_name,
            slot=slot,
            spawn=spawn,
            order=order,
        )
        for order, (spawn, class_name, slot, record_index) in enumerate(built)
    )


__all__ = [
    "ACTIVE_AFTER",
    "DEFAULT_COMBO_BPM",
    "DEFAULT_JUDGE_TIMING_ROW",
    "JUDGE_TIMING_OFFSETS",
    "NOTE_WIDTHS",
    "STEPS_PER_SECOND",
    "STEP_SECONDS",
    "PlayBounds",
    "PlayContext",
    "PlayJoint",
    "PlayObject",
    "PlayRecord",
    "PlaySample",
    "PlayScore",
    "PlayTick",
    "adapt_play_score",
    "create_play_context",
    "f32",
    "lane_mask",
    "play_note_objects",
    "step_frames",
    "unsupported_note_type_counts",
]
