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
    LxchuNote,
    LxchuScore,
    LxchuObjectKind,
)
from ...games.chunithm.chart_preview.lxchu_lifecycle import (
    LxchuJudgment,
    LxchuJudgeComponent,
)

MIX_RATE = 48_000


@dataclass(frozen=True, slots=True)
class SfxEvent:
    """一个绝对时刻的 PCM16 WAV 片段。"""

    time_ms: float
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
        if channels == 2:
            stereo = np.frombuffer(pcm, dtype="<i2").reshape(-1, 2)
            mono = stereo.astype(np.int32).mean(axis=1).astype("<i2")
            pcm = mono.tobytes()
        output = io.BytesIO()
        with wave.open(output, "wb") as target:
            target.setnchannels(1)
            target.setsampwidth(2)
            target.setframerate(MIX_RATE)
            target.writeframes(pcm)
        encoded = output.getvalue()
        self._wav[sample_name] = encoded
        return encoded

    def cue_wav(self, cue_id: int, *, seconds: float = 0.0) -> bytes | None:
        cue = self.cues.get(str(cue_id))
        if not isinstance(cue, Mapping):
            return None
        voices = cue.get("voices")
        if not isinstance(voices, list) or not voices:
            return None
        chosen = voices[0]
        combo = cue.get("combo")
        if isinstance(combo, Mapping):
            reset = combo.get("reset", 0)
            wrap = combo.get("wrap", 0)
            initial = combo.get("initialMicroseconds", 0)
            if isinstance(reset, (int, float)) and isinstance(wrap, int):
                microseconds = math_round_120(seconds)
                index = int(microseconds // max(1, reset * 1000))
                if wrap != 0xFFFF and wrap >= 0:
                    index = min(index, wrap)
                chosen = voices[index % len(voices)] if voices else voices[0]
                _ = initial
        if not isinstance(chosen, Mapping):
            return None
        sample = chosen.get("sample")
        if not isinstance(sample, str):
            return None
        return self.sample_wav(sample)


def math_round_120(seconds: float) -> int:
    """页面 combo 音选择使用 120 Hz 量化后的微秒。"""
    return round(seconds * 120) * 1_000_000 // 120


def cue_for_judgment(note: LxchuNote, judgment: LxchuJudgment) -> int | None:
    """自动播放判定到公开 SFX cue 的映射。

    pack 中 tap cue 60/ hold 92/ slide 95 的声音由内部脚本生成，直接语音列表为空；
    使用其实际可播放的 head/tail 子 cue，保证离线音频不静音。
    """
    if judgment.component is LxchuJudgeComponent.AIR:
        return 84 if judgment.phase == 0 else 89
    if judgment.component is LxchuJudgeComponent.AIR_HOLD:
        return 89
    if judgment.component is LxchuJudgeComponent.AIR_SLIDE:
        return 89
    if note.kind is LxchuObjectKind.HOLD:
        return 71 if judgment.phase >= 2 else 54
    if note.kind in {
        LxchuObjectKind.SLIDE,
        LxchuObjectKind.CRUSH,
        LxchuObjectKind.SLA,
    }:
        return 72 if judgment.phase >= 2 else 57
    if note.ex_effect:
        return 46
    if note.kind is LxchuObjectKind.FLICK:
        return 99
    if note.kind is LxchuObjectKind.MINE:
        return 61
    return 54


def autoplay_sfx(
    score: LxchuScore,
    judgments: tuple[LxchuJudgment, ...],
    library: SfxLibrary,
) -> tuple[SfxEvent, ...]:
    """由确定性判定事件生成整曲离线音效。"""
    events: list[SfxEvent] = []
    for judgment in judgments:
        if judgment.note_index < 0 or judgment.note_index >= len(score.notes):
            continue
        cue = cue_for_judgment(
            score.notes[judgment.note_index],
            judgment,
        )
        if cue is None:
            continue
        clip = library.cue_wav(cue, seconds=judgment.time_ms / 1000)
        if clip is not None:
            events.append(SfxEvent(judgment.time_ms, clip))
    return tuple(events)


__all__ = [
    "MIX_RATE",
    "SfxEvent",
    "SfxLibrary",
    "autoplay_sfx",
    "cue_for_judgment",
]
