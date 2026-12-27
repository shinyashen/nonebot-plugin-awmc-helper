"""Stage bloom、颜色分级、景深与抗锯齿节点的纯参数求值。"""

from __future__ import annotations

import json
import struct
from typing import Any
from dataclasses import dataclass

import numpy as np

from .stage_runtime import (
    NODE_VISIBLE,
    StageRuntimeRangeError,
    live_nodes,
    scene_state,
    apply_motions,
    compute_world,
)
from .stage_motion_math import f32
from .stage_nodes_basic import (
    KeyTrack,
    TrackKey,
    create_key_track,
    evaluate_key_track,
)

BLOOM_TYPE = 6001203
BLOOM2_TYPE = 6001213
DOF_TYPE = 6001208
MLAA_TYPE = 6001211
FXAA3_TYPE = 6001212
COLOR2_TYPE = 6001205
_COLOR2_PASS = 20
_BLOOM_PASS = 20
_PREVIEW_PASS = 20
_PREVIEW_DIVISOR = 4
_BLOOMS = "filters.bloom"
MLAA_DISTANCES = (9, 17, 33, 65, 129)


def _float_of(word: int) -> float:
    return struct.unpack("<f", struct.pack("<I", word & 0xFFFFFFFF))[0]


@dataclass(frozen=True, slots=True)
class StageBloomStar:
    rotation: float
    length: float
    two_pass: bool


def _blooms(scene: Any) -> dict[str, dict[str, Any]]:
    return scene_state(scene, _BLOOMS, dict)


def _bloom_key(node: Any) -> str:
    graph = node.scene.graph
    target = getattr(node.scene.options, "target_scene", None)
    if target is None:
        target = ""
    return json.dumps(
        [target, graph.text(graph.target(node.record.settings))],
        separators=(",", ":"),
    )


def bind_stage_blooms(scenes: tuple[Any, ...] | list[Any]) -> None:
    for scene in scenes:
        if _BLOOMS in scene.class_state:
            raise RuntimeError("Stage bloom: scenes were already initialized")
    if not scenes:
        return
    shared = _blooms(scenes[0])
    for scene in scenes[1:]:
        scene.class_state[_BLOOMS] = shared


def stage_bloom_identity(node: Any) -> Any:
    extension = node.extension
    return extension.get("entry", node) if isinstance(extension, dict) else node


def _key_track(
    keys: list[TrackKey],
    loop: bool,
    default: float | None = None,
) -> KeyTrack:
    if not keys and default is not None:
        keys = [
            TrackKey(
                0.0,
                np.asarray((default, 0.0, 0.0, 0.0), dtype=np.float32),
            )
        ]
    return create_key_track(keys, loop)


def read_bloom(node: Any) -> dict[str, Any]:
    graph = node.scene.graph
    at = node.record.settings
    if at is None:
        return {"unsupported": "bloom filter without settings"}
    pass_index = graph.u32(at + 8)
    if pass_index != _BLOOM_PASS:
        return {"unsupported": f"bloom filter pass {pass_index}"}
    if graph.u32(at + 4) == 0:
        return {"enabled": False}
    glow = graph.u32(at + 16) != 0
    star_count = graph.i32(at + 20)
    stars: list[StageBloomStar] | None = None
    if star_count < 0:
        count = graph.i32(at + 32)
        table = graph.pointer(at + 36) if count > 0 else None
        if count < 0 or (count > 0 and table is None):
            return {"unsupported": "bloom filter without a valid star table"}
        star_table = 0
        if count > 0:
            assert table is not None
            star_table = table
        stars = [
            StageBloomStar(
                graph.f32(star_table + index * 12),
                graph.f32(star_table + index * 12 + 4),
                graph.u32(star_table + index * 12 + 8) != 0,
            )
            for index in range(count)
        ]
    count = graph.i32(at + 24)
    table = graph.pointer(at + 28) if count > 0 else None
    if count < 0 or (count > 0 and table is None):
        return {"unsupported": "bloom filter without a valid key table"}
    key_table = 0
    if count > 0:
        assert table is not None
        key_table = table
    tracks_keys: list[list[TrackKey]] = [[] for _ in range(10)]
    scalar_words = (1, 2, 7, 8, 9, 10, 11, 12)
    for index in range(count):
        key = key_table + index * 17 * 4
        duration = graph.f32(key)

        def value(word: int) -> float:
            return graph.f32(key + word * 4)

        for track_index, word in enumerate(scalar_words):
            tracks_keys[track_index].append(
                TrackKey(
                    duration,
                    np.asarray((value(word), 0.0, 0.0, 0.0), dtype=np.float32),
                )
            )
        tracks_keys[8].append(
            TrackKey(
                duration,
                np.asarray((value(3), value(4), value(5), 0.0), dtype=np.float32),
            )
        )
        tracks_keys[9].append(
            TrackKey(
                duration,
                np.asarray(
                    (value(13), value(14), value(15), 0.0),
                    dtype=np.float32,
                ),
            )
        )
    loop = graph.u32(at + 12) != 0
    defaults = (
        1.0,
        1.0,
        1.0,
        45.0,
        1.0,
        1.0,
        _float_of(1068828616),
        1.0,
        0.0,
        0.0,
    )
    tracks = tuple(
        _key_track(keys, loop, defaults[index])
        for index, keys in enumerate(tracks_keys)
    )
    initial = {
        "glow": glow,
        "star_count": star_count,
        "stars": stars,
        "tracks": tracks,
    }
    return {
        "sampled_age": 0.0,
        "enabled": True,
        "bloom": evaluate_bloom(initial, 0.0),
        "tracks": tracks,
    }


def evaluate_bloom(state: dict[str, Any], age: float) -> dict[str, Any]:
    scratch = np.empty(4, dtype=np.float32)

    def value(index: int) -> float:
        return float(evaluate_key_track(state["tracks"][index], age, scratch)[0])

    color = np.empty(4, dtype=np.float32)
    star = np.empty(4, dtype=np.float32)
    evaluate_key_track(state["tracks"][8], age, color)
    evaluate_key_track(state["tracks"][9], age, star)
    return {
        "glow": state["glow"],
        "star_count": state["star_count"],
        "stars": state["stars"],
        "range": value(0),
        "intensity": value(1),
        "attenuation": value(2),
        "star_rotation": value(3),
        "star_range": value(4),
        "star_intensity": value(5),
        "star_length": value(6),
        "star_attenuation": value(7),
        "shift": color[:3].copy(),
        "star_shift": star[:3].copy(),
    }


@dataclass(slots=True)
class BloomNode:
    type: int = BLOOM_TYPE

    def construct(self, node: Any) -> None:
        node.flags |= NODE_VISIBLE
        state = read_bloom(node)
        if "unsupported" in state:
            node.scene.missing.add(f"node {BLOOM_TYPE}: {state['unsupported']}")
        node.extension = state
        if "unsupported" not in state:
            registry = _blooms(node.scene)
            key = _bloom_key(node)
            entry = registry.get(key)
            if entry is None:
                entry = {"owners": 0, "state": state}
                registry[key] = entry
            entry["owners"] += 1
            state["entry"] = entry
            entry["state"] = state

    def update(self, node: Any) -> None:
        compute_world(node)
        apply_motions(node)
        state = node.extension
        if "unsupported" not in state and state.get("enabled"):
            state["sampled_age"] = (
                node.controller.age if node.controller is not None else 0.0
            )
        entry = state.get("entry")
        if entry is not None:
            entry["state"] = state

    def dispose(self, node: Any) -> None:
        state = node.extension
        entry = state.get("entry") if isinstance(state, dict) else None
        if entry is not None:
            entry["owners"] -= 1
            if entry["owners"] == 0:
                _blooms(node.scene).pop(_bloom_key(node), None)


bloom_node = BloomNode()


def node_bloom(node: Any) -> dict[str, Any] | None:
    own = node.extension
    entry = own.get("entry")
    state = entry["state"] if entry is not None else own
    if "unsupported" in state or not state.get("enabled"):
        return None
    return (
        state["bloom"]
        if state["tracks"][0].total == 0.0
        else evaluate_bloom(
            {**state["bloom"], "tracks": state["tracks"]},
            state["sampled_age"],
        )
    )


def read_bloom2(node: Any) -> dict[str, Any]:
    graph = node.scene.graph
    at = node.record.settings
    if at is None:
        return {"unsupported": "bloom filter without settings"}
    if graph.u32(at + 4) == 0:
        return {"enabled": False}
    tone_mode = graph.i32(at + 20)
    if tone_mode < 0 or tone_mode > 4:
        return {"unsupported": f"bloom filter tone mode {tone_mode}"}
    star_count = graph.i32(at + 16)
    stars: list[StageBloomStar] | None = None
    if star_count < 0:
        count = graph.i32(at + 36)
        table = graph.pointer(at + 40) if count > 0 else None
        if count < 0 or (count > 0 and table is None):
            return {"unsupported": "bloom filter without a valid star table"}
        star_table = 0
        if count > 0:
            assert table is not None
            star_table = table
        stars = [
            StageBloomStar(
                graph.f32(star_table + index * 12),
                graph.f32(star_table + index * 12 + 4),
                graph.u32(star_table + index * 12 + 8) != 0,
            )
            for index in range(count)
        ]
    count = graph.i32(at + 28)
    keys_table = graph.pointer(at + 32) if count > 0 else None
    if keys_table is None:
        return {"unsupported": "bloom filter without key table"}
    key_lists: list[list[TrackKey]] = [[] for _ in range(23)]
    scalar_words = (
        1,
        2,
        3,
        4,
        9,
        20,
        21,
        22,
        23,
        24,
        25,
        26,
        27,
        28,
        29,
        10,
        11,
        12,
        13,
        14,
        15,
    )
    for index in range(count):
        key = keys_table + index * 30 * 4
        duration = graph.f32(key)

        def value(word: int) -> float:
            return graph.f32(key + word * 4)

        for track_index, word in enumerate(scalar_words):
            key_lists[track_index].append(
                TrackKey(
                    duration,
                    np.asarray((value(word), 0.0, 0.0, 0.0), dtype=np.float32),
                )
            )
        key_lists[21].append(
            TrackKey(
                duration,
                np.asarray((value(5), value(6), value(7), 0.0), dtype=np.float32),
            )
        )
        key_lists[22].append(
            TrackKey(
                duration,
                np.asarray(
                    (value(16), value(17), value(18), 0.0),
                    dtype=np.float32,
                ),
            )
        )
    loop = graph.u32(at + 12) != 0
    tracks = tuple(create_key_track(keys, loop) for keys in key_lists)
    initial = {
        "pass": graph.u32(at + 8),
        "tone_mode": tone_mode,
        "blue_shift": graph.u32(at + 24) != 0,
        "star_count": star_count,
        "stars": stars,
    }
    return {
        "enabled": True,
        "bloom": evaluate_bloom2({"bloom": initial, "tracks": tracks}, 0.0),
        "tracks": tracks,
        "sampled_age": 0.0,
    }


def evaluate_bloom2(state: dict[str, Any], age: float) -> dict[str, Any]:
    scratch = np.empty(4, dtype=np.float32)

    def value(index: int) -> float:
        return float(evaluate_key_track(state["tracks"][index], age, scratch)[0])

    star = np.empty(4, dtype=np.float32)
    bloom = np.empty(4, dtype=np.float32)
    evaluate_key_track(state["tracks"][22], age, star)
    evaluate_key_track(state["tracks"][21], age, bloom)
    initial = state["bloom"]
    return {
        "pass": initial["pass"],
        "tone_mode": initial["tone_mode"],
        "blue_shift": initial["blue_shift"],
        "star_count": initial["star_count"],
        "stars": initial["stars"],
        "star_rotation": value(15),
        "star_length": value(16),
        "star_retina_ratio": value(17),
        "star_range": value(18),
        "star_intensity": value(19),
        "star_offset": value(20),
        "star_shift": star[:3].copy(),
        "bloom_retina_ratio": value(0),
        "bloom_range": value(1),
        "bloom_level_range": value(2),
        "bloom_intensity": value(3),
        "bloom_offset": value(4),
        "bloom_shift": bloom[:3].copy(),
        "tone_retina_ratio": value(5),
        "tone_retina_speed": value(6),
        "tone_middle_gray": value(7),
        "shoulder_strength": value(8),
        "linear_strength": value(9),
        "linear_angle": value(10),
        "toe_strength": value(11),
        "toe_numerator": value(12),
        "toe_denominator": value(13),
        "white_point": value(14),
    }


@dataclass(slots=True)
class Bloom2Node:
    type: int = BLOOM2_TYPE

    def construct(self, node: Any) -> None:
        node.flags |= NODE_VISIBLE
        state = read_bloom2(node)
        if "unsupported" in state:
            node.scene.missing.add(f"node {BLOOM2_TYPE}: {state['unsupported']}")
        node.extension = state

    def update(self, node: Any) -> None:
        compute_world(node)
        apply_motions(node)
        state = node.extension
        if "unsupported" not in state and state.get("enabled"):
            state["sampled_age"] = (
                node.controller.age if node.controller is not None else 0.0
            )


bloom2_node = Bloom2Node()


def node_bloom2(node: Any) -> dict[str, Any] | None:
    state = node.extension
    if "unsupported" in state or not state.get("enabled"):
        return None
    return (
        state["bloom"]
        if state["tracks"][0].total == 0.0
        else evaluate_bloom2(state, state["sampled_age"])
    )


_DOF_DEFAULTS = (1000.0, 50.0, 0.0, 50.0, 0.0, 10000.0)


def read_dof(node: Any) -> dict[str, Any]:
    graph = node.scene.graph
    at = node.record.settings
    if at is None:
        return {"unsupported": "depth-of-field filter without settings"}
    if graph.u32(at + 4) == 0:
        return {"enabled": False}
    pass_index = graph.u32(at + 8)
    if pass_index != _PREVIEW_PASS:
        return {"unsupported": f"depth-of-field filter pass {pass_index}"}
    resolution = graph.i32(at + 24)
    if resolution + 1 != _PREVIEW_DIVISOR:
        return {"unsupported": f"depth-of-field filter resolution {resolution}"}
    count = graph.i32(at + 28)
    table = graph.pointer(at + 32)
    if count < 0 or (count > 0 and table is None):
        return {"unsupported": "depth-of-field filter without a valid key table"}
    keys: list[list[TrackKey]] = [[] for _ in range(6)]
    for index in range(count):
        key = table + index * 7 * 4
        duration = graph.f32(key)
        for track in range(6):
            keys[track].append(
                TrackKey(
                    duration,
                    np.asarray(
                        (graph.f32(key + 4 + track * 4), 0.0, 0.0, 0.0),
                        dtype=np.float32,
                    ),
                )
            )
    loop = graph.u32(at + 12) != 0
    return {
        "sampled_age": 0.0,
        "enabled": True,
        "pass": pass_index,
        "autofocus": graph.u32(at + 16) != 0,
        "focus_no_blur": graph.u32(at + 20) != 0,
        "divisor": resolution + 1,
        "tracks": tuple(
            _key_track(track, loop, _DOF_DEFAULTS[index])
            for index, track in enumerate(keys)
        ),
    }


def evaluate_dof(state: dict[str, Any], age: float) -> dict[str, Any]:
    scratch = np.empty(4, dtype=np.float32)
    return {
        "pass": state["pass"],
        "autofocus": state["autofocus"],
        "focus_no_blur": state["focus_no_blur"],
        "divisor": state["divisor"],
        "values": np.asarray(
            [evaluate_key_track(track, age, scratch)[0] for track in state["tracks"]],
            dtype=np.float32,
        ),
    }


@dataclass(slots=True)
class DofNode:
    type: int = DOF_TYPE

    def construct(self, node: Any) -> None:
        node.flags |= NODE_VISIBLE
        state = read_dof(node)
        if "unsupported" in state:
            node.scene.missing.add(f"node {DOF_TYPE}: {state['unsupported']}")
        node.extension = state

    def update(self, node: Any) -> None:
        compute_world(node)
        apply_motions(node)
        state = node.extension
        if "unsupported" not in state and state.get("enabled"):
            state["sampled_age"] = (
                node.controller.age if node.controller is not None else 0.0
            )


dof_node = DofNode()


def node_dof(node: Any) -> dict[str, Any] | None:
    state = node.extension
    if "unsupported" in state or not state.get("enabled"):
        return None
    return evaluate_dof(state, state["sampled_age"])


def read_mlaa(node: Any) -> dict[str, Any]:
    graph = node.scene.graph
    at = node.record.settings
    if at is None:
        return {"unsupported": "anti-aliasing filter without settings"}
    if graph.u32(at + 4) == 0:
        return {"enabled": False}
    edge_mode = graph.i32(at + 16)
    if edge_mode != 1:
        return {"unsupported": f"anti-aliasing filter with edge mode {edge_mode}"}
    selected_range = graph.i32(at + 20)
    if selected_range < 0 or selected_range >= len(MLAA_DISTANCES):
        return {
            "unsupported": f"anti-aliasing filter with search range {selected_range}"
        }
    count = graph.i32(at + 24)
    table = graph.pointer(at + 28)
    if count < 1 or table is None:
        return {"unsupported": "anti-aliasing filter without keys"}
    keys = [
        TrackKey(
            graph.f32(table + index * 8),
            np.asarray(
                (graph.f32(table + index * 8 + 4), 0.0, 0.0, 0.0),
                dtype=np.float32,
            ),
        )
        for index in range(count)
    ]
    return {
        "sampled_age": 0.0,
        "enabled": True,
        "pass": graph.u32(at + 8),
        "distance": MLAA_DISTANCES[selected_range],
        "threshold": create_key_track(keys, graph.u32(at + 12) != 0),
    }


@dataclass(slots=True)
class MlaaNode:
    type: int = MLAA_TYPE

    def construct(self, node: Any) -> None:
        node.flags |= NODE_VISIBLE
        state = read_mlaa(node)
        if "unsupported" in state:
            node.scene.missing.add(f"node {MLAA_TYPE}: {state['unsupported']}")
        node.extension = state

    def update(self, node: Any) -> None:
        compute_world(node)
        apply_motions(node)
        state = node.extension
        if "unsupported" not in state and state.get("enabled"):
            state["sampled_age"] = (
                node.controller.age if node.controller is not None else 0.0
            )


mlaa_node = MlaaNode()


def node_mlaa(node: Any) -> dict[str, Any] | None:
    state = node.extension
    if "unsupported" in state or not state.get("enabled"):
        return None
    threshold = evaluate_key_track(
        state["threshold"],
        state["sampled_age"],
        np.empty(4, dtype=np.float32),
    )[0]
    return {
        "pass": state["pass"],
        "distance": state["distance"],
        "threshold": threshold,
    }


def read_fxaa3(node: Any) -> dict[str, Any]:
    graph = node.scene.graph
    at = node.record.settings
    if at is None:
        return {"unsupported": "edge-smoothing filter without settings"}
    if graph.u32(at + 4) == 0:
        return {"enabled": False}
    return {
        "enabled": True,
        "fxaa3": {
            "pass": graph.u32(at + 8),
            "repeat": graph.u32(at + 12) != 0,
        },
    }


@dataclass(slots=True)
class Fxaa3Node:
    type: int = FXAA3_TYPE

    def construct(self, node: Any) -> None:
        node.flags |= NODE_VISIBLE
        state = read_fxaa3(node)
        if "unsupported" in state:
            node.scene.missing.add(f"node {FXAA3_TYPE}: {state['unsupported']}")
        node.extension = state

    def update(self, node: Any) -> None:
        compute_world(node)
        apply_motions(node)


fxaa3_node = Fxaa3Node()


def node_fxaa3(node: Any) -> dict[str, Any] | None:
    state = node.extension
    return (
        None if "unsupported" in state or not state.get("enabled") else state["fxaa3"]
    )


def read_color2(node: Any) -> dict[str, Any]:
    graph = node.scene.graph
    at = node.record.settings
    if at is None:
        return {"unsupported": "colour filter without settings"}
    enabled = graph.u32(at + 4) != 0
    pass_index = graph.u32(at + 8)
    if pass_index != _COLOR2_PASS:
        return {"unsupported": f"colour filter pass {pass_index}"}
    loop = graph.u32(at + 12) != 0
    count = graph.i32(at + 16)
    table = graph.pointer(at + 20)
    if count < 1 or table is None:
        return {"unsupported": "colour filter without keys"}
    color_keys: list[TrackKey] = []
    scalar_keys: list[list[TrackKey]] = [[] for _ in range(5)]
    colour_scale = f32(0.0039215689)
    for index in range(count):
        key = table + index * 7 * 4
        duration = graph.f32(key)
        packed = graph.u32(key + 4)
        color_keys.append(
            TrackKey(
                duration,
                np.asarray(
                    (
                        f32((packed & 255) * colour_scale),
                        f32(((packed >> 8) & 255) * colour_scale),
                        f32(((packed >> 16) & 255) * colour_scale),
                        f32(((packed >> 24) & 255) * colour_scale),
                    ),
                    dtype=np.float32,
                ),
            )
        )
        for scalar in range(5):
            scalar_keys[scalar].append(
                TrackKey(
                    duration,
                    np.asarray(
                        (graph.f32(key + 8 + scalar * 4), 0.0, 0.0, 0.0),
                        dtype=np.float32,
                    ),
                )
            )
    return {
        "sampled_age": 0.0,
        "enabled": enabled,
        "color": create_key_track(color_keys, loop),
        "scalars": tuple(create_key_track(keys, loop) for keys in scalar_keys),
    }


def evaluate_color2(state: dict[str, Any], age: float) -> dict[str, Any]:
    color = evaluate_key_track(state["color"], age, np.empty(4, dtype=np.float32))
    scratch = np.empty(4, dtype=np.float32)

    def value(index: int) -> float:
        return float(evaluate_key_track(state["scalars"][index], age, scratch)[0])

    saturation = value(0)
    brightness = value(1)
    contrast = value(2)
    gamma = value(3)
    power = value(4)
    return {
        "enabled": state["enabled"],
        "color_saturation": np.asarray(
            (color[0], color[1], color[2], saturation), dtype=np.float32
        ),
        "brightness_contrast_gamma_power": np.asarray(
            (f32(brightness - 0.5), contrast, gamma, power), dtype=np.float32
        ),
    }


@dataclass(slots=True)
class Color2Node:
    type: int = COLOR2_TYPE

    def construct(self, node: Any) -> None:
        node.flags |= NODE_VISIBLE
        state = read_color2(node)
        if "unsupported" in state:
            node.scene.missing.add(f"node {COLOR2_TYPE}: {state['unsupported']}")
        node.extension = state

    def update(self, node: Any) -> None:
        compute_world(node)
        apply_motions(node)
        state = node.extension
        if "unsupported" not in state:
            state["sampled_age"] = (
                node.controller.age if node.controller is not None else 0.0
            )


color2_node = Color2Node()


def stage_color2(scene: Any) -> dict[str, Any] | None:
    found: dict[str, Any] | None = None
    for node in live_nodes(scene):
        if node.record is None or node.record.type != COLOR2_TYPE:
            continue
        state = node.extension
        if "unsupported" in state:
            continue
        if found is not None:
            raise StageRuntimeRangeError("Stage filter: second colour filter")
        found = evaluate_color2(state, state["sampled_age"])
    return found


def stage_post_filters(
    scene: Any, nodes: list[Any] | None = None
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    colour_seen = False
    blooms_seen: set[int] = set()
    ordered_nodes = live_nodes(scene) if nodes is None else nodes
    for node in ordered_nodes:
        node_type = node.record.type if node.record is not None else -1
        if node_type == COLOR2_TYPE:
            state = node.extension
            if "unsupported" in state:
                continue
            if colour_seen:
                raise StageRuntimeRangeError("Stage filter: second colour filter")
            colour_seen = True
            if state["enabled"]:
                result.append(
                    {
                        "kind": "color2",
                        "pass": _COLOR2_PASS,
                        "color2": evaluate_color2(state, state["sampled_age"]),
                    }
                )
        elif node_type == BLOOM_TYPE:
            identity = id(stage_bloom_identity(node))
            if identity in blooms_seen:
                continue
            blooms_seen.add(identity)
            bloom = node_bloom(node)
            if bloom is not None:
                result.append({"kind": "bloom", "pass": _BLOOM_PASS, "bloom": bloom})
        elif node_type == BLOOM2_TYPE:
            bloom2 = node_bloom2(node)
            if bloom2 is not None:
                result.append(
                    {"kind": "bloom2", "pass": bloom2["pass"], "bloom2": bloom2}
                )
        elif node_type == MLAA_TYPE:
            mlaa = node_mlaa(node)
            if mlaa is not None:
                result.append({"kind": "mlaa", "pass": mlaa["pass"], "mlaa": mlaa})
        elif node_type == FXAA3_TYPE:
            fxaa3 = node_fxaa3(node)
            if fxaa3 is not None:
                result.append({"kind": "fxaa3", "pass": fxaa3["pass"], "fxaa3": fxaa3})
        elif node_type == DOF_TYPE:
            dof = node_dof(node)
            if dof is not None:
                result.append({"kind": "dof", "pass": dof["pass"], "dof": dof})
    return sorted(result, key=lambda item: item["pass"])


__all__ = [
    "BLOOM2_TYPE",
    "BLOOM_TYPE",
    "COLOR2_TYPE",
    "DOF_TYPE",
    "FXAA3_TYPE",
    "MLAA_DISTANCES",
    "MLAA_TYPE",
    "Bloom2Node",
    "BloomNode",
    "Color2Node",
    "DofNode",
    "Fxaa3Node",
    "MlaaNode",
    "StageBloomStar",
    "bind_stage_blooms",
    "bloom2_node",
    "bloom_node",
    "color2_node",
    "dof_node",
    "evaluate_bloom",
    "evaluate_bloom2",
    "evaluate_color2",
    "evaluate_dof",
    "fxaa3_node",
    "mlaa_node",
    "node_bloom",
    "node_bloom2",
    "node_dof",
    "node_fxaa3",
    "node_mlaa",
    "read_bloom",
    "read_bloom2",
    "read_color2",
    "read_dof",
    "read_fxaa3",
    "read_mlaa",
    "stage_bloom_identity",
    "stage_color2",
    "stage_post_filters",
]
