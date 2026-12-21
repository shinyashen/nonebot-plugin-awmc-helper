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
    assert timeline_integral_ms(score.timeline, 0, 0, 1000) == 2000
    assert timeline_frames_at(score.timeline, 1000) == 216120


def test_2862_canonical_score_timeline_when_local_snapshot_exists():
    from pathlib import Path
    from collections import Counter

    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        JudgeTimingConfig,
        LxchuRenderSettings,
        parse_lxchu,
        parse_lxchu_score,
    )

    scratch = Path(__file__).parents[1] / "local/scratch/chu_chart_video_poc"
    chart = scratch / (
        "service-cache/"
        "f4cc741ce5670109746f659a113a7865552c6d97c5275fd1a9485a808e02da33.txt"
    )
    timing = scratch / "cache_packs/judge-timing.bin"
    if not chart.exists() or not timing.exists():
        pytest.skip("缺少本地 2862 lxchu 快照")
    score = parse_lxchu_score(parse_lxchu(chart.read_text(), ChuDifficulty.MASTER))
    lifecycle = LxchuLifecycle(
        score,
        LxchuRenderSettings(
            judge_config=JudgeTimingConfig.from_bytes(timing.read_bytes())
        ),
    )
    assert len(lifecycle.judgments) == 1276
    expected = {
        2: (0, 0),
        8.5: (63, 49_866),
        20: (217, 171_763),
        35: (433, 342_735),
        50: (617, 488_377),
        70: (909, 719_506),
        95: (1172, 927_680),
        102: (1271, 1_006_042),
    }
    for seconds, values in expected.items():
        hud = lifecycle.snapshot(round(seconds * 120)).hud
        assert (hud.combo, hud.score) == values

    phase_counts = Counter(
        (score.notes[item.note_index].kind.value, item.phase, item.part.value)
        for item in lifecycle.judgments
    )
    assert phase_counts == {
        ("crush", 1, 1): 6,
        ("flick", 0, 1): 85,
        ("flick", 0, 2): 5,
        ("hold", 0, 1): 114,
        ("hold", 0, 2): 29,
        ("hold", 1, 1): 155,
        ("hold", 2, 1): 85,
        ("slide", 0, 1): 38,
        ("slide", 0, 2): 4,
        ("slide", 1, 1): 180,
        ("slide", 2, 1): 34,
        ("slide", 2, 2): 2,
        ("tap", 0, 1): 476,
        ("tap", 0, 2): 43,
        ("tap", 1, 2): 10,
        ("tap", 2, 2): 10,
    }

    # 同一 step 的顺序也来自 noteObjects：secondary 先于 primary，不能靠
    # 最终 score 数值相同就忽略。
    assert [
        (item.step, item.note_index, item.phase, item.part.value)
        for item in lifecycle.judgments[:5]
    ] == [
        (250, 0, 0, 1),
        (250, 1, 0, 1),
        (250, 2, 0, 1),
        (251, 0, 0, 2),
        (267, 1, 1, 1),
    ]

    air_slide_models = [
        (
            round(item.time_seconds * 120),
            item.part,
            int(item.shown),
        )
        for item in lifecycle.score.air_model_events
        if item.note == 1053
        and item.part not in {0xFFF7, 0xFFF8}
        and not 0xE000 <= item.part < 0xF000
    ]
    assert air_slide_models == [
        (10214, 0, 0),
        (10214, 1, 0),
        (10214, 65535, 0),
        (10216, 0, 1),
        (10216, 1, 1),
        (10216, 65535, 1),
        (10315, 65535, 0),
        (10362, 0, 0),
        (10362, 1, 0),
    ]
    assert [
        (round(item.time_seconds * 120), item.mode)
        for item in lifecycle.score.air_band_events
        if item.note == 1053
    ] == [(10216, 0), (10314, 1), (10362, 3)]


def test_real_2862_t20_band_modes_and_observed_parts_match_ts_oracle():
    import json
    from bisect import bisect_right
    from pathlib import Path

    root = Path(__file__).parents[1]
    chart = root / (
        "local/scratch/chu_chart_video_poc/service-cache/"
        "f4cc741ce5670109746f659a113a7865552c6d97c5275fd1a9485a808e02da33.txt"
    )
    timing = root / "local/scratch/chu_chart_video_poc/cache_packs/judge-timing.bin"
    oracle = root / "tests/data/chu_bands_2862_t20.json"
    if not chart.exists() or not timing.exists():
        pytest.skip("缺少本地 2862 lxchu 快照")

    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        JudgeTimingConfig,
        LxchuRenderSettings,
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        ObservedModelStates,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        GROUND_MAIN_PART,
        GROUND_TAIL_PART,
        ObservedGroundStates,
        slide_joint_part,
    )

    lifecycle = LxchuLifecycle(
        parse_lxchu_score(parse_lxchu(chart.read_text(), ChuDifficulty.MASTER)),
        LxchuRenderSettings(
            judge_config=JudgeTimingConfig.from_bytes(timing.read_bytes())
        ),
    )
    score = lifecycle.score
    step = 2400
    now = step / 120
    air = ObservedModelStates(
        len(score.notes),
        score.air_model_events,
        score.air_band_events,
    )
    ground = ObservedGroundStates(len(score.notes), score.air_model_events)
    band_events: dict[int, list[tuple[float, int]]] = {}
    slide_events: dict[int, list[tuple[float, int]]] = {}
    for event in score.band_events:
        band_events.setdefault(event.note, []).append((event.time_seconds, event.state))
    for event in score.slide_events:
        slide_events.setdefault(event.note, []).append((event.time_seconds, event.mode))

    def state_at(events: list[tuple[float, int]] | None) -> int:
        if not events:
            return 0
        index = bisect_right([item[0] for item in events], now) - 1
        return events[index][1] if index >= 0 else 0

    expected = json.loads(oracle.read_text(encoding="utf-8"))["observed"]
    actual = []
    for item in expected:
        record = item["record"]
        note = score.notes[record]
        joints = (
            [
                (
                    ground.shown_at(record, slide_joint_part(index), step)
                    if ground.has(record, slide_joint_part(index))
                    else None
                )
                for index in range(len(note.segments))
            ]
            if note.kind.value == "slide"
            else []
        )
        actual.append(
            {
                "record": record,
                "hasBand": record in band_events,
                "band": state_at(band_events.get(record)),
                "hasSlide": record in slide_events,
                "slide": state_at(slide_events.get(record)),
                "hasAirband": any(
                    event.note == record for event in score.air_band_events
                ),
                "airband": air.mode_at(record, step),
                "main": (
                    ground.shown_at(record, GROUND_MAIN_PART, step)
                    if ground.has(record, GROUND_MAIN_PART)
                    else None
                ),
                "tail": (
                    ground.shown_at(record, GROUND_TAIL_PART, step)
                    if ground.has(record, GROUND_TAIL_PART)
                    else None
                ),
                "joints": joints,
            }
        )

    keys = (
        "record",
        "hasBand",
        "band",
        "hasSlide",
        "slide",
        "hasAirband",
        "airband",
        "main",
        "tail",
        "joints",
    )
    assert [{key: item[key] for key in keys} for item in actual] == [
        {key: item[key] for key in keys} for item in expected
    ]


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
