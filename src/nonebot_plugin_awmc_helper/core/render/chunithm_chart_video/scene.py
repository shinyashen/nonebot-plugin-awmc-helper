"""中二 main pack 中的 mesh、note model 与 field 元数据。"""

from __future__ import annotations

from typing import Any
from dataclasses import dataclass
from collections.abc import Mapping

import numpy as np

from .pack import Pack, PackFormatError


@dataclass(frozen=True, slots=True)
class MeshAttribute:
    """一个顶点属性在交错顶点缓冲中的位置。"""

    name: str
    size: int
    offset: int


@dataclass(frozen=True, slots=True)
class Mesh:
    """Pack 内的一段顶点/索引缓冲。"""

    name: str
    vertex_count: int
    index_count: int
    index_type: str
    attributes: Mapping[str, MeshAttribute]
    stride: int | None
    layout: str | None
    vertex_data: bytes
    index_data: bytes

    def attribute(self, name: str) -> np.ndarray:
        """读取 float32 属性，形状为 ``(vertex_count, size)``。"""
        attribute = self.attributes.get(name)
        if attribute is None:
            raise PackFormatError(f"mesh {self.name} 没有属性 {name}")
        if self.layout is not None and name == "aColor" and "color" in self.layout:
            if self.stride is None:
                raise PackFormatError(f"压缩颜色 mesh {self.name} 缺少 stride")
            color = np.ndarray(
                shape=(self.vertex_count, 4),
                dtype="u1",
                buffer=self.vertex_data,
                offset=attribute.offset,
                strides=(self.stride, 1),
            )
            return color.astype("f4") / np.float32(255.0)
        if self.stride is None:
            values = np.frombuffer(
                self.vertex_data,
                dtype="<f4",
                count=self.vertex_count * attribute.size,
                offset=attribute.offset,
            )
            return values.reshape(self.vertex_count, attribute.size)
        return np.ndarray(
            shape=(self.vertex_count, attribute.size),
            dtype="<f4",
            buffer=self.vertex_data,
            offset=attribute.offset,
            strides=(self.stride, 4),
        )

    def indices(self) -> np.ndarray:
        """读取索引数组。"""
        dtype = {"u16": "<u2", "u32": "<u4"}.get(self.index_type)
        if dtype is None:
            raise PackFormatError(f"不支持的 indexType: {self.index_type}")
        return np.frombuffer(
            self.index_data,
            dtype=dtype,
            count=self.index_count,
        )


@dataclass(frozen=True, slots=True)
class NoteModel:
    """``note/model/N`` 的模型引用与材质元数据。"""

    index: int
    model_url: str | None
    meshes: tuple[str, ...]
    materials: tuple[Mapping[str, Any], ...]
    program: str | None
    layer: int
    pass_index: int
    initial_key: int


@dataclass(frozen=True, slots=True)
class FieldScene:
    """无 Stage 版本需要的 Field 表与 mesh。"""

    track_meta: Mapping[str, Any]
    track_mesh: Mesh
    barline_meta: Mapping[str, Any]
    barline_mesh: Mesh
    wall_meta: Mapping[str, Any]
    wall_template: bytes
    mask_meta: Mapping[str, Any]
    mask_mesh: Mesh


def _mesh_attributes(meta: Mapping[str, Any]) -> dict[str, MeshAttribute]:
    raw = meta.get("attributes")
    if not isinstance(raw, list):
        # 音符 mesh 只记录压缩后的 layout 名称；按分量顺序还原交错顶点布局。
        layout = meta.get("layout")
        stride = meta.get("stride")
        if not isinstance(layout, str) or type(stride) is not int or stride <= 0:
            raise PackFormatError("mesh 缺少 attributes")
        sizes = {
            "pos": (("aPosition", 3, 12),),
            "uv0": (("aUv0", 2, 8),),
            "uv1": (("aUv1", 2, 8),),
            # 压缩 note mesh 的颜色是 normalized RGBA8，而不是四个 float32。
            "color": (("aColor", 4, 4),),
            "normal": (("aNormal", 3, 12),),
            "tangent": (("aTangent", 4, 16),),
        }
        inferred: list[dict[str, object]] = []
        offset = 0
        for component in layout.split("_"):
            names = sizes.get(component)
            if names is None:
                raise PackFormatError(f"mesh 含未知 layout 分量: {component}")
            for name, size, byte_size in names:
                inferred.append({"name": name, "size": size, "offset": offset})
                offset += byte_size
        if offset != stride:
            raise PackFormatError(
                f"mesh layout 大小不匹配: {layout} {offset} != {stride}"
            )
        raw = inferred
    result: dict[str, MeshAttribute] = {}
    for item in raw:
        if not isinstance(item, dict):
            raise PackFormatError("mesh attribute 必须是对象")
        name = item.get("name")
        size = item.get("size")
        offset = item.get("offset")
        if (
            not isinstance(name, str)
            or type(size) is not int
            or type(offset) is not int
        ):
            raise PackFormatError("mesh attribute 字段不合法")
        if size < 1 or size > 4 or offset < 0:
            raise PackFormatError(f"mesh attribute 范围不合法: {name}")
        result[name] = MeshAttribute(name=name, size=size, offset=offset)
    return result


def read_mesh(pack: Pack, name: str) -> Mesh:
    """读取并校验 pack 内的 mesh。"""
    entry = pack.entries.get(name)
    if entry is None or entry.kind != "mesh":
        raise PackFormatError(f"mesh 不存在: {name}")
    meta = entry.meta
    vertex_count = meta.get("vertexCount")
    index_count = meta.get("indexCount")
    index_type = meta.get("indexType")
    if type(vertex_count) is not int or type(index_count) is not int:
        raise PackFormatError(f"mesh 计数不合法: {name}")
    if not isinstance(index_type, str):
        raise PackFormatError(f"mesh indexType 不合法: {name}")
    attributes = _mesh_attributes(meta)
    data = pack.read(name)
    index_offset = meta.get("indexOffset")
    raw_stride = meta.get("stride")
    stride = raw_stride if type(raw_stride) is int else None
    if index_offset is None:
        index_offset = (
            stride * vertex_count
            if stride is not None
            else max(
                attribute.offset + attribute.size * vertex_count * 4
                for attribute in attributes.values()
            )
        )
    if type(index_offset) is not int:
        raise PackFormatError(f"mesh indexOffset 不合法: {name}")
    index_size = 2 if index_type == "u16" else 4 if index_type == "u32" else 0
    if not index_size:
        raise PackFormatError(f"不支持的 indexType: {index_type}")
    index_end = index_offset + index_count * index_size
    if index_offset < 0 or index_end > len(data):
        raise PackFormatError(f"mesh 索引越界: {name}")
    layout_value = meta.get("layout")
    layout = layout_value if isinstance(layout_value, str) else None
    return Mesh(
        name=name,
        vertex_count=vertex_count,
        index_count=index_count,
        index_type=index_type,
        attributes=attributes,
        stride=stride,
        layout=layout,
        vertex_data=data[:index_offset],
        index_data=data[index_offset:index_end],
    )


def note_model(pack: Pack, index: int) -> NoteModel:
    """读取 ``note/model/<index>``。"""
    entry = pack.entries.get(f"note/model/{index}")
    if entry is None or entry.kind != "table":
        raise PackFormatError(f"note model 不存在: {index}")
    meta = entry.meta
    raw_meshes = meta.get("meshes")
    raw_materials = meta.get("materials")
    if not isinstance(raw_meshes, list) or not isinstance(raw_materials, list):
        raise PackFormatError(f"note model {index} 元数据不完整")
    model_url = meta.get("modelUrl")
    program = meta.get("program")
    return NoteModel(
        index=index,
        model_url=model_url if isinstance(model_url, str) else None,
        meshes=tuple(str(item) for item in raw_meshes),
        materials=tuple(item for item in raw_materials if isinstance(item, dict)),
        program=program if isinstance(program, str) else None,
        layer=_integer(meta.get("layer"), 0),
        pass_index=_integer(meta.get("pass"), 0),
        initial_key=_integer(meta.get("initialKey"), 0),
    )


def _integer(value: object, default: int) -> int:
    return value if type(value) is int else default


def read_field_scene(pack: Pack) -> FieldScene:
    """读取关闭 Stage 时仍使用的 Field 资源。"""

    def meta(name: str) -> Mapping[str, Any]:
        entry = pack.entries.get(name)
        if entry is None or entry.kind != "table":
            raise PackFormatError(f"field 表不存在: {name}")
        return entry.meta

    template = pack.entries.get("field/wall/template")
    if template is None or template.kind != "table":
        raise PackFormatError("field wall template 不存在")
    template_data = pack.read("field/wall/template")
    if len(template_data) != 288:
        raise PackFormatError(f"field wall template 长度异常: {len(template_data)}")
    return FieldScene(
        track_meta=meta("field/track/meta"),
        track_mesh=read_mesh(pack, "field/mesh/track-surface"),
        barline_meta=meta("field/barline"),
        barline_mesh=read_mesh(pack, "field/mesh/divider-5"),
        wall_meta=meta("field/wall/meta"),
        wall_template=template_data,
        mask_meta=meta("field/mask/meta"),
        mask_mesh=read_mesh(pack, "field/mesh/field-mask"),
    )


__all__ = [
    "FieldScene",
    "Mesh",
    "MeshAttribute",
    "NoteModel",
    "note_model",
    "read_field_scene",
    "read_mesh",
]
