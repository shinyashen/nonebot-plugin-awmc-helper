"""中二 120 Hz 生命周期与 seek 确定性测试。"""

import pytest


def _lifecycle(*body: str, header_keys: tuple[str, ...] = ()):
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_lxchu,
        parse_lxchu_score,
    )

    text = "\n".join(
        [
            "&format=lxchu/1",
            "&id=1",
            "&title=Lifecycle",
            "&artist=Test",
            *header_keys,
            "&chart_3=",
            *body,
            "",
        ]
    )
    return LxchuLifecycle(parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER)))


def _configured_lifecycle(*body: str):
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        JudgeTimingConfig,
        LxchuRenderSettings,
        parse_lxchu,
        parse_lxchu_score,
    )

    text = "\n".join(
        [
            "&format=lxchu/1",
            "&id=1",
            "&title=Lifecycle",
            "&artist=Test",
            "&chart_3=",
            "bpm 0 120",
            *body,
            "",
        ]
    )
    config = JudgeTimingConfig.from_bytes(chu_fixtures.make_chu_judge_timing())
    return LxchuLifecycle(
        parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER)),
        LxchuRenderSettings(
            judge_config=config,
            judge_lead_ms=config.autoplay_threshold_ms,
        ),
    )


@pytest.mark.parametrize(
    ("body", "phase_zero_steps"),
    [
        (("tap 0 0-3",), [2]),
        (("flick 0 0-1",), [2]),
        (("mine 0 0-1",), [2]),
        (("hold 0..384 0-3",), [2]),
        (("slide 0 0-3 -> 384 4-7",), [2]),
    ],
)
def test_head_judgments_wait_for_object_active_step(body, phase_zero_steps):
    lifecycle = _configured_lifecycle(*body)
    assert [
        item.step
        for item in lifecycle.judgments
        if item.component.value == "note" and item.phase == 0
    ] == phase_zero_steps


def test_mine_delay_is_applied_at_same_timing_boundary():
    lifecycle = _configured_lifecycle(
        "tap 384 0-3",
        "flick 384 4-5",
        "mine 384 8-11",
    )
    assert [
        item.step
        for item in lifecycle.judgments
        if item.component.value == "note" and item.phase == 0
    ] == [239, 239, 240]


@pytest.mark.parametrize(
    "body",
    [
        ("tap 384 0-3", "  airhold ~> 768"),
        ("tap 384 0-3", "  airslide h1 -> 576 4-7 h1 ~> 768 8-11 h1"),
    ],
)
def test_unshown_air_terminal_tick_keeps_object_until_end(body):
    lifecycle = _configured_lifecycle(*body)
    assert lifecycle.timed[0].remove_step == 480
    assert not any(item.element and item.phase == 2 for item in lifecycle.judgments)


def test_step_conversion_rounds_at_120hz_grid():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        ms_for_step,
        step_for_ms,
    )

    assert step_for_ms(0) == 0
    assert step_for_ms(1000) == 120
    assert step_for_ms(1001) == 120
    assert ms_for_step(120) == pytest.approx(1000)
    assert ms_for_step(1) == pytest.approx(1000 / 120)


def test_chart_clock_zero_is_media_zero_not_buffer_padding():
    lifecycle = _lifecycle("bpm 0 120", "tap 384 0-3")
    snapshot = lifecycle.snapshot(0)
    assert snapshot.step == 0
    assert snapshot.time_ms == 0
    assert lifecycle.timed[0].head_ms == pytest.approx(2000.0)


def test_step_conversion_keeps_the_reference_boundary_correction():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        ms_for_step,
        step_for_ms,
    )

    assert step_for_ms(ms_for_step(120) - 1e-9) == 119
    assert step_for_ms(ms_for_step(120)) == 120
    assert step_for_ms(ms_for_step(120) + 1e-6) == 120
    assert step_for_ms(ms_for_step(121) - 1e-6) == 120


def test_lifecycle_head_tail_and_hud_snapshots():
    lifecycle = _lifecycle(
        "bpm 0 120",
        "tap 384 0-3",
        "hold 768..1344 4-7",
        "  air up",
    )
    assert len(lifecycle.timed) == 2
    assert lifecycle.timed[0].head_ms == pytest.approx(2000)
    assert lifecycle.timed[0].spawn_step == 139
    assert lifecycle.timed[1].head_ms == pytest.approx(4000)
    assert len(lifecycle.judgments) >= 3
    assert any(item.phase == 1 for item in lifecycle.judgments)
    before = lifecycle.snapshot(0)
    at_tap = lifecycle.snapshot(240)
    just_before = lifecycle.snapshot(238)
    assert before.hud.judged == 0
    assert at_tap.hud.judged >= 1
    assert any(item.index == 0 and item.head_visible for item in just_before.notes)
    assert not any(item.index == 0 for item in at_tap.notes)
    assert lifecycle.judgments[0].step == 239
    assert len(lifecycle.hud_judgments) == len(lifecycle.judgments)
    assert any(item.phase == 1 for item in lifecycle.hud_judgments)
    assert lifecycle.snapshot(240).hud.counts[0] == 1
    assert lifecycle.judgments_between(0, 241)


def test_hold_removal_is_the_step_after_its_last_judgment():
    lifecycle = _lifecycle("bpm 0 120", "hold 384..768 0-3")
    assert {item.phase for item in lifecycle.judgments} == {0, 1, 2}
    tail = max(
        (item for item in lifecycle.judgments if item.note_index == 0),
        key=lambda item: item.step,
    )
    assert lifecycle.timed[0].remove_step == tail.step + 1
    assert lifecycle.snapshot(tail.step).hud.combo == len(lifecycle.judgments)
    assert not any(
        item.index == 0
        for item in lifecycle.snapshot(lifecycle.timed[0].remove_step).notes
    )


def test_air_attachment_does_not_replace_the_primary_hold_end():
    lifecycle = _lifecycle(
        "bpm 0 120",
        "hold 384..768 0-3",
        "  airhold -> 960",
    )
    note = lifecycle.score.notes[0]
    assert note.body_end_tick == 768
    assert note.end_tick == 960
    assert any(item.phase == 2 for item in lifecycle.judgments)


def test_sla_contributes_one_head_judgment():
    lifecycle = _lifecycle("bpm 0 120", "sla 384..768 0-3 2")
    own = [item for item in lifecycle.judgments if item.note_index == 0]
    assert own == []
    assert not lifecycle.hud_judgments


def test_hold_has_one_terminal_tail_event():
    lifecycle = _lifecycle("bpm 0 120", "hold 384..768 0-3")
    own = [item for item in lifecycle.judgments if item.note_index == 0]
    assert own[0].phase == 0
    assert own[-1].phase == 2
    assert any(item.phase == 1 for item in own)
    tail = max(own, key=lambda item: item.step)
    assert tail.phase == 2
    assert tail.step <= lifecycle.timed[0].remove_step - 1


def test_slide_emits_control_and_only_one_terminal_tail():
    lifecycle = _lifecycle(
        "bpm 0 120",
        "slide 384 0-3 -> 576 4-7 -> 768 8-11",
    )
    own = [item for item in lifecycle.judgments if item.note_index == 0]
    assert sum(item.phase == 2 for item in own) == 1
    controls = [item for item in own if item.control]
    assert len(controls) == 1
    assert controls[0].submitted is True
    assert controls[0].phase == 1


def test_air_attachment_events_have_secondary_part_and_elements():
    lifecycle = _lifecycle(
        "bpm 0 120",
        "tap 384 0-3",
        "  airslide h1 -> 576 4-7 h1 -> 768 8-11 h1",
    )
    secondary = [item for item in lifecycle.judgments if item.part.value == 2]
    assert secondary
    assert all(item.component.value == "airslide" for item in secondary)
    assert sum(item.element for item in secondary) == 2
    assert any(item.phase == 1 and not item.control for item in secondary)


def test_air_hold_chain_elements_head_hide_and_tick_tint():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_lifecycle import (  # noqa: E501
        BAND_ENDED,
        AIR_HOLD_HEAD_PART,
        air_hold_element_ticks,
    )

    lifecycle = _lifecycle(
        "bpm 0 120",
        "hold 384..768 0-3",
        "  airhold -> 1152",
        "  airhold ~> 1536",
    )
    holds = lifecycle.score.notes[0].attachments
    assert air_hold_element_ticks(holds) == (1152,)

    own_models = [
        (round(item.time_seconds * 120), item.part, item.shown)
        for item in lifecycle.score.air_model_events
        if item.note == 0
    ]
    head_events = [item for item in own_models if item[1] == AIR_HOLD_HEAD_PART]
    assert head_events[-1][2] is False
    assert any(item[1] == 0 and item[2] for item in own_models)
    assert any(item[1] == 1 and item[2] for item in own_models)

    modes = [
        (round(item.time_seconds * 120), item.mode)
        for item in lifecycle.score.air_band_events
        if item.note == 0
    ]
    assert any(mode == 1 for _step, mode in modes)
    assert modes[-1][1] == BAND_ENDED


def test_air_hold_element_chain_uses_previous_shown_flag():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_lifecycle import (  # noqa: E501
        air_hold_element_ticks,
    )

    shown_shown = _lifecycle(
        "bpm 0 120",
        "hold 384..768 0-3",
        "  airhold -> 1152",
        "  airhold -> 1536",
    )
    assert air_hold_element_ticks(shown_shown.score.notes[0].attachments) == (
        1152,
        1536,
    )

    shown_curve = _lifecycle(
        "bpm 0 120",
        "hold 384..768 0-3",
        "  airhold -> 1152",
        "  airhold ~> 1536",
    )
    assert air_hold_element_ticks(shown_curve.score.notes[0].attachments) == (1152,)

    curve_shown = _lifecycle(
        "bpm 0 120",
        "hold 384..768 0-3",
        "  airhold ~> 1152",
        "  airhold -> 1536",
    )
    assert air_hold_element_ticks(curve_shown.score.notes[0].attachments) == (1536,)


def test_air_hold_tint_mode_ports_none_partial_and_full_paths():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_lifecycle import (  # noqa: E501
        air_hold_tint_mode,
    )

    assert (
        air_hold_tint_mode(
            held_frames=-1,
            hold_start=0,
            head_early=-10,
            centre=-0.5,
            hold_end=20,
            thresholds=(12, 12, 24, 36),
        )
        == 0
    )
    assert (
        air_hold_tint_mode(
            held_frames=0,
            hold_start=0,
            head_early=-10,
            centre=-0.5,
            hold_end=20,
            thresholds=(12, 12, 24, 36),
        )
        == 1
    )
    assert (
        air_hold_tint_mode(
            held_frames=0,
            hold_start=0,
            head_early=-10,
            centre=-0.5,
            hold_end=20,
            thresholds=(-1, 12, 24, 36),
        )
        == 2
    )


@pytest.mark.parametrize(
    ("body", "component", "suppressed_step"),
    [
        (
            ("hold 0..700 0-3", "  air up"),
            "note",
            420,
        ),
        (
            ("hold 0..384 0-3", "  airhold ~> 1100"),
            "airhold",
            659,
        ),
        (
            (
                "slide 0 0-3 -> 384 0-3",
                "  airslide h1 ~> 1100 0-3 h1",
            ),
            "airslide",
            659,
        ),
        (
            (
                "slide 0 0-3 -> 700 0-3",
                "  airslide h1 ~> 1100 0-3 h1",
            ),
            "note",
            420,
        ),
    ],
)
def test_prog_judge_aer_suppresses_ticks_within_terminal_window(
    body,
    component,
    suppressed_step,
):
    """复刻 tickFlags：默认 PROGJUDGE_AER 会关闭靠近尾判定的中间 tick。"""
    lifecycle = _configured_lifecycle(*body)
    steps = [
        item.step
        for item in lifecycle.judgments
        if item.component.value == component and item.phase == 1
    ]
    assert suppressed_step not in steps
    assert any(step < suppressed_step for step in steps)


def test_prog_judge_aer_only_filters_open_secondary_chain():
    """`->` 结束的 AIR-HOLD 不执行 secondary 尾窗裁切。"""
    lifecycle = _configured_lifecycle(
        "hold 0..384 0-3",
        "  airhold -> 1100",
    )
    assert 659 in [
        item.step
        for item in lifecycle.judgments
        if item.component.value == "airhold" and item.phase == 1
    ]


def test_sla_region_key_and_effective_time_match_reference_rounding():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_events import (  # noqa: E501
        region_key_at,
        effective_time_ms,
        timeline_frames_at,
        timeline_integral_ms,
    )

    text = """
&format=lxchu/1
&title=REGION
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
speed:7 0..384 2
scroll 0..384 2
sla 0..768 0-15 7
tap 0 0-3
""".lstrip()
    score = parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER))
    assert region_key_at(score.notes, 0, 0, 4) == 7
    assert region_key_at(score.notes, 767, 0, 4) == 7
    assert region_key_at(score.notes, 768, 0, 4) == 0
    assert region_key_at(score.notes, 0, 13, 4) == 0
    assert timeline_integral_ms(score.timeline, 7, 0, 1000) == 2000
    assert effective_time_ms(score.timeline, 7, 1000, 0) == 2000
    # scroll 是 depth 采样倍率，不进入 SFL 时间积分。
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_events import (  # noqa: E501
        scroll_at,
    )

    assert scroll_at(score.timeline, 1000) == 2
    assert timeline_integral_ms(score.timeline, 0, 0, 1000) == 1000
    assert timeline_frames_at(score.timeline, 1000) == 216060


def test_combo_tempo_reduces_long_note_tick_interval():
    plain = _lifecycle("bpm 0 120", "hold 384..768 0-3")
    fast = _lifecycle(
        "bpm 0 120",
        "hold 384..768 0-3",
        header_keys=("&combo_bpm_3=1200",),
    )
    plain_ticks = [item for item in plain.judgments if item.phase == 1]
    fast_ticks = [item for item in fast.judgments if item.phase == 1]
    assert len(plain_ticks) > 0
    assert len(fast_ticks) > 50
    assert len(fast_ticks) > len(plain_ticks)


def test_lifecycle_random_seek_is_independent_of_visit_order():
    lifecycle = _lifecycle(
        "bpm 0 120",
        "tap 384 0-3",
        "hold 768..960 4-7",
        "slide 1152 0-3 -> 1344 4-7",
    )
    steps = [0, 120, 240, 300, 360, 480, 240, 0, 600, 120]
    forward = {step: lifecycle.snapshot(step) for step in sorted(set(steps))}
    random_order = {step: lifecycle.snapshot(step) for step in reversed(steps)}
    for step in forward:
        assert random_order[step] == forward[step]


def test_lifecycle_rejects_reversed_ranges():
    lifecycle = _lifecycle("bpm 0 120", "tap 384 0-3")
    with pytest.raises(ValueError, match="end_step"):
        lifecycle.judgments_between(10, 9)
