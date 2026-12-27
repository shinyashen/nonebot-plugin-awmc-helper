"""落雪 ``assets/uvAnimation.test.ts`` 的完整语义移植。

来源：maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``，
``packages/chunithm-chart-engine/src/assets/uvAnimation.test.ts``。
"""

from __future__ import annotations

import math
import struct
from dataclasses import FrozenInstanceError

import numpy as np
import pytest


class _Bytes:
    def __init__(self) -> None:
        self.values = bytearray()

    def u8(self, value: int) -> None:
        self.values.append(value & 0xFF)

    def u16(self, value: int) -> None:
        self.values.extend(struct.pack("<H", value & 0xFFFF))

    def u32(self, value: int) -> None:
        self.values.extend(struct.pack("<I", value & 0xFFFFFFFF))

    def raw(self, value: bytes) -> None:
        self.values.extend(value)

    def string(self, value: str, *, wide: bool = False) -> None:
        encoded = value.encode("utf-8")
        if wide:
            self.u16(len(encoded) + 1)
        else:
            self.u8(len(encoded) + 1)
        self.raw(encoded)
        self.u8(0)

    def bytes(self) -> bytes:
        return bytes(self.values)


def _metadata(frame_count: int, tracks: int) -> bytes:
    body = _Bytes()
    body.u8(7)
    body.string("uva::AnimDatabase", wide=True)
    body.u8(0)
    body.string("fixture")
    body.u8(0)
    body.string("yabukita::Object")
    body.raw(bytes((1, 0, 0)))
    body.u8(0)
    body.string("uva::AnimDatabase")
    body.raw(bytes((1, 1, 0)))
    body.string("_pSceneProperty")
    body.u8(1)
    body.u16(2)
    body.u8(0)
    body.string("uva::SceneProperty")
    body.raw(bytes((1, 1, 0)))
    for name in (
        "_magicWord",
        "_frameNumber",
        "_uvOffsetAnimationNumber",
    ):
        body.string(name)
        body.u8(1)
        body.u16(4)
    body.u8(0)
    body.u8(0)
    body.u16(0)
    body.u16(2)
    body.u16(2)
    body.u32(2)
    body.u16(10002)
    body.u16(3)
    body.u32(12)
    body.u32(0x30414D48)
    body.u32(frame_count)
    body.u32(tracks)
    header = _Bytes()
    header.raw(b"YABX")
    header.u32(1)
    header.u32(len(body.values))
    header.u32(0)
    header.raw(body.bytes())
    return header.bytes()


def _fixture_data(
    *,
    frame_count: int = 9,
    metadata_tracks: int = 2,
    names: tuple[str, str, str, str, str, str] = (
        "image",
        "UV0",
        "effect",
        "image",
        "Others",
        "body",
    ),
    keys: tuple[tuple[int, float, float, int], ...] | None = None,
    curve_type: int | None = None,
    compact: dict | None = None,
) -> tuple[bytes, dict[int, int]]:
    name_bytes = ("\0".join(names) + "\0").encode()
    tracks = bytearray(4 + 2 * 68)
    struct.pack_into("<I", tracks, 0, 2)
    for index in range(2):
        at = 4 + index * 68
        struct.pack_into("<f", tracks, at + 52, 7.0 if index else -0.0)
        struct.pack_into("<f", tracks, at + 56, 8.0 if index else 1.0)
        struct.pack_into("<f", tracks, at + 60, 99.0)
        struct.pack_into("<f", tracks, at + 64, 88.0)
    key_rows = keys or (
        (0, 2.0, 0.5, 0),
        (8, 4.0, -0.25, 2),
    )
    struct.pack_into(
        "<I",
        tracks,
        4 + 12,
        curve_type if curve_type is not None else (1 if compact else 0),
    )
    struct.pack_into(
        "<I",
        tracks,
        4 + 12 + 8,
        len(compact["keys"]) if compact else len(key_rows),
    )
    struct.pack_into("<I", tracks, 4 + 48, 0x4000)
    if compact:
        second = 4 + 68
        struct.pack_into(
            "<I",
            tracks,
            second,
            compact.get("sample_curve_type", 3),
        )
        struct.pack_into(
            "<I",
            tracks,
            second + 8,
            len(compact["samples"]),
        )
        struct.pack_into("<I", tracks, second + 48, 0x2000)
    pool = bytearray(4 + len(key_rows) * 12)
    struct.pack_into("<I", pool, 0, len(key_rows))
    for index, (frame, value, tangent, mode) in enumerate(key_rows):
        at = 4 + index * 12
        struct.pack_into("<f", pool, at, value)
        struct.pack_into("<f", pool, at + 4, tangent)
        struct.pack_into("<HH", pool, at + 8, frame, mode)
    chunks: list[tuple[int, bytes]] = [(6, name_bytes), (2, bytes(pool))]
    if compact:
        compact_keys = compact["keys"]
        compact_pool = bytearray(4 + len(compact_keys) * 8)
        struct.pack_into("<I", compact_pool, 0, len(compact_keys))
        for index, (frame, value, tangent, mode) in enumerate(compact_keys):
            at = 4 + index * 8
            struct.pack_into("<f", compact_pool, at, tangent)
            struct.pack_into("<hH", compact_pool, at + 4, value, (mode << 14) | frame)
        samples = compact["samples"]
        sampled_pool = bytearray(4 + len(samples) * 2)
        struct.pack_into("<I", sampled_pool, 0, len(samples))
        for index, value in enumerate(samples):
            struct.pack_into("<h", sampled_pool, 4 + index * 2, value)
        if not compact.get("with_float_pool", False):
            chunks.pop(1)
        chunks.extend(((3, bytes(compact_pool)), (5, bytes(sampled_pool))))
    chunks.extend(
        (
            (0, _metadata(frame_count, metadata_tracks)),
            (10, bytes((0x57, 0x2C, 0x33, 0x01))),
            (9, bytes(tracks)),
        )
    )
    offset = 0x80 + len(chunks) * 0x100 + 32
    positions: dict[int, int] = {}
    for kind, data in chunks:
        positions[kind] = offset
        offset += len(data) + 17
    output = bytearray(offset)
    output[:4] = b"CVU\0"
    struct.pack_into("<I", output, 4, len(chunks))
    for index, (kind, data) in enumerate(chunks):
        at = 0x80 + index * 0x100
        struct.pack_into(
            "<IIII",
            output,
            at,
            kind,
            index,
            len(data),
            positions[kind],
        )
        output[positions[kind] : positions[kind] + len(data)] = data
    return bytes(output), positions


def _u32_view(output: np.ndarray) -> list[int]:
    return [int(value) for value in output.astype("<f4").view("<u4")]


def test_uv_reads_tracks_samples_cubic_and_owns_decoded_values():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (  # noqa: E501
        sample_uv_track,
        read_uv_animation,
    )

    data, _ = _fixture_data()
    padded = bytes(7) + data
    animation = read_uv_animation(padded[7 : 7 + len(data)])
    assert animation.frame_count == 9
    assert [
        (track.texture_name, track.channel, track.material_name)
        for track in animation.tracks
    ] == [
        ("image", "UV0", "effect"),
        ("image", "Others", "body"),
    ]
    output = np.full(6, -99.0, dtype="f4")
    sample_uv_track(animation.tracks[0], 4, output)
    np.testing.assert_array_equal(output, [-0.0, 3.75, 1, 1, -99, -99])
    sample_uv_track(animation.tracks[0], 8, output)
    np.testing.assert_array_equal(output[:4], [-0.0, 4, 1, 1])
    sample_uv_track(animation.tracks[1], 0, output)
    np.testing.assert_array_equal(output[:4], [7, 8, 1, 1])

    mutable = bytearray(data)
    decoded = read_uv_animation(bytes(mutable))
    mutable[:] = b"\0" * len(mutable)
    sample_uv_track(decoded.tracks[0], 4, output)
    np.testing.assert_array_equal(output[:4], [-0.0, 3.75, 1, 1])


@pytest.mark.parametrize(
    "channel",
    ["UV1", "Specular", "Normal", "Incandescence"],
)
def test_uv_shared_channels_only_accepted_in_stage_layout(channel):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (  # noqa: E501
        UvAnimationError,
        read_uv_animation,
    )

    data, _ = _fixture_data(names=("image", "UV0", "effect", "image", channel, "body"))
    with pytest.raises(UvAnimationError, match="channel"):
        read_uv_animation(data)
    assert read_uv_animation(data, shared=True).tracks[1].channel == channel
    unknown, _ = _fixture_data(
        names=("image", "UV0", "effect", "image", "unknown", "body")
    )
    with pytest.raises(UvAnimationError, match="channel"):
        read_uv_animation(unknown, shared=True)


def test_uv_cubic_bits_match_keys_and_segment_sides():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (  # noqa: E501
        sample_uv_track,
        read_uv_animation,
    )

    data, _ = _fixture_data(
        frame_count=51,
        keys=(
            (0, 1.0, 0.009999990463256836, 0),
            (6, 1.1200000047683716, 0.019999980926513672, 0),
            (49, 1.9800000190734863, 0.019999980926513672, 0),
            (50, 2.0, 0.009999990463256836, 2),
        ),
    )
    track = read_uv_animation(data).tracks[0]
    output = np.zeros(4, dtype="f4")
    cases = (
        (0, 1065353216),
        (1065353216, 1065462734),
        (1077936128, 1065793618),
        (1086324715, 1066359847),
        (1086324736, 1066359849),
        (1086324757, 1066359851),
        (1111752704, 1073574052),
        (1112014848, 1073741824),
    )
    for frame_word, value_word in cases:
        frame = np.array([frame_word], dtype="<u4").view("<f4")[0]
        sample_uv_track(track, float(frame), output)
        assert _u32_view(output) == [
            0x80000000,
            value_word,
            1065353216,
            1065353216,
        ]


@pytest.mark.parametrize(
    "frame",
    [-0.000001, 8.00000001, math.nan, math.inf, -math.inf],
)
def test_uv_rejects_out_of_range_frame(frame):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (  # noqa: E501
        UvAnimationError,
        sample_uv_track,
        read_uv_animation,
    )

    track = read_uv_animation(_fixture_data()[0]).tracks[0]
    with pytest.raises(UvAnimationError):
        sample_uv_track(track, frame)
    with pytest.raises(UvAnimationError):
        sample_uv_track(track, 0, np.zeros(3, dtype="f4"))


@pytest.mark.parametrize("value", [0xFF, 0x80])
def test_uv_rejects_non_utf8_magic(value):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (  # noqa: E501
        UvAnimationError,
        read_uv_animation,
    )

    data = bytearray(_fixture_data()[0])
    data[0] = value
    with pytest.raises(UvAnimationError):
        read_uv_animation(bytes(data))


@pytest.mark.parametrize(
    ("name", "mutate"),
    [
        ("magic", lambda b, p, v: b.__setitem__(0, 0)),
        ("directory count", lambda b, p, v: struct.pack_into("<I", b, 4, 10000)),
        (
            "duplicate kind",
            lambda b, p, v: struct.pack_into("<I", b, 0x180, 6),
        ),
        ("directory index", lambda b, p, v: struct.pack_into("<I", b, 0x84, 1)),
        (
            "overlap",
            lambda b, p, v: struct.pack_into("<I", b, 0x18C, p[6]),
        ),
        (
            "header overlap",
            lambda b, p, v: struct.pack_into("<I", b, 0x8C, 0),
        ),
        (
            "version",
            lambda b, p, v: struct.pack_into("<I", b, p[10], 0),
        ),
        (
            "pool size",
            lambda b, p, v: struct.pack_into("<I", b, p[2], 3),
        ),
        (
            "track size",
            lambda b, p, v: struct.pack_into("<I", b, p[9], 3),
        ),
        (
            "name terminator",
            lambda b, p, v: b.__setitem__(p[6] + 34, 1),
        ),
        (
            "curve kind",
            lambda b, p, v: struct.pack_into("<I", b, p[9] + 4 + 12, 1),
        ),
        (
            "curve range",
            lambda b, p, v: struct.pack_into("<I", b, p[9] + 4 + 12 + 4, 2),
        ),
        (
            "key mode",
            lambda b, p, v: struct.pack_into("<H", b, p[2] + 4 + 10, 1),
        ),
        (
            "key order",
            lambda b, p, v: struct.pack_into("<H", b, p[2] + 4 + 12 + 8, 0),
        ),
        (
            "first key",
            lambda b, p, v: struct.pack_into("<H", b, p[2] + 4 + 8, 1),
        ),
        (
            "last key",
            lambda b, p, v: struct.pack_into("<H", b, p[2] + 4 + 12 + 8, 7),
        ),
        (
            "terminal mode",
            lambda b, p, v: struct.pack_into("<H", b, p[2] + 4 + 12 + 10, 0),
        ),
        (
            "key value",
            lambda b, p, v: struct.pack_into("<f", b, p[2] + 4, math.nan),
        ),
        (
            "static value",
            lambda b, p, v: struct.pack_into("<f", b, p[9] + 4 + 52, math.inf),
        ),
    ],
)
def test_uv_rejects_malformed_resources(name, mutate):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (  # noqa: E501
        UvAnimationError,
        read_uv_animation,
    )

    data, positions = _fixture_data()
    mutable = bytearray(data)
    mutate(mutable, positions, None)
    with pytest.raises(UvAnimationError):
        read_uv_animation(bytes(mutable))


@pytest.mark.parametrize("frame_count", [0, 65537])
def test_uv_rejects_invalid_metadata_frame_count(frame_count):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (  # noqa: E501
        UvAnimationError,
        read_uv_animation,
    )

    with pytest.raises(UvAnimationError):
        read_uv_animation(_fixture_data(frame_count=frame_count)[0])


def test_uv_rejects_track_disagreement_and_truncation():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (  # noqa: E501
        UvAnimationError,
        read_uv_animation,
    )

    with pytest.raises(UvAnimationError):
        read_uv_animation(_fixture_data(metadata_tracks=1)[0])
    data = _fixture_data()[0]
    for length in (0, 7, 0x580 - 1, len(data) - 30):
        with pytest.raises(UvAnimationError):
            read_uv_animation(data[:length])


def test_uv_decoded_tracks_are_recursively_immutable():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (  # noqa: E501
        UvKey,
        read_uv_animation,
    )

    animation = read_uv_animation(_fixture_data()[0])
    assert isinstance(animation.tracks, tuple)
    key = animation.tracks[0].curves[1].keys[0]
    assert isinstance(key, UvKey)
    with pytest.raises(FrozenInstanceError):
        key.frame = 1


def test_uv_final_mode_zero_only_in_bounded_shared_stage_layout():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (  # noqa: E501
        UvAnimationError,
        sample_uv_track,
        read_uv_animation,
    )

    data, _ = _fixture_data(
        keys=(
            (0, 2, 0, 2),
            (4, 3, 0, 2),
            (8, 4, 0.5, 0),
        )
    )
    with pytest.raises(UvAnimationError, match="span"):
        read_uv_animation(data)
    track = read_uv_animation(data, shared=True).tracks[0]
    output = np.zeros(4, dtype="f4")
    for frame, expected in ((0, 2), (3.999, 2), (4, 3), (7.999, 3), (8, 4)):
        sample_uv_track(track, frame, output)
        assert output[1] == expected
    single_fixture, _ = _fixture_data(
        frame_count=1,
        keys=((0, 4, 0, 0),),
    )
    with pytest.raises(UvAnimationError, match="span"):
        read_uv_animation(single_fixture, shared=True)


COMPACT_KEYS = ((0, 16384, 0.5, 0), (8, -32767, -0.25, 2))
SAMPLES = (0, 4096, 8191, -12287, 16383, 20479, -24575, 28671, 32767)


def _compact_fixture(**overrides):
    compact = {
        "keys": COMPACT_KEYS,
        "samples": SAMPLES,
        **overrides,
    }
    return _fixture_data(compact=compact)


def test_uv_compact_keys_and_per_frame_samples():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (  # noqa: E501
        read_uv_animation,
    )

    animation = read_uv_animation(_compact_fixture()[0])
    cubic = animation.tracks[0].curves[1]
    assert cubic.kind == 0
    assert [(key.frame, key.mode) for key in cubic.keys] == [(0, 0), (8, 2)]
    assert cubic.keys[0].value == pytest.approx(np.float32(16384 / 32767))
    assert cubic.keys[0].tangent == 0.5
    assert cubic.keys[1].value == -1
    assert cubic.keys[1].tangent == -0.25
    sampled = animation.tracks[1].curves[0]
    assert sampled.kind == 3
    assert [(key.frame, key.mode) for key in sampled.keys] == [
        (frame, 2 if frame == len(SAMPLES) - 1 else 3) for frame in range(len(SAMPLES))
    ]


@pytest.mark.parametrize("mode", [1, 3])
def test_uv_rejects_invalid_compact_key_modes(mode):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (  # noqa: E501
        UvAnimationError,
        read_uv_animation,
    )

    with pytest.raises(UvAnimationError):
        read_uv_animation(
            _compact_fixture(keys=(COMPACT_KEYS[0], (8, -32767, -0.25, mode)))[0]
        )


def test_uv_rejects_compact_shape_curve_and_pool_errors():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (  # noqa: E501
        UvAnimationError,
        read_uv_animation,
    )

    with pytest.raises(UvAnimationError):
        read_uv_animation(
            _compact_fixture(keys=(COMPACT_KEYS[0], (9, -32767, -0.25, 2)))[0]
        )
    with pytest.raises(UvAnimationError):
        read_uv_animation(_compact_fixture(samples=SAMPLES[1:])[0])
    with pytest.raises(UvAnimationError):
        read_uv_animation(_compact_fixture(sample_curve_type=0)[0])
    with pytest.raises(UvAnimationError):
        read_uv_animation(_fixture_data(curve_type=1)[0])
    with pytest.raises(UvAnimationError):
        read_uv_animation(_fixture_data(curve_type=3)[0])
    with pytest.raises(UvAnimationError):
        read_uv_animation(_compact_fixture(with_float_pool=True)[0])


def test_uv_compact_final_mode_zero_only_in_shared_layout():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (  # noqa: E501
        UvAnimationError,
        sample_uv_track,
        read_uv_animation,
    )

    data = _compact_fixture(keys=(COMPACT_KEYS[0], (8, -32767, -0.25, 0)))[0]
    with pytest.raises(UvAnimationError, match="span"):
        read_uv_animation(data)
    track = read_uv_animation(data, shared=True).tracks[0]
    assert sample_uv_track(track, 8)[1] == -1
    single, _ = _fixture_data(
        frame_count=1,
        compact={
            "keys": ((0, 16384, 0.5, 0),),
            "samples": (0,),
        },
    )
    with pytest.raises(UvAnimationError, match="span"):
        read_uv_animation(single, shared=True)
