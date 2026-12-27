"""当前 framebuffer viewport 的独立 color snapshot。

移植落雪 ``gpu/colorSnapshot.ts``。结构化路径保留 RGBA8/RGBA16F 选择、
viewport blit、scissor 与 framebuffer 恢复语义；ModernGL 直接路径用 f1/f2
texture 表达相同合同。
"""

from __future__ import annotations

from typing import Any, Protocol

from .gpu_snapshot import SnapshotBinding, is_moderngl_context
from .gpu_depth_snapshot import _GL_SCISSOR


class ColorSnapshotTarget(Protocol):
    DRAW_FRAMEBUFFER_BINDING: int
    READ_FRAMEBUFFER_BINDING: int
    TEXTURE_BINDING_2D: int
    VIEWPORT: int
    TEXTURE_MIN_FILTER: int
    TEXTURE_MAG_FILTER: int
    TEXTURE_WRAP_S: int
    TEXTURE_WRAP_T: int
    LINEAR: int
    CLAMP_TO_EDGE: int
    DRAW_FRAMEBUFFER: int
    COLOR_ATTACHMENT0: int
    FRAMEBUFFER_ATTACHMENT_COMPONENT_TYPE: int
    FLOAT: int
    RGBA16F: int
    RGBA8: int
    RGBA: int
    HALF_FLOAT: int
    UNSIGNED_BYTE: int
    SCISSOR_TEST: int
    FRAMEBUFFER_COMPLETE: int
    COLOR_BUFFER_BIT: int
    NEAREST: int
    TEXTURE_2D: int
    READ_FRAMEBUFFER: int

    def create_texture(self) -> Any: ...

    def create_sampler(self) -> Any: ...

    def create_framebuffer(self) -> Any: ...

    def sampler_parameteri(self, sampler: Any, name: int, value: int) -> None: ...

    def get_parameter(self, name: int) -> Any: ...

    def get_framebuffer_attachment_parameter(
        self,
        target: int,
        attachment: int,
        parameter: int,
    ) -> Any: ...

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

    def framebuffer_texture_2d(
        self,
        target: int,
        attachment: int,
        texture_target: int,
        texture: Any,
        level: int,
    ) -> None: ...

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


class ColorSnapshot(Protocol):
    @property
    def binding(self) -> SnapshotBinding: ...

    def capture(self) -> None: ...

    def dispose(self) -> None: ...


class StructuralColorSnapshot:
    def __init__(self, target: ColorSnapshotTarget) -> None:
        self._target = target
        self._texture = target.create_texture()
        self._sampler = target.create_sampler()
        self._framebuffer = target.create_framebuffer()
        target.sampler_parameteri(
            self._sampler, target.TEXTURE_MIN_FILTER, target.LINEAR
        )
        target.sampler_parameteri(
            self._sampler, target.TEXTURE_MAG_FILTER, target.LINEAR
        )
        target.sampler_parameteri(
            self._sampler, target.TEXTURE_WRAP_S, target.CLAMP_TO_EDGE
        )
        target.sampler_parameteri(
            self._sampler, target.TEXTURE_WRAP_T, target.CLAMP_TO_EDGE
        )
        self._binding = SnapshotBinding(self._texture, self._sampler)
        self._width = 0
        self._height = 0
        self._format = 0
        self._disposed = False

    @property
    def binding(self) -> SnapshotBinding:
        return self._binding

    def capture(self) -> None:
        if self._disposed:
            raise RuntimeError("color 快照已释放")
        target = self._target
        viewport = target.get_parameter(target.VIEWPORT)
        framebuffer = target.get_parameter(target.DRAW_FRAMEBUFFER_BINDING)
        read = target.get_parameter(target.READ_FRAMEBUFFER_BINDING)
        previous = target.get_parameter(target.TEXTURE_BINDING_2D)
        scissor = target.is_enabled(target.SCISSOR_TEST)
        next_format = target.RGBA8
        if framebuffer is not None:
            component_type = target.get_framebuffer_attachment_parameter(
                target.DRAW_FRAMEBUFFER,
                target.COLOR_ATTACHMENT0,
                target.FRAMEBUFFER_ATTACHMENT_COMPONENT_TYPE,
            )
            if component_type == target.FLOAT:
                next_format = target.RGBA16F
        try:
            target.bind_framebuffer(target.READ_FRAMEBUFFER, framebuffer)
            target.bind_texture(target.TEXTURE_2D, self._texture)
            if (
                viewport[2] != self._width
                or viewport[3] != self._height
                or self._format != next_format
            ):
                target.tex_image_2d(
                    target.TEXTURE_2D,
                    0,
                    next_format,
                    viewport[2],
                    viewport[3],
                    0,
                    target.RGBA,
                    target.HALF_FLOAT
                    if next_format == target.RGBA16F
                    else target.UNSIGNED_BYTE,
                    None,
                )
                target.bind_framebuffer(target.DRAW_FRAMEBUFFER, self._framebuffer)
                target.framebuffer_texture_2d(
                    target.DRAW_FRAMEBUFFER,
                    target.COLOR_ATTACHMENT0,
                    target.TEXTURE_2D,
                    self._texture,
                    0,
                )
                if (
                    target.check_framebuffer_status(target.DRAW_FRAMEBUFFER)
                    != target.FRAMEBUFFER_COMPLETE
                ):
                    raise RuntimeError("Scene color snapshot framebuffer is incomplete")
                self._width = viewport[2]
                self._height = viewport[3]
                self._format = next_format
            target.bind_framebuffer(target.DRAW_FRAMEBUFFER, self._framebuffer)
            target.disable(target.SCISSOR_TEST)
            target.blit_framebuffer(
                viewport[0],
                viewport[1],
                viewport[0] + self._width,
                viewport[1] + self._height,
                0,
                0,
                self._width,
                self._height,
                target.COLOR_BUFFER_BIT,
                target.NEAREST,
            )
        finally:
            target.bind_texture(target.TEXTURE_2D, previous)
            target.bind_framebuffer(target.READ_FRAMEBUFFER, read)
            target.bind_framebuffer(target.DRAW_FRAMEBUFFER, framebuffer)
            if scissor:
                target.enable(target.SCISSOR_TEST)

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        target = self._target
        target.delete_texture(self._texture)
        target.delete_sampler(self._sampler)
        target.delete_framebuffer(self._framebuffer)


class ModernglColorSnapshot:
    """ModernGL 当前 FBO viewport 的 RGBA8/RGBA16F 拷贝。"""

    def __init__(self, context: Any) -> None:
        self._ctx = context
        self._dtype = "f1"
        self._texture = context.texture((1, 1), 4, dtype="f1")
        self._framebuffer = context.framebuffer([self._texture])
        self._sampler = context.sampler(
            repeat_x=False,
            repeat_y=False,
            filter=(context.LINEAR, context.LINEAR),
        )
        self._width = 0
        self._height = 0
        self._disposed = False

    @property
    def binding(self) -> SnapshotBinding:
        return SnapshotBinding(self._texture, self._sampler)

    @staticmethod
    def _source_dtype(framebuffer: Any) -> str:
        attachments = getattr(framebuffer, "color_attachments", ())
        if not attachments:
            return "f1"
        dtype = getattr(attachments[0], "dtype", "f1")
        return "f2" if dtype in {"f2", "f4"} else "f1"

    def _resize(self, width: int, height: int, dtype: str) -> None:
        old_texture = self._texture
        old_framebuffer = self._framebuffer
        texture = self._ctx.texture((width, height), 4, dtype=dtype)
        framebuffer = self._ctx.framebuffer([texture])
        self._texture = texture
        self._framebuffer = framebuffer
        self._dtype = dtype
        self._width = width
        self._height = height
        old_framebuffer.release()
        old_texture.release()

    def capture(self) -> None:
        if self._disposed:
            raise RuntimeError("color 快照已释放")
        ctx = self._ctx
        source = ctx.fbo
        if source is None:
            raise RuntimeError("color 快照缺少当前 framebuffer")
        viewport = source.viewport
        width, height = viewport[2], viewport[3]
        dtype = self._source_dtype(source)
        previous_framebuffer = source
        scissor_was_enabled = False
        if _GL_SCISSOR is not None:
            scissor_was_enabled = bool(_GL_SCISSOR[0](0x0C11))
            _GL_SCISSOR[2](0x0C11)
        try:
            if self._width != width or self._height != height or self._dtype != dtype:
                self._resize(width, height, dtype)
            self._framebuffer.viewport = (0, 0, width, height)
            ctx.copy_framebuffer(self._framebuffer, source)
        finally:
            ctx.fbo = previous_framebuffer
            if scissor_was_enabled and _GL_SCISSOR is not None:
                _GL_SCISSOR[1](0x0C11)

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self._framebuffer.release()
        self._texture.release()
        self._sampler.release()


def create_color_snapshot(target: Any) -> ColorSnapshot:
    if is_moderngl_context(target):
        return ModernglColorSnapshot(target)
    return StructuralColorSnapshot(target)


__all__ = [
    "ColorSnapshot",
    "ColorSnapshotTarget",
    "ModernglColorSnapshot",
    "StructuralColorSnapshot",
    "create_color_snapshot",
]
