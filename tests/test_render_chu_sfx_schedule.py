"""中二 cue 并发限制、停止与真实 2862 日历对拍。"""

from __future__ import annotations

import io
import wave
from pathlib import Path
from collections import Counter

import numpy as np
import pytest
import chu_fixtures

ROOT = Path(__file__).parents[1]
CACHE = ROOT / "local/scratch/chu_chart_video_poc"


def _wav(frames: int, value: float = 0.5) -> bytes:
    samples = (np.ones(frames, dtype=np.float32) * value * 32767).astype("<i2")
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(48_000)
        target.writeframes(samples.tobytes())
    return output.getvalue()


def _configured_chart(*body: str):
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        JudgeTimingConfig,
        LxchuRenderSettings,
        parse_lxchu,
        parse_lxchu_score,
    )

    text = "\n".join(
        [
            "&format=lxchu/1",
            "&id=1",
            "&title=Audit",
            "&artist=Test",
            "&chart_3=",
            "bpm 0 120",
            *body,
            "",
        ]
    )
    score = parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER))
    config = JudgeTimingConfig.from_bytes(chu_fixtures.make_chu_judge_timing())
    lifecycle = LxchuLifecycle(
        score,
        LxchuRenderSettings(
            judge_config=config,
            judge_lead_ms=config.autoplay_threshold_ms,
        ),
    )
    return score, lifecycle


@pytest.mark.parametrize(
    ("body", "expected_rows", "expected_stops"),
    [
        (
            ("tap 0 0-3", "  air up"),
            [[1, 44, 17], [2, 58, 4], [2, 60, 6], [2, 54, 255], [2, 57, 255]],
            [[8, 3, 42], [8, 4, 42]],
        ),
        (
            ("tap 0 0-3", "  airhold -> 384"),
            [
                [1, 44, 17],
                [2, 84, 4],
                [2, 85, 33],
                [2, 60, 6],
                [2, 54, 255],
                [2, 57, 255],
                [238, 44, 17],
                [240, 89, 18],
            ],
            [[8, 4, 42], [8, 5, 42], [238, 0, 54], [240, 2, 0]],
        ),
        (
            ("tap 384 0-3", "  airhold ~> 768"),
            [
                [238, 44, 17],
                [239, 60, 6],
                [239, 54, 255],
                [239, 57, 255],
                [240, 84, 4],
                [240, 85, 33],
            ],
            [[245, 2, 42], [245, 3, 42], [479, 5, 0]],
        ),
        (
            (
                "tap 384 0-3",
                "  airhold -> 576",
                "  airhold ~> 768",
            ),
            [
                [238, 44, 17],
                [239, 60, 6],
                [239, 54, 255],
                [239, 57, 255],
                [240, 84, 4],
                [240, 85, 33],
                [358, 44, 17],
                [360, 89, 18],
            ],
            [[245, 2, 42], [245, 3, 42], [358, 0, 54], [479, 5, 0]],
        ),
        (
            (
                "tap 384 0-3",
                "  airslide h1 -> 576 4-7 h1 ~> 768 8-11 h1",
            ),
            [
                [238, 44, 17],
                [239, 60, 6],
                [239, 54, 255],
                [239, 57, 255],
                [240, 84, 4],
                [240, 85, 33],
                [358, 44, 17],
                [360, 89, 18],
            ],
            [[245, 2, 42], [245, 3, 42], [358, 0, 54], [479, 5, 0]],
        ),
    ],
)
def test_synthetic_air_cues_match_typescript_compact_oracle(
    body,
    expected_rows,
    expected_stops,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx_schedule import (  # noqa: E501
        build_cue_timeline,
    )

    score, lifecycle = _configured_chart(*body)
    timeline = build_cue_timeline(score, lifecycle, difficulty=3)
    assert [[row.step, row.cue, row.channel] for row in timeline.rows] == expected_rows
    assert [
        [stop.step, stop.row, stop.reason] for stop in timeline.stops
    ] == expected_stops


def _tap_lifecycle(count: int):
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_lxchu,
        parse_lxchu_score,
    )

    taps = "\n".join(f"tap 384 {lane * 2}-{lane * 2 + 1}" for lane in range(count))
    text = "\n".join(
        (
            "&format=lxchu/1",
            "&id=1",
            "&title=Same timing",
            "&artist=Test",
            "&chart_3=",
            "bpm 0 120",
            taps,
            "",
        )
    )
    score = parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER))
    return score, LxchuLifecycle(score)


def _fake_tap_library():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        SfxLibrary,
    )

    library = object.__new__(SfxLibrary)
    library._wav = {
        "sfx/tap-a": _wav(4800),
        "sfx/tap-b": _wav(4800),
    }
    library._sample_meta = {}
    library._combo_state = {}
    library.cues = {
        "54": {
            "combo": None,
            "voices": [
                {
                    "sample": "sfx/tap-a",
                    "delayMilliseconds": 0,
                    "releaseMilliseconds": 0,
                    "releaseCurve": 0,
                    "releaseAmount": 1,
                }
            ],
        },
        "57": {
            "combo": None,
            "voices": [
                {
                    "sample": "sfx/tap-b",
                    "delayMilliseconds": 0,
                    "releaseMilliseconds": 0,
                    "releaseCurve": 0,
                    "releaseAmount": 1,
                }
            ],
        },
        "60": {"combo": None, "voices": []},
    }
    return library


def test_same_timing_taps_share_one_cue_group_and_do_not_stack_volume():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        sfx_schedule,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sfx import (
        autoplay_sfx,
    )

    score, lifecycle = _tap_lifecycle(3)
    timeline = sfx_schedule.build_cue_timeline(score, lifecycle, difficulty=3)
    tap_rows = [row for row in timeline.rows if row.cue == 60]
    assert len(tap_rows) == 3
    assert len({row.step for row in tap_rows}) == 1
    group_stops = [
        stop
        for stop in timeline.stops
        if stop.row in {row.index for row in tap_rows}
        and stop.reason == sfx_schedule.CUE_STOP_LIMIT
    ]
    # 新 cue 启动时先停掉旧组槽，只有最后一个 cue 60 会展开 54/57。
    assert len(group_stops) == 2
    assert len([row for row in timeline.rows if row.cue == 54]) == 1
    assert len([row for row in timeline.rows if row.cue == 57]) == 1

    library = _fake_tap_library()
    three = autoplay_sfx(score, lifecycle, library)
    one_score, one_lifecycle = _tap_lifecycle(1)
    one = autoplay_sfx(one_score, one_lifecycle, library)
    assert [(event.time_ms, event.wav) for event in three] == [
        (event.time_ms, event.wav) for event in one
    ]
    assert len(three) == 2
    for event in three:
        with wave.open(io.BytesIO(event.wav), "rb") as result:
            # script 50ms 停止 + 上游最短 5ms release。
            assert result.getnframes() == 2_640


def test_air_slide_only_plays_element_cues_not_every_tick():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        sfx_schedule,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_lxchu,
        parse_lxchu_score,
    )

    text = "\n".join(
        (
            "&format=lxchu/1",
            "&id=1",
            "&title=Air slide",
            "&artist=Test",
            "&chart_3=",
            "bpm 0 120",
            "tap 384 0-3",
            "  airslide h1 -> 576 4-7 h1 -> 768 8-11 h1",
            "",
        )
    )
    score = parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER))
    lifecycle = LxchuLifecycle(score)
    timeline = sfx_schedule.build_cue_timeline(score, lifecycle, difficulty=3)
    element_steps = {
        item.step
        for item in lifecycle.judgments
        if item.component.value == "airslide" and item.element
    }
    assert len(element_steps) == 2
    assert {row.step for row in timeline.rows if row.cue == 89} == element_steps


def test_hold_tail_cues_share_the_upstream_category_limit():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        sfx_schedule,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_lxchu,
        parse_lxchu_score,
    )

    text = "\n".join(
        (
            "&format=lxchu/1",
            "&id=1",
            "&title=Hold tails",
            "&artist=Test",
            "&chart_3=",
            "bpm 0 120",
            "hold 384..768 0-3",
            "hold 384..768 4-7",
            "",
        )
    )
    score = parse_lxchu_score(parse_lxchu(text, ChuDifficulty.MASTER))
    lifecycle = LxchuLifecycle(score)
    timeline = sfx_schedule.build_cue_timeline(score, lifecycle, difficulty=3)
    tail_rows = [row for row in timeline.rows if row.cue == 71]
    assert len(tail_rows) == 2
    assert len({row.step for row in tail_rows}) == 1
    assert (
        sum(
            stop.reason == sfx_schedule.CUE_STOP_CATEGORY
            for stop in timeline.stops
            if stop.row in {row.index for row in tail_rows}
        )
        == 1
    )


def test_real_2862_cue_timeline_matches_upstream_oracle():
    chart_path = (
        CACHE
        / "service-cache"
        / "f4cc741ce5670109746f659a113a7865552c6d97c5275fd1a9485a808e02da33.txt"
    )
    timing_path = CACHE / "cache_packs/judge-timing.bin"
    if not chart_path.exists() or not timing_path.exists():
        pytest.skip("缺少本地 2862 cue oracle 输入")

    import hashlib

    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        sfx_schedule,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        JudgeTimingConfig,
        LxchuRenderSettings,
        parse_lxchu,
        parse_lxchu_score,
    )

    score = parse_lxchu_score(
        parse_lxchu(chart_path.read_text(encoding="utf-8"), ChuDifficulty.MASTER)
    )
    config = JudgeTimingConfig.from_bytes(timing_path.read_bytes())
    lifecycle = LxchuLifecycle(
        score,
        LxchuRenderSettings(
            judge_config=config,
            judge_lead_ms=config.autoplay_threshold_ms,
        ),
    )
    timeline = sfx_schedule.build_cue_timeline(score, lifecycle, difficulty=3)
    canonical = "\n".join(
        (
            *(
                f"c{row.index},{row.step},{row.cue},{row.channel},"
                f"{round(row.gain * 1_000_000)}"
                for row in timeline.rows
            ),
            *(
                f"s{index},{stop.step},{stop.row},{stop.reason}"
                for index, stop in enumerate(timeline.stops)
            ),
        )
    )
    assert len(timeline.rows) == 3_225
    assert len(timeline.stops) == 3_215
    assert Counter(row.cue for row in timeline.rows) == {
        44: 778,
        46: 23,
        47: 114,
        48: 38,
        54: 665,
        57: 513,
        58: 54,
        60: 561,
        71: 114,
        72: 71,
        84: 12,
        85: 12,
        89: 12,
        92: 114,
        95: 38,
        99: 85,
        306: 15,
        578: 6,
    }
    assert Counter(stop.reason for stop in timeline.stops) == {
        0: 366,
        42: 1_026,
        47: 184,
        54: 1_639,
    }
    assert (
        hashlib.sha256(canonical.encode()).hexdigest()
        == "b4085866139d923a0ab9452b36c440a7fb682ef6dab4efadd8b7c9ee1ec01010"
    )
