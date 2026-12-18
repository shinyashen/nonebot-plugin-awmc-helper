"""中二节奏谱面预览领域模型。

当前 CP0 只含 sdvx 静态图参数/选谱纯函数；CP1 起在此扩展 ``lxchu/1``
解析与自动播放时间轴，不让子插件承担数据逻辑。
"""

from .sdvx import (
    CHART_PREVIEW_DIFFICULTY_LABELS,
    we_charts_of,
    select_static_chart,
    parse_static_chart_query,
)

__all__ = [
    "CHART_PREVIEW_DIFFICULTY_LABELS",
    "parse_static_chart_query",
    "select_static_chart",
    "we_charts_of",
]
