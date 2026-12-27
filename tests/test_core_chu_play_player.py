"""落雪 ``chart/play/player.test.ts`` 的交互判定语义移植。"""

from __future__ import annotations

import math

import pytest

_COMMIT = "c51d089593d211e877a6deaa283f2fc13ae2f739"
_SOURCE = "packages/chunithm-chart-engine/src/chart/play/player.test.ts"

_PATTERN = """&format=lxchu/1
&id=0
&title=Pattern Check
&artist=test
&genre=test
&bpm=120

&lv_3=10
&chart_3=
bpm 0 120
beat 0 4/4
tap 768 0-3
tap 864 4-7 ex up
tap 960 8-11
  air up
flick 1056 12-15
mine 1152 6-9
tap 1248 0-1
tap 1250 0-1
hold 1344..1536 0-3
  airhold -> 1728
slide 1920 4-7 -> 2112 8-11
  air down
slide 2304 0-3 ~> 2400 4-7 -> 2496 8-11
  airslide h5 -> 2592 8-11 h5
crush 2688 12-15 h5 every 1 -> 2690 12-15 h1
tap 2880 0-15
"""


def _config(ini: str = ""):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        JudgeTimingConfig,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.judge_timing_config import (  # noqa: E501
        compile_judge_timing_ini,
    )

    return JudgeTimingConfig.from_bytes(compile_judge_timing_ini(ini.encode()))


def _load(pattern: str = _PATTERN, ini: str = ""):
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        spawn_steps,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_chart import (  # noqa: E501
        adapt_play_score,
        play_note_objects,
    )

    document = parse_lxchu(pattern, ChuDifficulty.MASTER)
    score = parse_lxchu_score(document)
    play_score = adapt_play_score(
        score,
        _config(ini).data,
        difficulty=3,
    )
    spawns = spawn_steps(
        score,
        speed=0.8,
        step_count=play_score.steps,
    )
    objects = play_note_objects(play_score, spawns)
    return {
        "score": play_score,
        "steps": play_score.steps,
        "objects": objects,
        "context": play_score.context,
        "config": _config(ini),
        "raw_score": score,
    }


def _touch(ms: float, mask: int, hold: float = 30.0):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_player import (  # noqa: E501
        PlayControlInput,
    )

    return [
        PlayControlInput(ms * 0.06, mask, False, True),
        PlayControlInput((ms + hold) * 0.06, mask, False, False),
    ]


def _raise_air(ms: float, hold: float = 30.0):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_player import (  # noqa: E501
        PlayControlInput,
    )

    return [
        PlayControlInput(ms * 0.06, 0, True, True),
        PlayControlInput((ms + hold) * 0.06, 0, True, False),
    ]


def _lanes(first: int, last: int) -> int:
    return ((1 << (last + 1)) - 1) & ~((1 << first) - 1)


def _write_state(
    table: dict[str, list[tuple[int, int]]],
    key: str,
    step: int,
    value: int,
) -> None:
    values = table.setdefault(key, [])
    if values and values[-1][1] == value:
        return
    if values and values[-1][0] == step:
        values.pop()
    values.append((step, value))


def _play(
    inputs,
    options=None,
    skip_until: float = -1,
    chart=None,
):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_player import (  # noqa: E501
        PlayerOutput,
        PlayerOptions,
        create_player,
    )

    chart = chart or _load()
    judgments = []
    models: dict[str, list[tuple[int, int]]] = {}
    bands: dict[str, list[tuple[int, int]]] = {}
    output = PlayerOutput(
        model=lambda record, part, step, shown: _write_state(
            models, f"{record}/{part}", step, shown
        ),
        band=lambda kind, record, step, state: _write_state(
            bands, f"{kind}/{record}", step, state
        ),
        judge=judgments.append,
        sound=lambda object_, sound, skipped: None,
        end_step=lambda step: None,
    )
    player = create_player(
        score=chart["score"],
        objects=chart["objects"],
        context=chart["context"],
        output=output,
        options=options or PlayerOptions(),
    )
    for item in sorted(inputs, key=lambda event: event.frames):
        player.push(item)
    player.advance(
        chart["steps"] + 600,
        int(skip_until) if skip_until != math.inf else math.inf,
    )

    def at(class_name: str, nth: int = 0):
        return [item for item in judgments if item.object.class_name == class_name][nth]

    class Played(dict):
        def at(self, class_name: str, nth: int = 0):
            return at(class_name, nth)

    return Played(
        {
            "chart": chart,
            "player": player,
            "judgments": judgments,
            "models": models,
            "bands": bands,
            "finished": player.finished,
            "at": at,
        }
    )


def test_skipped_play_matches_automatic_lifecycle_for_every_note_family():
    chart = _load()
    played = _play([], None, math.inf, chart)
    assert len({obj.class_name for obj in chart["objects"]}) == 10
    assert played["finished"]
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        LxchuRenderSettings,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_lifecycle import (  # noqa: E501
        LxchuJudgePart,
    )

    lifecycle = LxchuLifecycle(
        chart["raw_score"],
        LxchuRenderSettings(
            difficulty=3,
            speed=0.8,
            speed_row=0,
            judge_config=_config(),
            judge_timing_row=20,
        ),
    )
    expected = [
        (
            judgment.step,
            int(judgment.phase),
            2 if judgment.part is LxchuJudgePart.SECONDARY else 1,
            False
            if chart["raw_score"].notes[judgment.note_index].kind.value == "crush"
            else judgment.element,
            judgment.note_index,
        )
        for judgment in lifecycle.judgments
    ]
    actual = [
        (
            judgment.step,
            judgment.judge_phase,
            judgment.part,
            judgment.element,
            judgment.object.record,
        )
        for judgment in played["judgments"]
    ]
    assert sorted(actual) == sorted(expected)


@pytest.mark.parametrize("fraction", [0, 0.375])
def test_missed_notes_sample_within_uv_range_at_sub_step(fraction):
    """迁移 ``player.test.ts`` 的 missed-note 子步 UV 采样块。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/play/player.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        LxchuRenderSettings,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        NoteSpaceState,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_player import (  # noqa: E501
        PlayerOutput,
        create_player,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.motion_parts import (  # noqa: E501
        GROUND_MAIN_PART,
        motion_parts,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.notes_tables import (  # noqa: E501
        speed_for_row_index,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.live_playback import (  # noqa: E501
        create_live_playback,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_score_adapter import (  # noqa: E501
        adapt_note_chart,
    )

    chart = _load()
    lifecycle = LxchuLifecycle(
        chart["raw_score"],
        LxchuRenderSettings(
            difficulty=3,
            speed=0.8,
            speed_row=0,
            judge_config=_config(),
            judge_timing_row=20,
        ),
    )
    adapted = adapt_note_chart(
        chart["raw_score"],
        lifecycle=lifecycle,
    )
    assert adapted.live_playback is not None
    runs = adapted.live_playback.runs
    player = create_player(
        score=chart["score"],
        objects=chart["objects"],
        context=chart["context"],
        output=PlayerOutput(
            model=lambda *_args: None,
            band=lambda *_args: None,
            judge=lambda *_args: None,
            sound=lambda *_args: None,
            end_step=lambda *_args: None,
        ),
        options=None,
    )
    slack = 60
    state = NoteSpaceState(
        0.0,
        float(speed_for_row_index(0)),
        0.0,
        1.5,
    )
    model_states = type(
        "_ShownStates",
        (),
        {
            "shown_at": lambda self, _record, _part, _step: True,
            "has": lambda self, _record, _part=None: True,
            "mode_at": lambda self, _record, _step: 3,
        },
    )()
    playback = create_live_playback(
        adapted.score,
        runs,
        state,
        model_states,
        slack,
    )
    parts = motion_parts(adapted.score, runs, 0)
    late_samples = 0
    for step in range(chart["steps"] + slack):
        player.advance(step)
        count = playback.update(step, 0, 1.0)
        active = set(playback.records[:count])
        for part in parts:
            record = part.run.object.record
            visible_part = GROUND_MAIN_PART if part.pool is None else part.part
            if (
                record not in active
                or step >= part.release + slack
                or not model_states.shown_at(record, visible_part, step)
            ):
                continue
            frame = playback.at(
                record,
                part.part,
                part.model,
                step + fraction,
            )
            assert frame >= 0
            assert frame <= part.clock.upper
            if step >= part.release:
                late_samples += 1
    assert late_samples > 0


def test_tap_grades_by_touch_time():
    hit = _play(_touch(4000, _lanes(0, 3))).at("TapNote")
    assert hit.grade == 4
    assert hit.timing == 0
    late = _play(_touch(4050, _lanes(0, 3))).at("TapNote")
    assert late.grade == 2
    assert late.timing == pytest.approx(3, abs=0.01)
    early = _play(_touch(3920, _lanes(2, 2))).at("TapNote")
    assert early.grade == 1
    assert early.timing < 0


@pytest.mark.parametrize("kind", ["none", "outside", "early"])
def test_tap_misses_when_untouched_outside_lane_or_window(kind):
    inputs = (
        []
        if kind == "none"
        else _touch(4000, _lanes(4, 5))
        if kind == "outside"
        else _touch(3800, _lanes(0, 3))
    )
    tap = _play(inputs).at("TapNote")
    assert tap.grade == 0
    assert tap.step > 480


def test_judged_tap_hides_from_commit_step():
    played = _play(_touch(3990, _lanes(0, 3)))
    tap = next(obj for obj in played["chart"]["objects"] if obj.class_name == "TapNote")
    assert played["models"][f"{tap.record}/{0xFFF8}"][-1] == (
        played["at"]("TapNote").step,
        0,
    )


def test_one_touch_takes_one_note_per_lane():
    result = _play(_touch(6505, _lanes(0, 1)))
    taps = [
        judgment
        for judgment in result["judgments"]
        if judgment.object.class_name == "TapNote" and 770 < judgment.step < 800
    ]
    assert [judgment.grade > 0 for judgment in taps] == [True, False]


def test_ex_tap_is_critical_anywhere_in_window():
    assert _play(_touch(4580, _lanes(4, 7))).at("CharaTapNote").grade >= 3


def test_hold_counts_ticks_while_held_and_dims_after_release():
    played = _play(_touch(7000, _lanes(0, 3), 1000))
    hold = next(
        obj for obj in played["chart"]["objects"] if obj.class_name == "HoldNote"
    )
    grades = [item.grade for item in played["judgments"] if item.object == hold]
    assert len(grades) > 2
    assert all(grade == 4 for grade in grades)

    released = _play(_touch(7000, _lanes(0, 3), 300))
    ticks = [
        item.grade for item in released["judgments"] if item.object.order == hold.order
    ]
    assert ticks[0] == 4
    assert ticks[-1] == 0
    assert any(state == 2 for _step, state in released["bands"][f"band/{hold.record}"])


def test_hold_head_already_held_is_taken():
    held = _play(_touch(6900, _lanes(0, 3), 1100))
    assert (
        next(
            item
            for item in held["judgments"]
            if item.object.class_name == "HoldNote" and item.judge_phase == 0
        ).grade
        == 4
    )


def test_mine_missed_while_lanes_held():
    assert _play([]).at("MineNote").grade == 4
    assert _play(_touch(5950, _lanes(7, 8), 200)).at("MineNote").grade == 0


def test_flick_grades_touch_and_slash_with_late_attack_fallback():
    def flick(inputs, options=None):
        return _play(inputs, options).at("FlickNote")

    assert flick([]).grade == 0
    unslashed = flick(_touch(5500, _lanes(12, 12)))
    assert unslashed.grade == 1
    assert unslashed.timing > 0
    assert (
        flick(
            [
                *_touch(5480, _lanes(12, 12), 60),
                *_touch(5500, _lanes(13, 13)),
            ]
        ).grade
        >= 3
    )
    assert (
        flick(
            [
                *_touch(5500, _lanes(12, 12), 200),
                *_touch(5620, _lanes(13, 13)),
            ]
        ).grade
        == 2
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_player import (  # noqa: E501
        PlayerOptions,
    )

    assert (
        flick(
            _touch(5500, _lanes(12, 12)),
            PlayerOptions(flick_needs_motion=False),
        ).grade
        > 0
    )


def test_hold_tick_grades_break_since_release():
    def first_tick(let_go):
        return next(
            item.grade
            for item in _play(_touch(7000, _lanes(0, 3), let_go - 7000))["judgments"]
            if item.object.class_name == "HoldNote" and item.judge_phase != 0
        )

    assert first_tick(7215) >= 3
    assert first_tick(7175) == 2
    assert first_tick(7125) == 1
    assert first_tick(7070) == 0


def test_touchscreen_flick_requires_same_finger_swipe():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_player import (  # noqa: E501
        PlayerOptions,
    )

    options = PlayerOptions(touch_mode=True, flick_needs_motion=True)
    head_value = _touch(5500, 1 << 12)[0]
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_player import (  # noqa: E501
        PlayFlickInput,
        PlayControlInput,
    )

    head = PlayControlInput(
        head_value.frames,
        1 << 12,
        False,
        True,
        stroke=1,
    )
    swipe = PlayFlickInput(5510 * 0.06, 1 << 12, 1)
    assert _play([head, swipe], options).at("FlickNote").grade == 4
    displaced = PlayControlInput(
        5000 * 0.06,
        1 << 12,
        False,
        True,
        stroke=1,
    )
    assert _play([displaced, swipe], options).at("FlickNote").grade == 4
    assert (
        _play(
            [head, PlayFlickInput(5510 * 0.06, 1 << 12, 2)],
            options,
        )
        .at("FlickNote")
        .grade
        == 1
    )
    assert (
        _play(
            [head],
            PlayerOptions(touch_mode=True, flick_needs_motion=False),
        )
        .at("FlickNote")
        .grade
        == 4
    )


def test_air_hold_sustains_ticks_but_actions_need_fresh_gesture():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_player import (  # noqa: E501
        PlayerOptions,
    )

    options = PlayerOptions(touch_mode=True, flick_needs_motion=True)
    hold = _raise_air(8000, 6500)
    still = _play(hold, options)["judgments"]
    moving = _play(
        [*hold, _raise_air(9000)[0], _raise_air(14000)[0]],
        options,
    )["judgments"]
    for notes in (still, moving):
        ticks = [
            item
            for item in notes
            if item.object.class_name == "AirHoldNote"
            and item.judge_phase == 1
            and not item.element
        ]
        assert ticks
        assert all(item.grade == 4 for item in ticks)
    for notes, hit in ((still, False), (moving, True)):
        actions = [
            item
            for item in notes
            if (item.object.class_name == "AirHoldNote" and item.element)
            or item.object.class_name == "AirLadderNote"
        ]
        assert len(actions) > 1
        assert all((item.grade > 0) is hit for item in actions)


def test_air_hold_tick_grades_time_since_hand_down():
    grades = [
        item.grade
        for item in _play(_raise_air(8000, 380))["judgments"]
        if item.object.class_name == "AirHoldNote" and item.judge_phase != 0
    ]
    assert grades[0] >= 3
    assert grades[1] == 2
    assert grades[-1] == 0


def test_air_ladder_element_accepts_hand_within_window():
    def crush(inputs):
        return [
            item.grade
            for item in _play(inputs)["judgments"]
            if item.object.class_name == "AirLadderNote"
        ]

    assert all(grade == 4 for grade in crush(_raise_air(13850)))
    assert all(grade == 4 for grade in crush(_raise_air(14150)))
    assert all(grade == 0 for grade in crush(_raise_air(13650)))
    assert all(grade == 0 for grade in crush(_raise_air(14350)))


def test_air_takes_gesture_after_note_not_before_window():
    assert _play(_raise_air(5050)).at("AirNote").grade > 0
    assert _play(_raise_air(4500)).at("AirNote").grade == 0


def test_full_play_of_justices_scores_1010000():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_score_keeper import (  # noqa: E501
        create_score_keeper,
    )

    played = _play([], None, math.inf)
    keeper = create_score_keeper(played["chart"]["score"])
    judgments = played["judgments"]
    values = keeper.judge(0, 1, 0, 4)
    for item in judgments[1:]:
        values = keeper.judge(
            item.object.record,
            item.part,
            item.judge_phase,
            4,
        )
    assert values.score == 1_010_000
    assert values.combo == len(judgments)
    assert keeper.judge(0, 1, 0, 0).combo == 0


def test_effects_keep_identity_and_restart_gets_new_sequence():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_effects import (  # noqa: E501
        create_play_effects,
    )

    played = _play([*_touch(4000, _lanes(0, 3)), *_touch(4500, _lanes(4, 7))])
    effects = create_play_effects(
        played["chart"]["score"],
        lambda _judgment: 0,
    )
    judgments = played["judgments"]
    effects.add(judgments[0])
    first = effects.effects
    effects.add(judgments[1])
    next_effects = effects.effects
    assert len(first.instances.ids) > 0
    assert next_effects.sequence is first.sequence
    assert next_effects.instances.ids[: len(first.instances.ids)] == first.instances.ids
    restarted = create_play_effects(
        played["chart"]["score"],
        lambda _judgment: 0,
    ).effects
    assert restarted.sequence is not next_effects.sequence
    assert restarted.instances.ids == ()


def test_missing_first_ex_note_can_show_second_direction():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        LxchuRenderSettings,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_effects import (  # noqa: E501
        create_play_effects,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_requests import (  # noqa: E501
        build_effect_requests,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_schedule import (  # noqa: E501
        effect_sweep,
    )

    chart = _load(
        _PATTERN.split("tap 768")[0] + "tap 768 0-3 ex up\ntap 774 8-11 ex down\n"
    )
    lifecycle = LxchuLifecycle(
        chart["raw_score"],
        LxchuRenderSettings(
            difficulty=3,
            speed=0.8,
            speed_row=0,
            judge_config=_config(),
            judge_timing_row=20,
        ),
    )
    plan = build_effect_requests(chart["raw_score"], lifecycle)
    baked = effect_sweep(plan.requests, chart["steps"])
    baked_resources = {spec.resource_id for spec in baked.specs}
    effects = create_play_effects(chart["score"], lambda _judgment: 0)
    for judgment in _play(
        _touch(4032, _lanes(8, 11)),
        None,
        -1,
        chart,
    )["judgments"]:
        effects.add(judgment)
    live_resources = effects.effects.instances.resource
    live_only = [
        resource for resource in live_resources if resource not in baked_resources
    ]
    assert live_only
    for resource in live_only:
        assert resource in plan.possible_resources


def test_play_session_preserves_late_clocks_until_explicit_restart():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_player import (  # noqa: E501
        PlayerOptions,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_worker import (  # noqa: E501
        handle_chart_request,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_session import (  # noqa: E501
        create_play_session,
    )

    answer = handle_chart_request(
        {
            "id": 1,
            "bytes": _PATTERN.encode(),
            "config": _config().data,
            "difficulty": 3,
            "mirror": False,
            "musicId": 0,
            "includeScore": True,
        }
    )
    assert answer.message.ok
    loaded = answer.message
    session = create_play_session(
        {
            "chart": {
                "score": loaded.score,
                "livePlayback": loaded.livePlayback,
            },
            "config": _config(),
            "difficulty": 3,
            "judge_timing_row": 20,
            "sounds": lambda: None,
            "text": lambda _judgment: 0,
            "options": lambda: PlayerOptions(flick_needs_motion=True),
        }
    )
    session.set_playing(True, 0)
    session.control(
        {"lanes": 15, "down": True, "air": False},
        4.0,
    )
    session.advance(500)
    stats = session.stats.get_snapshot()
    assert stats.score > 0
    session.advance(499)
    assert session.stats.get_snapshot() is stats
    session.restart(499)
    after = session.stats.get_snapshot()
    assert after.score == 0
    assert after.partial


def test_nearby_ex_tap_only_protects_overlapping_lanes():
    chart = _load(
        _PATTERN.split("tap 768")[0] + "tap 768 0-1\ntap 780 0-3 ex up\n",
        "[EXT.HARD]\nMINIMALIZE=0",
    )

    def grades(lane: int):
        return [
            item.grade
            for item in _play(
                [
                    *_touch(4000, 1, 2),
                    *_touch(4010, 1 << lane, 2),
                ],
                None,
                -1,
                chart,
            )["judgments"]
        ]

    assert grades(0) == [4, 0]
    assert grades(3)[1] > 0


def _surface(ms: float, touch: int, beams: int = 0):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_player import (  # noqa: E501
        PlaySurfaceInput,
    )

    return PlaySurfaceInput(ms * 0.06, touch, beams)


def test_surface_second_electrode_hits_next_tap():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_player import (  # noqa: E501
        PlayerOptions,
    )

    chart = _load(_PATTERN.split("tap 768")[0] + "tap 768 0-0\ntap 864 0-0\n")
    options = PlayerOptions(
        surface={"touch": 0, "beams": 0},
        flick_needs_motion=False,
    )
    result = _play(
        [_surface(4000, 1), _surface(4500, 3)],
        options,
        -1,
        chart,
    )
    assert [item.grade for item in result["judgments"]] == [4, 4]


def test_surface_flick_tracks_movement_and_combines_grades():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_player import (  # noqa: E501
        PlayerOptions,
    )

    options = PlayerOptions(
        surface={"touch": 0, "beams": 0},
        flick_needs_motion=False,
    )
    a = 1 << 24
    b = 1 << 26
    assert (
        _play(
            [_surface(5500, a), _surface(5510, a | b)],
            options,
        )
        .at("FlickNote")
        .grade
        == 1
    )
    assert (
        _play(
            [_surface(5500, a), _surface(5620, b)],
            options,
        )
        .at("FlickNote")
        .grade
        == 4
    )


def test_surface_hold_remembers_interruption_until_next_tick():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_player import (  # noqa: E501
        PlayerOptions,
    )

    options = PlayerOptions(
        surface={"touch": 0, "beams": 0},
        flick_needs_motion=False,
    )
    result = _play(
        [_surface(7000, 1), _surface(7080, 0), _surface(7160, 1)],
        options,
    )
    grades = [
        item.grade
        for item in result["judgments"]
        if item.object.class_name == "HoldNote"
    ][:3]
    assert grades == [4, 2, 4]
    assert _play([_surface(6800, 1)], options).at("HoldNote").grade == 0


def test_surface_mine_brief_touch_is_released():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_player import (  # noqa: E501
        PlayerOptions,
    )

    options = PlayerOptions(
        surface={"touch": 0, "beams": 0},
        flick_needs_motion=False,
    )
    assert (
        _play(
            [_surface(6000, 1 << 14), _surface(6010, 0)],
            options,
        )
        .at("MineNote")
        .grade
        == 4
    )
    assert (
        _play(
            [_surface(5900, 1 << 14), _surface(6100, 0)],
            options,
        )
        .at("MineNote")
        .grade
        == 0
    )


def test_surface_air_uses_motion_between_nonneutral_beams():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_player import (  # noqa: E501
        PlayerOptions,
    )

    options = PlayerOptions(
        surface={"touch": 0, "beams": 0},
        flick_needs_motion=False,
    )
    assert (
        _play(
            [_surface(4800, 0, 1), _surface(5050, 0, 2)],
            options,
        )
        .at("AirNote")
        .grade
        == 4
    )
