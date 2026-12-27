"""Notes 生产 GPU bridge 的输入编码与 SceneDraw 映射合同。"""

from __future__ import annotations

import struct
from types import SimpleNamespace

import numpy as np
from chu_note_draw_harness import (
    RecordingGl,
    pack_with,
    create_renderer,
)


def test_write_band_draws_packs_vertices_and_preserves_buffer_order():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.bands_runtime import (  # noqa: E501
        BandDraw,
        BandVertex,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_gpu_bridge import (  # noqa: E501
        write_band_draws,
    )

    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(1))
    try:
        first = BandDraw(
            profile="note/band/hold",
            layer="body",
            vertices=(
                BandVertex(1.0, 2.0, 3.0, 0xFF112233, 0.25, 0.75),
                BandVertex(4.0, 5.0, 6.0, 0x80445566, 0.5, 1.0),
            ),
            scalar=1.0,
            pass_index=2,
            key=0x9401,
            depth=-10.0,
        )
        second = BandDraw(
            profile="note/band/slide/4/1",
            layer="body",
            vertices=(BandVertex(7.0, 8.0, 9.0, 0xFFFFFFFF, 0.0, 0.0),),
            scalar=0.5,
            pass_index=2,
            key=0x9402,
            depth=-20.0,
        )
        inputs = write_band_draws(renderer, (first, second))
        assert inputs == (
            {
                "profile": "note/band/hold",
                "first": 0,
                "vertices": 2,
                "key": 0x9401,
                "scalar": 1.0,
            },
            {
                "profile": "note/band/slide/4/1",
                "first": 2,
                "vertices": 1,
                "key": 0x9402,
                "scalar": 0.5,
            },
        )
        packed = bytes(renderer.bands().bytes()[: 3 * 24])
        assert struct.unpack_from("<fffIff", packed, 0) == (
            1.0,
            2.0,
            3.0,
            0xFF112233,
            0.25,
            0.75,
        )
        assert struct.unpack_from("<fffIff", packed, 48) == (
            7.0,
            8.0,
            9.0,
            0xFFFFFFFF,
            0.0,
            0.0,
        )
    finally:
        renderer.dispose()


def test_production_factory_uses_upstream_default_capacities_and_pass_sorts():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_gpu_bridge import (  # noqa: E501
        create_production_note_renderer,
    )

    gl = RecordingGl()
    renderer = create_production_note_renderer(
        gl,
        pack_with(1),
        view_projection=np.eye(4, dtype="f4"),
        textures_by_name={},
    )
    try:
        assert renderer.instance_capacity == 32768
        assert renderer.band_vertex_capacity == 65536
        assert renderer._sort_modes == {
            0: "depthDescending",
            2: "keyAscending",
        }
    finally:
        renderer.dispose()


def test_prepared_scene_draws_maps_pass_key_depth_and_action():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_gpu_bridge import (  # noqa: E501
        prepared_scene_draws,
    )

    called = []
    entry = SimpleNamespace(
        pass_index=2,
        key=0x9401,
        depth=-12.5,
        draw=lambda: called.append("drawn"),
    )
    draws = prepared_scene_draws(
        (entry,),
        scene_pass_of=lambda pass_index, key: 16 if pass_index == 2 else 0,
    )
    assert len(draws) == 1
    assert (draws[0].pass_index, draws[0].key, draws[0].depth) == (
        16,
        0x9401,
        -12.5,
    )
    draws[0].draw()
    assert called == ["drawn"]
