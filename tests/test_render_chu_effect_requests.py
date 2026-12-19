"""lxchu 自动判定到真实 AFB effect 请求的契约测试。"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRATCH = ROOT / "local/scratch/chu_chart_video_poc"
CACHE = SCRATCH / "service-cache"
PACKS = SCRATCH / "cache_packs"


def _score(text: str):
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )

    return parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER))


def _lifecycle(score):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
    )

    return LxchuLifecycle(score)


def test_tap_hold_slide_air_requests_match_reference_resources():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_requests import (  # noqa: E501
        EFFECT_GROUP,
        build_effect_requests,
    )

    score = _score(
        """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-3
hold 768..1152 4-7
slide 1536 8-11 -> 1728 12-15
tap 1920 0-3
  air up
""".lstrip()
    )
    lifecycle = _lifecycle(score)
    plan = build_effect_requests(score, lifecycle)
    by_kind = {}
    for request in plan.requests:
        by_kind.setdefault(request.resource_id, []).append(request)
    assert 23 in by_kind  # TAP burst
    assert 24 in by_kind  # reaction
    assert 25 in by_kind  # text
    assert 26 in by_kind  # AIR result text family
    assert set(by_kind) & set(range(29, 36))  # AIR result burst family
    assert 44 in by_kind  # slide keep
    slide = next(
        item for item in by_kind[44] if item.group == EFFECT_GROUP["slide_keep"]
    )
    assert slide.animation == 1000
    assert slide.active_step is not None
    assert slide.stop_step is not None
    assert slide.moves
    assert not plan.unsupported


def test_extended_note_uses_chara_gate_and_direction_resource():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_requests import (  # noqa: E501
        EFFECT_GROUP,
        build_effect_requests,
    )

    score = _score(
        """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-3 ex up
""".lstrip()
    )
    plan = build_effect_requests(score, _lifecycle(score))
    groups = {request.group: request for request in plan.requests}
    assert groups[EFFECT_GROUP["chara_global"]].resource_id in range(14, 22)
    assert groups[EFFECT_GROUP["chara_local"]].resource_id == 22
    assert groups[EFFECT_GROUP["text"]].resource_id == 25


def test_2862_real_requests_feed_schedule_and_draw_packets():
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
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_requests import (  # noqa: E501
        build_effect_requests,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_decoder import (  # noqa: E501
        parse_effect_manifest,
        load_local_effect_bundle,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        EffectRuntime,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_schedule import (  # noqa: E501
        effect_sweep,
    )

    score = parse_lxchu_score(
        parse_lxchu(chart.read_text(encoding="utf-8"), ChuDifficulty.MASTER)
    )
    lifecycle = LxchuLifecycle(score)
    plan = build_effect_requests(
        score,
        lifecycle,
        seconds=20.0,
    )
    assert len(plan.requests) > 0
    expected = {
        *range(2, 9),
        *range(14, 43),
        44,
        45,
        48,
        60,
    }
    assert set(plan.possible_resources) <= expected
    schedule = effect_sweep(
        plan.requests,
        steps=math.ceil(20.0 * 120),
    )
    manifest = parse_effect_manifest(
        json.loads(resources_json.read_text(encoding="utf-8"))
    )
    bundle = load_local_effect_bundle(metadata)
    resources = {
        resource_id: bundle.effect(manifest, resource_id)
        for resource_id in expected
        if resource_id in manifest.entries
    }
    packets = EffectRuntime(resources).packets_at(
        20 * 120,
        schedule.specs,
    )
    assert packets
    assert all(
        math.isfinite(value)
        for packet in packets
        for value in packet.world_matrix
        if not math.isnan(value)
    )
