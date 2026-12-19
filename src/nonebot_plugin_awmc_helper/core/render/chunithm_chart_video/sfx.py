"""将 SFX pack 解码为自动播放事件可混音的 PCM 片段。"""

from __future__ import annotations

import io
import json
import wave
import subprocess
from dataclasses import dataclass
from collections.abc import Mapping

import numpy as np

from .pack import Pack
from ...games.chunithm.chart_preview.lxchu_events import (
    LxchuAir,
    LxchuNote,
    LxchuScore,
    LxchuObjectKind,
)
from ...games.chunithm.chart_preview.lxchu_lifecycle import (
    LxchuJudgment,
    LxchuJudgeComponent,
)

MIX_RATE = 48_000

# 上游 `chart/sweep/cues.ts` 的 cue program。空 voices 的父 cue 靠这些子 cue
# 以及脚本停止时点发声；离线器必须沿同一依赖展开，不能把 child 当作近似替换。
_CUE_PROGRAMS: Mapping[int, tuple[tuple[int, ...], int | None]] = {
    44: ((), None),
    46: ((), None),
    47: ((), None),
    48: ((), None),
    54: ((), None),
    57: ((), None),
    58: ((), None),
    60: ((54, 57), 50),
    61: ((), None),
    71: ((), None),
    72: ((), None),
    84: ((), None),
    85: ((), None),
    89: ((), None),
    92: ((47, 54), None),
    95: ((48, 54), None),
    99: ((), None),
    306: ((), None),
    578: ((), None),
}


@dataclass(frozen=True, slots=True)
class SfxEvent:
    """一个绝对时刻的立体声 PCM16 WAV 片段。"""

    time_ms: float
    wav: bytes
    gain: float = 1.0


@dataclass(frozen=True, slots=True)
class SfxCueClip:
    """一个 cue 展开后实际播放的 voice。"""

    delay_ms: float
    wav: bytes
    gain: float = 1.0


class SfxLibrary:
    """按需解码 ``chunithm-sfx.bin`` 中的 FLAC 样本。"""

    def __init__(self, pack: Pack, *, ffmpeg: str = "ffmpeg") -> None:
        if pack.engine != "chunithm-sfx":
            raise ValueError("SFX pack 引擎不匹配")
        self.pack = pack
        self.ffmpeg = ffmpeg
        table = json.loads(pack.read("sfx/voices"))
        cues = table.get("cues")
        if not isinstance(cues, Mapping):
            raise ValueError("SFX voices 缺少 cues")
        self.cues: Mapping[str, Mapping[str, object]] = cues
        self._wav: dict[str, bytes] = {}
        self._sample_meta: dict[str, Mapping[str, object]] = {}
        self._combo_state: dict[int, tuple[int, int]] = {}

    def sample_wav(self, sample_name: str) -> bytes:
        known = self._wav.get(sample_name)
        if known is not None:
            return known
        entry = self.pack.entries.get(sample_name)
        if entry is None or entry.kind != "sample":
            raise ValueError(f"SFX 样本不存在：{sample_name}")
        meta = entry.meta
        frames = meta.get("frames")
        channels = meta.get("channels")
        rate = meta.get("sampleRate")
        if (
            type(frames) is not int
            or type(channels) is not int
            or type(rate) is not int
        ):
            raise ValueError(f"SFX 样本元数据不完整：{sample_name}")
        self._sample_meta[sample_name] = meta
        raw = self.pack.read(sample_name)
        if meta.get("codec") == "flac":
            result = subprocess.run(
                [
                    self.ffmpeg,
                    "-v",
                    "error",
                    "-f",
                    "flac",
                    "-i",
                    "pipe:0",
                    "-f",
                    "s16le",
                    "-acodec",
                    "pcm_s16le",
                    "-ac",
                    str(channels),
                    "-ar",
                    str(MIX_RATE),
                    "pipe:1",
                ],
                input=raw,
                capture_output=True,
                check=True,
            )
            pcm = result.stdout
        elif meta.get("codec") is None:
            pcm = raw
        else:
            raise ValueError(f"不支持的 SFX codec：{meta.get('codec')}")
        expected = frames * channels * 2
        if len(pcm) < expected:
            raise ValueError(f"SFX 样本 PCM 长度不足：{sample_name}")
        pcm = pcm[:expected]
        if channels == 1:
            mono = np.frombuffer(pcm, dtype="<i2")
            pcm = np.repeat(mono[:, None], 2, axis=1).reshape(-1).tobytes()
        elif channels != 2:
            raise ValueError(f"不支持 {channels} 声道 SFX")
        output = io.BytesIO()
        with wave.open(output, "wb") as target:
            target.setnchannels(2)
            target.setsampwidth(2)
            target.setframerate(MIX_RATE)
            target.writeframes(pcm)
        encoded = output.getvalue()
        self._wav[sample_name] = encoded
        return encoded

    def cue_clips(
        self,
        cue_id: int,
        *,
        seconds: float,
        stop_after_ms: float | None = None,
    ) -> tuple[SfxCueClip, ...]:
        """展开一个 cue、子 cue 与 combo voice，返回绝对 delay 的播放片段。"""
        clips: list[SfxCueClip] = []
        self._expand_cue(cue_id, seconds, 0.0, stop_after_ms, clips)
        return tuple(clips)

    def _expand_cue(
        self,
        cue_id: int,
        seconds: float,
        parent_delay_ms: float,
        stop_after_ms: float | None,
        clips: list[SfxCueClip],
    ) -> None:
        children, script_stop_ms = _CUE_PROGRAMS.get(cue_id, ((), None))
        child_stop = script_stop_ms if script_stop_ms is not None else stop_after_ms
        if child_stop is not None:
            child_stop = max(0.0, child_stop - parent_delay_ms)
        cue = self.cues.get(str(cue_id))
        if not isinstance(cue, Mapping):
            return
        voices = cue.get("voices")
        if not isinstance(voices, list):
            voices = []
        selected: list[Mapping[str, object]]
        combo = cue.get("combo")
        if isinstance(combo, Mapping):
            index = self._pick_combo_voice(cue_id, combo, seconds, len(voices))
            selected = [voices[index]] if index < len(voices) else []
        else:
            selected = [voice for voice in voices if isinstance(voice, Mapping)]
        for voice in selected:
            sample = voice.get("sample")
            if not isinstance(sample, str):
                continue
            delay = voice.get("delayMilliseconds", 0)
            if not isinstance(delay, (int, float)):
                continue
            absolute_delay = parent_delay_ms + float(delay)
            if child_stop is not None and absolute_delay >= child_stop:
                continue
            release = voice.get("releaseMilliseconds", 0)
            curve = voice.get("releaseCurve", 0)
            amount = voice.get("releaseAmount", 1)
            if not isinstance(release, (int, float)):
                release = 0
            if type(curve) is not int:
                curve = 0
            if not isinstance(amount, (int, float)):
                amount = 1
            direct = self.sample_wav(sample)
            if child_stop is None:
                data = direct
            else:
                data = self._stopped_wav(
                    sample,
                    direct,
                    play_ms=child_stop - absolute_delay,
                    release_ms=max(5.0, float(release)),
                    release_curve=curve,
                    release_amount=float(amount),
                )
            clips.append(SfxCueClip(absolute_delay, data))
        for child in children:
            self._expand_cue(
                child,
                seconds,
                parent_delay_ms,
                child_stop,
                clips,
            )

    def _pick_combo_voice(
        self,
        cue_id: int,
        combo: Mapping[str, object],
        seconds: float,
        voice_count: int,
    ) -> int:
        """复刻 `pickComboTrack` 的逐次递增、30ms reset 与 wrap 规则。"""
        if voice_count <= 0:
            return 0
        reset = combo.get("reset", 0)
        wrap = combo.get("wrap", 0)
        initial = combo.get("initialMicroseconds", 0)
        if not isinstance(reset, (int, float)) or not isinstance(initial, int):
            return 0
        microseconds = math_round_120(seconds)
        prior_index, prior_us = self._combo_state.get(cue_id, (-1, initial))
        index = prior_index + 1
        if index >= voice_count:
            index = 0 if wrap == 0xFFFF or not isinstance(wrap, int) else wrap
        if microseconds - prior_us > reset * 1000:
            index = 0
        if index < 0 or index >= voice_count:
            index = 0
        self._combo_state[cue_id] = (index, microseconds)
        return index

    def _stopped_wav(
        self,
        sample_name: str,
        data: bytes,
        *,
        play_ms: float,
        release_ms: float,
        release_curve: int,
        release_amount: float,
    ) -> bytes:
        """按 loopStart/End 延长循环样本，并在 stop 后应用 voice release。"""
        meta = self._sample_meta.get(sample_name, {})
        loop_start = meta.get("loopStart", 0)
        loop_end = meta.get("loopEnd", 0)
        return _slice_looped_wav(
            data,
            play_ms=max(0.0, play_ms),
            release_ms=release_ms,
            loop_start=loop_start if type(loop_start) is int else 0,
            loop_end=loop_end if type(loop_end) is int else 0,
            release_curve=release_curve,
            release_amount=release_amount,
        )


def math_round_120(seconds: float) -> int:
    """页面 combo 音选择使用 120 Hz 量化后的微秒。"""
    return round(seconds * 120) * 1_000_000 // 120


def _release_progress(kind: int, control: float, amount: float) -> float:
    """上游 `audio/sfx.ts::releaseProgress` 的同式实现。"""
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
            return ((3 - 2 * x) * (x * a) + (1 - a)) * x
        k = 8 - a * 6
        y = x if x <= 0.5 else 1 - x
        z = (k * (0.5 - y) + 2) * y * y
        return z if x <= 0.5 else 1 - z
    if a <= 1:
        return (2 * x - 3) * x * a + a + x if x > 0.5 else (a + 1 - 2 * a * x) * x
    y = (x - 1) * (4 * x)
    z = y * a
    w = y * 0.5
    return (y - z - a) * w if x <= 0.5 else 1 - (y - a - z) * w


def _slice_looped_wav(
    data: bytes,
    *,
    play_ms: float,
    release_ms: float,
    loop_start: int,
    loop_end: int,
    release_curve: int,
    release_amount: float,
) -> bytes:
    """裁出 stop 前的 PCM，按循环区延长，再对 stop 后段应用 release。"""
    with wave.open(io.BytesIO(data), "rb") as source:
        params = source.getparams()
        pcm = np.frombuffer(
            source.readframes(source.getnframes()),
            dtype="<i2",
        ).reshape(-1, params.nchannels)
    play_frames = max(0, round(play_ms / 1000.0 * params.framerate))
    release_frames = max(0, round(release_ms / 1000.0 * params.framerate))
    total = play_frames + release_frames
    if total <= 0:
        samples = pcm[:0]
    elif loop_end > loop_start and total > pcm.shape[0]:
        prefix = pcm[:loop_end]
        loop = pcm[loop_start:loop_end]
        missing = max(0, total - prefix.shape[0])
        repeats = (missing + loop.shape[0] - 1) // loop.shape[0]
        samples = np.concatenate((prefix, np.tile(loop, (repeats, 1))))[:total]
    else:
        samples = pcm[: min(total, pcm.shape[0])]
        total = samples.shape[0]
    if release_frames > 0 and samples.size:
        start = max(0, total - release_frames)
        count = total - start
        if count > 0:
            control = np.linspace(0.0, 1.0, count, dtype="f4")
            gain = np.array(
                [
                    1.0 - _release_progress(release_curve, float(x), release_amount)
                    for x in control
                ],
                dtype="f4",
            )
            samples = samples.astype("f4")
            samples[start:] *= gain[:, None]
            samples = np.clip(samples, -32768, 32767).astype("<i2")
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setparams(params)
        target.writeframes(samples.astype("<i2").tobytes())
    return output.getvalue()


def cue_for_judgment(note: LxchuNote, judgment: LxchuJudgment) -> tuple[int, ...]:
    """自动播放判定到公开 SFX cue 的映射。

    这里返回上游 `chart/sweep/cues.ts::objectSounds` 启动的顶层 cue；空 voices
    的父 cue 由 :meth:`SfxLibrary.cue_clips` 按脚本继续展开。
    """
    if judgment.component is LxchuJudgeComponent.AIR:
        if judgment.phase != 0:
            return ()
        for attachment in note.attachments:
            if isinstance(attachment, LxchuAir):
                return (
                    (58,)
                    if attachment.direction in {"up", "upright", "upleft"}
                    else (306,)
                )
        return (58,)
    if judgment.component is LxchuJudgeComponent.AIR_HOLD:
        if judgment.phase == 0:
            return (84, 85)
        if judgment.phase == 1:
            return (89,)
        return ()
    if judgment.component is LxchuJudgeComponent.AIR_SLIDE:
        if judgment.phase == 0:
            return (84, 85)
        if judgment.phase == 1:
            return (89,)
        return ()
    if note.kind is LxchuObjectKind.HOLD:
        if judgment.phase == 0:
            return (46, 92) if note.ex_effect else (92,)
        if judgment.phase >= 2:
            return (71,)
        return ()
    if note.kind is LxchuObjectKind.SLIDE:
        if judgment.phase == 0:
            return (46, 95) if note.ex_effect else (95,)
        if judgment.phase >= 2:
            return (72,)
        return ()
    if note.kind is LxchuObjectKind.CRUSH:
        return (578,)
    if note.ex_effect:
        return (46, 60)
    if note.kind is LxchuObjectKind.FLICK:
        return (60, 99)
    if note.kind is LxchuObjectKind.SLA:
        return ()
    return (60,)


def autoplay_sfx(
    score: LxchuScore,
    judgments: tuple[LxchuJudgment, ...],
    library: SfxLibrary,
) -> tuple[SfxEvent, ...]:
    """由确定性判定事件生成整曲离线音效。"""
    events: list[SfxEvent] = []
    tail_by_note: dict[int, float] = {}
    for judgment in judgments:
        if judgment.phase >= 2:
            tail_by_note.setdefault(judgment.note_index, judgment.time_ms)
    for judgment in judgments:
        if judgment.note_index < 0 or judgment.note_index >= len(score.notes):
            continue
        note = score.notes[judgment.note_index]
        stop_after_ms: float | None = None
        long_head = judgment.phase == 0 and (
            note.kind in {LxchuObjectKind.HOLD, LxchuObjectKind.SLIDE}
            or judgment.component
            in {LxchuJudgeComponent.AIR_HOLD, LxchuJudgeComponent.AIR_SLIDE}
        )
        if long_head and (tail := tail_by_note.get(judgment.note_index)) is not None:
            stop_after_ms = max(0.0, tail - judgment.time_ms)
        for cue in cue_for_judgment(note, judgment):
            for clip in library.cue_clips(
                cue,
                seconds=judgment.time_ms / 1000,
                stop_after_ms=stop_after_ms,
            ):
                events.append(
                    SfxEvent(
                        judgment.time_ms + clip.delay_ms,
                        clip.wav,
                        clip.gain,
                    )
                )
    return tuple(events)


__all__ = [
    "MIX_RATE",
    "SfxCueClip",
    "SfxEvent",
    "SfxLibrary",
    "autoplay_sfx",
    "cue_for_judgment",
]
