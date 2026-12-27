"""落雪 ``notes/stripFloat.test.ts`` 的 Python 精确算术移植。

来源：maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``，
``packages/chunithm-chart-engine/src/notes/stripFloat.test.ts``。

当前 Python 实现只公开了内部精确表示、舍入、减法和 binary32 store；
上游的通用 ``mul``/``add``/``neg``/``precisionBits`` 没有对应 helper，
因此相关上游断言保留为未迁移实现缺口，不为测试补生产 API。
"""

from __future__ import annotations

import pytest


def _exact_api():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        note_runtime,
    )

    return note_runtime


def test_strip_float_represents_a_double_exactly():
    """迁移 ``represents a double exactly``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/notes/stripFloat.test.ts``。
    """
    note_runtime = _exact_api()
    assert note_runtime._exact(1.5) == note_runtime._Exact(
        6_755_399_441_055_744,
        -52,
    )
    assert note_runtime._exact(0) == note_runtime._Exact(0, 0)
    assert note_runtime._exact(-1.5) == note_runtime._Exact(
        -6_755_399_441_055_744,
        -52,
    )


def test_strip_float_rejects_non_finite_operands():
    """迁移 ``rejects a non-finite operand``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/notes/stripFloat.test.ts``。
    """
    note_runtime = _exact_api()
    for value in (float("inf"), float("nan")):
        with pytest.raises(note_runtime.NoteRuntimeError, match="有限"):
            note_runtime._exact(value)


def test_strip_float_subtracts_without_precision_loss():
    """迁移 ``multiplies and adds without precision loss`` 的减法分支。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/notes/stripFloat.test.ts``。
    """
    note_runtime = _exact_api()
    assert note_runtime._subtract_exact(
        note_runtime._exact(1.0),
        note_runtime._exact(0.5),
    ) == note_runtime._Exact(4_503_599_627_370_496, -53)


def test_strip_float_rounds_ties_to_even_mantissa():
    """迁移 ``rounds a tie to the even mantissa``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/notes/stripFloat.test.ts``。
    """
    note_runtime = _exact_api()
    assert note_runtime._round_exact(note_runtime._exact(3.0), 2) == (
        note_runtime._Exact(3, 0)
    )
    assert note_runtime._round_exact(note_runtime._exact(5.0), 2) == (
        note_runtime._Exact(2, 1)
    )
    assert note_runtime._round_exact(note_runtime._exact(7.0), 2) == (
        note_runtime._Exact(4, 1)
    )


def test_strip_float_stores_binary32_values():
    """迁移 ``stores to single precision with one rounding`` 的已实现分支。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/notes/stripFloat.test.ts``。
    """
    note_runtime = _exact_api()
    assert note_runtime._to_f32_exact(note_runtime._exact(1.0)) == 1.0
    assert note_runtime._to_f32_exact(note_runtime._exact(0.0)) == 0.0
    assert note_runtime._to_f32_exact(note_runtime._exact(0.5)) == 0.5


def test_strip_float_rejects_subnormal_and_overflow_stores():
    """迁移 ``rejects a store that would be subnormal or overflow``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/notes/stripFloat.test.ts``。
    """
    note_runtime = _exact_api()
    for value in (2**128, 2.0**-140):
        with pytest.raises(note_runtime.NoteRuntimeError, match="binary32"):
            note_runtime._to_f32_exact(note_runtime._exact(value))
