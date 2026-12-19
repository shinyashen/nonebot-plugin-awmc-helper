"""中二谱面视频的离线 PCM/音效混音。"""

from __future__ import annotations

import io
import math
import wave
import subprocess
from pathlib import Path
from dataclasses import dataclass

import numpy as np

MIX_RATE = 48_000
DEFAULT_MUSIC_GAIN = 0.8
DEFAULT_SFX_GAIN = 0.6


@dataclass(frozen=True, slots=True)
class AudioClip:
    """一个在绝对时间触发的短音效。"""

    time_ms: float
    path: Path
    gain: float = 1.0


def decode_audio_to_wav(
    source: Path,
    destination: Path,
    *,
    ffmpeg: str | None = None,
    rate: int = MIX_RATE,
) -> Path:
    """用 ffmpeg 将任意输入解码为单声道 PCM16 WAV。"""
    binary = ffmpeg or "ffmpeg"
    destination.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            binary,
            "-y",
            "-v",
            "error",
            "-i",
            str(source),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(rate),
            "-c:a",
            "pcm_s16le",
            str(destination),
        ],
        check=True,
        capture_output=True,
    )
    return destination


def _read_wav(path: Path, rate: int) -> np.ndarray:
    with wave.open(str(path), "rb") as source:
        channels = source.getnchannels()
        width = source.getsampwidth()
        sample_rate = source.getframerate()
        frames = source.readframes(source.getnframes())
    if width == 1:
        samples = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128) / 128
    elif width == 2:
        samples = np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32768
    elif width == 4:
        samples = np.frombuffer(frames, dtype="<i4").astype(np.float32) / 2147483648
    else:
        raise ValueError(f"不支持的 WAV 位深: {width}")
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    if sample_rate != rate:
        # 生产输入统一由 decode_audio_to_wav 到 48kHz；测试/异常输入用最近邻兜底。
        target_length = round(samples.size * rate / sample_rate)
        if target_length <= 0:
            return np.zeros(0, dtype=np.float32)
        indexes = np.minimum(
            samples.size - 1,
            np.arange(target_length) * sample_rate // rate,
        )
        samples = samples[indexes]
    return samples


def _write_wav(path: Path, samples: np.ndarray, rate: int) -> Path:
    pcm = np.clip(samples, -1.0, 1.0)
    pcm = (pcm * 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(pcm.tobytes())
    return path


def _add_clip(mix: np.ndarray, clip: AudioClip, rate: int, gain: float) -> None:
    samples = _read_wav(clip.path, rate)
    start = round(clip.time_ms / 1000 * rate)
    if start < 0 or start >= mix.size:
        return
    length = min(samples.size, mix.size - start)
    if length <= 0:
        return
    mix[start : start + length] += samples[:length] * gain * clip.gain


def mix_audio(
    music: Path,
    clips: tuple[AudioClip, ...],
    out_path: Path,
    *,
    duration_ms: float,
    rate: int = MIX_RATE,
    music_gain: float = DEFAULT_MUSIC_GAIN,
    sfx_gain: float = DEFAULT_SFX_GAIN,
) -> Path:
    """将一条音乐轨和绝对时间音效混成确定长度 WAV。"""
    if not math.isfinite(duration_ms) or duration_ms <= 0:
        raise ValueError("duration_ms 必须为正有限值")
    length = max(1, round(duration_ms / 1000 * rate))
    music_samples = _read_wav(music, rate)
    mix = np.zeros(length, dtype=np.float32)
    music_length = min(music_samples.size, length)
    mix[:music_length] += music_samples[:music_length] * music_gain
    for clip in sorted(clips, key=lambda item: item.time_ms):
        _add_clip(mix, clip, rate, sfx_gain)
    peak = float(np.max(np.abs(mix))) if mix.size else 0.0
    if peak > 1.0:
        mix /= peak
    return _write_wav(out_path, mix, rate)


def mix_audio_bytes(
    music_wav: bytes,
    clips: tuple[tuple[float, bytes, float], ...],
    *,
    duration_ms: float,
    rate: int = MIX_RATE,
    music_gain: float = DEFAULT_MUSIC_GAIN,
    sfx_gain: float = DEFAULT_SFX_GAIN,
) -> bytes:
    """内存输入版本，便于未来从 localstore 缓存的素材直接合成。"""
    music = _read_wav_bytes(music_wav, rate)
    length = max(1, round(duration_ms / 1000 * rate))
    mix = np.zeros(length, dtype=np.float32)
    mix[: min(music.size, length)] += music[:length] * music_gain
    for time_ms, data, gain in sorted(clips, key=lambda item: item[0]):
        samples = _read_wav_bytes(data, rate)
        start = round(time_ms / 1000 * rate)
        if start < 0 or start >= mix.size:
            continue
        count = min(samples.size, mix.size - start)
        if count > 0:
            mix[start : start + count] += samples[:count] * gain * sfx_gain
    peak = float(np.max(np.abs(mix))) if mix.size else 0.0
    if peak > 1.0:
        mix /= peak
    return _encode_wav(mix)


def _read_wav_bytes(data: bytes, rate: int) -> np.ndarray:
    with wave.open(io.BytesIO(data), "rb") as source:
        channels = source.getnchannels()
        width = source.getsampwidth()
        sample_rate = source.getframerate()
        raw = source.readframes(source.getnframes())
    if width != 2:
        raise ValueError("内存混音当前只接收 PCM16 WAV")
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    if sample_rate != rate:
        target_length = round(samples.size * rate / sample_rate)
        indexes = np.minimum(
            max(0, samples.size - 1),
            np.arange(target_length) * sample_rate // rate,
        )
        samples = samples[indexes]
    return samples


def _encode_wav(samples: np.ndarray, rate: int = MIX_RATE) -> bytes:
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(pcm.tobytes())
    return buffer.getvalue()


__all__ = [
    "DEFAULT_MUSIC_GAIN",
    "DEFAULT_SFX_GAIN",
    "MIX_RATE",
    "AudioClip",
    "decode_audio_to_wav",
    "mix_audio",
    "mix_audio_bytes",
]
