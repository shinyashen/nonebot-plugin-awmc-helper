"""中二 pack mesh/model/field 表测试。"""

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


def test_read_mesh_decodes_attributes_and_indices():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.scene import (
        read_mesh,
    )

    vertices = np.array(
        [
            [-1, -1, 0, 1, 0, 0, 1],
            [1, -1, 0, 0, 1, 0, 1],
            [0, 1, 0, 0, 0, 1, 1],
        ],
        dtype="<f4",
    )
    indices = np.array([0, 1, 2], dtype="<u2")
    payload = vertices.tobytes() + indices.tobytes()
    data = _pack_with(
        [
            {
                "name": "mesh/tri",
                "kind": "mesh",
                "offset": 0,
                "length": len(payload),
                "meta": {
                    "vertexCount": 3,
                    "indexCount": 3,
                    "indexType": "u16",
                    "indexOffset": vertices.nbytes,
                    "stride": 28,
                    "attributes": [
                        {"name": "aPosition", "size": 3, "offset": 0},
                        {"name": "aColor", "size": 4, "offset": 12},
                    ],
                },
            }
        ],
        payload,
    )
    mesh = read_mesh(read_pack(data), "mesh/tri")
    assert mesh.stride == 28
    np.testing.assert_array_equal(mesh.attribute("aPosition"), vertices[:, :3])
    np.testing.assert_array_equal(mesh.attribute("aColor"), vertices[:, 3:])
    np.testing.assert_array_equal(mesh.indices(), indices)


def test_note_model_and_field_scene_metadata():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.scene import (
        note_model,
        read_field_scene,
    )

    payload = bytes(288)
    entries: list[dict[str, object]] = [
        {
            "name": "note/model/77",
            "kind": "table",
            "offset": 0,
            "length": 0,
            "meta": {
                "modelUrl": "models/tap.json",
                "meshes": ["mesh/tri"],
                "materials": [{"program": "tap"}],
                "program": "tap",
                "layer": 23,
                "pass": 2,
                "initialKey": 34176,
            },
        },
        {
            "name": "field/wall/template",
            "kind": "table",
            "offset": 0,
            "length": 288,
            "meta": {},
        },
    ]
    for name, kind in [
        ("field/track/meta", "table"),
        ("field/barline", "table"),
        ("field/wall/meta", "table"),
        ("field/mask/meta", "table"),
    ]:
        entries.append(
            {
                "name": name,
                "kind": kind,
                "offset": 0,
                "length": 0,
                "meta": {"name": name},
            }
        )
    for name in (
        "field/mesh/track-surface",
        "field/mesh/divider-5",
        "field/mesh/field-mask",
    ):
        vertices = bytes(24)
        indices = bytes(2)
        entries.append(
            {
                "name": name,
                "kind": "mesh",
                "offset": 0,
                "length": len(vertices + indices),
                "meta": {
                    "vertexCount": 1,
                    "indexCount": 1,
                    "indexType": "u16",
                    "indexOffset": len(vertices),
                    "attributes": [{"name": "aPosition", "size": 3, "offset": 0}],
                },
            }
        )
    pack = read_pack(_pack_with(entries, payload))
    model = note_model(pack, 77)
    assert model.model_url == "models/tap.json"
    assert model.layer == 23
    field = read_field_scene(pack)
    assert len(field.wall_template) == 288
    assert field.track_mesh.name == "field/mesh/track-surface"


def test_scene_rejects_missing_or_bad_mesh():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        PackFormatError,
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.scene import (
        read_mesh,
    )

    pack = read_pack(_pack_with([], b""))
    with pytest.raises(PackFormatError, match="不存在"):
        read_mesh(pack, "mesh/missing")
