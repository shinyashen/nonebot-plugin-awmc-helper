"""落雪 ``field/fieldPack.ts`` 的最新 Field CHUNPACK 解码语义。"""

from __future__ import annotations

from typing import Any
from dataclasses import dataclass
from collections.abc import Mapping

import numpy as np

from .pack import Pack, pack_slice
from .field_primitives import FieldWallData


@dataclass(frozen=True, slots=True)
class FieldAttribute:
    size: int
    values: np.ndarray


@dataclass(frozen=True, slots=True)
class FieldMesh:
    vertex_count: int
    attributes: Mapping[str, FieldAttribute]
    indices: np.ndarray


@dataclass(frozen=True, slots=True)
class FieldShader:
    vertex: str
    fragment: str


@dataclass(frozen=True, slots=True)
class FieldTextureBinding:
    uniform: str
    unit: int
    id: str
    sampler: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class FieldStaticMesh:
    mesh: FieldMesh
    program: str
    textures: tuple[FieldTextureBinding, ...]
    uniforms: Mapping[str, Any]
    commands: tuple[tuple[int, int], ...]
    pass_index: int
    sort_distance_offset: float
    world_3x4: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class FieldStaticModel:
    name: str
    model_url: str
    key: int
    meshes: tuple[FieldStaticMesh, ...]


@dataclass(frozen=True, slots=True)
class FieldDivider:
    mesh: FieldStaticMesh
    key: int
    by_color: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FieldWall(FieldWallData):
    meta: Mapping[str, Any]
    positions: tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True, slots=True)
class FieldDividers:
    rows: tuple[Mapping[str, Any], ...]
    default_row: int
    default_color: int
    colors: int
    models: tuple[FieldDivider, ...]


@dataclass(frozen=True, slots=True)
class FieldCameraResources:
    environment: Mapping[str, Any]
    camera: Mapping[str, Any]
    sample: Mapping[str, Any]
    sample_bytes: bytes


@dataclass(frozen=True, slots=True)
class FieldPackData:
    barline: FieldDivider
    wall: FieldWall
    track: Any
    mask: Any
    shaders: Mapping[str, FieldShader]
    statics: tuple[FieldStaticModel, ...]
    dividers: FieldDividers
    speed_options: tuple[Mapping[str, Any], ...]
    camera: FieldCameraResources


def _entry(pack: Pack, name: str):
    entry = pack.entries.get(name)
    if entry is None:
        raise ValueError(f"Pack entry {name} missing")
    return entry


def _meta(pack: Pack, name: str) -> Mapping[str, Any]:
    meta = _entry(pack, name).meta
    if not isinstance(meta, Mapping):
        raise ValueError(f"Pack entry {name} metadata must be an object")
    return meta


def _required_int(value: Any, message: str) -> int:
    if type(value) is not int:
        raise ValueError(message)
    return value


def _required_float(value: Any, message: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(message)
    return float(value)


def _decode_mesh(pack: Pack, name: str) -> FieldMesh:
    entry = _entry(pack, name)
    meta = entry.meta
    if not isinstance(meta, Mapping):
        raise ValueError(f"{name} mesh metadata must be an object")
    vertex_count = meta.get("vertexCount")
    raw_attributes = meta.get("attributes")
    if (
        type(vertex_count) is not int
        or vertex_count < 0
        or not isinstance(raw_attributes, list)
    ):
        raise ValueError(f"{name} mesh metadata is incomplete")
    payload = pack_slice(pack, name)
    attributes: dict[str, FieldAttribute] = {}
    for raw in raw_attributes:
        if not isinstance(raw, Mapping):
            raise ValueError(f"{name} mesh attribute must be an object")
        attribute_name = raw.get("name")
        size = raw.get("size")
        offset = raw.get("offset")
        if (
            not isinstance(attribute_name, str)
            or type(size) is not int
            or size <= 0
            or type(offset) is not int
            or offset < 0
        ):
            raise ValueError(f"{name} mesh attribute is invalid")
        count = vertex_count * size
        end = offset + count * 4
        if end > len(payload):
            raise ValueError(f"{name} mesh attribute is truncated")
        attributes[attribute_name] = FieldAttribute(
            size=size,
            values=np.frombuffer(
                payload,
                dtype="<f4",
                count=count,
                offset=offset,
            ).copy(),
        )
    index_type = meta.get("indexType")
    index_count = meta.get("indexCount")
    index_offset = meta.get("indexOffset")
    if (
        index_type not in {"u16", "u32"}
        or type(index_count) is not int
        or index_count < 0
        or type(index_offset) is not int
        or index_offset < 0
    ):
        raise ValueError(f"{name} mesh index metadata is invalid")
    dtype = "<u2" if index_type == "u16" else "<u4"
    width = 2 if index_type == "u16" else 4
    if index_offset + index_count * width > len(payload):
        raise ValueError(f"{name} mesh indices are truncated")
    indices = np.frombuffer(
        payload,
        dtype=dtype,
        count=index_count,
        offset=index_offset,
    ).copy()
    return FieldMesh(vertex_count, attributes, indices)


def _decode_shader(pack: Pack, name: str) -> FieldShader:
    text = pack_slice(pack, name).decode("utf-8", errors="replace")
    separator = text.find("\0")
    if separator < 0:
        raise ValueError(f"Pack entry {name} holds no shader pair")
    return FieldShader(text[:separator], text[separator + 1 :])


def _decode_z(pack: Pack) -> np.ndarray:
    raw = pack_slice(pack, "field/wall/z")
    if len(raw) % 4:
        raise ValueError("field/wall/z byte length must be divisible by four")
    return np.frombuffer(raw, dtype="<u4").copy()


def _static_mesh(value: Mapping[str, Any], pack: Pack) -> FieldStaticMesh:
    return FieldStaticMesh(
        mesh=_decode_mesh(pack, str(value.get("mesh"))),
        program=str(value.get("program")),
        textures=tuple(
            FieldTextureBinding(
                uniform=str(texture.get("uniform")),
                unit=_required_int(
                    texture.get("unit"),
                    f"{value.get('mesh')} texture unit is invalid",
                ),
                id=str(texture.get("id")),
                sampler=texture.get("sampler") or {},
            )
            for texture in value.get("textures", ())
        ),
        uniforms=value.get("uniforms") or {},
        commands=tuple(
            (int(command[0]), int(command[1])) for command in value.get("commands", ())
        ),
        pass_index=_required_int(
            value.get("passIndex"),
            f"{value.get('mesh')} passIndex is invalid",
        ),
        sort_distance_offset=_required_float(
            value.get("sortDistanceOffset"),
            f"{value.get('mesh')} sortDistanceOffset is invalid",
        ),
        world_3x4=tuple(float(item) for item in value.get("world3x4", ())),
    )


def read_field_pack(pack: Pack) -> FieldPackData:
    """读取 Field 的 wall/track/mask/static/divider/camera 与 shader 数据。"""
    wall_meta = _meta(pack, "field/wall/meta")
    template = pack_slice(pack, "field/wall/template")
    z_bits = _decode_z(pack)
    wall_positions = _meta(pack, "field/wall/positions").get("rows") or ()
    wall = FieldWall(
        template=template,
        z_bits=tuple(int(value) for value in z_bits),
        stride=_required_int(
            wall_meta.get("stride"),
            "field wall stride is invalid",
        ),
        count=_required_int(
            wall_meta.get("count"),
            "field wall count is invalid",
        ),
        meta=wall_meta,
        positions=tuple(wall_positions),
    )

    shaders: dict[str, FieldShader] = {}
    statics: list[FieldStaticModel] = []
    for name in pack.entries:
        if name.startswith("field/shader/"):
            shaders[name[len("field/shader/") :]] = _decode_shader(pack, name)
        if not name.startswith("field/static/"):
            continue
        meta = _meta(pack, name)
        statics.append(
            FieldStaticModel(
                name=name,
                model_url=str(meta.get("modelUrl")),
                key=_required_int(meta.get("key"), f"{name} key is invalid"),
                meshes=tuple(
                    _static_mesh(mesh, pack) for mesh in meta.get("meshes", ())
                ),
            )
        )

    track_meta = _meta(pack, "field/track/meta")
    track = (
        track_meta,
        _decode_mesh(pack, str(track_meta.get("mesh"))),
    )
    mask_meta = _meta(pack, "field/mask/meta")
    mask = (
        mask_meta,
        _decode_mesh(pack, str(mask_meta.get("mesh"))),
    )
    divider_options = _meta(pack, "field/divider-options")
    colors = _required_int(
        divider_options.get("colors"),
        "field divider colors is invalid",
    )
    rows = tuple(divider_options.get("rows") or ())

    def read_line(name: str) -> FieldDivider:
        meta = _meta(pack, name)
        by_color = tuple(str(item) for item in meta.get("byColor", ()))
        if len(by_color) != colors:
            raise ValueError(f"{name} has incomplete colors")
        mesh = _static_mesh(
            {
                "mesh": meta.get("mesh"),
                "program": meta.get("program"),
                "textures": (
                    {
                        "uniform": "uTexture0",
                        "unit": 0,
                        "id": by_color[0] if by_color else "",
                        "sampler": meta.get("sampler") or {},
                    },
                ),
                "uniforms": meta.get("uniforms") or {},
                "commands": meta.get("commands") or (),
                "passIndex": meta.get("passIndex"),
                "sortDistanceOffset": meta.get("sortDistanceOffset"),
                "world3x4": meta.get("world3x4") or (),
            },
            pack,
        )
        return FieldDivider(
            mesh=mesh,
            key=_required_int(meta.get("key"), f"{name} key is invalid"),
            by_color=by_color,
        )

    dividers = tuple(read_line(f"field/divider/{row.get('value')}") for row in rows[1:])
    camera_meta = _meta(pack, "field/camera/inputs")
    environment = camera_meta.get("environment") or {}
    camera = camera_meta.get("camera") or {}
    sample = camera_meta.get("sample") or {}
    return FieldPackData(
        barline=read_line("field/barline"),
        wall=wall,
        track=track,
        mask=mask,
        shaders=shaders,
        statics=tuple(statics),
        dividers=FieldDividers(
            rows=rows,
            default_row=_required_int(
                divider_options.get("defaultRow"),
                "field divider defaultRow is invalid",
            ),
            default_color=_required_int(
                divider_options.get("defaultColor"),
                "field divider defaultColor is invalid",
            ),
            colors=colors,
            models=dividers,
        ),
        speed_options=tuple(_meta(pack, "field/speed-options").get("rows") or ()),
        camera=FieldCameraResources(
            environment=environment,
            camera=camera,
            sample=sample,
            sample_bytes=pack_slice(pack, str(sample.get("name"))),
        ),
    )


__all__ = [
    "FieldAttribute",
    "FieldCameraResources",
    "FieldDivider",
    "FieldDividers",
    "FieldMesh",
    "FieldPackData",
    "FieldShader",
    "FieldStaticMesh",
    "FieldStaticModel",
    "FieldTextureBinding",
    "FieldWall",
    "read_field_pack",
]
