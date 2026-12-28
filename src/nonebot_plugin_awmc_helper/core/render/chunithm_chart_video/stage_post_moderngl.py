"""把 Stage post 与 HUD 的 WebGL2 风格协议接到桌面 OpenGL。

Stage post、shadow target 与 HUD 的 shader、pass 顺序和资源生命周期已经由纯
协议 runtime 完整定义。本适配器只把句柄、固定功能调用、缓冲和 uniform 数组
翻译成原生 OpenGL 入口，同时保留资源真实 GL 生命周期。
"""

from __future__ import annotations

import sys
import ctypes
import ctypes.util
from typing import Any
from collections.abc import Sequence

import numpy as np


def raw_gl_handle(value: Any) -> int:
    """读取 ModernGL、本适配器或整数对象的原生 GL handle。"""
    if value is None:
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    handle = getattr(value, "glo", None)
    if isinstance(handle, int):
        return handle
    mglo = getattr(value, "mglo", None)
    handle = getattr(mglo, "glo", None)
    if isinstance(handle, int):
        return handle
    get_handle = getattr(mglo, "get_handle", None)
    if callable(get_handle):
        handle = get_handle()
        if isinstance(handle, int):
            return handle
    raise TypeError(f"{type(value).__name__} 没有可用 GL handle")


class _NativeLibrary:
    def __init__(self, library: Any) -> None:
        self.library = library
        self._set(
            "glCreateShader",
            [ctypes.c_uint],
            ctypes.c_uint,
        )
        self._set(
            "glShaderSource",
            [
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.POINTER(ctypes.c_char_p),
                ctypes.POINTER(ctypes.c_int),
            ],
            None,
        )
        self._set("glCompileShader", [ctypes.c_uint], None)
        self._set(
            "glGetShaderiv",
            [ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_int)],
            None,
        )
        self._set(
            "glGetShaderInfoLog",
            [
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.POINTER(ctypes.c_int),
                ctypes.c_char_p,
            ],
            None,
        )
        self._set(
            "glCreateProgram",
            [],
            ctypes.c_uint,
        )
        self._set(
            "glAttachShader",
            [ctypes.c_uint, ctypes.c_uint],
            None,
        )
        self._set("glLinkProgram", [ctypes.c_uint], None)
        self._set(
            "glGetProgramiv",
            [ctypes.c_uint, ctypes.c_uint, ctypes.POINTER(ctypes.c_int)],
            None,
        )
        self._set(
            "glGetProgramInfoLog",
            [
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.POINTER(ctypes.c_int),
                ctypes.c_char_p,
            ],
            None,
        )
        self._set("glDeleteShader", [ctypes.c_uint], None)
        self._set("glDeleteProgram", [ctypes.c_uint], None)
        self._set("glUseProgram", [ctypes.c_uint], None)
        self._set(
            "glGetUniformLocation",
            [ctypes.c_uint, ctypes.c_char_p],
            ctypes.c_int,
        )
        self._set(
            "glUniform1i",
            [ctypes.c_int, ctypes.c_int],
            None,
        )
        self._set(
            "glUniform1f",
            [ctypes.c_int, ctypes.c_float],
            None,
        )
        self._set(
            "glUniform2f",
            [ctypes.c_int, ctypes.c_float, ctypes.c_float],
            None,
        )
        self._set(
            "glUniform4f",
            [
                ctypes.c_int,
                ctypes.c_float,
                ctypes.c_float,
                ctypes.c_float,
                ctypes.c_float,
            ],
            None,
        )
        self._set(
            "glUniform2fv",
            [ctypes.c_int, ctypes.c_int, ctypes.c_void_p],
            None,
        )
        self._set(
            "glUniform4fv",
            [ctypes.c_int, ctypes.c_int, ctypes.c_void_p],
            None,
        )
        self._set(
            "glUniform1fv",
            [ctypes.c_int, ctypes.c_int, ctypes.c_void_p],
            None,
        )

        self._set("glGenTextures", [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)], None)
        self._set(
            "glDeleteTextures", [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)], None
        )
        self._set("glActiveTexture", [ctypes.c_uint], None)
        self._set("glBindTexture", [ctypes.c_uint, ctypes.c_uint], None)
        self._set(
            "glTexStorage2D",
            [
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.c_int,
            ],
            None,
        )
        self._set(
            "glTexStorage3D",
            [
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
            ],
            None,
        )
        self._set(
            "glTexImage2D",
            [
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_uint,
                ctypes.c_uint,
                ctypes.c_void_p,
            ],
            None,
        )
        self._set(
            "glTexSubImage2D",
            [
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_uint,
                ctypes.c_uint,
                ctypes.c_void_p,
            ],
            None,
        )
        self._set(
            "glTexParameteri",
            [ctypes.c_uint, ctypes.c_uint, ctypes.c_int],
            None,
        )
        self._set(
            "glGenFramebuffers", [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)], None
        )
        self._set(
            "glDeleteFramebuffers",
            [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)],
            None,
        )
        self._set(
            "glBindFramebuffer",
            [ctypes.c_uint, ctypes.c_uint],
            None,
        )
        self._set(
            "glFramebufferTexture2D",
            [
                ctypes.c_uint,
                ctypes.c_uint,
                ctypes.c_uint,
                ctypes.c_uint,
                ctypes.c_int,
            ],
            None,
        )
        self._set(
            "glFramebufferRenderbuffer",
            [ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_uint],
            None,
        )
        self._set(
            "glCheckFramebufferStatus",
            [ctypes.c_uint],
            ctypes.c_uint,
        )
        self._set(
            "glDrawBuffers",
            [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)],
            None,
        )
        self._set("glReadBuffer", [ctypes.c_uint], None)
        self._set(
            "glBlitFramebuffer",
            [ctypes.c_int] * 8 + [ctypes.c_uint, ctypes.c_uint],
            None,
        )
        self._set(
            "glGenRenderbuffers", [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)], None
        )
        self._set(
            "glDeleteRenderbuffers",
            [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)],
            None,
        )
        self._set("glBindRenderbuffer", [ctypes.c_uint, ctypes.c_uint], None)
        self._set(
            "glRenderbufferStorage",
            [ctypes.c_uint, ctypes.c_uint, ctypes.c_int, ctypes.c_int],
            None,
        )
        self._set("glGenSamplers", [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)], None)
        self._set(
            "glDeleteSamplers", [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)], None
        )
        self._set(
            "glSamplerParameteri",
            [ctypes.c_uint, ctypes.c_uint, ctypes.c_int],
            None,
        )
        self._set("glBindSampler", [ctypes.c_uint, ctypes.c_uint], None)
        self._set(
            "glGenVertexArrays", [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)], None
        )
        self._set(
            "glDeleteVertexArrays",
            [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)],
            None,
        )
        self._set("glBindVertexArray", [ctypes.c_uint], None)
        self._set("glEnable", [ctypes.c_uint], None)
        self._set("glDisable", [ctypes.c_uint], None)
        self._set("glIsEnabled", [ctypes.c_uint], ctypes.c_uint8)
        self._set("glDepthMask", [ctypes.c_uint8], None)
        self._set("glColorMask", [ctypes.c_uint8] * 4, None)
        self._set("glBlendFunc", [ctypes.c_uint, ctypes.c_uint], None)
        self._set("glBlendEquation", [ctypes.c_uint], None)
        self._set("glClear", [ctypes.c_uint], None)
        self._set("glClearColor", [ctypes.c_float] * 4, None)
        self._set("glClearDepth", [ctypes.c_double], None)
        self._set(
            "glViewport",
            [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int],
            None,
        )
        self._set("glScissor", [ctypes.c_int] * 4, None)
        self._set(
            "glPixelStorei",
            [ctypes.c_uint, ctypes.c_int],
            None,
        )
        self._set(
            "glGetIntegerv",
            [ctypes.c_uint, ctypes.POINTER(ctypes.c_int)],
            None,
        )
        self._set(
            "glDrawArrays",
            [ctypes.c_uint, ctypes.c_int, ctypes.c_int],
            None,
        )
        self._set("glGetString", [ctypes.c_uint], ctypes.c_char_p)
        self._set(
            "glClearBufferfv",
            [ctypes.c_uint, ctypes.c_int, ctypes.POINTER(ctypes.c_float)],
            None,
        )
        self._set(
            "glCopyTexSubImage3D",
            [ctypes.c_uint] * 1 + [ctypes.c_int] * 4 + [ctypes.c_int] * 4,
            None,
        )
        self._set(
            "glPolygonOffset",
            [ctypes.c_float, ctypes.c_float],
            None,
        )
        self._set(
            "glGetAttribLocation",
            [ctypes.c_uint, ctypes.c_char_p],
            ctypes.c_int,
        )
        self._set(
            "glGenBuffers",
            [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)],
            None,
        )
        self._set(
            "glDeleteBuffers",
            [ctypes.c_int, ctypes.POINTER(ctypes.c_uint)],
            None,
        )
        self._set(
            "glBindBuffer",
            [ctypes.c_uint, ctypes.c_uint],
            None,
        )
        self._set(
            "glBufferData",
            [ctypes.c_uint, ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint],
            None,
        )
        self._set(
            "glBufferSubData",
            [ctypes.c_uint, ctypes.c_ssize_t, ctypes.c_ssize_t, ctypes.c_void_p],
            None,
        )
        self._set(
            "glEnableVertexAttribArray",
            [ctypes.c_uint],
            None,
        )
        self._set(
            "glVertexAttribPointer",
            [
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.c_uint,
                ctypes.c_uint8,
                ctypes.c_int,
                ctypes.c_void_p,
            ],
            None,
        )
        self._set(
            "glRenderbufferStorageMultisample",
            [ctypes.c_uint, ctypes.c_int, ctypes.c_uint, ctypes.c_int, ctypes.c_int],
            None,
        )
        self._set(
            "glBlendFuncSeparate",
            [ctypes.c_uint] * 4,
            None,
        )
        self._set(
            "glBlendEquationSeparate",
            [ctypes.c_uint] * 2,
            None,
        )
        self._set(
            "glBlendColor",
            [ctypes.c_float] * 4,
            None,
        )
        self._set(
            "glUniformMatrix4fv",
            [ctypes.c_int, ctypes.c_int, ctypes.c_uint8, ctypes.c_void_p],
            None,
        )

    def __getattr__(self, name: str) -> Any:
        # _set 动态绑定 ctypes 函数；该回退只服务静态类型检查与显式查询。
        return getattr(self.library, name)

    def _set(self, name: str, argtypes: list[Any], restype: Any) -> None:
        function = getattr(self.library, name)
        function.argtypes = argtypes
        function.restype = restype
        setattr(self, name, function)

    def gen(self, name: str) -> int:
        function = getattr(self, name)
        handle = ctypes.c_uint(0)
        function(1, ctypes.byref(handle))
        return int(handle.value)

    def delete(self, name: str, handle: int) -> None:
        value = ctypes.c_uint(int(handle))
        getattr(self, name)(1, ctypes.byref(value))


def _load_library() -> _NativeLibrary:
    candidates = ("opengl32",) if sys.platform == "win32" else ("OpenGL", "GL")
    attempted: list[str] = []
    for candidate in candidates:
        names = [candidate]
        resolved = ctypes.util.find_library(candidate)
        if resolved is not None and resolved not in names:
            names.insert(0, resolved)
        for name in names:
            try:
                return _NativeLibrary(ctypes.CDLL(name))
            except (OSError, AttributeError):
                attempted.append(name)
    raise RuntimeError(
        "当前 OpenGL 动态库缺少 Stage post 所需入口"
        + (f"（已尝试 {', '.join(attempted)}）" if attempted else "")
    )


class StagePostNativeGl:
    """Stage post 与 HUD GL 协议的原生 OpenGL 实现。"""

    COMPILE_STATUS = 0x8B81
    LINK_STATUS = 0x8B82
    VERTEX_SHADER = 0x8B31
    FRAGMENT_SHADER = 0x8B30
    TEXTURE_2D = 0x0DE1
    TEXTURE_2D_ARRAY = 0x8C1A
    TEXTURE0 = 0x84C0
    FRAMEBUFFER = 0x8D40
    READ_FRAMEBUFFER = 0x8CA8
    DRAW_FRAMEBUFFER = 0x8CA9
    RENDERBUFFER = 0x8D41
    FRAMEBUFFER_COMPLETE = 0x8CD5
    COLOR_ATTACHMENT0 = 0x8CE0
    DEPTH_STENCIL_ATTACHMENT = 0x821A
    DEPTH_ATTACHMENT = 0x8D00
    DEPTH_STENCIL8 = 0x88F0
    DEPTH24_STENCIL8 = 0x88F0
    DEPTH_COMPONENT16 = 0x81A5
    RGBA8 = 0x8058
    RGBA16F = 0x881A
    RG8 = 0x822B
    R16F = 0x822D
    R32F = 0x822E
    RG32F = 0x8230
    RG = 0x8227
    RGBA = 0x1908
    UNSIGNED_BYTE = 0x1401
    LINEAR = 0x2601
    NEAREST = 0x2600
    CLAMP_TO_EDGE = 0x812F
    TEXTURE_MIN_FILTER = 0x2801
    TEXTURE_MAG_FILTER = 0x2800
    TEXTURE_WRAP_S = 0x2802
    TEXTURE_WRAP_T = 0x2803
    TEXTURE_COMPARE_MODE = 0x884C
    TEXTURE_COMPARE_FUNC = 0x884D
    COMPARE_REF_TO_TEXTURE = 0x884E
    LEQUAL = 0x0203
    BLEND = 0x0BE2
    CULL_FACE = 0x0B44
    DEPTH_TEST = 0x0B71
    SCISSOR_TEST = 0x0C11
    STENCIL_TEST = 0x0B90
    COLOR_BUFFER_BIT = 0x4000
    DEPTH_BUFFER_BIT = 0x0100
    COLOR_AND_DEPTH_BUFFER_BIT = 0x4100
    NONE = 0
    ONE = 1
    FUNC_ADD = 0x8006
    MAX = 0x8008
    TRIANGLES = 0x0004
    UNPACK_ALIGNMENT = 0x0CF5
    VIEWPORT = 0x0BA2
    COLOR = 0x1800
    DEPTH = 0x1801
    STENCIL = 0x1802

    def __init__(
        self,
        context: Any | None = None,
        *,
        library: _NativeLibrary | None = None,
    ) -> None:
        self.context = context
        self._gl = library or _load_library()
        self._version = self._read_version()

    def _read_version(self) -> tuple[int, int]:
        raw = self._gl.glGetString(0x1F02)
        if not raw:
            return (2, 0)
        text = raw.decode("ascii", errors="ignore")
        try:
            major, minor = text.split()[0].split(".", 1)
            return (int(major), int(minor.split(".", 1)[0]))
        except (ValueError, IndexError):
            return (2, 0)

    def get_extension(self, name: str) -> Any:
        # 桌面 OpenGL 3.0+ 核心已覆盖这两个 WebGL 扩展的可渲染/线性过滤能力。
        if name in {"EXT_color_buffer_float", "OES_texture_float_linear"}:
            return True if self._version >= (3, 0) else None
        return None

    def get_parameter(self, parameter: int) -> Any:
        if parameter == self.VIEWPORT:
            values = (ctypes.c_int * 4)()
            self._gl.glGetIntegerv(parameter, values)
            return tuple(int(value) for value in values)
        value = ctypes.c_int(0)
        self._gl.glGetIntegerv(parameter, ctypes.byref(value))
        return int(value.value)

    def pixel_store_i(self, parameter: int, value: int) -> None:
        self._gl.glPixelStorei(parameter, int(value))

    def create_program(self) -> int:
        return int(self._gl.glCreateProgram())

    def create_shader(self, kind: int) -> int:
        if kind == 1:
            kind = self.VERTEX_SHADER
        elif kind == 2:
            kind = self.FRAGMENT_SHADER
        return int(self._gl.glCreateShader(kind))

    def shader_source(self, shader: int, source: str) -> None:
        encoded = source.encode()
        pointer = ctypes.c_char_p(encoded)
        self._gl.glShaderSource(
            int(shader),
            1,
            ctypes.byref(pointer),
            None,
        )

    def compile_shader(self, shader: int) -> None:
        self._gl.glCompileShader(int(shader))

    def get_shader_parameter(self, shader: int, name: int) -> Any:
        if name == 4:
            name = self.COMPILE_STATUS
        value = ctypes.c_int(0)
        self._gl.glGetShaderiv(int(shader), name, ctypes.byref(value))
        return int(value.value)

    def get_shader_info_log(self, shader: int) -> str:
        length = ctypes.c_int(0)
        self._gl.glGetShaderiv(int(shader), 0x8B84, ctypes.byref(length))
        size = max(1, int(length.value))
        buffer = ctypes.create_string_buffer(size)
        self._gl.glGetShaderInfoLog(int(shader), size, None, buffer)
        return buffer.value.decode(errors="replace")

    def attach_shader(self, program: int, shader: int) -> None:
        self._gl.glAttachShader(int(program), int(shader))

    def link_program(self, program: int) -> None:
        self._gl.glLinkProgram(int(program))

    def get_program_parameter(self, program: int, name: int) -> Any:
        if name == 3:
            name = self.LINK_STATUS
        value = ctypes.c_int(0)
        self._gl.glGetProgramiv(int(program), name, ctypes.byref(value))
        return int(value.value)

    def get_program_info_log(self, program: int) -> str:
        length = ctypes.c_int(0)
        self._gl.glGetProgramiv(int(program), 0x8B84, ctypes.byref(length))
        size = max(1, int(length.value))
        buffer = ctypes.create_string_buffer(size)
        self._gl.glGetProgramInfoLog(int(program), size, None, buffer)
        return buffer.value.decode(errors="replace")

    def delete_program(self, program: int | None) -> None:
        if program:
            self._gl.glDeleteProgram(int(program))

    def delete_shader(self, shader: int | None) -> None:
        if shader:
            self._gl.glDeleteShader(int(shader))

    def use_program(self, program: int | None) -> None:
        self._gl.glUseProgram(raw_gl_handle(program))

    def get_uniform_location(self, program: int, name: str) -> int:
        return int(
            self._gl.glGetUniformLocation(
                raw_gl_handle(program),
                name.encode(),
            )
        )

    def get_attrib_location(self, program: int, name: str) -> int:
        return int(
            self._gl.glGetAttribLocation(
                raw_gl_handle(program),
                name.encode(),
            )
        )

    def uniform1i(self, location: int, value: int) -> None:
        if location is not None and int(location) >= 0:
            self._gl.glUniform1i(int(location), int(value))

    def uniform1f(self, location: int, value: float) -> None:
        if location is not None and int(location) >= 0:
            self._gl.glUniform1f(int(location), float(value))

    def uniform2f(self, location: int, first: float, second: float) -> None:
        if location is not None and int(location) >= 0:
            self._gl.glUniform2f(
                int(location),
                float(first),
                float(second),
            )

    def uniform4f(
        self,
        location: int,
        first: float,
        second: float,
        third: float,
        fourth: float,
    ) -> None:
        if location is not None and int(location) >= 0:
            self._gl.glUniform4f(
                int(location),
                float(first),
                float(second),
                float(third),
                float(fourth),
            )

    def uniform2fv(self, location: int, values: Any) -> None:
        self._uniform_array(location, values, 2, "glUniform2fv")

    def uniform4fv(
        self,
        location: int,
        values: Any,
        offset: int = 0,
        count: int | None = None,
    ) -> None:
        array = np.ascontiguousarray(values, dtype=np.float32).reshape(-1)
        if offset:
            array = array[int(offset) :]
        if count is not None:
            array = array[: int(count)]
        if location is not None and int(location) >= 0:
            self._gl.glUniform4fv(
                int(location),
                len(array) // 4,
                array.ctypes.data_as(ctypes.c_void_p),
            )

    def uniform_matrix_4fv(
        self,
        location: int,
        transpose: bool,
        values: Any,
    ) -> None:
        matrix = np.ascontiguousarray(values, dtype=np.float32)
        if matrix.shape != (4, 4):
            matrix = matrix.reshape(4, 4)
        if location is not None and int(location) >= 0:
            self._gl.glUniformMatrix4fv(
                int(location),
                1,
                int(bool(transpose)),
                matrix.ctypes.data_as(ctypes.c_void_p),
            )

    def uniform_1i(self, location: int, value: int) -> None:
        self.uniform1i(location, value)

    def uniform_1f(self, location: int, value: float) -> None:
        self.uniform1f(location, value)

    def uniform_2f(
        self,
        location: int,
        first: float,
        second: float,
    ) -> None:
        self.uniform2f(location, first, second)

    def uniform1fv(self, location: int, values: Any) -> None:
        self._uniform_array(location, values, 1, "glUniform1fv")

    def _uniform_array(
        self,
        location: int,
        values: Any,
        width: int,
        function: str,
    ) -> None:
        array = np.ascontiguousarray(values, dtype=np.float32).reshape(-1)
        if location is not None and int(location) >= 0:
            getattr(self._gl, function)(
                int(location),
                len(array) // width,
                array.ctypes.data_as(ctypes.c_void_p),
            )

    def create_texture(self) -> int:
        return self._gl.gen("glGenTextures")

    def delete_texture(self, texture: Any) -> None:
        self._gl.delete("glDeleteTextures", raw_gl_handle(texture))

    def active_texture(self, unit: int) -> None:
        self._gl.glActiveTexture(int(unit))

    def bind_texture(self, target: int, texture: Any) -> None:
        self._gl.glBindTexture(int(target), raw_gl_handle(texture))

    def tex_storage_2d(
        self,
        target: int,
        levels: int,
        internal_format: int,
        width: int,
        height: int,
    ) -> None:
        self._gl.glTexStorage2D(
            int(target),
            int(levels),
            int(internal_format),
            int(width),
            int(height),
        )

    def tex_storage_3d(
        self,
        target: int,
        levels: int,
        internal_format: int,
        width: int,
        height: int,
        depth: int,
    ) -> None:
        self._gl.glTexStorage3D(
            int(target),
            int(levels),
            int(internal_format),
            int(width),
            int(height),
            int(depth),
        )

    def tex_image_2d(
        self,
        target: int,
        level: int,
        internal_format: int,
        *values: Any,
    ) -> None:
        if len(values) == 5:
            width, height, pixel_format, pixel_type, data = values
            border = 0
        elif len(values) == 6:
            width, height, border, pixel_format, pixel_type, data = values
        else:
            raise TypeError("tex_image_2d 需要 5 或 6 个格式参数")
        payload, owner = _byte_buffer(data)
        self._gl.glTexImage2D(
            int(target),
            int(level),
            int(internal_format),
            int(width),
            int(height),
            int(border),
            int(pixel_format),
            int(pixel_type),
            payload,
        )
        del owner

    def tex_sub_image_2d(
        self,
        target: int,
        level: int,
        x: int,
        y: int,
        width: int,
        height: int,
        pixel_format: int,
        pixel_type: int,
        data: Any,
    ) -> None:
        payload, owner = _byte_buffer(data)
        self._gl.glTexSubImage2D(
            int(target),
            int(level),
            int(x),
            int(y),
            int(width),
            int(height),
            int(pixel_format),
            int(pixel_type),
            payload,
        )
        del owner

    def tex_parameter_i(self, target: int, parameter: int, value: int) -> None:
        self._gl.glTexParameteri(int(target), int(parameter), int(value))

    def tex_parameteri(self, target: int, parameter: int, value: int) -> None:
        self.tex_parameter_i(target, parameter, value)

    def create_framebuffer(self) -> int:
        return self._gl.gen("glGenFramebuffers")

    def delete_framebuffer(self, framebuffer: Any) -> None:
        self._gl.delete("glDeleteFramebuffers", raw_gl_handle(framebuffer))

    def bind_framebuffer(self, target: int, framebuffer: Any) -> None:
        self._gl.glBindFramebuffer(int(target), raw_gl_handle(framebuffer))

    def framebuffer_texture_2d(
        self,
        target: int,
        attachment: int,
        texture_target: int,
        texture: Any,
        level: int,
    ) -> None:
        self._gl.glFramebufferTexture2D(
            int(target),
            int(attachment),
            int(texture_target),
            raw_gl_handle(texture),
            int(level),
        )

    def framebuffer_renderbuffer(
        self,
        target: int,
        attachment: int,
        renderbuffer_target: int,
        renderbuffer: Any,
    ) -> None:
        self._gl.glFramebufferRenderbuffer(
            int(target),
            int(attachment),
            int(renderbuffer_target),
            raw_gl_handle(renderbuffer),
        )

    def check_framebuffer_status(self, target: int) -> int:
        return int(self._gl.glCheckFramebufferStatus(int(target)))

    def draw_buffers(self, values: Sequence[int]) -> None:
        array = (ctypes.c_uint * len(values))(*[int(value) for value in values])
        self._gl.glDrawBuffers(len(values), array)

    def read_buffer(self, value: int) -> None:
        self._gl.glReadBuffer(int(value))

    def blit_framebuffer(
        self,
        source_x0: int,
        source_y0: int,
        source_x1: int,
        source_y1: int,
        target_x0: int,
        target_y0: int,
        target_x1: int,
        target_y1: int,
        mask: int,
        filter_value: int,
    ) -> None:
        self._gl.glBlitFramebuffer(
            int(source_x0),
            int(source_y0),
            int(source_x1),
            int(source_y1),
            int(target_x0),
            int(target_y0),
            int(target_x1),
            int(target_y1),
            int(mask),
            int(filter_value),
        )

    def create_renderbuffer(self) -> int:
        return self._gl.gen("glGenRenderbuffers")

    def delete_renderbuffer(self, renderbuffer: Any) -> None:
        self._gl.delete("glDeleteRenderbuffers", raw_gl_handle(renderbuffer))

    def bind_renderbuffer(self, target: int, renderbuffer: Any) -> None:
        self._gl.glBindRenderbuffer(int(target), raw_gl_handle(renderbuffer))

    def renderbuffer_storage(
        self,
        target: int,
        internal_format: int,
        width: int,
        height: int,
    ) -> None:
        self._gl.glRenderbufferStorage(
            int(target),
            int(internal_format),
            int(width),
            int(height),
        )

    def renderbuffer_storage_multisample(
        self,
        target: int,
        samples: int,
        internal_format: int,
        width: int,
        height: int,
    ) -> None:
        self._gl.glRenderbufferStorageMultisample(
            int(target),
            int(samples),
            int(internal_format),
            int(width),
            int(height),
        )

    def create_buffer(self) -> int:
        return self._gl.gen("glGenBuffers")

    def delete_buffer(self, buffer: Any) -> None:
        self._gl.delete("glDeleteBuffers", raw_gl_handle(buffer))

    def bind_buffer(self, target: int, buffer: Any) -> None:
        self._gl.glBindBuffer(int(target), raw_gl_handle(buffer))

    def buffer_data(self, target: int, data: int | Any, usage: int) -> None:
        if isinstance(data, int):
            self._gl.glBufferData(int(target), int(data), None, int(usage))
            return
        payload, owner = _byte_buffer(data)
        size = (
            len(data)
            if isinstance(data, (bytes, bytearray, memoryview))
            else data.nbytes
        )
        self._gl.glBufferData(
            int(target),
            int(size),
            payload,
            int(usage),
        )
        del owner

    def buffer_sub_data(
        self,
        target: int,
        offset: int,
        data: Any,
        source_offset: int,
        length: int,
    ) -> None:
        values = np.ascontiguousarray(data).reshape(-1)
        selected = values[int(source_offset) : int(source_offset) + int(length)]
        payload, owner = _byte_buffer(selected)
        self._gl.glBufferSubData(
            int(target),
            int(offset),
            int(selected.nbytes),
            payload,
        )
        del owner

    def enable_vertex_attrib_array(self, index: int) -> None:
        self._gl.glEnableVertexAttribArray(int(index))

    def vertex_attrib_pointer(
        self,
        index: int,
        size: int,
        kind: int,
        normalized: bool,
        stride: int,
        offset: int,
    ) -> None:
        self._gl.glVertexAttribPointer(
            int(index),
            int(size),
            int(kind),
            int(bool(normalized)),
            int(stride),
            ctypes.c_void_p(int(offset)),
        )

    def create_sampler(self) -> int:
        return self._gl.gen("glGenSamplers")

    def delete_sampler(self, sampler: Any) -> None:
        self._gl.delete("glDeleteSamplers", raw_gl_handle(sampler))

    def sampler_parameter_i(self, sampler: Any, parameter: int, value: int) -> None:
        self._gl.glSamplerParameteri(
            raw_gl_handle(sampler),
            int(parameter),
            int(value),
        )

    def bind_sampler(self, unit: int, sampler: Any) -> None:
        self._gl.glBindSampler(int(unit), raw_gl_handle(sampler))

    def create_vertex_array(self) -> int:
        return self._gl.gen("glGenVertexArrays")

    def delete_vertex_array(self, vertex_array: Any) -> None:
        self._gl.delete("glDeleteVertexArrays", raw_gl_handle(vertex_array))

    def bind_vertex_array(self, vertex_array: Any) -> None:
        self._gl.glBindVertexArray(raw_gl_handle(vertex_array))

    def enable(self, capability: int) -> None:
        self._gl.glEnable(int(capability))

    def disable(self, capability: int) -> None:
        self._gl.glDisable(int(capability))

    def is_enabled(self, capability: int) -> bool:
        return bool(self._gl.glIsEnabled(int(capability)))

    def depth_mask(self, enabled: bool) -> None:
        self._gl.glDepthMask(int(bool(enabled)))

    def color_mask(self, red: bool, green: bool, blue: bool, alpha: bool) -> None:
        self._gl.glColorMask(int(red), int(green), int(blue), int(alpha))

    def blend_func(self, source: int, destination: int) -> None:
        self._gl.glBlendFunc(int(source), int(destination))

    def blend_func_separate(
        self,
        source_rgb: int,
        destination_rgb: int,
        source_alpha: int,
        destination_alpha: int,
    ) -> None:
        self._gl.glBlendFuncSeparate(
            int(source_rgb),
            int(destination_rgb),
            int(source_alpha),
            int(destination_alpha),
        )

    def blend_equation(self, mode: int) -> None:
        self._gl.glBlendEquation(int(mode))

    def blend_equation_separate(self, mode_rgb: int, mode_alpha: int) -> None:
        self._gl.glBlendEquationSeparate(int(mode_rgb), int(mode_alpha))

    def blend_color(
        self,
        red: float,
        green: float,
        blue: float,
        alpha: float,
    ) -> None:
        self._gl.glBlendColor(float(red), float(green), float(blue), float(alpha))

    def clear(self, mask: int) -> None:
        self._gl.glClear(int(mask))

    def clear_color(self, red: float, green: float, blue: float, alpha: float) -> None:
        self._gl.glClearColor(red, green, blue, alpha)

    def clear_depth(self, value: float) -> None:
        self._gl.glClearDepth(float(value))

    def viewport(self, x: int, y: int, width: int, height: int) -> None:
        self._gl.glViewport(int(x), int(y), int(width), int(height))

    def scissor(self, x: int, y: int, width: int, height: int) -> None:
        self._gl.glScissor(int(x), int(y), int(width), int(height))

    def draw_arrays(self, mode: int, first: int, count: int) -> None:
        self._gl.glDrawArrays(int(mode), int(first), int(count))

    def is_context_lost(self) -> bool:
        return False

    def polygon_offset(self, slope: float, bias: float) -> None:
        self._gl.glPolygonOffset(float(slope), float(bias))

    def clear_buffer_fv(
        self,
        buffer: int,
        draw_buffer: int,
        values: Any,
    ) -> None:
        array = np.ascontiguousarray(values, dtype=np.float32)
        self._gl.glClearBufferfv(
            int(buffer),
            int(draw_buffer),
            array.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        )

    # shadow/rim 扩展按 WebGL camelCase 调用同一批方法；统一 camel/snake 名称。
    def getExtension(self, name: str) -> Any:
        return self.get_extension(name)

    def getParameter(self, parameter: int) -> Any:
        return self.get_parameter(parameter)

    def createTexture(self) -> int:
        return self.create_texture()

    def deleteTexture(self, texture: Any) -> None:
        self.delete_texture(texture)

    def activeTexture(self, unit: int) -> None:
        self.active_texture(unit)

    def bindTexture(self, target: int, texture: Any) -> None:
        self.bind_texture(target, texture)

    def texStorage2D(
        self,
        target: int,
        levels: int,
        internal_format: int,
        width: int,
        height: int,
    ) -> None:
        self.tex_storage_2d(target, levels, internal_format, width, height)

    def texStorage3D(
        self,
        target: int,
        levels: int,
        internal_format: int,
        width: int,
        height: int,
        depth: int,
    ) -> None:
        self.tex_storage_3d(
            target,
            levels,
            internal_format,
            width,
            height,
            depth,
        )

    def texParameteri(self, target: int, parameter: int, value: int) -> None:
        self.tex_parameter_i(target, parameter, value)

    def createFramebuffer(self) -> int:
        return self.create_framebuffer()

    def deleteFramebuffer(self, framebuffer: Any) -> None:
        self.delete_framebuffer(framebuffer)

    def bindFramebuffer(self, target: int, framebuffer: Any) -> None:
        self.bind_framebuffer(target, framebuffer)

    def framebufferTexture2D(
        self,
        target: int,
        attachment: int,
        texture_target: int,
        texture: Any,
        level: int,
    ) -> None:
        self.framebuffer_texture_2d(
            target,
            attachment,
            texture_target,
            texture,
            level,
        )

    def checkFramebufferStatus(self, target: int) -> int:
        return self.check_framebuffer_status(target)

    def drawBuffers(self, values: Sequence[int]) -> None:
        self.draw_buffers(values)

    def readBuffer(self, value: int) -> None:
        self.read_buffer(value)

    def createVertexArray(self) -> int:
        return self.create_vertex_array()

    def deleteVertexArray(self, value: Any) -> None:
        self.delete_vertex_array(value)

    def bindVertexArray(self, value: Any) -> None:
        self.bind_vertex_array(value)

    def useProgram(self, program: Any) -> None:
        self.use_program(program)

    def createProgram(self) -> int:
        return self.create_program()

    def getUniformLocation(self, program: Any, name: str) -> int:
        return self.get_uniform_location(raw_gl_handle(program), name)

    def clearColor(self, red: float, green: float, blue: float, alpha: float) -> None:
        self.clear_color(red, green, blue, alpha)

    def clearDepth(self, value: float) -> None:
        self.clear_depth(value)

    def depthMask(self, enabled: bool) -> None:
        self.depth_mask(enabled)

    def colorMask(self, red: bool, green: bool, blue: bool, alpha: bool) -> None:
        self.color_mask(red, green, blue, alpha)

    def blendFunc(self, source: int, destination: int) -> None:
        self.blend_func(source, destination)

    def clearBufferfv(self, buffer: int, draw_buffer: int, values: Any) -> None:
        self.clear_buffer_fv(buffer, draw_buffer, values)

    def polygonOffset(self, slope: float, bias: float) -> None:
        self.polygon_offset(slope, bias)

    def copyTexSubImage3D(
        self,
        target: int,
        level: int,
        x_offset: int,
        y_offset: int,
        z_offset: int,
        x: int,
        y: int,
        width: int,
        height: int,
    ) -> None:
        self._gl.glCopyTexSubImage3D(
            int(target),
            int(level),
            int(x_offset),
            int(y_offset),
            int(z_offset),
            int(x),
            int(y),
            int(width),
            int(height),
        )


def _byte_buffer(data: Any) -> tuple[Any, Any]:
    if data is None:
        return None, None
    if isinstance(data, np.ndarray):
        array = np.ascontiguousarray(data)
        return array.ctypes.data_as(ctypes.c_void_p), array
    if isinstance(data, (bytes, bytearray, memoryview)):
        raw = bytes(data)
        buffer = ctypes.create_string_buffer(raw)
        return ctypes.cast(buffer, ctypes.c_void_p), buffer
    raise TypeError("Stage post texture data 必须是 bytes 或 ndarray")


def create_stage_post_gl(context: Any | None = None) -> StagePostNativeGl:
    return StagePostNativeGl(context)


__all__ = [
    "StagePostNativeGl",
    "create_stage_post_gl",
    "raw_gl_handle",
]
