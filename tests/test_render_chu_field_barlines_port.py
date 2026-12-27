"""落雪 ``field/barlines.ts`` 的公开语义测试。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np


def test_barline_positions_reuse_capacity_and_apply_window_and_depth_filters():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        ScrollTable,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_barlines import (  # noqa: E501
        BAR_CAPACITY,
        create_barline_positions,
    )

    score = SimpleNamespace(
        timeline={0: ((1000.0, 1500.0, 2.0),)},
        bar_times=(0.0, 500.0, 1000.0, 1200.0, 1500.0, 3000.0),
        scroll=ScrollTable(),
    )
    positions_at = create_barline_positions()
    first = positions_at(score, 1.0, 1, 1.0)
    assert repr(first.base) == repr(positions_at(score, 1.0, 1, 1.0).base)
    assert BAR_CAPACITY == 512
    np.testing.assert_allclose(
        first,
        [-65.000011, -101.0, -155.0, -290.0],
        atol=1e-5,
    )
    np.testing.assert_allclose(
        positions_at(score, 1.0, 1, 0.0),
        [-65.000011, -65.000011, -65.000011, -65.000011],
        atol=1e-5,
    )


def test_barline_positions_adapt_lxchu_timeline_without_changing_result():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        ScrollTable,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_events import (  # noqa: E501
        LxchuBpmEvent,
        LxchuTimeline,
        LxchuSpeedEvent,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_barlines import (  # noqa: E501
        create_barline_positions,
    )

    timeline = LxchuTimeline(
        bpms=(LxchuBpmEvent(0, 120.0),),
        meters=(),
        speeds=(LxchuSpeedEvent(192, 288, 2.0, 0),),
        scrolls=(),
    )
    score = SimpleNamespace(
        timeline=timeline,
        bar_times=(0.0, 1000.0, 1500.0),
        scroll=ScrollTable(),
    )
    result = create_barline_positions()(score, 1.0, 1, 1.0)
    np.testing.assert_allclose(result, [-65.000011, -155.0], atol=1e-5)


def test_barline_scale_uses_double_precision_before_float32_result():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_barlines import (  # noqa: E501
        barline_scale,
    )

    projection = np.array(
        [
            1.0,
            0.0,
            0.0,
            0.0,
            0.0,
            1.0,
            0.0,
            0.5,
            0.0,
            0.0,
            1.0,
            0.0,
            0.0,
            0.0,
            1.0,
            1.0,
        ],
        dtype=np.float32,
    )
    assert barline_scale(projection, 0.0) == 0.012775772251188755
