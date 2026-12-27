"""落雪 ``chart/worker/loadChart.test.ts`` 的异步宿主协议移植。"""

from __future__ import annotations

import asyncio

import pytest

_COMMIT = "c51d089593d211e877a6deaa283f2fc13ae2f739"
_SOURCE = "packages/chunithm-chart-engine/src/chart/worker/loadChart.test.ts"


def _render():
    return {
        "score": object(),
        "motion": object(),
        "lifetimes": object(),
        "effects": object(),
        "livePlayback": object(),
    }


def _ok_reply(request):
    return {
        "id": request.id,
        "ok": True,
        "timeline": _timeline_bytes(),
    }


def _timeline_bytes():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        TimelineMeta,
        TimelineWriter,
    )

    return TimelineWriter().finish(
        TimelineMeta(
            duration_seconds=1,
            note_count=0,
            unsupported=(),
            default_speed_row=0,
            appear_is_placeholder=True,
        )
    )


def _ok_score_reply(request):
    return {
        "id": request.id,
        "ok": True,
        "timeline": _timeline_bytes(),
        **_render(),
    }


class FakeWorker:
    def __init__(self, reply=_ok_reply, delay=0.0):
        self.reply = reply
        self.delay = delay
        self.onmessage = None
        self.onerror = None
        self.onmessageerror = None
        self.terminated = False
        self.posted = []
        self.transfers = []

    def post_message(self, request, transfer=None):
        self.posted.append(request)
        self.transfers.append(tuple(transfer or ()))

        def deliver():
            if self.onmessage is not None:
                self.onmessage({"data": self.reply(request)})

        if self.delay:
            asyncio.get_running_loop().call_later(self.delay, deliver)
        else:
            deliver()

    def terminate(self):
        self.terminated = True


class ControlledWorker:
    def __init__(self):
        self.onmessage = None
        self.onerror = None
        self.onmessageerror = None
        self.terminated = False
        self.posted = []

    def post_message(self, request, transfer=None):
        self.posted.append(request)

    def reply(self, index):
        assert self.onmessage is not None
        self.onmessage({"data": _ok_score_reply(self.posted[index])})

    def terminate(self):
        self.terminated = True


def _options(worker=None, **overrides):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        LoadChartOptions,
    )

    values = {
        "difficulty": 3,
        "mirror": False,
        "music_id": 2999,
        "config": b"\x00" * 0xB0C,
    }
    if worker is not None:
        values["create_worker"] = lambda: worker
    values.update(overrides)
    return LoadChartOptions(**values)


async def test_load_chart_resolves_timeline_and_terminates_worker():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        load_chart,
    )

    worker = FakeWorker()
    result = await load_chart(b"\x01\x02\x03\x04", _options(worker))
    assert result.duration == 1
    assert worker.terminated


async def test_load_chart_surfaces_parse_error_identity_and_line():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        load_chart,
    )

    worker = FakeWorker(
        lambda request: {
            "id": request.id,
            "ok": False,
            "error": {
                "name": "ChartParseError",
                "message": "bad",
                "line": 12,
            },
        }
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        WorkerLoadError,
    )

    with pytest.raises(WorkerLoadError) as caught:
        await load_chart(b"\x01", _options(worker))
    assert caught.value.name == "ChartParseError"
    assert str(caught.value) == "bad"
    assert caught.value.line == 12


async def test_load_chart_ignores_wrong_id_until_abort():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        AbortController,
        load_chart,
    )

    worker = FakeWorker(
        lambda request: {
            **_ok_reply(request),
            "id": request.id + 1000,
        }
    )
    controller = AbortController()
    pending = asyncio.create_task(
        load_chart(b"\x01", _options(worker, signal=controller.signal))
    )
    await asyncio.sleep(0.01)
    controller.abort()
    with pytest.raises(Exception, match="abort"):
        await pending
    assert worker.terminated


async def test_load_chart_abort_terminates_and_ignores_late_reply():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        AbortController,
        load_chart,
    )

    worker = FakeWorker(delay=0.05)
    controller = AbortController()
    pending = asyncio.create_task(
        load_chart(b"\x01", _options(worker, signal=controller.signal))
    )
    await asyncio.sleep(0)
    controller.abort()
    with pytest.raises(Exception, match="abort"):
        await pending
    assert worker.terminated
    await asyncio.sleep(0.08)


async def test_load_chart_rejects_already_aborted_without_posting():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        AbortController,
        load_chart,
    )

    worker = FakeWorker()
    controller = AbortController()
    controller.abort()
    with pytest.raises(Exception, match="abort"):
        await load_chart(b"\x01", _options(worker, signal=controller.signal))
    assert worker.terminated
    assert worker.posted == []


async def test_load_chart_timeout_terminates_worker():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        DEFAULT_TIMEOUT_MS,
        load_chart,
    )

    assert DEFAULT_TIMEOUT_MS == 30_000
    worker = FakeWorker(delay=1.0)
    with pytest.raises(Exception, match=r"0\.05s"):
        await load_chart(b"\x01", _options(worker, timeout_ms=50))
    assert worker.terminated


async def test_load_chart_uses_explicit_deadline_beyond_default(monkeypatch):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        load_chart,
    )

    delays: list[float] = []
    loop = asyncio.get_running_loop()
    original = loop.call_later

    def call_later(delay, *args, **kwargs):
        delays.append(float(delay))
        return original(delay, *args, **kwargs)

    monkeypatch.setattr(loop, "call_later", call_later)
    await load_chart(
        b"\x01",
        _options(FakeWorker(), timeout_ms=60_000),
    )
    assert 60.0 in delays


async def test_load_chart_builds_request_fields_and_copies_buffers():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        load_chart,
    )

    worker = FakeWorker()
    chart = bytearray(b"\x01\x02\x03\x04")
    config = bytearray(b"\x07" * 0xB0C)
    await load_chart(
        chart,
        _options(
            worker,
            config=config,
            speed_row=5,
            include_mirror=True,
            judge_timing_row=20,
        ),
    )
    assert len(worker.posted) == 1
    request = worker.posted[0]
    assert request.musicId == 2999
    assert request.difficulty == 3
    assert request.speedRow == 5
    assert request.includeMirror is True
    assert request.judgeTimingRow == 20
    assert bytes(request.bytes) == bytes(chart)
    assert bytes(request.config) == bytes(config)
    assert len(worker.transfers[0]) == 2
    assert chart == bytearray(b"\x01\x02\x03\x04")
    assert config == bytearray(b"\x07" * 0xB0C)


async def test_load_chart_handles_worker_error_and_message_error():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        load_chart,
    )

    worker = FakeWorker(delay=1.0)
    pending = asyncio.create_task(load_chart(b"\x01", _options(worker)))
    await asyncio.sleep(0)
    failure = ValueError("worker exploded")
    worker.onerror({"message": str(failure), "error": failure})
    with pytest.raises(ValueError, match="worker exploded"):
        await pending
    assert worker.terminated

    worker = FakeWorker(delay=1.0)
    pending = asyncio.create_task(load_chart(b"\x01", _options(worker)))
    await asyncio.sleep(0)
    worker.onerror({})
    with pytest.raises(Exception, match="without reporting a reason"):
        await pending

    worker = FakeWorker(delay=1.0)
    pending = asyncio.create_task(load_chart(b"\x01", _options(worker)))
    await asyncio.sleep(0)
    worker.onmessageerror({})
    with pytest.raises(Exception, match="deserialized"):
        await pending


async def test_load_chart_rejects_render_score_when_missing():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        load_chart,
    )

    worker = FakeWorker()
    with pytest.raises(Exception, match="render score"):
        await load_chart(
            b"\x01",
            _options(worker, include_score=True),
        )
    assert worker.terminated

    loaded = await load_chart(
        b"\x01",
        _options(FakeWorker(_ok_score_reply), include_score=True),
    )
    assert loaded.timeline.duration == 1
    assert loaded.livePlayback is not None


@pytest.mark.parametrize(
    "timeout_ms",
    [0, -1, 1.5, float("nan"), float("inf"), 0x80000000],
)
async def test_load_chart_rejects_invalid_timeout_before_worker_creation(
    timeout_ms,
):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        load_chart,
    )

    created = 0

    def factory():
        nonlocal created
        created += 1
        return FakeWorker()

    with pytest.raises(Exception, match="timeout"):
        await load_chart(
            b"\x01",
            _options(create_worker=factory, timeout_ms=timeout_ms),
        )
    assert created == 0


async def test_load_chart_rejects_invalid_speed_before_worker_creation():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        load_chart,
    )

    created = 0

    def factory():
        nonlocal created
        created += 1
        return FakeWorker()

    for speed_row in (-1, 1.5, float("nan")):
        with pytest.raises(Exception, match="speed row"):
            await load_chart(
                b"\x01",
                _options(
                    create_worker=factory,
                    speed_row=speed_row,
                ),
            )
    assert created == 0


async def test_load_chart_terminates_when_posting_fails():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        load_chart,
    )

    worker = FakeWorker()

    def fail(_request, _transfer=None):
        raise RuntimeError("Cannot clone chart")

    worker.post_message = fail
    with pytest.raises(RuntimeError, match="Cannot clone chart"):
        await load_chart(b"\x01", _options(worker))
    assert worker.terminated


def _session_options(workers, reply=_ok_score_reply, timeout_ms=30_000):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        LoadChartOptions,
    )

    def factory():
        worker = FakeWorker(reply)
        workers.append(worker)
        return worker

    return LoadChartOptions(
        difficulty=3,
        mirror=False,
        music_id=2999,
        config=b"\x00" * 0xB0C,
        timeout_ms=timeout_ms,
        create_worker=factory,
    )


async def test_session_reuses_one_worker_and_sends_chart_once():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        open_chart_session,
    )

    workers = []
    session = open_chart_session(
        b"\x01\x02\x03\x04",
        _session_options(workers),
    )
    await session.compute(0)
    await session.compute(3)
    assert len(workers) == 1
    assert len(workers[0].posted) == 2
    assert workers[0].posted[0].speedRow == 0
    assert workers[0].posted[0].includeScore is True
    assert len(workers[0].posted[0].bytes) == 4
    assert workers[0].posted[1].speedRow == 3
    assert workers[0].posted[1].bytes is None
    assert not workers[0].terminated
    session.dispose()
    assert workers[0].terminated


async def test_session_aborted_queued_row_not_sent_and_active_keeps_worker():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        AbortController,
        open_chart_session,
    )

    worker = ControlledWorker()
    session = open_chart_session(
        b"\x01\x02\x03\x04",
        _session_factory(worker),
    )
    first_abort = AbortController()
    first = session.compute(1, first_abort.signal)
    queued_abort = AbortController()
    queued = session.compute(2, queued_abort.signal)
    assert [request.speedRow for request in worker.posted] == [1]
    first_abort.abort()
    queued_abort.abort()
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        AbortError,
    )

    with pytest.raises(AbortError) as first_error:
        await first
    with pytest.raises(AbortError) as queued_error:
        await queued
    assert first_error.value.name == "AbortError"
    assert queued_error.value.name == "AbortError"
    latest = session.compute(3)
    assert [request.speedRow for request in worker.posted] == [1]
    worker.reply(0)
    assert [request.speedRow for request in worker.posted] == [1, 3]
    assert worker.posted[1].bytes is None
    worker.reply(1)
    await latest
    assert not worker.terminated
    session.dispose()


def _session_factory(worker):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        LoadChartOptions,
    )

    return LoadChartOptions(
        difficulty=3,
        mirror=False,
        music_id=2999,
        config=b"\x00" * 0xB0C,
        create_worker=lambda: worker,
    )


async def test_session_stalled_abandoned_deadline_restarts_worker():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        AbortController,
        open_chart_session,
    )

    workers = []

    def factory():
        worker = ControlledWorker()
        workers.append(worker)
        return worker

    options = _session_factory(None)
    options = type(options)(
        difficulty=3,
        mirror=False,
        music_id=2999,
        config=b"\x00" * 0xB0C,
        timeout_ms=100,
        create_worker=factory,
    )
    session = open_chart_session(b"\x01\x02\x03\x04", options)
    controller = AbortController()
    first = session.compute(1, controller.signal)
    controller.abort()
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        AbortError,
    )

    with pytest.raises(AbortError) as error:
        await first
    assert error.value.name == "AbortError"
    await asyncio.sleep(0.05)
    queued = session.compute(2)
    with pytest.raises(Exception, match=r"0\.1s"):
        await queued
    assert workers[0].terminated
    assert [request.speedRow for request in workers[0].posted] == [1]
    nxt = session.compute(3)
    assert len(workers) == 2
    assert len(workers[1].posted[0].bytes) == 4
    workers[1].reply(0)
    await nxt
    session.dispose()


async def test_session_worker_failure_restarts_with_chart_bytes():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        open_chart_session,
    )

    workers = []

    def factory():
        worker = ControlledWorker()
        workers.append(worker)
        return worker

    options = _session_factory(None)
    options = type(options)(
        difficulty=3,
        mirror=False,
        music_id=2999,
        config=b"\x00" * 0xB0C,
        create_worker=factory,
    )
    session = open_chart_session(b"\x01\x02\x03\x04", options)
    pending = session.compute(0)
    workers[0].onerror(
        {"message": "worker exploded", "error": RuntimeError("worker exploded")}
    )
    with pytest.raises(RuntimeError, match="worker exploded"):
        await pending
    assert workers[0].terminated
    nxt = session.compute(1)
    assert len(workers) == 2
    assert len(workers[1].posted[0].bytes) == 4
    workers[1].reply(0)
    await nxt
    session.dispose()


async def test_session_dispose_rejects_pending_and_refuses_future_compute():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        open_chart_session,
    )

    worker = ControlledWorker()
    session = open_chart_session(
        b"\x01",
        _session_factory(worker),
    )
    pending = session.compute(0)
    session.dispose()
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        AbortError,
    )

    with pytest.raises(AbortError) as error:
        await pending
    assert error.value.name == "AbortError"
    assert worker.terminated
    with pytest.raises(Exception, match="disposed"):
        await session.compute(1)


async def test_session_serves_concurrent_computations_in_order():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        open_chart_session,
    )

    worker = ControlledWorker()
    chart = bytearray(b"\x01\x02\x03\x04")
    session = open_chart_session(chart, _session_factory(worker))
    first = session.compute(1)
    second = session.compute(2)
    assert [request.speedRow for request in worker.posted] == [1]
    worker.reply(0)
    assert [request.speedRow for request in worker.posted] == [1, 2]
    worker.reply(1)
    loaded = await asyncio.gather(first, second)
    assert len(loaded) == 2
    assert bytes(chart) == b"\x01\x02\x03\x04"
    session.dispose()


async def test_session_active_row_failure_keeps_queued_computation():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        WorkerLoadError,
        open_chart_session,
    )

    worker = ControlledWorker()
    session = open_chart_session(b"\x01\x02\x03\x04", _session_factory(worker))
    failed = session.compute(1)
    queued = session.compute(2)
    worker.onmessage(
        {
            "data": {
                "id": worker.posted[0].id,
                "ok": False,
                "error": {
                    "name": "RangeError",
                    "message": "invalid row",
                    "line": None,
                },
            }
        }
    )
    with pytest.raises(WorkerLoadError) as error:
        await failed
    assert error.value.name == "RangeError"
    assert [request.speedRow for request in worker.posted] == [1, 2]
    worker.reply(1)
    await queued
    session.dispose()


async def test_session_dispose_rejects_active_and_queued_computations():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        AbortError,
        open_chart_session,
    )

    worker = ControlledWorker()
    session = open_chart_session(b"\x01", _session_factory(worker))
    active = session.compute(1)
    queued = session.compute(2)
    assert [request.speedRow for request in worker.posted] == [1]
    session.dispose()
    with pytest.raises(AbortError):
        await active
    with pytest.raises(AbortError):
        await queued
    assert worker.terminated


async def test_session_active_deadline_terminates_worker():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_load import (  # noqa: E501
        WorkerLoadError,
        open_chart_session,
    )

    worker = ControlledWorker()
    options = _session_factory(worker)
    options = type(options)(
        difficulty=3,
        mirror=False,
        music_id=2999,
        config=b"\x00" * 0xB0C,
        timeout_ms=50,
        create_worker=lambda: worker,
    )
    session = open_chart_session(b"\x01", options)
    pending = session.compute(0)
    with pytest.raises(WorkerLoadError, match=r"0\.05s"):
        await pending
    assert worker.terminated
