"""中二单 ffmpeg rawvideo 编码测试。"""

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
