"""落雪 ``render/passOrder.test.ts`` 的 frame pass 排序契约。

来源：maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``，
``packages/chunithm-chart-engine/src/render/passOrder.test.ts``。

Python 同时保留按 pass 调度的 ``order_draws`` 与上游通用的 ``order_pass``；
后者覆盖 2..7 全部排序模式，即使当前帧表只使用 3、5、6。
"""

from __future__ import annotations


def _item(name: str, key: int, depth: float, pass_index: int = 16):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.draw_queue import (
        scene_draw,
    )

    return scene_draw(
        pass_index=pass_index,
        key=key,
        depth=depth,
        action=lambda: None,
    ), name


def _ordered(entries, pass_index=16) -> list[str]:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.draw_queue import (
        order_draws,
    )

    named = [_item(name, key, depth, pass_index) for name, key, depth in entries]
    by_id = {id(draw): name for draw, name in named}
    return [by_id[id(draw)] for draw in order_draws(draw for draw, _ in named)]


def test_pass_order_key_ascending_then_depth_descending_stable():
    """迁移 ``orders by key ascending, then depth descending, keeping ties``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/render/passOrder.test.ts``。
    """
    draws = (
        ("a", 2, 1.0),
        ("b", 1, 5.0),
        ("c", 2, 9.0),
        ("d", 1, 5.0),
    )
    assert _ordered(draws) == ["b", "d", "c", "a"]


def test_pass_order_ignores_depth_for_key_only_mode():
    """迁移 ``ignores depth for key-only modes`` 的 pass 4 分支。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/render/passOrder.test.ts``。
    """
    draws = (
        ("a", 2, 1.0),
        ("b", 1, 5.0),
        ("c", 2, 9.0),
        ("d", 1, 5.0),
    )
    assert _ordered(draws, pass_index=4) == ["b", "d", "a", "c"]


def test_pass_order_depth_ascending_ignores_key():
    """迁移 ``orders by depth ascending``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/render/passOrder.test.ts``。
    """
    draws = (
        ("a", 2, 1.0),
        ("b", 1, 5.0),
        ("c", 2, 9.0),
        ("d", 1, 5.0),
    )
    assert _ordered(draws, pass_index=8) == ["a", "b", "d", "c"]


def test_pass_order_supports_every_upstream_sort_mode():
    """迁移 ``orders by key ascending then depth ascending`` 等全部模式分支。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/render/passOrder.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.draw_queue import (
        order_pass,
    )

    draws = (
        ("a", 2, 1.0),
        ("b", 1, 5.0),
        ("c", 2, 9.0),
        ("d", 1, 5.0),
    )
    named = [_item(name, key, depth) for name, key, depth in draws]
    by_id = {id(draw): name for draw, name in named}
    inputs = [draw for draw, _ in named]
    expected = {
        2: ["c", "b", "d", "a"],
        3: ["a", "b", "d", "c"],
        4: ["a", "c", "b", "d"],
        5: ["b", "d", "a", "c"],
        6: ["b", "d", "c", "a"],
        7: ["b", "d", "a", "c"],
    }
    for mode, wanted in expected.items():
        assert [by_id[id(draw)] for draw in order_pass(inputs, mode)] == wanted
        assert inputs == [draw for draw, _ in named]


def test_pass_order_keeps_input_and_arrival_order_for_ties():
    """迁移 ``does not change the input`` 和 ``keeps arrival order for ties``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/render/passOrder.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.draw_queue import (
        order_draws,
    )

    named = [
        _item("first", 7, 3.0, 16),
        _item("second", 7, 3.0, 16),
        _item("third", 7, 3.0, 16),
    ]
    draws = [draw for draw, _ in named]
    before = list(draws)
    by_id = {id(draw): name for draw, name in named}
    ordered = order_draws(draws)
    assert draws == before
    assert [by_id[id(draw)] for draw in ordered] == ["first", "second", "third"]

    depth_ties = [
        _item("first", 2, 3.0, 8),
        _item("second", 1, 3.0, 8),
        _item("third", 3, 3.0, 8),
    ]
    depth_by_id = {id(draw): name for draw, name in depth_ties}
    assert [
        depth_by_id[id(draw)] for draw in order_draws(entry for entry, _ in depth_ties)
    ] == [
        "first",
        "second",
        "third",
    ]


def test_pass_order_maps_frame_passes_to_upstream_sort_modes():
    """迁移 ``maps the frame passes to their sort modes``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/render/passOrder.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.draw_queue import (
        RENDER_PASSES,
        PASS_SORT_MODES,
        DEPTH_SNAPSHOT_FIRST_PASS,
        render_pass,
    )

    assert PASS_SORT_MODES == {
        4: 5,
        8: 3,
        12: 3,
        16: 6,
        24: 5,
    }
    assert 20 not in PASS_SORT_MODES
    assert DEPTH_SNAPSHOT_FIRST_PASS == 16
    assert render_pass(4).sort_mode == 5
    assert render_pass(8).sort_mode == 3
    assert render_pass(12).sort_mode == 3
    assert render_pass(16).sort_mode == 6
    assert render_pass(24).sort_mode == 5
    assert render_pass(20) is None
    assert tuple((entry.pass_index, entry.sort_mode) for entry in RENDER_PASSES) == (
        (4, 5),
        (8, 3),
        (12, 3),
        (16, 6),
        (24, 5),
    )
