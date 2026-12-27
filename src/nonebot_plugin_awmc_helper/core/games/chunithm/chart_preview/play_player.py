"""落雪 ``chart/play/player.ts`` 的完整交互播放状态机。"""

from __future__ import annotations

import math
import struct
from typing import Any, cast
from dataclasses import dataclass
from collections.abc import Mapping, Callable, Sequence

from .play_cues import (
    LOOP,
    SOUND,
    AIR_UP_DIRECTIONS,
    Sound,
    LoopSound,
    StopSound,
    plays_extra,
    start_sound,
    long_head_row,
    hold_tail_step,
    slide_tail_steps,
)
from .play_chart import (
    ACTIVE_AFTER,
    PlayJoint,
    PlayScore,
    PlayObject,
    PlayRecord,
    PlayContext,
    f32,
    lane_mask,
    step_frames,
)
from .play_input import (
    LANE_COUNT,
    ButtonHold,
    SurfaceSample,
    lane_rows,
)
from .play_arcade import (
    create_keep,
    create_slash,
    create_air_sensor,
    create_slide_areas,
    create_contact_gate,
)
from .play_key_beams import KeyBeams, KeyBeamOutput, create_key_beams
from .lxchu_lifecycle import (
    PLAIN_AIR_PART,
    GROUND_MAIN_PART,
    GROUND_TAIL_PART,
    AIR_HOLD_CAP_PART,
    AIR_HOLD_BODY_PART,
    AIR_HOLD_HEAD_PART,
    AIR_HOLD_PLAIN_PART,
    AIR_SLIDE_HEAD_PART,
    UnsupportedNoteClassError,
    slide_joint_part,
)

ALL_LANES = (1 << LANE_COUNT) - 1
GROUND_DONE = 4
AIR_DONE = 5
SLIDE_JOINT_RESULTS = 5
UNMARKED = 255
CONFIG_WINDOWS = 0x588
CONFIG_ROW_BYTES = 56
CONFIG_HOLD_THRESHOLDS = 0x710
CONFIG_MINE_DELAY = 0x720
CONFIG_FLICK_MOVES = 0x4D0
CONFIG_SLIDE_WINDOWS = 0x730
CONFIG_SLIDE_ROW_BYTES = 20
CONFIG_AIR_SHIFT = 0x870
CONFIG_AIR_HOLD_CENTRE = 0x87C
CONFIG_AIR_HOLD_THRESHOLDS = 0x888
CONFIG_AIR_ROWS = 0x898
CONFIG_AIR_ROW_BYTES = 60
FLICK_ROW = 4
FLICK_SLASH_ROW = 5
AIR_ELEMENT_ROW = 6
LADDER_ROW = 7
_K = f32(0.06)
_AIR_HOLD_BODY = AIR_HOLD_HEAD_PART
_AIR_HOLD_BAR = AIR_HOLD_BODY_PART
_AIR_HOLD_CAP = AIR_HOLD_CAP_PART


def _config_float(config: bytes, offset: int) -> float:
    return struct.unpack_from("<f", config, offset)[0]


def _bits(value: int):
    while value:
        yield (value & -value).bit_length() - 1
        value &= value - 1


@dataclass(slots=True)
class PlayPress:
    frames: float
    lanes: int
    used: int = 0
    stroke: int | None = None


@dataclass(slots=True)
class PlaySurfaceInput:
    """设备 surface 样本，附绝对帧时间。"""

    frames: float
    touch: int
    beams: int
    blocked_beams: int = 0


@dataclass(frozen=True, slots=True)
class PlayControlInput:
    frames: float
    lanes: int = 0
    air: bool = False
    down: bool = True
    stroke: int | None = None


@dataclass(frozen=True, slots=True)
class PlayFlickInput:
    frames: float
    flick: int
    stroke: int


PlayerInput = PlaySurfaceInput | PlayControlInput | PlayFlickInput


@dataclass(frozen=True, slots=True)
class Judgment:
    """``player.ts::Judgment``。"""

    object: PlayObject
    step: int
    part: int
    judge_phase: int
    grade: int
    timing: float | None
    skipped: bool
    element: bool = False


@dataclass(frozen=True, slots=True)
class PlayerOptions:
    flick_needs_motion: bool = True
    surface: SurfaceSample | PlaySurfaceInput | Mapping[str, Any] | None = None
    touch_mode: bool = False


@dataclass(slots=True)
class PlayerOutput:
    """回调集；可选成员保持与 ``PlayerOutput`` 接口一致。"""

    model: Callable[[int, int, int, int], None]
    band: Callable[[str, int, int, int], None]
    judge: Callable[[Judgment], None]
    sound: Callable[[PlayObject, Sound, bool], None]
    end_step: Callable[[int], None]
    spawn: Callable[[PlayObject], None] | None = None
    slider_lights: Any = None
    key_beam: Callable[[int, int | None, int], None] | None = None


def _output_attr(output: Any, name: str) -> Any:
    aliases = {
        "end_step": ("end_step", "endStep"),
        "slider_lights": ("slider_lights", "sliderLights"),
        "key_beam": ("key_beam", "keyBeam"),
    }.get(name, (name,))
    if isinstance(output, Mapping):
        for alias in aliases:
            if alias in output:
                return output[alias]
        return None
    for alias in aliases:
        if hasattr(output, alias):
            return getattr(output, alias)
    return None


def _output_call(output: Any, name: str, *args: Any) -> None:
    callback = _output_attr(output, name)
    if callable(callback):
        callback(*args)


def _event_field(event: Any, name: str, default: Any = None) -> Any:
    if isinstance(event, Mapping):
        return event.get(name, default)
    return getattr(event, name, default)


@dataclass(slots=True)
class _Step:
    arcade: bool
    lights: Any
    sustained_lights: int
    hidden_beams: int
    air_in_use: bool
    actions: int
    owners: list[int]
    step: int
    now: float
    auto: bool
    presses: list[PlayPress]
    flicks: list[PlayPress] | None
    air_actions: list[float]
    held: int
    air_held: bool
    released: list[float]
    air_released: float
    front: int
    rear: int
    previous_front: int
    previous_rear: int
    used_front: int = 0
    used_rear: int = 0


@dataclass(slots=True)
class _GroundChecker:
    early: float
    late: float
    bounds: tuple[float, ...]

    def accepting(self, lanes: int, delta: float) -> int:
        accepted = 0
        for lane in _bits(lanes):
            at = lane * 2
            if self.bounds[at] <= delta < self.bounds[at + 1]:
                accepted |= 1 << lane
        return accepted


@dataclass(slots=True)
class _AirChecker:
    early: float
    centre: float


@dataclass(slots=True)
class _AirWindows:
    config: bytes
    row: int
    offset: float
    checker: _AirChecker
    shift: float
    late: float
    centre: float
    best: tuple[int, float, int] | None = None

    def _at(self, index: int) -> float:
        return _config_float(
            self.config,
            CONFIG_AIR_ROWS + CONFIG_AIR_ROW_BYTES * self.row + 4 * index,
        )

    def grade(self, delta: float, arcade: bool = False) -> int:
        d = delta - self.offset - self.shift
        if d < 0:
            if d >= self._at(9):
                return 4
            if d >= self._at(8):
                return 3
            if d >= self._at(7):
                return 2
            return 1 if d >= self._at(6) else 0

        def within(limit: float) -> bool:
            return d < limit if arcade else d <= limit

        if within(self._at(14)):
            return 4
        if within(self._at(13)):
            return 3
        if within(self._at(12)):
            return 2
        return 1 if within(self._at(11)) else 0

    def manual(
        self,
        delta: float,
        actions: int,
    ) -> _GradeResult | None:
        if delta <= self.checker.early:
            return None
        timing = delta - self.checker.centre
        late = f32(f32(self._at(10) + self.offset) + self.shift)
        grade = self.grade(delta, True)
        priority = (
            2
            if delta >= late
            else 11
            if grade == 4
            else 3 + 2 * grade + int(timing < 0)
        )
        saved_wins = self.best is not None and self.best[2] > priority
        triggered = bool(actions & (1 << self.row))
        if triggered and not saved_wins:
            self.best = (grade, timing, priority)
        if timing < 0:
            return None
        if self.best is not None and self.best[0] == 4:
            return _GradeResult(self.best[0], self.best[1])
        if delta >= late:
            return _GradeResult(0, None)
        return (
            _GradeResult(self.best[0], self.best[1])
            if self.best is not None and (saved_wins or triggered)
            else None
        )


@dataclass(slots=True)
class _FlickSlash:
    checker: _AirChecker
    late: float
    find: Callable[
        [_Step, _FlickTouch, float],
        "_GradeResult | None",
    ]


@dataclass(frozen=True, slots=True)
class _GradeResult:
    grade: int
    timing: float | None


@dataclass(frozen=True, slots=True)
class _PressResult:
    frames: float
    lanes: int
    stroke: int | None
    delta: float


@dataclass(frozen=True, slots=True)
class _AirAction:
    delta: float


@dataclass(frozen=True, slots=True)
class _FlickTouch:
    frames: float
    lanes: int
    stroke: int | None
    grade: int
    timing: float


@dataclass(slots=True)
class _Writer:
    player: "Player"
    object: PlayObject
    record: PlayRecord

    def judge(
        self,
        judge_phase: int,
        grade: int,
        timing: float | None,
        part: int = 1,
        element: bool | None = None,
    ) -> None:
        state = self.player._current
        assert state is not None
        judgment = Judgment(
            object=self.object,
            step=state.step,
            part=part,
            judge_phase=judge_phase,
            grade=4 if state.auto else grade,
            timing=None if state.auto else timing,
            skipped=state.auto,
            element=bool(element),
        )
        _output_call(self.player._output, "judge", judgment)

    def sound(self, sound: Sound) -> None:
        assert self.player._current is not None
        _output_call(
            self.player._output,
            "sound",
            self.object,
            sound,
            self.player._current.auto,
        )

    def model(self, step: int, part: int, shown: int) -> None:
        _output_call(
            self.player._output,
            "model",
            self.record.index,
            part,
            step,
            shown,
        )

    def band(self, kind: str, step: int, value: int) -> None:
        _output_call(
            self.player._output,
            "band",
            kind,
            self.record.index,
            step,
            value,
        )


class _Live:
    def __init__(self, object: PlayObject, record: PlayRecord) -> None:
        self.object = object
        self.record = record
        self.done = False

    def nominate(self, state: _Step) -> None:
        return None

    def build(self, step: int) -> None:
        raise NotImplementedError

    def tick(self, state: _Step) -> None:
        raise NotImplementedError


def _ground_grade(
    config: bytes,
    row: int,
    delta: float,
    arcade: bool = False,
) -> int:
    base = CONFIG_WINDOWS + CONFIG_ROW_BYTES * row

    def at(index: int) -> float:
        return _config_float(config, base + 4 * index)

    if delta < 0:
        if delta >= at(4):
            return 4
        if delta >= at(3):
            return 3
        if delta >= at(2):
            return 2
        return 1 if delta >= at(1) else 0

    def within(limit: float) -> bool:
        return delta < limit if arcade else delta <= limit

    if within(at(10)):
        return 4
    if within(at(9)):
        return 3
    if within(at(8)):
        return 2
    return 1 if within(at(7)) else 0


def _ground_checker(
    record: PlayRecord,
    config: bytes,
    row: int,
    offset: float,
) -> _GroundChecker:
    # 绑定阶段为对象自身行写入了逐 lane 窗口；Player 调用的 row 与其一致。
    if row != 0 and record.bounds.early == 0.0 and record.bounds.late == 0.0:
        base = CONFIG_WINDOWS + CONFIG_ROW_BYTES * row
        early = f32(_config_float(config, base) + offset)
        late = f32(_config_float(config, base + 24) + offset)
        return _GroundChecker(early, late, (0.0,) * (2 * LANE_COUNT))
    return _GroundChecker(
        record.bounds.early,
        record.bounds.late,
        record.bounds.bounds,
    )


def _air_windows(config: bytes, row: int, offset: float) -> _AirWindows:
    def at(index: int) -> float:
        return _config_float(
            config,
            CONFIG_AIR_ROWS + CONFIG_AIR_ROW_BYTES * row + 4 * index,
        )

    shift = f32(_config_float(config, CONFIG_AIR_SHIFT) + at(0))
    early = f32(f32(at(5) + offset) + shift)
    checker_centre = f32(f32(0.0 + offset) + shift)
    late = f32(f32(at(10) + offset) + shift)
    centre = f32(offset + shift)
    return _AirWindows(
        config=config,
        row=row,
        offset=offset,
        checker=_AirChecker(early=early, centre=checker_centre),
        shift=shift,
        late=late,
        centre=centre,
    )


def _settles(checker: _AirChecker, delta: float) -> bool:
    return not (checker.early >= delta) and not (checker.centre > delta)


def _keep_grade(config: bytes, thresholds: int, since: float) -> int:
    at = lambda index: _config_float(config, thresholds + 4 * index)  # noqa: E731
    if since <= at(0):
        return 4
    if since <= at(1):
        return 3
    if since <= at(2):
        return 2
    return 1 if since <= at(3) else 0


def _since_let_go(state: _Step, mask: int) -> float:
    if state.auto or state.held & mask:
        return 0.0
    last = -math.inf
    for lane in _bits(mask):
        last = max(last, state.released[lane])
    return state.now - last


def _since_air_let_go(state: _Step) -> float:
    if state.auto or state.air_held:
        return 0.0
    return state.now - state.air_released


def _air_row(type_code: int, direction: int) -> int:
    return (0 if type_code in {1, 2} else 4 if type_code == 6 else 2) + int(
        direction > 2
    )


def _take_press(
    state: _Step,
    mask: int,
    checker: _GroundChecker,
    note_frames: float,
    priority: bool = True,
    presses: Sequence[PlayPress] | None = None,
) -> _PressResult | None:
    for press in state.presses if presses is None else presses:
        delta = f32(press.frames - note_frames)
        available = press.lanes & mask & (ALL_LANES if state.arcade else ~press.used)
        accepted = checker.accepting(available, delta)
        if state.arcade and priority:
            for lane in _bits(accepted):
                if state.owners[lane] != math.trunc(note_frames):
                    accepted &= ~(1 << lane)
        if not accepted:
            continue
        if not state.arcade:
            press.used |= accepted
        return _PressResult(
            frames=press.frames,
            lanes=accepted,
            stroke=press.stroke,
            delta=delta,
        )
    return None


def _air_action(
    state: _Step,
    checker: _AirChecker,
    late: float,
    note_frames: float,
) -> _AirAction | None:
    for frames in state.air_actions:
        delta = f32(frames - note_frames)
        if checker.early < delta and not (delta > late):
            return _AirAction(delta)
    return None


def _slide_path(
    record: PlayRecord,
    joints: Sequence[PlayJoint],
) -> Callable[[float], int]:
    points = [
        {
            "time": f32(record.start_time_ms * _K),
            "lane": record.lane,
            "width": record.width,
        },
        *(
            {
                "time": f32(joint.time_ms * _K),
                "lane": joint.lane,
                "width": joint.width,
            }
            for joint in joints
        ),
    ]

    def sample(now: float) -> int:
        index = 0
        while index < len(points) - 2 and now >= points[index + 1]["time"]:
            index += 1
        a = points[index]
        b = points[min(index + 1, len(points) - 1)]
        span = b["time"] - a["time"]
        t = max(0.0, min(1.0, (now - a["time"]) / span)) if span > 0 else 1.0
        left = a["lane"] + (b["lane"] - a["lane"]) * t
        right = (
            a["lane"]
            + a["width"]
            + (b["lane"] + b["width"] - a["lane"] - a["width"]) * t
        )
        first = math.floor(left) - 1
        end = math.ceil(right) + 1
        return lane_mask(first, end - first)

    return sample


class Player:
    def __init__(
        self,
        *,
        score: PlayScore,
        objects: Sequence[PlayObject],
        context: PlayContext,
        output: Any,
        options: PlayerOptions,
    ) -> None:
        self._score = score
        self._objects = tuple(objects)
        self._context = context
        self._output = output
        self._options = options
        key_beam = _output_attr(output, "key_beam")
        self._key_beams: KeyBeams | None = (
            create_key_beams(cast(KeyBeamOutput, key_beam))
            if callable(key_beam)
            else None
        )
        self._slider_lights = _output_attr(output, "slider_lights")
        surface_value = options.surface
        self._arcade = surface_value is not None
        if surface_value is None:
            self._surface = PlaySurfaceInput(0.0, 0, 0, 0)
        elif isinstance(surface_value, SurfaceSample):
            self._surface = PlaySurfaceInput(
                0.0,
                surface_value.touch,
                surface_value.beams,
                surface_value.blocked_beams,
            )
        elif isinstance(surface_value, Mapping):
            self._surface = PlaySurfaceInput(
                0.0,
                int(surface_value.get("touch", 0)),
                int(surface_value.get("beams", 0)),
                int(
                    surface_value.get(
                        "blocked_beams", surface_value.get("blockedBeams", 0)
                    )
                ),
            )
        else:
            self._surface = surface_value
        front, rear = lane_rows(self._surface.touch)
        self._front = front
        self._rear = rear
        self._sensor = create_air_sensor(context.config)
        self._owners = [0] * LANE_COUNT
        self._lives: list[_Live] = []
        self._next = 0
        self._step = -1
        self._held = 0
        self._air_held = False
        self._released = [-math.inf] * LANE_COUNT
        self._air_released = -math.inf
        self._queue: list[PlayerInput] = []
        self._current: _Step | None = None

    @property
    def step(self) -> int:
        return self._step

    @property
    def has_pending_input(self) -> bool:
        return bool(self._queue)

    @property
    def finished(self) -> bool:
        return self._next == len(self._objects) and not self._lives

    @property
    def controls(self) -> ButtonHold:
        return ButtonHold(self._held, self._air_held)

    def seed_controls(self, state: ButtonHold) -> None:
        self._held = state.lanes
        self._air_held = state.air
        self._queue.clear()

    def seed_surface(self, sample: SurfaceSample) -> None:
        self._surface = PlaySurfaceInput(
            0.0,
            sample.touch,
            sample.beams,
            sample.blocked_beams,
        )
        self._front, self._rear = lane_rows(sample.touch)
        self._sensor = create_air_sensor(self._context.config)
        self._queue.clear()

    def push(self, change: Any) -> None:
        self._queue.append(change)

    def advance(self, target: int, skip_until: int = -1) -> None:
        for step in range(self._step + 1, target + 1):
            self._run(step, step < skip_until)
        self._step = max(self._step, target)

    def finish_key_beams(self) -> None:
        if self._key_beams is not None:
            self._key_beams.update(self._step, 0, 0)

    def _ground_hit(
        self,
        state: _Step,
        mask: int,
        grade: int,
        mine: bool = False,
    ) -> None:
        if state.auto:
            return
        if self._key_beams is not None:
            self._key_beams.hit(mask, grade)
        if state.lights is not None:
            state.lights.hit(mask, mine)

    def _writer(self, live: _Live) -> _Writer:
        return _Writer(self, live.object, live.record)

    def _nominate(
        self,
        mask: int,
        checker: _GroundChecker,
        frames: float,
        state: _Step,
    ) -> None:
        time = math.trunc(frames)
        if time < 0:
            return
        for lane in _bits(checker.accepting(mask, f32(state.now - frames))):
            state.owners[lane] = min(state.owners[lane], time)

    def _flick_slash(self, record: PlayRecord) -> Any:
        lane = record.lane
        width = record.width
        reach = math.ceil(
            _config_float(
                self._context.config,
                CONFIG_FLICK_MOVES + 4 * (LANE_COUNT - width),
            )
        )
        area = lane_mask(lane - reach, width + 2 * reach)
        base = CONFIG_WINDOWS + CONFIG_ROW_BYTES * FLICK_SLASH_ROW
        early = f32(_config_float(self._context.config, base) + self._context.offset)
        late = f32(
            _config_float(self._context.config, base + 24) + self._context.offset
        )

        def find(
            state: _Step,
            touch: _FlickTouch,
            note_frames: float,
        ) -> _GradeResult | None:
            keyboard = touch.stroke is None
            strikes = state.presses if keyboard else state.flicks
            if strikes is None:
                return None
            allowed = area & ~touch.lanes if keyboard else area
            for press in strikes:
                if (
                    press.stroke != touch.stroke
                    or press.frames < touch.frames
                    or not (press.lanes & allowed)
                ):
                    continue
                delta = f32(press.frames - note_frames)
                if early > delta or not (delta < late):
                    continue
                timing = delta - self._context.offset
                return _GradeResult(
                    grade=_ground_grade(
                        self._context.config,
                        FLICK_SLASH_ROW,
                        timing,
                    ),
                    timing=timing,
                )
            return None

        return _FlickSlash(
            checker=_AirChecker(early=early, centre=0.0),
            late=late,
            find=find,
        )

    def _tap_like(
        self,
        object: PlayObject,
        record: PlayRecord,
        flick: bool,
    ) -> _Live:
        player = self
        w = _Writer(self, object, record)
        row = (
            FLICK_ROW
            if flick
            else (2 if record.class_name == "CharaTapNote" else 0)
            + int(self._context.difficulty >= 2)
        )
        note_frames = record.start_frames
        checker = _ground_checker(
            record,
            self._context.config,
            row,
            self._context.offset,
        )
        mask = record.mask

        def take_hit(state: _Step):
            press = _take_press(
                state,
                mask,
                checker,
                note_frames,
                not flick,
            )
            if press is not None or not flick or state.flicks is None:
                return press
            return _take_press(
                state,
                mask,
                checker,
                note_frames,
                False,
                state.flicks,
            )

        mines = record.class_name == "MineNote"
        delay = _config_float(self._context.config, CONFIG_MINE_DELAY)
        slash = self._flick_slash(record) if flick else None
        motion: Callable[[int, int], bool] | None = None
        touch: _FlickTouch | None = None
        mine_contact = 0.0

        class Live(_Live):
            def nominate(self, state: _Step) -> None:
                if not mines and touch is None:
                    player._nominate(mask, checker, note_frames, state)

            def build(self, step: int) -> None:
                if mines:
                    w.model(step, GROUND_MAIN_PART, 1)
                elif not flick:
                    w.model(step, GROUND_MAIN_PART, 0)

            def tick(self, state: _Step) -> None:
                nonlocal motion, touch, mine_contact
                delta = f32(state.now - note_frames)
                grade = -1
                timing: float | None = None
                if mines:
                    if state.arcade and not state.auto:
                        time = f32(delta - delay - player._context.offset)
                        begin = _config_float(player._context.config, 0x724)
                        end = _config_float(player._context.config, 0x728)
                        limit = _config_float(player._context.config, 0x72C)
                        if state.held & mask:
                            mine_contact += max(
                                0.0,
                                min(time, end) - max(time - 0.5, begin),
                            )
                        if time >= 0:
                            if mine_contact >= limit:
                                grade = 0
                            elif mine_contact + max(end - time, 0.0) < limit:
                                grade = 4
                    else:
                        passing = f32(
                            f32(f32(delta - delay) - player._context.offset)
                            - player._context.threshold
                        )
                        if f32(passing + player._context.offset) >= 0:
                            grade = 4 if state.auto or not (state.held & mask) else 0
                elif state.auto:
                    commits = (
                        delta >= player._context.threshold
                        if flick
                        else not (checker.early > delta)
                        and (
                            delta >= player._context.threshold
                            or not (delta < checker.late)
                        )
                    )
                    if commits:
                        grade = 4
                elif slash is not None and (
                    state.arcade
                    or player._options.flick_needs_motion
                    or touch is not None
                ):
                    if touch is None:
                        press = take_hit(state)
                        if press is not None:
                            if state.arcade:
                                motion = create_slash(
                                    record.lane,
                                    record.width,
                                    player._context.config,
                                )
                            press_delta = press.delta
                            press_timing = press_delta - player._context.offset
                            touch = _FlickTouch(
                                frames=press.frames,
                                lanes=press.lanes,
                                stroke=press.stroke,
                                grade=_ground_grade(
                                    player._context.config,
                                    row,
                                    press_timing,
                                    state.arcade,
                                ),
                                timing=press_timing,
                            )
                        elif not (delta < checker.late):
                            grade = 0
                    if touch is not None:
                        moved = (
                            motion is not None
                            and delta >= slash.checker.early
                            and delta < slash.late
                            and motion(state.front, state.rear)
                        )
                        if motion is not None:
                            result = (
                                _GradeResult(
                                    grade=_ground_grade(
                                        player._context.config,
                                        FLICK_SLASH_ROW,
                                        delta - player._context.offset,
                                        True,
                                    ),
                                    timing=delta - player._context.offset,
                                )
                                if moved
                                else None
                            )
                        else:
                            result = slash.find(state, touch, note_frames)
                        if result is not None:
                            worse = result.grade < touch.grade
                            if motion is not None:
                                grade = 4 if touch.grade + result.grade >= 5 else 2
                                timing = None if grade == 4 else touch.timing
                            else:
                                grade = result.grade if worse else touch.grade
                                timing = result.timing if worse else touch.timing
                        elif not (delta < slash.late):
                            grade = 1
                            timing = slash.late - player._context.offset
                else:
                    press = take_hit(state)
                    if press is not None:
                        timing = press.delta - player._context.offset
                        grade = _ground_grade(
                            player._context.config,
                            row,
                            timing,
                            state.arcade,
                        )
                    elif not (delta < checker.late):
                        grade = 0
                if grade < 0:
                    w.model(state.step, GROUND_MAIN_PART, 1)
                    return
                w.judge(0, grade, timing)
                if (grade == 0) if mines else (grade > 0):
                    player._ground_hit(state, mask, grade, mines)
                if grade > 0:
                    if plays_extra(record) and not mines:
                        w.sound(start_sound(SOUND["extra"]))
                    w.sound(start_sound(SOUND["tap"]))
                    if flick:
                        w.sound(start_sound(SOUND["flickSecond"]))
                elif not mines and not flick:
                    w.sound(start_sound(SOUND["tapMiss"]))
                w.model(state.step, GROUND_MAIN_PART, 0)
                self.done = True

        return Live(object, record)

    def _long_head(
        self,
        state: _Step,
        row: int,
        checker: _GroundChecker,
        mask: int,
        note_frames: float,
    ) -> _GradeResult | None:
        delta = f32(state.now - note_frames)
        if state.auto:
            return (
                _GradeResult(4, None)
                if not (checker.early > delta)
                and (delta >= self._context.threshold or not (delta < checker.late))
                else None
            )
        press = _take_press(state, mask, checker, note_frames)
        if press is not None:
            timing = press.delta - self._context.offset
            return _GradeResult(
                grade=_ground_grade(
                    self._context.config,
                    row,
                    timing,
                    state.arcade,
                ),
                timing=timing,
            )
        if (
            not state.arcade
            and delta >= self._context.offset
            and checker.accepting(state.held & mask, delta)
        ):
            timing = delta - self._context.offset
            return _GradeResult(
                grade=_ground_grade(
                    self._context.config,
                    row,
                    timing,
                    state.arcade,
                ),
                timing=timing,
            )
        return _GradeResult(0, None) if not (delta < checker.late) else None

    def _hold(self, object: PlayObject, record: PlayRecord) -> _Live:
        player = self
        w = _Writer(self, object, record)
        row = long_head_row(record, self._context.difficulty)
        note_frames = record.start_frames
        head = _ground_checker(
            record,
            self._context.config,
            row,
            self._context.offset,
        )
        tail_start = f32(note_frames + self._context.offset)
        keep = create_keep(tail_start)
        contacts = create_contact_gate()
        mask = record.mask
        pending = list(record.primary_ticks)
        tail_sound = hold_tail_step(
            record,
            self._context,
            object.spawn,
        )
        head_state = 0
        tail_state = 0

        class Live(_Live):
            def build(self, step: int) -> None:
                w.model(step, GROUND_MAIN_PART, 0)
                w.model(step, GROUND_TAIL_PART, 0)

            def nominate(self, state: _Step) -> None:
                if head_state != GROUND_DONE:
                    player._nominate(mask, head, note_frames, state)

            def tick(self, state: _Step) -> None:
                nonlocal head_state, tail_state
                k = state.step
                now = state.now
                if head_state != GROUND_DONE:
                    result = player._long_head(
                        state,
                        row,
                        head,
                        mask,
                        note_frames,
                    )
                    if result is not None:
                        w.judge(
                            0,
                            result.grade,
                            result.timing,
                        )
                        if result.grade > 0:
                            player._ground_hit(
                                state,
                                mask,
                                result.grade,
                            )
                            if plays_extra(record):
                                w.sound(start_sound(SOUND["extra"]))
                            w.sound(
                                LoopSound(
                                    pool=LOOP["hold"]["pool"],
                                    cue=LOOP["hold"]["cue"],
                                )
                            )
                        head_state = GROUND_DONE
                    else:
                        head_state = 0
                if tail_state != GROUND_DONE:
                    contact = (
                        state.arcade
                        and now >= note_frames + head.early
                        and contacts.sample(
                            state,
                            mask,
                            mask if now >= tail_start else 0,
                        )
                    )
                    if head.early > now:
                        tail_state = 0
                    elif tail_start <= now:
                        state.hidden_beams |= mask
                        grade = _keep_grade(
                            player._context.config,
                            CONFIG_HOLD_THRESHOLDS,
                            keep.sample(now, bool(contact))
                            if state.arcade and not state.auto
                            else _since_let_go(state, mask),
                        )
                        if grade == 4:
                            state.sustained_lights |= mask
                        held = grade >= 3
                        tick = pending[0] if pending else None
                        if tick is not None and not (
                            now < f32(f32(tick.frames) + player._context.offset)
                        ):
                            if tick.judged:
                                w.judge(
                                    2 if tick.kind == 1 else 1,
                                    grade,
                                    None,
                                )
                            keep.commit()
                            pending.pop(0)
                        if k == tail_sound and held:
                            w.sound(start_sound(SOUND["holdTail"]))
                            w.sound(StopSound())
                        tail_state = (
                            2 if pending and held else 3 if pending else GROUND_DONE
                        )
                    else:
                        tail_state = 0
                if head_state == GROUND_DONE and tail_state == GROUND_DONE:
                    w.model(k, GROUND_MAIN_PART, 0)
                    w.model(k, GROUND_TAIL_PART, 0)
                    w.band("band", k, 3)
                    w.sound(StopSound())
                    self.done = True
                    return
                w.model(
                    k,
                    GROUND_MAIN_PART,
                    1 if head_state != GROUND_DONE else 0,
                )
                w.model(
                    k,
                    GROUND_TAIL_PART,
                    1 if tail_state != GROUND_DONE else 0,
                )
                w.band(
                    "band",
                    k,
                    1
                    if tail_state == 2
                    else (1 if tail_state == 3 else 0) + 1
                    if head_state == GROUND_DONE
                    else 0,
                )

        return Live(object, record)

    def _slide(
        self,
        object: PlayObject,
        record: PlayRecord,
        joints: Sequence[PlayJoint],
    ) -> _Live:
        if not joints:
            raise ValueError(f"SLIDE record {record.index} has no joints")
        player = self
        w = _Writer(self, object, record)
        row = long_head_row(record, self._context.difficulty)
        note_frames = record.start_frames
        head = _ground_checker(
            record,
            self._context.config,
            row,
            self._context.offset,
        )
        tail_start = f32(note_frames + self._context.offset)
        keep = create_keep(tail_start)
        contacts = create_contact_gate()
        gate = f32(
            f32(
                _config_float(
                    self._context.config,
                    CONFIG_SLIDE_WINDOWS
                    + CONFIG_SLIDE_ROW_BYTES * (LANE_COUNT - record.width)
                    + 4,
                )
                + self._context.offset
            )
            + note_frames
        )
        ends = [f32(joint.frames + self._context.offset) for joint in joints]
        modelled = [
            index == len(joints) - 1 or joint.flag != 0
            for index, joint in enumerate(joints)
        ]
        marks = [UNMARKED] * len(joints)
        path = _slide_path(record, joints)
        areas = (
            create_slide_areas(
                record,
                joints,
                self._context.config,
                self._context.offset,
                _K,
            )
            if self._options.surface is not None
            else None
        )
        mask = record.mask
        tails = slide_tail_steps(
            record,
            joints,
            self._context,
            object.spawn,
        )
        pending = list(record.primary_ticks)
        head_state = 0
        tail_state = 0

        class Live(_Live):
            def build(self, step: int) -> None:
                w.model(step, GROUND_MAIN_PART, 0)

            def nominate(self, state: _Step) -> None:
                if head_state != GROUND_DONE:
                    player._nominate(mask, head, note_frames, state)

            def tick(self, state: _Step) -> None:
                nonlocal areas, head_state, tail_state
                k = state.step
                now = state.now
                if head_state != GROUND_DONE:
                    result = player._long_head(
                        state,
                        row,
                        head,
                        mask,
                        note_frames,
                    )
                    if result is not None:
                        w.judge(
                            0,
                            result.grade,
                            result.timing,
                        )
                        if result.grade > 0:
                            player._ground_hit(
                                state,
                                mask,
                                result.grade,
                            )
                            if plays_extra(record):
                                w.sound(start_sound(SOUND["extra"]))
                            w.sound(
                                LoopSound(
                                    pool=LOOP["slide"]["pool"],
                                    cue=LOOP["slide"]["cue"],
                                )
                            )
                        head_state = GROUND_DONE
                    else:
                        head_state = 0
                if tail_state != GROUND_DONE:
                    if player._key_beams is not None and not state.auto:
                        if areas is None:
                            areas = create_slide_areas(
                                record,
                                joints,
                                player._context.config,
                                player._context.offset,
                                _K,
                            )
                    area = areas(now) if areas is not None else None
                    if area is not None and now >= gate:
                        state.hidden_beams |= area[0]
                    contact = (
                        state.arcade
                        and area is not None
                        and contacts.sample(state, area[1], area[0])
                    )
                    if gate > now or now < tail_start:
                        tail_state = 0
                    else:
                        grade = _keep_grade(
                            player._context.config,
                            CONFIG_HOLD_THRESHOLDS,
                            keep.sample(now, bool(contact))
                            if state.arcade and not state.auto
                            else _since_let_go(state, path(now)),
                        )
                        if (
                            state.lights is not None
                            and grade == 4
                            and area is not None
                            and area[0]
                        ):
                            first = (area[0] & -area[0]).bit_length() - 1
                            last = area[0].bit_length() - 1
                            state.sustained_lights |= lane_mask(
                                first,
                                last - first + 1,
                            )
                        held = grade >= 3
                        last_grade = 0
                        tick = pending[0] if pending else None
                        if tick is not None and not (
                            now < f32(f32(tick.frames) + player._context.offset)
                        ):
                            last_grade = grade
                            if tick.judged:
                                w.judge(
                                    2 if tick.kind == 4 else 1,
                                    last_grade,
                                    None,
                                )
                            keep.commit()
                            pending.pop(0)
                        for index, mark in enumerate(marks):
                            if mark < SLIDE_JOINT_RESULTS or ends[index] > now:
                                continue
                            marks[index] = last_grade if modelled[index] else 4
                        for tail_step, last in tails:
                            if tail_step == k and held:
                                w.sound(start_sound(SOUND["slideTail"]))
                                if last:
                                    w.sound(StopSound())
                        tail_state = (
                            2 if pending and held else 3 if pending else GROUND_DONE
                        )
                if head_state == GROUND_DONE and tail_state == GROUND_DONE:
                    w.model(k, GROUND_MAIN_PART, 0)
                    for index, has in enumerate(modelled):
                        if has:
                            w.model(k, slide_joint_part(index), 0)
                    w.band("slide", k, 3)
                    w.sound(StopSound())
                    self.done = True
                    return
                w.model(
                    k,
                    GROUND_MAIN_PART,
                    1 if head_state != GROUND_DONE else 0,
                )
                for index, has in enumerate(modelled):
                    if has:
                        w.model(
                            k,
                            slide_joint_part(index),
                            0 if marks[index] < SLIDE_JOINT_RESULTS else 1,
                        )
                w.band(
                    "slide",
                    k,
                    1
                    if tail_state == 2
                    else (1 if tail_state == 3 else 0) + 1
                    if head_state == GROUND_DONE
                    else 0,
                )

        return Live(object, record)

    @staticmethod
    def _air_parent_frames(
        record: PlayRecord,
        joints: Sequence[PlayJoint],
    ) -> float:
        if record.type_code == 2:
            if not joints:
                raise ValueError("An AIR long note on a SLIDE needs the SLIDE's joints")
            return joints[-1].frames
        if record.type_code == 1:
            return record.end_frames
        if record.type_code in {0, 4, 6, 11}:
            return record.start_frames
        raise ValueError(f"AIR long note on a parent of type {record.type_code}")

    def _air_head(
        self,
        state: _Step,
        windows: _AirWindows,
        note_frames: float,
    ) -> _GradeResult | None:
        delta = f32(state.now - note_frames)
        if state.auto:
            return _GradeResult(4, None) if _settles(windows.checker, delta) else None
        if state.arcade:
            if delta > windows.checker.early:
                state.air_in_use = True
            return windows.manual(delta, state.actions)
        action = _air_action(
            state,
            windows.checker,
            windows.late,
            note_frames,
        )
        if action is not None:
            delta = action.delta
            return _GradeResult(
                grade=windows.grade(delta),
                timing=delta - windows.centre,
            )
        return _GradeResult(0, None) if delta > windows.late else None

    def _air(
        self,
        object: PlayObject,
        record: PlayRecord,
        joints: Sequence[PlayJoint],
    ) -> _Live:
        player = self
        w = _Writer(self, object, record)
        if record.type_code == 2:
            note_ms = joints[-1].time_ms if joints else record.start_time_ms
        elif record.type_code == 1:
            note_ms = record.end_time_ms
        else:
            note_ms = record.start_time_ms
        note_frames = f32(note_ms * _K)
        direction = record.air_direction
        windows = _air_windows(
            self._context.config,
            _air_row(record.type_code, direction),
            self._context.offset,
        )

        class Live(_Live):
            def build(self, step: int) -> None:
                w.model(step, PLAIN_AIR_PART, 0)

            def tick(self, state: _Step) -> None:
                result = player._air_head(state, windows, note_frames)
                if result is None:
                    w.model(state.step, PLAIN_AIR_PART, 1)
                    return
                w.judge(
                    0,
                    result.grade,
                    result.timing,
                    2,
                )
                if result.grade > 0:
                    w.sound(
                        start_sound(
                            SOUND["airUp"]
                            if direction < AIR_UP_DIRECTIONS
                            else SOUND["airDown"]
                        )
                    )
                w.model(state.step, PLAIN_AIR_PART, 0)
                self.done = True

        return Live(object, record)

    def _air_long(
        self,
        object: PlayObject,
        record: PlayRecord,
        slide_kind: bool,
    ) -> _Live:
        player = self
        w = _Writer(self, object, record)
        primary_joints = record.primary_joints
        elements = record.secondary_joints
        note_frames = self._air_parent_frames(record, primary_joints)
        windows = _air_windows(
            self._context.config,
            _air_row(record.type_code, record.air_direction),
            self._context.offset,
        )
        head = windows.checker
        centre = _config_float(
            self._context.config,
            CONFIG_AIR_HOLD_CENTRE,
        )
        hold_start = (
            note_frames if slide_kind else f32(note_frames + self._context.offset)
        )
        keep = create_keep(hold_start)
        element_window = _air_windows(
            self._context.config,
            AIR_ELEMENT_ROW,
            self._context.offset,
        )
        if slide_kind:
            element_indices = [
                index for index, joint in enumerate(elements) if joint.flag != 0
            ]
            element_times = [
                f32(elements[index].time_ms * _K) for index in element_indices
            ]
        else:
            element_indices = list(range(len(elements)))
            element_times = [f32(joint.time_ms * _K) for joint in elements]
            if record.flag_24 != 0:
                element_indices.append(len(element_indices))
                element_times.append(f32(record.air_end_time_ms * _K))
        last_element = len(elements) - 1
        judged = [False] * len(element_times)
        element_part = lambda element, model: element * 2 + model  # noqa: E731
        parts = (
            [
                AIR_SLIDE_HEAD_PART,
                *(
                    part
                    for index in element_indices
                    for part in (
                        element_part(index, 0),
                        element_part(index, 1),
                    )
                ),
            ]
            if slide_kind
            else [
                _AIR_HOLD_BODY,
                AIR_HOLD_PLAIN_PART,
                _AIR_HOLD_BAR,
                _AIR_HOLD_CAP,
                *(
                    part
                    for index in range(len(element_times))
                    for part in (
                        element_part(index, 0),
                        element_part(index, 1),
                    )
                ),
            ]
        )
        element_windows = (
            [
                _air_windows(
                    self._context.config,
                    AIR_ELEMENT_ROW,
                    self._context.offset,
                )
                for _ in element_times
            ]
            if self._options.surface is not None
            else None
        )
        air_eligible = False
        pending = list(record.secondary_ticks)
        element = 0
        head_state = 0
        hold_state = 0

        class Live(_Live):
            def build(self, step: int) -> None:
                for part in parts:
                    w.model(step, part, 0)
                if not slide_kind:
                    w.band("airband", step, 0)
                    w.band("airband", step + 1, 3)

            def tick(self, state: _Step) -> None:
                nonlocal air_eligible, element, head_state, hold_state
                k = state.step
                now = state.now
                if head_state != AIR_DONE:
                    result = player._air_head(
                        state,
                        windows,
                        note_frames,
                    )
                    if result is not None:
                        w.judge(
                            0,
                            result.grade,
                            result.timing,
                            2,
                        )
                        if result.grade > 0:
                            w.sound(start_sound(SOUND["airHead"]))
                            w.sound(
                                LoopSound(
                                    pool=LOOP["air"]["pool"],
                                    cue=LOOP["air"]["cue"],
                                )
                            )
                        head_state = AIR_DONE
                if hold_state != AIR_DONE:
                    t = f32(now - centre)
                    if state.arcade and t >= hold_start + head.early:
                        air_eligible = air_eligible or (
                            not state.air_held
                            or bool(state.actions & (1 << AIR_ELEMENT_ROW))
                        )
                        state.air_in_use = True
                    if f32(hold_start + head.early) > t or hold_start > t:
                        hold_state = 0
                    else:
                        grade = _keep_grade(
                            player._context.config,
                            CONFIG_AIR_HOLD_THRESHOLDS,
                            keep.sample(
                                t,
                                air_eligible and state.air_held,
                            )
                            if state.arcade and not state.auto
                            else _since_air_let_go(state),
                        )
                        hold_state = 3 if grade >= 3 else 4
                        tick = pending[0] if pending else None
                        if tick is not None and t >= f32(
                            f32(tick.frames) + player._context.offset
                        ):
                            if tick.judged:
                                w.judge(1, grade, None, 2)
                            keep.commit()
                            pending.pop(0)
                        if element < len(element_times):
                            time = element_times[element]
                            delta = f32(now - time)
                            if not state.auto and (
                                element_windows is not None
                                or player._options.touch_mode
                            ):
                                chosen = (
                                    element_windows[element]
                                    if element_windows is not None
                                    else element_window
                                )
                                action = player._air_head(
                                    state,
                                    chosen,
                                    time,
                                )
                            else:
                                action = (
                                    _GradeResult(grade, None)
                                    if _settles(
                                        element_window.checker,
                                        delta,
                                    )
                                    else None
                                )
                            if action is not None:
                                final = (
                                    element_indices[element] == last_element
                                    if slide_kind
                                    else element == len(element_times) - 1
                                )
                                w.judge(
                                    2 if final else 1,
                                    action.grade,
                                    action.timing,
                                    2,
                                    True,
                                )
                                if action.grade > 0:
                                    w.sound(start_sound(SOUND["airElement"]))
                                judged[element] = True
                                element += 1
                        if not pending and element == len(element_times):
                            hold_state = AIR_DONE
                            w.sound(StopSound())
                if head_state == AIR_DONE and hold_state == AIR_DONE:
                    for part in parts:
                        w.model(k, part, 0)
                    w.band("airband", k, 3)
                    self.done = True
                    return
                if slide_kind:
                    w.model(
                        k,
                        AIR_SLIDE_HEAD_PART,
                        1 if head_state != AIR_DONE else 0,
                    )
                    for index, element_index in enumerate(element_indices):
                        w.model(
                            k,
                            element_part(element_index, 0),
                            0 if judged[index] else 1,
                        )
                        w.model(
                            k,
                            element_part(element_index, 1),
                            0 if judged[index] else 1,
                        )
                else:
                    w.model(k, AIR_HOLD_PLAIN_PART, 1)
                    w.model(
                        k,
                        _AIR_HOLD_BODY,
                        1 if head_state != AIR_DONE else 0,
                    )
                    for index, done in enumerate(judged):
                        w.model(
                            k,
                            element_part(index, 0),
                            0 if done else 1,
                        )
                        w.model(
                            k,
                            element_part(index, 1),
                            0 if done else 1,
                        )
                    w.model(k, _AIR_HOLD_CAP, 1)
                    w.model(k, _AIR_HOLD_BAR, 1)
                w.band(
                    "airband",
                    k,
                    1 if hold_state == 3 else 2 if hold_state == 4 else 0,
                )

        return Live(object, record)

    def _ladder(self, object: PlayObject, record: PlayRecord) -> _Live:
        player = self
        w = _Writer(self, object, record)
        joints = record.primary_joints
        if not joints:
            raise ValueError(f"AIR LADDER record {record.index} has no joints")
        end_frames = joints[-1].frames
        times = [sample.frames for sample in record.samples]
        windows = _air_windows(
            self._context.config,
            LADDER_ROW,
            self._context.offset,
        )
        sample_windows = (
            [
                _air_windows(
                    self._context.config,
                    LADDER_ROW,
                    self._context.offset,
                )
                for _ in times
            ]
            if self._options.surface is not None
            else None
        )
        judged = [False] * len(times)
        remaining = len(times)

        class Live(_Live):
            def build(self, step: int) -> None:
                for part in range(len(times)):
                    w.model(step, part, 0)

            def tick(self, state: _Step) -> None:
                nonlocal remaining
                k = state.step
                now = state.now
                for element_index, time in enumerate(times):
                    if judged[element_index]:
                        continue
                    delta = f32(now - time)
                    raised = (
                        state.auto
                        or state.air_held
                        or state.air_released > f32(time + windows.checker.early)
                    )
                    grade = -1
                    if not state.auto and (
                        sample_windows is not None or player._options.touch_mode
                    ):
                        chosen = (
                            sample_windows[element_index]
                            if sample_windows is not None
                            else windows
                        )
                        result = player._air_head(
                            state,
                            chosen,
                            time,
                        )
                        if result is not None:
                            grade = result.grade
                    elif raised and _settles(windows.checker, delta):
                        grade = 4
                    elif delta > windows.late:
                        grade = 0
                    if grade < 0:
                        continue
                    judged[element_index] = True
                    remaining -= 1
                    w.judge(1, grade, None)
                    if grade > 0:
                        w.sound(start_sound(SOUND["ladderElement"]))
                if not remaining and not (end_frames > now):
                    for part in range(len(times)):
                        w.model(k, part, 0)
                    w.band("airband", k, 3)
                    self.done = True
                    return
                for part, done in enumerate(judged):
                    w.model(k, part, 0 if done else 1)
                w.band("airband", k, 0)

        return Live(object, record)

    def _build(self, object: PlayObject) -> _Live:
        record = self._score.records[object.record]
        if object.class_name in {"TapNote", "CharaTapNote", "MineNote"}:
            return self._tap_like(object, record, False)
        if object.class_name == "FlickNote":
            return self._tap_like(object, record, True)
        if object.class_name == "HoldNote":
            return self._hold(object, record)
        if object.class_name == "SlideNote":
            return self._slide(object, record, record.primary_joints)
        if object.class_name == "AirNote":
            return self._air(object, record, record.primary_joints)
        if object.class_name == "AirHoldNote":
            return self._air_long(object, record, False)
        if object.class_name == "AirSlideNote":
            return self._air_long(object, record, True)
        if object.class_name == "AirLadderNote":
            return self._ladder(object, record)
        raise UnsupportedNoteClassError(object.class_name, object.record)

    def _sample_slider(
        self,
        touch: int,
        frames: float,
        presses: list[PlayPress],
    ) -> None:
        next_front, next_rear = lane_rows(touch)
        lanes = (next_front & ~self._front) | (next_rear & ~self._rear)
        self._front = next_front
        self._rear = next_rear
        if lanes:
            presses.append(PlayPress(frames, lanes))

    @staticmethod
    def _event_frames(event: Any) -> float:
        if isinstance(event, Mapping):
            return float(event["frames"])
        return float(event.frames)

    @staticmethod
    def _event_kind(event: Any) -> str:
        if isinstance(event, Mapping):
            if "beams" in event:
                return "surface"
            if "flick" in event:
                return "flick"
            return "control"
        if isinstance(event, PlaySurfaceInput) or hasattr(event, "beams"):
            return "surface"
        if isinstance(event, PlayFlickInput) or hasattr(event, "flick"):
            return "flick"
        return "control"

    def _run(self, k: int, auto: bool) -> None:
        now = step_frames(k)
        presses: list[PlayPress] = []
        flicks: list[PlayPress] | None = None
        air_actions: list[float] = []
        taken = 0
        while taken < len(self._queue) and (
            auto or self._event_frames(self._queue[taken]) <= now
        ):
            event = self._queue[taken]
            taken += 1
            if auto:
                continue
            kind = self._event_kind(event)
            if kind == "surface":
                self._surface = PlaySurfaceInput(
                    self._event_frames(event),
                    int(_event_field(event, "touch", 0)),
                    int(_event_field(event, "beams", 0)),
                    int(
                        event.get("blocked_beams", event.get("blockedBeams", 0))
                        if isinstance(event, Mapping)
                        else getattr(
                            event,
                            "blocked_beams",
                            getattr(event, "blockedBeams", 0),
                        )
                    ),
                )
                continue
            if kind == "flick":
                frames = self._event_frames(event)
                flick = int(_event_field(event, "flick", 0))
                stroke = int(_event_field(event, "stroke", 0))
                if flicks is None:
                    flicks = []
                flicks.append(
                    PlayPress(
                        frames=frames,
                        lanes=flick,
                        stroke=stroke,
                    )
                )
                continue
            air = bool(_event_field(event, "air", False))
            down = bool(_event_field(event, "down", False))
            frames = self._event_frames(event)
            if air:
                if down:
                    self._air_held = True
                    air_actions.append(frames)
                else:
                    self._air_held = False
                    self._air_released = frames
                continue
            lanes = int(_event_field(event, "lanes", 0)) & ALL_LANES
            stroke_value = _event_field(event, "stroke", None)
            stroke = int(stroke_value) if stroke_value is not None else None
            if down:
                self._held |= lanes
                presses.append(
                    PlayPress(
                        frames=frames,
                        lanes=lanes,
                        stroke=stroke,
                    )
                )
            else:
                for lane in _bits(self._held & lanes):
                    self._released[lane] = frames
                self._held &= ~lanes
        if taken:
            del self._queue[:taken]
        previous_front = self._current.used_front if self._current else 0
        previous_rear = self._current.used_rear if self._current else 0
        actions = 0
        if self._arcade and not auto:
            self._sample_slider(self._surface.touch, now, presses)
            self._held = self._front | self._rear
            actions = self._sensor(
                self._surface,
                air_in_use=(
                    self._current.air_in_use if self._current is not None else False
                ),
            )
            if self._air_held and not (actions & 128):
                self._air_released = now
            self._air_held = bool(actions & 128)
        current = _Step(
            arcade=self._arcade,
            lights=(self._slider_lights if self._arcade and not auto else None),
            sustained_lights=0,
            hidden_beams=0,
            air_in_use=False,
            actions=actions,
            owners=self._owners,
            step=k,
            now=now,
            auto=auto,
            presses=presses,
            flicks=flicks,
            air_actions=air_actions,
            held=self._held,
            air_held=self._air_held,
            released=self._released,
            air_released=self._air_released,
            front=self._front,
            rear=self._rear,
            previous_front=previous_front,
            previous_rear=previous_rear,
        )
        self._current = current
        if self._arcade and presses:
            for lane in range(LANE_COUNT):
                self._owners[lane] = 0x7FFFFFFF
            for live in self._lives:
                if k >= live.object.spawn + ACTIVE_AFTER:
                    live.nominate(current)
        for live in self._lives:
            if k >= live.object.spawn + ACTIVE_AFTER:
                live.tick(current)
        self._lives = [live for live in self._lives if not live.done]
        while self._next < len(self._objects) and self._objects[self._next].spawn <= k:
            live = self._build(self._objects[self._next])
            self._next += 1
            _output_call(self._output, "spawn", live.object)
            live.build(k)
            self._lives.append(live)
        if current.lights is not None:
            current.lights.step(
                k,
                self._held,
                current.sustained_lights,
            )
        if not auto and self._key_beams is not None:
            self._key_beams.update(
                k,
                self._held,
                current.hidden_beams,
            )
        _output_call(self._output, "end_step", k)


def create_player(
    *,
    score: PlayScore,
    objects: Sequence[PlayObject],
    context: PlayContext,
    output: Any,
    options: PlayerOptions | None = None,
) -> Player:
    """构造一张谱面的交互 Player。"""
    return Player(
        score=score,
        objects=objects,
        context=context,
        output=output,
        options=options or PlayerOptions(),
    )


__all__ = [
    "Judgment",
    "PlayControlInput",
    "PlayFlickInput",
    "PlaySurfaceInput",
    "Player",
    "PlayerInput",
    "PlayerOptions",
    "PlayerOutput",
    "create_player",
]
