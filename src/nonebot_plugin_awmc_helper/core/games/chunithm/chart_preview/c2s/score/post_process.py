"""C2S 12 阶段后处理，逐项对应上游 ``score/postProcess.ts``。"""

from __future__ import annotations

import math

from .common import (
    J40,
    J50,
    T148,
    T158,
    SAMPLES,
    INT32_MIN,
    UINT32_MASK,
    ScoreRun,
    f32,
    i32,
    u32,
    beat,
    fround,
    set_u8,
    floor_f,
    last_of,
    set_f32,
    set_i32,
    copy_pos,
    real_width,
    signed_i32,
    u32_to_f32,
    floor_any_f,
    width_index,
    truncate_to_i32,
)
from .tables import (
    PF,
    PK,
    STATS,
    LAYOUT,
    SORT_STRIDES,
    TICK_CONSTRUCTOR,
    F,
    T,
)
from .storage import Vec, blob, push, clone_view, apply_stores
from .lane_fit import fit_lanes
from .position import write_position, lookup_position_time
from .introsort import sort_position_records
from .production import sample_joints, retime_samples


def _sort_by_stride(stride: int, view: bytearray) -> None:
    if stride not in SORT_STRIDES:
        raise ValueError(f"没有步长为 {stride} 的排序实例")
    sort_position_records(view, stride)


def _floor_i(value: float) -> int:
    return truncate_to_i32(fround(floor_f(value) + F["half"]))


def _tick_i(value: float) -> int:
    result = _floor_i(value)
    if result == INT32_MIN:
        raise ValueError("位置换算为 tick 时溢出")
    return result


def _center(lane: int, width: int) -> float:
    return fround(fround(fround(lane)) + fround(fround(real_width(width)) * F["half"]))


def _tick_384(view: bytearray, offset: int) -> float:
    return fround(
        fround(fround(f32(view, offset + 4) * F["quarter"]) + f32(view, offset))
        * PF["tick384"]
    )


def _tick_sum(view: bytearray, offset: int) -> float:
    return fround(
        fround(f32(view, offset + 4) * PF["tick96"])
        + fround(f32(view, offset) * PF["tick384"])
    )


def _lookup(run: ScoreRun, view: bytearray, offset: int) -> float:
    return lookup_position_time(view, offset, run.bpm)


def _bpm_count(run: ScoreRun) -> int:
    return len(run.bpm) // int(LAYOUT["bpm"]["size"])


def _tutorial(run: ScoreRun) -> bool:
    return run.owner[PK["tutorialOffset"]] != 0


def _bpm_at(run: ScoreRun, time_ms: float) -> float:
    count = _bpm_count(run)
    if not count:
        raise ValueError("BPM 记录为空")
    stride = int(LAYOUT["bpm"]["size"])
    for index in range(count - 1, -1, -1):
        if not (f32(run.bpm, index * stride + 8) > time_ms):
            return f32(run.bpm, index * stride + 16)
    return f32(run.bpm, 16)


def _judge_interval(run: ScoreRun, bpm: float) -> int:
    limit = fround(f32(run.owner, PK["progJudgeBpmOffset"]) * F["beatScale"])
    interval = int(PK["judgeBase"])
    while limit > bpm:
        following = fround(bpm + bpm)
        if following == bpm:
            raise ValueError("判定间隔减半循环无法结束")
        bpm = following
        interval = signed_i32(int(interval / 2))
    return interval


def _stop_at(run: ScoreRun, time_ms: float) -> bool:
    vector = run.timeline.map.get(0)
    if vector is None:
        return False
    for event in vector.items:
        if not (f32(event, 8) < time_ms):
            return False
        if time_ms >= f32(event, 0x1C):
            continue
        if f32(event, 0x10) == 0:
            return True
    return False


def _push_tick(vector: Vec[bytearray], tick: bytearray) -> None:
    push(vector, clone_view(tick), PK["tickVectorMax"])


def _sort_vec(vector: Vec[bytearray], stride: int) -> None:
    count = len(vector.items)
    buffer = bytearray(count * stride)
    for index, item in enumerate(vector.items):
        buffer[index * stride : (index + 1) * stride] = item[:stride]
    _sort_by_stride(stride, buffer)
    vector.items = [
        bytearray(buffer[index * stride : (index + 1) * stride])
        for index in range(count)
    ]


def _is_chain_type(type_code: int) -> bool:
    return type_code == 2 or type_code in {9, 10}


def normalize_widths(run: ScoreRun) -> None:
    """阶段 0：把链对象与可见 AIR-SLIDE joint 的 width 重新归一。"""
    for note in run.notes.items:
        view = note.view
        type_code = i32(view, 0x10)
        if _is_chain_type(type_code):
            set_i32(view, 0x2C, width_index(real_width(i32(view, 0x2C))))
            joints = note.vectors[J40].items
            if joints:
                set_i32(
                    joints[-1],
                    0x20,
                    width_index(real_width(i32(joints[-1], 0x20))),
                )
            if type_code in {9, 10}:
                sample_joints(run, note, i32(view, 0x6C))
                retime_samples(run, note)
        if i32(view, 0x14) == 8:
            for joint in note.vectors[J50].items:
                if joint[0x14]:
                    set_i32(joint, 0x20, width_index(real_width(i32(joint, 0x20))))


def _hold_ticks(run: ScoreRun, note) -> None:
    view = note.view
    ticks = note.vectors[T148]
    resolution = run.resolution
    ticks.items = []
    resolution_f = u32_to_f32(resolution)
    end_tick = _tick_i(
        fround(
            fround(fround(f32(view, 0x34) * F["quarter"]) + f32(view, 0x30))
            * resolution_f
        )
    )
    start_tick = _tick_i(
        fround(
            fround(fround(f32(view, 4) * F["quarter"]) + f32(view, 0)) * resolution_f
        )
    )
    length = signed_i32(end_tick - start_tick)
    if length < 0:
        raise ValueError("Hold 长度为负，超出支持范围")
    acc = _judge_interval(run, _bpm_at(run, f32(view, 8)))
    tick = blob(int(LAYOUT["tick"]["size"]))
    set_f32(tick, 0x1C, PF["tickDepth"])
    set_f32(tick, 0x18, _center(i32(view, 0x28), i32(view, 0x2C)))
    while True:
        set_u8(tick, 0x14, 1)
        if (acc & UINT32_MASK) < (length & UINT32_MASK):
            set_i32(tick, 0x10, PK["kindHoldMid"])
            at_tick = signed_i32(_tick_i(_tick_sum(view, 0)) + acc)
            write_position(tick, 0, 0, at_tick & UINT32_MASK, resolution)
            set_f32(tick, 8, _lookup(run, tick, 0))
            if _tutorial(run) and _stop_at(run, f32(tick, 8)):
                set_u8(tick, 0x14, 0)
        else:
            copy_pos(tick, 0, view, 0x30)
            set_i32(tick, 0x10, PK["kindHoldEnd"])
        _push_tick(ticks, tick)
        if i32(tick, 0x10) == PK["kindHoldEnd"]:
            return
        acc = signed_i32(acc + _judge_interval(run, _bpm_at(run, f32(tick, 8))))


def _slide_ticks(run: ScoreRun, note) -> None:
    view = note.view
    ticks = note.vectors[T148]
    resolution = run.resolution
    ticks.items = []
    tick = blob(int(LAYOUT["tick"]["size"]))
    set_f32(tick, 0x1C, PF["tickDepth"])
    current = blob(12)
    copy_pos(current, 0, view, 0)
    joints = note.vectors[J40].items
    for index, joint in enumerate(joints):
        previous = view if index == 0 else joints[index - 1]
        previous_offset = 0
        previous_center = (
            _center(i32(view, 0x28), i32(view, 0x2C))
            if index == 0
            else _center(i32(previous, 0x10), i32(previous, 0x20))
        )
        current_center = _center(i32(joint, 0x10), i32(joint, 0x20))
        joint_tick_f = _tick_384(joint, 0)
        previous_tick_f = _tick_384(previous, previous_offset)
        segment = signed_i32(_tick_i(joint_tick_f) - _tick_i(previous_tick_f))
        interval = _judge_interval(
            run, _bpm_at(run, f32(previous, previous_offset + 8))
        )
        set_u8(tick, 0x14, 1)
        if index == 0:
            write_position(
                current,
                0,
                0,
                signed_i32(_tick_i(previous_tick_f) + interval) & UINT32_MASK,
                resolution,
            )
            set_f32(current, 8, _lookup(run, current, 0))
        elif joints[index - 1][0x14]:
            copy_pos(tick, 0, previous, 0)
            set_f32(tick, 0x18, previous_center)
            set_i32(tick, 0x10, PK["kindSlideControl"])
            _push_tick(ticks, tick)
            write_position(
                current,
                0,
                0,
                signed_i32(_tick_i(previous_tick_f) + interval) & UINT32_MASK,
                resolution,
            )
            set_f32(current, 8, _lookup(run, current, 0))
        set_i32(tick, 0x10, PK["kindSlideMid"])
        tick_f = _tick_384(current, 0)
        if _tick_i(tick_f) < _tick_i(joint_tick_f):
            previous_i = _tick_i(previous_tick_f)
            inverse = fround(F["one"] / u32_to_f32(segment))
            while True:
                copy_pos(tick, 0, current, 0)
                set_u8(tick, 0x14, 1)
                joint_i = _tick_i(joint_tick_f)
                at_i = _tick_i(tick_f)
                a = fround(fround(signed_i32(joint_i - at_i)) * previous_center)
                b = fround(fround(signed_i32(at_i - previous_i)) * current_center)
                set_f32(tick, 0x18, fround(fround(b + a) * inverse))
                if _tutorial(run) and _stop_at(run, f32(tick, 8)):
                    set_u8(tick, 0x14, 0)
                _push_tick(ticks, tick)
                interval = _judge_interval(run, _bpm_at(run, f32(current, 8)))
                write_position(
                    current,
                    0,
                    0,
                    signed_i32(_tick_i(tick_f) + interval) & UINT32_MASK,
                    resolution,
                )
                set_f32(current, 8, _lookup(run, current, 0))
                tick_f = _tick_384(current, 0)
                if not (_tick_i(tick_f) < _tick_i(joint_tick_f)):
                    break
    last = joints[-1]
    copy_pos(tick, 0, last, 0)
    set_i32(tick, 0x10, PK["kindSlideEnd"])
    set_u8(tick, 0x14, 1)
    set_f32(tick, 0x18, _center(i32(last, 0x10), i32(last, 0x20)))
    _push_tick(ticks, tick)


def _air_hold_ticks(run: ScoreRun, note) -> None:
    view = note.view
    ticks = note.vectors[T158]
    resolution = run.resolution
    ticks.items = []
    joints = note.vectors[J50].items
    segments = len(joints) + 1
    starts: list[bytearray] = []
    ends: list[bytearray] = []
    for segment in range(segments):
        starts.append(view[0x30:0x3C] if segment == 0 else joints[segment - 1][:12])
        ends.append(joints[segment][:12] if segment < len(joints) else view[0x18:0x24])
    tick = blob(int(LAYOUT["tick"]["size"]))
    primary = i32(view, 0x10) == 2 and bool(note.vectors[J40].items)
    anchor = note.vectors[J40].items[-1] if primary else None
    set_f32(
        tick,
        0x18,
        _center(i32(anchor, 0x10), i32(anchor, 0x20))
        if anchor is not None
        else _center(i32(view, 0x28), i32(view, 0x2C)),
    )
    set_f32(tick, 0x1C, fround(i32(view, 0x9C)))
    for segment in range(segments):
        start = starts[segment]
        end = ends[segment]
        start_tick_f = _tick_384(start, 0)
        length = signed_i32(_tick_i(_tick_384(end, 0)) - _tick_i(start_tick_f))
        if length < 0:
            raise ValueError("AIR Hold 分段长度为负，超出支持范围")
        acc = _judge_interval(run, _bpm_at(run, f32(start, 8)))
        if segment != 0:
            copy_pos(tick, 0, start, 0)
            set_i32(tick, 0x10, PK["kindAirControl"])
            set_u8(tick, 0x14, 0)
            _push_tick(ticks, tick)
        set_i32(tick, 0x10, PK["kindAirMid"])
        first = 1
        if (acc & UINT32_MASK) < (length & UINT32_MASK):
            base = _tick_i(start_tick_f)
            while True:
                write_position(
                    tick,
                    0,
                    0,
                    signed_i32(base + acc) & UINT32_MASK,
                    resolution,
                )
                set_f32(tick, 8, _lookup(run, tick, 0))
                set_u8(tick, 0x14, 1 if first == 0 else 0)
                _push_tick(ticks, tick)
                acc = signed_i32(acc + _judge_interval(run, _bpm_at(run, f32(tick, 8))))
                first = 0
                if not ((acc & UINT32_MASK) < (length & UINT32_MASK)):
                    break
    copy_pos(tick, 0, view, 0x18)
    set_i32(tick, 0x10, PK["kindAirEnd"])
    set_u8(tick, 0x14, 0)
    _push_tick(ticks, tick)


def _air_slide_ticks(run: ScoreRun, note) -> None:
    view = note.view
    ticks = note.vectors[T158]
    resolution = run.resolution
    ticks.items = []
    current = blob(12)
    copy_pos(current, 0, view, 0x30)
    type_code = i32(view, 0x10)
    on_joint = type_code == 2 or 8 < type_code <= 10
    anchor = note.vectors[J40].items[-1] if on_joint else None
    previous_center = (
        _center(i32(anchor, 0x10), i32(anchor, 0x20))
        if anchor is not None
        else _center(i32(view, 0x28), i32(view, 0x2C))
    )
    previous_height = fround(i32(view, 0x9C))
    tick = blob(int(LAYOUT["tick"]["size"]))
    apply_stores(tick, TICK_CONSTRUCTOR)
    first = 1
    joints = note.vectors[J50].items
    previous = view
    previous_offset = 0x30
    for index, joint in enumerate(joints):
        if index:
            previous = joints[index - 1]
            previous_offset = 0
            previous_center = _center(i32(previous, 0x10), i32(previous, 0x20))
        current_center = _center(i32(joint, 0x10), i32(joint, 0x20))
        current_height = fround(i32(joint, 0x18))
        joint_i = _tick_i(_tick_384(joint, 0))
        previous_i = _tick_i(_tick_384(previous, previous_offset))
        segment = signed_i32(joint_i - previous_i)
        interval = _judge_interval(
            run, _bpm_at(run, f32(previous, previous_offset + 8))
        )
        if index == 0:
            write_position(
                current,
                0,
                0,
                signed_i32(interval + previous_i) & UINT32_MASK,
                resolution,
            )
            set_f32(current, 8, _lookup(run, current, 0))
        elif joints[index - 1][0x14]:
            copy_pos(tick, 0, previous, 0)
            set_f32(tick, 0x18, previous_center)
            set_f32(tick, 0x1C, previous_height)
            set_i32(tick, 0x10, PK["kindAirControl"])
            set_u8(tick, 0x14, 0)
            _push_tick(ticks, tick)
            write_position(
                current,
                0,
                0,
                signed_i32(interval + previous_i) & UINT32_MASK,
                resolution,
            )
            set_f32(current, 8, _lookup(run, current, 0))
            first = 1
        deliver = first
        set_i32(tick, 0x10, PK["kindAirMid"])
        at_i = _tick_i(_tick_384(current, 0))
        if at_i < joint_i:
            inverse = fround(F["one"] / u32_to_f32(segment))
            while True:
                copy_pos(tick, 0, current, 0)
                a = fround(signed_i32(joint_i - at_i))
                b = fround(signed_i32(at_i - previous_i))
                set_u8(tick, 0x14, 1 if deliver == 0 else 0)
                set_f32(
                    tick,
                    0x18,
                    fround(
                        fround(fround(b * current_center) + fround(previous_center * a))
                        * inverse
                    ),
                )
                set_f32(
                    tick,
                    0x1C,
                    fround(
                        fround(fround(b * current_height) + fround(previous_height * a))
                        * inverse
                    ),
                )
                if _tutorial(run) and _stop_at(run, f32(tick, 8)):
                    set_u8(tick, 0x14, 0)
                _push_tick(ticks, tick)
                interval = _judge_interval(run, _bpm_at(run, f32(current, 8)))
                write_position(
                    current,
                    0,
                    0,
                    signed_i32(interval + at_i) & UINT32_MASK,
                    resolution,
                )
                set_f32(current, 8, _lookup(run, current, 0))
                deliver = 0
                at_i = _tick_i(_tick_384(current, 0))
                if not (at_i < joint_i):
                    break
            first = deliver
    last = joints[-1]
    copy_pos(tick, 0, last, 0)
    set_i32(tick, 0x10, PK["kindAirEnd"])
    set_u8(tick, 0x14, 0)
    set_f32(tick, 0x18, _center(i32(last, 0x10), i32(last, 0x20)))
    set_f32(tick, 0x1C, fround(i32(last, 0x18)))
    _push_tick(ticks, tick)


def _tick_flags(run: ScoreRun, note) -> None:
    view = note.view
    primary_ticks = note.vectors[T148].items
    secondary_ticks = note.vectors[T158].items
    if not primary_ticks and not secondary_ticks:
        return
    secondary = i32(view, 0x14)
    tutorial_enabled = _tutorial(run)

    def late(tick: bytearray, threshold: int, aer: float) -> bool:
        interval = _judge_interval(run, _bpm_at(run, f32(tick, 8)))
        x = _floor_i(_tick_sum(tick, 0))
        y = truncate_to_i32(floor_f(fround(fround(interval) * aer)))
        return signed_i32(x + y) >= threshold

    if secondary in {3, 5, 8}:
        if tutorial_enabled:
            for tick in primary_ticks:
                set_u8(tick, 0x14, 0)
        aer = f32(run.owner, PK["progJudgeAerOffset"])
        if aer >= 0 and primary_ticks:
            threshold = _floor_i(_tick_sum(primary_ticks[-1], 0))
            for tick in primary_ticks:
                if late(tick, threshold, aer):
                    set_u8(tick, 0x14, 0)
    open_air = False
    if secondary == 5:
        open_air = view[0x24] == 0
    elif secondary == 8:
        open_air = last_of(note.vectors[J50])[0x14] == 0
    aer = f32(run.owner, PK["progJudgeAerOffset"])
    if open_air and aer >= 0:
        threshold = _floor_i(_tick_sum(view, 0x18))
        for tick in secondary_ticks:
            if late(tick, threshold, aer):
                set_u8(tick, 0x14, 0)
    if tutorial_enabled:
        for tick in [*primary_ticks, *secondary_ticks]:
            if _stop_at(run, f32(tick, 8)):
                set_u8(tick, 0x14, 0)


def build_ticks(run: ScoreRun) -> None:
    """阶段 2：生成 HOLD/SLIDE/AIR 判定 tick 并清理迟到标记。"""
    for note in run.notes.items:
        type_code = i32(note.view, 0x10)
        if type_code == 1:
            _hold_ticks(run, note)
        elif type_code == 2:
            _slide_ticks(run, note)
        secondary = i32(note.view, 0x14)
        if secondary == 5:
            _air_hold_ticks(run, note)
        elif secondary == 8:
            _air_slide_ticks(run, note)
        _tick_flags(run, note)


def _sla_at(
    run: ScoreRun,
    view: bytearray,
    offset: int,
    lane: int,
    width: int,
) -> int:
    result = 0
    for note in run.notes.items:
        source = note.view
        if i32(source, 0x10) != PK["typeSla"]:
            continue
        count = i32(source, 0x70)
        source_lane = i32(source, 0x28)
        source_width = real_width(i32(source, 0x2C))
        if result >= count:
            continue
        start = beat(source, 0)
        at = fround(beat(view, offset) + F["nearEpsilon"])
        if not (at >= start):
            continue
        if at >= beat(source, 0x30):
            continue
        if lane < source_lane:
            continue
        if signed_i32(lane + width) <= signed_i32(source_lane + source_width):
            result = count
    return result


def assign_sla(run: ScoreRun) -> None:
    """阶段 3：按前一条路径来源给对象写入起止 SLA 数量。"""
    source: tuple[bytearray, int] | None = None
    source2: tuple[bytearray, int] | None = None
    lane1 = -1
    width1 = -1
    lane2 = -1
    width2 = -1
    for note in run.notes.items:
        view = note.view
        type_code = i32(view, 0x10)
        path = (
            PK["slaPathDefault"]
            if (type_code & UINT32_MASK) > PK["slaPathMaxType"]
            else T["slaPath"][type_code]
        )
        if path == 3:
            continue
        if path in {0, 1, 2}:
            lane1 = i32(view, 0x28)
            width1 = real_width(i32(view, 0x2C))
            source = (view, 0)
            if path == 1:
                lane2 = i32(view, 0x28)
                width2 = real_width(i32(view, 0x2C))
                source2 = (view, 0x30)
            if path == 2 and note.vectors[J40].items:
                joint = note.vectors[J40].items[-1]
                source2 = (joint, 0)
                lane2 = i32(joint, 0x10)
                width2 = real_width(i32(joint, 0x20))
        set_i32(
            view,
            0x70,
            _sla_at(run, source[0], source[1], lane1, width1)
            if source is not None
            else 0,
        )
        set_i32(
            view,
            0x74,
            _sla_at(run, source2[0], source2[1], lane2, width2)
            if source2 is not None
            else 0,
        )


def find_last_positions(run: ScoreRun) -> None:
    """阶段 4：统计最后音符位置和最后时间轴事件位置。"""
    owner = run.owner
    last_note = int(PK["lastNoteOffset"])
    last_event = int(PK["lastEventOffset"])
    for delta in (0, 4, 8):
        set_i32(owner, last_note + delta, 0)
        set_i32(owner, last_event + delta, 0)

    def take(destination: int, source: bytearray, source_offset: int) -> None:
        if not (
            fround(beat(owner, destination) + F["nearEpsilon"])
            >= beat(source, source_offset)
        ):
            copy_pos(owner, destination, source, source_offset)

    for note in run.notes.items:
        view = note.view
        type_code = i32(view, 0x10)
        if (type_code & UINT32_MASK) <= PK["lastPathMaxType"]:
            path = T["lastPath"][type_code]
            if path == 0:
                take(last_note, view, 0)
            elif path == 1:
                take(last_note, view, 0x30)
            elif path == 2 and note.vectors[J40].items:
                take(last_note, note.vectors[J40].items[-1], 0)
        secondary = i32(view, 0x14)
        if secondary == 5:
            take(last_note, view, 0x18)
        elif secondary == 8 and note.vectors[J50].items:
            take(last_note, note.vectors[J50].items[-1], 0)
    copy_pos(owner, last_event, owner, last_note)
    for index in range(_bpm_count(run)):
        take(
            last_event,
            run.bpm,
            index * int(LAYOUT["bpm"]["size"]),
        )
    for meter in run.timeline.met.items:
        take(last_event, meter, 0)
    for key in sorted(run.timeline.map):
        for event in run.timeline.map[key].items:
            take(last_event, event, 0)
    for event in run.timeline.dcm.items:
        take(last_event, event, 0)
    for event in run.timeline.clk.items:
        take(last_event, event, 0)


def bpm_statistics(run: ScoreRun) -> None:
    """阶段 5：排序 BPM 行并写入 first/min/max/mode 汇总。"""
    owner = run.owner
    count = _bpm_count(run)
    stride = int(LAYOUT["bpm"]["size"])
    if not count:
        return
    _sort_by_stride(stride, run.bpm)
    first = u32(run.bpm, 16)
    for offset in PK["bpmStatOffsets"]:
        set_i32(owner, offset, first)
    if count == 1:
        return
    totals: dict[int, float] = {}
    for index in range(count):
        next_time = (
            f32(owner, PK["lastEventOffset"] + 8)
            if index == count - 1
            else f32(run.bpm, (index + 1) * stride + 8)
        )
        duration = fround(next_time - f32(run.bpm, index * stride + 8))
        bpm = f32(run.bpm, index * stride + 16)
        if bpm > f32(owner, PK["bpmMaxOffset"]):
            set_f32(owner, PK["bpmMaxOffset"], bpm)
        if f32(owner, PK["bpmMinOffset"]) > bpm:
            set_f32(owner, PK["bpmMinOffset"], bpm)
        key = truncate_to_i32(
            floor_f(fround(fround(bpm * PF["bpmKeyScale"]) + F["half"]))
        )
        totals[key] = fround(totals[key] + duration) if key in totals else duration
    keys = sorted(totals)
    best = keys[0]
    for key in keys:
        if totals[key] > totals[best]:
            best = key
    set_f32(
        owner,
        PK["bpmModeOffset"],
        fround(fround(best) * PF["bpmKeyUnscale"]),
    )


def _imul(value: int, factor: int) -> int:
    return signed_i32((value & UINT32_MASK) * (factor & UINT32_MASK))


def build_lines(run: ScoreRun) -> None:
    """阶段 6：构造四套小节/节拍/子线记录。"""
    owner = run.owner
    maximum = PK["lineVectorMax"]
    resolution = run.resolution
    if resolution == 0:
        resolution = PK["judgeBase"]
    resolution_f = u32_to_f32(resolution)

    def tick_of(view: bytearray, offset: int) -> int:
        return _floor_i(
            fround(
                fround(fround(f32(view, offset + 4) * F["quarter"]) + f32(view, offset))
                * resolution_f
            )
        )

    def at(at_tick: int, element: bytearray) -> None:
        value = at_tick & UINT32_MASK
        write_position(
            element,
            0,
            value // resolution,
            value % resolution,
            resolution,
        )
        set_f32(element, 8, _lookup(run, element, 0))

    for line_vector in run.lines:
        line_vector.items = []
    meters = run.timeline.met
    _sort_vec(meters, int(LAYOUT["met"]["size"]))
    if len(meters.items) >= 2:
        index = 0
        while index + 1 < len(meters.items):
            left = beat(meters.items[index], 0)
            right = beat(meters.items[index + 1], 0)
            if not (
                fround(left + F["nearEpsilon"]) >= right
                and fround(right + F["nearEpsilon"]) >= left
            ):
                index += 1
                continue
            del meters.items[index]
    local = [clone_view(item) for item in meters.items]
    if not local or tick_of(local[0], 0) != 0:
        element = blob(int(LAYOUT["met"]["size"]))
        set_i32(element, 0x10, i32(owner, PK["metDefOffsets"][0]))
        set_i32(element, 0x14, i32(owner, PK["metDefOffsets"][1]))
        local.insert(0, element)
    last_tick = _floor_i(
        fround(
            fround(
                fround(f32(owner, PK["lastEventOffset"] + 4) * F["quarter"])
                + f32(owner, PK["lastEventOffset"])
            )
            * resolution_f
        )
    )
    count = (math.floor((last_tick & UINT32_MASK) / resolution) + 2) & UINT32_MASK
    index = 0
    while (index & UINT32_MASK) < count:
        element = blob(int(LAYOUT["line"]["size"]))
        write_position(element, 0, index & UINT32_MASK, 0, resolution)
        set_f32(element, 8, _lookup(run, element, 0))
        set_i32(element, 0x10, index)
        push(run.lines[0], element, maximum)
        index += 1
    quarter = signed_i32(int(signed_i32(resolution) / 4))
    counter = 0
    bars = run.lines[0].items
    for index, bar in enumerate(bars):
        next_tick = tick_of(bars[index + 1], 0) if index + 1 < len(bars) else last_tick
        element = blob(int(LAYOUT["line"]["size"]))
        copy_pos(element, 0, bar, 0)
        set_i32(element, 0x10, counter)
        push(run.lines[1], element, maximum)
        counter = signed_i32(counter + 1)
        sub_index = 1
        at_tick = signed_i32(tick_of(bar, 0) + quarter)
        while at_tick < next_tick:
            detail = blob(int(LAYOUT["line"]["size"]))
            set_i32(detail, 0x14, sub_index)
            set_i32(detail, 0x10, counter)
            at(at_tick, detail)
            push(run.lines[1], detail, maximum)
            sub_index += 1
            counter = signed_i32(counter + 1)
            at_tick = signed_i32(at_tick + quarter)
    measures: list[tuple[bytearray, bytearray]] = []
    measure_counter = 0
    if local:
        end_tick = signed_i32(
            _imul(
                signed_i32(math.floor((last_tick & UINT32_MASK) / resolution) + 1),
                signed_i32(resolution),
            )
            + 1
        )
        for index, meter in enumerate(local):
            next_tick = (
                tick_of(local[index + 1], 0) if index + 1 < len(local) else end_tick
            )
            line = blob(int(LAYOUT["line"]["size"]))
            copy_pos(line, 0, meter, 0)
            set_i32(line, 0x10, measure_counter)
            measures.append((line, meter))
            measure_counter = signed_i32(measure_counter + 1)
            lower = u32(meter, 0x10)
            upper = u32(meter, 0x14)
            if upper == 0 or lower == 0:
                break
            step = (
                math.floor((_imul(upper, resolution) & UINT32_MASK) / lower)
                & UINT32_MASK
            )
            at_tick = signed_i32(tick_of(meter, 0) + step)
            while at_tick < next_tick:
                detail = blob(int(LAYOUT["line"]["size"]))
                set_i32(detail, 0x10, measure_counter)
                at(at_tick, detail)
                measures.append((detail, meter))
                measure_counter = signed_i32(measure_counter + 1)
                at_tick = signed_i32(at_tick + step)
    for line, _ in measures:
        push(run.lines[2], clone_view(line), maximum)
    metric_counter = 0
    for index, (measure_line, meter) in enumerate(measures):
        next_tick = (
            tick_of(measures[index + 1][0], 0)
            if index + 1 < len(measures)
            else last_tick
        )
        element = blob(int(LAYOUT["line"]["size"]))
        copy_pos(element, 0, measure_line, 0)
        set_i32(element, 0x10, metric_counter)
        push(run.lines[3], element, maximum)
        metric_counter = signed_i32(metric_counter + 1)
        lower = u32(meter, 0x10)
        upper = u32(meter, 0x14)
        if upper == 0 or lower == 0:
            break
        step = math.floor((resolution & UINT32_MASK) / lower) & UINT32_MASK
        sub_index = 1
        at_tick = signed_i32(tick_of(measure_line, 0) + step)
        while at_tick < next_tick:
            detail = blob(int(LAYOUT["line"]["size"]))
            set_i32(detail, 0x14, sub_index)
            set_i32(detail, 0x10, metric_counter)
            at(at_tick, detail)
            push(run.lines[3], detail, maximum)
            metric_counter = signed_i32(metric_counter + 1)
            sub_index += 1
            at_tick = signed_i32(at_tick + step)


def sort_timeline_map(run: ScoreRun) -> None:
    """阶段 7：按排序键顺序排序每张时间轴映射向量。"""
    stride = int(LAYOUT["timelineEvent"]["size"])
    for key in sorted(run.timeline.map):
        _sort_vec(run.timeline.map[key], stride)


def sort_dcm(run: ScoreRun) -> None:
    """阶段 8：排序 DCM 向量。"""
    _sort_vec(run.timeline.dcm, int(LAYOUT["dcm"]["size"]))


def build_clock_lines(run: ScoreRun) -> None:
    """阶段 9：合并小节线前缀与 CLK 事件并排序。"""
    vector = run.clock_lines
    owner = run.owner
    vector.items = []
    if run.resolution == 0:
        raise ValueError("分辨率为 0")
    at = blob(12)
    write_position(
        at,
        0,
        0,
        u32(owner, PK["clockDefOffset"]),
        run.resolution,
    )
    threshold = beat(at, 0)
    for line in run.lines[1].items:
        if not (threshold > fround(beat(line, 0) + F["nearEpsilon"])):
            break
        element = blob(int(LAYOUT["owner108"]["size"]))
        copy_pos(element, 0, line, 0)
        push(vector, element, PK["clockVectorMax"])
    for clock in run.timeline.clk.items:
        push(vector, clone_view(clock), PK["clockVectorMax"])
    _sort_vec(vector, int(LAYOUT["owner108"]["size"]))


def retime_all(run: ScoreRun) -> None:
    """阶段 10：根据最终 BPM 行重算全部 timeMs 字段。"""
    for meter in run.timeline.met.items:
        set_f32(meter, 8, _lookup(run, meter, 0))
    for clock in run.timeline.clk.items:
        set_f32(clock, 8, _lookup(run, clock, 0))
    for line_vector in run.lines:
        for line in line_vector.items:
            set_f32(line, 8, _lookup(run, line, 0))
    for note in run.notes.items:
        view = note.view
        type_code = i32(view, 0x10)
        set_f32(view, 8, _lookup(run, view, 0))
        set_f32(view, 0x38, _lookup(run, view, 0x30))
        if type_code == 2 or type_code in {9, 10}:
            for joint in note.vectors[J40].items:
                set_f32(joint, 8, _lookup(run, joint, 0))
            if type_code == 9:
                sample_joints(run, note, i32(view, 0x6C))
                retime_samples(run, note)
        secondary = i32(view, 0x14)
        if secondary in {5, 8}:
            for joint in note.vectors[J50].items:
                set_f32(joint, 8, _lookup(run, joint, 0))
            set_f32(view, 0x20, _lookup(run, view, 0x18))


def write_statistics(run: ScoreRun) -> None:
    """阶段 11：汇总落雪预设统计槽和密度直方图。"""
    owner = run.owner
    table = STATS
    for offset in range(int(table["clear"]["begin"]), int(table["clear"]["end"]), 4):
        set_i32(owner, offset, 0)

    def increment(offset: int, by: int = 1) -> None:
        set_i32(owner, offset, signed_i32(i32(owner, offset) + by))

    positions: list[bytearray] = []

    def add_position(view: bytearray, offset: int) -> None:
        element = blob(12)
        copy_pos(element, 0, view, offset)
        positions.append(element)

    def flagged(items: list[bytearray]) -> int:
        return sum(1 for item in items if item[0x14])

    def duration(view: bytearray, left: int, right: int) -> int:
        return truncate_to_i32(floor_f(fround(f32(view, left) - f32(view, right))))

    def direction(view: bytearray) -> None:
        increment(table["directionTotal"])
        value = i32(view, 0x88)
        if (value & UINT32_MASK) <= 7:
            increment(int(table["directionBase"]) + 4 * value)

    for note in run.notes.items:
        view = note.view
        type_code = i32(view, 0x10)
        primary = (
            table["primary"].get(str(type_code))
            if (type_code & UINT32_MASK) <= 11
            else None
        )
        air = False
        if primary is not None:
            if primary["kind"] == "samples":
                samples = note.vectors[SAMPLES].items
                for offset in primary["count"]:
                    increment(offset, len(samples))
                for sample in samples:
                    add_position(sample, 0)
            else:
                for offset in primary["inc"]:
                    increment(offset)
                if primary["kind"] == "slide":
                    joints = note.vectors[J40].items
                    increment(primary["jointCount"], len(joints))
                    increment(primary["flaggedJointCount"], flagged(joints))
                add_position(view, 0)
                if primary["kind"] in {"hold", "slide"}:
                    value = duration(view, 0x38, 8)
                    if value > 0:
                        increment(primary["duration"], value)
                    if view[0x8C]:
                        air = True
                    else:
                        increment(table["groundLong"])
                    increment(table["judgeTotal"])
                    ticks = note.vectors[T148].items
                    increment(primary["ticks"], flagged(ticks))
                    for tick in ticks:
                        if tick[0x14]:
                            add_position(tick, 0)
                elif primary["kind"] == "chr":
                    air = True
        if air:
            direction(view)
        secondary = i32(view, 0x14)
        if secondary == 3:
            for offset in table["air"]:
                increment(offset)
            add_position(view, 0x30)
        elif secondary in {5, 8}:
            joints = note.vectors[J50].items
            ticks = note.vectors[T158].items
            count = (
                len(joints) + (1 if view[0x24] else 0)
                if secondary == 5
                else flagged(joints)
            )
            for offset in table["airLong"]["count"]:
                increment(offset, count)
            for offset in table["airLong"]["once"]:
                increment(offset)
            value = duration(view, 0x20, 0x38)
            if value > 0:
                increment(table["airLong"]["duration"], value)
            increment(table["airLong"]["judge"])
            add_position(view, 0)
            increment(table["airLong"]["judge"], flagged(ticks))
            for tick in ticks:
                if tick[0x14]:
                    add_position(tick, 0)
            increment(
                table["airLong"]["judge"],
                flagged(joints) if secondary == 8 else len(joints),
            )
            for joint in joints:
                add_position(joint, 0)
            if secondary == 5 and view[0x24]:
                increment(table["airLong"]["judge"])
                add_position(view, 0x18)
    if positions:
        buffer = bytearray(len(positions) * 12)
        for index, element in enumerate(positions):
            buffer[index * 12 : (index + 1) * 12] = element
        _sort_by_stride(12, buffer)
        first = buffer[:12]
        last = buffer[(len(positions) - 1) * 12 :]
        span = int(table["span"])
        set_i32(owner, span, truncate_to_i32(floor_f(f32(first, 8))))
        set_i32(owner, span + 4, _floor_i(_tick_sum(first, 0)))
        set_i32(owner, span + 8, truncate_to_i32(floor_f(f32(last, 8))))
        set_i32(owner, span + 12, _floor_i(_tick_sum(last, 0)))
        time_range = fround(f32(last, 8) - f32(first, 8))
        for index in range(len(positions)):
            if time_range == 0:
                scaled = math.nan
            else:
                scaled = fround(
                    fround(
                        fround(f32(buffer, index * 12 + 8) - f32(first, 8)) / time_range
                    )
                    * PF["densityBins"]
                )
            bin_index = truncate_to_i32(floor_any_f(scaled))
            if bin_index < 0:
                bin_index = 0
            if bin_index >= table["densityBins"]:
                bin_index = table["densityBins"] - 1
            increment(int(table["density"]) + 4 * bin_index)
    for total, first_offset, count in table["totals"]:
        accumulated = i32(owner, total)
        for index in range(count):
            accumulated = signed_i32(accumulated + i32(owner, first_offset + 4 * index))
        set_i32(owner, total, accumulated)


POST_PROCESS_STEPS = (
    normalize_widths,
    fit_lanes,
    build_ticks,
    assign_sla,
    find_last_positions,
    bpm_statistics,
    build_lines,
    sort_timeline_map,
    sort_dcm,
    build_clock_lines,
    retime_all,
    write_statistics,
)

POST_PROCESS_STEP_INDEX = {
    "normalizeWidths": 0,
    "fitLanes": 1,
    "buildTicks": 2,
    "assignSla": 3,
    "findLastPositions": 4,
    "bpmStatistics": 5,
    "buildLines": 6,
    "sortTimelineMap": 7,
    "sortDcm": 8,
    "buildClockLines": 9,
    "retimeAll": 10,
    "writeStatistics": 11,
}

__all__ = [
    "POST_PROCESS_STEPS",
    "POST_PROCESS_STEP_INDEX",
    "assign_sla",
    "bpm_statistics",
    "build_clock_lines",
    "build_lines",
    "build_ticks",
    "find_last_positions",
    "normalize_widths",
    "retime_all",
    "sort_dcm",
    "sort_timeline_map",
    "write_statistics",
]
