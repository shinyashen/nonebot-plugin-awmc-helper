# ruff: noqa: E501
"""Stage 页面异步资源宿主与 warm 节流调度测试。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from dataclasses import field, dataclass
from collections.abc import Callable

import pytest


def _index(stage_id: int) -> dict[str, object]:
    return {
        "engine": "stage",
        "fieldOptions": [{"label": "1", "state": 9}],
        "stages": {
            str(stage_id): {
                "name": f"stage-{stage_id}",
                "core": f"https://assets.test/stage/{stage_id}.bin",
                "tiers": {
                    "rgba8": f"{stage_id}-textures.bin",
                    "bc": f"{stage_id}-bc.bin",
                    "astc": f"{stage_id}-astc.bin",
                    "etc2": f"{stage_id}-etc2.bin",
                },
            }
        },
    }


@dataclass(slots=True)
class _Response:
    status: int
    body: Any
    json_calls: int = 0

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    async def json(self) -> Any:
        self.json_calls += 1
        return self.body

    async def array_buffer(self) -> bytes:
        return bytes(self.body)


class _Device:
    def __init__(self, events: list[str]):
        self.gl = object()
        self.events = events

    def mark_resources_unknown(self) -> None:
        self.events.append("mark")


class _Scene:
    def __init__(self, events: list[str]):
        self.device = _Device(events)
        self.with_calls = 0
        self.backgrounds: list[Any] = []

    def with_presentation(self, action: Callable[[Any], Any]) -> Any:
        self.with_calls += 1
        return action(self.device)

    def set_background_renderer(self, renderer: Any) -> None:
        self.backgrounds.append(renderer)


class _Rewind:
    def __init__(self, calls: list[tuple[int, float]]):
        self.calls = calls

    def warm(self, target: int, deadline: float) -> bool:
        self.calls.append((target, deadline))
        return False


@dataclass(order=True, slots=True)
class _Scheduled:
    when: float
    order: int
    callback: Callable[[], None] = field(compare=False)
    canceled: bool = field(default=False, compare=False)


class _ManualScheduler:
    def __init__(self) -> None:
        self.now = 0.0
        self.order = 0
        self.queue: list[_Scheduled] = []

    def now_ms(self) -> float:
        return self.now

    def _schedule(self, delay: float, callback: Callable[[], None]):
        item = _Scheduled(self.now + max(0.0, delay), self.order, callback)
        self.order += 1
        self.queue.append(item)
        return item

    def set_timeout(self, delay_ms: float, callback: Callable[[], None]):
        return self._schedule(delay_ms, callback)

    def cancel_timeout(self, handle: _Scheduled) -> None:
        handle.canceled = True

    def request_animation_frame(self, callback: Callable[[], None]):
        return self._schedule(1.0, callback)

    def cancel_animation_frame(self, handle: _Scheduled) -> None:
        handle.canceled = True

    def request_idle_callback(self, callback: Callable[[float], None]):
        return self._schedule(1.0, lambda: callback(10.0))

    def cancel_idle_callback(self, handle: _Scheduled) -> None:
        handle.canceled = True

    def advance(self, milliseconds: float) -> None:
        target = self.now + milliseconds
        while True:
            available = [
                item for item in self.queue if not item.canceled and item.when <= target
            ]
            if not available:
                break
            item = min(available)
            self.queue.remove(item)
            self.now = item.when
            item.callback()
        self.now = target


def _fake_pack(stage_id: int) -> Any:
    return SimpleNamespace(
        meta=SimpleNamespace(
            id=stage_id, notes_field_line={"id": stage_id, "str": "Line"}
        )
    )


@pytest.mark.asyncio
async def test_prepare_stage_presentation_loads_concurrent_assets_and_cleanup_lifo():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StageTextureSignals,
        StagePresentationState,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation_runtime import (
        StageAbortSignal,
        StageUploadedPresentation,
        prepare_stage_presentation,
    )

    events: list[str] = []
    scene = _Scene(events)
    state = StagePresentationState("/stages/")
    signal = StageAbortSignal()
    core_started = asyncio.Event()
    texture_started = asyncio.Event()
    release_core = asyncio.Event()
    fetch_urls: list[str] = []
    divider: list[int] = []

    async def fetch(url: str, *, signal: StageAbortSignal) -> _Response:
        fetch_urls.append(url)
        if url.endswith("stages.json"):
            return _Response(200, _index(1))
        if url.endswith("1.bin"):
            core_started.set()
            await release_core.wait()
            return _Response(200, b"core")
        texture_started.set()
        return _Response(200, b"textures")

    async def upload(context: Any) -> StageUploadedPresentation:
        assert context.pack.meta.id == 1
        assert context.textures == b"texture-pack"
        context.cleanup.push(lambda: events.append("textures"))
        context.cleanup.push(lambda: events.append("renderer"))
        context.cleanup.push(lambda: events.append("post"))
        context.cleanup.push(lambda: events.append("rim"))
        return StageUploadedPresentation(background_renderer=lambda *_args: True)

    task = asyncio.create_task(
        prepare_stage_presentation(
            state=state,
            scene=scene,
            stage=asyncio.sleep(0, result=1),
            signal=signal,
            fetch=fetch,
            device_signals=StageTextureSignals(s3tc=True),
            set_divider_color=divider.append,
            read_stage_pack=lambda _data: _fake_pack(1),
            read_texture_pack=lambda _data, _engine: b"texture-pack",
            upload_resources=upload,
        )
    )
    await asyncio.wait_for(core_started.wait(), 1)
    await asyncio.wait_for(texture_started.wait(), 1)
    assert state.status == "loading"
    assert fetch_urls == [
        "https://preview.test/stages/stages.json",
        "https://assets.test/stage/1.bin",
        "https://preview.test/stages/1-bc.bin",
    ]
    release_core.set()
    session = await task
    assert session.ready
    assert session.stage_id == 1
    assert session.tier == "bc"
    assert divider == [1]
    assert fetch_urls == [
        "https://preview.test/stages/stages.json",
        "https://assets.test/stage/1.bin",
        "https://preview.test/stages/1-bc.bin",
    ]
    assert state.status == "ready"
    assert state.field_options[0].value == "1"
    assert scene.backgrounds[-1] is session.background_renderer
    session.detach()
    assert scene.backgrounds[-1] is None
    assert events == [
        "mark",
        "rim",
        "post",
        "renderer",
        "textures",
        "mark",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("failed", ["1.bin", "1-textures.bin"])
async def test_prepare_stage_presentation_cancels_other_download_and_keeps_first_error(
    failed,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StageTextureSignals,
        StagePresentationState,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation_runtime import (
        StageAbortSignal,
        prepare_stage_presentation,
    )

    events: list[str] = []
    scene = _Scene(events)
    state = StagePresentationState("/stages/")
    signal = StageAbortSignal()
    other_aborted = False

    async def fetch(url: str, *, signal: StageAbortSignal) -> _Response:
        nonlocal other_aborted
        if url.endswith("stages.json"):
            return _Response(200, _index(1))
        if url.endswith(failed):
            return _Response(502, b"")

        def aborted() -> None:
            nonlocal other_aborted
            other_aborted = True

        signal.subscribe(aborted)
        await asyncio.Event().wait()

    session = await prepare_stage_presentation(
        state=state,
        scene=scene,
        stage=1,
        signal=signal,
        fetch=fetch,
        device_signals=StageTextureSignals(),
        read_stage_pack=lambda _data: _fake_pack(1),
        read_texture_pack=lambda _data, _engine: b"texture-pack",
    )
    assert not session.ready
    assert other_aborted
    assert state.status == "error"
    expected = (
        "https://assets.test/stage/1.bin"
        if failed == "1.bin"
        else "https://preview.test/stages/1-textures.bin"
    )
    assert state.error == f"Stage pack {expected}: 502"


@pytest.mark.asyncio
async def test_prepare_stage_presentation_index_failure_skips_body_and_pack_fetches():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StagePresentationState,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation_runtime import (
        StageAbortSignal,
        prepare_stage_presentation,
    )

    events: list[str] = []
    scene = _Scene(events)
    state = StagePresentationState("/stages/")
    called = 0
    failure = _Response(503, _index(1))

    async def fetch(url: str, *, signal: StageAbortSignal) -> _Response:
        nonlocal called
        called += 1
        return failure

    session = await prepare_stage_presentation(
        state=state,
        scene=scene,
        stage=1,
        signal=StageAbortSignal(),
        fetch=fetch,
        read_stage_pack=lambda _data: _fake_pack(1),
        read_texture_pack=lambda _data, _engine: b"texture-pack",
    )
    assert not session.ready
    assert called == 1
    assert failure.json_calls == 0
    assert scene.with_calls == 0
    assert state.status == "error"
    assert state.error == "Stage index: 503"


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", ["index", "packs"])
async def test_prepare_stage_presentation_abort_does_not_touch_device_or_publish_error(
    phase,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StagePresentationState,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation_runtime import (
        StageAbortError,
        StageAbortSignal,
        prepare_stage_presentation,
    )

    events: list[str] = []
    scene = _Scene(events)
    state = StagePresentationState("/stages/")
    signal = StageAbortSignal()
    started = asyncio.Event()
    request_count = 0

    async def fetch(url: str, *, signal: StageAbortSignal) -> _Response:
        nonlocal request_count
        request_count += 1
        if phase == "packs" and url.endswith("stages.json"):
            return _Response(200, _index(1))
        started.set()
        await signal.wait()
        raise StageAbortError()

    task = asyncio.create_task(
        prepare_stage_presentation(
            state=state,
            scene=scene,
            stage=1,
            signal=signal,
            fetch=fetch,
            read_stage_pack=lambda _data: _fake_pack(1),
            read_texture_pack=lambda _data, _engine: b"texture-pack",
        )
    )
    await asyncio.wait_for(started.wait(), 1)
    if phase == "packs":
        await asyncio.sleep(0)
    scene.with_calls_at_abort = scene.with_calls
    signal.abort()
    session = await task
    assert not session.ready
    assert state.status == "loading"
    assert state.error is None
    assert scene.backgrounds == []
    assert scene.with_calls == (0 if phase == "index" else scene.with_calls_at_abort)


@pytest.mark.asyncio
async def test_prepare_stage_presentation_stale_completion_does_not_replace_new_stage():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StagePresentationState,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation_runtime import (
        StageAbortSignal,
        prepare_stage_presentation,
    )

    scene = _Scene([])
    state = StagePresentationState("/stages/")
    first_signal = StageAbortSignal()
    first_started = asyncio.Event()
    first_release = asyncio.Event()
    first_call = True

    async def first_fetch(url: str, *, signal: StageAbortSignal) -> _Response:
        nonlocal first_call
        if not first_call:
            if url.endswith("stages.json"):
                return _Response(200, _index(2))
            return _Response(200, b"bytes")
        first_call = False
        first_started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await first_release.wait()
            return _Response(200, _index(1))

    first = asyncio.create_task(
        prepare_stage_presentation(
            state=state,
            scene=scene,
            stage=1,
            signal=first_signal,
            fetch=first_fetch,
            read_stage_pack=lambda _data: _fake_pack(1),
            read_texture_pack=lambda _data, _engine: b"texture-pack",
        )
    )
    await asyncio.wait_for(first_started.wait(), 1)
    first_signal.abort()
    second = await prepare_stage_presentation(
        state=state,
        scene=scene,
        stage=2,
        signal=StageAbortSignal(),
        fetch=first_fetch,
        read_stage_pack=lambda _data: _fake_pack(2),
        read_texture_pack=lambda _data, _engine: b"texture-pack",
    )
    assert second.ready
    assert second.stage_id == 2
    first_release.set()
    stale = await first
    assert not stale.ready
    assert state.stage_id == 2


@pytest.mark.asyncio
async def test_presentation_prepare_does_not_reaccess_device_after_core_cancel():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StagePresentationState,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation_runtime import (
        StageAbortSignal,
        prepare_stage_presentation,
    )

    events: list[str] = []
    scene = _Scene(events)
    state = StagePresentationState("/stages/")
    signal = StageAbortSignal()
    core_started = asyncio.Event()
    release_core = asyncio.Event()

    async def fetch(url: str, *, signal: StageAbortSignal) -> _Response:
        if url.endswith("stages.json"):
            return _Response(200, _index(1))
        core_started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            await release_core.wait()
            return _Response(200, b"bytes")

    async def upload(_context: Any) -> Any:
        raise AssertionError("cancelled load must not upload")

    task = asyncio.create_task(
        prepare_stage_presentation(
            state=state,
            scene=scene,
            stage=1,
            signal=signal,
            fetch=fetch,
            read_stage_pack=lambda _data: _fake_pack(1),
            read_texture_pack=lambda _data, _engine: b"texture-pack",
            upload_resources=upload,
        )
    )
    await asyncio.wait_for(core_started.wait(), 1)
    calls_before = scene.with_calls
    signal.abort()
    release_core.set()
    session = await task
    assert not session.ready
    assert scene.with_calls == calls_before


def test_warm_controller_throttles_playing_busy_work_and_disposes_pending_handles():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation_runtime import (
        StageWarmState,
        StageWarmController,
    )

    scheduler = _ManualScheduler()
    state = StageWarmState(playing=True, busy=False, blocked_until_ms=0.0)
    calls: list[tuple[int, float]] = []
    controller = StageWarmController(
        scheduler,
        lambda: state,
        lambda: True,
    )
    controller.set_duration_seconds(160)
    controller.bind_rewind(_Rewind(calls), schedule=True)
    scheduler.advance(49)
    assert calls == []
    scheduler.advance(4)
    assert len(calls) == 1
    assert calls[0][0] == 9824

    state.busy = True
    scheduler.advance(100)
    assert len(calls) == 1
    state.busy = False
    state.playing = False
    scheduler.advance(60)
    assert len(calls) > 2
    controller.dispose()
    count = len(calls)
    scheduler.advance(100)
    assert len(calls) == count
