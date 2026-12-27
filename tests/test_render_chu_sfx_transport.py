"""落雪 ``audio/sfx.test.ts`` 的实时 cue/live player 语义移植。

来源：maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``，
``packages/chunithm-chart-engine/src/audio/sfx.test.ts``。
"""

from __future__ import annotations

import numpy as np
import pytest


class _Param:
    def __init__(self) -> None:
        self.value = 1.0
        self.curves: list[tuple[tuple[float, ...], float, float]] = []
        self.cancelled: list[float] = []

    def set_value_curve_at_time(
        self,
        values: list[float] | tuple[float, ...],
        time: float,
        duration: float,
    ) -> None:
        self.curves.append((tuple(values), time, duration))

    def cancel_scheduled_values(self, time: float) -> None:
        self.cancelled.append(time)


class _Gain:
    def __init__(self) -> None:
        self.gain = _Param()
        self.connections: list[object] = []
        self.disconnected = False

    def connect(self, destination: object) -> None:
        self.connections.append(destination)

    def disconnect(self) -> None:
        self.disconnected = True


class _Source:
    def __init__(self) -> None:
        self.buffer = None
        self.loop = False
        self.loop_start = 0.0
        self.loop_end = 0.0
        self.onended = None
        self.connections: list[object] = []
        self.disconnected = False
        self.starts: list[tuple[float, float]] = []
        self.stops: list[float | None] = []

    def connect(self, destination: object) -> None:
        self.connections.append(destination)

    def disconnect(self) -> None:
        self.disconnected = True

    def start(self, when: float | None = None, offset: float = 0.0) -> None:
        assert when is not None
        self.starts.append((when, offset))

    def stop(self, when: float | None = None) -> None:
        self.stops.append(when)


class _Buffer:
    length = 4800

    def get_channel_data(self, _channel: int) -> np.ndarray:
        return np.zeros(self.length, dtype="f4")


class _Context:
    def __init__(self) -> None:
        self.current_time = 1.0
        self.sources: list[_Source] = []
        self.gains: list[_Gain] = []
        self.buffer = _Buffer()

    def create_buffer(
        self,
        _channels: int,
        _length: int,
        _sample_rate: int,
    ) -> _Buffer:
        return self.buffer

    def create_gain(self) -> _Gain:
        gain = _Gain()
        self.gains.append(gain)
        return gain

    def create_buffer_source(self) -> _Source:
        source = _Source()
        self.sources.append(source)
        return source


def _library(context: _Context):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio_sfx_transport import (  # noqa: E501
        SfxCueSpec,
        SfxVoiceSpec,
        SfxSampleSpec,
        SfxLibraryLike,
    )

    voice = SfxVoiceSpec(
        track=0,
        sample="tap",
        delay_milliseconds=0,
        release_milliseconds=5,
        release_curve=0,
        release_amount=1,
    )
    return (
        SfxLibraryLike(
            sample_rate=48000,
            cues={1: SfxCueSpec(None, (voice,))},
            buffers={
                "tap": SfxSampleSpec(
                    buffer=context.buffer,
                    frames=4800,
                    loop_start=0,
                    loop_end=0,
                )
            },
        ),
        voice,
    )


def _player(times: list[float]):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio_sfx_transport import (  # noqa: E501
        SfxTimeline,
        create_sfx_player,
    )

    context = _Context()
    library, _ = _library(context)
    timeline = SfxTimeline(
        times=tuple(times),
        cues=(1,) * len(times),
        gains=(1.0,) * len(times),
    )
    return (
        context,
        library,
        create_sfx_player(
            context=context,
            destination=object(),
            library=library,
            timeline=timeline,
        ),
    )


def test_live_cue_player_resumes_loop_phase_without_replaying_tap():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio_sfx_transport import (  # noqa: E501
        SfxCueSpec,
        SfxSampleSpec,
        create_live_cue_player,
    )

    context = _Context()
    library, voice = _library(context)
    library.cues[2] = SfxCueSpec(
        None,
        (
            type(voice)(
                track=voice.track,
                sample="sustain",
                delay_milliseconds=voice.delay_milliseconds,
                release_milliseconds=voice.release_milliseconds,
                release_curve=voice.release_curve,
                release_amount=voice.release_amount,
            ),
        ),
    )
    library.buffers["sustain"] = SfxSampleSpec(
        buffer=context.buffer,
        frames=4800,
        loop_start=480,
        loop_end=2400,
    )
    live = create_live_cue_player(
        context=context,
        destination=object(),
        library=library,
    )
    live.start(0, 1, 1, 1, 0)
    live.start(1, 2, 1, 1, 0)
    context.current_time = 1.12
    live.pause()
    context.current_time = 2
    live.resume()
    live.resume()
    assert len(context.sources) == 3
    assert context.sources[2].loop
    assert context.sources[2].starts[0][1] == pytest.approx(0.04)
    live.pause()
    live.stop(1, 2)
    live.resume()
    assert len(context.sources) == 3


@pytest.mark.parametrize("rate", [1, 0.5, 0.1])
def test_sfx_player_keeps_taps_scheduled_through_output_delay(rate):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio_sfx_transport import (  # noqa: E501
        SfxPosition,
    )

    times = [time * rate for time in (0, 0.2, 0.4, 0.6, 0.8)]
    context, _library_value, sfx = _player(times)
    start = 1.01
    elapsed = 0.0
    while elapsed <= 1.2:
        context.current_time = 1 + elapsed
        audible = context.current_time - 0.4
        output_time = max(start, audible)
        sfx.update(
            SfxPosition(
                phase="playing",
                buffer_seconds=(output_time - start) * rate,
                output_time=output_time,
                playback_rate=rate,
            )
        )
        elapsed += 0.02
    assert len(context.sources) == len(times)
    for source, time in zip(context.sources, times):
        assert source.starts[0][0] == pytest.approx(
            start + time / rate,
            abs=1e-10,
        )
        assert source.starts[0][1] == 0
    sfx.dispose()


def test_sfx_player_skips_expired_taps_after_main_thread_stall():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio_sfx_transport import (  # noqa: E501
        SfxPosition,
    )

    context, _library_value, sfx = _player([0.2, 0.4, 0.6, 0.8])
    sfx.update(
        SfxPosition(
            phase="playing",
            buffer_seconds=0,
            output_time=1.01,
        )
    )
    context.current_time = 1.7
    sfx.update(
        SfxPosition(
            phase="playing",
            buffer_seconds=0.29,
            output_time=1.3,
        )
    )
    assert len(context.sources) == 2
    assert context.sources[0].starts[0][0] == pytest.approx(1.21)
    assert context.sources[1].starts[0][0] == pytest.approx(1.81)
    sfx.dispose()


def test_sfx_release_progress_and_combo_track_match_live_paths():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio_sfx_transport import (  # noqa: E501
        SfxCueSpec,
        SfxComboSpec,
        SfxVoiceSpec,
        SfxLibraryLike,
        combo_tracks,
        release_progress,
    )

    assert release_progress(0, 0.25, 1) == pytest.approx(0.25)
    assert release_progress(0, 0.25, 99) == pytest.approx(0.25)
    voice = SfxVoiceSpec(0, "a", 0, 5, 0, 1)
    library = SfxLibraryLike(
        sample_rate=48000,
        cues={
            7: SfxCueSpec(
                combo=SfxComboSpec(reset=100, wrap=1, initial_microseconds=0),
                voices=(voice, voice, voice),
            )
        },
        buffers={},
    )
    assert combo_tracks(library, [7, 7, 7], [0.0, 0.01, 0.12]) == (0, 1, 0)
