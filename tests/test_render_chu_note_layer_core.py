"""Notes ``active/appear/end/groundRuns/modelStates/visibility/extapClock`` 迁移。"""

from __future__ import annotations

import math
from types import SimpleNamespace

import pytest


class _Timeline:
    def __init__(self, columns=None):
        self.columns = columns or {}

    def column(self, kind, name):
        return tuple(self.columns.get(kind, {}).get(name, ()))

    def count(self, kind):
        rows = self.columns.get(kind, {})
        return len(next(iter(rows.values()), ()))


def _intervals(per_record, *, from_step=0, to_step=1000):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.appear import (
        VisibleIntervals,
    )

    return VisibleIntervals(
        row=0,
        steps=to_step - 1,
        intervals=tuple(
            value for record in per_record for pair in record for value in pair
        ),
        interval_counts=tuple(len(record) for record in per_record),
        from_step=from_step,
        to_step=to_step,
    )


def _intervals_of(table):
    output = []
    cursor = 0
    for count in table.interval_counts:
        values = []
        for _ in range(count):
            values.append((table.intervals[cursor], table.intervals[cursor + 1]))
            cursor += 2
        output.append(values)
    return output


def test_active_set_removal_boundaries_and_parallel_column_validation():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.active import (
        ActiveSet,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.appear import (
        VisibleIntervals,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_note_visibility import (  # noqa: E501
        removal_step,
    )

    table = VisibleIntervals(
        row=0,
        steps=100,
        intervals=(0, 100),
        interval_counts=(1,),
    )
    active = ActiveSet(table, (0.005,))
    active.rebuild(0)
    assert active.records() == (0,)
    active.rebuild(removal_step(0.005))
    assert active.records() == ()

    kept = ActiveSet(table, (math.nan,))
    kept.rebuild(99)
    assert kept.records() == (0,)
    kept.rebuild(100)
    assert kept.records() == ()

    exact = ActiveSet(
        VisibleIntervals(
            row=0,
            steps=200,
            intervals=(0, 200),
            interval_counts=(1,),
        ),
        (1.025,),
    )
    exact.advance_to(123)
    assert exact.records() == (0,)
    exact.advance_to(124)
    assert exact.records() == ()
    exact.rebuild(123)
    assert exact.records() == (0,)
    with pytest.raises(ValueError, match="one removal time per record"):
        ActiveSet(
            VisibleIntervals(
                row=0,
                steps=10,
                intervals=(0, 5),
                interval_counts=(1, 0),
            ),
            (1.0,),
        )


def test_appear_scan_empty_score_and_long_air_grid_end():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.appear import (
        record_end_ms,
        compute_appear,
        steps_for_score,
        first_appear_times,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        ScrollTable,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_timing import (  # noqa: E501
        NoteTimelineScore,
    )

    empty = NoteTimelineScore((), {}, ScrollTable())
    table = compute_appear(
        records=(),
        score=empty,
        row=0,
        steps=10,
    )
    assert table.interval_counts == ()
    assert table.intervals == ()
    assert first_appear_times(table) == ()

    record = SimpleNamespace(
        time_ms=166004,
        primary_type=2,
        secondary_type=5,
        primary_end_time_ms=172504,
        secondary_end_time_ms=175254,
        lane=0,
        width_index=0,
        timeline_key=0,
    )
    assert steps_for_score((record,)) == 21271
    assert record_end_ms(record) == 175254


def test_compute_end_last_judge_and_unjudged_fallback():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.end import (
        UNJUDGED_GRACE_SECONDS,
        compute_end,
    )

    end = compute_end(
        judge_times=(1.0, 1.5, 2.0),
        judge_records=(0, 0, 1),
        is_long=lambda record: False,
        end_seconds=lambda record: 0.0,
        record_count=2,
    )
    assert end[0] == pytest.approx(1.5)
    assert end[1] == pytest.approx(2.0)
    exact = compute_end(
        judge_times=(6.216666666666667,),
        judge_records=(0,),
        is_long=lambda record: False,
        end_seconds=lambda record: 0.0,
        record_count=1,
    )
    assert exact == (6.216666666666667,)
    forward = compute_end(
        judge_times=(1, 2, 3),
        judge_records=(0, 0, 0),
        is_long=lambda record: False,
        end_seconds=lambda record: 0.0,
        record_count=1,
    )
    shuffled = compute_end(
        judge_times=(3, 1, 2),
        judge_records=(0, 0, 0),
        is_long=lambda record: False,
        end_seconds=lambda record: 0.0,
        record_count=1,
    )
    assert forward == shuffled
    fallback = compute_end(
        judge_times=(1,),
        judge_records=(0,),
        is_long=lambda record: record == 1,
        end_seconds=lambda record: 4.0 if record == 1 else 2.0,
        record_count=3,
    )
    assert fallback[1] == pytest.approx(4.0 + UNJUDGED_GRACE_SECONDS)
    assert fallback[2] == pytest.approx(2.0 + UNJUDGED_GRACE_SECONDS)
    with pytest.raises(ValueError, match="parallel"):
        compute_end(
            judge_times=(1, 2),
            judge_records=(0,),
            is_long=lambda record: False,
            end_seconds=lambda record: 0.0,
            record_count=2,
        )
    with pytest.raises(ValueError, match="record 5"):
        compute_end(
            judge_times=(1,),
            judge_records=(5,),
            is_long=lambda record: False,
            end_seconds=lambda record: 0.0,
            record_count=2,
        )
    with pytest.raises(ValueError, match="non-finite"):
        compute_end(
            judge_times=(math.nan,),
            judge_records=(0,),
            is_long=lambda record: False,
            end_seconds=lambda record: 0.0,
            record_count=1,
        )


def test_ground_runs_join_parts_and_cover_visible_bands():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.ground_runs import (  # noqa: E501
        GROUND_MAIN_PART,
        GROUND_TAIL_PART,
        cover_runs,
        ground_runs_of,
    )

    timeline = _Timeline(
        {
            "airmodel": {
                "time": (1, 1.5, 2, 2.5, 3, 4, 4),
                "note": (2, 2, 2, 2, 3, 3, 5),
                "part": (
                    GROUND_MAIN_PART,
                    GROUND_TAIL_PART,
                    GROUND_MAIN_PART,
                    GROUND_TAIL_PART,
                    GROUND_MAIN_PART,
                    GROUND_MAIN_PART,
                    0xFFFA,
                ),
                "shown": (1, 1, 0, 0, 0, 1, 1),
            }
        }
    )
    runs = ground_runs_of(timeline, 8)
    assert tuple(runs.items()) == (
        (2, ((120, 300),)),
        (3, ((480, math.inf),)),
    )
    visible = _intervals(
        (
            ((10, 20), (30, 40)),
            (),
            ((5, 8),),
            ((60, 70),),
        ),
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
    assert _intervals_of(covered) == [
        [(10, 40)],
        [(50, 100)],
        [(5, 8)],
        [(60, 80)],
    ]
    assert covered.open_at_end == (False, True, False, False)
    assert (
        covered.from_step,
        covered.to_step,
        covered.row,
    ) == (0, 100, 0)
    clipped = cover_runs(
        _intervals(((),), from_step=50, to_step=100),
        {0: ((40, 60),)},
    )
    assert _intervals_of(clipped) == [[(50, 60)]]


def test_model_states_show_transitions_ground_parts_and_band_modes():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.ground_runs import (  # noqa: E501
        GROUND_MAIN_PART,
        GROUND_TAIL_PART,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.model_states import (  # noqa: E501
        create_model_states,
    )

    states = create_model_states(
        _Timeline(
            {
                "airmodel": {
                    "time": (1, 2),
                    "note": (2, 2),
                    "part": (3, 3),
                    "shown": (1, 0),
                },
                "airband": {},
            }
        ),
        8,
    )
    assert states.has(2)
    assert not states.has(3)
    assert not states.shown_at(2, 3, 60)
    assert states.shown_at(2, 3, 120)
    assert states.shown_at(2, 3, 180)
    assert not states.shown_at(2, 3, 240)
    assert not states.shown_at(2, 4, 180)

    ground = create_model_states(
        _Timeline(
            {
                "airmodel": {
                    "time": (1, 1, 1, 1),
                    "note": (2, 3, 4, 4),
                    "part": (
                        GROUND_MAIN_PART,
                        GROUND_TAIL_PART,
                        0xE005,
                        7,
                    ),
                    "shown": (0, 1, 1, 1),
                },
                "airband": {},
            }
        ),
        8,
    )
    assert [ground.has(record) for record in (2, 3, 4)] == [
        False,
        False,
        True,
    ]
    assert ground.has(2, GROUND_MAIN_PART)
    assert not ground.has(2, GROUND_TAIL_PART)
    assert ground.has(3, GROUND_TAIL_PART)
    assert ground.has(4, 0xE005)
    assert ground.has(4, 7)
    assert ground.shown_at(3, GROUND_TAIL_PART, 120)

    bands = create_model_states(
        _Timeline(
            {
                "airmodel": {},
                "airband": {
                    "time": (1, 1, 2, 2, 3),
                    "note": (5, 6, 5, 5, 5),
                    "mode": (0, 1, 2, 1, 3),
                },
            }
        ),
        8,
    )
    assert bands.mode_at(5, 60) == 3
    assert bands.mode_at(5, 120) == 0
    assert bands.mode_at(5, 240) == 1
    assert bands.mode_at(5, 300) == 1
    assert bands.mode_at(5, 360) == 3
    assert bands.mode_at(6, 1080) == 1
    assert bands.mode_at(7, 1080) == 3
    with pytest.raises(ValueError, match="record 8"):
        create_model_states(
            _Timeline(
                {
                    "airmodel": {
                        "time": (1,),
                        "note": (8,),
                        "part": (0,),
                        "shown": (1,),
                    }
                }
            ),
            8,
        )
    with pytest.raises(ValueError, match="mode 4"):
        create_model_states(
            _Timeline(
                {
                    "airband": {
                        "time": (1,),
                        "note": (1,),
                        "mode": (4,),
                    }
                }
            ),
            8,
        )


def test_judge_visibility_attributes_parts_and_validates_columns():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.visibility import (
        compute_judge_visibility,
    )

    def record(air=False, primary=0):
        return SimpleNamespace(
            primary_type=primary,
            secondary_type=3 if air else -1,
        )

    visibility = compute_judge_visibility(
        records=(record(True),),
        times=(2, 1, 0.5, 3),
        notes=(0, 0, 0, 0),
        phases=(0, 0, 1, 2),
        parts=(1, 2, 1, 1),
    )
    assert visibility.head == (2.0,)
    assert visibility.air == (1.0,)
    same_tick = compute_judge_visibility(
        records=(record(True), record(True, 1), record()),
        times=(1, 1, 2),
        notes=(0, 0, 1),
        phases=(0, 0, 0),
        parts=(1, 2, 1),
    )
    assert same_tick.head == (1.0, 2.0, math.inf)
    assert same_tick.air == (1.0, math.inf, math.inf)
    assert compute_judge_visibility(
        records=(record(),),
        times=(1,),
        notes=(0,),
        phases=(0,),
        parts=(0,),
    ).head == (1.0,)
    with pytest.raises(ValueError, match=r"attribution.*rebake"):
        compute_judge_visibility(
            records=(record(True),),
            times=(1,),
            notes=(0,),
            phases=(0,),
            parts=(0,),
        )
    with pytest.raises(ValueError, match="parallel"):
        compute_judge_visibility(
            records=(record(True),),
            times=(1,),
            notes=(0,),
            phases=(),
            parts=(1,),
        )
    for args, pattern in (
        ((1, 1, 0, 1), "record"),
        ((math.nan, 0, 0, 1), "finite"),
        ((1, 0, 3, 1), "phase"),
        ((1, 0, 0, 3), "part"),
    ):
        with pytest.raises(ValueError, match=pattern):
            compute_judge_visibility(
                records=(record(True),),
                times=(args[0],),
                notes=(args[1],),
                phases=(args[2],),
                parts=(args[3],),
            )


def test_extap_clock_loop_boundaries_and_input_validation():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.extap_clock import (  # noqa: E501
        extap_frame,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.motion_clock import (  # noqa: E501
        MotionTick,
    )

    for absolute, delta, paused, expected in (
        (216000, 0.5, False, 0.5),
        (216049.5, 0.5, False, 0),
        (216049, 1, False, 0),
        (216049, 1, True, 49),
        (216001.25, 0.5, False, 1.75),
        (216049.5, 0.5, False, 0),
        (216000, 0.5, False, 0.5),
    ):
        assert extap_frame(absolute, MotionTick(delta, paused)) == expected
    for absolute in (-1, math.nan, math.inf):
        with pytest.raises(ValueError, match="frame"):
            extap_frame(absolute, MotionTick(0.5, False))
