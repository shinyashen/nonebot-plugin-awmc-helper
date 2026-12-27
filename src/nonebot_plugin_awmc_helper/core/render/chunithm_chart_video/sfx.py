"""将 SFX pack 解码为自动播放事件可混音的 PCM 片段。"""

from __future__ import annotations

import io
import json
import wave
import subprocess
from typing import Any
from dataclasses import dataclass
from collections.abc import Mapping, MutableMapping

import numpy as np

from .pack import Pack
from .sfx_schedule import build_cue_timeline
from ...games.chunithm.chart_preview.lxchu_events import (
    LxchuAir,
    LxchuNote,
    LxchuScore,
    LxchuObjectKind,
)
from ...games.chunithm.chart_preview.lxchu_lifecycle import (
    LxchuJudgment,
    LxchuLifecycle,
    LxchuJudgeComponent,
)

MIX_RATE = 48_000
RELEASE_POINTS = 64
_PCM_SCALE = np.float32(32768.0)
_WAV_SCALE = np.float32(32767.0)
_SQRT_HALF = np.float32(np.sqrt(np.float32(0.5)))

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
    samples: np.ndarray | None = None
    samples_gain: float = 1.0


@dataclass(frozen=True, slots=True)
class SfxCueClip:
    """一个 cue 展开后实际播放的 voice。"""

    delay_ms: float
    wav: bytes
    gain: float = 1.0


@dataclass(frozen=True, slots=True)
class SfxVoiceTrack:
    """一个 cue 实际选中的样本及其停止/循环参数。"""

    sample: str
    delay_ms: float
    release_ms: float
    release_curve: int
    release_amount: float


def _flac_streaminfo(data: bytes) -> tuple[int, int, int] | None:
    """读取 FLAC STREAMINFO 的源采样率、声道数与非负总帧数。"""
    if len(data) < 8 or data[:4] != b"fLaC":
        return None
    position = 4
    while position + 4 <= len(data):
        header = data[position]
        block_type = header & 0x7F
        is_last = bool(header & 0x80)
        length = int.from_bytes(data[position + 1 : position + 4], "big")
        position += 4
        if position + length > len(data):
            return None
        if block_type == 0:
            if length != 34:
                return None
            streaminfo = data[position : position + 34]
            rate = (
                (streaminfo[10] << 12) | (streaminfo[11] << 4) | (streaminfo[12] >> 4)
            )
            channels = ((streaminfo[12] >> 1) & 0x07) + 1
            total_frames = ((streaminfo[13] & 0x0F) << 32) | int.from_bytes(
                streaminfo[14:18], "big"
            )
            if rate <= 0:
                return None
            return rate, channels, total_frames
        position += length
        if is_last:
            break
    return None


def _decode_flac_s16le(data: bytes, ffmpeg: str) -> bytes:
    """按 FLAC 自身的采样率与声道布局解码为交错 PCM16。"""
    result = subprocess.run(
        [
            ffmpeg,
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
            "pipe:1",
        ],
        input=data,
        capture_output=True,
        check=True,
    )
    return result.stdout


def _decode_flac_f32le(data: bytes, ffmpeg: str) -> bytes:
    """保留 FLAC 原始动态范围解码为 binary32 声道数据。"""
    result = subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "flac",
            "-i",
            "pipe:0",
            "-f",
            "f32le",
            "-acodec",
            "pcm_f32le",
            "pipe:1",
        ],
        input=data,
        capture_output=True,
        check=True,
    )
    return result.stdout


def _resample_s16le(
    pcm: bytes,
    *,
    rate: int,
    channels: int,
    ffmpeg: str,
) -> bytes:
    """把交错 PCM16 从样本采样率精确重采样到页面 AudioContext 的 48 kHz。"""
    if not pcm or rate == MIX_RATE:
        return pcm
    result = subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "s16le",
            "-ar",
            str(rate),
            "-ac",
            str(channels),
            "-i",
            "pipe:0",
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "-ar",
            str(MIX_RATE),
            "-ac",
            str(channels),
            "pipe:1",
        ],
        input=pcm,
        capture_output=True,
        check=True,
    )
    resampled = result.stdout
    frame_bytes = channels * 2
    if not resampled or len(resampled) % frame_bytes:
        raise ValueError("SFX 重采样结果不是完整的 PCM16 帧")
    return resampled


def _resample_f32le(
    pcm: bytes,
    *,
    rate: int,
    channels: int,
    ffmpeg: str,
) -> bytes:
    """把 binary32 样本从源采样率重采样到 48 kHz。"""
    if not pcm or rate == MIX_RATE:
        return pcm
    result = subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-f",
            "f32le",
            "-ar",
            str(rate),
            "-ac",
            str(channels),
            "-i",
            "pipe:0",
            "-f",
            "f32le",
            "-acodec",
            "pcm_f32le",
            "-ar",
            str(MIX_RATE),
            "-ac",
            str(channels),
            "pipe:1",
        ],
        input=pcm,
        capture_output=True,
        check=True,
    )
    resampled = result.stdout
    frame_bytes = channels * 4
    if not resampled or len(resampled) % frame_bytes:
        raise ValueError("SFX 重采样结果不是完整的 binary32 帧")
    return resampled


def _speakers_downmix_s16le(pcm: bytes, channels: int) -> tuple[bytes, float]:
    """按 Web Audio ``channelInterpretation=speakers`` 下混为立体声 PCM16。

    Web Audio 明确定义了 quad（4）与 5.1（6）的扬声器下混；其余未定义的
    声道布局按规范的 discrete fallback 保留前两声道并丢弃后续声道。
    返回的第二个值是补偿 gain；5.1 下混越过 [-1, 1] 时先缩放到 PCM16 可存
    范围，再由事件 gain 无损还原，避免在行 gain / 全局 sfx gain 之前提前削顶。
    """
    frame_bytes = channels * 2
    if len(pcm) % frame_bytes:
        raise ValueError("SFX PCM16 数据不是完整帧")
    samples = np.frombuffer(pcm, dtype="<i2").reshape(-1, channels)
    if channels == 1:
        stereo = np.repeat(samples, 2, axis=1)
        return np.ascontiguousarray(stereo).astype("<i2").tobytes(), 1.0
    if channels == 2:
        return pcm, 1.0
    if channels not in {4, 6}:
        return np.ascontiguousarray(samples[:, :2]).astype("<i2").tobytes(), 1.0

    normalized = samples.astype(np.float32) / _PCM_SCALE
    if channels == 4:
        left = normalized[:, 0] * np.float32(0.5)
        left = left + normalized[:, 2] * np.float32(0.5)
        right = normalized[:, 1] * np.float32(0.5)
        right = right + normalized[:, 3] * np.float32(0.5)
    else:
        # 5.1：L, R, C, LFE, SL, SR；LFE 不进入立体声下混。
        left = normalized[:, 0] + normalized[:, 2] * _SQRT_HALF
        left = left + normalized[:, 4] * _SQRT_HALF
        right = normalized[:, 1] + normalized[:, 2] * _SQRT_HALF
        right = right + normalized[:, 5] * _SQRT_HALF
    stereo = np.stack((left, right), axis=1)
    gain = max(1.0, float(np.max(np.abs(stereo))) if stereo.size else 0.0)
    if gain > 1.0:
        stereo = stereo / np.float32(gain)
    pcm16 = (stereo * _WAV_SCALE).astype("<i2")
    return np.ascontiguousarray(pcm16).tobytes(), gain


def _speakers_downmix_f32le(pcm: bytes, channels: int) -> np.ndarray:
    """按 Web Audio speaker/discrete 规则下混为 binary32 立体声。"""
    frame_bytes = channels * 4
    if len(pcm) % frame_bytes:
        raise ValueError("SFX binary32 数据不是完整帧")
    samples = np.frombuffer(pcm, dtype="<f4").reshape(-1, channels)
    if channels == 1:
        return np.ascontiguousarray(np.repeat(samples, 2, axis=1), dtype="f4")
    if channels == 2:
        return np.ascontiguousarray(samples, dtype="f4")
    if channels not in {4, 6}:
        return np.ascontiguousarray(samples[:, :2], dtype="f4")
    if channels == 4:
        left = samples[:, 0] * np.float32(0.5) + samples[:, 2] * np.float32(0.5)
        right = samples[:, 1] * np.float32(0.5) + samples[:, 3] * np.float32(0.5)
    else:
        left = samples[:, 0] + samples[:, 2] * _SQRT_HALF
        left = left + samples[:, 4] * _SQRT_HALF
        right = samples[:, 1] + samples[:, 2] * _SQRT_HALF
        right = right + samples[:, 5] * _SQRT_HALF
    return np.ascontiguousarray(np.stack((left, right), axis=1), dtype="f4")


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
        self._samples: dict[str, np.ndarray] = {}
        self._sample_gain: dict[str, float] = {}
        self._sample_meta: dict[str, Mapping[str, object]] = {}
        self._combo_state: dict[int, tuple[int, int]] = {}

    def sample_gain(self, sample_name: str) -> float:
        """返回下混时为避免 PCM16 提前削顶而移出的线性增益。"""
        return getattr(self, "_sample_gain", {}).get(sample_name, 1.0)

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
            or frames < 0
            or channels <= 0
            or rate <= 0
        ):
            raise ValueError(f"SFX 样本元数据不完整：{sample_name}")
        raw = self.pack.read(sample_name)
        decoded_rate = rate
        if meta.get("codec") == "flac":
            streaminfo = _flac_streaminfo(raw)
            if streaminfo is not None:
                source_rate, source_channels, source_frames = streaminfo
                if (
                    source_rate != rate
                    or source_channels != channels
                    or (source_frames > 0 and source_frames != frames)
                ):
                    raise ValueError(
                        f"SFX FLAC 元数据与 STREAMINFO 不一致：{sample_name}"
                        f"（{source_rate}Hz/{source_channels}ch/{source_frames}f"
                        f" != {rate}Hz/{channels}ch/{frames}f）"
                    )
                decoded_rate = source_rate
            pcm = _decode_flac_s16le(raw, self.ffmpeg)
        elif meta.get("codec") is None:
            pcm = raw
        else:
            raise ValueError(f"不支持的 SFX codec：{meta.get('codec')}")
        expected = frames * channels * 2
        if len(pcm) != expected:
            raise ValueError(
                f"SFX 样本 PCM 长度与元数据不一致：{sample_name}"
                f"（{len(pcm)} != {expected}）"
            )
        pcm = _resample_s16le(
            pcm,
            rate=decoded_rate,
            channels=channels,
            ffmpeg=self.ffmpeg,
        )
        normalized_meta = dict(meta)
        if decoded_rate != MIX_RATE:
            scale = MIX_RATE / decoded_rate
            for key in ("loopStart", "loopEnd"):
                value = normalized_meta.get(key)
                if type(value) is int:
                    normalized_meta[key] = round(value * scale)
        pcm, gain = _speakers_downmix_s16le(pcm, channels)
        self._sample_meta[sample_name] = normalized_meta
        gains = getattr(self, "_sample_gain", None)
        if gains is None:
            gains = {}
            self._sample_gain = gains
        gains[sample_name] = gain
        output = io.BytesIO()
        with wave.open(output, "wb") as target:
            target.setnchannels(2)
            target.setsampwidth(2)
            target.setframerate(MIX_RATE)
            target.writeframes(pcm)
        encoded = output.getvalue()
        self._wav[sample_name] = encoded
        return encoded

    def sample_samples(self, sample_name: str) -> np.ndarray:
        """返回保留 WebAudio binary32 动态范围的 48 kHz 立体声采样。"""
        samples_cache = getattr(self, "_samples", None)
        if samples_cache is None:
            samples_cache = {}
            self._samples = samples_cache
        known = samples_cache.get(sample_name)
        if known is not None:
            return known
        legacy_wav = getattr(self, "_wav", {}).get(sample_name)
        if legacy_wav is not None and not hasattr(self, "pack"):
            with wave.open(io.BytesIO(legacy_wav), "rb") as source:
                if source.getsampwidth() != 2:
                    raise ValueError("缓存 SFX WAV 必须是 PCM16")
                channels = source.getnchannels()
                raw_legacy = (
                    np.frombuffer(
                        source.readframes(source.getnframes()),
                        dtype="<i2",
                    ).astype("f4")
                    / _PCM_SCALE
                )
                raw_legacy = raw_legacy.reshape(-1, channels)
                if channels == 1:
                    legacy = np.repeat(raw_legacy, 2, axis=1)
                elif channels == 2:
                    legacy = raw_legacy
                else:
                    raise ValueError("缓存 SFX WAV 必须是单声道或立体声")
            samples_cache[sample_name] = legacy
            return legacy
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
            or frames < 0
            or channels <= 0
            or rate <= 0
        ):
            raise ValueError(f"SFX 样本元数据不完整：{sample_name}")
        raw = self.pack.read(sample_name)
        decoded_rate = rate
        if meta.get("codec") == "flac":
            streaminfo = _flac_streaminfo(raw)
            if streaminfo is not None:
                source_rate, source_channels, source_frames = streaminfo
                if (
                    source_rate != rate
                    or source_channels != channels
                    or (source_frames > 0 and source_frames != frames)
                ):
                    raise ValueError(
                        f"SFX FLAC 元数据与 STREAMINFO 不一致：{sample_name}"
                    )
                decoded_rate = source_rate
            decoded = _decode_flac_f32le(raw, self.ffmpeg)
        elif meta.get("codec") is None:
            expected = frames * channels * 2
            if len(raw) != expected:
                raise ValueError(
                    f"SFX 样本 PCM 长度与元数据不一致：{sample_name}"
                    f"（{len(raw)} != {expected}）"
                )
            decoded = (
                np.frombuffer(raw, dtype="<i2").astype("<f4") / _PCM_SCALE
            ).tobytes()
        else:
            raise ValueError(f"不支持的 SFX codec：{meta.get('codec')}")
        expected_f32 = frames * channels * 4
        if len(decoded) != expected_f32:
            raise ValueError(
                f"SFX 解码样本长度与元数据不一致：{sample_name}"
                f"（{len(decoded)} != {expected_f32}）"
            )
        decoded = _resample_f32le(
            decoded,
            rate=decoded_rate,
            channels=channels,
            ffmpeg=self.ffmpeg,
        )
        normalized_meta = dict(meta)
        if decoded_rate != MIX_RATE:
            scale = MIX_RATE / decoded_rate
            for key in ("loopStart", "loopEnd"):
                value = normalized_meta.get(key)
                if type(value) is int:
                    normalized_meta[key] = round(value * scale)
        if not hasattr(self, "_sample_meta"):
            self._sample_meta = {}
        self._sample_meta[sample_name] = normalized_meta
        result = _speakers_downmix_f32le(decoded, channels)
        samples_cache[sample_name] = result
        return result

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

    def cue_voices(
        self,
        cue_id: int,
        *,
        seconds: float,
        combo_state: MutableMapping[int, tuple[int, int]] | None = None,
    ) -> tuple[SfxVoiceTrack, ...]:
        """选取本行实际发声的 voice，不在这里做 script 展开或停止裁切。"""
        cue = self.cues.get(str(cue_id))
        if not isinstance(cue, Mapping):
            return ()
        raw_voices = cue.get("voices")
        voices = (
            [voice for voice in raw_voices if isinstance(voice, Mapping)]
            if isinstance(raw_voices, list)
            else []
        )
        combo = cue.get("combo")
        if isinstance(combo, Mapping):
            index = self._pick_combo_voice(
                cue_id,
                combo,
                seconds,
                len(voices),
                state=combo_state,
            )
            voices = [voices[index]] if index < len(voices) else []
        result: list[SfxVoiceTrack] = []
        for voice in voices:
            sample = voice.get("sample")
            if not isinstance(sample, str):
                continue
            delay = voice.get("delayMilliseconds", 0)
            release = voice.get("releaseMilliseconds", 0)
            curve = voice.get("releaseCurve", 0)
            amount = voice.get("releaseAmount", 1)
            if not isinstance(delay, (int, float)):
                delay = 0
            if not isinstance(release, (int, float)):
                release = 0
            if type(curve) is not int:
                curve = 0
            if not isinstance(amount, (int, float)):
                amount = 1
            result.append(
                SfxVoiceTrack(
                    sample=sample,
                    delay_ms=float(delay),
                    release_ms=float(release),
                    release_curve=curve,
                    release_amount=float(amount),
                )
            )
        return tuple(result)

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
            clips.append(SfxCueClip(absolute_delay, data, self.sample_gain(sample)))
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
        *,
        state: MutableMapping[int, tuple[int, int]] | None = None,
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
        store = self._combo_state if state is None else state
        prior_index, prior_us = store.get(cue_id, (-1, initial))
        index = prior_index + 1
        if index >= voice_count:
            index = 0 if wrap == 0xFFFF or not isinstance(wrap, int) else wrap
        if microseconds - prior_us > reset * 1000:
            index = 0
        if index < 0 or index >= voice_count:
            index = 0
        store[cue_id] = (index, microseconds)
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

    def stopped_voice_wav(
        self,
        track: SfxVoiceTrack,
        data: bytes,
        *,
        play_ms: float,
    ) -> bytes:
        """对一个已选 voice 按 cue 停止点施加最短 5ms release。"""
        return self._stopped_wav(
            track.sample,
            data,
            play_ms=max(0.0, play_ms),
            release_ms=max(5.0, track.release_ms),
            release_curve=track.release_curve,
            release_amount=track.release_amount,
        )

    def stopped_voice_samples(
        self,
        track: SfxVoiceTrack,
        samples: np.ndarray,
        *,
        play_ms: float,
    ) -> np.ndarray:
        """在 binary32 域裁切、循环并应用 release，不提前量化。"""
        normalized_meta = getattr(self, "_sample_meta", {}).get(track.sample, {})
        loop_start = normalized_meta.get("loopStart", 0)
        loop_end = normalized_meta.get("loopEnd", 0)
        return _slice_looped_samples(
            samples,
            rate=MIX_RATE,
            play_ms=max(0.0, play_ms),
            release_ms=max(5.0, track.release_ms),
            loop_start=loop_start if type(loop_start) is int else 0,
            loop_end=loop_end if type(loop_end) is int else 0,
            release_curve=track.release_curve,
            release_amount=track.release_amount,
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


def _release_curve(kind: int, amount: float) -> np.ndarray:
    """上游 64 点 WebAudio release 控制点，float32 存储。"""
    return np.asarray(
        [
            1.0 - _release_progress(kind, index / (RELEASE_POINTS - 1), amount)
            for index in range(RELEASE_POINTS)
        ],
        dtype="f4",
    )


def _interpolated_release_gain(
    kind: int,
    amount: float,
    control: np.ndarray,
) -> np.ndarray:
    """按 WebAudio 对 64 点曲线的线性插值求逐采样增益。"""
    curve = _release_curve(kind, amount)
    position = np.clip(control, 0.0, 1.0) * np.float32(RELEASE_POINTS - 1)
    lower = np.floor(position).astype("i4")
    upper = np.minimum(lower + 1, RELEASE_POINTS - 1)
    fraction = (position - lower).astype("f4")
    return curve[lower] * (np.float32(1.0) - fraction) + curve[upper] * fraction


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
    """裁出 stop 前的 PCM，按循环区延长，再仅对 stop 后段应用 release。"""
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
        return _wav_bytes(params, pcm[:0])

    loop_end = min(loop_end, pcm.shape[0])
    loop_start = min(loop_start, loop_end)
    if loop_end > loop_start and total > pcm.shape[0]:
        prefix = pcm[:loop_end]
        loop = pcm[loop_start:loop_end]
        missing = max(0, total - prefix.shape[0])
        repeats = (missing + loop.shape[0] - 1) // loop.shape[0]
        base = np.concatenate((prefix, np.tile(loop, (repeats, 1))))[:total]
    else:
        base = pcm[: min(total, pcm.shape[0])]

    # 上游从 cue 的 stop 时刻启动 release；若 one-shot 更短，它只自然结束，
    # 不能把 release 反向锚到样本末尾而在 stop 前提前淡出。
    if release_frames > 0 and base.shape[0] > play_frames:
        tail = base[play_frames:].astype("f4")
        control = np.arange(tail.shape[0], dtype="f4") / np.float32(
            max(1, release_frames)
        )
        gain = _interpolated_release_gain(
            release_curve,
            release_amount,
            control,
        )
        tail *= gain[:, None]
        samples = np.concatenate(
            (base[:play_frames], np.clip(tail, -32768, 32767).astype("<i2"))
        )
    else:
        samples = base
    return _wav_bytes(params, samples)


def _slice_looped_samples(
    samples: np.ndarray,
    *,
    rate: int,
    play_ms: float,
    release_ms: float,
    loop_start: int,
    loop_end: int,
    release_curve: int,
    release_amount: float,
) -> np.ndarray:
    """binary32 版本循环裁切；release 后仍保留浮点，不提前削顶或量化。"""
    rate = int(rate)
    play_frames = max(0, round(play_ms / 1000.0 * rate))
    release_frames = max(0, round(release_ms / 1000.0 * rate))
    total = play_frames + release_frames
    if total <= 0:
        return np.zeros((0, 2), dtype="f4")
    loop_end = min(loop_end, samples.shape[0])
    loop_start = min(loop_start, loop_end)
    if loop_end > loop_start and total > samples.shape[0]:
        prefix = samples[:loop_end]
        loop = samples[loop_start:loop_end]
        missing = max(0, total - prefix.shape[0])
        repeats = (missing + loop.shape[0] - 1) // loop.shape[0]
        base = np.concatenate((prefix, np.tile(loop, (repeats, 1))))[:total]
    else:
        base = samples[: min(total, samples.shape[0])]
    if release_frames > 0 and base.shape[0] > play_frames:
        tail = base[play_frames:].astype("f4")
        control = np.arange(tail.shape[0], dtype="f4") / np.float32(
            max(1, release_frames)
        )
        gain = _interpolated_release_gain(
            release_curve,
            release_amount,
            control,
        )
        tail *= gain[:, None]
        return np.concatenate(
            (base[:play_frames].astype("f4"), tail),
            axis=0,
        ).astype("f4")
    return np.ascontiguousarray(base, dtype="f4")


def _wav_bytes(params: Any, samples: np.ndarray) -> bytes:
    """把已裁切的 PCM 序列写回原参数 WAV。"""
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
    lifecycle: LxchuLifecycle,
    library: SfxLibrary,
) -> tuple[SfxEvent, ...]:
    """按落雪 cue 调度与停止语义生成整曲离线音效。"""
    timeline = build_cue_timeline(
        score,
        lifecycle,
        difficulty=score.document.difficulty.value,
    )
    stop_steps = {item.row: item.step for item in timeline.stops}
    combo_state: dict[int, tuple[int, int]] = {}
    events: list[SfxEvent] = []
    for row in timeline.rows:
        seconds = row.step / 120
        voices = library.cue_voices(
            row.cue,
            seconds=seconds,
            combo_state=combo_state,
        )
        if not voices:
            continue
        stop_step = stop_steps.get(row.index)
        stop_ms = stop_step * 1000.0 / 120 if stop_step is not None else None
        for voice in voices:
            start_ms = row.step * 1000.0 / 120 + voice.delay_ms
            data = library.sample_wav(voice.sample)
            samples = library.sample_samples(voice.sample)
            with wave.open(io.BytesIO(data), "rb") as source:
                if source.getnframes() <= 1:
                    continue
            if samples.shape[0] <= 1:
                continue
            if stop_ms is not None:
                if stop_ms <= start_ms:
                    continue
                if stop_ms + max(5.0, voice.release_ms) <= start_ms:
                    continue
                samples = library.stopped_voice_samples(
                    voice,
                    samples,
                    play_ms=stop_ms - start_ms,
                )
                data = library.stopped_voice_wav(
                    voice,
                    data,
                    play_ms=stop_ms - start_ms,
                )
            events.append(
                SfxEvent(
                    start_ms,
                    data,
                    row.gain * library.sample_gain(voice.sample),
                    samples,
                    row.gain,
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
