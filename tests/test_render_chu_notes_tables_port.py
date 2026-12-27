"""落雪公开 Note 查表常量与 play timing 页语义测试。"""

from __future__ import annotations

import math

import pytest


def test_note_tables_constants_and_row_lookup_boundaries():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.notes_tables import (  # noqa: E501
        ONE_BITS,
        SIGN_MASK,
        LONG_TYPES,
        SPEED_ROWS,
        NOTE_FIELDS,
        NOTE_STRIDE,
        NOTE_WIDTHS,
        TIMING_ROWS,
        EVENT_STRIDE,
        SPACE_FIELDS,
        MODEL_INDICES,
        DEPTH_INIT_BITS,
        SPAWN_CONSTANTS,
        SPEED_LOWER_BOUND,
        SLIDE_MODEL_INDICES,
        LONG_SECONDARY_TYPES,
        model_for_width,
        slide_model_for,
        speed_for_row_index,
        play_timing_for_row_index,
    )

    assert SPAWN_CONSTANTS["depthOrigin"] == -65
    assert NOTE_FIELDS["primaryType"] == 16
    assert SPACE_FIELDS["scrollStride"] == 32
    assert EVENT_STRIDE == 32
    assert NOTE_STRIDE == 356
    assert LONG_TYPES == (1, 2, 9, 10, 12)
    assert LONG_SECONDARY_TYPES == (5, 8)
    assert len(SPEED_ROWS) == 62
    assert len(TIMING_ROWS) == 41
    assert (DEPTH_INIT_BITS, ONE_BITS, SIGN_MASK) == (
        3323740160,
        1065353216,
        2147483648,
    )
    assert NOTE_WIDTHS == tuple(range(1, 17))
    assert all(len(row) == 16 for row in MODEL_INDICES.values())
    assert [row[0][0] for row in SLIDE_MODEL_INDICES] == [17, 49, 305]

    assert speed_for_row_index(0) == 0.800000011920929
    assert speed_for_row_index(len(SPEED_ROWS)) == SPEED_LOWER_BOUND
    assert speed_for_row_index(-1) == SPEED_LOWER_BOUND
    assert speed_for_row_index(2**32) == 0.800000011920929
    assert play_timing_for_row_index(0) == -2
    assert play_timing_for_row_index(21) == 0.1
    assert play_timing_for_row_index(41) == 0
    with pytest.raises(TypeError):
        speed_for_row_index(1.5)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        play_timing_for_row_index(True)  # type: ignore[arg-type]

    assert model_for_width("tap", 0) == 81
    assert model_for_width("tap", 99) == 66
    assert model_for_width("tap", -1) == 81
    assert model_for_width("tap", 1.5) == 81  # type: ignore[arg-type]
    assert slide_model_for(0, "head", 0) == 17
    assert slide_model_for(3, "head", 99) == 290
    assert slide_model_for(-1, "joint", 1) == 32
    assert slide_model_for(1, "jointAir", 0) == 289
    with pytest.raises(TypeError):
        model_for_width("unknown", 0)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        slide_model_for(0, "tail", 0)  # type: ignore[arg-type]


def test_play_timing_options_and_seconds_match_60hz_table():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.play_timing import (  # noqa: E501
        PLAY_TIMING_OPTIONS,
        DEFAULT_PLAY_TIMING_ROW,
        play_timing_seconds,
    )

    assert len(PLAY_TIMING_OPTIONS) == 41
    assert PLAY_TIMING_OPTIONS[0].value == "0"
    assert PLAY_TIMING_OPTIONS[0].label == "-2.0"
    assert DEFAULT_PLAY_TIMING_ROW == 20
    assert PLAY_TIMING_OPTIONS[20].label == "0.0"
    assert PLAY_TIMING_OPTIONS[40].label == "+2.0"
    assert play_timing_seconds(20) == 0
    assert play_timing_seconds(0) == -2 / 60
    assert play_timing_seconds(21) == 0.10000000149011612 / 60
    assert play_timing_seconds(40) == 2 / 60
    for invalid in (-1, 41, 1.5, math.nan, True):
        with pytest.raises(ValueError, match="Invalid"):
            play_timing_seconds(invalid)  # type: ignore[arg-type]
