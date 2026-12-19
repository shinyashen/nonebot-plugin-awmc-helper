"""2862 Notes/ AIR 的 TS draw-list 逐项回归。"""

from __future__ import annotations

import json
from pathlib import Path
from dataclasses import replace

import pytest

ROOT = Path(__file__).parents[1]
SCRATCH = ROOT / "local/scratch/chu_chart_video_poc"
CACHE = SCRATCH / "service-cache"
ORACLE = ROOT / "tests/data/chu_notes_drawlist_2862.json"


def test_2862_notes_drawlist_matches_ts_oracle():
    main = CACHE / (
        "2832637f19cb453bb6b218e02f9d3d0dcca386708ea6fd0ada0f8bf9993f7eb0.bin"
    )
    chart = CACHE / (
        "f4cc741ce5670109746f659a113a7865552c6d97c5275fd1a9485a808e02da33.txt"
    )
    if not main.exists() or not chart.exists() or not ORACLE.exists():
        pytest.skip("缺少 2862 draw-list oracle 或引擎样本")

    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        AirRuntime,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_camera import (  # noqa: E501
        read_field_camera_frame,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        NoteRuntime,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_gl_bindings import (  # noqa: E501
        build_note_gl_binding,
    )

    score = parse_lxchu_score(
        parse_lxchu(chart.read_text(encoding="utf-8"), ChuDifficulty.MASTER)
    )
    lifecycle = LxchuLifecycle(score)
    pack = read_pack(main.read_bytes())
    camera = read_field_camera_frame(pack, 1920, 1080).sort_depth_camera()
    notes = NoteRuntime(pack, lifecycle.score, lifecycle, sort_depth_camera=camera)
    air = AirRuntime(pack, lifecycle.score, lifecycle, sort_depth_camera=camera)
    oracle = json.loads(ORACLE.read_text(encoding="utf-8"))

    actual_frames = []
    for oracle_frame in oracle["frames"]:
        seconds = float(oracle_frame["seconds"])
        result = notes.evaluate(seconds)
        air_result = air.evaluate(seconds)
        assert not any(band.profile == "note/band/slide/2/13" for band in result.bands)
        packets = []
        for packet in (*result.instances, *air_result.instances):
            material = notes.material_for(packet.model, packet.mesh)
            evaluated_depth = packet.depth
            packet = replace(
                packet,
                pass_index=material.pass_index,
                depth=camera.model(
                    packet.sort_joint,
                    material.sort_distance_offset,
                ),
                sort_distance_offset=material.sort_distance_offset,
                material_order=material.order,
            )
            evaluated_frame = packet.frame
            if material.uv is not None and packet.frame is None:
                packet = replace(
                    packet,
                    frame=notes.animation_frame_for(
                        packet.model,
                        packet.mesh,
                        seconds,
                    ),
                )
            evaluated_frame = (
                packet.frame
                if material.uv is not None and material.uv.clocked
                else evaluated_frame
            )
            binding = build_note_gl_binding(packet, material)
            packets.append(
                {
                    "record": packet.record,
                    "model": packet.model,
                    "mesh": packet.mesh,
                    "key": packet.key,
                    "pass": binding.note_pass,
                    "scenePass": binding.scene_pass,
                    "depth": evaluated_depth,
                    "sortDepth": packet.depth,
                    "world": list(packet.world),
                    "sortJoint": list(packet.sort_joint),
                    "frame": evaluated_frame,
                    "own": packet.sort_joint == packet.world,
                }
            )
        actual_frames.append(
            {
                "seconds": seconds,
                "records": sorted(
                    state.index
                    for state in notes.lifecycle.snapshot(round(seconds * 120)).notes
                ),
                "instances": packets,
            }
        )

    def summary(frame: dict[str, object]) -> list[tuple[object, ...]]:
        return [
            (
                packet["record"],
                packet["model"],
                packet["mesh"],
                packet["key"],
                packet["pass"],
                packet["frame"],
            )
            for packet in frame["instances"]
        ]

    for actual, expected in zip(
        actual_frames,
        oracle["frames"],
        strict=True,
    ):
        assert summary(actual) == summary(expected)
        assert actual["records"] == expected["records"]
        for actual_packet, expected_packet in zip(
            actual["instances"],
            expected["instances"],
            strict=True,
        ):
            for field in ("pass", "scenePass", "depth", "sortDepth", "own"):
                assert actual_packet[field] == expected_packet[field], field
            assert actual_packet["world"] == expected_packet["world"]
            assert actual_packet["sortJoint"] == expected_packet["sortJoint"]
