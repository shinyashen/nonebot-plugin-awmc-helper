"""中二 Notes canonical packet 与 band 几何契约。"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).parents[1]
SCRATCH = ROOT / "local/scratch/chu_chart_video_poc"
CAMERA_A = (
    1.0,
    0.0,
    0.0,
    0.0,
    0.0,
    0.9620936512947083,
    -0.27271944284439087,
    -42.83967971801758,
    0.0,
    0.27271944284439087,
    0.9620936512947083,
    -57.87712860107422,
    0.0,
    0.0,
    0.0,
    1.0,
)
CAMERA_B = (
    2.298853635787964,
    0.0,
    0.0,
    0.0,
    0.0,
    4.086851119995117,
    0.0,
    0.0,
    0.0,
    0.0,
    -1.0006670951843262,
    -1.0006670951843262,
    0.0,
    0.0,
    -1.0,
    0.0,
)


def _pack_with(entries: list[dict[str, object]], payload: bytes = b"") -> bytes:
    base = 12
    for _ in range(3):
        adjusted = [
            {**entry, "offset": base + int(entry["offset"])} for entry in entries
        ]
        index = json.dumps(
            {"version": 1, "engine": "chunithm", "entries": adjusted}
        ).encode()
        next_base = 12 + len(index)
        if next_base == base:
            break
        base = next_base
    return b"CHUNPACK" + struct.pack("<I", len(index)) + index + payload


def _sort_depth():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sort_depth import (
        SortDepthEnvironment,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_camera import (  # noqa: E501
        FIELD_CAMERA_UP,
        FIELD_CAMERA_EYE,
        FIELD_VIEW_PROJECTION,
        FieldCameraFrame,
    )

    return FieldCameraFrame(
        camera_a=CAMERA_A,
        camera_b=CAMERA_B,
        view_projection=FIELD_VIEW_PROJECTION,
        eye=FIELD_CAMERA_EYE,
        up=FIELD_CAMERA_UP,
        environment=SortDepthEnvironment(fpcw=0x037F, mxcsr=0x1F80),
        sample_sha256="",
        initial_sha256="",
    ).sort_depth_camera()


def _ground_states(score):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        GROUND_MAIN_PART,
        GROUND_TAIL_PART,
        ObservedGroundStates,
        slide_joint_part,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_events import (  # noqa: E501
        LxchuAirModelEvent,
    )

    events: list[LxchuAirModelEvent] = []
    for index, note in enumerate(score.notes):
        if note.kind.value in {"crush", "sla"}:
            continue
        events.append(LxchuAirModelEvent(0.0, index, GROUND_MAIN_PART, True))
        if note.kind.value == "hold":
            events.append(LxchuAirModelEvent(0.0, index, GROUND_TAIL_PART, True))
        if note.kind.value == "slide":
            for joint, segment in enumerate(note.segments):
                if joint == len(note.segments) - 1 or segment.shown:
                    events.append(
                        LxchuAirModelEvent(
                            0.0,
                            index,
                            slide_joint_part(joint),
                            True,
                        )
                    )
    return ObservedGroundStates(len(score.notes), tuple(events))


def _band_entry(name: str, layer: int) -> dict[str, object]:
    return {
        "name": name,
        "kind": "table",
        "offset": 0,
        "length": 0,
        "meta": {
            "initialKey": 34176,
            "layer": layer,
            "pass": 2,
            "sortPosition": [4, 1.5, -250],
            "sortDistanceOffset": 0.6000000238418579,
        },
    }


def _model_entry(model_id: int) -> dict[str, object]:
    mesh = f"mesh/{model_id}"
    return {
        "name": f"note/model/{model_id}",
        "kind": "table",
        "offset": 0,
        "length": 0,
        "meta": {
            "units": 4,
            "initialKey": 0x9000,
            "layer": 2,
            "pass": 2,
            "widthBase": 15,
            "widthStepI32": -1,
            "meshes": [mesh],
            "materials": [
                {
                    "mesh": mesh,
                    "program": "test",
                    "pass": 2,
                    "sortDistanceOffset": 0,
                    "textures": [],
                    "uniforms": {},
                    "commands": [],
                }
            ],
        },
    }


def test_note_placement_sort_key_and_width_priority():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        sort_key,
        lane_position,
        width_priority,
    )

    assert lane_position(8, 1) == pytest.approx(2.0)
    assert lane_position(0, 8) == pytest.approx(-16.0)
    assert width_priority(1, 15, -1) == 15
    assert width_priority(16, 15, -1) == 0
    assert sort_key(0x8000, 23, 15) == 0x970F


def test_hold_band_clips_depth_and_keeps_six_vertices():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.bands_runtime import (  # noqa: E501
        DEPTH_FAR,
        DEPTH_NEAR,
        hold_band,
    )

    pack = read_pack(_pack_with([_band_entry("note/band/hold", 15)]))
    camera = _sort_depth()
    draw = hold_band(
        pack=pack,
        sort_depth_camera=camera,
        lane=7.5,
        width=4,
        start_z=-800,
        end_z=100,
        mode=0,
        phase=0,
        profile="note/band/hold",
    )
    assert draw is not None
    assert len(draw.vertices) == 6
    assert all(DEPTH_NEAR <= vertex.z <= DEPTH_FAR for vertex in draw.vertices)
    assert all(math.isfinite(vertex.x) for vertex in draw.vertices)
    assert draw.pass_index == 2
    assert draw.key == 0x8F0C
    assert draw.depth == pytest.approx(
        camera.primitive((4, 1.5, -250), 0.6000000238418579)
    )


def test_slide_bands_emit_three_layers_with_reference_uvs():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.bands_runtime import (  # noqa: E501
        SlidePoint,
        slide_bands,
    )

    pack = read_pack(
        _pack_with(
            [
                _band_entry("note/band/slide/4/1", 16),
                _band_entry("note/band/slide/3/2", 17),
                _band_entry("note/band/slide/3/3", 18),
            ]
        )
    )
    camera = _sort_depth()
    draws = slide_bands(
        pack=pack,
        sort_depth_camera=camera,
        priority_width=4,
        points=(
            SlidePoint(2, 4, -500, 1000, 1),
            SlidePoint(6, 4, -300, 1200, 1),
            SlidePoint(12, 2, -100, 1400, 1),
        ),
        now_ms=900,
        mode=1,
        phase=1000,
        body_profile="note/band/slide/4/1",
        centre_profile="note/band/slide/3/2",
        pulse_profile="note/band/slide/3/3",
    )
    assert [draw.layer for draw in draws] == ["body", "centre", "pulse"]
    assert [draw.profile for draw in draws] == [
        "note/band/slide/4/1",
        "note/band/slide/3/2",
        "note/band/slide/3/3",
    ]
    assert draws[0].scalar > 1
    assert all(len(draw.vertices) % 6 == 0 for draw in draws)
    assert any(vertex.u == pytest.approx(0.15) for vertex in draws[0].vertices)
    assert any(vertex.u == pytest.approx(0.85) for vertex in draws[0].vertices)
    expected_depth = camera.primitive((4, 1.5, -250), 0.6000000238418579)
    assert [(draw.pass_index, draw.key, draw.depth) for draw in draws] == [
        (2, 0x900C, expected_depth),
        (2, 0x910C, expected_depth),
        (2, 0x920C, expected_depth),
    ]


def test_note_runtime_builds_model_packet_from_pack_metadata():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        NoteRuntime,
    )

    pack = read_pack(
        _pack_with(
            [
                {
                    "name": "note/model/66",
                    "kind": "table",
                    "offset": 0,
                    "length": 0,
                    "meta": {
                        "units": 16,
                        "initialKey": 34176,
                        "layer": 23,
                        "pass": 1,
                        "widthBase": 15,
                        "widthStepI32": -1,
                        "meshes": ["mesh/test"],
                        "materials": [
                            {
                                "mesh": "mesh/test",
                                "program": "test",
                                "pass": 2,
                                "sortDistanceOffset": 0,
                                "textures": [],
                                "uniforms": {},
                                "commands": [],
                            }
                        ],
                    },
                }
            ]
        )
    )
    chart = """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-15
""".lstrip()
    score = parse_lxchu_score(parse_lxchu(chart, ChuDifficulty.MASTER))
    result = NoteRuntime(
        pack,
        score,
        sort_depth_camera=_sort_depth(),
        ground_states=_ground_states(score),
    ).evaluate(1.9)
    assert not result.unsupported
    assert len(result.instances) == 1
    packet = result.instances[0]
    assert packet.model == "note/model/66"
    assert packet.mesh == "mesh/test"
    assert packet.pass_index == 2
    assert packet.key == 0x9700
    assert all(math.isfinite(value) for value in packet.world)


def test_note_runtime_does_not_own_air_attachments():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        NoteRuntime,
    )

    pack = read_pack(
        _pack_with(
            [
                {
                    "name": "note/model/66",
                    "kind": "table",
                    "offset": 0,
                    "length": 0,
                    "meta": {
                        "units": 16,
                        "initialKey": 34176,
                        "layer": 23,
                        "pass": 2,
                        "widthBase": 15,
                        "widthStepI32": -1,
                        "meshes": ["mesh/test"],
                        "materials": [
                            {
                                "mesh": "mesh/test",
                                "program": "test",
                                "pass": 2,
                                "sortDistanceOffset": 0,
                                "textures": [],
                                "uniforms": {},
                                "commands": [],
                            }
                        ],
                    },
                }
            ]
        )
    )
    chart = """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-15
  air up
""".lstrip()
    score = parse_lxchu_score(parse_lxchu(chart, ChuDifficulty.MASTER))
    result = NoteRuntime(
        pack,
        score,
        sort_depth_camera=_sort_depth(),
        ground_states=_ground_states(score),
    ).evaluate(1.9)
    assert not result.unsupported
    assert {packet.model for packet in result.instances} == {"note/model/66"}


def test_note_runtime_defaults_to_lifecycle_ground_observations():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        GROUND_MAIN_PART,
        NoteRuntime,
    )

    pack = read_pack(
        _pack_with(
            [
                {
                    "name": "note/model/66",
                    "kind": "table",
                    "offset": 0,
                    "length": 0,
                    "meta": {
                        "units": 16,
                        "initialKey": 34176,
                        "layer": 23,
                        "pass": 2,
                        "widthBase": 15,
                        "widthStepI32": -1,
                        "meshes": ["mesh/test"],
                        "materials": [
                            {
                                "mesh": "mesh/test",
                                "program": "test",
                                "pass": 2,
                                "sortDistanceOffset": 0,
                                "textures": [],
                                "uniforms": {},
                                "commands": [],
                            }
                        ],
                    },
                }
            ]
        )
    )
    score = parse_lxchu_score(
        parse_lxchu(
            """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-15
""".lstrip(),
            ChuDifficulty.MASTER,
        )
    )
    runtime = NoteRuntime(pack, score, sort_depth_camera=_sort_depth())
    result = runtime.evaluate(1.9)
    assert [packet.model for packet in result.instances] == ["note/model/66"]
    assert runtime.score.air_model_events
    assert runtime.ground_states.has(0, GROUND_MAIN_PART)


def test_note_runtime_skips_sla_and_nonclosing_slide_joints():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        GROUND_MAIN_PART,
        NoteRuntime,
        ObservedGroundStates,
        slide_joint_part,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_events import (  # noqa: E501
        LxchuAirModelEvent,
    )

    sla = parse_lxchu_score(
        parse_lxchu(
            """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
sla 384..768 0-3 1
""".lstrip(),
            ChuDifficulty.MASTER,
        )
    )
    empty = Pack(1, "chunithm", {}, b"")
    assert (
        NoteRuntime(
            empty,
            sla,
            sort_depth_camera=_sort_depth(),
        )
        .evaluate(1.5)
        .instances
        == ()
    )

    slide_pack = read_pack(
        _pack_with(
            [
                {
                    "name": "note/model/30",
                    "kind": "table",
                    "offset": 0,
                    "length": 0,
                    "meta": {
                        "units": 4,
                        "initialKey": 0x9000,
                        "layer": 2,
                        "pass": 2,
                        "widthBase": 15,
                        "widthStepI32": -1,
                        "meshes": ["mesh/joint"],
                        "materials": [
                            {
                                "mesh": "mesh/joint",
                                "program": "test",
                                "pass": 2,
                                "sortDistanceOffset": 0,
                                "textures": [],
                                "uniforms": {},
                                "commands": [],
                            }
                        ],
                    },
                },
                _band_entry("note/band/slide/4/1", 2),
                _band_entry("note/band/slide/3/2", 3),
                _band_entry("note/band/slide/3/3", 4),
            ]
        )
    )
    slide = parse_lxchu_score(
        parse_lxchu(
            """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
slide 384 0-3 ~> 576 4-7 -> 768 8-11
""".lstrip(),
            ChuDifficulty.MASTER,
        )
    )
    states = ObservedGroundStates(
        1,
        (
            LxchuAirModelEvent(0.0, 0, GROUND_MAIN_PART, False),
            LxchuAirModelEvent(0.0, 0, slide_joint_part(1), True),
        ),
    )
    runtime = NoteRuntime(
        slide_pack,
        slide,
        sort_depth_camera=_sort_depth(),
        ground_states=states,
    )
    assert runtime.lifecycle.snapshot(round(3.5 * 120)).notes
    assert states.shown_at(0, slide_joint_part(1), round(3.5 * 120))
    result = runtime.evaluate(3.5)
    assert [packet.model for packet in result.instances] == ["note/model/30"]


def test_production_hold_band_uses_body_end_region_and_carried_statics():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        NoteRuntime,
        note_depth,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_events import (  # noqa: E501
        region_key_at,
    )

    pack = read_pack(
        _pack_with(
            [
                _model_entry(46),
                _model_entry(286),
                _band_entry("note/band/hold", 15),
            ]
        )
    )
    score = parse_lxchu_score(
        parse_lxchu(
            """
&format=lxchu/1
&title=HOLD
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
speed:7 0..768 2
sla 0..1536 0-3 7
hold 0..384 0-3
  airhold -> 768
""".lstrip(),
            ChuDifficulty.MASTER,
        )
    )
    lifecycle = LxchuLifecycle(score)
    runtime = NoteRuntime(
        pack,
        lifecycle.score,
        lifecycle,
        sort_depth_camera=_sort_depth(),
    )
    result = runtime.evaluate(1.8)

    note = lifecycle.score.notes[1]
    assert note.kind.value == "hold"
    assert note.body_end_tick == 384
    assert note.end_tick == 768
    body_end_ms = lifecycle.score.timeline.ms_at_tick(384)
    chain_end_ms = lifecycle.score.timeline.ms_at_tick(768)
    body_key = region_key_at(lifecycle.score.notes, 384, note.lane, note.width)
    chain_key = region_key_at(lifecycle.score.notes, 768, note.lane, note.width)
    body_depth = note_depth(
        lifecycle.score.timeline,
        body_end_ms,
        1800.0,
        key=body_key,
    )
    chain_depth = note_depth(
        lifecycle.score.timeline,
        chain_end_ms,
        1800.0,
        key=chain_key,
    )
    assert body_key == 7
    assert body_depth != chain_depth
    hold_band = next(band for band in result.bands if band.profile == "note/band/hold")
    assert {vertex.z for vertex in hold_band.vertices} == {-65.0, body_depth}
    statics = runtime._hold_statics[1]
    assert statics.zero_depth == -65.0
    assert runtime.evaluate(1.8) == result
    assert runtime._hold_statics[1] is statics


def test_real_2862_note_runtime_covers_selected_families():
    cache = SCRATCH / "service-cache"
    main = cache / (
        "2832637f19cb453bb6b218e02f9d3d0dcca386708ea6fd0ada0f8bf9993f7eb0.bin"
    )
    chart = cache / (
        "f4cc741ce5670109746f659a113a7865552c6d97c5275fd1a9485a808e02da33.txt"
    )
    if not main.exists() or not chart.exists():
        pytest.skip("缺少本地 2862 引擎样本")

    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        NoteRuntime,
    )

    score = parse_lxchu_score(
        parse_lxchu(chart.read_text(encoding="utf-8"), ChuDifficulty.MASTER)
    )
    runtime = NoteRuntime(
        read_pack(main.read_bytes()),
        score,
        ground_states=_ground_states(score),
    )
    at20 = runtime.evaluate(20.0)
    assert at20.instances
    assert all(math.isfinite(value) for item in at20.instances for value in item.world)
    assert {item.pass_index for item in at20.instances} <= {0, 1, 2, 3}
    at95 = runtime.evaluate(95.0)
    assert not any("AIR" in item for item in at95.unsupported)
    meshes = np.array([item.mesh for item in at95.instances])
    assert meshes.size
    at35 = runtime.evaluate(35.0)
    uv_instances = [
        item
        for item in at35.instances
        if runtime.material_for(item.model, item.mesh).uv is not None
    ]
    assert uv_instances
    assert all(item.frame is None for item in uv_instances if not item.uv_clocked)
    assert all(item.frame is not None for item in uv_instances if item.uv_clocked)
