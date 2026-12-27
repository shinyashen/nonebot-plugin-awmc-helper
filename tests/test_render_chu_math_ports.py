"""落雪 ``math/matrix.ts`` 与 ``math/trig.ts`` 的公开合同测试。"""

from __future__ import annotations

import struct


def _f32_bits(values):
    return [struct.unpack("<I", struct.pack("<f", float(value)))[0] for value in values]


def test_math_matrix_public_exports_match_existing_binary32_primitives():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.math_matrix import (  # noqa: E501
        EffectCamera,
        scale_by,
        translate,
        normalize3,
        set_identity,
        inverse_affine,
        request_matrix,
        rotate_degrees,
        multiply_affine,
    )

    matrix = set_identity()
    assert matrix == [
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
    ]
    out = [0.0] * 16
    assert set_identity(out) is out
    assert out == matrix

    translate(matrix, 4.0, 5.0, 6.0)
    scale_by(matrix, 2.0, -3.0, 0.5)
    assert _f32_bits(matrix) == _f32_bits(
        [
            2.0,
            0.0,
            0.0,
            0.0,
            0.0,
            -3.0,
            0.0,
            0.0,
            0.0,
            0.0,
            0.5,
            0.0,
            4.0,
            5.0,
            6.0,
            1.0,
        ]
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        effects_math,
    )

    assert inverse_affine(matrix) == effects_math.inverse_affine(matrix)
    assert multiply_affine(matrix, matrix) == effects_math.multiply_affine(
        matrix,
        matrix,
    )

    rotated = set_identity()
    rotate_degrees(rotated, 0.0, 0.0, 90.0)
    assert rotated[0] == 0.0
    assert rotated[1] == 1.0
    assert rotated[4] == -1.0
    assert abs(rotated[5]) < 1e-6

    vector = [3.0, 4.0, 0.0]
    normalize3(vector)
    assert _f32_bits(vector) == _f32_bits([0.6, 0.8, 0.0])
    unchanged = [1.0, 0.0, 0.0]
    normalize3(unchanged)
    assert _f32_bits(unchanged) == _f32_bits([1.0, 0.0, 0.0])

    requested = request_matrix((1.0, 2.0, 3.0), (4.0, 5.0, 6.0), True)
    assert requested[0] == -4.0
    assert requested[4] == 0.0
    assert requested[5] == 5.0
    assert requested[10] == 6.0
    assert requested[12:15] == [1.0, 2.0, 3.0]

    camera = EffectCamera(position=(0.0, 0.0, 10.0))
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.math_matrix import (  # noqa: E501
        camera_facing,
    )

    facing = set_identity()
    camera_facing(facing, camera)
    assert facing == set_identity()


def test_math_trig_public_single_value_and_shared_pair_exports():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.math_trig import (
        sin_angle_code,
        sin_cos_angle_code,
    )

    for angle in (0, 0x2000, 0x4000, 0x6000, 0x8000, 0xA000, 0xE000, 0x12345):
        sine, cosine = sin_cos_angle_code(angle)
        assert sine == sin_angle_code(angle)
        assert -1.0 <= sine <= 1.0
        assert -1.0 <= cosine <= 1.0
