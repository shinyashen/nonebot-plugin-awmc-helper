"""落雪 ``chart/play/keyBeams.ts`` 的 lane 动画 beam 状态。"""

from __future__ import annotations

from collections.abc import Callable

from .play_input import LANE_COUNT

HIDDEN = -1
EMPTY_TOUCH = 3
GRADE_DISPLAY = (HIDDEN, 2, 1, 0, 0)
KeyBeamOutput = Callable[[int, int | None, int], None]


def _bits(value: int):
    while value:
        yield (value & -value).bit_length() - 1
        value &= value - 1


class KeyBeams:
    def __init__(self, write: KeyBeamOutput) -> None:
        self._write = write
        self._groups: list[tuple[int, int]] = []
        self._shown = [HIDDEN] * LANE_COUNT

    def hit(self, lanes: int, grade: int) -> None:
        if grade < 0 or grade >= len(GRADE_DISPLAY):
            raise ValueError("Key beam grade must be between 0 and 4")
        self._groups = [group for group in self._groups if not group[0] & lanes]
        self._groups.append((lanes, GRADE_DISPLAY[grade]))

    def update(self, step: int, touched: int, hidden: int) -> None:
        next_display = [HIDDEN] * LANE_COUNT
        for lane in _bits(touched):
            next_display[lane] = EMPTY_TOUCH
        retained: list[tuple[int, int]] = []
        for lanes, display in reversed(self._groups):
            if not lanes & touched:
                continue
            retained.append((lanes, display))
            for lane in _bits(lanes):
                next_display[lane] = display
        self._groups = list(reversed(retained))
        for lane in range(LANE_COUNT):
            display = HIDDEN if hidden & (1 << lane) else next_display[lane]
            if display == self._shown[lane]:
                continue
            self._shown[lane] = display
            self._write(
                lane,
                None if display == HIDDEN else display,
                step,
            )


def create_key_beams(write: KeyBeamOutput) -> KeyBeams:
    return KeyBeams(write)


__all__ = [
    "EMPTY_TOUCH",
    "GRADE_DISPLAY",
    "HIDDEN",
    "KeyBeamOutput",
    "KeyBeams",
    "create_key_beams",
]
