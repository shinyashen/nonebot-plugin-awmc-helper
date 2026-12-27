"""中二交互输入的 lane、key beam 与 slider LED 纯状态合同。"""


def test_surface_sample_lane_rows_split_front_and_rear_masks():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_input import (  # noqa: E501
        lane_rows,
    )

    assert lane_rows(0) == (0, 0)
    assert lane_rows((1 << 0) | (1 << 1) | (1 << 5) | (1 << 30)) == (
        (1 << 0) | (1 << 15),
        (1 << 0) | (1 << 2),
    )


def test_key_beams_emit_changes_and_respect_hidden_lanes():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_key_beams import (  # noqa: E501
        create_key_beams,
    )

    writes: list[tuple[int, int | None, int]] = []
    beams = create_key_beams(
        lambda lane, display, step: writes.append((lane, display, step))
    )
    beams.hit(0b11, 4)
    beams.update(step=10, touched=0b11, hidden=0)
    assert writes == [(0, 0, 10), (1, 0, 10)]

    writes.clear()
    beams.update(step=11, touched=0, hidden=0)
    assert writes == [(0, None, 11), (1, None, 11)]

    writes.clear()
    beams.hit(0b11, 3)
    beams.update(step=12, touched=0b11, hidden=1)
    assert writes == [(1, 0, 12)]


def test_slider_lights_advance_half_frame_and_publish_on_phase_two():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.play_slider_lights import (  # noqa: E501
        create_slider_lights,
    )

    frames: list[bytes] = []
    lights = create_slider_lights(
        lambda rgb: frames.append(bytes(rgb)),
        divider_row=4,
    )
    assert len(frames) == 1
    assert frames[0][:3] == bytes((255, 255, 0))
    assert frames[0][3:6] == bytes((255, 0, 255))

    lights.hit(1, False)
    lights.step(step=4, touched=1, sustained=0)
    assert len(frames) == 1
    lights.step(step=6, touched=1, sustained=0)
    assert len(frames) == 2
    assert frames[1][:3] == bytes((255, 5, 132))
