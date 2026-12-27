"""Notes 生产 GPU bridge 的输入编码与 SceneDraw 映射合同。"""

from __future__ import annotations

import struct
from types import SimpleNamespace

import numpy as np
import pytest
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


@pytest.mark.parametrize(
    ("layout", "stride", "color_offset", "uv1_enabled"),
    [
        ("pos_uv0_color", 24, 20, False),
        ("pos_uv0_uv1_color", 32, 28, True),
    ],
)
def test_color_mesh_uses_normalized_ubyte_native_attributes(
    layout,
    stride,
    color_offset,
    uv1_enabled,
):
    """packed RGBA8 必须按 normalized ubyte 绑定，不能误作 4 个 float。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )

    gl = RecordingGl()
    if uv1_enabled:
        gl.attribute_locations["aUv1"] = 7
    source = pack_with(1)
    shader_entry = source.entries["shader/test"]
    shader_bytes = source.read(shader_entry.name)
    mesh_size = stride + 6
    data = bytes(mesh_size) + shader_bytes
    entries = dict(source.entries)
    entries["mesh/m0"] = PackEntry(
        "mesh/m0",
        "mesh",
        0,
        mesh_size,
        {
            "layout": layout,
            "stride": stride,
            "vertexCount": 1,
            "indexCount": 3,
            "indexType": "u16",
        },
    )
    entries["shader/test"] = PackEntry(
        "shader/test",
        "shader",
        mesh_size,
        len(shader_bytes),
        {},
    )
    renderer = create_renderer(gl, Pack(1, "chunithm", entries, data))
    try:
        calls = {
            index: (size, kind, normalized, call_stride, offset)
            for index, size, kind, normalized, call_stride, offset in (
                gl.native_attrib_calls
            )
        }
        assert calls[0] == (3, 0x1406, False, stride, 0)
        assert calls[1] == (2, 0x1406, False, stride, 12)
        assert calls[2] == (
            4,
            0x1401,
            True,
            stride,
            color_offset,
        )
        if uv1_enabled:
            assert calls[7] == (2, 0x1406, False, stride, 20)
    finally:
        renderer.dispose()
