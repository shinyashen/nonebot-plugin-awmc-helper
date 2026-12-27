"""Stage reflection render target 的尺寸、复用与失败清理合同。

对应落雪 ``stage/render/stageReflection.ts::createStageReflectionTarget``。
本模块保持 WebGL 结构协议，不创建 shader；semantic compiler 负责实际提交与
采样。尺寸缓存继续复用 :class:`~.stage_presentation.StageReflectionSizing`。
"""

from __future__ import annotations

from typing import Any

from .stage_presentation import StageReflectionSize, StageReflectionSizing


def _field(target: Any, name: str) -> Any:
    return getattr(target, name)


def _call(target: Any, name: str, *args: Any) -> Any:
    method = getattr(target, name, None)
    if not callable(method):
        snake = "".join(
            f"_{character.lower()}" if character.isupper() else character
            for character in name
        )
        method = getattr(target, snake)
    return method(*args)


class StageReflectionTarget:
    """一个在连续帧间复用、按尺寸/HDR 状态重建的反射颜色+深度目标。"""

    def __init__(self, gl: Any) -> None:
        self.gl = gl
        self.texture: Any = None
        self.framebuffer: Any = None
        self.depth: Any = None
        self.width = 0
        self.height = 0
        self.hdr = False

    def _release(self) -> None:
        gl = self.gl
        _call(gl, "deleteTexture", self.texture)
        _call(gl, "deleteFramebuffer", self.framebuffer)
        _call(gl, "deleteRenderbuffer", self.depth)
        self.texture = None
        self.framebuffer = None
        self.depth = None
        self.width = 0
        self.height = 0
        self.hdr = False

    def begin(
        self,
        width: int,
        height: int,
        request_hdr: bool = False,
    ) -> Any:
        gl = self.gl
        texture_2d = _field(gl, "TEXTURE_2D")
        _call(gl, "activeTexture", _field(gl, "TEXTURE0") + 7)
        _call(gl, "bindTexture", texture_2d, None)
        if (
            self.texture is None
            or self.width != width
            or self.height != height
            or self.hdr != request_hdr
        ):
            if request_hdr and not _call(
                gl,
                "getExtension",
                "EXT_color_buffer_float",
            ):
                raise RuntimeError(
                    "Stage reflection: half-float render targets are unavailable"
                )
            self._release()
            try:
                self.texture = _call(gl, "createTexture")
                self.framebuffer = _call(gl, "createFramebuffer")
                self.depth = _call(gl, "createRenderbuffer")
                if (
                    self.texture is None
                    or self.framebuffer is None
                    or self.depth is None
                ):
                    raise RuntimeError("Stage reflection: target allocation failed")
                _call(gl, "bindTexture", texture_2d, self.texture)
                _call(
                    gl,
                    "texStorage2D",
                    texture_2d,
                    1,
                    _field(gl, "RGBA16F" if request_hdr else "RGBA8"),
                    width,
                    height,
                )
                _call(
                    gl,
                    "texParameteri",
                    texture_2d,
                    _field(gl, "TEXTURE_MIN_FILTER"),
                    _field(gl, "LINEAR"),
                )
                _call(
                    gl,
                    "texParameteri",
                    texture_2d,
                    _field(gl, "TEXTURE_MAG_FILTER"),
                    _field(gl, "LINEAR"),
                )
                _call(
                    gl,
                    "texParameteri",
                    texture_2d,
                    _field(gl, "TEXTURE_WRAP_S"),
                    _field(gl, "MIRRORED_REPEAT"),
                )
                _call(
                    gl,
                    "texParameteri",
                    texture_2d,
                    _field(gl, "TEXTURE_WRAP_T"),
                    _field(gl, "MIRRORED_REPEAT"),
                )
                _call(
                    gl,
                    "bindFramebuffer",
                    _field(gl, "FRAMEBUFFER"),
                    self.framebuffer,
                )
                _call(
                    gl,
                    "framebufferTexture2D",
                    _field(gl, "FRAMEBUFFER"),
                    _field(gl, "COLOR_ATTACHMENT0"),
                    texture_2d,
                    self.texture,
                    0,
                )
                renderbuffer = _field(gl, "RENDERBUFFER")
                _call(gl, "bindRenderbuffer", renderbuffer, self.depth)
                _call(
                    gl,
                    "renderbufferStorage",
                    renderbuffer,
                    _field(gl, "DEPTH24_STENCIL8"),
                    width,
                    height,
                )
                _call(
                    gl,
                    "framebufferRenderbuffer",
                    _field(gl, "FRAMEBUFFER"),
                    _field(gl, "DEPTH_STENCIL_ATTACHMENT"),
                    renderbuffer,
                    self.depth,
                )
                _call(gl, "bindTexture", texture_2d, None)
                if _call(
                    gl,
                    "checkFramebufferStatus",
                    _field(gl, "FRAMEBUFFER"),
                ) != _field(gl, "FRAMEBUFFER_COMPLETE"):
                    raise RuntimeError("Stage reflection: target is incomplete")
                self.width = int(width)
                self.height = int(height)
                self.hdr = bool(request_hdr)
            except BaseException:
                self._release()
                raise
        _call(
            gl,
            "bindFramebuffer",
            _field(gl, "FRAMEBUFFER"),
            self.framebuffer,
        )
        _call(gl, "viewport", 0, 0, int(width), int(height))
        _call(gl, "colorMask", True, True, True, True)
        _call(gl, "depthMask", True)
        _call(gl, "clearColor", 0.0, 0.0, 0.0, 1.0)
        _call(gl, "clearDepth", 1.0)
        _call(
            gl,
            "clear",
            _field(gl, "COLOR_BUFFER_BIT") | _field(gl, "DEPTH_BUFFER_BIT"),
        )
        return self.texture

    def dispose(self) -> None:
        self._release()


def create_stage_reflection_target(gl: Any) -> StageReflectionTarget:
    return StageReflectionTarget(gl)


__all__ = [
    "StageReflectionSize",
    "StageReflectionSizing",
    "StageReflectionTarget",
    "create_stage_reflection_target",
]
