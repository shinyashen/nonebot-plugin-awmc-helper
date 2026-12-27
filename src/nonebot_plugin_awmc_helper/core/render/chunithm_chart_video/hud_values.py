"""落雪 ``hud/values.ts`` 的 gauge 与 stock 公共纯语义。"""

from __future__ import annotations

import math
import struct
from typing import Any, Literal
from dataclasses import dataclass
from collections.abc import Mapping

import numpy as np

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
HUD_DIGIT_CAPACITY = 17
_VERTEX_FLOATS = 12
_ZERO = 48
_COMMA = 44
_DOT = 46
_MAX_INT32 = 0x7FFFFFFF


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


@dataclass(frozen=True, slots=True)
class HudNumberProfile:
    """number cast 的字体度量与对齐规则。"""

    reference_count: int
    flags: int
    layout_flags: int
    width: float
    pivot_x: float
    pivot_y: float
    digit_width: float
    digit_height: float
    punctuation_width: float
    punctuation_height: float
    comma_offset_y: float
    group_size: int
    digits: int
    spacing: float
    comma_reference: int


@dataclass(frozen=True, slots=True)
class HudDecimalProfile(HudNumberProfile):
    """带两位小数的速度 number cast。"""

    fraction_scale_x: float = 1.0
    fraction_scale_y: float = 1.0
    fraction_offset_y: float = 0.0
    dot_offset_y: float = 0.0
    dot_reference: int = 0


@dataclass(slots=True)
class HudDigitRun:
    """复用的 number glyph run；只消费前 ``count`` 项。"""

    value: int = 0
    measured_width: int = 0
    count: int = 0
    characters: np.ndarray | None = None
    references: np.ndarray | None = None
    vertices: np.ndarray | None = None

    def __post_init__(self) -> None:
        if self.characters is None:
            self.characters = np.zeros(HUD_DIGIT_CAPACITY, dtype=np.uint8)
        if self.references is None:
            self.references = np.zeros(HUD_DIGIT_CAPACITY, dtype=np.uint16)
        if self.vertices is None:
            self.vertices = np.zeros(
                HUD_DIGIT_CAPACITY * _VERTEX_FLOATS,
                dtype=np.float32,
            )


def create_hud_digit_run() -> HudDigitRun:
    """分配一个可跨帧复用的 number run。"""
    return HudDigitRun()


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


def _profile_value(
    profile: Any,
    snake_name: str,
    camel_name: str,
    default: Any = None,
) -> Any:
    if isinstance(profile, Mapping):
        if snake_name in profile:
            return profile[snake_name]
        return profile.get(camel_name, default)
    if hasattr(profile, snake_name):
        return getattr(profile, snake_name)
    return getattr(profile, camel_name, default)


def _require_digits(profile: Any) -> None:
    digits = _profile_value(profile, "digits", "digits")
    if type(digits) is not int or not 1 <= digits <= 9:
        raise ValueError("A number cast shows from 1 to 9 integer digits")


def _write_digits(
    text: list[int],
    value: int,
    length: int,
    at: int,
) -> int:
    for index in range(at + length - 1, at - 1, -1):
        text[index] = _ZERO + value % 10
        value //= 10
    return at + length


def _digit_count(value: int) -> int:
    count = 1
    while value >= 10:
        value //= 10
        count += 1
    return count


def _start_x(profile: Any, measured_width: int) -> float:
    pivot_x = float(_profile_value(profile, "pivot_x", "pivotX", 0.0))
    width = float(_profile_value(profile, "width", "width", 0.0))
    layout_flags = int(_profile_value(profile, "layout_flags", "layoutFlags", 0))
    x = _f32(-pivot_x)
    available = _f32(width - _f32(measured_width))
    if (layout_flags & 12) == 4:
        x = _f32(_f32(available * 0.5) + x)
    elif (layout_flags & 12) == 8:
        x = _f32(x + available)
    return x


def _write_glyph(
    out: HudDigitRun,
    slot: int,
    character: int,
    reference: int,
    profile: Any,
    x: float,
    y: float,
    width: float,
    height: float,
) -> float:
    reference_count = int(
        _profile_value(profile, "reference_count", "referenceCount", 0)
    )
    if reference < 0 or reference >= reference_count:
        raise ValueError(f"The number cast has no glyph {chr(character)}")
    bottom = _f32(y - height)
    right = _f32(x + width)
    assert out.characters is not None
    assert out.references is not None
    assert out.vertices is not None
    out.characters[slot] = character
    out.references[slot] = reference
    offset = slot * _VERTEX_FLOATS
    out.vertices[offset : offset + _VERTEX_FLOATS] = (
        x,
        y,
        0.0,
        x,
        bottom,
        0.0,
        right,
        y,
        0.0,
        right,
        bottom,
        0.0,
    )
    return right


def layout_hud_digits(
    profile: Any,
    value: int,
    out: HudDigitRun,
) -> None:
    """把 nonnegative int32 排入复用 run，最右 glyph 写在第 0 槽。"""
    _require_digits(profile)
    if type(value) is not int or value < 0 or value > _MAX_INT32:
        raise ValueError("A nonnegative 32-bit integer is required")
    digits = int(_profile_value(profile, "digits", "digits"))
    shown = min(value, 10**digits - 1)
    flags = int(_profile_value(profile, "flags", "flags", 0))
    group_size = int(_profile_value(profile, "group_size", "groupSize", 0))
    length_digits = digits if flags & 4 else _digit_count(shown)
    text = [0] * HUD_DIGIT_CAPACITY
    if flags & 2 and group_size > 0:
        head = length_digits % group_size or group_size
        rest = shown
        divisor = 10 ** (length_digits - head)
        length = _write_digits(text, rest // divisor, head, 0)
        rest %= divisor
        left = length_digits - head
        while left > 0:
            divisor //= 10**group_size
            text[length] = _COMMA
            length += 1
            length = _write_digits(
                text,
                rest // divisor,
                group_size,
                length,
            )
            rest %= divisor
            left -= group_size
    else:
        length = _write_digits(text, shown, length_digits, 0)

    digit_width = float(_profile_value(profile, "digit_width", "digitWidth", 0.0))
    punctuation_width = float(
        _profile_value(
            profile,
            "punctuation_width",
            "punctuationWidth",
            0.0,
        )
    )
    spacing = float(_profile_value(profile, "spacing", "spacing", 0.0))
    measured = 0.0
    for index in range(length):
        if text[index] == _COMMA:
            measured = _f32(measured + punctuation_width)
        else:
            measured = _f32(measured + digit_width)
            if index < length - 1:
                measured = _f32(measured + spacing)
    measured_width = math.ceil(measured)
    x = _start_x(profile, measured_width)
    pivot_y = float(_profile_value(profile, "pivot_y", "pivotY", 0.0))
    digit_y = _f32(-_f32(-pivot_y))
    digit_height = float(_profile_value(profile, "digit_height", "digitHeight", 0.0))
    punctuation_height = float(
        _profile_value(
            profile,
            "punctuation_height",
            "punctuationHeight",
            0.0,
        )
    )
    comma_offset_y = float(
        _profile_value(profile, "comma_offset_y", "commaOffsetY", 0.0)
    )
    comma_y = _f32(
        -_f32(
            _f32(_f32(digit_height - punctuation_height) + _f32(-pivot_y))
            - comma_offset_y
        )
    )
    comma_reference = int(
        _profile_value(profile, "comma_reference", "commaReference", 10)
    )
    for index in range(length):
        character = text[index]
        comma = character == _COMMA
        x = _write_glyph(
            out,
            length - 1 - index,
            character,
            comma_reference if comma else character - _ZERO,
            profile,
            x,
            comma_y if comma else digit_y,
            punctuation_width if comma else digit_width,
            punctuation_height if comma else digit_height,
        )
        if index < length - 1 and text[index + 1] != _COMMA:
            x = _f32(x + spacing)
    out.value = value
    out.measured_width = measured_width
    out.count = length


def layout_hud_speed(
    profile: Any,
    hundredths: int,
    out: HudDigitRun,
) -> None:
    """把正的百分之一速度排入复用 run，包含小数点和两位小数。"""
    _require_digits(profile)
    if type(hundredths) is not int or not 0 < hundredths <= _MAX_INT32:
        raise ValueError("A positive 32-bit speed in hundredths is required")
    digits = int(_profile_value(profile, "digits", "digits"))
    integer = min(hundredths // 100, 10**digits - 1)
    text = [0] * HUD_DIGIT_CAPACITY
    integer_length = _write_digits(
        text,
        integer,
        _digit_count(integer),
        0,
    )
    text[integer_length] = _DOT
    length = _write_digits(
        text,
        hundredths % 100,
        2,
        integer_length + 1,
    )

    digit_width = float(_profile_value(profile, "digit_width", "digitWidth", 0.0))
    digit_height = float(_profile_value(profile, "digit_height", "digitHeight", 0.0))
    punctuation_width = float(
        _profile_value(
            profile,
            "punctuation_width",
            "punctuationWidth",
            0.0,
        )
    )
    spacing = float(_profile_value(profile, "spacing", "spacing", 0.0))
    fraction_width = _f32(
        digit_width
        * float(_profile_value(profile, "fraction_scale_x", "fractionScaleX", 1.0))
    )
    fraction_height = _f32(
        digit_height
        * float(_profile_value(profile, "fraction_scale_y", "fractionScaleY", 1.0))
    )
    measured = 0.0
    for index in range(length):
        if text[index] == _DOT:
            measured = _f32(measured + punctuation_width)
        else:
            measured = _f32(
                measured + (fraction_width if index > integer_length else digit_width)
            )
            if index < length - 1:
                measured = _f32(measured + spacing)
    measured_width = math.ceil(measured)
    x = _start_x(profile, measured_width)
    pivot_y = float(_profile_value(profile, "pivot_y", "pivotY", 0.0))

    def offset_y(height: float, offset: float) -> float:
        return _f32(-_f32(_f32(_f32(digit_height - height) + _f32(-pivot_y)) - offset))

    integer_y = _f32(-_f32(-pivot_y))
    dot_y = offset_y(
        float(
            _profile_value(
                profile,
                "punctuation_height",
                "punctuationHeight",
                0.0,
            )
        ),
        float(
            _profile_value(
                profile,
                "dot_offset_y",
                "dotOffsetY",
                0.0,
            )
        ),
    )
    fraction_y = offset_y(
        fraction_height,
        float(
            _profile_value(
                profile,
                "fraction_offset_y",
                "fractionOffsetY",
                0.0,
            )
        ),
    )
    dot_reference = int(_profile_value(profile, "dot_reference", "dotReference", 0))
    punctuation_height = float(
        _profile_value(
            profile,
            "punctuation_height",
            "punctuationHeight",
            0.0,
        )
    )
    for index in range(length):
        character = text[index]
        dot = index == integer_length
        fraction = index > integer_length
        x = _write_glyph(
            out,
            integer_length - 1 - index if index < integer_length else index,
            character,
            dot_reference if dot else character - _ZERO,
            profile,
            x,
            dot_y if dot else fraction_y if fraction else integer_y,
            (punctuation_width if dot else fraction_width if fraction else digit_width),
            (
                punctuation_height
                if dot
                else fraction_height
                if fraction
                else digit_height
            ),
        )
        if index < length - 1 and (fraction or text[index + 1] != _DOT):
            x = _f32(x + spacing)
    out.value = hundredths
    out.measured_width = measured_width
    out.count = length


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
    "HUD_DIGIT_CAPACITY",
    "HUD_GAUGE_CAPACITIES",
    "HUD_GAUGE_RULES",
    "HudDecimalProfile",
    "HudDigitRun",
    "HudGauge",
    "HudGaugeRules",
    "HudGaugeStock",
    "HudNumberProfile",
    "HudStockInput",
    "create_hud_digit_run",
    "layout_hud_digits",
    "layout_hud_speed",
    "resolve_hud_gauge",
    "resolve_hud_stock_input",
]
