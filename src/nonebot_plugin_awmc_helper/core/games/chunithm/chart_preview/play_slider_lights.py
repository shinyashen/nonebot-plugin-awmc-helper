"""落雪 ``chart/play/sliderLights.ts`` 的 slider LED 帧状态。"""

from __future__ import annotations

import struct
from collections.abc import Callable

from .play_input import LANE_COUNT

LIGHT_COUNT = LANE_COUNT * 2 - 1
STEPS_PER_LIGHT_UPDATE = 4
PUSH_LOOP_END = 29
SliderLightOutput = Callable[[bytearray], None]


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _bits(value: int):
    while value:
        yield (value & -value).bit_length() - 1
        value &= value - 1


class SliderLights:
    def __init__(
        self,
        write: SliderLightOutput,
        divider_row: int,
    ) -> None:
        self._write = write
        self._rgb = bytearray(LIGHT_COUNT * 3)
        self._frames = [0.0] * LANE_COUNT
        self._groups: list[tuple[int, bool]] = []
        self._white = 0
        self._success = 0
        self._mine = 0
        self._dirty = False
        self._frame_ready = False
        self._set_dividers(divider_row)
        self.reset()

    def _set_dividers(self, row: int) -> None:
        lanes_per_division = LANE_COUNT >> row
        if lanes_per_division <= 0:
            raise ValueError("Slider divider row spans no lanes")
        for lane in range(1, LANE_COUNT):
            offset = (lane * 2 - 1) * 3
            divider = lane % lanes_per_division == 0
            self._rgb[offset] = 255
            self._rgb[offset + 1] = 0 if divider else 255
            self._rgb[offset + 2] = 255 if divider else 0

    def _sample(self, advance: float) -> None:
        active = self._white | self._success | self._mine
        for lane in range(LANE_COUNT):
            bit = 1 << lane
            offset = lane * 6
            if not active & bit:
                self._rgb[offset] = 255
                self._rgb[offset + 1] = 255
                self._rgb[offset + 2] = 0
                continue
            frame = _f32((self._frames[lane] + advance) % PUSH_LOOP_END)
            self._frames[lane] = frame
            mix = frame / 14.0 if frame <= 14.0 else (PUSH_LOOP_END - frame) / 15.0
            if self._mine & bit:
                self._rgb[offset] = 0
                self._rgb[offset + 1] = int(255 * mix)
                self._rgb[offset + 2] = 255
            elif self._success & bit:
                self._rgb[offset] = 255
                self._rgb[offset + 1] = int(164 * mix)
                self._rgb[offset + 2] = int(128 + 127 * mix)
            else:
                alpha = int(255 - 127 * mix)
                blended_alpha = int(255 - alpha + (alpha * alpha) / 255)
                self._rgb[offset] = blended_alpha
                self._rgb[offset + 1] = blended_alpha
                self._rgb[offset + 2] = int((alpha * blended_alpha) / 255)

    def reset(self, touched: int = 0) -> None:
        self._groups = []
        self._white = touched
        self._success = 0
        self._mine = 0
        self._frames = [0.0] * LANE_COUNT
        self._dirty = False
        self._frame_ready = False
        self._sample(0.0)
        self._write(self._rgb)

    def hit(self, lanes: int, is_mine: bool) -> None:
        self._groups = [group for group in self._groups if not group[0] & lanes]
        self._groups.append((lanes, is_mine))

    def step(
        self,
        step: int,
        touched: int,
        sustained: int,
    ) -> None:
        next_success = sustained
        next_mine = 0
        retained: list[tuple[int, bool]] = []
        for lanes, is_mine in reversed(self._groups):
            if not lanes & touched:
                continue
            retained.append((lanes, is_mine))
            if is_mine:
                next_mine |= lanes
            else:
                next_success |= lanes
        self._groups = list(reversed(retained))
        next_success &= ~next_mine
        next_white = touched & ~(next_success | next_mine)
        changed = (
            (next_white ^ self._white)
            | (next_mine ^ self._mine)
            | (next_success ^ self._success)
        )
        for lane in _bits(changed):
            self._frames[lane] = 0.0
        self._white = next_white
        self._success = next_success
        self._mine = next_mine
        self._dirty = self._dirty or bool(changed)
        phase = step % STEPS_PER_LIGHT_UPDATE
        if phase == 0 and (self._dirty or self._white or self._success or self._mine):
            self._sample(0.5)
            self._dirty = False
            self._frame_ready = True
        elif phase == 2 and self._frame_ready:
            self._frame_ready = False
            self._write(self._rgb)

    def select_divider(self, row: int) -> None:
        self._set_dividers(row)
        self._write(self._rgb)


def create_slider_lights(
    write: SliderLightOutput,
    divider_row: int,
) -> SliderLights:
    return SliderLights(write, divider_row)


__all__ = [
    "LIGHT_COUNT",
    "PUSH_LOOP_END",
    "STEPS_PER_LIGHT_UPDATE",
    "SliderLightOutput",
    "SliderLights",
    "create_slider_lights",
]
