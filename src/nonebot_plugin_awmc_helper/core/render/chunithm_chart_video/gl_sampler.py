"""补齐 ModernGL 公开 sampler API 缺少的 OpenGL 地址模式。

ModernGL 的 ``Sampler.repeat_x/repeat_y`` 只能表示 repeat 与 clamp，
无法表达参考渲染器使用的 ``GL_MIRRORED_REPEAT``。sampler 创建后通过其
真实 OpenGL 句柄调用 ``glSamplerParameteri``，仍由 GPU 执行原生镜像寻址，
不在 shader 中重写 UV，因此边界、负坐标、双轴和 mip 过滤均保持 GL 语义。
"""

from __future__ import annotations

import sys
import ctypes
import ctypes.util
from typing import Any
from functools import lru_cache

from .errors import ChartVideoEnvironmentError

GL_TEXTURE_WRAP_S = 0x2802
GL_TEXTURE_WRAP_T = 0x2803
GL_REPEAT = 0x2901
GL_MIRRORED_REPEAT = 0x8370
GL_CLAMP_TO_EDGE = 0x812F

GL_ADDRESS_MODES = {
    1: GL_REPEAT,
    2: GL_MIRRORED_REPEAT,
    3: GL_CLAMP_TO_EDGE,
}


def _library_candidates() -> tuple[str, ...]:
    if sys.platform == "win32":
        return ("opengl32",)
    if sys.platform == "darwin":
        return ("OpenGL",)
    return ("OpenGL", "GL")


@lru_cache(maxsize=1)
def _gl_sampler_parameter_i():
    """返回当前平台的 ``glSamplerParameteri``，并保留动态库的生命周期。"""

    loaded: list[str] = []
    for candidate in _library_candidates():
        names = [candidate]
        resolved = ctypes.util.find_library(candidate)
        if resolved is not None and resolved not in names:
            names.insert(0, resolved)
        for name in names:
            try:
                library = ctypes.CDLL(name)
                function = library.glSamplerParameteri
            except (OSError, AttributeError):
                loaded.append(name)
                continue
            function.argtypes = [
                ctypes.c_uint,
                ctypes.c_uint,
                ctypes.c_int,
            ]
            function.restype = None
            # 返回库对象，避免仅留函数指针时动态库被提前卸载。
            return library, function
    raise ChartVideoEnvironmentError(
        "当前 OpenGL 动态库无法设置 GL_MIRRORED_REPEAT sampler"
        + (f"（已尝试 {', '.join(loaded)}）" if loaded else "")
    )


def _gl_sampler_parameter_i_function():
    """供轻量契约测试替换底层 GL 调用；生产路径返回真实函数。"""

    _library, function = _gl_sampler_parameter_i()
    return function


def apply_sampler_address_modes(
    sampler: Any,
    *,
    address_u: int,
    address_v: int,
) -> None:
    """按参考 sampler 状态设置 native OpenGL 地址模式。

    ModernGL 已正确设置 repeat/clamp 的组合不触碰；只要任一轴为 mirrored
    repeat，就同时用 raw GL 固定两轴，保证创建 sampler 时的布尔 repeat
    不会覆盖其中一轴的镜像语义。
    """

    if address_u not in GL_ADDRESS_MODES or address_v not in GL_ADDRESS_MODES:
        raise ValueError(f"不支持的 sampler 地址模式：{address_u}/{address_v}")
    if 2 not in (address_u, address_v):
        return
    handle = getattr(sampler, "_glo", None)
    if type(handle) is not int or handle <= 0:
        raise ChartVideoEnvironmentError("无法取得 OpenGL sampler 句柄")
    parameter_i = _gl_sampler_parameter_i_function()
    parameter_i(handle, GL_TEXTURE_WRAP_S, GL_ADDRESS_MODES[address_u])
    parameter_i(handle, GL_TEXTURE_WRAP_T, GL_ADDRESS_MODES[address_v])


__all__ = [
    "GL_ADDRESS_MODES",
    "GL_CLAMP_TO_EDGE",
    "GL_MIRRORED_REPEAT",
    "GL_REPEAT",
    "GL_TEXTURE_WRAP_S",
    "GL_TEXTURE_WRAP_T",
    "apply_sampler_address_modes",
]
