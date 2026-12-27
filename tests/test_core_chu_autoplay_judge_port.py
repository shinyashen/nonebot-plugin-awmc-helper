"""落雪 ``chart/lifecycle/autoplayJudge.test.ts`` 的纯语义移植。

来源：maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``，
``packages/chunithm-chart-engine/src/chart/lifecycle/autoplayJudge.test.ts``。
"""

from __future__ import annotations

import math
import struct


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _commits(delta: float, checker, threshold: float) -> bool:
    if checker[0] > delta:
        return False
    return delta >= threshold or not (delta < checker[1])


def _reference_first_commit_step(
    note_frames: float,
    checker,
    threshold: float,
    from_step: int,
) -> int:
    step = from_step
    while not _commits(
        _f32(_f32(step * 0.5) - note_frames),
        checker,
        threshold,
    ):
        step += 1
    return step


def test_first_commit_step_matches_reference_exhaustive_search():
    """迁移 ``finds the first step at which the checker commits``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/lifecycle/autoplayJudge.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
    )

    checker = (_f32(-6.5), _f32(9.25))
    lifecycle = LxchuLifecycle.__new__(LxchuLifecycle)
    thresholds = (_f32(0.0), _f32(-0.1), _f32(12.0))
    note_frames_values = (
        _f32(0.0),
        _f32(3.3),
        _f32(1234.567),
        _f32(80_000.25),
    )
    for threshold in thresholds:
        for note_frames in note_frames_values:
            starts = (
                0,
                5,
                math.floor(note_frames * 2) + 30,
            )
            for from_step in starts:
                expected = _reference_first_commit_step(
                    note_frames,
                    checker,
                    threshold,
                    from_step,
                )
                actual = lifecycle._first_commit_step(
                    note_frames,
                    checker[0],
                    checker[1],
                    threshold,
                    from_step=from_step,
                )
                assert actual == expected, (
                    f"threshold={threshold} noteFrames={note_frames} from={from_step}"
                )
