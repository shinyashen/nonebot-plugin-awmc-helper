"""落雪 ``audio/music.test.ts`` 的实时播放状态机移植。

来源：maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``，
``packages/chunithm-chart-engine/src/audio/music.test.ts``。
"""

from __future__ import annotations

import math

import pytest


class _FakeParam:
    def __init__(self) -> None:
        self.value = 1.0
        self.scheduled: list[tuple[float, float]] = []

    def set_value_at_time(self, value: float, time: float) -> None:
        self.scheduled.append((value, time))


class _FakeSource:
    def __init__(self) -> None:
        self.buffer = None
        self.loop = False
        self.loop_start = 0.0
        self.loop_end = 0.0
        self.playback_rate = _FakeParam()
        self.channel_interpretation = "speakers"
        self.onended = None
        self.starts: list[tuple[float, float]] = []
        self.stops: list[float | None] = []
        self.connections: list[object] = []
        self.disconnected = False

    def connect(self, destination: object) -> None:
        self.connections.append(destination)

    def disconnect(self) -> None:
        self.disconnected = True

    def start(self, when: float, offset: float) -> None:
        self.starts.append((when, offset))

    def stop(self, when: float | None = None) -> None:
        self.stops.append(when)


class _Clock:
    def __init__(self) -> None:
        self.current = 1.0
        self.output = 1.0
        self.wall = 100.0
        self.stamp = 100.0
        self.ready = True

    def advance(self, seconds: float) -> None:
        self.current += seconds
        self.output += seconds
        self.wall += seconds * 1000.0
        self.stamp = self.wall


class _Context:
    def __init__(self, frames: int = 48000 * 10) -> None:
        self.clock = _Clock()
        self.frames = frames
        self.state = "running"
        self.sample_rate = 48000
        self.destination = object()
        self.sources: list[_FakeSource] = []
        self.resume_calls = 0

    @property
    def current_time(self) -> float:
        return self.clock.current

    @current_time.setter
    def current_time(self, value: float) -> None:
        self.clock.current = value

    def get_output_timestamp(self):
        from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio_music import (  # noqa: E501
            AudioTimestamp,
        )

        if not self.clock.ready:
            return AudioTimestamp(0.0, 0.0)
        return AudioTimestamp(self.clock.output, self.clock.stamp)

    def resume(self) -> None:
        self.resume_calls += 1

    def create_buffer_source(self) -> _FakeSource:
        source = _FakeSource()
        self.sources.append(source)
        return source


def _fake_context(frames: int = 48000 * 10) -> tuple[_Context, object]:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio_music import (  # noqa: E501
        MusicBuffer,
    )

    context = _Context(frames)
    return context, MusicBuffer(length=frames, sample_rate=48000)


def _player(
    frames: int = 48000 * 10,
    *,
    initial_seconds: float = 0.0,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio_music import (  # noqa: E501
        create_music_player,
    )

    context, buffer = _fake_context(frames)
    player = create_music_player(
        context=context,
        buffer=buffer,
        initial_seconds=initial_seconds,
        playback_rate=1.0,
        schedule_lead_seconds=0.05,
        performance_time=lambda: context.clock.wall,
    )
    return context, player


def test_music_position_advances_between_output_timestamps():
    context, player = _player(initial_seconds=2)
    context.clock.current = 1.1
    player.play()
    player.poll()

    context.clock.advance(0.2)
    first = player.poll().position.buffer_seconds
    for index in range(1, 5):
        context.clock.wall += 5
        context.clock.current += 0.005
        assert player.poll().position.buffer_seconds == pytest.approx(
            first + index * 0.005,
            abs=1e-10,
        )

    context.clock.output += 0.02
    context.clock.stamp = context.clock.wall
    assert player.poll().position.buffer_seconds == pytest.approx(
        first + 0.02,
        abs=1e-10,
    )
    context.clock.output -= 0.001
    assert player.poll().position.buffer_seconds == pytest.approx(
        first + 0.02,
        abs=1e-10,
    )
    context.clock.wall += 5
    context.clock.current += 0.005
    assert player.poll().position.buffer_seconds == pytest.approx(
        first + 0.024,
        abs=1e-10,
    )
    player.dispose()


def test_music_starts_from_silence_with_two_render_quanta_lead():
    context, player = _player(initial_seconds=2)
    assert player.duration_seconds == 10
    rest = player.poll()
    assert rest.position.phase == "paused"
    assert rest.position.buffer_seconds == 2

    player.play()
    start_at = 1 + 256 / context.sample_rate
    handoff = player.poll()
    assert handoff.transitioning
    assert handoff.scheduled_position.buffer_seconds == 2
    assert handoff.scheduled_position.output_time == start_at
    assert handoff.scheduled_position.playback_rate == 1
    assert len(context.sources) == 1
    assert context.sources[0].starts == [(start_at, 2.0)]
    assert handoff.position.buffer_seconds == 2

    context.clock.advance(0.15)
    playing = player.poll()
    assert playing.position.phase == "playing"
    assert playing.position.buffer_seconds == pytest.approx(
        2 + 1.15 - start_at,
        abs=1e-12,
    )
    assert not playing.transitioning
    assert playing.scheduled_position is None
    player.dispose()


def test_music_holds_fractional_pause_position_and_resumes_from_it():
    context, player = _player()
    player.play()
    player.poll()
    context.clock.advance(1.0003)
    player.poll()
    player.pause()
    stop_at = context.clock.current + 1 / context.sample_rate
    assert context.sources[0].stops == [stop_at]
    player.poll()
    context.clock.advance(0.2)
    paused = player.poll()
    assert paused.position.phase == "paused"
    start_at = context.sources[0].starts[0][0]
    assert paused.position.buffer_seconds == pytest.approx(
        stop_at - start_at,
        abs=1e-12,
    )
    player.play()
    player.poll()
    assert context.sources[1].starts[0][1] == pytest.approx(
        stop_at - start_at,
        abs=1e-12,
    )
    player.dispose()


def test_music_pauses_when_context_advances_before_stop_is_queued():
    context, player = _player()
    player.play()
    player.poll()
    context.clock.advance(1)
    player.poll()

    def current_time(_self) -> float:
        context.clock.current += 128 / context.sample_rate
        return context.clock.current

    context.__class__ = type(
        "_AdvancingContext",
        (_Context,),
        {"current_time": property(current_time)},
    )
    player.pause()
    assert len(context.sources[0].stops) == 1
    context.clock.advance(0.2)
    assert player.poll().position.phase == "paused"
    player.dispose()


def test_music_seek_hands_playback_to_new_source():
    context, player = _player()
    player.play()
    player.poll()
    context.clock.advance(0.5)
    player.seek(7)
    handoff = player.poll()
    expected_at = context.clock.current + 0.05
    assert handoff.requested_seconds == 7
    assert handoff.scheduled_position.buffer_seconds == 7
    assert handoff.scheduled_position.output_time == expected_at
    assert handoff.scheduled_position.playback_rate == 1
    assert context.sources[1].starts == [(expected_at, 7.0)]
    assert context.sources[0].stops == [expected_at]
    context.clock.advance(0.1)
    assert player.poll().position.buffer_seconds == pytest.approx(7.05, abs=1e-12)
    player.dispose()


def test_music_ends_at_last_frame_and_stops_wanting_playback():
    context, player = _player(48000, initial_seconds=0.9)
    player.play()
    player.poll()
    context.clock.advance(0.5)
    ended = player.poll()
    assert ended.position.phase == "ended"
    assert ended.position.buffer_seconds == 1
    assert player.poll().intended_playing is False
    player.dispose()


def test_music_reports_unready_output_clock_as_pending():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio_music import (  # noqa: E501
        MusicOutputPending,
        is_music_output_pending,
    )

    context, player = _player()
    context.clock.ready = False
    with pytest.raises(MusicOutputPending) as caught:
        player.poll()
    assert is_music_output_pending(caught.value)
    player.dispose()


def test_music_dispose_stops_and_releases_sources():
    context, player = _player()
    player.play()
    player.poll()
    player.dispose()
    assert context.sources[0].stops == [None]
    assert context.sources[0].disconnected
    with pytest.raises(RuntimeError, match="disposed"):
        player.poll()


def test_music_rejects_invalid_buffer_rate_and_lead():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio_music import (  # noqa: E501
        MusicBuffer,
        create_music_player,
    )

    context, _ = _fake_context()
    with pytest.raises(ValueError, match="Nonempty"):
        create_music_player(
            context=context,
            buffer=MusicBuffer(length=0, sample_rate=48000),
            initial_seconds=0,
            schedule_lead_seconds=0.05,
        )
    with pytest.raises(ValueError, match=r"between 0\.1 and 1"):
        create_music_player(
            context=context,
            buffer=MusicBuffer(length=48000, sample_rate=48000),
            initial_seconds=0,
            schedule_lead_seconds=0.05,
            playback_rate=math.nan,
        )
    with pytest.raises(ValueError, match="Positive scheduling lead"):
        create_music_player(
            context=context,
            buffer=MusicBuffer(length=48000, sample_rate=48000),
            initial_seconds=0,
            schedule_lead_seconds=0,
        )


def test_read_audio_output_time_handles_pending_and_clamps_to_current_time():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio_music import (  # noqa: E501
        AudioTimestamp,
        read_audio_output_time,
    )

    context, _ = _fake_context()
    context.clock.current = 2
    assert read_audio_output_time(
        context,
        150.0,
        AudioTimestamp(1.0, 100.0),
    ) == pytest.approx(1.05)
    assert (
        read_audio_output_time(
            context,
            2000.0,
            AudioTimestamp(1.0, 100.0),
        )
        == 2.0
    )
    assert read_audio_output_time(context, 100.0, AudioTimestamp(0.0, 0.0)) is None
    context.state = "suspended"
    assert read_audio_output_time(context, 100.0, AudioTimestamp(1.0, 100.0)) is None
