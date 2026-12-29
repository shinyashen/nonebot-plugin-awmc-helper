"""落雪中二 ``judge-timing.bin`` 的二进制配置读取。"""

from __future__ import annotations

import struct
from types import MappingProxyType
from dataclasses import dataclass
from collections.abc import Mapping

JUDGE_TIMING_SIZE = 0xB0C
AUTOPLAY_THRESHOLD_OFFSET = 0xB04
DEFAULT_JUDGE_TIMING_ROW = 20
FRAMES_PER_SECOND = 60.0


class JudgeTimingFormatError(ValueError):
    """判定配置长度或字段不合法。"""


@dataclass(frozen=True, slots=True)
class JudgeTimingConfig:
    """已校验的判定配置。"""

    data: bytes
    autoplay_threshold_frames: float
    fields: Mapping[int, float]

    @classmethod
    def from_bytes(cls, data: bytes) -> "JudgeTimingConfig":
        """读取当前生命周期需要的字段并保留完整原始配置。"""
        if len(data) != JUDGE_TIMING_SIZE:
            raise JudgeTimingFormatError(
                f"judge-timing 长度应为 {JUDGE_TIMING_SIZE}，实际 {len(data)}"
            )
        threshold = struct.unpack_from("<f", data, AUTOPLAY_THRESHOLD_OFFSET)[0]
        if not float("-inf") < threshold < float("inf"):
            raise JudgeTimingFormatError("autoplay threshold 不是有限值")
        fields = {
            offset: struct.unpack_from("<f", data, offset)[0]
            for offset in (
                0x588,
                0x708,
                0x710,
                0x714,
                0x718,
                0x71C,
                0x720,
                0x730,
                0x870,
                0x898,
                AUTOPLAY_THRESHOLD_OFFSET,
            )
        }
        return cls(
            data=data,
            autoplay_threshold_frames=threshold,
            fields=MappingProxyType(fields),
        )

    @property
    def autoplay_threshold_ms(self) -> float:
        """默认 autoplay 判定相对音符时间的毫秒偏移。"""
        return self.autoplay_threshold_frames / FRAMES_PER_SECOND * 1000.0


__all__ = [
    "AUTOPLAY_THRESHOLD_OFFSET",
    "DEFAULT_JUDGE_TIMING_ROW",
    "FRAMES_PER_SECOND",
    "JUDGE_TIMING_SIZE",
    "JudgeTimingConfig",
    "JudgeTimingFormatError",
]
