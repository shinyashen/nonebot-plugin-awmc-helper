"""落雪 ``notes/holdBand.ts`` 的 HOLD band 写入纯层。"""

from __future__ import annotations

import struct
from typing import Any
from dataclasses import replace, dataclass
from collections.abc import Sequence

import numpy as np

from .pack import Pack, PackEntry
from .note_matrix import bits_of, from_bits
from .bands_runtime import (
    HoldBandStatics,
    band_pulse,
)
from .bands_runtime import (
    hold_band as _hold_band_geometry,
)

HOLD_VERTEX_BYTES = 24
HOLD_BAND_VERTICES = 6
BAND_COLOURS = {"normal": 0xFFFFFFFF, "mode2": 0xFF666666}


@dataclass(frozen=True, slots=True)
class ZeroDepthState:
    initialized: bool = False
    bits: int = 0


@dataclass(frozen=True, slots=True)
class HoldBandResult:
    cleared: bool
    zero_depth: ZeroDepthState
    vertices: int = 0
    scalar: float = 0.0


class _ZeroCamera:
    def model(
        self,
        joint_matrix_3x4: Sequence[float],
        offset: float,
    ) -> float:
        return 0.0

    def primitive(
        self,
        sort_position: Sequence[float],
        offset: float,
    ) -> float:
        return 0.0


_PROFILE = "note/band/hold"
_DUMMY_PACK = Pack(
    1,
    "chunithm",
    {
        _PROFILE: PackEntry(
            _PROFILE,
            "table",
            0,
            0,
            {
                "pass": 2,
                "layer": 0,
                "initialKey": 0,
                "sortPosition": [0, 0, 0],
                "sortDistanceOffset": 0,
            },
        )
    },
    b"",
)


def _u32(value: Any) -> int:
    if type(value) is not int or value < 0 or value > 0xFFFFFFFF:
        raise ValueError(f"band-frame word is not a u32, got {value}")
    return value


def _decode(
    args: Any,
) -> tuple[int, float, float, float, float, float]:
    values = args if isinstance(args, (list, tuple)) else args.words
    if len(values) != 6:
        raise ValueError(f"A band-frame operation carries 6 words, got {len(values)}")
    words = tuple(_u32(value) for value in values)

    def decode(word: int) -> float:
        return struct.unpack("<f", struct.pack("<I", word))[0]

    return (
        words[0],
        decode(words[1]),
        decode(words[2]),
        decode(words[3]),
        decode(words[4]),
        decode(words[5]),
    )


def _write_vertex(output: bytearray | memoryview, offset: int, vertex) -> int:
    struct.pack_into(
        "<fffIff",
        output,
        offset,
        float(np.float32(vertex.x)),
        0.0,
        float(np.float32(vertex.z)),
        int(vertex.color) & 0xFFFFFFFF,
        float(np.float32(vertex.u)),
        float(np.float32(vertex.v)),
    )
    return offset + HOLD_VERTEX_BYTES


class HoldBand:
    """复刻 ``createHoldBand`` 的写入器。"""

    def write_hold_band(
        self,
        output: bytearray | memoryview,
        vertex_offset: int,
        input: Any,
    ) -> HoldBandResult:
        if type(vertex_offset) is not int or vertex_offset < 0:
            raise ValueError("A whole vertex offset is required")
        if (len(output) - vertex_offset) % HOLD_VERTEX_BYTES != 0:
            raise ValueError("Vertex buffer must hold whole 24-byte records")
        mode, head_delta, head_own, tail_delta, tail_own, clock = _decode(input.args)
        if mode not in (0, 1, 2):
            raise ValueError(f"Unrecognised band state {mode}")
        above = getattr(input, "x87", "extended")
        if above not in {"single", "extended"}:
            raise TypeError("x87 precision must be single or extended")
        zero_depth = getattr(input, "zero_depth", ZeroDepthState())
        if isinstance(zero_depth, dict):
            zero_depth = ZeroDepthState(
                bool(zero_depth.get("initialized", False)),
                int(zero_depth.get("bits", 0)),
            )
        zero_value = from_bits(zero_depth.bits) if zero_depth.initialized else None
        statics = HoldBandStatics(zero_depth=zero_value)
        draw = _hold_band_geometry(
            pack=_DUMMY_PACK,
            sort_depth_camera=_ZeroCamera(),
            lane=float(input.lane),
            width=float(input.width),
            start_z=_depth(input.manager, head_delta, input.score),
            end_z=_depth(input.manager, tail_delta, input.score),
            mode=mode,
            phase=clock,
            profile=_PROFILE,
            head_frames_delta=head_own,
            tail_frames_delta=tail_own,
            statics=statics,
        )
        if statics.zero_depth is None:
            raise ValueError("HOLD band did not initialise its zero depth")
        result_zero = ZeroDepthState(
            True,
            bits_of(float(np.float32(statics.zero_depth))),
        )
        if draw is None:
            return HoldBandResult(
                True,
                result_zero,
                vertices=0,
                scalar=0.0,
            )
        draw = replace(
            draw,
            scalar=(
                band_pulse(clock)
                if mode == 1 and above == "extended"
                else float(draw.scalar)
            ),
        )
        offset = vertex_offset
        for vertex in draw.vertices:
            offset = _write_vertex(output, offset, vertex)
        return HoldBandResult(
            False,
            result_zero,
            vertices=len(draw.vertices),
            scalar=draw.scalar,
        )


def _depth(manager: Any, argument: float, score: Any) -> float:
    from .note_space import depth_at

    return depth_at(manager, argument, 1, 1, score.scroll)


def create_hold_band() -> HoldBand:
    return HoldBand()


__all__ = [
    "BAND_COLOURS",
    "HOLD_BAND_VERTICES",
    "HOLD_VERTEX_BYTES",
    "HoldBand",
    "HoldBandResult",
    "ZeroDepthState",
    "create_hold_band",
]
