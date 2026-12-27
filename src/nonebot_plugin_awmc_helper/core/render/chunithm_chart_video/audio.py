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
    """用 ffmpeg 将任意输入解码为 48 kHz 立体声 PCM16 WAV。"""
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
            "2",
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


def decode_audio_to_samples(
    source: Path,
    *,
    ffmpeg: str | None = None,
    rate: int = MIX_RATE,
) -> np.ndarray:
    """用 ffmpeg 解码为 WebAudio 同类的 binary32 立体声采样。"""
    binary = ffmpeg or "ffmpeg"
    result = subprocess.run(
        [
            binary,
            "-v",
            "error",
            "-i",
            str(source),
            "-vn",
            "-ac",
            "2",
            "-ar",
            str(rate),
            "-f",
            "f32le",
            "-acodec",
            "pcm_f32le",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
    )
    if not result.stdout or len(result.stdout) % 8:
        raise ValueError("解码结果不是完整的 binary32 立体声帧")
    return np.frombuffer(result.stdout, dtype="<f4").reshape(-1, 2).copy()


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
    samples = _stereo(samples, channels)
    if sample_rate != rate:
        # 生产输入统一由 decode_audio_to_wav 到 48kHz；测试/异常输入用最近邻兜底。
        target_length = round(samples.shape[0] * rate / sample_rate)
        if target_length <= 0:
            return np.zeros(0, dtype=np.float32)
        indexes = np.minimum(
            samples.shape[0] - 1,
            np.arange(target_length) * sample_rate // rate,
        )
        samples = samples[indexes]
    return samples


def _stereo(samples: np.ndarray, channels: int) -> np.ndarray:
    """把任意声道数规整为显式两声道，单声道复制，多声道在前两个之外取均值。"""
    if channels <= 0:
        raise ValueError("WAV 声道数必须为正")
    frames = samples.reshape(-1, channels)
    if channels == 1:
        return np.repeat(frames, 2, axis=1)
    if channels == 2:
        return frames
    left = frames[:, 0]
    right = frames[:, 1:].mean(axis=1)
    return np.stack((left, right), axis=1)


def _write_wav(path: Path, samples: np.ndarray, rate: int) -> Path:
    pcm = np.clip(_ensure_stereo(samples), -1.0, 1.0)
    pcm = (pcm * 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as target:
        target.setnchannels(2)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(pcm.reshape(-1).tobytes())
    return path


def _add_clip(mix: np.ndarray, clip: AudioClip, rate: int, gain: float) -> None:
    samples = _read_wav(clip.path, rate)
    start = round(clip.time_ms / 1000 * rate)
    if start < 0 or start >= mix.shape[0]:
        return
    length = min(samples.shape[0], mix.shape[0] - start)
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
    mix = np.zeros((length, 2), dtype=np.float32)
    music_length = min(music_samples.shape[0], length)
    mix[:music_length] += music_samples[:music_length] * music_gain
    for clip in sorted(clips, key=lambda item: item.time_ms):
        _add_clip(mix, clip, rate, sfx_gain)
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
    mix = np.zeros((length, 2), dtype=np.float32)
    mix[: min(music.shape[0], length)] += music[:length] * music_gain
    for time_ms, data, gain in sorted(clips, key=lambda item: item[0]):
        samples = _read_wav_bytes(data, rate)
        start = round(time_ms / 1000 * rate)
        if start < 0 or start >= mix.shape[0]:
            continue
        count = min(samples.shape[0], mix.shape[0] - start)
        if count > 0:
            mix[start : start + count] += samples[:count] * gain * sfx_gain
    return _encode_wav(mix)


def mix_audio_samples(
    music: np.ndarray | None,
    clips: tuple[tuple[float, np.ndarray, float], ...],
    *,
    duration_ms: float,
    rate: int = MIX_RATE,
    music_gain: float = DEFAULT_MUSIC_GAIN,
    sfx_gain: float = DEFAULT_SFX_GAIN,
) -> bytes:
    """在 binary32 域混音，只在最终编码输出时量化一次。"""
    if not math.isfinite(duration_ms) or duration_ms <= 0:
        raise ValueError("duration_ms 必须为正有限值")
    length = max(1, round(duration_ms / 1000 * rate))
    mix = np.zeros((length, 2), dtype="f4")
    if music is not None:
        if music.ndim != 2 or music.shape[1] != 2:
            raise ValueError("音乐采样必须是立体声数组")
        count = min(music.shape[0], length)
        mix[:count] += music[:count].astype("f4") * np.float32(music_gain)
    for time_ms, samples, gain in sorted(clips, key=lambda item: item[0]):
        if samples.ndim != 2 or samples.shape[1] != 2:
            raise ValueError("音效采样必须是立体声数组")
        start = round(time_ms / 1000 * rate)
        if start < 0 or start >= mix.shape[0]:
            continue
        count = min(samples.shape[0], mix.shape[0] - start)
        if count > 0:
            mix[start : start + count] += samples[:count].astype("f4") * np.float32(
                gain * sfx_gain
            )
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
    samples = _stereo(samples, channels)
    if sample_rate != rate:
        target_length = round(samples.shape[0] * rate / sample_rate)
        indexes = np.minimum(
            max(0, samples.shape[0] - 1),
            np.arange(target_length) * sample_rate // rate,
        )
        samples = samples[indexes]
    return samples


def _ensure_stereo(samples: np.ndarray) -> np.ndarray:
    if samples.ndim == 1:
        return np.repeat(samples[:, None], 2, axis=1)
    if samples.shape[1] == 1:
        return np.repeat(samples, 2, axis=1)
    return samples


def _encode_wav(samples: np.ndarray, rate: int = MIX_RATE) -> bytes:
    pcm = (np.clip(_ensure_stereo(samples), -1.0, 1.0) * 32767).astype("<i2")
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as target:
        target.setnchannels(2)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(pcm.reshape(-1).tobytes())
    return buffer.getvalue()


__all__ = [
    "DEFAULT_MUSIC_GAIN",
    "DEFAULT_SFX_GAIN",
    "MIX_RATE",
    "AudioClip",
    "decode_audio_to_samples",
    "decode_audio_to_wav",
    "mix_audio",
    "mix_audio_bytes",
    "mix_audio_samples",
]
