"""落雪页面已提交画面快照订阅语义测试。"""

from __future__ import annotations

import math


def test_preview_live_state_notifies_only_changed_values_and_unsubscribes():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.preview_live_state import (  # noqa: E501
        PreviewFrameStats,
        create_preview_live_state,
    )

    state = create_preview_live_state()
    times: list[float] = []
    plays: list[object] = []
    charts: list[object] = []
    frames: list[object] = []
    unsubscribe_time = state.time.subscribe(
        lambda: times.append(state.time.get_snapshot())
    )
    state.play.subscribe(lambda: plays.append(state.play.get_snapshot()))
    state.chart.subscribe(lambda: charts.append(state.chart.get_snapshot()))
    state.frame_stats.subscribe(lambda: frames.append(state.frame_stats.get_snapshot()))

    state.set_seconds(1)
    state.set_seconds(1)
    assert times == [1.0]
    state.set_seconds(-0.0)
    state.set_seconds(0.0)
    assert len(times) == 3
    state.set_seconds(math.nan)
    state.set_seconds(math.nan)
    assert len(times) == 4
    unsubscribe_time()
    state.set_seconds(2)
    assert len(times) == 4

    play = object()
    state.set_play_stats(play)
    state.set_play_stats(play)
    assert plays == [play]
    chart = object()
    state.set_chart(chart)
    state.set_chart(chart)
    assert charts == [chart, chart]
    stats = PreviewFrameStats(60, 60, 4, 6, 640, 360)
    state.set_frame_stats(stats)
    state.set_frame_stats(stats)
    assert frames == [stats]
    assert stats.as_snapshot() == {
        "fps": 60,
        "callbacksPerSecond": 60,
        "averageWorkMs": 4,
        "maximumWorkMs": 6,
        "width": 640,
        "height": 360,
    }
