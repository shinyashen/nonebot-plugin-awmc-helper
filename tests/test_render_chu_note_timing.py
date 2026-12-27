"""落雪 ``notes/timing.test.ts`` 的迁移。"""

from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest


def _score(rows=((100.0, 200.0, 2.0),)):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        ScrollTable,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_timing import (  # noqa: E501
        NoteTimelineScore,
    )

    return NoteTimelineScore(
        records=(),
        timeline={7: rows},
        scroll=ScrollTable(),
    )


def _state(now_frames=0.0, view_offset=0.0):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_timing import (  # noqa: E501
        NoteTimingState,
    )

    return NoteTimingState(
        now_frames=now_frames,
        speed=0.8,
        view_offset=view_offset,
        depth_scale=1.5,
    )


def _record(
    *,
    time_ms=0.0,
    primary_type=0,
    secondary_type=0,
    head_key=0,
    tail_key=0,
    primary_end_time_ms=0.0,
    secondary_end_time_ms=0.0,
):
    return SimpleNamespace(
        time_ms=time_ms,
        primary_type=primary_type,
        secondary_type=secondary_type,
        head_key=head_key,
        tail_key=tail_key,
        primary_end_time_ms=primary_end_time_ms,
        secondary_end_time_ms=secondary_end_time_ms,
    )


def test_timing_frame_millisecond_conversion_and_timeline_integral():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_timing import (  # noqa: E501
        to_ms,
        to_frames,
        timeline_integral,
    )

    assert to_ms(300) == 5000
    assert to_frames(to_ms(300)) == 300
    assert to_frames(5000) == 300
    score = _score()
    assert timeline_integral(score, 7, 0, 50) == 50
    assert timeline_integral(score, 7, 0, 150) == 200
    assert timeline_integral(score, 7, 0, 250) == 350
    assert timeline_integral(score, 7, 150, 250) == 300
    assert timeline_integral(score, 7, 100, 200) == 300
    assert timeline_integral(score, 99, 0, 50) == 50
    assert timeline_integral(score, 7, 200, 100) == 100

    negative_zero = timeline_integral(score, 7, 0, -0.0)
    positive_zero = timeline_integral(score, 7, 0, 0.0)
    assert np.signbit(negative_zero)
    assert not np.signbit(positive_zero)


def test_timing_map_find_and_frame_effective_values():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_timing import (  # noqa: E501
        to_ms,
        map_find,
        to_frames,
        frame_delta,
        effective_time,
        timeline_integral,
    )

    score = _score()
    assert map_find(score, 7) is not None
    assert map_find(score, 8) is None
    assert map_find(score, -1) is None
    with pytest.raises(TypeError):
        map_find(score, math.nan)
    with pytest.raises(TypeError):
        map_find(score, 7.9)

    assert frame_delta(_state(), score, 7, 12, True) == 18
    assert frame_delta(_state(), score, -1, 12, True) == 12
    assert frame_delta(_state(), score, 7, 12, False) == 12
    assert effective_time(_state(), score, 7, 300) == to_frames(
        timeline_integral(score, 7, 0, to_ms(300))
    )


def test_timing_long_note_and_end_position_flags():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_timing import (  # noqa: E501
        end_position,
        is_long_note,
    )

    assert is_long_note(_record(primary_type=1), 0)
    assert not is_long_note(_record(primary_type=0), 0)
    record = _record(primary_type=0, secondary_type=5)
    assert not is_long_note(record, 0)
    assert is_long_note(record, 1)
    ended = _record(
        primary_type=1,
        secondary_type=5,
        primary_end_time_ms=3,
        secondary_end_time_ms=4,
    )
    assert end_position(ended, 0) == 3
    assert end_position(ended, 1) == 4


def test_timing_spawn_and_window_predicates_return_boolean_and_validate_flags():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_timing import (  # noqa: E501
        passed_line,
        spawn_predicate,
        window_predicate,
    )

    score = _score()
    state = _state()
    assert isinstance(
        spawn_predicate(state, score, _record(time_ms=300)),
        bool,
    )
    long = _record(
        time_ms=300,
        primary_type=1,
        primary_end_time_ms=300,
    )
    assert isinstance(spawn_predicate(state, score, long), bool)
    assert isinstance(
        window_predicate(state, score, 7, 300, 1, 1),
        bool,
    )
    assert isinstance(passed_line(state, score, 7, 300, 1), bool)
    with pytest.raises(TypeError, match="integer"):
        window_predicate(state, score, 7, 300, 1.5, 1)
