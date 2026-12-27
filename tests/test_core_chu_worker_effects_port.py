"""落雪 ``chart/sweep/effects.test.ts`` 的 worker effect sweep 语义。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

_COMMIT = "c51d089593d211e877a6deaa283f2fc13ae2f739"
_SOURCE = "packages/chunithm-chart-engine/src/chart/sweep/effects.test.ts"


def _config():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        JudgeTimingConfig,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.judge_timing_config import (  # noqa: E501
        compile_judge_timing_ini,
    )

    return JudgeTimingConfig.from_bytes(compile_judge_timing_ini(b""))


def _chart(body: list[str], mirror: bool):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        LxchuRenderSettings,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_chart import (  # noqa: E501
        adapt_play_score,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.parse_chart import (  # noqa: E501
        parse_chart,
    )

    text = "\n".join(
        [
            "&format=lxchu/1",
            "&id=1",
            "&chart_3=",
            "bpm 0 120",
            *body,
            "",
        ]
    )
    score = parse_chart(
        text.encode(),
        difficulty=3,
        mirror=mirror,
    )
    lifecycle = LxchuLifecycle(
        score,
        LxchuRenderSettings(
            speed_row=0,
            speed=0.8,
            difficulty=3,
            judge_timing_row=20,
            judge_config=_config(),
        ),
    )
    play_score = adapt_play_score(
        lifecycle.score,
        _config().data,
        difficulty=3,
        judge_timing_row=20,
        mirror=mirror,
    )
    return score, lifecycle, play_score


def _custom_runs(play_score, helper_objects, step_offset: int):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_chart import (  # noqa: E501
        PlayObject,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_worker import (  # noqa: E501
        WorkerJudge,
    )

    objects = []
    runs = []
    for index in range(len(play_score.records)):
        object_ = PlayObject(
            record=index,
            class_name=play_score.records[index].class_name,
            slot=8,
            spawn=index * step_offset,
            order=index,
        )
        objects.append(object_)
        runs.append(
            SimpleNamespace(
                object=object_,
                removal=index * step_offset + 90,
                judges=[
                    WorkerJudge(
                        step=index * step_offset + 10,
                        phase=0,
                        result=4,
                        judge_phase=0,
                        part=1,
                    )
                ],
            )
        )
    return objects, runs


@pytest.mark.parametrize("mirror", [False, True])
def test_ex_directional_effects_map_all_three_note_families_and_consumption(
    mirror,
):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_effects import (  # noqa: E501
        EFFECT_GROUP,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_worker_effects import (  # noqa: E501
        sweep_autoplay_effects,
    )

    directions = [
        "up",
        "down",
        "center",
        "rcircle",
        "lcircle",
        "rside",
        "lside",
        "both",
    ]
    normal = [14, 15, 16, 17, 18, 19, 20, 21]
    mirrored = [14, 15, 16, 18, 17, 20, 19, 21]
    expected = mirrored if mirror else normal
    body = []
    for index, direction in enumerate(directions):
        base = index * 1152
        body.extend(
            [
                f"tap {base + 384} 2-5 ex {direction}",
                f"hold {base + 768}..{base + 864} 2-5 ex {direction}",
                f"slide {base + 960} 2-5 ex {direction} -> {base + 1056} 6-9",
            ]
        )
    _score, lifecycle, play_score = _chart(body, mirror)
    objects, runs = _custom_runs(play_score, None, 100)
    result = sweep_autoplay_effects(
        play_score,
        lifecycle,
        objects,
        runs,
        2500,
    )
    instances = result.instances
    global_indices = [
        index
        for index, group in enumerate(instances.group)
        if group == EFFECT_GROUP["chara_global"]
    ]
    assert [instances.resource[index] for index in global_indices] == [
        resource for resource in expected for _ in range(3)
    ]
    for resource in expected:
        assert resource in result.possible_resources
    for index in global_indices:
        assert instances.end[index] - instances.created[index] == 61
        assert instances.display_state[index] == 0
        assert instances.animation[index] == 100
        draws = sum(1 for owner in result.consumption.instance if owner == index)
        resource = instances.resource[index]
        assert draws == (1 if resource == 16 else 3 if resource in {17, 18} else 6)
    local_indices = [
        index
        for index, group in enumerate(instances.group)
        if group == EFFECT_GROUP["chara_local"]
    ]
    assert len(local_indices) == 24
    assert all(
        instances.resource[index] == 22 and instances.display_state[index] == 1
        for index in local_indices
    )
    assert play_score.records[0].lane == (10 if mirror else 2)

    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_effects import (  # noqa: E501
        _EmitItem,
        _EmitJudge,
        live_effect_requests,
    )

    live_global: list[int] = []
    emit = live_effect_requests(
        play_score,
        lambda effect: (
            live_global.append(effect.resource)
            if effect.group == EFFECT_GROUP["chara_global"]
            else None
        ),
    )
    for run in runs:
        judgment = run.judges[0]
        emit(
            _EmitItem(
                object=run.object,
                step=judgment.step,
                judge=_EmitJudge(
                    step=judgment.step,
                    phase=judgment.phase,
                    result=judgment.result,
                    judge_phase=judgment.judge_phase,
                    part=judgment.part,
                    element=judgment.element,
                ),
            ),
            True,
        )
    assert live_global == [resource for resource in expected for _ in range(3)]


@pytest.mark.parametrize(
    ("mirror", "present", "absent"),
    [(False, 19, 20), (True, 20, 19)],
)
def test_possible_resources_limit_to_active_mirror_side(
    mirror,
    present,
    absent,
):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_worker_effects import (  # noqa: E501
        sweep_autoplay_effects,
    )

    _score, lifecycle, play_score = _chart(
        ["tap 384 2-5 ex rside"],
        mirror,
    )
    objects, runs = _custom_runs(play_score, None, 100)
    result = sweep_autoplay_effects(
        play_score,
        lifecycle,
        objects,
        runs,
        200,
    )
    assert present in result.possible_resources
    assert absent not in result.possible_resources
