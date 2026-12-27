"""落雪 C2S 解析表。

JSON 内容直接取自 ``chunithm-chart-engine``，保留字段偏移、浮点位形和
排序参数，供原始记录层逐字节复刻。
"""

from __future__ import annotations

import json
from typing import Any
from functools import cache
from importlib import resources


@cache
def load_table(name: str) -> dict[str, Any]:
    """读取包内的上游 C2S 数据表。"""
    path = resources.files(__name__).joinpath(f"{name}.json")
    return json.loads(path.read_text(encoding="utf-8"))


__all__ = ["load_table"]
