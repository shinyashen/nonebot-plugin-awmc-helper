"""落雪 Field CHUNPACK 公开解码语义测试。"""

from __future__ import annotations

import json
import struct


def _pack(entries):
    offsets = []
    payload = bytearray()
    for name, kind, content, meta in entries:
        offsets.append(len(payload))
        payload.extend(content)
    base = 12
    for _ in range(3):
        raw_entries = [
            {
                "name": name,
                "kind": kind,
                "offset": base + offsets[index],
                "length": len(content),
                "meta": meta,
            }
            for index, (name, kind, content, meta) in enumerate(entries)
        ]
        index = json.dumps(
            {"version": 1, "engine": "chunithm", "entries": raw_entries}
        ).encode()
        updated = 12 + len(index)
        if updated == base:
            break
        base = updated
    return b"CHUNPACK" + struct.pack("<I", len(index)) + index + bytes(payload)


def _mesh_payload(values=(1.0, 2.0, 3.0)) -> bytes:
    return struct.pack("<fffH", *values, 0)


def _mesh_meta() -> dict[str, object]:
    return {
        "vertexCount": 1,
        "attributes": [{"name": "aPosition", "size": 3, "offset": 0}],
        "indexType": "u16",
        "indexCount": 1,
        "indexOffset": 12,
    }


def test_field_pack_decodes_wall_meshes_shaders_statics_and_camera():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_pack import (
        read_field_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_primitives import (  # noqa: E501
        wall_z,
    )

    wall_template = bytes(24)
    line_meta = {
        "key": 7,
        "mesh": "field/barline/mesh",
        "program": "barline",
        "byColor": ["tex/bar"],
        "sampler": {"addressU": 1},
        "uniforms": {"uScalar": {"kind": "float", "value": 1}},
        "commands": [[1, 0]],
        "passIndex": 16,
        "sortDistanceOffset": 0,
        "world3x4": list(range(12)),
    }
    entries = [
        (
            "field/wall/meta",
            "table",
            b"",
            {"stride": 24, "count": 1, "program": "wall"},
        ),
        ("field/wall/template", "table", wall_template, {}),
        (
            "field/wall/z",
            "table",
            struct.pack("<I", 0x40600000),
            {},
        ),
        (
            "field/wall/positions",
            "table",
            b"",
            {"rows": [{"rawId": 0, "number": 1, "zBits": 0x40600000}]},
        ),
        (
            "field/track/meta",
            "table",
            b"",
            {
                "mesh": "field/track/mesh",
                "program": "track",
                "passIndex": 16,
            },
        ),
        ("field/track/mesh", "mesh", _mesh_payload(), _mesh_meta()),
        (
            "field/mask/meta",
            "table",
            b"",
            {
                "mesh": "field/mask/mesh",
                "program": "mask",
                "passIndex": 16,
            },
        ),
        ("field/mask/mesh", "mesh", _mesh_payload(), _mesh_meta()),
        (
            "field/divider-options",
            "table",
            b"",
            {
                "rows": [{"value": "0", "label": "关闭"}],
                "defaultRow": 0,
                "defaultColor": 0,
                "colors": 1,
            },
        ),
        ("field/barline/mesh", "mesh", _mesh_payload(), _mesh_meta()),
        ("field/barline", "table", b"", line_meta),
        (
            "field/camera/inputs",
            "table",
            b"",
            {
                "environment": {"fpcw": 0x037F, "mxcsr": 0x1F80},
                "camera": {"state": 0},
                "sample": {"name": "field/camera/sample"},
            },
        ),
        ("field/camera/sample", "sample", b"camera", {}),
        (
            "field/speed-options",
            "table",
            b"",
            {"rows": [{"value": "0", "label": "1"}]},
        ),
        ("field/shader/wall", "shader", b"wall-vs\0wall-fs", {}),
        (
            "field/static/model",
            "table",
            b"",
            {
                "modelUrl": "model",
                "key": 9,
                "meshes": [
                    {
                        "mesh": "field/track/mesh",
                        "program": "model",
                        "textures": [],
                        "uniforms": {},
                        "commands": [[0, 1]],
                        "passIndex": 16,
                        "sortDistanceOffset": 1,
                        "world3x4": list(range(12)),
                    }
                ],
            },
        ),
    ]
    data = read_field_pack(read_pack(_pack(entries)))
    assert wall_z(data.wall, 0) == 3.5
    assert data.wall.positions[0]["number"] == 1
    assert data.track[0]["program"] == "track"
    assert data.track[1].attributes["aPosition"].values.tolist() == [
        1.0,
        2.0,
        3.0,
    ]
    assert data.track[1].indices.tolist() == [0]
    assert data.mask[0]["program"] == "mask"
    assert data.shaders["wall"].vertex == "wall-vs"
    assert data.shaders["wall"].fragment == "wall-fs"
    assert data.statics[0].model_url == "model"
    assert data.statics[0].meshes[0].textures == ()
    assert data.barline.by_color == ("tex/bar",)
    assert data.barline.mesh.textures[0].uniform == "uTexture0"
    assert data.barline.mesh.textures[0].id == "tex/bar"
    assert data.dividers.models == ()
    assert data.speed_options == ({"value": "0", "label": "1"},)
    assert data.camera.environment == {"fpcw": 0x037F, "mxcsr": 0x1F80}
    assert data.camera.sample_bytes == b"camera"
