"""落雪 ``hud/values.ts`` 的 gauge 与 stock 公共纯语义。"""

from __future__ import annotations

import math
import struct
from typing import Any, Literal
from dataclasses import dataclass

HUD_GAUGE_CAPACITIES = (
    12000,
    12000,
    18000,
    18000,
    18000,
    18000,
    18000,
    18000,
    24000,
    24000,
    30000,
    30000,
    30000,
    30000,
    30000,
    30000,
    30000,
    30000,
    30000,
    30000,
)
_MAX_SAFE_INTEGER = (1 << 53) - 1


@dataclass(frozen=True, slots=True)
class HudGaugeRules:
    capacities: tuple[int, ...] = HUD_GAUGE_CAPACITIES
    fixed_scale: int = 100
    animation_length: int = 1000
    maximum_capacity_index: int = 0
    clear_stock_count: int = 1
    clear_fixed_value: int = 1_200_000


HUD_GAUGE_RULES = HudGaugeRules()


@dataclass(frozen=True, slots=True)
class HudGaugeStock:
    index: int
    enabled: bool
    filled: bool
    success: bool
    clear_visible: bool
    number_visible: bool


@dataclass(frozen=True, slots=True)
class HudGauge:
    fixed_value: int
    fill: float
    animation_frame: float
    stock_count: int
    capacity_index: int
    clear: bool
    stocks: tuple[HudGaugeStock, ...]


@dataclass(frozen=True, slots=True)
class HudStockInput:
    display_frame: Literal[0, 1]
    change_frame: Literal[0, 1] | None
    settled_entry: Literal["normal", "success", "hide"]
    clear_visible: bool
    number_variant: Literal["normal", "success", "hidden"]


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _finite_number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            "A finite, nonnegative gauge and a positive limit are required"
        )
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(
            "A finite, nonnegative gauge and a positive limit are required"
        )
    return number


def resolve_hud_gauge(
    value: float,
    limit: float,
    rules: HudGaugeRules = HUD_GAUGE_RULES,
) -> HudGauge:
    """把 gauge 数值投影到 fixed-unit 格与 stock 状态。"""
    gauge = _finite_number(value)
    total = _finite_number(limit)
    if gauge < 0 or total <= 0:
        raise ValueError(
            "A finite, nonnegative gauge and a positive limit are required"
        )
    if gauge > total:
        raise ValueError("The gauge exceeds its limit")
    fixed_value = math.trunc(gauge * rules.fixed_scale)
    maximum_fixed_value = 0
    for index in range(rules.maximum_capacity_index + 1):
        maximum_fixed_value += rules.capacities[index] * rules.fixed_scale
    if total * rules.fixed_scale != maximum_fixed_value:
        raise ValueError("The gauge limit does not match the capacity rules")
    if fixed_value > maximum_fixed_value:
        raise ValueError("The gauge exceeds the last capacity")

    remainder_fixed = fixed_value
    stock_count = 0
    for capacity in rules.capacities:
        capacity_fixed = capacity * rules.fixed_scale
        if remainder_fixed < capacity_fixed:
            break
        remainder_fixed -= capacity_fixed
        stock_count += 1
    capacity_index = min(stock_count, rules.maximum_capacity_index)
    full = stock_count > rules.maximum_capacity_index
    remainder_whole = math.trunc(remainder_fixed / rules.fixed_scale)
    scale = _f32(rules.animation_length / rules.capacities[capacity_index])
    animation_frame = (
        float(rules.animation_length)
        if full
        else _f32(
            max(
                0.0,
                min(
                    float(rules.animation_length),
                    remainder_whole * scale,
                ),
            )
        )
    )
    fill = _f32(animation_frame / rules.animation_length)
    stocks = tuple(
        HudGaugeStock(
            index=index,
            enabled=index <= rules.maximum_capacity_index,
            filled=index < stock_count,
            success=index >= rules.clear_stock_count - 1,
            clear_visible=index == rules.clear_stock_count - 1,
            number_visible=index == stock_count - 1,
        )
        for index, _capacity in enumerate(rules.capacities)
    )
    return HudGauge(
        fixed_value=fixed_value,
        fill=fill,
        animation_frame=animation_frame,
        stock_count=stock_count,
        capacity_index=capacity_index,
        clear=fixed_value >= rules.clear_fixed_value,
        stocks=stocks,
    )


def resolve_hud_stock_input(gauge: HudGauge, index: int) -> HudStockInput:
    """返回一个 gauge stock 的动画帧与显示变体。"""
    if (
        isinstance(index, bool)
        or not isinstance(index, (int, float))
        or not math.isfinite(index)
        or not float(index).is_integer()
        or not 0 <= int(index) <= _MAX_SAFE_INTEGER
        or int(index) >= len(gauge.stocks)
    ):
        raise ValueError(f"Gauge stock {index} does not exist")
    stock = gauge.stocks[int(index)]
    return HudStockInput(
        display_frame=1 if stock.enabled else 0,
        change_frame=(1 if stock.success else 0) if stock.enabled else None,
        settled_entry=(
            ("success" if stock.success else "normal") if stock.filled else "hide"
        ),
        clear_visible=stock.clear_visible,
        number_variant=(
            ("success" if stock.success else "normal")
            if stock.number_visible
            else "hidden"
        ),
    )


__all__ = [
    "HUD_GAUGE_CAPACITIES",
    "HUD_GAUGE_RULES",
    "HudGauge",
    "HudGaugeRules",
    "HudGaugeStock",
    "HudStockInput",
    "resolve_hud_gauge",
    "resolve_hud_stock_input",
]
