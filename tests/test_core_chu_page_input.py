"""落雪页面输入合同：``chunithm-controls.test.ts`` 9 块与控制器纯解码。"""

from __future__ import annotations

import pytest

_COMMIT = "c51d089593d211e877a6deaa283f2fc13ae2f739"
_CONTROLS = "tests/chunithm-controls.test.ts"
_YUBIDECK = "tests/chunithm-yubideck.test.ts"


def test_each_finger_can_strike_same_lane_while_another_holds_it():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_controls import (  # noqa: E501
        create_controls,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_touch_zones import (  # noqa: E501
        TouchPosition,
        create_touch_gestures,
    )

    held = create_controls()
    fingers = create_touch_gestures(held)
    point = TouchPosition(lane=3, x=0.3, lane_width=0.04)
    fingers.start(1)
    fingers.start(2)
    first = fingers.move(1, point)
    second = fingers.move(2, point)
    assert [(item.lanes, item.down) for item in first] == [(8, True)]
    assert [(item.lanes, item.down) for item in second] == [(8, True)]
    assert first != second
    assert fingers.end(1) == []
    assert held.snapshot().lanes == 8
    assert [(item.lanes, item.air, item.down) for item in fingers.end(2)] == [
        (8, False, False)
    ]


def test_repeated_hold_changes_nothing():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_input import (  # noqa: E501
        ButtonHold,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_controls import (  # noqa: E501
        create_controls,
    )

    held = create_controls()
    held.hold("key:Space", ButtonHold(0, True))
    assert held.hold("key:Space", ButtonHold(0, True)) == []


def test_half_lane_swipe_stays_in_lane_and_reversal_starts_new_swipe():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_controls import (  # noqa: E501
        create_controls,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_touch_zones import (  # noqa: E501
        TouchPosition,
        create_touch_gestures,
    )

    held = create_controls()
    fingers = create_touch_gestures(held)
    fingers.start(1)

    def move(x: float):
        return fingers.move(
            1,
            TouchPosition(lane=3, x=x, lane_width=1.0),
        )

    move(0.3)
    assert move(0.6) == []
    assert move(0.45) == []
    assert move(0.75) == []
    assert any(getattr(item, "flick", None) == 8 for item in move(0.96))


def test_air_motion_repeats_without_release_and_other_finger_sustains():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_controls import (  # noqa: E501
        create_controls,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_touch_zones import (  # noqa: E501
        TouchPosition,
        create_touch_gestures,
    )

    held = create_controls()
    fingers = create_touch_gestures(held)
    air_down = [(0, True, True)]

    def shape(changes):
        return [(item.lanes, item.air, item.down) for item in changes]

    fingers.start(1)
    fingers.start(2)
    assert shape(fingers.move(1, TouchPosition(height=0.49, beam=2))) == air_down
    assert fingers.move(1, TouchPosition(height=0.51, beam=3)) == []
    assert shape(fingers.move(1, TouchPosition(height=0.65, beam=3))) == air_down
    assert fingers.move(1, TouchPosition(height=0.65, beam=3)) == []
    assert shape(fingers.move(1, TouchPosition(height=0.3, beam=1))) == air_down
    fingers.move(2, TouchPosition(height=0.3, beam=1))
    assert fingers.end(1) == []
    assert shape(fingers.end(2)) == [(0, True, False)]


def test_release_all_releases_every_lane_and_air_once():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_input import (  # noqa: E501
        ButtonHold,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_controls import (  # noqa: E501
        NO_HOLD,
        create_controls,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_keyboard import (  # noqa: E501
        DEFAULT_KEY_BINDINGS,
        key_hold,
    )

    held = create_controls()
    held.hold("key:KeyA", key_hold(DEFAULT_KEY_BINDINGS, "KeyA"))
    held.hold("Space", ButtonHold(0, True))
    assert [(item.lanes, item.air, item.down) for item in held.release_all()] == [
        (0, True, False),
        (3, False, False),
    ]
    assert held.hold("Space", NO_HOLD) == []


def _camera():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_camera import (  # noqa: E501
        NOTE_CAMERA,
        camera_view_projection,
    )

    return camera_view_projection(NOTE_CAMERA, 1600, 900)


def _project(camera, x: float, z: float):
    clip = [
        float(camera[row * 4] * x + camera[row * 4 + 2] * z + camera[row * 4 + 3])
        for row in (0, 1, 3)
    ]
    return {
        "x": (clip[0] / clip[2] + 1.0) / 2.0,
        "y": (1.0 - clip[1] / clip[2]) / 2.0,
    }


def test_touch_on_judgment_line_holds_lane_drawn_under_it():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_touch_zones import (  # noqa: E501
        GROUND_HEIGHT,
        touch_position,
    )

    camera = _camera()
    for index in range(16):
        point = _project(camera, (index - 8) * 4 + 2, -65)
        result = touch_position(
            camera,
            point["x"],
            point["y"],
            GROUND_HEIGHT["default"],
        )
        assert result is not None
        assert result.lane == index


def test_touch_further_up_field_follows_perspective():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_touch_zones import (  # noqa: E501
        GROUND_HEIGHT,
        touch_position,
    )

    camera = _camera()
    inner = _project(camera, -28 + 0.5, -65 - 20)
    assert inner["y"] > 2 / 3
    result = touch_position(
        camera,
        inner["x"],
        inner["y"],
        GROUND_HEIGHT["max"],
    )
    assert result is not None
    assert result.lane == 1


def test_touch_beside_field_holds_outer_lane_and_outside_is_null():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_touch_zones import (  # noqa: E501
        touch_position,
    )

    camera = _camera()
    left = touch_position(camera, 0.0, 0.95, 17)
    right = touch_position(camera, 1.0, 0.95, 17)
    assert left is not None
    assert left.lane == 0
    assert right is not None
    assert right.lane == 15
    assert touch_position(camera, 1.02, 0.95, 17) is None


@pytest.mark.parametrize("percent", [8, 17, 45])
def test_slider_height_moves_bottom_of_six_air_bands(percent):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_touch_zones import (  # noqa: E501
        AIR_TOP,
        touch_position,
    )

    camera = _camera()
    boundary = 1.0 - percent / 100.0
    for beam in range(6):
        y = boundary - ((boundary - AIR_TOP) * (beam + 0.5)) / 6.0
        result = touch_position(camera, 0.5, y, percent)
        assert result is not None
        assert result.beam == beam
    at_boundary = touch_position(camera, 0.5, boundary, percent)
    assert at_boundary is not None
    assert at_boundary.lane == 8
    assert touch_position(camera, 0.5, 0.02, percent) is None


def test_keyboard_labels_bindings_and_clear_previous_lane():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_keyboard import (  # noqa: E501
        DEFAULT_KEY_BINDINGS,
        bind_key,
        key_hold,
        key_label,
    )

    assert key_label("KeyA") == "A"
    assert key_label("Digit3") == "3"
    assert key_label("Numpad7") == "Num7"
    assert key_label("ArrowUp") == "Up"
    assert key_label("Semicolon") == ";"
    assert key_hold(DEFAULT_KEY_BINDINGS, "KeyA").lanes == 0b11
    changed = bind_key(DEFAULT_KEY_BINDINGS, "KeyA", 4)
    assert changed["lanes"][0] == []
    assert changed["lanes"][4] == ["KeyA"]
    air_changed = bind_key(DEFAULT_KEY_BINDINGS, "Space", 0)
    assert air_changed["air"] == []


def test_yubideck_decodes_all_channels_air_swaps_and_rejects_bad_reports():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_controller_adapters import (  # noqa: E501
        decode_yubideck,
    )

    data = bytearray(45)
    for index in range(32):
        data[2 + index] = 40
        assert decode_yubideck(0, data).touch == 1 << index
        data[2 + index] = 0
    data[2] = 39
    for index, mask in enumerate((2, 1, 8, 4, 32, 16)):
        data[0] = 0xC0 | (1 << index)
        assert decode_yubideck(0, data).beams == mask
    data[0] = 0
    assert decode_yubideck(0, data).touch == 0
    for length in (0, 36, 44, 46, 47, 64):
        with pytest.raises(ValueError, match="长度:"):
            decode_yubideck(0, bytes(length))
    with pytest.raises(ValueError, match="ID: 1"):
        decode_yubideck(1, bytes(45))


def test_tasoller_decoders_and_light_frames_preserve_wire_layout():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.page_controller_adapters import (  # noqa: E501
        TASOLLER_ADAPTER,
        TASOLLER_PLUS_ADAPTER,
    )

    report = bytearray(36)
    report[0] = 0x44
    report[1] = 0x42
    report[2] = 0x54
    report[3] = 0x3D
    decode = TASOLLER_ADAPTER.create_decoder()
    first = decode(report)
    assert first.beams == 0
    assert first.blocked_beams == 0x3D
    report[3] = 0x3F
    second = decode(report)
    assert second.beams == 0x02
    assert second.blocked_beams == 0x3D

    plus = TASOLLER_PLUS_ADAPTER.create_decoder()
    report = bytearray(36)
    report[0] = 0x44
    report[1] = 0x42
    report[2] = 0x54
    report[3] = 1
    report[4] = 20
    sample = plus(report)
    assert sample.touch == 1 << 30
    assert sample.beams == 1 << 5
    with pytest.raises(ValueError, match="不支持"):
        plus(bytes(35))

    rgb = bytes(range(31 * 3))
    tasoller_frame = TASOLLER_ADAPTER.lights.encode(rgb)
    assert tasoller_frame[:2] == b"BL"
    assert tasoller_frame[3:6] == bytes((91, 90, 92))
    plus_frame = TASOLLER_PLUS_ADAPTER.lights.encode(rgb)
    assert plus_frame[:3] == bytes((0x44, 0x4C, 0x02))
    assert plus_frame[3:6] == bytes((90, 91, 92))
