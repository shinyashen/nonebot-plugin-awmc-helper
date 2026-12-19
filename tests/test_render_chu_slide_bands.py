"""真实 2862 t=20 的 canonical SLIDE band 顶点 oracle。"""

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

    assert [
        (band.profile, len(band.vertices), band.key, band.scalar) for band in bands
    ] == [
        ("note/band/slide/4/1", 30, 36878, 1.5),
        ("note/band/slide/3/2", 30, 36878, 1.0),
        ("note/band/slide/3/3", 30, 36878, 1.0),
    ]
    expected = [
        (
            (12.0, -65.0, 0xFFFFFFFF, 0.0, 0.8333332538604736),
            (20.0, -115.0859375, 0xFFFFFFFF, 1.0, 0.9999999403953552),
            (12.0, -115.0859375, 0xFFFFFFFF, 0.0, 0.9999999403953552),
            (12.0, -65.0, 0xFFFFFFFF, 0.0, 0.8333332538604736),
            (20.0, -65.0, 0xFFFFFFFF, 1.0, 0.8333332538604736),
            (20.0, -115.0859375, 0xFFFFFFFF, 1.0, 0.9999999403953552),
        ),
        (
            (14.0, -65.0, 0xFFFFFFFF, 0.0, 0.8333332538604736),
            (18.0, -115.0859375, 0xFFFFFFFF, 1.0, 0.9999999403953552),
            (14.0, -115.0859375, 0xFFFFFFFF, 0.0, 0.9999999403953552),
            (14.0, -65.0, 0xFFFFFFFF, 0.0, 0.8333332538604736),
            (18.0, -65.0, 0xFFFFFFFF, 1.0, 0.8333332538604736),
            (18.0, -115.0859375, 0xFFFFFFFF, 1.0, 0.9999999403953552),
        ),
        (
            (12.0, -65.0, 0x20FFFFFF, 0.0, 0.8333332538604736),
            (20.0, -115.0859375, 0x20FFFFFF, 1.0, 0.9999999403953552),
            (12.0, -115.0859375, 0x20FFFFFF, 0.0, 0.9999999403953552),
            (12.0, -65.0, 0x20FFFFFF, 0.0, 0.8333332538604736),
            (20.0, -65.0, 0x20FFFFFF, 1.0, 0.8333332538604736),
            (20.0, -115.0859375, 0x20FFFFFF, 1.0, 0.9999999403953552),
        ),
    ]
    for band, vertices in zip(bands, expected, strict=True):
        for actual, wanted in zip(band.vertices[:6], vertices, strict=True):
            assert actual.x == wanted[0]
            assert actual.y == 0.0
            assert actual.z == pytest.approx(wanted[1], abs=2e-3)
            assert actual.color == wanted[2]
            assert actual.u == wanted[3]
            assert actual.v == wanted[4]
