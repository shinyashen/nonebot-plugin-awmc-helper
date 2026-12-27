"""中二离线音频混音测试。"""

import io
import wave
from pathlib import Path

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


def _flac_header(rate: int, channels: int, frames: int, *, bits: int = 16) -> bytes:
    """构造带 STREAMINFO 的最小 FLAC 数据头，供解码分支测试原生元数据。"""
    streaminfo = bytearray(34)
    streaminfo[10] = (rate >> 12) & 0xFF
    streaminfo[11] = (rate >> 4) & 0xFF
    streaminfo[12] = ((rate & 0x0F) << 4) | ((channels - 1) << 1) | ((bits - 1) >> 4)
    streaminfo[13] = ((bits - 1) & 0x0F) << 4 | ((frames >> 32) & 0x0F)
    streaminfo[14:18] = (frames & 0xFFFFFFFF).to_bytes(4, "big")
    return b"fLaC" + b"\x80\x00\x00\x22" + streaminfo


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
        frames = result.getnframes()
    data = data.reshape(frames, 2)
    assert frames == 48000
    assert data[0, 0] == pytest.approx(0.08 * 32767, abs=10)
    assert data[24000, 0] > data[0, 0]
    assert data[-1, 0] == pytest.approx(0.08 * 32767, abs=10)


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
        assert result.getnchannels() == 2
        assert result.getnframes() == 2400
    assert np.max(np.abs(data.astype(np.int32))) <= 32767


def test_mix_clips_overflow_without_scaling_quiet_regions():
    """页面 WebAudio 不做整轨 peak normalization；只有超界样本在输出端削顶。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio import (
        mix_audio_bytes,
    )

    music = _wav(np.ones(48000, dtype=np.float32) * 0.1)
    loud = _wav(np.ones(4800, dtype=np.float32) * 0.5)
    mixed = mix_audio_bytes(
        music,
        ((0.0, loud, 8.0),),
        duration_ms=1000,
        music_gain=0.8,
        sfx_gain=1.0,
    )
    with wave.open(io.BytesIO(mixed), "rb") as result:
        data = np.frombuffer(result.readframes(result.getnframes()), dtype="<i2")
        frames = result.getnframes()
    data = data.reshape(frames, 2)
    assert data[0, 0] == 32767  # 0.08 + 4.0 仅该段削顶
    assert data[-1, 0] == pytest.approx(0.08 * 32767, abs=10)  # 后段不被整体缩放


def test_mix_audio_samples_defers_clipping_until_final_output():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio import (
        mix_audio_samples,
    )

    clip = np.full((480, 2), 1.5, dtype="f4")
    mixed = mix_audio_samples(
        None,
        ((0.0, clip, 1.0), (0.0, clip, 1.0)),
        duration_ms=10.0,
        sfx_gain=0.2,
    )
    with wave.open(io.BytesIO(mixed), "rb") as source:
        decoded = np.frombuffer(
            source.readframes(source.getnframes()),
            dtype="<i2",
        ).reshape(-1, 2)
    assert decoded[0, 0] == pytest.approx(round(0.6 * 32767), abs=1)


def test_decode_audio_to_samples_preserves_binary32(monkeypatch):
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import audio

    expected = np.array([[0.25, -0.75]], dtype="<f4")
    captured: list[list[str]] = []

    def _run(command, **_kwargs):
        captured.append(command)
        return SimpleNamespace(stdout=expected.tobytes())

    monkeypatch.setattr(audio.subprocess, "run", _run)
    decoded = audio.decode_audio_to_samples(Path("music.input"), ffmpeg="ffmpeg")
    np.testing.assert_array_equal(decoded, expected)
    assert "f32le" in captured[0]
    assert "pcm_f32le" in captured[0]


def test_prepare_mixed_audio_samples_consumes_float_voices(monkeypatch):
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import service
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxEvent,
    )

    monkeypatch.setattr(
        service,
        "SfxLibrary",
        lambda *_args, **_kwargs: SimpleNamespace(),
    )
    monkeypatch.setattr(
        service,
        "autoplay_sfx",
        lambda *_args, **_kwargs: (
            SfxEvent(
                0.0,
                b"",
                1.0,
                np.full((480, 2), 2.0, dtype="f4"),
                1.0,
            ),
        ),
    )
    mixed = service.prepare_mixed_audio_samples(
        SimpleNamespace(),
        SimpleNamespace(),
        SimpleNamespace(sfx=None),
        None,
        duration_ms=10.0,
        ffmpeg=None,
        options=service.ChartVideoOptions(sfx_gain=0.1),
    )
    with wave.open(io.BytesIO(mixed), "rb") as source:
        decoded = np.frombuffer(
            source.readframes(source.getnframes()),
            dtype="<i2",
        ).reshape(-1, 2)
    assert decoded[0, 0] == pytest.approx(round(0.2 * 32767), abs=1)


def test_wav_duration_matches_page_transport_duration():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.service import (
        _wav_duration_ms,
    )

    source = _wav(np.ones(480, dtype=np.float32) * 0.25)
    assert _wav_duration_ms(source) == pytest.approx(10.0)


def test_chu_video_duration_and_frames_share_one_aligned_timeline():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.service import (
        _aligned_video_timing,
        _base_video_duration_ms,
    )

    # 页面 duration 是音乐时长；AudioBuffer 的 2s padding 不进入视频时间轴。
    assert _base_video_duration_ms(108_576.0, 999_000.0) == 108_576.0
    # 无音乐仅在末次判定后留 1s，属产品降级而非页面内部 padding。
    assert _base_video_duration_ms(None, 102_261.0) == 103_261.0
    frames, aligned = _aligned_video_timing(108_576.0, 60)
    assert frames == 6515
    assert aligned == pytest.approx(108_583.333, abs=0.001)
    assert frames / 60 * 1000 == pytest.approx(aligned)


def test_cue_mapping_uses_upstream_top_level_cues():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        cue_for_judgment,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_events import (  # noqa: E501
        LxchuAir,
        LxchuNote,
        LxchuObjectKind,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_lifecycle import (  # noqa: E501
        LxchuJudgment,
        LxchuJudgeComponent,
    )

    def cues(
        note: LxchuNote,
        *,
        component: LxchuJudgeComponent = LxchuJudgeComponent.NOTE,
        phase: int = 0,
    ):
        return cue_for_judgment(
            note,
            LxchuJudgment(0, 0.0, 0, component, phase),
        )

    assert cues(LxchuNote(LxchuObjectKind.TAP, 0, 0, 1, 1)) == (60,)
    assert cues(LxchuNote(LxchuObjectKind.FLICK, 0, 0, 1, 1)) == (60, 99)
    assert cues(LxchuNote(LxchuObjectKind.MINE, 0, 0, 1, 1)) == (60,)
    assert cues(LxchuNote(LxchuObjectKind.HOLD, 0, 1, 1, 1)) == (92,)
    assert cues(
        LxchuNote(
            LxchuObjectKind.HOLD,
            0,
            1,
            1,
            1,
            ex_effect="up",
        )
    ) == (46, 92)
    assert cues(LxchuNote(LxchuObjectKind.SLIDE, 0, 1, 1, 1)) == (95,)
    assert cues(LxchuNote(LxchuObjectKind.CRUSH, 0, 1, 1, 1)) == (578,)
    assert cues(
        LxchuNote(
            LxchuObjectKind.TAP,
            0,
            0,
            1,
            1,
            attachments=(LxchuAir("up"),),
        ),
        component=LxchuJudgeComponent.AIR,
    ) == (58,)
    assert cues(
        LxchuNote(
            LxchuObjectKind.TAP,
            0,
            0,
            1,
            1,
            attachments=(LxchuAir("down"),),
        ),
        component=LxchuJudgeComponent.AIR,
    ) == (306,)


def test_cue_script_expands_children_and_50ms_stop():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
    )

    sample = _wav(np.ones(4800, dtype=np.float32) * 0.25)
    library = object.__new__(SfxLibrary)
    library._wav = {"sfx/pcm/4": sample, "sfx/pcm/5": sample}
    library._sample_meta = {}
    library._combo_state = {}
    library.cues = {
        "54": {
            "combo": None,
            "voices": [
                {
                    "sample": "sfx/pcm/4",
                    "delayMilliseconds": 0,
                }
            ],
        },
        "57": {
            "combo": None,
            "voices": [
                {
                    "sample": "sfx/pcm/5",
                    "delayMilliseconds": 10,
                }
            ],
        },
        "60": {"combo": None, "voices": []},
    }
    clips = library.cue_clips(60, seconds=0.0)
    assert [(clip.delay_ms, clip.gain) for clip in clips] == [(0.0, 1.0), (10.0, 1.0)]
    with wave.open(io.BytesIO(clips[0].wav), "rb") as first:
        assert first.getnframes() == 2640  # stop 50ms + 最短 5ms release
    with wave.open(io.BytesIO(clips[1].wav), "rb") as second:
        assert second.getnframes() == 2160  # delay 10ms, stop 50ms, release 5ms


def test_combo_cue_picks_each_voice_in_start_order():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
    )

    library = object.__new__(SfxLibrary)
    library._wav = {
        "a": _wav(np.ones(480, dtype=np.float32) * 0.1),
        "b": _wav(np.ones(480, dtype=np.float32) * 0.2),
        "c": _wav(np.ones(480, dtype=np.float32) * 0.3),
    }
    library._sample_meta = {}
    library._combo_state = {}
    library.cues = {
        "47": {
            "combo": {"reset": 30, "wrap": 0, "initialMicroseconds": 0},
            "voices": [
                {"sample": "a", "delayMilliseconds": 0},
                {"sample": "b", "delayMilliseconds": 0},
                {"sample": "c", "delayMilliseconds": 0},
            ],
        },
        "60": {"combo": None, "voices": []},
        "54": {"combo": None, "voices": []},
        "57": {"combo": None, "voices": []},
        "92": {"combo": None, "voices": []},
    }
    picked = []
    for seconds in (0.0, 0.01, 0.02, 0.1):
        clips = library.cue_clips(47, seconds=seconds)
        assert len(clips) == 1
        with wave.open(io.BytesIO(clips[0].wav), "rb") as result:
            samples = np.frombuffer(result.readframes(result.getnframes()), dtype="<i2")
            picked.append(round(float(samples.reshape(-1, 2)[0, 0]) / 32767, 1))
    assert picked == [0.1, 0.2, 0.3, 0.1]
    assert library._combo_state[47][0] == 0


def test_loop_sample_extends_until_stop_before_release():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
    )

    data = _wav(np.ones(480, dtype=np.float32) * 0.25)  # 10ms at 48k
    library = object.__new__(SfxLibrary)
    library._wav = {"loop": data}
    library._sample_meta = {
        "loop": {
            "loopStart": 240,
            "loopEnd": 480,
        }
    }
    library._combo_state = {}
    library.cues = {
        "1": {
            "combo": None,
            "voices": [
                {
                    "sample": "loop",
                    "delayMilliseconds": 0,
                    "releaseMilliseconds": 0,
                }
            ],
        },
        "92": {"combo": None, "voices": []},
        "47": {"combo": None, "voices": []},
        "54": {"combo": None, "voices": []},
    }
    # 子 cue 1 不在 92 的公开 program 中，直接验证单 cue 的 loop 时长。
    clip = library._stopped_wav(
        "loop",
        data,
        play_ms=20.0,
        release_ms=0.0,
        release_curve=0,
        release_amount=1.0,
    )
    with wave.open(io.BytesIO(clip), "rb") as result:
        assert result.getnframes() == 960


def test_one_shot_release_starts_at_stop_not_before_natural_end():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
    )

    library = object.__new__(SfxLibrary)
    library._sample_meta = {"one": {"loopStart": 0, "loopEnd": 0}}
    library._wav = {"one": _wav(np.ones(1920, dtype=np.float32) * 0.25)}  # 40ms
    clip = library._stopped_wav(
        "one",
        library._wav["one"],
        play_ms=30.0,
        release_ms=20.0,
        release_curve=0,
        release_amount=1.0,
    )
    with wave.open(io.BytesIO(clip), "rb") as result:
        samples = np.frombuffer(
            result.readframes(result.getnframes()),
            dtype="<i2",
        )
    assert len(samples) == 1920
    assert samples[1439] == 8191
    assert samples[1440] == 8191
    assert samples[1441] < samples[1440]
    assert samples[-1] < samples[1440]


def test_one_shot_that_ends_before_stop_is_not_faded_early():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
    )

    library = object.__new__(SfxLibrary)
    library._sample_meta = {"one": {"loopStart": 0, "loopEnd": 0}}
    library._wav = {"one": _wav(np.ones(1200, dtype=np.float32) * 0.25)}  # 25ms
    clip = library._stopped_wav(
        "one",
        library._wav["one"],
        play_ms=50.0,
        release_ms=20.0,
        release_curve=0,
        release_amount=1.0,
    )
    with wave.open(io.BytesIO(clip), "rb") as result:
        samples = np.frombuffer(
            result.readframes(result.getnframes()),
            dtype="<i2",
        )
    assert len(samples) == 1200
    assert set(samples.tolist()) == {8191}


def test_release_curve_uses_sixty_four_point_webaudio_interpolation():
    """非线性 release 必须通过 64 个控制点线性插值，而非逐样本直接求曲线。"""
    import numpy as np

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        RELEASE_POINTS,
        _release_curve,
        _release_progress,
        _interpolated_release_gain,
    )

    curve = _release_curve(2, 1.0)
    assert len(curve) == RELEASE_POINTS
    midpoint = np.array([0.5 / (RELEASE_POINTS - 1)], dtype="f4")
    interpolated = _interpolated_release_gain(2, 1.0, midpoint)[0]
    expected_points = float((curve[0] + curve[1]) * 0.5)
    continuous = 1.0 - _release_progress(2, float(midpoint[0]), 1.0)
    assert float(interpolated) == pytest.approx(expected_points)
    assert abs(float(interpolated) - continuous) > 1e-5


def test_single_frame_sfx_sample_is_skipped_like_browser_player():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
        autoplay_sfx,
    )

    text = "\n".join(
        (
            "&format=lxchu/1",
            "&id=1",
            "&title=Single frame",
            "&artist=Test",
            "&chart_3=",
            "bpm 0 120",
            "tap 384 0-3",
            "",
        )
    )
    score = parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER))
    lifecycle = LxchuLifecycle(score)
    library = object.__new__(SfxLibrary)
    library._wav = {
        "sfx/one-frame": _wav(np.ones(1, dtype=np.float32) * 0.5),
    }
    library._sample_meta = {}
    library._combo_state = {}
    library.cues = {
        "54": {
            "combo": None,
            "voices": [{"sample": "sfx/one-frame", "delayMilliseconds": 0}],
        },
        "57": {
            "combo": None,
            "voices": [{"sample": "sfx/one-frame", "delayMilliseconds": 0}],
        },
        "60": {"combo": None, "voices": []},
    }
    assert autoplay_sfx(score, lifecycle, library) == ()


def test_sfx_sample_rejects_decoded_length_mismatch(monkeypatch):
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import sfx
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
    )

    entry = SimpleNamespace(
        kind="sample",
        meta={
            "frames": 1,
            "channels": 2,
            "sampleRate": 48_000,
            "codec": "flac",
        },
    )
    library = object.__new__(SfxLibrary)
    library.pack = SimpleNamespace(
        entries={"bad": entry},
        read=lambda _name: b"flac",
    )
    library.ffmpeg = "ffmpeg"
    library._wav = {}
    library._sample_meta = {}
    monkeypatch.setattr(
        sfx.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(stdout=b"\0" * 8),
    )
    with pytest.raises(ValueError, match="长度与元数据不一致"):
        library.sample_wav("bad")


@pytest.mark.parametrize(
    ("channels", "values", "expected"),
    [
        (1, (16384,), (16384, 16384)),
        (2, (12000, -12000), (12000, -12000)),
        (3, (12000, -12000, 16000), (12000, -12000)),
        (4, (16384, -16384, 16384, -16384), (16383, -16383)),
        (5, (12000, -12000, 1000, 2000, 3000), (12000, -12000)),
        (6, (0, 0, 16384, 32767, 16384, -16384), (23169, 0)),
        (7, (12000, -12000, 1000, 2000, 3000, 4000, 5000), (12000, -12000)),
    ],
)
def test_sfx_sample_applies_webaudio_speaker_channel_mixing(
    channels,
    values,
    expected,
):
    """4/6 声道按 speaker layout 下混，其余布局走 discrete fallback。"""
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
    )

    raw = np.asarray(values, dtype="<i2").tobytes()
    entry = SimpleNamespace(
        kind="sample",
        meta={
            "frames": 1,
            "channels": channels,
            "sampleRate": 48_000,
        },
    )
    library = object.__new__(SfxLibrary)
    library.pack = SimpleNamespace(
        entries={"voice": entry},
        read=lambda _name: raw,
    )
    library.ffmpeg = "ffmpeg"
    library._wav = {}
    library._sample_meta = {}
    library._combo_state = {}

    decoded = library.sample_wav("voice")
    with wave.open(io.BytesIO(decoded), "rb") as result:
        assert result.getnchannels() == 2
        assert result.getsampwidth() == 2
        assert result.getframerate() == 48_000
        assert result.getnframes() == 1
        stereo = np.frombuffer(
            result.readframes(result.getnframes()),
            dtype="<i2",
        )
    assert tuple(int(value) for value in stereo) == expected


def test_sfx_float_samples_keep_unclipped_51_peak():
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
    )

    raw = np.asarray(
        [32767, 32767, 32767, 0, 32767, 32767],
        dtype="<i2",
    ).tobytes()
    entry = SimpleNamespace(
        kind="sample",
        meta={"frames": 1, "channels": 6, "sampleRate": 48_000},
    )
    library = object.__new__(SfxLibrary)
    library.pack = SimpleNamespace(
        entries={"voice": entry},
        read=lambda _name: raw,
    )
    library.ffmpeg = "ffmpeg"
    library._wav = {}
    library._sample_meta = {}
    library._combo_state = {}

    library.sample_wav("voice")
    samples = library.sample_samples("voice")
    expected = (32767 / 32768) * (1 + 2 * np.sqrt(0.5))
    assert samples.shape == (1, 2)
    np.testing.assert_allclose(samples, expected, rtol=1e-6)
    assert float(samples.max()) > 2.3
    assert library.sample_gain("voice") == pytest.approx(expected, rel=1e-6)


def test_sfx_float_flac_keeps_dynamic_range_above_pcm16(monkeypatch):
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import sfx
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
    )

    entry = SimpleNamespace(
        kind="sample",
        meta={
            "frames": 1,
            "channels": 2,
            "sampleRate": 48_000,
            "codec": "flac",
        },
    )
    library = object.__new__(SfxLibrary)
    library.pack = SimpleNamespace(
        entries={"voice": entry},
        read=lambda _name: _flac_header(48_000, 2, 1, bits=24),
    )
    library.ffmpeg = "ffmpeg"
    library._wav = {}
    library._sample_meta = {}
    library._combo_state = {}
    monkeypatch.setattr(
        sfx.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(
            stdout=np.array([1.25, -0.5], dtype="<f4").tobytes()
        ),
    )
    samples = library.sample_samples("voice")
    np.testing.assert_array_equal(
        samples,
        [[1.25, -0.5]],
    )


def test_sfx_51_downmix_defers_peak_loss_until_destination_gain():
    """5.1 下混峰值超过 1 时不能先削顶，应通过线性 gain 留到最终混音。"""
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
    )

    raw = np.asarray(
        [32767, 32767, 32767, 0, 32767, 32767],
        dtype="<i2",
    ).tobytes()
    entry = SimpleNamespace(
        kind="sample",
        meta={"frames": 1, "channels": 6, "sampleRate": 48_000},
    )
    library = object.__new__(SfxLibrary)
    library.pack = SimpleNamespace(
        entries={"voice": entry},
        read=lambda _name: raw,
    )
    library.ffmpeg = "ffmpeg"
    library._wav = {}
    library._sample_meta = {}
    library._combo_state = {}

    decoded = library.sample_wav("voice")
    peak_gain = library.sample_gain("voice")
    expected_gain = (32767 / 32768) * (1 + 2 * np.sqrt(0.5))
    assert peak_gain == pytest.approx(expected_gain, rel=1e-6)
    with wave.open(io.BytesIO(decoded), "rb") as result:
        stored = np.frombuffer(result.readframes(1), dtype="<i2").astype("f4")
    restored = stored / np.float32(32767) * np.float32(peak_gain)
    np.testing.assert_allclose(
        restored,
        [float(expected_gain), float(expected_gain)],
        atol=2e-5,
    )
    library.cues = {
        "92": {
            "combo": None,
            "voices": [{"sample": "voice", "delayMilliseconds": 0}],
        },
    }
    clips = library.cue_clips(92, seconds=0)
    assert len(clips) == 1
    assert clips[0].gain == pytest.approx(peak_gain)


def test_sfx_51_sample_gain_reaches_autoplay_event():
    """生产 autoplay_sfx 必须把下混补偿 gain 合并进行 gain。"""
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
        autoplay_sfx,
    )

    values = np.asarray(
        [32767, 32767, 32767, 0, 32767, 32767],
        dtype="<i2",
    )
    raw = np.tile(values, (480, 1)).tobytes()
    entry = SimpleNamespace(
        kind="sample",
        meta={"frames": 480, "channels": 6, "sampleRate": 48_000},
    )
    library = object.__new__(SfxLibrary)
    library.pack = SimpleNamespace(
        entries={"voice": entry},
        read=lambda _name: raw,
    )
    library.ffmpeg = "ffmpeg"
    library._wav = {}
    library._sample_meta = {}
    library._combo_state = {}
    library.cues = {
        "60": {
            "combo": None,
            "voices": [{"sample": "voice", "delayMilliseconds": 0}],
        },
    }
    text = "\n".join(
        (
            "&format=lxchu/1",
            "&id=1",
            "&title=SFX gain",
            "&artist=Test",
            "&chart_3=",
            "bpm 0 120",
            "tap 384 0-3",
            "",
        )
    )
    score = parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER))
    events = autoplay_sfx(score, LxchuLifecycle(score), library)
    assert len(events) == 1
    assert events[0].gain == pytest.approx(library.sample_gain("voice"))
    assert events[0].gain > 2.0


def test_sfx_flac_accepts_multichannel_sample(monkeypatch):
    """FLAC 分支必须保留源声道数并交给统一 Web Audio 下混，而不是拒绝。"""
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import sfx
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
    )

    encoded = _flac_header(48_000, 6, 1)
    raw = np.asarray([0, 0, 16384, 32767, 16384, -16384], dtype="<i2").tobytes()
    entry = SimpleNamespace(
        kind="sample",
        meta={
            "frames": 1,
            "channels": 6,
            "sampleRate": 48_000,
            "codec": "flac",
        },
    )
    library = object.__new__(SfxLibrary)
    library.pack = SimpleNamespace(
        entries={"voice": entry},
        read=lambda _name: encoded,
    )
    library.ffmpeg = "ffmpeg"
    library._wav = {}
    library._sample_meta = {}
    library._combo_state = {}
    captured = {}

    def _run(command, **kwargs):
        captured["command"] = command
        captured["input"] = kwargs["input"]
        return SimpleNamespace(stdout=raw)

    monkeypatch.setattr(sfx.subprocess, "run", _run)
    decoded = library.sample_wav("voice")
    assert captured["input"] == encoded
    command = captured["command"]
    assert "-f" in command
    assert command[command.index("-f") + 1] == "flac"
    assert "-ar" not in command
    assert "-ac" not in command
    with wave.open(io.BytesIO(decoded), "rb") as result:
        stereo = np.frombuffer(result.readframes(1), dtype="<i2")
    assert tuple(int(value) for value in stereo) == (23169, 0)


def test_sfx_flac_rejects_native_metadata_mismatch(monkeypatch):
    """Strict FLAC 校验不能靠 FFmpeg 输出选项掩盖源 rate/channels 分歧。"""
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import sfx
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
    )

    encoded = _flac_header(96_000, 6, 1)
    entry = SimpleNamespace(
        kind="sample",
        meta={
            "frames": 1,
            "channels": 2,
            "sampleRate": 48_000,
            "codec": "flac",
        },
    )
    library = object.__new__(SfxLibrary)
    library.pack = SimpleNamespace(
        entries={"voice": entry},
        read=lambda _name: encoded,
    )
    library.ffmpeg = "ffmpeg"
    library._wav = {}
    library._sample_meta = {}
    library._combo_state = {}
    monkeypatch.setattr(
        sfx,
        "_decode_flac_s16le",
        lambda *_args: pytest.fail("元数据不一致时不应开始解码"),
    )
    with pytest.raises(ValueError, match="STREAMINFO 不一致"):
        library.sample_wav("voice")


def test_sfx_raw_pcm_resamples_at_source_rate_and_scales_loop(monkeypatch):
    """非 48 kHz raw PCM 按源采样率重采样，loop 帧位置也必须同步换算。"""
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import sfx
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
    )

    source_rate = 96_000
    frames = 960
    samples = np.empty((frames, 2), dtype="<i2")
    samples[:, 0] = np.arange(frames, dtype="<i2")
    samples[:, 1] = -samples[:, 0]
    raw = samples.tobytes()
    entry = SimpleNamespace(
        kind="sample",
        meta={
            "frames": frames,
            "channels": 2,
            "sampleRate": source_rate,
            "loopStart": 480,
            "loopEnd": 960,
        },
    )
    library = object.__new__(SfxLibrary)
    library.pack = SimpleNamespace(
        entries={"voice": entry},
        read=lambda _name: raw,
    )
    library.ffmpeg = "ffmpeg"
    library._wav = {}
    library._sample_meta = {}
    library._combo_state = {}
    captured = {}

    def _run(command, **kwargs):
        captured["command"] = command
        captured["input"] = kwargs["input"]
        return SimpleNamespace(stdout=samples[::2].tobytes())

    monkeypatch.setattr(sfx.subprocess, "run", _run)
    decoded = library.sample_wav("voice")
    command = captured["command"]
    assert captured["input"] == raw
    rates = [command[index + 1] for index, item in enumerate(command) if item == "-ar"]
    assert rates == ["96000", "48000"]
    assert library._sample_meta["voice"]["loopStart"] == 240
    assert library._sample_meta["voice"]["loopEnd"] == 480
    assert entry.meta["loopStart"] == 480

    with wave.open(io.BytesIO(decoded), "rb") as result:
        assert result.getframerate() == 48_000
        assert result.getnframes() == 480

    looped = library._stopped_wav(
        "voice",
        decoded,
        play_ms=20.0,
        release_ms=0.0,
        release_curve=0,
        release_amount=1.0,
    )
    with wave.open(io.BytesIO(looped), "rb") as result:
        assert result.getframerate() == 48_000
        assert result.getnframes() == 960
