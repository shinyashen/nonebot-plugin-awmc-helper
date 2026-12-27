"""Stage 场景 64 位 xorshift 随机流与 seeded 选择。"""

from __future__ import annotations

import numpy as np

SEEDED_TABLE = bytes(
    (
        6,
        128,
        80,
        27,
        174,
        56,
        0,
        132,
        28,
        150,
        163,
        182,
        148,
        23,
        60,
        73,
        196,
        53,
        92,
        160,
        50,
        91,
        112,
        185,
        78,
        238,
        147,
        33,
        219,
        223,
        124,
        133,
        10,
        129,
        119,
        225,
        218,
        213,
        215,
        76,
        2,
        61,
        105,
        211,
        9,
        101,
        239,
        127,
        26,
        116,
        206,
        170,
        104,
        79,
        88,
        86,
        240,
        237,
        74,
        151,
        115,
        4,
        207,
        44,
        146,
        178,
        126,
        210,
        35,
        34,
        172,
        90,
        183,
        253,
        252,
        13,
        103,
        161,
        110,
        212,
        43,
        192,
        15,
        248,
        5,
        135,
        106,
        169,
        95,
        46,
        66,
        49,
        195,
        177,
        131,
        190,
        140,
        221,
        227,
        217,
        68,
        226,
        173,
        159,
        154,
        14,
        77,
        52,
        38,
        82,
        245,
        11,
        137,
        62,
        220,
        166,
        214,
        45,
        130,
        156,
        71,
        93,
        242,
        58,
        158,
        254,
        141,
        100,
        83,
        21,
        222,
        108,
        55,
        181,
        153,
        16,
        228,
        18,
        96,
        201,
        187,
        189,
        134,
        144,
        186,
        57,
        203,
        29,
        114,
        123,
        193,
        37,
        244,
        122,
        251,
        109,
        236,
        30,
        229,
        8,
        117,
        199,
        145,
        136,
        209,
        99,
        247,
        235,
        22,
        164,
        20,
        224,
        138,
        87,
        249,
        198,
        69,
        118,
        149,
        155,
        102,
        188,
        39,
        75,
        31,
        143,
        12,
        165,
        51,
        42,
        67,
        184,
        7,
        63,
        113,
        208,
        204,
        191,
        233,
        17,
        205,
        94,
        3,
        24,
        142,
        250,
        36,
        89,
        125,
        41,
        81,
        255,
        231,
        241,
        70,
        64,
        176,
        84,
        157,
        167,
        25,
        139,
        234,
        65,
        59,
        200,
        1,
        168,
        120,
        216,
        48,
        72,
        243,
        98,
        54,
        197,
        111,
        47,
        179,
        121,
        246,
        162,
        202,
        175,
        152,
        40,
        180,
        19,
        230,
        107,
        85,
        171,
        194,
        97,
        232,
        32,
    )
)
_UNIT = 0.00000000046566129
_BYTE_UNIT = 0.0039215689
_MASK = 0xFFFFFFFF


def _f32(value: float) -> float:
    return float(np.float32(value))


def seeded_value(seed: int, minimum: float, maximum: float) -> float:
    table = _f32(_f32(_BYTE_UNIT * SEEDED_TABLE[seed & 0xFF]))
    return _f32(_f32(_f32(table * _f32(maximum - minimum)) + minimum))


def floor_f32(value: float) -> float:
    return _f32(float(int(np.floor(value))))


class StageRandom:
    """双 32 位字的 64 位移位随机状态。"""

    __slots__ = ("draws", "high", "low")

    def __init__(self, low: int = 0, high: int = 0) -> None:
        self.low = low & _MASK
        self.high = high & _MASK
        self.draws = 0

    def _advance(self) -> int:
        low = self.low
        high = self.high
        # JS 的 -1400276635 是有符号 int32；左移后 >>> 0 只保留低 32 位。
        signed_seed = 2894690661  # uint32(-1400276635)
        shifted = (signed_seed << (low & 3)) & _MASK
        low = (low ^ shifted) & _MASK
        a_low = (low ^ ((low << 1) & _MASK)) & _MASK
        a_high = (high ^ (((high << 1) & _MASK) | (low >> 31))) & _MASK
        b_low = (low ^ ((low >> 1) | ((high << 31) & _MASK))) & _MASK
        b_high = (high ^ (high >> 1)) & _MASK
        self.low = (
            low
            ^ ((a_low << 2) & _MASK)
            ^ (((b_low >> 2) | ((b_high << 30) & _MASK)) & _MASK)
        ) & _MASK
        self.high = (
            high ^ (((a_high << 2) & _MASK) | (a_low >> 30)) ^ (b_high >> 2)
        ) & _MASK
        self.draws += 1
        return self.low & 0x7FFFFFFF

    def int_below(self, maximum: int) -> int:
        return self._advance() % ((maximum & _MASK) + 1)

    def int_range(self, low: int, high: int) -> int:
        return low if low == high else low + self.int_below(high - low)

    def float_range(self, start: float, end: float) -> float:
        value = _f32(self._advance())
        return _f32(_f32(_f32(value * _f32(end - start)) * _UNIT) + start)

    def snapshot(self) -> tuple[int, int, int]:
        return self.low, self.high, self.draws

    def restore(self, state: tuple[int, int, int]) -> None:
        self.low, self.high, self.draws = state


__all__ = [
    "SEEDED_TABLE",
    "StageRandom",
    "floor_f32",
    "seeded_value",
]
