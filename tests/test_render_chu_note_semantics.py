"""中二 Notes 的 UVC、motion clock 与 material binding 纯语义测试。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).parents[1]


def test_motion_supply_uses_model_clock_ranges_and_pause_gate():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.motion_clock import (  # noqa: E501
        MotionTick,
        MotionBinding,
        motion_seed,
        motion_frame,
        create_motion_supply,
    )

    def model(name: str, resources: list[str], *, clocked: bool) -> PackEntry:
        return PackEntry(
            name=name,
            kind="table",
            offset=0,
            length=0,
            meta={
                "materials": [
                    {
                        "uvAnimation": {
                            "resource": resource,
                            "tracks": [0],
                            **({"loop": True} if clocked else {}),
                        }
                    }
                    for resource in resources
                ]
            },
        )

    entries = {
        "note/model/146": model("note/model/146", ["uvc/up"], clocked=True),
        "note/model/178": model("note/model/178", ["uvc/up"], clocked=True),
        "note/model/82": model("note/model/82", ["uvc/shared"], clocked=False),
        "uvc/up": PackEntry("uvc/up", "uvc", 0, 0, {"frameCount": 121}),
        "uvc/shared": PackEntry(
            "uvc/shared",
            "uvc",
            0,
            0,
            {"frameCount": 51},
        ),
    }
    pack = Pack(version=1, engine="chunithm", entries=entries, data=b"")
    supply = create_motion_supply(pack)
    tick = MotionTick(0.5, False)
    frame_of = supply.at(216037.5, tick)
    expected_up = motion_frame(
        MotionBinding(120, True),
        motion_seed(216037.5, 1.0),
        tick,
    )
    assert (
        np.asarray(frame_of("note/model/146"), dtype="f4").view("u4")[()] == 0x42180000
    )
    assert frame_of("note/model/146") == expected_up
    assert (
        np.asarray(frame_of("note/model/178"), dtype="f4").view("u4")[()] == 0x41780000
    )
    assert frame_of("note/model/82") is None
    paused = supply.at(216037.5, MotionTick(0.5, True))
    assert paused("note/model/178") is not None


def test_note_material_rejects_model_material_mismatch():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_material import (  # noqa: E501
        NoteMaterialError,
        read_note_model_materials,
    )

    pack = Pack(
        1,
        "chunithm",
        {
            "note/model/1": PackEntry(
                "note/model/1",
                "table",
                0,
                0,
                {"meshes": ["mesh/a", "mesh/b"], "materials": []},
            )
        },
        b"",
    )
    with pytest.raises(NoteMaterialError, match="materials"):
        read_note_model_materials(pack, "note/model/1")
