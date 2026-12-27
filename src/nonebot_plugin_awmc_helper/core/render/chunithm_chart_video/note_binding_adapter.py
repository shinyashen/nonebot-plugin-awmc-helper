"""把统一求值实例接到既有 Note GL binding 的纯适配层。"""

from __future__ import annotations

from typing import Any

from .evaluate import EvaluatedInstance
from .note_layer import FrameInput
from .note_runtime import NoteInstance
from .note_material import read_note_model_materials
from .note_gl_bindings import (
    NoteGlBinding,
    MaterialResolver,
    build_note_gl_binding,
)


def pack_material_resolver(pack: Any) -> MaterialResolver:
    """按 model 缓存 pack materials 的 resolver。"""
    cache: dict[str, Any] = {}

    def resolve(model: str, mesh: str) -> Any:
        materials = cache.get(model)
        if materials is None:
            materials = read_note_model_materials(pack, model)
            cache[model] = materials
        return materials.by_mesh(mesh)

    return resolve


def runtime_instance_for(
    instance: EvaluatedInstance,
    material: Any,
    frame: float | None,
) -> NoteInstance:
    """转换为既有 NoteInstance packet。"""
    return NoteInstance(
        record=instance.record,
        model=instance.model,
        mesh=instance.mesh,
        pass_index=material.pass_index,
        key=instance.key,
        depth=float(instance.depth),
        world=tuple(float(value) for value in instance.world),
        sort_joint=tuple(float(value) for value in instance.sort_joint),
        sort_distance_offset=material.sort_distance_offset,
        material_order=material.order,
        uv_clocked=(material.uv.clocked if material.uv is not None else False),
        uv_bytes=(material.uv.instance_uv_bytes if material.uv is not None else False),
        frame=frame,
    )


def selected_frame(
    instance: EvaluatedInstance,
    material: Any,
    frame_input: FrameInput,
) -> float | None:
    """按 own frame、模型时钟、共享时钟的顺序选择动画帧。"""
    if material.uv is None:
        return None
    if instance.frame is not None:
        return instance.frame
    if material.uv.clocked:
        if frame_input.animation_frame_of is None:
            return None
        return frame_input.animation_frame_of(instance.model)
    if frame_input.animation_frame_of is not None:
        model_frame = frame_input.animation_frame_of(instance.model)
        if model_frame is not None:
            return model_frame
    return frame_input.animation_frame


def bind_frame(
    frame_input: FrameInput,
    resolve_material: MaterialResolver,
) -> tuple[NoteGlBinding, ...]:
    """为整帧实例生成现有 ``NoteGlBinding``，保持实例顺序。"""
    bindings: list[NoteGlBinding] = []
    for instance in frame_input.instances:
        material = resolve_material(instance.model, instance.mesh)
        frame = selected_frame(
            instance,
            material,
            frame_input,
        )
        packet = runtime_instance_for(
            instance,
            material,
            frame,
        )
        bindings.append(
            build_note_gl_binding(
                packet,
                material,
                frame=frame,
            )
        )
    return tuple(bindings)


__all__ = [
    "bind_frame",
    "pack_material_resolver",
    "runtime_instance_for",
    "selected_frame",
]
