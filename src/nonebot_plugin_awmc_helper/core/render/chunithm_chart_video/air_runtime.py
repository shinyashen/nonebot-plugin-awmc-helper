"""中二 AIR-HOLD、AIR-SLIDE、普通 AIR 与 AIR band 的 canonical packet。

语义来源：

- ``notes/air``：普通 AIR 模型、矩阵与方向；
- ``notes/airHoldParts``：AIR-HOLD part、矩阵和 tint；
- ``notes/airSlideParts``：AIR-SLIDE head/node 与 band profile；
- ``notes/airBand``：body、ground ring、edge strips 三层几何；
- ``notes/modelStates``：``airmodel`` shown 与 ``airband`` mode；
- ``notes/airBandAssembler``：profile 的 pass/key/depth packet。

当前 ``lxchu/1`` 正文只描述对象与挂接关系，不直接携带生命周期 bake 生成的
``airmodel``/``airband`` 事件。没有观测事件时本模块显式失败，不根据判定时刻、
``segment.shown`` 或颜色字段猜测 displayed state。
"""

from __future__ import annotations

import math
import struct
from bisect import bisect_right
from typing import Literal, cast
from dataclasses import replace, dataclass
from collections.abc import Sequence

import numpy as np

from .pack import Pack
from .sort_depth import SortDepthCamera
from .note_runtime import (
    NoteInstance,
    _f32,
    sort_key,
    note_depth,
    _model_plan,
    width_index,
    _mesh_matrix,
    _write_matrix,
    lane_position,
    width_priority,
    _multiply_affine,
)
from .bands_runtime import BandDraw, BandVertex
from .motion_tracks import MotionTrackSet
from ...games.chunithm.chart_preview.lxchu_events import (
    LxchuAir,
    LxchuNote,
    LxchuScore,
    LxchuAirHold,
    LxchuAirSlide,
    LxchuTimeline,
    LxchuObjectKind,
    LxchuAirBandEvent,
    LxchuAirModelEvent,
    region_key_at,
)
from ...games.chunithm.chart_preview.lxchu_lifecycle import (
    LxchuLifecycle,
    air_hold_element_ticks,
)

HEIGHT_BASE = np.float32(1.0)
HEIGHT_SCALE = np.float32(3.8934998512268066)
HEIGHT_OFFSET = np.float32(0.14999961853027344)
MODEL_SCALE_Z = np.float32(1.2999999523162842)
AIR_HOLD_ELEMENT_Y = np.float32(15.723999977111816)
NODE_TAIL_SCALE = np.float32(0.06359704583883286)
HEAD_HEIGHT_SCALE = np.float32(0.06420958042144775)
BODY_OFFSET = np.float32(9.999999747378752e-5)
HEIGHT_FACTOR = np.float32(0.25)

AIR_HOLD_HEAD = tuple(161 - index for index in range(16))
AIR_HOLD_BODY = tuple(323 - index for index in range(16))
AIR_HOLD_ELEMENT_FIRST = tuple(357 - index for index in range(16))
AIR_HOLD_ELEMENT_SECOND = tuple(373 - index for index in range(16))
AIR_HOLD_PLAIN = 306
AIR_HOLD_TAIL = 307

AIR_SLIDE_HEAD = (
    161,
    225,
    161,
    160,
    224,
    160,
    159,
    223,
    159,
    158,
    222,
    158,
    157,
    221,
    157,
    156,
    220,
    156,
    155,
    219,
    155,
    154,
    218,
    154,
    153,
    217,
    153,
    152,
    216,
    152,
    151,
    215,
    151,
    150,
    214,
    150,
    149,
    213,
    149,
    148,
    212,
    148,
    147,
    211,
    147,
    146,
    210,
    146,
)
AIR_SLIDE_NODE_FIRST = AIR_HOLD_ELEMENT_FIRST
AIR_SLIDE_NODE_SECOND = AIR_HOLD_ELEMENT_SECOND
AIR_SLIDE_BAND_RESOURCES = (7, 9, 11, 4, 4, 4, 8, 10, 12)


def unsupported_air_semantics(score: LxchuScore) -> tuple[str, ...]:
    """返回在进入 GL 前就能确定的 AIR 未覆盖语义。

    上游 ``airSlideParts.ts`` 与当前 engine pack 都不支持 pink AIR-SLIDE，
    因此必须在初始化 GL/ffmpeg 前拒绝，而不是渲染到第一帧才失败。
    """
    unsupported: set[str] = set()
    for note in score.notes:
        for attachment in note.attachments:
            if isinstance(attachment, LxchuAirSlide) and attachment.color == "pink":
                unsupported.add("AIR-SLIDE pink variant")
    return tuple(sorted(unsupported))


AIR_MODELS = (
    161,
    160,
    159,
    158,
    157,
    156,
    155,
    154,
    153,
    152,
    151,
    150,
    149,
    148,
    147,
    146,
    177,
    176,
    175,
    174,
    173,
    172,
    171,
    170,
    169,
    168,
    167,
    166,
    165,
    164,
    163,
    162,
    177,
    176,
    175,
    174,
    173,
    172,
    171,
    170,
    169,
    168,
    167,
    166,
    165,
    164,
    163,
    162,
    193,
    192,
    191,
    190,
    189,
    188,
    187,
    186,
    185,
    184,
    183,
    182,
    181,
    180,
    179,
    178,
    209,
    208,
    207,
    206,
    205,
    204,
    203,
    202,
    201,
    200,
    199,
    198,
    197,
    196,
    195,
    194,
    209,
    208,
    207,
    206,
    205,
    204,
    203,
    202,
    201,
    200,
    199,
    198,
    197,
    196,
    195,
    194,
)
AIR_DIRECTION = {
    "up": 0,
    "upright": 1,
    "upleft": 2,
    "down": 3,
    "downright": 4,
    "downleft": 5,
}

AIR_HOLD_HEAD_PART = 0xFFFE
AIR_HOLD_BODY_PART = 0xFFFD
AIR_HOLD_TAIL_PART = 0xFFFC
AIR_HOLD_PLAIN_PART = 0xFFFB
AIR_SLIDE_HEAD_PART = 0xFFFF
PLAIN_AIR_PART = 0xFFFA
BAND_ENDED = 3

BAND_NEAR = np.float32(-600.0)
BAND_FAR = np.float32(50.0)
BAND_EPS = np.float32(9.999999974752427e-7)
BAND_MIN_SPAN = np.float32(9.999999747378752e-6)
BAND_HALF = np.float32(0.5)
BAND_ONE = np.float32(1.0)
BAND_U_SCALE = np.float32(128.0)
BAND_WIDTH_BIAS = np.float32(8.0)
BAND_LANE_OFFSET = np.float32(8.0)
BAND_LANE_SCALE = np.float32(4.0)
BAND_HEIGHT_OFFSET = np.float32(1.0)
BAND_HEIGHT_SCALE = np.float32(3.8934998512268066)
BAND_BODY_SCALE = np.float32(0.25)
BAND_RING_HEIGHT_MAX = np.float32(15.574000358581543)
BAND_RING_SLOPE = np.float32(0.06420958042144775)
BAND_RING_SPAN = np.float32(0.10000002384185791)
BAND_RING_BASE = np.float32(0.6499999761581421)
BAND_EDGE_HALF = np.float32(1.9600000381469727)
BAND_EDGE_HALF_NARROW = np.float32(0.9800000190734863)
BAND_RING_SCALE_LOW = np.float32(0.75)
BAND_RING_SCALE_HIGH = np.float32(0.6499999761581421)
BASE_COLOUR = 0xFFFFFFFF
RING_COLOUR = 0x40FFFFFF
BAND_ALPHA = {0: (27, 255), 1: (80, 255), 2: (3, 128)}
ORDER_FORWARD = (0, 2, 3, 0, 3, 1)
ORDER_REVERSE = (0, 3, 2, 0, 1, 3)
ORDER_EDGE = (0, 2, 3, 0, 3, 1, 0, 3, 2, 0, 1, 3)
LADDER_PROFILE = "note/band/slide/2/13"
LADDER_COLORS = (
    "default",
    "red",
    "orange",
    "yellow",
    "lime",
    "green",
    "aqua",
    "cyan",
    "darkgreen",
    "blue",
    "purple",
    "violet",
    "pink",
    "gray",
    "black",
    "none",
)
LADDER_UV_BITS = (
    1042281188,
    1064829767,
    1063779513,
    1062730937,
    1061682361,
    1060633785,
    1059585209,
    1058538311,
    1057488057,
    1055917710,
    1053817202,
    1051723406,
    1049622898,
    1036026640,
    1023275968,
    0,
)


class AirRuntimeError(RuntimeError):
    """AIR 数据、观测状态或 band 排序输入不完整。"""


@dataclass(frozen=True, slots=True)
class AirEvaluateResult:
    instances: tuple[NoteInstance, ...]
    bands: tuple[BandDraw, ...]
    unsupported: tuple[str, ...]


@dataclass(slots=True)
class AirBandStatics:
    """AIR band family 跨帧共享的 zero-depth 参考值。"""

    zero_depth: float | None = None


@dataclass(frozen=True, slots=True)
class _Exact:
    m: int
    e: int


def _exact(value: float) -> _Exact:
    if not math.isfinite(value):
        raise AirRuntimeError("x87 操作数必须是有限数")
    if value == 0:
        return _Exact(0, 0)
    bits = struct.unpack("<Q", struct.pack("<d", value))[0]
    sign = -1 if bits >> 63 else 1
    exponent = (bits >> 52) & 0x7FF
    mantissa = bits & 0xFFFFFFFFFFFFF
    if exponent == 0:
        return _Exact(sign * mantissa, -1074)
    return _Exact(sign * (mantissa | (1 << 52)), exponent - 1075)


def _round_exact(value: _Exact, bits: int) -> _Exact:
    if value.m == 0:
        return value
    negative = value.m < 0
    magnitude = -value.m if negative else value.m
    drop = magnitude.bit_length() - bits
    if drop <= 0:
        return value
    quotient = magnitude >> drop
    remainder = magnitude - (quotient << drop)
    half = 1 << (drop - 1)
    if remainder > half or (remainder == half and quotient & 1):
        quotient += 1
    return _Exact(-quotient if negative else quotient, value.e + drop)


def _add_exact(left: _Exact, right: _Exact) -> _Exact:
    if left.m == 0:
        return right
    if right.m == 0:
        return left
    exponent = min(left.e, right.e)
    return _Exact(
        (left.m << (left.e - exponent)) + (right.m << (right.e - exponent)),
        exponent,
    )


def _sub_exact(left: _Exact, right: _Exact) -> _Exact:
    return _add_exact(left, _Exact(-right.m, right.e))


def _mul_exact(left: _Exact, right: _Exact) -> _Exact:
    return _Exact(left.m * right.m, left.e + right.e)


def _to_f32(value: _Exact) -> float:
    if value.m == 0:
        return 0.0
    rounded = _round_exact(value, 24)
    top = rounded.m.bit_length() - 1 + rounded.e
    if top < -126 or top > 127:
        raise AirRuntimeError("x87 结果超出 binary32 正规数范围")
    return float(rounded.m) * (2.0**rounded.e)


def _lane_x(lane: float) -> float:
    result = _mul_exact(
        _round_exact(
            _sub_exact(_exact(lane), _exact(float(BAND_LANE_OFFSET))),
            64,
        ),
        _exact(float(BAND_LANE_SCALE)),
    )
    return _to_f32(_round_exact(result, 64))


def _height_y(height: float) -> float:
    result = _mul_exact(
        _round_exact(
            _sub_exact(_exact(height), _exact(float(BAND_HEIGHT_OFFSET))),
            64,
        ),
        _exact(float(BAND_HEIGHT_SCALE)),
    )
    return _to_f32(_round_exact(result, 64))


def _head_height(height: float) -> float:
    difference = _round_exact(
        _add_exact(_exact(height), _exact(-float(HEIGHT_BASE))),
        64,
    )
    scaled = _round_exact(
        _mul_exact(difference, _exact(float(HEIGHT_SCALE))),
        64,
    )
    return _to_f32(
        _round_exact(
            _mul_exact(scaled, _exact(float(HEAD_HEIGHT_SCALE))),
            64,
        )
    )


def _band_half_width(width: float | np.float32, scale: float) -> float:
    lane = _mul_exact(
        _round_exact(
            _sub_exact(_exact(float(_f32(width + BAND_WIDTH_BIAS))), _exact(8.0)),
            64,
        ),
        _exact(4.0),
    )
    half = _round_exact(_mul_exact(lane, _exact(0.5)), 64)
    return _to_f32(_round_exact(_mul_exact(half, _exact(scale)), 64))


def _u_coord(lane: float, width: float, lane0: float, sign: int) -> float:
    half = _f32(width * BAND_HALF)
    edge = _f32(lane - half) if sign < 0 else _f32(half + lane)
    return float(_f32(_f32(_f32(edge - lane0) * BAND_U_SCALE) + BAND_HALF))


def _ring_scale(y: float | np.float32) -> float:
    if not (0 < y or math.isnan(y)):
        return float(BAND_RING_SCALE_LOW)
    if not (BAND_RING_HEIGHT_MAX > y):
        return float(BAND_RING_SCALE_HIGH)
    return float(
        _f32(
            _f32(_f32(BAND_ONE - _f32(y * BAND_RING_SLOPE)) * BAND_RING_SPAN)
            + BAND_RING_BASE
        )
    )


def _set_alpha(colour: int, alpha: int) -> int:
    alpha = 255 if alpha >= 255 else 0 if alpha <= 0 else alpha & 0xFF
    return ((colour & 0x00FFFFFF) | (alpha << 24)) & 0xFFFFFFFF


def _clamp01(value: float | np.float32) -> float:
    return 1.0 if value > BAND_ONE else max(float(value), 0.0)


@dataclass(frozen=True, slots=True)
class _AirPoint:
    lane: float
    width: float
    height: float
    z: float
    time_ms: float
    flag: int = 0


@dataclass(slots=True)
class _Segment:
    tiny: int = 0
    visible: int = 0
    f10: int = 0
    f1c: int = 0
    f28: int = 0
    t0: float | np.float32 = 0.0
    t1: float | np.float32 = 0.0
    zS: float | np.float32 = 0.0
    zE: float | np.float32 = 0.0
    xS: float | np.float32 = 0.0
    xE: float | np.float32 = 0.0
    yS: float | np.float32 = 0.0
    yE: float | np.float32 = 0.0
    wS: float | np.float32 = 0.0
    wE: float | np.float32 = 0.0
    start: int = 0
    end: int = 0
    vS: float | np.float32 = 0.0
    vE: float | np.float32 = 0.0
    u0S: float | np.float32 = 0.0
    u1S: float | np.float32 = 0.0
    u0E: float | np.float32 = 0.0
    u1E: float | np.float32 = 0.0


@dataclass(frozen=True, slots=True)
class _RawVertex:
    x: float | np.float32
    y: float | np.float32
    z: float | np.float32
    colour: int
    u: float | np.float32
    v: float | np.float32


def _lerp_start(segment: _Segment, original: _Segment, amount: float) -> None:
    inverse = _f32(BAND_ONE - amount)
    segment.xS = _f32(_f32(amount * original.xE) + _f32(inverse * original.xS))
    segment.wS = _f32(_f32(amount * original.wE) + _f32(inverse * original.wS))
    segment.vS = _f32(_f32(amount * original.vE) + _f32(inverse * original.vS))
    segment.yS = _f32(_f32(amount * original.yE) + _f32(inverse * original.yS))
    segment.u0S = _f32(_f32(amount * original.u0E) + _f32(inverse * original.u0S))
    segment.u1S = _f32(_f32(amount * original.u1E) + _f32(inverse * original.u1S))


def _lerp_end(segment: _Segment, original: _Segment, amount: float) -> None:
    inverse = _f32(BAND_ONE - amount)
    segment.xE = _f32(_f32(amount * original.xS) + _f32(inverse * original.xE))
    segment.wE = _f32(_f32(amount * original.wS) + _f32(inverse * original.wE))
    segment.vE = _f32(_f32(amount * original.vS) + _f32(inverse * original.vE))
    segment.yE = _f32(_f32(amount * original.yS) + _f32(inverse * original.yE))
    segment.u0E = _f32(_f32(amount * original.u0S) + _f32(inverse * original.u0E))
    segment.u1E = _f32(_f32(amount * original.u1S) + _f32(inverse * original.u1E))


def _append_quad(
    target: list[_RawVertex],
    corners: tuple[_RawVertex, _RawVertex, _RawVertex, _RawVertex],
    order: Sequence[int],
) -> None:
    target.extend(corners[index] for index in order)


def _band_vertex(vertex: _RawVertex) -> BandVertex:
    for value in (vertex.x, vertex.y, vertex.z, vertex.u, vertex.v):
        if math.isnan(value):
            raise AirRuntimeError("AIR band 产生 NaN，浮点环境不在已验证范围")
    return BandVertex(
        x=float(_f32(vertex.x)),
        y=float(_f32(vertex.y)),
        z=float(_f32(vertex.z)),
        color=vertex.colour,
        u=float(_f32(vertex.u)),
        v=float(_f32(vertex.v)),
    )


def _profile_packet(
    pack: Pack,
    profile: str,
    priority: int,
    sort_depth_camera: SortDepthCamera,
) -> tuple[int, int, float]:
    entry = pack.entries.get(profile)
    if entry is None:
        raise AirRuntimeError(f"缺少 AIR band profile {profile}")
    meta = entry.meta
    pass_index = meta.get("pass")
    layer = meta.get("layer")
    initial_key = meta.get("initialKey")
    sort_position = meta.get("sortPosition")
    sort_distance_offset = meta.get("sortDistanceOffset")
    if (
        type(pass_index) is not int
        or type(layer) is not int
        or type(initial_key) is not int
        or not isinstance(sort_position, list)
        or len(sort_position) != 3
        or not all(isinstance(value, (int, float)) for value in sort_position)
        or not isinstance(sort_distance_offset, (int, float))
    ):
        raise AirRuntimeError(f"AIR band profile {profile} 缺少最终排序字段")
    depth = sort_depth_camera.primitive(
        [float(value) for value in sort_position],
        float(sort_distance_offset),
    )
    return pass_index, sort_key(initial_key, layer, priority), depth


def air_band_layers(
    *,
    pack: Pack,
    timeline: LxchuTimeline,
    points: tuple[_AirPoint, ...],
    mode: int,
    narrow: int,
    profiles: tuple[str | None, str | None, str | None],
    priority: int,
    now_ms: float,
    sort_depth_camera: SortDepthCamera,
    statics: AirBandStatics | None = None,
    generator_head: bool = True,
    v_min: float = 0.0,
    v_max: float = 1.0,
) -> tuple[BandDraw, ...]:
    """逐函数移植 ``airBand.ts::writeAirBand`` 的三层顶点生成。"""
    if mode not in BAND_ALPHA:
        raise AirRuntimeError(f"未知 AIR band mode {mode}")
    if len(points) == 0:
        return ()
    now_frames = _f32(_f32(now_ms * np.float32(0.06)))
    times = tuple(
        _f32(_f32(_f32(point.time_ms * np.float32(0.06))) - now_frames)
        for point in points
    )
    carried = statics or AirBandStatics()
    if carried.zero_depth is None:
        carried.zero_depth = note_depth(timeline, now_ms, now_ms)
    zero_depth = carried.zero_depth
    lane0 = points[0].lane
    nseg = len(points) if generator_head else len(points) - 1
    if nseg <= 0:
        return ()
    segments = [_Segment() for _ in range(nseg)]
    idx = 0
    chain_start = 0
    first_tiny = -1

    if generator_head:
        segment = segments[0]
        endpoint = points[0]
        segment.t0 = segment.t1 = times[0]
        segment.zS = segment.zE = endpoint.z
        segment.visible = 1
        segment.f28 = 1 if profiles[2] is not None else 0
        segment.xS = segment.xE = _lane_x(endpoint.lane)
        segment.yS = 0.0
        segment.yE = _height_y(endpoint.height)
        segment.wS = segment.wE = endpoint.width
        segment.start = segment.end = 1
        segment.vS = _f32(v_min)
        segment.vE = _f32(v_max)
        segment.u0S = segment.u0E = _u_coord(endpoint.lane, endpoint.width, lane0, -1)
        segment.u1S = segment.u1E = _u_coord(endpoint.lane, endpoint.width, lane0, 1)
        idx = 1

    if len(points) != 1:
        for point_index in range(len(points) - 1):
            segment = segments[idx]
            first = points[point_index]
            second = points[point_index + 1]
            segment.t0 = times[point_index]
            segment.t1 = times[point_index + 1]
            if BAND_EPS > segment.t0 and segment.t1 > -BAND_EPS:
                segment.tiny = 1
                if first_tiny == -1:
                    first_tiny = idx
            segment.zS = first.z
            segment.zE = second.z
            segment.visible = 1
            segment.f10 = 1 if profiles[0] is not None else 0
            segment.f1c = 1 if profiles[1] is not None else 0
            segment.f28 = 1 if profiles[2] is not None else 0
            segment.xS = _lane_x(first.lane)
            segment.xE = _lane_x(second.lane)
            segment.yS = _height_y(first.height)
            segment.yE = _height_y(second.height)
            segment.wS = first.width
            segment.wE = second.width
            segment.start = 1 if idx == 0 or first.flag != 0 else 0
            segment.end = 1 if idx == nseg - 1 or second.flag != 0 else 0
            segment.vS = _f32(v_min)
            segment.vE = _f32(v_max)
            segment.u0S = _u_coord(first.lane, first.width, lane0, -1)
            segment.u1S = _u_coord(first.lane, first.width, lane0, 1)
            segment.u0E = _u_coord(second.lane, second.width, lane0, -1)
            segment.u1E = _u_coord(second.lane, second.width, lane0, 1)
            if segment.end:
                total = max(
                    abs(_f32(segment.t1 - segments[chain_start].t0)),
                    float(BAND_MIN_SPAN),
                )
                inverse = _f32(BAND_ONE / total)
                accumulated = 0.0
                q = _f32(inverse * 0.0)
                for chain_index in range(chain_start, idx + 1):
                    chain_segment = segments[chain_index]
                    chain_segment.vS = min(max(q, _f32(v_min)), _f32(v_max))
                    accumulated = _f32(
                        accumulated + abs(_f32(chain_segment.t0 - chain_segment.t1))
                    )
                    q = _f32(inverse * accumulated)
                    chain_segment.vE = min(max(q, _f32(v_min)), _f32(v_max))
                chain_start = idx + 1
            idx += 1

        if first_tiny >= 0:
            segment = segments[first_tiny]
            distance = abs(_f32(segment.t1 - segment.t0))
            if BAND_EPS > abs(distance):
                distance = float(BAND_EPS)
            amount = _clamp01(_f32(abs(segment.t0) / distance))
            split = replace(segment)
            segments.insert(first_tiny + 1, split)
            inverse = _f32(BAND_ONE - amount)
            segment.t1 = 0.0
            segment.zE = zero_depth
            segment.end = 0
            segment.t0 = 0.0
            segment.xE = _f32(_f32(segment.xS * inverse) + _f32(amount * segment.xE))
            segment.yE = _f32(_f32(segment.yS * inverse) + _f32(amount * segment.yE))
            segment.wE = _f32(_f32(segment.wS * inverse) + _f32(amount * segment.wE))
            segment.vE = _f32(_f32(segment.vS * inverse) + _f32(amount * segment.vE))
            segment.u0E = _f32(_f32(segment.u0S * inverse) + _f32(amount * segment.u0E))
            segment.u1E = _f32(_f32(segment.u1S * inverse) + _f32(amount * segment.u1E))
            split.zS = zero_depth
            split.xS = segment.xE
            split.yS = segment.yE
            split.wS = segment.wE
            split.start = 0
            split.vS = segment.vE
            split.u0S = segment.u0E
            split.u1S = segment.u1E

    for segment in segments:
        if (BAND_NEAR > segment.zS and BAND_NEAR > segment.zE) or (
            segment.zS > BAND_FAR and segment.zE > BAND_FAR
        ):
            segment.visible = 0
        if not segment.visible:
            continue
        distance = abs(_f32(segment.zS - segment.zE))
        if not distance >= BAND_EPS:
            continue
        original = replace(segment)
        if original.zS > BAND_FAR:
            _lerp_start(
                segment,
                original,
                _clamp01(_f32(_f32(original.zS - BAND_FAR) / distance)),
            )
            segment.zS = float(BAND_FAR)
        if original.zE > BAND_FAR:
            _lerp_end(
                segment,
                original,
                _clamp01(_f32(_f32(original.zE - BAND_FAR) / distance)),
            )
            segment.zE = float(BAND_FAR)
        if BAND_NEAR > original.zS:
            _lerp_start(
                segment,
                original,
                _clamp01(_f32(_f32(BAND_NEAR - original.zS) / distance)),
            )
            segment.zS = float(BAND_NEAR)
        if BAND_NEAR > original.zE:
            _lerp_end(
                segment,
                original,
                _clamp01(_f32(_f32(BAND_NEAR - original.zE) / distance)),
            )
            segment.zE = float(BAND_NEAR)

    alpha_a, alpha_b = BAND_ALPHA[mode]
    colour_a = _set_alpha(BASE_COLOUR, alpha_a)
    colour_b = _set_alpha(BASE_COLOUR, alpha_b)
    body: list[_RawVertex] = []
    ring: list[_RawVertex] = []
    edge: list[_RawVertex] = []
    for segment in segments:
        if not segment.visible:
            continue
        reverse = segment.zE <= segment.zS
        if segment.f10:
            half_start = _band_half_width(segment.wS, float(BAND_BODY_SCALE))
            half_end = _band_half_width(segment.wE, float(BAND_BODY_SCALE))
            corners = (
                _RawVertex(
                    _f32(segment.xS - half_start),
                    segment.yS,
                    segment.zS,
                    colour_a,
                    segment.u0S,
                    segment.vS,
                ),
                _RawVertex(
                    _f32(half_start + segment.xS),
                    segment.yS,
                    segment.zS,
                    colour_a,
                    segment.u1S,
                    segment.vS,
                ),
                _RawVertex(
                    _f32(segment.xE - half_end),
                    segment.yE,
                    segment.zE,
                    colour_a,
                    segment.u0E,
                    segment.vE,
                ),
                _RawVertex(
                    _f32(half_end + segment.xE),
                    segment.yE,
                    segment.zE,
                    colour_a,
                    segment.u1E,
                    segment.vE,
                ),
            )
            _append_quad(body, corners, ORDER_REVERSE if reverse else ORDER_FORWARD)
        if segment.f1c:
            half_start = _band_half_width(segment.wS, _ring_scale(segment.yS))
            half_end = _band_half_width(segment.wE, _ring_scale(segment.yE))
            corners = (
                _RawVertex(
                    _f32(segment.xS - half_start),
                    0.0,
                    segment.zS,
                    RING_COLOUR,
                    segment.u0S,
                    segment.vS,
                ),
                _RawVertex(
                    _f32(half_start + segment.xS),
                    0.0,
                    segment.zS,
                    RING_COLOUR,
                    segment.u1S,
                    segment.vS,
                ),
                _RawVertex(
                    _f32(segment.xE - half_end),
                    0.0,
                    segment.zE,
                    RING_COLOUR,
                    segment.u0E,
                    segment.vE,
                ),
                _RawVertex(
                    _f32(half_end + segment.xE),
                    0.0,
                    segment.zE,
                    RING_COLOUR,
                    segment.u1E,
                    segment.vE,
                ),
            )
            _append_quad(ring, corners, ORDER_REVERSE if reverse else ORDER_FORWARD)
        if segment.f28:
            half = BAND_EDGE_HALF_NARROW if narrow == 1 else BAND_EDGE_HALF
            corners = (
                _RawVertex(
                    _f32(segment.xS - half),
                    segment.yS,
                    segment.zS,
                    colour_b,
                    0.0,
                    segment.vS,
                ),
                _RawVertex(
                    _f32(half + segment.xS),
                    segment.yS,
                    segment.zS,
                    colour_b,
                    1.0,
                    segment.vS,
                ),
                _RawVertex(
                    _f32(segment.xE - half),
                    segment.yE,
                    segment.zE,
                    colour_b,
                    0.0,
                    segment.vE,
                ),
                _RawVertex(
                    _f32(segment.xE + half),
                    segment.yE,
                    segment.zE,
                    colour_b,
                    1.0,
                    segment.vE,
                ),
            )
            _append_quad(edge, corners, ORDER_EDGE)

    result: list[BandDraw] = []
    for profile, layer, vertices in (
        (profiles[0], "body", body),
        (profiles[1], "centre", ring),
        (profiles[2], "pulse", edge),
    ):
        if profile is None or not vertices:
            continue
        pass_index, key, depth = _profile_packet(
            pack,
            profile,
            priority,
            sort_depth_camera,
        )
        result.append(
            BandDraw(
                profile=profile,
                layer=cast(Literal["body", "centre", "pulse"], layer),
                vertices=tuple(_band_vertex(vertex) for vertex in vertices),
                scalar=1.0,
                pass_index=pass_index,
                key=key,
                depth=depth,
            )
        )
    return tuple(result)


def ladder_band_layers(
    *,
    pack: Pack,
    timeline: LxchuTimeline,
    notes: tuple[LxchuNote, ...],
    note: LxchuNote,
    mode: int,
    now_ms: float,
    sort_depth_camera: SortDepthCamera,
    statics: AirBandStatics | None = None,
) -> tuple[BandDraw, ...]:
    """生成 AIR ladder/CRUSH 的单层 edge-strip band。"""
    if note.kind is not LxchuObjectKind.CRUSH:
        raise AirRuntimeError("AIR ladder band 只接受 CRUSH 对象")
    if mode not in BAND_ALPHA:
        raise AirRuntimeError(f"未知 AIR ladder mode {mode}")
    color_name = note.crush_color or "default"
    try:
        color = LADDER_COLORS.index(color_name)
    except ValueError as exc:
        raise AirRuntimeError(f"未知 CRUSH 颜色 {color_name}") from exc
    if color == 15:
        return ()

    def point(
        lane: int,
        width: int,
        height_tenths: int,
        tick: int,
        flag: int,
    ) -> _AirPoint:
        note_ms = timeline.ms_at_tick(tick)
        key = region_key_at(notes, tick, lane, width)
        return _AirPoint(
            lane=float(_f32(_f32(lane) + _f32(_f32(width) * np.float32(0.5)))),
            width=float(_f32(width)),
            height=float(_f32(_f32(height_tenths) * np.float32(0.1))),
            z=note_depth(timeline, note_ms, now_ms, key=key),
            time_ms=note_ms,
            flag=flag,
        )

    points = [
        point(
            note.lane,
            note.width,
            note.crush_height_tenths or 0,
            note.start_tick,
            0,
        )
    ]
    for index, segment in enumerate(note.segments):
        points.append(
            point(
                segment.lane,
                segment.width,
                segment.height_tenths,
                segment.end_tick,
                1 if index == len(note.segments) - 1 else 0,
            )
        )
    uv = float(
        struct.unpack(
            "<f",
            struct.pack("<I", LADDER_UV_BITS[color]),
        )[0]
    )
    return air_band_layers(
        pack=pack,
        timeline=timeline,
        points=tuple(points),
        mode=mode,
        narrow=0 if color == 0 else 1,
        profiles=(None, None, LADDER_PROFILE),
        priority=(16 - note.width) & 0xFF,
        now_ms=now_ms,
        sort_depth_camera=sort_depth_camera,
        statics=statics,
        generator_head=False,
        v_min=uv,
        v_max=uv,
    )


class ObservedModelStates:
    """``airmodel``/``airband`` 的 step 查询，语义对应上游 ``modelStates.ts``。"""

    def __init__(
        self,
        record_count: int,
        model_events: Sequence[LxchuAirModelEvent] = (),
        band_events: Sequence[LxchuAirBandEvent] = (),
    ) -> None:
        parts: dict[tuple[int, int], list[tuple[float, bool]]] = {}
        records: set[int] = set()
        previous = -math.inf
        for index, event in enumerate(model_events):
            if not math.isfinite(event.time_seconds):
                raise AirRuntimeError(f"airmodel 事件 {index} 时间不是有限数")
            if event.time_seconds < previous:
                raise AirRuntimeError(f"airmodel 事件 {index} 非时间有序")
            previous = event.time_seconds
            if not 0 <= event.note < record_count:
                raise AirRuntimeError(f"airmodel 事件 {index} note 越界")
            if not 0 <= event.part <= 0xFFFF:
                raise AirRuntimeError(f"airmodel 事件 {index} part 越界")
            parts.setdefault((event.note, event.part), []).append(
                (event.time_seconds, event.shown)
            )
            if not self._is_ground_part(event.part):
                records.add(event.note)

        bands: dict[int, list[tuple[float, int]]] = {}
        previous = -math.inf
        for index, event in enumerate(band_events):
            if not math.isfinite(event.time_seconds):
                raise AirRuntimeError(f"airband 事件 {index} 时间不是有限数")
            if event.time_seconds < previous:
                raise AirRuntimeError(f"airband 事件 {index} 非时间有序")
            previous = event.time_seconds
            if not 0 <= event.note < record_count:
                raise AirRuntimeError(f"airband 事件 {index} note 越界")
            if not 0 <= event.mode <= BAND_ENDED:
                raise AirRuntimeError(f"airband 事件 {index} mode 越界")
            bands.setdefault(event.note, []).append((event.time_seconds, event.mode))
        self._parts = {
            key: (
                tuple(value[0] for value in values),
                tuple(value[1] for value in values),
            )
            for key, values in parts.items()
        }
        self._records = records
        self._bands = {
            record: (
                tuple(value[0] for value in values),
                tuple(value[1] for value in values),
            )
            for record, values in bands.items()
        }

    @staticmethod
    def _is_ground_part(part: int) -> bool:
        return part == 0xFFF8 or part == 0xFFF7 or 0xE000 <= part < 0xF000

    def has(self, record: int, part: int | None = None) -> bool:
        if part is None:
            return record in self._records
        return (record, part) in self._parts

    def shown_at(self, record: int, part: int, step: int) -> bool:
        values = self._parts.get((record, part))
        if values is None:
            return False
        now = step / 120.0
        times, shown = values
        index = bisect_right(times, now) - 1
        return index >= 0 and shown[index]

    def mode_at(self, record: int, step: int) -> int:
        values = self._bands.get(record)
        if values is None:
            return BAND_ENDED
        now = step / 120.0
        times, modes = values
        index = bisect_right(times, now) - 1
        return modes[index] if index >= 0 else BAND_ENDED


def _step_for_seconds(seconds: float) -> int:
    if not math.isfinite(seconds) or seconds <= 0:
        return 0
    step = int(seconds * 120)
    if seconds < step / 120.0:
        step -= 1
    if seconds >= (step + 1) / 120.0:
        step += 1
    return max(0, step)


class AirRuntime:
    """把 lxchu AIR 挂接转换成逐帧 mesh/band packet。"""

    def __init__(
        self,
        pack: Pack,
        score: LxchuScore,
        lifecycle: LxchuLifecycle | None = None,
        *,
        model_states: ObservedModelStates | None = None,
        sort_depth_camera: SortDepthCamera | None = None,
        motion_tracks: MotionTrackSet | None = None,
        **legacy: object,
    ) -> None:
        unsupported_legacy = set(legacy) - {"view_projection"}
        if unsupported_legacy:
            names = ", ".join(sorted(unsupported_legacy))
            raise TypeError(f"AirRuntime 未知参数：{names}")
        self.pack = pack
        self.lifecycle = lifecycle or LxchuLifecycle(score)
        # airmodel/airband 可见性由调用方传入的 score 观察值决定；默认构造
        # lifecycle 时它与 lifecycle.score 相同，测试或诊断也可显式注入状态。
        self.score = score
        self.states = model_states or ObservedModelStates(
            len(score.notes),
            score.air_model_events,
            score.air_band_events,
        )
        self.motion_tracks = motion_tracks or MotionTrackSet.build(
            self.lifecycle.score,
            self.lifecycle,
            speed=self.lifecycle.settings.speed,
        )
        self.sort_depth_camera = sort_depth_camera
        self._air_band_statics = AirBandStatics()

    def _sort_depth(self) -> SortDepthCamera:
        if self.sort_depth_camera is None:
            from .field_camera import read_field_camera_frame

            self.sort_depth_camera = read_field_camera_frame(
                self.pack,
                1280,
                720,
            ).sort_depth_camera()
        return self.sort_depth_camera

    def _require_observed(self, record: int) -> None:
        if not self.states.has(record):
            raise AirRuntimeError(
                f"AIR record {record} 缺少 airmodel 观测；"
                "当前 lxchu 域尚未保存生命周期 bake 事件"
            )

    def _model_instances(
        self,
        *,
        record: int,
        model_id: int | str,
        world: tuple[float, ...],
        depth: float,
        width: int,
        sorting: Literal["own", "group"],
        part: int | None = None,
        step: int | None = None,
    ) -> list[NoteInstance]:
        model = _model_plan(self.pack, model_id)
        key = sort_key(
            model.initial_key,
            model.layer,
            width_priority(width, model.width_base, model.width_step),
        )
        instances: list[NoteInstance] = []
        for mesh in model.meshes:
            mesh_matrix = _mesh_matrix(self.pack, mesh)
            composed = _multiply_affine(world, mesh_matrix)
            frame = (
                self.motion_tracks.frame_at(
                    record,
                    part,
                    model.id,
                    step,
                )
                if part is not None and step is not None
                else None
            )
            instances.append(
                NoteInstance(
                    record=record,
                    model=model.entry_name,
                    mesh=mesh,
                    pass_index=model.pass_index,
                    key=key,
                    depth=depth,
                    world=composed,
                    sort_joint=composed if sorting == "own" else mesh_matrix,
                    frame=frame,
                    part=part,
                )
            )
        return instances

    def _parent_position(self, note: LxchuNote) -> tuple[int, int, int]:
        if note.kind is LxchuObjectKind.SLIDE and note.segments:
            last = note.segments[-1]
            return last.end_tick, last.lane, last.width
        if note.kind is LxchuObjectKind.HOLD:
            return (
                note.body_end_tick if note.body_end_tick is not None else note.end_tick,
                note.lane,
                note.width,
            )
        return note.start_tick, note.lane, note.width

    def _air_hold(
        self,
        *,
        note_index: int,
        note: LxchuNote,
        segments: list[LxchuAirHold],
        now_ms: float,
        step: int,
    ) -> list[NoteInstance]:
        if not segments:
            return []
        self._require_observed(note_index)
        start_tick, lane, width = self._parent_position(note)
        start_ms = self.score.timeline.ms_at_tick(start_tick)
        tail_ms = self.score.timeline.ms_at_tick(segments[-1].end_tick)
        start_z = note_depth(self.score.timeline, start_ms, now_ms)
        tail_z = note_depth(self.score.timeline, tail_ms, now_ms)
        x = lane_position(lane, width)
        slot = width_index(width)
        head_model = AIR_HOLD_HEAD[slot]
        head_units = _model_plan(self.pack, head_model).units or 1.0
        sx = float(_f32(width) / _f32(head_units))
        head_shown = self.states.shown_at(note_index, AIR_HOLD_HEAD_PART, step)
        body_shown = self.states.shown_at(note_index, AIR_HOLD_BODY_PART, step)
        tail_shown = self.states.shown_at(note_index, AIR_HOLD_TAIL_PART, step)
        plain_shown = self.states.shown_at(note_index, AIR_HOLD_PLAIN_PART, step)
        element_ticks = air_hold_element_ticks(tuple(segments))
        element_shown = [
            (
                self.states.shown_at(note_index, index * 2, step),
                self.states.shown_at(note_index, index * 2 + 1, step),
            )
            for index in range(len(element_ticks))
        ]
        if not (
            head_shown
            or body_shown
            or tail_shown
            or plain_shown
            or any(first or second for first, second in element_shown)
        ):
            return []

        low = high = start_z
        tail_frames = _f32(_f32(tail_ms * np.float32(0.06)))
        now_frames = _f32(_f32(now_ms * np.float32(0.06)))
        ahead = _f32(tail_frames - now_frames) > 0

        def include(value: float) -> None:
            nonlocal low, high
            if not value > low:
                low = value
            if not high > value:
                high = value

        include(tail_z)
        element_depths: list[float | None] = []
        for index, tick in enumerate(element_ticks):
            end_ms = self.score.timeline.ms_at_tick(tick)
            shown = element_shown[index]
            if not (shown[0] or shown[1]):
                element_depths.append(None)
                continue
            element_frames = _f32(_f32(end_ms * np.float32(0.06)))
            if _f32(element_frames - now_frames) > 0:
                ahead = True
            depth = note_depth(self.score.timeline, end_ms, now_ms)
            element_depths.append(depth)
            include(depth)
        head_done = body_shown and not head_shown
        if ahead and head_done:
            include(note_depth(self.score.timeline, now_ms, now_ms))
        top = high
        height = _f32(_f32(high - low) * HEIGHT_FACTOR)

        instances: list[NoteInstance] = []
        if head_shown:
            instances.extend(
                self._model_instances(
                    record=note_index,
                    model_id=head_model,
                    world=_write_matrix(x, 0, start_z, sx, 1.0, 1.0),
                    depth=start_z,
                    width=width,
                    sorting="own",
                    part=AIR_HOLD_HEAD_PART,
                    step=step,
                )
            )
        if plain_shown:
            instances.extend(
                self._model_instances(
                    record=note_index,
                    model_id=AIR_HOLD_PLAIN,
                    world=_write_matrix(x, 0, start_z, 1.0, 1.0, 1.0),
                    depth=start_z,
                    width=width,
                    sorting="group",
                )
            )
        if body_shown or tail_shown:
            mode = self.states.mode_at(note_index, step)
            if mode > 2:
                raise AirRuntimeError(
                    f"AIR-HOLD {note_index} body shown 但缺少 tint 观测"
                )
            if body_shown:
                instances.extend(
                    self._model_instances(
                        record=note_index,
                        model_id=f"note/model/{AIR_HOLD_BODY[slot]}~{mode}",
                        world=(
                            sx,
                            0.0,
                            0.0,
                            float(_f32(x + BODY_OFFSET)),
                            0.0,
                            1.0,
                            0.0,
                            0.0,
                            0.0,
                            0.0,
                            float(height),
                            float(top),
                        ),
                        depth=top,
                        width=width,
                        sorting="own",
                    )
                )
            if tail_shown:
                instances.extend(
                    self._model_instances(
                        record=note_index,
                        model_id=f"note/model/{AIR_HOLD_TAIL}~{mode}",
                        world=(
                            1.0,
                            0.0,
                            0.0,
                            float(_f32(x + BODY_OFFSET)),
                            0.0,
                            1.0,
                            0.0,
                            0.0,
                            0.0,
                            0.0,
                            float(height),
                            float(top),
                        ),
                        depth=top,
                        width=width,
                        sorting="own",
                    )
                )
        for element_index, depth in enumerate(element_depths):
            if depth is None:
                continue
            world = _write_matrix(x, float(AIR_HOLD_ELEMENT_Y), depth, sx, 1.0, 1.0)
            for part, models in enumerate(
                (AIR_HOLD_ELEMENT_FIRST, AIR_HOLD_ELEMENT_SECOND)
            ):
                if not element_shown[element_index][part]:
                    continue
                instances.extend(
                    self._model_instances(
                        record=note_index,
                        model_id=models[slot],
                        world=world,
                        depth=depth,
                        width=width,
                        sorting="own",
                        part=element_index * 2 + part,
                        step=step,
                    )
                )
        return instances

    def _air_slide(
        self,
        *,
        note_index: int,
        note: LxchuNote,
        attachment: LxchuAirSlide,
        now_ms: float,
        step: int,
    ) -> tuple[list[NoteInstance], tuple[BandDraw, ...], set[str]]:
        unsupported: set[str] = set()
        if attachment.color == "pink":
            unsupported.add("AIR-SLIDE pink variant")
            return [], (), unsupported
        if not attachment.segments:
            raise AirRuntimeError(f"AIR-SLIDE {note_index} 没有 segment")
        self._require_observed(note_index)
        start_tick, lane, width = self._parent_position(note)
        start_ms = self.score.timeline.ms_at_tick(start_tick)
        start_z = note_depth(self.score.timeline, start_ms, now_ms)
        head_height = attachment.height_tenths * 0.1
        variant = 2 if attachment.color == "default" else 0
        slot = width_index(width)
        head_model_id = AIR_SLIDE_HEAD[3 * slot + variant]
        head_model = _model_plan(self.pack, head_model_id)
        sx = float(_f32(width) / _f32(head_model.units or 1.0))
        x = lane_position(lane, width)
        instances: list[NoteInstance] = []
        if self.states.shown_at(note_index, AIR_SLIDE_HEAD_PART, step):
            instances.extend(
                self._model_instances(
                    record=note_index,
                    model_id=head_model_id,
                    world=_write_matrix(
                        x, 0.0, start_z, sx, _head_height(head_height), 1.0
                    ),
                    depth=start_z,
                    width=width,
                    sorting="own",
                    part=AIR_SLIDE_HEAD_PART,
                    step=step,
                )
            )

        points = [
            _AirPoint(
                lane=float(lane) + width * 0.5,
                width=float(width),
                height=float(head_height),
                z=start_z,
                time_ms=start_ms,
                flag=1,
            )
        ]
        previous_lane = lane
        previous_width = width
        previous_height = head_height
        for node_index, segment in enumerate(attachment.segments):
            end_ms = self.score.timeline.ms_at_tick(segment.end_tick)
            z = note_depth(self.score.timeline, end_ms, now_ms)
            points.append(
                _AirPoint(
                    lane=float(previous_lane) + previous_width * 0.5,
                    width=float(previous_width),
                    height=float(previous_height),
                    z=z,
                    time_ms=end_ms,
                    flag=0,
                )
            )
            if segment.shown:
                y = _height_y(segment.height_tenths * 0.1)
                node_model_first = AIR_SLIDE_NODE_FIRST[width_index(segment.width)]
                node_sx = float(
                    _f32(segment.width)
                    / _f32(_model_plan(self.pack, node_model_first).units or 1.0)
                )
                for part, models in enumerate(
                    (AIR_SLIDE_NODE_FIRST, AIR_SLIDE_NODE_SECOND)
                ):
                    if not self.states.shown_at(
                        note_index, node_index * 2 + part, step
                    ):
                        continue
                    model_id = models[width_index(segment.width)]
                    world = list(
                        _write_matrix(
                            lane_position(segment.lane, segment.width),
                            y,
                            z,
                            node_sx,
                            1.0,
                            1.0,
                        )
                    )
                    if part == 1:
                        world[5] = float(_f32(y * NODE_TAIL_SCALE))
                    instances.extend(
                        self._model_instances(
                            record=note_index,
                            model_id=model_id,
                            world=tuple(world),
                            depth=z,
                            width=segment.width,
                            sorting="own",
                            part=node_index * 2 + part,
                            step=step,
                        )
                    )
            previous_lane = segment.lane
            previous_width = segment.width
            previous_height = segment.height_tenths * 0.1
        end_ms = self.score.timeline.ms_at_tick(attachment.segments[-1].end_tick)
        points.append(
            _AirPoint(
                lane=float(previous_lane) + previous_width * 0.5,
                width=float(previous_width),
                height=float(previous_height),
                z=note_depth(self.score.timeline, end_ms, now_ms),
                time_ms=end_ms,
                flag=1,
            )
        )
        mode = self.states.mode_at(note_index, step)
        if mode == BAND_ENDED:
            return instances, (), unsupported
        if mode not in BAND_ALPHA:
            raise AirRuntimeError(f"AIR-SLIDE {note_index} band mode 非法：{mode}")
        resources = (
            AIR_SLIDE_BAND_RESOURCES[variant],
            AIR_SLIDE_BAND_RESOURCES[variant + 3],
            AIR_SLIDE_BAND_RESOURCES[variant + 6],
        )
        profiles = (
            f"note/band/slide/3/{resources[0]}",
            f"note/band/slide/3/{resources[1]}",
            f"note/band/slide/2/{resources[2]}",
        )
        bands = air_band_layers(
            pack=self.pack,
            timeline=self.score.timeline,
            points=tuple(points),
            mode=mode,
            narrow=0,
            profiles=profiles,
            priority=(16 - width) & 0xFF,
            now_ms=now_ms,
            sort_depth_camera=self._sort_depth(),
            statics=self._air_band_statics,
        )
        return instances, bands, unsupported

    def _plain_air(
        self,
        *,
        note_index: int,
        note: LxchuNote,
        attachment: LxchuAir,
        now_ms: float,
        step: int,
    ) -> list[NoteInstance]:
        self._require_observed(note_index)
        if not self.states.shown_at(note_index, PLAIN_AIR_PART, step):
            return []
        tick, lane, width = self._parent_position(note)
        direction = AIR_DIRECTION.get(attachment.direction)
        if direction is None:
            raise AirRuntimeError(f"未知 AIR 方向 {attachment.direction}")
        model_id = AIR_MODELS[direction * 16 + width_index(width)]
        model = _model_plan(self.pack, model_id)
        sx = 1.0 if not model.units else float(_f32(width) / _f32(model.units))
        if direction in {2, 4}:
            sx = -sx
        air_ms = self.score.timeline.ms_at_tick(tick)
        z = note_depth(self.score.timeline, air_ms, now_ms)
        return self._model_instances(
            record=note_index,
            model_id=model_id,
            world=_write_matrix(
                lane_position(lane, width),
                0.0,
                z,
                sx,
                1.0,
                float(MODEL_SCALE_Z),
            ),
            depth=z,
            width=width,
            sorting="own",
            part=PLAIN_AIR_PART,
            step=step,
        )

    def evaluate(self, seconds: float) -> AirEvaluateResult:
        if not math.isfinite(seconds):
            raise AirRuntimeError("seconds 必须是有限数")
        now_ms = seconds * 1000.0
        step = _step_for_seconds(seconds)
        instances: list[NoteInstance] = []
        bands: list[BandDraw] = []
        unsupported: set[str] = set()
        for note_index, note in enumerate(self.score.notes):
            if note.kind is LxchuObjectKind.CRUSH:
                mode = self.states.mode_at(note_index, step)
                if mode != BAND_ENDED:
                    bands.extend(
                        ladder_band_layers(
                            pack=self.pack,
                            timeline=self.score.timeline,
                            notes=self.score.notes,
                            note=note,
                            mode=mode,
                            now_ms=now_ms,
                            sort_depth_camera=self._sort_depth(),
                            statics=self._air_band_statics,
                        )
                    )
                continue
            holds = [
                attachment
                for attachment in note.attachments
                if isinstance(attachment, LxchuAirHold)
            ]
            if holds:
                instances.extend(
                    self._air_hold(
                        note_index=note_index,
                        note=note,
                        segments=holds,
                        now_ms=now_ms,
                        step=step,
                    )
                )
            for attachment in note.attachments:
                if isinstance(attachment, LxchuAirSlide):
                    packets, layers, missing = self._air_slide(
                        note_index=note_index,
                        note=note,
                        attachment=attachment,
                        now_ms=now_ms,
                        step=step,
                    )
                    instances.extend(packets)
                    bands.extend(layers)
                    unsupported.update(missing)
                elif isinstance(attachment, LxchuAir):
                    instances.extend(
                        self._plain_air(
                            note_index=note_index,
                            note=note,
                            attachment=attachment,
                            now_ms=now_ms,
                            step=step,
                        )
                    )
        return AirEvaluateResult(
            instances=tuple(instances),
            bands=tuple(bands),
            unsupported=tuple(sorted(unsupported)),
        )


__all__ = [
    "AIR_HOLD_BODY_PART",
    "AIR_HOLD_HEAD_PART",
    "AIR_HOLD_PLAIN_PART",
    "AIR_HOLD_TAIL_PART",
    "AIR_SLIDE_HEAD_PART",
    "PLAIN_AIR_PART",
    "AirBandStatics",
    "AirEvaluateResult",
    "AirRuntime",
    "AirRuntimeError",
    "ObservedModelStates",
    "air_band_layers",
    "ladder_band_layers",
    "unsupported_air_semantics",
]
