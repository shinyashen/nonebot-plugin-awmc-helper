"""中二 Notes 可见区间、remove 与 observed-ground 补窗契约。"""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest


def _score(*body: str):
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )

    text = "\n".join(
        (
            "&format=lxchu/1",
            "&id=1",
            "&title=Visibility",
            "&artist=Test",
            "&lv_3=1",
            "&chart_3=",
            *body,
            "",
        )
    )
    return parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER))


def _table(
    per_record: list[list[tuple[int, int]]],
    *,
    row: int = 0,
    steps: int = 1000,
    from_step: int = 0,
    to_step: int | None = None,
    open_at_end: tuple[bool, ...] | None = None,
):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_note_visibility import (  # noqa: E501
        LxchuVisibleIntervals,
    )

    return LxchuVisibleIntervals(
        row=row,
        steps=steps,
        intervals=tuple(
            value for intervals in per_record for pair in intervals for value in pair
        ),
        interval_counts=tuple(len(intervals) for intervals in per_record),
        from_step=from_step,
        to_step=to_step,
        open_at_end=open_at_end,
    )


def _intervals(table):
    result: list[list[tuple[int, int]]] = []
    at = 0
    for count in table.interval_counts:
        result.append(
            [
                (table.intervals[at + index * 2], table.intervals[at + index * 2 + 1])
                for index in range(count)
            ]
        )
        at += count * 2
    return result


def test_compute_visible_intervals_reports_no_intervals_for_empty_score():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_note_visibility import (  # noqa: E501
        first_appear_times,
        compute_visible_intervals,
    )

    score = _score("bpm 0 120")
    table = compute_visible_intervals(score, steps=10)
    assert table.interval_counts == ()
    assert table.intervals == ()
    assert first_appear_times(table) == ()


def test_steps_for_score_runs_past_air_long_note_tail():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_bind import (  # noqa: E501
        chart_spawn_step_count,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_note_visibility import (  # noqa: E501
        record_end_ms,
        steps_for_score,
    )

    score = _score("bpm 0 120", "tap 384 0-3", "  airhold -> 3840")
    assert record_end_ms(score, 0) == pytest.approx(20000)
    assert steps_for_score(score) == 2640
    assert chart_spawn_step_count(score) == 2640


def test_compute_visible_intervals_supports_half_open_blocks_and_open_tail():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_note_visibility import (  # noqa: E501
        visible_at_step,
        compute_visible_intervals,
    )

    score = _score(
        "bpm 0 120",
        "speed:0 0..384 -1",
        "speed:0 384..1152 2",
        "scroll 0..1536 -1",
        "tap 768 0-3",
    )
    full = compute_visible_intervals(score, speed=6.4, steps=700)
    block = compute_visible_intervals(
        score,
        speed=6.4,
        steps=700,
        from_step=400,
        to_step=500,
    )
    assert _intervals(block)[0][0] == (416, 500)
    assert block.open_at_end == (True,)
    assert visible_at_step(block, 0, 416)
    assert not visible_at_step(block, 0, 415)
    assert not visible_at_step(block, -1, 416)
    assert not visible_at_step(block, 1, 416)
    resumed = compute_visible_intervals(
        score,
        speed=6.4,
        steps=700,
        from_step=500,
        to_step=600,
    )
    assert _intervals(resumed)[0][0] == (500, 600)
    assert resumed.open_at_end == (True,)
    assert full.interval_counts[0] >= 1
    assert full.intervals[0] == 416


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"steps": -1}, "grid step count"),
        ({"steps": 10, "from_step": -1}, "from_step"),
        ({"steps": 10, "from_step": 5, "to_step": 5}, "to_step"),
        ({"steps": 10, "to_step": 12}, "to_step"),
    ],
)
def test_compute_visible_intervals_rejects_invalid_grid_ranges(kwargs, message):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_note_visibility import (  # noqa: E501
        compute_visible_intervals,
    )

    with pytest.raises(ValueError, match=message):
        compute_visible_intervals(_score("bpm 0 120"), **kwargs)


def test_spawn_visible_ranges_keeps_reentry_and_rejects_too_many_windows(monkeypatch):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import lxchu_bind

    class FakeEnvironment:
        def __init__(self, score, speed):
            self.visible_steps = {1, 2, 7, 8, 9}

        def sides(self, note):
            return (SimpleNamespace(frames=1e9, bounded=True, key=-1),)

        def next_possible(self, sides, step, limit):
            return step

        def exact(self, side, step):
            return step in self.visible_steps

    monkeypatch.setattr(lxchu_bind, "_SpawnEnvironment", FakeEnvironment)
    score = _score("bpm 0 120", "tap 384 0-3")
    assert lxchu_bind.spawn_visible_ranges(score, steps=10, to_step=11) == (
        ((1, 3), (7, 10)),
    )

    class TooManyEnvironment(FakeEnvironment):
        def __init__(self, score, speed):
            self.visible_steps = {1, 3, 5, 7, 9}

    monkeypatch.setattr(lxchu_bind, "_SpawnEnvironment", TooManyEnvironment)
    with pytest.raises(ValueError, match="more than 4 visible intervals"):
        lxchu_bind.spawn_visible_ranges(score, steps=10, to_step=11)


def test_active_set_treats_mid_step_removal_as_present_for_that_step():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_note_visibility import (  # noqa: E501
        LxchuActiveSet,
        removal_step,
    )

    table = _table([[(0, 100)]], steps=100)
    active = LxchuActiveSet(table, (0.005,))
    active.rebuild(0)
    assert active.records() == (0,)
    active.rebuild(removal_step(0.005))
    assert active.records() == ()

    kept = LxchuActiveSet(table, (math.nan,))
    kept.rebuild(99)
    assert kept.records() == (0,)
    kept.rebuild(100)
    assert kept.records() == ()


def test_active_set_keeps_exact_grid_removal_through_that_step():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_note_visibility import (  # noqa: E501
        LxchuActiveSet,
    )

    table = _table([[(0, 200)]], steps=200)
    active = LxchuActiveSet(table, (1.025,))
    active.advance_to(123)
    assert active.records() == (0,)
    active.advance_to(124)
    assert active.records() == ()
    active.rebuild(123)
    assert active.records() == (0,)


def test_active_set_rejects_missing_removal_time_and_is_order_independent():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_note_visibility import (  # noqa: E501
        LxchuActiveSet,
    )

    table = _table([[(0, 5)], []], steps=10)
    with pytest.raises(ValueError, match="one removal time per record"):
        LxchuActiveSet(table, (1,))

    overlap = _table(
        [[(0, 2), (4, 6)], [(1, 5)], [(0, 6)]],
        steps=10,
    )
    active = LxchuActiveSet(overlap, (math.inf, 0.025, 0.01))
    for step in (0, 1, 2, 3, 4, 5, 6):
        active.rebuild(step)
        rebuilt = active.records()
        forward = LxchuActiveSet(overlap, (math.inf, 0.025, 0.01))
        for cursor in range(step + 1):
            forward.advance_to(cursor)
        assert forward.records() == rebuilt


def test_active_set_combines_overlapping_intervals_and_removal_independently():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_note_visibility import (  # noqa: E501
        LxchuActiveSet,
    )

    table = _table([[(0, 100), (50, 150)], [(30, 120)]], steps=200)
    active = LxchuActiveSet(table, (math.inf, math.inf))
    active.rebuild(60)
    assert active.records() == (0, 1)
    # 第二个区间仍开放，因此第一个区间关闭不能把 record 0 移出集合。
    active.rebuild(101)
    assert active.records() == (0, 1)
    # remove 落在开放区间内时仍必须裁切。
    clipped = LxchuActiveSet(table, (math.inf, 0.5))
    clipped.rebuild(60)
    assert clipped.records() == (0, 1)
    clipped.rebuild(61)
    assert clipped.records() == (0,)


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (-0.001, 0),
        (0, 1),
        (math.inf, 0x7FFFFFFF),
        (-math.inf, 0x7FFFFFFF),
        (math.nan, 0x7FFFFFFF),
    ],
)
def test_removal_step_handles_negative_and_nonfinite_times(seconds, expected):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_note_visibility import (  # noqa: E501
        removal_step,
    )

    assert removal_step(seconds) == expected


def test_temporary_removal_times_use_latest_judge_per_not_judge():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_note_visibility import (  # noqa: E501
        LxchuActiveSet,
        removal_step,
        temporary_removal_times,
    )

    removal = temporary_removal_times((2.5, 1.25, 4), (0, 0, 1), 3)
    assert removal[:2] == (2.5, 4)
    assert math.isnan(removal[2])
    table = _table([[(0, 1000)]] * 3, steps=1000)
    active = LxchuActiveSet(table, removal)
    active.rebuild(math.floor(2.4 / (1 / 120)))
    assert active.records() == (0, 1, 2)
    active.rebuild(removal_step(2.5))
    assert active.records() == (1, 2)
    active.rebuild(removal_step(4))
    assert active.records() == (2,)
    active.rebuild(999)
    assert active.records() == (2,)


def test_compute_end_prefers_latest_judge_and_adds_unjudged_grace():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_note_visibility import (  # noqa: E501
        compute_end,
    )

    end = compute_end(
        (3, 1, 2),
        (0, 0, 0),
        record_count=3,
        end_seconds=lambda record: 4.0 if record == 1 else 2.0,
    )
    assert end[0] == 3
    assert end[1] == pytest.approx(4.1)
    assert end[2] == pytest.approx(2.1)
    with pytest.raises(ValueError, match="parallel"):
        compute_end((1, 2), (0,), record_count=2, end_seconds=lambda _: 0)
    with pytest.raises(ValueError, match="names record 5"):
        compute_end((1,), (5,), record_count=2, end_seconds=lambda _: 0)
    with pytest.raises(ValueError, match="non-finite"):
        compute_end((math.nan,), (0,), record_count=1, end_seconds=lambda _: 0)


def test_ground_runs_join_observed_ground_parts_and_ignore_air_parts():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        lxchu_events,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_note_visibility import (  # noqa: E501
        ground_runs_of,
    )

    events = (
        lxchu_events.LxchuAirModelEvent(1, 2, 0xFFF8, True),
        lxchu_events.LxchuAirModelEvent(1.5, 2, 0xFFF7, True),
        lxchu_events.LxchuAirModelEvent(2, 2, 0xFFF8, False),
        lxchu_events.LxchuAirModelEvent(2.5, 2, 0xFFF7, False),
        lxchu_events.LxchuAirModelEvent(3, 3, 0xFFF8, False),
        lxchu_events.LxchuAirModelEvent(4, 3, 0xFFF8, True),
        lxchu_events.LxchuAirModelEvent(4, 5, 0xFFFA, True),
    )
    assert ground_runs_of(events, 8) == {
        2: ((120, 300),),
        3: ((480, math.inf),),
    }


def test_cover_runs_widens_visible_intervals_and_clips_to_block():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_note_visibility import (  # noqa: E501
        cover_runs,
    )

    visible = _table(
        [
            [(10, 20), (30, 40)],
            [],
            [(5, 8)],
            [(60, 70)],
        ],
        from_step=0,
        to_step=100,
    )
    covered = cover_runs(
        visible,
        {
            0: ((15, 35),),
            1: ((50, math.inf),),
            2: ((100, 110),),
            3: ((70, 80),),
        },
    )
    assert _intervals(covered) == [
        [(10, 40)],
        [(50, 100)],
        [(5, 8)],
        [(60, 80)],
    ]
    assert covered.open_at_end == (False, True, False, False)
    clipped = cover_runs(
        _table([[]], from_step=50, to_step=100),
        {0: ((40, 60),)},
    )
    assert _intervals(clipped) == [[(50, 60)]]


def test_lifetime_intervals_merge_objects_per_record():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_note_visibility import (  # noqa: E501
        lifetime_intervals,
    )

    table = lifetime_intervals(
        records=(0, 0, 0, 1, 1),
        spawns=(10, 100, 20, 5, 5),
        removals=(40, 130, 25, 5, 9),
        record_count=2,
        row=0,
        steps=200,
    )
    assert _intervals(table) == [[(10, 40), (100, 130)], [(5, 9)]]


@pytest.mark.parametrize("block", [0, -1, 1.5, math.nan, math.inf])
def test_lifecycle_rejects_invalid_visibility_block_size(block):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
    )

    with pytest.raises(ValueError, match="positive safe integer"):
        LxchuLifecycle(
            _score("bpm 0 120", "tap 384 0-3"),
            visibility_block_steps=block,
        )


def test_lifecycle_visibility_blocks_match_full_scan_across_seeks():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
    )

    score = _score(
        "bpm 0 120",
        "speed:0 0..384 -1",
        "speed:0 384..1152 2",
        "scroll 0..1536 -1",
        "tap 768 0-3",
        "hold 768..1152 4-7",
        "flick 1152 8-9",
    )
    full = LxchuLifecycle(score)
    blocked = LxchuLifecycle(score, visibility_block_steps=60)
    steps = (0, 59, 60, 119, 120, 415, 416, 599, 600, 719, 720, 600, 416, 0)
    for step in steps:
        assert blocked.snapshot(step).notes == full.snapshot(step).notes
        assert blocked.snapshot(step).hud == full.snapshot(step).hud
    assert full.snapshot(full.steps + 1).notes == ()
    assert blocked.snapshot(full.steps + 1).notes == ()
