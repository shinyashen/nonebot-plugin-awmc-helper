"""落雪 ``chart/bind/promoteEx.test.ts`` 的逐项语义移植。

来源：maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``，
``packages/chunithm-chart-engine/src/chart/bind/promoteEx.test.ts``。
"""

from __future__ import annotations


def _score(*body: str):
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )

    text = "\n".join(
        (
            "&format=lxchu/1",
            "&id=1",
            "&title=Promote EX",
            "&artist=Test",
            "&lv_3=1",
            "&chart_3=",
            "bpm 0 120",
            *body,
            "",
        )
    )
    return parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER))


def _promote(score):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        promote_ex_notes,
    )

    return promote_ex_notes(score)


def test_promote_ex_tap_covered_by_ex_tap_same_tick():
    """迁移 ``turns a tap covered by an EX tap on the same tick into EX``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bind/promoteEx.test.ts``。
    """
    promoted = _promote(
        _score(
            "tap 384 2-6 ex rside",
            "tap 384 3-4",
        )
    )
    assert promoted.notes[1].ex_effect == "rside"


def test_promote_ex_hold_or_slide_covered_by_ex_hold():
    """迁移 ``flags a hold or slide covered by an EX hold as EX``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bind/promoteEx.test.ts``。
    """
    promoted = _promote(
        _score(
            "hold 384..480 0-8 ex center",
            "hold 384..576 2-4",
            "slide 384 4-8 -> 576 4-8",
        )
    )
    assert promoted.notes[1].ex_effect == "center"
    assert promoted.notes[2].ex_effect == "center"


def test_promote_ex_takes_direction_of_first_covered_lane():
    """迁移 ``takes the direction of the first covered lane``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bind/promoteEx.test.ts``。
    """
    promoted = _promote(
        _score(
            "tap 384 0-2 ex up",
            "tap 384 2-4 ex down",
            "tap 384 1-3",
        )
    )
    assert promoted.notes[2].ex_effect == "up"


def test_promote_ex_leaves_uncovered_notes_and_non_targets_alone():
    """迁移 ``leaves notes alone when a lane or the tick is not covered``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bind/promoteEx.test.ts``。
    """
    promoted = _promote(
        _score(
            "tap 384 0-2 ex up",
            "tap 384 0-3",
            "tap 480 0-2",
            "flick 384 0-2",
        )
    )
    assert promoted.notes[1].ex_effect is None
    assert promoted.notes[2].ex_effect is None
    assert promoted.notes[3].kind.value == "flick"
    assert promoted.notes[3].ex_effect is None


def test_promote_ex_ignores_non_ex_holds_as_sources():
    """迁移 ``ignores non-EX holds as sources``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bind/promoteEx.test.ts``。
    """
    promoted = _promote(
        _score(
            "hold 384..576 0-4",
            "tap 384 0-4",
        )
    )
    assert promoted.notes[0].ex_effect is None
    assert promoted.notes[1].ex_effect is None
