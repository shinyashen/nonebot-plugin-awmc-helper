"""谱面预览页面 URL 查询参数语义。

对应落雪页面 ``Chart/utils/chartQuery.ts``。Python 后端不操作浏览器 URL，但
难度切换和回放位置序列化是公开语义，沿用同一组键与删除规则。
"""

from __future__ import annotations

from urllib.parse import urlsplit, parse_qsl, urlencode, urlunsplit
from collections.abc import Mapping

CHART_POSITION_QUERY = ("difficulty", "beat", "t")


def start_at_difficulty(index: int) -> dict[str, str | None]:
    """切换难度并从曲目起点重新开始，保留速度与资源等其他参数。"""
    return {
        "difficulty": str(index),
        "beat": None,
        "t": None,
    }


def serialize_chart_position(
    page_url: str,
    changes: Mapping[str, str | None],
) -> str:
    """更新或删除指定查询键，保留其他查询项及 fragment。"""
    parsed = urlsplit(page_url)
    original = parse_qsl(parsed.query, keep_blank_values=True)
    emitted: set[str] = set()
    output: list[tuple[str, str]] = []
    for key, value in original:
        if key not in changes:
            output.append((key, value))
            continue
        if key in emitted:
            continue
        emitted.add(key)
        replacement = changes[key]
        if replacement is not None:
            output.append((key, str(replacement)))
    for key, value in changes.items():
        if key not in emitted and value is not None:
            output.append((key, str(value)))
    return urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            urlencode(output),
            parsed.fragment,
        )
    )


__all__ = [
    "CHART_POSITION_QUERY",
    "serialize_chart_position",
    "start_at_difficulty",
]
