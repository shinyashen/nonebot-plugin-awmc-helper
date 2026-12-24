"""中二统一绘制队列的上游 pass 契约。"""

from __future__ import annotations

import pytest


def _draw(pass_index: int, key: int, depth: float, name: str):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.draw_queue import (
        scene_draw,
    )

    return scene_draw(
        pass_index=pass_index,
        key=key,
        depth=depth,
        action=lambda: None,
    ), name


def test_scene_draws_use_upstream_pass_order_and_sort_modes():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.draw_queue import (
        order_draws,
    )

    entries = [
        _draw(24, 2, 9.0, "pass24-key2"),
        _draw(16, 4, 2.0, "pass16-key4-near"),
        _draw(8, 9, 3.0, "pass8-depth3"),
        _draw(4, 8, 9.0, "pass4-key8-first"),
        _draw(16, 3, 5.0, "pass16-key3"),
        _draw(8, 1, -2.0, "pass8-depth-2"),
        _draw(4, 8, -5.0, "pass4-key8-second"),
        _draw(16, 4, 7.0, "pass16-key4-far"),
        _draw(12, 1, 5.0, "pass12"),
    ]
    ordered = order_draws(entry for entry, _ in entries)
    names = [name for _, name in entries]
    by_id = {id(entry): name for entry, name in entries}
    assert [by_id[id(entry)] for entry in ordered] == [
        "pass4-key8-first",
        "pass4-key8-second",
        "pass8-depth-2",
        "pass8-depth3",
        "pass12",
        "pass16-key3",
        "pass16-key4-far",
        "pass16-key4-near",
        "pass24-key2",
    ]
    assert set(names) >= {"pass8-depth3", "pass8-depth-2"}


def test_scene_draw_rejects_non_binary32_depth():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.draw_queue import (
        DrawQueueError,
        scene_draw,
    )

    with pytest.raises(DrawQueueError, match="binary32"):
        scene_draw(
            pass_index=8,
            key=1,
            depth=1.0000000001,
            action=lambda: None,
        )


def test_scene_draw_rejects_unknown_pass_or_non_u16_key():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.draw_queue import (
        DrawQueueError,
        scene_draw,
    )

    with pytest.raises(DrawQueueError, match="pass"):
        scene_draw(pass_index=0, key=1, depth=0.0, action=lambda: None)
    with pytest.raises(DrawQueueError, match="key"):
        scene_draw(pass_index=8, key=0x10000, depth=0.0, action=lambda: None)


def test_order_draws_revalidates_foreign_drawables_like_frame_host():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.draw_queue import (
        DrawQueueError,
        order_draws,
    )

    class ForeignDraw:
        pass_index = 8
        key = 1
        depth = 0.0

        def draw(self) -> None:
            pass

    valid = ForeignDraw()
    assert order_draws((valid,)) == (valid,)
    valid.key = 0x10000
    with pytest.raises(DrawQueueError, match="key"):
        order_draws((valid,))
    valid.key = 1
    valid.depth = float("nan")
    with pytest.raises(DrawQueueError, match="binary32"):
        order_draws((valid,))
    valid.depth = 0.0
    valid.draw = None  # type: ignore[method-assign]
    with pytest.raises(DrawQueueError, match="draw"):
        order_draws((valid,))
