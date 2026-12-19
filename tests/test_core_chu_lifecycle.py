"""中二 120 Hz 生命周期与 seek 确定性测试。"""

import pytest


def _lifecycle(*body: str):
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


def test_lifecycle_head_tail_and_hud_snapshots():
    lifecycle = _lifecycle(
        "bpm 0 120",
        "tap 384 0-3",
        "hold 768..1344 4-7",
        "  air up",
    )
    assert len(lifecycle.timed) == 2
    assert lifecycle.timed[0].head_ms == pytest.approx(2000)
    assert lifecycle.timed[1].head_ms == pytest.approx(4000)
    assert len(lifecycle.judgments) >= 3
    assert any(item.phase == 1 for item in lifecycle.judgments)
    before = lifecycle.snapshot(0)
    at_tap = lifecycle.snapshot(240)
    assert before.hud.judged == 0
    assert at_tap.hud.judged >= 1
    assert any(item.index == 0 for item in at_tap.notes)
    assert lifecycle.judgments[0].step == 239
    assert len(lifecycle.hud_judgments) == 3
    assert all(item.phase == 0 for item in lifecycle.hud_judgments)
    assert lifecycle.judgments_between(0, 241)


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
