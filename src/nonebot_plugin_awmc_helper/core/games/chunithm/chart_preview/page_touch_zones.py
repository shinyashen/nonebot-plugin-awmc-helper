"""落雪页面层 ``input/touchZones.ts`` 的地面/AIR 触摸投影与手势。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from collections.abc import Sequence

from .play_input import (
    LANE_COUNT,
    AIR_BEAM_COUNT,
    ButtonHold,
    FlickChange,
    ControlChange,
)
from .page_controls import NO_HOLD, Controls

GROUND_HEIGHT = {"min": 8, "default": 17, "max": 45}
AIR_TOP = 0.04
AIR_TRAVEL = 25.0 / 255.0
LANE_WIDTH = 4


def ground_boundary(percent: float) -> float:
    return 1.0 - percent / 100.0


class GroundRow:
    def __init__(self, values: tuple[float, float, float, float]) -> None:
        self._sx, self._x0, self._sw, self._w0 = values

    def x_at(self, lane: float) -> float:
        wx = (lane - LANE_COUNT / 2.0) * LANE_WIDTH
        return ((self._sx * wx + self._x0) / (self._sw * wx + self._w0) + 1.0) / 2.0

    def lane_at(self, x: float) -> int:
        nx = 2.0 * x - 1.0
        wx = (nx * self._w0 - self._x0) / (self._sx - nx * self._sw)
        return min(
            LANE_COUNT - 1,
            max(0, math.floor(wx / LANE_WIDTH + LANE_COUNT / 2.0)),
        )


def ground_row(m: Sequence[float], y: float) -> GroundRow:
    ny = 1.0 - 2.0 * y
    depth = m[6] - ny * m[14]
    z0 = (ny * m[15] - m[7]) / depth
    dz = (ny * m[12] - m[4]) / depth
    sx = m[0] + m[2] * dz
    x0 = m[3] + m[2] * z0
    sw = m[12] + m[14] * dz
    w0 = m[15] + m[14] * z0
    return GroundRow((sx, x0, sw, w0))


@dataclass(frozen=True, slots=True)
class TouchPosition:
    lane: int | None = None
    beam: int | None = None
    x: float | None = None
    lane_width: float | None = None
    height: float | None = None


def touch_position(
    m: Sequence[float],
    x: float,
    y: float,
    ground_percent: float,
) -> TouchPosition | None:
    if x < 0.0 or x > 1.0 or y < AIR_TOP or y > 1.0:
        return None
    boundary = ground_boundary(ground_percent)
    if y < boundary:
        height = (boundary - y) / (boundary - AIR_TOP)
        return TouchPosition(
            beam=min(AIR_BEAM_COUNT - 1, math.floor(height * AIR_BEAM_COUNT)),
            height=height,
        )
    row = ground_row(m, y)
    lane = row.lane_at(x)
    return TouchPosition(
        lane=lane,
        x=x,
        lane_width=row.x_at(lane + 1) - row.x_at(lane),
    )


@dataclass(slots=True)
class _GroundFinger:
    lane: int
    x: float
    origin_x: float
    stroke: int


@dataclass(slots=True)
class _BeamFinger:
    beam: int
    height: float


_Finger = _GroundFinger | _BeamFinger | None


class TouchGestures:
    def __init__(self, held: Controls) -> None:
        self._held = held
        self._fingers: dict[int, _Finger] = {}
        self._next_stroke = 0

    def start(self, identifier: int) -> None:
        self._fingers[identifier] = None

    def move(
        self,
        identifier: int,
        point: TouchPosition | None,
    ) -> list[ControlChange]:
        if identifier not in self._fingers:
            return []
        previous = self._fingers[identifier]
        if point is None:
            self._fingers[identifier] = None
            return self._held.hold(identifier, NO_HOLD)
        if point.beam is not None and point.height is not None:
            last = previous if isinstance(previous, _BeamFinger) else None
            moved = (
                last is not None
                and last.beam != point.beam
                and abs(point.height - last.height) >= AIR_TRAVEL
            )
            if last is None or moved:
                self._fingers[identifier] = _BeamFinger(
                    point.beam,
                    point.height,
                )
            return self._held.hold(
                identifier,
                ButtonHold(0, True),
                None,
                moved,
            )
        assert point.lane is not None
        assert point.x is not None
        assert point.lane_width is not None
        if not isinstance(previous, _GroundFinger):
            self._next_stroke += 1
            stroke = self._next_stroke
            self._fingers[identifier] = _GroundFinger(
                lane=point.lane,
                x=point.x,
                origin_x=point.x,
                stroke=stroke,
            )
            return self._held.hold(
                identifier,
                ButtonHold(1 << point.lane, False),
                stroke,
                bool(
                    isinstance(previous, _BeamFinger) and previous.height >= AIR_TRAVEL
                ),
            )
        if (point.x - previous.x) * (previous.x - previous.origin_x) < 0.0:
            previous.origin_x = previous.x
        changes = self._held.hold(
            identifier,
            ButtonHold(1 << point.lane, False),
            previous.stroke,
        )
        if abs(point.x - previous.origin_x) >= point.lane_width / 2.0:
            low = min(point.lane, previous.lane)
            high = max(point.lane, previous.lane)
            changes.append(
                FlickChange(
                    flick=(2 << high) - (1 << low),
                    stroke=previous.stroke,
                )
            )
            previous.origin_x = point.x
        previous.lane = point.lane
        previous.x = point.x
        return changes

    def end(self, identifier: int) -> list[ControlChange]:
        self._fingers.pop(identifier, None)
        return self._held.hold(identifier, NO_HOLD)

    def clear(self) -> None:
        self._fingers.clear()


def create_touch_gestures(held: Controls) -> TouchGestures:
    return TouchGestures(held)


__all__ = [
    "AIR_TOP",
    "AIR_TRAVEL",
    "GROUND_HEIGHT",
    "GroundRow",
    "TouchGestures",
    "TouchPosition",
    "create_touch_gestures",
    "ground_boundary",
    "ground_row",
    "touch_position",
]
