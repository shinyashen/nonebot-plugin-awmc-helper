"""中二 headless GL 数学、压缩 mesh 与 HUD 布局契约。"""

import json
import struct

import numpy as np
import pytest


def _pack_with(entries: list[dict[str, object]], payload: bytes) -> bytes:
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


def test_play_camera_and_note_projection_math_are_stable():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        depth_at,
        lane_position,
        camera_view_projection,
    )

    matrix = camera_view_projection(1280, 720)
    assert matrix[0] == pytest.approx(2.298853635787964)
    square = camera_view_projection(720, 720)
    assert square[0] == pytest.approx(4.086851119995117)
    assert lane_position(8, 1) == pytest.approx(2.0)
    assert lane_position(0, 8) == pytest.approx(-16.0)
    assert depth_at(2086.9565, 2000.0) == pytest.approx(-115.087, abs=0.01)


def test_ex_note_variants_distinguish_first_and_repeated_position():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        _note_model_flags,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_events import (  # noqa: E501
        LxchuNote,
        LxchuObjectKind,
    )

    notes = (
        LxchuNote(LxchuObjectKind.TAP, 384, 384, 4, 2, ex_effect="up"),
        LxchuNote(LxchuObjectKind.TAP, 384, 384, 4, 2, ex_effect="down"),
        LxchuNote(LxchuObjectKind.TAP, 768, 768, 4, 2),
    )
    variant, alternate = _note_model_flags(notes)
    assert variant == (True, True, False)
    assert alternate == (False, True, False)


def test_hud_bitmap_font_uses_sorted_codepoint_lookup():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        _HudFont,
    )

    empty = np.zeros(1, dtype="i2")
    font = _HudFont(
        pixel_size=24,
        ascent=21,
        descent=3,
        pages=((2048, 2048),),
        codepoints=np.array([0x20, 0x30, 0x30FF], dtype="u4"),
        origin_x=empty,
        origin_y=empty,
        advance=empty,
        source_x=empty,
        source_y=empty,
        source_w=empty,
        source_h=empty,
        page=np.zeros(3, dtype="u1"),
    )
    assert font.glyph_index(0x30) == 1
    assert font.glyph_index(0x30FF) == 2
    assert font.glyph_index(0x31) == -1


def test_render_state_map_keeps_last_command_for_each_state():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        _commands,
    )

    assert _commands(
        {
            "renderState": {
                "commands": [
                    [20, 6],
                    [14, 0],
                    [20, 2],
                    [14, 1],
                ]
            }
        }
    ) == {20: 2, 14: 1}


def test_scroll_integral_changes_future_note_effective_time():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        effective_note_ms,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_events import (  # noqa: E501
        LxchuBpmEvent,
        LxchuTimeline,
        LxchuScrollEvent,
    )

    timeline = LxchuTimeline(
        bpms=(LxchuBpmEvent(0, 120.0),),
        meters=(),
        speeds=(),
        scrolls=(LxchuScrollEvent(0, 384, 0.5),),
    )
    assert timeline.ms_at_tick(384) == 2000.0
    assert effective_note_ms(timeline, 2000.0, 0.0) == pytest.approx(1000.0)
    assert effective_note_ms(timeline, 500.0, 1000.0) == 500.0


def test_compact_note_mesh_infers_rgba8_colour_and_u16_indices():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.scene import (
        read_mesh,
    )

    vertices = np.zeros((4, 24), dtype="u1")
    positions = np.array([[-1, 0, 0], [1, 0, 0], [-1, 1, 0], [1, 1, 0]], dtype="<f4")
    uvs = np.array([[0, 1], [1, 1], [0, 0], [1, 0]], dtype="<f4")
    colors = np.array(
        [[10, 20, 30, 255]] * 4,
        dtype="u1",
    )
    for index in range(4):
        vertices[index, 0:12] = positions[index].view("u1")
        vertices[index, 12:20] = uvs[index].view("u1")
        vertices[index, 20:24] = colors[index]
    indices = np.array([0, 2, 1, 1, 2, 3], dtype="<u2")
    payload = vertices.tobytes() + indices.tobytes()
    pack = read_pack(
        _pack_with(
            [
                {
                    "name": "mesh/note",
                    "kind": "mesh",
                    "offset": 0,
                    "length": len(payload),
                    "meta": {
                        "vertexCount": 4,
                        "indexCount": 6,
                        "indexType": "u16",
                        "layout": "pos_uv0_color",
                        "stride": 24,
                    },
                }
            ],
            payload,
        )
    )
    mesh = read_mesh(pack, "mesh/note")
    assert mesh.layout == "pos_uv0_color"
    assert mesh.vertex_data == vertices.tobytes()
    np.testing.assert_array_equal(mesh.attribute("aPosition"), positions)
    np.testing.assert_array_equal(mesh.attribute("aUv0"), uvs)
    np.testing.assert_array_equal(mesh.indices(), indices)


def test_compact_note_mesh_reads_rgba8_colour_with_second_uv_set():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.scene import (
        read_mesh,
    )

    vertices = np.zeros((4, 32), dtype="u1")
    positions = np.array([[-1, 0, 0], [1, 0, 0], [-1, 1, 0], [1, 1, 0]], dtype="<f4")
    uvs0 = np.array([[0, 1], [1, 1], [0, 0], [1, 0]], dtype="<f4")
    uvs1 = uvs0 + np.float32(0.5)
    colors = np.array([[10, 20, 30, 255]] * 4, dtype="u1")
    for index in range(4):
        vertices[index, 0:12] = positions[index].view("u1")
        vertices[index, 12:20] = uvs0[index].view("u1")
        vertices[index, 20:28] = uvs1[index].view("u1")
        vertices[index, 28:32] = colors[index]
    indices = np.array([0, 2, 1, 1, 2, 3], dtype="<u2")
    payload = vertices.tobytes() + indices.tobytes()
    pack = read_pack(
        _pack_with(
            [
                {
                    "name": "mesh/note",
                    "kind": "mesh",
                    "offset": 0,
                    "length": len(payload),
                    "meta": {
                        "vertexCount": 4,
                        "indexCount": 6,
                        "indexType": "u16",
                        "layout": "pos_uv0_uv1_color",
                        "stride": 32,
                    },
                }
            ],
            payload,
        )
    )
    mesh = read_mesh(pack, "mesh/note")
    np.testing.assert_array_equal(mesh.attribute("aUv1"), uvs1)
    np.testing.assert_allclose(
        mesh.attribute("aColor"),
        colors.astype("f4") / 255.0,
    )
    np.testing.assert_array_equal(mesh.indices(), indices)


def test_hud_primitive_column_layout_matches_pack_counts():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud import (
        _primitive_columns,
    )

    columns = _primitive_columns(3)
    assert columns["positions"] == (0, 216)
    assert columns["uvs"] == (216, 360)
    assert columns["secondary"] == (360, 504)
    assert columns["multiply"] == (504, 576)
    assert columns["add"] == (576, 648)
    assert columns["materials"] == (648, 654)


def test_autoplay_sfx_cue_mapping_covers_note_families():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        cue_for_judgment,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_events import (  # noqa: E501  # noqa: E501
        LxchuAir,
        LxchuNote,
        LxchuObjectKind,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_lifecycle import (  # noqa: E501
        LxchuJudgment,
        LxchuJudgeComponent,
    )

    def cue(
        note: LxchuNote,
        *,
        phase: int = 0,
        component: LxchuJudgeComponent = LxchuJudgeComponent.NOTE,
    ) -> tuple[int, ...]:
        judgment = LxchuJudgment(0, 0.0, 0, component, phase)
        return cue_for_judgment(note, judgment)

    tap = LxchuNote(LxchuObjectKind.TAP, 0, 0, 7, 1)
    flick = LxchuNote(LxchuObjectKind.FLICK, 0, 0, 7, 1)
    hold = LxchuNote(LxchuObjectKind.HOLD, 0, 384, 7, 1)
    slide = LxchuNote(LxchuObjectKind.SLIDE, 0, 384, 7, 1)
    crush = LxchuNote(LxchuObjectKind.CRUSH, 0, 384, 7, 1)

    assert cue(tap) == (60,)
    assert cue(flick) == (60, 99)
    assert cue(hold) == (92,)
    assert cue(hold, phase=2) == (71,)
    assert cue(slide) == (95,)
    assert cue(slide, phase=2) == (72,)
    assert cue(crush) == (578,)
    assert cue(tap, component=LxchuJudgeComponent.AIR) == (58,)
    assert cue(
        LxchuNote(
            LxchuObjectKind.TAP,
            0,
            0,
            7,
            1,
            attachments=(LxchuAir("down"),),
        ),
        component=LxchuJudgeComponent.AIR,
    ) == (306,)
    for component in (
        LxchuJudgeComponent.AIR_HOLD,
        LxchuJudgeComponent.AIR_SLIDE,
    ):
        assert cue(tap, component=component) == (84, 85)
        assert cue(tap, component=component, phase=1) == (89,)
