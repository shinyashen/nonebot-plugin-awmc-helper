"""Stage ``CHUNPACK`` 容器、节点图与模型资源的纯数据读取。

逐函数对应落雪 ``stage/pack.ts``。模型顶点/索引继续引用容器字节，资源只在
按角色和 ordinal 请求时解析并按 pack entry 缓存。
"""

from __future__ import annotations

import json
import struct
from typing import Any
from dataclasses import field, dataclass
from collections.abc import Mapping, Sequence

import numpy as np

from .pack import Pack
from .stage_graph import StageGraph, read_stage_graph

STAGE_ENGINE = "chunithm-stage"
MODEL_MAGIC = b"CHSTMS01"


class StagePackError(ValueError):
    """Stage pack 或模型容器不合法。"""


@dataclass(frozen=True, slots=True)
class StageResource:
    ordinal: int
    name: str
    magic: str
    bytes: int
    entry: str


@dataclass(frozen=True, slots=True)
class StageFileMeta:
    role: str
    name: str
    bytes: int
    graph: str
    resources: tuple[StageResource, ...]


@dataclass(frozen=True, slots=True)
class StageTextureMeta:
    width: int
    height: int
    format: str
    mips: int
    faces: int
    names: tuple[str, ...]
    tiers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StageMeta:
    id: int
    data_name: str
    name: str
    notes_field_line: Mapping[str, Any]
    files: tuple[StageFileMeta, ...]
    textures: Mapping[str, StageTextureMeta]
    node_types: tuple[int, ...]
    motion_types: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class StageVertexElement:
    semantic: int
    type: int
    index: int
    offset: int
    size: int


@dataclass(frozen=True, slots=True)
class StageShapeTexture:
    ordinal: int
    name: str
    texture: Mapping[str, Any]
    image: Mapping[str, Any]
    id: str
    sampler: Mapping[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class StageShapeParameter:
    name: str
    value: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class StageShape:
    ref: int
    name: str
    fields: Mapping[str, Any]
    node_refs: tuple[int, ...]
    vertex_count: int
    stride: int
    layout: tuple[StageVertexElement, ...]
    vertices: bytes
    indices: np.ndarray
    primitive_type: int
    polygon_number: int
    batch: Mapping[str, Any]
    state: Mapping[str, Any]
    render_state: Mapping[str, Any] | None
    parameters: tuple[StageShapeParameter, ...]
    textures: tuple[StageShapeTexture, ...]


@dataclass(frozen=True, slots=True)
class StageModelNode:
    ref: int
    fields: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class StageModel:
    name: str
    nodes: tuple[StageModelNode, ...]
    shapes: tuple[StageShape, ...]


def _mapping(value: object, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise StagePackError(f"{label} 必须是对象")
    return value


def _sequence(value: object, label: str) -> Sequence[Any]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise StagePackError(f"{label} 必须是数组")
    return value


def _resource(raw: Mapping[str, Any]) -> StageResource:
    ordinal = raw.get("ordinal")
    name = raw.get("name")
    magic = raw.get("magic")
    size = raw.get("bytes")
    entry = raw.get("entry")
    if (
        type(ordinal) is not int
        or not isinstance(name, str)
        or not isinstance(magic, str)
        or type(size) is not int
        or not isinstance(entry, str)
    ):
        raise StagePackError("Stage resource 字段不合法")
    return StageResource(ordinal, name, magic, size, entry)


def _file(raw: Mapping[str, Any]) -> StageFileMeta:
    role = raw.get("role")
    name = raw.get("name")
    size = raw.get("bytes")
    graph = raw.get("graph")
    resources_raw = _sequence(raw.get("resources"), "Stage file resources")
    if (
        role not in {"base", "field"}
        or not isinstance(name, str)
        or type(size) is not int
        or not isinstance(graph, str)
    ):
        raise StagePackError("Stage file 字段不合法")
    return StageFileMeta(
        role=role,
        name=name,
        bytes=size,
        graph=graph,
        resources=tuple(
            _resource(_mapping(item, "Stage resource")) for item in resources_raw
        ),
    )


def _texture(raw: Mapping[str, Any]) -> StageTextureMeta:
    width = raw.get("width")
    height = raw.get("height")
    format_name = raw.get("format")
    mips = raw.get("mips")
    faces = raw.get("faces")
    names = _sequence(raw.get("names"), "Stage texture names")
    tiers = _sequence(raw.get("tiers"), "Stage texture tiers")
    if (
        type(width) is not int
        or type(height) is not int
        or not isinstance(format_name, str)
        or type(mips) is not int
        or faces not in {1, 6}
        or any(not isinstance(item, str) for item in names)
        or any(not isinstance(item, str) for item in tiers)
    ):
        raise StagePackError("Stage texture 字段不合法")
    return StageTextureMeta(
        width=width,
        height=height,
        format=format_name,
        mips=mips,
        faces=faces,
        names=tuple(str(item) for item in names),
        tiers=tuple(str(item) for item in tiers),
    )


def _meta(raw: Mapping[str, Any]) -> StageMeta:
    identifier = raw.get("id")
    data_name = raw.get("dataName")
    name = raw.get("name")
    notes = _mapping(raw.get("notesFieldLine"), "Stage notesFieldLine")
    files_raw = _sequence(raw.get("files"), "Stage files")
    textures_raw = _mapping(raw.get("textures"), "Stage textures")
    node_types = _sequence(raw.get("nodeTypes"), "Stage nodeTypes")
    motion_types = _sequence(raw.get("motionTypes"), "Stage motionTypes")
    if (
        type(identifier) is not int
        or not isinstance(data_name, str)
        or not isinstance(name, str)
        or any(type(item) is not int for item in node_types)
        or any(type(item) is not int for item in motion_types)
    ):
        raise StagePackError("Stage meta 字段不合法")
    return StageMeta(
        id=identifier,
        data_name=data_name,
        name=name,
        notes_field_line=notes,
        files=tuple(_file(_mapping(item, "Stage file")) for item in files_raw),
        textures={
            str(key): _texture(_mapping(value, f"Stage texture {key}"))
            for key, value in textures_raw.items()
        },
        node_types=tuple(int(item) for item in node_types),
        motion_types=tuple(int(item) for item in motion_types),
    )


def _layout(raw: object) -> StageVertexElement:
    value = _mapping(raw, "Stage vertex element")
    semantic = value.get("semantic")
    kind = value.get("type")
    index = value.get("index")
    offset = value.get("offset")
    size = value.get("size")
    if any(type(item) is not int for item in (semantic, kind, index, offset, size)):
        raise StagePackError("Stage vertex element 字段不合法")
    assert isinstance(semantic, int)
    assert isinstance(kind, int)
    assert isinstance(index, int)
    assert isinstance(offset, int)
    assert isinstance(size, int)
    return StageVertexElement(
        semantic=int(semantic),
        type=int(kind),
        index=int(index),
        offset=int(offset),
        size=int(size),
    )


def _model_texture(raw: object) -> StageShapeTexture:
    value = _mapping(raw, "Stage shape texture")
    ordinal = value.get("ordinal")
    name = value.get("name")
    identifier = value.get("id")
    if (
        type(ordinal) is not int
        or not isinstance(name, str)
        or not isinstance(identifier, str)
    ):
        raise StagePackError("Stage shape texture 字段不合法")
    sampler = value.get("sampler")
    return StageShapeTexture(
        ordinal=ordinal,
        name=name,
        texture=_mapping(value.get("texture"), "Stage texture fields"),
        image=_mapping(value.get("image"), "Stage texture image"),
        id=identifier,
        sampler=None if sampler is None else _mapping(sampler, "Stage texture sampler"),
    )


def read_stage_model(data: bytes, name: str) -> StageModel:
    """读取一个 Stage 模型容器；顶点和索引共享容器字节。"""
    if len(data) < 12 or data[:8] != MODEL_MAGIC:
        raise StagePackError("Not a stage model container")
    length = struct.unpack_from("<I", data, 8)[0]
    header_end = 12 + length
    if header_end > len(data):
        raise StagePackError("Stage model header is outside its container")
    try:
        header = json.loads(data[12:header_end])
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StagePackError("Stage model header is not JSON") from exc
    if not isinstance(header, dict):
        raise StagePackError("Stage model header must be an object")
    nodes_raw = _sequence(header.get("nodes"), "Stage model nodes")
    shapes_raw = _sequence(header.get("shapes"), "Stage model shapes")
    base = (header_end + 15) & ~15
    nodes = []
    for item in nodes_raw:
        raw = _mapping(item, "Stage model node")
        ref = raw.get("ref")
        fields_raw = _mapping(raw.get("fields"), "Stage model node fields")
        if type(ref) is not int:
            raise StagePackError("Stage model node ref 不合法")
        nodes.append(StageModelNode(ref, fields_raw))
    shapes: list[StageShape] = []
    for item in shapes_raw:
        raw = dict(_mapping(item, "Stage model shape"))
        vertex_offset = raw.pop("vertexOffset", None)
        vertex_bytes = raw.pop("vertexBytes", None)
        index_offset = raw.pop("indexOffset", None)
        index_count = raw.pop("indexCount", None)
        index_bytes = raw.pop("indexBytes", 4)
        if any(
            type(value) is not int
            for value in (
                vertex_offset,
                vertex_bytes,
                index_offset,
                index_count,
                index_bytes,
            )
        ):
            raise StagePackError("Stage model geometry offsets 不合法")
        assert isinstance(vertex_offset, int)
        assert isinstance(vertex_bytes, int)
        assert isinstance(index_offset, int)
        assert isinstance(index_count, int)
        assert isinstance(index_bytes, int)
        if (
            vertex_offset < 0
            or index_offset < 0
            or vertex_bytes < 0
            or index_count < 0
            or base + vertex_offset + vertex_bytes > len(data)
            or index_bytes not in {2, 4}
            or base + index_offset + index_count * index_bytes > len(data)
        ):
            raise StagePackError("Stage model geometry is outside its container")
        ref = raw.get("ref")
        name_value = raw.get("name")
        node_refs = _sequence(raw.get("nodeRefs"), "Stage shape nodeRefs")
        layout = _sequence(raw.get("layout"), "Stage shape layout")
        parameters = _sequence(raw.get("parameters"), "Stage shape parameters")
        textures = _sequence(raw.get("textures"), "Stage shape textures")
        render_state = raw.get("renderState")
        if (
            type(ref) is not int
            or not isinstance(name_value, str)
            or any(type(value) is not int for value in node_refs)
        ):
            raise StagePackError("Stage shape 字段不合法")
        parsed_parameters = []
        for parameter in parameters:
            value = _mapping(parameter, "Stage shape parameter")
            parameter_name = value.get("name")
            if not isinstance(parameter_name, str):
                raise StagePackError("Stage shape parameter name 不合法")
            parsed_parameters.append(
                StageShapeParameter(
                    parameter_name,
                    _mapping(value.get("value"), "Stage shape parameter value"),
                )
            )
        index_dtype = "<u2" if index_bytes == 2 else "<u4"
        index_array = np.frombuffer(
            data,
            dtype=index_dtype,
            count=index_count,
            offset=base + index_offset,
        )
        shapes.append(
            StageShape(
                ref=ref,
                name=name_value,
                fields=_mapping(raw.get("fields"), "Stage shape fields"),
                node_refs=tuple(int(value) for value in node_refs),
                vertex_count=int(raw.get("vertexCount", 0)),
                stride=int(raw.get("stride", 0)),
                layout=tuple(_layout(value) for value in layout),
                vertices=data[
                    base + vertex_offset : base + vertex_offset + vertex_bytes
                ],
                indices=index_array,
                primitive_type=int(raw.get("primitiveType", 0)),
                polygon_number=int(raw.get("polygonNumber", 0)),
                batch=_mapping(raw.get("batch"), "Stage shape batch"),
                state=_mapping(raw.get("state"), "Stage shape state"),
                render_state=(
                    None
                    if render_state is None
                    else _mapping(render_state, "Stage render state")
                ),
                parameters=tuple(parsed_parameters),
                textures=tuple(_model_texture(value) for value in textures),
            )
        )
    return StageModel(name, tuple(nodes), tuple(shapes))


@dataclass(slots=True)
class StagePack:
    """Stage core pack 与其 base/field 节点图、模型、动画和纹理索引。"""

    meta: StageMeta
    graphs: Mapping[str, StageGraph]
    core: Pack
    _models: dict[str, StageModel] = field(default_factory=dict)
    _animations: dict[str, bytes] = field(default_factory=dict)

    def _file(self, role: str) -> StageFileMeta:
        for file_meta in self.meta.files:
            if file_meta.role == role:
                return file_meta
        raise StagePackError(f"Stage {self.meta.id} has no {role} file")

    def _resource(self, role: str, ordinal: int) -> StageResource | None:
        return next(
            (
                resource
                for resource in self._file(role).resources
                if resource.ordinal == ordinal
            ),
            None,
        )

    def model(self, role: str, ordinal: int) -> StageModel | None:
        resource = self._resource(role, ordinal)
        if resource is None or resource.magic != "AVTS":
            return None
        model = self._models.get(resource.entry)
        if model is None:
            model = read_stage_model(self.core.read(resource.entry), resource.name)
            self._models[resource.entry] = model
        return model

    def animation(self, role: str, ordinal: int) -> bytes | None:
        resource = self._resource(role, ordinal)
        if resource is None or resource.magic != "CVU\0":
            return None
        animation = self._animations.get(resource.entry)
        if animation is None:
            animation = self.core.read(resource.entry)
            self._animations[resource.entry] = animation
        return animation

    def texture(self, role: str, ordinal: int) -> str | None:
        resource = self._resource(role, ordinal)
        if resource is None or resource.magic != "DDS ":
            return None
        return resource.entry[len("tex/") :]


def read_stage_pack(data: bytes) -> StagePack:
    """读取 Stage core pack、元数据与 base/field 两张节点图。"""
    from .pack import read_pack

    core = read_pack(data, expected_engine=STAGE_ENGINE)
    try:
        raw_meta = json.loads(core.read("meta"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StagePackError("Stage meta is not JSON") from exc
    meta = _meta(_mapping(raw_meta, "Stage meta"))
    files = {file_meta.role: file_meta for file_meta in meta.files}
    if "base" not in files or "field" not in files:
        raise StagePackError(f"Stage {meta.id} is missing base/field files")
    return StagePack(
        meta=meta,
        graphs={
            "base": read_stage_graph(core.read(files["base"].graph)),
            "field": read_stage_graph(core.read(files["field"].graph)),
        },
        core=core,
    )


__all__ = [
    "MODEL_MAGIC",
    "STAGE_ENGINE",
    "StageFileMeta",
    "StageMeta",
    "StageModel",
    "StageModelNode",
    "StagePack",
    "StagePackError",
    "StageResource",
    "StageShape",
    "StageShapeParameter",
    "StageShapeTexture",
    "StageTextureMeta",
    "StageVertexElement",
    "read_stage_model",
    "read_stage_pack",
]
