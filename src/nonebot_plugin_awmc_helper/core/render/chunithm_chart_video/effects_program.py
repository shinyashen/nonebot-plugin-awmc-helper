"""AFB node program、display state、motion 与 draw binding 解码。

对应上游 ``effects/eval/program.ts`` 和 ``effects/eval/draw.ts``。这里刻意保留
原始 motion type 与 offset：运行动画阶段按 type 分支，未知类型立即报
``UnsupportedEffectProgram``，不会退回截图或简化图标。
"""

from __future__ import annotations

import struct
from typing import Any
from dataclasses import field, replace, dataclass
from collections.abc import Mapping

from .effects_decoder import EffectNode, EffectResource, EffectFormatError


class UnsupportedEffectProgram(EffectFormatError):
    """当前 CP1 子集尚未实现的有效上游语义。"""


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _i32(value: int) -> int:
    """把 AFB 参数 word 按上游 JavaScript ToInt32 语义解释。"""
    return value - 0x1_0000_0000 if value & 0x8000_0000 else value


@dataclass(frozen=True, slots=True)
class MatrixRecord:
    mode: int
    kind: int
    value_mode: int
    uniform_axes: bool
    value: tuple[float, float, float]
    maximum: tuple[float, float, float]
    random_range: tuple[float, float, float]
    wave_high_min: tuple[float, float, float]
    wave_high_max: tuple[float, float, float]
    period: tuple[float, float]
    phase: tuple[float, float]


@dataclass(frozen=True, slots=True)
class GoalRecord:
    target: tuple[float, float, float]
    start: float
    duration: float
    exponent: float
    kind: int
    easing: int


@dataclass(frozen=True, slots=True)
class MaterialKey:
    color: int
    second_color: int
    duration: float
    mode: int
    period: float


@dataclass(frozen=True, slots=True)
class Curve:
    component: int
    interpolation: int
    keys: tuple[float, ...]
    count: int


@dataclass(frozen=True, slots=True)
class PatternProgram:
    columns: int
    rows: int
    interval: float
    first: int
    last: int
    direction: int
    initial: int
    loop: bool
    order: int


@dataclass(frozen=True, slots=True)
class MotionProgram:
    type: int
    offset: int
    data: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class PrimitiveProgram:
    minimum_radius: float
    maximum_radius: float
    angle_maximum: int
    angle_minimum: int
    half_width: float
    half_height: float


@dataclass(frozen=True, slots=True)
class GeometryProgram:
    count: int
    values: tuple[float, ...]
    colors: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class NodeProgram:
    offset: int
    index: int
    type: int
    id: int
    flags: int
    parent: int | None
    children: tuple[int, ...]
    auto_children: tuple[int, ...]
    start: float
    interval: float
    count: int
    emissions: int
    life: float
    translation_only: bool
    has_color: bool
    color: int
    animated: bool
    coordinate_mode: int
    layer_source: int
    priority_source: int


@dataclass(frozen=True, slots=True)
class AnimationProgram:
    node: NodeProgram
    motions: tuple[MotionProgram, ...]
    elements_300: tuple[int, ...]
    color_initial: int
    primitive: PrimitiveProgram | None
    geometry: GeometryProgram | None


@dataclass(frozen=True, slots=True)
class DisplayProgram:
    root: NodeProgram
    child: NodeProgram | None
    state_id: int


@dataclass(frozen=True, slots=True)
class Sampler:
    wrap_u: int = 2
    wrap_v: int = 2
    min_filter: int = 1
    mag_filter: int = 1
    mip_filter: int = 0
    aniso_number: int = 1
    lod_bias_bits: int = 0


@dataclass(frozen=True, slots=True)
class TextureBinding:
    element_offset: int
    reference_ordinal: int
    resource_index: int
    reference_value: int
    parameter_words: tuple[int, ...]
    sampler: Sampler


@dataclass(frozen=True, slots=True)
class SimpleMaterial:
    context: bytes
    source_flags: int
    feature_word96: int
    feature_word100: int
    material_key: tuple[int, int]
    environment_index: int
    fixed_param0: tuple[float, float, float, float]
    slope_bias: float
    slope_bias_bits: int
    blend_row: tuple[int, ...]
    color_write: int


@dataclass(frozen=True, slots=True)
class PrimitiveDraw:
    node: NodeProgram
    layout: int
    strip: bool
    vertex_count: int
    element_offsets: tuple[int, ...]
    slots: tuple[tuple[TextureBinding, ...], ...]
    animated_texture_offsets: bool
    material: SimpleMaterial
    layer: int
    priority: int
    order_key: int
    sort_distance_offset: float


@dataclass(frozen=True, slots=True)
class ParticleDraw:
    node: NodeProgram
    binding: TextureBinding
    source_flags: int
    feature_word144: int
    blend_row: tuple[int, ...]
    layer: int
    priority: int
    order_key: int
    soft_edge_distance: float | None = None
    rgb_scale: float = 1.0
    refraction_mode: int | None = None
    refraction_parameter: float = 0.0


# 上游 effects/eval/tables.ts::BLEND_ROWS。
# 每行的值为 blend 状态选择，不是本项目的视觉常量。
BLEND_ROWS: tuple[tuple[int, ...], ...] = (
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        2,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        2,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        7,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        6,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        2,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        1,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        2,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        2,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        7,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        6,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        2,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        0,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
    (
        1,
        0,
        0,
        0,
        4,
        0,
        0,
        0,
        5,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
    ),
)


def _blend_row(index: int) -> tuple[int, ...]:
    # draw.ts 对越界 blend 使用 ``Math.min(flags & 63, 61)``，62 行即完整表。
    return BLEND_ROWS[min(index & 63, 61)]


@dataclass(frozen=True, slots=True)
class EffectProgram:
    resource: EffectResource
    nodes: tuple[NodeProgram, ...]
    max_schedules: int
    root: NodeProgram
    published_layer_tables: dict[int, tuple[int, ...]] = field(
        default_factory=dict,
        init=False,
        repr=False,
        compare=False,
    )

    def node(self, offset: int) -> NodeProgram:
        for node in self.nodes:
            if node.offset == offset:
                return node
        raise UnsupportedEffectProgram(f"node {offset} 不存在")

    def display(self, animation: int, requested: int) -> DisplayProgram:
        source = next(
            (node for node in self.resource.nodes if node.id == animation), None
        )
        if source is None or requested < -1:
            raise UnsupportedEffectProgram(f"animation {animation} state {requested}")
        state = next((item for item in source.states if item.id == requested), None)
        state = state or next(
            (item for item in source.states if item.id == source.default_state),
            source.states[0] if source.states else None,
        )
        if state is None:
            raise UnsupportedEffectProgram("root state 不存在")
        child: NodeProgram | None = None
        commands = [item for item in state.motions if item.type == 751]
        if commands:
            if commands[0].data is None:
                raise UnsupportedEffectProgram("751 command data 缺失")
            command = self.resource.pointer(commands[0].data + 20)
            if command is None:
                raise UnsupportedEffectProgram("751 command target 缺失")
            child_id = self.resource.i32(command + 12)
            child = next(
                (
                    item
                    for item in self.nodes
                    if item.id == child_id and item.parent == source.offset
                ),
                None,
            )
            if child is None:
                raise UnsupportedEffectProgram("751 command target 不存在")
        return DisplayProgram(self.node(source.offset), child, state.id)

    def animation(self, source: EffectNode) -> AnimationProgram:
        node = self.node(source.offset)
        if node.type not in {3, 100, 204, 6001008}:
            raise UnsupportedEffectProgram(f"animated node type {node.type}")
        if len(source.states) != 1:
            raise UnsupportedEffectProgram("只支持单一已选 state")
        chain: list[tuple[int, int, int | None]] = []
        # program.ts::animation 的顺序固定为 field 72 chain、selected-state motions、
        # field 76 chain。该顺序参与矩阵乘法与随机消耗，不能合并读取。
        header = self.resource.pointer(source.offset + 72, nullable=True)
        if header is not None:
            count = self.resource.u32(header + 4)
            at = self.resource.pointer(header) if count else None
            for _ in range(count):
                if at is None:
                    raise UnsupportedEffectProgram("motion chain 截断")
                chain.append(
                    (
                        at,
                        self.resource.u32(at),
                        self.resource.pointer(at + 36, nullable=True),
                    )
                )
                at = self.resource.pointer(at + 32, nullable=True)
        chain.extend(
            (item.offset, item.type, item.data) for item in source.states[0].motions
        )
        header = self.resource.pointer(source.offset + 76, nullable=True)
        if header is not None:
            count = self.resource.u32(header + 4)
            at = self.resource.pointer(header) if count else None
            for _ in range(count):
                if at is None:
                    raise UnsupportedEffectProgram("motion chain 截断")
                chain.append(
                    (
                        at,
                        self.resource.u32(at),
                        self.resource.pointer(at + 36, nullable=True),
                    )
                )
                at = self.resource.pointer(at + 32, nullable=True)
        motions = tuple(self._motion(node, raw) for raw in chain)
        element101 = next((item for item in source.elements if item.type == 101), None)
        primitive: PrimitiveProgram | None = None
        if node.type == 100:
            if source.settings is None:
                raise UnsupportedEffectProgram("primitive settings 缺失")
            at = source.settings
            half_width = _f32(self.resource.f32(at + 16) * 0.5)
            primitive = PrimitiveProgram(
                minimum_radius=self.resource.f32(at + 8),
                maximum_radius=self.resource.f32(at + 4),
                angle_maximum=self.resource.u32(at + 36),
                angle_minimum=self.resource.u32(at + 40),
                half_width=half_width,
                half_height=(
                    _f32(
                        half_width
                        * _f32(self.resource.f32(at + 24) / self.resource.f32(at + 16))
                    )
                    if self.resource.u32(at + 32)
                    else _f32(self.resource.f32(at + 24) * 0.5)
                ),
            )
        geometry: GeometryProgram | None = None
        if node.type == 204:
            element = next((item for item in source.elements if item.type == 102), None)
            if element is None or element.data is None:
                raise UnsupportedEffectProgram("geometry element 缺失")
            count = self.resource.u32(element.data)
            head = self.resource.pointer(element.data + 4)
            if head is None:
                raise UnsupportedEffectProgram("geometry 数据缺失")
            values: list[float] = []
            colors: list[int] = []
            for index in range(count):
                at = head + index * 24
                values.extend(
                    (
                        self.resource.f32(at),
                        self.resource.f32(at + 4),
                        self.resource.f32(at + 12),
                        self.resource.f32(at + 16),
                        self.resource.f32(at + 20),
                    )
                )
                colors.append(self.resource.u32(at + 8))
            geometry = GeometryProgram(count, tuple(values), tuple(colors))
        return AnimationProgram(
            node=node,
            motions=motions,
            elements_300=tuple(
                item.offset for item in source.elements if item.type == 300
            ),
            color_initial=(
                self.resource.u32(element101.data)
                if element101 is not None and element101.data is not None
                else 0xFFFFFFFF
            ),
            primitive=primitive,
            geometry=geometry,
        )

    def published_layers(self, layer_parameter: int) -> tuple[int, ...]:
        """上游 ``program.ts::publishedLayers`` 的递归继承规则。"""
        cached = self.published_layer_tables.get(layer_parameter)
        if cached is not None:
            return cached
        layers = [0] * len(self.nodes)
        by_offset = {node.offset: node for node in self.nodes}
        sources = {node.offset: node for node in self.resource.nodes}

        def visit(siblings: tuple[int, ...], inherited: int) -> None:
            for offset in siblings:
                source = sources[offset]
                program = by_offset[offset]
                source_layer = (
                    -1 if offset == self.resource.roots[0] else program.layer_source
                )
                byte = ((inherited if source_layer == -1 else source_layer) << 24) >> 24
                layer = 0 if byte < -1 else 31 if byte >= 32 else byte
                layers[program.index] = 5 if layer < 0 else layer
                visit(source.children, layer)
                inherited = layer

        visit(self.resource.roots, layer_parameter)
        result = tuple(layers)
        self.published_layer_tables[layer_parameter] = result
        return result

    def _motion(
        self,
        node: NodeProgram,
        raw: tuple[int, int, int | None],
    ) -> MotionProgram:
        offset, motion_type, data = raw
        if data is None:
            raise UnsupportedEffectProgram(f"motion {motion_type} data 缺失")
        if motion_type not in {
            100,
            106,
            120,
            200,
            201,
            202,
            300,
            401,
            402,
            403,
            700,
            751,
            1003,
        }:
            raise UnsupportedEffectProgram(f"motion {motion_type}")
        r = self.resource
        if motion_type == 751:
            return MotionProgram(751, offset, {"reset_at": r.i32(data + 8)})
        if motion_type == 120:
            return MotionProgram(120, offset, {})
        controller = r.pointer(self.resource.nodes[node.index].controller + 4)
        if controller is None:
            raise UnsupportedEffectProgram("node controller 缺失")
        if motion_type == 200:
            return MotionProgram(
                200,
                offset,
                {
                    "count": r.i32(controller + 32),
                    "first": (r.f32(data), r.f32(data + 4), r.f32(data + 8)),
                    "last": (r.f32(data + 16), r.f32(data + 20), r.f32(data + 24)),
                },
            )
        if motion_type == 201:
            return MotionProgram(
                201,
                offset,
                {
                    "count": r.i32(controller + 32),
                    "axis": r.u32(data),
                    "first": r.f32(data + 4),
                    "last": r.f32(data + 8),
                    "radius": r.f32(data + 12),
                    "rotate": r.u32(data + 16) != 0,
                },
            )
        if motion_type == 202:
            count = r.u32(data + 4)
            head = r.pointer(data + 8)
            if head is None:
                raise UnsupportedEffectProgram("202 rows 缺失")
            rows: list[float] = []
            for index in range(count):
                at = head + index * 48
                for base in (0, 16, 32):
                    rows.extend(r.f32(at + base + axis * 4) for axis in range(3))
            return MotionProgram(202, offset, {"count": count, "rows": tuple(rows)})
        if motion_type == 700:
            ordinal = r.i32(offset + 28)
            target_type = r.u32(data)
            preferred = (
                self.resource.nodes[node.index].elements[ordinal]
                if ordinal >= 0
                else None
            )
            element = (
                preferred
                if preferred is not None and preferred.type == target_type
                else next(
                    (
                        item
                        for item in self.resource.nodes[node.index].elements
                        if item.type == target_type
                    ),
                    None,
                )
            )
            if target_type != 300 or element is None:
                raise UnsupportedEffectProgram("texture selection target")
            return MotionProgram(
                700,
                offset,
                {
                    "element_offset": element.offset,
                    "requested": r.i32(data + 4),
                    "count": r.u32(element.offset + 12),
                },
            )
        if motion_type == 401:
            return MotionProgram(
                401,
                offset,
                {
                    "pattern": PatternProgram(
                        columns=r.i32(data + 24),
                        rows=(
                            r.i32(data + 28)
                            if r.i32(data + 28) >= 1
                            else r.i32(data + 24)
                        ),
                        interval=r.f32(data + 32),
                        first=r.i32(data + 36),
                        last=r.i32(data + 40),
                        direction=r.i32(data + 44),
                        initial=r.i32(data + 48),
                        loop=r.i32(data + 52) != 0,
                        order=r.i32(data + 20),
                    ),
                },
            )
        if motion_type == 403:
            return MotionProgram(
                403,
                offset,
                {
                    "relative": r.u32(data) == 1,
                    "target": r.i32(data + 4),
                    "value": (r.f32(data + 16), r.f32(data + 20)),
                },
            )
        if motion_type == 402:
            return MotionProgram(
                402,
                offset,
                {
                    "target": r.i32(data),
                    "rect": (
                        r.f32(data + 8),
                        r.f32(data + 12),
                        r.f32(data + 16),
                        r.f32(data + 20),
                    ),
                },
            )
        if motion_type == 100:
            head = r.pointer(data + 8)
            if head is None:
                raise UnsupportedEffectProgram("100 matrix records 缺失")
            records: list[MatrixRecord] = []
            for index in range(r.u32(data + 4)):
                at = head + index * 116
                value = (r.f32(at + 52), r.f32(at + 56), r.f32(at + 60))
                maximum = (r.f32(at + 68), r.f32(at + 72), r.f32(at + 76))
                records.append(
                    MatrixRecord(
                        mode=r.u32(at),
                        kind=r.u32(at + 4),
                        value_mode=r.u32(at + 12),
                        uniform_axes=r.u32(at + 20) != 0,
                        value=value,
                        maximum=maximum,
                        random_range=(
                            _f32(maximum[0] - value[0]),
                            _f32(maximum[1] - value[1]),
                            _f32(maximum[2] - value[2]),
                        ),
                        wave_high_min=(r.f32(at + 84), r.f32(at + 88), r.f32(at + 92)),
                        wave_high_max=(
                            r.f32(at + 100),
                            r.f32(at + 104),
                            r.f32(at + 108),
                        ),
                        period=(r.f32(at + 36), r.f32(at + 40)),
                        phase=(r.f32(at + 44), r.f32(at + 48)),
                    )
                )
            return MotionProgram(
                100,
                offset,
                {
                    "records": tuple(records),
                    "has_random": any(
                        record.mode in {4, 5} or (r.id == 60 and record.mode == 7)
                        for record in records
                    ),
                    "has_integrated": any(record.mode == 5 for record in records),
                },
            )
        if motion_type == 1003:
            head = r.pointer(data + 20)
            if head is None:
                raise UnsupportedEffectProgram("1003 curve rows 缺失")
            curves: list[Curve] = []
            for index in range(r.u32(data)):
                record = head + index * 32
                count = r.u32(record + 24)
                keys_at = r.pointer(record + 28)
                if keys_at is None:
                    raise UnsupportedEffectProgram("curve keys 缺失")
                keys = tuple(
                    r.f32(keys_at + key * 28 + axis * 4)
                    for key in range(count)
                    for axis in range(6)
                )
                curves.append(
                    Curve(
                        component=r.u32(record),
                        interpolation=r.u32(record + 8),
                        keys=keys,
                        count=count,
                    )
                )
            return MotionProgram(1003, offset, {"curves": tuple(curves)})
        if motion_type == 106:
            head = r.pointer(data)
            if head is None:
                raise UnsupportedEffectProgram("106 goals 缺失")
            goals: list[GoalRecord] = []
            for index in range(r.u32(data + 4)):
                at = head + index * 92
                goals.append(
                    GoalRecord(
                        target=(r.f32(at), r.f32(at + 4), r.f32(at + 8)),
                        start=r.f32(at + 32),
                        duration=r.f32(at + 44),
                        exponent=r.f32(at + 60),
                        kind=r.u32(at + 36),
                        easing=r.u32(at + 56),
                    )
                )
            return MotionProgram(
                106, offset, {"goals": tuple(goals), "endless": r.i32(data + 16) < 0}
            )
        head = r.pointer(data + 16)
        if head is None:
            raise UnsupportedEffectProgram("300 keys 缺失")
        keys = tuple(
            MaterialKey(
                color=r.u32(at),
                second_color=r.u32(at + 4),
                duration=r.f32(at + 32),
                mode=r.u32(at + 12),
                period=r.f32(at + 16),
            )
            for index in range(r.u32(data + 12))
            for at in (head + index * 40,)
        )
        keyed = any(key.mode == 3 for key in keys) or (
            len(keys) > 1 and any(key.mode == 5 for key in keys)
        )
        return MotionProgram(
            300,
            offset,
            {
                "keys": keys,
                "keyed": keyed,
                "has_oscillation": any(key.mode == 5 for key in keys),
                "loop": r.u32(data + 24) != 0,
                "parent_color": r.u32(data + 28) != 0 and r.u32(data + 36) == 5,
                "mask": r.u32(data + 40),
            },
        )


def read_effect_program(resource: EffectResource) -> EffectProgram:
    nodes: list[NodeProgram] = []
    by_offset: dict[int, NodeProgram] = {}
    for index, source in enumerate(resource.nodes):
        controller = resource.pointer(source.controller + 4)
        if controller is None:
            raise UnsupportedEffectProgram(f"node {source.offset} controller 缺失")
        color_element = next(
            (item for item in source.elements if item.type == 101), None
        )
        has_color = color_element is not None and color_element.data is not None
        animated = bool(source.elements) or any(
            motion.type != 751 for state in source.states for motion in state.motions
        )
        node = NodeProgram(
            offset=source.offset,
            index=index,
            type=source.type,
            id=source.id,
            flags=source.flags,
            parent=source.parent,
            children=source.children,
            auto_children=(),
            start=resource.f32(controller + 8),
            interval=resource.f32(controller + 40),
            count=resource.i32(controller + 32),
            emissions=resource.i32(controller + 52),
            life=resource.f32(controller + 16),
            translation_only=resource.u32(source.offset + 24) == 1,
            has_color=has_color,
            color=resource.u32(color_element.data)
            if has_color and color_element and color_element.data is not None
            else 0,
            animated=animated,
            coordinate_mode=resource.i32(source.offset + 48),
            layer_source=resource.i32(source.offset + 40),
            priority_source=resource.i32(source.offset + 44),
        )
        nodes.append(node)
        by_offset[source.offset] = node
    filled: list[NodeProgram] = []
    for node, source in zip(nodes, resource.nodes, strict=True):
        auto = tuple(
            child
            for child in (by_offset[offset] for offset in source.children)
            if child.flags & 1
        )
        filled.append(
            replace(
                node,
                auto_children=tuple(child.offset for child in auto),
            )
        )
    if not resource.roots:
        raise UnsupportedEffectProgram("effect 没有 root")
    root = by_offset[resource.roots[0]]
    return EffectProgram(
        resource=resource,
        nodes=tuple(filled),
        max_schedules=max(
            (len(node.auto_children) for node in filled),
            default=0,
        ),
        root=root,
    )


def order_key(layer: int, priority: int) -> int:
    return (
        (0x8000 if layer != 0 else 0) | ((layer & 0x7F) << 8) | ((priority + 128) & 255)
    )


def element_sampler(words: tuple[int, ...]) -> Sampler:
    return Sampler(
        wrap_u=2 if words[0] != 0 else 0,
        wrap_v=2 if words[1] != 0 else 0,
        min_filter=1 if words[3] != 0 else 0,
        mag_filter=1 if words[5] != 0 else 0,
    )


def draw_source_flags(
    blend_mode: int,
    node_flags: int,
    texture_blends: tuple[int | None, ...],
) -> int:
    flags = 11_526_144 & ~0x800000
    flags = (flags & ~0x3F) | min(max(blend_mode, 0), 7)
    flags = (flags & ~0x40000) | (0 if node_flags & 0x20 else 0x40000)
    flags = (flags & ~0x20000) | (0 if node_flags & 0x10 else 0x20000)
    if node_flags & 4:
        flags = (flags & ~0x1E000) | 0xE000
    elif node_flags & 0x80:
        flags = (flags & ~0x1E000) | 0x10000
    if node_flags & 0x84 == 0x84:
        flags &= ~0x1E000
    for ordinal, shift, mask in ((1, 6, 0x3C0), (2, 10, 0x1C00)):
        if ordinal >= len(texture_blends):
            continue
        blend = texture_blends[ordinal]
        if blend is not None:
            flags = (flags & ~mask) | ((blend << shift) & mask)
    return flags & 0xFFFFFFFF


def primitive_pass(feature96: int, feature100: int, key: int) -> int:
    kind = 2 if feature96 & 0x20 else 1 if feature96 & 0x40 else 0
    if feature96 & 0x80:
        kind = 3
    if feature96 & 0x2000:
        kind = 4
    user = (feature100 >> 25) & 15
    if user == 0:
        if kind < 3:
            return (8, 12, 16)[kind]
        if kind == 3:
            return 4 if key < 0x8000 else 24
    raise UnsupportedEffectProgram(f"primitive pass flags={feature96} user={user}")


def particle_pass(feature144: int, key: int) -> int:
    kind = 2 if feature144 & 0x20 else 1 if feature144 & 0x40 else 0
    if feature144 & 0x80:
        kind = 3
    if feature144 & 0x2000:
        kind = 4
    if kind < 3:
        return (8, 12, 16)[kind]
    if kind == 3:
        return 4 if key < 0x8000 else 24
    raise UnsupportedEffectProgram(f"particle pass flags={feature144}")


@dataclass(frozen=True, slots=True)
class EffectDrawPrograms:
    program: EffectProgram

    def _static_layer(self, node: NodeProgram) -> int:
        layer = node.layer_source
        if layer == -1:
            layer = (
                5
                if node.parent is None
                else self._static_layer(self.program.node(node.parent))
            )
        return max(0, min(31, (layer << 24) >> 24))

    def bindings(self, node: NodeProgram) -> tuple[TextureBinding, ...]:
        result: list[TextureBinding] = []
        source = self.program.resource.nodes[node.index]
        for element in source.elements:
            if element.type != 300:
                continue
            if element.data is None:
                raise UnsupportedEffectProgram("element300 参数缺失")
            count = self.program.resource.u32(element.offset + 12)
            head = self.program.resource.pointer(element.offset + 8) if count else None
            words = tuple(
                self.program.resource.u32(element.data + index * 4)
                for index in range(13)
            )
            for ordinal in range(count):
                if head is None:
                    raise UnsupportedEffectProgram("element300 references 缺失")
                result.append(
                    TextureBinding(
                        element_offset=element.offset,
                        reference_ordinal=ordinal,
                        resource_index=self.program.resource.u32(head + ordinal * 8),
                        reference_value=self.program.resource.u32(
                            head + ordinal * 8 + 4
                        ),
                        parameter_words=words,
                        sampler=element_sampler(words),
                    )
                )
        return tuple(result)

    def primitive(self, node: NodeProgram) -> PrimitiveDraw:
        source = self.program.resource.nodes[node.index]
        bindings = self.bindings(node)
        element_offsets = tuple(dict.fromkeys(item.element_offset for item in bindings))
        if not 1 <= len(element_offsets) <= 3:
            raise UnsupportedEffectProgram("primitive 需要 1..3 个 texture element")
        layout = (
            5
            if node.type == 100
            and len([e for e in source.elements if e.type == 300]) > 1
            else 4
        )
        geometry = next((item for item in source.elements if item.type == 102), None)
        texture_blends = tuple(
            self.program.resource.u32(item.data + 8)
            if item.data is not None and item.data is not None
            else None
            for item in source.elements
            if item.type == 300
        )
        flags = draw_source_flags(
            self.program.resource.i32(node.offset + 12),
            node.flags,
            texture_blends,
        )
        layer = self._static_layer(node)
        priority = (node.priority_source << 24) >> 24
        slots = tuple(
            tuple(item for item in bindings if item.element_offset == offset)
            for offset in element_offsets
        )
        material = _plain_material(
            flags,
            priority,
            node.coordinate_mode,
            layout,
            len(element_offsets),
        )
        for element in source.elements:
            if element.type != 6_003_002:
                continue
            if element.data is None:
                raise UnsupportedEffectProgram("material element settings 缺失")
            settings = tuple(
                self.program.resource.u32(element.data + index * 4)
                for index in range(12)
            )
            channels = tuple(
                self.program.resource.f32(element.data + offset)
                for offset in (4, 8, 12, 16, 20, 28)
            )
            material = _apply_simple_material(
                material,
                settings,
                channels,
                layout,
                len(element_offsets),
            )
        return PrimitiveDraw(
            node=node,
            layout=layout,
            strip=node.type == 204,
            vertex_count=self.program.resource.u32(geometry.data)
            if geometry is not None and geometry.data is not None
            else 6,
            element_offsets=element_offsets,
            slots=slots,
            animated_texture_offsets=any(
                motion.type == 403
                for state in source.states
                for motion in state.motions
            ),
            material=material,
            layer=layer,
            priority=priority,
            order_key=order_key(layer, priority),
            sort_distance_offset=float(-priority),
        )

    def particle(self, node: NodeProgram) -> ParticleDraw:
        source = self.program.resource.nodes[node.index]
        bindings = self.bindings(node)
        if not bindings:
            raise UnsupportedEffectProgram("particle binding 缺失")
        texture_blends = tuple(
            self.program.resource.u32(item.data + 8) if item.data is not None else None
            for item in source.elements
            if item.type == 300
        )
        flags = draw_source_flags(
            self.program.resource.i32(node.offset + 12),
            node.flags,
            texture_blends,
        )
        blend = flags & 63
        if blend == 0:
            raise UnsupportedEffectProgram("particle blend mode 0")
        row = _blend_row(blend)
        layer = self._static_layer(node)
        priority = (node.priority_source << 24) >> 24
        feature = (
            (0 if node.coordinate_mode == 2 else 0x4000)
            | ((row[0] << 5) & 0x20)
            | ((row[16] << 6) & 0x40)
        )
        return ParticleDraw(
            node=node,
            binding=bindings[0],
            source_flags=flags,
            feature_word144=feature,
            blend_row=row,
            layer=layer,
            priority=priority,
            order_key=order_key(layer, priority),
        )


def _plain_material(
    flags: int,
    priority: int,
    coordinate_mode: int,
    layout: int,
    texture_count: int,
) -> SimpleMaterial:
    context = bytearray(112)
    context[0:4] = flags.to_bytes(4, "little")
    context[20:24] = struct.pack("<f", _f32(float(-priority)))
    context[36:40] = struct.pack("<f", 1.0)
    row = _blend_row(flags & 63)
    context[88:92] = ((0xFF & ~8) | (8 if row[0] == 0 else 0)).to_bytes(4, "little")
    features = (
        (0 if coordinate_mode == 2 else 0x4000)
        | ((row[0] << 5) & 0x20)
        | ((row[16] << 6) & 0x40)
    )
    context[96:100] = features.to_bytes(4, "little")
    context[104:108] = (0xFF).to_bytes(4, "little")
    return _finish_material(bytes(context), layout, texture_count)


def _finish_material(
    context: bytes,
    layout: int,
    texture_count: int,
) -> SimpleMaterial:
    flags = int.from_bytes(context[0:4], "little")
    features = int.from_bytes(context[96:100], "little")
    feature100 = int.from_bytes(context[100:104], "little")
    row = _blend_row(flags & 63)
    key = ((features >> 4) & 8) | (int.from_bytes(context[44:48], "little") & 7)
    key |= ((flags >> 12) & 0x20) | (
        (16 * ((row[0] & 1) | ((flags & 0x3FF) << 16))) & 0xFFF0603F
    )
    key |= ((features >> 7) & 0x80) | (
        8
        * (
            (features & 8)
            | (
                32
                * (
                    (int.from_bytes(context[40:44], "little") & 31)
                    | ((layout & 31) << 7)
                )
            )
        )
    )
    for unit in range(3):
        if unit < texture_count:
            key ^= (key ^ ((key & 0xE000) + 0x2000)) & 0x6000
    return SimpleMaterial(
        context=context,
        source_flags=flags,
        feature_word96=features,
        feature_word100=feature100,
        material_key=(key & 0xFFFFFFFF, (flags >> 10) & 7),
        environment_index=key & 7,
        fixed_param0=(
            struct.unpack("<f", context[28:32])[0],
            struct.unpack("<f", context[32:36])[0],
            struct.unpack("<f", context[36:40])[0],
            0.0,
        ),
        slope_bias=struct.unpack("<f", context[24:28])[0],
        slope_bias_bits=int.from_bytes(context[24:28], "little"),
        blend_row=_blend_row(flags & 63),
        color_write=((flags >> 13) & 15) | (8 if features & 0x2000 else 0),
    )


def _apply_simple_material(
    material: SimpleMaterial,
    settings: tuple[int, ...],
    channels: tuple[float, ...],
    layout: int,
    texture_count: int,
) -> SimpleMaterial:
    """上游 draw.ts::applySimpleMaterial 的逐字段移植。"""
    context = bytearray(material.context)
    mode = settings[0]
    flags24 = settings[6]
    blend32 = _i32(settings[8])
    shadow40 = settings[10]
    selector44 = _i32(settings[11])
    features = int.from_bytes(context[96:100], "little")
    if 1 <= mode <= 3:
        context[44:48] = mode.to_bytes(4, "little")
        context[28:32] = struct.pack("<f", _f32(channels[0]))
        features |= 0x420 if mode == 1 else 0x220
    blend: int | None = None
    if flags24 & 1:
        features |= 0x2000
        blend = int.from_bytes(context[0:4], "little") & 0x3F
        if blend < 10:
            blend += 10
    elif blend32 > 0:
        blend = blend32
    if blend is not None:
        current_flags = int.from_bytes(context[0:4], "little")
        current_flags = (current_flags & ~0x3F) | (blend & 0x3F)
        context[0:4] = current_flags.to_bytes(4, "little")
        features = features & ~0x800 if blend <= 32 else features | 0x800
        row = _blend_row(current_flags & 63)
        features = (features & ~0x60) | ((row[0] << 5) & 0x20) | ((row[16] << 6) & 0x40)
        shader_row = int.from_bytes(context[88:92], "little")
        context[88:92] = ((shader_row & ~8) | (8 if row[0] == 0 else 0)).to_bytes(
            4, "little"
        )
        if blend > 32:
            features |= 0x20
    context[24:28] = struct.pack("<f", _f32(channels[4]))
    context[36:40] = struct.pack("<f", _f32(channels[5]))
    context[96:100] = ((features & ~8) | ((shadow40 << 3) & 8)).to_bytes(4, "little")
    feature100 = int.from_bytes(context[100:104], "little")
    context[100:104] = (
        (feature100 & ~0x1F0)
        | ((selector44 << 4) & 0x1F0 if selector44 >= 0 else 0x160)
    ).to_bytes(4, "little")
    return _finish_material(bytes(context), layout, texture_count)


def effects_draw_programs(program: EffectProgram) -> EffectDrawPrograms:
    return EffectDrawPrograms(program)


__all__ = [
    "AnimationProgram",
    "Curve",
    "DisplayProgram",
    "EffectDrawPrograms",
    "EffectProgram",
    "GeometryProgram",
    "GoalRecord",
    "MaterialKey",
    "MatrixRecord",
    "MotionProgram",
    "NodeProgram",
    "ParticleDraw",
    "PatternProgram",
    "PrimitiveDraw",
    "PrimitiveProgram",
    "Sampler",
    "SimpleMaterial",
    "TextureBinding",
    "UnsupportedEffectProgram",
    "effects_draw_programs",
    "order_key",
    "particle_pass",
    "primitive_pass",
    "read_effect_program",
]
