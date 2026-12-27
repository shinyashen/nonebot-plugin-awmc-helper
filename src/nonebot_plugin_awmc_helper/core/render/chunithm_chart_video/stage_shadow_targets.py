"""Stage directional shadow targets 与 moments array 生命周期。

对应落雪 ``stage/render/stageShadow.ts``。GPU shader/surface 实现继续由
``stage_post_runtime`` 提供，本模块只维护 target 复用、失败清理与 pass 布局。
"""

from __future__ import annotations

from typing import Any
from dataclasses import dataclass

import numpy as np

from .stage_render_pure import rim_mask_weights

SHADOW_GAUSS_SHADER = """
uniform vec2 direction;
uniform float weights[6];
vec4 shadowPixel(vec2 p){
  vec2 size=textureSize0.xy;
  return texture(texture0,clamp(p,vec2(1.5)/size,(size-1.5)/size));
}
void main(){
  vec2 offset=direction/textureSize0.xy;
  vec4 color=vec4(0.0);
  for(int i=5;i>=1;i--)color+=shadowPixel(uv+offset*float(i))*weights[i];
  color+=shadowPixel(uv)*weights[0];
  for(int i=1;i<=5;i++)color+=shadowPixel(uv-offset*float(i))*weights[i];
  outputColor=color;
}"""


def _call(target: Any, name: str, *args: Any) -> Any:
    method = getattr(target, name, None)
    if not callable(method):
        if method is not None:
            return method
        snake = "".join(
            f"_{character.lower()}" if character.isupper() else character
            for character in name
        )
        method = getattr(target, snake)
    return method(*args)


@dataclass(slots=True)
class _ShadowTarget:
    texture: Any
    framebuffer: Any
    mode: int
    color: Any | None = None
    scratch: Any | None = None


class StageShadowTargets:
    """每个 shadow light 的频率/级联目标与三 moment 层。"""

    def __init__(self, gl: Any) -> None:
        self.gl = gl
        self._targets: list[_ShadowTarget | None] = []
        self._blur: Any | None = None
        self._vao: Any | None = None
        self._direction: Any | None = None
        self._weights: Any | None = None
        self._moments: Any | None = None
        self._moment_mode = 0
        self._width = 0
        self._height = 0
        self._kernel = np.asarray(rim_mask_weights(), dtype=np.float32)

    def _release_target(self, target: _ShadowTarget | None) -> None:
        if target is None:
            return
        gl = self.gl
        _call(gl, "deleteFramebuffer", target.framebuffer)
        _call(gl, "deleteTexture", target.texture)
        if target.color is not None or target.scratch is not None:
            from .stage_post_runtime import dispose_post_surface

            dispose_post_surface(gl, target.color)
            dispose_post_surface(gl, target.scratch)

    def _release(self) -> None:
        for target in self._targets:
            self._release_target(target)
        self._targets.clear()
        _call(self.gl, "deleteTexture", self._moments)
        self._moments = None
        self._moment_mode = 0
        self._width = 0
        self._height = 0

    def resize(self, count: int) -> None:
        if count < 0:
            raise ValueError("Stage shadow: target count 不能为负")
        for target in self._targets[count:]:
            self._release_target(target)
        self._targets[count:] = []

    def _allocate_moment_targets(
        self,
        target: _ShadowTarget,
        width: int,
        height: int,
        mode: int,
    ) -> None:
        gl = self.gl
        if not _call(
            gl,
            "getExtension",
            "EXT_color_buffer_float",
        ) or not _call(
            gl,
            "getExtension",
            "OES_texture_float_linear",
        ):
            raise RuntimeError(
                "Stage shadow: filtered full-float targets are unavailable"
            )
        from .stage_post_runtime import create_post_surface

        if self._moments is None:
            self._moments = _call(gl, "createTexture")
            if self._moments is None:
                raise RuntimeError("Stage shadow: moment array allocation failed")
            _call(gl, "activeTexture", _call(gl, "TEXTURE0") + 15)
            array_target = _call(gl, "TEXTURE_2D_ARRAY")
            _call(gl, "bindTexture", array_target, self._moments)
            _call(
                gl,
                "texStorage3D",
                array_target,
                1,
                _call(gl, "RG32F" if mode == 3 else "R32F"),
                width + 2,
                height + 2,
                3,
            )
            for parameter in (
                "TEXTURE_MIN_FILTER",
                "TEXTURE_MAG_FILTER",
            ):
                _call(
                    gl,
                    "texParameteri",
                    array_target,
                    _call(gl, parameter),
                    _call(gl, "LINEAR"),
                )
            for parameter in ("TEXTURE_WRAP_S", "TEXTURE_WRAP_T"):
                _call(
                    gl,
                    "texParameteri",
                    array_target,
                    _call(gl, parameter),
                    _call(gl, "CLAMP_TO_EDGE"),
                )
            _call(gl, "bindTexture", array_target, None)
        internal = _call(gl, "RG32F" if mode == 3 else "R32F")
        target.color = create_post_surface(gl, width + 2, height + 2, internal)
        try:
            target.scratch = create_post_surface(
                gl,
                width + 2,
                height + 2,
                internal,
            )
        except BaseException:
            from .stage_post_runtime import dispose_post_surface

            dispose_post_surface(gl, target.color)
            target.color = None
            raise
        for surface in (target.color, target.scratch):
            texture_2d = _call(gl, "TEXTURE_2D")
            _call(gl, "bindTexture", texture_2d, surface.texture)
            for parameter in ("TEXTURE_MIN_FILTER", "TEXTURE_MAG_FILTER"):
                _call(
                    gl,
                    "texParameteri",
                    texture_2d,
                    _call(gl, parameter),
                    _call(gl, "LINEAR"),
                )
            for parameter in ("TEXTURE_WRAP_S", "TEXTURE_WRAP_T"):
                _call(
                    gl,
                    "texParameteri",
                    texture_2d,
                    _call(gl, parameter),
                    _call(gl, "CLAMP_TO_EDGE"),
                )
        _call(gl, "bindTexture", _call(gl, "TEXTURE_2D"), None)
        framebuffer = _call(gl, "FRAMEBUFFER")
        _call(gl, "bindFramebuffer", framebuffer, target.framebuffer)
        _call(
            gl,
            "framebufferTexture2D",
            framebuffer,
            _call(gl, "COLOR_ATTACHMENT0"),
            _call(gl, "TEXTURE_2D"),
            target.color.texture,
            0,
        )
        _call(gl, "drawBuffers", [_call(gl, "COLOR_ATTACHMENT0")])
        _call(gl, "readBuffer", _call(gl, "COLOR_ATTACHMENT0"))

    def begin(
        self,
        index: int,
        width: int,
        height: int,
        mode: int = 0,
    ) -> Any:
        if index < 0 or width < 1 or height < 1:
            raise ValueError("Stage shadow: invalid target layout")
        gl = self.gl
        moment_mode = mode if mode >= 3 else 0
        if (
            width != self._width
            or height != self._height
            or moment_mode != self._moment_mode
        ):
            self._release()
            self._width = int(width)
            self._height = int(height)
            self._moment_mode = moment_mode
        while len(self._targets) <= index:
            self._targets.append(None)
        target = self._targets[index]
        if target is not None and target.mode != mode:
            self._release_target(target)
            self._targets[index] = None
            target = None
        if target is None:
            texture = _call(gl, "createTexture")
            framebuffer = _call(gl, "createFramebuffer")
            if texture is None or framebuffer is None:
                _call(gl, "deleteTexture", texture)
                _call(gl, "deleteFramebuffer", framebuffer)
                self._release()
                raise RuntimeError("Stage shadow: target allocation failed")
            target = _ShadowTarget(texture, framebuffer, mode)
            self._targets[index] = target
            try:
                texture_2d = _call(gl, "TEXTURE_2D")
                _call(gl, "bindTexture", texture_2d, texture)
                _call(
                    gl,
                    "texStorage2D",
                    texture_2d,
                    1,
                    _call(gl, "DEPTH_COMPONENT16"),
                    width + 2,
                    height + 2,
                )
                for parameter, value in (
                    ("TEXTURE_MIN_FILTER", "LINEAR"),
                    ("TEXTURE_MAG_FILTER", "LINEAR"),
                    ("TEXTURE_WRAP_S", "CLAMP_TO_EDGE"),
                    ("TEXTURE_WRAP_T", "CLAMP_TO_EDGE"),
                    ("TEXTURE_COMPARE_MODE", "COMPARE_REF_TO_TEXTURE"),
                    ("TEXTURE_COMPARE_FUNC", "LEQUAL"),
                ):
                    _call(
                        gl,
                        "texParameteri",
                        texture_2d,
                        _call(gl, parameter),
                        _call(gl, value),
                    )
                framebuffer_target = _call(gl, "FRAMEBUFFER")
                _call(gl, "bindFramebuffer", framebuffer_target, framebuffer)
                _call(
                    gl,
                    "framebufferTexture2D",
                    framebuffer_target,
                    _call(gl, "DEPTH_ATTACHMENT"),
                    texture_2d,
                    texture,
                    0,
                )
                _call(gl, "bindTexture", texture_2d, None)
                if mode >= 3:
                    self._allocate_moment_targets(
                        target,
                        width,
                        height,
                        mode,
                    )
                else:
                    _call(gl, "drawBuffers", [_call(gl, "NONE")])
                    _call(gl, "readBuffer", _call(gl, "NONE"))
                if _call(
                    gl,
                    "checkFramebufferStatus",
                    framebuffer_target,
                ) != _call(gl, "FRAMEBUFFER_COMPLETE"):
                    raise RuntimeError("Stage shadow: target is incomplete")
            except BaseException:
                self._release()
                raise

        framebuffer_target = _call(gl, "FRAMEBUFFER")
        _call(gl, "bindFramebuffer", framebuffer_target, target.framebuffer)
        _call(gl, "depthMask", True)
        _call(gl, "clearDepth", 1.0)
        _call(gl, "disable", _call(gl, "SCISSOR_TEST"))
        _call(gl, "clear", _call(gl, "DEPTH_BUFFER_BIT"))
        if target.color is not None:
            _call(gl, "colorMask", True, True, True, True)
            _call(gl, "clearColor", 1.0, 1.0, 1.0, 1.0)
            _call(gl, "clear", _call(gl, "COLOR_BUFFER_BIT"))
            _call(gl, "enable", _call(gl, "SCISSOR_TEST"))
            _call(gl, "scissor", 1, 1, width, height)
            _call(
                gl,
                "clearBufferfv",
                _call(gl, "COLOR"),
                0,
                (
                    np.float32(1e30),
                    np.float32(1e30) if mode == 3 else np.float32(0),
                    np.float32(0),
                    np.float32(0),
                ),
            )
            _call(gl, "disable", _call(gl, "SCISSOR_TEST"))
        _call(gl, "viewport", 1, 1, width, height)
        return target.texture

    def _create_blur(self) -> Any:
        if self._blur is None:
            from .stage_post_runtime import create_post_program

            self._blur = create_post_program(self.gl, SHADOW_GAUSS_SHADER)
            self._direction = _call(
                self.gl,
                "getUniformLocation",
                self._blur.program,
                "direction",
            )
            self._weights = _call(
                self.gl,
                "getUniformLocation",
                self._blur.program,
                "weights",
            )
            self._vao = _call(self.gl, "createVertexArray")
        return self._blur

    def finish(self, index: int) -> Any | None:
        if index < 0 or index >= len(self._targets):
            return None
        target = self._targets[index]
        if target is None or target.color is None or target.scratch is None:
            return None
        gl = self.gl
        blur = self._create_blur()
        _call(gl, "bindVertexArray", self._vao)
        _call(gl, "useProgram", blur.program)
        for capability in (
            "DEPTH_TEST",
            "BLEND",
            "CULL_FACE",
            "SCISSOR_TEST",
            "STENCIL_TEST",
        ):
            _call(gl, "disable", _call(gl, capability))
        _call(gl, "depthMask", False)
        _call(gl, "colorMask", True, True, True, True)
        _call(
            gl,
            "uniform4f",
            blur.uniforms.get("textureSize0"),
            self._width + 2,
            self._height + 2,
            1.0 / self._width,
            1.0 / self._height,
        )
        _call(gl, "uniform1fv", self._weights, self._kernel)
        for blur_pass in range(2):
            source = target.color if blur_pass == 0 else target.scratch
            destination = target.scratch if blur_pass == 0 else target.color
            _call(gl, "activeTexture", _call(gl, "TEXTURE0"))
            _call(gl, "bindTexture", _call(gl, "TEXTURE_2D"), None)
            _call(
                gl,
                "bindFramebuffer",
                _call(gl, "FRAMEBUFFER"),
                destination.framebuffer,
            )
            _call(
                gl,
                "viewport",
                0,
                0,
                self._width + 2,
                self._height + 2,
            )
            _call(gl, "clearColor", 1.0, 1.0, 1.0, 1.0)
            _call(gl, "clear", _call(gl, "COLOR_BUFFER_BIT"))
            _call(gl, "enable", _call(gl, "SCISSOR_TEST"))
            _call(gl, "scissor", 1, 1, self._width, self._height)
            _call(gl, "bindTexture", _call(gl, "TEXTURE_2D"), source.texture)
            _call(gl, "bindSampler", 0, None)
            _call(
                gl,
                "uniform2f",
                self._direction,
                1.0 if blur_pass == 0 else 0.0,
                1.0 if blur_pass == 1 else 0.0,
            )
            _call(gl, "drawArrays", _call(gl, "TRIANGLES"), 0, 3)
        _call(gl, "disable", _call(gl, "SCISSOR_TEST"))
        _call(gl, "bindTexture", _call(gl, "TEXTURE_2D"), None)
        _call(gl, "bindVertexArray", None)
        _call(
            gl,
            "bindFramebuffer",
            _call(gl, "FRAMEBUFFER"),
            target.color.framebuffer,
        )
        array_target = _call(gl, "TEXTURE_2D_ARRAY")
        _call(gl, "activeTexture", _call(gl, "TEXTURE0") + 15)
        _call(gl, "bindTexture", array_target, self._moments)
        _call(
            gl,
            "copyTexSubImage3D",
            array_target,
            0,
            0,
            0,
            index,
            0,
            0,
            self._width + 2,
            self._height + 2,
        )
        _call(gl, "bindTexture", array_target, None)
        return self._moments

    def dispose(self) -> None:
        self._release()
        if self._blur is not None:
            _call(self.gl, "deleteProgram", self._blur.program)
            self._blur = None
        _call(self.gl, "deleteVertexArray", self._vao)
        self._vao = None


def create_stage_shadow_targets(gl: Any) -> StageShadowTargets:
    return StageShadowTargets(gl)


__all__ = [
    "SHADOW_GAUSS_SHADER",
    "StageShadowTargets",
    "create_stage_shadow_targets",
]
