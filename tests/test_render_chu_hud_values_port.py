"""落雪 HUD gauge rules 与 stock input 公开合同测试。"""

from __future__ import annotations

import math

import pytest


def test_hud_gauge_rules_and_capacity_validation():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_values import (
        HUD_GAUGE_RULES,
        resolve_hud_gauge,
    )

    assert HUD_GAUGE_RULES.fixed_scale == 100
    assert HUD_GAUGE_RULES.animation_length == 1000
    assert HUD_GAUGE_RULES.maximum_capacity_index == 0
    assert HUD_GAUGE_RULES.clear_stock_count == 1
    assert HUD_GAUGE_RULES.clear_fixed_value == 1_200_000
    assert HUD_GAUGE_RULES.capacities[0] == 12000
    for invalid in (-1, math.nan, math.inf, 12000.01):
        with pytest.raises(ValueError, match=r"gauge|limit"):
            resolve_hud_gauge(invalid, 12000)
    with pytest.raises(ValueError, match="capacity"):
        resolve_hud_gauge(0, 24000)


def test_hud_gauge_returns_fixed_cells_and_stock_input_variants():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_values import (
        resolve_hud_gauge,
        resolve_hud_stock_input,
    )

    empty = resolve_hud_gauge(0, 12000)
    assert empty.fixed_value == 0
    assert empty.fill == 0
    assert empty.animation_frame == 0
    assert empty.stock_count == 0
    assert empty.clear is False
    assert resolve_hud_stock_input(empty, 0).display_frame == 1

    full = resolve_hud_gauge(12000, 12000)
    assert full.fixed_value == 1_200_000
    assert full.fill == 1
    assert full.animation_frame == 1000
    assert full.stock_count == 1
    assert full.clear is True
    assert full.stocks[0].enabled is True
    assert full.stocks[0].filled is True
    assert full.stocks[0].success is True
    assert full.stocks[0].number_visible is True
    assert full.stocks[1].enabled is False
    stock = resolve_hud_stock_input(full, 0)
    assert stock.display_frame == 1
    assert stock.change_frame == 1
    assert stock.settled_entry == "success"
    assert stock.clear_visible is True
    assert stock.number_variant == "success"

    for invalid in (-1, 1.5, 20):
        with pytest.raises(ValueError, match="does not exist"):
            resolve_hud_stock_input(full, invalid)
