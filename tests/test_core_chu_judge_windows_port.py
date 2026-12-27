"""落雪 ``chart/bind/judgeWindows.test.ts`` 的固定语义移植。

来源：maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``，
``packages/chunithm-chart-engine/src/chart/bind/judgeWindows.test.ts``。
20 万随机值的 extended-precision 对拍位于本地重量级验收目录。
"""

from __future__ import annotations

import math
import struct
from fractions import Fraction
from dataclasses import dataclass

SOURCE_COMMIT = "c51d089593d211e877a6deaa283f2fc13ae2f739"


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _f32_fraction(value: Fraction) -> float:
    """独立的 round-to-nearest-even binary32 舍入，不经过 double 二次舍入。"""
    if value == 0:
        return 0.0
    negative = value < 0
    magnitude = abs(value)
    numerator = magnitude.numerator
    denominator = magnitude.denominator
    exponent = numerator.bit_length() - denominator.bit_length()
    if exponent >= 0:
        if numerator < denominator << exponent:
            exponent -= 1
    elif numerator << -exponent < denominator:
        exponent -= 1
    shift = 23 - exponent
    if shift >= 0:
        scaled_numerator = numerator << shift
        scaled_denominator = denominator
    else:
        scaled_numerator = numerator
        scaled_denominator = denominator << -shift
    rounded, remainder = divmod(scaled_numerator, scaled_denominator)
    half = scaled_denominator // 2
    if remainder > half or (remainder == half and rounded & 1):
        rounded += 1
    result = math.ldexp(float(rounded), exponent - 23)
    return -result if negative else result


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
            "&title=Judge Windows",
            "&artist=Test",
            "&lv_3=1",
            "&chart_3=",
            "bpm 0 900",
            *body,
            "",
        )
    )
    return parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER))


@dataclass(frozen=True, slots=True)
class _Row:
    enable: bool = True
    unify: bool = False
    early_limit: float = 3.0
    early_floor: float = 0.1
    late_floor: float = 0.1
    late_limit: float = 3.0


def _write_row(
    data: bytearray,
    config_row: int,
    row: _Row,
) -> None:
    derived = 352 * 4 + 56 * config_row
    struct.pack_into("<i", data, derived, int(row.enable))
    struct.pack_into("<i", data, derived + 4, int(row.unify))
    struct.pack_into("<f", data, derived + 8, -row.early_limit)
    struct.pack_into("<f", data, derived + 28, -row.early_floor)
    struct.pack_into("<f", data, derived + 32, row.late_limit)
    struct.pack_into("<f", data, derived + 52, row.late_floor)
    window = 0x588 + 56 * config_row
    struct.pack_into("<f", data, window, -row.early_limit)
    struct.pack_into("<f", data, window + 20, -row.early_floor)
    struct.pack_into("<f", data, window + 24, row.late_limit)
    struct.pack_into("<f", data, window + 44, row.late_floor)


def _judge_config(rows: tuple[_Row, ...] | None = None):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        JudgeTimingConfig,
    )

    rows = rows or (_Row(),) * 4
    data = bytearray(0xB0C)
    # difficulty=3 的 bindRowsFromConfig 固定选择 (1, 3, 4, 6) 四行。
    for logical, config_row in enumerate((1, 3, 4, 6)):
        _write_row(data, config_row, rows[logical])
    return JudgeTimingConfig.from_bytes(bytes(data))


def _tighten(score, config, monkeypatch):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        lxchu_bind,
    )

    captured = []
    original = lxchu_bind._lane_window

    def recording(config_arg, row, note, offset, early, early_flags, late, late_flags):
        captured.append(
            {
                "note": note,
                "early": tuple(early),
                "early_flags": tuple(early_flags),
                "late": tuple(late),
                "late_flags": tuple(late_flags),
            }
        )
        return original(
            config_arg,
            row,
            note,
            offset,
            early,
            early_flags,
            late,
            late_flags,
        )

    monkeypatch.setattr(lxchu_bind, "_lane_window", recording)
    tightened = lxchu_bind.tighten_judge_windows(
        score,
        config,
        difficulty=3,
        judge_timing_offset=0.0,
    )
    return tightened, captured


def _assert_no_flags(captured) -> None:
    assert len(captured) == 2
    assert all(not any(entry["early_flags"]) for entry in captured)
    assert all(not any(entry["late_flags"]) for entry in captured)


def test_judge_windows_leave_isolated_notes_untouched(monkeypatch):
    """迁移 ``tightenJudgeWindows / leaves isolated notes untouched``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bind/judgeWindows.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        lxchu_bind,
    )

    tightened, captured = _tighten(
        _score("tap 0 0-3"),
        _judge_config(),
        monkeypatch,
    )
    assert len(captured) == 1
    assert not any(captured[0]["early_flags"])
    assert not any(captured[0]["late_flags"])
    assert tightened.notes[0].judge_early == -3.0
    assert tightened.notes[0].judge_late == 3.0
    assert lxchu_bind._lane_window is not None


def test_judge_windows_tighten_overlapping_lane_neighbours(monkeypatch):
    """迁移 ``tightens the late and early side on overlapping lanes``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bind/judgeWindows.test.ts``。
    """
    score = _score(
        "tap 0 0-3",
        "tap 24 2-5",
    )
    tightened, captured = _tighten(score, _judge_config(), monkeypatch)
    assert len(captured) == 2
    left, right = captured
    assert left["late_flags"][:6] == (False, False, True, True, False, False)
    assert right["early_flags"][:6] == (False, False, True, True, False, False)
    assert not any(left["early_flags"])
    assert not any(right["late_flags"])
    gap = _f32(_f32(score.timeline.ms_at_tick(24)) * _f32(0.06))
    half = _f32(gap * _f32(0.5))
    assert left["late"][2] == half
    assert right["early"][3] == half
    assert tightened.notes[0].judge_late == 3.0
    assert tightened.notes[1].judge_early == -3.0


def test_judge_windows_keep_floor_when_half_gap_is_below_it(monkeypatch):
    """迁移 ``keeps the floor when half the gap is below it``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bind/judgeWindows.test.ts``。
    """
    row = _Row(late_floor=2.0)
    _tightened, captured = _tighten(
        _score("tap 0 0-3", "tap 24 0-3"),
        _judge_config((row, _Row(), _Row(), _Row())),
        monkeypatch,
    )
    assert captured[0]["late_flags"][0] is True
    assert captured[0]["late"][0] == 2.0


def test_judge_windows_unify_spreads_tightest_window_across_all_lanes(
    monkeypatch,
):
    """迁移 ``spreads the tightest window across all lanes when unify is set``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bind/judgeWindows.test.ts``。
    """
    unified = _Row(unify=True)
    _tightened, captured = _tighten(
        _score("tap 0 0-3", "tap 24 2-5"),
        _judge_config((unified,) * 4),
        monkeypatch,
    )
    assert all(captured[0]["late_flags"])
    assert all(captured[1]["early_flags"])


def test_judge_windows_do_not_pair_notes_at_same_position(monkeypatch):
    """迁移 ``does not pair notes at the same beat position``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bind/judgeWindows.test.ts``。
    """
    _tightened, captured = _tighten(
        _score("tap 0 0-3", "tap 0 2-5"),
        _judge_config(),
        monkeypatch,
    )
    _assert_no_flags(captured)


def test_judge_windows_do_not_pair_notes_on_disjoint_lanes(monkeypatch):
    """迁移 ``does not pair notes on disjoint lanes``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bind/judgeWindows.test.ts``。
    """
    _tightened, captured = _tighten(
        _score("tap 0 0-3", "tap 24 8-11"),
        _judge_config(),
        monkeypatch,
    )
    _assert_no_flags(captured)


def test_judge_windows_ignore_disabled_rows(monkeypatch):
    """迁移 ``ignores note types whose row is disabled``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bind/judgeWindows.test.ts``。
    """
    tightened, captured = _tighten(
        _score("tap 0 0-3", "tap 24 0-3"),
        _judge_config((_Row(enable=False), _Row(), _Row(), _Row())),
        monkeypatch,
    )
    assert captured == []
    assert all(
        note.judge_early is None and note.judge_late is None for note in tightened.notes
    )


def test_judge_windows_select_ex_row_for_ex_hold_or_slide(monkeypatch):
    """迁移 ``selects the EX row for EX HOLD/SLIDE via +0x8c``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bind/judgeWindows.test.ts``。
    """
    score = _score(
        "hold 0..96 0-3 ex center",
        "hold 24..120 2-5 ex center",
    )
    tightened, captured = _tighten(
        score,
        _judge_config((_Row(), _Row(enable=False), _Row(), _Row())),
        monkeypatch,
    )
    assert captured == []
    assert all(note.judge_early is None for note in tightened.notes)


def test_judge_windows_scaled_gap_routes_inexact_double_to_extended():
    """迁移 ``routes a pair whose double difference is inexact to the extended path``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bind/judgeWindows.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        lxchu_bind,
    )

    scale = _f32(0.06)
    scaled = _f32(_f32(100.0) * scale)
    earlier = 0.05555550381541252
    inexact_reference = _f32_fraction(
        Fraction.from_float(scaled)
        - Fraction.from_float(earlier) * Fraction.from_float(scale)
    )
    direct = _f32(scaled - earlier * scale)
    assert direct != inexact_reference
    assert lxchu_bind._scaled_gap(scaled, earlier) == inexact_reference
    assert _f32(inexact_reference * 0.5) == lxchu_bind._f32(
        lxchu_bind._scaled_gap(scaled, earlier) * 0.5
    )
