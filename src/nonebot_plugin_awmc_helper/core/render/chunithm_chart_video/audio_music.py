"""落雪实时音乐 transport 的状态机移植。

这里只模拟 ``audio/music.ts`` 面向 AudioContext 的公开行为，不绑定具体音频
后端。时间推进完全来自 ``get_output_timestamp``；源码节点只负责 start/stop
handoff，因此 Python 后端和测试替身可以逐项复刻同一状态机。
"""

from __future__ import annotations

import math
import time
import asyncio
from typing import Any, Protocol
from dataclasses import dataclass
from collections.abc import Callable

_START_LEAD_FRAMES = 256


class MusicOutputPending(RuntimeError):
    """输出时钟尚未就绪，调用方应在后续帧重试。"""


@dataclass(frozen=True, slots=True)
class AudioTimestamp:
    context_time: float
    performance_time: float


@dataclass(frozen=True, slots=True)
class MusicPosition:
    phase: str
    output_time: float
    performance_time: float
    buffer_seconds: float
    playback_rate: float


@dataclass(frozen=True, slots=True)
class ScheduledMusicPosition:
    buffer_seconds: float
    playback_rate: float
    output_time: float


@dataclass(frozen=True, slots=True)
class MusicPoll:
    position: MusicPosition
    scheduled_position: ScheduledMusicPosition | None
    intended_playing: bool
    requested_seconds: float | None
    transitioning: bool
    needs_frame: bool


@dataclass(frozen=True, slots=True)
class MusicBuffer:
    length: int
    sample_rate: int


class AudioParamLike(Protocol):
    value: float

    def set_value_at_time(self, value: float, time: float) -> Any: ...


class AudioBufferSourceLike(Protocol):
    buffer: Any
    loop: bool
    loop_start: float
    loop_end: float
    channel_interpretation: str
    playback_rate: AudioParamLike
    onended: Callable[[], Any] | None

    def connect(self, destination: Any) -> Any: ...

    def disconnect(self) -> Any: ...

    def start(self, when: float, offset: float) -> Any: ...

    def stop(self, when: float | None = None) -> Any: ...


class MusicContext(Protocol):
    state: str
    current_time: float
    sample_rate: int

    def get_output_timestamp(self) -> AudioTimestamp: ...

    def resume(self) -> Any: ...

    def create_buffer_source(self) -> AudioBufferSourceLike: ...


@dataclass(frozen=True, slots=True)
class _TransportNode:
    voice: int
    at_context_time: float
    offset_frames: float
    playback_rate: float


@dataclass(slots=True)
class _Voice:
    source: AudioBufferSourceLike
    at: float


@dataclass(slots=True)
class _Pending:
    at: float
    next: _TransportNode | None
    held_frame: float


def is_music_output_pending(cause: BaseException | object) -> bool:
    return isinstance(cause, MusicOutputPending)


def read_audio_output_time(
    context: MusicContext,
    performance_time: float,
    sample: AudioTimestamp | None = None,
) -> float | None:
    """返回 DOM 事件时刻可听输出的 context 秒；时钟未就绪时为 None。"""
    sample = sample or context.get_output_timestamp()
    if (
        context.state != "running"
        or not math.isfinite(sample.context_time)
        or sample.context_time < 0
        or not math.isfinite(sample.performance_time)
        or sample.performance_time <= 0
    ):
        return None
    return max(
        0.0,
        min(
            context.current_time,
            sample.context_time + (performance_time - sample.performance_time) / 1000.0,
        ),
    )


def _finite_nonnegative(value: float, what: str = "seconds") -> float:
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{what} must be finite and nonnegative")
    return value


def _validate_rate(value: float) -> float:
    if not math.isfinite(value) or value < 0.1 or value > 1:
        raise ValueError("Playback rate must be between 0.1 and 1")
    return value


class _Transport:
    def __init__(
        self,
        context: MusicContext,
        buffer: MusicBuffer,
        *,
        performance_time: Callable[[], float],
        destination: Any,
    ) -> None:
        self.context = context
        self.buffer = buffer
        self.rate = buffer.sample_rate
        self.frames = buffer.length
        self.duration = self.frames / self.rate
        self.destination = destination
        self.performance_time = performance_time
        self.voices: dict[int, _Voice] = {}
        self.next_voice = 0
        self.current: _TransportNode | None = None
        self.pending: _Pending | None = None
        self.held_frame = 0.0
        self.playback_rate = 1.0
        self.last_time = -math.inf
        self.disposed = False

    def _available(self) -> None:
        if self.disposed:
            raise RuntimeError("Music transport is disposed")

    def _cursor(self, node: _TransportNode, at: float) -> float:
        return min(
            float(self.frames),
            node.offset_frames
            + max(0.0, at - node.at_context_time) * self.rate * node.playback_rate,
        )

    def _ahead(self, at: float) -> None:
        if (
            self.context.state != "running"
            or not math.isfinite(at)
            or at < self.context.current_time
        ):
            raise ValueError(
                "Music events must be scheduled ahead of device processing"
            )

    def _release(self, voice: int, *, stop: bool) -> None:
        entry = self.voices.pop(voice, None)
        if entry is None:
            return
        entry.source.onended = None
        try:
            if stop:
                entry.source.stop()
        finally:
            entry.source.disconnect()
            entry.source.buffer = None

    def _read_output_time(self, sample: AudioTimestamp) -> float:
        if self.context.state != "running":
            raise RuntimeError("Running output clock required")
        value = read_audio_output_time(
            self.context,
            self.performance_time(),
            sample,
        )
        if value is None:
            raise MusicOutputPending("Audible output timestamp is not initialized")
        return value

    def read(self) -> MusicPosition:
        self._available()
        sample = self.context.get_output_timestamp()
        performance_time = self.performance_time()
        value = max(self.last_time, self._read_output_time(sample))
        _finite_nonnegative(value)
        self.last_time = value
        if self.pending is not None and value >= self.pending.at:
            self.current = self.pending.next
            self.held_frame = self.pending.held_frame
            self.pending = None
        if (
            self.current is not None
            and self._cursor(self.current, value) >= self.frames
        ):
            self.current = None
            self.held_frame = float(self.frames)
        if self.current is not None:
            frame = self._cursor(self.current, value)
            phase = "playing"
            playback_rate = self.current.playback_rate
        elif self.pending is not None:
            frame = self.pending.held_frame
            phase = "scheduled"
            playback_rate = self.playback_rate
        elif self.held_frame >= self.frames:
            frame = self.held_frame
            phase = "ended"
            playback_rate = self.playback_rate
        else:
            frame = self.held_frame
            phase = "paused"
            playback_rate = self.playback_rate
        return MusicPosition(
            phase=phase,
            output_time=value,
            performance_time=performance_time,
            buffer_seconds=frame / self.rate,
            playback_rate=playback_rate,
        )

    def scheduled_position(self) -> ScheduledMusicPosition | None:
        if self.pending is None or self.pending.next is None:
            return None
        return ScheduledMusicPosition(
            buffer_seconds=self.pending.held_frame / self.rate,
            playback_rate=self.pending.next.playback_rate,
            output_time=self.pending.at,
        )

    def set_playback_rate(self, value: float) -> None:
        self.playback_rate = value

    def _boundary(self, at: float) -> MusicPosition:
        _finite_nonnegative(at)
        position = self.read()
        if self.pending is not None:
            raise RuntimeError("Previous audible handoff has not completed")
        if at <= position.output_time:
            raise ValueError("Handoff must be ahead of audible output")
        return position

    def _frame_at(self, seconds: float) -> float:
        _finite_nonnegative(seconds)
        if seconds > self.duration:
            raise ValueError("Offset exceeds the music")
        return float(self.frames) if seconds == self.duration else seconds * self.rate

    def _stop(self, node: _TransportNode, at: float) -> None:
        entry = self.voices.get(node.voice)
        if entry is None:
            raise RuntimeError("Current music voice disappeared before its handoff")
        entry.source.stop(at)

    def _start(self, at_context_time: float, offset_frames: float) -> None:
        if (
            not math.isfinite(offset_frames)
            or offset_frames < 0
            or offset_frames >= self.frames
        ):
            raise ValueError("Playable music offset required")
        self._boundary(at_context_time)
        self._ahead(at_context_time)
        node = _TransportNode(
            voice=self.next_voice,
            at_context_time=at_context_time,
            offset_frames=offset_frames,
            playback_rate=self.playback_rate,
        )
        self.next_voice += 1
        source = self.context.create_buffer_source()
        source.buffer = self.buffer
        source.loop = False
        source.playback_rate.value = self.playback_rate
        source.channel_interpretation = "speakers"
        self.voices[node.voice] = _Voice(source=source, at=at_context_time)
        source.onended = lambda: self._release(node.voice, stop=False)
        try:
            source.connect(self.destination)
            source.start(at_context_time, offset_frames / self.rate)
        except BaseException:
            self._release(node.voice, stop=False)
            raise
        if (
            self.current is not None
            and self._cursor(self.current, at_context_time) < self.frames
        ):
            self._stop(self.current, at_context_time)
        self.pending = _Pending(
            at=at_context_time,
            next=node,
            held_frame=offset_frames,
        )

    def change_rate(self, at: float) -> bool:
        self._boundary(at)
        self._ahead(at)
        if self.current is None:
            raise RuntimeError("Rate handoff requires an active source")
        frame = self._cursor(self.current, at)
        entry = self.voices.get(self.current.voice)
        if frame >= self.frames:
            return False
        if entry is None:
            raise RuntimeError("Active music source is missing")
        entry.source.playback_rate.set_value_at_time(self.playback_rate, at)
        self.pending = _Pending(
            at=at,
            next=_TransportNode(
                voice=self.current.voice,
                at_context_time=at,
                offset_frames=frame,
                playback_rate=self.playback_rate,
            ),
            held_frame=frame,
        )
        return True

    def seek(self, at_context_time: float, seconds: float) -> None:
        self._available()
        self._start(at_context_time, self._frame_at(seconds))

    def replay(self, at_context_time: float) -> None:
        self._available()
        self._start(at_context_time, 0.0)

    def resume(self, at_context_time: float) -> None:
        self._available()
        if self.read().phase != "paused":
            raise RuntimeError("Resume requires an audible paused boundary")
        self._start(at_context_time, self.held_frame)

    def pause(self, at_context_time: float) -> None:
        self._available()
        self._boundary(at_context_time)
        if self.current is None:
            raise RuntimeError("Pause requires an active music source")
        at = self._cursor(self.current, at_context_time)
        if at < self.frames:
            self._stop(self.current, at_context_time)
        self.pending = _Pending(
            at=at_context_time,
            next=None,
            held_frame=at,
        )

    def seek_paused(self, seconds: float) -> None:
        self._available()
        at = self._frame_at(seconds)
        phase = self.read().phase
        if phase not in {"paused", "ended"}:
            raise RuntimeError("Paused seek requires no active or pending source")
        self.held_frame = at

    def dispose(self) -> None:
        if self.disposed:
            return
        self.disposed = True
        for voice in tuple(self.voices):
            self._release(voice, stop=True)


class MusicPlayer:
    def __init__(
        self,
        *,
        context: MusicContext,
        buffer: MusicBuffer,
        initial_seconds: float,
        schedule_lead_seconds: float,
        playback_rate: float = 1.0,
        destination: Any = None,
        performance_time: Callable[[], float] | None = None,
        signal: Any = None,
    ) -> None:
        if buffer.length <= 0 or buffer.sample_rate != context.sample_rate:
            raise ValueError(
                "Nonempty music decoded at the context's sample rate required"
            )
        if not math.isfinite(schedule_lead_seconds) or schedule_lead_seconds <= 0:
            raise ValueError("Positive scheduling lead required")
        if signal is not None and getattr(signal, "aborted", False):
            raise RuntimeError("Music player operation was aborted")
        self._context = context
        self._buffer = buffer
        self._schedule_lead = schedule_lead_seconds
        self._performance_time = performance_time or (
            lambda: time.perf_counter() * 1000.0
        )
        self._transport = _Transport(
            context,
            buffer,
            performance_time=self._performance_time,
            destination=(
                destination
                if destination is not None
                else getattr(context, "destination", context)
            ),
        )
        self._playback_rate = _validate_rate(playback_rate)
        self._transport.set_playback_rate(self._playback_rate)
        self._intended_playing = False
        self._requested_seconds: float | None = None
        self._requested_replay = False
        self._pending_until: float | None = None
        self._pending_seek: tuple[float, bool] | None = None
        self._paused_seek: tuple[float, bool] | None = None
        self._activation: asyncio.Task[None] | None = None
        self._disposed = False
        self._signal = signal
        if signal is not None and hasattr(signal, "add_listener"):
            signal.add_listener(self.dispose)
        if initial_seconds != 0:
            self.seek(initial_seconds)

    @property
    def duration_seconds(self) -> float:
        return self._transport.duration

    def _available(self) -> None:
        if self._disposed:
            raise RuntimeError("Music player disposed")

    def _target(self, seconds: float) -> float:
        if (
            not math.isfinite(seconds)
            or seconds < 0
            or seconds > self._transport.duration
        ):
            raise ValueError("Music target must lie within the music")
        return seconds

    def _set_playing(self, value: bool) -> None:
        self._intended_playing = value
        if value:
            self._paused_seek = None
        elif self._requested_seconds is None and self._pending_seek is not None:
            self._paused_seek = self._pending_seek

    async def _wait_for_output(self) -> None:
        if self._context.state == "closed":
            raise RuntimeError("AudioContext is closed")
        while True:
            self._available()
            state = self._context.state
            if state != "running":
                result = self._context.resume()
                if asyncio.iscoroutine(result):
                    await result
            if self._context.state != "running":
                raise RuntimeError(
                    "Audio output interrupted before its clock became ready"
                )
            if (
                read_audio_output_time(
                    self._context,
                    self._performance_time(),
                    self._context.get_output_timestamp(),
                )
                is not None
            ):
                return
            await asyncio.sleep(0)

    async def activate(self) -> None:
        self._available()
        if self._activation is None:
            self._activation = asyncio.create_task(self._activate_once())
        await self._activation

    async def _activate_once(self) -> None:
        try:
            await self._wait_for_output()
        except BaseException:
            self.dispose()
            raise
        finally:
            self._activation = None

    def play(self) -> None:
        self._available()
        self._set_playing(True)

    def pause(self) -> None:
        self._available()
        self._set_playing(False)
        if self._context.state == "running" and self._pending_until is None:
            position = self._transport.read()
            if position.phase == "playing":
                at = max(
                    self._context.current_time,
                    position.output_time + 1.0 / self._context.sample_rate,
                )
                self._transport.pause(at)
                self._pending_until = at

    def seek(self, seconds: float) -> None:
        self._available()
        target = self._target(seconds)
        self._requested_seconds = target
        self._requested_replay = False
        self._paused_seek = None
        if target == self._transport.duration:
            self._intended_playing = False

    def replay(self) -> None:
        self._available()
        self._requested_seconds = 0.0
        self._requested_replay = True
        self._set_playing(True)

    def set_playback_rate(self, rate: float) -> None:
        self._available()
        self._playback_rate = _validate_rate(rate)

    def poll(self) -> MusicPoll:
        self._available()
        if self._context.state != "running":
            raise RuntimeError("Running audio context required")
        position = self._transport.read()
        if (
            self._pending_until is not None
            and position.output_time >= self._pending_until
        ):
            self._pending_until = None
            self._pending_seek = None
        if self._pending_until is None:
            if position.phase == "scheduled":
                raise RuntimeError("Music transport changed outside its player")
            at = max(
                self._context.current_time
                + (
                    self._schedule_lead
                    if position.phase == "playing"
                    else min(
                        self._schedule_lead,
                        _START_LEAD_FRAMES / self._context.sample_rate,
                    )
                ),
                position.output_time + 1.0 / self._context.sample_rate,
            )
            stop_at = max(
                self._context.current_time,
                position.output_time + 1.0 / self._context.sample_rate,
            )
            self._transport.set_playback_rate(self._playback_rate)
            seek_target = (
                self._requested_seconds
                if self._requested_seconds is not None
                else self._paused_seek[0]
                if self._paused_seek is not None
                else None
            )
            if seek_target is not None:
                if self._intended_playing:
                    if self._requested_replay:
                        self._transport.replay(at)
                    else:
                        self._transport.seek(at, seek_target)
                    self._pending_until = at
                    self._pending_seek = (seek_target, self._requested_replay)
                    self._requested_seconds = None
                    self._requested_replay = False
                elif position.phase == "playing":
                    self._transport.pause(stop_at)
                    self._pending_until = stop_at
                else:
                    self._transport.seek_paused(seek_target)
                    self._requested_seconds = None
                    if self._paused_seek is not None:
                        self._requested_replay = (
                            self._requested_replay or self._paused_seek[1]
                        )
                    self._paused_seek = None
            elif self._intended_playing and position.phase != "playing":
                if self._requested_replay:
                    self._transport.replay(at)
                    self._pending_until = at
                    self._requested_replay = False
                elif position.phase == "ended":
                    self._intended_playing = False
                else:
                    self._transport.resume(at)
                    self._pending_until = at
            elif not self._intended_playing and position.phase == "playing":
                self._transport.pause(stop_at)
                self._pending_until = stop_at
            elif (
                position.phase == "playing"
                and position.playback_rate != self._playback_rate
            ):
                if self._transport.change_rate(at):
                    self._pending_until = at
            position = self._transport.read()
        requested = self._requested_seconds
        if requested is None and self._paused_seek is not None:
            requested = self._paused_seek[0]
        if requested is None and self._pending_seek is not None:
            requested = self._pending_seek[0]
        return MusicPoll(
            position=position,
            scheduled_position=self._transport.scheduled_position(),
            intended_playing=self._intended_playing,
            requested_seconds=requested,
            transitioning=self._pending_until is not None,
            needs_frame=(
                self._pending_until is not None
                or self._requested_seconds is not None
                or self._paused_seek is not None
                or position.phase == "playing"
            ),
        )

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        if self._activation is not None:
            self._activation.cancel()
        if self._signal is not None and hasattr(self._signal, "remove_listener"):
            self._signal.remove_listener(self.dispose)
        self._transport.dispose()


def create_music_player(**options: Any) -> MusicPlayer:
    """与上游同名工厂的 Python 入口。"""
    return MusicPlayer(**options)


__all__ = [
    "AudioTimestamp",
    "MusicBuffer",
    "MusicContext",
    "MusicOutputPending",
    "MusicPlayer",
    "MusicPoll",
    "MusicPosition",
    "ScheduledMusicPosition",
    "create_music_player",
    "is_music_output_pending",
    "read_audio_output_time",
]
