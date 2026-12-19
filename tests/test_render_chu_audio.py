"""中二离线音频混音测试。"""

import io
import wave

import numpy as np
import pytest


def _wav(samples: np.ndarray, rate: int = 48000) -> bytes:
    pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(pcm)
    return output.getvalue()


def test_mix_audio_bytes_places_clip_and_applies_gain():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio import (
        mix_audio_bytes,
    )

    music = _wav(np.ones(48000, dtype=np.float32) * 0.1)
    clip = _wav(np.ones(4800, dtype=np.float32) * 0.5)
    mixed = mix_audio_bytes(
        music,
        ((500.0, clip, 1.0),),
        duration_ms=1000,
        music_gain=0.8,
        sfx_gain=0.6,
    )
    with wave.open(io.BytesIO(mixed), "rb") as result:
        data = np.frombuffer(result.readframes(result.getnframes()), dtype="<i2")
    assert data.size == 48000
    assert data[0] == pytest.approx(0.08 * 32767, abs=10)
    assert data[24000] > data[0]
    assert data[-1] == pytest.approx(0.08 * 32767, abs=10)


def test_mix_audio_bytes_duration_and_peak_clamping():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio import (
        mix_audio_bytes,
    )

    music = _wav(np.ones(1000, dtype=np.float32))
    clip = _wav(np.ones(1000, dtype=np.float32))
    mixed = mix_audio_bytes(
        music,
        ((0.0, clip, 1.0),),
        duration_ms=50,
    )
    with wave.open(io.BytesIO(mixed), "rb") as result:
        data = np.frombuffer(result.readframes(result.getnframes()), dtype="<i2")
    assert data.size == 2400
    assert np.max(np.abs(data.astype(np.int32))) <= 32767


def test_music_padding_keeps_samples_after_two_seconds():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.service import (
        _pad_wav,
    )

    source = _wav(np.ones(480, dtype=np.float32) * 0.25)
    padded = _pad_wav(source, 2000)
    with wave.open(io.BytesIO(padded), "rb") as result:
        data = np.frombuffer(result.readframes(result.getnframes()), dtype="<i2")
        assert result.getframerate() == 48000
    assert data.size == 48_000 * 2 + 480
    assert np.all(data[: 48_000 * 2] == 0)
    assert data[-1] == pytest.approx(0.25 * 32767, abs=10)
