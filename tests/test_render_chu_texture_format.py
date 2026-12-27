"""落雪 ``assets/textureFormat.test.ts`` 的迁移。"""

from __future__ import annotations

import pytest

DESKTOP = {
    "s3tc": True,
    "astc": False,
    "etc2": False,
    "mobile": False,
    "device_memory_gb": 8,
    "max_texture_size": 16384,
}
PHONE_LOW = {
    "s3tc": False,
    "astc": True,
    "etc2": True,
    "mobile": True,
    "device_memory_gb": 4,
    "max_texture_size": 4096,
}
PHONE_HIGH = {
    "s3tc": False,
    "astc": True,
    "etc2": True,
    "mobile": True,
    "device_memory_gb": 8,
    "max_texture_size": 8192,
}
BARE = {
    "s3tc": False,
    "astc": False,
    "etc2": False,
    "mobile": True,
    "device_memory_gb": None,
    "max_texture_size": 4096,
}


def _signals(**values):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.texture_format import (  # noqa: E501
        DeviceSignals,
    )

    return DeviceSignals(**values)


def test_texture_target_selection_and_overrides():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.texture_format import (  # noqa: E501
        TextureChoice,
        choose_texture_target,
    )

    desktop = _signals(**DESKTOP)
    assert choose_texture_target(desktop, None) == TextureChoice(
        "bc",
        False,
        False,
    )
    assert choose_texture_target(_signals(**PHONE_LOW), None).target == "astc"
    assert choose_texture_target(_signals(**PHONE_HIGH), None).target == "astc"
    assert (
        choose_texture_target(
            _signals(**{**PHONE_LOW, "astc": False}),
            None,
        ).target
        == "etc2"
    )
    assert choose_texture_target(_signals(**BARE), None) == TextureChoice(
        "rgba8",
        True,
        False,
    )
    assert (
        choose_texture_target(
            _signals(**{**DESKTOP, "astc": True}),
            "astc",
        ).target
        == "astc"
    )
    assert choose_texture_target(
        _signals(**BARE),
        "compare",
    ) == TextureChoice("rgba8", False, True)
    assert choose_texture_target(desktop, "etc2").target == "bc"
    assert choose_texture_target(desktop, "foo").target == "bc"


@pytest.mark.parametrize(
    ("data_mobile", "agent", "expected"),
    [
        (True, "desktop", True),
        (False, "Android Mobile", False),
        (None, "Mozilla/5.0 Android Mobile", True),
        (None, "Mozilla/5.0 Windows", False),
    ],
)
def test_mobile_device_detection(data_mobile, agent, expected):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.texture_format import (  # noqa: E501
        is_mobile_device,
    )

    assert (
        is_mobile_device(
            user_agent=agent,
            user_agent_data_mobile=data_mobile,
        )
        is expected
    )
