"""中二 Note 自动/实时状态与 recorded 回放契约。"""

from __future__ import annotations

import math
from dataclasses import replace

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
            "&title=Note States",
            "&artist=Test",
            "&lv_3=1",
            "&chart_3=",
            *body,
            "",
        )
    )
    return parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER))


class _Sink:
    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.events: list[tuple[int, float, int]] = []
        self.clears = 0

    def clear(self) -> None:
        self.clears += 1
        self.events.clear()

    def append(self, record: int, time_seconds: float, state: int) -> None:
        self.events.append((record, time_seconds, state))


def _record(*, air: bool = False):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        lxchu_events,
    )

    LxchuAir = lxchu_events.LxchuAir
    LxchuNote = lxchu_events.LxchuNote
    LxchuObjectKind = lxchu_events.LxchuObjectKind

    return LxchuNote(
        kind=LxchuObjectKind.TAP,
        start_tick=0,
        end_tick=0,
        lane=0,
        width=1,
        attachments=(LxchuAir("up"),) if air else (),
    )


def test_recorded_model_states_follow_latest_event_and_ignore_ground_for_has():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuAirModelEvent,
        create_model_states,
    )

    states = create_model_states(
        8,
        (
            LxchuAirModelEvent(1.0, 2, 3, True),
            LxchuAirModelEvent(1.0, 3, 0xFFF7, True),
            LxchuAirModelEvent(1.0, 4, 0xE005, True),
            LxchuAirModelEvent(1.0, 4, 7, True),
            LxchuAirModelEvent(2.0, 2, 3, False),
        ),
    )

    assert states.has(2)
    assert states.has(3) is False
    assert states.has(4)
    assert states.has(2, 0xFFF8) is False
    assert states.has(3, 0xFFF7)
    assert states.has(4, 0xE005)
    assert states.shown_at(2, 3, 60) is False
    assert states.shown_at(2, 3, 120) is True
    assert states.shown_at(2, 3, 180) is True
    assert states.shown_at(2, 3, 240) is False
    assert states.shown_at(2, 4, 180) is False
    assert states.shown_at(3, 0xFFF7, 120) is True


def test_recorded_model_states_mode_uses_latest_airband_event():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuAirBandEvent,
        create_model_states,
    )

    states = create_model_states(
        8,
        band_events=(
            LxchuAirBandEvent(1.0, 5, 0),
            LxchuAirBandEvent(1.0, 6, 1),
            LxchuAirBandEvent(2.0, 5, 2),
            LxchuAirBandEvent(2.0, 5, 1),
            LxchuAirBandEvent(3.0, 5, 3),
        ),
    )

    assert states.mode_at(5, 60) == 3
    assert states.mode_at(5, 120) == 0
    assert states.mode_at(5, 240) == 1
    assert states.mode_at(5, 300) == 1
    assert states.mode_at(5, 360) == 3
    assert states.mode_at(6, 1080) == 1
    assert states.mode_at(7, 1080) == 3


@pytest.mark.parametrize(
    ("model_events", "band_events", "message"),
    [
        ((("model", 1, 8, 0, 1),), (), "record 8"),
        ((), (("band", 1, 9, 0),), "record 9"),
        ((), (("band", 1, 1, 4),), "mode 4"),
        ((("model", 2, 0, 0, 1), ("model", 1, 0, 0, 0)), (), "time order"),
        ((("model", math.nan, 0, 0, 1),), (), "non-finite"),
        ((("model", 1, 0, 0, 2),), (), "invalid state"),
    ],
)
def test_recorded_model_states_reject_invalid_events(
    model_events,
    band_events,
    message,
):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuAirBandEvent,
        LxchuAirModelEvent,
        create_model_states,
    )

    events = tuple(
        LxchuAirModelEvent(time, note, part, shown)
        for kind, time, note, part, shown in model_events
        if kind == "model"
    )
    bands = tuple(
        LxchuAirBandEvent(time, note, mode) for _kind, time, note, mode in band_events
    )
    with pytest.raises(ValueError, match=message):
        create_model_states(8, events, bands)


def test_recorded_band_states_resolve_boundaries_and_separate_records():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuBandStateColumns,
        create_band_states,
    )

    states = create_band_states(
        LxchuBandStateColumns(
            time=(1.0, 2.0, 3.0, 4.0),
            note=(0, 1, 0, 0),
            state=(1, 1, 2, 3),
        ),
        3,
    )
    assert [states.has(record) for record in (0, 1, 2, -1, 3)] == [
        True,
        True,
        False,
        False,
        False,
    ]
    assert states.state_at(0, 0) == 0
    assert states.state_at(0, 119) == 0
    assert states.state_at(0, 120) == 1
    assert states.state_at(0, 359) == 1
    assert states.state_at(0, 360) == 2
    assert states.state_at(0, 480) == 3
    assert states.state_at(0, 100000) == 3
    assert states.state_at(1, 120) == 0
    assert states.state_at(1, 240) == 1
    assert states.state_at(2, 100000) == 0


def test_recorded_band_states_reject_malformed_columns():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuBandStateColumns,
        create_band_states,
    )

    with pytest.raises(ValueError, match="parallel"):
        create_band_states(
            LxchuBandStateColumns(time=(1.0,), note=(0,), state=()),
            1,
        )
    with pytest.raises(ValueError, match="record 5 of 3"):
        create_band_states(
            LxchuBandStateColumns(time=(1.0,), note=(5,), state=(1,)),
            3,
        )
    with pytest.raises(ValueError, match="out of time order"):
        create_band_states(
            LxchuBandStateColumns(
                time=(2.0, 1.0),
                note=(0, 0),
                state=(1, 2),
            ),
            1,
        )


def test_score_column_adapters_preserve_band_event_order():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuBandEvent,
        LxchuSlideEvent,
        LxchuAirBandEvent,
        band_columns_of,
        slide_columns_of,
        create_band_states,
        air_band_columns_of,
    )

    score = replace(
        _score("bpm 0 120", "tap 0 0-3"),
        band_events=(
            LxchuBandEvent(1.0, 0, 1),
            LxchuBandEvent(4.0, 0, 3),
        ),
        slide_events=(
            LxchuSlideEvent(1.5, 0, 1),
            LxchuSlideEvent(2.5, 0, 2),
        ),
        air_band_events=(
            LxchuAirBandEvent(2.0, 0, 0),
            LxchuAirBandEvent(3.0, 0, 3),
        ),
    )

    band = band_columns_of(score)
    assert band.time == (1.0, 4.0)
    assert band.note == (0, 0)
    assert band.state == (1, 3)
    assert create_band_states(band, 1).state_at(0, 120) == 1
    assert create_band_states(band, 1).state_at(0, 480) == 3
    assert slide_columns_of(score).state == (1, 2)
    assert air_band_columns_of(score).state == (0, 3)


def test_judge_visibility_attributes_by_part_not_phase_or_column_order():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuJudgeVisibilityColumns,
        compute_judge_visibility,
    )

    visibility = compute_judge_visibility(
        (_record(air=True),),
        LxchuJudgeVisibilityColumns(
            time=(2.0, 1.0, 0.5, 3.0),
            note=(0, 0, 0, 0),
            phase=(0, 0, 1, 2),
            part=(1, 2, 1, 1),
        ),
    )
    assert visibility.head == [2.0]
    assert visibility.air == [1.0]


def test_judge_visibility_accepts_independent_same_tick_and_unattributed_non_air():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuJudgeVisibilityColumns,
        compute_judge_visibility,
    )

    visibility = compute_judge_visibility(
        (_record(air=True), _record(air=True), _record()),
        LxchuJudgeVisibilityColumns(
            time=(1.0, 1.0, 2.0),
            note=(0, 0, 1),
            phase=(0, 0, 0),
            part=(1, 2, 1),
        ),
    )
    assert visibility.head[:2] == [1.0, 2.0]
    assert visibility.air[:2] == [1.0, math.inf]
    assert visibility.head[2] == math.inf
    assert math.isinf(visibility.air[2])

    unattributed = compute_judge_visibility(
        (_record(),),
        LxchuJudgeVisibilityColumns(
            time=(1.0,),
            note=(0,),
            phase=(0,),
            part=(0,),
        ),
    )
    assert unattributed.head == [1.0]


def test_judge_visibility_rejects_missing_attribution_and_invalid_columns():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuJudgeVisibilityColumns,
        compute_judge_visibility,
    )

    with pytest.raises(ValueError, match=r"attribution.*rebake"):
        compute_judge_visibility(
            (_record(air=True),),
            LxchuJudgeVisibilityColumns((1.0,), (0,), (0,), (0,)),
        )
    cases = (
        (LxchuJudgeVisibilityColumns((1.0,), (), (0,), (1,)), "parallel"),
        (
            LxchuJudgeVisibilityColumns((1.0,), (1,), (0,), (1,)),
            "record",
        ),
        (
            LxchuJudgeVisibilityColumns((math.nan,), (0,), (0,), (1,)),
            "finite",
        ),
        (
            LxchuJudgeVisibilityColumns((1.0,), (0,), (3,), (1,)),
            "phase",
        ),
        (
            LxchuJudgeVisibilityColumns((1.0,), (0,), (0,), (3,)),
            "part",
        ),
    )
    for columns, message in cases:
        with pytest.raises(ValueError, match=message):
            compute_judge_visibility((_record(),), columns)


def _play_states():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuBandEvent,
        LxchuSlideEvent,
        LxchuAirBandEvent,
        LxchuPlayTimeline,
        LxchuAirModelEvent,
        LxchuJudgeVisibilityColumns,
        create_play_states,
    )

    score = replace(
        _score("bpm 0 120", "tap 0 0-3", "tap 0 4-7"),
        air_model_events=(
            LxchuAirModelEvent(1.0, 0, 0xFFFA, True),
            LxchuAirModelEvent(2.0, 0, 0xFFFA, False),
        ),
        air_band_events=(
            LxchuAirBandEvent(1.0, 0, 0),
            LxchuAirBandEvent(2.0, 0, 3),
        ),
        band_events=(
            LxchuBandEvent(0.5, 1, 1),
            LxchuBandEvent(1.5, 1, 3),
        ),
        slide_events=(
            LxchuSlideEvent(0.25, 0, 0),
            LxchuSlideEvent(0.75, 0, 1),
        ),
    )
    timeline = LxchuPlayTimeline(
        score,
        LxchuJudgeVisibilityColumns(
            time=(0.5, 0.25, 0.75),
            note=(0, 0, 0),
            phase=(0, 0, 1),
            part=(1, 2, 1),
        ),
    )
    return create_play_states(timeline)


def test_play_states_initial_recorded_views_and_sink_replay():
    states = _play_states()

    assert states.playing is False
    assert states.live.model_states.has(0) is True
    assert states.live.model_states.has(0, 0xFFFA) is True
    assert states.live.model_states.shown_at(0, 0xFFFA, 120) is True
    assert states.live.model_states.shown_at(0, 0xFFFA, 240) is False
    assert states.live.model_states.mode_at(0, 120) == 0
    assert states.live.model_states.mode_at(0, 240) == 3
    assert states.live.band_states.has(1) is True
    assert states.live.band_states.has(0) is False
    assert states.live.band_states.state_at(1, 60) == 1
    assert states.live.band_states.state_at(1, 180) == 3
    assert states.live.visibility.head == [0.5, math.inf]
    assert states.live.visibility.air == [0.25, math.inf]

    slide = _Sink("slide")
    air = _Sink("airband")
    states.live.bands.add(slide)
    states.live.bands.add(air)
    assert slide.clears == 1
    assert slide.events == [(0, 0.25, 0), (0, 0.75, 1)]
    assert air.clears == 1
    assert air.events == [(0, 1.0, 0), (0, 2.0, 3)]


def test_play_states_playing_reset_appends_and_replays_live_bands():
    states = _play_states()
    slide = _Sink("slide")
    air = _Sink("airband")
    states.live.bands.add(slide)
    states.live.bands.add(air)

    states.set_playing(True)
    assert states.playing is True
    assert slide.clears == 2
    assert slide.events == []
    assert air.clears == 2
    assert air.events == []
    assert all(math.isinf(item) for item in states.live.visibility.head)
    assert all(math.isinf(item) for item in states.live.visibility.air)
    assert states.live.model_states.has(0, 0xFFFA) is True
    assert states.live.model_states.shown_at(0, 0xFFFA, 120) is False
    assert states.live.model_states.mode_at(0, 120) == 3
    assert states.live.band_states.state_at(1, 60) == 0

    states.model(0, 0xFFFA, 10, 1)
    states.model(0, 0xFFFA, 20, 1)
    states.model(0, 0xFFFA, 30, 0)
    assert states.live.model_states.shown_at(0, 0xFFFA, 9) is False
    assert states.live.model_states.shown_at(0, 0xFFFA, 10) is True
    assert states.live.model_states.shown_at(0, 0xFFFA, 29) is True
    assert states.live.model_states.shown_at(0, 0xFFFA, 30) is False

    states.model(1, 7, 5, 1)
    states.model(1, 7, 5, 0)
    states.model(1, 7, 5, 0)
    assert states.live.model_states.shown_at(1, 7, 5) is False

    states.band("band", 1, 10, 1)
    states.band("band", 1, 20, 1)
    states.band("band", 1, 30, 3)
    assert states.live.band_states.state_at(1, 10) == 1
    assert states.live.band_states.state_at(1, 29) == 1
    assert states.live.band_states.state_at(1, 30) == 3
    assert slide.events == []

    states.band("slide", 0, 20, 1)
    states.band("slide", 0, 30, 1)
    states.band("slide", 0, 40, 2)
    assert slide.events == [(0, 20 / 120, 1), (0, 40 / 120, 2)]
    assert air.events == []

    states.band("airband", 0, 15, 0)
    states.band("airband", 0, 25, 0)
    states.band("airband", 0, 35, 1)
    assert air.events == [(0, 15 / 120, 0), (0, 35 / 120, 1)]
    assert states.live.model_states.mode_at(0, 15) == 0
    assert states.live.model_states.mode_at(0, 25) == 0
    assert states.live.model_states.mode_at(0, 35) == 1

    late_slide = _Sink("slide")
    late_air = _Sink("airband")
    states.live.bands.add(late_slide)
    states.live.bands.add(late_air)
    assert late_slide.clears == 1
    assert late_slide.events == slide.events
    assert late_air.clears == 1
    assert late_air.events == air.events


def test_play_states_switch_back_restores_recorded_and_clears_live_history():
    states = _play_states()
    slide = _Sink("slide")
    states.live.bands.add(slide)

    states.set_playing(True)
    states.band("slide", 0, 20, 1)
    states.model(0, 0xFFFA, 10, 1)
    states.band("band", 1, 10, 2)
    states.judged(0, False, 100)
    states.judged(0, True, 50)
    assert slide.events == [(0, 20 / 120, 1)]
    assert states.live.visibility.head[0] == 100 / 120
    assert states.live.visibility.air[0] == 50 / 120

    states.set_playing(False)
    assert states.playing is False
    assert states.live.model_states.shown_at(0, 0xFFFA, 120) is True
    assert states.live.band_states.state_at(1, 60) == 1
    assert states.live.visibility.head == [0.5, math.inf]
    assert states.live.visibility.air == [0.25, math.inf]
    assert slide.clears == 3
    assert slide.events == [(0, 0.25, 0), (0, 0.75, 1)]

    states.set_playing(True)
    assert slide.clears == 4
    assert slide.events == []
    states.band("slide", 0, 20, 1)
    assert slide.events == [(0, 20 / 120, 1)]


def test_play_states_judged_only_lowers_cutoff_and_reset_controls_value():
    states = _play_states()
    states.judged(0, False, 120)
    states.judged(0, False, 60)
    states.judged(0, False, 180)
    states.judged(0, True, 30)
    assert states.live.visibility.head[0] == 60 / 120
    assert states.live.visibility.air[0] == 30 / 120
    states.set_playing(False)
    assert states.live.visibility.head == [0.5, math.inf]
    assert states.live.visibility.air == [0.25, math.inf]
    states.set_playing(True)
    assert all(math.isinf(value) for value in states.live.visibility.head)
    assert all(math.isinf(value) for value in states.live.visibility.air)


def test_timeline_adapter_reads_baked_lifecycle_events_and_judgments():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        LxchuPlayTimeline,
        create_play_states,
    )

    lifecycle = LxchuLifecycle(
        _score(
            "bpm 0 120",
            "tap 0 0-3",
            "hold 0..384 0-3",
            "  air up",
        )
    )
    timeline = LxchuPlayTimeline.from_lifecycle(lifecycle)
    assert timeline.score is lifecycle.score
    assert timeline.judge.time == tuple(
        item.step * (1.0 / 120.0) for item in lifecycle.judgments
    )
    assert timeline.judge.note == tuple(item.note_index for item in lifecycle.judgments)
    assert timeline.judge.phase == tuple(item.phase for item in lifecycle.judgments)
    assert timeline.judge.part == tuple(int(item.part) for item in lifecycle.judgments)

    states = create_play_states(timeline)
    for record, note in enumerate(lifecycle.score.notes):
        head_events = [
            item
            for item in lifecycle.judgments
            if item.note_index == record and item.phase == 0 and int(item.part) == 1
        ]
        air_events = [
            item
            for item in lifecycle.judgments
            if item.note_index == record and item.phase == 0 and int(item.part) == 2
        ]
        assert states.live.visibility.head[record] == (
            min((item.step for item in head_events), default=math.inf) * (1.0 / 120.0)
        )
        assert states.live.visibility.air[record] == (
            min((item.step for item in air_events), default=math.inf) * (1.0 / 120.0)
        )
