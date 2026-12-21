"""中二离线音频混音测试。"""

import io
import wave
import shutil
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


def test_real_sfx_pack_expands_public_cue_scripts():
    pack_path = (
        Path(__file__).parents[1]
        / "local/scratch/chu_chart_video_poc/cache_packs/chunithm-sfx.bin"
    )
    if not pack_path.exists() or shutil.which("ffmpeg") is None:
        pytest.skip("缺少本地真实 SFX pack")
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )

    library = SfxLibrary(
        read_pack(pack_path.read_bytes(), expected_engine="chunithm-sfx"),
        ffmpeg="ffmpeg",
    )
    tap = library.cue_clips(60, seconds=1.0)
    assert len(tap) == 2
    assert [clip.delay_ms for clip in tap] == [0.0, 0.0]
    for clip in tap:
        with wave.open(io.BytesIO(clip.wav), "rb") as result:
            assert result.getnchannels() == 2
            assert result.getnframes() == 26_400  # 50ms script stop + 500ms release
    hold = library.cue_clips(92, seconds=2.0, stop_after_ms=30.0)
    assert len(hold) >= 2
    assert all(0 <= clip.delay_ms < 30 for clip in hold)
