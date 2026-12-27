# ruff: noqa: E501
"""Stage 材质 UV 绑定与参数单元测试。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest


def _track(
    material: str,
    channel: str,
    texture: str = "image",
    values: tuple[float, float, float, float] = (0, 0, 1, 1),
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (
        UvTrack,
    )

    return UvTrack(texture, channel, material, 1, values, (None, None, None, None))


def _shape(name: str, textures: list[tuple[str, str]]) -> SimpleNamespace:
    return SimpleNamespace(
        state={"_name": name},
        textures=[
            SimpleNamespace(texture={"_name": texture, "_textureType": role})
            for texture, role in textures
        ],
    )


def test_material_uv_routes_tracks_offsets_and_rejects_invalid_bindings():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (
        UvAnimation,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_material_uv import (
        StageUvDraw,
        StageUvBinding,
        StageMaterialUvState,
        bind_stage_material_uv,
    )

    animation = UvAnimation(
        1,
        (
            _track("beamEA_", "UV0", values=(1, 2, 1, 1)),
            _track("beamOq_", "UV0", values=(3, 4, 1, 1)),
        ),
    )
    draws = [
        StageUvDraw(_shape("amp1_", [])),
        StageUvDraw(_shape("beamEA_", [])),
        StageUvDraw(_shape("beamOq_", [])),
        StageUvDraw(_shape("lens_", [])),
    ]
    binding = bind_stage_material_uv(animation, draws)
    assert binding.tracks_by_draw == ((), (0,), (1,), ())
    state = StageMaterialUvState(len(draws))
    state.apply(animation, binding, 0)
    assert state.parameter(0, 0) is None
    assert state.parameter(1, 0).tolist() == [1, 2, 1, 1]
    assert state.parameter(2, 0).tolist() == [3, 4, 1, 1]
    assert state.parameter(3, 0) is None

    duplicates = UvAnimation(
        1,
        (
            _track("comentset_", "UV0", values=(1, 2, 1, 1)),
            _track("comentset_", "Others", values=(0.375, 4, 1, 1)),
        ),
    )
    duplicate_draws = [
        StageUvDraw(_shape("comentset_", [("image", "base")])),
        StageUvDraw(_shape("other", [])),
    ]
    duplicate_binding = bind_stage_material_uv(duplicates, duplicate_draws)
    assert duplicate_binding.parameters == (0, 0)
    state = StageMaterialUvState(2)
    offsets = np.zeros(28, dtype=np.float32)
    offsets[0], offsets[1] = 0.25, -0.5
    state.publish_offsets(offsets)
    state.apply(duplicates, duplicate_binding, 0)
    assert state.parameter(0, 0).tolist() == [0.375, 4, 1, 1]
    assert state.parameter(1, 0).tolist() == [0.25, -0.5, 1, 1]
    state.publish_offsets(offsets)
    assert state.parameter(0, 0).tolist() == [0.25, -0.5, 1, 1]

    others = UvAnimation(1, (_track("material", "Others", values=(1, 2, 1, 1)),))
    other_draws = [
        StageUvDraw(_shape("material", [("image", "normal"), ("image", "base")])),
        StageUvDraw(_shape("material", [("image", "specular")])),
        StageUvDraw(_shape("material", [("other", "base")])),
        StageUvDraw(_shape("not-material", [("image", "incandescence")])),
    ]
    other_binding = bind_stage_material_uv(others, other_draws)
    assert other_binding.parameters == (2,)
    state = StageMaterialUvState(4)
    state.apply(others, other_binding, 0)
    for draw in (0, 1, 2):
        assert state.parameter(draw, 2).tolist() == [1, 2, 1, 1]
    assert state.parameter(0, 3) is None
    assert state.parameter(3, 2) is None

    with pytest.raises(ValueError, match="empty track identity"):
        bind_stage_material_uv(
            UvAnimation(1, (_track("", "UV0"),)),
            [StageUvDraw(_shape("x", []))],
        )
    with pytest.raises(ValueError, match="missing material name"):
        bind_stage_material_uv(
            UvAnimation(1, (_track("x", "UV0"),)),
            [StageUvDraw(_shape("", []))],
        )
    with pytest.raises(ValueError, match="missing texture identity"):
        bind_stage_material_uv(
            UvAnimation(1, (_track("x", "Others"),)),
            [StageUvDraw(_shape("x", [("", "base")]))],
        )
    state = StageMaterialUvState(2)
    with pytest.raises(ValueError, match="invalid bound track"):
        state.apply(
            UvAnimation(1, (_track("material", "UV0"),)),
            StageUvBinding((0,), ((0,), (1,))),
            0,
        )
    assert state.parameter(0, 0) is None
    with pytest.raises(ValueError, match="invalid bound parameter"):
        state.apply(
            UvAnimation(1, (_track("material", "UV0"),)),
            StageUvBinding((14,), ((), ())),
            0,
        )
    assert state.parameter(0, 0) is None
