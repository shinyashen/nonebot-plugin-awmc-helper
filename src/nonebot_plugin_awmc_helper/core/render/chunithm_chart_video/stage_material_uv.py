"""Stage 模型的材质 UV 动画绑定、参数单元与更新语义。"""

from __future__ import annotations

import math
from typing import Any, NoReturn
from dataclasses import dataclass

import numpy as np

from .uv_animation import UvAnimation, sample_uv_track, read_uv_animation
from .stage_runtime import StageRuntimeRangeError
from .stage_elements import AnimationElement, nth_element
from .stage_motions_fx import stage_uv_offsets
from .stage_motion_math import f32

UV_SLOTS = 14
FLOATS_PER_SLOT = 4
_OTHER_SLOT = 5
_CHANNELS = {
    "UV0": 0,
    "UV1": 1,
    "Specular": 2,
    "Normal": 3,
    "Incandescence": 4,
    "Others": 5,
}
_ROLES = {
    "none": 0,
    "base": 0,
    "bump": 0,
    "specular": 2,
    "normal": 3,
    "incandescence": 4,
    "environment": 5,
    "texture_lighting": 5,
    "ex0": 6,
    "ex1": 7,
    "ex2": 8,
    "ex3": 9,
    "ex4": 10,
    "ex5": 11,
    "ex6": 12,
    "ex7": 13,
}


def _fail(message: str) -> NoReturn:
    raise StageRuntimeRangeError(message)


@dataclass(frozen=True, slots=True)
class StageUvDraw:
    shape: Any


@dataclass(frozen=True, slots=True)
class StageUvBinding:
    parameters: tuple[int, ...]
    tracks_by_draw: tuple[tuple[int, ...], ...]


def bind_stage_material_uv(
    animation: UvAnimation, draws: list[StageUvDraw] | tuple[StageUvDraw, ...]
) -> StageUvBinding:
    parameters: list[int] = []
    for track in animation.tracks:
        if not track.material_name or not track.texture_name:
            _fail("Stage UV binding: empty track identity")
        if track.channel not in _CHANNELS:
            _fail("Stage UV binding: unsupported track channel")
        parameters.append(_CHANNELS[track.channel])
    names: list[str] = []
    for draw in draws:
        state = draw.shape.state
        name = state.get("_name") if isinstance(state, dict) else None
        if not isinstance(name, str) or not name:
            _fail("Stage UV binding: missing material name")
        names.append(name)
    for track_index, track in enumerate(animation.tracks):
        if track.channel != "Others":
            continue
        texture_name = track.texture_name.replace("_dds", "")
        for draw_index, draw in enumerate(draws):
            if names[draw_index] != track.material_name:
                continue
            for binding in draw.shape.textures:
                name = binding.texture.get("_name")
                role = binding.texture.get("_textureType")
                if not isinstance(name, str) or not name or not isinstance(role, str):
                    _fail("Stage UV binding: missing texture identity")
                if name != texture_name:
                    continue
                parameters[track_index] = _ROLES.get(role, _OTHER_SLOT)
                break
    tracks_by_draw = tuple(
        tuple(
            index
            for index, track in enumerate(animation.tracks)
            if name == track.material_name
        )
        for name in names
    )
    return StageUvBinding(tuple(parameters), tracks_by_draw)


class StageMaterialUvState:
    def __init__(self, draws: int) -> None:
        if type(draws) is not int or abs(draws) > 2**53 - 1 or draws < 0:
            _fail("Stage UV state: invalid draw count")
        self.values = [
            np.zeros(UV_SLOTS * FLOATS_PER_SLOT, dtype=np.float32) for _ in range(draws)
        ]
        self.masks = np.zeros(draws, dtype=np.uint16)
        self.offsets_published = False

    def publish_offsets(self, offsets: Any) -> None:
        if len(offsets) != UV_SLOTS * 2:
            _fail("Stage UV state: invalid texture slot count")
        self.offsets_published = True
        for draw in range(len(self.values)):
            values = self.values[draw]
            for slot in range(UV_SLOTS):
                at = slot * FLOATS_PER_SLOT
                values[at] = offsets[slot * 2]
                values[at + 1] = offsets[slot * 2 + 1]
                values[at + 2] = 1.0
                values[at + 3] = 1.0
            self.masks[draw] = (1 << UV_SLOTS) - 1

    def apply(
        self, animation: UvAnimation, binding: StageUvBinding, frame: float
    ) -> None:
        if len(binding.parameters) != len(animation.tracks) or len(
            binding.tracks_by_draw
        ) != len(self.values):
            _fail("Stage UV state: binding dimensions do not match")
        for slot in binding.parameters:
            if type(slot) is not int or slot < 0 or slot >= UV_SLOTS:
                _fail("Stage UV state: invalid bound parameter")
        for tracks in binding.tracks_by_draw:
            for index in tracks:
                if (
                    type(index) is not int
                    or index < 0
                    or index >= len(animation.tracks)
                ):
                    _fail("Stage UV state: invalid bound track")
        samples = np.zeros(
            len(animation.tracks) * FLOATS_PER_SLOT,
            dtype=np.float32,
        )
        for index, track in enumerate(animation.tracks):
            sample = sample_uv_track(track, frame)
            samples[index * 4 : index * 4 + 4] = sample
        for draw, tracks in enumerate(binding.tracks_by_draw):
            for index in tracks:
                slot = binding.parameters[index]
                start = index * FLOATS_PER_SLOT
                self.values[draw][
                    slot * FLOATS_PER_SLOT : (slot + 1) * FLOATS_PER_SLOT
                ] = samples[start : start + FLOATS_PER_SLOT]
                self.masks[draw] |= 1 << slot

    def parameter(self, draw: int, slot: int) -> np.ndarray | None:
        if (
            type(draw) is not int
            or draw < 0
            or draw >= len(self.values)
            or type(slot) is not int
            or slot < 0
            or slot >= UV_SLOTS
        ):
            _fail("Stage UV state: invalid parameter")
        start = slot * FLOATS_PER_SLOT
        return (
            self.values[draw][start : start + FLOATS_PER_SLOT]
            if self.masks[draw] & (1 << slot)
            else None
        )


_MATERIAL_CACHE: dict[bytes, UvAnimation] = {}


def _material_animation(resolve: Any, ordinal: int) -> UvAnimation:
    data = resolve(ordinal)
    if not data:
        _fail("UV animation: missing resource")
    animation = _MATERIAL_CACHE.get(data)
    if animation is None:
        animation = read_uv_animation(data, shared=True)
        _MATERIAL_CACHE[data] = animation
    return animation


def _quantize_instance_uv(values: Any) -> np.ndarray:
    def byte_word(value: float, index: int) -> float:
        scaled = f32(value * 254.0)
        biased = f32(scaled + 65535.0) if index < 2 else scaled
        truncated = (
            math.trunc(biased)
            if math.isfinite(biased) and -2147483648 <= biased < 2147483648
            else -2147483648
        )
        remainder = int(math.fmod(truncated, 255))
        return f32(max(0, min(255, remainder)) / 255.0)

    return np.asarray(
        [byte_word(float(values[index]), index) for index in range(4)],
        dtype=np.float32,
    )


def _apply_instance_uv(
    node: Any,
    state: Any,
    element: AnimationElement | None,
    offsets: np.ndarray | None,
) -> None:
    if node.record.settings is None:
        _fail("UV animation: instanced settings are missing")
    if (
        not (element is not None and element.count)
        and offsets is None
        and state.material_uv is None
        and state.instance_uv is None
    ):
        if len(state.resources) == 1:
            state.instance_uv = np.asarray((0.0, 0.0, 1.0, 1.0), dtype=np.float32)
        return
    flags = node.scene.graph.u32(node.record.settings)
    if len(state.resources) != 1:
        _fail("UV animation: instanced model resource selection is not supported")
    record = state.instance_uv
    if record is None:
        record = np.asarray((0.0, 0.0, 1.0, 1.0), dtype=np.float32)
        state.instance_uv = record
    if offsets is not None:
        for index in range(2):
            value = f32(offsets[26 + index] * 255.0)
            truncated = (
                math.trunc(value)
                if math.isfinite(value) and -2147483648 <= value < 2147483648
                else -2147483648
            )
            record[index] = f32((truncated & 0xFF) / 255.0)
        record[2] = 1.0
        record[3] = 1.0
    if (flags & 0x20) == 0:
        if element is not None and element.count:
            _fail("UV animation: instanced UV provider is disabled")
        state.material_uv = None
        return
    if element is None or not element.count:
        state.material_uv = None
        return
    resolve_animation = getattr(node.scene.options, "animation", None)
    resolve_model = getattr(node.scene.options, "model", None)
    if resolve_animation is None:
        _fail("UV animation: animation resolver is missing")
    if resolve_model is None:
        _fail("UV animation: model resolver is missing")
    model = resolve_model(state.resources[0])
    if model is None:
        _fail(f"UV animation: missing model {state.resources[0]}")
    if any(len(shape.node_refs) != 1 for shape in model.shapes):
        _fail("UV animation: draw order is not a single-node shape vector")
    ordinal = element.ordinals[element.index % element.count]
    uv = state.material_uv
    if uv is not None and uv["resources"][0] != state.resources[0]:
        _fail("UV animation: instanced model switching is not supported")
    if uv is None:
        uv = {
            "resources": list(state.resources),
            "cells": StageMaterialUvState(len(model.shapes)),
            "selected": ordinal,
            "binding": None,
            "instance_frame": 0.0,
        }
        state.material_uv = uv
    animation = _material_animation(resolve_animation, uv["selected"])
    active = [
        any(curve is not None for curve in track.curves) for track in animation.tracks
    ]
    group = state.instance_group
    if uv["binding"] is None:
        uv["binding"] = bind_stage_material_uv(
            animation,
            [StageUvDraw(shape) for shape in model.shapes],
        )
        if group is not None and model.shapes:
            group["uv_features"] = np.asarray(
                [
                    any(
                        active[index] and uv["binding"].parameters[index] == 0
                        for index in tracks
                    )
                    for tracks in uv["binding"].tracks_by_draw
                ],
                dtype=np.uint8,
            )
    frame = min(
        max(float(uv["instance_frame"]), 0.0),
        float(animation.frame_count - 1),
    )
    if not math.isfinite(frame) or not math.isfinite(element.frame):
        _fail("UV animation: non-finite instance frame")
    if uv["selected"] != ordinal:
        uv["selected"] = ordinal
        uv["binding"] = None
    else:
        for tracks in uv["binding"].tracks_by_draw:
            for index in tracks:
                if not active[index] or uv["binding"].parameters[index] != 0:
                    continue
                sample = sample_uv_track(animation.tracks[index], frame)
                record[:] = _quantize_instance_uv(sample)
    uv["instance_frame"] = element.frame


def apply_model_uv(node: Any, state: Any) -> None:
    candidate = nth_element(node, 402, 0)
    element = candidate if isinstance(candidate, AnimationElement) else None
    resolve_animation = getattr(node.scene.options, "animation", None)
    resolve_model = getattr(node.scene.options, "model", None)
    offsets = stage_uv_offsets(node)
    if node.record is not None and node.record.type == 6001010:
        _apply_instance_uv(node, state, element, offsets)
        return
    state.uv_offsets = offsets
    if (
        not (element is not None and element.count)
        and state.material_uv is None
        and offsets is None
    ):
        return
    if element is not None and element.count and resolve_animation is None:
        _fail("UV animation: animation resolver is missing")
    if resolve_model is None:
        _fail("UV animation: model resolver is missing")
    if len(state.resources) == 0:
        _fail("UV animation: model resource list is empty")
    uv = state.material_uv
    if uv is None or uv["resources"] != list(state.resources):
        draws: list[StageUvDraw] = []
        for ordinal in state.resources:
            model = resolve_model(ordinal)
            if model is None:
                _fail(f"UV animation: missing model {ordinal}")
            for shape in model.shapes:
                if len(shape.node_refs) != 1:
                    _fail("UV animation: draw order is not a single-node shape vector")
                draws.append(StageUvDraw(shape))
        uv = {
            "resources": list(state.resources),
            "cells": StageMaterialUvState(len(draws)),
            "selected": None,
            "binding": None,
        }
        state.material_uv = uv
    if offsets is not None:
        uv["cells"].publish_offsets(offsets)
    if element is None or not element.count:
        return
    ordinal = element.ordinals[element.index % element.count]
    if uv["selected"] != ordinal:
        uv["selected"] = ordinal
        uv["binding"] = None
    animation = _material_animation(resolve_animation, ordinal)
    if uv["binding"] is None:
        draws = []
        for ordinal_value in state.resources:
            model = resolve_model(ordinal_value)
            if model is None:
                _fail(f"UV animation: missing model {ordinal_value}")
            draws.extend(StageUvDraw(shape) for shape in model.shapes)
        uv["binding"] = (
            bind_stage_material_uv(animation, draws)
            if animation.tracks
            else StageUvBinding(
                (),
                tuple(() for _ in draws),
            )
        )
    frame = min(max(element.frame, 0.0), float(animation.frame_count - 1))
    uv["cells"].apply(animation, uv["binding"], frame)


__all__ = [
    "UV_SLOTS",
    "StageMaterialUvState",
    "StageUvBinding",
    "StageUvDraw",
    "apply_model_uv",
    "bind_stage_material_uv",
]
