"""中二引擎 CHUNPACK/KTX2 资源索引测试。"""

import json
import struct

import pytest


def _pack_bytes(
    entries: list[dict[str, object]],
    payload: bytes,
    *,
    version: int = 1,
    engine: str = "chunithm",
) -> bytes:
    relative = [dict(entry) for entry in entries]
    base_offset = 12
    for _ in range(3):
        adjusted = [
            {**entry, "offset": base_offset + int(entry["offset"])}
            for entry in relative
        ]
        index = json.dumps(
            {"version": version, "engine": engine, "entries": adjusted}
        ).encode()
        next_base = 12 + len(index)
        if next_base == base_offset:
            break
        base_offset = next_base
    return b"CHUNPACK" + struct.pack("<I", len(index)) + index + payload


def _ktx2_bytes(
    payload: bytes,
    *,
    width: int = 4,
    height: int = 2,
    faces: int = 1,
    level_count: int = 1,
    supercompression: int = 0,
) -> bytes:
    header = bytearray(80 + level_count * 24)
    header[:12] = bytes.fromhex("ab4b5458203230bb0d0a1a0a")
    struct.pack_into("<I", header, 12, 37)
    struct.pack_into("<II", header, 20, width, height)
    struct.pack_into("<I", header, 36, faces)
    struct.pack_into("<I", header, 40, level_count)
    struct.pack_into("<I", header, 44, supercompression)
    data_offset = 80 + level_count * 24
    struct.pack_into("<QQ", header, 80, data_offset, len(payload))
    return bytes(header) + payload


def test_read_pack_and_slice_entries():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
        pack_slice,
    )

    payload = b"mesh" + b"shader-data"
    data = _pack_bytes(
        [
            {
                "name": "mesh/quad",
                "kind": "mesh",
                "offset": 0,
                "length": 4,
                "meta": {"stride": 8},
            },
            {
                "name": "shader/test",
                "kind": "shader",
                "offset": 4,
                "length": 11,
                "meta": {},
            },
        ],
        payload,
    )
    pack = read_pack(data)
    assert pack.engine == "chunithm"
    assert pack.entries["mesh/quad"].meta == {"stride": 8}
    assert pack.read("mesh/quad") == b"mesh"
    assert pack.read("shader/test") == b"shader-data"
    assert [entry.name for entry in pack.by_kind("mesh")] == ["mesh/quad"]
    assert pack_slice(pack, "mesh/quad") == b"mesh"


def test_retain_pack_entries_copies_selected_payloads_with_alignment():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
        retain_pack_entries,
    )

    payload = b"mesh" + b"shader-data" + b"kept"
    pack = read_pack(
        _pack_bytes(
            [
                {
                    "name": "mesh/quad",
                    "kind": "mesh",
                    "offset": 0,
                    "length": 4,
                    "meta": {"stride": 8},
                },
                {
                    "name": "tex/7/rgba8",
                    "kind": "texture",
                    "offset": 4,
                    "length": 11,
                    "meta": {"rgba8Only": True},
                },
                {
                    "name": "shader/test",
                    "kind": "shader",
                    "offset": 15,
                    "length": 4,
                    "meta": {},
                },
            ],
            payload,
        )
    )
    retained = retain_pack_entries(pack, lambda entry: entry.kind != "texture")
    assert list(retained.entries) == ["mesh/quad", "shader/test"]
    assert retained.read("mesh/quad") == b"mesh"
    assert retained.read("shader/test") == b"kept"
    assert retained.entries["shader/test"].offset == 16
    assert retained.entries["shader/test"].meta == {}
    assert retained.data is not pack.data
    assert pack.read("tex/7/rgba8") == b"shader-data"


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"not-a-pack", "不是 CHUNPACK"),
        (_pack_bytes([], b"", version=2), "版本"),
        (_pack_bytes([], b"", engine="maimai"), "引擎不匹配"),
        (
            _pack_bytes(
                [
                    {
                        "name": "bad",
                        "kind": "mesh",
                        "offset": 2,
                        "length": 4,
                        "meta": {},
                    }
                ],
                b"abc",
            ),
            "越界",
        ),
        (
            _pack_bytes(
                [
                    {
                        "name": "same",
                        "kind": "mesh",
                        "offset": 0,
                        "length": 1,
                        "meta": {},
                    },
                    {
                        "name": "same",
                        "kind": "mesh",
                        "offset": 0,
                        "length": 1,
                        "meta": {},
                    },
                ],
                b"x",
            ),
            "重复",
        ),
    ],
)
def test_read_pack_rejects_invalid_headers(data, message):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        PackFormatError,
        read_pack,
    )

    with pytest.raises(PackFormatError, match=message):
        read_pack(data)


def test_parse_ktx2_returns_level_layout_and_payload():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        parse_ktx2,
    )

    image = parse_ktx2(_ktx2_bytes(b"rgba", width=8, height=4))
    assert image.vk_format == 37
    assert image.width == 8
    assert image.height == 4
    assert image.faces == 1
    assert image.levels[0].width == 8
    assert image.levels[0].height == 4
    assert image.read_level() == b"rgba"


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"not-ktx2", "不是 KTX2"),
        (_ktx2_bytes(b"x", supercompression=1), "supercompression"),
        (_ktx2_bytes(b"x", faces=6), "faces"),
    ],
)
def test_parse_ktx2_rejects_unsupported_or_invalid_data(data, message):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Ktx2FormatError,
        parse_ktx2,
    )

    with pytest.raises(Ktx2FormatError, match=message):
        parse_ktx2(data)
