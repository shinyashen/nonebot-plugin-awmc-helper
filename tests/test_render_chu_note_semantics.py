"""中二 Notes 的 UVC、motion clock 与 material binding 纯语义测试。"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).parents[1]
MAIN = (
    ROOT
    / "local/scratch/chu_chart_video_poc/service-cache"
    / "2832637f19cb453bb6b218e02f9d3d0dcca386708ea6fd0ada0f8bf9993f7eb0.bin"
)


def _real_pack():
    if not MAIN.exists():
        pytest.skip("缺少本地 2862 主 pack")
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )

    return read_pack(MAIN.read_bytes())


def test_real_uvc_tracks_match_pack_metadata_and_sample_in_range():
    pack = _real_pack()
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (  # noqa: E501
        sample_uv_track,
        read_uv_animation,
    )

    for name, entry in pack.entries.items():
        if entry.kind != "uvc":
            continue
        animation = read_uv_animation(pack.read(name))
        assert animation.frame_count == entry.meta["frameCount"]
        assert len(animation.tracks) == len(entry.meta["tracks"])
        first = animation.tracks[0]
        output = sample_uv_track(first, 0)
        assert len(output) == 4
        assert all(math.isfinite(value) for value in output)
        last = sample_uv_track(first, first.frame_count - 1)
        assert len(last) == 4


def test_real_air_uv_samples_match_upstream_float32_bits():
    pack = _real_pack()
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (  # noqa: E501
        sample_uv_track,
        read_uv_animation,
    )

    track = read_uv_animation(pack.read("uvc/ntt_airup")).tracks[0]
    expected = {
        0.0: (0x00000000, 0x3F800000, 0x3F800000, 0x3F800000),
        0.5: (0x00000000, 0x3F81BDA1, 0x3F800000, 0x3F800000),
        1.0: (0x00000000, 0x3F8425ED, 0x3F800000, 0x3F800000),
        4.0: (0x00000000, 0x3F955555, 0x3F800000, 0x3F800000),
        60.0: (0x00000000, 0x405FFFFA, 0x3F800000, 0x3F800000),
        120.0: (0x00000000, 0x40C00000, 0x3F800000, 0x3F800000),
    }
    for frame, words in expected.items():
        values = sample_uv_track(track, frame)
        actual = tuple(int(word) for word in np.asarray(values, dtype="f4").view("u4"))
        assert actual == words


def test_real_exap_uv_is_shared_and_instance_byte_encoded():
    pack = _real_pack()
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_material import (  # noqa: E501
        read_note_model_materials,
    )

    materials = read_note_model_materials(pack, "note/model/82")
    assert [material.pass_index for material in materials.materials] == [2, 2]
    animated = materials.materials[1]
    assert animated.uv is not None
    assert not animated.uv.clocked
    assert animated.uv.instance_uv_bytes
    assert animated.uv.track_indices == (0, 1)
    assert len(animated.uv.tracks) == 2


def test_real_air_uv_is_clock_bound_and_material_pass_is_preserved():
    pack = _real_pack()
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_material import (  # noqa: E501
        read_note_model_materials,
    )

    materials = read_note_model_materials(pack, "note/model/146")
    assert [material.pass_index for material in materials.materials] == [2, 2]
    assert all(
        material.uv is not None and material.uv.clocked
        for material in materials.materials
    )


def test_real_motion_supply_covers_clock_and_shared_frame_models():
    pack = _real_pack()
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.motion_clock import (  # noqa: E501
        MotionTick,
        create_motion_supply,
    )

    supply = create_motion_supply(pack)
    frame_of = supply.at(216000.0, MotionTick(0.5, False))
    assert supply.animated("note/model/146")
    assert frame_of("note/model/146") is not None
    assert frame_of("note/model/82") is None
    assert supply.animated("note/model/133")
    assert frame_of("note/model/133") is None


def test_recorded_motion_clock_does_not_fall_back_to_shared_frame():
    pack = _real_pack()
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        NoteRuntime,
        NoteRuntimeError,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_material import (  # noqa: E501
        read_note_model_materials,
    )

    material = read_note_model_materials(pack, "note/model/133").materials[0]
    score = parse_lxchu_score(
        parse_lxchu(
            """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-3
""".lstrip(),
            ChuDifficulty.MASTER,
        )
    )
    runtime = NoteRuntime(pack, score)
    with pytest.raises(NoteRuntimeError, match="recorded motion"):
        runtime.animation_frame_for(material.model, material.mesh, 1.0)


def test_material_pass_belongs_to_each_mesh_not_the_model():
    pack = _real_pack()
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_material import (  # noqa: E501
        read_note_model_materials,
    )

    materials = read_note_model_materials(pack, "note/model/357")
    assert [material.pass_index for material in materials.materials] == [0, 2]


def test_real_2862_note_gl_bindings_use_material_pass_and_scene_pass():
    pack = _real_pack()
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        NoteInstance,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_material import (  # noqa: E501
        read_note_model_materials,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_gl_bindings import (  # noqa: E501
        build_note_gl_binding,
    )

    model = read_note_model_materials(pack, "note/model/357")
    bindings = []
    for material in model.materials:
        packet = NoteInstance(
            record=1,
            model=material.model,
            mesh=material.mesh,
            pass_index=material.pass_index,
            key=0x8100,
            depth=1.25,
            world=(1.0,) * 12,
            sort_joint=(1.0,) * 12,
            sort_distance_offset=material.sort_distance_offset,
            material_order=material.order,
            frame=0.0,
        )
        bindings.append(build_note_gl_binding(packet, material))
    assert [(item.note_pass, item.scene_pass) for item in bindings] == [(0, 8), (2, 16)]
    assert [item.program for item in bindings] == [
        material.program for material in model.materials
    ]
    assert all(item.texture_names and item.sampler_keys for item in bindings)

    tap_material = read_note_model_materials(pack, "note/model/66").materials[0]
    tap_packet = NoteInstance(
        record=4,
        model=tap_material.model,
        mesh=tap_material.mesh,
        pass_index=tap_material.pass_index,
        key=0x8000,
        depth=0.0,
        world=(1.0,) * 12,
        sort_joint=(1.0,) * 12,
    )
    commands = dict(build_note_gl_binding(tap_packet, tap_material).commands)
    assert commands[15] == 1
    assert commands[24] == 25
    assert commands[25] == 5
    assert commands[168] == 15


def test_real_exap_instance_uv_bytes_match_upstream_quantization():
    pack = _real_pack()
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        NoteInstance,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_material import (  # noqa: E501
        read_note_model_materials,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_gl_bindings import (  # noqa: E501
        quantize_instance_uv,
        build_note_gl_binding,
    )

    material = read_note_model_materials(pack, "note/model/82").materials[1]
    packet = NoteInstance(
        record=2,
        model=material.model,
        mesh=material.mesh,
        pass_index=material.pass_index,
        key=0x8A00,
        depth=-1.0,
        world=(1.0,) * 12,
        sort_joint=(1.0,) * 12,
        frame=0.0,
    )
    binding = build_note_gl_binding(packet, material)
    assert binding.uv_transform() == pytest.approx(
        (0.0, 254 / 255, 254 / 255, 254 / 255)
    )
    words = tuple(
        int(word)
        for word in np.asarray(
            quantize_instance_uv((1.0, 2.0, 3.0, 4.0)),
            dtype="f4",
        ).view("u4")
    )
    assert words == (0x3F7EFEFF, 0x3F7DFDFE, 0x3F7CFCFD, 0x3F7BFBFC)


def test_note_gl_binding_rejects_unknown_pass_and_unsynced_uv():
    pack = _real_pack()
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        NoteInstance,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_material import (  # noqa: E501
        NoteSampler,
        read_note_model_materials,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_gl_bindings import (  # noqa: E501
        NoteGlBindingError,
        sampler_key,
        scene_pass_index,
        build_note_gl_binding,
    )

    with pytest.raises(NoteGlBindingError, match="pass"):
        scene_pass_index(4, 1)
    with pytest.raises(NoteGlBindingError, match="sampler"):
        sampler_key(NoteSampler(1, 1, 2, 2, 2, 0, 2))
    material = read_note_model_materials(pack, "note/model/146").materials[0]
    packet = NoteInstance(
        record=3,
        model=material.model,
        mesh=material.mesh,
        pass_index=material.pass_index,
        key=0x8000,
        depth=0.0,
        world=(1.0,) * 12,
        sort_joint=(1.0,) * 12,
        frame=None,
    )
    with pytest.raises(NoteGlBindingError, match="frame"):
        build_note_gl_binding(packet, material)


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
