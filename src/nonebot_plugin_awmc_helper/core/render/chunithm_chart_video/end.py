"""落雪 ``notes/end.ts`` 的记录移除时刻。"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

REMOVAL_STEPS = 1
UNJUDGED_GRACE_SECONDS = 0.1


def compute_end(
    *,
    judge_times: Sequence[float],
    judge_records: Sequence[int],
    is_long: Callable[[int], bool],
    end_seconds: Callable[[int], float],
    record_count: int,
) -> tuple[float, ...]:
    """求每条记录的最后判定结果时刻；无判定时取自身结尾加宽限。"""
    del is_long  # 参考接口保留该参数；当前移除请求不按长短类型分支。
    if len(judge_times) != len(judge_records):
        raise ValueError(
            "Judge columns must be parallel: "
            f"{len(judge_times)} times for {len(judge_records)} records"
        )
    end = [0.0] * record_count
    judged = [False] * record_count
    for index, (time, record) in enumerate(
        zip(judge_times, judge_records, strict=True)
    ):
        if record < 0 or record >= record_count:
            raise ValueError(
                f"Judge event {index} names record {record} of {record_count}"
            )
        value = float(time)
        if not math.isfinite(value):
            raise ValueError(f"Judge event {index} has a non-finite time")
        if not judged[record] or value > end[record]:
            end[record] = value
        judged[record] = True
    for record in range(record_count):
        if not judged[record]:
            end[record] = float(end_seconds(record)) + UNJUDGED_GRACE_SECONDS
    return tuple(end)


__all__ = ["REMOVAL_STEPS", "UNJUDGED_GRACE_SECONDS", "compute_end"]
