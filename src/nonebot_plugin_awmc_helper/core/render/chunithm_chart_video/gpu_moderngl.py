"""把已移植的 WebGL 风格 GPU 协议适配到 ModernGL。

上游 ``gpu/deviceState.ts``、``uniforms.ts``、``meshBinding.ts`` 与
``samplers.ts`` 都直接接收 WebGL2 对象。这里只承担 API 形状与句柄翻译；
状态校验、uniform 类型分发、mesh 拆分规则、sampler 缓存均仍由对应 GPU
模块执行。
"""

from __future__ import annotations

import sys
import ctypes
import ctypes.util
from typing import Any
from functools import lru_cache
from dataclasses import dataclass
from collections.abc import Callable

import numpy as np

from .errors import ChartVideoEnvironmentError


def _gl_library_candidates() -> tuple[str, ...]:
    if sys.platform == "win32":
        return ("opengl32",)
    if sys.platform == "darwin":
        return ("OpenGL",)
    return ("OpenGL", "GL")


@dataclass(frozen=True, slots=True)
class NativeGLOps:
    """ModernGL 未公开的必要原生 OpenGL 调用。"""

    color_mask: Callable[[bool, bool, bool, bool], None]
    blend_color: Callable[[float, float, float, float], None]
    sampler_parameter_i: Callable[[int, int, int], None]
    sampler_parameter_f: Callable[[int, int, float], None]
    bind_vertex_array: Callable[[int], None]
    bind_buffer: Callable[[int, int], None]
    vertex_attrib_pointer: Callable[[int, int, int, bool, int, int], None]
    enable_vertex_attrib_array: Callable[[int], None]


@lru_cache(maxsize=1)
def _load_native_gl() -> NativeGLOps:
    """加载 colorMask、blendColor 与 sampler 参数入口，供真实 GL 路径使用。"""

    attempted: list[str] = []
    for candidate in _gl_library_candidates():
        names = [candidate]
        resolved = ctypes.util.find_library(candidate)
        if resolved is not None and resolved not in names:
            names.insert(0, resolved)
        for name in names:
            try:
                library = ctypes.CDLL(name)
            except OSError:
                attempted.append(name)
                continue
            try:
                color_mask = library.glColorMask
                blend_color = library.glBlendColor
                sampler_parameter_i = library.glSamplerParameteri
                sampler_parameter_f = library.glSamplerParameterf
                bind_vertex_array = library.glBindVertexArray
                bind_buffer = library.glBindBuffer
                vertex_attrib_pointer = library.glVertexAttribPointer
                enable_vertex_attrib_array = library.glEnableVertexAttribArray
            except AttributeError:
                attempted.append(name)
                continue
            color_mask.argtypes = [ctypes.c_uint8] * 4
            color_mask.restype = None
            blend_color.argtypes = [ctypes.c_float] * 4
            blend_color.restype = None
            sampler_parameter_i.argtypes = [
                ctypes.c_uint,
                ctypes.c_uint,
                ctypes.c_int,
            ]
            sampler_parameter_i.restype = None
            sampler_parameter_f.argtypes = [
                ctypes.c_uint,
                ctypes.c_uint,
                ctypes.c_float,
            ]
            sampler_parameter_f.restype = None
            bind_vertex_array.argtypes = [ctypes.c_uint]
            bind_vertex_array.restype = None
            bind_buffer.argtypes = [ctypes.c_uint, ctypes.c_uint]
            bind_buffer.restype = None
            vertex_attrib_pointer.argtypes = [
                ctypes.c_uint,
                ctypes.c_int,
                ctypes.c_uint,
                ctypes.c_uint8,
                ctypes.c_int,
                ctypes.c_void_p,
            ]
            vertex_attrib_pointer.restype = None
            enable_vertex_attrib_array.argtypes = [ctypes.c_uint]
            enable_vertex_attrib_array.restype = None

            def set_color_mask(red: bool, green: bool, blue: bool, alpha: bool) -> None:
                color_mask(int(red), int(green), int(blue), int(alpha))

            def set_blend_color(
                red: float,
                green: float,
                blue: float,
                alpha: float,
            ) -> None:
                blend_color(red, green, blue, alpha)

            def bind_array_vertex_array(vertex_array: int) -> None:
                bind_vertex_array(vertex_array)

            def bind_gl_buffer(target: int, buffer: int) -> None:
                bind_buffer(target, buffer)

            def set_vertex_attrib_pointer(
                index: int,
                size: int,
                kind: int,
                normalized: bool,
                stride: int,
                offset: int,
            ) -> None:
                vertex_attrib_pointer(
                    index,
                    size,
                    kind,
                    int(normalized),
                    stride,
                    ctypes.c_void_p(offset),
                )

            def enable_attribute(index: int) -> None:
                enable_vertex_attrib_array(index)

            return NativeGLOps(
                color_mask=set_color_mask,
                blend_color=set_blend_color,
                sampler_parameter_i=lambda handle, parameter, value: (
                    sampler_parameter_i(handle, parameter, value)
                ),
                sampler_parameter_f=lambda handle, parameter, value: (
                    sampler_parameter_f(handle, parameter, value)
                ),
                bind_vertex_array=bind_array_vertex_array,
                bind_buffer=bind_gl_buffer,
                vertex_attrib_pointer=set_vertex_attrib_pointer,
                enable_vertex_attrib_array=enable_attribute,
            )
    raise ChartVideoEnvironmentError(
        "当前 OpenGL 动态库缺少 GPU renderer 所需入口"
        + (f"（已尝试 {', '.join(attempted)}）" if attempted else "")
    )


class _NativeHolder:
    def __init__(self, operations: NativeGLOps | None) -> None:
        self._operations = operations

    def get(self) -> NativeGLOps:
        if self._operations is None:
            self._operations = _load_native_gl()
        return self._operations


class ModernglDeviceTarget:
    """``gpu/deviceState.ts::DeviceStateTarget`` 的 ModernGL 适配器。"""

    DEPTH_TEST: int = 0x0B71
    BLEND: int = 0x0BE2
    CULL_FACE: int = 0x0B44
    CCW: int = 0x0901
    BACK: int = 0x0405
    FRONT: int = 0x0404
    NEVER: int = 0x0200
    LESS: int = 0x0201
    EQUAL: int = 0x0202
    LEQUAL: int = 0x0203
    GREATER: int = 0x0204
    NOTEQUAL: int = 0x0205
    GEQUAL: int = 0x0206
    ALWAYS: int = 0x0207
    ZERO: int = 0
    ONE: int = 1
    SRC_COLOR: int = 0x0300
    ONE_MINUS_SRC_COLOR: int = 0x0301
    SRC_ALPHA: int = 0x0302
    ONE_MINUS_SRC_ALPHA: int = 0x0303
    DST_ALPHA: int = 0x0304
    ONE_MINUS_DST_ALPHA: int = 0x0305
    DST_COLOR: int = 0x0306
    ONE_MINUS_DST_COLOR: int = 0x0307
    SRC_ALPHA_SATURATE: int = 0x0308
    FUNC_ADD: int = 0x8006
    FUNC_SUBTRACT: int = 0x800A
    FUNC_REVERSE_SUBTRACT: int = 0x800B
    MIN: int = 0x8007
    MAX: int = 0x8008

    def __init__(
        self,
        context: Any,
        framebuffer: Any,
        *,
        native_gl: NativeGLOps | None = None,
        _native: _NativeHolder | None = None,
    ) -> None:
        self._ctx = context
        self._fbo = framebuffer
        self._native = _native or _NativeHolder(native_gl)

    def enable(self, capability: int) -> None:
        self._ctx.enable(capability)

    def disable(self, capability: int) -> None:
        self._ctx.disable(capability)

    def depth_mask(self, flag: bool) -> None:
        self._fbo.depth_mask = bool(flag)

    def depth_func(self, function: int) -> None:
        mappings = {
            self.NEVER: "never",
            self.LESS: "<",
            self.EQUAL: "==",
            self.LEQUAL: "<=",
            self.GREATER: ">",
            self.NOTEQUAL: "!=",
            self.GEQUAL: ">=",
            self.ALWAYS: "always",
        }
        try:
            name = mappings[function]
        except KeyError as exc:
            raise ValueError(f"不支持的 depthFunc enum {function}") from exc
        setattr(getattr(self._ctx, "mglo", self._ctx), "depth_func", name)

    def blend_func_separate(
        self,
        source_rgb: int,
        destination_rgb: int,
        source_alpha: int,
        destination_alpha: int,
    ) -> None:
        self._ctx.blend_func = (
            int(source_rgb),
            int(destination_rgb),
            int(source_alpha),
            int(destination_alpha),
        )

    def blend_equation_separate(self, mode_rgb: int, mode_alpha: int) -> None:
        self._ctx.blend_equation = (int(mode_rgb), int(mode_alpha))

    def blend_color(
        self,
        red: float,
        green: float,
        blue: float,
        alpha: float,
    ) -> None:
        self._native.get().blend_color(
            float(red),
            float(green),
            float(blue),
            float(alpha),
        )

    def front_face(self, mode: int) -> None:
        if mode == self.CCW:
            self._ctx.front_face = "ccw"
            return
        if mode == 0x0900:
            self._ctx.front_face = "cw"
            return
        raise ValueError(f"不支持的 frontFace enum {mode}")

    def cull_face(self, mode: int) -> None:
        if mode == self.BACK:
            self._ctx.cull_face = "back"
            return
        if mode == self.FRONT:
            self._ctx.cull_face = "front"
            return
        raise ValueError(f"不支持的 cullFace enum {mode}")

    def color_mask(
        self,
        red: bool,
        green: bool,
        blue: bool,
        alpha: bool,
    ) -> None:
        values = (bool(red), bool(green), bool(blue), bool(alpha))
        self._native.get().color_mask(*values)
        # 同步 ModernGL 缓存，防止其 clear/render 路径按旧值把原生 glColorMask 覆盖。
        self._fbo.color_mask = values

    def uniform1f(self, location: Any, value: float) -> None:
        if location is not None:
            location.value = float(value)

    def uniform1i(self, location: Any, value: int) -> None:
        if location is not None:
            location.value = int(value)


class ModernglUniformTarget:
    """同时实现 packed uniform 与 texture/sampler slot 两个 GL 协议。"""

    FLOAT: int = 0x1406
    INT: int = 0x1404
    BOOL: int = 0x8B56
    TEXTURE_2D: int = 0x0DE1
    TEXTURE0: int = 0x84C0

    def __init__(self, context: Any) -> None:
        self._ctx = context
        self._active_unit = 0

    def get_uniform_location(self, program: Any, name: str) -> Any | None:
        return program.get(name, None)

    def uniform1f(self, location: Any | None, value: float) -> None:
        if location is not None:
            location.value = float(value)

    def uniform1i(self, location: Any | None, value: int) -> None:
        if location is not None:
            location.value = int(value)

    def uniform1fv(self, location: Any | None, value: Any) -> None:
        if location is not None:
            location.write(np.asarray(value, dtype="f4").tobytes())

    def uniform2fv(self, location: Any | None, value: Any) -> None:
        if location is not None:
            location.write(np.asarray(value, dtype="f4").tobytes())

    def uniform3fv(self, location: Any | None, value: Any) -> None:
        if location is not None:
            location.write(np.asarray(value, dtype="f4").tobytes())

    def uniform4fv(self, location: Any | None, value: Any) -> None:
        if location is not None:
            location.write(np.asarray(value, dtype="f4").tobytes())

    def uniform_matrix4fv(
        self,
        location: Any | None,
        transpose: bool,
        value: Any,
    ) -> None:
        if location is None:
            return
        matrix = np.asarray(value, dtype="f4")
        if matrix.shape != (4, 4):
            raise ValueError("mat4 uniform 必须是 4x4 矩阵")
        if transpose:
            matrix = matrix.T
        location.write(np.ascontiguousarray(matrix).tobytes())

    def active_texture(self, unit: int) -> None:
        self._active_unit = int(unit) - self.TEXTURE0

    def bind_texture(self, target: int, texture: Any | None) -> None:
        if target != self.TEXTURE_2D:
            raise ValueError(f"不支持的 texture target {target}")
        if texture is not None:
            texture.use(self._active_unit)

    def bind_sampler(self, unit: int, sampler: Any | None) -> None:
        if sampler is None:
            self._ctx.clear_samplers(int(unit), int(unit) + 1)
            return
        sampler.use(int(unit))


class ModernglBuffer:
    """由 ``bindMesh`` 生命周期清单持有并释放的 GL buffer 句柄。"""

    def __init__(self, context: Any, index_element_size: int) -> None:
        self._buffer = context.buffer(reserve=1)
        self.index_element_size = index_element_size
        self._released = False

    def write(self, data: Any) -> None:
        if self._released:
            raise RuntimeError("mesh buffer 已释放")
        raw = bytes(data)
        self._buffer.orphan(len(raw))
        self._buffer.write(raw)

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        self._buffer.release()


class ModernglVertexArray:
    """ModernGL 不能先建空 VAO 后补位，因此按 WebGL 调用序列延迟定型。"""

    def __init__(
        self,
        target: "ModernglMeshTarget",
        program: Any,
    ) -> None:
        self._target = target
        self._program = program
        self._attributes: list[
            tuple[
                int,
                int,
                int,
                bool,
                int,
                int,
                ModernglBuffer,
            ]
        ] = []
        self._index_buffer: ModernglBuffer | None = None
        self._vao: Any | None = None
        self._released = False

    def add_attribute(
        self,
        index: int,
        size: int,
        kind: int,
        normalized: bool,
        stride: int,
        offset: int,
        buffer: ModernglBuffer,
    ) -> None:
        if self._vao is not None:
            raise RuntimeError("VAO 已定型，不能追加属性")
        self._attributes.append((index, size, kind, normalized, stride, offset, buffer))

    def set_index_buffer(self, buffer: ModernglBuffer) -> None:
        if self._vao is not None:
            raise RuntimeError("VAO 已定型，不能替换 index buffer")
        self._index_buffer = buffer

    def _finalize(self) -> Any:
        if self._released:
            raise RuntimeError("mesh VAO 已释放")
        if self._vao is not None:
            return self._vao
        if self._index_buffer is None:
            raise RuntimeError("mesh VAO 缺少 index buffer")
        vao = self._target.ctx.vertex_array(
            self._program,
            [],
            index_buffer=self._index_buffer._buffer,
            index_element_size=self._index_buffer.index_element_size,
        )
        native = self._target._native.get()
        native.bind_vertex_array(int(vao.glo))
        for (
            index,
            size,
            kind,
            normalized,
            stride,
            offset,
            buffer,
        ) in self._attributes:
            # ModernGL 的 VertexArray.bind 不接受 f 类同时 normalize=True；
            # normalized RGBA8 需按上游走原生 glVertexAttribPointer。
            native.bind_buffer(
                self._target.ARRAY_BUFFER,
                int(buffer._buffer.glo),
            )
            native.vertex_attrib_pointer(
                index,
                size,
                kind,
                normalized,
                stride,
                offset,
            )
            native.enable_vertex_attrib_array(index)
        self._vao = vao
        return vao

    def render(
        self,
        mode: int,
        vertices: int | None = None,
        instances: int = 1,
    ) -> None:
        self._finalize().render(
            mode,
            vertices=vertices,
            instances=instances,
        )

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        if self._vao is not None:
            self._vao.release()
            self._vao = None


class ModernglMeshTarget:
    """``gpu/meshBinding.ts::MeshTarget`` 的 ModernGL 适配器。"""

    FLOAT: int = 0x1406
    UNSIGNED_BYTE: int = 0x1401
    UNSIGNED_SHORT: int = 0x1403
    UNSIGNED_INT: int = 0x1405
    ARRAY_BUFFER: int = 0x8892
    ELEMENT_ARRAY_BUFFER: int = 0x8893
    STATIC_DRAW: int = 0x88E4

    def __init__(
        self,
        context: Any,
        program: Any,
        *,
        index_element_size: int,
        native_gl: NativeGLOps | None = None,
        _native: _NativeHolder | None = None,
    ) -> None:
        if index_element_size not in {2, 4}:
            raise ValueError("index element size 必须是 2 或 4")
        self.ctx = context
        self._program = program
        self._index_element_size = index_element_size
        self._native = _native or _NativeHolder(native_gl)
        self._current_vertex_array: ModernglVertexArray | None = None
        self._current_vertex_buffer: ModernglBuffer | None = None

    def create_buffer(self) -> ModernglBuffer:
        return ModernglBuffer(self.ctx, self._index_element_size)

    def create_vertex_array(self) -> ModernglVertexArray:
        return ModernglVertexArray(self, self._program)

    def bind_buffer(self, target: int, buffer: ModernglBuffer | None) -> None:
        if target == self.ARRAY_BUFFER:
            self._current_vertex_buffer = buffer
            return
        if target == self.ELEMENT_ARRAY_BUFFER:
            if buffer is not None and self._current_vertex_array is not None:
                self._current_vertex_array.set_index_buffer(buffer)
            return
        raise ValueError(f"不支持的 buffer target {target}")

    def buffer_data(self, target: int, data: Any, usage: int) -> None:
        if target == self.ARRAY_BUFFER:
            if self._current_vertex_buffer is None:
                raise RuntimeError("没有绑定的 vertex buffer")
            self._current_vertex_buffer.write(data)
            return
        if target == self.ELEMENT_ARRAY_BUFFER:
            if self._current_vertex_array is None:
                raise RuntimeError("index buffer 写入前必须先绑定 VAO")
            index_buffer = self._current_vertex_array._index_buffer
            if index_buffer is None:
                raise RuntimeError("没有绑定的 index buffer")
            index_buffer.write(data)
            return
        raise ValueError(f"不支持的 buffer target {target}")

    def bind_vertex_array(self, vao: ModernglVertexArray | None) -> None:
        self._current_vertex_array = vao

    def vertex_attrib_pointer(
        self,
        index: int,
        size: int,
        type: int,
        normalized: bool,
        stride: int,
        offset: int,
    ) -> None:
        if self._current_vertex_array is None:
            raise RuntimeError("没有绑定的 VAO")
        if self._current_vertex_buffer is None:
            raise RuntimeError("没有绑定的 vertex buffer")
        self._current_vertex_array.add_attribute(
            index,
            size,
            type,
            normalized,
            stride,
            offset,
            self._current_vertex_buffer,
        )

    def enable_vertex_attrib_array(self, index: int) -> None:
        if index < 0:
            raise ValueError("attribute location 必须非负")


class _AnisotropyExtension:
    TEXTURE_MAX_ANISOTROPY_EXT = 0x84FE
    MAX_TEXTURE_MAX_ANISOTROPY_EXT = 0x84FF


class ModernglSamplerTarget:
    """``gpu/samplers.ts`` 的 GL sampler object 适配器。"""

    REPEAT: int = 0x2901
    MIRRORED_REPEAT: int = 0x8370
    CLAMP_TO_EDGE: int = 0x812F
    NEAREST: int = 0x2600
    LINEAR: int = 0x2601
    NEAREST_MIPMAP_NEAREST: int = 0x2700
    NEAREST_MIPMAP_LINEAR: int = 0x2702
    LINEAR_MIPMAP_NEAREST: int = 0x2701
    LINEAR_MIPMAP_LINEAR: int = 0x2703
    TEXTURE_WRAP_S: int = 0x2802
    TEXTURE_WRAP_T: int = 0x2803
    TEXTURE_MIN_FILTER: int = 0x2801
    TEXTURE_MAG_FILTER: int = 0x2800

    def __init__(
        self,
        context: Any,
        *,
        native_gl: NativeGLOps | None = None,
        _native: _NativeHolder | None = None,
    ) -> None:
        self._ctx = context
        self._native = _native or _NativeHolder(native_gl)
        try:
            maximum = float(context.max_anisotropy)
        except (AttributeError, TypeError, ValueError):
            maximum = 0.0
        self._maximum_anisotropy = maximum
        self._extension = _AnisotropyExtension() if maximum > 0 else None

    def get_extension(self, name: str) -> Any | None:
        if name == "EXT_texture_filter_anisotropic":
            return self._extension
        return None

    def get_parameter(self, name: int) -> Any:
        if name != _AnisotropyExtension.MAX_TEXTURE_MAX_ANISOTROPY_EXT:
            raise ValueError(f"不支持的 sampler parameter {name}")
        return self._maximum_anisotropy

    def create_sampler(self) -> Any:
        return self._ctx.sampler()

    @staticmethod
    def _handle(sampler: Any) -> int:
        handle = getattr(sampler, "_glo", None)
        if type(handle) is not int or handle <= 0:
            raise ChartVideoEnvironmentError("无法取得 OpenGL sampler 句柄")
        return handle

    def sampler_parameteri(self, sampler: Any, name: int, value: int) -> None:
        self._native.get().sampler_parameter_i(
            self._handle(sampler),
            int(name),
            int(value),
        )

    def sampler_parameterf(self, sampler: Any, name: int, value: float) -> None:
        self._native.get().sampler_parameter_f(
            self._handle(sampler),
            int(name),
            float(value),
        )

    def delete_sampler(self, sampler: Any) -> None:
        sampler.release()


class ModernglGpuRuntime:
    """一个主 renderer context 共用的 GPU 协议对象组。"""

    def __init__(
        self,
        context: Any,
        framebuffer: Any,
        *,
        native_gl: NativeGLOps | None = None,
    ) -> None:
        self.context = context
        self.framebuffer = framebuffer
        self._native = _NativeHolder(native_gl)
        self.device = ModernglDeviceTarget(
            context,
            framebuffer,
            _native=self._native,
        )
        self.uniform = ModernglUniformTarget(context)
        self.sampler = ModernglSamplerTarget(context, _native=self._native)

    def mesh_target(
        self,
        program: Any,
        *,
        index_element_size: int,
    ) -> ModernglMeshTarget:
        return ModernglMeshTarget(
            self.context,
            program,
            index_element_size=index_element_size,
            _native=self._native,
        )


__all__ = [
    "ModernglBuffer",
    "ModernglDeviceTarget",
    "ModernglGpuRuntime",
    "ModernglMeshTarget",
    "ModernglSamplerTarget",
    "ModernglUniformTarget",
    "ModernglVertexArray",
    "NativeGLOps",
]
