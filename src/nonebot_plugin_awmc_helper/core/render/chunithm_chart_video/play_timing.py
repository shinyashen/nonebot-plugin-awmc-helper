"""落雪页面 play timing 选项与秒换算语义。"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass

from .notes_tables import TIMING_ROWS, play_timing_for_row_index

DEFAULT_PLAY_TIMING_ROW = 20


@dataclass(frozen=True, slots=True)
class PlayTimingOption:
    value: str
    label: str


PLAY_TIMING_OPTIONS: tuple[PlayTimingOption, ...] = tuple(
    PlayTimingOption(
        str(index),
        f"+{value:.1f}" if value > 0 else f"{value:.1f}",
    )
    for index, value in enumerate(TIMING_ROWS)
)


def play_timing_seconds(row: int) -> float:
    """把原生 60Hz 设置帧偏移转换为音频时钟秒数。"""
    if (
        isinstance(row, bool)
        or not isinstance(row, (int, float))
        or not math.isfinite(row)
        or not float(row).is_integer()
        or not 0 <= int(row) < len(TIMING_ROWS)
    ):
        raise ValueError("Invalid play timing option")
    frames = struct.unpack(
        "<f",
        struct.pack("<f", play_timing_for_row_index(int(row))),
    )[0]
    return frames / 60


__all__ = [
    "DEFAULT_PLAY_TIMING_ROW",
    "PLAY_TIMING_OPTIONS",
    "PlayTimingOption",
    "play_timing_seconds",
]
