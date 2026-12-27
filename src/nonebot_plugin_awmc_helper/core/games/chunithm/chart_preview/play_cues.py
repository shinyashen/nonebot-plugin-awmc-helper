"""落雪 ``chart/sweep/cues.ts`` 的实时音效与 cue 状态机。"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from collections.abc import Mapping, Sequence

from .play_chart import (
    PlayJoint,
    PlayRecord,
    PlayContext,
    f32,
    step_frames,
)

STEP_SECONDS = 1.0 / 120.0
PLAYER_GAIN = 1.0
SCRIPT_CHANNEL = 0xFF
AIR_UP_DIRECTIONS = 3
EXTRA_KINDS = 8

CUE_STOP_PLAYER = 0
CUE_STOP_SCRIPT = 42
CUE_STOP_CATEGORY = 47
CUE_STOP_LIMIT = 54

SOUND = {
    "tap": {"channel": 6, "cue": 60},
    "tapMiss": {"channel": 16, "cue": 61},
    "holdTail": {"channel": 9, "cue": 71},
    "slideTail": {"channel": 12, "cue": 72},
    "flickSecond": {"channel": 22, "cue": 99},
    "airElement": {"channel": 18, "cue": 89},
    "ladderElement": {"channel": 18, "cue": 578},
    "extra": {"channel": 24, "cue": 46},
    "airHead": {"channel": 4, "cue": 84},
    "guide": {"channel": 17, "cue": 44},
    "airUp": {"channel": 4, "cue": 58},
    "airDown": {"channel": 4, "cue": 306},
}

LOOP = {
    "hold": {"pool": 0, "cue": 92},
    "slide": {"pool": 0, "cue": 95},
    "air": {"pool": 1, "cue": 85},
}

_POOLS = ((27, 6), (33, 6))


@dataclass(frozen=True, slots=True)
class StartSound:
    cue: int
    channel: int
    kind: str = "start"


@dataclass(frozen=True, slots=True)
class LoopSound:
    pool: int
    cue: int
    kind: str = "loop"


@dataclass(frozen=True, slots=True)
class StopSound:
    kind: str = "stop"


Sound = StartSound | LoopSound | StopSound


def start_sound(target: Mapping[str, int] | StartSound) -> StartSound:
    if isinstance(target, StartSound):
        return target
    return StartSound(cue=int(target["cue"]), channel=int(target["channel"]))


@dataclass(frozen=True, slots=True)
class _CueProgram:
    group: int | None
    count: int = 1
    children: tuple[int, ...] = ()
    stop_after_ms: int | None = None
    stop_cues: tuple[int, ...] = ()


_CUES: dict[int, _CueProgram] = {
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

_CATEGORY_LIMITS = {
    71: (0, 1),
    72: (0, 1),
}


@dataclass(frozen=True, slots=True)
class CueRow:
    kind: str
    time: float
    cue: int = 0
    channel: int = 0
    gain: float = 0.0
    row: int = 0
    reason: int = 0


@dataclass(slots=True)
class _Cue:
    row: int
    cue: int
    channel: int
    program: _CueProgram
    stopped: bool = False
    serviced: bool = False
    wake: int = 0


def _sequence_milliseconds(step: int) -> int:
    """120Hz step 序列时钟读取的整毫秒；按 IEEE binary64 位模式复刻。"""
    value = (step * 1000) / 120
    bits = struct.unpack(">Q", struct.pack(">d", value))[0]
    high = bits >> 32
    fraction = ((high & 0xFFFFF) << 32) | (bits & 0xFFFFFFFF)
    exponent = (high >> 20) & 0x7FF
    units = fraction if exponent == 0 else ((1 << 52) | fraction) << (exponent - 1)
    return int(((units * 1000) >> 1074) // 1000)


class CueSimulation:
    """有状态 cue 模拟器；每次 ``begin``/``apply``/``service`` 追加到 ``rows``。"""

    def __init__(self, rows: list[CueRow]) -> None:
        self.rows = rows
        self._groups: dict[int, list[_Cue]] = {}
        self._categories: dict[int, list[_Cue]] = {}
        self._by_channel: dict[int, list[_Cue]] = {}
        self._live: dict[int, list[_Cue]] = {}
        self._pools: list[list[tuple[int, int]]] = [[], []]
        self._scripted: list[_Cue] = []
        self._starts = 0
        self._step = 0
        self._time = 0.0

    def _list(self, table: dict[int, list[_Cue]], key: int) -> list[_Cue]:
        if key not in table:
            table[key] = []
        return table[key]

    @staticmethod
    def _remove(items: list[_Cue], cue: _Cue) -> None:
        if cue in items:
            items.remove(cue)

    def _stop(self, cue: _Cue, reason: int) -> None:
        if cue.stopped:
            return
        cue.stopped = True
        if cue.program.group is not None:
            self._remove(self._groups.get(cue.program.group, []), cue)
        limit = _CATEGORY_LIMITS.get(cue.cue)
        if limit is not None:
            self._remove(self._categories.get(limit[0], []), cue)
        self._remove(self._live.get(cue.cue, []), cue)
        self._remove(self._by_channel.get(cue.channel, []), cue)
        self.rows.append(
            CueRow(
                kind="cuestop",
                time=self._time,
                row=cue.row,
                reason=reason,
            )
        )

    def _start(self, cue_id: int, channel: int, recorded: int) -> None:
        program = _CUES.get(cue_id)
        if program is None:
            raise ValueError(f"Cue {cue_id} has no program")
        if program.group is not None:
            previous = self._groups.get(program.group, [])
            if len(previous) >= program.count:
                self._stop(previous[0], CUE_STOP_LIMIT)
        limit = _CATEGORY_LIMITS.get(cue_id)
        if limit is not None:
            previous = self._categories.get(limit[0], [])
            if len(previous) >= limit[1]:
                self._stop(previous[0], CUE_STOP_CATEGORY)
        cue = _Cue(
            row=self._starts,
            cue=cue_id,
            channel=channel,
            program=program,
            wake=0,
        )
        self._starts += 1
        if program.group is not None:
            self._list(self._groups, program.group).append(cue)
        if limit is not None:
            self._list(self._categories, limit[0]).append(cue)
        self._list(self._by_channel, channel).append(cue)
        self._list(self._live, cue_id).append(cue)
        if program.children:
            self._scripted.append(cue)
        self.rows.append(
            CueRow(
                kind="cue",
                time=self._time,
                cue=cue_id,
                channel=recorded,
                gain=PLAYER_GAIN,
            )
        )

    def _prepare(self, pool: int) -> int:
        entries = self._pools[pool]
        first, count = _POOLS[pool]
        if len(entries) >= count:
            return entries[0][0]
        for channel in range(first, first + count):
            if not any(entry[0] == channel for entry in entries):
                return channel
        raise RuntimeError("A cue player pool has no channel")

    def begin(self, step: int) -> None:
        self._step = step
        self._time = step * STEP_SECONDS

    def apply(self, sound: Sound | Mapping[str, object], owner: object) -> None:
        kind = (
            sound.kind
            if isinstance(sound, (StartSound, LoopSound, StopSound))
            else sound["kind"]
        )
        if kind == "start":
            assert isinstance(sound, StartSound)
            self._start(sound.cue, sound.channel, sound.channel)
        elif kind == "loop":
            assert isinstance(sound, LoopSound)
            channel = self._prepare(sound.pool)
            self._pools[sound.pool] = [
                entry for entry in self._pools[sound.pool] if entry[0] != channel
            ]
            self._pools[sound.pool].append(
                (channel, id(owner) if not isinstance(owner, int) else owner)
            )
            owner_key = id(owner) if not isinstance(owner, int) else owner
            # 保存回字典，使 stop 能按对象身份查回通道。
            entries = [
                entry
                for entry in self._pools[sound.pool]
                if not (entry[0] == channel and entry[1] == owner_key)
            ]
            entries.append((channel, owner_key))
            self._pools[sound.pool] = entries
            self._start(sound.cue, channel, channel)
        else:
            owner_key = id(owner) if not isinstance(owner, int) else owner
            for pool in self._pools:
                entry = next(
                    (item for item in pool if item[1] == owner_key),
                    None,
                )
                if entry is not None:
                    for cue in tuple(self._by_channel.get(entry[0], ())):
                        self._stop(cue, CUE_STOP_PLAYER)

    def service(self) -> None:
        for cue in tuple(self._scripted):
            if cue.stopped:
                self._remove(self._scripted, cue)
            elif not cue.serviced:
                cue.serviced = True
                for child in cue.program.children:
                    self._start(child, cue.channel, SCRIPT_CHANNEL)
                if cue.program.stop_after_ms is not None:
                    origin = _sequence_milliseconds(self._step)
                    wake = self._step + 1
                    while (
                        _sequence_milliseconds(wake) - origin
                        < cue.program.stop_after_ms
                    ):
                        wake += 1
                    cue.wake = wake
                else:
                    self._remove(self._scripted, cue)
            elif cue.wake == self._step:
                for target in cue.program.stop_cues:
                    for other in tuple(self._live.get(target, ())):
                        self._stop(other, CUE_STOP_SCRIPT)
                self._remove(self._scripted, cue)


def cue_simulation(rows: list[CueRow]) -> CueSimulation:
    return CueSimulation(rows)


def plays_extra(record: PlayRecord) -> bool:
    extra = record.type_code > 0 and (
        (record.type_code <= 2 and record.flag_8c != 0) or record.type_code == 4
    )
    return extra and 0 <= record.chr_direction < EXTRA_KINDS


def _first_step_from(from_step: int, guess: int, holds) -> int:
    if holds(from_step):
        return from_step
    step = max(from_step + 1, guess)
    while step > from_step + 1 and holds(step - 1):
        step -= 1
    while not holds(step):
        step += 1
    return step


def _config_float(context: PlayContext, offset: int) -> float:
    return struct.unpack_from("<f", context.config, offset)[0]


def long_head_row(record: PlayRecord, difficulty: int) -> int:
    return (2 if record.flag_8c != 0 else 0) + int(difficulty >= 2)


def hold_tail_step(
    record: PlayRecord,
    context: PlayContext,
    spawn: int,
    removal: float = math.inf,
) -> int:
    offset = context.offset
    note_frames = record.start_frames
    tail_start = f32(note_frames + offset)
    tail_end = f32(record.end_frames + offset)
    lead = _config_float(context, 0x70C)
    early = record.bounds.early
    active = spawn + 2
    opened = _first_step_from(
        active,
        math.floor(2 * tail_start) - 2,
        lambda step: (
            not (early > step_frames(step)) and tail_start <= step_frames(step)
        ),
    )
    step = _first_step_from(
        opened,
        math.floor(2 * (tail_end + lead)) - 2,
        lambda candidate: f32(step_frames(candidate) - lead) >= tail_end,
    )
    return int(step if step < removal else -1)


def slide_tail_steps(
    record: PlayRecord,
    joints: Sequence[PlayJoint],
    context: PlayContext,
    spawn: int,
    removal: float = math.inf,
) -> tuple[tuple[int, bool], ...]:
    offset = context.offset
    note_frames = record.start_frames
    tail_start = f32(note_frames + offset)
    first_width = record.width
    gate = f32(
        f32(
            _config_float(
                context,
                0x730 + 20 * (16 - first_width) + 4,
            )
            + offset
        )
        + note_frames
    )
    lead = _config_float(context, 0x70C)
    active = spawn + 2
    opened = _first_step_from(
        active,
        math.floor(2 * tail_start) - 2,
        lambda step: (
            not (gate > step_frames(step)) and not (step_frames(step) < tail_start)
        ),
    )
    output: list[tuple[int, bool]] = []
    due = -math.inf
    for index, joint in enumerate(joints):
        last = index == len(joints) - 1
        time_frames = f32(joint.frames + offset)
        due = max(due, time_frames)
        if not last and joint.flag == 0:
            continue
        step = _first_step_from(
            opened,
            math.floor(2 * (due + lead)) - 2,
            lambda candidate: not (due > f32(step_frames(candidate) - lead)),
        )
        if step < removal:
            output.append((step, last))
    return tuple(output)


__all__ = [
    "AIR_UP_DIRECTIONS",
    "CUE_STOP_CATEGORY",
    "CUE_STOP_LIMIT",
    "CUE_STOP_PLAYER",
    "CUE_STOP_SCRIPT",
    "EXTRA_KINDS",
    "LOOP",
    "PLAYER_GAIN",
    "SCRIPT_CHANNEL",
    "SOUND",
    "CueRow",
    "CueSimulation",
    "LoopSound",
    "Sound",
    "StartSound",
    "StopSound",
    "cue_simulation",
    "hold_tail_step",
    "long_head_row",
    "plays_extra",
    "slide_tail_steps",
    "start_sound",
]
