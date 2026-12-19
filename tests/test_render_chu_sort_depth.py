"""Field 排序深度的 upstream oracle 契约。"""

import pytest

CAMERA_A = (
    1.0,
    0.0,
    0.0,
    0.0,
    0.0,
    0.9620936512947083,
    -0.27271944284439087,
    -42.83967971801758,
    0.0,
    0.27271944284439087,
    0.9620936512947083,
    -57.87712860107422,
    0.0,
    0.0,
    0.0,
    1.0,
)
CAMERA_B = (
    2.298853635787964,
    0.0,
    0.0,
    0.0,
    0.0,
    4.086851119995117,
    0.0,
    0.0,
    0.0,
    0.0,
    -1.0006670951843262,
    -1.0006670951843262,
    0.0,
    0.0,
    -1.0,
    0.0,
)


def test_sort_depth_matches_reference_camera_oracle():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sort_depth import (
        SortDepthEnvironment,
        create_sort_depth_camera,
    )

    depth = create_sort_depth_camera(
        CAMERA_A,
        CAMERA_B,
        SortDepthEnvironment(fpcw=0x037F, mxcsr=0x1F80),
    )
    assert depth.primitive((0, 0, -65), 0) == pytest.approx(119.49288177490234)
    assert depth.primitive(
        (4, 1.5, -250),
        0.6000000238418579,
    ) == pytest.approx(296.58917236328125)
    assert depth.model(
        (1, 0, 0, -8, 0, 1, 0, 0, 0, 0, 1, -65),
        0.8299999833106995,
    ) == pytest.approx(118.66232299804688)


def test_sort_depth_rejects_unsupported_environment_and_non_f32():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sort_depth import (
        SortDepthError,
        SortDepthEnvironment,
        create_sort_depth_camera,
    )

    identity = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
    for fpcw in (0x007F, 0x027F, 0x037F):
        create_sort_depth_camera(
            identity,
            identity,
            SortDepthEnvironment(fpcw=fpcw, mxcsr=0x1F80),
        )
    with pytest.raises(SortDepthError):
        create_sort_depth_camera(
            identity,
            identity,
            SortDepthEnvironment(fpcw=0x1234, mxcsr=0x1F80),
        )
    depth = create_sort_depth_camera(
        identity,
        identity,
        SortDepthEnvironment(fpcw=0x027F, mxcsr=0x1F80),
    )
    with pytest.raises(SortDepthError):
        depth.model((1,) * 11, 0)
    with pytest.raises(SortDepthError):
        depth.primitive((1, 2), 0)
    with pytest.raises(SortDepthError):
        depth.model((1,) * 12, 0.1)
    with pytest.raises(SortDepthError):
        depth.model((1,) * 12, float("nan"))
