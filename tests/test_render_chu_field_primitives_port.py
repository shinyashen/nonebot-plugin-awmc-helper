"""落雪 Field 矩阵与 wall 公开纯语义测试。"""

from __future__ import annotations

import struct

import numpy as np
import pytest


def test_field_matrix_layout_roundtrips_row_and_affine_data():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_primitives import (  # noqa: E501
        affine_to_webgl,
        matrix_to_webgl,
    )

    row = np.arange(1, 17, dtype=np.float32)
    assert matrix_to_webgl(row).tolist() == [
        1,
        5,
        9,
        13,
        2,
        6,
        10,
        14,
        3,
        7,
        11,
        15,
        4,
        8,
        12,
        16,
    ]
    affine = np.arange(1, 13, dtype=np.float32)
    assert affine_to_webgl(affine).tolist() == [
        1,
        5,
        9,
        0,
        2,
        6,
        10,
        0,
        3,
        7,
        11,
        0,
        4,
        8,
        12,
        1,
    ]
    with pytest.raises(TypeError):
        matrix_to_webgl(np.zeros(15, dtype=np.float32))
    affine[11] = np.nan
    with pytest.raises(TypeError):
        affine_to_webgl(affine)


def test_field_wall_selects_z_and_unpacks_vertices_and_colors():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_primitives import (  # noqa: E501
        FieldWallData,
        wall_z,
        wall_attributes,
        wall_vertex_bytes,
    )

    stride = 24
    template = bytearray(stride * 2)
    for vertex in range(2):
        offset = vertex * stride
        struct.pack_into("<fff", template, offset, vertex + 1, vertex + 2, -1)
        template[offset + 12 : offset + 16] = bytes(
            [10, 20, 30, 40] if vertex == 0 else [50, 60, 70, 80]
        )
        struct.pack_into("<ff", template, offset + 16, 0.25, vertex + 0.5)
    wall = FieldWallData(
        template=bytes(template),
        z_bits=(0x00000000, 0x40600000),
        stride=stride,
        count=2,
    )
    assert wall_z(wall, 0) == 0
    assert wall_z(wall, 1) == 3.5
    with pytest.raises(ValueError, match=r"0\.\.16"):
        wall_z(wall, 2)
    updated = wall_vertex_bytes(wall, 1)
    assert struct.unpack_from("<f", updated, 8)[0] == 3.5
    assert struct.unpack_from("<f", updated, 8 + stride)[0] == 3.5
    attributes = wall_attributes(wall, 1)
    assert attributes.a_position.tolist() == [
        1.0,
        2.0,
        3.5,
        2.0,
        3.0,
        3.5,
    ]
    assert attributes.a_color.tolist() == [
        float(np.float32(30 / 255)),
        float(np.float32(20 / 255)),
        float(np.float32(10 / 255)),
        float(np.float32(40 / 255)),
        float(np.float32(70 / 255)),
        float(np.float32(60 / 255)),
        float(np.float32(50 / 255)),
        float(np.float32(80 / 255)),
    ]
    assert attributes.a_uv0.tolist() == [0.25, 0.5, 0.25, 1.5]
