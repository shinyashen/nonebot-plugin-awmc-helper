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
    assert len(lifecycle.hud_judgments) == 3
    assert all(item.phase == 0 for item in lifecycle.hud_judgments)
    assert lifecycle.snapshot(240).hud.counts[0] == 1
    assert lifecycle.judgments_between(0, 241)


def test_hold_removal_is_the_step_after_its_last_judgment():
    lifecycle = _lifecycle("bpm 0 120", "hold 384..768 0-3")
    assert all(item.phase == 0 or item.phase == 2 for item in lifecycle.judgments)
    tail = max(
        (item for item in lifecycle.judgments if item.note_index == 0),
        key=lambda item: item.step,
    )
    assert lifecycle.timed[0].remove_step == tail.step + 1
    assert lifecycle.snapshot(tail.step).hud.combo == 1
    assert not any(
        item.index == 0
        for item in lifecycle.snapshot(lifecycle.timed[0].remove_step).notes
    )


def test_sla_contributes_one_head_judgment():
    lifecycle = _lifecycle("bpm 0 120", "sla 384..768 0-3 2")
    own = [item for item in lifecycle.judgments if item.note_index == 0]
    assert [item.phase for item in own] == [0]
    assert lifecycle.hud_judgments == (own[0],)


def test_hold_has_one_terminal_tail_event():
    lifecycle = _lifecycle("bpm 0 120", "hold 384..768 0-3")
    own = [item for item in lifecycle.judgments if item.note_index == 0]
    assert [item.phase for item in own if item.submitted] == [0, 2]
    tail = max(own, key=lambda item: item.step)
    assert tail.phase == 2
    assert tail.step == lifecycle.timed[0].remove_step - 1


def test_slide_emits_control_and_only_one_terminal_tail():
    lifecycle = _lifecycle(
        "bpm 0 120",
        "slide 384 0-3 -> 576 4-7 -> 768 8-11",
    )
    own = [item for item in lifecycle.judgments if item.note_index == 0]
    assert sum(item.phase == 2 for item in own) == 1
    controls = [item for item in own if item.control]
    assert len(controls) == 1
    assert controls[0].submitted is False
    assert controls[0].time_ms == pytest.approx(2991.6666666666665)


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
    assert any(item.control and not item.submitted for item in secondary)


def test_2862_url_hud_oracle_when_local_snapshot_exists():
    from pathlib import Path

    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_lxchu,
        parse_lxchu_score,
    )

    chart = (
        Path(__file__).parents[1]
        / "local/scratch/chu_chart_video_poc/service-cache"
        / "f4cc741ce5670109746f659a113a7865552c6d97c5275fd1a9485a808e02da33.txt"
    )
    if not chart.exists():
        pytest.skip("缺少本地 2862 lxchu 快照")
    score = parse_lxchu_score(parse_lxchu(chart.read_text(), ChuDifficulty.MASTER))
    lifecycle = LxchuLifecycle(score)
    hud = lifecycle.snapshot(18 * 120).hud
    assert (hud.combo, hud.score) == (217, 171_763)


def test_combo_tempo_reduces_long_note_tick_interval():
    plain = _lifecycle("bpm 0 120", "hold 384..768 0-3")
    fast = _lifecycle(
        "bpm 0 120",
        "hold 384..768 0-3",
        header_keys=("&combo_bpm_3=1200",),
    )
    plain_ticks = [item for item in plain.judgments if item.phase == 1]
    fast_ticks = [item for item in fast.judgments if item.phase == 1]
    assert len(plain_ticks) == 0
    assert len(fast_ticks) > 100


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
