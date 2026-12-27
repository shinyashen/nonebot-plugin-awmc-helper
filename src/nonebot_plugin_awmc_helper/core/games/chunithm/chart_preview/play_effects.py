"""落雪 ``chart/play/effects.ts`` 的实时结果特效状态。"""

from __future__ import annotations

import math
from typing import Any
from dataclasses import field, dataclass
from collections.abc import Callable

from .play_chart import PlayScore, PlayObject, f32, step_frames
from .play_player import Judgment

LANE_COUNT = 16
STEP_HZ = 120
EFFECT_DEPTH = -65.0
BEAM_Y = -15.574000358581543
AIR_HOLD_ELEMENT_Y = 15.723999977111816
HEIGHT_BASE = 1.0
HEIGHT_SCALE = 3.8934998512268066
HEIGHT_OFFSET = 0.14999961853027344
HEIGHT_STEP = 0.10000000149011612

EFFECT_GROUP = {
    "burst": 0,
    "reaction": 1,
    "text": 2,
    "slide_keep": 3,
    "section": 4,
    "beam": 5,
    "chara_local": 6,
    "chara_global": 7,
}

GROUP_CAPACITY = (24, 24, 24, 32, 16, 16, 16, 4, 48, 4)
GROUP_INTERVAL_FRAMES = (0, 0, 0, 0, 0, 0, 0, 5, 0, 5)
_INTERVAL_MS = tuple(
    math.trunc(f32(f32((1000.0 / STEP_HZ) * frames) + 0.5))
    for frames in GROUP_INTERVAL_FRAMES
)

EFFECT_END_NATURAL = 0
EFFECT_END_EVICTED = 1
EFFECT_END_STOPPED = 2

EFFECT_LIFE_FRAMES: dict[int, float] = {
    **dict.fromkeys((*range(2, 9), *range(14, 22)), 30.0),
    22: 40.0,
    **dict.fromkeys(range(23, 43), 60.0),
    44: -1.0,
    45: 45.0,
    48: 25.0,
    60: 45.0,
}

_AIR_BOMB = ((1, 0, 3), (1, 0, 3), (1, 4, 0), (1, 4, 0), (7, 0, 3))
_SECTION = ((0, 4, 0), (0, 4, 0))


def _repeat(draw: tuple[int, int, int], count: int) -> tuple[tuple[int, int, int], ...]:
    return (draw,) * count


EFFECT_DRAWS: dict[int, tuple[tuple[int, int, int], ...]] = {
    **dict.fromkeys((2, 3, 4, 5, 6, 7, 8), _SECTION),
    14: _repeat((1, 8, 0), 6),
    15: _repeat((1, 8, 0), 6),
    16: ((1, 8, 0),),
    17: _repeat((1, 8, 0), 3),
    18: _repeat((1, 8, 0), 3),
    19: _repeat((1, 8, 0), 6),
    20: _repeat((1, 8, 0), 6),
    21: _repeat((1, 8, 0), 6),
    22: (*_repeat((0, 4, 0), 6), *_repeat((1, 4, 0), 6)),
    23: ((1, 0, 3),),
    24: ((1, 4, 0),),
    25: ((1, 4, 0),),
    26: _repeat((1, 4, 0), 2),
    27: (),
    28: ((1, 4, 0),),
    **{29 + index: _AIR_BOMB for index in range(14)},
    44: ((0, 4, 0), (0, 5, 0), (0, 4, 0)),
    45: _repeat((1, 0, 3), 5),
    48: ((0, 4, 0),),
    60: (
        (1, 21, 0),
        (1, 21, 0),
        (1, 4, 0),
        (1, 0, 3),
        (1, 0, 3),
        (1, 5, 0),
    ),
}

WIDTH_BUCKETS = (1, 2, 3, 4, 6, 8, 16)
BURST_ROWS = 7
SLIDE_KEEP_RESOURCE = 44
BEAM_RESOURCE = 48
CHARA_LOCAL_RESOURCE = 22
SECTION_RESOURCE = (8, 7, 6, 5, 4, 4, 3, 3, 2, 2, 2, 2, 2, 2, 2, 2)
CHARA_GLOBAL_RESOURCES = (14, 15, 16, 17, 18, 19, 20, 21)
CHARA_GLOBAL_RESOURCES_MIRROR = (14, 15, 16, 18, 17, 20, 19, 21)
CHARA_WINDOW = (2, 4, 6, 8, 2, 12, 2, 16, 2, 2, 2, 2, 2, 2, 2, 32)
CHARA_LOCAL_FRAMES = 1.0
CHARA_GLOBAL_FRAMES = 7.0
CHARA_LANES = 32
CHARA_LOCAL_RESOURCE = 22
NO_DISPLAY = -1
BEAM_ANIMATION = 400
SLIDE_KEEP_ANIMATION = 1000
FLAG_MIRROR = 1
ACTIVE_AFTER_BEGIN = 2
PRUNE_AFTER = 96
AIR_UP_DIRECTIONS = 3
SLIDE_EPSILON = 0.0010000000474974513

LABEL_Z = (0, 0, 0, 0, 0, 0, 0, -30, -30, -40, 0, -40, -40, 0, 0, 0, 0, -40, 0)
TEXT_RESOURCES = {
    0: 25,
    1: 25,
    2: 25,
    3: 25,
    4: 25,
    5: 25,
    6: 25,
    7: 26,
    8: 26,
    9: 26,
    10: 25,
    11: 25,
    12: 26,
    13: 26,
    14: 25,
    15: 25,
    16: 25,
    17: 25,
    18: 25,
}
REACTION_RESOURCES = {
    0: 24,
    1: 24,
    2: 24,
    3: 24,
    4: 24,
    5: 24,
    6: 24,
    14: 28,
    15: 28,
    17: 24,
}
_BURST_FIXED = {
    0: (23,) * 7,
    1: (0,) * 7,
    2: (23,) * 7,
    3: (23,) * 7,
    4: (23,) * 7,
    5: (23,) * 7,
    6: (23,) * 7,
    7: (29, 30, 31, 32, 33, 34, 35),
    8: (36, 37, 38, 39, 40, 41, 42),
    9: (29, 30, 31, 32, 33, 34, 35),
    10: (23,) * 7,
    11: (0,) * 7,
    12: (23,) * 7,
    13: (45,) * 7,
    14: (27,) * 7,
    15: (27,) * 7,
    16: (23,) * 7,
    17: (23,) * 7,
    18: (60,) * 7,
}


def _u32(value: int) -> int:
    return value & 0xFFFFFFFF


def effect_lane(lane: float) -> float:
    return f32(f32(f32(float(lane)) - 8.0) * 4.0)


def height_y(height: float) -> float:
    return f32(
        f32(f32(f32(float(height)) - HEIGHT_BASE) * HEIGHT_SCALE) + HEIGHT_OFFSET
    )


def lane_position(lane: int, width: int) -> float:
    converted = f32(float(lane))
    xmm1 = f32(converted + f32(float(width)))
    xmm2 = f32(converted - 8.0)
    xmm1 = f32(xmm1 - 8.0)
    xmm2 = f32(xmm2 + xmm2)
    xmm1 = f32(xmm1 + xmm1)
    return f32(xmm2 + xmm1)


def width_bucket(width: int) -> int:
    for index, limit in enumerate(WIDTH_BUCKETS):
        if 0 < width <= limit:
            return index
    return -1


def colour_of(width: int) -> int:
    return max(0, min(width, 16) - 1)


def advance_effect_random(
    random: dict[str, int],
    effect: int,
    particle: int,
) -> None:
    low = random["low"]
    high = random["high"]
    crt = random["crt"]
    for _ in range(effect):
        mask = _u32(-1400276635 << (low & 3))
        vl = _u32(low ^ mask)
        vh = high
        al = _u32(vl << 1)
        ah = _u32((vh << 1) | (vl >> 31))
        bl = _u32(vl ^ al)
        bh = _u32(vh ^ ah)
        cl = _u32(bl << 2)
        ch = _u32((bh << 2) | (bl >> 30))
        dl = _u32((vl >> 1) | (vh << 31))
        dh = _u32(vh >> 1)
        el = _u32(vl ^ dl)
        eh = _u32(vh ^ dh)
        fl = _u32((el >> 2) | (eh << 30))
        fh = _u32(eh >> 2)
        low = _u32(vl ^ cl ^ fl)
        high = _u32(vh ^ ch ^ fh)
    for _ in range(particle):
        crt = _u32(crt * 0x343FD + 0x269EC3)
    random["low"] = low
    random["high"] = high
    random["crt"] = crt


@dataclass(slots=True)
class _CharaGate:
    deadlines: list[float] = field(default_factory=lambda: [0.0] * CHARA_LANES)
    global_deadline: float = 0.0

    def __call__(
        self,
        lane: int,
        width: int,
        now: float,
    ) -> tuple[bool, bool]:
        local = False
        if lane >= 0 and lane + width <= 16 and 1 <= width <= len(CHARA_WINDOW):
            half = CHARA_WINDOW[width - 1] // 2
            low = max(0, min(CHARA_LANES - 1, 2 * lane + width - half))
            high = max(0, min(CHARA_LANES - 1, 2 * lane - 1 + width + half))
            local = True
            for index in range(low, high):
                if self.deadlines[index] > now:
                    local = False
            if local:
                value = f32(now + CHARA_LOCAL_FRAMES)
                for index in range(low, high + 1):
                    self.deadlines[index] = value
        opened = self.global_deadline <= now
        if opened:
            self.global_deadline = f32(now + CHARA_GLOBAL_FRAMES)
        return local, opened


class _NeverGate:
    def __call__(self, *_args: Any) -> tuple[bool, bool]:
        return False, False


@dataclass(frozen=True, slots=True)
class EffectEmit:
    step: int
    group: int
    resource: int
    note: int
    lane: int
    width: int
    display_state: int = 0
    animation: int = 100
    flags: int = 0
    scale_x: float = 1.0
    kind: int = 255
    x: float = 0.0
    y: float = 0.0
    z: float = EFFECT_DEPTH


@dataclass(frozen=True, slots=True)
class _EmitItem:
    object: PlayObject
    step: int
    judge: _EmitJudge | None = None
    seq: int = 0
    part: int = 0
    tick: int = 0
    element: int = 0


@dataclass(frozen=True, slots=True)
class _EmitJudge:
    step: int
    phase: int
    result: int
    judge_phase: int
    part: int
    element: bool = False


def _write_effect_requests(
    score: PlayScore,
    item: _EmitItem,
    emit: Callable[[EffectEmit], None],
    gate: Callable[[int, int, float], tuple[bool, bool]],
    state: dict[str, int],
) -> None:
    object_ = item.object
    record = score.records[object_.record]
    type_code = record.type_code
    lane = record.lane
    width = record.width
    if item.judge is None:
        if object_.class_name == "FlickNote":
            state["toggle"] = 1
            return
        colour = colour_of(width)
        emit(
            EffectEmit(
                step=item.step,
                group=EFFECT_GROUP["slide_keep"],
                resource=SLIDE_KEEP_RESOURCE,
                note=record.index,
                lane=0,
                width=colour + 1,
                display_state=1,
                animation=SLIDE_KEEP_ANIMATION,
                x=lane_position(lane, width),
            )
        )
        return
    judge = item.judge

    def result(
        kind: int,
        at: int,
        span: int,
        x: float | None = None,
        y: float = 0.0,
    ) -> None:
        position = lane_position(at, span) if x is None else x
        text = TEXT_RESOURCES.get(kind)
        if text is None:
            raise ValueError(f"Note result kind {kind} has no text")
        emit(
            EffectEmit(
                step=item.step,
                group=EFFECT_GROUP["text"],
                resource=text,
                note=record.index,
                lane=at,
                width=span,
                kind=kind,
                x=position,
                y=0.0 if kind in {12, 13} else y,
                z=f32(EFFECT_DEPTH + LABEL_Z[kind]),
            )
        )
        bucket = width_bucket(span)
        burst = 0 if bucket < 0 else _BURST_FIXED[kind][bucket]
        mirror = FLAG_MIRROR if kind == 15 else 0
        if burst:
            emit(
                EffectEmit(
                    step=item.step,
                    group=EFFECT_GROUP["burst"],
                    resource=burst,
                    note=record.index,
                    lane=at,
                    width=span,
                    flags=mirror,
                    scale_x=(
                        f32(f32(float(span)) / f32(float(WIDTH_BUCKETS[bucket])))
                        if 7 <= kind <= 9 and bucket >= 0
                        else 1.0
                    ),
                    kind=kind,
                    x=position,
                    y=y,
                )
            )
        long = 2 <= kind <= 6
        reaction = REACTION_RESOURCES.get(kind)
        if not long and reaction:
            emit(
                EffectEmit(
                    step=item.step,
                    group=EFFECT_GROUP["reaction"],
                    resource=reaction,
                    note=record.index,
                    lane=at,
                    width=span,
                    flags=mirror,
                    kind=kind,
                    x=position,
                    y=y,
                )
            )

    def chara(at: int, span: int) -> None:
        direction = record.chr_direction
        if not 0 <= direction < len(CHARA_GLOBAL_RESOURCES):
            return
        resources = (
            CHARA_GLOBAL_RESOURCES_MIRROR if score.mirror else CHARA_GLOBAL_RESOURCES
        )
        resource = resources[direction]
        local, global_open = gate(at, span, step_frames(item.step))
        if local:
            emit(
                EffectEmit(
                    step=item.step,
                    group=EFFECT_GROUP["chara_local"],
                    resource=CHARA_LOCAL_RESOURCE,
                    note=record.index,
                    lane=at,
                    width=span,
                    display_state=1,
                    x=lane_position(at, span),
                )
            )
        if global_open:
            emit(
                EffectEmit(
                    step=item.step,
                    group=EFFECT_GROUP["chara_global"],
                    resource=resource,
                    note=record.index,
                    lane=0,
                    width=0,
                    z=0.0,
                )
            )

    def section(colour: int, x: float, y: float) -> None:
        emit(
            EffectEmit(
                step=item.step,
                group=EFFECT_GROUP["section"],
                resource=SECTION_RESOURCE[colour],
                note=record.index,
                lane=0,
                width=colour + 1,
                display_state=NO_DISPLAY,
                x=x,
                y=y,
            )
        )
        emit(
            EffectEmit(
                step=item.step,
                group=EFFECT_GROUP["beam"],
                resource=BEAM_RESOURCE,
                note=record.index,
                lane=0,
                width=0,
                display_state=NO_DISPLAY,
                animation=BEAM_ANIMATION,
                x=x,
                y=BEAM_Y,
            )
        )

    air_lane, air_width = lane, width
    if type_code == 2 and object_.class_name.startswith("Air"):
        if record.primary_joints:
            last = record.primary_joints[-1]
            air_lane, air_width = last.lane, last.width
    extended = type_code > 0 and (
        (type_code <= 2 and record.flag_8c != 0) or type_code == 4
    )
    class_name = object_.class_name
    if class_name == "TapNote":
        result(0, lane, width)
    elif class_name == "CharaTapNote":
        result(1, lane, width)
        chara(lane, width)
    elif class_name == "FlickNote":
        side = 0 if (state["toggle"] & 0xFF) != 0 else 1
        state["toggle"] = side
        result(14 + side, lane, width)
    elif class_name == "MineNote":
        result(17, lane, width)
    elif class_name == "HoldNote":
        if judge.judge_phase == 0:
            result(1 if extended else 0, lane, width)
            if extended:
                chara(lane, width)
        else:
            result(3 if judge.judge_phase == 2 else 2, lane, width)
    elif class_name == "SlideNote":
        if judge.judge_phase == 0:
            result(1 if extended else 0, lane, width)
            if extended:
                chara(lane, width)
        else:
            flagged = [tick for tick in record.primary_ticks if tick.judged]
            tick = flagged[item.part]
            result(
                4,
                min(15, math.floor(tick.center)),
                width,
                effect_lane(tick.center),
            )
    elif class_name == "AirNote":
        result(
            7 if record.air_direction < AIR_UP_DIRECTIONS else 8,
            air_lane,
            air_width,
        )
    elif class_name == "AirHoldNote":
        if judge.element:
            section(
                colour_of(air_width),
                lane_position(air_lane, air_width),
                AIR_HOLD_ELEMENT_Y,
            )
    elif class_name == "AirSlideNote":
        if judge.element:
            flagged = [joint for joint in record.secondary_joints if joint.flag != 0]
            joint = flagged[item.element]
            x = lane_position(joint.lane, joint.width)
            y = height_y(f32(f32(float(joint.height)) * HEIGHT_STEP))
            result(
                13 if judge.judge_phase == 2 else 12,
                air_lane,
                air_width,
                x,
                y,
            )
            section(colour_of(joint.width), x, y)
        elif judge.judge_phase == 0:
            result(9, air_lane, air_width)
        else:
            flagged = [tick for tick in record.secondary_ticks if tick.judged]
            tick = flagged[item.tick]
            result(
                11,
                air_lane,
                air_width,
                effect_lane(tick.center),
            )
    elif class_name == "AirLadderNote":
        if item.seq >= len(record.samples):
            result(18, lane, width)
        else:
            sample = record.samples[item.seq]
            result(
                18,
                lane,
                width,
                effect_lane(f32(f32(sample.width * 0.5) + sample.lane)),
                height_y(sample.height),
            )
    else:
        raise ValueError(f"Note class {class_name} has no effects")


def live_effect_requests(
    score: PlayScore,
    emit: Callable[[EffectEmit], None],
) -> Callable[[_EmitItem, bool], None]:
    gate = _CharaGate()
    state = {"toggle": 0}
    never = _NeverGate()

    def request(item: _EmitItem, success: bool) -> None:
        _write_effect_requests(
            score,
            item,
            emit,
            gate if success else never,
            state,
        )

    return request


def slide_keep_path(
    score: PlayScore,
    record_index: int,
) -> Callable[[float], float]:
    record = score.records[record_index]
    joints = record.primary_joints
    count = len(joints)
    starts = [0.0] * count
    ends = [0.0] * count
    sources = [0.0] * count
    targets = [0.0] * count
    time = f32(record.start_time_ms * f32(0.06))
    lane = record.lane
    width = record.width
    for index, joint in enumerate(joints):
        next_time = f32(joint.time_ms * f32(0.06))
        starts[index] = time
        ends[index] = next_time
        sources[index] = f32(f32(float(lane)) + f32(f32(float(width)) * 0.5))
        targets[index] = f32(
            f32(float(joint.lane)) + f32(f32(float(joint.width)) * 0.5)
        )
        time = next_time
        lane = joint.lane
        width = joint.width

    def sample(now: float) -> float:
        current = 0
        for index in range(count):
            if now >= starts[index] and ends[index] > now:
                current = index
        after = f32(ends[current] - now) if ends[current] - now > 0 else 0.0
        before = f32(now - starts[current]) if now - starts[current] > 0 else 0.0
        total = f32(before + after)
        if abs(total) < SLIDE_EPSILON:
            centre = sources[current]
        else:
            centre = f32(
                f32(f32(sources[current] * after) + f32(targets[current] * before))
                / total
            )
        return effect_lane(centre)

    return sample


def create_effect_admission() -> Callable[[int, int], bool]:
    emitted = [0] * len(GROUP_CAPACITY)
    next_time = [0.0] * len(GROUP_CAPACITY)
    previous_step = -1

    def admit(group: int, step: int) -> bool:
        nonlocal previous_step
        if step != previous_step:
            emitted[:] = [0] * len(GROUP_CAPACITY)
            previous_step = step
        if emitted[group] >= GROUP_CAPACITY[group]:
            return False
        if _INTERVAL_MS[group]:
            now = (step * 1000) // STEP_HZ
            if now < next_time[group]:
                return False
            next_time[group] = now + _INTERVAL_MS[group]
        emitted[group] += 1
        return True

    return admit


@dataclass(slots=True)
class _Cursor:
    seq: int = 0
    part: int = 0
    tick: int = 0
    element: int = 0


@dataclass(slots=True)
class _Birth:
    entry: int
    step: int
    low: int
    high: int
    crt: int


@dataclass(slots=True)
class _Instance:
    id: int
    resource: int
    group: int
    created: int
    start: int
    end: int
    end_reason: int
    display_state: int
    animation: int
    flags: int
    scale_x: float
    reveal: int
    pos_x: float
    pos_y: float
    pos_z: float
    kind: int
    path: Callable[[float], float] | None = None
    births: list[_Birth] = field(default_factory=list)


@dataclass(slots=True)
class KeyBeamFrame:
    active: int = 0
    display: list[int] = field(default_factory=lambda: [0] * LANE_COUNT)
    started: list[int] = field(default_factory=lambda: [0] * LANE_COUNT)


@dataclass(frozen=True, slots=True)
class PlayEffectInstances:
    ids: tuple[int, ...]
    resource: tuple[int, ...]
    group: tuple[int, ...]
    created: tuple[int, ...]
    start: tuple[int, ...]
    end: tuple[int, ...]
    end_reason: tuple[int, ...]
    display_state: tuple[int, ...]
    animation: tuple[int, ...]
    flags: tuple[int, ...]
    scale_x: tuple[float, ...]
    scale_y: tuple[float, ...]
    scale_z: tuple[float, ...]
    reveal: tuple[int, ...]
    pos_x: tuple[float, ...]
    pos_y: tuple[float, ...]
    pos_z: tuple[float, ...]
    kind: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class PlayEffectConsumption:
    instance: tuple[int, ...]
    entry: tuple[int, ...]
    step: tuple[int, ...]
    low: tuple[int, ...]
    high: tuple[int, ...]
    crt: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class PlayEffectMoves:
    paths: tuple[Callable[[float], float] | None, ...]
    instance: tuple[int, ...] = ()
    step: tuple[int, ...] = ()
    x: tuple[float, ...] = ()
    y: tuple[float, ...] = ()
    z: tuple[float, ...] = ()


@dataclass(frozen=True, slots=True)
class ChartEffects:
    sequence: object
    key_beams: KeyBeamFrame
    instances: PlayEffectInstances
    consumption: PlayEffectConsumption
    moves: PlayEffectMoves
    possible_resources: tuple[int, ...] = ()

    @property
    def keyBeams(self) -> KeyBeamFrame:
        return self.key_beams

    @property
    def possibleResources(self) -> tuple[int, ...]:
        return self.possible_resources


class PlayEffects:
    def __init__(
        self,
        score: PlayScore,
        text: Callable[[Judgment], int | None],
    ) -> None:
        self._score = score
        self._text = text
        self._cursors: dict[int, _Cursor] = {}
        self._slides: dict[int, _Instance] = {}
        self._random = {"low": 1, "high": 0, "crt": 1}
        self._admit = create_effect_admission()
        self._groups: list[list[_Instance]] = [[] for _ in GROUP_CAPACITY]
        self._instances: list[_Instance] = []
        self._built: ChartEffects | None = None
        self._next_id = 1
        self._sequence = object()
        self._key_beams = KeyBeamFrame()
        self._grade = 0
        self._result_state: int | None = None
        self._emit = live_effect_requests(score, self._on_emit)
        self._possible: set[int] = set()

    def _on_emit(self, effect: EffectEmit) -> None:
        step = effect.step
        group = effect.group
        is_text = group == EFFECT_GROUP["text"]
        is_slide = group == EFFECT_GROUP["slide_keep"]
        if (
            self._result_state is None
            if is_text
            else (not is_slide and self._grade == 0)
        ) or not self._admit(group, step):
            return
        display_state = self._result_state if is_text else effect.display_state
        if display_state is None:
            return
        live = self._groups[group]
        live[:] = [instance for instance in live if instance.end >= step]
        if len(live) == GROUP_CAPACITY[group]:
            old = live.pop(0)
            old.end = step
            old.end_reason = EFFECT_END_EVICTED
        start = step + ACTIVE_AFTER_BEGIN if is_slide else step
        if effect.resource not in EFFECT_LIFE_FRAMES:
            raise ValueError(f"Effect resource {effect.resource} has no life")
        instance = _Instance(
            id=self._next_id,
            resource=effect.resource,
            group=group,
            created=step,
            start=start,
            end=(
                0x7FFFFFFF
                if is_slide
                else step + int(2 * EFFECT_LIFE_FRAMES[effect.resource]) + 1
            ),
            end_reason=EFFECT_END_STOPPED if is_slide else EFFECT_END_NATURAL,
            display_state=display_state,
            animation=effect.animation,
            flags=effect.flags,
            scale_x=effect.scale_x,
            reveal=start - 1 if is_slide else step,
            pos_x=effect.x,
            pos_y=effect.y,
            pos_z=effect.z,
            kind=effect.kind,
        )
        self._next_id += 1
        draws = EFFECT_DRAWS.get(effect.resource)
        if draws is None:
            raise ValueError(f"Effect resource {effect.resource} has no draws")
        for entry, (dt, effect_draws, particle_draws) in enumerate(draws):
            if effect_draws or particle_draws:
                instance.births.append(
                    _Birth(
                        entry=entry,
                        step=start + dt,
                        low=self._random["low"],
                        high=self._random["high"],
                        crt=self._random["crt"],
                    )
                )
                advance_effect_random(
                    self._random,
                    effect_draws,
                    particle_draws,
                )
        if is_slide:
            instance.path = slide_keep_path(self._score, effect.note)
            self._slides[effect.note] = instance
        live.append(instance)
        self._instances.append(instance)
        self._possible.add(effect.resource)
        if len(self._instances) > PRUNE_AFTER:
            self._instances = [item for item in self._instances if item.end > step]
        self._built = None

    def _build(self) -> ChartEffects:
        instances = self._instances
        consumption_instance: list[int] = []
        consumption_entry: list[int] = []
        consumption_step: list[int] = []
        consumption_low: list[int] = []
        consumption_high: list[int] = []
        consumption_crt: list[int] = []
        for index, instance in enumerate(instances):
            for birth in instance.births:
                consumption_instance.append(index)
                consumption_entry.append(birth.entry)
                consumption_step.append(birth.step)
                consumption_low.append(birth.low)
                consumption_high.append(birth.high)
                consumption_crt.append(birth.crt)
        return ChartEffects(
            sequence=self._sequence,
            key_beams=self._key_beams,
            instances=PlayEffectInstances(
                ids=tuple(item.id for item in instances),
                resource=tuple(item.resource for item in instances),
                group=tuple(item.group for item in instances),
                created=tuple(item.created for item in instances),
                start=tuple(item.start for item in instances),
                end=tuple(item.end for item in instances),
                end_reason=tuple(item.end_reason for item in instances),
                display_state=tuple(item.display_state for item in instances),
                animation=tuple(item.animation for item in instances),
                flags=tuple(item.flags for item in instances),
                scale_x=tuple(item.scale_x for item in instances),
                scale_y=tuple(1.0 for _ in instances),
                scale_z=tuple(1.0 for _ in instances),
                reveal=tuple(item.reveal for item in instances),
                pos_x=tuple(item.pos_x for item in instances),
                pos_y=tuple(item.pos_y for item in instances),
                pos_z=tuple(item.pos_z for item in instances),
                kind=tuple(item.kind for item in instances),
            ),
            consumption=PlayEffectConsumption(
                instance=tuple(consumption_instance),
                entry=tuple(consumption_entry),
                step=tuple(consumption_step),
                low=tuple(consumption_low),
                high=tuple(consumption_high),
                crt=tuple(consumption_crt),
            ),
            moves=PlayEffectMoves(paths=tuple(item.path for item in instances)),
            possible_resources=tuple(sorted(self._possible)),
        )

    @property
    def effects(self) -> ChartEffects:
        if self._built is None:
            self._built = self._build()
        return self._built

    def key_beam(
        self,
        lane: int,
        display_state: int | None,
        step: int,
    ) -> None:
        if display_state is None:
            self._key_beams.active &= ~(1 << lane)
            return
        self._key_beams.active |= 1 << lane
        self._key_beams.display[lane] = display_state
        self._key_beams.started[lane] = step

    def spawn(self, object_: PlayObject) -> None:
        if object_.class_name == "FlickNote":
            self._emit(
                _EmitItem(
                    object=object_,
                    step=object_.spawn,
                ),
                True,
            )

    def slide(self, object_: PlayObject, step: int, mode: int) -> None:
        current = self._slides.get(object_.record)
        if mode == 3 and current is not None:
            current.end = min(current.end, step)
            self._slides.pop(object_.record, None)
            self._built = None
        elif mode == 1 and current is None:
            self._emit(
                _EmitItem(object=object_, step=step),
                True,
            )

    def add(self, judgment: Judgment) -> None:
        object_ = judgment.object
        cursor = self._cursors.get(object_.order)
        if cursor is None:
            cursor = _Cursor()
        if not judgment.skipped:
            self._grade = judgment.grade
            self._result_state = self._text(judgment)
            self._emit(
                _EmitItem(
                    object=object_,
                    step=judgment.step,
                    judge=_EmitJudge(
                        step=judgment.step,
                        phase=0,
                        result=judgment.grade,
                        judge_phase=judgment.judge_phase,
                        part=judgment.part,
                        element=judgment.element,
                    ),
                    seq=cursor.seq,
                    part=cursor.part,
                    tick=cursor.tick,
                    element=cursor.element,
                ),
                judgment.grade > 0,
            )
        if object_.class_name in {
            "SlideNote",
            "AirSlideNote",
            "AirLadderNote",
        }:
            cursor.seq += 1
            if judgment.judge_phase > 0 or judgment.element:
                cursor.part += 1
            if judgment.element:
                cursor.element += 1
            elif judgment.judge_phase > 0:
                cursor.tick += 1
            self._cursors[object_.order] = cursor


def create_play_effects(
    score: PlayScore,
    text: Callable[[Judgment], int | None],
) -> PlayEffects:
    return PlayEffects(score, text)


__all__ = [
    "ChartEffects",
    "EffectEmit",
    "KeyBeamFrame",
    "PlayEffectConsumption",
    "PlayEffectInstances",
    "PlayEffectMoves",
    "PlayEffects",
    "advance_effect_random",
    "create_effect_admission",
    "create_play_effects",
    "effect_lane",
    "height_y",
    "lane_position",
    "live_effect_requests",
    "slide_keep_path",
]
