# ruff: noqa: E501
"""Stage/play camera 与 Field camera sample 求值测试。"""

from __future__ import annotations

import struct
import hashlib
from types import SimpleNamespace

import numpy as np
import pytest


def _float_word(value: float) -> int:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_camera_math import (
        float_to_bits,
    )

    return float_to_bits(value)


def _env():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_camera_math import (
        FloatEnv,
    )

    return FloatEnv(fpcw=0x037F, mxcsr=0x1F80)


def _settings() -> tuple[int, ...]:
    no_reference = 0xFFFFFFFF
    values = [0] * 0x17
    values[0x00 >> 2] = _float_word(-1)
    values[0x0C >> 2] = _float_word(27.5)
    values[0x10 >> 2] = _float_word(1)
    values[0x14 >> 2] = _float_word(1500)
    values[0x18 >> 2] = _float_word(-1)
    values[0x44 >> 2] = no_reference
    values[0x50 >> 2] = no_reference
    values[0x2C >> 2] = 0
    return tuple(values)


def _states():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_play_camera import (
        PlayCameraState,
    )

    return (
        PlayCameraState(0, (0.0, 57.0, 44.0), (0.0, 3.0, -146.5)),
        PlayCameraState(
            101,
            (0.014000000432133675, 57.0, 44.0),
            (0.1860000044107437, 3.0, -146.5),
        ),
    )


def _snapshot():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_play_camera import (
        PlayCameraTable,
        PlayCameraSnapshot,
    )

    words = [[0, 0, 0] for _ in range(13)]
    words[0] = [_float_word(1), 0, 0]
    words[1] = [_float_word(1500), 0, 0]
    words[2] = [_float_word(27.5), 0, 0]
    words[3] = [_float_word(1), 0, 0]
    words[4] = [_float_word(1), 0, 0]
    words[5] = [_float_word(1), 0, 0]
    words[6] = [1, 0, 0]
    words[8] = [0, 0, _float_word(200)]
    words[10] = [0, _float_word(1), 0]
    dirty = [1 if index in {2, 8} else 0 for index in range(13)]
    identity = (
        1.0,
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
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
    )
    return PlayCameraSnapshot(
        table=PlayCameraTable(words, dirty, 1),
        view=identity,
        projection=identity,
        view_projection=identity,
    )


def _input(**overrides):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_play_camera import (
        PlayCameraInput,
        PlayCameraResource,
    )

    values = {
        "resource": PlayCameraResource(_settings(), _states()),
        "initial": _snapshot(),
        "state": 0,
        "world": (0.0, 0.0, 0.0),
        "environment": _env(),
    }
    values.update(overrides)
    return PlayCameraInput(**values)


def _camera_sample(settings: tuple[int, ...], states) -> bytes:
    data = bytearray(4096)

    def u32(offset: int, value: int) -> None:
        struct.pack_into("<I", data, offset, value & 0xFFFFFFFF)

    def i32(offset: int, value: int) -> None:
        struct.pack_into("<i", data, offset, value)

    data[0:4] = b"AFNC"
    u32(4, len(data) - 32)
    u32(8, 32)
    payload = 32
    u32(payload, 0x77ED9BB9)
    u32(payload + 4, 64)  # root node relative to AFNC base 0
    u32(payload + 12, 1)
    node = 64
    u32(node, 0x5B8D81)
    i32(node + 4, 1000)
    u32(node + 0x40, 512)
    u32(node + 0x44, len(states))
    u32(node + 0x5C, 256)
    for index, word in enumerate(settings):
        u32(256 + index * 4, word)
    for state_index, state in enumerate(states):
        state_at = 512 + state_index * 32
        i32(state_at, state.id)
        u32(state_at + 0x14, 700 + state_index * 160)
        u32(state_at + 0x18, 2)
        for element, position in (
            (1, state.position),
            (2, state.target),
        ):
            motion_index = state_index * 2 + element - 1
            motion = 700 + motion_index * 80
            header = 1100 + motion_index * 32
            record = 1300 + motion_index * 80
            u32(motion, 100)
            i32(motion + 0x1C, -1)
            u32(motion + 0x20, 0 if element == 2 else motion + 80)
            u32(motion + 0x24, header)
            u32(header, element)
            u32(header + 4, 1)
            u32(header + 8, record)
            u32(record + 0x1C, 0xBF800000)
            u32(record + 0x20, 1)
            for offset, value in zip((0x34, 0x38, 0x3C), position):
                u32(record + offset, _float_word(value))
    return bytes(data)


def test_evaluate_play_camera_returns_single_precision_matrices():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_play_camera import (
        evaluate_play_camera,
    )

    view = evaluate_play_camera(_input(), 1920, 1080)
    assert view.viewport == (1920, 1080)
    for matrix in (view.view, view.projection, view.view_projection):
        assert isinstance(matrix, np.ndarray)
        assert matrix.dtype == np.float32
        assert matrix.tolist()
        assert len(matrix) == 16
    assert view.eye == (0.0, 57.0, 44.0)
    assert view.up == pytest.approx((0.0, 0.9620952606201172, -0.27271363139152527))


def test_evaluate_play_camera_matches_packed_720p_reference():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_camera import (
        FIELD_CAMERA_A,
        FIELD_CAMERA_B,
        FIELD_VIEW_PROJECTION,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_play_camera import (
        evaluate_play_camera,
    )

    view = evaluate_play_camera(_input(), 1280, 720)
    np.testing.assert_array_equal(
        view.view, np.asarray(FIELD_CAMERA_A, dtype=np.float32)
    )
    np.testing.assert_array_equal(
        view.projection,
        np.asarray(FIELD_CAMERA_B, dtype=np.float32),
    )
    np.testing.assert_array_equal(
        view.view_projection,
        np.asarray(FIELD_VIEW_PROJECTION, dtype=np.float32),
    )


def test_evaluate_play_camera_composes_projection_times_view():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_camera_math import (
        multiply_matrix,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_play_camera import (
        evaluate_play_camera,
    )

    view = evaluate_play_camera(_input(), 1280, 720)
    np.testing.assert_array_equal(
        view.view_projection,
        multiply_matrix(view.projection, view.view, _env()),
    )


def test_evaluate_play_camera_world_offset_and_detached_setting():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_camera_math import (
        float_to_bits,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_play_camera import (
        PlayCameraResource,
        evaluate_play_camera,
    )

    offset = evaluate_play_camera(_input(world=(1.0, 2.0, 3.0)), 1920, 1080)
    assert offset.eye == (1.0, 59.0, 47.0)
    settings = list(_settings())
    settings[0x2C >> 2] = 1
    detached = evaluate_play_camera(
        _input(
            world=(1.0, 2.0, 3.0),
            resource=PlayCameraResource(tuple(settings), _states()),
        ),
        1920,
        1080,
    )
    assert detached.eye == (0.0, 57.0, 44.0)
    assert float_to_bits(0.0) == 0


def test_evaluate_play_camera_selects_state_by_id():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_play_camera import (
        evaluate_play_camera,
    )

    view = evaluate_play_camera(_input(state=101), 1920, 1080)
    assert view.eye == _states()[1].position


def test_evaluate_play_camera_roll_changes_view_not_reported_up():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_camera_math import (
        look_at,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_play_camera import (
        PlayCameraResource,
        evaluate_play_camera,
    )

    plain = evaluate_play_camera(_input(), 1920, 1080)
    settings = list(_settings())
    settings[0] = _float_word(90)
    rolled = evaluate_play_camera(
        _input(resource=PlayCameraResource(tuple(settings), _states())),
        1920,
        1080,
    )
    assert rolled.up == plain.up
    assert not np.array_equal(rolled.view, plain.view)
    incoming = rolled.stage_environment
    assert incoming.roll_code == 0
    np.testing.assert_array_equal(
        look_at(incoming.eye, incoming.target, incoming.up, _env()),
        rolled.view,
    )


def test_evaluate_play_camera_scales_projection_with_aspect():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_play_camera import (
        evaluate_play_camera,
    )

    wide = evaluate_play_camera(_input(), 1920, 1080)
    tall = evaluate_play_camera(_input(), 1080, 1920)
    assert wide.projection[0] != tall.projection[0]


@pytest.mark.parametrize(
    ("width", "height"),
    [(0, 1080), (1920, -1), (1.5, 1080), (np.nan, 1080), (1920, 2**31)],
)
def test_evaluate_play_camera_rejects_invalid_dimensions(width, height):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_play_camera import (
        PlayCameraError,
        evaluate_play_camera,
    )

    with pytest.raises(PlayCameraError):
        evaluate_play_camera(_input(), width, height)


def test_evaluate_play_camera_rejects_unsupported_settings_and_state():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_camera_math import (
        FloatEnv,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_play_camera import (
        PlayCameraError,
        PlayCameraResource,
        evaluate_play_camera,
    )

    with pytest.raises(PlayCameraError):
        evaluate_play_camera(
            _input(resource=PlayCameraResource(_settings()[:22], _states())),
            1920,
            1080,
        )
    for index, value in ((1, 1), (0x44 >> 2, 0), (0x08 >> 2, 1)):
        settings = list(_settings())
        settings[index] = value
        with pytest.raises(PlayCameraError):
            evaluate_play_camera(
                _input(resource=PlayCameraResource(tuple(settings), _states())),
                1920,
                1080,
            )
    with pytest.raises(PlayCameraError):
        evaluate_play_camera(_input(state=9), 1920, 1080)
    with pytest.raises(PlayCameraError):
        evaluate_play_camera(
            _input(environment=FloatEnv(0x037F, 0x1F81)),
            1920,
            1080,
        )
    with pytest.raises(ValueError, match="Rounding mode"):
        evaluate_play_camera(
            _input(environment=FloatEnv(0x0C7F, 0x1F80)),
            1920,
            1080,
        )


def test_read_camera_sample_roundtrips_settings_and_states():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_camera_sample import (
        read_camera_sample,
    )

    sample = _camera_sample(_settings(), _states())
    resource = read_camera_sample(sample, 1000)
    assert resource.settings == _settings()
    assert resource.states == _states()


def test_field_camera_uses_pack_sample_state_and_world_generically():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_camera import (
        read_field_camera_frame,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_play_camera import (
        evaluate_play_camera,
    )

    sample = _camera_sample(_settings(), _states())
    snapshot = _snapshot()
    initial_raw = {
        "table": {
            "words": snapshot.table.words,
            "dirty": snapshot.table.dirty,
            "changed": snapshot.table.changed,
        },
        "view": list(snapshot.view),
        "projection": list(snapshot.projection),
        "viewProjection": list(snapshot.view_projection),
    }
    meta = {
        "environment": {"fpcw": 0x037F, "mxcsr": 0x1F80},
        "camera": {"initial": initial_raw, "state": 101, "world": [1, 2, 3]},
        "sample": {
            "name": "field/camera/sample",
            "sha256": hashlib.sha256(sample).hexdigest(),
        },
    }
    pack = SimpleNamespace(
        entries={
            "field/camera/inputs": SimpleNamespace(meta=meta),
            "field/camera/sample": object(),
        },
        read=lambda name: sample if name == "field/camera/sample" else b"",
    )
    frame = read_field_camera_frame(pack, 1920, 1080)
    expected = evaluate_play_camera(
        _input(state=101, world=(1.0, 2.0, 3.0)), 1920, 1080
    )
    assert frame.eye == expected.eye
    assert frame.eye != _states()[1].position
    assert frame.view == frame.camera_a
    assert frame.projection == frame.camera_b
    np.testing.assert_array_equal(
        np.asarray(frame.camera_a, dtype=np.float32),
        expected.view,
    )
    np.testing.assert_array_equal(
        np.asarray(frame.camera_b, dtype=np.float32),
        expected.projection,
    )
    assert frame.stage_environment == expected.stage_environment
