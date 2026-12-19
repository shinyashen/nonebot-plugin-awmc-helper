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
