"""Stage 粒子节点：程序参数、随机流与逐帧状态机纯求值。"""

from __future__ import annotations

import math
from typing import Any, NoReturn, cast
from dataclasses import dataclass

from .stage_runtime import (
    StageRuntimeRangeError,
    scene_state,
    apply_motions,
    compute_world,
    stage_node_drawable,
)
from .stage_elements import (
    ColorElement,
    TextureElement,
    MaterialElement,
    nth_element,
)
from .effects_program import (
    BLEND_ROWS,
    TextureBinding,
    UnsupportedEffectProgram,
    _blend_row,
    particle_pass,
    element_sampler,
    draw_source_flags,
)
from .stage_nodes_mesh import BLANK_TEXTURE
from .effects_animation import (
    ParticleState,
    ParticleProgram,
    advance_particle,
    next_particle_state,
    create_particle_state,
    read_particle_program,
)

PARTICLE_TYPE = 6001008
_COLOR_ELEMENT = 101
_TEXTURE_ELEMENT = 300
_MATERIAL_ELEMENT = 6003002
_INITIAL_CRT_STATE = 1
_PARTICLE_DRAWS = 3
_CRT_KEY = "particle.crt"


def _fail(reason: str) -> NoReturn:
    raise StageRuntimeRangeError(reason)


class _StageGraphEffectResource:
    """把 StageGraph 指针语义适配到 effects 纯解析器。"""

    def __init__(self, graph: Any) -> None:
        self.graph = graph

    def u32(self, offset: int) -> int:
        return self.graph.u32(offset)

    def i32(self, offset: int) -> int:
        return self.graph.i32(offset)

    def f32(self, offset: int) -> float:
        return self.graph.f32(offset)

    def pointer(self, offset: int, *, nullable: bool = False) -> int | None:
        if offset in getattr(self.graph, "pointers", {}):
            return self.graph.pointers[offset]
        if nullable and self.graph.u32(offset) == 0:
            return None
        return self.graph.target(offset)


def _crt_stream(scene: Any) -> dict[str, int]:
    return scene_state(scene, _CRT_KEY, lambda: {"crt": _INITIAL_CRT_STATE})


def _particle_feature_word(coordinate_mode: int, row: tuple[int, ...]) -> int:
    return (
        (0 if coordinate_mode == 2 else 0x4000)
        | ((row[0] << 5) & 0x20)
        | ((row[16] << 6) & 0x40)
    )


@dataclass(frozen=True, slots=True)
class StageParticleDraw:
    binding: TextureBinding
    source_flags: int
    feature_word144: int
    blend_row: tuple[int, ...]
    soft_edge_distance: float | None
    rgb_scale: float
    refraction_mode: int | None
    refraction_parameter: float
    pass_index: int


@dataclass(slots=True)
class StageParticle:
    program: ParticleProgram
    state: ParticleState
    draw: StageParticleDraw
    material: MaterialElement | None
    texture: TextureElement
    bindings: tuple[TextureBinding, ...]


def _read_draw(
    node: Any,
) -> tuple[StageParticleDraw, TextureElement, tuple[TextureBinding, ...]]:
    graph = node.scene.graph
    record = node.record
    assert record is not None
    materials = [
        element for element in record.elements if element.type == _MATERIAL_ELEMENT
    ]
    soft_edge_distance: float | None = None
    rgb_scale = 1.0
    refraction_mode: int | None = None
    refraction_parameter = 0.0
    material_blend = -1
    if len(materials) > 1:
        _fail("particle node with multiple material elements")
    if len(materials) == 1:
        data = graph.pointer(materials[0].offset + 0x14)
        if data is None:
            _fail("particle material without settings")
        values = tuple(graph.u32(data + index * 4) for index in range(12))
        defaults = (
            0x3F800000,
            0x3F800000,
            0x3F800000,
            0,
            0,
            0x3F800000,
            0xFFFFFFFF,
            0x3F800000,
            0,
            0xFFFFFFFF,
        )
        if values[0] > 3 or any(
            index not in {5, 6} and values[index + 2] != value
            for index, value in enumerate(defaults)
        ):
            _fail("particle material settings")
        material_blend = graph.i32(data + 32)
        if material_blend > 7:
            _fail(f"particle material blend mode {material_blend}")
        rgb_scale = graph.f32(data + 28)
        if not math.isfinite(rgb_scale):
            _fail("particle material RGB scale")
        if values[0] == 1:
            soft_edge_distance = graph.f32(data + 4)
        if values[0] in {2, 3}:
            refraction_mode = 1 if values[0] == 2 else 2
            refraction_parameter = graph.f32(data + 4)
            if not math.isfinite(refraction_parameter):
                _fail("particle refraction parameter")
        if soft_edge_distance is not None and (
            not math.isfinite(soft_edge_distance) or soft_edge_distance <= 0.0
        ):
            _fail("particle soft-edge distance")
    texture = nth_element(node, _TEXTURE_ELEMENT, 0)
    if not isinstance(texture, TextureElement) or texture.data is None:
        _fail("particle node without a texture element")
    references = graph.pointer(texture.record.offset + 8)
    blank = texture.textures < 1
    if references is None and not blank:
        _fail("particle node without a texture")
    reference_base = 0
    if not blank:
        assert references is not None
        reference_base = references
    words = tuple(graph.u32(texture.data + index * 4) for index in range(13))
    texture_blends: list[int | None] = []
    for element in record.elements:
        if element.type != _TEXTURE_ELEMENT:
            continue
        data = graph.pointer(element.offset + 0x14)
        texture_blends.append(None if data is None else graph.u32(data + 8))
    flags = draw_source_flags(
        graph.i32(record.offset + 12),
        record.flags,
        tuple(texture_blends),
    )
    if material_blend > 0:
        flags = (flags & ~63) | material_blend
    blend = flags & 63
    if blend == 0:
        _fail("particle blend mode 0 inherits the model state")
    sampler = element_sampler(words)
    bindings = tuple(
        TextureBinding(
            texture.record.offset,
            index,
            BLANK_TEXTURE if blank else graph.u32(reference_base + index * 8),
            0 if blank else graph.u32(reference_base + index * 8 + 4),
            words,
            sampler,
        )
        for index in range(1 if blank else texture.textures)
    )
    feature = _particle_feature_word(record.draw_coordinate_mode, BLEND_ROWS[blend]) | (
        0x400
        if soft_edge_distance is not None
        else 0x220
        if refraction_mode is not None
        else 0
    )
    layer = _static_layer(node)
    priority = _signed8(record.priority)
    order = (
        (0x8000 if layer != 0 else 0) | ((layer & 0x7F) << 8) | ((priority + 128) & 255)
    )
    draw = StageParticleDraw(
        binding=bindings[texture.texture],
        source_flags=flags,
        feature_word144=feature,
        blend_row=_blend_row(blend),
        soft_edge_distance=soft_edge_distance,
        rgb_scale=rgb_scale,
        refraction_mode=refraction_mode,
        refraction_parameter=refraction_parameter,
        pass_index=particle_pass(feature, order),
    )
    return draw, texture, bindings


def _signed8(value: int) -> int:
    value &= 255
    return value - 256 if value & 128 else value


def _static_layer(node: Any) -> int:
    record = node.record
    if record is None:
        return 5
    layer = _signed8(record.layer)
    if record.layer == -1:
        return _static_layer(node.parent)
    return max(0, min(31, layer))


@dataclass(slots=True)
class ParticleNode:
    type: int = PARTICLE_TYPE

    def construct(self, node: Any) -> None:
        settings = node.record.settings
        stream = _crt_stream(node.scene)
        crt = stream["crt"]
        for _ in range(_PARTICLE_DRAWS):
            stream["crt"] = next_particle_state(stream["crt"])
        try:
            if settings is None:
                _fail("particle node without settings")
            program = read_particle_program(
                cast(Any, _StageGraphEffectResource(node.scene.graph)),
                settings,
            )
            draw, texture, bindings = _read_draw(node)
            state, _ = create_particle_state(
                program,
                crt,
                getattr(node.scene.options, "maximum_particles", 10000),
            )
            material = nth_element(node, _MATERIAL_ELEMENT, 0)
            node.extension = StageParticle(
                program=program,
                state=state,
                draw=draw,
                material=(material if isinstance(material, MaterialElement) else None),
                texture=texture,
                bindings=bindings,
            )
        except (StageRuntimeRangeError, UnsupportedEffectProgram) as error:
            if not getattr(node.scene.options, "skip_unregistered", False):
                raise
            message = str(error)
            node.scene.missing.add(f"node {PARTICLE_TYPE}: {message}")
            node.extension = {"unsupported": message}

    def update(self, node: Any) -> None:
        compute_world(node)
        apply_motions(node)
        particle = stage_particle(node)
        if particle is None:
            return
        particle.draw = StageParticleDraw(
            binding=particle.bindings[particle.texture.texture],
            source_flags=particle.draw.source_flags,
            feature_word144=particle.draw.feature_word144,
            blend_row=particle.draw.blend_row,
            soft_edge_distance=particle.draw.soft_edge_distance,
            rgb_scale=particle.draw.rgb_scale,
            refraction_mode=particle.draw.refraction_mode,
            refraction_parameter=particle.draw.refraction_parameter,
            pass_index=particle.draw.pass_index,
        )
        if particle.material is not None:
            particle.draw = StageParticleDraw(
                binding=particle.draw.binding,
                source_flags=particle.draw.source_flags,
                feature_word144=particle.draw.feature_word144,
                blend_row=particle.draw.blend_row,
                soft_edge_distance=(
                    float(particle.material.values[0])
                    if particle.draw.soft_edge_distance is not None
                    else None
                ),
                rgb_scale=float(particle.material.values[5]),
                refraction_mode=particle.draw.refraction_mode,
                refraction_parameter=(
                    float(particle.material.values[0])
                    if particle.draw.refraction_mode == 1
                    else particle.draw.refraction_parameter
                ),
                pass_index=particle.draw.pass_index,
            )
        if node.controller is None:
            _fail("Stage particle: node without controller")
        assert node.controller is not None
        advance_particle(
            particle.program,
            particle.state,
            node.controller.age,
            [float(value) for value in node.world],
        )


particle_node = ParticleNode()


def stage_particle_stream(scene: Any) -> int:
    return _crt_stream(scene)["crt"]


def stage_particle(node: Any) -> StageParticle | None:
    extension = node.extension
    return extension if isinstance(extension, StageParticle) else None


def stage_particle_drawable(node: Any) -> bool:
    return stage_node_drawable(node)


def stage_particle_color(node: Any) -> int:
    colour = nth_element(node, _COLOR_ELEMENT, 0)
    return colour.color if isinstance(colour, ColorElement) else 0xFFFFFFFF


def stage_particle_frame_parameters(
    particle: StageParticle,
    shader_time: float,
    colour: int,
) -> tuple[float, ...]:
    from .effects_animation import particle_frame_parameters

    return tuple(
        particle_frame_parameters(particle.program, particle.state, shader_time, colour)
    )


__all__ = [
    "PARTICLE_TYPE",
    "ParticleNode",
    "StageParticle",
    "StageParticleDraw",
    "particle_node",
    "stage_particle",
    "stage_particle_color",
    "stage_particle_drawable",
    "stage_particle_frame_parameters",
    "stage_particle_stream",
]
