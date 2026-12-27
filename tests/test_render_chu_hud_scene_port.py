"""落雪 ``hud/hudScene.ts`` 与 ``hud/values.ts`` 的公开语义测试。"""

from __future__ import annotations

import numpy as np
import pytest


def _number_profile(**overrides):
    profile = {
        "referenceCount": 11,
        "flags": 0,
        "layoutFlags": 0,
        "width": 100,
        "pivotX": 0,
        "pivotY": 0,
        "digitWidth": 10,
        "digitHeight": 20,
        "punctuationWidth": 8,
        "punctuationHeight": 20,
        "commaOffsetY": 0,
        "groupSize": 3,
        "digits": 3,
        "spacing": 0,
        "commaReference": 10,
    }
    profile.update(overrides)
    return profile


def test_hud_digit_run_grouping_padding_and_speed_follow_upstream_order():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_values import (
        layout_hud_speed,
        layout_hud_digits,
        create_hud_digit_run,
    )

    run = create_hud_digit_run()
    layout_hud_digits(
        _number_profile(flags=6, digits=7),
        1234,
        run,
    )
    assert run.count == 9
    assert run.characters[: run.count].tolist() == [
        52,
        51,
        50,
        44,
        49,
        48,
        48,
        44,
        48,
    ]
    assert run.references[: run.count].tolist() == [
        4,
        3,
        2,
        10,
        1,
        0,
        0,
        10,
        0,
    ]
    assert run.measured_width == 86

    decimal = {
        **_number_profile(digits=4, flags=0, referenceCount=11),
        "fractionScaleX": 0.5,
        "fractionScaleY": 1.0,
        "fractionOffsetY": -2.0,
        "dotOffsetY": 1.0,
        "dotReference": 10,
    }
    layout_hud_speed(decimal, 12345, run)
    assert run.count == 6
    assert run.characters[: run.count].tolist() == [51, 50, 49, 46, 52, 53]
    assert run.references[: run.count].tolist() == [3, 2, 1, 10, 4, 5]
    assert run.measured_width == 48

    with pytest.raises(ValueError, match="1 to 9"):
        layout_hud_digits(_number_profile(digits=10), 1, run)
    with pytest.raises(ValueError, match="32-bit speed"):
        layout_hud_speed(decimal, 0, run)


def test_hud_scene_read_unpacks_primitive_columns_fonts_and_capacity():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_scene import (
        HUD_SCENE_ENTRY,
        read_hud_scene,
        primitive_columns,
        create_hud_geometry,
    )

    columns = primitive_columns(1)
    assert columns == {
        "positions": 0,
        "uvs": 72,
        "secondary_uvs": 120,
        "multiply": 168,
        "add": 192,
        "materials": 216,
        "end": 218,
    }
    positions = np.arange(18, dtype="<f4")
    uvs = np.arange(12, dtype="<f4") + 100
    secondary = np.arange(12, dtype="<f4") + 200
    multiply = np.arange(24, dtype="u1")
    add = np.arange(24, dtype="u1") + 32
    materials = np.array([7], dtype="<u2")
    payload = (
        positions.tobytes()
        + uvs.tobytes()
        + secondary.tobytes()
        + multiply.tobytes()
        + add.tobytes()
        + materials.tobytes()
    )
    meta = {
        "primitives": {"count": 1, "offset": 0},
        "fonts": [],
        "gaugeLimit": 12000,
        "slots": [
            {"type": "fixed", "first": 0, "count": 1},
            {
                "type": "choice",
                "key": "jacket",
                "variants": {"jacket": [0, 2], "none": [0, 1]},
            },
            {"type": "number", "value": "score"},
            {"type": "text", "value": "title"},
        ],
    }
    pack = Pack(
        version=1,
        engine="chunithm",
        entries={
            HUD_SCENE_ENTRY: PackEntry(
                HUD_SCENE_ENTRY,
                "hud",
                0,
                len(payload),
                meta,
            )
        },
        data=payload,
    )
    scene = read_hud_scene(pack)
    np.testing.assert_array_equal(scene.positions, positions)
    np.testing.assert_array_equal(scene.uvs, uvs)
    np.testing.assert_array_equal(scene.secondary_uvs, secondary)
    np.testing.assert_array_equal(scene.multiply, multiply)
    np.testing.assert_array_equal(scene.add, add)
    np.testing.assert_array_equal(scene.materials, materials)
    assert scene.bytes == payload
    assert scene.capacity == 1 + 2 + 17 + 2048
    geometry = create_hud_geometry(scene)
    assert geometry.count == 0
    assert geometry.positions.shape == (scene.capacity * 18,)
    assert geometry.materials.dtype == np.uint16


def test_hud_scene_prepare_chart_uses_js_choices_and_reports_missing():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_scene import (
        HudChart,
        HudScene,
        prepare_hud_chart,
    )

    variants = {
        "difficulty": {"MASTER": [0, 0]},
        "mirror": {"none": [0, 0], "true": [0, 0], "false": [0, 0]},
        "speed": {"28": [0, 0]},
        "level": {"plus": [0, 0]},
        "jacket": {"jacket": [0, 0], "none": [0, 0]},
    }
    slots = [
        {"type": "choice", "key": key, "variants": choices}
        for key, choices in variants.items()
    ]
    scene = HudScene(
        meta={
            "slots": slots,
            "gaugeLimit": 12000,
            "missing": [
                {
                    "reason": "difficulty missing",
                    "choices": ["difficulty:MASTER"],
                },
                {
                    "reason": "not selected",
                    "choices": ["difficulty:EXPERT"],
                },
            ],
        },
        positions=np.zeros(0, dtype=np.float32),
        uvs=np.zeros(0, dtype=np.float32),
        secondary_uvs=np.zeros(0, dtype=np.float32),
        multiply=np.zeros(0, dtype=np.uint8),
        add=np.zeros(0, dtype=np.uint8),
        materials=np.zeros(0, dtype=np.uint16),
        fonts=(),
        capacity=0,
        bytes=b"",
    )
    chart = HudChart(
        title="Title",
        artist="Artist",
        difficulty="master",
        raw_level=15,
        level_decimal=50,
        ex_type=0,
        jacket=True,
        speed_row=28,
    )
    state = prepare_hud_chart(scene, chart)
    assert state.choices == {
        "difficulty": "MASTER",
        "mirror": "none",
        "speed": "28",
        "level": "plus",
        "jacket": "jacket",
        "stock": "0",
    }
    assert state.level == 15
    assert state.missing == ["difficulty missing"]

    from dataclasses import replace

    with pytest.raises(ValueError, match="difficulty"):
        prepare_hud_chart(scene, replace(chart, difficulty="expert"))


def test_hud_scene_assemble_covers_fixed_zero_choice_gauge_number_and_y_down():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_scene import (
        HudScene,
        HudValues,
        HudGeometry,
        HudChartState,
        assemble_hud,
    )

    primitive_count = 3
    positions = np.arange(primitive_count * 18, dtype=np.float32)
    colors = np.arange(6 * 4, dtype=np.uint8).reshape(6, 4)
    scene = HudScene(
        meta={
            "gaugeLimit": 12000,
            "slots": [
                {"type": "fixed", "first": 0, "count": 1},
                {"type": "zero", "value": "score", "first": 0, "count": 1},
                {"type": "choice", "key": "stock", "variants": {"0": [0, 1]}},
                {
                    "type": "gauge",
                    "first": 1,
                    "keys": [[0, 0, 1], [1000, 0, 0]],
                    "rectangles": [[0.0, 0.0, 1.0, 1.0]],
                    "corners": [0, 0, 0, 1, 0, 2, 0, 3],
                    "head": {
                        "first": 2,
                        "parent": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0],
                        "vertices": [
                            0,
                            0,
                            0,
                            0,
                            1,
                            0,
                            1,
                            0,
                            0,
                            1,
                            1,
                            0,
                        ],
                        "y": 0,
                        "scaleY": 1,
                        "x": [[0, 0, 0], [1000, 0, 0]],
                        "scaleX": [[0, 1, 0], [1000, 1, 0]],
                    },
                },
                {
                    "type": "number",
                    "value": "combo",
                    "profile": _number_profile(digits=2),
                    "matrix": [2, 0, 0, 10, 0, 3, 0, 20, 0, 0, 1, 0],
                    "yDown": True,
                    "references": [
                        {"material": 7, "uvs": [index] * 8} for index in range(10)
                    ],
                    "multiply": colors.tolist(),
                    "add": np.full((6, 4), 3, dtype=np.uint8).tolist(),
                },
            ],
        },
        positions=positions,
        uvs=np.arange(primitive_count * 12, dtype=np.float32),
        secondary_uvs=np.zeros(primitive_count * 12, dtype=np.float32),
        multiply=np.arange(primitive_count * 24, dtype=np.uint8),
        add=np.zeros(primitive_count * 24, dtype=np.uint8),
        materials=np.array([0, 1, 2], dtype=np.uint16),
        fonts=(),
        capacity=7,
        bytes=b"",
    )
    output = HudGeometry(
        count=99,
        positions=np.zeros(scene.capacity * 18, dtype=np.float32),
        uvs=np.zeros(scene.capacity * 12, dtype=np.float32),
        secondary_uvs=np.zeros(scene.capacity * 12, dtype=np.float32),
        multiply=np.zeros(scene.capacity * 24, dtype=np.uint8),
        add=np.zeros(scene.capacity * 24, dtype=np.uint8),
        materials=np.zeros(scene.capacity, dtype=np.uint16),
    )
    chart = HudChartState(
        choices={"score": "0", "combo": "12", "level": "normal"},
        level=15,
        texts={},
        missing=[],
    )
    values = HudValues(score=0, combo=12, gauge=2050, counts=(0, 0, 0, 0))
    assemble_hud(scene, chart, values, output)

    assert output.count == 7
    assert output.materials.tolist() == [0, 0, 0, 1, 2, 7, 7]
    np.testing.assert_array_equal(output.positions[0:18], positions[0:18])
    np.testing.assert_array_equal(output.positions[18:36], positions[0:18])
    gauge_start = 3 * 18
    assert (
        output.positions[gauge_start : gauge_start + 18].tolist()
        == positions[18:36].tolist()
    )
    head_start = 4 * 18
    assert float(output.positions[head_start + 1]) == pytest.approx(0.0)
    assert float(output.positions[head_start + 4]) == pytest.approx(1.0)
    number_start = 5 * 18
    assert output.positions[number_start : number_start + 18].tolist() == [
        30.0,
        20.0,
        0.0,
        30.0,
        80.0,
        0.0,
        50.0,
        20.0,
        0.0,
        50.0,
        20.0,
        0.0,
        30.0,
        80.0,
        0.0,
        50.0,
        80.0,
        0.0,
    ]
    number_count = 5
    assert output.multiply[number_count * 24 : number_count * 24 + 24].tolist() == (
        colors[[0, 1, 2, 2, 1, 3]].reshape(-1).tolist()
    )


def test_hud_scene_text_assembly_uses_prepared_glyph_and_fallback_colors():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_scene import (
        HudScene,
        HudValues,
        HudGeometry,
        HudChartState,
        HudPreparedText,
        assemble_hud,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_text_layout import (  # noqa: E501
        HudFont,
        HudTextGlyph,
    )

    font = HudFont(
        pixel_size=10,
        ascent=8,
        descent=2,
        pages=((64, 64),),
        codepoints=np.array([65], dtype=np.uint32),
        origin_x=np.array([0], dtype=np.int16),
        origin_y=np.array([0], dtype=np.int16),
        advance=np.array([10], dtype=np.int16),
        source_x=np.array([1], dtype=np.uint16),
        source_y=np.array([1], dtype=np.uint16),
        source_w=np.array([8], dtype=np.uint16),
        source_h=np.array([8], dtype=np.uint16),
        page=np.array([0], dtype=np.uint8),
    )
    glyph = HudTextGlyph(
        page=0,
        vertices=np.array(
            [
                [10, 10, 0],
                [0, 10, 0],
                [0, 0, 0],
                [10, 0, 0],
                [10, 10, 0],
                [0, 0, 0],
            ],
            dtype=np.float32,
        ),
        uvs=np.array(
            [
                [0.5, 0.0],
                [0.0, 0.0],
                [0.0, 0.5],
                [0.5, 0.5],
                [0.5, 0.0],
                [0.0, 0.5],
            ],
            dtype=np.float32,
        ),
    )
    slot = {
        "type": "text",
        "value": "title",
        "registered": False,
        "profile": {
            "flags": 0,
            "width": 100,
            "height": 20,
            "pivotX": 0,
            "pivotY": 0,
            "scaleX": 1,
            "scaleY": 1,
        },
        "matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0],
        "materials": [4],
        "multiply": np.zeros((6, 4), dtype=np.uint8).tolist(),
        "add": np.zeros((6, 4), dtype=np.uint8).tolist(),
        "fallback": {
            "multiply": np.full((6, 4), 9, dtype=np.uint8).tolist(),
            "add": np.full((6, 4), 2, dtype=np.uint8).tolist(),
        },
    }
    scene = HudScene(
        meta={"gaugeLimit": 12000, "slots": [slot]},
        positions=np.zeros(0, dtype=np.float32),
        uvs=np.zeros(0, dtype=np.float32),
        secondary_uvs=np.zeros(0, dtype=np.float32),
        multiply=np.zeros(0, dtype=np.uint8),
        add=np.zeros(0, dtype=np.uint8),
        materials=np.zeros(0, dtype=np.uint16),
        fonts=(font,),
        capacity=1,
        bytes=b"",
    )
    output = HudGeometry(
        count=0,
        positions=np.zeros(18, dtype=np.float32),
        uvs=np.zeros(12, dtype=np.float32),
        secondary_uvs=np.zeros(12, dtype=np.float32),
        multiply=np.zeros(24, dtype=np.uint8),
        add=np.zeros(24, dtype=np.uint8),
        materials=np.zeros(1, dtype=np.uint16),
    )
    state = HudChartState(
        choices={
            "level": "normal",
            "difficulty": "MASTER",
            "mirror": "none",
            "speed": "28",
            "jacket": "none",
            "stock": "0",
        },
        level=15,
        texts={
            0: HudPreparedText(
                glyphs=(glyph,),
                registered=False,
                scroll_period=None,
            )
        },
        missing=[],
    )
    assemble_hud(
        scene,
        state,
        HudValues(0, 0, 0, (0, 0, 0, 0)),
        output,
    )
    assert output.count == 1
    assert output.materials.tolist() == [4]
    assert output.multiply[:24].tolist() == [9] * 24
    assert output.add[:24].tolist() == [2] * 24
    np.testing.assert_allclose(
        output.positions.reshape(6, 3),
        glyph.vertices,
    )


def test_hud_scene_typed_contracts_drive_prepare_geometry_and_assembly():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_scene import (
        HudView,
        HudChart,
        HudScene,
        HudTexture,
        HudMaterial,
        HudSampling,
        HudFixedSlot,
        HudSceneMeta,
        HudChoiceSlot,
        HudNumberSlot,
        assemble_hud,
        prepare_hud_chart,
        create_hud_geometry,
    )

    meta = HudSceneMeta(
        view=HudView(1920, 1080),
        textures=(
            HudTexture(
                "panel",
                1,
                1,
                {"kind": "packed", "offset": 0, "length": 4},
            ),
        ),
        materials=(
            HudMaterial(
                texture=0,
                sampling=HudSampling(
                    "nearest",
                    "nearest",
                    "clamp",
                    "clamp",
                ),
                blend=0,
            ),
        ),
        fonts=(),
        primitives={"count": 1, "offset": 0},
        gauge_limit=12000,
        slots=(HudFixedSlot(first=0, count=1),),
    )
    scene = HudScene(
        meta=meta,
        positions=np.zeros(18, dtype=np.float32),
        uvs=np.zeros(12, dtype=np.float32),
        secondary_uvs=np.zeros(12, dtype=np.float32),
        multiply=np.zeros(24, dtype=np.uint8),
        add=np.zeros(24, dtype=np.uint8),
        materials=np.zeros(1, dtype=np.uint16),
        fonts=(),
        capacity=1,
        bytes=b"",
    )
    chart = HudChart(
        title="Title",
        artist="Artist",
        difficulty="MASTER",
        raw_level=15,
        level_decimal=0,
        ex_type=0,
        jacket=False,
        speed_row=28,
    )
    state = prepare_hud_chart(scene, chart)
    assert state.choices["difficulty"] == "MASTER"
    geometry = create_hud_geometry(scene)
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_scene import (
        HudValues,
    )

    assemble_hud(
        scene,
        state,
        HudValues(0, 0, 0, (0, 0, 0, 0)),
        geometry,
    )
    assert geometry.count == 1
    # 额外构造可重复使用的 typed number/choice 槽位，避免只验证被选中分支。
    choice = HudChoiceSlot(
        key="jacket",
        variants={"none": (0, 0), "jacket": (0, 1)},
    )
    number = HudNumberSlot(
        value="score",
        profile=_number_profile(digits=2),
        matrix=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0],
        y_down=False,
        references=({"material": 0, "uvs": [0] * 8},),
        multiply=((255, 255, 255, 255),) * 6,
        add=((0, 0, 0, 0),) * 6,
    )
    assert choice.type == "choice"
    assert number.type == "number"
