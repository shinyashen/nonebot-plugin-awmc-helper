"""中二自动播放音效的 cue 调度，复刻落雪 ``chart/sweep/cues.ts``。

调度与 PCM 解码分开：这里只生成 cue/cuestop 行，音频层再按停止时刻裁切并
应用 release。组并发上限、类别互斥和 script/player 停止必须在这里完成；
否则同一 timing 的多音符会各展开一份子 cue，线性叠加后明显比页面更响。
"""

from __future__ import annotations

import math
import struct
from typing import Literal
from dataclasses import dataclass

from .effects_schedule import chart_steps
from ...games.chunithm.chart_preview.lxchu_events import (
    LxchuAir,
    LxchuNote,
    LxchuScore,
    LxchuAirHold,
    LxchuAirSlide,
    LxchuObjectKind,
)
from ...games.chunithm.chart_preview.lxchu_lifecycle import (
    LxchuJudgment,
    LxchuLifecycle,
    JudgeTimingConfig,
    LxchuJudgeComponent,
    air_hold_element_ticks,
)

STEP_HZ = 120
SCRIPT_CHANNEL = 0xFF
PLAYER_GAIN = 1.0

SOUND_GUIDE_CHANNEL = 0x11
SOUND_TAP_CHANNEL = 0x06
SOUND_HOLD_TAIL_CHANNEL = 0x09
SOUND_SLIDE_TAIL_CHANNEL = 0x0C
SOUND_FLICK_SECOND_CHANNEL = 0x16
SOUND_AIR_ELEMENT_CHANNEL = 0x12
SOUND_EXTRA_CHANNEL = 0x18
SOUND_AIR_HEAD_CHANNEL = 0x04

CUE_STOP_PLAYER = 0
CUE_STOP_SCRIPT = 42
CUE_STOP_CATEGORY = 47
CUE_STOP_LIMIT = 54

_POOLS = ((27, 6), (33, 6))
_CATEGORY_LIMITS = {71: (0, 1), 72: (0, 1)}


@dataclass(frozen=True, slots=True)
class _CueProgram:
    group: int | None
    count: int = 1
    children: tuple[int, ...] = ()
    stop_after_ms: int | None = None
    stop_cues: tuple[int, ...] = ()


_PROGRAMS = {
    44: _CueProgram(0),
    46: _CueProgram(2),
    47: _CueProgram(3, 4),
    48: _CueProgram(4, 4),
    54: _CueProgram(6),
    57: _CueProgram(9),
    58: _CueProgram(10),
    60: _CueProgram(12, 1, (54, 57), 50, (54, 57)),
    61: _CueProgram(13),
    71: _CueProgram(None),
    72: _CueProgram(None),
    84: _CueProgram(14),
    85: _CueProgram(15, 4),
    89: _CueProgram(19),
    92: _CueProgram(None, 1, (47, 54)),
    95: _CueProgram(None, 1, (48, 54)),
    99: _CueProgram(22),
    306: _CueProgram(48),
    578: _CueProgram(55),
}


@dataclass(frozen=True, slots=True)
class CueRow:
    """一条实际启动的 cue；``step`` 是 120 Hz 绝对时间。"""

    index: int
    step: int
    cue: int
    channel: int
    gain: float = PLAYER_GAIN


@dataclass(frozen=True, slots=True)
class CueStop:
    """一条 cue 的停止事件，引用启动时分配的稳定行号。"""

    step: int
    row: int
    reason: int


@dataclass(frozen=True, slots=True)
class CueTimeline:
    """整曲 cue/cuestop；时间单位均为 120 Hz step。"""

    rows: tuple[CueRow, ...]
    stops: tuple[CueStop, ...]


@dataclass(frozen=True, slots=True)
class _Sound:
    step: int
    phase: int
    order: int
    sequence: int
    kind: Literal["start", "loop", "stop"]
    cue: int = 0
    channel: int = 0
    pool: int = 0


@dataclass(slots=True)
class _LiveCue:
    row: int
    cue: int
    program: _CueProgram
    channel: int
    stopped: bool = False
    serviced: bool = False
    wake: int = 0


@dataclass(slots=True)
class _PoolEntry:
    channel: int
    owner: int


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _step_frames(step: int) -> float:
    return _f32(step * 0.5)


def _first_step_from(from_step: int, guess: int, holds) -> int:
    """复刻 ``firstStepFrom``：``holds`` 必须在命中后保持为真。"""
    if holds(from_step):
        return from_step
    step = max(from_step + 1, guess)
    while step > from_step + 1 and holds(step - 1):
        step -= 1
    while not holds(step):
        step += 1
    return step


def _config_float(config: JudgeTimingConfig | None, offset: int) -> float:
    if config is None or offset + 4 > len(config.data):
        return 0.0
    return struct.unpack_from("<f", config.data, offset)[0]


def _head_early(
    *,
    note: LxchuNote,
    config: JudgeTimingConfig | None,
    difficulty: int,
    offset: float,
) -> float:
    """无邻居收紧时的基础头判定窗口；2862 的自动判定 oracle 同值。"""
    if note.judge_early is not None:
        return _f32(note.judge_early)
    row = (2 if note.ex_effect is not None else 0) + int(difficulty >= 2)
    return _f32(_config_float(config, 0x588 + 56 * row) + offset)


def _hold_tail_step(
    *,
    score: LxchuScore,
    lifecycle: LxchuLifecycle,
    note_index: int,
    difficulty: int,
) -> int | None:
    note = score.notes[note_index]
    settings = lifecycle.settings
    config = settings.judge_config
    offset = _f32(
        -2.0 + 0.1 * settings.judge_timing_row
        if 0 <= settings.judge_timing_row < 41
        else 0.0
    )
    note_ms = _f32(score.timeline.ms_at_tick(note.start_tick))
    note_frames = _f32(note_ms * _f32(0.06))
    tail_start = _f32(note_frames + offset)
    body_end = note.body_end_tick if note.body_end_tick is not None else note.end_tick
    tail_end = _f32(
        _f32(_f32(score.timeline.ms_at_tick(body_end)) * _f32(0.06)) + offset
    )
    lead = _config_float(config, 0x70C)
    early = _head_early(
        note=note,
        config=config,
        difficulty=difficulty,
        offset=offset,
    )
    active = lifecycle.timed[note_index].spawn_step + 2
    opened = _first_step_from(
        active,
        math.floor(2 * tail_start) - 2,
        lambda step: (
            not (early > _step_frames(step)) and tail_start <= _step_frames(step)
        ),
    )
    result = _first_step_from(
        opened,
        math.floor(2 * (tail_end + lead)) - 2,
        lambda step: _f32(_step_frames(step) - lead) >= tail_end,
    )
    return result if result < lifecycle.timed[note_index].remove_step else None


def _slide_tail_steps(
    *,
    score: LxchuScore,
    lifecycle: LxchuLifecycle,
    note_index: int,
) -> tuple[tuple[int, bool], ...]:
    note = score.notes[note_index]
    settings = lifecycle.settings
    config = settings.judge_config
    offset = _f32(
        -2.0 + 0.1 * settings.judge_timing_row
        if 0 <= settings.judge_timing_row < 41
        else 0.0
    )
    note_ms = _f32(score.timeline.ms_at_tick(note.start_tick))
    note_frames = _f32(note_ms * _f32(0.06))
    tail_start = _f32(note_frames + offset)
    gate = _f32(
        _f32(
            _f32(
                _config_float(
                    config,
                    0x730 + 20 * (16 - note.width) + 4,
                )
                + offset
            )
            + note_frames
        )
    )
    lead = _config_float(config, 0x70C)
    active = lifecycle.timed[note_index].spawn_step + 2
    opened = _first_step_from(
        active,
        math.floor(2 * tail_start) - 2,
        lambda step: (
            not (gate > _step_frames(step)) and not (_step_frames(step) < tail_start)
        ),
    )
    result: list[tuple[int, bool]] = []
    due = -float("inf")
    for index, segment in enumerate(note.segments):
        last = index == len(note.segments) - 1
        time_ms = _f32(score.timeline.ms_at_tick(segment.end_tick))
        time_frames = _f32(_f32(time_ms * _f32(0.06)) + offset)
        due = max(due, time_frames)
        if not last and not segment.shown:
            continue
        step = _first_step_from(
            opened,
            math.floor(2 * (due + lead)) - 2,
            lambda candidate: not (due > _f32(_step_frames(candidate) - lead)),
        )
        if step < lifecycle.timed[note_index].remove_step:
            result.append((step, last))
    return tuple(result)


def _guide_step(time_ms: float, *, offset: float, spawn: int) -> int:
    frames = _f32(_f32(time_ms) * _f32(0.06))
    return max(spawn + 1, math.ceil(2 * _f32(frames + offset)))


def _guide_bits(
    *,
    score: LxchuScore,
    lifecycle: LxchuLifecycle,
    steps: int,
) -> dict[int, int]:
    offset = _config_float(lifecycle.settings.judge_config, 0xB00)
    result: dict[int, int] = {}

    def add(note_index: int, tick: int, kind: int) -> None:
        step = _guide_step(
            _f32(score.timeline.ms_at_tick(tick)),
            offset=offset,
            spawn=lifecycle.timed[note_index].spawn_step,
        )
        if 0 <= step < steps:
            result[step] = result.get(step, 0) | (1 << kind)

    for index, note in enumerate(score.notes):
        if note.kind in {
            LxchuObjectKind.TAP,
            LxchuObjectKind.FLICK,
        }:
            add(index, note.start_tick, 1)
        elif note.kind is LxchuObjectKind.HOLD:
            add(index, note.start_tick, 1)
            add(
                index,
                note.body_end_tick if note.body_end_tick is not None else note.end_tick,
                2,
            )
        elif note.kind is LxchuObjectKind.SLIDE:
            add(index, note.start_tick, 1)
            for segment_index, segment in enumerate(note.segments):
                if segment_index == len(note.segments) - 1 or segment.shown:
                    add(index, segment.end_tick, 2)
        elif note.kind is LxchuObjectKind.CRUSH:
            if note.crush_every > 0:
                end = (
                    note.body_end_tick
                    if note.body_end_tick is not None
                    else note.end_tick
                )
                tick = note.start_tick
                while tick < end:
                    add(index, tick, 3)
                    tick += note.crush_every
                if tick == end:
                    add(index, end, 3)
        air_holds: list[LxchuAirHold] = []
        for attachment in note.attachments:
            if isinstance(attachment, LxchuAirSlide):
                for segment in attachment.segments:
                    if segment.shown:
                        add(index, segment.end_tick, 3)
            elif isinstance(attachment, LxchuAirHold):
                air_holds.append(attachment)
        for tick in air_hold_element_ticks(tuple(air_holds)):
            add(index, tick, 3)
    return result


def _object_orders(
    score: LxchuScore,
    lifecycle: LxchuLifecycle,
) -> dict[tuple[int, int], int]:
    """返回各 ground/secondary 对象在 live-list 中的 order。"""
    objects: list[tuple[int, int, int, int]] = []
    for index, note in enumerate(score.notes):
        if note.kind is LxchuObjectKind.SLA:
            continue
        spawn = lifecycle.timed[index].spawn_step
        if note.attachments:
            # 上游按 slot 降序构建：secondary(9) 先于 primary(8)。
            objects.append((spawn, index, -9, index))
        objects.append((spawn, index, -8, index))
    objects.sort()
    return {(index, -slot): order for order, (_, index, slot, _) in enumerate(objects)}


def _add_sound(
    rows: list[_Sound],
    *,
    step: int,
    order: int,
    sequence: int,
    kind: Literal["start", "loop", "stop"],
    cue: int = 0,
    channel: int = 0,
    pool: int = 0,
    phase: int = 0,
) -> None:
    rows.append(
        _Sound(
            step=step,
            phase=phase,
            order=order,
            sequence=sequence,
            kind=kind,
            cue=cue,
            channel=channel,
            pool=pool,
        )
    )


def _judgments_for(
    lifecycle: LxchuLifecycle,
    note_index: int,
    component: LxchuJudgeComponent,
) -> tuple[LxchuJudgment, ...]:
    return tuple(
        item
        for item in lifecycle.judgments
        if item.note_index == note_index and item.component is component
    )


def _object_sounds(
    score: LxchuScore,
    lifecycle: LxchuLifecycle,
    difficulty: int,
) -> list[_Sound]:
    orders = _object_orders(score, lifecycle)
    sounds: list[_Sound] = []
    for index, note in enumerate(score.notes):
        if note.kind is LxchuObjectKind.SLA:
            continue
        primary_order = orders[(index, 8)]
        secondary_order = orders.get((index, 9))
        ground = _judgments_for(lifecycle, index, LxchuJudgeComponent.NOTE)
        head = next((item for item in ground if item.phase == 0), None)
        extra = note.ex_effect is not None and note.kind in {
            LxchuObjectKind.TAP,
            LxchuObjectKind.HOLD,
            LxchuObjectKind.SLIDE,
        }
        if note.kind is LxchuObjectKind.CRUSH:
            for sequence, judgment in enumerate(ground):
                if judgment.element:
                    _add_sound(
                        sounds,
                        step=judgment.step,
                        order=primary_order,
                        sequence=sequence,
                        kind="start",
                        cue=578,
                        channel=SOUND_AIR_ELEMENT_CHANNEL,
                    )
        elif note.kind in {
            LxchuObjectKind.TAP,
            LxchuObjectKind.MINE,
            LxchuObjectKind.FLICK,
        }:
            if head is None:
                continue
            if extra and note.kind is not LxchuObjectKind.MINE:
                _add_sound(
                    sounds,
                    step=head.step,
                    order=primary_order,
                    sequence=0,
                    kind="start",
                    cue=46,
                    channel=SOUND_EXTRA_CHANNEL,
                )
            _add_sound(
                sounds,
                step=head.step,
                order=primary_order,
                sequence=1,
                kind="start",
                cue=60,
                channel=SOUND_TAP_CHANNEL,
            )
            if note.kind is LxchuObjectKind.FLICK:
                _add_sound(
                    sounds,
                    step=head.step,
                    order=primary_order,
                    sequence=2,
                    kind="start",
                    cue=99,
                    channel=SOUND_FLICK_SECOND_CHANNEL,
                )
        elif note.kind in {LxchuObjectKind.HOLD, LxchuObjectKind.SLIDE}:
            if head is None:
                continue
            if extra:
                _add_sound(
                    sounds,
                    step=head.step,
                    order=primary_order,
                    sequence=0,
                    kind="start",
                    cue=46,
                    channel=SOUND_EXTRA_CHANNEL,
                )
            _add_sound(
                sounds,
                step=head.step,
                order=primary_order,
                sequence=1,
                kind="loop",
                cue=92 if note.kind is LxchuObjectKind.HOLD else 95,
                pool=0,
            )
            removal = lifecycle.timed[index].remove_step
            _add_sound(
                sounds,
                step=removal,
                phase=1,
                order=primary_order,
                sequence=0,
                kind="stop",
            )
            if note.kind is LxchuObjectKind.HOLD:
                tail = _hold_tail_step(
                    score=score,
                    lifecycle=lifecycle,
                    note_index=index,
                    difficulty=difficulty,
                )
                if tail is not None:
                    _add_sound(
                        sounds,
                        step=tail,
                        order=primary_order,
                        sequence=2,
                        kind="start",
                        cue=71,
                        channel=SOUND_HOLD_TAIL_CHANNEL,
                    )
                    _add_sound(
                        sounds,
                        step=tail,
                        order=primary_order,
                        sequence=3,
                        kind="stop",
                    )
            else:
                tails = _slide_tail_steps(
                    score=score,
                    lifecycle=lifecycle,
                    note_index=index,
                )
                for tail_index, (tail, last) in enumerate(tails):
                    _add_sound(
                        sounds,
                        step=tail,
                        order=primary_order,
                        sequence=2 + 2 * tail_index,
                        kind="start",
                        cue=72,
                        channel=SOUND_SLIDE_TAIL_CHANNEL,
                    )
                    if last:
                        _add_sound(
                            sounds,
                            step=tail,
                            order=primary_order,
                            sequence=3 + 2 * tail_index,
                            kind="stop",
                        )
        if secondary_order is None:
            continue
        handled_air_hold = False
        for attachment in note.attachments:
            if isinstance(attachment, LxchuAir):
                air = _judgments_for(lifecycle, index, LxchuJudgeComponent.AIR)
                air_head = next((item for item in air if item.phase == 0), None)
                if air_head is not None:
                    _add_sound(
                        sounds,
                        step=air_head.step,
                        order=secondary_order,
                        sequence=0,
                        kind="start",
                        cue=(
                            58
                            if attachment.direction in {"up", "upright", "upleft"}
                            else 306
                        ),
                        channel=SOUND_AIR_HEAD_CHANNEL,
                    )
            if isinstance(
                attachment,
                (LxchuAirSlide, LxchuAirHold),
            ):
                # 多行 AIR-HOLD 是同一 secondary run 的分段；只消费一次完整链。
                if isinstance(attachment, LxchuAirHold):
                    if handled_air_hold:
                        continue
                    handled_air_hold = True
                component = (
                    LxchuJudgeComponent.AIR_SLIDE
                    if isinstance(attachment, LxchuAirSlide)
                    else LxchuJudgeComponent.AIR_HOLD
                )
                air = _judgments_for(lifecycle, index, component)
                air_head = next((item for item in air if item.phase == 0), None)
                if air_head is not None:
                    _add_sound(
                        sounds,
                        step=air_head.step,
                        order=secondary_order,
                        sequence=0,
                        kind="start",
                        cue=84,
                        channel=SOUND_AIR_HEAD_CHANNEL,
                    )
                    _add_sound(
                        sounds,
                        step=air_head.step,
                        order=secondary_order,
                        sequence=1,
                        kind="loop",
                        cue=85,
                        pool=1,
                    )
                for sequence, judgment in enumerate(air):
                    if judgment.element:
                        _add_sound(
                            sounds,
                            step=judgment.step,
                            order=secondary_order,
                            sequence=2 + sequence,
                            kind="start",
                            cue=89,
                            channel=SOUND_AIR_ELEMENT_CHANNEL,
                        )
                removal = lifecycle.timed[index].remove_step
                _add_sound(
                    sounds,
                    step=max(air_head.step if air_head is not None else 0, removal - 1),
                    order=secondary_order,
                    sequence=2 + len(air),
                    kind="stop",
                )
                _add_sound(
                    sounds,
                    step=removal,
                    phase=1,
                    order=secondary_order,
                    sequence=0,
                    kind="stop",
                )
    return sounds


def build_cue_timeline(
    score: LxchuScore,
    lifecycle: LxchuLifecycle,
    *,
    difficulty: int,
) -> CueTimeline:
    """生成与落雪 ``cueEvents`` 同序的 cue/cuestop 时间线。"""
    sounds = sorted(
        _object_sounds(score, lifecycle, difficulty),
        key=lambda item: (item.step, item.phase, item.order, item.sequence),
    )
    end_ms = max((item.end_ms for item in lifecycle.timed), default=0.0)
    steps = chart_steps(end_ms)
    guides = _guide_bits(score=score, lifecycle=lifecycle, steps=steps)

    rows: list[CueRow] = []
    stops: list[CueStop] = []
    groups: dict[int, list[_LiveCue]] = {}
    categories: dict[int, list[_LiveCue]] = {}
    by_channel: dict[int, list[_LiveCue]] = {}
    live: dict[int, list[_LiveCue]] = {}
    pools: list[list[_PoolEntry]] = [[], []]
    scripted: list[_LiveCue] = []

    def remove(target: list[_LiveCue], cue: _LiveCue) -> None:
        if cue in target:
            target.remove(cue)

    def stop(cue: _LiveCue, step: int, reason: int) -> None:
        if cue.stopped:
            return
        cue.stopped = True
        if cue.program.group is not None:
            remove(groups[cue.program.group], cue)
        limit = _CATEGORY_LIMITS.get(cue.cue)
        if limit is not None:
            remove(categories[limit[0]], cue)
        remove(live[cue.cue], cue)
        remove(by_channel[cue.channel], cue)
        stops.append(CueStop(step=step, row=cue.row, reason=reason))

    def prepare(pool: int) -> int:
        entries = pools[pool]
        first, count = _POOLS[pool]
        if len(entries) >= count:
            return entries[0].channel
        used = {entry.channel for entry in entries}
        for channel in range(first, first + count):
            if channel not in used:
                return channel
        raise RuntimeError("cue player pool 无空闲 channel")

    def start_cue(
        cue_id: int,
        channel: int,
        recorded: int,
        step: int,
    ) -> _LiveCue | None:
        program = _PROGRAMS.get(cue_id)
        if program is None:
            return None
        if program.group is not None:
            previous = groups.get(program.group, [])
            if len(previous) >= program.count:
                stop(previous[0], step, CUE_STOP_LIMIT)
        limit = _CATEGORY_LIMITS.get(cue_id)
        if limit is not None:
            category, count = limit
            previous = categories.get(category, [])
            if len(previous) >= count:
                stop(previous[0], step, CUE_STOP_CATEGORY)
        row = CueRow(
            index=len(rows),
            step=step,
            cue=cue_id,
            channel=recorded,
            gain=PLAYER_GAIN,
        )
        rows.append(row)
        entry = _LiveCue(
            row=row.index,
            cue=cue_id,
            program=program,
            channel=channel,
        )
        if program.group is not None:
            groups.setdefault(program.group, []).append(entry)
        if limit is not None:
            categories.setdefault(limit[0], []).append(entry)
        by_channel.setdefault(channel, []).append(entry)
        live.setdefault(cue_id, []).append(entry)
        if program.children:
            scripted.append(entry)
        return entry

    def apply(sound: _Sound, step: int) -> None:
        if sound.kind == "start":
            start_cue(sound.cue, sound.channel, sound.channel, step)
        elif sound.kind == "loop":
            channel = prepare(sound.pool)
            entries = pools[sound.pool]
            entries[:] = [entry for entry in entries if entry.channel != channel]
            entries.append(_PoolEntry(channel=channel, owner=sound.order))
            start_cue(sound.cue, channel, channel, step)
        else:
            for pool in pools:
                entry = next(
                    (candidate for candidate in pool if candidate.owner == sound.order),
                    None,
                )
                if entry is not None:
                    for cue in tuple(by_channel.get(entry.channel, ())):
                        stop(cue, step, CUE_STOP_PLAYER)
                    break

    def service(step: int) -> None:
        for cue in tuple(scripted):
            if cue.stopped:
                scripted.remove(cue)
            elif not cue.serviced:
                cue.serviced = True
                for child in cue.program.children:
                    start_cue(child, cue.channel, SCRIPT_CHANNEL, step)
                if cue.program.stop_after_ms is None:
                    scripted.remove(cue)
                else:
                    wake = step + 1
                    while (wake - step) * 1000 < cue.program.stop_after_ms * STEP_HZ:
                        wake += 1
                    cue.wake = wake
            elif cue.wake == step:
                for target in cue.program.stop_cues:
                    for other in tuple(live.get(target, ())):
                        stop(other, step, CUE_STOP_SCRIPT)
                scripted.remove(cue)

    cursor = 0
    for step in range(steps):
        while cursor < len(sounds) and sounds[cursor].step == step:
            apply(sounds[cursor], step)
            cursor += 1
        kinds = guides.get(step, 0)
        for kind in range(1, 4):
            if kinds & (1 << kind):
                start_cue(
                    44,
                    SOUND_GUIDE_CHANNEL,
                    SOUND_GUIDE_CHANNEL,
                    step,
                )
        service(step)
    return CueTimeline(rows=tuple(rows), stops=tuple(stops))


__all__ = [
    "CUE_STOP_CATEGORY",
    "CUE_STOP_LIMIT",
    "CUE_STOP_PLAYER",
    "CUE_STOP_SCRIPT",
    "CueRow",
    "CueStop",
    "CueTimeline",
    "build_cue_timeline",
]
