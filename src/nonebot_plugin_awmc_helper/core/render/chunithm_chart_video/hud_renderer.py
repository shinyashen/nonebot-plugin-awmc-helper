"""落雪 ``hud/hudRenderer.ts`` 的结构化 GL 语义。

生产 ``ChunithmGlRenderer`` 直接使用本模块绘制 HUD；CPU ``HudOverlay`` 只保留
无完整纹理资源时的兼容合成路径。本模块拥有 HUD 专用 RGBA8 target、MSAA
resolve、material run、luminance-alpha 转换和纹理替换合同。
"""

# ruff: noqa: E501

from __future__ import annotations

import json
from typing import Any
from dataclasses import dataclass
from collections.abc import Mapping, Sequence

import numpy as np

from .shader_compile import ProgramSource, compile_program
from .texture_format import is_mobile_device

HUD_VERTICES = 6

TEXTURE_2D = 0x0DE1
TEXTURE0 = 0x84C0
TEXTURE_MIN_FILTER = 0x2801
TEXTURE_MAG_FILTER = 0x2800
TEXTURE_WRAP_S = 0x2802
TEXTURE_WRAP_T = 0x2803
NEAREST = 0x2600
LINEAR = 0x2601
REPEAT = 0x2901
CLAMP_TO_EDGE = 0x812F
UNPACK_ALIGNMENT = 0x0CF5
UNPACK_FLIP_Y_WEBGL = 0x9240
UNPACK_PREMULTIPLY_ALPHA_WEBGL = 0x9241
UNPACK_COLORSPACE_CONVERSION_WEBGL = 0x9243
NONE = 0
RGBA = 0x1908
RG8 = 0x822B
RG = 0x8227
UNSIGNED_BYTE = 0x1401
RGBA8 = 0x8058
FLOAT = 0x1406
DYNAMIC_DRAW = 0x88E8
TRIANGLES = 0x0004
COLOR_BUFFER_BIT = 0x4000
FRAMEBUFFER = 0x8D40
READ_FRAMEBUFFER = 0x8CA8
DRAW_FRAMEBUFFER = 0x8CA9
RENDERBUFFER = 0x8D41
COLOR_ATTACHMENT0 = 0x8CE0
MAX_SAMPLES = 0x8D57
BLEND = 0x0BE2
DEPTH_TEST = 0x0B71
STENCIL_TEST = 0x0B90
CULL_FACE = 0x0B44
SCISSOR_TEST = 0x0C11
RASTERIZER_DISCARD = 0x8C89
SAMPLE_ALPHA_TO_COVERAGE = 0x809E
SAMPLE_COVERAGE = 0x80A0
DITHER = 0x0BD0
SRC_ALPHA = 0x0302
ONE_MINUS_SRC_ALPHA = 0x0303
ONE = 1
ZERO = 0
FUNC_ADD = 0x8006
ARRAY_BUFFER = 0x8892


@dataclass(frozen=True, slots=True)
class HudTextureImage:
    width: int
    height: int
    pixels: Sequence[int] | np.ndarray | None = None


def _get(value: Any, *keys: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for key in keys:
            if key in value:
                return value[key]
        return default
    for key in keys:
        if hasattr(value, key):
            return getattr(value, key)
    return default


def _image_pixels(image: Any) -> bytes | None:
    pixels = _get(image, "pixels", default=None)
    if pixels is None:
        return None
    if isinstance(pixels, (bytes, bytearray, memoryview)):
        return bytes(pixels)
    return np.asarray(pixels, dtype=np.uint8).reshape(-1).tobytes()


def luminance_alpha_pixels(pixels: Sequence[int] | np.ndarray) -> np.ndarray:
    """抽取 RGBA 像素的灰度与 alpha 两通道。"""
    if isinstance(pixels, (bytes, bytearray, memoryview)):
        values = np.frombuffer(pixels, dtype=np.uint8)
    else:
        values = np.asarray(pixels, dtype=np.uint8).reshape(-1)
    if len(values) % 4:
        raise ValueError("RGBA 像素长度必须是 4 的倍数")
    output = np.empty(len(values) // 2, dtype=np.uint8)
    output[0::2] = values[0::4]
    output[1::2] = values[3::4]
    return output


class HudRenderer:
    """HUD 专用离屏 RGBA8 target 与 material-run 渲染器。"""

    def __init__(
        self,
        gl: Any,
        scene: Any,
        images: Sequence[Any | None],
        *,
        mobile: bool | None = None,
    ) -> None:
        self._gl = gl
        self._scene = scene
        self._mobile = is_mobile_device() if mobile is None else mobile
        self._initializing = True
        self._pending: list[Any] = []
        self._programs: list[Any] = []
        self._textures: list[Any | None] = []
        self._samplers: dict[str, Any] = {}
        self._buffers: list[Any] = []
        self._target: Any = None
        self._framebuffer: Any = None
        self._samples: Any = None
        self._sampled: Any = None
        self._width = 0
        self._height = 0
        self._drawn = -1
        self._split: Any = None

        def own(value: Any, release: Any = None) -> Any:
            if self._initializing:
                self._pending.append((value, release))
            return value

        self._own = own
        try:
            self._build(images)
            self._initializing = False
            self._pending.clear()
        except BaseException:
            for value, release in reversed(self._pending):
                if release is not None:
                    release(value)
            self._pending.clear()
            raise

    def _compile(self, name: str, vertex: str, fragment: str) -> Any:
        program = self._own(
            compile_program(
                self._gl,
                ProgramSource(name, vertex, fragment),
            ),
            lambda value: self._gl.delete_program(value),
        )
        self._programs.append(program)
        return program

    def _build(self, images: Sequence[Any | None]) -> None:
        gl = self._gl
        self._program = self._compile("HUD", _HUD_VERTEX, _HUD_FRAGMENT)
        self._composite = self._compile(
            "HUD composite",
            _COMPOSITE_VERTEX,
            _COMPOSITE_FRAGMENT,
        )
        self._uniforms = {
            name: gl.get_uniform_location(self._program, name)
            for name in (
                "uView",
                "uSource2d",
                "uScreenParam",
                "uPixelCenter",
                "uFixedDepth",
                "uTexture",
                "uSecondaryTexture",
                "uSecondaryBlendMode",
                "uAlpha",
                "uPremultiplied",
                "uTextured",
                "uLuminanceAlpha",
                "uSecondaryLuminanceAlpha",
            )
        }
        self._hud_location = gl.get_uniform_location(self._composite, "uHud")
        self._textures = [
            (
                self._own(
                    gl.create_texture(),
                    lambda texture: gl.delete_texture(texture),
                )
                if image is not None
                else None
            )
            for image in images
        ]
        for index, image in enumerate(images):
            if image is None:
                continue
            texture = self._textures[index]
            texture_meta = self._texture_meta(index)
            if _get(texture_meta, "channels", default=None) == "luminance-alpha":
                self._upload_luminance_alpha(
                    image,
                    _get(texture_meta, "width"),
                    _get(texture_meta, "height"),
                    texture,
                )
            else:
                self._upload(image, texture)

        self._materials = [
            self._material_state(material)
            for material in self._meta_sequence("materials")
        ]
        self._vao = self._own(
            gl.create_vertex_array(),
            lambda vao: gl.delete_vertex_array(vao),
        )
        attributes = (
            ("aPosition", 3, FLOAT, False),
            ("aUv", 2, FLOAT, False),
            ("aSecondaryUv", 2, FLOAT, False),
            ("aMultiply", 4, UNSIGNED_BYTE, True),
            ("aAdd", 4, UNSIGNED_BYTE, True),
        )
        gl.bind_vertex_array(self._vao)
        for name, size, kind, normalized in attributes:
            location = gl.get_attrib_location(self._program, name)
            buffer = self._own(
                gl.create_buffer(),
                lambda value: gl.delete_buffer(value),
            )
            self._buffers.append(buffer)
            gl.bind_buffer(ARRAY_BUFFER, buffer)
            byte_size = size * (4 if kind == FLOAT else 1)
            gl.buffer_data(
                ARRAY_BUFFER,
                self._scene.capacity * HUD_VERTICES * byte_size,
                DYNAMIC_DRAW,
            )
            gl.enable_vertex_attrib_array(location)
            gl.vertex_attrib_pointer(
                location,
                size,
                kind,
                normalized,
                0,
                0,
            )
        gl.bind_vertex_array(None)
        self._empty_vao = self._own(
            gl.create_vertex_array(),
            lambda vao: gl.delete_vertex_array(vao),
        )

    @property
    def _meta(self) -> Any:
        return self._scene.meta

    def _meta_sequence(self, name: str) -> Sequence[Any]:
        value = _get(self._meta, name, default=())
        if not isinstance(value, Sequence):
            raise TypeError(f"HUD scene meta.{name} must be a sequence")
        return value

    def _texture_meta(self, index: int) -> Any:
        return self._meta_sequence("textures")[index]

    def _upload(self, image: Any, texture: Any) -> None:
        gl = self._gl
        gl.bind_texture(TEXTURE_2D, texture)
        gl.tex_parameteri(TEXTURE_2D, TEXTURE_MIN_FILTER, LINEAR)
        gl.tex_parameteri(TEXTURE_2D, TEXTURE_MAG_FILTER, LINEAR)
        gl.tex_parameteri(TEXTURE_2D, TEXTURE_WRAP_S, CLAMP_TO_EDGE)
        gl.tex_parameteri(TEXTURE_2D, TEXTURE_WRAP_T, CLAMP_TO_EDGE)
        gl.pixel_store_i(UNPACK_ALIGNMENT, 4)
        gl.pixel_store_i(UNPACK_FLIP_Y_WEBGL, False)
        gl.pixel_store_i(UNPACK_PREMULTIPLY_ALPHA_WEBGL, False)
        gl.pixel_store_i(UNPACK_COLORSPACE_CONVERSION_WEBGL, NONE)
        pixels = _image_pixels(image)
        if pixels is not None:
            gl.tex_image_2d(
                TEXTURE_2D,
                0,
                RGBA,
                image.width,
                image.height,
                0,
                RGBA,
                UNSIGNED_BYTE,
                pixels,
            )
        else:
            gl.tex_image_2d(
                TEXTURE_2D,
                0,
                RGBA,
                RGBA,
                UNSIGNED_BYTE,
                image,
            )

    def _sampler(self, sampling: Any) -> Any:
        if sampling is None:
            return None
        key = json.dumps(
            {
                "min_filter": _get(sampling, "min_filter", "minFilter"),
                "mag_filter": _get(sampling, "mag_filter", "magFilter"),
                "wrap_s": _get(sampling, "wrap_s", "wrapS"),
                "wrap_t": _get(sampling, "wrap_t", "wrapT"),
            },
            sort_keys=True,
        )
        sampler = self._samplers.get(key)
        if sampler is not None:
            return sampler
        gl = self._gl
        sampler = gl.create_sampler()
        if self._initializing:
            self._pending.append((sampler, lambda value: gl.delete_sampler(value)))
        self._samplers[key] = sampler
        minimum = _get(sampling, "min_filter", "minFilter")
        maximum = _get(sampling, "mag_filter", "magFilter")
        wrap_s = _get(sampling, "wrap_s", "wrapS")
        wrap_t = _get(sampling, "wrap_t", "wrapT")
        gl.sampler_parameter_i(
            sampler,
            TEXTURE_MIN_FILTER,
            NEAREST if minimum == "nearest" else LINEAR,
        )
        gl.sampler_parameter_i(
            sampler,
            TEXTURE_MAG_FILTER,
            NEAREST if maximum == "nearest" else LINEAR,
        )
        gl.sampler_parameter_i(
            sampler,
            TEXTURE_WRAP_S,
            REPEAT if wrap_s == "repeat" else CLAMP_TO_EDGE,
        )
        gl.sampler_parameter_i(
            sampler,
            TEXTURE_WRAP_T,
            REPEAT if wrap_t == "repeat" else CLAMP_TO_EDGE,
        )
        return sampler

    def _upload_luminance_alpha(
        self,
        image: Any,
        width: int,
        height: int,
        texture: Any,
    ) -> None:
        gl = self._gl

        def store(pixels: bytes | None) -> None:
            gl.bind_texture(TEXTURE_2D, texture)
            gl.tex_parameteri(TEXTURE_2D, TEXTURE_MIN_FILTER, LINEAR)
            gl.tex_parameteri(TEXTURE_2D, TEXTURE_MAG_FILTER, LINEAR)
            gl.tex_parameteri(TEXTURE_2D, TEXTURE_WRAP_S, CLAMP_TO_EDGE)
            gl.tex_parameteri(TEXTURE_2D, TEXTURE_WRAP_T, CLAMP_TO_EDGE)
            gl.pixel_store_i(UNPACK_ALIGNMENT, 1)
            gl.tex_image_2d(
                TEXTURE_2D,
                0,
                RG8,
                width,
                height,
                0,
                RG,
                UNSIGNED_BYTE,
                pixels,
            )
            gl.pixel_store_i(UNPACK_ALIGNMENT, 4)

        pixels = _image_pixels(image)
        if pixels is not None:
            store(luminance_alpha_pixels(pixels).tobytes())
            return
        store(None)
        if self._split is None:
            program = self._compile("HUD split", _COMPOSITE_VERTEX, _SPLIT_FRAGMENT)
            self._split = {
                "program": program,
                "source": gl.get_uniform_location(program, "uSource"),
                "vao": self._own(
                    gl.create_vertex_array(),
                    lambda vao: gl.delete_vertex_array(vao),
                ),
            }
        decoded = gl.create_texture()
        framebuffer = gl.create_framebuffer()
        dithered = gl.is_enabled(DITHER)
        try:
            if decoded is None or framebuffer is None:
                raise RuntimeError("Interface texture conversion allocation failed")
            self._upload(image, decoded)
            gl.bind_framebuffer(FRAMEBUFFER, framebuffer)
            gl.framebuffer_texture_2d(
                FRAMEBUFFER,
                COLOR_ATTACHMENT0,
                TEXTURE_2D,
                texture,
                0,
            )
            gl.viewport(0, 0, width, height)
            for capability in (
                BLEND,
                DITHER,
                DEPTH_TEST,
                STENCIL_TEST,
                CULL_FACE,
                SCISSOR_TEST,
                RASTERIZER_DISCARD,
            ):
                gl.disable(capability)
            gl.color_mask(True, True, True, True)
            gl.use_program(self._split["program"])
            gl.bind_vertex_array(self._split["vao"])
            gl.active_texture(TEXTURE0)
            gl.bind_texture(TEXTURE_2D, decoded)
            gl.bind_sampler(0, None)
            gl.uniform_1i(self._split["source"], 0)
            gl.draw_arrays(TRIANGLES, 0, 3)
        finally:
            if dithered:
                gl.enable(DITHER)
            gl.bind_vertex_array(None)
            gl.bind_framebuffer(FRAMEBUFFER, None)
            gl.delete_framebuffer(framebuffer)
            gl.delete_texture(decoded)

    def _material_state(self, material: Any) -> Any:
        texture_index = int(_get(material, "texture", default=-1))
        texture = self._textures[texture_index] if texture_index >= 0 else None
        if texture_index >= 0 and texture is None:
            raise ValueError(
                "Interface texture "
                f"{_get(self._texture_meta(texture_index), 'id')} missing"
            )
        secondary_spec = _get(material, "secondary", default=None)
        secondary = None
        if secondary_spec is not None:
            secondary_index = int(_get(secondary_spec, "texture", default=-1))
            secondary = self._textures[secondary_index]
            if secondary is None:
                raise ValueError(
                    "Interface texture "
                    f"{_get(self._texture_meta(secondary_index), 'id')} missing"
                )
        blend_kind = _get(material, "blend", default=0)
        if blend_kind == 0:
            prefixed = True
            blend = (ONE, ONE_MINUS_SRC_ALPHA)
        else:
            prefixed = False
            blend = (
                SRC_ALPHA,
                ONE_MINUS_SRC_ALPHA if blend_kind == 3 else ONE,
            )
        return {
            "material": material,
            "texture": texture,
            "sampler": self._sampler(_get(material, "sampling", default=None)),
            "secondary": secondary,
            "secondary_sampler": self._sampler(
                _get(secondary_spec, "sampling", default=None)
                if secondary_spec is not None
                else None
            ),
            "premultiplied": prefixed,
            "blend": blend,
            "luminance_alpha": (
                texture_index >= 0
                and _get(self._texture_meta(texture_index), "channels")
                == "luminance-alpha"
            ),
            "secondary_luminance_alpha": (
                secondary_spec is not None
                and secondary is not None
                and _get(
                    self._texture_meta(int(_get(secondary_spec, "texture"))),
                    "channels",
                )
                == "luminance-alpha"
            ),
        }

    def _release_target(self) -> None:
        gl = self._gl
        if self._target is not None:
            gl.delete_texture(self._target)
        if self._framebuffer is not None:
            gl.delete_framebuffer(self._framebuffer)
        if self._samples is not None:
            gl.delete_renderbuffer(self._samples)
        if self._sampled is not None:
            gl.delete_framebuffer(self._sampled)
        self._target = self._framebuffer = self._samples = self._sampled = None

    def resize(self, width: int, height: int) -> None:
        if width == self._width and height == self._height and self._target is not None:
            return
        gl = self._gl
        self._width = width
        self._height = height
        self._release_target()
        self._target = gl.create_texture()
        gl.bind_texture(TEXTURE_2D, self._target)
        gl.tex_storage_2d(TEXTURE_2D, 1, RGBA8, width, height)
        self._framebuffer = gl.create_framebuffer()
        gl.bind_framebuffer(FRAMEBUFFER, self._framebuffer)
        gl.framebuffer_texture_2d(
            FRAMEBUFFER,
            COLOR_ATTACHMENT0,
            TEXTURE_2D,
            self._target,
            0,
        )
        self._samples = gl.create_renderbuffer()
        gl.bind_renderbuffer(RENDERBUFFER, self._samples)
        gl.renderbuffer_storage_multisample(
            RENDERBUFFER,
            min(2 if self._mobile else 4, int(gl.get_parameter(MAX_SAMPLES))),
            RGBA8,
            width,
            height,
        )
        self._sampled = gl.create_framebuffer()
        gl.bind_framebuffer(FRAMEBUFFER, self._sampled)
        gl.framebuffer_renderbuffer(
            FRAMEBUFFER,
            COLOR_ATTACHMENT0,
            RENDERBUFFER,
            self._samples,
        )
        gl.bind_renderbuffer(RENDERBUFFER, None)
        gl.bind_framebuffer(FRAMEBUFFER, None)
        self._drawn = -1

    def _reset_state(self) -> None:
        gl = self._gl
        for capability in (
            DEPTH_TEST,
            STENCIL_TEST,
            CULL_FACE,
            SCISSOR_TEST,
            RASTERIZER_DISCARD,
            SAMPLE_ALPHA_TO_COVERAGE,
            SAMPLE_COVERAGE,
        ):
            gl.disable(capability)
        gl.enable(BLEND)
        gl.color_mask(True, True, True, True)
        gl.blend_color(0, 0, 0, 0)
        gl.blend_equation_separate(FUNC_ADD, FUNC_ADD)

    def draw(self, geometry: Any, revision: int) -> None:
        if self._target is None or self._framebuffer is None or self._sampled is None:
            raise RuntimeError("The interface target has no size")
        if revision == self._drawn:
            return
        self._drawn = revision
        gl = self._gl
        count = geometry.count
        vertices = count * HUD_VERTICES
        streams = (
            (geometry.positions, 3),
            (geometry.uvs, 2),
            (geometry.secondary_uvs, 2),
            (geometry.multiply, 4),
            (geometry.add, 4),
        )
        if vertices:
            for buffer, (stream, components) in zip(
                self._buffers,
                streams,
                strict=True,
            ):
                gl.bind_buffer(ARRAY_BUFFER, buffer)
                gl.buffer_sub_data(
                    ARRAY_BUFFER,
                    0,
                    stream,
                    0,
                    vertices * components,
                )
        gl.bind_framebuffer(FRAMEBUFFER, self._sampled)
        gl.viewport(0, 0, self._width, self._height)
        self._reset_state()
        gl.clear_color(0, 0, 0, 0)
        gl.clear(COLOR_BUFFER_BIT)
        gl.use_program(self._program)
        gl.bind_vertex_array(self._vao)
        gl.uniform_matrix_4fv(
            self._uniforms["uView"],
            False,
            [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
        )
        gl.uniform_1i(self._uniforms["uSource2d"], 1)
        view = _get(self._meta, "view")
        gl.uniform_2f(
            self._uniforms["uScreenParam"],
            _get(view, "width") / 2,
            _get(view, "height") / 2,
        )
        gl.uniform_2f(
            self._uniforms["uPixelCenter"],
            1 / self._width,
            -1 / self._height,
        )
        gl.uniform_1f(self._uniforms["uFixedDepth"], 0)
        gl.uniform_1i(self._uniforms["uTexture"], 0)
        gl.uniform_1i(self._uniforms["uSecondaryTexture"], 1)
        gl.uniform_1f(self._uniforms["uAlpha"], 1)
        first = 0
        while first < count:
            index = int(geometry.materials[first])
            end = first + 1
            while end < count and int(geometry.materials[end]) == index:
                end += 1
            state = self._materials[index]
            source, destination = state["blend"]
            gl.blend_func_separate(
                source,
                destination,
                ONE,
                ONE_MINUS_SRC_ALPHA,
            )
            gl.uniform_1i(
                self._uniforms["uPremultiplied"],
                1 if state["premultiplied"] else 0,
            )
            gl.uniform_1i(
                self._uniforms["uTextured"],
                1 if state["texture"] is not None else 0,
            )
            gl.uniform_1i(
                self._uniforms["uLuminanceAlpha"],
                1 if state["luminance_alpha"] else 0,
            )
            gl.uniform_1i(
                self._uniforms["uSecondaryLuminanceAlpha"],
                1 if state["secondary_luminance_alpha"] else 0,
            )
            secondary = _get(state["material"], "secondary", default=None)
            gl.uniform_1i(
                self._uniforms["uSecondaryBlendMode"],
                int(_get(secondary, "blend_mode", "blendMode", default=0))
                if secondary is not None
                else 0,
            )
            gl.active_texture(TEXTURE0 + 1)
            gl.bind_texture(TEXTURE_2D, state["secondary"])
            gl.bind_sampler(1, state["secondary_sampler"])
            gl.active_texture(TEXTURE0)
            gl.bind_texture(TEXTURE_2D, state["texture"])
            gl.bind_sampler(0, state["sampler"])
            gl.draw_arrays(
                TRIANGLES,
                first * HUD_VERTICES,
                (end - first) * HUD_VERTICES,
            )
            first = end
        gl.bind_sampler(0, None)
        gl.bind_sampler(1, None)
        gl.bind_vertex_array(None)
        gl.bind_framebuffer(READ_FRAMEBUFFER, self._sampled)
        gl.bind_framebuffer(DRAW_FRAMEBUFFER, self._framebuffer)
        gl.blit_framebuffer(
            0,
            0,
            self._width,
            self._height,
            0,
            0,
            self._width,
            self._height,
            COLOR_BUFFER_BIT,
            NEAREST,
        )
        gl.bind_framebuffer(FRAMEBUFFER, None)

    def composite(self) -> None:
        if self._target is None:
            raise RuntimeError("The interface target has no size")
        gl = self._gl
        self._reset_state()
        gl.blend_func_separate(ONE, ONE_MINUS_SRC_ALPHA, ONE, ONE_MINUS_SRC_ALPHA)
        gl.use_program(self._composite)
        gl.bind_vertex_array(self._empty_vao)
        gl.active_texture(TEXTURE0)
        gl.bind_texture(TEXTURE_2D, self._target)
        gl.bind_sampler(0, None)
        gl.uniform_1i(self._hud_location, 0)
        gl.draw_arrays(TRIANGLES, 0, 3)
        gl.bind_vertex_array(None)

    def replace_texture(self, index: int, image: Any) -> None:
        texture = self._textures[index]
        if texture is None:
            raise ValueError(f"Interface texture {index} was never loaded")
        texture_meta = self._texture_meta(index)
        if _get(texture_meta, "channels") == "luminance-alpha":
            self._upload_luminance_alpha(
                image,
                _get(texture_meta, "width"),
                _get(texture_meta, "height"),
                texture,
            )
        else:
            self._upload(image, texture)
        self._drawn = -1

    def dispose(self) -> None:
        if getattr(self, "_disposed", False):
            return
        self._disposed = True
        gl = self._gl
        for texture in self._textures:
            if texture is not None:
                gl.delete_texture(texture)
        for sampler in self._samplers.values():
            gl.delete_sampler(sampler)
        for buffer in self._buffers:
            gl.delete_buffer(buffer)
        gl.delete_vertex_array(self._vao)
        gl.delete_vertex_array(self._empty_vao)
        self._release_target()
        gl.delete_program(self._program)
        gl.delete_program(self._composite)
        if self._split is not None:
            gl.delete_program(self._split["program"])
            gl.delete_vertex_array(self._split["vao"])


def create_hud_renderer(
    gl: Any,
    scene: Any,
    images: Sequence[Any | None],
    *,
    mobile: bool | None = None,
) -> HudRenderer:
    """创建 HUD GL renderer；``mobile`` 便于无浏览器环境显式验证 MSAA 档。"""
    return HudRenderer(gl, scene, images, mobile=mobile)


_HUD_VERTEX = """#version 300 es
in vec3 aPosition; in vec2 aUv; in vec2 aSecondaryUv; in vec4 aMultiply; in vec4 aAdd;
uniform mat4 uView; uniform bool uSource2d; uniform vec2 uScreenParam; uniform vec2 uPixelCenter;
uniform float uFixedDepth; out vec2 vUv; out vec2 vSecondaryUv; out vec4 vMultiply; out vec4 vAdd;
void main(){vUv=aUv;vSecondaryUv=aSecondaryUv;vMultiply=aMultiply;vAdd=aAdd;
vec4 position=uView*vec4(aPosition,1.0);if(uSource2d){position.x=(position.x-0.5)/uScreenParam.x-1.0;
position.y=(-position.y+0.5)/uScreenParam.y+1.0;position.z=uFixedDepth*position.w;
position.xy+=uPixelCenter*position.w;position.z=2.0*position.z-position.w;}gl_Position=position;}"""
_HUD_FRAGMENT = """#version 300 es
precision highp float;uniform sampler2D uTexture;uniform sampler2D uSecondaryTexture;
uniform int uSecondaryBlendMode;uniform float uAlpha;uniform bool uPremultiplied;
uniform bool uTextured;uniform bool uLuminanceAlpha;uniform bool uSecondaryLuminanceAlpha;
in vec2 vUv;in vec2 vSecondaryUv;in vec4 vMultiply;in vec4 vAdd;out vec4 color;
void main(){color=uTextured?texture(uTexture,vec2(vUv.x,vUv.y)):vec4(1.0);
if(uLuminanceAlpha)color=color.rrrg;if(uSecondaryBlendMode!=0){vec4 secondary=texture(uSecondaryTexture,vec2(vSecondaryUv.x,vSecondaryUv.y));
if(uSecondaryLuminanceAlpha)secondary=secondary.rrrg;if(uSecondaryBlendMode==9){color.rgb=secondary.rgb;color.a=secondary.a+color.a*0.00001;}
else if(uSecondaryBlendMode==10){color.rgb=mix(color.rgb,secondary.rgb,secondary.a);}else if(uSecondaryBlendMode==11){color.a=secondary.r;}
else if(uSecondaryBlendMode==12){color.a*=secondary.r;}}color*=vMultiply;color.rgb+=vAdd.rgb;
if(uPremultiplied)color.rgb*=color.a;color.a*=uAlpha;if(uPremultiplied)color.rgb*=uAlpha;}"""
_COMPOSITE_VERTEX = """#version 300 es
void main(){vec2 corner=vec2(float(gl_VertexID&1),float(gl_VertexID>>1));gl_Position=vec4(corner*4.0-1.0,0.0,1.0);}"""
_SPLIT_FRAGMENT = """#version 300 es
precision highp float;uniform sampler2D uSource;out vec4 outColor;void main(){vec4 texel=texelFetch(uSource,ivec2(gl_FragCoord.xy),0);outColor=vec4(texel.r,texel.a,0.0,1.0);}"""
_COMPOSITE_FRAGMENT = """#version 300 es
precision highp float;uniform sampler2D uHud;out vec4 outColor;void main(){outColor=texelFetch(uHud,ivec2(gl_FragCoord.xy),0);}"""


__all__ = [
    "HUD_VERTICES",
    "HudRenderer",
    "HudTextureImage",
    "create_hud_renderer",
    "luminance_alpha_pixels",
]
