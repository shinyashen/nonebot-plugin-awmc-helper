"""pack mesh entry 的 interleaved vertex/index 拆分与 program VAO 绑定。

逐项移植落雪 ``gpu/meshBinding.ts``。Geometry buffer 归属 mesh 并可与多个
program 共享；VAO 归属 program，因为 attribute location 是 VAO/程序链接合同。
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Protocol, TypeAlias
from dataclasses import dataclass
from collections.abc import Mapping, MutableSequence

MeshIndexType: TypeAlias = str


class MeshTarget(Protocol):
    FLOAT: int
    UNSIGNED_BYTE: int
    UNSIGNED_SHORT: int
    UNSIGNED_INT: int
    ARRAY_BUFFER: int
    ELEMENT_ARRAY_BUFFER: int
    STATIC_DRAW: int

    def create_buffer(self) -> Any | None: ...

    def create_vertex_array(self) -> Any | None: ...

    def bind_buffer(self, target: int, buffer: Any | None) -> None: ...

    def buffer_data(self, target: int, data: Any, usage: int) -> None: ...

    def bind_vertex_array(self, vao: Any | None) -> None: ...

    def vertex_attrib_pointer(
        self,
        index: int,
        size: int,
        type: int,
        normalized: bool,
        stride: int,
        offset: int,
    ) -> None: ...

    def enable_vertex_attrib_array(self, index: int) -> None: ...


@dataclass(frozen=True, slots=True)
class MeshAttribute:
    offset: int
    size: int
    normalized: bool


@dataclass(frozen=True, slots=True)
class MeshLayout:
    name: str
    stride: int
    attributes: Mapping[str, MeshAttribute]


MESH_LAYOUTS: Mapping[str, MeshLayout] = MappingProxyType(
    {
        "pos_uv0": MeshLayout(
            name="pos_uv0",
            stride=20,
            attributes=MappingProxyType(
                {
                    "aPosition": MeshAttribute(0, 3, False),
                    "aUv0": MeshAttribute(12, 2, False),
                }
            ),
        ),
        "pos_uv0_color": MeshLayout(
            name="pos_uv0_color",
            stride=24,
            attributes=MappingProxyType(
                {
                    "aPosition": MeshAttribute(0, 3, False),
                    "aUv0": MeshAttribute(12, 2, False),
                    "aColor": MeshAttribute(20, 4, True),
                }
            ),
        ),
        "pos_uv0_uv1_color": MeshLayout(
            name="pos_uv0_uv1_color",
            stride=32,
            attributes=MappingProxyType(
                {
                    "aPosition": MeshAttribute(0, 3, False),
                    "aUv0": MeshAttribute(12, 2, False),
                    "aUv1": MeshAttribute(20, 2, False),
                    "aColor": MeshAttribute(28, 4, True),
                }
            ),
        ),
    }
)


@dataclass(frozen=True, slots=True)
class MeshGeometry:
    name: str
    vertex_buffer: Any
    index_buffer: Any
    index_count: int
    index_type: int
    layout: str


@dataclass(frozen=True, slots=True)
class BoundMesh:
    name: str
    geometry: MeshGeometry
    vertex_array: Any


@dataclass(slots=True)
class MeshCreation:
    """调用方持有的 VAO/buffer 生命周期清单。"""

    buffers: list[Any]
    vertex_arrays: list[Any]


@dataclass(frozen=True, slots=True)
class MeshBindingFields:
    layout: str
    stride: int
    vertex_count: int
    index_count: int
    index_type: MeshIndexType
    bytes: Any


def _field(record: Any, *names: str) -> Any:
    if isinstance(record, Mapping):
        for name in names:
            if name in record:
                return record[name]
        return None
    for name in names:
        if hasattr(record, name):
            return getattr(record, name)
    return None


def _creation_lists(
    created: Any,
) -> tuple[MutableSequence[Any], MutableSequence[Any]]:
    if isinstance(created, Mapping):
        buffers = created.get("buffers")
        arrays = created.get(
            "vertex_arrays",
            created.get("vertexArrays"),
        )
    else:
        buffers = getattr(created, "buffers", None)
        arrays = getattr(
            created,
            "vertex_arrays",
            getattr(created, "vertexArrays", None),
        )
    if not isinstance(buffers, MutableSequence) or not isinstance(
        arrays, MutableSequence
    ):
        raise TypeError("created 必须提供 buffers/vertex_arrays 列表")
    return buffers, arrays


def mesh_runs(
    data: Any,
    index_count: int,
    index_type: MeshIndexType,
) -> tuple[Any, Any]:
    """从 entry 尾部拆出 index run；index type 不明时拒绝推断。"""
    if index_type == "u16":
        index_bytes = 2
    elif index_type == "u32":
        index_bytes = 4
    else:
        raise ValueError(f"不支持的 mesh indexType: {index_type!r}")
    if type(index_count) is not int or index_count < 0:
        raise ValueError("mesh indexCount 必须是非负整数")
    split = len(data) - index_count * index_bytes
    if split < 0:
        raise ValueError(
            f"A mesh of {len(data)} bytes cannot hold {index_count} "
            f"{index_type} indices"
        )
    return data[:split], data[split:]


def bind_mesh(
    target: MeshTarget,
    entry: Any,
    data: Any,
    locations: Mapping[str, int],
    created: Any,
    geometry: MeshGeometry | None = None,
) -> BoundMesh:
    """把一项 packed mesh 绑定进当前 program 的 VAO。"""
    name = _field(entry, "name")
    layout_name = _field(entry, "layout")
    stride = _field(entry, "stride")
    vertex_count = _field(entry, "vertex_count", "vertexCount")
    index_count = _field(entry, "index_count", "indexCount")
    index_type = _field(entry, "index_type", "indexType")
    layout = MESH_LAYOUTS.get(str(layout_name))
    if layout is None:
        raise ValueError(f"Unknown packed mesh layout {layout_name}")
    if layout.stride != stride:
        raise ValueError(
            f"Mesh {name} records stride {stride} but layout "
            f"{layout_name} is {layout.stride}"
        )
    vertices, indices = mesh_runs(data, index_count, index_type)
    if len(vertices) != vertex_count * layout.stride:
        raise ValueError(
            f"Mesh {name} vertex run is {len(vertices)} bytes, expected "
            f"{vertex_count * layout.stride}"
        )
    buffers, vertex_arrays = _creation_lists(created)
    vertex_array = target.create_vertex_array()
    if vertex_array is None:
        raise RuntimeError("A mesh vertex array is required")
    vertex_arrays.append(vertex_array)
    # ELEMENT_ARRAY_BUFFER 属于 VAO 状态，必须先绑定新 VAO。
    target.bind_vertex_array(vertex_array)
    shared = geometry
    if shared is None:
        vertex_buffer = target.create_buffer()
        if vertex_buffer is None:
            raise RuntimeError("Mesh buffers are required")
        buffers.append(vertex_buffer)
        index_buffer = target.create_buffer()
        if index_buffer is None:
            raise RuntimeError("Mesh buffers are required")
        buffers.append(index_buffer)
        target.bind_buffer(target.ARRAY_BUFFER, vertex_buffer)
        target.buffer_data(target.ARRAY_BUFFER, vertices, target.STATIC_DRAW)
        target.bind_buffer(target.ELEMENT_ARRAY_BUFFER, index_buffer)
        target.buffer_data(
            target.ELEMENT_ARRAY_BUFFER,
            indices,
            target.STATIC_DRAW,
        )
        shared = MeshGeometry(
            name=str(name),
            vertex_buffer=vertex_buffer,
            index_buffer=index_buffer,
            index_count=index_count,
            index_type=(
                target.UNSIGNED_SHORT if index_type == "u16" else target.UNSIGNED_INT
            ),
            layout=layout.name,
        )
    target.bind_buffer(target.ARRAY_BUFFER, shared.vertex_buffer)
    for attribute_name, attribute in layout.attributes.items():
        index = locations.get(attribute_name)
        if index is None or index < 0:
            continue
        target.enable_vertex_attrib_array(index)
        target.vertex_attrib_pointer(
            index,
            attribute.size,
            target.UNSIGNED_BYTE if attribute.normalized else target.FLOAT,
            attribute.normalized,
            layout.stride,
            attribute.offset,
        )
    target.bind_buffer(target.ELEMENT_ARRAY_BUFFER, shared.index_buffer)
    return BoundMesh(
        name=str(name),
        geometry=shared,
        vertex_array=vertex_array,
    )


def mesh_binding_of(pack: Any, name: str) -> MeshBindingFields:
    """从 Python ``Pack`` 读取 mesh binding 字段与 entry bytes。"""
    entries = (
        pack.get("entries")
        if isinstance(pack, Mapping)
        else getattr(pack, "entries", None)
    )
    if not isinstance(entries, Mapping):
        raise TypeError("mesh_binding_of 需要带 entries 的 Pack")
    entry = entries.get(name)
    if entry is None:
        raise ValueError(f"No packed mesh named {name}")
    meta = getattr(entry, "meta", None)
    if not isinstance(meta, Mapping):
        raise ValueError(f"Mesh {name} is missing its binding fields")
    layout = meta.get("layout")
    stride = meta.get("stride")
    vertex_count = meta.get("vertexCount")
    index_count = meta.get("indexCount")
    index_type = meta.get("indexType")
    if (
        not isinstance(layout, str)
        or type(stride) is not int
        or type(vertex_count) is not int
        or type(index_count) is not int
        or index_type not in {"u16", "u32"}
    ):
        raise ValueError(f"Mesh {name} is missing its binding fields")
    data = (
        pack.get("data") if isinstance(pack, Mapping) else getattr(pack, "data", None)
    )
    if isinstance(data, (bytes, bytearray, memoryview)):
        offset = getattr(entry, "offset", None)
        length = getattr(entry, "length", None)
        if type(offset) is not int or type(length) is not int:
            raise TypeError("Pack entry 缺少 offset/length")
        raw = data[offset : offset + length]
    else:
        read = (
            pack.get("read")
            if isinstance(pack, Mapping)
            else getattr(pack, "read", None)
        )
        if not callable(read):
            raise TypeError("Pack 缺少 data 或 read(name)")
        raw = read(name)
    return MeshBindingFields(
        layout=layout,
        stride=stride,
        vertex_count=vertex_count,
        index_count=index_count,
        index_type=index_type,
        bytes=raw,
    )


__all__ = [
    "MESH_LAYOUTS",
    "BoundMesh",
    "MeshAttribute",
    "MeshBindingFields",
    "MeshCreation",
    "MeshGeometry",
    "MeshIndexType",
    "MeshLayout",
    "MeshTarget",
    "bind_mesh",
    "mesh_binding_of",
    "mesh_runs",
]
