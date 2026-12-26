"""中二单 ffmpeg rawvideo 编码测试。"""

import json
import wave
import shutil
import subprocess

import pytest


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="需要 ffmpeg")
def test_encode_rawvideo_solid_frames(tmp_path):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.encoder import (
        encode_rawvideo,
    )

    width, height, fps = 64, 36, 10
    frame = bytes((20, 40, 80)) * (width * height)
    output = tmp_path / "solid.mp4"
    encode_rawvideo(
        (frame for _ in range(20)),
        output,
        width=width,
        height=height,
        fps=fps,
    )
    assert output.exists()
    assert output.stat().st_size > 0
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,r_frame_rate,nb_frames",
            "-of",
            "default=nw=1",
            str(output),
        ],
        capture_output=True,
        check=True,
        text=True,
    )
    assert "width=64" in probe.stdout
    assert "height=36" in probe.stdout
    assert "nb_frames=20" in probe.stdout


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="需要 ffmpeg")
def test_encode_rawvideo_rejects_bad_frame_size(tmp_path):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.encoder import (
        ChartVideoEncodingError,
        encode_rawvideo,
    )

    output = tmp_path / "bad.mp4"
    output.write_bytes(b"previous-good-output")
    with pytest.raises(ChartVideoEncodingError, match="帧尺寸"):
        encode_rawvideo(
            [b"bad"],
            output,
            width=64,
            height=36,
            fps=10,
        )
    assert output.read_bytes() == b"previous-good-output"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="需要 ffmpeg")
def test_encode_rawvideo_preserves_fractional_ms_audio_tail(tmp_path):
    import numpy as np

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.encoder import (
        encode_rawvideo,
    )

    width, height, fps, frame_count = 64, 36, 30, 31
    rate = 48_000
    samples = frame_count * rate // fps
    count = np.arange(samples, dtype=np.float64)
    channel = (np.sin(2 * np.pi * 440 * count / rate) * 0.25 * 32767).astype("<i2")
    pcm = np.stack((channel, channel), axis=1)
    wav = tmp_path / "tone.wav"
    with wave.open(str(wav), "wb") as target:
        target.setnchannels(2)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(pcm.tobytes())

    output = tmp_path / "tail.mp4"
    frame = b"\0" * (width * height * 3)
    encode_rawvideo(
        (frame for _ in range(frame_count)),
        output,
        width=width,
        height=height,
        fps=fps,
        audio=wav,
    )

    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=duration_ts",
            "-of",
            "json",
            str(output),
        ],
        capture_output=True,
        check=True,
        text=True,
    )
    assert json.loads(probe.stdout)["streams"][0]["duration_ts"] == samples

    duration = frame_count / fps
    decoded = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(output),
            "-map",
            "0:a:0",
            "-t",
            str(duration),
            "-f",
            "s16le",
            "-ac",
            "2",
            "-ar",
            str(rate),
            "-",
        ],
        capture_output=True,
        check=True,
    )
    pcm_out = np.frombuffer(decoded.stdout, dtype="<i2").reshape(-1, 2)
    assert len(pcm_out) == samples
    assert float(np.sqrt(np.mean(pcm_out[-128:, 0].astype(np.float64) ** 2))) > 1000
