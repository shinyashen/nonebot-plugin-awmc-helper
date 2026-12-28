"""落雪 ``notes/render/instanceUv.ts`` 的实例字节颜色 UV 量化。"""

from __future__ import annotations

import math

import numpy as np


def instance_uv_bytes(values: np.ndarray) -> None:
    """原地量化 ``[offsetU, offsetV, scaleU, scaleV]`` 为 8-bit 可表达值。"""
    if len(values) != 4:
        raise ValueError("A UV transform must hold four values")
    for index in range(4):
        # 上游是 Float32Array 元素与 JS double 常量相乘后立即 f32；不能先把
        # 254/65535 收窄成 float32，否则个别边界值的舍入会偏一 ULP。
        value = float(np.float32(values[index]))
        scaled = float(np.float32(value * 254.0))
        biased = float(np.float32(scaled + 65535.0)) if index < 2 else scaled
        if math.isfinite(biased) and -2147483648 <= biased < 2147483648:
            truncated = math.trunc(biased)
        else:
            truncated = -2147483648
        # JavaScript 的 ``%`` 保留被除数符号；Python 的 ``%`` 会折回正数，
        # 负数偏移在两边的量化结果不同。
        remainder = int(math.fmod(truncated, 255))
        byte_value = max(0, min(255, remainder))
        values[index] = np.float32(byte_value / 255.0)


__all__ = ["instance_uv_bytes"]
