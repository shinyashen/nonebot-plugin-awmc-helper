"""落雪 ``chart/play/arcadeJudgment.ts`` 的实体输入判据。"""

from __future__ import annotations

import math
import struct
from typing import Protocol
from dataclasses import dataclass
from collections.abc import Callable, Sequence

from .play_input import LANE_COUNT, AIR_BEAM_COUNT, SurfaceSample
from .judge_timing import JudgeTimingConfig


def _config_data(config: JudgeTimingConfig | bytes) -> bytes:
    return config.data if isinstance(config, JudgeTimingConfig) else config


def _i32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<i", data, offset)[0]


def _f32(data: bytes, offset: int) -> float:
    return struct.unpack_from("<f", data, offset)[0]


def _hand_height(mask: int, previous: int) -> int:
    """JP 2.50 C521C0 的手高映射；离开传感器栈时保留出栈方向。"""
    if mask == 0:
        return 215 if previous >= 140 else 65
    if mask & 5 == 1 and not mask & 0x38:
        return 95 if mask & 2 else 75
    if not mask & 15 and mask & 32:
        return 185 if mask & 16 else 205
    total = 0
    count = 0
    for index in range(AIR_BEAM_COUNT):
        if mask & (1 << index):
            total += index
            count += 1
    return 90 + math.floor((total / count) * 20)


class AirSensor:
    def __init__(self, config: JudgeTimingConfig | bytes) -> None:
        data = _config_data(config)

        def integer(index: int) -> int:
            return _i32(data, 4 * (1 + index))

        self._rows = tuple(
            (
                integer(18 + row * 4),
                integer(18 + row * 4 + 1),
                integer(18 + row * 4 + 2),
                integer(18 + row * 4 + 3),
            )
            for row in range(7)
        )
        self._history_log = integer(14)
        self._threshold = integer(15)
        self._in_low = integer(17)
        self._in_high = integer(16)
        self._changes = [0] * max(1, *(row[0] for row in self._rows))
        self._history = [0] * max(1, self._history_log)
        self._counts = [0] * AIR_BEAM_COUNT
        self._stale = 0
        self._height = 65
        self._cursor = 0
        self._position = 0
        self._last_beam = 0
        self._gap = 0

    def sample(
        self,
        sample: SurfaceSample,
        *,
        air_in_use: bool,
    ) -> int:
        beams = sample.beams
        blocked_beams = sample.blocked_beams
        for index in range(AIR_BEAM_COUNT):
            bit = 1 << index
            if self._counts[index] < self._threshold:
                self._stale &= ~bit
            elif not air_in_use:
                self._stale |= bit
            self._counts[index] += int(bool(beams & bit)) - int(
                bool(self._history[self._position] & bit)
            )
        self._history[self._position] = beams
        self._position = (self._position + 1) % len(self._history)
        active = beams & ~self._stale
        height_sample = active
        if active:
            lower = min(self._last_beam, active)
            upper = max(self._last_beam, active)
            if (
                lower != 0
                and lower & (lower - 1) == 0
                and upper == lower << 2
                and blocked_beams & (lower << 1)
                and self._gap < len(self._changes)
            ):
                height_sample = lower << 1
            self._last_beam = active
            self._gap = 0
        else:
            self._gap += 1
        next_height = _hand_height(height_sample, self._height)
        delta = next_height - self._height
        self._changes[self._cursor] = 0 if abs(delta) > 50 else delta
        self._height = next_height
        actions = 0
        for index, (log, absolute, up_limit, down_limit) in enumerate(self._rows):
            up = 0
            down = 0
            for offset in range(log):
                change = self._changes[
                    (self._cursor + len(self._changes) - offset) % len(self._changes)
                ]
                if change > 0:
                    up += change
                else:
                    down -= change
            if up + down >= absolute or up >= up_limit or down >= down_limit:
                actions |= 1 << index
        self._cursor = (self._cursor + 1) % len(self._changes)
        in_stack = self._in_low <= self._height <= self._in_high
        return actions | (128 if in_stack else 0)


def create_air_sensor(
    config: JudgeTimingConfig | bytes,
) -> Callable[..., int]:
    sensor = AirSensor(config)

    def sample(
        value: SurfaceSample,
        air_in_use: bool = False,
    ) -> int:
        return sensor.sample(value, air_in_use=air_in_use)

    return sample


@dataclass(slots=True)
class SlideArea:
    """SLIDE 一条分段的 TRIG/AREA 时间窗。"""

    lane: int
    enter: float
    open: float
    close: float
    leave: float


@dataclass(slots=True)
class _SlidePoint:
    time: float
    lane: int
    end: int
    pad: float
    windows: tuple[float, ...]


def create_slide_areas(
    record,
    joints: Sequence,
    config: JudgeTimingConfig | bytes,
    offset: float,
    frames_per_ms: float,
) -> Callable[[float], tuple[int, int]]:
    """复刻 ``arcadeJudgment.ts::createSlideAreas`` 的 C444B0 触发/保持区。

    返回 ``(active, trigger)`` 位图：``trigger`` 是分段扫过的 lanes，``active``
    是该时刻仍由窗口保持的 lanes。
    """
    data = _config_data(config)

    def point(time: float, lane: int, width: int) -> _SlidePoint:
        at = 0x730 + 20 * (LANE_COUNT - width)
        return _SlidePoint(
            time=time,
            lane=lane,
            end=lane + width,
            pad=(_f32(data, at) - width) / 2.0,
            windows=tuple(
                _f32(data, at + 4 + index * 4) + offset for index in range(4)
            ),
        )

    a = point(
        record.start_time_ms * frames_per_ms,
        record.lane,
        record.width,
    )
    areas: list[SlideArea] = []
    for joint in joints:
        b = point(
            joint.time_ms * frames_per_ms,
            joint.lane,
            joint.width,
        )
        for lane in range(
            max(0, min(a.lane, b.lane)),
            min(LANE_COUNT, max(a.end, b.end)),
        ):

            def crossing(left: bool) -> float:
                x = lane + 0.5
                d1 = abs(x - (a.lane - a.pad if left else a.end + a.pad))
                d2 = abs(x - (b.lane - b.pad if left else b.end + b.pad))
                return d1 / (d1 + d2)

            entry = 0.0 if a.lane <= lane < a.end else crossing(lane < a.lane)
            exit_value = 1.0 if b.lane <= lane < b.end else crossing(lane < b.lane)

            def bound(index: int, t: float) -> float:
                return (a.time + a.windows[index]) * (1.0 - t) + (
                    b.time + b.windows[index]
                ) * t

            areas.append(
                SlideArea(
                    lane=lane,
                    enter=bound(0, entry),
                    open=bound(1, entry),
                    close=bound(2, exit_value),
                    leave=bound(3, exit_value),
                )
            )
        a = b

    def sample(time: float) -> tuple[int, int]:
        active = 0
        trigger = 0
        for area in areas:
            if time < area.enter or time > area.leave:
                continue
            trigger |= 1 << area.lane
            if area.open <= time <= area.close:
                active |= 1 << area.lane
        return active, trigger

    return sample


@dataclass(slots=True)
class _SlashTrack:
    min: float = math.inf
    max: float = -math.inf
    edge: int = 0


def create_slash(
    lane: int,
    width: int,
    config: JudgeTimingConfig | bytes,
) -> Callable[[int, int], bool]:
    """C444B0 的接触中心与各电极行极差判据。"""
    data = _config_data(config)
    row = LANE_COUNT - width
    reach = _i32(data, 4 * (47 + row))
    move = _f32(data, 0x4D0 + 4 * row)
    first = max(0, lane)
    end = min(LANE_COUNT, lane + width)
    pad = math.trunc((reach - (end - first) + 1) / 2)
    low = max(0, first - pad)
    high = min(LANE_COUNT, end + pad)
    tracks = [_SlashTrack(), _SlashTrack(), _SlashTrack()]

    def sample(front: int, rear: int) -> bool:
        moved = False
        combined = front | rear
        for index, mask in enumerate((combined, front, rear)):
            track = tracks[index]
            total = 0
            count = 0
            for lane_index in range(low, high):
                if mask & (1 << lane_index):
                    total += lane_index
                    count += 1
            if count:
                centre = total / count + 0.5
                track.edge = (
                    -1
                    if first == 0 and combined & 1
                    else 1
                    if end == LANE_COUNT and combined & 0x8000
                    else 0
                )
            elif track.edge:
                centre = -0.5 if track.edge == -1 else LANE_COUNT + 0.5
                track.edge = 0
            else:
                continue
            track.min = min(track.min, centre)
            track.max = max(track.max, centre)
            if track.max - track.min >= move:
                moved = True
        return moved

    return sample


class KeepJudge:
    """KEEP 按前一计分 tick 以来最长断触时间判级。"""

    def __init__(self, start: float) -> None:
        self._last_contact = start
        self._worst = 0.0
        self._gap = 0.0
        self._contacted = False

    def sample(self, now: float, down: bool) -> float:
        if down:
            self._last_contact = now
            self._contacted = True
        self._gap = now - self._last_contact
        self._worst = max(self._worst, self._gap)
        return self._worst if self._contacted else math.inf

    def commit(self) -> None:
        self._worst = self._gap


def create_keep(start: float) -> KeepJudge:
    return KeepJudge(start)


@dataclass(slots=True)
class GroundContacts:
    front: int
    rear: int
    previous_front: int
    previous_rear: int
    used_front: int = 0
    used_rear: int = 0


class GroundContactsLike(Protocol):
    front: int
    rear: int
    previous_front: int
    previous_rear: int
    used_front: int
    used_rear: int


class ContactGate:
    """长条可继承前一 step 被另一长条使用的同一电极。"""

    def __init__(self) -> None:
        self._eligible_front = 0
        self._eligible_rear = 0

    def sample(
        self,
        contacts: GroundContactsLike,
        trigger: int,
        active: int,
    ) -> bool:
        inherited = (contacts.front & contacts.previous_front) | (
            contacts.rear & contacts.previous_rear
        )
        self._eligible_front = trigger & (
            self._eligible_front
            | (~contacts.front & ~inherited)
            | (contacts.front & inherited)
        )
        self._eligible_rear = trigger & (
            self._eligible_rear
            | (~contacts.rear & ~inherited)
            | (contacts.rear & inherited)
        )
        front = active & contacts.front & self._eligible_front
        rear = active & contacts.rear & self._eligible_rear
        contacts.used_front |= front
        contacts.used_rear |= rear
        return bool(front | rear)


def create_contact_gate() -> ContactGate:
    return ContactGate()


__all__ = [
    "AirSensor",
    "ContactGate",
    "GroundContacts",
    "KeepJudge",
    "SlideArea",
    "create_air_sensor",
    "create_contact_gate",
    "create_keep",
    "create_slash",
    "create_slide_areas",
]
