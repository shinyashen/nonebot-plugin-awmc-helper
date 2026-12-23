"""中二 effect scene 的门面与顺序播放测试。"""

from __future__ import annotations

import math
import struct
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]


def _packet_bits(packets):
    def bits(values):
        return tuple(
            struct.unpack("<I", struct.pack("<f", value))[0] for value in values
        )

    return tuple(
        (
            packet.interpolation_key,
            bits(packet.world_matrix),
            bits(packet.vertices) if hasattr(packet, "vertices") else None,
            bits(packet.parameters) if hasattr(packet, "parameters") else None,
            getattr(packet, "births", None),
            getattr(packet, "start", None),
            getattr(packet, "count", None),
            getattr(packet, "ring_index", None),
        )
        for packet in packets
    )


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def test_effect_scene_step_for_seconds_matches_upstream_boundaries():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_scene import (  # noqa: E501
        step_for_seconds,
    )

    assert step_for_seconds(-1.0) == 0
    assert step_for_seconds(0.0) == 0
    assert step_for_seconds(1 / 240) == 0
    assert step_for_seconds(3 / 240) == 1
    assert step_for_seconds(1 / 120) == 1
    assert step_for_seconds(20.0) == 2400
    assert math.isclose(step_for_seconds(20.0 + 0.5 / 120), 2400)


def test_scene_requests_and_sweep_share_upstream_chart_steps():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_scene import (  # noqa: E501
        build_effect_scene_plan,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_requests import (  # noqa: E501
        build_effect_requests,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_schedule import (  # noqa: E501
        chart_steps,
    )

    score = parse_lxchu_score(
        parse_lxchu(
            """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-3
""".lstrip(),
            ChuDifficulty.MASTER,
        )
    )
    lifecycle = LxchuLifecycle(score)
    scene_plan = build_effect_scene_plan(lifecycle.score, lifecycle)
    end_ms = max(item.end_ms for item in lifecycle.timed)
    assert scene_plan.steps == chart_steps(end_ms)
    assert scene_plan.requests.steps == scene_plan.steps

    cutoff = end_ms / 1000.0
    requests = build_effect_requests(lifecycle.score, lifecycle, seconds=cutoff)
    assert requests.steps == chart_steps(cutoff * 1000.0)


def test_effect_scene_rejects_an_unloaded_possible_resource():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_scene import (  # noqa: E501
        EffectScene,
        build_effect_scene_plan,
    )

    score = parse_lxchu_score(
        parse_lxchu(
            """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-3
""".lstrip(),
            ChuDifficulty.MASTER,
        )
    )
    plan = build_effect_scene_plan(score, LxchuLifecycle(score))
    with pytest.raises(ValueError, match="未全部加载"):
        EffectScene(plan, {})
