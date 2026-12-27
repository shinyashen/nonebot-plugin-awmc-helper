"""落雪 ``math/trig.ts`` 的公开纯语义入口。

角度折叠、多项式系数与 binary32 舍入统一由 :mod:`effects_math` 实现。
本模块只提供与上游模块同名的稳定导出，避免后续分块形成第二套三角函数。
"""

from __future__ import annotations

from .effects_math import DEGREES_TO_ANGLE_CODE, sin_cos_angle_code


def sin_angle_code(angle: int) -> float:
    """返回 16-bit angle code 的正弦值。"""
    return sin_cos_angle_code(angle)[0]


__all__ = [
    "DEGREES_TO_ANGLE_CODE",
    "sin_angle_code",
    "sin_cos_angle_code",
]
