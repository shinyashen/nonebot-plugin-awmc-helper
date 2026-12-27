"""Stage 场景在 chart 开始前已运行的 tick 与时间映射。"""

STAGE_LEAD_IN_TICKS = 223


def stage_frame_for_seconds(seconds: float) -> float:
    return max(0.0, seconds * 60) + 1 + STAGE_LEAD_IN_TICKS


__all__ = ["STAGE_LEAD_IN_TICKS", "stage_frame_for_seconds"]
