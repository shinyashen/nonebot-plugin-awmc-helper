"""落雪 ``chunithm-preview-page.test.ts`` 的 22 个 async session 合同。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import ClassVar

import pytest

_COMMIT = "c51d089593d211e877a6deaa283f2fc13ae2f739"
_SOURCE = "tests/chunithm-preview-page.test.ts"


class _Scheduler:
    def __init__(self) -> None:
        self.frames: dict[int, object] = {}
        self.intervals: dict[int, tuple[object, int]] = {}
        self._next = 1

    def request_frame(self, callback):
        identifier = self._next
        self._next += 1
        self.frames[identifier] = callback
        return identifier

    def cancel_frame(self, identifier):
        self.frames.pop(identifier, None)

    def set_interval(self, callback, delay_ms):
        identifier = self._next
        self._next += 1
        self.intervals[identifier] = (callback, delay_ms)
        return identifier

    def clear_interval(self, identifier):
        self.intervals.pop(identifier, None)

    def flush_frame(self, timestamp):
        callbacks = list(self.frames.values())
        self.frames.clear()
        for callback in callbacks:
            callback(timestamp)

    def fire_timers(self):
        for callback, _delay in list(self.intervals.values()):
            callback()


class _FakeSource:
    def __init__(self):
        self.buffer = None
        self.loop = False
        self.loop_start = 0.0
        self.loop_end = 0.0
        self.playback_rate = SimpleNamespace(value=1.0)
        self.channel_interpretation = "speakers"
        self.onended = None
        self.starts: list[tuple[float, float]] = []
        self.stops: list[float | None] = []
        self.connections = []
        self.disconnects = 0

    def connect(self, destination):
        self.connections.append(destination)

    def disconnect(self):
        self.disconnects += 1

    def start(self, when, offset):
        self.starts.append((when, offset))

    def stop(self, when=None):
        self.stops.append(when)


class _FakeAudioContext:
    def __init__(self, clock):
        self.clock = clock
        self.state = "running"
        self.sample_rate = 48000
        self.sources: list[_FakeSource] = []

    @property
    def current_time(self):
        return self.clock["current"]

    def get_output_timestamp(self):
        return SimpleNamespace(
            context_time=self.clock["output"],
            performance_time=100.0,
        )

    async def resume(self):
        return None

    async def close(self):
        self.state = "closed"

    def create_buffer_source(self):
        source = _FakeSource()
        self.sources.append(source)
        return source


class _FakeSfx:
    def __init__(self):
        self.pause_count = 0
        self.updates: list[tuple[object, str | None]] = []

    def update(self, position, group=None):
        self.updates.append((position, group))

    def pause(self):
        self.pause_count += 1

    def dispose(self):
        return None


class _FakeUi:
    def __init__(self):
        self.statuses: list[str] = []
        self.playing: list[bool] = []
        self.seeking: list[bool] = []
        self.judge_positions: list[str] = []
        self.critical_displays: list[str] = []
        self.difficulty_values: list[str | None] = []
        self.divider_values: list[str | None] = []
        self.other_calls: list[tuple[str, tuple[object, ...]]] = []

    def set_status(self, value):
        self.statuses.append(value)

    def set_error(self, _value):
        return None

    def set_playing(self, value):
        self.playing.append(value)

    def set_seeking(self, value):
        self.seeking.append(value)

    def set_live_sounds_muted(self, _muted):
        return None

    def set_changing_difficulty(self, _value):
        return None

    def set_duration_seconds(self, _value):
        return None

    def set_speed_options(self, value):
        self.other_calls.append(("speed_options", (value,)))

    def set_speed_value(self, value):
        self.other_calls.append(("speed_value", (value,)))

    def set_play_timing_value(self, value):
        self.other_calls.append(("play_timing", (value,)))

    def set_judge_timing_value(self, value):
        self.other_calls.append(("judge_timing", (value,)))

    def set_judge_position_value(self, value):
        self.judge_positions.append(value)

    def set_critical_display_value(self, value):
        self.critical_displays.append(value)

    def set_field_wall_options(self, value):
        self.other_calls.append(("wall_options", (value,)))

    def set_field_wall_value(self, value):
        self.other_calls.append(("wall_value", (value,)))

    def set_divider_options(self, value):
        self.other_calls.append(("divider_options", (value,)))

    def set_divider_value(self, value):
        self.divider_values.append(value)

    def set_difficulty_options(self, value):
        self.other_calls.append(("difficulty_options", (value,)))

    def set_difficulty_value(self, value):
        self.difficulty_values.append(value)


class _FakeFrameHost:
    def __init__(self):
        self.speed_options = (
            {"value": "0", "label": "1"},
            {"value": "28", "label": "8"},
        )
        self.render_calls: list[tuple[float, int, float, float, float]] = []
        self.reset_history_calls = 0
        self.disposed = False
        self.work_ms = 0.0
        self.after_render = None

    def render(self, at, speed_row, chart_seconds, multiplier, rate):
        self.render_calls.append((at, speed_row, chart_seconds, multiplier, rate))
        if self.after_render is not None:
            self.after_render(self)

    def reset_background_history(self):
        self.reset_history_calls += 1

    def set_scenery(self, _value):
        return None

    def dispose(self):
        self.disposed = True


class _FakeHud:
    def __init__(self):
        self.scrolling = False
        self.draws: list[tuple[int, float]] = []
        self.replaced: list[tuple[object, object]] = []
        self.disposed = False

    def draw(self, step, text_seconds):
        self.draws.append((step, text_seconds))

    def replace_chart(self, song, timeline):
        self.replaced.append((song, timeline))

    def read_values_from(self, _play):
        return None

    def select_speed(self, _row):
        return None

    def select_mirror(self, _mirror):
        return None

    def dispose(self):
        self.disposed = True


class _FakeTimeline:
    duration = 10.0
    meta: ClassVar[dict[str, object]] = {}

    def count(self, _segment):
        return 0

    def column(self, _segment, _name):
        return ()


class _FakeNoteHost:
    def __init__(self):
        self.timeline = _FakeTimeline()
        self.score = SimpleNamespace(records=())
        self.textures = {}
        self.effects = SimpleNamespace()
        self.replace_calls = 0
        self.disposed = False
        self.live_slack = 0
        self.mirror = False

    def replace_chart(self, _chart, _mirror):
        self.replace_calls += 1

    def select_mirror(self, mirror):
        self.mirror = mirror

    def set_live_slack(self, value):
        self.live_slack = value

    def show_recorded(self):
        return lambda: None

    def dispose(self):
        self.disposed = True


async def _wait_for(predicate, attempts: int = 100):
    for _ in range(attempts):
        if predicate():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition was not reached")


async def _setup(
    initial_speed_row: int | None = 0,
    initial_judge_position_row: int | None = None,
    prepare_presentation=None,
    initial_judge_timing_row: int | None = None,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio_music import (  # noqa: E501
        MusicBuffer,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_preview_audio import (  # noqa: E501
        PreviewAudio,
        PreviewAudioOptions,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.preview_live_state import (  # noqa: E501
        create_preview_live_state,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_preview_session import (  # noqa: E501
        PreviewSessionOptions,
        create_preview_session,
    )

    clock = {"current": 1.0, "output": 1.0}
    now = {"ms": 100.0}
    scheduler = _Scheduler()
    ui = _FakeUi()
    live = create_preview_live_state()
    context = _FakeAudioContext(clock)
    sfx = _FakeSfx()
    frame_host = _FakeFrameHost()
    hud = _FakeHud()
    note_host = _FakeNoteHost()
    computed_speed: list[int] = []
    timing_computations: list[tuple[int, asyncio.Future[object]]] = []
    judge_position_holder = {"fn": None}
    critical_display_holder = {"fn": None}

    class FakeChartSession:
        async def compute(self, speed_row, _signal, judge_timing_row=20):
            computed_speed.append(speed_row)
            if judge_timing_row != 20:
                future = asyncio.get_running_loop().create_future()
                timing_computations.append((judge_timing_row, future))
                return await future
            return SimpleNamespace(
                effects=SimpleNamespace(),
                timeline=_FakeTimeline(),
                score=SimpleNamespace(records=()),
            )

        def dispose(self):
            return None

    async def load_chart_input(**_kwargs):
        return SimpleNamespace(
            song={},
            jacket_url=None,
            music_url="/music.mp3",
            difficulty=3,
            difficulties=(),
            mirror=False,
            stage=None,
            bytes=b"",
            config=b"",
            music_id=1,
        )

    async def load_field_pack(_base=None, _signal=None):
        return SimpleNamespace(
            camera={"environment": {}},
            wall=SimpleNamespace(positions=(SimpleNamespace(raw_id=0, number=1),)),
            dividers=SimpleNamespace(
                rows=(
                    {"value": "0", "label": "关闭"},
                    {"value": "2", "label": "4 分割"},
                ),
                default_row=2,
                default_color=8,
                colors=10,
            ),
        )

    def create_audio(session):
        return PreviewAudio(
            PreviewAudioOptions(
                context=context,
                buffer=MusicBuffer(480000 + 192000, 48000),
                music_duration=10.0,
                initial_seconds=session.options.initial_seconds,
                playback_speed=session.options.playback_speed,
                music_offset_ms=session.options.music_offset,
                sound_offset_ms=session.options.sound_offset,
                sfx=sfx,
                set_live_sounds_muted=ui.set_live_sounds_muted,
                signal=session._lifetime.signal,
                performance_time=session.options.now_ms,
            )
        )

    async def create_note_host(request):
        judge_position_holder["fn"] = request.judge_position_offset
        critical_display_holder["fn"] = request.critical_display_row
        return note_host

    async def create_hud(_session, _base, _chart, _note_host):
        return hud

    options = PreviewSessionOptions(
        asset_base="https://local.test/",
        music_id=1,
        initial_seconds=0,
        ui=ui,
        live=live,
        canvas_width=640,
        canvas_height=360,
        initial_speed_row=initial_speed_row,
        initial_judge_position_row=initial_judge_position_row,
        initial_judge_timing_row=initial_judge_timing_row,
        prepare_presentation=prepare_presentation,
        load_chart_input=load_chart_input,
        open_chart_session=lambda _chart: FakeChartSession(),
        load_field_pack=load_field_pack,
        create_frame_host=lambda _session, _field: frame_host,
        create_note_host=create_note_host,
        create_hud=create_hud,
        create_audio=create_audio,
        now_ms=lambda: now["ms"],
        request_frame=scheduler.request_frame,
        cancel_frame=scheduler.cancel_frame,
        set_interval=scheduler.set_interval,
        clear_interval=scheduler.clear_interval,
    )
    session = create_preview_session(options)
    await session.wait_ready()

    def flush_frame():
        scheduler.flush_frame(clock["current"] * 1000.0)

    def advance(seconds: float):
        clock["current"] += seconds
        clock["output"] += seconds

    def set_visibility(state: str):
        session.set_visibility(state)

    async def start():
        session.toggle()
        await _wait_for(lambda: scheduler.frames)
        await asyncio.sleep(0)
        flush_frame()
        advance(0.2)
        flush_frame()
        assert live.time.get_snapshot() > 0

    return SimpleNamespace(
        session=session,
        live=live,
        ui=ui,
        playing=ui.playing,
        seeking=ui.seeking,
        judge_positions=ui.judge_positions,
        critical_displays=ui.critical_displays,
        scheduler=scheduler,
        context=context,
        sources=context.sources,
        sfx=sfx,
        frame_host=frame_host,
        hud=hud,
        note_host=note_host,
        computed_speed=computed_speed,
        timing_computations=timing_computations,
        judge_position_fn=judge_position_holder,
        critical_display_fn=critical_display_holder,
        flush_frame=flush_frame,
        advance=advance,
        set_visibility=set_visibility,
        start=start,
    )


async def test_pending_presentation_aborts_once_on_dispose():
    captured = {}

    async def prepare(_scene, _stage, signal, _set_color, _duration, _warm):
        captured["signal"] = signal
        captured["future"] = asyncio.get_running_loop().create_future()
        return await captured["future"]

    released = []
    f = await _setup(0, None, prepare)
    assert not captured["signal"].aborted
    f.session.dispose()
    assert captured["signal"].aborted
    captured["future"].set_result(lambda: released.append(1))
    await _wait_for(lambda: released)
    await asyncio.sleep(0)
    assert len(released) == 1


async def test_exposure_history_resets_for_seeks_scrubs_and_replay_only():
    f = await _setup()
    try:
        f.session.seek(4)
        f.flush_frame()
        f.session.seek(4)
        f.flush_frame()
        assert f.frame_host.reset_history_calls == 2
        f.session.select_judge_position("3")
        f.flush_frame()
        assert f.frame_host.reset_history_calls == 2
        f.session.scrub(6)
        f.flush_frame()
        assert f.frame_host.reset_history_calls == 3
        f.session.toggle()
        await _wait_for(lambda: f.frame_host.reset_history_calls >= 4)
        assert f.frame_host.reset_history_calls == 4
    finally:
        f.session.dispose()


async def test_initial_speed_uses_default_only_when_null():
    standard = await _setup(None)
    try:
        assert standard.computed_speed[-1] == 28
    finally:
        standard.session.dispose()
    explicit = await _setup(0)
    try:
        assert explicit.computed_speed[-1] == 0
    finally:
        explicit.session.dispose()


async def test_judge_position_select_redraws_without_seeking():
    f = await _setup(0, 1)
    try:
        assert f.judge_positions[-1] == "1"
        assert f.judge_position_fn["fn"]() == -40
        f.session.seek(4)
        f.flush_frame()
        f.frame_host.render_calls.clear()
        f.session.select_judge_position("3")
        f.flush_frame()
        assert f.judge_positions[-1] == "3"
        assert f.judge_position_fn["fn"]() == -100
        assert f.frame_host.render_calls[-1] == (4, 0, 4, 1, 1)
        assert f.live.time.get_snapshot() == 4
        f.session.select_judge_position("invalid")
        assert f.judge_position_fn["fn"]() == -100
    finally:
        f.session.dispose()


async def test_critical_display_select_redraws_without_moving_time():
    f = await _setup()
    try:
        assert f.critical_displays[-1] == "0"
        assert f.critical_display_fn["fn"]() == 0
        f.session.seek(4)
        f.flush_frame()
        f.frame_host.render_calls.clear()
        f.session.select_critical_display("3")
        f.flush_frame()
        assert f.critical_displays[-1] == "3"
        assert f.critical_display_fn["fn"]() == 3
        assert f.frame_host.render_calls[-1] == (4, 0, 4, 1, 1)
        assert f.live.time.get_snapshot() == 4
        f.session.select_critical_display("invalid")
        assert f.critical_display_fn["fn"]() == 3
    finally:
        f.session.dispose()


async def test_play_timing_moves_notes_hud_sfx_together():
    f = await _setup()
    try:
        f.session.seek(4)
        f.flush_frame()
        f.frame_host.render_calls.clear()
        f.hud.draws.clear()
        f.session.select_play_timing("40")
        f.flush_frame()
        assert f.frame_host.render_calls[-1] == (4, 0, 4 - 2 / 60, 1, 1)
        assert f.hud.draws[-1] == (476, 0)
        assert f.live.time.get_snapshot() == 4
        f.session.select_play_timing("0")
        f.flush_frame()
        assert f.frame_host.render_calls[-1] == (4, 0, 4 + 2 / 60, 1, 1)
        assert f.hud.draws[-1] == (484, 0)
        assert f.live.time.get_snapshot() == 4
        await f.start()
        position = f.sfx.updates[-1][0]
        assert position.buffer_seconds == pytest.approx(
            f.live.time.get_snapshot() + 2 / 60,
            abs=1e-9,
        )
        assert f.sfx.pause_count == 2
    finally:
        f.session.dispose()


async def test_negative_chart_time_before_positive_timing():
    f = await _setup()
    try:
        f.session.select_play_timing("40")
        f.flush_frame()
        assert f.frame_host.render_calls[-1] == (0, 0, -2 / 60, 1, 1)
        assert f.hud.draws[-1] == (0, 0)
        assert f.live.time.get_snapshot() == 0
    finally:
        f.session.dispose()


async def test_initial_sfx_against_upcoming_music_start():
    f = await _setup()
    try:
        f.session.select_play_timing("40")
        f.flush_frame()
        f.session.toggle()
        await _wait_for(lambda: len(f.sources) == 1)
        await asyncio.sleep(0)
        state, group = f.sfx.updates[-1]
        assert state.phase == "playing"
        assert state.playback_rate == 1
        assert state.buffer_seconds == pytest.approx(-2 / 60)
        assert state.output_time == pytest.approx(1 + 256 / 48000)
        assert group == "judgments"
        f.advance(0.1)
        f.flush_frame()
        state, _ = f.sfx.updates[-1]
        assert state.buffer_seconds == pytest.approx(
            0.1 - 256 / 48000 - 2 / 60,
            abs=1e-9,
        )
        assert state.output_time == pytest.approx(1.1, abs=1e-9)
    finally:
        f.session.dispose()


async def test_seek_sfx_uses_handoff_then_follows_audible_clock():
    f = await _setup()
    try:
        await f.start()
        f.session.seek(4)
        f.flush_frame()
        state, _ = f.sfx.updates[-1]
        assert state.buffer_seconds == 4
        assert state.output_time == pytest.approx(
            f.context.current_time + 0.05,
            abs=1e-9,
        )
        f.advance(0.1)
        f.flush_frame()
        state, _ = f.sfx.updates[-1]
        assert state.buffer_seconds == pytest.approx(4.05, abs=1e-9)
    finally:
        f.session.dispose()


async def test_pause_before_scheduled_start_keeps_sfx_silent():
    f = await _setup()
    try:
        f.session.toggle()
        await _wait_for(lambda: len(f.sources) == 1)
        paused_at = f.live.time.get_snapshot()
        f.session.toggle()
        f.flush_frame()
        assert f.sfx.updates[-1][0].phase == "paused"
        assert f.live.time.get_snapshot() == paused_at
        f.advance(0.1)
        f.flush_frame()
        assert f.sfx.updates[-1][0].phase == "paused"
        assert f.live.time.get_snapshot() == paused_at
        f.advance(0.1)
        f.flush_frame()
        assert f.sfx.updates[-1][0].phase == "paused"
    finally:
        f.session.dispose()


async def test_fps_measures_frame_work_independently_of_callbacks():
    f = await _setup()
    try:
        await f.start()
        f.session.set_fps_limit(0)
        state = {"now": 100.0, "work": 2.0}
        f.session.options.now_ms = lambda: state["now"]
        f.frame_host.after_render = lambda host: state.__setitem__(
            "now",
            state["now"] + float(host.work_ms),
        )

        def render_work(host):
            state["now"] += state["work"]

        f.frame_host.after_render = render_work
        f.frame_host.work_ms = 2
        f.flush_frame()
        for frame in range(1, 61):
            state["now"] = 100.0 + (frame * 1000.0) / 60.0
            state["work"] = 6.0 if frame % 2 else 2.0
            f.advance(1 / 60)
            f.flush_frame()
        stats = f.live.frame_stats.get_snapshot()
        assert stats is not None
        assert stats.as_snapshot() == {
            "fps": 60,
            "callbacksPerSecond": 60,
            "averageWorkMs": 4,
            "maximumWorkMs": 6,
            "width": 640,
            "height": 360,
        }
    finally:
        f.session.dispose()


async def test_fps_limit_counts_rendered_frames_and_clears_when_hidden_or_paused():
    f = await _setup()
    state = {"now": 100.0}
    f.session.options.now_ms = lambda: state["now"]
    try:
        await f.start()
        f.session.set_fps_limit(30)
        f.flush_frame()
        assert f.live.frame_stats.get_snapshot() is None
        for frame in range(1, 251):
            state["now"] = 100.0 + (frame * 1000.0) / 240.0
            f.advance(1 / 240)
            f.flush_frame()
        stats = f.live.frame_stats.get_snapshot()
        assert stats is not None
        assert round(stats.fps) == 30
        assert round(stats.callbacks_per_second) == 240
        f.set_visibility("hidden")
        assert f.live.frame_stats.get_snapshot() is None
        state["now"] += 1000.0
        f.set_visibility("visible")
        f.flush_frame()
        assert f.live.frame_stats.get_snapshot() is None
        for _frame in range(250):
            state["now"] += 1000.0 / 240.0
            f.advance(1 / 240)
            f.flush_frame()
        stats = f.live.frame_stats.get_snapshot()
        assert stats is not None
        assert round(stats.fps) == 30
        assert round(stats.callbacks_per_second) == 240
        f.session.toggle()
        assert f.live.frame_stats.get_snapshot() is None
    finally:
        f.session.dispose()


async def test_fps_limit_limits_draws_but_polls_audio_every_frame():
    f = await _setup()
    try:
        await f.start()
        f.session.set_fps_limit(60)
        f.flush_frame()
        f.frame_host.render_calls.clear()
        f.sfx.updates.clear()
        for _ in range(120):
            f.advance(1 / 240)
            f.flush_frame()
        assert 29 <= len(f.frame_host.render_calls) <= 30
        assert len(f.sfx.updates) == 120
        f.session.toggle()
        f.session.scrub(4)
        f.flush_frame()
        assert f.live.time.get_snapshot() == 4
    finally:
        f.session.dispose()


async def test_scrub_reports_paused_handoff_and_resumes_at_target():
    f = await _setup()
    try:
        await f.start()
        f.session.scrub(4)
        assert f.playing[-1] is False
        assert f.sfx.pause_count >= 1
        pauses = f.sfx.pause_count
        f.flush_frame()
        assert f.seeking[-1] is True
        f.advance(0.2)
        f.flush_frame()
        assert f.seeking[-1] is False
        assert f.live.time.get_snapshot() == 4
        f.session.seek(4)
        assert f.playing[-1] is True
        f.flush_frame()
        assert f.sources[-1].starts[0][1] == 6
        f.advance(0.2)
        f.flush_frame()
        assert f.live.time.get_snapshot() > 4
        assert f.sfx.pause_count >= pauses
    finally:
        f.session.dispose()


async def test_releasing_playing_scrub_at_end_does_not_restart():
    f = await _setup()
    try:
        await f.start()
        f.session.scrub(10)
        f.flush_frame()
        f.advance(0.2)
        f.flush_frame()
        f.session.seek(10)
        assert f.playing[-1] is False
        f.flush_frame()
        assert len(f.sources) == 1
        assert f.live.time.get_snapshot() == 10
    finally:
        f.session.dispose()


async def test_scrub_release_commits_latest_target_before_pause_audible():
    f = await _setup()
    try:
        await f.start()
        f.session.scrub(2)
        f.flush_frame()
        f.session.scrub(6)
        f.session.seek(6)
        f.flush_frame()
        assert len(f.sources) == 1
        f.advance(0.2)
        f.flush_frame()
        assert len(f.sources) == 2
        assert f.sources[1].starts[0][1] == 8
        f.advance(0.2)
        f.flush_frame()
        assert f.live.time.get_snapshot() > 6
    finally:
        f.session.dispose()


async def test_initially_paused_scrub_stays_paused():
    f = await _setup()
    try:
        f.session.scrub(3)
        f.flush_frame()
        f.session.seek(3)
        f.flush_frame()
        assert len(f.sources) == 0
        assert f.playing[-1] is False
        assert f.live.time.get_snapshot() == 3
    finally:
        f.session.dispose()


async def test_scrub_pauses_music_intention_even_if_audio_interrupted():
    f = await _setup()
    try:
        await f.start()
        f.context.state = "suspended"
        f.session.scrub(3)
        f.flush_frame()
        assert f.playing[-1] is False
        f.context.state = "running"
        f.session.refresh_presentation()
        f.flush_frame()
        assert f.sources[0].stops
    finally:
        f.session.dispose()


async def test_toggle_during_scrub_starts_from_target():
    f = await _setup()
    try:
        f.session.scrub(3)
        f.flush_frame()
        f.session.toggle()
        await _wait_for(lambda: len(f.sources) == 1)
        await asyncio.sleep(0)
        assert f.sources[0].starts[0][1] == 5
        f.advance(0.2)
        f.flush_frame()
        assert f.live.time.get_snapshot() > 3
    finally:
        f.session.dispose()


async def test_scrub_cancels_pending_activation_without_restart():
    f = await _setup()
    try:
        f.session.toggle()
        f.session.scrub(3)
        await _wait_for(lambda: f.live.time.get_snapshot() == 3)
        f.flush_frame()
        assert len(f.sources) == 0
        assert f.playing[-1] is False
        f.session.seek(3)
        f.flush_frame()
        assert len(f.sources) == 1
        assert f.sources[0].starts[0][1] == 5
    finally:
        f.session.dispose()


async def test_hidden_page_timer_polls_music_and_loops_without_drawing():
    f = await _setup()
    try:
        from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_preview_session import (  # noqa: E501
            LoopRange,
        )

        await f.start()
        f.session.set_loop(LoopRange(0, 1))
        f.set_visibility("hidden")
        f.frame_host.render_calls.clear()
        f.sfx.updates.clear()
        f.advance(0.1)
        f.scheduler.fire_timers()
        assert len(f.sfx.updates) == 1
        f.advance(1)
        f.scheduler.fire_timers()
        f.advance(0.1)
        f.scheduler.fire_timers()
        assert len(f.sources) == 2
        assert f.sources[1].starts[0][1] == 2
        assert not f.frame_host.render_calls
        f.set_visibility("visible")
        f.flush_frame()
        assert len(f.frame_host.render_calls) == 1
    finally:
        f.session.dispose()


async def test_b_timing_keeps_music_running_and_discards_superseded_results():
    f = await _setup()
    try:
        await f.start()
        sources = len(f.sources)
        before = f.live.time.get_snapshot()
        f.session.select_judge_timing("30")
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        f.advance(0.1)
        f.flush_frame()
        assert f.live.time.get_snapshot() > before
        assert f.playing[-1] is True
        f.session.select_judge_timing("40")
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert [row for row, _future in f.timing_computations] == [30, 40]
        chart = SimpleNamespace(
            effects={},
            timeline=_FakeTimeline(),
            score=SimpleNamespace(records=()),
        )
        f.timing_computations[1][1].set_result(chart)
        await _wait_for(lambda: f.note_host.replace_calls == 1)
        assert len(f.hud.replaced) == 1
        assert f.hud.replaced[0][0] == {}
        assert f.hud.replaced[0][1] is chart.timeline
        f.timing_computations[0][1].set_result(SimpleNamespace(**vars(chart)))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert f.note_host.replace_calls == 1
        f.advance(0.1)
        f.flush_frame()
        assert len(f.sources) == sources
        assert f.playing[-1] is True
    finally:
        f.session.dispose()
