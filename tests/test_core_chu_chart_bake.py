"""落雪 ``chart/bake/bake.test.ts`` 的通用事件源语义移植。"""

from __future__ import annotations


def _bake(
    events,
    *,
    records=(),
    context=None,
    unsupported=(),
):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_bake import (  # noqa: E501
        BakeContext,
        bake_events,
    )

    return bake_events(
        records,
        events,
        context or BakeContext(2999),
        unsupported=unsupported,
    )


def test_bake_preserves_independent_judge_parts():
    timeline = _bake(
        (
            {
                "kind": "judge",
                "time": 1,
                "note": 0,
                "result": 4,
                "phase": 0,
                "part": 2,
            },
            {
                "kind": "judge",
                "time": 2,
                "note": 0,
                "result": 4,
                "phase": 0,
                "part": 1,
            },
        )
    )
    assert timeline.column("judge", "part") == (2, 1)


def test_bake_note_head_uses_primary_not_earlier_air_result():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_bake import (  # noqa: E501
        BakeRecord,
    )

    timeline = _bake(
        (
            {
                "kind": "judge",
                "time": 1,
                "note": 0,
                "result": 4,
                "phase": 0,
                "part": 2,
            },
            {
                "kind": "judge",
                "time": 2,
                "note": 0,
                "result": 4,
                "phase": 0,
                "part": 1,
            },
        ),
        records=(BakeRecord(0),),
    )
    assert timeline.column("note", "judgeTime") == (2,)


def test_bake_sorts_events_and_keeps_equal_time_source_order():
    sorted_timeline = _bake(
        (
            {
                "kind": "judge",
                "time": 2,
                "note": 1,
                "result": 1,
                "phase": 0,
            },
            {
                "kind": "judge",
                "time": 1,
                "note": 0,
                "result": 1,
                "phase": 0,
            },
            {"kind": "cue", "time": 1, "cue": 3, "channel": 0, "gain": 1},
        ),
        unsupported=({"type": 77, "count": 1},),
    )
    assert sorted_timeline.column("judge", "note") == (0, 1)
    assert sorted_timeline.count("cue") == 1
    assert sorted_timeline.meta.unsupported == ({"type": 77, "count": 1},)

    equal = _bake(
        (
            {
                "kind": "judge",
                "time": 1,
                "note": 5,
                "result": 1,
                "phase": 0,
            },
            {
                "kind": "judge",
                "time": 1,
                "note": 3,
                "result": 1,
                "phase": 0,
            },
        )
    )
    assert equal.column("judge", "note") == (5, 3)


def test_bake_discards_rng_but_keeps_every_other_segment():
    timeline = _bake(
        (
            {
                "kind": "rng",
                "time": 0.5,
                "rngLow": 9,
                "rngHigh": 8,
                "crt": 7,
            },
            {
                "kind": "judge",
                "time": 1,
                "note": 0,
                "result": 4,
                "phase": 0,
            },
            {
                "kind": "score",
                "time": 1,
                "score": 1010000,
                "combo": 1,
                "gauge": 0.25,
                "counts": [1, 0, 0, 0],
            },
            {
                "kind": "effect",
                "time": 1,
                "resource": 23,
                "note": 0,
                "lane": 4,
                "width": 4,
                "rngLow": 1,
                "rngHigh": 2,
                "crt": 3,
            },
            {
                "kind": "cue",
                "time": 1,
                "cue": 3,
                "channel": 2,
                "gain": 0.5,
            },
            {
                "kind": "rng",
                "time": 1.5,
                "rngLow": 6,
                "rngHigh": 5,
                "crt": 4,
            },
        )
    )
    assert timeline.count("judge") == 1
    assert timeline.count("score") == 1
    assert timeline.count("effect") == 1
    assert timeline.count("cue") == 1
    assert timeline.column("cue", "channel") == (2,)
    assert timeline.column("score", "gauge") == (0.25,)
    assert timeline.duration == 1


def test_bake_band_and_note_records_follow_upstream_order():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_bake import (  # noqa: E501
        BakeRecord,
    )

    band = _bake(
        (
            {"kind": "band", "time": 2, "note": 4, "state": 3},
            {"kind": "band", "time": 1, "note": 4, "state": 1},
            {"kind": "band", "time": 1, "note": 9, "state": 2},
        )
    )
    assert band.column("band", "time") == (1, 1, 2)
    assert band.column("band", "note") == (4, 9, 4)
    assert band.column("band", "state") == (1, 2, 3)
    assert band.duration == 2

    notes = _bake(
        (
            {
                "kind": "judge",
                "time": 2,
                "note": 0,
                "result": 4,
                "phase": 0,
            },
            {
                "kind": "judge",
                "time": 1,
                "note": 1,
                "result": 4,
                "phase": 0,
            },
            {
                "kind": "judge",
                "time": 3,
                "note": 0,
                "result": 4,
                "phase": 2,
            },
        ),
        records=(BakeRecord(1), BakeRecord(6)),
    )
    assert notes.column("note", "record") == (1, 0)
    assert notes.column("note", "type") == (6, 1)
    assert notes.column("note", "judgeTime") == (1, 2)
    assert notes.meta.note_count == 2


def test_bake_empty_discarded_duration_and_speed_metadata():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_bake import (  # noqa: E501
        BakeContext,
    )

    assert _bake(()).duration == 0
    assert (
        _bake((), context=BakeContext(1, default_speed_row=4)).meta.default_speed_row
        == 4
    )
    assert (
        _bake(
            (
                {
                    "kind": "rng",
                    "time": 9,
                    "rngLow": 1,
                    "rngHigh": 2,
                    "crt": 3,
                },
            )
        ).duration
        == 0
    )


def test_bake_keeps_slide_airband_and_airmodel_segments_separate():
    slide = _bake(
        (
            {"kind": "slide", "time": 2, "note": 7, "mode": 3},
            {"kind": "slide", "time": 1, "note": 7, "mode": 0},
        )
    )
    assert slide.column("slide", "time") == (1, 2)
    assert slide.column("slide", "mode") == (0, 3)
    assert slide.count("band") == 0

    airband = _bake(
        (
            {"kind": "airband", "time": 2, "note": 7, "mode": 3},
            {"kind": "airband", "time": 1, "note": 7, "mode": 0},
        )
    )
    assert airband.column("airband", "time") == (1, 2)
    assert airband.column("airband", "mode") == (0, 3)
    assert airband.count("slide") == 0

    airmodel = _bake(
        (
            {
                "kind": "airmodel",
                "time": 2,
                "note": 7,
                "part": 3,
                "shown": 0,
            },
            {
                "kind": "airmodel",
                "time": 1,
                "note": 7,
                "part": 3,
                "shown": 1,
            },
        )
    )
    assert airmodel.column("airmodel", "time") == (1, 2)
    assert airmodel.column("airmodel", "part") == (3, 3)
    assert airmodel.column("airmodel", "shown") == (1, 0)
