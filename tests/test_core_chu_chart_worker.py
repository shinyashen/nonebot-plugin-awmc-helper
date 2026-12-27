"""落雪 ``chunithm-note-worker.test.ts`` 的 worker 协议与 B timing 合同。"""

from __future__ import annotations

import asyncio

import pytest

_COMMIT = "c51d089593d211e877a6deaa283f2fc13ae2f739"
_NOTE_WORKER = "tests/chunithm-note-worker.test.ts"
_LOAD_CHART = "packages/chunithm-chart-engine/src/chart/worker/loadChart.test.ts"

_TAP_CHART = (
    "VERSION\t1.13.00\t1.13.00\n"
    "RESOLUTION\t384\n"
    "BPM_DEF\t120\t120\t120\t120\n"
    "MET_DEF\t4\t4\n"
    "CLK_DEF\t384\n"
    "BPM\t0\t0\t120\n"
    "TAP\t0\t192\t0\t4\n"
)
_TAP_HOLD_CHART = _TAP_CHART + "HLD\t1\t0\t4\t4\t192\n"


def _config_bytes():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.judge_timing_config import (  # noqa: E501
        compile_judge_timing_ini,
    )

    return compile_judge_timing_ini(b"")


class _WorkerDouble:
    def __init__(self):
        self.onmessage = None
        self.onerror = None
        self.onmessageerror = None
        self.terminated = False
        self.posted = []

    def post_message(self, request, transfer=None):
        from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_worker import (  # noqa: E501
            handle_chart_request,
        )

        self.posted.append(request)
        result = handle_chart_request(request)

        def deliver():
            if self.onmessage is not None:
                self.onmessage({"data": result.message})

        asyncio.get_running_loop().call_soon(deliver)

    def terminate(self):
        self.terminated = True


async def test_note_host_worker_returns_score_judgments_and_lifetimes():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        LoadChartOptions,
        load_chart,
    )

    worker = _WorkerDouble()
    chart = _TAP_CHART.encode()
    config = _config_bytes()
    loaded = await load_chart(
        chart,
        LoadChartOptions(
            difficulty=3,
            mirror=False,
            music_id=2999,
            config=config,
            include_score=True,
            speed_row=0,
            create_worker=lambda: worker,
        ),
    )
    assert loaded.timeline.count("judge") == 1
    assert len(loaded.score.records) == 1
    assert loaded.score.records[0].start_time_ms == 1000
    assert loaded.timeline.count("effect") > 0
    assert len(loaded.effects.instances.resource) == loaded.timeline.count("effect")
    assert loaded.effects.consumption.instance
    assert len(loaded.effects.moves.step) == len(loaded.effects.moves.instance)
    assert len(loaded.effects.instances.pos_x) == len(loaded.effects.instances.resource)
    assert loaded.motion.speedRow == 0
    assert loaded.lifetimes.records == (0,)
    assert loaded.lifetimes.removals[0] > loaded.lifetimes.spawns[0]
    assert worker.terminated
    assert len(chart) > 0
    assert len(config) == 0xB0C


async def test_pending_worker_cancellation_never_builds_layer():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        AbortController,
        LoadChartOptions,
        load_chart,
    )

    built = 0
    worker = _WorkerDouble()
    worker.post_message = lambda *_args: None
    controller = AbortController()
    pending = load_chart(
        b"",
        LoadChartOptions(
            difficulty=3,
            mirror=False,
            music_id=2999,
            config=b"",
            signal=controller.signal,
            create_worker=lambda: worker,
        ),
    )

    async def build_layer():
        nonlocal built
        await pending
        built += 1

    task = asyncio.create_task(build_layer())
    controller.abort()
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        AbortError,
    )

    with pytest.raises(AbortError) as error:
        await task
    assert error.value.name == "AbortError"
    assert worker.terminated
    assert built == 0


async def test_note_host_builds_layer_only_after_worker_score_arrives():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_note_host import (  # noqa: E501
        NoteHostOptions,
        create_note_host,
    )

    class Layer:
        disposed = 0

        def dispose(self):
            self.disposed += 1

    built = []
    worker = _WorkerDouble()
    host = await create_note_host(
        NoteHostOptions(
            chart={
                "bytes": _TAP_CHART.encode(),
                "config": _config_bytes(),
                "difficulty": 3,
                "mirror": False,
                "musicId": 2999,
            },
            speed_row=0,
            create_worker=lambda: worker,
            build_layer=lambda loaded: built.append(loaded) or Layer(),
        )
    )
    assert len(built) == 1
    assert built[0].timeline.count("judge") == 1
    assert built[0].motion.speedRow == 0
    assert worker.terminated
    host.dispose()
    host.dispose()
    assert host.layer.disposed == 1


def test_b_timing_retimes_judges_sounds_and_removals_but_not_chart_positions():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_worker import (  # noqa: E501
        create_chart_handler,
    )

    handle = create_chart_handler()
    request = {
        "id": 1,
        "bytes": _TAP_HOLD_CHART.encode(),
        "config": _config_bytes(),
        "difficulty": 3,
        "mirror": False,
        "musicId": 1,
        "includeScore": True,
        "includeMirror": True,
    }

    def compute(row: int, first: bool = False):
        payload = {**request, "judgeTimingRow": row}
        if not first:
            payload["bytes"] = None
        answer = handle(payload)
        message = answer.message
        assert message.ok, message.error
        return message

    zero = compute(20, True)
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        Timeline,
    )

    zero_timeline = Timeline.from_bytes(zero.timeline)
    for row, expected_substeps in ((0, -4), (40, 4)):
        next_message = compute(row)
        shift = (-2 if row == 0 else 2) / 60.0
        next_timeline = Timeline.from_bytes(next_message.timeline)
        zero_times = zero_timeline.column("judge", "time")
        next_times = next_timeline.column("judge", "time")
        assert len(next_times) == len(zero_times)
        for current, base in zip(next_times, zero_times, strict=True):
            assert current - base == pytest.approx(shift, abs=1e-6)
        assert [record.start_time_ms for record in next_message.score.records] == [
            record.start_time_ms for record in zero.score.records
        ]
        assert next_message.lifetimes.spawns == zero.lifetimes.spawns
        for current_run, base_run in zip(
            next_message.livePlayback.runs,
            zero.livePlayback.runs,
            strict=True,
        ):
            assert current_run.removal - base_run.removal == expected_substeps

        def cues(message, cue_id):
            timeline = Timeline.from_bytes(message.timeline)
            times = timeline.column("cue", "time")
            ids = timeline.column("cue", "cue")
            return tuple(
                time for time, value in zip(times, ids, strict=True) if value == cue_id
            )

        assert cues(next_message, 44) == cues(zero, 44)
        for cue_id in (60, 92, 71):
            current_cues = cues(next_message, cue_id)
            base_cues = cues(zero, cue_id)
            assert current_cues
            assert len(current_cues) == len(base_cues)
            for current, base in zip(current_cues, base_cues, strict=True):
                assert current - base == pytest.approx(shift, abs=1e-6)
    assert not handle({**request, "bytes": None, "judgeTimingRow": 41}).message.ok


def test_unbound_session_request_reports_protocol_error():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_worker import (  # noqa: E501
        create_chart_handler,
    )

    message = create_chart_handler()(
        {
            "id": 3,
            "difficulty": 4,
            "mirror": False,
            "musicId": 2999,
            "speedRow": 1,
        }
    ).message
    assert message.id == 3
    assert not message.ok


def test_chart_worker_carries_bind_unsupported_counts_to_timeline_meta(
    monkeypatch,
):
    from dataclasses import replace

    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        chart_worker,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        Timeline,
    )

    original = chart_worker.adapt_play_score

    def adapt(*args, **kwargs):
        return replace(
            original(*args, **kwargs),
            unsupported=({"type": 77, "count": 1},),
        )

    monkeypatch.setattr(chart_worker, "adapt_play_score", adapt)
    answer = chart_worker.handle_chart_request(
        {
            "id": 1,
            "bytes": _TAP_CHART.encode(),
            "config": _config_bytes(),
            "difficulty": 3,
            "mirror": False,
            "musicId": 2999,
            "includeScore": False,
        }
    )
    assert answer.message.ok, answer.message.error
    timeline = Timeline.from_bytes(answer.message.timeline)
    assert timeline.meta.unsupported == ({"type": 77, "count": 1},)


def test_chart_handler_runs_lifecycles_at_requested_speed_row():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_worker import (  # noqa: E501
        create_chart_handler,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        Timeline,
    )

    handle = create_chart_handler()
    first = handle(
        {
            "id": 1,
            "bytes": _TAP_CHART.encode(),
            "config": _config_bytes(),
            "difficulty": 3,
            "mirror": False,
            "musicId": 2999,
            "speedRow": 6,
            "includeScore": True,
        }
    ).message
    assert first.ok, first.error
    timeline = Timeline.from_bytes(first.timeline)
    assert timeline.meta.default_speed_row == 6
    assert first.motion.speedRow == 6

    second = handle(
        {
            "id": 2,
            "difficulty": 3,
            "mirror": False,
            "musicId": 2999,
            "speedRow": 12,
            "includeScore": True,
        }
    ).message
    assert second.ok, second.error
    assert second.timeline

    fresh = create_chart_handler()(
        {
            "id": 3,
            "bytes": _TAP_CHART.encode(),
            "config": _config_bytes(),
            "difficulty": 3,
            "mirror": False,
            "musicId": 2999,
            "speedRow": 12,
            "includeScore": True,
        }
    ).message
    assert fresh.ok, fresh.error
    assert second.timeline == fresh.timeline
    assert second.lifetimes == fresh.lifetimes
    assert second.effects.instances == fresh.effects.instances


def test_chart_handler_normalizes_parse_error_reply():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_worker import (  # noqa: E501
        handle_chart_request,
    )

    malformed = _TAP_CHART.replace("BPM\t0\t0\t120", "BPM\t0\t0\tbad")
    message = handle_chart_request(
        {
            "id": 9,
            "bytes": malformed.encode(),
            "config": _config_bytes(),
            "difficulty": 3,
            "mirror": False,
            "musicId": 2999,
        }
    ).message
    assert message.id == 9
    assert not message.ok
    assert message.error.name == "ChartParseError"
    assert message.error.message
    assert message.error.line is None
