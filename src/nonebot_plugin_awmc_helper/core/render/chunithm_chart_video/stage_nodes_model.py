"""Stage 模型节点状态、动画 provider 与关节查询的纯求值。"""

from __future__ import annotations

import math
from typing import Any
from dataclasses import field, dataclass

import numpy as np

from .stage_blend import StageBlend, stage_node_blend
from .stage_model import (
    StageModelError,
    stage_animation,
    create_stage_model_provider,
    update_stage_model_provider,
)
from .stage_runtime import (
    StageRuntimeRangeError,
    scene_state,
    apply_motions,
    compute_world,
    stage_node_drawable,
)
from .stage_elements import (
    ColorElement,
    ModelElement,
    TextureElement,
    AnimationElement,
    nth_element,
)
from .stage_model_skin import rest_pose, stage_provider_nodes
from .stage_material_uv import apply_model_uv
from .stage_motion_math import multiply_affine
from .stage_nodes_light import stage_light_scope, stage_reflection_context
from .stage_instance_motion import (
    instance_bone_layout,
    blend_instance_motion,
    sample_instance_motion,
    build_instance_motion_samples,
)

MODEL_TYPE = 6001001
INSTANCED_TYPE = 6001010
MODEL_ELEMENT = 200
INSTANCED_ELEMENT = 6003013
COLOR_ELEMENT = 101
TEXTURE_ELEMENT = 300
OFFSET_SLOTS = 14
_INSTANCE_GROUPS = "model.instance-groups"
_INSTANCE_OWNERS: dict[int, tuple[Any, list[dict[str, Any]]]] = {}


def bind_stage_instance_groups(scenes: tuple[Any, ...] | list[Any]) -> None:
    shared = {"scenes": list(scenes), "groups": [], "pending": []}
    for scene in scenes:
        previous = scene.class_state.get(_INSTANCE_GROUPS)
        if previous is not None and previous is not shared:
            raise RuntimeError("Stage instance groups: scenes were already updated")
        scene.class_state[_INSTANCE_GROUPS] = shared


def stage_instance_scenes(scene: Any) -> list[Any]:
    state = scene.class_state.get(_INSTANCE_GROUPS)
    return state["scenes"] if state is not None else [scene]


def _instance_owner(model: Any, group: dict[str, Any]) -> dict[str, Any]:
    entry = _INSTANCE_OWNERS.get(id(model))
    owners = entry[1] if entry is not None and entry[0] is model else []
    if entry is None or entry[0] is not model:
        _INSTANCE_OWNERS[id(model)] = (model, owners)
    sources = group["sources"]
    for owner in owners:
        if len(owner["sources"]) == len(sources) and all(
            first is second for first, second in zip(owner["sources"], sources)
        ):
            return owner
    layout = instance_bone_layout(model)
    provider = create_stage_model_provider(model)
    clips: dict[bytes, Any] = {}
    for data in sources:
        frames = stage_animation(data).cvu.frame_count + 1
        clips[data] = build_instance_motion_samples(
            model,
            data,
            layout,
            frames,
            provider,
        )
    owner = {
        "layout": layout,
        "clips": clips,
        "sources": list(sources),
    }
    owners.append(owner)
    return owner


@dataclass(slots=True)
class StageTextureSwap:
    record: int
    name: str
    ordinal: int


@dataclass(slots=True)
class StageModelMaterialUv:
    resources: list[int]
    cells: Any
    selected: int | None = None
    binding: Any = None
    instance_frame: float | None = None


@dataclass(slots=True)
class StageModelState:
    resources: list[int]
    model_selection: int
    diffuse: int | None = None
    specular: int | None = None
    blend: StageBlend | None = None
    blend_error: str | None = None
    texture_swaps: list[StageTextureSwap] = field(default_factory=list)
    material_uv: dict[str, Any] | None = None
    uv_offsets: np.ndarray | None = None
    material_uv_error: str | None = None
    instance_uv: np.ndarray | None = None
    provider: dict[str, Any] | None = None
    provider_resource: int | None = None
    provider_animation: int | None = None
    instance_animation: dict[str, Any] | None = None
    instance_joint_animation: dict[str, Any] | None = None
    instance_group: dict[str, Any] | None = None
    instance_registered: bool = False
    pose_error: str | None = None
    pose_failure_animation: int | None = None


def stage_model_pose(node: Any, model: Any) -> dict[str, Any] | None:
    state = node.extension
    if not isinstance(state, StageModelState):
        return None
    if state.pose_error:
        raise StageRuntimeRangeError(state.pose_error)
    if state.provider is None:
        return None
    resolver = getattr(node.scene.options, "model", None)
    resolved = (
        resolver(state.resources[0])
        if len(state.resources) == 1 and resolver is not None
        else None
    )
    if len(state.resources) != 1 or resolved is not model:
        raise StageRuntimeRangeError(
            "Stage animation: provider model does not match the draw"
        )
    return state.provider["pose"]


def _resource_ordinals(node: Any, element_type: int) -> list[int]:
    graph = node.scene.graph
    element = next(
        (item for item in node.record.elements if item.type == element_type),
        None,
    )
    if element is None:
        return []
    pairs = graph.pointer(element.offset + 8)
    count = graph.u32(element.offset + 12)
    result: list[int] = []
    for index in range(count):
        if pairs is None:
            break
        result.append(graph.u32(pairs + index * 8))
    return result


def _register_instance_group(node: Any, state: StageModelState) -> None:
    if state.instance_registered or not state.resources:
        return
    element = nth_element(node, 400, 0)
    animation_element = element if isinstance(element, AnimationElement) else None
    graph = node.scene.graph
    settings = node.record.settings
    flags = (graph.u32(settings) & 0xE1FF) | ((graph.u32(settings + 12) << 9) & 0x1E00)
    groups = scene_state(
        node.scene,
        _INSTANCE_GROUPS,
        lambda: {
            "scenes": [node.scene],
            "groups": [],
            "pending": [],
        },
    )
    resolver = getattr(node.scene.options, "model", None)
    model = resolver(state.resources[0]) if resolver is not None else None
    if model is None:
        raise StageRuntimeRangeError(
            f"Stage animation: missing model {state.resources[0]}"
        )
    group = next(
        (
            item
            for item in groups["groups"]
            if item["model"] is model and item["flags"] == flags
        ),
        None,
    )
    if group is None:
        group = {
            "model": model,
            "flags": flags,
            "order": len(groups["groups"]),
            "registered_sources": [],
            "sources": [],
            "ready": False,
            "fallback_provider": None,
            "uv_features": (
                np.ones(len(model.shapes), dtype=np.uint8) if flags & 0x20 else None
            ),
            "batch_draw_bounds": {},
            "target_scene": "",
            "draw_mask": 0,
            "light_group": 0,
        }
        groups["groups"].append(group)
    ordinals = animation_element.ordinals if animation_element is not None else []
    resolve_animation = getattr(node.scene.options, "animation", None)
    for ordinal in ordinals:
        source = resolve_animation(ordinal) if resolve_animation is not None else None
        if not source:
            raise StageRuntimeRangeError(
                f"Stage animation: missing instance resource {ordinal}"
            )
        if not any(item is source for item in group["registered_sources"]):
            group["registered_sources"].append(source)
            if group["flags"] & 4 and not any(
                item is group for item in groups["pending"]
            ):
                groups["pending"].append(group)
    state.instance_group = group
    state.instance_registered = True


def _update_model_provider(node: Any, state: StageModelState) -> None:
    element = nth_element(node, 400, 0)
    animation_element = (
        element if isinstance(element, AnimationElement) and element.count > 0 else None
    )
    if animation_element is None:
        if state.provider is not None or state.instance_animation is not None:
            raise StageRuntimeRangeError(
                "Stage animation: removing an active animation is not supported"
            )
        return
    resolve_model = getattr(node.scene.options, "model", None)
    resolve_animation = getattr(node.scene.options, "animation", None)
    if resolve_model is None:
        raise StageRuntimeRangeError("Stage animation: model resolver is missing")
    if resolve_animation is None:
        raise StageRuntimeRangeError("Stage animation: animation resolver is missing")
    if node.record is not None and node.record.type == INSTANCED_TYPE:
        if len(state.resources) != 1:
            raise StageRuntimeRangeError(
                "Stage animation: instanced resource selection is not supported"
            )
        if (
            node.record.settings is None
            or (node.scene.graph.u32(node.record.settings) & 2) == 0
        ):
            raise StageRuntimeRangeError(
                "Stage animation: instanced motion is disabled"
            )
        if node.scene.graph.u32(node.record.settings) & 0x1C != 0x1C:
            raise StageRuntimeRangeError(
                "Stage animation: instanced group layout is not supported"
            )
        ordinal = animation_element.ordinals[
            animation_element.index % animation_element.count
        ]
        if (
            state.instance_animation is not None
            and state.provider_resource != state.resources[0]
        ):
            raise StageRuntimeRangeError(
                "Stage animation: instanced model switching is not supported"
            )
        if resolve_model(state.resources[0]) is None:
            raise StageRuntimeRangeError(
                f"Stage animation: missing model {state.resources[0]}"
            )
        if resolve_animation(ordinal) is None:
            raise StageRuntimeRangeError(
                f"Stage animation: missing animation {ordinal}"
            )
        if not math.isfinite(animation_element.frame):
            raise StageRuntimeRangeError("Stage animation: non-finite frame")
        previous = state.instance_animation
        switched = (
            previous is None
            or previous["ordinal"] != ordinal
            or (animation_element.blending and previous["weight"] == np.float32(1.01))
        )
        previous_frame = (
            max(
                0.0,
                min(
                    float(np.float32(previous["frame"] + node.delta)),
                    float(
                        stage_animation(
                            resolve_animation(previous["ordinal"])
                        ).cvu.frame_count
                        - 1
                    ),
                ),
            )
            if switched and previous is not None
            else previous["previous_frame"]
            if previous is not None
            else 0.0
        )
        state.instance_animation = {
            "ordinal": ordinal,
            "frame": animation_element.frame,
            "previous_ordinal": (
                previous["ordinal"]
                if switched and previous is not None
                else previous["previous_ordinal"]
                if previous is not None
                else None
            ),
            "previous_frame": previous_frame,
            "weight": (
                animation_element.blend_weight if animation_element.blending else 1.0
            ),
        }
        state.provider_resource = state.resources[0]
        return
    if len(state.resources) != 1:
        raise StageRuntimeRangeError(
            "Stage animation: shared provider across model resources is not supported"
        )
    model_ordinal = state.resources[0]
    animation_ordinal = animation_element.ordinals[
        animation_element.index % animation_element.count
    ]
    if state.provider is not None and state.provider_resource != model_ordinal:
        raise StageRuntimeRangeError(
            "Stage animation: model resource switching is not supported"
        )
    model = resolve_model(model_ordinal)
    if model is None:
        raise StageRuntimeRangeError(f"Stage animation: missing model {model_ordinal}")
    data = resolve_animation(animation_ordinal)
    if not data:
        raise StageRuntimeRangeError(
            f"Stage animation: missing animation {animation_ordinal}"
        )
    try:
        provider = state.provider or create_stage_model_provider(model)
        update_stage_model_provider(
            model,
            data,
            animation_element.frame,
            provider,
            animation_element.blend_weight if animation_element.blending else 1.0,
        )
    except StageModelError as error:
        raise StageRuntimeRangeError(str(error)) from error
    state.provider = provider
    state.provider_resource = model_ordinal
    state.provider_animation = animation_ordinal


@dataclass(slots=True)
class ModelNodeBehavior:
    type: int
    element_type: int
    settled: bool

    def construct(self, node: Any) -> None:
        if self.settled:
            node.flags &= ~0x200
        blend: StageBlend | None = None
        blend_error: str | None = None
        try:
            blend = stage_node_blend(
                node.record.flags,
                node.scene.graph.u32(node.record.offset + 12),
            )
        except ValueError as error:
            blend_error = str(error)
        texture = nth_element(node, TEXTURE_ELEMENT, 0)
        uv = nth_element(node, 402, 0)
        model = nth_element(node, MODEL_ELEMENT, 0)
        resources = _resource_ordinals(node, self.element_type)
        if self.type == MODEL_TYPE and isinstance(model, ModelElement) and model.count:
            resources = [model.ordinals[model.index]]
        state = StageModelState(
            resources=resources,
            model_selection=model.index if isinstance(model, ModelElement) else 0,
            blend=blend,
            blend_error=blend_error,
            material_uv_error=(
                "UV animation: not updated"
                if isinstance(uv, AnimationElement)
                and (
                    uv.count > 0
                    or (isinstance(texture, TextureElement) and texture.offset_changed)
                )
                else None
            ),
        )
        node.extension = state
        if (
            self.type == INSTANCED_TYPE
            and getattr(node.scene.options, "model", None) is not None
        ):
            try:
                _register_instance_group(node, state)
            except StageRuntimeRangeError as error:
                state.pose_error = str(error)
                node.scene.missing.add(f"model animation: {state.pose_error}")
        if isinstance(texture, TextureElement) and texture.slots is None:
            texture.slots = np.zeros(OFFSET_SLOTS * 2, dtype=np.float32)

    def update(self, node: Any) -> None:
        state = node.extension
        assert isinstance(state, StageModelState)
        if self.type == INSTANCED_TYPE:
            state.instance_joint_animation = state.instance_animation
        compute_world(node)
        apply_motions(node)
        if state.instance_group is not None:
            target = getattr(node.scene.options, "target_scene", None)
            parent = node.parent
            while parent is not None:
                reflection = stage_reflection_context(parent)
                if reflection is not None:
                    target = reflection
                    break
                parent = parent.parent
            if target is not None:
                state.instance_group["target_scene"] = target
            draw_index = getattr(node.scene.options, "draw_index", 0)
            state.instance_group["draw_mask"] = (
                1 << (0 if draw_index is None else draw_index)
            ) & 0x7FFFFFFF
            state.instance_group["light_group"] = stage_light_scope(node).group
        if self.type == MODEL_TYPE:
            element = nth_element(node, MODEL_ELEMENT, 0)
            if (
                isinstance(element, ModelElement)
                and element.index != state.model_selection
            ):
                state.model_selection = element.index
                state.resources = [element.ordinals[element.index]]
                state.provider = None
                state.provider_resource = None
                state.provider_animation = None
                state.pose_error = None
                state.pose_failure_animation = None
                state.material_uv = None
                state.material_uv_error = None
                state.texture_swaps.clear()
        animation_element = nth_element(node, 400, 0)
        selected_animation = (
            animation_element.ordinals[
                animation_element.index % animation_element.count
            ]
            if isinstance(animation_element, AnimationElement)
            and animation_element.count
            else None
        )
        if state.pose_error is None or (
            self.type == MODEL_TYPE
            and selected_animation != state.pose_failure_animation
        ):
            try:
                _update_model_provider(node, state)
                if self.type == INSTANCED_TYPE:
                    _register_instance_group(node, state)
                state.pose_error = None
                state.pose_failure_animation = None
            except StageRuntimeRangeError as error:
                state.pose_error = str(error)
                state.pose_failure_animation = selected_animation
                node.scene.missing.add(f"model animation: {state.pose_error}")
        try:
            apply_model_uv(node, state)
            state.material_uv_error = None
        except (StageRuntimeRangeError, ValueError) as error:
            state.material_uv = None
            state.material_uv_error = str(error)
            node.scene.missing.add(f"model UV animation: {state.material_uv_error}")
        diffuse = nth_element(node, COLOR_ELEMENT, 0)
        specular = nth_element(node, COLOR_ELEMENT, 1)
        if isinstance(diffuse, ColorElement) and diffuse.changed:
            state.diffuse = diffuse.color
        if isinstance(specular, ColorElement) and specular.changed:
            state.specular = specular.color

    def finish_step(self, scene: Any) -> None:
        if self.type != INSTANCED_TYPE:
            return
        groups = scene.class_state.get(_INSTANCE_GROUPS)
        if groups is None:
            return
        for group in groups["pending"]:
            group["sources"] = list(group["registered_sources"])
            group["ready"] = True
            group["fallback_provider"] = None
        groups["pending"].clear()

    def joint_index(self, node: Any, name: int) -> int:
        if self.type == INSTANCED_TYPE:
            return -1
        state = node.extension
        resolver = getattr(node.scene.options, "model", None)
        model = (
            resolver(state.resources[0])
            if state.resources and resolver is not None
            else None
        )
        if model is None or name < 0:
            return -1
        wanted = node.scene.graph.text(name)
        return next(
            (
                provider_index
                for provider_index, node_index in enumerate(stage_provider_nodes(model))
                if model.nodes[node_index].fields["_name"] == wanted
            ),
            -1,
        )

    def joint(self, node: Any, world: np.ndarray, index: int, name: int) -> bool:
        state = node.extension
        resolver = getattr(node.scene.options, "model", None)
        model = (
            resolver(state.resources[0])
            if state.resources and resolver is not None
            else None
        )
        if model is None:
            raise StageRuntimeRangeError("Stage model: joint of a node without a model")
        pose = None if self.type == INSTANCED_TYPE else stage_model_pose(node, model)
        providers = stage_provider_nodes(model)
        joint = providers[index] if 0 <= index < len(providers) else -1
        if joint < 0:
            if self.type == INSTANCED_TYPE:
                return False
            if index >= 0:
                return False
            wanted = "" if name < 0 else node.scene.graph.text(name)
            joint = next(
                (
                    provider
                    for provider in providers
                    if model.nodes[provider].fields["_name"] == wanted
                ),
                -1,
            )
        if joint < 0:
            return False
        if self.type == INSTANCED_TYPE:
            group = state.instance_group
            if group is None or not group["ready"]:
                rows = np.asarray(
                    (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0),
                    dtype=np.float32,
                )
            else:
                owner = (
                    _instance_owner(model, group) if group["flags"] & 0x100 else None
                )
                layout = owner["layout"] if owner is not None else None
                bone = -1
                if layout is not None:
                    for index, value in enumerate(layout.bones):
                        if value == joint:
                            bone = index
                if bone >= 0:
                    assert owner is not None
                    rows = np.zeros(12, dtype=np.float32)
                    animation = state.instance_joint_animation
                    resolve_animation = getattr(node.scene.options, "animation", None)
                    source = (
                        resolve_animation(animation["ordinal"])
                        if animation is not None and resolve_animation is not None
                        else None
                    )
                    clip = owner["clips"].get(source) if source else None
                    if clip is not None:
                        assert animation is not None
                        sample_instance_motion(clip, bone, animation["frame"], rows)
                        previous_ordinal = animation.get("previous_ordinal")
                        if (
                            previous_ordinal is not None
                            and previous_ordinal != animation["ordinal"]
                        ):
                            previous_source = (
                                resolve_animation(previous_ordinal)
                                if resolve_animation is not None
                                else None
                            )
                            previous_clip = (
                                owner["clips"].get(previous_source)
                                if previous_source
                                else None
                            )
                            if previous_clip is not None:
                                previous_rows = np.zeros(12, dtype=np.float32)
                                sample_instance_motion(
                                    previous_clip,
                                    bone,
                                    animation["previous_frame"],
                                    previous_rows,
                                )
                                blend_instance_motion(
                                    rows,
                                    previous_rows,
                                    animation.get("weight", 1.0),
                                    rows,
                                )
                    else:
                        assert layout is not None
                        rows[:] = layout.binds[bone]
                else:
                    animation = state.instance_joint_animation
                    if animation is None:
                        raise StageRuntimeRangeError(
                            "Stage animation: instanced joint is not initialized"
                        )
                    resolve_animation = getattr(node.scene.options, "animation", None)
                    source = (
                        resolve_animation(animation["ordinal"])
                        if resolve_animation is not None
                        else None
                    )
                    if not source:
                        ordinal = animation["ordinal"]
                        raise StageRuntimeRangeError(
                            f"Stage animation: missing instance resource {ordinal}"
                        )
                    provider = group[
                        "fallback_provider"
                    ] or create_stage_model_provider(model)
                    update_stage_model_provider(
                        model, source, animation["frame"], provider
                    )
                    group["fallback_provider"] = provider
                    rows = provider["pose"]["worlds"][joint]
        else:
            rows = (
                pose["worlds"][joint] if pose is not None else rest_pose(model)[joint]
            )
        columns = np.asarray(
            (
                rows[0],
                rows[4],
                rows[8],
                0.0,
                rows[1],
                rows[5],
                rows[9],
                0.0,
                rows[2],
                rows[6],
                rows[10],
                0.0,
                rows[3],
                rows[7],
                rows[11],
                1.0,
            ),
            dtype=np.float32,
        )
        output = np.empty(16, dtype=np.float32)
        multiply_affine(world, columns, output)
        world[:] = output
        return True


model_node = ModelNodeBehavior(MODEL_TYPE, MODEL_ELEMENT, True)
instanced_model_node = ModelNodeBehavior(INSTANCED_TYPE, INSTANCED_ELEMENT, False)


def stage_model_state(node: Any) -> StageModelState | None:
    if (
        node.record is not None
        and node.record.type in {MODEL_TYPE, INSTANCED_TYPE}
        and isinstance(node.extension, StageModelState)
    ):
        return node.extension
    return None


def stage_model_live(node: Any) -> bool:
    return stage_node_drawable(node)


__all__ = [
    "INSTANCED_TYPE",
    "MODEL_TYPE",
    "ModelNodeBehavior",
    "StageModelMaterialUv",
    "StageModelState",
    "StageTextureSwap",
    "bind_stage_instance_groups",
    "instanced_model_node",
    "model_node",
    "stage_instance_scenes",
    "stage_model_live",
    "stage_model_pose",
    "stage_model_state",
]
