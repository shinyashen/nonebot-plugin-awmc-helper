"""中二 HUD pack 像素与动态布局契约。"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]


def test_hud_number_layout_preserves_digit_width_and_spacing():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        _layout_hud_digits,
    )

    profile = {
        "referenceCount": 11,
        "flags": 0,
        "layoutFlags": 20,
        "width": 88,
        "pivotX": 44,
        "pivotY": 16,
        "digitWidth": 24,
        "digitHeight": 32,
        "punctuationWidth": 18,
        "punctuationHeight": 32,
        "commaOffsetY": -2,
        "groupSize": 3,
        "digits": 7,
        "spacing": -4,
        "commaReference": 10,
    }
    run = _layout_hud_digits(profile, 217)
    assert run.references == (7, 1, 2)
    assert run.measured_width == 64
    assert [int(vertex[0, 0]) for vertex in run.vertices] == [8, -12, -32]
    assert all(int(vertex[2, 0] - vertex[0, 0]) == 24 for vertex in run.vertices)


def test_hud_gauge_projection_matches_normal_play_rules():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        _resolve_hud_gauge,
    )

    empty = _resolve_hud_gauge(0, 12000)
    assert empty.stock_count == 0
    assert empty.animation_frame == 0
    assert not empty.clear
    partial = _resolve_hud_gauge(2050, 12000)
    assert partial.stock_count == 0
    assert partial.animation_frame == pytest.approx(170.83333, abs=1e-4)
    full = _resolve_hud_gauge(12000, 12000)
    assert full.stock_count == 1
    assert full.animation_frame == 1000
    assert full.clear
    with pytest.raises(ValueError, match="gauge"):
        _resolve_hud_gauge(math.nan, 12000)
