"""Stage 灯光、fog 与反射节点的纯状态求值。"""

from __future__ import annotations

import math
from typing import Any
from dataclasses import dataclass

import numpy as np

from .stage_runtime import (
    NODE_VISIBLE,
    StageRuntimeRangeError,
    scene_state,
    apply_motions,
    compute_world,
)
from .stage_elements import ColorElement, nth_element
from .stage_camera_math import FloatEnv, multiply_matrix
from .stage_motion_math import f32

AMBIENT_TYPE = 6001100
PARALLEL_TYPE = 6001101
POINT_TYPE = 6001102
FOG_TYPE = 6001104
HEMISPHERE_TYPE = 6001106
RIM_TYPE = 6001109
GROUP_TYPE = 6001011
MASK_TYPE = 6001012
REFLECTION_TYPE = 6001107
_FOG_NORMAL_MODE = 1
_FOG_DISTANCE_MODE = 2
_FOG_HEIGHT_MODE = 3
_MAX_PARALLEL = 3
_MAX_POINT = 3
_SCOPE_SLOTS = 10
_POINT_FALLOFF_FLOOR = f32(2.938735877055719e-39)
_FLOAT_MAX = 3.4028234663852886e38
_ENV = FloatEnv(fpcw=0x37F, mxcsr=0x1F80)

BASE_LIGHT_GROUPS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9)
FIELD_LIGHT_GROUPS = (31, 31, 31, 31, 31, 31, 31, 31, 31, 31)


@dataclass(frozen=True, slots=True)
class StageLightScope:
    group: int
    mask: int


def set_stage_light_parameter(node: Any, index: int, value: float) -> None:
    if index != 0:
        return
    owner = getattr(node, "extension", None)
    if owner is not None:
        owner.enabled = math.trunc(f32(value)) != 0


def light_color(packed: int) -> list[float]:
    scale = f32(1.0 / 255.0)
    alpha = f32(((packed & 0xFFFFFFFF) >> 24) * scale)
    inverse = f32(1.0 / max(alpha, f32(0.001)))
    return [
        f32(f32(((packed >> shift) & 255) * scale) * inverse) for shift in (0, 8, 16)
    ]


def parallel_direction(world: np.ndarray) -> list[float]:
    return [
        f32(f32(f32(world[row] + world[4 + row]) * 0.0) - f32(world[8 + row] * 1.0))
        for row in range(3)
    ]


def stage_fog_range(
    mode: int,
    near: float,
    end: float,
    density: float,
    floor: float,
) -> list[float]:
    high = f32(1.0 - density)
    low = f32(1.0 - floor)
    span = f32(end - near)
    if abs(span) < f32(0.001):
        span = f32(0.001)
    rise = f32(high - low) if mode == _FOG_DISTANCE_MODE else 1.0
    return [end, f32(rise / span), high, low]


def stage_fog_height(top: float, bottom: float, near: float, far: float) -> list[float]:
    span = f32(far - near)
    if abs(span) < f32(0.001):
        span = f32(0.001)
    return [top, bottom, far, f32(1.0 / span)]


def point_falloff_scale(start: float, end: float) -> float:
    span = f32(end - min(start, end))
    return _FLOAT_MAX if span <= _POINT_FALLOFF_FLOOR else f32(1.0 / span)


def light_reaches_group(mask: int, group: int) -> bool:
    return ((1 << (group & 31)) & (mask & 0xFFFFFFFF) & 0x7FFFFFFF) != 0


def stage_light_scope(node: Any) -> StageLightScope:
    chain: list[Any] = []
    current = node
    while current is not None:
        chain.append(current)
        current = current.parent
    groups = getattr(node.scene.options, "light_groups", None) or BASE_LIGHT_GROUPS
    group = groups[0]
    mask = 0
    for selected in groups:
        mask |= (1 << selected) & 0x7FFFFFFF
    graph = node.scene.graph
    for item in reversed(chain):
        record = item.record
        if record is None or record.settings is None:
            continue
        if record.type == GROUP_TYPE:
            slot = graph.u32(record.settings)
            if slot < _SCOPE_SLOTS:
                group = groups[slot]
        elif record.type == MASK_TYPE:
            selected = graph.u32(record.settings)
            mask = 0
            for slot in range(_SCOPE_SLOTS):
                if (selected >> slot) & 1:
                    mask |= (1 << groups[slot]) & 0x7FFFFFFF
    return StageLightScope(group, mask)


def stage_light_name(node: Any) -> str:
    graph = node.scene.graph
    name = graph.text(graph.target(node.record.settings))
    owner = getattr(node.scene.options, "unique_environment_owner", None)
    return name if owner is None else f"{owner}_{name}"


_LIGHTS = "lights.scene"


@dataclass(slots=True)
class LightEntry:
    owners: int
    value: dict[str, Any] | None = None
    rim_depth: dict[str, Any] | None = None


@dataclass(slots=True)
class LightOwner:
    key: str
    light: LightEntry
    enabled: bool


def _scene_lights(scene: Any) -> dict[str, LightEntry]:
    return scene_state(scene, _LIGHTS, dict)


def bind_stage_lighting(scenes: tuple[Any, ...] | list[Any]) -> None:
    for scene in scenes:
        if _LIGHTS in scene.class_state:
            raise RuntimeError("Stage lighting: scenes were already initialized")
    if not scenes:
        return
    shared = _scene_lights(scenes[0])
    for scene in scenes[1:]:
        scene.class_state[_LIGHTS] = shared


def _fog_settings(scene: Any, at: int | None) -> dict[str, float | int] | None:
    if at is None:
        return None
    graph = scene.graph
    return {
        "mode": graph.u32(at + 8),
        "near": graph.f32(at + 12),
        "end": graph.f32(at + 16),
        "density": graph.f32(at + 20),
        "floor": graph.f32(at + 24),
        "top": graph.f32(at + 28),
        "bottom": graph.f32(at + 32),
        "height_near": graph.f32(at + 36),
        "height_far": graph.f32(at + 40),
    }


def _color_of(node: Any, index: int) -> int:
    element = nth_element(node, 101, index)
    if not isinstance(element, ColorElement):
        raise StageRuntimeRangeError(f"Stage light: colour component {index}")
    return element.color


def _light_update(node: Any) -> None:
    compute_world(node)
    apply_motions(node)


def _publish_light(node: Any, owner: LightOwner) -> None:
    if not owner.enabled:
        owner.light.value = None
        return
    node_type = node.record.type
    graph = node.scene.graph
    at = node.record.settings
    mask = stage_light_scope(node).mask
    if node_type == AMBIENT_TYPE:
        owner.light.value = {
            "kind": "ambient",
            "mask": mask,
            "color": light_color(_color_of(node, 0)),
        }
    elif node_type == PARALLEL_TYPE:
        owner.light.value = {
            "kind": "parallel",
            "mask": mask,
            "direction": parallel_direction(node.world),
            "diffuse": [*light_color(_color_of(node, 0)), 1.0],
            "specular": [*light_color(_color_of(node, 1)), 1.0],
        }
    elif node_type == HEMISPHERE_TYPE:
        owner.light.value = {
            "kind": "hemisphere",
            "mask": mask,
            "direction": parallel_direction(node.world),
            "sky": light_color(_color_of(node, 0)),
            "ground": light_color(_color_of(node, 1)),
        }
    elif node_type == POINT_TYPE:
        start = graph.f32(at + 8)
        end = graph.f32(at + 12)
        owner.light.value = {
            "kind": "point",
            "mask": mask,
            "position": [
                float(node.world[12]),
                float(node.world[13]),
                float(node.world[14]),
                end,
            ],
            "diffuse": [
                *light_color(_color_of(node, 0)),
                point_falloff_scale(start, end),
            ],
            "specular": [*light_color(_color_of(node, 1)), 1.0],
        }
    elif node_type == RIM_TYPE:
        rim_mask = graph.u32(at + 20)
        owner.light.rim_depth = (
            {
                "scene": node.scene,
                "source": graph.text(graph.target(at + 24)),
                "min_diff": graph.f32(at + 28),
            }
            if rim_mask >= 3
            else None
        )
        owner.light.value = {
            "kind": "rim",
            "mask": mask,
            "mode": graph.u32(at + 8),
            "rim_mask": rim_mask,
            "depth_key": owner.key if rim_mask >= 3 else None,
            "direction": parallel_direction(node.world),
            "color_bias": [*light_color(_color_of(node, 0)), graph.f32(at + 16)],
            "offset": graph.f32(at + 12),
        }
    else:
        settings = _fog_settings(node.scene, at)
        assert settings is not None
        owner.light.value = {
            "kind": "fog",
            "mask": mask,
            "color": light_color(_color_of(node, 0)),
            "mode": settings["mode"],
            "range": stage_fog_range(
                int(settings["mode"]),
                float(settings["near"]),
                float(settings["end"]),
                float(settings["density"]),
                float(settings["floor"]),
            ),
            "height": stage_fog_height(
                float(settings["top"]),
                float(settings["bottom"]),
                float(settings["height_near"]),
                float(settings["height_far"]),
            ),
        }


@dataclass(slots=True)
class ScopeNode:
    type: int

    def construct(self, node: Any) -> None:
        node.flags |= NODE_VISIBLE
        if node.record.settings is None:
            node.scene.missing.add(f"node {self.type}: no settings")

    def update(self, node: Any) -> None:
        _light_update(node)


light_group_node = ScopeNode(GROUP_TYPE)
light_mask_node = ScopeNode(MASK_TYPE)


@dataclass(slots=True)
class LightNode:
    type: int
    validator: Any = None

    def set_parameter(self, node: Any, index: int, value: float) -> None:
        set_stage_light_parameter(node, index, value)

    def construct(self, node: Any) -> None:
        node.flags |= NODE_VISIBLE
        settings = node.record.settings
        if settings is None:
            node.scene.missing.add(f"node {self.type}: no settings")
            return
        if self.validator is not None and not self.validator(node):
            return
        graph = node.scene.graph
        key = f"{self.type}:{stage_light_name(node)}"
        lights = _scene_lights(node.scene)
        light = lights.get(key)
        if light is None:
            light = LightEntry(0)
            lights[key] = light
        light.owners += 1
        owner = LightOwner(key, light, graph.u32(settings + 4) != 0)
        node.extension = owner
        _publish_light(node, owner)

    def update(self, node: Any) -> None:
        _light_update(node)
        owner = node.extension
        if isinstance(owner, LightOwner):
            _publish_light(node, owner)

    def dispose(self, node: Any) -> None:
        owner = node.extension
        if isinstance(owner, LightOwner):
            owner.light.owners -= 1
            if owner.light.owners == 0:
                _scene_lights(node.scene).pop(owner.key, None)


def _validate_rim(node: Any) -> bool:
    graph = node.scene.graph
    at = node.record.settings
    mode = graph.u32(at + 8)
    mask = graph.u32(at + 20)
    if mode <= 3 and mask <= 4:
        return True
    node.scene.missing.add(f"node {RIM_TYPE}: rim mode {mode} mask {mask}")
    return False


def _validate_fog(node: Any) -> bool:
    settings = _fog_settings(node.scene, node.record.settings)
    if settings is not None and int(settings["mode"]) in {
        _FOG_NORMAL_MODE,
        _FOG_DISTANCE_MODE,
        _FOG_HEIGHT_MODE,
    }:
        return True
    mode = int(settings["mode"]) if settings is not None else -1
    node.scene.missing.add(f"node {FOG_TYPE}: fog mode {mode}")
    return False


ambient_light_node = LightNode(AMBIENT_TYPE)
parallel_light_node = LightNode(PARALLEL_TYPE)
point_light_node = LightNode(POINT_TYPE)
hemisphere_light_node = LightNode(HEMISPHERE_TYPE)
rim_light_node = LightNode(RIM_TYPE, _validate_rim)
fog_light_node = LightNode(FOG_TYPE, _validate_fog)


def stage_lighting(scene: Any) -> dict[str, list[dict[str, Any]]]:
    return {
        "lights": [
            light.value
            for light in _scene_lights(scene).values()
            if light.value is not None
        ]
    }


def stage_rim_depth_scenes(scene: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for key, entry in _scene_lights(scene).items():
        if (
            entry.value is not None
            and entry.value.get("kind") == "rim"
            and entry.rim_depth is not None
        ):
            result.append({"key": key, "light": entry.value, **entry.rim_depth})
    return result


_LIGHT_TYPE_ID = {
    "ambient": 0xEB7D358D,
    "hemisphere": 0x06FE71C2,
    "parallel": 0x03C73C1E,
    "point": 0xD9B8A319,
    "rim": 0x5EB5B73B,
    "fog": 0x00A09E3E,
}


def sort_stage_lights(
    lights: list[dict[str, Any]], initial_budget: int | None = None
) -> None:
    """按上游原生 quicksort/heapsort 规则原地排序灯光条目。"""
    budget = len(lights) if initial_budget is None else initial_budget

    def less(first: dict[str, Any], second: dict[str, Any]) -> bool:
        return _LIGHT_TYPE_ID[first["kind"]] < _LIGHT_TYPE_ID[second["kind"]]

    def swap(first: int, second: int) -> None:
        lights[first], lights[second] = lights[second], lights[first]

    def median(first: int, middle: int, last: int) -> None:
        if less(lights[middle], lights[first]):
            swap(middle, first)
        if less(lights[last], lights[middle]):
            swap(last, middle)
            if less(lights[middle], lights[first]):
                swap(middle, first)

    def partition(first: int, last: int) -> tuple[int, int]:
        middle = first + (last - first) // 2
        if last - first - 1 > 40:
            step = (last - first) // 8
            median(first, first + step, first + step * 2)
            median(middle - step, middle, middle + step)
            median(last - 1 - step * 2, last - 1 - step, last - 1)
            median(first + step, middle, last - 1 - step)
        else:
            median(first, middle, last - 1)
        pivot_first = middle
        pivot_last = middle + 1
        while (
            first < pivot_first
            and not less(lights[pivot_first - 1], lights[pivot_first])
            and not less(lights[pivot_first], lights[pivot_first - 1])
        ):
            pivot_first -= 1
        while (
            pivot_last < last
            and not less(lights[pivot_last], lights[pivot_first])
            and not less(lights[pivot_first], lights[pivot_last])
        ):
            pivot_last += 1
        upper = pivot_last
        lower = pivot_first
        while True:
            while upper < last:
                if less(lights[pivot_first], lights[upper]):
                    upper += 1
                    continue
                if less(lights[upper], lights[pivot_first]):
                    break
                if pivot_last != upper:
                    swap(pivot_last, upper)
                pivot_last += 1
                upper += 1
            while first < lower:
                previous = lower - 1
                if less(lights[previous], lights[pivot_first]):
                    lower -= 1
                    continue
                if less(lights[pivot_first], lights[previous]):
                    break
                pivot_first -= 1
                if pivot_first != previous:
                    swap(pivot_first, previous)
                lower -= 1
            if lower == first and upper == last:
                return pivot_first, pivot_last
            if lower == first:
                if pivot_last != upper:
                    swap(pivot_first, pivot_last)
                pivot_last += 1
                swap(pivot_first, upper)
                pivot_first += 1
                upper += 1
            elif upper == last:
                lower -= 1
                pivot_first -= 1
                if lower != pivot_first:
                    swap(lower, pivot_first)
                pivot_last -= 1
                swap(pivot_first, pivot_last)
            else:
                swap(upper, lower)
                upper += 1
                lower -= 1

    def sort_heap(first: int, last: int) -> None:
        def adjust(root: int, count: int, value: dict[str, Any]) -> None:
            start = root
            bottom = (count - 1) // 2
            while root < bottom:
                right = root * 2 + 2
                child = (
                    right - 1
                    if less(lights[first + right], lights[first + right - 1])
                    else right
                )
                lights[first + root] = lights[first + child]
                root = child
            if root == bottom and count % 2 == 0:
                lights[first + root] = lights[first + count - 1]
                root = count - 1
            while root > start:
                parent = (root - 1) // 2
                if not less(lights[first + parent], value):
                    break
                lights[first + root] = lights[first + parent]
                root = parent
            lights[first + root] = value

        count = last - first
        for root in range(count // 2 - 1, -1, -1):
            adjust(root, count, lights[first + root])
        size = count
        while size > 1:
            size -= 1
            value = lights[first + size]
            lights[first + size] = lights[first]
            adjust(0, size, value)

    def sort_entries(start: int, end: int, ideal: int) -> None:
        first = start
        last = end
        while last - first > 32:
            if ideal <= 0:
                sort_heap(first, last)
                return
            low, high = partition(first, last)
            ideal = ideal // 2 + ideal // 4
            if low - first < last - high:
                sort_entries(first, low, ideal)
                first = high
            else:
                sort_entries(high, last, ideal)
                last = low
        for index in range(first + 1, last):
            value = lights[index]
            at = index
            while at > first and less(value, lights[at - 1]):
                lights[at] = lights[at - 1]
                at -= 1
            lights[at] = value

    sort_entries(0, len(lights), budget)


def lighting_for_group(
    lighting: dict[str, Any],
    group: int,
    pass_index: int = 0,
    material_lights: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    ambient: list[float] | None = None
    hemisphere: dict[str, Any] | None = None
    ambient_count = 0
    hemisphere_count = 0
    rim: dict[str, Any] | None = None
    fog: dict[str, Any] | None = None
    parallel: list[dict[str, Any]] = []
    point: list[dict[str, Any]] = []
    ordered = [
        dict(light)
        for light in lighting["lights"]
        if light_reaches_group(light["mask"], group)
    ]
    scene_passes = lighting.get("scene_passes")
    if scene_passes is not None and pass_index in scene_passes:
        ordered.extend(dict(light) for light in scene_passes[pass_index])
    if material_lights:
        ordered.extend(dict(light) for light in material_lights)
    sort_stage_lights(ordered)
    for light in ordered:
        kind = light["kind"]
        if kind == "ambient":
            ambient_count += 1
            ambient = light["color"]
        elif kind == "hemisphere":
            hemisphere_count += 1
            hemisphere = light
        elif kind == "rim":
            if rim is None:
                rim = light
            else:
                merged = dict(light)
                merged["mode"] = max(rim["mode"], light["mode"])
                merged["rim_mask"] = max(rim["rim_mask"], light["rim_mask"])
                merged["depth_key"] = light.get("depth_key") or rim.get("depth_key")
                rim = merged
        elif kind == "fog":
            if fog is None:
                fog = light
            else:
                merged = dict(light)
                merged["mode"] = max(fog["mode"], light["mode"])
                fog = merged
        elif kind == "parallel":
            if len(parallel) < _MAX_PARALLEL:
                parallel.append(light)
        elif kind == "point":
            if len(point) < _MAX_POINT:
                point.append(light)
    return {
        "ambient": ambient if ambient_count % 2 else None,
        "hemisphere": hemisphere if hemisphere_count % 2 else None,
        "parallel": parallel,
        "point": point,
        "rim": rim,
        "fog": fog,
    }


_REFLECTION_STATE = "reflection"


@dataclass(slots=True)
class ReflectionLight:
    owners: int
    value: dict[str, Any] | None = None


@dataclass(slots=True)
class ReflectionOwner:
    name: str
    light: ReflectionLight
    enabled: bool
    local_context: bool


def _reflections(scene: Any) -> dict[str, ReflectionLight]:
    return scene_state(scene, _REFLECTION_STATE, dict)


def bind_stage_reflections(scenes: tuple[Any, ...] | list[Any]) -> None:
    for scene in scenes:
        if _REFLECTION_STATE in scene.class_state:
            raise RuntimeError("Stage reflection: scenes were already initialized")
    if not scenes:
        return
    shared = _reflections(scenes[0])
    for scene in scenes[1:]:
        scene.class_state[_REFLECTION_STATE] = shared


def reflection_plane(world: np.ndarray) -> np.ndarray:
    x, y, z = parallel_direction(world)
    dot = f32(f32(f32(world[13] * y) + f32(world[12] * x)) + f32(world[14] * z))
    return np.asarray((x, y, z, -dot), dtype=np.float32)


def reflection_matrix(plane: np.ndarray) -> np.ndarray:
    x, y, z, w = (float(value) for value in plane)
    x2 = f32(x * -2.0)
    y2 = f32(y * -2.0)
    z2 = f32(z * -2.0)
    return np.asarray(
        (
            f32(1.0 - f32(f32(x + x) * x)),
            f32(x2 * y),
            f32(x2 * z),
            f32(w * x2),
            f32(y2 * x),
            f32(1.0 - f32(f32(y + y) * y)),
            f32(y2 * z),
            f32(w * y2),
            f32(z2 * x),
            f32(z2 * y),
            f32(1.0 - f32(f32(z + z) * z)),
            f32(w * z2),
            0.0,
            0.0,
            0.0,
            1.0,
        ),
        dtype=np.float32,
    )


def reflected_view_projection(
    projection: np.ndarray, view: np.ndarray, plane: np.ndarray
) -> np.ndarray:
    return multiply_matrix(
        projection,
        multiply_matrix(view, reflection_matrix(plane), _ENV),
        _ENV,
    )


def reflection_render_camera(
    camera: dict[str, Any],
    cull_projection: np.ndarray,
    plane: np.ndarray,
) -> dict[str, Any]:
    return {
        **camera,
        "view_projection": reflected_view_projection(
            camera["projection"], camera["view"], plane
        ),
        "cull_view_projection": reflected_view_projection(
            cull_projection, camera["view"], plane
        ),
    }


def reflection_settings_error(graph: Any, at: int | None) -> str | None:
    if at is None:
        return "missing settings"
    size_mode = graph.u32(at + 12)
    signed = size_mode - 0x100000000 if size_mode & 0x80000000 else size_mode
    if signed < 0 or not math.isfinite(graph.f32(at + 24)):
        return "reflection settings"
    return None


def _publish_reflection(node: Any, owner: ReflectionOwner) -> None:
    graph = node.scene.graph
    settings = node.record.settings
    color = nth_element(node, 101, 0)
    assert isinstance(color, ColorElement)
    source_draw_index = getattr(node.scene.options, "draw_index", 0)
    if source_draw_index is None:
        source_draw_index = 0
    draw_index = graph.i32(settings + 8)
    owner.light.value = (
        None
        if not owner.enabled
        else {
            "key": owner.name,
            "source_draw_index": source_draw_index,
            "draw_index": (source_draw_index if draw_index < 0 else draw_index),
            "plane": reflection_plane(node.world),
            "color": light_color(color.color),
            "mask": stage_light_scope(node).mask,
            "size_mode": graph.u32(settings + 12),
            "width": graph.i32(settings + 16),
            "height": graph.i32(settings + 20),
            "refractive": graph.f32(settings + 24),
            "request_hdr": graph.u32(settings + 28) != 0,
            "clip_plane": graph.u32(settings + 36) != 0,
        }
    )


@dataclass(slots=True)
class ReflectionNode:
    type: int = REFLECTION_TYPE

    def set_parameter(self, node: Any, index: int, value: float) -> None:
        set_stage_light_parameter(node, index, value)

    def construct(self, node: Any) -> None:
        error = reflection_settings_error(node.scene.graph, node.record.settings)
        if error is not None:
            node.scene.missing.add(f"node {REFLECTION_TYPE}: {error}")
        color = nth_element(node, 101, 0)
        if not isinstance(color, ColorElement):
            node.scene.missing.add(f"node {REFLECTION_TYPE}: missing colour")
        if error is not None or not isinstance(color, ColorElement):
            return
        graph = node.scene.graph
        settings = node.record.settings
        name = stage_light_name(node)
        reflections = _reflections(node.scene)
        light = reflections.get(name)
        if light is None:
            light = ReflectionLight(0)
            reflections[name] = light
        light.owners += 1
        local_context = graph.u32(settings + 32) != 0
        if local_context:
            node.flags &= ~0xA00
        owner = ReflectionOwner(
            name=name,
            light=light,
            enabled=graph.u32(settings + 4) != 0,
            local_context=local_context,
        )
        node.extension = owner
        _publish_reflection(node, owner)

    def update(self, node: Any) -> None:
        compute_world(node)
        apply_motions(node)
        owner = node.extension
        if isinstance(owner, ReflectionOwner):
            _publish_reflection(node, owner)

    def dispose(self, node: Any) -> None:
        owner = node.extension
        if isinstance(owner, ReflectionOwner):
            owner.light.owners -= 1
            if owner.light.owners == 0:
                _reflections(node.scene).pop(owner.name, None)


reflection_node = ReflectionNode()


def stage_reflection_context(node: Any) -> str | None:
    if node.record is None or node.record.type != REFLECTION_TYPE:
        return None
    owner = node.extension
    return (
        owner.name
        if isinstance(owner, ReflectionOwner) and owner.local_context
        else None
    )


def stage_reflections(scene: Any) -> list[dict[str, Any]]:
    return [
        entry.value for entry in _reflections(scene).values() if entry.value is not None
    ]


def stage_reflection(scene: Any, group: int | None = None) -> dict[str, Any] | None:
    selected: dict[str, Any] | None = None
    for light in stage_reflections(scene):
        if group is None or light_reaches_group(light["mask"], group):
            selected = light
    return selected


def stage_reflection_keys(scene: Any) -> list[str]:
    return list(_reflections(scene))


def stage_reflection_scenes(
    light: dict[str, Any], scenes: tuple[Any, ...] | list[Any]
) -> tuple[Any, Any]:
    def resolve(index: int) -> Any:
        for scene in scenes:
            draw_index = getattr(scene.options, "draw_index", 0)
            if (0 if draw_index is None else draw_index) == index:
                return scene
        raise StageRuntimeRangeError(
            f"Stage reflection: unavailable draw index {index}"
        )

    return (
        resolve(int(light["source_draw_index"])),
        resolve(int(light["draw_index"])),
    )


__all__ = [
    "AMBIENT_TYPE",
    "BASE_LIGHT_GROUPS",
    "FIELD_LIGHT_GROUPS",
    "FOG_TYPE",
    "GROUP_TYPE",
    "HEMISPHERE_TYPE",
    "MASK_TYPE",
    "PARALLEL_TYPE",
    "POINT_TYPE",
    "REFLECTION_TYPE",
    "RIM_TYPE",
    "ScopeNode",
    "StageLightScope",
    "ambient_light_node",
    "bind_stage_lighting",
    "bind_stage_reflections",
    "fog_light_node",
    "hemisphere_light_node",
    "light_color",
    "light_group_node",
    "light_mask_node",
    "light_reaches_group",
    "lighting_for_group",
    "parallel_direction",
    "parallel_light_node",
    "point_falloff_scale",
    "point_light_node",
    "reflected_view_projection",
    "reflection_matrix",
    "reflection_node",
    "reflection_plane",
    "reflection_render_camera",
    "reflection_settings_error",
    "rim_light_node",
    "set_stage_light_parameter",
    "sort_stage_lights",
    "stage_fog_height",
    "stage_fog_range",
    "stage_light_name",
    "stage_light_scope",
    "stage_lighting",
    "stage_reflection",
    "stage_reflection_context",
    "stage_reflection_keys",
    "stage_reflection_scenes",
    "stage_reflections",
    "stage_rim_depth_scenes",
]
