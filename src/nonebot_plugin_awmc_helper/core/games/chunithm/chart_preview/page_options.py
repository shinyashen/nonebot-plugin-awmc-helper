"""落雪页面层判定位置、判定文本与 B timing 选项表。"""

from __future__ import annotations

from dataclasses import dataclass

from .play_chart import JUDGE_TIMING_OFFSETS


@dataclass(frozen=True, slots=True)
class JudgePositionOption:
    value: str
    label: str
    offset: float


@dataclass(frozen=True, slots=True)
class JudgeDisplayOption:
    value: str
    label: str


@dataclass(frozen=True, slots=True)
class JudgeTimingOption:
    value: str
    label: str


JUDGE_POSITION_OPTIONS: tuple[JudgePositionOption, ...] = (
    JudgePositionOption("0", "下", 0),
    JudgePositionOption("1", "中", -40),
    JudgePositionOption("2", "上", -80),
    JudgePositionOption("3", "天", -100),
)
DEFAULT_JUDGE_POSITION_ROW = 0

JUDGE_DISPLAY_OPTIONS: tuple[JudgeDisplayOption, ...] = (
    JudgeDisplayOption("0", "仅判定"),
    JudgeDisplayOption("1", "全部显示"),
    JudgeDisplayOption("2", "仅 FAST/LATE"),
    JudgeDisplayOption("3", "关闭"),
)
DEFAULT_JUDGE_DISPLAY_ROW = 0

DEFAULT_JUDGE_TIMING_ROW = 20
JUDGE_TIMING_OPTIONS: tuple[JudgeTimingOption, ...] = tuple(
    JudgeTimingOption(
        str(row),
        f"+{value:.1f}" if value > 0 else f"{value:.1f}",
    )
    for row, value in enumerate(JUDGE_TIMING_OFFSETS)
)


__all__ = [
    "DEFAULT_JUDGE_DISPLAY_ROW",
    "DEFAULT_JUDGE_POSITION_ROW",
    "DEFAULT_JUDGE_TIMING_ROW",
    "JUDGE_DISPLAY_OPTIONS",
    "JUDGE_POSITION_OPTIONS",
    "JUDGE_TIMING_OPTIONS",
    "JudgeDisplayOption",
    "JudgePositionOption",
    "JudgeTimingOption",
]
