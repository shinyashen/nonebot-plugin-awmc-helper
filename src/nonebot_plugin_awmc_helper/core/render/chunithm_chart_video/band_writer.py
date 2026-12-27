"""落雪 ``notes/bandWriter.ts`` 的 band-frame 解码与写入接口。"""

from __future__ import annotations

import struct
from typing import Any
from dataclasses import dataclass

from .hold_band import (
    HOLD_VERTEX_BYTES,
    HoldBandResult,
    ZeroDepthState,
    create_hold_band,
)

BAND_FRAME_WORDS = 6
BAND_STATE = {"normal": 0, "partial": 1, "tailPending": 2}


@dataclass(frozen=True, slots=True)
class BandFrame:
    state: int
    head_delta: float
    head_own_delta: float
    tail_delta: float
    tail_own_delta: float
    speed_bits: int


def _u32(value: Any) -> int:
    if type(value) is not int or value < 0 or value > 0xFFFFFFFF:
        raise ValueError(f"band-frame word is not a u32, got {value}")
    return value


def _word_at(args: Any, index: int) -> int:
    return _u32(args[index])


def read_band_frame(args: Any, scratch: Any = None) -> BandFrame:
    del scratch
    if len(args) != BAND_FRAME_WORDS:
        raise ValueError(f"A band-frame operation carries 6 words, got {len(args)}")
    words = tuple(_u32(value) for value in args)

    def float_at(index: int) -> float:
        return struct.unpack(
            "<f",
            struct.pack("<I", words[index]),
        )[0]

    state = _word_at(args, 0)
    return BandFrame(
        state=state,
        head_delta=float_at(1),
        head_own_delta=float_at(2),
        tail_delta=float_at(3),
        tail_own_delta=float_at(4),
        speed_bits=words[5],
    )


class BandWriter:
    __slots__ = ("_band",)

    def __init__(self) -> None:
        self._band = create_hold_band()

    def write(
        self,
        output: bytearray | memoryview,
        vertex_offset: int,
        input: Any,
    ) -> HoldBandResult:
        frame = read_band_frame(input.args)
        if frame.state not in (0, 1, 2):
            raise ValueError(f"Unrecognised band state {frame.state}")
        result = self._band.write_hold_band(
            output,
            vertex_offset,
            input,
        )
        if result.cleared:
            return HoldBandResult(
                True,
                result.zero_depth,
            )
        return result


def create_band_writer() -> BandWriter:
    return BandWriter()


__all__ = [
    "BAND_FRAME_WORDS",
    "BAND_STATE",
    "HOLD_VERTEX_BYTES",
    "BandFrame",
    "BandWriter",
    "ZeroDepthState",
    "create_band_writer",
    "read_band_frame",
]
