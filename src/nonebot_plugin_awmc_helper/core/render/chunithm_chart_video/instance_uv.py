"""落雪 ``notes/render/instanceUv.ts`` 的实例字节颜色 UV 量化。"""

from __future__ import annotations

import math

import numpy as np


def instance_uv_bytes(values: np.ndarray) -> None:
    """原地量化 ``[offsetU, offsetV, scaleU, scaleV]`` 为 8-bit 可表达值。"""
    if len(values) != 4:
        raise ValueError("A UV transform must hold four values")
    for index in range(4):
        scaled = float(np.float32(np.float32(values[index]) * np.float32(254.0)))
        biased = (
            float(np.float32(np.float32(scaled) + np.float32(65535.0)))
            if index < 2
            else scaled
        )
        if math.isfinite(biased) and -2147483648 <= biased < 2147483648:
            truncated = math.trunc(biased)
        else:
            truncated = -2147483648
        truncated %= 255
        byte_value = max(0, min(255, truncated))
        values[index] = np.float32(np.float32(byte_value) / np.float32(255.0))


__all__ = ["instance_uv_bytes"]
