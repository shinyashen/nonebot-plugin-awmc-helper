"""中二 judge-timing 二进制配置测试。"""

import struct

import pytest


def _config(*, threshold: float = -0.5) -> bytes:
    data = bytearray(0xB0C)
    struct.pack_into("<f", data, 0xB04, threshold)
    struct.pack_into("<f", data, 0x708, -0.5)
    struct.pack_into("<f", data, 0x710, 3.0)
    return bytes(data)


def test_judge_timing_reads_autoplay_threshold():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        JudgeTimingConfig,
    )

    config = JudgeTimingConfig.from_bytes(_config())
    assert config.autoplay_threshold_frames == -0.5
    assert config.autoplay_threshold_ms == pytest.approx(-1000 / 120)
    assert config.fields[0x708] == -0.5
    assert config.fields[0x710] == 3.0


def test_judge_timing_rejects_wrong_size_and_non_finite_threshold():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        JudgeTimingConfig,
        JudgeTimingFormatError,
    )

    with pytest.raises(JudgeTimingFormatError, match="长度"):
        JudgeTimingConfig.from_bytes(b"short")
    with pytest.raises(JudgeTimingFormatError, match="有限值"):
        JudgeTimingConfig.from_bytes(_config(threshold=float("nan")))
