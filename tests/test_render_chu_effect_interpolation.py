"""EffectInterpolation 的上游 TS golden 与 current-step 保留契约。

``tests/data/chu_effect_interpolation_golden.json`` 的 expected 值由 upstream
``rendering/effects.ts::EffectInterpolation.apply(0.25)`` 生成。
"""

from __future__ import annotations

import json
import struct
from types import SimpleNamespace
from pathlib import Path
from dataclasses import replace

import numpy as np
import pytest

ROOT = Path(__file__).parents[1]
GOLDEN = ROOT / "tests/data/chu_effect_interpolation_golden.json"


def _float_word(word: int) -> float:
    return struct.unpack("<f", struct.pack("<I", word))[0]


def _packed_color(word: int, uv: tuple[float, float]) -> tuple[float, ...]:
    return (_float_word(word), *uv)


def _primitive_packet(
    fixture: dict,
    *,
    current: bool,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        PrimitivePacket,
    )

    prefix = "current" if current else "next"
    color = 0x00000000 if current else 0xFFFFFFFF
    positions = fixture[f"{prefix}Positions"]
    normals = fixture[f"{prefix}Normals"]
    vertices: list[float] = []
    for index in range(2):
        at = index * 3
        vertices.extend(positions[at : at + 3])
        vertices.extend(normals[at : at + 3])
        vertices.extend(
            _packed_color(
                color,
                (0.25, 0.75),
            )
        )
    material = SimpleNamespace(
        context=bytes(112),
    )
    return PrimitivePacket(
        resource_id=7,
        instance_id=11,
        interpolation_key="same",
        node=None,  # type: ignore[arg-type]
        draw=SimpleNamespace(
            layout=10,
            vertex_count=2,
            material=material,
        ),
        world_matrix=tuple(fixture[f"{prefix}World"]),
        sort_position=tuple(fixture[f"{prefix}Sort"]),
        vertices=tuple(vertices),
        texture_offsets=tuple(fixture[f"{prefix}Offsets"]),
        secondary_uv=(),
        bindings=("current-texture" if current else "next-texture",),  # type: ignore[arg-type]
        layer=5,
        priority=0,
        order_key=0x8500,
        pass_index=16,
    )


def _particle_packet(
    fixture: dict,
    *,
    current: bool,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        ParticlePacket,
    )

    sparse = fixture["particleCurrent" if current else "particleNext"]
    parameters = [0.0] * 236
    for index, value in sparse.items():
        parameters[int(index)] = float(value)
    return ParticlePacket(
        resource_id=23,
        instance_id=12,
        interpolation_key="particle",
        node=None,  # type: ignore[arg-type]
        draw=SimpleNamespace(),  # type: ignore[arg-type]
        world_matrix=tuple(fixture["currentWorld" if current else "nextWorld"]),
        parameters=tuple(parameters),
        births=("current-births",) if current else ("next-births",),  # type: ignore[arg-type]
        start=7,
        count=3,
        ring_index=6,
        layer=5,
        priority=0,
        order_key=0x8500,
        pass_index=16,
    )


def test_effect_interpolation_matches_typescript_golden():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        _primitive_vertices,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_interpolation import (  # noqa: E501
        EFFECT_COLOR,
        EffectInterpolation,
    )

    fixture = json.loads(GOLDEN.read_text(encoding="utf-8"))
    current_primitive = _primitive_packet(fixture, current=True)
    next_primitive = _primitive_packet(fixture, current=False)
    current_particle = _particle_packet(fixture, current=True)
    next_particle = _particle_packet(fixture, current=False)
    current_only = replace(
        _particle_packet(fixture, current=True),
        interpolation_key="current-only",
        births=("retained-births",),
    )

    interpolation = EffectInterpolation()
    interpolation.prepare(
        (current_primitive, current_particle, current_only),
        (next_primitive, next_particle),
    )
    result = interpolation.apply(fixture["fraction"])
    assert len(result) == 3
    primitive = result[0]
    particle = result[1]
    removed_next = result[2]

    np.testing.assert_array_equal(
        np.asarray(primitive.world_matrix, dtype="f4"),
        np.asarray(fixture["expectedWorld"], dtype="f4"),
    )
    assert primitive.sort_position == pytest.approx(fixture["expectedSort"])
    np.testing.assert_array_equal(
        np.asarray(primitive.interpolated_positions, dtype="f4"),
        np.asarray(fixture["expectedPositions"], dtype="f4"),
    )
    np.testing.assert_array_equal(
        np.asarray(primitive.interpolated_colors, dtype="f4"),
        np.asarray(fixture["expectedColors"], dtype="f4"),
    )
    np.testing.assert_array_equal(
        np.asarray(primitive.interpolated_normals, dtype="f4"),
        np.asarray(fixture["expectedNormals"], dtype="f4"),
    )
    assert primitive.texture_offsets == pytest.approx(fixture["expectedOffsets"])
    assert primitive.interpolated_material_context is not None
    assert np.asarray(
        struct.unpack_from("<6f", primitive.interpolated_material_context, 60),
        dtype="f4",
    ).tolist() == pytest.approx(fixture["expectedOffsets"])
    assert primitive.bindings == ("current-texture",)
    assert primitive.vertices == current_primitive.vertices

    assert particle.parameters[0] == pytest.approx(
        fixture["expectedParticleTime"],
    )
    for index, expected in fixture["expectedParticleIndices"].items():
        assert particle.parameters[int(index)] == pytest.approx(expected)
    assert particle.births == ("current-births",)
    assert particle.start == current_particle.start
    assert particle.count == current_particle.count
    assert particle.ring_index == current_particle.ring_index

    assert removed_next is current_only
    assert removed_next.births == ("retained-births",)

    for byte, expected in fixture["colorBits"].items():
        assert (
            struct.unpack("<I", struct.pack("<f", EFFECT_COLOR[int(byte)]))[0]
            == expected
        )

    word = (3 << 16) | (64 << 8) | 128 | (255 << 24)
    unlit = replace(
        current_primitive,
        draw=SimpleNamespace(
            layout=4,
            vertex_count=1,
            material=current_primitive.draw.material,
        ),
        vertices=(0.0, 0.0, 0.0, _float_word(word), 0.0, 0.0),
        interpolated_positions=None,
        interpolated_colors=None,
    )
    _positions, colors, _uvs, _secondary = _primitive_vertices(unlit)
    assert tuple(
        struct.unpack("<I", struct.pack("<f", value))[0] for value in colors[0]
    ) == (
        fixture["colorBits"]["3"],
        fixture["colorBits"]["64"],
        fixture["colorBits"]["128"],
        fixture["colorBits"]["255"],
    )
