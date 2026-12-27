"""Notes worker/domain 输入到上游 shaped records/timeline 的适配合同。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

_C2S = (
    "TUTORIAL\t1",
    "PROGJUDGE_BPM\t1200.000",
    "PROGJUDGE_AER\t0.75",
    "BPM\t0\t0\t120.000",
    "MET\t0\t0\t4\t4",
    "SFL\t1\t0\t2\t1.5",
    "SLP\t2\t0\t96\t0.5\t1",
    "DCM\t3\t0\t48\t2.0",
    "CLK\t3\t0",
    "TAP\t1\t0\t0\t4",
    "AIR\t1\t0\t0\t4\tTAP\tDEF",
    "SLD\t1\t0\t4\t4\t384\t8\t4\tSLD",
    "TAP\t1\t192\t12\t4",
    "ADR\t1\t192\t12\t4\tCHR\tDEF",
    "AUL\t2\t0\t8\t4\tSLD\tPNK",
    "TAP\t3\t0\t0\t4",
    "AHD\t3\t0\t0\t4\tTAP\t96\tGRN",
    "AHX\t3\t96\t0\t4\tAHD\t96",
    "AHD\t3\t192\t0\t4\tAHX\t96",
    "HLD\t4\t0\t0\t4\t192",
    "ASD\t4\t192\t0\t4\tHLD\t5.0\t192\t4\t4\t10.5\tDEF",
    "ASC\t5\t0\t4\t4\tASD\t10.5\t96\t-2\t4\t0.0\tDEF",
)
_LXCHU = b"""&format=lxchu/1
&id=1

&chart_3=
bpm 0 120
tap 0 0-3
  air up default
hold 384..768 4-7
slide 768 0-3 -> 1152 8-11
"""


class _BandBuffer:
    def reset(self):
        pass

    def commit(self, vertices):
        return 0

    def offset(self):
        return 0


class _Renderer:
    def __init__(self):
        self._bands = _BandBuffer()

    def prepare(self, frame, order):
        from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (  # noqa: E501
            DrawStats,
            PreparedNoteFrame,
        )

        return PreparedNoteFrame(entries=(), stats=DrawStats())

    def frame(self, frame):
        from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (  # noqa: E501
            DrawStats,
        )

        return DrawStats(instances=len(frame.instances))

    def bands(self):
        return self._bands

    def set_view_projection(self, matrix):
        self.matrix = np.asarray(matrix, dtype="f4")

    def dispose(self):
        self.disposed = True


def _pack():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )

    entries = {}
    for model in range(408):
        name = f"note/model/{model}"
        entries[name] = PackEntry(
            name,
            "table",
            0,
            0,
            {
                "meshes": [f"mesh/{model}"],
                "units": 16,
                "pass": 2,
                "layer": 20,
                "widthBase": 1,
                "initialKey": 0x8580,
                "widthStepI32": 0,
            },
        )
        for variant in range(3):
            variant_name = f"note/model/{model}~{variant}"
            entries[variant_name] = PackEntry(
                variant_name,
                "table",
                0,
                0,
                entries[name].meta,
            )
    profiles = ["note/band/hold", "note/band/slide/2/13"]
    profiles.extend(
        f"note/band/slide/{primitive}/{resource}"
        for primitive in (2, 3, 4)
        for resource in range(14)
    )
    for profile in profiles:
        entries[profile] = PackEntry(
            profile,
            "table",
            0,
            0,
            {
                "layer": 20,
                "initialKey": 0x8580,
                "pass": 2,
                "texture": "tex/band",
                "program": "program/band",
                "sortPosition": [0, 0, 0],
                "sortDistanceOffset": 0,
            },
        )
    return Pack(1, "chunithm", entries, b"")


def _layer(adapted):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        NoteLayerInput,
        create_note_layer,
    )

    speed_row = int(adapted.timeline.meta.default_speed_row)
    return create_note_layer(
        NoteLayerInput(
            pack=_pack(),
            score=adapted.score,
            timeline=adapted.timeline,
            motion=adapted.motion,
            lifetimes=adapted.lifetimes,
            live_playback_data=adapted.live_playback,
            speed_row=speed_row,
            view_projection=np.eye(4, dtype="f4").reshape(-1),
            renderer=_Renderer(),
        )
    )


def test_c2s_score_adapter_preserves_raw_rows_and_bake_columns():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_chart,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_lifecycle import (  # noqa: E501
        LxchuLifecycle,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_score_adapter import (  # noqa: E501
        adapt_note_chart,
    )

    source = parse_chart(("\n".join(_C2S) + "\n").encode(), difficulty=3)
    lifecycle = LxchuLifecycle(source)
    adapted = adapt_note_chart(source, lifecycle)

    assert len(adapted.score.records) == len(source.c2s.raw_notes)
    for record, raw in zip(
        adapted.score.records,
        source.c2s.raw_notes,
        strict=True,
    ):
        assert bytes(record.raw) == bytes(raw.record.view)
    speed = source.timeline.speeds[0]
    assert adapted.score.timeline[speed.layer] == (
        (
            source.timeline.ms_at_tick(speed.start_tick),
            source.timeline.ms_at_tick(speed.end_tick),
            speed.value,
        ),
    )
    assert adapted.score.scroll.rows[0].value == 2.0
    assert adapted.score.bar_times
    assert adapted.score.slide_joints
    assert adapted.score.air_slides
    assert adapted.score.air_holds
    assert adapted.timeline.count("judge") == len(lifecycle.judgments)
    assert adapted.timeline.count("airmodel") > 0
    assert adapted.timeline.count("band") > 0
    assert adapted.live_playback is not None
    assert adapted.live_playback.timeline.count("judge") == len(lifecycle.judgments)
    assert adapted.lifetimes.records
    layer = _layer(adapted)
    try:
        assert layer.steps > 0
    finally:
        layer.dispose()


def test_lxchu_score_adapter_synthesizes_same_record_layout():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_chart,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_lifecycle import (  # noqa: E501
        LxchuLifecycle,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_score_adapter import (  # noqa: E501
        adapt_note_chart,
    )

    source = parse_chart(_LXCHU, difficulty=3)
    assert source.c2s is None
    lifecycle = LxchuLifecycle(source)
    adapted = adapt_note_chart(source, lifecycle)

    assert [record.primary_type for record in adapted.score.records] == [0, 1, 2]
    assert [record.secondary_type for record in adapted.score.records] == [3, 0, 0]
    assert adapted.score.records[0].head_key >= 0
    assert adapted.score.records[1].tail_key >= 0
    assert adapted.score.records[2].head_key >= 0
    assert adapted.score.slide_joints[2]
    assert adapted.score.scroll.rows == ()
    assert adapted.timeline.count("judge") == len(lifecycle.judgments)
    layer = _layer(adapted)
    try:
        assert layer.steps > 0
    finally:
        layer.dispose()


def test_loaded_worker_chart_adapter_converts_motion_and_live_runs():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        ChartRequest,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_worker import (  # noqa: E501
        handle_chart_request,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_score_adapter import (  # noqa: E501
        adapt_loaded_note_chart,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.judge_timing_config import (  # noqa: E501
        compile_judge_timing_ini,
    )

    chart = (
        b"VERSION\t1.13.00\t1.13.00\n"
        b"RESOLUTION\t384\n"
        b"BPM_DEF\t120\t120\t120\t120\n"
        b"MET_DEF\t4\t4\n"
        b"CLK_DEF\t384\n"
        b"BPM\t0\t0\t120\n"
        b"TAP\t0\t192\t0\t4\n"
    )
    answer = handle_chart_request(
        ChartRequest(
            id=1,
            difficulty=3,
            mirror=False,
            musicId=2999,
            includeScore=True,
            bytes=chart,
            config=compile_judge_timing_ini(b""),
            speedRow=0,
        )
    )
    assert answer.message.ok
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        Timeline,
    )

    assert Timeline.from_bytes(answer.message.timeline).count("judge") == 1
    assert Timeline.from_bytes(answer.message.livePlayback.timeline).count("judge") == 1
    adapted = adapt_loaded_note_chart(answer.message, speed_row=0)
    assert adapted.score.records[0].primary_type == 0
    assert adapted.timeline.count("judge") == 1
    assert adapted.motion is not None
    assert adapted.live_playback is not None
    assert adapted.live_playback.timeline.count("judge") == 1
    assert adapted.lifetimes.records == (0,)
    layer = _layer(adapted)
    try:
        assert layer.frame(100).instances >= 1
    finally:
        layer.dispose()


def test_adapted_motion_tracks_accept_old_motion_track_set_shape():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_score_adapter import (  # noqa: E501
        adapt_motion_tracks,
    )

    legacy = SimpleNamespace(
        speedRow=3,
        _tracks={
            (1, 0xFFFA, 161): (10, (1.0, 2.0)),
            (0, 0xFFF9, 133): (20, (3.0,)),
        },
    )
    shaped = adapt_motion_tracks(legacy)
    assert shaped.speed_row == 3
    assert shaped.records == (0, 1)
    assert shaped.parts == (0xFFF9, 0xFFFA)
    assert shaped.models == (133, 161)
    assert shaped.firsts == (20, 10)
    assert shaped.offsets == (0, 1, 3)
    assert shaped.frames == (3.0, 1.0, 2.0)
    assert shaped.speedRow == 3
