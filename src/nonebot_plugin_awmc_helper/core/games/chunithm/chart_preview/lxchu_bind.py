"""``lxchu/1`` 绑定层：EX 提升、邻音符判定窗与对象出现 step。

对应落雪 chart engine 的 ``bindScore``、``judgeWindows`` 和 ``spawnStep``。
这些结果在进入生命周期之前一次算清，渲染、音效和特效只消费同一份规范数据。
"""

from __future__ import annotations

import math
import struct
from bisect import bisect_left, bisect_right
from fractions import Fraction
from itertools import pairwise
from dataclasses import replace, dataclass
from collections.abc import Sequence

from .judge_timing import JudgeTimingConfig
from .lxchu_events import (
    LxchuNote,
    LxchuScore,
    LxchuObjectKind,
    LxchuSpeedEvent,
    LxchuScrollEvent,
    region_key_at,
)

RESOLUTION = 384
_STEPS_PER_SECOND = 120

_DERIVED_BIND_BASE = 352 * 4
_BIND_ROW_BYTES = 56
_LANE_COUNT = 16
_EARLY_LIMIT_OFFSET = 8
_EARLY_FLOOR_OFFSET = 28
_LATE_LIMIT_OFFSET = 32
_LATE_FLOOR_OFFSET = 52
_CONFIG_WINDOWS = 0x588
_CONFIG_ROW_BYTES = 56


def _f32(value: float) -> float:
    """``Math.fround`` 等价的 binary32 舍入。"""
    return struct.unpack("<f", struct.pack("<f", value))[0]


_STEP_FRAMES = _f32(0.5)
_FRAMES_PER_MS = _f32(0.06)
_MS_PER_FRAME = _f32(16.66666603088379)
_DEPTH_SCALE = _f32(1.5)
_DEPTH_ORIGIN = _f32(-65.0)
_WINDOW_MINIMUM = _f32(-550.0)
_WINDOW_MAXIMUM = _f32(550.0)
_EARLY_FRAMES = _f32(30.0)
_VIEW_OFFSET = _f32(0.0)
_ROUNDING = 2.0**-22
_DEFAULT_SPEED = _f32(6.4)
_POSITION_EPSILON = _f32(0.0052083335)
_SCALE = _f32(0.06)


def _f32_bytes(data: bytes, offset: int) -> float:
    return struct.unpack_from("<f", data, offset)[0]


def _i32_bytes(data: bytes, offset: int) -> int:
    return struct.unpack_from("<i", data, offset)[0]


def _js_max(left: float, right: float) -> float:
    return left if left > right else right


def _js_min(left: float, right: float) -> float:
    return left if left < right else right


@dataclass(frozen=True, slots=True)
class _BindRow:
    config_row: int
    enable: bool
    unify: bool
    early_limit: float
    early_floor: float
    late_floor: float
    late_limit: float


def _bind_rows(
    config: JudgeTimingConfig,
    difficulty: int,
) -> tuple[_BindRow, ...]:
    data = config.data
    hard = 1 if difficulty >= 2 else 0
    result: list[_BindRow] = []
    for row in (hard, 2 + hard, 4, 6):
        base = _DERIVED_BIND_BASE + _BIND_ROW_BYTES * row
        result.append(
            _BindRow(
                config_row=row,
                enable=_i32_bytes(data, base) == 1,
                unify=_i32_bytes(data, base + 4) == 1,
                early_limit=_f32(-_f32_bytes(data, base + _EARLY_LIMIT_OFFSET)),
                early_floor=_f32(-_f32_bytes(data, base + _EARLY_FLOOR_OFFSET)),
                late_floor=_f32_bytes(data, base + _LATE_FLOOR_OFFSET),
                late_limit=_f32_bytes(data, base + _LATE_LIMIT_OFFSET),
            )
        )
    return tuple(result)


def _judge_row_index(note: LxchuNote, difficulty: int) -> int | None:
    """返回 ``bindRowsFromConfig`` 四项中的下标；无判定窗的家族返回 None。"""
    if note.kind is LxchuObjectKind.FLICK:
        return 2
    if note.kind is LxchuObjectKind.MINE:
        return 3
    if note.kind in {
        LxchuObjectKind.TAP,
        LxchuObjectKind.HOLD,
        LxchuObjectKind.SLIDE,
    }:
        return 1 if note.ex_effect is not None else 0
    return None


def promote_ex_notes(score: LxchuScore) -> LxchuScore:
    """将完全被 EX 音符覆盖的 TAP/HOLD/SLIDE 提升为 EX 并继承方向。"""
    directions: dict[tuple[int, int], str] = {}
    for note in score.notes:
        if note.kind not in {
            LxchuObjectKind.TAP,
            LxchuObjectKind.HOLD,
            LxchuObjectKind.SLIDE,
        }:
            continue
        if note.ex_effect is None:
            continue
        for lane in range(note.lane, note.lane + note.width):
            directions.setdefault((note.start_tick, lane), note.ex_effect)
    if not directions:
        return score
    notes: list[LxchuNote] = []
    for note in score.notes:
        if note.kind not in {
            LxchuObjectKind.TAP,
            LxchuObjectKind.HOLD,
            LxchuObjectKind.SLIDE,
        }:
            notes.append(note)
            continue
        if note.kind is not LxchuObjectKind.TAP and note.ex_effect is not None:
            notes.append(note)
            continue
        lanes = range(note.lane, note.lane + note.width)
        if not lanes:
            notes.append(note)
            continue
        covered = [directions.get((note.start_tick, lane)) for lane in lanes]
        direction = covered[0] if covered else None
        if direction is None or any(value is None for value in covered):
            notes.append(note)
            continue
        notes.append(replace(note, ex_effect=direction))
    return replace(score, notes=tuple(notes))


def _exact_f32(value: Fraction) -> float:
    """把精确有理数一次舍入为 binary32。"""
    if value == 0:
        return 0.0
    negative = value < 0
    numerator = abs(value.numerator)
    denominator = value.denominator
    exponent = numerator.bit_length() - denominator.bit_length()
    if (numerator << max(0, -exponent)) < (denominator << max(0, exponent)):
        exponent -= 1
    if exponent < -126:
        # binary32 次正规数使用固定步长 2**-149，不能继续按 24 位有效数字归一化。
        shift = 149
        scaled = numerator << shift
        quotient, remainder = divmod(scaled, denominator)
        half = denominator // 2
        if remainder > half or (remainder == half and quotient & 1):
            quotient += 1
        result = math.ldexp(float(quotient), -149)
        return -result if negative else result
    # binary32 尾数 24 位；先按目标指数得到整数商，再按 round-to-nearest-even 舍入。
    shift = 23 - exponent
    if shift >= 0:
        scaled = numerator << shift
        quotient, remainder = divmod(scaled, denominator)
    else:
        scaled_denominator = denominator << -shift
        quotient, remainder = divmod(numerator, scaled_denominator)
        denominator = scaled_denominator
    half = denominator // 2
    if remainder > half or (remainder == half and quotient & 1):
        quotient += 1
    if quotient >= 1 << 24:
        quotient >>= 1
        exponent += 1
    if exponent > 127:
        return math.copysign(math.inf, value)
    result = math.ldexp(float(quotient), exponent - 23)
    return -result if negative else result


def _scaled_gap(scaled_later: float, earlier_time: float) -> float:
    """复刻 ``f32(scaledLater - extended(earlierTime * 0.06))``。"""
    product = earlier_time * _SCALE
    delta = scaled_later - product
    # 两 float32 乘积在 double 中精确；误差和为零时一次舍入即扩展精度结果。
    virtual = delta - scaled_later
    error = scaled_later - (delta - virtual) + (-product - virtual)
    if error == 0:
        return _f32(delta)
    exact = Fraction.from_float(scaled_later) - (
        Fraction.from_float(earlier_time) * Fraction.from_float(_SCALE)
    )
    return _exact_f32(exact)


def _note_position(note: LxchuNote) -> float:
    return _f32(_f32(note.start_tick / 96.0))


def _lane_window(
    config: JudgeTimingConfig,
    row: _BindRow,
    note: LxchuNote,
    offset: float,
    early: Sequence[float],
    early_flags: Sequence[bool],
    late: Sequence[float],
    late_flags: Sequence[bool],
) -> tuple[float, float]:
    """复刻 ``autoplayJudge.ts::laneChecker`` 的逐轨聚合。"""
    first = max(note.lane, 0)
    end = min(first + note.width, _LANE_COUNT)
    if first >= end:
        return 0.0, 0.0
    base = _CONFIG_WINDOWS + _CONFIG_ROW_BYTES * row.config_row
    data = config.data

    def window(at: int) -> float:
        return _f32(_f32_bytes(data, base + at) + offset)

    result_early = math.inf
    result_late = -math.inf
    for lane in range(first, end):
        lane_early = window(0)
        lane_late = window(24)
        if early_flags[lane]:
            limit = min(
                _f32(offset - early[lane]),
                window(20),
                offset,
            )
            lane_early = _js_max(limit, lane_early)
        if late_flags[lane]:
            limit = max(
                _f32(_f32(late[lane] + offset)),
                window(44),
                offset,
            )
            lane_late = _js_min(limit, lane_late)
        result_early = _js_min(result_early, lane_early)
        result_late = _js_max(result_late, lane_late)
    return result_early, result_late


def tighten_judge_windows(
    score: LxchuScore,
    config: JudgeTimingConfig | None,
    *,
    difficulty: int,
    judge_timing_offset: float,
) -> LxchuScore:
    """将同轨相邻音符的早晚窗口互相压紧，并写回头判定所需的聚合窗口。"""
    if config is None:
        return score
    rows = _bind_rows(config, difficulty)

    @dataclass(slots=True)
    class Participant:
        index: int
        note: LxchuNote
        row_index: int
        row: _BindRow
        position: float
        time_ms: float
        scaled: float
        early: list[float]
        late: list[float]
        early_flags: list[bool]
        late_flags: list[bool]

    participants: list[Participant] = []
    for index, note in enumerate(score.notes):
        row_index = _judge_row_index(note, difficulty)
        if row_index is None:
            continue
        row = rows[row_index]
        if not row.enable:
            continue
        time_ms = _f32(score.timeline.ms_at_tick(note.start_tick))
        participants.append(
            Participant(
                index=index,
                note=note,
                row_index=row_index,
                row=row,
                position=_note_position(note),
                time_ms=time_ms,
                scaled=_f32(time_ms * _SCALE),
                early=[row.early_limit] * _LANE_COUNT,
                late=[row.late_limit] * _LANE_COUNT,
                early_flags=[False] * _LANE_COUNT,
                late_flags=[False] * _LANE_COUNT,
            )
        )

    def tighten(
        participant: Participant,
        value: float,
        first: int,
        last: int,
        *,
        late_side: bool,
    ) -> None:
        lo = max(0, first)
        hi = min(_LANE_COUNT - 1, last)
        row = participant.row
        floor = row.late_floor if late_side else row.early_floor
        limit = row.late_limit if late_side else row.early_limit
        values = participant.late if late_side else participant.early
        flags = participant.late_flags if late_side else participant.early_flags
        v = _js_max(floor, value)
        for lane in range(lo, hi + 1):
            current = values[lane] if flags[lane] else limit
            if not (v > current):
                flags[lane] = True
                values[lane] = v

    def pair(left: Participant, right: Participant) -> None:
        if not (_f32(right.position + _POSITION_EPSILON) >= left.position):
            return
        if (
            _f32(left.position + _POSITION_EPSILON) >= right.position
            and _f32(right.position + _POSITION_EPSILON) >= left.position
        ):
            return
        if not (
            right.note.width + right.note.lane > left.note.lane
            and left.note.width + left.note.lane > right.note.lane
        ):
            return
        lo = max(left.note.lane, right.note.lane)
        hi = min(
            left.note.lane + left.note.width - 1,
            right.note.lane + right.note.width - 1,
        )
        if lo > hi:
            return
        gap = _scaled_gap(right.scaled, left.time_ms)
        if gap >= _f32(right.row.early_limit + left.row.late_limit):
            return
        half = _f32(gap * 0.5)
        tighten(left, half, lo, hi, late_side=True)
        tighten(right, half, lo, hi, late_side=False)

    ordered = sorted(
        participants,
        key=lambda item: (item.position, item.time_ms),
    )
    monotonic = all(
        not current.time_ms < previous.time_ms
        for previous, current in pairwise(ordered)
    )
    if not monotonic:
        for index, left in enumerate(participants):
            for right in participants[index + 1 :]:
                pair(left, right)
    else:
        earliest = _js_max(
            _js_max(rows[0].early_limit, rows[1].early_limit),
            _js_max(rows[2].early_limit, rows[3].early_limit),
        )
        start = 0
        for left in ordered:
            while (
                start < len(ordered)
                and _f32(left.position + _POSITION_EPSILON) >= ordered[start].position
            ):
                start += 1
            reach = _f32(earliest + left.row.late_limit)
            for right in ordered[start:]:
                if not (_scaled_gap(right.scaled, left.time_ms) < reach):
                    break
                pair(left, right)

    for participant in participants:
        if not participant.row.unify:
            continue
        lanes = range(
            participant.note.lane,
            participant.note.lane + participant.note.width,
        )
        any_early = False
        any_late = False
        min_early = 9999.0
        min_late = 9999.0
        for lane in lanes:
            if not 0 <= lane < _LANE_COUNT:
                continue
            if participant.early_flags[lane]:
                any_early = True
                min_early = _js_min(
                    participant.early[lane],
                    min_early,
                )
            if participant.late_flags[lane]:
                any_late = True
                min_late = _js_min(
                    participant.late[lane],
                    min_late,
                )
        if any_early:
            tighten(participant, min_early, 0, _LANE_COUNT - 1, late_side=False)
        if any_late:
            tighten(participant, min_late, 0, _LANE_COUNT - 1, late_side=True)

    notes = list(score.notes)
    for participant in participants:
        early_value, late_value = _lane_window(
            config,
            participant.row,
            participant.note,
            judge_timing_offset,
            participant.early,
            participant.early_flags,
            participant.late,
            participant.late_flags,
        )
        notes[participant.index] = replace(
            participant.note,
            judge_early=_f32(early_value),
            judge_late=_f32(late_value),
        )
    return replace(score, notes=tuple(notes))


def bind_lxchu_score(
    score: LxchuScore,
    config: JudgeTimingConfig | None,
    *,
    difficulty: int,
    judge_timing_offset: float,
) -> LxchuScore:
    """按上游 ``bindScore`` 顺序完成 EX 提升与判定窗收紧。"""
    promoted = promote_ex_notes(score)
    return tighten_judge_windows(
        promoted,
        config,
        difficulty=difficulty,
        judge_timing_offset=judge_timing_offset,
    )


@dataclass(frozen=True, slots=True)
class _RateRows:
    start: tuple[float, ...]
    end: tuple[float, ...]
    value: tuple[float, ...]
    prefix: tuple[float, ...]
    prefix_abs: tuple[float, ...]
    abs_rate: "_RangeMax"
    abs_excess: "_RangeMax"


class _RangeMax:
    """稀疏表区间最大值，对应上游 ``spawnStep.ts::RangeMax``。"""

    __slots__ = ("_levels",)

    def __init__(self, values: Sequence[float]) -> None:
        self._levels: list[tuple[float, ...]] = [tuple(values)]
        width = 1
        while width * 2 <= len(values):
            below = self._levels[-1]
            length = len(below) - width
            self._levels.append(
                tuple(
                    max(below[index], below[index + width]) for index in range(length)
                )
            )
            width *= 2

    def maximum(self, first: int, last: int) -> float:
        if first > last:
            return -math.inf
        length = last - first + 1
        level = length.bit_length() - 1
        width = 1 << level
        values = self._levels[level]
        return max(values[first], values[last - width + 1])


def _first_above(sorted_values: Sequence[float], target: float) -> int:
    return bisect_right(sorted_values, target)


def _first_at_or_above(sorted_values: Sequence[float], target: float) -> int:
    return bisect_left(sorted_values, target)


@dataclass(frozen=True, slots=True)
class _Scales:
    bounds: tuple[float, ...]
    low: _RangeMax
    high: _RangeMax


def _read_rates(events: Sequence[LxchuSpeedEvent], timeline) -> _RateRows | None:
    if not events:
        return _RateRows((), (), (), (0.0,), (0.0,), _RangeMax(()), _RangeMax(()))
    start: list[float] = []
    end: list[float] = []
    value: list[float] = []
    previous_end = -math.inf
    for event in events:
        row_start = _f32(timeline.ms_at_tick(event.start_tick))
        row_end = _f32(timeline.ms_at_tick(event.end_tick))
        if (
            not all(math.isfinite(item) for item in (row_start, row_end, event.value))
            or row_start < previous_end
            or row_end < row_start
        ):
            return None
        start.append(row_start)
        end.append(row_end)
        value.append(_f32(event.value))
        previous_end = row_end
    prefix = [0.0]
    prefix_abs = [0.0]
    abs_rate: list[float] = []
    abs_excess: list[float] = []
    for row_start, row_end, row_value in zip(start, end, value, strict=True):
        term = (row_end - row_start) * (row_value - 1.0)
        prefix.append(prefix[-1] + term)
        prefix_abs.append(prefix_abs[-1] + abs(term))
        abs_rate.append(abs(row_value))
        abs_excess.append(abs(1.0 - row_value))
    return _RateRows(
        tuple(start),
        tuple(end),
        tuple(value),
        tuple(prefix),
        tuple(prefix_abs),
        _RangeMax(abs_rate),
        _RangeMax(abs_excess),
    )


def _read_scales(events: Sequence[LxchuScrollEvent], timeline) -> _Scales | None:
    kept: list[tuple[float, float, float]] = []
    previous_start = -math.inf
    for event in events:
        row_start = _f32(timeline.ms_at_tick(event.start_tick))
        row_end = _f32(timeline.ms_at_tick(event.end_tick))
        row_value = _f32(event.value)
        if (
            not all(math.isfinite(item) for item in (row_start, row_end, row_value))
            or row_start < previous_start
        ):
            return None
        previous_start = row_start
        if row_value != 0 and row_end > row_start:
            kept.append((row_start, row_end, row_value))
    bounds = tuple(sorted({value for start, end, _ in kept for value in (start, end)}))
    values = [1.0] * (len(bounds) + 1)
    for index in range(1, len(bounds) + 1):
        at = bounds[index - 1]
        row = next(
            (candidate for candidate in kept if candidate[0] <= at < candidate[1]),
            None,
        )
        if row is not None:
            values[index] = row[2]
    return _Scales(
        bounds,
        _RangeMax([-value for value in values]),
        _RangeMax(values),
    )


def _scroll_at(
    events: Sequence[LxchuScrollEvent],
    timeline,
    milliseconds: float,
) -> float:
    query = _f32(_f32(milliseconds) + _f32(1.0))
    for event in events:
        row_start = _f32(timeline.ms_at_tick(event.start_tick))
        if row_start > query:
            break
        row_end = _f32(timeline.ms_at_tick(event.end_tick))
        if query >= row_end:
            continue
        if event.value != 0:
            return _f32(event.value)
    return 1.0


def _integral_from_events(
    events: Sequence[LxchuSpeedEvent],
    timeline,
    from_ms: float,
    to_ms: float,
) -> float:
    start_bound = _f32(from_ms)
    end_bound = _f32(to_ms)
    if start_bound > end_bound:
        return end_bound
    accumulated = end_bound
    for event in events:
        event_start = _f32(timeline.ms_at_tick(event.start_tick))
        if event_start >= end_bound:
            break
        event_end = _f32(timeline.ms_at_tick(event.end_tick))
        if start_bound >= event_end:
            continue
        overlap_start = max(event_start, start_bound)
        overlap_end = min(event_end, end_bound)
        if overlap_start > overlap_end:
            continue
        accumulated = _f32(
            _f32(_f32(overlap_end - overlap_start) * _f32(_f32(event.value) - 1.0))
            + accumulated
        )
    return accumulated


def _to_frames(milliseconds: float) -> float:
    return _f32(_f32(milliseconds) * _FRAMES_PER_MS)


def _to_ms(frames: float) -> float:
    return _f32(_f32(frames) * _MS_PER_FRAME)


@dataclass(frozen=True, slots=True)
class _Side:
    frames: float
    key: int
    time_ms: float
    rates: _RateRows | None
    bounded: bool


@dataclass(frozen=True, slots=True)
class _Estimate:
    delta: float
    error: float


def _estimate(side: _Side, step: int) -> _Estimate:
    now = _f32(step * _STEP_FRAMES)
    if side.key < 0:
        return _Estimate(
            side.frames - now,
            _ROUNDING * (abs(side.frames) + now) + 1e-6,
        )
    target = side.time_ms
    accumulated = target
    rows = 0
    magnitude = 0.0
    rates = side.rates
    from_ms = now * _MS_PER_FRAME
    if rates is not None and from_ms <= target:
        first = _first_above(rates.end, from_ms)
        last = _first_at_or_above(rates.start, target)
        if first < last:

            def partial(index: int) -> float:
                row_start = max(rates.start[index], from_ms)
                row_end = min(rates.end[index], target)
                return (
                    0.0
                    if row_start > row_end
                    else (row_end - row_start) * (rates.value[index] - 1.0)
                )

            def full(index: int) -> float:
                return (rates.end[index] - rates.start[index]) * (
                    rates.value[index] - 1.0
                )

            total = (
                rates.prefix[last] - rates.prefix[first] - full(first) + partial(first)
            )
            if last - 1 != first:
                total += partial(last - 1) - full(last - 1)
            accumulated = target + total
            rows = last - first
            magnitude = rates.prefix_abs[last] - rates.prefix_abs[first]
    frames = accumulated * _FRAMES_PER_MS
    return _Estimate(
        frames - now,
        2.0
        * _ROUNDING
        * (
            (rows + 4) * (abs(target) + magnitude + from_ms) * _FRAMES_PER_MS
            + abs(frames)
            + now
        )
        + 1e-6,
    )


def _may_reach(
    side: _Side,
    scales: _Scales,
    speed: float,
    step: int,
    count: int,
    base: _Estimate,
) -> bool:
    now = _f32(step * _STEP_FRAMES)
    rate = 1.0
    excess = 0.0
    rates = side.rates
    if side.key >= 0 and rates is not None and rates.start:
        from_ms = now * _MS_PER_FRAME
        first = _first_above(rates.end, from_ms)
        last = (
            _first_above(
                rates.start,
                (now + count * _STEP_FRAMES) * _MS_PER_FRAME,
            )
            - 1
        )
        rate = max(1.0, rates.abs_rate.maximum(first, last))
        excess = max(0.0, rates.abs_excess.maximum(first, last))
    error = (
        2.0
        * (
            base.error
            + (_estimate(side, step + count).error if count > 0 else base.error)
        )
        + 1e-4
    )
    dt_low = base.delta - count * _STEP_FRAMES * rate - error
    dt_high = base.delta + count * _STEP_FRAMES * rate + error
    scale_low = math.inf
    scale_high = -math.inf
    if dt_low <= 0:
        scale_low = 1.0
        scale_high = 1.0
    if dt_high > 0:
        query = (base.delta + now) * _MS_PER_FRAME + 1.0
        reach = (
            (count * _STEP_FRAMES * excess + error) * _MS_PER_FRAME
            + 4.0 * _ROUNDING * abs(query)
            + 1e-3
        )
        first = _first_above(scales.bounds, query - reach)
        last = _first_above(scales.bounds, query + reach)
        scale_low = min(scale_low, -scales.low.maximum(first, last))
        scale_high = max(scale_high, scales.high.maximum(first, last))
    factor = _DEPTH_SCALE * speed
    x_low = _VIEW_OFFSET + dt_low
    x_high = _VIEW_OFFSET + dt_high
    products = (
        x_low * scale_low * factor,
        x_low * scale_high * factor,
        x_high * scale_low * factor,
        x_high * scale_high * factor,
    )
    low = min(products)
    high = max(products)
    slack = 4.0 * _ROUNDING * max(abs(low), abs(high)) + 1e-3
    y_low = _DEPTH_ORIGIN - _WINDOW_MAXIMUM
    y_high = _DEPTH_ORIGIN - _WINDOW_MINIMUM
    return not (high + slack < y_low or low - slack > y_high)


@dataclass(frozen=True, slots=True)
class SpawnRecord:
    """原始 spawn oracle 所需的最小音符记录。"""

    time_ms: float
    end_ms: float | None
    head_key: int
    tail_key: int


def _spawn_side(
    score: LxchuScore,
    *,
    now_frames: float,
    requested_frames: float,
    key: int,
    speed: float,
) -> bool:
    if _EARLY_FRAMES > _f32(requested_frames - now_frames):
        return True
    now_ms = _to_ms(now_frames)
    requested_ms = _to_ms(requested_frames)
    event_rows = tuple(event for event in score.timeline.speeds if event.layer == key)
    integral = _integral_from_events(
        event_rows,
        score.timeline,
        now_ms,
        requested_ms,
    )
    delta = _f32(_to_frames(integral) - now_frames)
    scale = (
        _scroll_at(
            score.timeline.scrolls,
            score.timeline,
            _to_ms(_f32(delta + now_frames)),
        )
        if delta > 0
        else 1.0
    )
    depth = _f32(
        _DEPTH_ORIGIN
        - _f32(_f32(_f32(_DEPTH_SCALE * _f32(_VIEW_OFFSET + delta)) * speed) * scale)
    )
    return not (_WINDOW_MINIMUM > depth) and not (depth > _WINDOW_MAXIMUM)


def _spawn_exact(
    score: LxchuScore,
    side: _Side,
    step: int,
    speed: float,
) -> bool:
    return _spawn_side(
        score,
        now_frames=_f32(step * _STEP_FRAMES),
        requested_frames=side.frames,
        key=side.key,
        speed=speed,
    )


def _early_step(frames: float) -> int:
    def early(step: int) -> bool:
        return _EARLY_FRAMES > _f32(frames - _f32(step * _STEP_FRAMES))

    step = max(0, math.floor(2.0 * (frames - _EARLY_FRAMES)) - 2)
    while step > 0 and early(step - 1):
        step -= 1
    while not early(step):
        step += 1
    return step


def _first_open(
    score: LxchuScore,
    side: _Side,
    limit: int,
    scales: _Scales,
    speed: float,
) -> int:
    opened = _early_step(side.frames)
    end = min(limit, opened)
    step = 0
    while step < end:
        if not side.bounded:
            if _spawn_exact(score, side, step, speed):
                return step
            step += 1
            continue
        base = _estimate(side, step)
        if _may_reach(side, scales, speed, step, 0, base):
            if _spawn_exact(score, side, step, speed):
                return step
            step += 1
            continue
        most = end - 1 - step
        closed = 0
        count = 1
        while count <= most and not _may_reach(
            side,
            scales,
            speed,
            step,
            count,
            base,
        ):
            closed = count
            count *= 2
        opened_step = min(count, most + 1)
        while opened_step - closed > 1:
            middle = (closed + opened_step) // 2
            if _may_reach(side, scales, speed, step, middle, base):
                opened_step = middle
            else:
                closed = middle
        step += closed + 1
    return opened if opened < limit else -1


def _primary_end_tick(note: LxchuNote) -> int:
    return note.body_end_tick if note.body_end_tick is not None else note.end_tick


def _primary_long(note: LxchuNote) -> bool:
    return note.kind in {
        LxchuObjectKind.HOLD,
        LxchuObjectKind.SLIDE,
        LxchuObjectKind.CRUSH,
        LxchuObjectKind.SLA,
    }


def _tail_region(score: LxchuScore, note: LxchuNote) -> tuple[int, int, int]:
    from .lxchu_events import region_key_at

    end_tick = _primary_end_tick(note)
    lane = note.lane
    width = note.width
    if note.kind in {LxchuObjectKind.SLIDE, LxchuObjectKind.CRUSH} and note.segments:
        lane = note.segments[-1].lane
        width = note.segments[-1].width
    return (
        end_tick,
        lane,
        region_key_at(score.notes, end_tick, lane, width),
    )


def chart_spawn_step_count(score: LxchuScore) -> int:
    """对象网格步数：到最晚主/次对象结束时间再加两秒。"""
    from .lxchu_note_visibility import steps_for_score

    return steps_for_score(score)


class _SpawnEnvironment:
    """一次扫描共享的 SFL/scroll 缓存与每个主对象的窗口端点。"""

    def __init__(self, score: LxchuScore, speed: float) -> None:
        self.score = score
        self.speed = _f32(speed)
        self.scales = _read_scales(score.timeline.scrolls, score.timeline)
        bounded_scales = self.scales is not None
        event_lists: dict[int, list[LxchuSpeedEvent]] = {}
        for event in score.timeline.speeds:
            event_lists.setdefault(event.layer, []).append(event)
        events_by_key = {key: tuple(values) for key, values in event_lists.items()}
        rate_cache: dict[int, _RateRows | None] = {}

        def rates_of(key: int) -> tuple[_RateRows | None, bool]:
            if key < 0:
                return None, True
            events = events_by_key.get(key, ())
            if key not in rate_cache:
                rate_cache[key] = (
                    _read_rates(events, score.timeline) if events else None
                )
            rates = rate_cache[key]
            return rates, (not events or rates is not None) and bounded_scales

        self._rates_of = rates_of

    def side(self, time_ms: float, key: int) -> _Side:
        frames = _to_frames(time_ms)
        rates, bounded = self._rates_of(key)
        return _Side(
            frames=frames,
            key=key,
            time_ms=_f32(frames * _MS_PER_FRAME),
            rates=rates,
            bounded=bounded,
        )

    def sides(self, note: LxchuNote) -> tuple[_Side, ...]:
        if note.kind is LxchuObjectKind.SLA:
            return ()
        head_ms = _f32(self.score.timeline.ms_at_tick(note.start_tick))
        head_key = region_key_at(
            self.score.notes,
            note.start_tick,
            note.lane,
            note.width,
        )
        head = self.side(head_ms, head_key)
        if not _primary_long(note):
            return (head,)
        tail_tick, _lane, tail_key = _tail_region(self.score, note)
        tail_ms = _f32(self.score.timeline.ms_at_tick(tail_tick))
        return head, self.side(tail_ms, tail_key)

    def exact(self, side: _Side, step: int) -> bool:
        return _spawn_side(
            self.score,
            now_frames=_f32(step * _STEP_FRAMES),
            requested_frames=side.frames,
            key=side.key,
            speed=self.speed,
        )

    def first_visible(self, sides: tuple[_Side, ...], limit: int) -> int:
        if not sides:
            return -1
        scales = self.scales or _Scales((), _RangeMax(()), _RangeMax(()))
        head = _first_open(
            self.score,
            sides[0],
            limit,
            scales,
            self.speed,
        )
        if len(sides) == 1:
            return head
        tail = _first_open(
            self.score,
            sides[1],
            head if head >= 0 else limit,
            scales,
            self.speed,
        )
        return tail if tail >= 0 else head

    def next_possible(
        self,
        sides: tuple[_Side, ...],
        step: int,
        limit: int,
    ) -> int:
        """下一个可能可见的 step；跳过有界窗口外可证明为空的步段。"""
        best = limit
        scales = self.scales or _Scales((), _RangeMax(()), _RangeMax(()))
        for side in sides:
            opened_by_early = _early_step(side.frames)
            if step >= opened_by_early:
                return step
            best = min(best, opened_by_early)
            if not side.bounded:
                return step
            base = _estimate(side, step)
            if _may_reach(side, scales, self.speed, step, 0, base):
                return step
            most = limit - 1 - step
            if most <= 0:
                continue
            closed = 0
            count = 1
            while count <= most and not _may_reach(
                side,
                scales,
                self.speed,
                step,
                count,
                base,
            ):
                closed = count
                count *= 2
            opened_count = min(count, most + 1)
            while opened_count - closed > 1:
                middle = (closed + opened_count) // 2
                if _may_reach(
                    side,
                    scales,
                    self.speed,
                    step,
                    middle,
                    base,
                ):
                    opened_count = middle
                else:
                    closed = middle
            best = min(best, step + closed + 1)
        return best


def spawn_steps(
    score: LxchuScore,
    *,
    speed: float = float(_DEFAULT_SPEED),
    step_count: int | None = None,
) -> tuple[int, ...]:
    """计算每个主对象首次进入 depth 窗口的 120Hz step；永不出窗为 -1。"""
    limit = chart_spawn_step_count(score) if step_count is None else step_count
    environment = _SpawnEnvironment(score, speed)
    return tuple(
        environment.first_visible(environment.sides(note), limit)
        for note in score.notes
    )


def spawn_visible_ranges(
    score: LxchuScore,
    *,
    speed: float = float(_DEFAULT_SPEED),
    steps: int,
    from_step: int = 0,
    to_step: int | None = None,
    max_intervals: int = 4,
) -> tuple[tuple[tuple[int, int], ...], ...]:
    """逐 step 求 ``spawnPredicate``，返回每个主对象的有序可见区间。"""
    if type(steps) is not int or steps < 0:
        raise ValueError(f"invalid grid step count {steps!r}")
    total = steps + 1
    if type(from_step) is not int or from_step < 0:
        raise ValueError(f"invalid from_step {from_step!r}")
    end = total if to_step is None else to_step
    if type(end) is not int or end <= from_step or end > total:
        raise ValueError(f"invalid to_step {end!r} for a grid of {total} steps")
    if type(max_intervals) is not int or max_intervals < 1:
        raise ValueError(f"invalid max_intervals {max_intervals!r}")

    environment = _SpawnEnvironment(score, speed)
    result: list[tuple[tuple[int, int], ...]] = []
    for record, note in enumerate(score.notes):
        sides = environment.sides(note)
        if not sides:
            result.append(())
            continue
        intervals: list[tuple[int, int]] = []
        opened = -1
        earliest = min(_early_step(side.frames) for side in sides)
        step = from_step
        while step < end:
            if step >= earliest:
                if opened < 0:
                    opened = step
                if len(intervals) >= max_intervals:
                    raise ValueError(
                        f"record {record} has more than "
                        f"{max_intervals} visible intervals"
                    )
                intervals.append((opened, end))
                opened = -1
                break
            if opened < 0:
                step = environment.next_possible(sides, step, end)
            if step >= end:
                break
            visible = any(environment.exact(side, step) for side in sides)
            if visible and opened < 0:
                opened = step
            elif not visible and opened >= 0:
                if len(intervals) >= max_intervals:
                    raise ValueError(
                        f"record {record} has more than "
                        f"{max_intervals} visible intervals"
                    )
                intervals.append((opened, step))
                opened = -1
            step += 1
        if opened >= 0:
            if len(intervals) >= max_intervals:
                raise ValueError(
                    f"record {record} has more than {max_intervals} visible intervals"
                )
            intervals.append((opened, end))
        result.append(tuple(intervals))
    return tuple(result)


__all__ = [
    "SpawnRecord",
    "bind_lxchu_score",
    "chart_spawn_step_count",
    "promote_ex_notes",
    "spawn_steps",
    "spawn_visible_ranges",
    "tighten_judge_windows",
]
