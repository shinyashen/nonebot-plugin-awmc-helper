"""``lxchu/1`` bind 前置语义：EX 提升、判定窗、spawn 与 tutorial。"""

from __future__ import annotations

import struct

import pytest


def _score(*body: str, header: tuple[str, ...] = ()):
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )

    text = "\n".join(
        (
            "&format=lxchu/1",
            "&id=1",
            "&title=Bind",
            "&artist=Test",
            *header,
            "&chart_3=",
            *body,
            "",
        )
    )
    return parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER))


def _write_bind_row(
    config: bytearray,
    row: int,
    *,
    enable: bool,
    unify: bool,
    early_limit: float,
    early_floor: float,
    late_limit: float,
    late_floor: float,
) -> None:
    base = 352 * 4 + 56 * row
    struct.pack_into("<i", config, base, int(enable))
    struct.pack_into("<i", config, base + 4, int(unify))
    window = 0x588 + 56 * row
    struct.pack_into("<f", config, window, -early_limit)
    struct.pack_into("<f", config, window + 20, -early_floor)
    struct.pack_into("<f", config, window + 24, late_limit)
    struct.pack_into("<f", config, window + 44, late_floor)


def _judge_config(
    *,
    early_limit: float = 3.0,
    early_floor: float = 0.1,
    late_floor: float = 0.1,
    late_limit: float = 3.0,
    unify: bool = False,
):
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        JudgeTimingConfig,
    )

    data = bytearray(chu_fixtures.make_chu_judge_timing())
    for row in range(7):
        _write_bind_row(
            data,
            row,
            enable=True,
            unify=unify,
            early_limit=early_limit,
            early_floor=early_floor,
            late_limit=late_limit,
            late_floor=late_floor,
        )
    return JudgeTimingConfig.from_bytes(bytes(data))


def test_promote_ex_notes_matches_upstream_preprocessing():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        promote_ex_notes,
    )

    score = _score(
        "bpm 0 120",
        "tap 384 0-1 ex up",
        "tap 384 2-3 ex down",
        "tap 384 1-2",
        "tap 384 0-4",
        "hold 768..1152 0-7 ex center",
        "hold 768..1152 2-5",
        "slide 768 4-7 -> 1152 8-11",
        "hold 1536..1920 0-7",
        "tap 1536 0-7",
        "flick 1536 8-11",
    )
    promoted = promote_ex_notes(score)
    assert promoted.notes[2].ex_effect == "up"
    assert promoted.notes[3].ex_effect is None
    assert promoted.notes[5].ex_effect == "center"
    assert promoted.notes[6].ex_effect == "center"
    assert promoted.notes[8].ex_effect is None
    assert promoted.notes[9].ex_effect is None


def test_tighten_judge_windows_tightens_neighbours_and_unifies_row():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        tighten_judge_windows,
    )

    # 4 tick = 1.25 frame；两个 TAP 在轨道 2 上相邻但不同拍。
    score = _score(
        "bpm 0 120",
        "tap 384 0-3",
        "tap 388 0-3",
        "tap 8 8-11",
    )
    tightened = tighten_judge_windows(
        score,
        _judge_config(unify=False),
        difficulty=3,
        judge_timing_offset=0.0,
    )
    first, second, isolated = tightened.notes
    assert first.judge_late == pytest.approx(0.625, abs=1e-5)
    assert second.judge_early == pytest.approx(-0.625, abs=1e-5)
    assert isolated.judge_early == pytest.approx(-3.0)
    assert isolated.judge_late == pytest.approx(3.0)

    unified = tighten_judge_windows(
        score,
        _judge_config(unify=True),
        difficulty=3,
        judge_timing_offset=0.0,
    )
    assert unified.notes[1].judge_early == pytest.approx(-0.625, abs=1e-5)
    # unify 只展开当前音符；同 bind row 的远端音符不能被污染。
    assert unified.notes[2].judge_early == pytest.approx(-3.0)
    assert unified.notes[2].judge_late == pytest.approx(3.0)


def test_chart_spawn_step_count_includes_secondary_air_end():
    """AIR-HOLD/SLIDE 的尾端超过主对象时也要延长 motion track 范围。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        chart_spawn_step_count,
    )

    hold = _score(
        "bpm 0 120",
        "tap 384 0-3",
        "  airhold -> 3840",
    )
    assert chart_spawn_step_count(hold) == 2640

    slide = _score(
        "bpm 0 120",
        "tap 384 0-3",
        "  airslide h5 -> 3840 0-3 h5",
    )
    assert chart_spawn_step_count(slide) == 2640


def test_spawn_steps_fixed_speed_and_scroll_contract():
    """默认集只留固定小样本；随机 dense oracle 位于本地重量级验收。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import spawn_steps

    score = _score(
        "bpm 0 120",
        "speed:0 0..384 -1",
        "speed:0 384..1152 2",
        "scroll 0..1536 -1",
        "tap 768 0-3",
        "hold 768..1152 0-3",
        "flick 1152 4-7",
    )
    assert spawn_steps(score, speed=0.8) == (0, 0, 0)
    assert spawn_steps(score, speed=6.4) == (416, 416, 656)


def test_tutorial_hides_mid_ticks_only_during_speed_stop():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        LxchuJudgeComponent,
    )

    body = (
        "bpm 0 120",
        "speed 384..768 0",
        "hold 384..768 0-3",
    )
    plain = LxchuLifecycle(_score(*body))
    tutorial = LxchuLifecycle(_score(*body, header=("&tutorial_3=1",)))
    plain_mid = [
        item
        for item in plain.judgments
        if item.component is LxchuJudgeComponent.NOTE and item.phase == 1
    ]
    tutorial_mid = [
        item
        for item in tutorial.judgments
        if item.component is LxchuJudgeComponent.NOTE and item.phase == 1
    ]
    assert plain_mid
    assert tutorial_mid == []


def test_crush_waits_for_last_joint_time_before_removal():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        LxchuJudgeComponent,
    )

    lifecycle = LxchuLifecycle(
        _score(
            "bpm 0 120",
            "crush 384 0-3 h1 every 48 -> 768 0-3 h1",
        )
    )
    samples = [
        item
        for item in lifecycle.judgments
        if item.component is LxchuJudgeComponent.NOTE
    ]
    assert samples
    last_judged = max(item.step for item in samples)
    assert lifecycle.timed[0].remove_step == max(last_judged + 1, 480)


def test_barline_ticks_follow_beat_changes_and_duplicate_last_wins():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        chart_last_tick,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_events import (  # noqa: E501
        barline_ticks,
    )

    score = _score(
        "bpm 0 120",
        "beat 0 4/4",
        "beat 384 3/4",
        "beat 384 2/4",
        "tap 1536 0-3",
    )
    assert barline_ticks(
        score.timeline,
        chart_last_tick(score),
    ) == (0, 384, 576, 768, 960, 1152, 1344, 1536, 1728, 1920)


def test_bind_score_unknown_types_are_counted_and_note_widths_match_parser():
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_chart import (  # noqa: E501
        NOTE_WIDTHS,
        play_note_objects,
        unsupported_note_type_counts,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s.score.common import (  # noqa: E501
        real_width,
    )

    assert unsupported_note_type_counts(
        (
            SimpleNamespace(type_code=0),
            SimpleNamespace(type_code=77),
            SimpleNamespace(type_code=77),
        )
    ) == ({"type": 77, "count": 2},)
    assert (
        play_note_objects(
            SimpleNamespace(
                records=(
                    SimpleNamespace(
                        type_code=77,
                        secondary_type=-1,
                        class_name="SLA",
                    ),
                )
            ),
            (0,),
        )
        == ()
    )
    for index in range(-1, len(NOTE_WIDTHS) + 1):
        expected = 0 if index < 0 or index >= len(NOTE_WIDTHS) else NOTE_WIDTHS[index]
        assert real_width(index) == expected
