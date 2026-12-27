"""落雪 ``notes/placement.test.ts`` 的迁移。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np


def _record(*, time_ms=0.0, lane=0, width_index=0, timeline_key=0):
    return SimpleNamespace(
        time_ms=time_ms,
        lane=lane,
        width_index=width_index,
        timeline_key=timeline_key,
    )


def test_note_placement_zero_y_scale_width_and_time():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        note_placement,
    )

    placement = note_placement.compute_placement(
        _record(lane=3, width_index=1),
        16,
    )
    assert placement.y == 0
    assert placement.sy == 1
    assert note_placement.placement_scale(16, 16) == 1
    assert note_placement.placement_scale(8, 16) == 0.5
    assert note_placement.placement_scale(3, 16) == np.float32(3) / np.float32(16)
    assert note_placement.placement_scale(8, None) == 1
    assert note_placement.placement_scale(8, 0) == 1
    assert note_placement.placement_scale(8, -4) == 1

    assert note_placement.placement_width(_record(width_index=0)) == 1
    assert note_placement.placement_width(_record(width_index=15)) == 16
    assert note_placement.placement_width(_record(width_index=99)) == 0
    timed = note_placement.compute_placement(
        _record(time_ms=1000, timeline_key=7),
        16,
    )
    assert timed.time_frames == np.float32(
        np.float32(1000) * note_placement.FRAMES_PER_MS
    )
    assert timed.timeline_key == 7


def test_note_flat_and_long_model_selection():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        TAP_MODELS,
        MINE_MODELS,
        FLICK_MODELS,
        TAP_ALT0_MODELS,
        TAP_ALT1_MODELS,
        HOLD_HEAD_MODELS,
        HOLD_TAIL_MODELS,
        HOLD_TAIL_AIR_MODELS,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_placement import (  # noqa: E501
        flat_model_for,
        hold_tail_model_for,
        slide_head_model_for,
        slide_joint_model_for,
    )

    assert flat_model_for(0, 0, False, 0) == TAP_MODELS[0]
    assert flat_model_for(4, 0, False, 0) == TAP_MODELS[0]
    assert flat_model_for(0, 1, False, 0) == TAP_ALT0_MODELS[0]
    assert flat_model_for(0, 1, True, 0) == TAP_ALT1_MODELS[0]
    assert flat_model_for(4, 1, False, 3) == TAP_ALT0_MODELS[3]
    assert flat_model_for(11, 0, False, 0) == MINE_MODELS[0]
    assert flat_model_for(6, 0, False, 0) == FLICK_MODELS[0]
    for primary_type in (2, 3, 5, 7, 9, 10, 12):
        assert flat_model_for(primary_type, 0, False, 0) is None
    assert flat_model_for(1, 0, False, 0) == HOLD_HEAD_MODELS[0]
    assert flat_model_for(1, 1, False, 4) == TAP_ALT0_MODELS[4]
    assert flat_model_for(1, 1, True, 4) == TAP_ALT1_MODELS[4]
    assert hold_tail_model_for(False, 3) == HOLD_TAIL_MODELS[3]
    assert hold_tail_model_for(True, 3) == HOLD_TAIL_AIR_MODELS[3]
    assert flat_model_for(11, 0, False, 15) == MINE_MODELS[15]
    assert flat_model_for(6, 0, False, 15) == FLICK_MODELS[15]
    assert slide_head_model_for(0, 0, False, 0) == 17
    assert slide_head_model_for(1, 0, False, 0) == 49
    assert slide_head_model_for(2, 0, False, 0) == 305
    assert slide_joint_model_for(0, True, 0) == HOLD_TAIL_AIR_MODELS[0]
