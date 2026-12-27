"""落雪 ``notes/camera.test.ts`` 的迁移。"""

from __future__ import annotations

import numpy as np
import pytest


def _bits(value: float) -> int:
    return int(np.array([value], dtype="<f4").view("<u4")[0])


def test_note_camera_square_wide_portrait_and_caller_storage():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_camera import (  # noqa: E501
        NOTE_CAMERA,
        camera_view_projection,
    )

    square = camera_view_projection(NOTE_CAMERA, 1024, 1024)
    assert [_bits(value) for value in square] == [
        _bits(np.float32(value)) for value in NOTE_CAMERA.base
    ]
    wide = camera_view_projection(NOTE_CAMERA, 1280, 720)
    for index in range(16):
        if index == NOTE_CAMERA.aspect_entry:
            continue
        assert _bits(wide[index]) == _bits(square[index])
    assert _bits(wide[NOTE_CAMERA.aspect_entry]) != _bits(
        square[NOTE_CAMERA.aspect_entry]
    )
    portrait = camera_view_projection(NOTE_CAMERA, 600, 900)
    np.testing.assert_array_equal(portrait, square)

    output = np.zeros(16, dtype="f4")
    returned = camera_view_projection(
        NOTE_CAMERA,
        1280,
        720,
        output,
    )
    assert returned is output
    assert _bits(output[0]) == _bits(wide[0])


@pytest.mark.parametrize(
    ("width", "height"),
    [
        (0, 100),
        (100, 0),
        (-1, 100),
        (float("nan"), 100),
        (100, float("inf")),
    ],
)
def test_note_camera_rejects_invalid_size(width, height):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_camera import (  # noqa: E501
        NOTE_CAMERA,
        camera_view_projection,
    )

    with pytest.raises(ValueError, match="positive and finite"):
        camera_view_projection(NOTE_CAMERA, width, height)


def test_note_camera_rejects_bad_destination_and_template_invariants():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_camera import (  # noqa: E501
        NOTE_CAMERA,
        camera_view_projection,
    )

    with pytest.raises(ValueError, match="sixteen floats"):
        camera_view_projection(
            NOTE_CAMERA,
            100,
            100,
            np.zeros(12, dtype="f4"),
        )
    assert all(float(np.float32(value)) == value for value in NOTE_CAMERA.base)
    assert 0 <= NOTE_CAMERA.aspect_entry < 16
    assert len(NOTE_CAMERA.base) == 16
