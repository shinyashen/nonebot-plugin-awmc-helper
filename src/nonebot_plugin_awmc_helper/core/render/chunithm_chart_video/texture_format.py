"""落雪 ``assets/textureFormat.ts`` 的纹理档选择语义。"""

from __future__ import annotations

import re
import platform
from typing import Any, Literal, Protocol, cast
from dataclasses import dataclass

TextureTarget = Literal["bc", "astc", "etc2", "rgba8"]
_MOBILE_RE = re.compile(r"Android|iPhone|iPad|Mobile", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class DeviceSignals:
    s3tc: bool
    astc: bool
    etc2: bool
    mobile: bool
    device_memory_gb: float | None
    max_texture_size: int


@dataclass(frozen=True, slots=True)
class TextureChoice:
    target: TextureTarget
    drop_top_mip: bool
    compare: bool


@dataclass(frozen=True, slots=True)
class DeviceEnvironment:
    """浏览器全局设备信号的 Python 注入面。"""

    device_memory_gb: float | None = None
    mobile: bool | None = None
    user_agent: str | None = None
    user_agent_data_mobile: bool | None = None


class DeviceSignalGl(Protocol):
    """读取设备能力所需的 GL 方法面。"""

    MAX_TEXTURE_SIZE: int

    def get_extension(self, name: str) -> Any: ...

    def get_parameter(self, name: int) -> Any: ...


def _supported(signals: DeviceSignals, target: TextureTarget) -> bool:
    return (
        target == "rgba8"
        or (target == "bc" and signals.s3tc)
        or (target == "astc" and signals.astc)
        or (target == "etc2" and signals.etc2)
    )


def choose_texture_target(
    signals: DeviceSignals,
    override: str | None,
) -> TextureChoice:
    """按设备能力和显式 override 选择可解码纹理档。"""
    if override == "compare":
        return TextureChoice("rgba8", False, True)
    explicit = cast(TextureTarget, override)
    if override in {"bc", "astc", "etc2", "rgba8"} and _supported(
        signals,
        explicit,
    ):
        return TextureChoice(
            explicit,
            False,
            False,
        )
    if not signals.mobile and signals.s3tc:
        return TextureChoice("bc", False, False)
    for target in ("astc", "etc2", "bc"):
        if _supported(signals, target):
            return TextureChoice(target, False, False)
    return TextureChoice("rgba8", True, False)


def is_mobile_device(
    *,
    user_agent: str | None = None,
    user_agent_data_mobile: bool | None = None,
) -> bool:
    """复刻浏览器 ``navigator.userAgentData.mobile ?? userAgent`` 判定。"""
    if user_agent_data_mobile is not None:
        return user_agent_data_mobile
    agent = user_agent or platform.platform()
    return bool(_MOBILE_RE.search(agent))


def read_device_signals(
    gl: DeviceSignalGl,
    environment: DeviceEnvironment | None = None,
) -> DeviceSignals:
    """读取 GL 压缩扩展、设备内存和移动端判定信号。"""
    env = environment or DeviceEnvironment()
    max_texture_size = gl.get_parameter(gl.MAX_TEXTURE_SIZE)
    if type(max_texture_size) is not int or max_texture_size <= 0:
        raise ValueError("MAX_TEXTURE_SIZE 必须是正整数")
    memory = env.device_memory_gb
    if isinstance(memory, bool) or not isinstance(memory, (int, float)):
        memory = None
    mobile = (
        env.mobile
        if env.mobile is not None
        else is_mobile_device(
            user_agent=env.user_agent,
            user_agent_data_mobile=env.user_agent_data_mobile,
        )
    )
    return DeviceSignals(
        s3tc=bool(gl.get_extension("WEBGL_compressed_texture_s3tc")),
        astc=bool(gl.get_extension("WEBGL_compressed_texture_astc")),
        etc2=bool(gl.get_extension("WEBGL_compressed_texture_etc")),
        mobile=mobile,
        device_memory_gb=float(memory) if memory is not None else None,
        max_texture_size=max_texture_size,
    )


__all__ = [
    "DeviceEnvironment",
    "DeviceSignalGl",
    "DeviceSignals",
    "TextureChoice",
    "TextureTarget",
    "choose_texture_target",
    "is_mobile_device",
    "read_device_signals",
]
