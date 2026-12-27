"""落雪 ``chart/play/input.ts`` 的地面触控与 AIR 光束输入布局。"""

from __future__ import annotations

from dataclasses import dataclass

LANE_COUNT = 16
AIR_BEAM_COUNT = 6


@dataclass(frozen=True, slots=True)
class SurfaceSample:
    """位图输入；2n/2n+1 分别表示 lane n 的前/后触控。"""

    touch: int
    beams: int
    blocked_beams: int = 0


@dataclass(frozen=True, slots=True)
class ButtonHold:
    lanes: int
    air: bool


@dataclass(frozen=True, slots=True)
class ButtonChange:
    """地面按钮/控制器的一次按下或松开；stroke 标识连续手指接触。"""

    lanes: int
    air: bool
    down: bool
    stroke: int | None = None


@dataclass(frozen=True, slots=True)
class FlickChange:
    """一次 flick 划动。"""

    flick: int
    stroke: int


ControlChange = ButtonChange | FlickChange


def lane_rows(touch: int) -> tuple[int, int]:
    """把前后交错的 32-bit 触控拆成两条 16-lane 位图。"""
    front = 0
    rear = 0
    for lane in range(LANE_COUNT):
        front |= ((touch >> (2 * lane)) & 1) << lane
        rear |= ((touch >> (2 * lane + 1)) & 1) << lane
    return front, rear


__all__ = [
    "AIR_BEAM_COUNT",
    "LANE_COUNT",
    "ButtonChange",
    "ButtonHold",
    "ControlChange",
    "FlickChange",
    "SurfaceSample",
    "lane_rows",
]
