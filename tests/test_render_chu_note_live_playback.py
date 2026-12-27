"""落雪 ``notes/livePlayback.ts`` 的实时候选、速度切换与动画时钟契约。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest


class _States:
    def shown_at(self, record, part, step):
        return record == 0 and step >= 100

    def has(self, record, part=None):
        return record == 0

    def mode_at(self, record, step):
        return 3


def _live():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        ScrollTable,
        NoteSpaceState,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_timing import (  # noqa: E501
        NoteTimelineScore,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.live_playback import (  # noqa: E501
        create_live_playback,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.lifecycle_model import (  # noqa: E501
        ObjectRun,
        NoteObject,
        JudgeEmission,
        ModelEmission,
    )

    record = SimpleNamespace(
        time_ms=1025.0,
        primary_type=0,
        secondary_type=3,
        primary_end_time_ms=0.0,
        secondary_end_time_ms=0.0,
        lane=0,
        width_index=0,
        timeline_key=0,
        head_key=0,
        tail_key=0,
        air_direction=0,
        air_colour=0,
        tail_time_ms=0.0,
    )
    score = NoteTimelineScore(
        records=(record,),
        timeline={},
        scroll=ScrollTable(),
    )
    run = ObjectRun(
        object=NoteObject(
            record=0,
            class_name="AirNote",
            slot=9,
            spawn=100,
            order=0,
        ),
        removal=200,
        judges=[JudgeEmission(122, 0, 4, 0, 2)],
        models=[ModelEmission(100, 0, 0xFFFA, 1)],
    )
    state = NoteSpaceState(0.0, 0.8, 0.0, 1.5)
    live = create_live_playback(
        score,
        (run,),
        state,
        _States(),
        0,
    )
    return live, score, state, run


def test_live_playback_updates_candidates_speed_and_animation_frames():
    live, _score, state, _run = _live()
    assert live.update(100, 0, 1.0) == 1
    assert tuple(live.records) == (0,)
    assert live.has(0, 0xFFFA)
    first = live.at(0, 0xFFFA, 161, 100)
    assert first >= 0
    assert live.update(101, 0, 1.0) == 1
    second = live.at(0, 0xFFFA, 161, 101)
    assert second != first
    assert live.update(102, 1, 1.2) == 1
    assert state.speed == pytest.approx(1.2)
    with pytest.raises(ValueError, match="binding"):
        live.at(0, 0xFFFA, 162, 102)


def test_live_playback_backward_seek_resets_candidates_and_clocks():
    live, _score, _state, _run = _live()
    live.update(120, 0, 1.0)
    assert live.has(0, 0xFFFA)
    count = live.update(90, 0, 1.0)
    assert count == 0
    assert tuple(live.records[:count]) == ()
    with pytest.raises(ValueError, match="inactive"):
        live.at(0, 0xFFFA, 161, 90)


def test_note_layer_live_speed_and_advance_control():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        DrawStats,
        NoteLayerInput,
        create_note_layer,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.live_playback import (  # noqa: E501
        LivePlaybackData,
    )

    _live_playback, score, _state, run = _live()
    entries = {}
    for model_id in range(200):
        name = f"note/model/{model_id}"
        entries[name] = PackEntry(
            name,
            "table",
            0,
            0,
            {
                "meshes": [f"mesh/{model_id}"],
                "units": 16,
                "pass": 2,
                "layer": 20,
                "widthBase": 1,
                "initialKey": 0x8580,
                "widthStepI32": 0,
            },
        )
    timeline = SimpleNamespace(
        meta=SimpleNamespace(default_speed_row=0),
        column=lambda _kind, _name: (),
        count=lambda _kind: 0,
    )
    renderer = SimpleNamespace(
        frame=lambda _frame: DrawStats(),
        prepare=lambda _frame, _order: SimpleNamespace(
            entries=(),
            stats=DrawStats(),
        ),
        bands=lambda: None,
        set_view_projection=lambda _matrix: None,
        dispose=lambda: None,
    )
    layer = create_note_layer(
        NoteLayerInput(
            pack=Pack(1, "chunithm", entries, b""),
            score=score,
            timeline=timeline,
            speed_row=0,
            view_projection=__import__("numpy").zeros(16, dtype="f4"),
            renderer=renderer,
            live_playback_data=LivePlaybackData(
                timeline=timeline,
                runs=(run,),
            ),
        )
    )
    try:
        layer.frame(100)
        layer.set_speed(1, 1.2)
        layer.advance(101)
        layer.frame(101)
        with pytest.raises(RuntimeError, match="Live speed data"):
            create_note_layer(
                NoteLayerInput(
                    pack=Pack(1, "chunithm", entries, b""),
                    score=score,
                    timeline=timeline,
                    speed_row=0,
                    view_projection=__import__("numpy").zeros(
                        16,
                        dtype="f4",
                    ),
                    renderer=renderer,
                )
            ).set_speed(1)
    finally:
        layer.dispose()
