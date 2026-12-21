"""中二谱面视频向用户面暴露的可预期失败类别。"""

from __future__ import annotations


class ChartVideoEnvironmentError(RuntimeError):
    """运行环境缺依赖或无法创建 GL/ffmpeg 能力，可安全降级静态图。"""


class ChartVideoUnsupportedError(RuntimeError):
    """当前实现明确尚未覆盖的谱面/资源语义，可安全降级静态图。"""


__all__ = ["ChartVideoEnvironmentError", "ChartVideoUnsupportedError"]
