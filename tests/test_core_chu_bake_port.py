"""落雪 ``chart/bake/bake.test.ts`` 的规范事件流语义移植。

来源：maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``，
``packages/chunithm-chart-engine/src/chart/bake/bake.test.ts``。

CP1 不生成上游二进制 timeline，而是把 bake 结果保存在 ``LxchuScore`` 事件列和
``LxchuLifecycle.judgments`` 中；这里按同一列语义验证。随机状态事件不落规范事件
流的断言缺少对应 API，保留为剩余缺口。
"""

from __future__ import annotations

import struct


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
            "&title=Bake",
            "&artist=Test",
            "&lv_3=1",
            "&chart_3=",
            *body,
            "",
        )
    )
    return parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER))


def _lifecycle(score, settings=None):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
    )

    return LxchuLifecycle(score, settings)


def _early_air_lifecycle():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        JudgeTimingConfig,
        LxchuRenderSettings,
    )

    data = bytearray(0xB0C)
    struct.pack_into("<f", data, 0xB04, -0.5)
    struct.pack_into("<f", data, 0x870, -5.0)
    # TAP 的 plain AIR 使用 air row 2；中心与 early 都设为 -5 frames。
    row = 0x898 + 60 * 2
    struct.pack_into("<f", data, row, -5.0)
    struct.pack_into("<f", data, row + 0x14, -5.0)
    config = JudgeTimingConfig.from_bytes(bytes(data))
    score = _score(
        "bpm 0 120",
        "tap 384 0-3",
        "  air up",
    )
    return _lifecycle(
        score,
        LxchuRenderSettings(
            judge_config=config,
            judge_lead_ms=config.autoplay_threshold_ms,
        ),
    )


def test_bake_preserves_independently_attributed_results_when_air_commits_first():
    """迁移 ``preserves independently attributed results even when AIR commits first``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bake/bake.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_lifecycle import (  # noqa: E501
        LxchuJudgePart,
        LxchuJudgeComponent,
    )

    lifecycle = _early_air_lifecycle()
    assert lifecycle.judgments[0].component is LxchuJudgeComponent.AIR
    assert lifecycle.judgments[0].part is LxchuJudgePart.SECONDARY
    assert lifecycle.judgments[1].component is LxchuJudgeComponent.NOTE
    assert lifecycle.judgments[1].part is LxchuJudgePart.PRIMARY
    assert lifecycle.judgments[0].step < lifecycle.judgments[1].step


def test_bake_uses_primary_result_for_note_head_when_air_commits_earlier():
    """迁移 ``uses the primary result for the note head``。

    对应上游全名：``uses the primary result for the note head when its
    attachment commits earlier``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bake/bake.test.ts``。
    """
    lifecycle = _early_air_lifecycle()
    air_step = lifecycle.judgments[0].step
    primary_step = lifecycle.judgments[1].step
    between = (air_step + primary_step) // 2
    visible = lifecycle.snapshot(between).notes
    assert any(note.head_visible for note in visible)


def test_bake_writes_source_events_sorted_by_time():
    """迁移 ``writes source events into their timeline segments sorted by time``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bake/bake.test.ts``。
    """
    lifecycle = _lifecycle(
        _score(
            "bpm 0 120",
            "hold 0..384 0-3",
            "slide 384 4-7 -> 768 8-11",
            "tap 768 12-15",
            "  air up",
        )
    )
    assert [item.step for item in lifecycle.judgments] == sorted(
        item.step for item in lifecycle.judgments
    )
    for events in (
        lifecycle.score.air_model_events,
        lifecycle.score.air_band_events,
        lifecycle.score.band_events,
        lifecycle.score.slide_events,
    ):
        times = [item.time_seconds for item in events]
        assert times == sorted(times)


def test_bake_keeps_equal_time_events_in_source_order():
    """迁移 ``keeps events at equal times in source order``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bake/bake.test.ts``。
    """
    lifecycle = _lifecycle(
        _score(
            "bpm 0 120",
            "tap 384 0-3",
            "tap 384 4-7",
        )
    )
    same_step = {
        item.step: [
            judgment.note_index
            for judgment in lifecycle.judgments
            if judgment.step == item.step
        ]
        for item in lifecycle.judgments
    }
    first_step = lifecycle.judgments[0].step
    assert same_step[first_step] == [0, 1]


def test_bake_stores_band_events_in_time_order():
    """迁移 ``stores band state changes in time order``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bake/bake.test.ts``。
    """
    lifecycle = _lifecycle(
        _score(
            "bpm 0 120",
            "hold 0..384 0-3",
            "hold 768..1152 4-7",
        )
    )
    events = lifecycle.score.band_events
    assert events
    assert [(item.note, item.state) for item in events] == [
        (0, 1),
        (0, 3),
        (1, 1),
        (1, 3),
    ]


def test_bake_reads_note_types_and_keeps_bound_records():
    """迁移 ``reads note types from the bound records`` 的领域模型等价断言。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bake/bake.test.ts``。
    """
    lifecycle = _lifecycle(
        _score(
            "bpm 0 120",
            "tap 384 0-3",
            "flick 768 4-5",
            "hold 768..1152 8-11",
        )
    )
    assert [note.kind.value for note in lifecycle.score.notes] == [
        "tap",
        "flick",
        "hold",
    ]
    primary_notes = {
        item.note_index
        for item in lifecycle.judgments
        if item.component.value == "note" and item.phase == 0
    }
    assert primary_notes == {0, 1, 2}


def test_bake_empty_source_has_no_events():
    """迁移 ``reports zero duration when the source has no events`` 的事件空集部分。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bake/bake.test.ts``。
    """
    lifecycle = _lifecycle(_score("bpm 0 120"))
    assert lifecycle.timed == ()
    assert lifecycle.judgments == ()
    assert lifecycle.score.air_model_events == ()
    assert lifecycle.score.air_band_events == ()
    assert lifecycle.score.band_events == ()
    assert lifecycle.score.slide_events == ()


def test_bake_records_speed_row_metadata():
    """迁移 ``records the speed row the appear column is valid for``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bake/bake.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuRenderSettings,
    )

    lifecycle = _lifecycle(
        _score("bpm 0 120"),
        LxchuRenderSettings(speed_row=4),
    )
    assert lifecycle.settings.speed_row == 4


def test_bake_only_discarded_events_produce_no_effect_schedule():
    """迁移 ``reports zero duration when the source only has discarded events``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bake/bake.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_scene import (  # noqa: E501
        build_effect_scene_plan,
    )

    lifecycle = _lifecycle(_score("bpm 0 120"))
    plan = build_effect_scene_plan(lifecycle.score, lifecycle)
    assert plan.requests.requests == ()
    assert plan.schedule.specs == ()


def test_bake_keeps_slide_bands_air_bands_and_airmodels_separate():
    """迁移三条 segment isolation 用例：slide / airband / airmodel 互不混杂。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/bake/bake.test.ts``。
    """
    lifecycle = _lifecycle(
        _score(
            "bpm 0 120",
            "hold 0..384 0-3",
            "  airhold -> 576",
            "slide 384 4-7 -> 768 8-11",
            "tap 384 12-15",
            "  air up",
            "crush 768 0-3 h5 every 48 -> 960 0-3 h5",
        )
    )
    assert {item.note for item in lifecycle.score.band_events} == {0}
    assert {item.note for item in lifecycle.score.slide_events} == {1}
    assert {item.note for item in lifecycle.score.air_band_events} == {0, 3}
    airmodels = lifecycle.score.air_model_events
    assert {item.note for item in airmodels} >= {0, 2, 3}
