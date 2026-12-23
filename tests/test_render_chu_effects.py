"""中二 AFB effect runtime 的语义与真实 2862 资源契约。"""

from __future__ import annotations

import struct
from pathlib import Path
from dataclasses import replace

import pytest

ROOT = Path(__file__).parents[1]


def _packet_signature(packets):
    def bits(values):
        return tuple(
            struct.unpack("<I", struct.pack("<f", float(value)))[0] for value in values
        )

    result = []
    for packet in packets:
        common = (
            type(packet).__name__,
            packet.resource_id,
            packet.instance_id,
            packet.node.offset,
            bits(packet.world_matrix),
            packet.layer,
            packet.priority,
            packet.order_key,
            packet.pass_index,
        )
        if hasattr(packet, "parameters"):
            result.append(
                (
                    *common,
                    bits(packet.parameters),
                    bits(packet.births) if packet.births is not None else None,
                    packet.start,
                    packet.count,
                    packet.ring_index,
                )
            )
        else:
            result.append(
                (
                    *common,
                    bits(packet.vertices),
                    bits(packet.texture_offsets),
                    bits(packet.secondary_uv),
                    tuple(binding.resource_index for binding in packet.bindings),
                )
            )
    return result


def test_effect_math_and_blend_table_contract():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_math import (  # noqa: E501
        sin_cos_angle_code,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_program import (  # noqa: E501
        BLEND_ROWS,
    )

    assert len(BLEND_ROWS) == 62
    assert all(len(row) == 32 for row in BLEND_ROWS)
    sine, cosine = sin_cos_angle_code(0x4000)
    assert sine == pytest.approx(1.0)
    assert cosine == pytest.approx(0.0, abs=1e-7)


def test_particle_random_rotation_and_native_birth_batches():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_animation import (  # noqa: E501
        ParticleProgram,
        advance_particle,
        particle_draw_range,
        create_particle_state,
    )

    parameters = [0.0] * 236
    parameters[2] = 2.0
    source = ParticleProgram(
        rate=4.0,
        capacity=20,
        lifetime=2.0,
        time_offset=0,
        emit_mode=0,
        emit_limit=0.0,
        initially_emitting=True,
        property=1,
        reverse=False,
        box=False,
        minimum_distance=0.0,
        maximum_distance=1_000_000_000.0,
        parameters=parameters,
    )

    def transform(x: float, rotated: bool) -> list[float]:
        return [
            0.0 if rotated else 1.0,
            1.0 if rotated else 0.0,
            0.0,
            0.0,
            -1.0 if rotated else 0.0,
            0.0 if rotated else 1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
            0.0,
            x,
            0.0,
            0.0,
            1.0,
        ]

    expected = [
        [12.0, 0.0, 32767.0],
        [17.0, 6392.0, 32137.0],
        [22.0, 12539.0, 30272.0],
        [27.0, 18204.0, 27244.0],
        [32.0, 23169.0, 23169.0],
        [37.0, 23169.0, 23169.0],
        [42.0, 23169.0, 23169.0],
        [47.0, 23169.0, 23169.0],
    ]
    for reverse in (False, True):
        program = replace(source, reverse=reverse)
        state, _ = create_particle_state(program, 1, 20)
        advance_particle(program, state, 0.0, transform(12, False))
        advance_particle(program, state, 1.0, transform(12, False))
        advance_particle(program, state, 2.0, transform(32, True))
        advance_particle(program, state, 3.0, transform(52, True))
        start, count, _ring, _time = particle_draw_range(program, state.time, 20)
        assert (start, count) == ((28, 8) if reverse else (4, 8))
        assert state.births is not None
        rows = [
            [
                state.births[(start + index) * 7],
                round(state.births[(start + index) * 7 + 5] * 32767),
                round(state.births[(start + index) * 7 + 6] * 32767),
            ]
            for index in range(count)
        ]
        assert rows == (expected[::-1] if reverse else expected)


def test_effect_sweep_capacity_admission_life_and_stop():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_schedule import (  # noqa: E501
        END_EVICTED,
        END_NATURAL,
        END_STOPPED,
        EffectRequest,
        effect_sweep,
    )

    requests = [
        EffectRequest(
            step=1 if index == 24 else 0,
            phase=0,
            order=index,
            sequence=0,
            group=0,
            resource_id=23,
        )
        for index in range(26)
    ]
    requests.append(
        EffectRequest(
            step=5,
            phase=0,
            order=99,
            sequence=0,
            group=7,
            resource_id=44,
            animation=1000,
            display_state=1,
            active_step=7,
            stop_step=40,
        )
    )
    schedule = effect_sweep(requests, steps=500)
    assert len(schedule.specs) == 26
    same_group = [spec for spec in schedule.specs if spec.resource_id == 23]
    assert len(same_group) == 25
    assert [spec.creation.instance_id for spec in same_group[:2]] == [1, 2]
    assert same_group[0].end_reason == END_EVICTED
    assert same_group[0].end_step == 1
    assert same_group[-1].end_reason == END_NATURAL
    slide_keep = schedule.specs[-1]
    assert slide_keep.end_reason == END_STOPPED
    assert slide_keep.end_step == 40
    assert slide_keep.reveal == 6
    assert schedule.possible_resources == (23, 44)
