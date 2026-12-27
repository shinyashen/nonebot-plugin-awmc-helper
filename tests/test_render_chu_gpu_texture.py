"""落雪 ``assets/ktx2.test.ts`` 与 ``gpuUpload.test.ts`` 的迁移。"""

from __future__ import annotations

import struct

import pytest


def _ktx2(
    vk_format: int,
    width: int,
    height: int,
    sizes: list[int],
    *,
    faces: int = 1,
) -> bytes:
    magic = bytes.fromhex("ab4b5458203230bb0d0a1a0a")
    index_at = 12 + 4 * 9 + 4 * 4 + 8 * 2
    offset = index_at + len(sizes) * 24
    output = bytearray(offset + sum(sizes))
    output[:12] = magic
    struct.pack_into("<I", output, 12, vk_format)
    struct.pack_into("<I", output, 16, 1)
    struct.pack_into("<I", output, 20, width)
    struct.pack_into("<I", output, 24, height)
    struct.pack_into("<I", output, 36, faces)
    struct.pack_into("<I", output, 40, len(sizes))
    for index, size in enumerate(sizes):
        struct.pack_into(
            "<QQQ",
            output,
            index_at + index * 24,
            offset,
            size,
            size,
        )
        offset += size
    return bytes(output)


def test_parse_ktx2_reads_levels_and_rejects_invalid_shapes():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Ktx2FormatError,
        parse_ktx2,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_texture_upload import (  # noqa: E501
        VK_FORMAT_BC3_UNORM,
        VK_FORMAT_BC1_RGBA_UNORM,
    )

    image = parse_ktx2(_ktx2(VK_FORMAT_BC3_UNORM, 256, 128, [32768, 8192, 2048]))
    assert image.vk_format == VK_FORMAT_BC3_UNORM
    assert [(level.width, level.height) for level in image.levels] == [
        (256, 128),
        (128, 64),
        (64, 32),
    ]
    assert image.levels[1].length == 8192

    with pytest.raises(Ktx2FormatError, match="KTX2"):
        parse_ktx2(bytes(80))
    compressed = bytearray(_ktx2(VK_FORMAT_BC1_RGBA_UNORM, 4, 4, [8]))
    struct.pack_into("<I", compressed, 44, 1)
    with pytest.raises(Ktx2FormatError, match="supercompression"):
        parse_ktx2(bytes(compressed))

    cube = bytearray(_ktx2(VK_FORMAT_BC1_RGBA_UNORM, 4, 4, [48], faces=6))
    assert parse_ktx2(bytes(cube)).faces == 6
    struct.pack_into("<I", cube, 24, 2)
    with pytest.raises(Ktx2FormatError, match="dimensions"):
        parse_ktx2(bytes(cube))
    struct.pack_into("<I", cube, 24, 4)
    struct.pack_into("<I", cube, 36, 5)
    with pytest.raises(Ktx2FormatError, match="faces"):
        parse_ktx2(bytes(cube))
    truncated = _ktx2(VK_FORMAT_BC1_RGBA_UNORM, 4, 4, [8])
    with pytest.raises(Ktx2FormatError, match="越界"):
        parse_ktx2(truncated[:-4])


class _GL:
    def __init__(self, extensions) -> None:
        self.extensions = extensions
        self.calls: list[tuple[object, ...]] = []

    def get_extension(self, name):
        return self.extensions.get(name)

    def create_texture(self):
        self.calls.append(("create",))
        return 1

    def delete_texture(self, texture):
        self.calls.append(("delete", texture))

    def bind_texture(self, target, texture):
        self.calls.append(("bind", target, texture))

    def tex_storage_2d(self, target, levels, internal, width, height):
        self.calls.append(("storage", target, levels, internal, width, height))

    def tex_sub_image_2d(
        self,
        target,
        level,
        x,
        y,
        width,
        height,
        format_value,
        pixel_type,
        data,
    ):
        self.calls.append(
            (
                "sub",
                target,
                level,
                width,
                height,
                len(data),
            )
        )

    def compressed_tex_sub_image_2d(
        self,
        target,
        level,
        x,
        y,
        width,
        height,
        format_value,
        data,
    ):
        self.calls.append(
            (
                "csub",
                target,
                level,
                width,
                height,
                format_value,
                len(data),
            )
        )

    def tex_parameter_i(self, target, parameter, value):
        self.calls.append(("param", target, parameter, value))


S3TC = {
    "WEBGL_compressed_texture_s3tc": {
        "COMPRESSED_RGBA_S3TC_DXT1_EXT": 0x83F1,
        "COMPRESSED_RGBA_S3TC_DXT3_EXT": 0x83F2,
        "COMPRESSED_RGBA_S3TC_DXT5_EXT": 0x83F3,
    }
}
ASTC = {
    "WEBGL_compressed_texture_astc": {
        "COMPRESSED_RGBA_ASTC_4x4_KHR": 0x93B0,
    }
}


def test_upload_ktx2_compressed_bc_and_rgba_paths():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.texture_format import (  # noqa: E501
        TextureChoice,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_texture_upload import (  # noqa: E501
        RGBA8,
        TEXTURE_2D,
        VK_FORMAT_BC2_UNORM,
        VK_FORMAT_BC3_UNORM,
        VK_FORMAT_R8G8B8A8_UNORM,
        upload_ktx2,
    )

    gl = _GL(S3TC)
    upload_ktx2(
        gl,
        _ktx2(VK_FORMAT_BC2_UNORM, 8, 8, [64, 16]),
        TextureChoice("bc", False, False),
    )
    storage = next(call for call in gl.calls if call[0] == "storage")
    assert storage == ("storage", TEXTURE_2D, 2, 0x83F2, 8, 8)
    compressed = [call for call in gl.calls if call[0] == "csub"]
    assert compressed == [
        ("csub", TEXTURE_2D, 0, 8, 8, 0x83F2, 64),
        ("csub", TEXTURE_2D, 1, 4, 4, 0x83F2, 16),
    ]

    gl = _GL(S3TC)
    result = upload_ktx2(
        gl,
        _ktx2(VK_FORMAT_BC3_UNORM, 8, 8, [64, 16]),
        TextureChoice("bc", False, False),
    )
    assert result.gpu_bytes == 80
    assert result.levels == 2

    gl = _GL({})
    upload_ktx2(
        gl,
        _ktx2(VK_FORMAT_R8G8B8A8_UNORM, 2, 2, [16, 4]),
        TextureChoice("rgba8", False, True),
    )
    assert [call[2] for call in gl.calls if call[0] == "sub"] == [0, 1]
    assert any(call[:4] == ("storage", TEXTURE_2D, 2, RGBA8) for call in gl.calls)


def test_upload_ktx2_drops_top_mip_and_uploads_all_cube_faces():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.texture_format import (  # noqa: E501
        TextureChoice,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_texture_upload import (  # noqa: E501
        TEXTURE_CUBE_MAP,
        VK_FORMAT_R8G8B8A8_UNORM,
        TEXTURE_CUBE_MAP_POSITIVE_X,
        upload_ktx2,
    )

    gl = _GL({})
    result = upload_ktx2(
        gl,
        _ktx2(VK_FORMAT_R8G8B8A8_UNORM, 4, 4, [64, 16, 4]),
        TextureChoice("rgba8", True, False),
    )
    assert result.width == 2
    assert result.levels == 2
    assert [call[2] for call in gl.calls if call[0] == "sub"] == [0, 1]

    gl = _GL({})
    cube = upload_ktx2(
        gl,
        _ktx2(
            VK_FORMAT_R8G8B8A8_UNORM,
            2,
            2,
            [96, 24],
            faces=6,
        ),
        TextureChoice("rgba8", False, True),
    )
    assert cube.target == TEXTURE_CUBE_MAP
    assert cube.gpu_bytes == 120
    assert cube.texture == 1
    subs = [call for call in gl.calls if call[0] == "sub"]
    assert [(call[2], call[5], call[1]) for call in subs] == [
        (level, size, target)
        for level, size in ((0, 16), (1, 4))
        for target in range(
            TEXTURE_CUBE_MAP_POSITIVE_X,
            TEXTURE_CUBE_MAP_POSITIVE_X + 6,
        )
    ]


def test_upload_ktx2_validates_before_allocation_and_missing_extensions():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.texture_format import (  # noqa: E501
        TextureChoice,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_texture_upload import (  # noqa: E501
        VK_FORMAT_R8G8B8A8_UNORM,
        VK_FORMAT_ASTC_4x4_UNORM,
        upload_ktx2,
    )

    gl = _GL({})
    with pytest.raises(ValueError, match="level size"):
        upload_ktx2(
            gl,
            _ktx2(VK_FORMAT_R8G8B8A8_UNORM, 2, 2, [80], faces=6),
            TextureChoice("rgba8", False, True),
        )
    assert gl.calls == []
    with pytest.raises(RuntimeError, match="ASTC"):
        upload_ktx2(
            gl,
            _ktx2(VK_FORMAT_ASTC_4x4_UNORM, 4, 4, [16]),
            TextureChoice("astc", False, False),
        )
