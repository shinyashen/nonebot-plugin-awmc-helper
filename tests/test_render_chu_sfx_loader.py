"""落雪 ``audio/sfx.ts::loadSfxLibrary`` 的资源装载合同。"""

from __future__ import annotations

import json

import numpy as np
import pytest


def _pack(*, meta=None, raw: bytes = b"", cue_table=None):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )

    voices = json.dumps(
        cue_table
        or {
            "sampleRate": 48000,
            "cues": {
                "1": {
                    "combo": None,
                    "voices": [
                        {
                            "track": 0,
                            "sample": "sfx/a",
                            "delayMilliseconds": 0,
                            "releaseMilliseconds": 5,
                            "releaseCurve": 0,
                            "releaseAmount": 1,
                        }
                    ],
                }
            },
        }
    ).encode()
    data = voices + raw
    entries = {
        "sfx/voices": PackEntry(
            "sfx/voices",
            "table",
            0,
            len(voices),
            {},
        ),
        "sfx/a": PackEntry(
            "sfx/a",
            "sample",
            len(voices),
            len(raw),
            meta
            or {
                "frames": 2,
                "channels": 2,
                "sampleRate": 48_000,
                "loopStart": 0,
                "loopEnd": 0,
            },
        ),
    }
    return Pack(1, "chunithm-sfx", entries, data)


def test_load_sfx_library_decodes_raw_pcm_as_binary32_buffers():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio_sfx_loader import (  # noqa: E501
        load_sfx_library,
    )

    samples = np.array(
        [[16384, -16384], [8192, 0]],
        dtype="<i2",
    )
    library = load_sfx_library(_pack(raw=samples.tobytes()))
    assert library.sample_rate == 48_000
    voice = library.cues[1].voices[0]
    assert voice.sample == "sfx/a"
    sample = library.buffers["sfx/a"]
    assert sample.frames == 2
    np.testing.assert_array_equal(sample.buffer.get_channel_data(0), [0.5, 0.25])
    np.testing.assert_array_equal(sample.buffer.get_channel_data(1), [-0.5, 0.0])


def test_load_sfx_library_validates_flac_metadata():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio_sfx_loader import (  # noqa: E501
        DecodedFlac,
        load_sfx_library,
    )

    pack = _pack(
        meta={
            "frames": 2,
            "channels": 2,
            "sampleRate": 96_000,
            "loopStart": 0,
            "loopEnd": 0,
            "codec": "flac",
        },
        raw=b"flac",
    )
    good = DecodedFlac(
        np.zeros((2, 2), dtype="f4"),
        sample_rate=96_000,
        channels=2,
    )
    library = load_sfx_library(pack, decode_flac=lambda _raw: good)
    assert library.buffers["sfx/a"].frames == 2

    wrong_rate = DecodedFlac(
        np.zeros((2, 2), dtype="f4"),
        sample_rate=48_000,
        channels=2,
    )
    with pytest.raises(ValueError, match="disagrees"):
        load_sfx_library(pack, decode_flac=lambda _raw: wrong_rate)


def test_load_sfx_library_rejects_unknown_codec_and_truncated_pcm():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.audio_sfx_loader import (  # noqa: E501
        load_sfx_library,
    )

    unknown = _pack(
        meta={
            "frames": 1,
            "channels": 2,
            "sampleRate": 48_000,
            "loopStart": 0,
            "loopEnd": 0,
            "codec": "vorbis",
        },
    )
    with pytest.raises(ValueError, match="Unsupported SFX codec"):
        load_sfx_library(unknown)
    with pytest.raises(ValueError, match="长度不一致"):
        load_sfx_library(_pack(raw=b"\0\0"))
