"""落雪 ``notes/motionSupply.test.ts`` 的缺失 block 迁移。"""

from __future__ import annotations

import math

import pytest


def _pack(models, resources=None):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )

    if resources is None:
        resources = {
            "uvc/ntt_airup": {"frameCount": 121},
            "uvc/ntt_ahact": {"frameCount": 21},
            "uvc/ntt_extap_nml": {"frameCount": 51},
        }
    entries = {}
    for model, materials in models.items():
        name = f"note/model/{model}"
        entries[name] = PackEntry(
            name,
            "table",
            0,
            0,
            {"materials": materials},
        )
    for name, meta in resources.items():
        entries[name] = PackEntry(
            name,
            "uvc",
            0,
            0,
            meta,
        )
    return Pack(1, "chunithm", entries, b"")


def _animation(resource, *, loop=True):
    value = {
        "resource": resource,
        "tracks": [0],
        "loop": loop,
    }
    return {"uvAnimation": value}


def test_motion_supply_pause_clock_purity_and_unbound_models():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.motion_clock import (  # noqa: E501
        MotionTick,
        MotionBinding,
        motion_seed,
        motion_frame,
        create_motion_supply,
    )

    up = _animation("uvc/ntt_airup")
    act = _animation("uvc/ntt_ahact")
    extap = {
        "uvAnimation": {
            "resource": "uvc/ntt_extap_nml",
            "tracks": [0, 1],
        }
    }
    pack = _pack(
        {
            "146": [up, up],
            "178": [up],
            "342": [{}, act],
            "146~1": [up],
            "82": [extap],
            "7": [{}],
        }
    )
    frame_of = create_motion_supply(pack).at(
        216000,
        MotionTick(0.5, False),
    )
    assert frame_of("note/model/82") is None
    assert frame_of("note/model/7") is None
    assert frame_of("note/model/999") is None
    assert frame_of("note/band/hold") is None
    paused = create_motion_supply(pack).at(
        216037.5,
        MotionTick(0.5, True),
    )
    assert paused("note/model/146") == motion_frame(
        MotionBinding(120, True),
        motion_seed(216037.5, 1.0),
        MotionTick(0.5, True),
    )
    with pytest.raises(ValueError, match="model 100"):
        create_motion_supply(_pack({"100": [up]}))
    with pytest.raises(ValueError, match="loop"):
        create_motion_supply(_pack({"146": [_animation("uvc/ntt_airup", loop=False)]}))
    with pytest.raises(ValueError, match=r"uvc/ntt_airup"):
        create_motion_supply(
            _pack(
                {"146": [up]},
                {"uvc/other": {"frameCount": 5}},
            )
        )
    with pytest.raises(ValueError, match="frame count"):
        create_motion_supply(
            _pack(
                {"146": [up]},
                {"uvc/ntt_airup": {}},
            )
        )
    with pytest.raises(ValueError, match="one resource"):
        create_motion_supply(_pack({"146": [up, act]}))


def test_motion_supply_shared_frame_and_required_bindings():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.motion_clock import (  # noqa: E501
        create_motion_supply,
    )

    extap = {
        "uvAnimation": {
            "resource": "uvc/ntt_extap_nml",
            "tracks": [0, 1],
        }
    }
    up = _animation("uvc/ntt_airup")

    def shared(model: str, frame_count: int):
        return create_motion_supply(
            _pack(
                {model: [extap]},
                {"uvc/ntt_extap_nml": {"frameCount": frame_count}},
            )
        )

    shared("82", 51)
    shared("97", 51)
    shared("82~1", 51)
    for model in ("130", "81", "98"):
        with pytest.raises(ValueError, match=f"model {model}"):
            shared(model, 51)
    with pytest.raises(ValueError, match="frame count"):
        shared("82", 50)
    with pytest.raises(ValueError, match="uvc/ntt_extap_nml"):
        create_motion_supply(
            _pack(
                {"82": [extap]},
                {"uvc/other": {"frameCount": 51}},
            )
        )
    with pytest.raises(ValueError, match="mixes"):
        create_motion_supply(
            _pack(
                {"82": [up, extap]},
                {
                    "uvc/ntt_airup": {"frameCount": 121},
                    "uvc/ntt_extap_nml": {"frameCount": 51},
                },
            )
        )
    with pytest.raises(ValueError, match=r"146.*binding"):
        create_motion_supply(
            _pack({"146": [{}]}),
            required_models=("note/model/146",),
        )
    create_motion_supply(
        _pack({"146": [up]}),
        required_models=("note/model/146",),
    )
    create_motion_supply(
        _pack({"146": [{}], "7": [{}]}),
        required_models=("note/model/7",),
    )
    supply = create_motion_supply(_pack({"146": [up]}))
    with pytest.raises(ValueError, match="Unsupported timeline frame"):
        supply.at(
            math.nan,
            __import__(
                "nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.motion_clock",
                fromlist=["MotionTick"],
            ).MotionTick(0.5, False),
        )("note/model/146")


def test_motion_supply_recording_only_clocks_and_resource_checks():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.motion_clock import (  # noqa: E501
        MotionTick,
        MotionClockError,
        create_motion_supply,
    )

    damage = _animation("uvc/ntt_dmg")

    def with_mine(materials=None):
        return _pack(
            {"133": materials if materials is not None else [{}, damage, damage]},
            {"uvc/ntt_dmg": {"frameCount": 50}},
        )

    supply = create_motion_supply(with_mine())
    assert supply.animated("note/model/133")
    assert supply.at(216000, MotionTick(0.5, False))("note/model/133") is None
    with pytest.raises(ValueError, match=r"133.*binding"):
        create_motion_supply(
            _pack({"133": [{}]}),
            required_models=("note/model/133",),
        )
    create_motion_supply(
        with_mine(),
        required_models=("note/model/133",),
    )
    with pytest.raises(ValueError, match=r"uvc/ntt_dmg"):
        create_motion_supply(
            _pack(
                {"133": [damage]},
                {"uvc/other": {"frameCount": 50}},
            )
        )
    with pytest.raises(ValueError, match="frame count"):
        create_motion_supply(
            _pack(
                {"133": [damage]},
                {"uvc/ntt_dmg": {}},
            )
        )
    assert MotionClockError
