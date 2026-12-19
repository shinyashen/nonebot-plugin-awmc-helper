"""真实 2862 t=20 的 canonical SLIDE band 顶点 oracle。"""

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRATCH = ROOT / "local/scratch/chu_chart_video_poc"
CACHE = SCRATCH / "service-cache"


def test_real_2862_t20_slide_band_matches_engine_vertices():
    main = CACHE / (
        "2832637f19cb453bb6b218e02f9d3d0dcca386708ea6fd0ada0f8bf9993f7eb0.bin"
    )
    chart = CACHE / (
        "f4cc741ce5670109746f659a113a7865552c6d97c5275fd1a9485a808e02da33.txt"
    )
    if not main.exists() or not chart.exists():
        pytest.skip("缺少本地 2862 引擎样本")

    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_camera import (  # noqa: E501
        read_field_camera_frame,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        NoteRuntime,
    )

    score = parse_lxchu_score(parse_lxchu(chart.read_text(), ChuDifficulty.MASTER))
    lifecycle = LxchuLifecycle(score)
    pack = read_pack(main.read_bytes())
    camera = read_field_camera_frame(pack, 1920, 1080).sort_depth_camera()
    bands = (
        NoteRuntime(
            pack,
            lifecycle.score,
            lifecycle,
            sort_depth_camera=camera,
        )
        .evaluate(20.0)
        .bands
    )

    oracle = json.loads(
        (ROOT / "tests/data/chu_slide_bands_2862_t20.json").read_text(encoding="utf-8")
    )
    assert [
        (band.profile, len(band.vertices), band.key, band.scalar) for band in bands
    ] == [
        (item["profile"], item["vertices"], item["key"], item["scalar"])
        for item in oracle["bands"]
    ]
    for band, expected_band in zip(bands, oracle["bands"], strict=True):
        assert len(band.vertices) == len(expected_band["data"])
        for actual, wanted in zip(
            band.vertices,
            expected_band["data"],
            strict=True,
        ):
            assert actual.x == wanted[0]
            assert actual.y == wanted[1]
            assert actual.z == wanted[2]
            assert actual.color == wanted[3]
            assert actual.u == wanted[4]
            assert actual.v == wanted[5]


def test_hold_band_tiny_span_mode2_and_carried_zero_depth():
    main = CACHE / (
        "2832637f19cb453bb6b218e02f9d3d0dcca386708ea6fd0ada0f8bf9993f7eb0.bin"
    )
    if not main.exists():
        pytest.skip("缺少本地 2862 引擎样本")

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_camera import (  # noqa: E501
        read_field_camera_frame,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.bands_runtime import (  # noqa: E501
        BAND_GREY,
        HoldBandStatics,
        hold_band,
    )

    pack = read_pack(main.read_bytes())
    camera = read_field_camera_frame(pack, 1920, 1080).sort_depth_camera()
    statics = HoldBandStatics(zero_depth=-42.0)
    draw = hold_band(
        pack=pack,
        sort_depth_camera=camera,
        lane=8.0,
        width=4.0,
        start_z=-100.0,
        end_z=-40.0,
        mode=2,
        phase=0.0,
        profile="note/band/hold",
        head_frames_delta=-1.0,
        tail_frames_delta=1.0,
        statics=statics,
    )
    assert draw is not None
    assert statics.zero_depth == -42.0
    assert {vertex.color for vertex in draw.vertices} == {BAND_GREY}
    assert BAND_GREY == 0xFF666666
    assert any(vertex.z == -42.0 for vertex in draw.vertices)
    assert any(vertex.v == 0.5 for vertex in draw.vertices)


def test_hold_band_pulse_uses_absolute_timeline_clock():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_camera import (  # noqa: E501
        read_field_camera_frame,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_events import (  # noqa: E501
        timeline_frames_at,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.bands_runtime import (  # noqa: E501
        hold_band,
        band_pulse,
    )

    main = CACHE / (
        "2832637f19cb453bb6b218e02f9d3d0dcca386708ea6fd0ada0f8bf9993f7eb0.bin"
    )
    if not main.exists():
        pytest.skip("缺少本地 2862 引擎样本")
    score = parse_lxchu_score(
        parse_lxchu(
            """
&format=lxchu/1
&title=PULSE
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
scroll 0..384 2
tap 0 0-3
""".lstrip(),
            ChuDifficulty.MASTER,
        )
    )
    pack = read_pack(main.read_bytes())
    camera = read_field_camera_frame(pack, 1920, 1080).sort_depth_camera()
    draw = hold_band(
        pack=pack,
        sort_depth_camera=camera,
        lane=8.0,
        width=4.0,
        start_z=-100.0,
        end_z=-200.0,
        mode=1,
        phase=0.0,
        profile="note/band/hold",
        timeline=score.timeline,
        now_ms=1000.0,
    )
    assert draw is not None
    assert draw.scalar == band_pulse(timeline_frames_at(score.timeline, 1000.0))


def test_real_2862_t20_all_band_families_match_ts_oracle():
    main = CACHE / (
        "2832637f19cb453bb6b218e02f9d3d0dcca386708ea6fd0ada0f8bf9993f7eb0.bin"
    )
    chart = CACHE / (
        "f4cc741ce5670109746f659a113a7865552c6d97c5275fd1a9485a808e02da33.txt"
    )
    timing = ROOT / "local/scratch/chu_chart_video_poc/cache_packs/judge-timing.bin"
    if not main.exists() or not chart.exists() or not timing.exists():
        pytest.skip("缺少本地 2862 引擎样本")

    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        JudgeTimingConfig,
        LxchuRenderSettings,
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

    lifecycle = LxchuLifecycle(
        parse_lxchu_score(parse_lxchu(chart.read_text(), ChuDifficulty.MASTER)),
        LxchuRenderSettings(
            judge_config=JudgeTimingConfig.from_bytes(timing.read_bytes())
        ),
    )
    pack = read_pack(main.read_bytes())
    camera = read_field_camera_frame(pack, 1920, 1080).sort_depth_camera()
    notes = NoteRuntime(
        pack,
        lifecycle.score,
        lifecycle,
        sort_depth_camera=camera,
    ).evaluate(20.0)
    air = AirRuntime(
        pack,
        lifecycle.score,
        lifecycle,
        sort_depth_camera=camera,
    ).evaluate(20.0)
    actual = [
        (
            "hold" if band.profile == "note/band/hold" else "slide",
            band,
        )
        for band in notes.bands
    ]
    actual.extend(
        (
            "ladder" if band.profile == "note/band/slide/2/13" else "airSlide",
            band,
        )
        for band in air.bands
    )
    oracle = json.loads(
        (ROOT / "tests/data/chu_bands_2862_t20.json").read_text(encoding="utf-8")
    )
    assert len(actual) == len(oracle["bands"])
    for (family, band), expected in zip(actual, oracle["bands"], strict=True):
        assert family == expected["family"]
        assert band.profile == expected["profile"]
        assert len(band.vertices) == expected["vertices"]
        assert band.key == expected["key"]
        assert band.scalar == expected["scalar"]
        assert [
            [vertex.x, vertex.y, vertex.z, vertex.color, vertex.u, vertex.v]
            for vertex in band.vertices
        ] == expected["data"]
