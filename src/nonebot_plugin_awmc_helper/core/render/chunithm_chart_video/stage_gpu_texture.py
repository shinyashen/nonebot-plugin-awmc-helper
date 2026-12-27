"""Stage KTX2 纹理上传与现代化 GL 句柄包装。

落雪页面把 texture pack 中 ``tex/`` 前缀的 KTX2 原样上传，并保留 cubemap
句柄集合供 Stage renderer 校验。本模块只承担该资源生命周期与桌面 OpenGL
上传适配，Stage shader/sampler 语义仍由主 GPU 状态层执行。
"""

from __future__ import annotations

import math
import ctypes
import ctypes.util
from typing import Any, Protocol
from dataclasses import dataclass

from .pack import Pack, parse_ktx2
from .gpu_texture_upload import (
    RGBA,
    RGBA8,
    TEXTURE_2D,
    UNSIGNED_BYTE,
    TEXTURE_CUBE_MAP,
    TEXTURE_MAX_LEVEL,
    TEXTURE_BASE_LEVEL,
    VK_FORMAT_BC2_UNORM,
    VK_FORMAT_BC3_UNORM,
    VK_FORMAT_BC1_RGBA_UNORM,
    VK_FORMAT_R8G8B8A8_UNORM,
    TEXTURE_CUBE_MAP_POSITIVE_X,
    VK_FORMAT_ETC2_R8G8B8_UNORM,
    VK_FORMAT_ETC2_R8G8B8A8_UNORM,
    VK_FORMAT_ASTC_4x4_UNORM,
)

_UNPACK_ALIGNMENT = 0x0CF5
_COMPRESSED_FORMATS = {
    VK_FORMAT_BC1_RGBA_UNORM: 0x83F1,
    VK_FORMAT_BC2_UNORM: 0x83F2,
    VK_FORMAT_BC3_UNORM: 0x83F3,
    VK_FORMAT_ETC2_R8G8B8_UNORM: 0x9274,
    VK_FORMAT_ETC2_R8G8B8A8_UNORM: 0x9278,
    VK_FORMAT_ASTC_4x4_UNORM: 0x93B0,
}


class StageTextureGl(Protocol):
    """上传所需的最小原生 GL 面；测试可注入记录式实现。"""

    def create_texture(self) -> int: ...

    def delete_texture(self, handle: int) -> None: ...

    def active_texture(self, unit: int) -> None: ...

    def bind_texture(self, target: int, handle: int | None) -> None: ...

    def tex_image_2d(
        self,
        target: int,
        level: int,
        internal_format: int,
        width: int,
        height: int,
        pixel_format: int,
        pixel_type: int,
        data: bytes,
    ) -> None: ...

    def compressed_tex_image_2d(
        self,
        target: int,
        level: int,
        internal_format: int,
        width: int,
        height: int,
        data: bytes,
    ) -> None: ...

    def tex_parameter_i(self, target: int, parameter: int, value: int) -> None: ...

    def get_integer(self, parameter: int) -> int: ...

    def pixel_store_i(self, parameter: int, value: int) -> None: ...


def _face_bytes(vk_format: int, width: int, height: int) -> int:
    if vk_format == VK_FORMAT_R8G8B8A8_UNORM:
        return width * height * 4
    block_bytes = (
        8
        if vk_format in {VK_FORMAT_BC1_RGBA_UNORM, VK_FORMAT_ETC2_R8G8B8_UNORM}
        else 16
    )
    return math.ceil(width / 4) * math.ceil(height / 4) * block_bytes


@dataclass(slots=True)
class StageUploadedTexture:
    """可传给 ``StageGpuRenderer`` 的 Stage 纹理；``use`` 与 ModernGL 同名。"""

    gl: StageTextureGl
    handle: int
    target: int
    width: int
    height: int
    faces: int
    levels: int
    gpu_bytes: int
    _disposed: bool = False

    @property
    def cube(self) -> bool:
        return self.faces == 6

    def use(self, unit: int | None = None) -> None:
        if self._disposed:
            raise RuntimeError("Stage texture 已释放")
        if unit is not None:
            self.gl.active_texture(0x84C0 + int(unit))
        self.gl.bind_texture(self.target, self.handle)

    def release(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self.gl.delete_texture(self.handle)

    def dispose(self) -> None:
        self.release()


def upload_stage_ktx2(
    gl: StageTextureGl,
    data: bytes,
) -> StageUploadedTexture:
    """把单个 KTX2 的完整 mip/face 链原样上传到当前 GL context。"""
    image = parse_ktx2(data)
    target = TEXTURE_CUBE_MAP if image.faces == 6 else TEXTURE_2D
    if image.vk_format == VK_FORMAT_R8G8B8A8_UNORM:
        compressed_format = None
    else:
        compressed_format = _COMPRESSED_FORMATS.get(image.vk_format)
        if compressed_format is None:
            raise RuntimeError(f"Unsupported KTX2 vkFormat {image.vk_format}")
    sizes: list[int] = []
    for level in image.levels:
        size = _face_bytes(image.vk_format, level.width, level.height)
        if level.length != size * image.faces:
            raise ValueError("Stage KTX2 level size does not match its faces")
        sizes.append(size)
    handle = gl.create_texture()
    if handle == 0:
        raise RuntimeError("Stage texture: createTexture failed")
    alignment = gl.get_integer(_UNPACK_ALIGNMENT)
    gpu_bytes = 0
    try:
        gl.pixel_store_i(_UNPACK_ALIGNMENT, 1)
        gl.bind_texture(target, handle)
        for level_index, (level, size) in enumerate(zip(image.levels, sizes)):
            for face in range(image.faces):
                upload_target = (
                    TEXTURE_CUBE_MAP_POSITIVE_X + face if image.faces == 6 else target
                )
                offset = level.offset + face * size
                payload = image.data[offset : offset + size]
                if compressed_format is None:
                    gl.tex_image_2d(
                        upload_target,
                        level_index,
                        RGBA8,
                        level.width,
                        level.height,
                        RGBA,
                        UNSIGNED_BYTE,
                        payload,
                    )
                else:
                    gl.compressed_tex_image_2d(
                        upload_target,
                        level_index,
                        compressed_format,
                        level.width,
                        level.height,
                        payload,
                    )
            gpu_bytes += level.length
        gl.tex_parameter_i(target, TEXTURE_BASE_LEVEL, 0)
        gl.tex_parameter_i(target, TEXTURE_MAX_LEVEL, len(image.levels) - 1)
        gl.bind_texture(target, None)
        return StageUploadedTexture(
            gl=gl,
            handle=handle,
            target=target,
            width=image.width,
            height=image.height,
            faces=image.faces,
            levels=len(image.levels),
            gpu_bytes=gpu_bytes,
        )
    except BaseException:
        gl.bind_texture(target, None)
        gl.delete_texture(handle)
        raise
    finally:
        gl.pixel_store_i(_UNPACK_ALIGNMENT, alignment)


@dataclass(slots=True)
class StageTextureSet:
    """逻辑纹理名到 GL 句柄的映射以及 cubemap 集合。"""

    textures: dict[str, StageUploadedTexture]
    cube_textures: tuple[StageUploadedTexture, ...]
    _disposed: bool = False

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        for texture in reversed(self.textures.values()):
            texture.release()
        self.textures.clear()


def upload_stage_texture_pack(
    gl: StageTextureGl,
    textures: Pack,
) -> StageTextureSet:
    """按上游命名规则上传 texture pack 的全部 ``tex/`` 资源。"""
    uploaded: dict[str, StageUploadedTexture] = {}
    cubes: list[StageUploadedTexture] = []
    try:
        for name in textures.entries:
            if not name.startswith("tex/") or len(name) <= 4:
                raise ValueError(f"Stage texture entry {name!r} 缺少 tex/ 前缀")
            key = name[4:]
            if key in uploaded:
                raise ValueError(f"Stage texture {key!r} 重复")
            texture = upload_stage_ktx2(gl, textures.read(name))
            uploaded[key] = texture
            if texture.cube:
                cubes.append(texture)
    except BaseException:
        for texture in reversed(uploaded.values()):
            texture.release()
        raise
    return StageTextureSet(uploaded, tuple(cubes))


@dataclass(frozen=True, slots=True)
class NativeStageTextureGl:
    """ctypes 桌面 OpenGL 适配器，只实现 KTX2 上传所需调用。"""

    _ops: "_NativeStageGlOps"

    def create_texture(self) -> int:
        return self._ops.create_texture()

    def delete_texture(self, handle: int) -> None:
        self._ops.delete_texture(handle)

    def active_texture(self, unit: int) -> None:
        self._ops.active_texture(unit)

    def bind_texture(self, target: int, handle: int | None) -> None:
        self._ops.bind_texture(target, 0 if handle is None else handle)

    def tex_image_2d(
        self,
        target: int,
        level: int,
        internal_format: int,
        width: int,
        height: int,
        pixel_format: int,
        pixel_type: int,
        data: bytes,
    ) -> None:
        self._ops.tex_image_2d(
            target,
            level,
            internal_format,
            width,
            height,
            pixel_format,
            pixel_type,
            data,
        )

    def compressed_tex_image_2d(
        self,
        target: int,
        level: int,
        internal_format: int,
        width: int,
        height: int,
        data: bytes,
    ) -> None:
        self._ops.compressed_tex_image_2d(
            target,
            level,
            internal_format,
            width,
            height,
            data,
        )

    def tex_parameter_i(self, target: int, parameter: int, value: int) -> None:
        self._ops.tex_parameter_i(target, parameter, value)

    def get_integer(self, parameter: int) -> int:
        return self._ops.get_integer(parameter)

    def pixel_store_i(self, parameter: int, value: int) -> None:
        self._ops.pixel_store_i(parameter, value)


class _NativeStageGlOps:
    def __init__(self, library: Any) -> None:
        self.gen_textures = library.glGenTextures
        self.gen_textures.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)]
        self.gen_textures.restype = None
        self.delete_textures = library.glDeleteTextures
        self.delete_textures.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)]
        self.delete_textures.restype = None
        self.active_texture = library.glActiveTexture
        self.active_texture.argtypes = [ctypes.c_uint]
        self.active_texture.restype = None
        self.bind_texture = library.glBindTexture
        self.bind_texture.argtypes = [ctypes.c_uint, ctypes.c_uint]
        self.bind_texture.restype = None
        self.tex_image_2d = library.glTexImage2D
        self.tex_image_2d.argtypes = [
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_void_p,
        ]
        self.tex_image_2d.restype = None
        self.compressed_tex_image_2d = library.glCompressedTexImage2D
        self.compressed_tex_image_2d.argtypes = [
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
        ]
        self.compressed_tex_image_2d.restype = None
        self.tex_parameter_i = library.glTexParameteri
        self.tex_parameter_i.argtypes = [
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_int,
        ]
        self.tex_parameter_i.restype = None
        self.get_integer = library.glGetIntegerv
        self.get_integer.argtypes = [ctypes.c_uint, ctypes.POINTER(ctypes.c_int)]
        self.get_integer.restype = None
        self.pixel_store_i = library.glPixelStorei
        self.pixel_store_i.argtypes = [ctypes.c_uint, ctypes.c_int]
        self.pixel_store_i.restype = None

    def create_texture(self) -> int:
        handle = ctypes.c_uint(0)
        self.gen_textures(1, ctypes.byref(handle))
        return int(handle.value)

    def delete_texture(self, handle: int) -> None:
        values = ctypes.c_uint(int(handle))
        self.delete_textures(1, ctypes.byref(values))

    def active_texture_enum(self, unit: int) -> None:
        self.active_texture(int(unit))

    def bind_texture_handle(self, target: int, handle: int) -> None:
        self.bind_texture(int(target), int(handle))

    def upload_uncompressed(
        self,
        target: int,
        level: int,
        internal_format: int,
        width: int,
        height: int,
        pixel_format: int,
        pixel_type: int,
        data: bytes,
    ) -> None:
        buffer = ctypes.create_string_buffer(data)
        self.tex_image_2d(
            target,
            level,
            internal_format,
            width,
            height,
            0,
            pixel_format,
            pixel_type,
            ctypes.cast(buffer, ctypes.c_void_p),
        )

    def upload_compressed(
        self,
        target: int,
        level: int,
        internal_format: int,
        width: int,
        height: int,
        data: bytes,
    ) -> None:
        buffer = ctypes.create_string_buffer(data)
        self.compressed_tex_image_2d(
            target,
            level,
            internal_format,
            width,
            height,
            0,
            len(data),
            ctypes.cast(buffer, ctypes.c_void_p),
        )

    def parameter(self, target: int, parameter: int, value: int) -> None:
        self.tex_parameter_i(target, parameter, value)

    def integer(self, parameter: int) -> int:
        value = ctypes.c_int(0)
        self.get_integer(parameter, ctypes.byref(value))
        return int(value.value)

    def pixel_store(self, parameter: int, value: int) -> None:
        self.pixel_store_i(parameter, value)


def _adapt_ops(ops: _NativeStageGlOps) -> NativeStageTextureGl:
    # 数据类字段名与底层 ctypes 函数名冲突，故用轻量转发对象隔开。
    class adapter:
        def create_texture(self) -> int:
            return ops.create_texture()

        def delete_texture(self, handle: int) -> None:
            ops.delete_texture(handle)

        def active_texture(self, unit: int) -> None:
            ops.active_texture_enum(unit)

        def bind_texture(self, target: int, handle: int) -> None:
            ops.bind_texture_handle(target, handle)

        def tex_image_2d(
            self,
            target: int,
            level: int,
            internal_format: int,
            width: int,
            height: int,
            pixel_format: int,
            pixel_type: int,
            data: bytes,
        ) -> None:
            ops.upload_uncompressed(
                target,
                level,
                internal_format,
                width,
                height,
                pixel_format,
                pixel_type,
                data,
            )

        def compressed_tex_image_2d(
            self,
            target: int,
            level: int,
            internal_format: int,
            width: int,
            height: int,
            data: bytes,
        ) -> None:
            ops.upload_compressed(
                target,
                level,
                internal_format,
                width,
                height,
                data,
            )

        def tex_parameter_i(self, target: int, parameter: int, value: int) -> None:
            ops.parameter(target, parameter, value)

        def get_integer(self, parameter: int) -> int:
            return ops.integer(parameter)

        def pixel_store_i(self, parameter: int, value: int) -> None:
            ops.pixel_store(parameter, value)

    return NativeStageTextureGl(adapter())  # type: ignore[arg-type]


def create_native_stage_texture_gl() -> StageTextureGl:
    """加载当前平台 OpenGL 动态库并返回 Stage 纹理上传适配器。"""
    attempted: list[str] = []
    candidates = (
        ("opengl32",) if ctypes.util.find_library("opengl32") else ("OpenGL", "GL")
    )
    for candidate in candidates:
        names = [candidate]
        resolved = ctypes.util.find_library(candidate)
        if resolved is not None and resolved not in names:
            names.insert(0, resolved)
        for name in names:
            try:
                library = ctypes.CDLL(name)
                return _adapt_ops(_NativeStageGlOps(library))
            except (OSError, AttributeError):
                attempted.append(name)
    raise RuntimeError(
        "当前 OpenGL 动态库缺少 Stage 纹理上传入口"
        + (f"（已尝试 {', '.join(attempted)}）" if attempted else "")
    )


__all__ = [
    "NativeStageTextureGl",
    "StageTextureGl",
    "StageTextureSet",
    "StageUploadedTexture",
    "create_native_stage_texture_gl",
    "upload_stage_ktx2",
    "upload_stage_texture_pack",
]
