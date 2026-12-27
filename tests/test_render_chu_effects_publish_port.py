"""落雪 ``effects/publish.ts`` 的公开 ring 与 publisher 合同。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest


def _particle(resource_id=23, instance_id=0, key="0", **overrides):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        ParticlePacket,
    )

    values = {
        "resource_id": resource_id,
        "instance_id": instance_id,
        "interpolation_key": key,
        "node": SimpleNamespace(offset=0),
        "draw": SimpleNamespace(
            feature_word144=0,
            binding=SimpleNamespace(
                resource_index=0,
                sampler={
                    "wrap_u": 2,
                    "wrap_v": 2,
                    "min_filter": 0,
                    "mag_filter": 0,
                    "mip_filter": 0,
                    "aniso_number": 1,
                },
            ),
        ),
        "world_matrix": tuple(np.eye(4, dtype="f4").reshape(-1)),
        "parameters": (0.0,) * 236,
        "births": None,
        "start": 0,
        "count": 1,
        "ring_index": 0,
        "layer": 0,
        "priority": 0,
        "order_key": 0x8580,
        "pass_index": 16,
    }
    values.update(overrides)
    return ParticlePacket(**values)


def _primitive(resource_id=25, instance_id=0, key="0"):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        PrimitivePacket,
    )

    return PrimitivePacket(
        resource_id=resource_id,
        instance_id=instance_id,
        interpolation_key=key,
        node=SimpleNamespace(offset=0),
        draw=SimpleNamespace(vertex_count=0),
        world_matrix=(1.0,) * 16,
        sort_position=(0.0, 0.0, 0.0),
        vertices=(),
        texture_offsets=(),
        secondary_uv=(),
        bindings=(),
        layer=0,
        priority=0,
        order_key=0x8500,
        pass_index=16,
    )


def test_particle_rings_are_shared_lazy_and_expand_to_sixteen_float_groups():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        particle_tangent_rings,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_publish import (  # noqa: E501
        create_particle_rings,
    )

    rings = create_particle_rings(5)
    values = rings.get(0)
    assert values is rings.get(0)
    source = particle_tangent_rings(5)[0]
    groups = values.reshape(-1, 16)
    assert len(groups) == source.size // 4
    np.testing.assert_array_equal(groups[:, :4], source.reshape(-1, 4))
    assert np.all(groups[:, 4:] == 0)
    with pytest.raises(IndexError):
        rings.get(8)


def test_effect_publisher_reuses_slots_refreshes_fog_and_shares_rings():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_publish import (  # noqa: E501
        create_particle_rings,
        create_effect_publisher,
    )

    rings = create_particle_rings(1)
    publisher = create_effect_publisher({"maximumParticles": 1, "particleRings": rings})
    next_publisher = create_effect_publisher(
        {"maximum_particles": 1, "particle_rings": rings}
    )
    source = _particle(
        start=1,
        count=1,
        births=tuple(float(value) for value in np.arange(4 * 7, dtype="f4")),
    )
    previous = None
    for gate in (0, 0x4000, 0):
        source.draw.feature_word144 = gate
        publisher.reset()
        publisher.particle(source)
        packet = publisher.packets[0]
        assert packet.kind == "particle"
        if previous is not None:
            assert packet is previous
        assert packet.material_fog is (gate == 0)
        assert packet.tangents is rings.get(0)
        np.testing.assert_allclose(
            packet.births,
            np.arange(4 * 7, dtype="f4")[7:14],
        )
        next_publisher.reset()
        next_publisher.particle(source)
        other = next_publisher.packets[0]
        assert packet.tangents is other.tangents
        previous = packet


def test_effect_publisher_sort_reset_and_primitive_slot_order():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_publish import (  # noqa: E501
        create_effect_publisher,
    )

    publisher = create_effect_publisher({"maximum_particles": 1})
    rows = [
        (24, 3),
        (23, 5),
        (23, 2),
        (24, 1),
        (23, 2),
    ]
    for index, (resource_id, instance_id) in enumerate(rows):
        publisher.particle(
            _particle(
                resource_id,
                instance_id,
                str(index),
            )
        )
    publisher.sort()
    assert [packet.interpolation_key for packet in publisher.packets] == [
        "2",
        "4",
        "1",
        "3",
        "0",
    ]
    publisher.reset()
    assert publisher.packets == []
    primitive = _primitive()
    publisher.sink.primitive(primitive)
    first = publisher.packets[0]
    assert first.kind == "simple"
    publisher.reset()
    publisher.sink.primitive(primitive)
    assert publisher.packets[0] is first


def test_effect_publisher_rejects_a_truncated_birth_slice():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_publish import (  # noqa: E501
        create_effect_publisher,
    )

    publisher = create_effect_publisher({"maximum_particles": 1})
    with pytest.raises(ValueError, match="births"):
        publisher.particle(
            _particle(
                start=1,
                count=2,
                births=(0.0,) * 7,
            )
        )


def test_effect_publisher_caches_live_texture_conversions_and_rejects_unknown_player():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_program import (  # noqa: E501
        Sampler,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_publish import (  # noqa: E501
        create_effect_publisher,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        EffectBinding,
        effect_player_layer,
    )

    publisher = create_effect_publisher({"maximum_particles": 1})
    binding = SimpleNamespace(
        resource_index=7,
        sampler={
            "wrap_u": 0,
            "wrap_v": 2,
            "min_filter": 1,
            "mag_filter": 1,
            "mip_filter": 0,
            "aniso_number": 1,
        },
    )
    packet = _primitive()
    packet.bindings = (binding,)
    publisher.sink.primitive(packet)
    converted = publisher.packets[0].bindings[0]
    assert converted == EffectBinding(
        7,
        converted.sampler,
    )
    assert converted.sampler.address_u == 1
    assert converted.sampler.address_v == 3
    assert converted.sampler.min_filter == 2
    assert converted.sampler.mag_filter == 2
    assert converted.sampler.mip_filter == 1
    publisher.reset()
    publisher.sink.primitive(packet)
    assert publisher.packets[0].bindings[0] is converted

    packet.bindings = (
        SimpleNamespace(
            resource_index=9,
            sampler=Sampler(
                wrap_u=2,
                wrap_v=2,
                min_filter=0,
                mag_filter=0,
                mip_filter=0,
                aniso_number=1,
            ),
        ),
    )
    publisher.sink.primitive(packet)
    second = publisher.packets[1].bindings[0]
    assert second.resource_index == 9
    assert second.sampler.mag_filter == 1
    with pytest.raises(ValueError, match="player layer"):
        effect_player_layer(1)
