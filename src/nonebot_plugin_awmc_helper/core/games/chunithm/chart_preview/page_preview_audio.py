"""落雪页面 ``runtime/audio.ts`` 的纯 Python 音频适配。

音乐 transport 直接复用 ``audio_music.MusicPlayer``；``AudioContext``、SFX 播放器和
音乐解码结果均由调用方注入，不依赖浏览器全局对象。
"""

from __future__ import annotations

import inspect
from typing import Any
from dataclasses import dataclass
from collections.abc import Callable, Awaitable

from ....render.chunithm_chart_video.audio_music import (
    MusicPoll,
    MusicBuffer,
    MusicPlayer,
    MusicPosition,
    ScheduledMusicPosition,
)
from ....render.chunithm_chart_video.audio_sfx_transport import (
    SfxPosition,
)

MUSIC_PADDING_SECONDS = 2.0
SCHEDULE_LEAD_SECONDS = 0.05
LIVE_SOUND_LATENCY_LIMIT_MS = 100.0
_START_LEAD_FRAMES = 256


def _attr(value: Any, *names: str, default: Any = None) -> Any:
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


async def _await_disposer(awaitable: Awaitable[Any]) -> None:
    await awaitable


@dataclass(slots=True)
class PreviewAudioOptions:
    context: Any
    buffer: MusicBuffer | Any
    music_duration: float
    initial_seconds: float
    playback_speed: float = 1.0
    music_offset_ms: float = 0.0
    sound_offset_ms: float = 0.0
    music_volume: float = 0.8
    sound_volume: float = 0.6
    sfx: Any = None
    set_live_sounds_muted: Callable[[bool], None] | None = None
    signal: Any = None
    performance_time: Callable[[], float] | None = None
    schedule_lead_seconds: float = SCHEDULE_LEAD_SECONDS
    live_cues: Any = None


class PreviewMusic:
    def __init__(self, owner: "PreviewAudio", player: MusicPlayer) -> None:
        self._owner = owner
        self._player = player

    @property
    def duration_seconds(self) -> float:
        return self._owner._music_duration + max(
            0.0,
            self._owner.music_offset,
        )

    async def activate(self) -> None:
        result = self._player.activate()
        if inspect.isawaitable(result):
            await result

    def play(self) -> None:
        self._player.play()

    def pause(self) -> None:
        self._player.pause()

    def seek(self, seconds: float) -> None:
        self._player.seek(self._owner.music_seconds(seconds))

    def set_playback_rate(self, rate: float) -> None:
        self._player.set_playback_rate(rate)

    def poll(self) -> MusicPoll:
        state = self._player.poll()
        position = state.position
        scheduled = state.scheduled_position
        return MusicPoll(
            position=MusicPosition(
                phase=position.phase,
                output_time=position.output_time,
                performance_time=position.performance_time,
                buffer_seconds=self._owner.chart_seconds(position.buffer_seconds),
                playback_rate=position.playback_rate,
            ),
            scheduled_position=(
                ScheduledMusicPosition(
                    buffer_seconds=self._owner.chart_seconds(scheduled.buffer_seconds),
                    playback_rate=scheduled.playback_rate,
                    output_time=scheduled.output_time,
                )
                if scheduled is not None
                else None
            ),
            intended_playing=state.intended_playing,
            requested_seconds=(
                None
                if state.requested_seconds is None
                else self._owner.chart_seconds(state.requested_seconds)
            ),
            transitioning=state.transitioning,
            needs_frame=state.needs_frame,
        )


@dataclass(slots=True)
class _LiveSounds:
    owner: "PreviewAudio"

    def start(
        self,
        row: int,
        cue: int,
        gain: float,
        seconds: float,
    ) -> None:
        cues = self.owner._live_cues
        if cues is not None and callable(getattr(cues, "start", None)):
            cues.start(
                row,
                cue,
                gain,
                self.owner.context_time(seconds),
                seconds,
            )

    def stop(self, row: int, seconds: float) -> None:
        cues = self.owner._live_cues
        if cues is not None and callable(getattr(cues, "stop", None)):
            cues.stop(row, self.owner.context_time(seconds))

    def silence(self) -> None:
        cues = self.owner._live_cues
        if cues is not None and callable(getattr(cues, "silence", None)):
            cues.silence()


class PreviewAudio:
    def __init__(self, options: PreviewAudioOptions) -> None:
        self._options = options
        self._context = options.context
        self._music_duration = float(options.music_duration)
        self.music_offset = float(options.music_offset_ms) / 1000.0
        self.sound_offset = float(options.sound_offset_ms) / 1000.0
        self.playback_speed = float(options.playback_speed)
        self._disposed = False
        self._timeline: Any = None
        self._sfx = options.sfx
        self._live_cues = options.live_cues
        self._clock = {"output_time": 0.0, "seconds": 0.0, "rate": 1.0}
        self._player = MusicPlayer(
            context=options.context,
            buffer=_music_buffer(options.buffer),
            initial_seconds=self.music_seconds(
                min(
                    options.initial_seconds,
                    self._music_duration + max(0.0, self.music_offset),
                )
            ),
            playback_rate=self.playback_speed,
            schedule_lead_seconds=options.schedule_lead_seconds,
            signal=options.signal,
            performance_time=options.performance_time,
        )
        self._music = PreviewMusic(self, self._player)
        self.live_sounds = _LiveSounds(self)
        self._calibration: Callable[..., Any] | None = None

    @property
    def ready(self) -> Any:
        async def resolve() -> PreviewMusic:
            return self._music

        return resolve()

    @property
    def running(self) -> bool:
        return _attr(self._context, "state", default="running") == "running"

    def music_seconds(self, chart_seconds: float) -> float:
        return chart_seconds + MUSIC_PADDING_SECONDS - self.music_offset

    def chart_seconds(self, buffer_seconds: float) -> float:
        return buffer_seconds - MUSIC_PADDING_SECONDS + self.music_offset

    def context_time(self, seconds: float) -> float:
        return (
            self._clock["output_time"]
            + (seconds - self._clock["seconds"]) / self._clock["rate"]
        )

    async def connect_sfx(self, timeline: Any) -> None:
        self._timeline = timeline
        connector = _attr(self._options.sfx, "replace_timeline")
        if callable(connector):
            result = connector(timeline)
            if inspect.isawaitable(result):
                await result

    def replace_sfx(self, timeline: Any) -> None:
        self._timeline = timeline
        replacer = _attr(self._options.sfx, "replace")
        if callable(replacer):
            replacer(timeline)

    def update_sfx(
        self,
        state: MusicPoll,
        play_timing: float,
        play_mode: bool,
    ) -> None:
        if not state.intended_playing:
            position = MusicPosition(
                phase="paused",
                output_time=state.position.output_time,
                performance_time=state.position.performance_time,
                buffer_seconds=state.position.buffer_seconds,
                playback_rate=state.position.playback_rate,
            )
        elif state.scheduled_position is not None:
            position = MusicPosition(
                phase="playing",
                output_time=state.scheduled_position.output_time,
                performance_time=state.position.performance_time,
                buffer_seconds=state.scheduled_position.buffer_seconds,
                playback_rate=state.scheduled_position.playback_rate,
            )
        else:
            position = state.position
        if self._sfx is not None:
            self._sfx.update(
                SfxPosition(
                    phase=position.phase,
                    buffer_seconds=(
                        position.buffer_seconds - play_timing - self.sound_offset
                    ),
                    output_time=position.output_time,
                    playback_rate=position.playback_rate,
                ),
                "guides" if play_mode else "judgments",
            )
        self._clock = {
            "output_time": state.position.output_time,
            "seconds": (
                state.position.buffer_seconds - play_timing - self.sound_offset
            ),
            "rate": state.position.playback_rate or 1.0,
        }

    def pause_sfx(self) -> None:
        if self._sfx is not None and callable(getattr(self._sfx, "pause", None)):
            self._sfx.pause()
        if self._live_cues is not None and callable(
            getattr(self._live_cues, "pause", None)
        ):
            self._live_cues.pause()

    def set_offsets(
        self,
        next_music_ms: float,
        next_sound_ms: float,
        seconds: float,
    ) -> None:
        next_music = float(next_music_ms) / 1000.0
        next_sound = float(next_sound_ms) / 1000.0
        if next_music == self.music_offset and next_sound == self.sound_offset:
            return
        changed_music = next_music != self.music_offset
        self.music_offset = next_music
        self.sound_offset = next_sound
        if self._sfx is not None and callable(getattr(self._sfx, "pause", None)):
            self._sfx.pause()
        if changed_music:
            end = (
                self._player.duration_seconds
                - MUSIC_PADDING_SECONDS * 2
                + max(0.0, self.music_offset)
            )
            self._player.seek(self.music_seconds(min(seconds, end)))

    def set_volume(self, music: float, sound: float) -> None:
        gain = _attr(self._options.context, "music_gain")
        if gain is not None and hasattr(gain, "gain"):
            target = getattr(gain.gain, "set_target_at_time", None)
            if callable(target):
                target(
                    music,
                    _attr(self._options.context, "current_time", default=0.0),
                    0.01,
                )
        sound_gain = _attr(self._options.context, "sound_gain")
        if sound_gain is not None and hasattr(sound_gain, "gain"):
            target = getattr(sound_gain.gain, "set_target_at_time", None)
            if callable(target):
                target(
                    sound,
                    _attr(self._options.context, "current_time", default=0.0),
                    0.01,
                )

    async def start_music_calibration(
        self,
        signal: Any,
        on_progress: Callable[[Any], Any],
        mode: str = "measure",
    ) -> Callable[[float], None]:
        if self._calibration is None:
            raise RuntimeError("Music calibration is not configured")
        result = self._calibration(signal, on_progress, mode)
        if inspect.isawaitable(result):
            return await result
        return result

    def set_live_sounds_muted(self, muted: bool) -> None:
        if self._options.set_live_sounds_muted is not None:
            self._options.set_live_sounds_muted(muted)
        if muted:
            self.live_sounds.silence()

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        for item in (self._sfx, self._live_cues):
            if item is not None and callable(getattr(item, "dispose", None)):
                item.dispose()
        self._player.dispose()
        close = _attr(self._context, "close")
        if callable(close):
            result = close()
            if inspect.isawaitable(result):
                # 同步 dispose 无法等待浏览器关闭；由事件循环清理任务。
                import asyncio

                try:
                    if inspect.iscoroutine(result):
                        asyncio.get_running_loop().create_task(result)
                    else:
                        asyncio.get_running_loop().create_task(_await_disposer(result))
                except RuntimeError:
                    pass


def _music_buffer(value: Any) -> MusicBuffer:
    if isinstance(value, MusicBuffer):
        return value
    return MusicBuffer(
        length=int(_attr(value, "length")),
        sample_rate=int(_attr(value, "sample_rate", "sampleRate")),
    )


def create_preview_audio(options: PreviewAudioOptions) -> PreviewAudio:
    return PreviewAudio(options)


__all__ = [
    "MUSIC_PADDING_SECONDS",
    "PreviewAudio",
    "PreviewAudioOptions",
    "PreviewMusic",
    "create_preview_audio",
]
