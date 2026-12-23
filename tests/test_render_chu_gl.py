"""中二 headless GL 数学、压缩 mesh 与 HUD 布局契约。"""

import json
import struct
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).parents[1]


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


def test_frame_clear_restores_write_masks_before_depth_clear():
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        ChunithmGlRenderer,
    )

    class FakeFbo:
        depth_mask = False
        color_mask = (False, False, False, False)
        used = False

        def use(self) -> None:
            self.used = True

    fbo = FakeFbo()

    class FakeRef:
        enabled = 0
        depth_func = ""
        scissor: object = "set"
        cleared: tuple[object, ...] | None = None

        def enable(self, value: int) -> None:
            self.enabled = value

        def clear(self, *_args: object, **kwargs: object) -> None:
            self.cleared = (fbo.depth_mask, fbo.color_mask, kwargs.get("depth"))

    ctx = FakeRef()
    renderer = ChunithmGlRenderer.__new__(ChunithmGlRenderer)
    renderer.fbo = fbo  # type: ignore[assignment]
    renderer.ctx = ctx  # type: ignore[assignment]
    renderer._mgl = SimpleNamespace(BLEND=1, DEPTH_TEST=2)  # type: ignore[assignment]
    renderer.width = 640
    renderer.height = 360
    renderer._clear_frame()  # pyright: ignore[reportPrivateUsage]

    assert fbo.used
    assert ctx.enabled == 3
    assert ctx.depth_func == "<="
    assert ctx.scissor is None
    assert ctx.cleared == (True, (True, True, True, True), 1.0)


def test_alpha_test_and_color_mask_render_state_are_consumed():
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        _alpha_test_state,
        _color_mask_state,
        _scene_effect_packets,
    )

    assert _alpha_test_state(
        {15: 1, 24: 25, 25: 5},
        present=lambda _name: True,
    ) == (1, 5, 25 / 255)
    with pytest.raises(RuntimeError, match="required uniform"):
        _alpha_test_state(
            {15: 1, 24: 25, 25: 5},
            present=lambda _name: False,
        )
    assert _color_mask_state({168: 0b1011}) == (True, True, False, True)
    with pytest.raises(RuntimeError, match="color mask"):
        _color_mask_state({168: 16})
    scene_packet = SimpleNamespace(order_key=0x100)
    field_packet = SimpleNamespace(order_key=0xFF)
    assert _scene_effect_packets((field_packet, scene_packet)) == (scene_packet,)


def test_stage_hidden_field_plan_matches_session_not_background_visibility():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        FieldDrawPlan,
        field_draw_plan,
        resolve_field_line_color,
    )

    # 上游 Field producer 在背景本身可见时的集合。
    stage_hidden = field_draw_plan(
        field_mask_shown=False,
        divider_row=2,
        divider_count=4,
    )
    assert stage_hidden == FieldDrawPlan(
        barline=True,
        wall=True,
        track=True,
        mask=False,
        divider=True,
        statics=True,
    )
    # 无 Stage 时 Field 自己绘制 mask，其余 producer 不变。
    no_stage = field_draw_plan(
        field_mask_shown=True,
        divider_row=2,
        divider_count=4,
    )
    assert no_stage == FieldDrawPlan(
        barline=True,
        wall=True,
        track=True,
        mask=True,
        divider=True,
        statics=True,
    )
    assert not field_draw_plan(
        field_mask_shown=True,
        divider_row=0,
        divider_count=4,
    ).divider
    with pytest.raises(RuntimeError, match="dividerRow"):
        field_draw_plan(
            field_mask_shown=True,
            divider_row=5,
            divider_count=4,
        )
    assert resolve_field_line_color(7, default=8, color_count=10) == 7
    assert resolve_field_line_color(None, default=8, color_count=10) == 8
    assert resolve_field_line_color(10, default=8, color_count=10) == 8
    # “显示谱面背景”关闭不能裁掉 Field 本体，只关闭外部 Stage 和 Field mask。
    product = field_draw_plan(
        field_mask_shown=False,
        divider_row=2,
        divider_count=4,
    )
    assert product.wall
    assert product.track
    assert not product.mask


def test_field_static_draw_uses_pack_model_key_and_mesh_sort_fields():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        _field_static_drawables,
    )

    pack = read_pack(
        _pack_with(
            [
                {
                    "name": "field/static/goal",
                    "kind": "table",
                    "offset": 0,
                    "length": 0,
                    "meta": {
                        "key": 36096,
                        "meshes": [
                            {
                                "mesh": "field/mesh/goal",
                                "program": "goal",
                                "textures": [],
                                "uniforms": {},
                                "passIndex": 16,
                                "sortDistanceOffset": 0.6000000238418579,
                                "world3x4": [
                                    4,
                                    0,
                                    0,
                                    0,
                                    0,
                                    1,
                                    0,
                                    0,
                                    0,
                                    0,
                                    1,
                                    -65,
                                ],
                            }
                        ],
                    },
                }
            ],
            b"",
        )
    )

    class DrawableRenderer:
        def _field_drawable(self, **kwargs: object) -> dict[str, object]:
            return kwargs

    draws = _field_static_drawables(DrawableRenderer(), pack)  # type: ignore[arg-type]
    assert len(draws) == 1
    assert draws[0].key == 36096
    assert draws[0].pass_index == 16
    assert draws[0].sort_distance_offset == pytest.approx(0.6000000238418579)
    assert draws[0].sort_world3x4 == (
        4.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        -65.0,
    )


def test_field_draw_rounding_and_sort_input_validation_are_distinct():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        _field_sort_numbers,
        _field_render_numbers,
    )

    source = [0.1, 0.2, 0.3]
    rounded = tuple(float(np.float32(value)) for value in source)
    assert _field_render_numbers(source, 3, "draw matrix") == rounded
    with pytest.raises(RuntimeError, match="binary32"):
        _field_sort_numbers(source, 3, "sort input")
    assert _field_sort_numbers(rounded, 3, "sort input") == rounded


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
