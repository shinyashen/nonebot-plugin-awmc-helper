"""落雪 ``notes/worldMatrix.test.ts`` 的迁移。"""

from __future__ import annotations

import math

import numpy as np
import pytest

IDENTITY = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0)


def _bits(value: float) -> int:
    return int(np.array([value], dtype="<f4").view("<u4")[0])


def test_world_multiply_identity_and_rounding_order():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.world_matrix import (  # noqa: E501
        multiply_affine,
    )

    left = (2, 0, 0, 5, 0, 3, 0, 7, 0, 0, 4, 9)
    np.testing.assert_array_equal(
        multiply_affine(left, IDENTITY),
        np.asarray(left, dtype="f4"),
    )
    a = (
        2.791168212890625,
        1.8977943658828735,
        2.62687611579895,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        1,
        0,
    )
    b = (
        3.961275815963745,
        0,
        0,
        0,
        float(np.float32(3.0165562629699707)),
        1,
        0,
        0,
        float(np.float32(2.587608814239502)),
        0,
        1,
        0,
    )
    expected = float(
        np.float32(
            np.float32(np.float32(0 * 0) + np.float32(a[2] * b[8]))
            + np.float32(np.float32(a[1] * b[4]) + np.float32(a[0] * b[0]))
        )
    )
    assert _bits(float(multiply_affine(a, b)[0])) == _bits(expected)
    assert expected == 23.578720092773438
    once = float(np.float32(a[3] * 0 + a[2] * b[8] + a[1] * b[4] + a[0] * b[0]))
    assert _bits(once) != _bits(expected)


def test_world_affine_and_multiply_validate_exact_operands():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.world_matrix import (  # noqa: E501
        WorldMatrixError,
        affine,
        multiply_affine,
    )

    with pytest.raises(WorldMatrixError, match="twelve values"):
        affine((1, 2, 3), "x")
    with pytest.raises(WorldMatrixError, match="twelve values"):
        affine((*([0] * 12), 1), "x")
    with pytest.raises(WorldMatrixError, match="twelve values"):
        multiply_affine(
            (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 9),
            IDENTITY,
        )
    with pytest.raises(WorldMatrixError, match="exact float32"):
        affine((1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 0.1), "x")
    with pytest.raises(WorldMatrixError, match="finite"):
        affine((1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, math.nan), "x")


def test_world_translation_column_and_order_dependence():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.world_matrix import (  # noqa: E501
        multiply_affine,
    )

    a = (0, -2, 0, 10, 3, 0, 0, 20, 0, 0, 4, 30)
    b = (1, 0, 0, 1, 0, 1, 0, 2, 0, 0, 1, 3)
    got = tuple(float(value) for value in multiply_affine(a, b))
    assert got[3:4] == (6,)
    assert got[7:8] == (23,)
    assert got[11:12] == (42,)
    rotation = (0, -1, 0, 1, 1, 0, 0, 2, 0, 0, 1, 3)
    np.testing.assert_array_equal(
        multiply_affine(IDENTITY, rotation),
        np.asarray(rotation, dtype="f4"),
    )
    translate = (1, 0, 0, 5, 0, 1, 0, 0, 0, 0, 1, 0)
    scale = (2, 0, 0, 0, 0, 3, 0, 0, 0, 0, 4, 0)
    assert not np.array_equal(
        multiply_affine(translate, scale),
        multiply_affine(scale, translate),
    )


def test_world_compose_matrix_uses_mesh_on_right():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.world_matrix import (  # noqa: E501
        multiply_affine,
        compose_world_matrix,
    )

    note = (1, 0, 0, 3, 0, 1, 0, 4, 0, 0, 1, 5)
    np.testing.assert_array_equal(
        compose_world_matrix(note, None),
        np.asarray(note, dtype="f4"),
    )
    note2 = (1, 0, 0, 5, 0, 1, 0, 0, 0, 0, 1, 0)
    mesh = (0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0)
    np.testing.assert_array_equal(
        compose_world_matrix(note2, mesh),
        multiply_affine(note2, mesh),
    )
