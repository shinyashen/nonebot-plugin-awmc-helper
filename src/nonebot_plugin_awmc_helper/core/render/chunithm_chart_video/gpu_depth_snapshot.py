"""场景 depth snapshot 的 blit 与不透明绑定语义。

移植落雪 ``gpu/depthSnapshot.ts``。结构化目标路径逐调用复刻 WebGL2 行为；
直接传入 ModernGL Context 时使用等价 Framebuffer/texture 路径。
"""

from __future__ import annotations

import ctypes
import ctypes.util
from typing import Any, Protocol

from .gpu_snapshot import SnapshotBinding, is_moderngl_context


class DepthSnapshotTarget(Protocol):
    READ_FRAMEBUFFER_BINDING: int
    DRAW_FRAMEBUFFER_BINDING: int
    SCISSOR_TEST: int
    FRAMEBUFFER: int
    DEPTH_BITS: int
    STENCIL_BITS: int
    TEXTURE_2D: int
    DEPTH24_STENCIL8: int
    DEPTH_STENCIL: int
    UNSIGNED_INT_24_8: int
    TEXTURE_BASE_LEVEL: int
    TEXTURE_MAX_LEVEL: int
    DRAW_FRAMEBUFFER: int
    DEPTH_STENCIL_ATTACHMENT: int
    NONE: int
    FRAMEBUFFER_COMPLETE: int
    DEPTH_BUFFER_BIT: int
    NEAREST: int
    REPEAT: int
    TEXTURE_BINDING_2D: int
    TEXTURE_WRAP_S: int
    TEXTURE_WRAP_T: int
    TEXTURE_MIN_FILTER: int
    TEXTURE_MAG_FILTER: int
    READ_FRAMEBUFFER: int

    def create_texture(self) -> Any | None: ...

    def create_sampler(self) -> Any | None: ...

    def create_framebuffer(self) -> Any | None: ...

    def sampler_parameteri(self, sampler: Any, name: int, value: int) -> None: ...

    def get_parameter(self, name: int) -> Any: ...

    def is_enabled(self, capability: int) -> bool: ...

    def bind_framebuffer(self, target: int, framebuffer: Any | None) -> None: ...

    def bind_texture(self, target: int, texture: Any | None) -> None: ...

    def tex_image_2d(
        self,
        target: int,
        level: int,
        internal_format: int,
        width: int,
        height: int,
        border: int,
        format: int,
        type: int,
        pixels: Any,
    ) -> None: ...

    def tex_parameteri(self, target: int, name: int, value: int) -> None: ...

    def framebuffer_texture_2d(
        self,
        target: int,
        attachment: int,
        texture_target: int,
        texture: Any,
        level: int,
    ) -> None: ...

    def draw_buffers(self, buffers: list[int]) -> None: ...

    def check_framebuffer_status(self, target: int) -> int: ...

    def disable(self, capability: int) -> None: ...

    def enable(self, capability: int) -> None: ...

    def blit_framebuffer(
        self,
        source_x: int,
        source_y: int,
        source_width: int,
        source_height: int,
        destination_x: int,
        destination_y: int,
        destination_width: int,
        destination_height: int,
        mask: int,
        filter_mode: int,
    ) -> None: ...

    def delete_texture(self, texture: Any) -> None: ...

    def delete_sampler(self, sampler: Any) -> None: ...

    def delete_framebuffer(self, framebuffer: Any) -> None: ...


class DepthSnapshot(Protocol):
    @property
    def binding(self) -> SnapshotBinding: ...

    def capture(
        self,
        source: Any | None = None,
        width: int | None = None,
        height: int | None = None,
        x: int = 0,
        y: int = 0,
    ) -> None: ...

    def dispose(self) -> None: ...


class StructuralDepthSnapshot:
    """WebGL-compatible target 的逐调用实现。"""

    def __init__(self, target: DepthSnapshotTarget) -> None:
        texture = target.create_texture()
        sampler = target.create_sampler()
        framebuffer = target.create_framebuffer()
        if texture is None or sampler is None or framebuffer is None:
            if texture is not None:
                target.delete_texture(texture)
            if sampler is not None:
                target.delete_sampler(sampler)
            if framebuffer is not None:
                target.delete_framebuffer(framebuffer)
            raise RuntimeError("深度快照资源无法创建")
        self._target = target
        self._texture = texture
        self._sampler = sampler
        self._framebuffer = framebuffer
        self._binding = SnapshotBinding(texture, sampler)
        self._width = 0
        self._height = 0
        self._disposed = False
        target.sampler_parameteri(sampler, target.TEXTURE_WRAP_S, target.REPEAT)
        target.sampler_parameteri(sampler, target.TEXTURE_WRAP_T, target.REPEAT)
        target.sampler_parameteri(sampler, target.TEXTURE_MIN_FILTER, target.NEAREST)
        target.sampler_parameteri(sampler, target.TEXTURE_MAG_FILTER, target.NEAREST)

    @property
    def binding(self) -> SnapshotBinding:
        return self._binding

    def capture(
        self,
        source: Any | None = None,
        width: int | None = None,
        height: int | None = None,
        x: int = 0,
        y: int = 0,
    ) -> None:
        target = self._target
        if self._disposed:
            raise RuntimeError("深度快照已释放")
        canvas = getattr(target, "canvas", None)
        source_width = width if width is not None else getattr(canvas, "width", 0)
        source_height = height if height is not None else getattr(canvas, "height", 0)
        if source_width <= 0 or source_height <= 0:
            raise ValueError("深度快照需要非空画布")
        read_binding = target.get_parameter(target.READ_FRAMEBUFFER_BINDING)
        draw_binding = target.get_parameter(target.DRAW_FRAMEBUFFER_BINDING)
        scissor = target.is_enabled(target.SCISSOR_TEST)
        resized = self._width != source_width or self._height != source_height
        previous_texture = (
            target.get_parameter(target.TEXTURE_BINDING_2D) if resized else None
        )
        try:
            target.bind_framebuffer(target.FRAMEBUFFER, source)
            if resized:
                if (
                    target.get_parameter(target.DEPTH_BITS) != 24
                    or target.get_parameter(target.STENCIL_BITS) != 8
                ):
                    raise RuntimeError("深度快照需要 D24S8 源缓冲")
                target.bind_texture(target.TEXTURE_2D, self._texture)
                target.tex_image_2d(
                    target.TEXTURE_2D,
                    0,
                    target.DEPTH24_STENCIL8,
                    source_width,
                    source_height,
                    0,
                    target.DEPTH_STENCIL,
                    target.UNSIGNED_INT_24_8,
                    None,
                )
                target.tex_parameteri(target.TEXTURE_2D, target.TEXTURE_BASE_LEVEL, 0)
                target.tex_parameteri(target.TEXTURE_2D, target.TEXTURE_MAX_LEVEL, 0)
            target.bind_framebuffer(target.DRAW_FRAMEBUFFER, self._framebuffer)
            if resized:
                target.framebuffer_texture_2d(
                    target.DRAW_FRAMEBUFFER,
                    target.DEPTH_STENCIL_ATTACHMENT,
                    target.TEXTURE_2D,
                    self._texture,
                    0,
                )
                target.draw_buffers([target.NONE])
                if (
                    target.check_framebuffer_status(target.DRAW_FRAMEBUFFER)
                    != target.FRAMEBUFFER_COMPLETE
                ):
                    raise RuntimeError("深度快照帧缓冲不完整")
                self._width = source_width
                self._height = source_height
            target.disable(target.SCISSOR_TEST)
            target.blit_framebuffer(
                x,
                y,
                x + self._width,
                y + self._height,
                0,
                0,
                self._width,
                self._height,
                target.DEPTH_BUFFER_BIT,
                target.NEAREST,
            )
        finally:
            target.bind_framebuffer(target.READ_FRAMEBUFFER, read_binding)
            target.bind_framebuffer(target.DRAW_FRAMEBUFFER, draw_binding)
            if resized:
                target.bind_texture(target.TEXTURE_2D, previous_texture)
            if scissor:
                target.enable(target.SCISSOR_TEST)

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        target = self._target
        target.delete_framebuffer(self._framebuffer)
        target.delete_texture(self._texture)
        target.delete_sampler(self._sampler)


def _gl_scissor_functions() -> tuple[Any, Any, Any] | None:
    try:
        library_name = ctypes.util.find_library("GL")
        if library_name is None and hasattr(ctypes, "WinDLL"):
            library = ctypes.WinDLL("opengl32")
        elif library_name:
            library = ctypes.CDLL(library_name)
        else:
            library = ctypes.CDLL("/System/Library/Frameworks/OpenGL.framework/OpenGL")
        enabled = library.glIsEnabled
        enable = library.glEnable
        disable = library.glDisable
    except (OSError, AttributeError):
        return None
    enabled.argtypes = [ctypes.c_uint32]
    enabled.restype = ctypes.c_uint8
    enable.argtypes = [ctypes.c_uint32]
    disable.argtypes = [ctypes.c_uint32]
    return enabled, enable, disable


_GL_SCISSOR = _gl_scissor_functions()


class ModernglDepthSnapshot:
    """ModernGL 等价实现；首次 capture 时按实际尺寸创建 FBO。"""

    def __init__(self, context: Any) -> None:
        self._ctx = context
        self._texture = context.depth_texture((1, 1))
        self._texture.compare_func = "?"
        self._dummy_colors = [context.renderbuffer((1, 1), 4)]
        self._framebuffer = context.framebuffer(
            color_attachments=self._dummy_colors,
            depth_attachment=self._texture,
        )
        self._sampler = context.sampler(
            repeat_x=True,
            repeat_y=True,
            filter=(context.NEAREST, context.NEAREST),
            min_lod=0.0,
            max_lod=0.0,
        )
        self._width = 0
        self._height = 0
        self._disposed = False

    @property
    def binding(self) -> SnapshotBinding:
        return SnapshotBinding(self._texture, self._sampler)

    def _resize(self, width: int, height: int, color_count: int) -> None:
        old_texture = self._texture
        old_framebuffer = self._framebuffer
        old_colors = self._dummy_colors
        texture = self._ctx.depth_texture((width, height))
        texture.compare_func = "?"
        dummy_colors = [
            self._ctx.renderbuffer((width, height), 4) for _ in range(color_count)
        ]
        framebuffer = self._ctx.framebuffer(
            color_attachments=dummy_colors,
            depth_attachment=texture,
        )
        self._texture = texture
        self._framebuffer = framebuffer
        self._dummy_colors = dummy_colors
        old_framebuffer.release()
        old_texture.release()
        for color in old_colors:
            color.release()
        self._width = width
        self._height = height

    def capture(
        self,
        source: Any | None = None,
        width: int | None = None,
        height: int | None = None,
        x: int = 0,
        y: int = 0,
    ) -> None:
        if self._disposed:
            raise RuntimeError("深度快照已释放")
        ctx = self._ctx
        source = source if source is not None else ctx.fbo
        if source is None:
            raise RuntimeError("深度快照缺少 source framebuffer")
        source_width = width if width is not None else source.size[0]
        source_height = height if height is not None else source.size[1]
        if source_width <= 0 or source_height <= 0:
            raise ValueError("深度快照需要非空画布")
        previous_framebuffer = ctx.fbo
        previous_viewport = source.viewport
        color_count = len(getattr(source, "color_attachments", ()))
        scissor_was_enabled = False
        if _GL_SCISSOR is not None:
            scissor_was_enabled = bool(_GL_SCISSOR[0](0x0C11))
            _GL_SCISSOR[2](0x0C11)
        try:
            if self._width != source_width or self._height != source_height:
                self._resize(source_width, source_height, color_count)
            elif len(self._dummy_colors) != color_count:
                self._resize(source_width, source_height, color_count)
            source.viewport = (x, y, source_width, source_height)
            self._framebuffer.viewport = (0, 0, source_width, source_height)
            ctx.copy_framebuffer(self._framebuffer, source)
        finally:
            source.viewport = previous_viewport
            ctx.fbo = previous_framebuffer
            if scissor_was_enabled and _GL_SCISSOR is not None:
                _GL_SCISSOR[1](0x0C11)

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self._framebuffer.release()
        self._texture.release()
        for color in self._dummy_colors:
            color.release()
        self._sampler.release()


def create_depth_snapshot(target: Any) -> DepthSnapshot:
    """传入 ModernGL Context 或 WebGL 风格结构目标，创建 depth snapshot。"""
    if is_moderngl_context(target):
        return ModernglDepthSnapshot(target)
    return StructuralDepthSnapshot(target)


__all__ = [
    "DepthSnapshot",
    "DepthSnapshotTarget",
    "ModernglDepthSnapshot",
    "StructuralDepthSnapshot",
    "create_depth_snapshot",
]
