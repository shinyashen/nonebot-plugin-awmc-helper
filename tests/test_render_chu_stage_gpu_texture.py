"""Stage texture pack 到原生 GL 的上传与生命周期合同。"""

from __future__ import annotations

import json
import struct

import pytest


def _ktx2(
    vk_format: int,
    width: int,
    height: int,
    sizes: tuple[int, ...],
    *,
    faces: int = 1,
) -> bytes:
    level_index = 12 + 4 * 9 + 4 * 4 + 8 * 2
    # 简化布局：把 level payload 依次放在索引之后，索引里的 offset 指向实际起点。
    relative = level_index + 24 * len(sizes)
    output = bytearray(relative + sum(sizes))
    output[:12] = bytes.fromhex("ab4b5458203230bb0d0a1a0a")
    struct.pack_into("<I", output, 12, vk_format)
    struct.pack_into("<II", output, 20, width, height)
    struct.pack_into("<I", output, 36, faces)
    struct.pack_into("<I", output, 40, len(sizes))
    at = relative
    for index, size in enumerate(sizes):
        struct.pack_into(
            "<QQQ",
            output,
            level_index + index * 24,
            at,
            size,
            0,
        )
        output[at : at + size] = bytes([index + 1]) * size
        at += size
    return bytes(output)


def _pack(entries: dict[str, bytes]) -> bytes:
    offset = 12
    raw_entries = []
    index = b""
    for _ in range(4):
        raw_entries = []
        at = offset
        for name in sorted(entries):
            payload = entries[name]
            raw_entries.append(
                {
                    "name": name,
                    "kind": "texture",
                    "offset": at,
                    "length": len(payload),
                    "meta": {},
                }
            )
            at += len(payload)
        index = json.dumps(
            {
                "version": 1,
                "engine": "chunithm-stage",
                "entries": raw_entries,
            },
            separators=(",", ":"),
        ).encode()
        next_offset = 12 + len(index)
        if next_offset == offset:
            break
        offset = next_offset
    return (
        b"CHUNPACK"
        + struct.pack("<I", len(index))
        + index
        + b"".join(entries[name] for name in sorted(entries))
    )


class _Gl:
    def __init__(self):
        self.next_handle = 1
        self.deleted = []
        self.calls = []
        self.alignment = 4

    def create_texture(self):
        value = self.next_handle
        self.next_handle += 1
        return value

    def delete_texture(self, handle):
        self.deleted.append(handle)

    def active_texture(self, unit):
        self.calls.append(("active", unit))

    def bind_texture(self, target, handle):
        self.calls.append(("bind", target, handle))

    def tex_image_2d(
        self,
        target,
        level,
        internal_format,
        width,
        height,
        pixel_format,
        pixel_type,
        data,
    ):
        self.calls.append(
            (
                "image",
                target,
                level,
                internal_format,
                width,
                height,
                pixel_format,
                pixel_type,
                len(data),
            )
        )

    def compressed_tex_image_2d(
        self,
        target,
        level,
        internal_format,
        width,
        height,
        data,
    ):
        self.calls.append(
            (
                "compressed",
                target,
                level,
                internal_format,
                width,
                height,
                len(data),
            )
        )

    def tex_parameter_i(self, target, parameter, value):
        self.calls.append(("parameter", target, parameter, value))

    def get_integer(self, parameter):
        assert parameter == 0x0CF5
        return self.alignment

    def pixel_store_i(self, parameter, value):
        assert parameter == 0x0CF5
        self.alignment = value


def test_stage_texture_pack_uploads_rgba8_compressed_and_cubemap():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_texture import (  # noqa: E501
        upload_stage_texture_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_texture_upload import (  # noqa: E501
        RGBA,
        RGBA8,
        TEXTURE_2D,
        UNSIGNED_BYTE,
        TEXTURE_CUBE_MAP,
        TEXTURE_MAX_LEVEL,
        TEXTURE_BASE_LEVEL,
    )

    rgba = _ktx2(37, 4, 4, (64,))
    bc1 = _ktx2(133, 8, 8, (32, 8))
    cube = _ktx2(133, 4, 4, (48,), faces=6)
    pack = read_pack(
        _pack(
            {
                "tex/base/rgba8": rgba,
                "tex/compressed/BC1": bc1,
                "tex/environment/cube": cube,
            }
        ),
        expected_engine="chunithm-stage",
    )
    gl = _Gl()
    uploaded = upload_stage_texture_pack(gl, pack)
    assert set(uploaded.textures) == {
        "base/rgba8",
        "compressed/BC1",
        "environment/cube",
    }
    assert [texture.cube for texture in uploaded.cube_textures] == [True]
    assert uploaded.cube_textures[0] is uploaded.textures["environment/cube"]
    assert ("image", TEXTURE_2D, 0, RGBA8, 4, 4, RGBA, UNSIGNED_BYTE, 64) in gl.calls
    assert ("compressed", TEXTURE_2D, 0, 0x83F1, 8, 8, 32) in gl.calls
    assert ("compressed", TEXTURE_2D, 1, 0x83F1, 4, 4, 8) in gl.calls
    assert (
        "compressed",
        TEXTURE_CUBE_MAP + 5,
        0,
        0x83F1,
        4,
        4,
        8,
    ) in gl.calls
    assert (TEXTURE_2D, TEXTURE_BASE_LEVEL, 0) in [
        item[1:] for item in gl.calls if item[0] == "parameter"
    ]
    assert (TEXTURE_2D, TEXTURE_MAX_LEVEL, 1) in [
        item[1:] for item in gl.calls if item[0] == "parameter"
    ]
    assert gl.alignment == 4
    uploaded.dispose()
    assert gl.deleted == [3, 2, 1]
    uploaded.dispose()
    assert gl.deleted == [3, 2, 1]


def test_stage_texture_pack_cleans_partial_uploads_on_invalid_payload():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_texture import (  # noqa: E501
        upload_stage_texture_pack,
    )

    good = _ktx2(37, 4, 4, (64,))
    bad = bytearray(_ktx2(133, 4, 4, (8,)))
    # 截掉 payload 并把 level length 改大，触发上传前尺寸校验。
    index_at = 12 + 4 * 9 + 4 * 4 + 8 * 2
    struct.pack_into("<Q", bad, index_at + 8, 99)
    pack = read_pack(
        _pack({"tex/aaa-good": good, "tex/zzz-bad": bytes(bad)}),
        expected_engine="chunithm-stage",
    )
    gl = _Gl()
    with pytest.raises(ValueError, match="KTX2 mip"):
        upload_stage_texture_pack(gl, pack)
    assert gl.deleted == [1]
    assert gl.alignment == 4
