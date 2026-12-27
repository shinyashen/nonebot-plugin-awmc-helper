"""Depth/color snapshot 共用的绑定对象与目标检测。"""

from __future__ import annotations

from typing import Any
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SnapshotBinding:
    """可由 effect/frame 管线直接消费的 texture + sampler 绑定。"""

    texture: Any
    sampler: Any


def is_moderngl_context(target: Any) -> bool:
    return (
        hasattr(target, "mglo")
        and hasattr(target, "copy_framebuffer")
        and hasattr(target, "framebuffer")
        and hasattr(target, "texture")
    )


__all__ = ["SnapshotBinding", "is_moderngl_context"]
