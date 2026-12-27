"""落雪谱面预览画布 backing 尺寸与分辨率档语义。"""

from __future__ import annotations

import math
from typing import Literal
from dataclasses import dataclass

CanvasResolution = Literal["auto", "1080p", "4k"]


@dataclass(frozen=True, slots=True)
class ResolutionOption:
    value: CanvasResolution
    label: str


@dataclass(frozen=True, slots=True)
class CanvasSize:
    width: int
    height: int


CANVAS_RESOLUTION_OPTIONS: tuple[ResolutionOption, ...] = (
    ResolutionOption("auto", "自动"),
    ResolutionOption("1080p", "1080P"),
    ResolutionOption("4k", "4K"),
)
_FIXED_BACKING: dict[CanvasResolution, CanvasSize] = {
    "auto": CanvasSize(0, 0),
    "1080p": CanvasSize(1920, 1080),
    "4k": CanvasSize(3840, 2160),
}


def canvas_backing_size(
    width: float,
    height: float,
    dpr: float,
    resolution: CanvasResolution = "auto",
) -> CanvasSize:
    """固定档返回整帧分辨率；自动档按布局和 DPR 取完整 16:9 backing。"""
    if resolution != "auto":
        fixed = _FIXED_BACKING.get(resolution)
        if fixed is None:
            raise ValueError(f"Unknown canvas resolution: {resolution}")
        return CanvasSize(fixed.width, fixed.height)
    units = max(
        1,
        min(
            120,
            math.floor(min(width / 16, height / 9) * dpr),
        ),
    )
    return CanvasSize(units * 16, units * 9)


__all__ = [
    "CANVAS_RESOLUTION_OPTIONS",
    "CanvasResolution",
    "CanvasSize",
    "ResolutionOption",
    "canvas_backing_size",
]
