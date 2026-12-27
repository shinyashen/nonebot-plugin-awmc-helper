"""落雪实时 SFX cue/live player 的 AudioContext 协议状态机。

离线成片使用 ``sfx.py`` 直接计算 PCM；这里移植交互播放所需的调度语义：
lookahead、seeking/jump/pause 重放、循环 voice 的中断恢复、combo 选轨与 release
曲线。所有音频节点都由调用方注入，因此测试与未来 WebAudio 后端共享同一实现。
"""

from __future__ import annotations

import math
from typing import Any, Protocol
from dataclasses import dataclass
from collections.abc import Mapping, Sequence

MIN_RELEASE_MILLISECONDS = 5
RELEASE_POINTS = 64
CUT_SECONDS = 0.01
JUMP_SECONDS = 0.03
DEFAULT_LOOKAHEAD = 0.25
MAX_LATE_SECONDS = 0.05
GUIDE_CUE = 44


class SfxBufferLike(Protocol):
    @property
    def length(self) -> int: ...

    def get_channel_data(self, channel: int) -> Any: ...


class SfxParamLike(Protocol):
    value: float

    def set_value_curve_at_time(
        self,
        values: Sequence[float],
        time: float,
        duration: float,
    ) -> Any: ...

    def cancel_scheduled_values(self, time: float) -> Any: ...


class SfxGainLike(Protocol):
    gain: SfxParamLike

    def connect(self, destination: Any) -> Any: ...

    def disconnect(self) -> Any: ...


class SfxSourceLike(Protocol):
    buffer: Any
    loop: bool
    loop_start: float
    loop_end: float
    onended: Any

    def connect(self, destination: Any) -> Any: ...

    def disconnect(self) -> Any: ...

    def start(self, when: float | None = None, offset: float = 0.0) -> Any: ...

    def stop(self, when: float | None = None) -> Any: ...


class SfxContextLike(Protocol):
    current_time: float

    def create_buffer_source(self) -> SfxSourceLike: ...

    def create_gain(self) -> SfxGainLike: ...


@dataclass(frozen=True, slots=True)
class SfxVoiceSpec:
    track: int
    sample: str
    delay_milliseconds: float
    release_milliseconds: float
    release_curve: int
    release_amount: float


@dataclass(frozen=True, slots=True)
class SfxComboSpec:
    reset: float
    wrap: int
    initial_microseconds: int


@dataclass(frozen=True, slots=True)
class SfxCueSpec:
    combo: SfxComboSpec | None
    voices: tuple[SfxVoiceSpec, ...]


@dataclass(frozen=True, slots=True)
class SfxSampleSpec:
    buffer: SfxBufferLike
    frames: int
    loop_start: int
    loop_end: int


@dataclass(frozen=True, slots=True)
class SfxLibraryLike:
    sample_rate: int
    cues: Mapping[int, SfxCueSpec]
    buffers: Mapping[str, SfxSampleSpec]


@dataclass(frozen=True, slots=True)
class SfxPosition:
    phase: str
    buffer_seconds: float
    output_time: float
    playback_rate: float = 1.0


@dataclass(frozen=True, slots=True)
class SfxTimeline:
    times: tuple[float, ...]
    cues: tuple[int, ...]
    gains: tuple[float, ...]
    stop_rows: tuple[int, ...] = ()
    stop_times: tuple[float, ...] = ()

    @classmethod
    def from_step_cues(
        cls,
        rows: Sequence[Any],
        stops: Sequence[Any] = (),
    ) -> SfxTimeline:
        """把离线 120 Hz ``CueTimeline`` 的 step 行转换成 context 秒。"""
        return cls(
            times=tuple(float(row.step) / 120.0 for row in rows),
            cues=tuple(int(row.cue) for row in rows),
            gains=tuple(float(row.gain) for row in rows),
            stop_rows=tuple(int(stop.row) for stop in stops),
            stop_times=tuple(float(stop.step) / 120.0 for stop in stops),
        )


@dataclass(slots=True)
class _Playing:
    source: SfxSourceLike
    gain: SfxGainLike
    end: float = math.inf
    release_at: float = math.inf


@dataclass(slots=True)
class _LiveTrack:
    playing: _Playing
    begin: float
    voice: SfxVoiceSpec
    offset: float


@dataclass(frozen=True, slots=True)
class _Suspended:
    voice: SfxVoiceSpec
    gain: float
    offset: float
    delay: float


def release_progress(kind: int, control: float, amount: float) -> float:
    """落雪 ``audio/sfx.ts::releaseProgress``。"""
    x = max(0.0, min(1.0, control))
    a = max(0.0, min(2.0, amount))
    if kind == 0:
        return x
    if kind == 1:
        if a > 1:
            x2 = x * x
            return ((a - 1) * x2 + (2 - a)) * x2
        return (x * a + (1 - a)) * x
    if kind == 2:
        if a > 1:
            y = (2 - x) * x
            return ((1 - y) * a + y) * y
        return ((1 - x) * a + 1) * x
    if kind == 3:
        if a <= 1:
            return ((3 - (x + x)) * (x * a) + (1 - a)) * x
        k = 8 - a * 6
        y = x if x <= 0.5 else 1 - x
        z = (k * (0.5 - y) + 2) * (y * y)
        return z if x <= 0.5 else 1 - z
    if a <= 1:
        return (x + x - 3) * (x * a) + a + x if x > 0.5 else (a + 1 - a * 2 * x) * x
    y = (x - 1) * (x * 4)
    z = y * a
    w = y * 0.5
    return (y - z - a) * w if x <= 0.5 else 1 - (y - a - z) * w


def release_curve(kind: int, amount: float) -> tuple[float, ...]:
    return tuple(
        1.0 - release_progress(kind, index / (RELEASE_POINTS - 1), amount)
        for index in range(RELEASE_POINTS)
    )


def _int16(value: int) -> int:
    wrapped = value & 0xFFFF
    return wrapped - 0x10000 if wrapped >= 0x8000 else wrapped


def _pick_combo_track(
    state: dict[int, tuple[int, int]],
    cue: SfxCueSpec,
    cue_id: int,
    seconds: float,
) -> int:
    combo = cue.combo
    if combo is None:
        return -1
    microseconds = round(seconds * 120) * 1_000_000 // 120
    prior_index, prior_microseconds = state.get(
        cue_id,
        (-1, combo.initial_microseconds),
    )
    index = _int16(prior_index + 1)
    if index >= len(cue.voices):
        index = 0 if combo.wrap == 0xFFFF else combo.wrap
    if microseconds - prior_microseconds > combo.reset * 1000:
        index = 0
    if index < 0 or index >= len(cue.voices):
        index = 0
    state[cue_id] = (index, microseconds)
    return index


def combo_tracks(
    library: SfxLibraryLike,
    cues: Sequence[int],
    times: Sequence[float],
) -> tuple[int, ...]:
    picked: list[int] = []
    state: dict[int, tuple[int, int]] = {}
    for row, cue_id in enumerate(cues):
        cue = library.cues.get(cue_id)
        picked.append(
            _pick_combo_track(state, cue, cue_id, times[row])
            if cue is not None and cue.combo is not None
            else -1
        )
    return tuple(picked)


def _cut_voice(voice: _Playing, at: float) -> None:
    if voice.release_at <= at or voice.end <= at:
        return
    voice.gain.gain.cancel_scheduled_values(at)
    base = voice.gain.gain.value
    voice.gain.gain.set_value_curve_at_time(
        tuple(value * base for value in release_curve(0, 1)),
        at,
        CUT_SECONDS,
    )
    voice.source.stop(at + CUT_SECONDS)
    voice.release_at = at
    voice.end = at + CUT_SECONDS


class SfxPlayer:
    def __init__(
        self,
        *,
        context: SfxContextLike,
        destination: Any,
        library: SfxLibraryLike,
        timeline: SfxTimeline,
        lookahead_seconds: float | None = None,
        volume: float = 1.0,
    ) -> None:
        self.context = context
        self.library = library
        self.timeline = timeline
        self.lookahead = (
            DEFAULT_LOOKAHEAD if lookahead_seconds is None else lookahead_seconds
        )
        self.master = context.create_gain()
        self.master.gain.value = volume
        self.master.connect(destination)
        self.count = len(timeline.times)
        self.picked = combo_tracks(library, timeline.cues, timeline.times)
        self.stop_at = [math.inf] * self.count
        for row, time in zip(timeline.stop_rows, timeline.stop_times):
            self.stop_at[row] = time
        self.curves: dict[tuple[int, float], tuple[float, ...]] = {}
        self.cursor = 0
        self.cue_group: str | None = None
        self.offset: float | None = None
        self.playback_rate = 1.0
        self.live: list[_Playing] = []
        self.silent = True
        self.disposed = False

    def _available(self) -> None:
        if self.disposed:
            raise RuntimeError("The cue player is disposed")

    def _silence(self, now: float | None = None) -> None:
        at = self.context.current_time if now is None else now
        for voice in self.live:
            _cut_voice(voice, at)
        self.live = []
        self.silent = True

    def _start(
        self,
        row: int,
        base: float,
        *,
        position: float = -math.inf,
        drop_late: bool = False,
        loops_only: bool = False,
    ) -> None:
        cue_id = self.timeline.cues[row]
        group = "guides" if cue_id == GUIDE_CUE else "judgments"
        if self.cue_group is not None and group != self.cue_group:
            return
        cue = self.library.cues.get(cue_id)
        if cue is None:
            return
        voices = (
            (cue.voices[self.picked[row]],) if self.picked[row] >= 0 else cue.voices
        )
        for voice in voices:
            sample = self.library.buffers.get(voice.sample)
            if sample is None or sample.frames <= 1:
                continue
            sounding = self.timeline.times[row] + voice.delay_milliseconds / 1000.0
            if self.stop_at[row] <= sounding:
                continue
            looping = sample.loop_end > sample.loop_start
            if loops_only and not looping:
                continue
            now = self.context.current_time
            if (
                drop_late
                and not looping
                and base + sounding / self.playback_rate < now - MAX_LATE_SECONDS
            ):
                continue
            playback_position = (
                max(position, (now - base) * self.playback_rate)
                if drop_late
                else position
            )
            offset = 0.0
            if playback_position > sounding:
                if self.stop_at[row] <= playback_position:
                    continue
                offset = (
                    (playback_position - sounding) / self.playback_rate
                ) * self.library.sample_rate
                if looping and offset >= sample.loop_end:
                    offset = sample.loop_start + (
                        (offset - sample.loop_start)
                        % (sample.loop_end - sample.loop_start)
                    )
                elif not looping and offset >= sample.frames:
                    continue
            begin = max(
                now,
                base + max(sounding, playback_position) / self.playback_rate,
            )
            stop = base + self.stop_at[row] / self.playback_rate
            release = max(voice.release_milliseconds, MIN_RELEASE_MILLISECONDS) / 1000.0
            if stop + release <= begin:
                continue
            source = self.context.create_buffer_source()
            source.buffer = sample.buffer
            if looping:
                source.loop = True
                source.loop_start = sample.loop_start / self.library.sample_rate
                source.loop_end = sample.loop_end / self.library.sample_rate
            gain = self.context.create_gain()
            gain.gain.value = self.timeline.gains[row]
            source.connect(gain)
            gain.connect(self.master)
            playing = _Playing(source=source, gain=gain)
            source.start(begin, offset / self.library.sample_rate)
            if stop != math.inf:
                key = (voice.release_curve, voice.release_amount)
                curve = self.curves.setdefault(
                    key,
                    release_curve(
                        voice.release_curve,
                        voice.release_amount,
                    ),
                )
                at = max(stop, begin)
                gain.gain.set_value_curve_at_time(
                    tuple(value * self.timeline.gains[row] for value in curve),
                    at,
                    release,
                )
                source.stop(at + release)
                playing.release_at = at
                playing.end = at + release
            elif not looping:
                playing.end = (
                    begin + (sample.frames - offset) / self.library.sample_rate
                )
                source.stop(playing.end)

            def _ended(
                source: SfxSourceLike = source,
                gain: SfxGainLike = gain,
            ) -> None:
                source.disconnect()
                gain.disconnect()

            source.onended = _ended
            self.live.append(playing)

    def _seek_to(
        self,
        seconds: float,
        base: float | None,
        at: float | None = None,
    ) -> None:
        self._silence(self.context.current_time if at is None else at)
        low = 0
        high = self.count
        while low < high:
            middle = (low + high) // 2
            if self.timeline.times[middle] < seconds:
                low = middle + 1
            else:
                high = middle
        self.cursor = low
        self.offset = base

    def update(
        self,
        position: SfxPosition,
        group: str | None = None,
    ) -> None:
        self._available()
        if self.cue_group != group:
            self.cue_group = group
            self.offset = None
        if position.phase != "playing":
            if not self.silent:
                self._silence()
            self.offset = None
            return
        rate = position.playback_rate
        rate_changed = self.playback_rate != rate
        self.playback_rate = rate
        base = position.output_time - position.buffer_seconds / rate
        if (
            self.offset is None
            or rate_changed
            or abs(base - self.offset) > JUMP_SECONDS
        ):
            self._seek_to(
                position.buffer_seconds,
                base,
                max(self.context.current_time, position.output_time),
            )
            for row in range(self.cursor):
                if self.stop_at[row] > position.buffer_seconds:
                    self._start(
                        row,
                        base,
                        position=position.buffer_seconds,
                        drop_late=True,
                        loops_only=rate_changed,
                    )
        else:
            self.offset = base
        self.silent = False
        now = self.context.current_time
        self.live = [voice for voice in self.live if voice.end > now]
        horizon = (
            position.buffer_seconds
            + (max(0.0, now - position.output_time) + self.lookahead) * rate
        )
        while self.cursor < self.count and self.timeline.times[self.cursor] < horizon:
            row = self.cursor
            self.cursor += 1
            self._start(row, base, drop_late=True)

    def seek(self, seconds: float) -> None:
        self._available()
        self._seek_to(seconds, None)

    def pause(self) -> None:
        self._available()
        self._silence()
        self.offset = None

    def set_volume(self, volume: float) -> None:
        self._available()
        self.master.gain.value = volume

    @property
    def active_voices(self) -> int:
        now = self.context.current_time
        return sum(voice.end > now for voice in self.live)

    def dispose(self) -> None:
        if self.disposed:
            return
        self._silence()
        self.disposed = True
        self.master.disconnect()


class LiveCuePlayer:
    def __init__(
        self,
        *,
        context: SfxContextLike,
        destination: Any,
        library: SfxLibraryLike,
        volume: float = 1.0,
    ) -> None:
        self.context = context
        self.library = library
        self.master = context.create_gain()
        self.master.gain.value = volume
        self.master.connect(destination)
        self.combo: dict[int, tuple[int, int]] = {}
        self.curves: dict[tuple[int, float], tuple[float, ...]] = {}
        self.rows: dict[int, list[_LiveTrack]] = {}
        self.suspended: dict[int, list[_Suspended]] = {}
        self.disposed = False

    def _release(self, playing: _Playing, voice: SfxVoiceSpec, at: float) -> None:
        if playing.release_at <= at:
            return
        key = (voice.release_curve, voice.release_amount)
        curve = self.curves.setdefault(
            key,
            release_curve(voice.release_curve, voice.release_amount),
        )
        length = max(voice.release_milliseconds, MIN_RELEASE_MILLISECONDS) / 1000.0
        gain = playing.gain.gain.value
        playing.gain.gain.cancel_scheduled_values(at)
        playing.gain.gain.set_value_curve_at_time(
            tuple(value * gain for value in curve),
            at,
            length,
        )
        playing.source.stop(at + length)
        playing.release_at = at
        playing.end = min(playing.end, at + length)

    def _start_voice(
        self,
        row: int,
        started: list[_LiveTrack],
        voice: SfxVoiceSpec,
        gain: float,
        begin: float,
        offset: float,
    ) -> None:
        sample = self.library.buffers.get(voice.sample)
        if sample is None or sample.frames <= 1:
            return
        source = self.context.create_buffer_source()
        source.buffer = sample.buffer
        looping = sample.loop_end > sample.loop_start
        if looping:
            source.loop = True
            source.loop_start = sample.loop_start / self.library.sample_rate
            source.loop_end = sample.loop_end / self.library.sample_rate
        node = self.context.create_gain()
        node.gain.value = gain
        source.connect(node)
        node.connect(self.master)
        playing = _Playing(source=source, gain=node)
        source.start(begin, offset)
        if not looping:
            playing.end = begin + sample.frames / self.library.sample_rate
            source.stop(playing.end)

        def _ended(
            source: SfxSourceLike = source,
            node: SfxGainLike = node,
            playing: _Playing = playing,
            started: list[_LiveTrack] = started,
        ) -> None:
            source.disconnect()
            node.disconnect()
            for index, track in enumerate(started):
                if track.playing is playing:
                    started.pop(index)
                    break
            if not started and self.rows.get(row) is started:
                self.rows.pop(row, None)

        source.onended = _ended
        started.append(
            _LiveTrack(
                playing=playing,
                begin=begin,
                voice=voice,
                offset=offset,
            )
        )

    def _cut(self) -> None:
        now = self.context.current_time
        for started in self.rows.values():
            for track in started:
                _cut_voice(track.playing, now)
        self.rows.clear()

    def start(
        self,
        row: int,
        cue_id: int,
        gain: float,
        at: float,
        seconds: float,
    ) -> None:
        if self.disposed:
            return
        cue = self.library.cues.get(cue_id)
        if cue is None:
            return
        pick = (
            _pick_combo_track(self.combo, cue, cue_id, seconds)
            if cue.combo is not None
            else -1
        )
        started: list[_LiveTrack] = []
        onset = max(self.context.current_time, at)
        voices = (cue.voices[pick],) if pick >= 0 else cue.voices
        for voice in voices:
            self._start_voice(
                row,
                started,
                voice,
                gain,
                onset + voice.delay_milliseconds / 1000.0,
                0.0,
            )
        if started:
            self.rows[row] = started

    def stop(self, row: int, at: float) -> None:
        self.suspended.pop(row, None)
        started = self.rows.get(row)
        if started is None:
            return
        when = max(self.context.current_time, at)
        for track in started:
            if track.playing.end <= when:
                continue
            if track.begin >= when:
                track.playing.source.stop(track.begin)
                track.playing.release_at = when
                track.playing.end = track.begin
            else:
                self._release(track.playing, track.voice, when)

    def pause(self) -> None:
        now = self.context.current_time
        for row, tracks in self.rows.items():
            loops: list[_Suspended] = []
            for track in tracks:
                source = track.playing.source
                if not source.loop or track.playing.release_at != math.inf:
                    continue
                elapsed = track.offset + max(0.0, now - track.begin)
                if elapsed < source.loop_end:
                    offset = elapsed
                else:
                    offset = source.loop_start + (
                        (elapsed - source.loop_start)
                        % (source.loop_end - source.loop_start)
                    )
                loops.append(
                    _Suspended(
                        voice=track.voice,
                        gain=track.playing.gain.gain.value,
                        offset=offset,
                        delay=max(0.0, track.begin - now),
                    )
                )
            if loops:
                self.suspended[row] = loops
        self._cut()

    def resume(self) -> None:
        for row, loops in self.suspended.items():
            tracks: list[_LiveTrack] = []
            for loop in loops:
                self._start_voice(
                    row,
                    tracks,
                    loop.voice,
                    loop.gain,
                    self.context.current_time + loop.delay,
                    loop.offset,
                )
            self.rows[row] = tracks
        self.suspended.clear()

    def silence(self) -> None:
        self.combo.clear()
        self.suspended.clear()
        self._cut()

    def set_volume(self, volume: float) -> None:
        self.master.gain.value = volume

    def dispose(self) -> None:
        if self.disposed:
            return
        self.silence()
        self.disposed = True
        self.master.disconnect()


def create_sfx_player(**options: Any) -> SfxPlayer:
    return SfxPlayer(**options)


def create_live_cue_player(**options: Any) -> LiveCuePlayer:
    return LiveCuePlayer(**options)


__all__ = [
    "CUT_SECONDS",
    "DEFAULT_LOOKAHEAD",
    "GUIDE_CUE",
    "JUMP_SECONDS",
    "MIN_RELEASE_MILLISECONDS",
    "RELEASE_POINTS",
    "LiveCuePlayer",
    "SfxBufferLike",
    "SfxComboSpec",
    "SfxContextLike",
    "SfxCueSpec",
    "SfxGainLike",
    "SfxLibraryLike",
    "SfxParamLike",
    "SfxPlayer",
    "SfxPosition",
    "SfxSampleSpec",
    "SfxSourceLike",
    "SfxTimeline",
    "SfxVoiceSpec",
    "combo_tracks",
    "create_live_cue_player",
    "create_sfx_player",
    "release_curve",
    "release_progress",
]
