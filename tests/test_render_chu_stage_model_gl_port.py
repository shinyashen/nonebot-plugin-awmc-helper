"""Stage model VAO attribute 映射合同。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest


def _element(semantic, kind, index, offset, size=4):
    return SimpleNamespace(
        semantic=semantic,
        type=kind,
        index=index,
        offset=offset,
        size=size,
    )


def test_stage_shape_attribute_mapping_matches_stage_shader_locations():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_model_gl import (  # noqa: E501
        stage_shape_attributes,
    )

    shape = SimpleNamespace(
        ref=7,
        name="mesh",
        layout=(
            _element(3, 8, 0, 0),  # normal
            _element(10, 8, 1, 4),  # color1
            _element(0, 2, 0, 8, 12),  # position
            _element(5, 1, 0, 20, 8),  # uv0
            _element(5, 1, 1, 28, 8),  # uv1
            _element(1, 8, 0, 36),  # weight0
            _element(2, 8, 0, 40),  # weight1
            _element(6, 8, 0, 44),  # tangent
            _element(10, 8, 0, 48),  # color
        ),
    )
    material = SimpleNamespace(
        has_normals=True,
        normal_map=SimpleNamespace(slot=4),
    )
    attributes = stage_shape_attributes(shape, material)
    assert {item.location: (item.fmt, item.offset) for item in attributes} == {
        0: ("3f", 8),
        1: ("2f", 20),
        2: ("4f1", 48),
        3: ("2f", 28),
        4: ("3f1", 0),
        5: ("4f1", 36),
        6: ("4f1", 40),
        7: ("4f1", 44),
        15: ("4f1", 4),
    }


def test_stage_shape_attribute_mapping_rejects_bad_types_and_missing_position():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_model_gl import (  # noqa: E501
        stage_shape_attributes,
    )

    material = SimpleNamespace(has_normals=False, normal_map=None)
    with pytest.raises(ValueError, match="position layout"):
        stage_shape_attributes(
            SimpleNamespace(ref=1, name="bad", layout=()),
            material,
        )
    with pytest.raises(ValueError, match="类型不匹配"):
        stage_shape_attributes(
            SimpleNamespace(
                ref=1,
                name="bad",
                layout=(_element(0, 8, 0, 0),),
            ),
            material,
        )
