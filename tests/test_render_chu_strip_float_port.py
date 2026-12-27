"""落雪 ``notes/stripFloat.test.ts`` 的 Python 精确算术移植。"""

from __future__ import annotations

import pytest


def _strip_float():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        strip_float,
    )

    return strip_float


def test_strip_float_represents_a_double_exactly():
    """迁移 ``represents a double exactly``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/notes/stripFloat.test.ts``。
    """
    strip_float = _strip_float()
    assert strip_float.exact(1.5) == strip_float.ExactValue(
        6_755_399_441_055_744,
        -52,
    )
    assert strip_float.exact(0) == strip_float.ExactValue(0, 0)
    assert strip_float.exact(-1.5) == strip_float.ExactValue(
        -6_755_399_441_055_744,
        -52,
    )


def test_strip_float_rejects_non_finite_operands():
    """迁移 ``rejects a non-finite operand``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/notes/stripFloat.test.ts``。
    """
    strip_float = _strip_float()
    for value in (float("inf"), float("nan")):
        with pytest.raises(ValueError, match="non-finite"):
            strip_float.exact(value)


def test_strip_float_multiplies_and_adds_without_precision_loss():
    """迁移 ``multiplies and adds without precision loss`` 全部分支。"""
    strip_float = _strip_float()
    exact = strip_float.exact
    assert strip_float.mul(exact(1.5), exact(4)) == strip_float.ExactValue(
        30_423_614_405_477_505_635_920_876_929_024,
        -102,
    )
    assert strip_float.add(exact(1), exact(2)) == strip_float.ExactValue(
        13_510_798_882_111_488,
        -52,
    )
    assert strip_float.sub(exact(1), exact(0.5)) == strip_float.ExactValue(
        4_503_599_627_370_496,
        -53,
    )
    assert strip_float.neg(exact(2)) == strip_float.ExactValue(
        -4_503_599_627_370_496,
        -51,
    )


def test_strip_float_keeps_double_product_exact_before_rounding():
    """迁移 ``keeps the product of two doubles exact before rounding``。"""
    strip_float = _strip_float()
    extended = strip_float.round(
        strip_float.mul(strip_float.exact(1.5), strip_float.exact(0.1)),
        strip_float.precision_bits("extended"),
    )
    assert strip_float.to_f32(extended) == 0.15000000596046448


def test_strip_float_rounds_ties_to_even_mantissa():
    """迁移 ``rounds a tie to the even mantissa``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/notes/stripFloat.test.ts``。
    """
    strip_float = _strip_float()
    assert strip_float.round(strip_float.exact(3.0), 2) == (
        strip_float.ExactValue(3, 0)
    )
    assert strip_float.round(strip_float.exact(5.0), 2) == (
        strip_float.ExactValue(2, 1)
    )
    assert strip_float.round(strip_float.exact(7.0), 2) == (
        strip_float.ExactValue(4, 1)
    )


def test_strip_float_stores_binary32_values():
    """迁移 ``stores to single precision with one rounding``。"""
    strip_float = _strip_float()
    assert strip_float.to_f32(strip_float.exact(1.0)) == 1.0
    assert strip_float.to_f32(strip_float.exact(0.0)) == 0.0
    assert strip_float.to_f32(strip_float.exact(0.5)) == 0.5
    assert (
        strip_float.to_f32(
            strip_float.mul(strip_float.exact(1.25), strip_float.exact(2))
        )
        == 2.5
    )


def test_strip_float_rejects_subnormal_and_overflow_stores():
    """迁移 ``rejects a store that would be subnormal or overflow``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/notes/stripFloat.test.ts``。
    """
    strip_float = _strip_float()
    for value in (2**128, 2.0**-140):
        with pytest.raises(ValueError, match="f32"):
            strip_float.to_f32(strip_float.exact(value))


def test_strip_float_selects_precision_bit_count():
    """迁移 ``selects the precision bit count``。"""
    strip_float = _strip_float()
    assert strip_float.precision_bits("single") == 24
    assert strip_float.precision_bits("extended") == 64
    with pytest.raises(TypeError, match="precision"):
        strip_float.precision_bits("double")
