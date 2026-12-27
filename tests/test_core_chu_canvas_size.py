"""落雪页面画布 backing 尺寸语义迁移。"""


def test_canvas_backing_follows_layout_dpr_and_fixed_resolution():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.canvas_size import (  # noqa: E501
        CANVAS_RESOLUTION_OPTIONS,
        CanvasSize,
        canvas_backing_size,
    )

    assert [item.value for item in CANVAS_RESOLUTION_OPTIONS] == [
        "auto",
        "1080p",
        "4k",
    ]
    assert canvas_backing_size(1560, 878, 1) == CanvasSize(1552, 873)
    assert canvas_backing_size(960, 540, 2) == CanvasSize(1920, 1080)
    assert canvas_backing_size(328, 184.5, 3.5) == CanvasSize(1136, 639)
    assert canvas_backing_size(3840, 2160, 3) == CanvasSize(1920, 1080)
    assert canvas_backing_size(850, 478, 1, "1080p") == CanvasSize(
        1920,
        1080,
    )
    assert canvas_backing_size(850, 478, 1, "4k") == CanvasSize(3840, 2160)
    assert canvas_backing_size(0, 0, 1) == CanvasSize(16, 9)
