"""中二谱面视频的单 ffmpeg rawvideo 编码器。"""

from __future__ import annotations

import wave
import shutil
import tempfile
import subprocess
from pathlib import Path
from collections.abc import Iterable


class ChartVideoEncodingError(RuntimeError):
    """ffmpeg 编码失败或输入帧不合法。"""


def _wav_sample_rate(path: Path) -> int:
    """读取生产 PCM WAV 的采样率，供 MP4 movie timescale 精确保留尾部样本。"""
    try:
        with wave.open(str(path), "rb") as source:
            rate = source.getframerate()
            if rate > 0:
                return rate
    except (OSError, EOFError, wave.Error):
        pass
    return 48_000


def encode_rawvideo(
    frames: Iterable[bytes],
    out_path: Path,
    *,
    width: int = 1280,
    height: int = 720,
    fps: int = 60,
    audio: Path | None = None,
    ffmpeg: str | None = None,
    crf: int = 20,
    preset: str = "ultrafast",
) -> Path:
    """把 RGB24 帧迭代器编码成带可选 AAC 音轨的 MP4。

    帧不会落 raw/PNG 临时文件；音频仅使用调用方提供的临时文件。异常、超时和
    取消路径都会终止 ffmpeg 并删除本函数创建的音频临时副本。
    """
    if width <= 0 or height <= 0 or fps <= 0:
        raise ValueError("视频宽高和 FPS 必须为正数")
    frame_size = width * height * 3
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    binary = shutil.which(ffmpeg or "ffmpeg")
    if binary is None:
        raise ChartVideoEncodingError("找不到 ffmpeg")

    audio_tmp: Path | None = None
    output_tmp: Path | None = None
    try:
        if audio is not None:
            audio = Path(audio)
            with tempfile.NamedTemporaryFile(
                prefix=f"{out_path.stem}-",
                suffix=audio.suffix or ".audio",
                delete=False,
            ) as handle:
                audio_tmp = Path(handle.name)
                with audio.open("rb") as source:
                    shutil.copyfileobj(source, handle)
            audio_input = audio_tmp
        else:
            audio_input = None
        with tempfile.NamedTemporaryFile(
            dir=out_path.parent,
            prefix=f".{out_path.stem}-",
            suffix=".mp4",
            delete=False,
        ) as handle:
            output_tmp = Path(handle.name)

        command = [
            binary,
            "-y",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{width}x{height}",
            "-r",
            str(fps),
            "-i",
            "pipe:0",
        ]
        if audio_input is not None:
            command += ["-i", str(audio_input)]
        command += [
            "-map",
            "0:v:0",
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-crf",
            str(crf),
            "-pix_fmt",
            "yuv420p",
            "-g",
            str(max(1, fps * 2)),
            "-keyint_min",
            str(max(1, fps * 2)),
            "-sc_threshold",
            "0",
            "-threads",
            "1",
            "-filter_threads",
            "1",
        ]
        if audio_input is not None:
            movie_timescale = _wav_sample_rate(audio_input)
            command += [
                "-map",
                "1:a:0",
                "-c:a",
                "aac",
                "-b:a",
                "160k",
                "-shortest",
                # MP4 默认 movie timescale=1000，会把 108.533333s 量化成
                # 108.533s，截掉 16 个 48kHz 尾部样本。按音频采样率设置后，
                # edit list 可以精确描述最后一帧音频。
                "-movie_timescale",
                str(movie_timescale),
            ]
        else:
            command += ["-an"]
        command += ["-movflags", "+faststart", str(output_tmp)]

        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            try:
                assert process.stdin is not None
                for frame in frames:
                    if len(frame) != frame_size:
                        raise ChartVideoEncodingError(
                            f"帧尺寸错误: 期望 {frame_size}，实际 {len(frame)}"
                        )
                    process.stdin.write(frame)
                process.stdin.close()
                stderr = process.stderr.read() if process.stderr is not None else b""
                return_code = process.wait()
            except BaseException as exc:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                if isinstance(exc, BrokenPipeError):
                    message = (
                        process.stderr.read().decode("utf-8", errors="replace")
                        if process.stderr is not None
                        else ""
                    )
                    raise ChartVideoEncodingError(
                        f"ffmpeg 提前退出: {message[-2000:]}"
                    ) from exc
                raise
            if return_code != 0:
                message = stderr.decode("utf-8", errors="replace").strip()
                raise ChartVideoEncodingError(f"ffmpeg 编码失败: {message[-2000:]}")
            output_tmp.replace(out_path)
        except BaseException:
            raise
    finally:
        if audio_tmp is not None:
            audio_tmp.unlink(missing_ok=True)
        if output_tmp is not None:
            output_tmp.unlink(missing_ok=True)
    return out_path


__all__ = ["ChartVideoEncodingError", "encode_rawvideo"]
