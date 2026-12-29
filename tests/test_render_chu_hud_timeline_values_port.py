"""落雪 ``hud/timelineValues.test.ts`` 的 HUD 累计值 seek 语义移植。

来源：maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``，
``packages/chunithm-chart-engine/src/hud/timelineValues.test.ts``。
Python 的 canonical score keeper 在 ``LxchuLifecycle`` 中一次生成不可变快照；
这里逐条验证同一组可观察语义，不伪造上游的 mutable output-buffer API。
"""

from __future__ import annotations


def _lifecycle():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_lxchu,
        parse_lxchu_score,
    )

    text = """\
&format=lxchu/1
&id=1
&title=HUD Timeline
&artist=Test
&chart_3=
bpm 0 120
tap 384 0-3
tap 384 4-7
tap 768 8-11
"""
    return LxchuLifecycle(parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER)))


def test_hud_timeline_shows_empty_values_before_first_judgment():
    """迁移 ``shows the empty HUD before the first judgment``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/hud/timelineValues.test.ts``。
    """
    lifecycle = _lifecycle()
    assert lifecycle.judgments[0].step == 239
    for step in (0, 149, 238):
        hud = lifecycle.snapshot(step).hud
        assert hud.score == 0
        assert hud.combo == 0
        assert hud.gauge == 0
        assert hud.counts == (0, 0, 0, 0)
        assert hud.judged == 0


def test_hud_timeline_shows_every_judgment_of_a_step_on_that_step():
    """迁移 ``shows every judgment of a step on that step``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/hud/timelineValues.test.ts``。
    """
    lifecycle = _lifecycle()
    hud = lifecycle.snapshot(239).hud
    assert hud.judged == 2
    assert hud.combo == 2
    assert hud.counts[0] == 2
    assert hud.score > 0
    assert hud.gauge > 0


def test_hud_timeline_holds_last_values_between_and_after_judgments():
    """迁移 ``holds the last judged values between judgments and after the last``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/hud/timelineValues.test.ts``。
    """
    lifecycle = _lifecycle()
    at_first = lifecycle.snapshot(239).hud
    assert lifecycle.snapshot(240).hud == at_first
    assert lifecycle.snapshot(478).hud == at_first
    at_last = lifecycle.snapshot(479).hud
    assert at_last.judged == 3
    assert lifecycle.snapshot(100_000).hud == at_last


def test_hud_timeline_returns_to_earlier_values_on_backward_seek():
    """迁移 ``returns to earlier values on a backward seek``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/hud/timelineValues.test.ts``。
    """
    lifecycle = _lifecycle()
    at_last = lifecycle.snapshot(479).hud
    assert lifecycle.snapshot(10).hud.judged == 0
    assert lifecycle.snapshot(239).hud.judged == 2
    assert lifecycle.snapshot(479).hud == at_last
    assert lifecycle.snapshot(0).hud == lifecycle.snapshot(0).hud


def test_hud_timeline_repeated_random_seek_does_not_allocate_mutable_state():
    """迁移 ``writes into caller values without allocating`` 的不可变等价契约。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/hud/timelineValues.test.ts``。
    """
    lifecycle = _lifecycle()
    first = lifecycle.snapshot(239)
    counts = first.hud.counts
    for step in range(1000):
        result = lifecycle.snapshot(step % 600)
        assert result.hud.judged == lifecycle.snapshot(step % 600).hud.judged
    assert first == lifecycle.snapshot(239)
    assert first.hud.counts is counts


def test_hud_timeline_shared_empty_values_are_not_mutated():
    """迁移 ``leaves the shared empty values untouched``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/hud/timelineValues.test.ts``。
    """
    lifecycle = _lifecycle()
    before = lifecycle.snapshot(0).hud
    lifecycle.snapshot(479)
    after = lifecycle.snapshot(0).hud
    assert after == before
    assert after.score == 0
    assert after.combo == 0
    assert after.gauge == 0
    assert after.counts == (0, 0, 0, 0)
