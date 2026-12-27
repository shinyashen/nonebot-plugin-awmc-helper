"""落雪 ``effects/renderState.ts`` 的公开 DeviceStateSet 合同。"""

from __future__ import annotations

import pytest


def test_render_state_commands_compile_to_shared_public_states():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_device_state import (  # noqa: E501
        DeviceStateSet,
        compile_device_state,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_render_state import (  # noqa: E501
        effect_state_commands,
        particle_effect_state,
        primitive_effect_state,
    )

    commands = effect_state_commands()
    assert len(commands["primitives"]) == 4
    assert len(commands["particles"]) == 1
    for entry in commands["primitives"]:
        expected = compile_device_state(entry["commands"], "primitive reference")
        actual = primitive_effect_state(entry["flags"], entry["features"])
        assert isinstance(actual, DeviceStateSet)
        assert actual is primitive_effect_state(
            entry["flags"],
            entry["features"],
        )
        assert actual.values == expected.values
    for entry in commands["particles"]:
        expected = compile_device_state(entry["commands"], "particle reference")
        actual = particle_effect_state(entry["flags"])
        assert isinstance(actual, DeviceStateSet)
        assert actual.values == expected.values

    with pytest.raises(ValueError, match="not supported"):
        primitive_effect_state(1, 2)
    with pytest.raises(ValueError, match="not supported"):
        particle_effect_state(1)


def test_depth_render_states_follow_blend_rows_depth_gates_and_masks():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_program import (  # noqa: E501
        BLEND_ROWS,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_device_state import (  # noqa: E501
        BLEND_OP,
        ALPHA_REF,
        DST_BLEND,
        SRC_BLEND,
        ALPHA_TEST,
        COLOR_MASK,
        DEPTH_TEST,
        DEPTH_WRITE,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_render_state import (  # noqa: E501
        BLEND_FACTORS,
        ALPHA_DESTINATION,
        ADDITIVE_DESTINATION,
        depth_particle_effect_state,
        depth_primitive_effect_state,
    )

    flags = 0x20000 | 0x40000 | (3 << 13) | 5
    particle = depth_particle_effect_state(flags)
    row = BLEND_ROWS[5]
    assert particle.values[DEPTH_TEST] == 1
    assert particle.values[DEPTH_WRITE] == 1
    assert particle.values[COLOR_MASK] == 3
    assert particle.values[ALPHA_TEST] == row[16]
    assert particle.values[ALPHA_REF] == 0
    assert particle.values[SRC_BLEND] == BLEND_FACTORS[row[4]]
    assert particle.values[DST_BLEND] == BLEND_FACTORS[row[8]]
    assert particle.values[BLEND_OP] == row[12] + 1
    assert particle is depth_particle_effect_state(flags)

    primitive = depth_primitive_effect_state(4)
    assert primitive.values[DST_BLEND] == ADDITIVE_DESTINATION
    assert primitive.values[ALPHA_REF] == 1
    assert depth_primitive_effect_state(3).values[DST_BLEND] == ALPHA_DESTINATION

    with pytest.raises(ValueError, match="blend mode 0"):
        depth_particle_effect_state(0x2DE000)
    with pytest.raises(ValueError, match="blend mode 8"):
        depth_particle_effect_state(0x2DE008)
    with pytest.raises(ValueError, match="blend mode 8"):
        depth_primitive_effect_state(0x2DE008)
