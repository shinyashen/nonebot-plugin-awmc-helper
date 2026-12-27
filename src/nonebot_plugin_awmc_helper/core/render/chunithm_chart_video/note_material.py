"""Note model 的 mesh/material binding 契约。

对应落雪 ``notes/render/noteRenderer.ts`` 的 model loading 段：pass 属于每个 mesh
的 material，而不是整个 model；纹理 unit、name、sampler、UV 动画和 sort offset
也必须逐 material 保真解析。
"""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Mapping

from .pack import Pack
from .uv_animation import UvTrack, UvAnimation, UvAnimationError, read_uv_animation

MODEL_PREFIX = "note/model/"


class NoteMaterialError(ValueError):
    """pack 的 note material 记录不完整或超出支持集。"""


class NoteMaterialUnusableError(NoteMaterialError):
    """单个 material 无法在当前设备语义中复现；可由 required 策略升级为错误。"""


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
    sort_distance_offset: float | None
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
        raise NoteMaterialError(f"Model {self.model} carries no mesh named {mesh}")


def _sampler(raw: object, owner: str) -> NoteSampler:
    if not isinstance(raw, Mapping):
        raise NoteMaterialUnusableError(
            f"{owner} records no sampler state; rebuild the pack"
        )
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
            raise NoteMaterialUnusableError(
                f"{owner} records invalid sampler field {field}; rebuild the pack"
            )
        values[field] = value
    if values["minFilter"] == 3 or values["maxAnisotropy"] != 1:
        raise NoteMaterialUnusableError(
            f"{owner} samples anisotropically, which the note renderer does not support"
        )
    if values["maxMipLevel"] != 0:
        raise NoteMaterialUnusableError(
            f"{owner} samples from mip level {values['maxMipLevel']}; "
            "uploaded images start at level 0"
        )
    if values["addressU"] not in {1, 2, 3} or values["addressV"] not in {1, 2, 3}:
        raise NoteMaterialUnusableError(
            f"{owner} samples with address mode {values['addressU']} / "
            f"{values['addressV']}, which has no GL equivalent"
        )
    if values["minFilter"] not in {1, 2} or values["magFilter"] not in {1, 2}:
        raise NoteMaterialUnusableError(
            f"{owner} samples with filters "
            f"{values['minFilter']}/{values['magFilter']}/"
            f"{values['mipFilter']}, which have no GL equivalent"
        )
    if values["mipFilter"] not in {0, 1, 2}:
        raise NoteMaterialUnusableError(
            f"{owner} samples with mip filter {values['mipFilter']}, "
            "which has no GL equivalent"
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
            raise NoteMaterialUnusableError(
                f"{owner} instance colour UV transform has no UV animation"
            )
        return None
    if not isinstance(raw, Mapping):
        raise NoteMaterialError(f"{owner} UV animation is not an object")
    resource = raw.get("resource")
    tracks = raw.get("tracks")
    if not isinstance(resource, str) or not isinstance(tracks, list) or not tracks:
        raise NoteMaterialError(f"{owner} has an invalid UV animation binding")
    if any(type(track) is not int or track < 0 for track in tracks):
        raise NoteMaterialError(f"{owner} names an invalid UV animation track")
    entry = pack.entries.get(resource)
    if entry is None or entry.kind != "uvc":
        raise NoteMaterialError(
            f"{owner} names missing UV animation resource {resource}"
        )
    animation = animations.get(resource)
    if animation is None:
        try:
            animation = read_uv_animation(pack.read(resource))
        except UvAnimationError as exc:
            raise NoteMaterialError(
                f"{owner} has an invalid UV animation resource: {exc}"
            ) from exc
        animations[resource] = animation
    selected: list[UvTrack] = []
    for track in tracks:
        if track >= len(animation.tracks):
            raise NoteMaterialError(f"{owner} names missing UV animation track {track}")
        selected.append(animation.tracks[track])
    clocked = "loop" in raw
    if clocked and raw.get("loop") is not True:
        raise NoteMaterialError(f"{owner} has a clock binding that does not loop")
    if instance_uv_bytes is not None and instance_uv_bytes is not True:
        raise NoteMaterialUnusableError(
            f"{owner} marks its instance colour UV transform with a value "
            "other than true"
        )
    if instance_uv_bytes is True and not selected:
        raise NoteMaterialUnusableError(
            f"{owner} carries its UV transform in the instance colour "
            "but has no UV animation"
        )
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
        raise NoteMaterialError(f"Missing note model {model}")
    meshes = entry.meta.get("meshes")
    raw_materials = entry.meta.get("materials")
    if not isinstance(meshes, list) or not all(
        isinstance(mesh, str) for mesh in meshes
    ):
        raise NoteMaterialError(f"Model {model} records no valid mesh list")
    if not isinstance(raw_materials, list) or len(raw_materials) != len(meshes):
        raise NoteMaterialError(
            f"Model {model} has {len(meshes)} meshes and "
            f"{len(raw_materials) if isinstance(raw_materials, list) else 0} materials"
        )
    cache = animations if animations is not None else {}
    result: list[NoteMaterial] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_materials):
        owner = f"Model {model} part {index}"
        if not isinstance(raw, Mapping):
            raise NoteMaterialError(f"{owner} material is not an object")
        mesh = raw.get("mesh")
        if not isinstance(mesh, str) or mesh != meshes[index]:
            raise NoteMaterialError(f"{owner} mesh does not match the model list")
        if mesh in seen:
            raise NoteMaterialError(f"Model {model} lists mesh {mesh} more than once")
        seen.add(mesh)
        program = raw.get("program")
        if not isinstance(program, str) or not program:
            raise NoteMaterialError(f"{owner} names no program")
        pass_index = raw.get("pass")
        if type(pass_index) is not int or not 0 <= pass_index < 64:
            raise NoteMaterialError(f"{owner} records no usable pass")
        raw_offset = raw.get("sortDistanceOffset")
        offset = (
            float(raw_offset)
            if isinstance(raw_offset, (int, float)) and not isinstance(raw_offset, bool)
            else None
        )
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
                raise NoteMaterialUnusableError(
                    f"{owner} records no sampler state for its "
                    f"{len(units)} sampled slot"
                    f"{'s' if len(units) != 1 else ''}; rebuild the pack"
                )
            samplers = tuple(
                _sampler(value, f"{owner} slot {slot}")
                for slot, value in enumerate(raw_samplers)
            )
        else:
            # 与上游 ``slotSamplers(..., 0, ...)`` 一致：没有采样槽时忽略额外记录。
            samplers = ()
        raw_uniforms = raw.get("uniforms", {})
        if not isinstance(raw_uniforms, Mapping) or any(
            not isinstance(name, str) or not isinstance(value, Mapping)
            for name, value in raw_uniforms.items()
        ):
            raise NoteMaterialError(f"{owner} has invalid uniforms")
        raw_commands = raw.get("commands")
        if raw_commands is None:
            render_state = raw.get("renderState")
            raw_commands = (
                render_state.get("commands")
                if isinstance(render_state, Mapping)
                else None
            )
        if not isinstance(raw_commands, list):
            raise NoteMaterialError(
                f"{owner} carries no compiled render state; rebuild the pack"
            )
        commands: list[tuple[int, int]] = []
        for command in raw_commands:
            if (
                not isinstance(command, list)
                or len(command) != 2
                or type(command[0]) is not int
                or type(command[1]) is not int
            ):
                raise NoteMaterialError(f"{owner} has an invalid render state command")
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
    "NoteMaterialUnusableError",
    "NoteModelMaterials",
    "NoteSampler",
    "NoteUvBinding",
    "read_note_model_materials",
]
