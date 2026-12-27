"""落雪 ``assets/textureFormat.ts`` 的纹理档选择语义。"""

from __future__ import annotations

import re
import platform
from typing import Literal, cast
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


__all__ = [
    "DeviceSignals",
    "TextureChoice",
    "TextureTarget",
    "choose_texture_target",
    "is_mobile_device",
]
