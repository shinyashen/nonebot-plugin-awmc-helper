"""落雪 ``audio/sfx.ts::loadSfxLibrary`` 的 Python 资源装载语义。

装载结果直接供 ``audio_sfx_transport`` 的实时状态机使用。raw PCM 与 FLAC 都
保留为 binary32 AudioBuffer 数据；FLAC 的帧数、声道与采样率必须与 pack 元数据
逐项一致，不能在装载阶段静默重采样或改声道。
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from collections.abc import Mapping, Callable

import numpy as np

from .pack import Pack
from .audio_sfx_transport import (
    SfxCueSpec,
    SfxComboSpec,
    SfxVoiceSpec,
    SfxSampleSpec,
    SfxLibraryLike,
)

SFX_ENGINE = "chunithm-sfx"


@dataclass(frozen=True, slots=True)
class AudioBufferData:
    """``SfxBufferLike`` 的 binary32 多声道存储。"""

    width: int
    channels: tuple[np.ndarray, ...]
    sample_rate: int

    @property
    def length(self) -> int:
        return self.channels[0].shape[0] if self.channels else self.width

    def get_channel_data(self, channel: int) -> np.ndarray:
        return self.channels[channel]


@dataclass(frozen=True, slots=True)
class DecodedFlac:
    interleaved: np.ndarray
    sample_rate: int
    channels: int


FlacDecoder = Callable[[bytes], DecodedFlac]


def _streaminfo(data: bytes) -> tuple[int, int] | None:
    if len(data) < 8 or data[:4] != b"fLaC":
        return None
    position = 4
    while position + 4 <= len(data):
        header = data[position]
        block_type = header & 0x7F
        last = bool(header & 0x80)
        length = int.from_bytes(data[position + 1 : position + 4], "big")
        position += 4
        if position + length > len(data):
            return None
        if block_type == 0:
            if length != 34:
                return None
            stream = data[position : position + 34]
            rate = (stream[10] << 12) | (stream[11] << 4) | (stream[12] >> 4)
            channels = ((stream[12] >> 1) & 0x07) + 1
            return rate, channels
        position += length
        if last:
            break
    return None


def decode_flac_binary32(data: bytes, ffmpeg: str = "ffmpeg") -> DecodedFlac:
    """FFmpeg 按 FLAC 原生 rate/channels 解码为 binary32。"""
    info = _streaminfo(data)
    if info is None:
        raise ValueError("FLAC 缺少 STREAMINFO")
    rate, channels = info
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
    raw = result.stdout
    if len(raw) % (channels * 4):
        raise ValueError("FLAC 解码结果不是完整 binary32 帧")
    samples = np.frombuffer(raw, dtype="<f4").reshape(-1, channels)
    return DecodedFlac(samples, rate, channels)


def _channel_buffer(
    interleaved: np.ndarray,
    sample_rate: int,
) -> AudioBufferData:
    if interleaved.ndim != 2:
        raise ValueError("解码音频必须是交错声道数组")
    channels = tuple(
        np.ascontiguousarray(interleaved[:, index], dtype="f4")
        for index in range(interleaved.shape[1])
    )
    return AudioBufferData(
        width=len(channels),
        channels=channels,
        sample_rate=sample_rate,
    )


def load_sfx_library(
    pack: Pack,
    *,
    decode_flac: FlacDecoder = decode_flac_binary32,
    signal: object | None = None,
) -> SfxLibraryLike:
    """把 ``chunithm-sfx`` pack 装载成实时 player 的库。"""
    if pack.engine != SFX_ENGINE:
        raise ValueError(f"SFX pack engine 必须是 {SFX_ENGINE}")
    voices_entry = pack.entries.get("sfx/voices")
    if voices_entry is None:
        raise ValueError("SFX pack 缺少 sfx/voices")
    try:
        table = json.loads(pack.read("sfx/voices"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("SFX voices 不是合法 JSON") from exc
    if not isinstance(table, dict) or not isinstance(table.get("cues"), dict):
        raise ValueError("SFX voices 缺少 cues")
    sample_rate = table.get("sampleRate")
    if type(sample_rate) is not int or sample_rate <= 0:
        raise ValueError("SFX voices 缺少正 sampleRate")
    cues: dict[int, SfxCueSpec] = {}
    for raw_id, raw_cue in table["cues"].items():
        if not isinstance(raw_cue, Mapping):
            raise ValueError(f"SFX cue {raw_id} 不是对象")
        raw_combo = raw_cue.get("combo")
        combo = None
        if isinstance(raw_combo, Mapping):
            combo = SfxComboSpec(
                reset=float(raw_combo["reset"]),
                wrap=int(raw_combo["wrap"]),
                initial_microseconds=int(raw_combo["initialMicroseconds"]),
            )
        raw_voices = raw_cue.get("voices", ())
        if not isinstance(raw_voices, list):
            raise ValueError(f"SFX cue {raw_id} voices 不是数组")
        voices: list[SfxVoiceSpec] = []
        for voice in raw_voices:
            if not isinstance(voice, Mapping):
                raise ValueError(f"SFX cue {raw_id} voice 不是对象")
            voices.append(
                SfxVoiceSpec(
                    track=int(voice["track"]),
                    sample=str(voice["sample"]),
                    delay_milliseconds=float(voice["delayMilliseconds"]),
                    release_milliseconds=float(voice["releaseMilliseconds"]),
                    release_curve=int(voice["releaseCurve"]),
                    release_amount=float(voice["releaseAmount"]),
                )
            )
        cues[int(raw_id)] = SfxCueSpec(combo, tuple(voices))

    buffers: dict[str, SfxSampleSpec] = {}
    for entry in pack.entries.values():
        if entry.kind != "sample":
            continue
        if signal is not None and getattr(signal, "aborted", False):
            raise RuntimeError("SFX 装载已取消")
        meta = entry.meta
        frames = meta.get("frames")
        channels = meta.get("channels")
        sample_rate = meta.get("sampleRate")
        loop_start = meta.get("loopStart")
        loop_end = meta.get("loopEnd")
        if (
            type(frames) is not int
            or type(channels) is not int
            or type(sample_rate) is not int
            or type(loop_start) is not int
            or type(loop_end) is not int
            or frames < 0
            or channels <= 0
            or sample_rate <= 0
        ):
            raise ValueError(f"SFX sample {entry.name} 元数据不完整")
        raw = pack.read(entry.name)
        codec = meta.get("codec")
        if codec == "flac":
            decoded = decode_flac(raw)
            if (
                decoded.interleaved.shape != (frames, channels)
                or decoded.sample_rate != sample_rate
                or decoded.channels != channels
            ):
                raise ValueError(
                    f"Decoded SFX sample {entry.name} disagrees with its metadata"
                )
            interleaved = decoded.interleaved
        else:
            if codec is not None:
                raise ValueError(f"Unsupported SFX codec: {codec}")
            expected = frames * channels * 2
            if len(raw) != expected:
                raise ValueError(f"SFX sample {entry.name} PCM 长度不一致")
            interleaved = np.frombuffer(raw, dtype="<i2").astype("f4").reshape(
                frames, channels
            ) / np.float32(32768.0)
        buffers[entry.name] = SfxSampleSpec(
            buffer=_channel_buffer(interleaved, sample_rate),
            frames=frames,
            loop_start=loop_start,
            loop_end=loop_end,
        )
    return SfxLibraryLike(
        sample_rate=table["sampleRate"],
        cues=cues,
        buffers=buffers,
    )


__all__ = [
    "SFX_ENGINE",
    "AudioBufferData",
    "DecodedFlac",
    "FlacDecoder",
    "decode_flac_binary32",
    "load_sfx_library",
]
