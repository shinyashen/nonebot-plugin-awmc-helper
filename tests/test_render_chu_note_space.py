"""落雪 ``notes/space.test.ts`` 的迁移。"""

from __future__ import annotations

import pytest


def _state(view_offset: float = 0.0):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        NoteSpaceState,
    )

    return NoteSpaceState(
        now_frames=0.0,
        speed=0.8,
        view_offset=view_offset,
        depth_scale=1.5,
    )


def test_space_lane_position_matches_reference_sequence():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        lane_position,
    )

    assert lane_position(0, 1) == -30
    assert lane_position(3, 2) == -16
    assert lane_position(3.5, 2) == -16
    assert lane_position(8, 1) == 2
    assert lane_position(16, 1) == 34
    assert lane_position(2, 3) == -18
    assert lane_position(0, 16) == 0


def test_space_depth_at_origin_symmetry_and_display_flag():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        ScrollTable,
        depth_at,
    )

    empty = ScrollTable()
    assert depth_at(_state(), 0, 1, 1, empty) == -65
    assert depth_at(_state(), 10, 1, 1, empty) == -77
    assert depth_at(_state(), -10, 1, 1, empty) == -53
    with_offset = _state(100)
    assert depth_at(with_offset, 5, 0, 1, empty) == depth_at(
        _state(),
        5,
        0,
        1,
        empty,
    )
    assert depth_at(with_offset, 5, 1, 1, empty) != depth_at(
        _state(),
        5,
        1,
        1,
        empty,
    )


def test_space_speed_at_reads_covering_nonzero_rows_and_scanned_parity():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        ScrollRow,
        ScrollTable,
        speed_at,
    )

    empty = ScrollTable()
    assert speed_at(empty, 0) == 1
    assert speed_at(empty, 1234.5) == 1
    table = ScrollTable(
        (
            ScrollRow(0, 100, 2),
            ScrollRow(100, 200, 0),
        )
    )
    assert speed_at(table, 50) == 2
    assert speed_at(table, 150) == 1
    assert speed_at(table, 250) == 1

    rows = tuple(
        ScrollRow(start, start + 100, value)
        for start, value in ((0, 2), (100, 3), (200, 4))
    )
    scanned = ScrollTable(rows)
    indexed = ScrollTable(rows)
    indexed.register_immutable()
    for query in (-10, 0, 1, 99, 100, 150, 199, 200, 299, 300, 1000):
        assert speed_at(indexed, query) == speed_at(scanned, query)


@pytest.mark.parametrize("shift", [1, 2])
def test_space_hit_depth_stabilizes_early_anchor(shift):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        ScrollTable,
        depth_at,
        bind_hit_depth,
        select_hit_depth,
    )

    state = _state()
    set_multiplier = bind_hit_depth(
        state,
        ((100.0,),),
        ((11,),),
    )
    select_hit_depth(state, 0)
    baseline = depth_at(state, 10, 0, 0, ScrollTable())
    set_multiplier(shift)
    adjusted = depth_at(state, 10, 0, 0, ScrollTable())
    if shift > 1:
        assert adjusted != baseline
