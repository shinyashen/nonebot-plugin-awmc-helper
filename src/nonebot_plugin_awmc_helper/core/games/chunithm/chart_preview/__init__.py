"""中二节奏谱面预览领域模型。

当前包含 sdvx 静态图参数/选谱纯函数，以及 CP1 ``lxchu/1`` 文档级解析；
时间轴与自动播放事件继续在此域内扩展，不让子插件承担数据逻辑。
"""

from .sdvx import (
    CHART_PREVIEW_DIFFICULTY_LABELS,
    we_charts_of,
    select_static_chart,
    parse_static_chart_query,
)
from .lxchu import (
    LxchuLine,
    LxchuHeader,
    LxchuDocument,
    LxchuChartInfo,
    LxchuFormatError,
    parse_lxchu,
    parse_lxchu_header,
)
from .lxchu_events import (
    RESOLUTION,
    LxchuAir,
    LxchuNote,
    LxchuScore,
    LxchuAirHold,
    LxchuSegment,
    LxchuAirSlide,
    LxchuBpmEvent,
    LxchuTimeline,
    LxchuAttachment,
    LxchuMeterEvent,
    LxchuObjectKind,
    LxchuSpeedEvent,
    LxchuScrollEvent,
    LxchuTimelineEvent,
    parse_lxchu_score,
)

__all__ = [
    "CHART_PREVIEW_DIFFICULTY_LABELS",
    "RESOLUTION",
    "LxchuAir",
    "LxchuAirHold",
    "LxchuAirSlide",
    "LxchuAttachment",
    "LxchuBpmEvent",
    "LxchuChartInfo",
    "LxchuDocument",
    "LxchuFormatError",
    "LxchuHeader",
    "LxchuLine",
    "LxchuMeterEvent",
    "LxchuNote",
    "LxchuObjectKind",
    "LxchuScore",
    "LxchuScrollEvent",
    "LxchuSegment",
    "LxchuSpeedEvent",
    "LxchuTimeline",
    "LxchuTimelineEvent",
    "parse_lxchu",
    "parse_lxchu_header",
    "parse_lxchu_score",
    "parse_static_chart_query",
    "select_static_chart",
    "we_charts_of",
]
