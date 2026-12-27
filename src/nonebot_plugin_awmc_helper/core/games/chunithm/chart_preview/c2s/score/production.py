"""C2S 类别 1/2 命令到原始内存记录的生产器。"""

from __future__ import annotations

from .common import (
    J40,
    J50,
    SAMPLES,
    UINT32_MASK,
    ScoreRun,
    f32,
    i32,
    u32,
    cstr,
    fround,
    set_u8,
    differs,
    floor_f,
    last_of,
    set_f32,
    set_i32,
    copy_pos,
    position,
    scaled10,
    note_type,
    raw_token,
    tail_lane,
    enum_index,
    note_index,
    real_width,
    signed_i32,
    tail_width,
    u32_to_f32,
    clamp_width,
    command_int,
    width_index,
    command_bits,
    unsigned_i32,
    truncate_to_i32,
    valid_secondary,
)
from .tables import LAYOUT, STORES, F, K, T
from .storage import (
    Vec,
    NoteRecord,
    blob,
    push,
    new_note,
    copy_note,
    clone_view,
    apply_stores,
)
from .position import write_position, lookup_position_time
from ..commands import CommandRecord


def _new_joint(run: ScoreRun, rec: NoteRecord) -> bytearray:
    joint = blob(int(LAYOUT["joint"]["size"]))
    run.serial = (run.serial + 1) & UINT32_MASK
    apply_stores(
        joint,
        STORES["jointConstructor"],
        {"width": u32(rec.view, 0x2C), "serial": run.serial},
    )
    return joint


def _push_joint(vector: Vec[bytearray], joint: bytearray) -> None:
    push(vector, clone_view(joint), K["jointVectorMax"])


def _push_note(run: ScoreRun, rec: NoteRecord) -> None:
    def reallocate(vector: Vec[NoteRecord]) -> None:
        vector.items = [copy_note(note) for note in vector.items]

    push(run.notes, copy_note(rec), K["noteVectorMax"], reallocate)


def sample_joints(run: ScoreRun, rec: NoteRecord, step: int) -> None:
    """沿 CRUSH 主 joint 以固定 tick 步长生成插值 sample 记录。"""
    samples = rec.vectors[SAMPLES]
    samples.items = []
    joints = rec.vectors[J40].items
    if not joints:
        return
    set_i32(rec.view, 0x6C, step)
    if step <= 0:
        return
    resolution = u32_to_f32(run.resolution)

    def tick_of(view: bytearray) -> int:
        multiplied = fround(
            fround(fround(f32(view, 4) * F["quarter"]) + f32(view, 0)) * resolution
        )
        return truncate_to_i32(fround(floor_f(multiplied) + F["half"]))

    start_tick = tick_of(rec.view)
    end_tick = tick_of(joints[-1])
    if end_tick <= start_tick:
        return
    previous_lane = fround(i32(rec.view, 0x28))
    previous_height = fround(fround(i32(rec.view, 0x9C)) * F["tenth"])
    previous_width = fround(real_width(i32(rec.view, 0x2C)))
    previous_tick = start_tick
    tick = start_tick
    joint_index = 0

    def emit(lane: float, height: float, width: float, at: int) -> None:
        sample = blob(int(LAYOUT["sample"]["size"]))
        apply_stores(sample, STORES["sampleConstructor"])
        if run.resolution == 0:
            raise ValueError("分辨率为 0")
        value = at & UINT32_MASK
        write_position(
            sample,
            0,
            value // run.resolution,
            value % run.resolution,
            run.resolution,
        )
        set_f32(sample, 0x10, lane)
        set_f32(sample, 0x14, height)
        set_f32(sample, 0x18, width)
        set_u8(sample, 0x1C, K["sampleFlag"])
        push(samples, sample, K["sampleVectorMax"])

    while tick < end_tick:
        if joint_index >= len(joints):
            raise RuntimeError("joint 采样循环无法结束")
        emitted = False
        while joint_index < len(joints):
            joint = joints[joint_index]
            joint_tick = tick_of(joint)
            if tick < joint_tick and previous_tick != joint_tick:
                ratio = fround(
                    fround(signed_i32(tick - previous_tick))
                    / fround(signed_i32(joint_tick - previous_tick))
                )
                lane = fround(
                    fround(fround(fround(i32(joint, 0x10)) - previous_lane) * ratio)
                    + previous_lane
                )
                height = fround(
                    fround(
                        fround(
                            fround(fround(i32(joint, 0x18)) * F["tenth"])
                            - previous_height
                        )
                        * ratio
                    )
                    + previous_height
                )
                width = fround(
                    fround(
                        fround(fround(real_width(i32(joint, 0x20))) - previous_width)
                        * ratio
                    )
                    + previous_width
                )
                emit(lane, height, width, tick)
                tick = signed_i32(tick + step)
                emitted = True
                break
            previous_lane = fround(i32(joint, 0x10))
            previous_tick = joint_tick
            previous_height = fround(fround(i32(joint, 0x18)) * F["tenth"])
            previous_width = fround(real_width(i32(joint, 0x20)))
            joint_index += 1
        if not emitted and joint_index >= len(joints):
            raise RuntimeError("joint 采样循环无法结束")
    if tick != end_tick:
        return
    last = joints[-1]
    emit(
        fround(i32(last, 0x10)),
        fround(fround(i32(last, 0x18)) * F["tenth"]),
        fround(real_width(i32(last, 0x20))),
        end_tick,
    )


def retime_samples(run: ScoreRun, rec: NoteRecord) -> None:
    for sample in rec.vectors[SAMPLES].items:
        set_f32(sample, 8, lookup_position_time(sample, 0, run.bpm))


def _enum_air_direction(record: CommandRecord, mirror: bool) -> int:
    index = note_index(cstr(raw_token(record, 0)))
    row = index - K["airDirectionFirst"] + 1 if 12 <= index <= 16 else 0
    return int(T["airDirection"][row][1 if mirror else 0])


def produce_note(
    run: ScoreRun,
    record: CommandRecord,
    sequence: int,
) -> bool:
    """执行一条类别 2 音符命令。"""
    int_value = lambda index: command_int(record, index)  # noqa: E731
    type_code = note_type(raw_token(record, 0))
    if unsigned_i32(type_code) > K["maxType"]:
        return False
    rec = new_note()
    view = rec.view
    set_i32(view, 0x10, type_code)
    position(run, view, 0, int_value(1), int_value(2))
    copy_pos(view, 0x30, view, 0)
    set_i32(view, 0x28, int_value(3))
    width_value = clamp_width(int_value(4))
    set_i32(view, 0x2C, width_index(width_value))
    if run.mirror:
        set_i32(
            view,
            0x28,
            signed_i32(K["mirrorBase"] - width_value - i32(view, 0x28)),
        )
    set_i32(view, 0x78, sequence)
    lane = i32(view, 0x28)
    width = i32(view, 0x2C)
    identifier = record.id

    def two() -> None:
        set_i32(view, 0x7C, run.counter)
        set_i32(view, 0x80, signed_i32(run.counter + 1))
        run.counter = signed_i32(run.counter + 2)

    def mirror_joint(joint: bytearray) -> None:
        if run.mirror:
            set_i32(
                joint,
                0x10,
                signed_i32(
                    K["mirrorBase"] - i32(joint, 0x10) - real_width(i32(joint, 0x20))
                ),
            )

    if type_code in {0, 4, 6, 11}:
        set_i32(view, 0x7C, run.counter)
        run.counter = signed_i32(run.counter + 1)
        if type_code == 4:
            set_i32(view, 0x88, enum_index("chrDirection", raw_token(record, 5)))
        _push_note(run, rec)
        return True
    if type_code == 1:
        two()
        if identifier == K["idHld"]:
            set_u8(view, 0x8C, 0)
        elif identifier == K["idHxd"]:
            set_u8(view, 0x8C, 1)
            set_i32(view, 0x88, enum_index("chrDirection", raw_token(record, 6)))
        position(
            run,
            view,
            0x30,
            int_value(1),
            signed_i32(int_value(2) + int_value(5)),
        )
        _push_note(run, rec)
        return True
    if type_code == 12:
        two()
        set_i32(view, 0x70, int_value(6))
        position(
            run,
            view,
            0x30,
            int_value(1),
            signed_i32(int_value(2) + int_value(5)),
        )
        _push_note(run, rec)
        return True
    if type_code == 2:
        two()
        position(
            run,
            view,
            0x30,
            int_value(1),
            signed_i32(int_value(2) + int_value(5)),
        )
        joint = _new_joint(run, rec)
        set_i32(joint, 0x10, int_value(6))
        if len(record.tokens) > K["slideWidthColumn"]:
            set_i32(joint, 0x20, width_index(clamp_width(int_value(7))))
        mirror_joint(joint)
        copy_pos(joint, 0, view, 0x30)
        if identifier == K["idSld"]:
            set_u8(view, 0x8C, 0)
            set_u8(joint, 0x14, 1)
        elif identifier == K["idSxd"]:
            set_u8(view, 0x8C, 1)
            set_i32(view, 0x88, enum_index("chrDirection", raw_token(record, 9)))
            set_u8(joint, 0x14, 1)
        elif identifier == K["idSlc"]:
            set_u8(view, 0x8C, 0)
            set_u8(joint, 0x14, 0)
        elif identifier == K["idSxc"]:
            set_u8(view, 0x8C, 1)
            set_i32(view, 0x88, enum_index("chrDirection", raw_token(record, 9)))
            set_u8(joint, 0x14, 0)
        group = enum_index("slideGroup", raw_token(record, 8))
        for note in run.notes.items:
            joints = note.vectors[J40]
            if (
                i32(note.view, 0x10) != 2
                or not joints.items
                or i32(note.view, 0x98) != group
            ):
                continue
            last = last_of(joints)
            if (
                i32(last, 0x10) != lane
                or i32(last, 0x20) != width
                or differs(last, 0, view, 0)
            ):
                continue
            _push_joint(joints, joint)
            copy_pos(note.view, 0x30, view, 0x30)
            return True
        _push_joint(rec.vectors[J40], joint)
        set_i32(view, 0x98, group)
        _push_note(run, rec)
        return True
    if type_code == 9:
        two()
        position(
            run,
            view,
            0x30,
            int_value(1),
            signed_i32(int_value(2) + int_value(7)),
        )
        start_height = scaled10(record, 6)
        joint = _new_joint(run, rec)
        set_i32(joint, 0x10, int_value(8))
        set_i32(joint, 0x20, width_index(clamp_width(int_value(9))))
        set_i32(joint, 0x18, scaled10(record, 10))
        set_i32(view, 0x94, enum_index("color", raw_token(record, 11)))
        mirror_joint(joint)
        copy_pos(joint, 0, view, 0x30)
        set_u8(joint, 0x14, 0)
        step = int_value(5)
        for note in run.notes.items:
            joints = note.vectors[J40]
            if (
                i32(note.view, 0x10) != 9
                or not joints.items
                or i32(note.view, 0x6C) != step
                or i32(note.view, 0x94) != i32(view, 0x94)
            ):
                continue
            last = last_of(joints)
            if (
                i32(last, 0x10) != lane
                or i32(last, 0x20) != width
                or differs(last, 0, view, 0)
                or i32(last, 0x18) != start_height
            ):
                continue
            _push_joint(joints, joint)
            sample_joints(run, note, step)
            retime_samples(run, note)
            copy_pos(note.view, 0x30, view, 0x30)
            return True
        _push_joint(rec.vectors[J40], joint)
        set_i32(view, 0x9C, start_height)
        sample_joints(run, rec, step)
        retime_samples(run, rec)
        _push_note(run, rec)
        return True
    if type_code == 10:
        two()
        position(
            run,
            view,
            0x30,
            int_value(1),
            signed_i32(int_value(2) + int_value(7)),
        )
        height_a = scaled10(record, 5)
        height_b = scaled10(record, 6)
        joint = _new_joint(run, rec)
        set_i32(joint, 0x10, int_value(8))
        set_i32(joint, 0x20, width_index(clamp_width(int_value(9))))
        set_i32(joint, 0x18, scaled10(record, 10))
        set_i32(joint, 0x1C, scaled10(record, 11))
        color = enum_index("color", raw_token(record, 12))
        set_i32(view, 0x94, color)
        mirror_joint(joint)
        copy_pos(joint, 0, view, 0x30)
        set_u8(joint, 0x14, 0)
        for note in run.notes.items:
            joints = note.vectors[J40]
            if (
                i32(note.view, 0x10) != 10
                or not joints.items
                or i32(note.view, 0x94) != color
            ):
                continue
            last = last_of(joints)
            if (
                i32(last, 0x10) != lane
                or i32(last, 0x20) != width
                or differs(last, 0, view, 0)
                or i32(last, 0x18) != height_a
                or i32(last, 0x1C) != height_b
            ):
                continue
            _push_joint(joints, joint)
            note.vectors[SAMPLES].items = []
            if joints.items:
                set_i32(note.view, 0x6C, 0)
            retime_samples(run, note)
            copy_pos(note.view, 0x30, view, 0x30)
            return True
        _push_joint(rec.vectors[J40], joint)
        set_i32(view, 0x9C, height_a)
        set_i32(view, 0xA0, height_b)
        rec.vectors[SAMPLES].items = []
        if rec.vectors[J40].items:
            set_i32(view, 0x6C, 0)
        _push_note(run, rec)
        return True
    if type_code == 3:
        parent = note_type(raw_token(record, 5))
        for note in run.notes.items:
            if (
                valid_secondary(i32(note.view, 0x14))
                or tail_lane(note) != lane
                or tail_width(note) != width
                or differs(note.view, 0x30, view, 0)
                or i32(note.view, 0x10) != parent
            ):
                continue
            set_i32(note.view, 0x14, type_code)
            set_i32(note.view, 0x84, run.counter)
            set_i32(note.view, 0x94, enum_index("airColor", raw_token(record, 6)))
            set_i32(note.view, 0x90, _enum_air_direction(record, run.mirror))
            run.counter = signed_i32(run.counter + 1)
            return True
        run.diagnostics.append({"sequence": sequence, "kind": "air-parent-missing"})
        return False
    if type_code == 5:
        parent = note_type(raw_token(record, 5))
        flag = 1 if identifier == K["idAhd"] else 0
        end = blob(12)
        position(
            run,
            end,
            0,
            int_value(1),
            signed_i32(int_value(2) + int_value(6)),
        )
        for note in run.notes.items:
            tail = tail_lane(note)
            if tail != lane or tail_width(note) != width:
                continue
            if i32(note.view, 0x14) == 5 and parent == 5:
                if differs(note.view, 0x18, view, 0):
                    continue
                if note.view[0x24] != 0:
                    joint = _new_joint(run, rec)
                    copy_pos(joint, 0, note.view, 0x18)
                    set_i32(joint, 0x10, tail)
                    _push_joint(note.vectors[J50], joint)
                copy_pos(note.view, 0x18, end, 0)
                set_u8(note.view, 0x24, flag)
                return True
            if (
                i32(note.view, 0x10) != parent
                or differs(note.view, 0x30, view, 0)
                or valid_secondary(i32(note.view, 0x14))
            ):
                continue
            set_i32(note.view, 0x94, enum_index("airColor", raw_token(record, 7)))
            set_i32(note.view, 0x14, type_code)
            copy_pos(note.view, 0x18, end, 0)
            set_u8(note.view, 0x24, flag)
            if i32(note.view, 0x84) < 0:
                set_i32(note.view, 0x84, run.counter)
                run.counter = signed_i32(run.counter + 1)
            return True
        run.diagnostics.append(
            {"sequence": sequence, "kind": "air-hold-parent-missing"}
        )
        return False
    if type_code == 8:
        start_height = scaled10(record, 6)
        joint = _new_joint(run, rec)
        position(
            run,
            joint,
            0,
            int_value(1),
            signed_i32(int_value(2) + int_value(7)),
        )
        set_i32(joint, 0x10, int_value(8))
        set_i32(joint, 0x20, width_index(int_value(9)))
        set_i32(joint, 0x18, scaled10(record, 10))
        set_u8(joint, 0x14, 1 if identifier == K["idAsd"] else 0)
        mirror_joint(joint)
        index = note_index(cstr(raw_token(record, 5)))
        if index in {K["chainAsd"], K["chainAsc"]}:
            chain_flag = 1 if index == K["chainAsd"] else 0
            for note in run.notes.items:
                joints = note.vectors[J50]
                if i32(note.view, 0x14) != 8 or not joints.items:
                    continue
                last = last_of(joints)
                if (
                    differs(last, 0, view, 0)
                    or i32(last, 0x10) != lane
                    or i32(last, 0x20) != width
                    or i32(last, 0x18) != start_height
                    or last[0x14] != chain_flag
                ):
                    continue
                _push_joint(joints, joint)
                copy_pos(note.view, 0x18, joint, 0)
                return True
        else:
            parent = note_type(raw_token(record, 5))
            for note in run.notes.items:
                if (
                    i32(note.view, 0x10) != parent
                    or differs(note.view, 0x30, view, 0)
                    or tail_lane(note) != lane
                    or tail_width(note) != width
                    or i32(note.view, 0x14) != -1
                ):
                    continue
                set_i32(note.view, 0x14, type_code)
                set_i32(note.view, 0x9C, start_height)
                set_i32(note.view, 0x94, enum_index("airColor", raw_token(record, 11)))
                _push_joint(note.vectors[J50], joint)
                copy_pos(note.view, 0x18, joint, 0)
                if i32(note.view, 0x84) < 0:
                    set_i32(note.view, 0x84, run.counter)
                    run.counter = signed_i32(run.counter + 1)
                return True
        run.diagnostics.append(
            {"sequence": sequence, "kind": "air-slide-parent-missing"}
        )
        return False
    return False


def produce_timeline(
    run: ScoreRun,
    record: CommandRecord,
    sequence: int,
) -> bool:
    """执行一条类别 1 时间轴命令。"""
    int_value = lambda index: command_int(record, index)  # noqa: E731
    float_value = lambda index: command_bits(record, index)  # noqa: E731

    def start(element: bytearray) -> None:
        position(run, element, 0, int_value(1), int_value(2))

    def end_at(element: bytearray) -> None:
        position(
            run,
            element,
            0x14,
            int_value(1),
            signed_i32(int_value(2) + int_value(3)),
        )

    if record.id == K["idMet"]:
        element = blob(int(LAYOUT["met"]["size"]))
        apply_stores(element, STORES["metConstructor"])
        start(element)
        set_i32(element, 0x10, int_value(3))
        set_i32(element, 0x14, int_value(4))
        set_i32(element, 0x0C, sequence)
        push(run.timeline.met, element, K["metVectorMax"])
        return True
    if record.id in {K["idStp"], K["idSfl"], K["idSlp"], K["idDcm"]}:
        element = blob(int(LAYOUT["timelineEvent"]["size"]))
        apply_stores(
            element,
            STORES["dcmConstructor"]
            if record.id == K["idDcm"]
            else STORES["eventConstructor"],
        )
        start(element)
        if record.id == K["idStp"]:
            set_i32(element, 0x10, 0)
        else:
            set_f32(element, 0x10, float_value(4))
        end_at(element)
        set_i32(element, 0x0C, sequence)
        if record.id == K["idDcm"]:
            push(run.timeline.dcm, element, K["eventVectorMax"])
            return True
        key = int_value(5) if record.id == K["idSlp"] else 0
        vector = run.timeline.map.get(key)
        if vector is None:
            vector = Vec(items=[element], cap=1)
            run.timeline.map[key] = vector
        else:
            push(vector, element, K["mapVectorMax"])
        return True
    if record.id == K["idClk"]:
        element = blob(int(LAYOUT["clk"]["size"]))
        apply_stores(element, STORES["clkConstructor"])
        start(element)
        set_i32(element, 0x0C, sequence)
        push(run.timeline.clk, element, K["clkVectorMax"])
        return True
    return False


__all__ = [
    "produce_note",
    "produce_timeline",
    "retime_samples",
    "sample_joints",
]
