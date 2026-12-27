"""落雪 ``notes/matrix.test.ts`` 的迁移。"""

from __future__ import annotations

import numpy as np


def _same_bits(got: np.ndarray, want) -> bool:
    return all(
        int(np.array([value], dtype="f4").view("u4")[0])
        == int(np.array([expected], dtype="f4").view("u4")[0])
        for value, expected in zip(got, want)
    )


def test_note_write_matrix_preserves_rounding_y_and_signed_zeros():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_matrix import (  # noqa: E501
        write_matrix,
    )

    output = np.zeros(12, dtype="f4")
    write_matrix(output, 0, -38, 7, -100, 2, 1, 1.3)
    assert output[3] == np.float32(np.float32(0 * 0) + -38 + np.float32(-100 * 0))
    assert output[7] == np.float32(np.float32(-38 * 0) + 7 + np.float32(-100 * 0))
    assert output[11] == np.float32(np.float32(-38 * 0) + np.float32(7 * 0) - 100)

    with_y = np.zeros(12, dtype="f4")
    without_y = np.zeros(12, dtype="f4")
    write_matrix(with_y, 0, 3, 7, -100, 1, 1, 1)
    write_matrix(without_y, 0, 3, 0, -100, 1, 1, 1)
    assert with_y[7] == 7
    assert without_y[7] == 0
    assert (with_y[3], with_y[11]) == (without_y[3], without_y[11])

    write_matrix(output, 0, 1, 2, 3, 2, 4, 8)
    assert (output[0], output[5], output[10]) == (2, 4, 8)
    for index in (1, 2, 4, 6, 8, 9):
        assert np.float32(output[index]) == 0


def test_note_degenerate_matrices_preserve_origin_and_zero_signs():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_matrix import (  # noqa: E501
        write_matrix,
        write_joint_matrix,
        write_position_matrix,
        write_slide_head_matrix,
    )

    identity = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0)
    for writer, args in (
        (write_matrix, (0, 0, 0, 1, 1, 1)),
        (write_position_matrix, (0, 0, 0, 1, 1, 1)),
        (write_slide_head_matrix, (0, 0, 1, 1, 1)),
        (write_joint_matrix, (0, 0, 1, 1, 1)),
    ):
        output = np.zeros(12, dtype="f4")
        writer(output, 0, *args)
        assert [output[3], output[7], output[11]] == [0, 0, 0]
    for writer, args in (
        (write_matrix, (0, 0, 0, 1, 1, 1)),
        (write_position_matrix, (0, 0, 0, 1, 1, 1)),
        (write_joint_matrix, (0, 0, 1, 1, 1)),
    ):
        output = np.zeros(12, dtype="f4")
        writer(output, 0, *args)
        assert _same_bits(output, identity)

    output = np.zeros(12, dtype="f4")
    write_matrix(output, 0, 0, -0.0, 0, 1, 1, 1)
    assert output[3] == 0
    assert not np.signbit(output[3])
    assert output[7] == 0


def test_note_slide_and_joint_matrix_translation_rounding():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_matrix import (  # noqa: E501
        write_joint_matrix,
        write_slide_head_matrix,
    )

    output = np.zeros(12, dtype="f4")
    write_slide_head_matrix(output, 0, 5, 9, 3, 4, 5)
    assert output[3] == 5
    assert output[7] == 0
    assert output[11] == 9

    write_joint_matrix(output, 0, 5, 9, 3, 4, 5)
    assert output[7] == np.float32(np.float32(5 * 0) + np.float32(9 * 0))


def test_note_width_and_model_selection():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_matrix import (  # noqa: E501
        model_for,
        width_index,
        tap_model_for,
    )

    assert [width_index(value) for value in (0, 1, 2, 16, 17, 999)] == [
        0,
        0,
        1,
        15,
        15,
        15,
    ]
    assert width_index(-3) == 0
    assert model_for("tap", 1) == 81
    assert model_for("tap", 16) == 66
    assert model_for("mine", 1) == 145
    assert model_for("flick", 1) == 129
    assert (
        len(
            {
                model_for("tap", 4),
                model_for("mine", 4),
                model_for("flick", 4),
            }
        )
        == 3
    )
    assert tap_model_for(4, 0, False) == model_for("tap", 4)
    assert tap_model_for(4, 1, False) == model_for("tapAlt0", 4)
    assert tap_model_for(4, 1, True) == model_for("tapAlt1", 4)
    assert tap_model_for(1, 1, True) == 113
