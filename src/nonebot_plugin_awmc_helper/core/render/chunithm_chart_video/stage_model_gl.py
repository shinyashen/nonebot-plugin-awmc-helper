"""Stage 默认模型 shader 的真实 ModernGL VAO、蒙皮与实例执行层。"""

from __future__ import annotations

from typing import Any
from dataclasses import dataclass
from collections.abc import Sequence

import numpy as np

from .stage_model_shader import (
    STAGE_MAX_BONES,
    STAGE_ATTRIBUTES,
    STAGE_MODEL_VERTEX,
    STAGE_MODEL_FRAGMENT,
    STAGE_MODEL_UNIFORMS,
)

_FLOAT3 = 2
_FLOAT2 = 1
_UBYTE4 = 8
_POSITION = 0
_BLEND_WEIGHTS = 1
_SECOND_BLEND_WEIGHTS = 2
_NORMAL = 3
_TEXCOORD = 5
_TANGENT = 6
_COLOR = 10
_POSITION_SLOT = 0


@dataclass(frozen=True, slots=True)
class StageModelAttribute:
    location: int
    cls: str
    fmt: str
    offset: int
    size: int


@dataclass(slots=True)
class StageModelShapeBinding:
    """一个 Stage shape 的 VAO 与实例缓冲；不拥有 program。"""

    shape: Any
    vertex_array: Any
    vertex_buffer: Any
    index_buffer: Any
    instance_buffer: Any
    index_count: int
    index_size: int
    has_colors: bool
    has_color1: bool
    has_skin: bool
    has_weight1: bool
    texture_slot_count: int
    instance_capacity: int = 0

    def draw(
        self,
        context: Any,
        *,
        instances: np.ndarray | None = None,
    ) -> None:
        if instances is not None:
            count = len(instances)
            if count <= 0:
                return
            self.instance_buffer.write(
                np.ascontiguousarray(instances, dtype="f4").tobytes()
            )
            self.vertex_array.render(
                context.TRIANGLE_STRIP,
                vertices=self.index_count,
                instances=count,
            )
            return
        self.vertex_array.render(
            context.TRIANGLE_STRIP,
            vertices=self.index_count,
        )

    def release(self) -> None:
        for value in (
            self.vertex_array,
            self.instance_buffer,
            self.index_buffer,
            self.vertex_buffer,
        ):
            release = getattr(value, "release", None)
            if callable(release):
                release()


def _element(shape: Any, semantic: int, index: int = 0) -> Any | None:
    for value in shape.layout:
        if value.semantic == semantic and value.index == index:
            return value
    return None


def _attribute(
    element: Any,
    location: int,
    *,
    expected_type: int,
    components: int,
    normalized: bool,
) -> StageModelAttribute:
    if element.type != expected_type:
        raise ValueError(
            f"Stage shape {shape_name(element)} semantic {element.semantic} "
            f"index {element.index} 类型不匹配"
        )
    if normalized:
        fmt = f"{components}f1"
    else:
        fmt = f"{components}f"
    return StageModelAttribute(
        location=location,
        cls="f",
        fmt=fmt,
        offset=element.offset,
        size=components,
    )


def shape_name(value: Any) -> str:
    shape = getattr(value, "shape", None)
    if shape is not None:
        return f"{getattr(shape, 'name', '?')}@{getattr(shape, 'ref', '?')}"
    name = getattr(value, "name", "?")
    ref = getattr(value, "ref", "?")
    return f"{name}@{ref}"


def stage_shape_attributes(
    shape: Any,
    material: Any,
) -> tuple[StageModelAttribute, ...]:
    """把 shape layout 映射为 Stage model shader 的固定 attribute locations。"""
    position = _element(shape, _POSITION)
    if position is None:
        raise ValueError(f"Stage shape {shape_name(shape)}: position layout 缺失")
    result = [
        _attribute(
            position,
            STAGE_ATTRIBUTES["position"],
            expected_type=_FLOAT3,
            components=3,
            normalized=False,
        )
    ]
    for index, name in ((0, "uv0"), (1, "uv1")):
        uv = _element(shape, _TEXCOORD, index)
        if uv is not None:
            result.append(
                _attribute(
                    uv,
                    STAGE_ATTRIBUTES[name],
                    expected_type=_FLOAT2,
                    components=2,
                    normalized=False,
                )
            )
    color = _element(shape, _COLOR, 0)
    if color is not None:
        result.append(
            _attribute(
                color,
                STAGE_ATTRIBUTES["color"],
                expected_type=_UBYTE4,
                components=4,
                normalized=True,
            )
        )
    color1 = _element(shape, _COLOR, 1)
    if color1 is not None:
        result.append(
            _attribute(
                color1,
                STAGE_ATTRIBUTES["color1"],
                expected_type=_UBYTE4,
                components=4,
                normalized=True,
            )
        )
    normal = _element(shape, _NORMAL, 0)
    if material.has_normals and normal is None:
        raise ValueError(f"Stage shape {shape_name(shape)}: normal layout 缺失")
    if normal is not None:
        result.append(
            _attribute(
                normal,
                STAGE_ATTRIBUTES["normal"],
                expected_type=_UBYTE4,
                components=3,
                normalized=True,
            )
        )
    tangent = _element(shape, _TANGENT, 0)
    if material.normal_map is not None and tangent is not None:
        result.append(
            _attribute(
                tangent,
                STAGE_ATTRIBUTES["tangent"],
                expected_type=_UBYTE4,
                components=4,
                normalized=True,
            )
        )
    weight0 = _element(shape, _BLEND_WEIGHTS, 0)
    weight1 = _element(shape, _SECOND_BLEND_WEIGHTS, 0)
    if weight0 is not None:
        result.append(
            _attribute(
                weight0,
                STAGE_ATTRIBUTES["weight0"],
                expected_type=_UBYTE4,
                components=4,
                normalized=True,
            )
        )
    if weight1 is not None:
        result.append(
            _attribute(
                weight1,
                STAGE_ATTRIBUTES["weight1"],
                expected_type=_UBYTE4,
                components=4,
                normalized=True,
            )
        )
    return tuple(result)


class StageModelGl:
    """共享 Stage model program 与 shape VAO 的真实 GL 资源层。"""

    def __init__(self, context: Any) -> None:
        self.context = context
        self.program = context.program(
            vertex_shader=STAGE_MODEL_VERTEX,
            fragment_shader=STAGE_MODEL_FRAGMENT,
        )
        self._uniforms: dict[str, Any | None] = {}
        for name in STAGE_MODEL_UNIFORMS:
            self._uniforms[name] = self.program.get(name, None)
        for unit, name in enumerate(("image0", "image1", "environmentImage")):
            self._set_integer(name, unit)
        self._set_integer("environmentCube", 6)
        self._set_integer("reflectionImage", 7)
        self._set_integer("instanceMotionTexture", 8)
        self._set_integer("specularImage", 3)
        self._set_integer("normalImage", 4)
        self._set_integer("incandescenceImage", 5)
        for unit, name in zip(
            (0, 1, 2, 3, 5, 9, 10),
            (
                "blendImage0",
                "blendImage1",
                "blendImage2",
                "blendImage3",
                "blendImage4",
                "blendImage5",
                "blendImage6",
            ),
        ):
            self._set_integer(name, unit)
        for index, unit in enumerate((11, 12, 14)):
            self._set_integer(f"shadowImage{index}", unit)
        self._set_integer("rimMaskImage", 13)
        self._set_integer("shadowMomentImage", 15)
        self._bindings: dict[Any, tuple[Any, StageModelShapeBinding]] = {}
        self._closed = False

    def _set_integer(self, name: str, value: int) -> None:
        uniform = self._uniforms.get(name)
        if uniform is None:
            uniform = self.program.get(name, None)
            self._uniforms[name] = uniform
        if uniform is not None:
            uniform.value = int(value)

    def uniform(self, name: str) -> Any | None:
        value = self._uniforms.get(name)
        if value is None and name not in self._uniforms:
            value = self.program.get(name, None)
            self._uniforms[name] = value
        return value

    def write_skin_rows(self, palette: Sequence[float] | np.ndarray) -> None:
        values = np.asarray(palette, dtype="f4").reshape(-1)
        if len(values) != STAGE_MAX_BONES * 12:
            raise ValueError("Stage skin palette 必须是 64 个 affine 关节")
        uniform = self.uniform("skinRows")
        if uniform is None:
            raise RuntimeError("Stage model shader 缺少 skinRows uniform")
        uniform.write(values.tobytes())

    def bind_shape(
        self,
        shape: Any,
        material: Any,
        *,
        vertices: bytes | None = None,
        cache_key: Any | None = None,
    ) -> StageModelShapeBinding:
        if self._closed:
            raise RuntimeError("Stage model GL 资源已释放")
        key = id(shape) if cache_key is None else cache_key
        existing = self._bindings.get(key)
        if existing is not None and (
            existing[0] is shape if cache_key is None else True
        ):
            return existing[1]
        attributes = stage_shape_attributes(shape, material)
        stride = int(shape.stride)
        if stride <= 0:
            raise ValueError(f"Stage shape {shape_name(shape)}: stride 非正")
        vertex_buffer = self.context.buffer(
            bytes(shape.vertices) if vertices is None else bytes(vertices)
        )
        indices = np.ascontiguousarray(shape.indices)
        if indices.dtype not in (np.dtype("u2"), np.dtype("u4")):
            if len(indices) and (int(indices.min()) < 0 or int(indices.max()) > 0xFFFF):
                indices = indices.astype("u4")
            else:
                indices = indices.astype("u2")
        index_buffer = self.context.buffer(indices.tobytes())
        index_size = int(indices.dtype.itemsize)
        vao = self.context.vertex_array(
            self.program,
            [],
            index_buffer=index_buffer,
            index_element_size=index_size,
        )
        try:
            for attribute in attributes:
                vao.mglo.bind(
                    attribute.location,
                    attribute.cls,
                    vertex_buffer.mglo,
                    attribute.fmt,
                    attribute.offset,
                    stride,
                    0,
                    False,
                )
            instance_buffer = self.context.buffer(reserve=27 * 4 * 16)
        except BaseException:
            vao.release()
            index_buffer.release()
            vertex_buffer.release()
            raise
        binding = StageModelShapeBinding(
            shape=shape,
            vertex_array=vao,
            vertex_buffer=vertex_buffer,
            index_buffer=index_buffer,
            instance_buffer=instance_buffer,
            index_count=len(indices),
            index_size=index_size,
            has_colors=_element(shape, _COLOR, 0) is not None,
            has_color1=_element(shape, _COLOR, 1) is not None,
            has_skin=_element(shape, _BLEND_WEIGHTS, 0) is not None,
            has_weight1=_element(shape, _SECOND_BLEND_WEIGHTS, 0) is not None,
            texture_slot_count=len(shape.textures),
        )
        self._bindings[key] = (shape, binding)
        return binding

    def bind_instance_attributes(self, binding: StageModelShapeBinding) -> None:
        """给实例批次 VAO 增加 location 8..14 的 divisor=1 属性。"""
        if binding.instance_capacity:
            return
        stride = 27 * 4
        for location, fmt, offset in (
            (8, "4f", 0),
            (9, "4f", 16),
            (10, "4f", 32),
            (11, "4f", 48),
            (12, "4f", 64),
            (13, "4f", 80),
            (14, "3f", 96),
        ):
            binding.vertex_array.mglo.bind(
                location,
                "f",
                binding.instance_buffer.mglo,
                fmt,
                offset,
                stride,
                1,
                False,
            )
        binding.instance_capacity = 1

    def make_executor(
        self,
        binding: StageModelShapeBinding,
        *,
        palette: Sequence[float] | np.ndarray | None = None,
        instances: np.ndarray | None = None,
    ):
        """返回 ``StageGpuDraw.executor``；契约与落雪单 draw 提交相同。"""
        instance_values = (
            None if instances is None else np.ascontiguousarray(instances, dtype="f4")
        )
        if instance_values is not None:
            self.bind_instance_attributes(binding)

        def execute(_context: Any) -> None:
            if palette is not None:
                self.write_skin_rows(palette)
            binding.draw(self.context, instances=instance_values)

        return execute

    def release(self) -> None:
        if self._closed:
            return
        self._closed = True
        for _shape, binding in self._bindings.values():
            binding.release()
        self._bindings.clear()
        self.program.release()


__all__ = [
    "StageModelAttribute",
    "StageModelGl",
    "StageModelShapeBinding",
    "stage_shape_attributes",
]
