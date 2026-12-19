"""中二 HOLD/SLIDE band 的确定性 CPU 几何。

语义对应落雪 ``notes/holdBand.ts`` 与 ``notes/slideBand.ts``：

- 可见深度窗口固定为 ``[-600, 50]``；
- SLIDE 按关节链分段，每个关节可闭合/开启一条 V 坐标链；
- 每段在近远边界处插值位置、宽度和 V；
- 宽度变化在 shader 可见区域内拆成内层/外层四边形；
- body、centre、pulse 三层分别提交，并由 pack 中的 band profile 决定材质。

本模块只产生世界空间顶点，不创建 GL 对象。主渲染器负责把 ``BandDraw`` 映射到真实
program、texture 和 render-state。
"""

from __future__ import annotations

import math
from typing import Literal
from dataclasses import replace, dataclass

import numpy as np

DEPTH_NEAR = np.float32(-600.0)
DEPTH_FAR = np.float32(50.0)
DEPTH_EPS = np.float32(9.999999974752427e-7)
MIN_SPAN = np.float32(9.999999747378752e-6)
WIDTH_EPS = np.float32(1.1920928955078125e-7)
INTERNAL_WIDTH = np.float32(0.699999988079071)

BAND_WHITE = 0xFFFFFFFF
BAND_GREY = 0x20666666

_FLAT_UP = (0, 2, 3, 0, 3, 1)
_FLAT_DOWN = (0, 3, 2, 0, 1, 3)
_WIDER_UP = (4, 6, 7, 5, 4, 7, 0, 2, 4, 2, 6, 4, 5, 7, 3, 1, 5, 3)
_NARROWER_UP = (4, 6, 7, 5, 4, 7, 0, 2, 6, 4, 0, 6, 5, 7, 1, 7, 3, 1)
_WIDER_DOWN = (6, 4, 7, 4, 5, 7, 2, 0, 4, 6, 2, 4, 7, 5, 3, 5, 1, 3)
_NARROWER_DOWN = (6, 4, 7, 4, 5, 7, 2, 0, 6, 0, 4, 6, 7, 5, 1, 3, 7, 1)

BandLayer = Literal["body", "centre", "pulse"]


class BandGeometryError(ValueError):
    """band 输入无法按参考语义生成几何。"""


@dataclass(frozen=True, slots=True)
class BandVertex:
    """一个 24 字节 band 顶点的解释形式。"""

    x: float
    y: float
    z: float
    color: int
    u: float
    v: float


@dataclass(frozen=True, slots=True)
class BandDraw:
    """一个 band profile 的一层 draw。"""

    profile: str
    layer: BandLayer
    vertices: tuple[BandVertex, ...]
    scalar: float


@dataclass(frozen=True, slots=True)
class SlidePoint:
    """SLIDE 关节/端点；``flag`` 非零时闭合当前 V 链。"""

    lane: float
    width: float
    z: float
    time_ms: float
    flag: int = 0


def _f32(value: float) -> float:
    return float(np.float32(value))


def lane_x(lane: float) -> float:
    """参考 ``laneX``：``f32(f32(lane - 8) * 4)``。"""
    return _f32(_f32(_f32(lane) - np.float32(8.0)) * np.float32(4.0))


def half_width(width: float) -> float:
    """参考 ``halfWidth``：先加 8 再转 lane 坐标，最后乘 0.5。"""
    return _f32(lane_x(_f32(_f32(width) + np.float32(8.0))) * np.float32(0.5))


def _clamp01(value: float) -> float:
    return 1.0 if value > 1.0 else value if value > 0.0 else 0.0


def _span(a: float, b: float) -> float:
    return abs(_f32(a - b))


def _sin_reference(x: np.float32) -> tuple[float, bool]:
    """复刻 ``holdBand.ts`` 的四象限多项式 sine，返回值和 extended 标记。"""
    pi = 3.141592653589793
    inv_two_pi = 0.15915494309189535
    eighth = 0.125
    quarter = 0.25
    half = 0.5
    q375 = 0.375
    q625 = 0.625
    q75 = 0.75
    two_pi = 6.283185307179586
    s7 = 2.7557319223985893e-6
    s5 = 1.984126984126984e-4
    s3 = 8.333333333333333e-3
    s1 = 0.16666666666666666
    c8 = 2.48015873015873e-5
    c6 = 1.388888888888889e-3
    c4 = 0.041666666666666664

    value = float(x)
    if value < 0:
        value = pi - value
    t = value * inv_two_pi + eighth
    integer = math.trunc(t)
    if not abs(t) < 2_147_483_648:
        integer = -2_147_483_648
    remainder = t - integer - eighth

    def sin_poly(y: float) -> float:
        z = y * y
        return ((((z * s7 - s5) * z + s3) * z - s1) * z + 1.0) * y

    def cos_poly(z: float) -> float:
        return (((z * c8 - c6) * z + c4) * z - half) * z + 1.0

    if remainder < q375:
        if remainder < eighth:
            return _f32(sin_poly(remainder * two_pi)), False
        y = (remainder - quarter) * two_pi
        return _f32(cos_poly(y * y)), False
    if remainder < q625:
        return -sin_poly((remainder - half) * two_pi), True
    y = (remainder - q75) * two_pi
    return -cos_poly(y * y), True


def band_pulse(phase: float) -> float:
    """pulse profile 的 scalar，等价 ``1.5 + 0.25*sin(2π*frac(phase*0.05))``。"""
    frac = _f32(_f32(_f32(phase) * np.float32(0.05000000074505806)) % np.float32(1.0))
    sine, extended = _sin_reference(
        np.float32(_f32(frac * np.float32(6.2831854820251465)))
    )
    q = sine * 0.25
    if not extended:
        return _f32(_f32(q) + np.float32(1.5))
    hi = 1.5 + q
    lo = q - (hi - 1.5)
    # 输出 vertex scalar 最终仍是 binary32；保留 double 中间和后再舍入。
    return _f32(hi + lo)


def _vertex(x: float, z: float, color: int, u: float, v: float) -> BandVertex:
    return BandVertex(
        x=_f32(x),
        y=0.0,
        z=_f32(z),
        color=color,
        u=_f32(u),
        v=_f32(v),
    )


def hold_band(
    *,
    lane: float,
    width: float,
    start_z: float,
    end_z: float,
    mode: int,
    phase: float,
    profile: str,
) -> BandDraw | None:
    """生成一条 HOLD band，语义对应 ``writeHoldBand``。

    这里以已经求出的 ``start_z/end_z`` 作为 ``args`` 的两个时间深度；调用方负责按
    effective time 得到它们。
    """
    if mode not in (0, 1, 2):
        raise BandGeometryError(f"未知 HOLD band mode {mode}")
    a = _f32(start_z)
    b = _f32(end_z)
    if DEPTH_NEAR > a and DEPTH_NEAR > b:
        return None
    if a > DEPTH_FAR and b > DEPTH_FAR:
        return None
    distance = abs(_f32(a - b))
    if DEPTH_EPS > distance:
        return None

    half = _f32(_f32(width) * np.float32(0.5))
    x_left = lane_x(_f32(lane - half))
    x_right = lane_x(_f32(lane + half))
    a_clipped = min(_f32(start_z), DEPTH_FAR)
    a_clipped = max(a_clipped, DEPTH_NEAR)
    b_clipped = min(_f32(end_z), DEPTH_FAR)
    b_clipped = max(b_clipped, DEPTH_NEAR)
    inverse = _f32(1.0 / distance)
    u_a = _f32(1.0 - _f32(inverse * abs(_f32(start_z - a_clipped))))
    u_b = _f32(inverse * abs(_f32(b_clipped - end_z)))

    color = BAND_GREY if mode == 2 else BAND_WHITE
    scalar = band_pulse(phase) if mode == 1 else 1.0
    a_v = _vertex(x_left, float(a_clipped), color, 0.0, u_a)
    b_v = _vertex(x_right, float(a_clipped), color, 1.0, u_a)
    c_v = _vertex(x_left, float(b_clipped), color, 0.0, u_b)
    d_v = _vertex(x_right, float(b_clipped), color, 1.0, u_b)
    vertices = (
        (a_v, c_v, d_v, a_v, d_v, b_v) if b > a else (a_v, d_v, c_v, a_v, b_v, d_v)
    )
    return BandDraw(profile=profile, layer="body", vertices=vertices, scalar=scalar)


@dataclass(slots=True)
class _SlideSegment:
    time_start: float
    time_end: float
    z_start: float
    z_end: float
    x_start: float
    x_end: float
    width_start: float
    width_end: float
    v_start: float
    v_end: float
    start: int
    end: int
    visible: bool = True
    half_start: float = 0.0
    half_end: float = 0.0


def _slide_segments(points: tuple[SlidePoint, ...]) -> list[_SlideSegment]:
    if len(points) < 2:
        return []
    segments: list[_SlideSegment] = []
    for index in range(len(points) - 1):
        first = points[index]
        second = points[index + 1]
        segments.append(
            _SlideSegment(
                time_start=first.time_ms,
                time_end=second.time_ms,
                z_start=first.z,
                z_end=second.z,
                x_start=lane_x(first.lane),
                x_end=lane_x(second.lane),
                width_start=first.width,
                width_end=second.width,
                v_start=1.0,
                v_end=0.0,
                start=1 if index == 0 or first.flag != 0 else 0,
                end=1 if index == len(points) - 2 or second.flag != 0 else 0,
            )
        )

    chain_start = 0
    for index, segment in enumerate(segments):
        if not segment.end:
            continue
        total = max(_span(segment.time_end, segments[chain_start].time_start), MIN_SPAN)
        inverse = _f32(1.0 / total)
        accumulated = 0.0
        q = _f32(inverse * 0.0)
        for item in segments[chain_start : index + 1]:
            item.v_start = _clamp01(q)
            accumulated = _f32(accumulated + _span(item.time_start, item.time_end))
            q = _f32(inverse * accumulated)
            item.v_end = _clamp01(q)
        chain_start = index + 1

    for segment in segments:
        if DEPTH_NEAR > segment.z_start and DEPTH_NEAR > segment.z_end:
            segment.visible = False
        elif segment.z_start > DEPTH_FAR and segment.z_end > DEPTH_FAR:
            segment.visible = False

    for segment in segments:
        if not segment.visible:
            continue
        original = replace(segment)
        distance = _span(original.z_start, original.z_end)
        if not distance >= DEPTH_EPS:
            segment.visible = False
            continue

        def lerp_start(amount: float) -> None:
            inverse = _f32(1.0 - amount)
            segment.x_start = _f32(
                _f32(original.x_start * inverse) + _f32(amount * original.x_end)
            )
            segment.width_start = _f32(
                _f32(original.width_start * inverse) + _f32(amount * original.width_end)
            )
            segment.v_start = _f32(
                _f32(original.v_start * inverse) + _f32(amount * original.v_end)
            )

        def lerp_end(amount: float) -> None:
            inverse = _f32(1.0 - amount)
            segment.x_end = _f32(
                _f32(original.x_end * inverse) + _f32(amount * original.x_start)
            )
            segment.width_end = _f32(
                _f32(original.width_end * inverse) + _f32(amount * original.width_start)
            )
            segment.v_end = _f32(
                _f32(original.v_end * inverse) + _f32(amount * original.v_start)
            )

        if original.z_start > DEPTH_FAR:
            lerp_start(_clamp01(_f32(_f32(original.z_start - DEPTH_FAR) / distance)))
            segment.z_start = float(DEPTH_FAR)
        if original.z_end > DEPTH_FAR:
            lerp_end(_clamp01(_f32(_f32(original.z_end - DEPTH_FAR) / distance)))
            segment.z_end = float(DEPTH_FAR)
        if DEPTH_NEAR > original.z_start:
            lerp_start(_clamp01(_f32(_f32(DEPTH_NEAR - original.z_start) / distance)))
            segment.z_start = float(DEPTH_NEAR)
        if DEPTH_NEAR > original.z_end:
            lerp_end(_clamp01(_f32(_f32(DEPTH_NEAR - original.z_end) / distance)))
            segment.z_end = float(DEPTH_NEAR)
        segment.half_start = half_width(segment.width_start)
        segment.half_end = (
            segment.half_start
            if segment.width_end == segment.width_start
            else half_width(segment.width_end)
        )
    return segments


def _ordered_vertices(
    vertices: tuple[tuple[float, float, float, float], ...],
    order: tuple[int, ...],
    color: int,
) -> tuple[BandVertex, ...]:
    return tuple(
        _vertex(
            vertices[index][0],
            vertices[index][1],
            color,
            vertices[index][2],
            vertices[index][3],
        )
        for index in order
    )


def slide_bands(
    *,
    points: tuple[SlidePoint, ...],
    now_ms: float,
    mode: int,
    phase: float,
    body_profile: str | None,
    centre_profile: str | None,
    pulse_profile: str | None,
) -> tuple[BandDraw, ...]:
    """生成 SLIDE 的 body/centre/pulse 三层。

    调用方可以按 pack 中 slide kind 提供三个真实 profile；``None`` 表示该层不由资源
    绘制，返回结果中也不会伪造空中层。
    """
    if mode not in (0, 1, 2):
        raise BandGeometryError(f"未知 SLIDE band mode {mode}")
    segments = _slide_segments(points)
    if not segments:
        return ()
    pulsed = mode == 1
    body_color = BAND_GREY if mode == 2 else BAND_WHITE
    scalar = band_pulse(phase) if pulsed else 1.0
    centre_half = _f32(half_width(9.0))
    result: list[BandDraw] = []

    if body_profile is not None:
        vertices: list[BandVertex] = []
        for segment in segments:
            if not segment.visible:
                continue
            inner_start = _f32(segment.half_start * INTERNAL_WIDTH)
            inner_end = _f32(segment.half_end * INTERNAL_WIDTH)
            values = (
                (
                    _f32(segment.x_start - segment.half_start),
                    segment.z_start,
                    0.0,
                    segment.v_start,
                ),
                (
                    _f32(segment.x_start + segment.half_start),
                    segment.z_start,
                    1.0,
                    segment.v_start,
                ),
                (
                    _f32(segment.x_end - segment.half_end),
                    segment.z_end,
                    0.0,
                    segment.v_end,
                ),
                (
                    _f32(segment.x_end + segment.half_end),
                    segment.z_end,
                    1.0,
                    segment.v_end,
                ),
                (
                    _f32(segment.x_start - inner_start),
                    segment.z_start,
                    0.15,
                    segment.v_start,
                ),
                (
                    _f32(segment.x_start + inner_start),
                    segment.z_start,
                    0.85,
                    segment.v_start,
                ),
                (_f32(segment.x_end - inner_end), segment.z_end, 0.15, segment.v_end),
                (_f32(segment.x_end + inner_end), segment.z_end, 0.85, segment.v_end),
            )
            width_delta = abs(_f32(segment.width_start - segment.width_end))
            up = segment.z_end > segment.z_start
            wider = segment.width_end > segment.width_start
            if WIDTH_EPS > width_delta:
                order = _FLAT_UP if up else _FLAT_DOWN
            elif up:
                order = _WIDER_UP if wider else _NARROWER_UP
            else:
                order = _WIDER_DOWN if wider else _NARROWER_DOWN
            vertices.extend(_ordered_vertices(values, order, body_color))
        if vertices:
            result.append(
                BandDraw(
                    profile=body_profile,
                    layer="body",
                    vertices=tuple(vertices),
                    scalar=scalar,
                )
            )

    if centre_profile is not None:
        vertices = []
        for segment in segments:
            if not segment.visible:
                continue
            values = (
                (
                    _f32(segment.x_start - centre_half),
                    segment.z_start,
                    0.0,
                    segment.v_start,
                ),
                (
                    _f32(segment.x_start + centre_half),
                    segment.z_start,
                    1.0,
                    segment.v_start,
                ),
                (_f32(segment.x_end - centre_half), segment.z_end, 0.0, segment.v_end),
                (_f32(segment.x_end + centre_half), segment.z_end, 1.0, segment.v_end),
            )
            order = _FLAT_UP if segment.z_end > segment.z_start else _FLAT_DOWN
            vertices.extend(_ordered_vertices(values, order, BAND_WHITE))
        if vertices:
            result.append(
                BandDraw(
                    profile=centre_profile,
                    layer="centre",
                    vertices=tuple(vertices),
                    scalar=1.0,
                )
            )

    if pulse_profile is not None and pulsed:
        vertices = []
        for segment in segments:
            if not segment.visible or DEPTH_EPS > segment.time_end - now_ms:
                continue
            values = (
                (
                    _f32(segment.x_start - segment.half_start),
                    segment.z_start,
                    0.0,
                    segment.v_start,
                ),
                (
                    _f32(segment.x_start + segment.half_start),
                    segment.z_start,
                    1.0,
                    segment.v_start,
                ),
                (
                    _f32(segment.x_end - segment.half_end),
                    segment.z_end,
                    0.0,
                    segment.v_end,
                ),
                (
                    _f32(segment.x_end + segment.half_end),
                    segment.z_end,
                    1.0,
                    segment.v_end,
                ),
            )
            order = _FLAT_UP if segment.z_end > segment.z_start else _FLAT_DOWN
            vertices.extend(_ordered_vertices(values, order, BAND_GREY))
        if vertices:
            result.append(
                BandDraw(
                    profile=pulse_profile,
                    layer="pulse",
                    vertices=tuple(vertices),
                    scalar=1.0,
                )
            )
    return tuple(result)


__all__ = [
    "BAND_GREY",
    "BAND_WHITE",
    "DEPTH_FAR",
    "DEPTH_NEAR",
    "BandDraw",
    "BandGeometryError",
    "BandVertex",
    "SlidePoint",
    "band_pulse",
    "half_width",
    "hold_band",
    "lane_x",
    "slide_bands",
]
