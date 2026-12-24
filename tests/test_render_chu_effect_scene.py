"""中二 effect scene 的门面与顺序播放测试。"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRATCH = ROOT / "local/scratch/chu_chart_video_poc"
CACHE = SCRATCH / "service-cache"
PACKS = SCRATCH / "cache_packs"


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


def test_real_2862_effect_scene_advances_once_and_repeats_a_step():
    main = CACHE / (
        "2832637f19cb453bb6b218e02f9d3d0dcca386708ea6fd0ada0f8bf9993f7eb0.bin"
    )
    chart = CACHE / (
        "f4cc741ce5670109746f659a113a7865552c6d97c5275fd1a9485a808e02da33.txt"
    )
    resources_json = PACKS / "resources.json"
    metadata = PACKS / "effects-metadata.bin"
    if any(not path.exists() for path in (main, chart, resources_json, metadata)):
        pytest.skip("缺少本地 2862 effect 样本")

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
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_decoder import (  # noqa: E501
        parse_effect_manifest,
        load_local_effect_bundle,
    )

    score = parse_lxchu_score(
        parse_lxchu(chart.read_text(encoding="utf-8"), ChuDifficulty.MASTER)
    )
    plan = build_effect_scene_plan(score, LxchuLifecycle(score))
    assert plan.steps > 0
    assert plan.requests.requests
    assert not plan.requests.unsupported

    manifest = parse_effect_manifest(
        json.loads(resources_json.read_text(encoding="utf-8"))
    )
    bundle = load_local_effect_bundle(metadata)
    resources = {
        resource_id: bundle.effect(manifest, resource_id)
        for resource_id in plan.requests.possible_resources
    }
    scene = EffectScene(plan, resources)
    scene.packets_at_step(0)
    first = scene.packets_at_step(20 * 120)
    repeated = scene.packets_at_step(20 * 120)
    assert first
    assert repeated
    assert scene.packets_at_seconds(20.0)
    later = scene.packets_at_step(21 * 120)
    assert later
    rewound = scene.packets_at_step(20 * 120)
    assert _packet_bits(rewound) == _packet_bits(first)

    half_seconds = 20.0 + 0.5 / 120.0
    current = scene.packets_at_step(20 * 120)
    next_packets = scene.packets_at_step(20 * 120 + 1)
    next_by_key = {packet.interpolation_key: packet for packet in next_packets}
    interpolated = scene.packets_at_fraction(half_seconds)
    assert len(interpolated) == len(current)
    primitive = next(
        packet
        for packet in current
        if hasattr(packet, "vertices")
        and packet.interpolation_key in next_by_key
        and type(packet) is type(next_by_key[packet.interpolation_key])
        and packet.resource_id == next_by_key[packet.interpolation_key].resource_id
    )
    future = next_by_key[primitive.interpolation_key]
    mixed = next(
        packet
        for packet in interpolated
        if packet.interpolation_key == primitive.interpolation_key
    )
    for left, right, actual in zip(
        primitive.world_matrix,
        future.world_matrix,
        mixed.world_matrix,
        strict=True,
    ):
        assert actual == _f32(left + (right - left) * 0.5)

    step_before_repeat = scene._last_step  # pyright: ignore[reportPrivateUsage]
    repeated_half = scene.packets_at_fraction(half_seconds)
    assert scene._last_step == step_before_repeat  # pyright: ignore[reportPrivateUsage]
    assert _packet_bits(repeated_half) == _packet_bits(interpolated)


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
