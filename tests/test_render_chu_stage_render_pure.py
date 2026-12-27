# ruff: noqa: E501
"""Stage render 纯计划、像素规则、viewport 与诊断选择测试。"""

from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest


def test_stage_viewport_rounding_nesting_and_failure_restore():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_render_pure import (
        with_stage_viewport,
        stage_viewport_region,
    )

    assert stage_viewport_region(
        {"left": 100, "top": 50, "right": 740, "bottom": 410},
        [1280, 720],
        641,
        361,
    ) == (50, 155, 320, 180)
    assert stage_viewport_region(None, None, 641, 361) == (
        0,
        0,
        641,
        361,
    )
    with pytest.raises(ValueError, match="display dimensions"):
        stage_viewport_region(
            {"left": 0, "top": 0, "right": 1, "bottom": 1},
            None,
            10,
            10,
        )
    with pytest.raises(ValueError, match="inverted"):
        stage_viewport_region(
            {"left": 2, "top": 0, "right": 1, "bottom": 1},
            [10, 10],
            10,
            10,
        )

    viewport = [10, 20, 640, 360]
    calls: list[list[int]] = []

    class _GL:
        VIEWPORT = 0xBA2

        def get_parameter(self, _name: int) -> np.ndarray:
            return np.asarray(viewport, dtype=np.int32)

        def viewport(self, *values: int) -> None:
            nonlocal viewport
            viewport = list(values)
            calls.append(list(values))

    gl = _GL()
    rectangle = {"left": 100, "top": 50, "right": 740, "bottom": 410}
    with pytest.raises(RuntimeError, match="draw failure"):
        with_stage_viewport(
            gl,
            rectangle,
            [1280, 720],
            lambda: (
                _assert_equal(viewport, [60, 175, 320, 180]),
                with_stage_viewport(
                    gl,
                    rectangle,
                    [1280, 720],
                    lambda: _assert_equal(viewport, [85, 252, 160, 90]),
                ),
                _assert_equal(viewport, [60, 175, 320, 180]),
                (_ for _ in ()).throw(RuntimeError("draw failure")),
            ),
        )
    assert viewport == [10, 20, 640, 360]
    assert calls == [
        [60, 175, 320, 180],
        [85, 252, 160, 90],
        [60, 175, 320, 180],
        [10, 20, 640, 360],
    ]


def _assert_equal(first, second):
    assert first == second


def test_rim_mask_weights_and_asymmetric_depth_edge_value():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_render_pure import (
        rim_mask_weights,
        rim_depth_edge_value,
    )

    weights = rim_mask_weights()
    assert len(weights) == 6
    assert all(math.isfinite(value) for value in weights)
    assert weights[0] + 2.0 * sum(weights[1:]) == pytest.approx(1.0, abs=1e-5)
    assert list(weights[1:]) == sorted(weights[1:], reverse=True)

    data = np.full((5, 5), 0.9, dtype=np.float32)
    data[2, 2] = 0.95
    data[2, 3] = 0.8
    data[2, 1] = 0.5
    diagonals = (
        (4, 4),
        (0, 0),
        (4, 0),
        (0, 4),
    )
    axial = [
        float(data[2, 3]),
        float(data[2, 1]),
        float(data[3, 2]),
        float(data[1, 2]),
    ]
    diagonal = [float(data[y, x]) for y, x in diagonals]
    assert axial == [
        float(data[2, 3]),
        float(data[2, 1]),
        float(data[3, 2]),
        float(data[1, 2]),
    ]
    system = (-1.001, -1.001)

    def distance(depth):
        return -1.001 / (depth - 1.001)

    expected = min(
        1.0,
        max(
            0.0,
            (distance(float(data[2, 2])) - distance(float(data[2, 3]))) / 16.0 - 0.25,
        ),
    )
    assert rim_depth_edge_value(0.95, axial, diagonal, system, 0.25) == pytest.approx(
        expected
    )
    with pytest.raises(ValueError, match="维度"):
        rim_depth_edge_value(0.5, axial[:3], diagonal, system, 0.1)


def test_particle_camera_error_rejects_nonfinite_matrices():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_render_pure import (
        particle_camera_error,
    )

    identity = [1.0 if index % 5 == 0 else 0.0 for index in range(16)]
    camera = SimpleNamespace(
        view=identity,
        projection=identity,
        view_projection=identity,
    )
    assert particle_camera_error(camera) is None
    for field in ("view", "projection", "view_projection"):
        broken = list(identity)
        broken[0] = math.nan
        value = dict(camera.__dict__)
        value[field] = broken
        assert "not finite" in particle_camera_error(SimpleNamespace(**value))


def test_stage_group_shadow_and_reflection_selection_order():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_render_pure import (
        stage_group_shadow,
        stage_group_reflection,
    )

    shadows = [
        SimpleNamespace(light={"mask": 0b0010}, name="first"),
        SimpleNamespace(light={"mask": 0b0010}, name="second"),
    ]
    assert stage_group_shadow(shadows, 1).name == "first"
    assert stage_group_shadow(shadows, 2) is None
    reflections = [
        SimpleNamespace(light={"mask": 0b0010}, name="first"),
        SimpleNamespace(light={"mask": 0b0110}, name="second"),
        SimpleNamespace(light={"mask": 0b0001}, name="third"),
    ]
    assert stage_group_reflection(reflections, 1).name == "second"
    assert stage_group_reflection(reflections, 2).name == "second"
    assert stage_group_reflection(reflections, 0).name == "third"
    assert stage_group_reflection(None, 0) is None


def test_page_stage_presentation_last_token_field_and_diagnostics_host_contract():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StageFieldHold,
        StageFieldOption,
        StageDiagnosticsState,
        StagePresentationState,
    )

    state = StagePresentationState("/stages/")
    first = state.begin_load()
    second = state.begin_load()
    assert not state.is_current(first)
    assert state.is_current(second)
    options = (StageFieldOption("7", "7", 19),)
    assert not state.update_options(options, token=first)
    assert state.field_options == ()
    assert state.update_options(options, token=second)
    assert state.field_options == options
    hold = StageFieldHold()
    assert hold.update("7", options)
    assert not hold.update("7", options)
    assert hold.held_states[100].state == 19
    assert hold.held_states[100].match == -1
    assert hold.update("missing", options)
    assert hold.held_states == {}

    diagnostics = StageDiagnosticsState()
    diagnostics.reset(12)
    key, changed = diagnostics.refresh(
        ({"scene missing"},),
        {"node 7": "unsupported effect", "node 8": "unsupported state"},
    )
    assert changed
    assert key.splitlines() == [
        "scene missing",
        "unsupported effect",
        "unsupported state",
    ]
    snapshot = diagnostics.read()
    assert snapshot.stage_id == 12
    assert snapshot.scene_missing == ("scene missing",)
    assert snapshot.skipped == (
        ("node 7", "unsupported effect"),
        ("node 8", "unsupported state"),
    )
    diagnostics.reset(13)
    assert diagnostics.read().messages == ()
