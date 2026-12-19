"""中二 AFB effect runtime 的语义与真实 2862 资源契约。"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path
from dataclasses import replace

import pytest

ROOT = Path(__file__).parents[1]
CACHE = ROOT / "local/scratch/chu_chart_video_poc/cache_packs"


def _resources():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_decoder import (  # noqa: E501
        parse_effect_manifest,
        load_local_effect_bundle,
    )

    manifest = parse_effect_manifest(
        json.loads((CACHE / "resources.json").read_text(encoding="utf-8"))
    )
    bundle = load_local_effect_bundle(CACHE / "effects-metadata.bin")
    return manifest, bundle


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


def test_real_2862_effect_bundle_loads_programs_textures_and_packets():
    if not CACHE.exists():
        pytest.skip("缺少本地 effect metadata bundle")

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        EffectRuntime,
        EffectCreation,
        EffectInstanceSpec,
    )

    manifest, bundle = _resources()
    expected_ids = {
        *range(2, 9),
        *range(14, 43),
        45,
        48,
        60,
        44,
    }
    assert expected_ids <= set(manifest.entries)
    resources = {
        resource_id: bundle.effect(manifest, resource_id)
        for resource_id in expected_ids
    }
    runtime = EffectRuntime(resources)
    for resource_id in expected_ids:
        texture_manifest = bundle.textures(manifest, resource_id)
        assert texture_manifest is not None
        assert texture_manifest.textures
        assert all(
            level.asset_url.startswith("textures/images/")
            and len(level.asset_sha256) == 64
            for texture in texture_manifest.textures
            for level in texture.levels
        )
    for resource_id, resource in resources.items():
        animation = 1000 if resource_id == 44 else 400 if resource_id == 48 else 100
        display_state = (
            1
            if resource_id == 44
            else -1
            if resource_id in {2, 3, 4, 5, 6, 7, 8, 48}
            else 0
        )
        spec = EffectInstanceSpec(
            resource_id=resource_id,
            created_step=0,
            end_step=100,
            creation=EffectCreation(
                instance_id=resource_id,
                animation=animation,
                display_state=display_state,
                position=(0.0, 0.0, -65.0),
            ),
        )
        packets = runtime.packets_at(2, [spec])
        assert packets, f"resource {resource_id} 未产生 draw packet"
        for packet in packets:
            assert len(packet.world_matrix) == 16
            assert all(math.isfinite(value) for value in packet.world_matrix)
            if hasattr(packet, "parameters"):
                assert len(packet.parameters) == 236
            else:
                assert packet.vertices

    textures = bundle.textures(manifest, 23)
    assert textures is not None
    assert any(texture.tiers for texture in textures.textures)


def test_real_effect_playback_seek_matches_sequential_advance():
    if not CACHE.exists():
        pytest.skip("缺少本地 effect metadata bundle")

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        EffectMove,
        EffectRuntime,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_schedule import (  # noqa: E501
        EffectRequest,
        effect_sweep,
    )

    manifest, bundle = _resources()
    resources = {
        resource_id: bundle.effect(manifest, resource_id)
        for resource_id in (2, 23, 44, 48, 60)
    }
    requests = [
        EffectRequest(0, 0, 0, 0, 3, 2, display_state=-1),
        EffectRequest(1, 0, 1, 0, 2, 23),
        EffectRequest(2, 0, 2, 0, 8, 48, animation=400, display_state=-1),
        EffectRequest(
            3,
            0,
            3,
            0,
            7,
            44,
            animation=1000,
            display_state=1,
            active_step=5,
            stop_step=40,
            moves=(
                EffectMove(6, (1.0, 0.0, -65.0)),
                EffectMove(9, (2.0, 0.0, -65.0)),
            ),
        ),
        EffectRequest(4, 0, 4, 0, 5, 60),
    ]
    schedule = effect_sweep(requests, steps=100)
    runtime = EffectRuntime(resources)
    sequential = runtime.playback(schedule.specs)
    for step in range(0, 16):
        sequential.advance_to(step)
    packets_at_16 = sequential.advance_to(16)
    direct = runtime.packets_at(16, schedule.specs)
    assert _packet_signature(packets_at_16) == _packet_signature(direct)
