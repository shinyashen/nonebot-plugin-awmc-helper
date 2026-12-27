"""落雪 ``notes/tables.ts`` 的公开常量与查表语义。"""

from __future__ import annotations

import math
import struct
from typing import Literal
from collections.abc import Mapping

SPAWN_CONSTANTS: Mapping[str, float] = {
    "earlyFrames": 30,
    "framesPerMs": 0.05999999865889549,
    "msPerFrame": 16.66666603088379,
    "one": 1,
    "zero": 0,
    "depthOrigin": -65,
    "windowMinimum": -550,
    "windowMaximum": 550,
    "passedFrameLimit": -10,
    "passedDepth": 40,
}

NOTE_FIELDS: Mapping[str, int] = {
    "now": 768,
    "speed": 852,
    "depthScale": 856,
    "viewOffset": 932,
    "eventStart": 8,
    "eventValue": 16,
    "eventEnd": 28,
    "noteTime": 8,
    "primaryType": 16,
    "secondaryType": 20,
    "secondaryEnd": 24,
    "primaryEnd": 48,
    "headKey": 112,
    "tailKey": 116,
}

SPACE_CONSTANTS: Mapping[str, float] = {
    "laneCentre": 8,
    "one": 1,
    "zero": 0,
    "queryScale": 16.66666603088379,
    "depthOrigin": -65,
}

SPACE_FIELDS: Mapping[str, int] = {
    "nmNow": 768,
    "nmSpeed": 852,
    "nmDepthScale": 856,
    "nmViewOffset": 932,
    "scrollStart": 8,
    "scrollValue": 16,
    "scrollEnd": 28,
    "scrollStride": 32,
}

EVENT_STRIDE = 32
NOTE_STRIDE = 356
LONG_TYPES = (1, 2, 9, 10, 12)
LONG_SECONDARY_TYPES = (5, 8)

SPEED_ROWS = (
    0.8,
    1,
    1.2,
    1.4,
    1.6,
    1.8,
    2,
    2.2,
    2.4,
    2.6,
    2.8,
    3,
    3.2,
    3.4,
    3.6,
    3.8,
    4,
    4.2,
    4.4,
    4.6,
    4.8,
    5,
    5.2,
    5.4,
    5.6,
    5.8,
    6,
    6.2,
    6.4,
    6.6,
    6.8,
    7,
    7.2,
    7.4,
    7.6,
    7.8,
    8,
    8.2,
    8.4,
    8.6,
    8.8,
    9,
    9.2,
    9.4,
    9.6,
    9.8,
    10,
    10.2,
    10.4,
    10.6,
    10.8,
    11,
    11.2,
    11.4,
    11.6,
    11.8,
    12,
    14,
    16,
    18,
    20,
    60,
)
SPEED_LOWER_BOUND = 0.10000000149011612

TIMING_ROWS = (
    -2,
    -1.9,
    -1.8,
    -1.7,
    -1.6,
    -1.5,
    -1.4,
    -1.3,
    -1.2,
    -1.1,
    -1,
    -0.9,
    -0.8,
    -0.7,
    -0.6,
    -0.5,
    -0.4,
    -0.3,
    -0.2,
    -0.1,
    0,
    0.1,
    0.2,
    0.3,
    0.4,
    0.5,
    0.6,
    0.7,
    0.8,
    0.9,
    1,
    1.1,
    1.2,
    1.3,
    1.4,
    1.5,
    1.6,
    1.7,
    1.8,
    1.9,
    2,
)

DEPTH_INIT_BITS = 3323740160
ONE_BITS = 1065353216
SIGN_MASK = 2147483648
NOTE_WIDTHS = tuple(range(1, 17))

ModelFamily = Literal[
    "tap",
    "tapAlt0",
    "tapAlt1",
    "mine",
    "flick",
    "holdHead",
    "holdTail",
    "holdTailAir",
]
SlidePart = Literal["head", "joint", "jointAir"]

MODEL_INDICES: Mapping[ModelFamily, tuple[int, ...]] = {
    "tap": (81, 80, 79, 78, 77, 76, 75, 74, 73, 72, 71, 70, 69, 68, 67, 66),
    "tapAlt0": (97, 96, 95, 94, 93, 92, 91, 90, 89, 88, 87, 86, 85, 84, 83, 82),
    "tapAlt1": (
        113,
        112,
        111,
        110,
        109,
        108,
        107,
        106,
        105,
        104,
        103,
        102,
        101,
        100,
        99,
        98,
    ),
    "mine": (
        145,
        144,
        143,
        142,
        141,
        140,
        139,
        138,
        137,
        136,
        135,
        134,
        133,
        132,
        131,
        130,
    ),
    "flick": (
        129,
        128,
        127,
        126,
        125,
        124,
        123,
        122,
        121,
        120,
        119,
        118,
        117,
        116,
        115,
        114,
    ),
    "holdHead": (
        49,
        48,
        47,
        46,
        45,
        44,
        43,
        42,
        41,
        40,
        39,
        38,
        37,
        36,
        35,
        34,
    ),
    "holdTail": (
        65,
        64,
        63,
        62,
        61,
        60,
        59,
        58,
        57,
        56,
        55,
        54,
        53,
        52,
        51,
        50,
    ),
    "holdTailAir": (
        289,
        288,
        287,
        286,
        285,
        284,
        283,
        282,
        281,
        280,
        279,
        278,
        277,
        276,
        275,
        274,
    ),
}

_SLIDE_AIR_ROW = (
    289,
    288,
    287,
    286,
    285,
    284,
    283,
    282,
    281,
    280,
    279,
    278,
    277,
    276,
    275,
    274,
)
_SLIDE_PARTS: tuple[SlidePart, ...] = ("head", "joint", "jointAir")
SLIDE_MODEL_INDICES: tuple[
    tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...]],
    tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...]],
    tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...]],
] = (
    (
        (17, 16, 15, 14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2),
        (33, 32, 31, 30, 29, 28, 27, 26, 25, 24, 23, 22, 21, 20, 19, 18),
        _SLIDE_AIR_ROW,
    ),
    (
        (49, 48, 47, 46, 45, 44, 43, 42, 41, 40, 39, 38, 37, 36, 35, 34),
        (65, 64, 63, 62, 61, 60, 59, 58, 57, 56, 55, 54, 53, 52, 51, 50),
        _SLIDE_AIR_ROW,
    ),
    (
        (
            305,
            304,
            303,
            302,
            301,
            300,
            299,
            298,
            297,
            296,
            295,
            294,
            293,
            292,
            291,
            290,
        ),
        _SLIDE_AIR_ROW,
        _SLIDE_AIR_ROW,
    ),
)


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _is_integer(value: object) -> bool:
    return (
        not isinstance(value, bool)
        and isinstance(value, (int, float))
        and math.isfinite(value)
        and float(value).is_integer()
    )


def _uint32(value: int) -> int:
    return value & 0xFFFFFFFF


def speed_for_row_index(row_index: int) -> float:
    """返回速度设置行的 f32 倍率；越界行回落到下限。"""
    if not _is_integer(row_index):
        raise TypeError("A settings row index is required")
    index = _uint32(int(row_index))
    value = _f32(SPEED_ROWS[index]) if index < len(SPEED_ROWS) else 0.0
    return value if value > SPEED_LOWER_BOUND else SPEED_LOWER_BOUND


def play_timing_for_row_index(row_index: int) -> float:
    """返回 play timing 设置行相对原生 60Hz 的帧偏移；越界为零。"""
    if not _is_integer(row_index):
        raise TypeError("A settings row index is required")
    index = _uint32(int(row_index))
    return float(TIMING_ROWS[index]) if index < len(TIMING_ROWS) else 0.0


def slide_model_for(kind: int, part: SlidePart, index: int) -> int:
    """返回 Slide 的 head/joint/jointAir 模型 id，越界宽度选最宽 mesh。"""
    normalized = int(kind) & 0xFFFFFFFF
    if normalized >= 0x80000000:
        normalized -= 0x100000000
    row = SLIDE_MODEL_INDICES[min(max(normalized, 0), 2)]
    if part not in _SLIDE_PARTS:
        raise TypeError("Slide part must be head, joint or jointAir")
    models = row[_SLIDE_PARTS.index(part)]
    clamped = min(index, len(models) - 1) if _is_integer(index) and index >= 0 else 0
    return models[int(clamped)]


def model_for_width(family: ModelFamily, index: int) -> int:
    """返回模型族的宽度模型 id，越界宽度选最宽 mesh。"""
    try:
        row = MODEL_INDICES[family]
    except KeyError as exc:
        raise TypeError("A mesh family is required") from exc
    clamped = min(index, len(row) - 1) if _is_integer(index) and index >= 0 else 0
    return row[int(clamped)]


__all__ = [
    "DEPTH_INIT_BITS",
    "EVENT_STRIDE",
    "LONG_SECONDARY_TYPES",
    "LONG_TYPES",
    "MODEL_INDICES",
    "NOTE_FIELDS",
    "NOTE_STRIDE",
    "NOTE_WIDTHS",
    "ONE_BITS",
    "SIGN_MASK",
    "SLIDE_MODEL_INDICES",
    "SPACE_CONSTANTS",
    "SPACE_FIELDS",
    "SPAWN_CONSTANTS",
    "SPEED_LOWER_BOUND",
    "SPEED_ROWS",
    "TIMING_ROWS",
    "ModelFamily",
    "SlidePart",
    "model_for_width",
    "play_timing_for_row_index",
    "slide_model_for",
    "speed_for_row_index",
]
