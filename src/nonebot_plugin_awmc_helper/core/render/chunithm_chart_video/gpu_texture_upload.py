"""落雪 ``assets/gpuUpload.ts`` 的 KTX2 原始块上传语义。

本模块只依赖最小 OpenGL2 纹理协议，不借用客户端解码或重编码压缩块。
RGBA8、BC1/2/3、ASTC 4×4 与 ETC2 RGB/RGBA 均按 KTX2 mip/face 原样上传。
"""

from __future__ import annotations

import math
from typing import Any, Protocol
from dataclasses import dataclass
from collections.abc import Mapping

from .pack import VK_FORMAT, parse_ktx2
from .texture_format import TextureChoice

VK_FORMAT_R8G8B8A8_UNORM = VK_FORMAT["R8G8B8A8_UNORM"]
VK_FORMAT_BC1_RGBA_UNORM = VK_FORMAT["BC1_RGBA_UNORM"]
VK_FORMAT_BC2_UNORM = VK_FORMAT["BC2_UNORM"]
VK_FORMAT_BC3_UNORM = VK_FORMAT["BC3_UNORM"]
VK_FORMAT_ETC2_R8G8B8_UNORM = VK_FORMAT["ETC2_R8G8B8_UNORM"]
VK_FORMAT_ETC2_R8G8B8A8_UNORM = VK_FORMAT["ETC2_R8G8B8A8_UNORM"]
VK_FORMAT_ASTC_4x4_UNORM = VK_FORMAT["ASTC_4x4_UNORM"]

TEXTURE_2D = 0x0DE1
TEXTURE_CUBE_MAP = 0x8513
TEXTURE_CUBE_MAP_POSITIVE_X = 0x8515
RGBA = 0x1908
RGBA8 = 0x8058
UNSIGNED_BYTE = 0x1401
TEXTURE_BASE_LEVEL = 0x813C
TEXTURE_MAX_LEVEL = 0x813D


class TextureUploadGl(Protocol):
    def get_extension(self, name: str) -> Any: ...

    def create_texture(self) -> Any: ...

    def delete_texture(self, texture: Any) -> None: ...

    def bind_texture(self, target: int, texture: Any) -> None: ...

    def tex_storage_2d(
        self,
        target: int,
        levels: int,
        internal_format: int,
        width: int,
        height: int,
    ) -> None: ...

    def tex_sub_image_2d(
        self,
        target: int,
        level: int,
        x: int,
        y: int,
        width: int,
        height: int,
        format: int,
        pixel_type: int,
        data: bytes,
    ) -> None: ...

    def compressed_tex_sub_image_2d(
        self,
        target: int,
        level: int,
        x: int,
        y: int,
        width: int,
        height: int,
        format: int,
        data: bytes,
    ) -> None: ...

    def tex_parameter_i(
        self,
        target: int,
        parameter: int,
        value: int,
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class UploadedKtx2:
    texture: Any
    target: int
    width: int
    height: int
    levels: int
    gpu_bytes: int


def _extension_constant(extension: Any, name: str) -> int:
    if isinstance(extension, Mapping):
        value = extension[name]
    else:
        value = getattr(extension, name)
    if type(value) is not int:
        raise ValueError(f"压缩纹理扩展常量 {name} 不是整数")
    return value


def _compressed_format(
    gl: TextureUploadGl,
    vk_format: int,
) -> int | None:
    if vk_format == VK_FORMAT_BC1_RGBA_UNORM:
        extension = gl.get_extension("WEBGL_compressed_texture_s3tc")
        if extension is None:
            raise RuntimeError("BC1 payload requires WEBGL_compressed_texture_s3tc")
        return _extension_constant(
            extension,
            "COMPRESSED_RGBA_S3TC_DXT1_EXT",
        )
    if vk_format == VK_FORMAT_BC2_UNORM:
        extension = gl.get_extension("WEBGL_compressed_texture_s3tc")
        if extension is None:
            raise RuntimeError("BC2 payload requires WEBGL_compressed_texture_s3tc")
        return _extension_constant(
            extension,
            "COMPRESSED_RGBA_S3TC_DXT3_EXT",
        )
    if vk_format == VK_FORMAT_BC3_UNORM:
        extension = gl.get_extension("WEBGL_compressed_texture_s3tc")
        if extension is None:
            raise RuntimeError("BC3 payload requires WEBGL_compressed_texture_s3tc")
        return _extension_constant(
            extension,
            "COMPRESSED_RGBA_S3TC_DXT5_EXT",
        )
    if vk_format == VK_FORMAT_ASTC_4x4_UNORM:
        extension = gl.get_extension("WEBGL_compressed_texture_astc")
        if extension is None:
            raise RuntimeError("ASTC payload requires WEBGL_compressed_texture_astc")
        return _extension_constant(
            extension,
            "COMPRESSED_RGBA_ASTC_4x4_KHR",
        )
    if vk_format == VK_FORMAT_ETC2_R8G8B8_UNORM:
        extension = gl.get_extension("WEBGL_compressed_texture_etc")
        if extension is None:
            raise RuntimeError("ETC2 payload requires WEBGL_compressed_texture_etc")
        return _extension_constant(
            extension,
            "COMPRESSED_RGB8_ETC2",
        )
    if vk_format == VK_FORMAT_ETC2_R8G8B8A8_UNORM:
        extension = gl.get_extension("WEBGL_compressed_texture_etc")
        if extension is None:
            raise RuntimeError("ETC2 payload requires WEBGL_compressed_texture_etc")
        return _extension_constant(
            extension,
            "COMPRESSED_RGBA8_ETC2_EAC",
        )
    if vk_format == VK_FORMAT_R8G8B8A8_UNORM:
        return None
    raise RuntimeError(f"Unsupported KTX2 vkFormat {vk_format}")


def _face_bytes(vk_format: int, width: int, height: int) -> int:
    if vk_format == VK_FORMAT_R8G8B8A8_UNORM:
        return width * height * 4
    block_bytes = (
        8
        if vk_format
        in {
            VK_FORMAT_BC1_RGBA_UNORM,
            VK_FORMAT_ETC2_R8G8B8_UNORM,
        }
        else 16
    )
    return math.ceil(width / 4) * math.ceil(height / 4) * block_bytes


def upload_ktx2(
    gl: TextureUploadGl,
    data: bytes,
    choice: TextureChoice,
) -> UploadedKtx2:
    """校验全部选中 mip/face 大小后一次性分配并逐块上传。"""
    image = parse_ktx2(data)
    levels = (
        image.levels[1:]
        if choice.drop_top_mip and len(image.levels) > 1
        else image.levels
    )
    if not levels:
        raise ValueError("KTX2 没有可上传的 mip level")
    format_value = _compressed_format(gl, image.vk_format)
    per_level: list[tuple[int, int]] = []
    for level in levels:
        size = _face_bytes(
            image.vk_format,
            level.width,
            level.height,
        )
        if level.length != size * image.faces:
            raise ValueError("KTX2 level size does not match its faces")
        per_level.append((size, level.length))
    texture = gl.create_texture()
    if texture is None:
        raise RuntimeError("createTexture failed")
    try:
        target = TEXTURE_CUBE_MAP if image.faces == 6 else TEXTURE_2D
        gl.bind_texture(target, texture)
        top = levels[0]
        gl.tex_storage_2d(
            target,
            len(levels),
            RGBA8 if format_value is None else format_value,
            top.width,
            top.height,
        )
        gpu_bytes = 0
        for level_index, (level, (size, level_length)) in enumerate(
            zip(levels, per_level)
        ):
            for face in range(image.faces):
                face_target = (
                    TEXTURE_CUBE_MAP_POSITIVE_X + face if image.faces == 6 else target
                )
                offset = level.offset + face * size
                payload = image.data[offset : offset + size]
                if format_value is None:
                    gl.tex_sub_image_2d(
                        face_target,
                        level_index,
                        0,
                        0,
                        level.width,
                        level.height,
                        RGBA,
                        UNSIGNED_BYTE,
                        payload,
                    )
                else:
                    gl.compressed_tex_sub_image_2d(
                        face_target,
                        level_index,
                        0,
                        0,
                        level.width,
                        level.height,
                        format_value,
                        payload,
                    )
            gpu_bytes += level_length
        gl.tex_parameter_i(target, TEXTURE_BASE_LEVEL, 0)
        gl.tex_parameter_i(target, TEXTURE_MAX_LEVEL, len(levels) - 1)
        return UploadedKtx2(
            texture=texture,
            target=target,
            width=top.width,
            height=top.height,
            levels=len(levels),
            gpu_bytes=gpu_bytes,
        )
    except BaseException:
        gl.delete_texture(texture)
        raise


__all__ = [
    "RGBA",
    "RGBA8",
    "TEXTURE_2D",
    "TEXTURE_BASE_LEVEL",
    "TEXTURE_CUBE_MAP",
    "TEXTURE_CUBE_MAP_POSITIVE_X",
    "TEXTURE_MAX_LEVEL",
    "UNSIGNED_BYTE",
    "VK_FORMAT_BC1_RGBA_UNORM",
    "VK_FORMAT_BC2_UNORM",
    "VK_FORMAT_BC3_UNORM",
    "VK_FORMAT_ETC2_R8G8B8A8_UNORM",
    "VK_FORMAT_ETC2_R8G8B8_UNORM",
    "VK_FORMAT_R8G8B8A8_UNORM",
    "TextureUploadGl",
    "UploadedKtx2",
    "VK_FORMAT_ASTC_4x4_UNORM",
    "upload_ktx2",
]
