"""Note model 的 mesh/material binding 契约。

对应落雪 ``notes/render/noteRenderer.ts`` 的 model loading 段：pass 属于每个 mesh
的 material，而不是整个 model；纹理 unit、name、sampler、UV 动画和 sort offset
也必须逐 material 保真解析。
"""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Mapping

import numpy as np

from .pack import Pack
from .uv_animation import UvTrack, UvAnimation, UvAnimationError, read_uv_animation

MODEL_PREFIX = "note/model/"


class NoteMaterialError(ValueError):
    """pack 的 note material 记录不完整或超出支持集。"""


@dataclass(frozen=True, slots=True)
class NoteSampler:
    address_u: int
    address_v: int
    min_filter: int
    mag_filter: int
    mip_filter: int
    max_mip_level: int
    max_anisotropy: int


@dataclass(frozen=True, slots=True)
class NoteUvBinding:
    resource: str
    track_indices: tuple[int, ...]
    tracks: tuple[UvTrack, ...]
    clocked: bool
    instance_uv_bytes: bool


@dataclass(frozen=True, slots=True)
class NoteMaterial:
    model: str
    mesh: str
    program: str
    pass_index: int
    sort_distance_offset: float
    units: tuple[int, ...]
    texture_names: tuple[str | None, ...]
    samplers: tuple[NoteSampler, ...]
    uniforms: Mapping[str, Mapping[str, object]]
    commands: tuple[tuple[int, int], ...]
    uv: NoteUvBinding | None
    order: int


@dataclass(frozen=True, slots=True)
class NoteModelMaterials:
    model: str
    materials: tuple[NoteMaterial, ...]

    def by_mesh(self, mesh: str) -> NoteMaterial:
        for material in self.materials:
            if material.mesh == mesh:
                return material
        raise NoteMaterialError(f"模型 {self.model} 没有 mesh {mesh} 的 material")


def _sampler(raw: object, owner: str) -> NoteSampler:
    if not isinstance(raw, Mapping):
        raise NoteMaterialError(f"{owner} 缺少 sampler state")
    fields = (
        "addressU",
        "addressV",
        "minFilter",
        "magFilter",
        "mipFilter",
        "maxMipLevel",
        "maxAnisotropy",
    )
    values: dict[str, int] = {}
    for field in fields:
        value = raw.get(field)
        if type(value) is not int:
            raise NoteMaterialError(f"{owner} sampler 字段 {field} 不合法")
        values[field] = value
    if values["addressU"] not in {1, 2, 3} or values["addressV"] not in {1, 2, 3}:
        raise NoteMaterialError(f"{owner} sampler address mode 不受支持")
    if values["minFilter"] not in {1, 2} or values["magFilter"] not in {1, 2}:
        raise NoteMaterialError(f"{owner} sampler filter 不受支持")
    if values["mipFilter"] not in {0, 1, 2}:
        raise NoteMaterialError(f"{owner} sampler mip filter 不受支持")
    if values["maxMipLevel"] != 0:
        raise NoteMaterialError(f"{owner} sampler 从非 base mip 开始")
    if values["maxAnisotropy"] != 1:
        raise NoteMaterialError(
            f"{owner} sampler 需要 anisotropy，Notes renderer 不支持"
        )
    return NoteSampler(
        address_u=values["addressU"],
        address_v=values["addressV"],
        min_filter=values["minFilter"],
        mag_filter=values["magFilter"],
        mip_filter=values["mipFilter"],
        max_mip_level=values["maxMipLevel"],
        max_anisotropy=values["maxAnisotropy"],
    )


def _uv_binding(
    raw: object,
    *,
    owner: str,
    animations: dict[str, UvAnimation],
    pack: Pack,
    instance_uv_bytes: object,
) -> NoteUvBinding | None:
    if raw is None:
        if instance_uv_bytes is not None:
            raise NoteMaterialError(f"{owner} 声明 instanceUvBytes 却没有 UV animation")
        return None
    if not isinstance(raw, Mapping):
        raise NoteMaterialError(f"{owner} uvAnimation 不是对象")
    resource = raw.get("resource")
    tracks = raw.get("tracks")
    if not isinstance(resource, str) or not isinstance(tracks, list) or not tracks:
        raise NoteMaterialError(f"{owner} uvAnimation 资源绑定不合法")
    if any(type(track) is not int or track < 0 for track in tracks):
        raise NoteMaterialError(f"{owner} uvAnimation track 索引不合法")
    entry = pack.entries.get(resource)
    if entry is None or entry.kind != "uvc":
        raise NoteMaterialError(f"{owner} uvAnimation 资源不存在：{resource}")
    animation = animations.get(resource)
    if animation is None:
        try:
            animation = read_uv_animation(pack.read(resource))
        except UvAnimationError as exc:
            raise NoteMaterialError(f"{owner} UV 资源不合法：{exc}") from exc
        animations[resource] = animation
    selected: list[UvTrack] = []
    for track in tracks:
        if track >= len(animation.tracks):
            raise NoteMaterialError(f"{owner} uvAnimation 缺少 track {track}")
        selected.append(animation.tracks[track])
    clocked = "loop" in raw
    if clocked and raw.get("loop") is not True:
        raise NoteMaterialError(f"{owner} clock-bound UV 必须 loop")
    if instance_uv_bytes is not None and instance_uv_bytes is not True:
        raise NoteMaterialError(f"{owner} instanceUvBytes 必须是 true")
    if instance_uv_bytes is True and not selected:
        raise NoteMaterialError(f"{owner} 将 UV 放进 instance bytes 却没有 UV track")
    return NoteUvBinding(
        resource=resource,
        track_indices=tuple(tracks),
        tracks=tuple(selected),
        clocked=clocked,
        instance_uv_bytes=instance_uv_bytes is True,
    )


def read_note_model_materials(
    pack: Pack,
    model: str,
    *,
    animations: dict[str, UvAnimation] | None = None,
) -> NoteModelMaterials:
    """解析一个 ``note/model/*`` entry，逐 mesh 校验 material 对齐。"""
    if not model.startswith(MODEL_PREFIX):
        raise NoteMaterialError(f"不是 note model：{model}")
    entry = pack.entries.get(model)
    if entry is None:
        raise NoteMaterialError(f"缺少模型 {model}")
    meshes = entry.meta.get("meshes")
    raw_materials = entry.meta.get("materials")
    if not isinstance(meshes, list) or not all(
        isinstance(mesh, str) for mesh in meshes
    ):
        raise NoteMaterialError(f"模型 {model} 缺少合法 meshes")
    if not isinstance(raw_materials, list) or len(raw_materials) != len(meshes):
        raise NoteMaterialError(
            f"模型 {model} 有 {len(meshes)} meshes 但 materials 数量不匹配"
        )
    cache = animations if animations is not None else {}
    result: list[NoteMaterial] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_materials):
        owner = f"模型 {model} part {index}"
        if not isinstance(raw, Mapping):
            raise NoteMaterialError(f"{owner} material 不是对象")
        mesh = raw.get("mesh")
        if not isinstance(mesh, str) or mesh != meshes[index]:
            raise NoteMaterialError(f"{owner} mesh 与模型列表不一致")
        if mesh in seen:
            raise NoteMaterialError(f"模型 {model} 重复列出 mesh {mesh}")
        seen.add(mesh)
        program = raw.get("program")
        if not isinstance(program, str) or not program:
            raise NoteMaterialError(f"{owner} 缺少 program")
        pass_index = raw.get("pass")
        if type(pass_index) is not int or not 0 <= pass_index < 64:
            raise NoteMaterialError(f"{owner} pass 不合法")
        raw_offset = raw.get("sortDistanceOffset")
        if isinstance(raw_offset, bool) or not isinstance(raw_offset, (int, float)):
            raise NoteMaterialError(f"{owner} 缺少 sortDistanceOffset")
        offset = float(np.float32(float(raw_offset)))
        raw_units = raw.get("textures", [])
        if not isinstance(raw_units, list) or any(
            type(unit) is not int for unit in raw_units
        ):
            raise NoteMaterialError(f"{owner} textures unit 列表不合法")
        units = tuple(raw_units)
        raw_names = raw.get("textureNames", [])
        if not isinstance(raw_names, list):
            raise NoteMaterialError(f"{owner} textureNames 不合法")
        texture_names = tuple(
            raw_names[index]
            if index < len(raw_names) and isinstance(raw_names[index], str)
            else None
            for index in range(len(units))
        )
        raw_samplers = raw.get("samplers")
        if units:
            if not isinstance(raw_samplers, list) or len(raw_samplers) != len(units):
                raise NoteMaterialError(
                    f"{owner} 有 {len(units)} 个采样 slot 但 sampler 数量不匹配"
                )
            samplers = tuple(
                _sampler(value, f"{owner} slot {slot}")
                for slot, value in enumerate(raw_samplers)
            )
        else:
            if raw_samplers not in (None, []):
                raise NoteMaterialError(f"{owner} 不采样纹理却有 sampler")
            samplers = ()
        raw_uniforms = raw.get("uniforms", {})
        if not isinstance(raw_uniforms, Mapping) or any(
            not isinstance(name, str) or not isinstance(value, Mapping)
            for name, value in raw_uniforms.items()
        ):
            raise NoteMaterialError(f"{owner} uniforms 不合法")
        raw_commands = raw.get("commands")
        if raw_commands is None:
            render_state = raw.get("renderState")
            raw_commands = (
                render_state.get("commands")
                if isinstance(render_state, Mapping)
                else None
            )
        if not isinstance(raw_commands, list):
            raise NoteMaterialError(f"{owner} 缺少 compiled render state")
        commands: list[tuple[int, int]] = []
        for command in raw_commands:
            if (
                not isinstance(command, list)
                or len(command) != 2
                or type(command[0]) is not int
                or type(command[1]) is not int
            ):
                raise NoteMaterialError(f"{owner} render state command 不合法")
            commands.append((command[0], command[1]))
        uv = _uv_binding(
            raw.get("uvAnimation"),
            owner=owner,
            animations=cache,
            pack=pack,
            instance_uv_bytes=raw.get("instanceUvBytes"),
        )
        result.append(
            NoteMaterial(
                model=model,
                mesh=mesh,
                program=program,
                pass_index=pass_index,
                sort_distance_offset=offset,
                units=units,
                texture_names=texture_names,
                samplers=samplers,
                uniforms=raw_uniforms,
                commands=tuple(commands),
                uv=uv,
                order=index,
            )
        )
    return NoteModelMaterials(model=model, materials=tuple(result))


__all__ = [
    "NoteMaterial",
    "NoteMaterialError",
    "NoteModelMaterials",
    "NoteSampler",
    "NoteUvBinding",
    "read_note_model_materials",
]
