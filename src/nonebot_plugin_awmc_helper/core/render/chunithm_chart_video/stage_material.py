"""Stage 默认模型的材质参数与逐 draw UV transform 纯规划。

逐函数对应落雪 ``stage/material.ts``。本模块只产生 renderer/编译器所需的参数
布局，不创建 shader 或 GL 资源。
"""

from __future__ import annotations

import re
import math
import struct
from typing import Any, NoReturn
from dataclasses import field, dataclass
from collections.abc import Mapping, Sequence

import numpy as np

from .stage_motion_math import f32

SPECULAR_SLOT = 2
NORMAL_SLOT = 3
INCANDESCENCE_SLOT = 4
TANGENT = 6
UBYTE4 = 8
IDENTITY_TRANSFORM = (0.0, 0.0, 1.0, 1.0)
_EPSILON = f32(1.1920928955078125e-7)
_UNSUPPORTED_FEATURES = (
    "seaRamp",
    "seaDetailMap",
    "seaSoftEdge",
    "seaReduction",
    "seaExtUvScroll",
    "tsEnableUVScale",
)


class StageMaterialError(ValueError):
    """Stage 材质参数或纹理角色超出默认模型 shader 合同。"""


def _fail(message: str) -> NoReturn:
    raise StageMaterialError(f"Stage material: {message}")


def _field(value: object, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _as_float_word(word: int) -> float:
    return struct.unpack("<f", struct.pack("<I", int(word) & 0xFFFFFFFF))[0]


def _word(value: object) -> int:
    raw = _field(value, "u32")
    if type(raw) is not int:
        _fail("missing word")
    return int(raw)


def _scalar(value: object) -> float:
    if value is None:
        _fail("missing scalar")
    kind = _word(_field(value, "_variantType"))
    if kind == 0:
        return _as_float_word(_word(_field(value, "_valueF32")))
    if kind == 1:
        raw = _word(_field(value, "_valueS32"))
        return raw - 0x1_0000_0000 if raw & 0x8000_0000 else raw
    return _fail("scalar variant")


def _color(value: object) -> list[float]:
    if value is None or _word(_field(value, "_variantType")) != 2:
        _fail("colour variant")
    words = _field(_field(value, "_valueColor"), "words")
    if not isinstance(words, Sequence) or len(words) != 4:
        _fail("colour variant")
    return [_as_float_word(int(word)) for word in words]


def _shader_uv(index: int) -> int:
    return 1 if index == 1 else 0


@dataclass(frozen=True, slots=True)
class StageMaterialLayer:
    slot: int
    uv: int
    offset_scale: tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class StageMaterialEnvironment:
    slot: int
    map_type: int
    kind: str


@dataclass(frozen=True, slots=True)
class StageSpecularMap:
    slot: int
    uv: int
    offset_scale: tuple[float, float, float, float]
    map_type: int


@dataclass(frozen=True, slots=True)
class StageNormalMap:
    slot: int
    uv: int
    offset_scale: tuple[float, float, float, float]
    compressed: bool


@dataclass(frozen=True, slots=True)
class StageIncandescenceMap:
    slot: int
    uv: int
    offset_scale: tuple[float, float, float, float]
    map_type: int


@dataclass(frozen=True, slots=True)
class StageBlendMap:
    slot: int
    uv: int


@dataclass(frozen=True, slots=True)
class StageMaterial:
    lighting: str
    light_model: int
    has_normals: bool
    has_texcoords: bool
    blend_maps: tuple[StageBlendMap, ...] | None
    uv_offset_mask: int
    diffuse_base: tuple[float, float, float, float]
    specular_base: tuple[float, float, float, float]
    incandescence_base: tuple[float, float, float]
    layers: tuple[StageMaterialLayer, ...]
    environment: StageMaterialEnvironment | None
    reflection_override: bool
    shadow_caster: bool
    shadow_receiver: bool
    specular_map: StageSpecularMap | None
    normal_map: StageNormalMap | None
    incandescence_map: StageIncandescenceMap | None
    layer_blend: tuple[int, int, int]
    base_map_type: int
    pixel_alpha_test: bool
    pixel_alpha_ref: float
    rim_rate: float
    fog_rate: float
    edge_alpha: tuple[float, float, float] | None
    fresnel: tuple[float, float, float] | None
    vertex_shake: bool


@dataclass(slots=True)
class StageUvTransforms:
    layers: list[list[float]] = field(default_factory=lambda: [[0.0] * 4, [0.0] * 4])
    specular: list[float] = field(default_factory=lambda: [0.0] * 4)
    normal: list[float] = field(default_factory=lambda: [0.0] * 4)
    incandescence: list[float] = field(default_factory=lambda: [0.0] * 4)
    blend: Any | None = None


def _transform_tuple(value: object) -> tuple[float, float, float, float]:
    if value is None:
        return IDENTITY_TRANSFORM
    if not isinstance(value, Sequence) or len(value) != 4:
        _fail("non-finite UV value")
    result = tuple(float(item) for item in value)
    if not all(math.isfinite(item) for item in result):
        _fail("non-finite UV value")
    return result  # type: ignore[return-value]


def stage_material(shape: Any) -> StageMaterial:
    """解析一个 Stage shape 的默认 shader 材质输入。"""
    raw_parameters = _field(shape, "parameters", ())
    parameters: dict[str, object] = {}
    ordered: list[tuple[str, object]] = []
    for parameter in raw_parameters:
        name = _field(parameter, "name")
        if not isinstance(name, str) or name in parameters:
            _fail("repeated parameter")
        value = _field(parameter, "value")
        parameters[name] = value
        ordered.append((name, value))

    state = _field(shape, "state", {})
    lighting = _field(state, "_lighting")
    if lighting not in {"constant", "lambert", "phong"}:
        _fail(f"lighting {lighting}")
    if _field(state, "_shaderName") != "":
        _fail("custom shader")

    def integer(name: str, absent: int = 0) -> int:
        value = _scalar(parameters[name]) if name in parameters else absent
        if (
            isinstance(value, bool)
            or not math.isfinite(value)
            or math.trunc(value) != value
        ):
            _fail(f"{name} is not an integer")
        return int(value)

    for name in _UNSUPPORTED_FEATURES:
        if integer(name) != 0:
            _fail(f"feature {name}")
    shader_type = integer("seaShaderType") & 15
    if shader_type not in {0, 5, 6, 9} and shader_type < 11:
        _fail("feature seaShaderType")
    blend_shader = shader_type == 5
    if integer("tsUserShader") not in {0, 1}:
        _fail("feature tsUserShader")
    vertex_shake_value = integer("seaVertexShake")
    if vertex_shake_value not in {0, 1}:
        _fail("feature seaVertexShake")
    vertex_shake = vertex_shake_value == 1
    for name in ("diffuseBase", "specularBase", "incandescenceBase"):
        if name in parameters:
            _fail(f"explicit {name}")

    diffuse = [1.0, 1.0, 1.0, 1.0]
    specular = [1.0, 1.0, 1.0, 20.0]
    incandescence = [0.0, 0.0, 0.0]
    fresnel_values = [1.0, 0.0, 4.0, 0.0]
    for name, value in ordered:
        if name in {"diffuse", "specular"}:
            target = diffuse if name == "diffuse" else specular
            colour = _color(value)
            for index in range(3):
                target[index] = f32(f32(target[index]) * f32(colour[index]))
        elif name in {"tsDiffuseScale", "tsSpecularScale"}:
            target = diffuse if name == "tsDiffuseScale" else specular
            factor = f32(_scalar(value))
            for index in range(3):
                target[index] = f32(f32(target[index]) * factor)
        elif name == "shininess":
            specular[3] = f32(_scalar(value))
        elif name == "emissive":
            colour = _color(value)
            for index in range(3):
                incandescence[index] = f32(colour[index])
        elif name == "tsIncandescenceScale":
            factor = f32(_scalar(value))
            for index in range(3):
                incandescence[index] = f32(f32(incandescence[index]) * factor)
    for index, name in enumerate(("tsFresnelScale", "tsFresnelBias", "tsFresnelPower")):
        if name not in parameters:
            continue
        value = integer(name) if index == 2 else f32(_scalar(parameters[name]))
        fresnel_values[index] = 4.0 if index == 2 and value <= 0 else value
    if "fresnel" in parameters:
        fresnel_values = _color(parameters["fresnel"])
    if lighting == "constant":
        diffuse = [1.0, 1.0, 1.0, 1.0]

    uv_mask = integer("tsEnableUVOffset")
    if not 0 <= uv_mask <= 63:
        _fail("UV offset mask")

    def uv_transform(name: str) -> tuple[float, float, float, float]:
        if name not in parameters:
            return IDENTITY_TRANSFORM
        return _transform_tuple(_color(parameters[name]))

    layout = _field(shape, "layout", ())

    def has_coordinates(uv: int) -> bool:
        return any(
            _field(element, "semantic") == 5
            and _field(element, "index") == uv
            and _field(element, "type") == 1
            for element in layout
        )

    environment: StageMaterialEnvironment | None = None
    specular_map: StageSpecularMap | None = None
    normal_map: StageNormalMap | None = None
    incandescence_map: StageIncandescenceMap | None = None
    layers: list[StageMaterialLayer] = []
    blend_maps: list[StageBlendMap | None] = []
    has_normals = any(_field(element, "semantic") == 3 for element in layout)
    has_tangent = any(
        _field(element, "semantic") == TANGENT
        and _field(element, "index") == 0
        and _field(element, "type") == UBYTE4
        for element in layout
    )
    textures = _field(shape, "textures", ())
    for slot, binding in enumerate(textures):
        if _field(binding, "ordinal") != slot:
            _fail("texture slot order")
        texture = _field(binding, "texture", {})
        role = _field(texture, "_textureType")
        flag = _word(_field(texture, "_flag"))
        uv = _shader_uv(_word(_field(texture, "_uvSetIndex")) & 15)
        if (
            blend_shader
            and isinstance(role, str)
            and re.fullmatch(r"ex[0-6]", role) is not None
            and flag == 0
        ):
            index = int(role[2:])
            while len(blend_maps) <= index:
                blend_maps.append(None)
            if blend_maps[index] is not None or not has_coordinates(uv):
                _fail("Blend texture form")
            blend_maps[index] = StageBlendMap(slot, uv)
            continue
        if role == "specular" and flag == 0:
            map_type = integer("seaSpecularMapType")
            if (
                specular_map is not None
                or not 0 <= map_type <= 3
                or not has_coordinates(uv)
            ):
                _fail("specular map form")
            specular_map = StageSpecularMap(
                slot,
                uv,
                uv_transform("tsUVScrollSpecular"),
                map_type,
            )
            continue
        if role == "environment" and flag in {0, 8}:
            if environment is not None:
                _fail("second environment map")
            map_type = integer("seaEnvironmentMapType")
            if not 0 <= map_type <= 2:
                _fail("environment map type")
            environment = StageMaterialEnvironment(
                slot,
                map_type,
                "sphere" if flag == 8 else "cube",
            )
            continue
        if role == "normal" and flag in {0, 0x10}:
            if (
                normal_map is not None
                or not has_normals
                or not has_tangent
                or not has_coordinates(uv)
            ):
                _fail("normal map form")
            normal_map = StageNormalMap(
                slot,
                uv,
                uv_transform("tsUVScrollNormal"),
                flag == 0x10,
            )
            continue
        if role == "incandescence" and flag == 0:
            map_type = integer("seaIncandescenceMapType")
            if (
                incandescence_map is not None
                or not 0 <= map_type <= 2
                or not has_coordinates(uv)
            ):
                _fail("incandescence map form")
            incandescence_map = StageIncandescenceMap(
                slot,
                uv,
                uv_transform("tsUVScrollIncandescence"),
                map_type,
            )
            continue
        if role != "base" or flag != 0:
            _fail(f"texture role {role}/{flag}")
        if len(layers) >= 2:
            _fail("third base layer")
        if not has_coordinates(uv):
            _fail("base layer coordinates")
        layers.append(
            StageMaterialLayer(
                slot,
                uv,
                uv_transform(f"tsUVScrollUV{len(layers)}"),
            )
        )

    if blend_shader:
        roles = [
            _field(_field(binding, "texture", {}), "_textureType")
            for binding in textures
        ]
        if (
            len(textures) != 8
            or roles[0] != "normal"
            or roles[1:] != [f"ex{index}" for index in range(7)]
            or uv_mask != 0
            or normal_map is None
            or layers
            or environment is not None
            or specular_map is not None
            or incandescence_map is not None
            or len(blend_maps) != 7
            or any(item is None for item in blend_maps)
        ):
            _fail("Blend texture form")

    layer_blend = (
        integer("tsLayerBlendFactorSrc", 2),
        integer("tsLayerBlendFactorDst", 3),
        integer("tsLayerBlendFunction"),
    )
    if len(layers) == 2 and (
        layer_blend[0] < 0
        or layer_blend[0] > 5
        or layer_blend[1] < 0
        or layer_blend[1] > 5
        or layer_blend[2] < 0
        or layer_blend[2] > 2
    ):
        _fail("layer equation")
    base_map_type = integer("seaBaseMapType")
    if not 0 <= base_map_type <= 2:
        _fail("base map type")
    fill = _word(_field(state, "_fillType"))
    if fill > 2:
        _fail(f"fill {fill}")
    edge_alpha: tuple[float, float, float] | None = None
    if integer("seaEdgeAlpha") & 1:
        values: list[float] = []
        for name in ("seaEdgeAlphaScale", "seaEdgeAlphaBias", "seaEdgeAlphaPower"):
            if name not in parameters:
                _fail(f"missing {name}")
            values.append(f32(_scalar(parameters[name])))
        edge_alpha = (values[0], values[1], values[2])
    alpha_ref = _word(_field(state, "_alphaRef")) & 255
    fog_rate = (
        f32(_scalar(parameters["tsScatteringScale"]))
        if "tsScatteringScale" in parameters
        else 0.0
    )
    values_for_finite = [
        *diffuse,
        *specular,
        *incandescence,
        *(component for layer in layers for component in layer.offset_scale),
        *(edge_alpha or ()),
        *fresnel_values,
        fog_rate,
    ]
    if not all(math.isfinite(value) for value in values_for_finite):
        _fail("non-finite value")
    fresnel = (
        (f32(fresnel_values[0]), f32(fresnel_values[1]), f32(fresnel_values[2]))
        if integer("seaUseFresnel") != 0 and fresnel_values[0] > _EPSILON
        else None
    )
    return StageMaterial(
        lighting=str(lighting),
        light_model=1 if shader_type == 6 else 2 if shader_type == 9 else 0,
        has_normals=has_normals,
        has_texcoords=has_coordinates(0) or has_coordinates(1),
        blend_maps=(
            tuple(item for item in blend_maps if item is not None)
            if blend_shader
            else None
        ),
        uv_offset_mask=uv_mask,
        diffuse_base=(diffuse[0], diffuse[1], diffuse[2], diffuse[3]),
        specular_base=(specular[0], specular[1], specular[2], specular[3]),
        incandescence_base=(
            incandescence[0],
            incandescence[1],
            incandescence[2],
        ),
        layers=tuple(layers),
        environment=environment,
        reflection_override=(integer("seaNoOverrideEnvironmentMap") & 1) == 0,
        shadow_caster=(integer("tsShadowCaster") & 1) != 0,
        shadow_receiver=(integer("tsShadowReceiver") & 1) != 0,
        specular_map=specular_map,
        normal_map=normal_map,
        incandescence_map=incandescence_map,
        layer_blend=layer_blend,
        base_map_type=base_map_type,
        pixel_alpha_test=fill != 0,
        pixel_alpha_ref=max(
            f32(f32(alpha_ref) * f32(1.0 / 255.0)),
            f32(0.0001),
        ),
        rim_rate=(
            f32(_scalar(parameters["seaRimLightRate"]))
            if "seaRimLightRate" in parameters
            else 0.0
        ),
        fog_rate=fog_rate,
        edge_alpha=edge_alpha,
        fresnel=fresnel,
        vertex_shake=vertex_shake,
    )


def _write_uv_slot(
    offsets: Sequence[float] | np.ndarray | None,
    animation: Any,
    draw_mask: int,
    slot: int,
    fallback: Sequence[float],
    target: Any,
    at: int = 0,
) -> None:
    state = _field(animation, "state")
    draw = _field(animation, "draw", 0)
    enabled = bool(
        offsets is not None
        or (state is not None and bool(_field(state, "offsets_published", False)))
        or draw_mask & (1 << slot)
    )
    value = state.parameter(int(draw), slot) if enabled and state is not None else None
    source = (
        (0.0, 0.0, 1.0, 1.0)
        if not enabled
        else (value if value is not None else fallback)
    )
    if enabled and value is None and offsets is not None:
        target[at] = offsets[slot * 2]
        target[at + 1] = offsets[slot * 2 + 1]
        target[at + 2] = 1.0
        target[at + 3] = 1.0
        return
    target[at : at + 4] = source


def stage_uv_transforms(
    material: StageMaterial,
    offsets: Sequence[float] | np.ndarray | None,
    animation: Any | None = None,
    draw_mask: int | None = None,
    out: StageUvTransforms | None = None,
) -> StageUvTransforms:
    """解析 shape 自身、节点 slot offset 与动画 cell 的叠加优先级。"""
    mask = material.uv_offset_mask if draw_mask is None else int(draw_mask)
    result = StageUvTransforms() if out is None else out
    blend_maps = material.blend_maps
    blend: np.ndarray | None
    if blend_maps:
        needed = len(blend_maps) * 4
        existing = result.blend
        if existing is not None and len(existing) == needed:
            blend = existing
        else:
            blend = np.zeros(needed, dtype=np.float32)
        for index in range(len(blend_maps)):
            _write_uv_slot(
                offsets,
                animation,
                mask,
                6 + index,
                IDENTITY_TRANSFORM,
                blend,
                index * 4,
            )
    else:
        blend = None
    _write_uv_slot(
        offsets,
        animation,
        mask,
        0,
        material.layers[0].offset_scale if material.layers else IDENTITY_TRANSFORM,
        result.layers[0],
    )
    _write_uv_slot(
        offsets,
        animation,
        mask,
        1,
        (
            material.layers[1].offset_scale
            if len(material.layers) > 1
            else IDENTITY_TRANSFORM
        ),
        result.layers[1],
    )
    _write_uv_slot(
        offsets,
        animation,
        mask,
        SPECULAR_SLOT,
        (
            material.specular_map.offset_scale
            if material.specular_map is not None
            else IDENTITY_TRANSFORM
        ),
        result.specular,
    )
    _write_uv_slot(
        offsets,
        animation,
        mask,
        NORMAL_SLOT,
        (
            material.normal_map.offset_scale
            if material.normal_map is not None
            else IDENTITY_TRANSFORM
        ),
        result.normal,
    )
    _write_uv_slot(
        offsets,
        animation,
        mask,
        INCANDESCENCE_SLOT,
        (
            material.incandescence_map.offset_scale
            if material.incandescence_map is not None
            else IDENTITY_TRANSFORM
        ),
        result.incandescence,
    )
    result.blend = blend
    return result


__all__ = [
    "IDENTITY_TRANSFORM",
    "INCANDESCENCE_SLOT",
    "NORMAL_SLOT",
    "SPECULAR_SLOT",
    "StageBlendMap",
    "StageIncandescenceMap",
    "StageMaterial",
    "StageMaterialEnvironment",
    "StageMaterialError",
    "StageMaterialLayer",
    "StageNormalMap",
    "StageSpecularMap",
    "StageUvTransforms",
    "stage_material",
    "stage_uv_transforms",
]
