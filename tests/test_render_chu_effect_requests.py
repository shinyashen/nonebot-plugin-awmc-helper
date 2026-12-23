"""lxchu 自动判定到真实 AFB effect 请求的契约测试。"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]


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


def test_possible_resources_include_gate_suppressed_chara_candidates():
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
tap 400 0-3 ex up
""".lstrip()
    )
    plan = build_effect_requests(score, _lifecycle(score))
    assert {14, 22} <= set(plan.possible_resources)
    assert len(plan.chara_resources) == 2
    assert (
        sum(request.group == EFFECT_GROUP["chara_global"] for request in plan.requests)
        == 1
    )


def test_effects_and_hud_share_the_committed_judgment_timeline():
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
&combo_bpm_3=1200
&chart_3=
bpm 0 120
hold 384..1344 4-7
""".lstrip()
    )
    lifecycle = _lifecycle(score)
    plan = build_effect_requests(score, lifecycle)
    hud_steps = {judgment.step for judgment in lifecycle.hud_judgments}
    tick_burst_steps = {
        request.step
        for request in plan.requests
        if request.group == EFFECT_GROUP["burst"] and request.resource_id == 23
    }
    assert tick_burst_steps <= hud_steps
    assert any(item.phase == 1 for item in lifecycle.hud_judgments)
    assert all(request.phase in {0, 2} for request in plan.requests)


def test_slide_spawn_request_uses_spawn_phase():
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
slide 384 0-3 -> 576 4-7
""".lstrip()
    )
    plan = build_effect_requests(score, _lifecycle(score))
    spawn = next(
        request
        for request in plan.requests
        if request.group == EFFECT_GROUP["slide_keep"]
    )
    assert spawn.phase == 2
    assert all(
        request.phase == 0
        for request in plan.requests
        if request.group != EFFECT_GROUP["slide_keep"]
    )


def test_slide_control_row_emits_result_effect_at_its_canonical_lane():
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
slide 1536 0-3 -> 1728 4-7 -> 1920 8-11
""".lstrip()
    )
    lifecycle = _lifecycle(score)
    plan = build_effect_requests(score, lifecycle)
    control_steps = {
        judgment.step for judgment in lifecycle.judgments if judgment.control
    }
    assert control_steps
    tail_step = max(
        judgment.step
        for judgment in lifecycle.judgments
        if judgment.note_index == 0 and judgment.phase == 2
    )
    assert any(
        request.step == tail_step
        and request.group == EFFECT_GROUP["text"]
        and request.resource_id == 25
        for request in plan.requests
    )
    assert all(
        any(
            request.step == step
            and request.group == EFFECT_GROUP["text"]
            and request.resource_id == 25
            for request in plan.requests
        )
        for step in control_steps
    )
    assert not any(
        request.step in control_steps and request.group == EFFECT_GROUP["reaction"]
        for request in plan.requests
    )


def test_chara_gate_follows_judgment_time_not_input_line_order():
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
tap 392 0-3 ex up
tap 384 0-3 ex up
""".lstrip()
    )
    lifecycle = _lifecycle(score)
    plan = build_effect_requests(score, lifecycle)
    early_step = next(item.step for item in lifecycle.judgments if item.note_index == 1)
    late_step = next(item.step for item in lifecycle.judgments if item.note_index == 0)
    chara_steps = {
        request.step
        for request in plan.requests
        if request.group == EFFECT_GROUP["chara_global"]
    }
    assert chara_steps == {early_step}
    assert late_step not in chara_steps


def test_air_down_uses_air_result_and_slide_tail_placement():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        lane_position,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_requests import (  # noqa: E501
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
slide 384 0-3 -> 576 12-15
  air down
""".lstrip()
    )
    plan = build_effect_requests(score, _lifecycle(score))
    air_text = next(request for request in plan.requests if request.resource_id == 26)
    assert air_text.position[0] == pytest.approx(lane_position(12, 4))
    assert any(request.resource_id == 39 for request in plan.requests)


def test_sla_has_no_object_run_request_or_unsupported_gate():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_requests import (  # noqa: E501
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
sla 384..768 0-3 2
""".lstrip()
    )
    lifecycle = _lifecycle(score)
    assert lifecycle.judgments == ()
    plan = build_effect_requests(score, lifecycle)
    assert plan.requests == ()
    assert plan.possible_resources == ()
    assert plan.unsupported == ()
