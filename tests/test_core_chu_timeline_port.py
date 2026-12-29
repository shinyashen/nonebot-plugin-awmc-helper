"""落雪 ``chart/timeline/timeline.test.ts`` 的二进制时间线合同。"""

from __future__ import annotations

import json
import math
import struct

import pytest

_COMMIT = "c51d089593d211e877a6deaa283f2fc13ae2f739"
_SOURCE = "packages/chunithm-chart-engine/src/chart/timeline/timeline.test.ts"


def _sample():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        TimelineMeta,
        TimelineWriter,
    )

    writer = TimelineWriter()
    for time, note in ((1.0, 0), (1.5, 1), (1.5, 2), (3.0, 3)):
        writer.push(
            "judge",
            {"time": time, "note": note, "result": 1, "kind": 0},
        )
    writer.push(
        "score",
        {
            "time": 1.0,
            "score": 100,
            "combo": 1,
            "gauge": 0.5,
            "judgeCounts0": 1,
            "judgeCounts1": 0,
            "judgeCounts2": 0,
            "judgeCounts3": 0,
        },
    )
    return writer.finish(
        TimelineMeta(
            duration_seconds=4,
            note_count=4,
            unsupported=({"type": 77, "count": 2},),
            default_speed_row=0,
            appear_is_placeholder=True,
        )
    )


_FULL = {
    "judge": [
        {"time": 1 / 3, "note": 0x80000001, "result": 3, "kind": 2, "part": 2},
        {"time": 2 / 3, "note": 7, "result": 255, "kind": 1, "part": 1},
    ],
    "score": [
        {
            "time": 1 / 3,
            "score": 0xFFFFFFFE,
            "combo": 2,
            "gauge": 12345.678901234,
            "judgeCounts0": 11,
            "judgeCounts1": 12,
            "judgeCounts2": 13,
            "judgeCounts3": 0x80000004,
        },
        {
            "time": 1,
            "score": 1,
            "combo": 3,
            "gauge": 0.1,
            "judgeCounts0": 21,
            "judgeCounts1": 22,
            "judgeCounts2": 23,
            "judgeCounts3": 24,
        },
    ],
    "effect": [
        {
            "time": 1 / 3,
            "resource": 0xFFFF,
            "note": 0x80000002,
            "lane": 15,
            "width": 16,
            "rngLow": 0xDEADBEEF,
            "rngHigh": 0x89ABCDEF,
            "crt": 0x7FFFFFFF,
        },
        {
            "time": 5 / 3,
            "resource": 23,
            "note": 9,
            "lane": -16,
            "width": 1,
            "rngLow": 1,
            "rngHigh": 2,
            "crt": 3,
        },
    ],
    "band": [
        {"time": 1 / 3, "note": 0x80000001, "state": 1},
        {"time": 2 / 3, "note": 7, "state": 3},
    ],
    "slide": [
        {"time": 1 / 3, "note": 7, "mode": 2},
        {"time": 2 / 3, "note": 7, "mode": 3},
    ],
    "airband": [
        {"time": 1 / 3, "note": 9, "mode": 0},
        {"time": 2 / 3, "note": 9, "mode": 3},
    ],
    "airmodel": [
        {"time": 1 / 3, "note": 9, "part": 0xFFFF, "shown": 1},
        {"time": 2 / 3, "note": 9, "part": 4, "shown": 0},
    ],
    "motion": [
        {"time": 1 / 3, "note": 9, "part": 0xFFFA, "model": 146, "frame": 0.5},
        {
            "time": 2 / 3,
            "note": 0x80000001,
            "part": 2,
            "model": 373,
            "frame": 120.25,
        },
    ],
    "cue": [
        {"time": 1 / 3, "cue": 0xABCD, "channel": 255, "gain": 0.1},
        {"time": 4 / 3, "cue": 2, "channel": 3, "gain": 1 / 3},
    ],
    "cuestop": [
        {"time": 1 / 3 + 0.05, "row": 0, "reason": 42},
        {"time": 5 / 3, "row": 1, "reason": 54},
    ],
    "note": [
        {
            "appear": 1 / 3,
            "judgeTime": 2 / 3,
            "end": 4 / 3,
            "record": 0x80000003,
            "type": 12,
        },
        {
            "appear": 0.7,
            "judgeTime": 1.7,
            "end": 2.7,
            "record": 5,
            "type": 1,
        },
    ],
}


def _full():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        TimelineMeta,
        TimelineWriter,
    )

    writer = TimelineWriter()
    for segment, rows in _FULL.items():
        for row in rows:
            writer.push(segment, row)
    return writer.finish(
        TimelineMeta(
            duration_seconds=3,
            note_count=2,
            unsupported=(),
            default_speed_row=0,
            appear_is_placeholder=True,
        )
    )


def test_timeline_round_trips_rows_and_metadata():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        Timeline,
    )

    timeline = Timeline.from_bytes(_sample())
    assert timeline.count("judge") == 4
    assert timeline.column("judge", "note") == (0, 1, 2, 3)
    assert timeline.meta.unsupported == ({"type": 77, "count": 2},)
    assert timeline.duration == 4


def test_timeline_binary_ranges_and_out_of_chart_queries():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        Timeline,
    )

    timeline = Timeline.from_bytes(_sample())
    assert timeline.range("judge", "time", 1.5, 3.0) == (1, 3)
    assert timeline.range("judge", "time", 0, 1.0) == (0, 0)
    assert timeline.lower_bound("judge", "time", 1.5) == 1
    assert timeline.range("judge", "time", -5, -1) == (0, 0)
    assert timeline.range("judge", "time", 10, 20) == (4, 4)
    assert timeline.lower_bound("judge", "time", math.inf) == 4
    assert timeline.range("cue", "time", 0, 100) == (0, 0)


def test_timeline_rejects_out_of_order_missing_and_unknown_columns():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        TimelineWriter,
        TimelineRangeError,
    )

    writer = TimelineWriter()
    writer.push("judge", {"time": 2, "note": 0, "result": 0, "kind": 0})
    with pytest.raises(TimelineRangeError, match="order"):
        writer.push("judge", {"time": 1, "note": 1, "result": 0, "kind": 0})
    writer = TimelineWriter()
    with pytest.raises(TimelineRangeError, match="kind"):
        writer.push("judge", {"time": 1, "note": 0, "result": 0})
    with pytest.raises(TimelineRangeError, match="extra"):
        writer.push(
            "judge",
            {"time": 1, "note": 0, "result": 0, "kind": 0, "extra": 1},
        )


@pytest.mark.parametrize("version", [1, 99])
def test_timeline_rejects_incompatible_versions(version):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        Timeline,
        TimelineRangeError,
    )

    buffer = bytearray(_sample())
    struct.pack_into("<I", buffer, 4, version)
    with pytest.raises(TimelineRangeError, match="version"):
        Timeline.from_bytes(buffer)


def test_timeline_rejects_truncation_bad_magic_and_segment_count():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        Timeline,
        TimelineRangeError,
    )

    truncated = _sample()[:-16]
    with pytest.raises(TimelineRangeError, match="out of range"):
        Timeline.from_bytes(truncated)
    bad_magic = bytearray(_full())
    struct.pack_into("<I", bad_magic, 0, 0x12345678)
    with pytest.raises(TimelineRangeError, match="Not a timeline"):
        Timeline.from_bytes(bad_magic)
    bad_count = bytearray(_full())
    struct.pack_into("<I", bad_count, 12, 4)
    with pytest.raises(TimelineRangeError, match="segment table"):
        Timeline.from_bytes(bad_count)
    bad_meta = bytearray(_full())
    struct.pack_into("<I", bad_meta, 8, len(bad_meta))
    with pytest.raises(TimelineRangeError, match="metadata out of range"):
        Timeline.from_bytes(bad_meta)


def test_timeline_round_trips_every_segment_and_type_exactly():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        SEGMENTS,
        Timeline,
    )

    timeline = Timeline.from_bytes(_full())
    single_precision = {"cue.gain", "motion.frame"}
    for segment, rows in _FULL.items():
        assert timeline.count(segment) == len(rows)
        for name, _kind in SEGMENTS[segment][0]:
            expected = [
                (
                    _f32(row[name])
                    if f"{segment}.{name}" in single_precision
                    else row[name]
                )
                for row in rows
            ]
            assert list(timeline.column(segment, name)) == expected


def test_timeline_cuestop_rows_keep_cue_order_and_range():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        Timeline,
        TimelineMeta,
        TimelineWriter,
    )

    writer = TimelineWriter()
    writer.push("cue", {"time": 1, "cue": 60, "channel": 6, "gain": 1})
    writer.push("cue", {"time": 1, "cue": 54, "channel": 255, "gain": 1})
    writer.push("cuestop", {"time": 1.05, "row": 1, "reason": 42})
    writer.push("cuestop", {"time": 2, "row": 0, "reason": 54})
    timeline = Timeline.from_bytes(
        writer.finish(
            TimelineMeta(
                duration_seconds=3,
                note_count=0,
                unsupported=(),
                default_speed_row=0,
                appear_is_placeholder=True,
            )
        )
    )
    assert timeline.column("cuestop", "row") == (1, 0)
    assert timeline.column("cuestop", "reason") == (42, 54)
    assert timeline.range("cuestop", "time", 1, 1.5) == (0, 1)


def _f32(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


def test_timeline_effect_lane_i32_accepts_outside_playfield():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        Timeline,
        TimelineMeta,
        TimelineWriter,
    )

    writer = TimelineWriter()
    for index, lane in enumerate((-16, -1, 0, 15, 31)):
        writer.push(
            "effect",
            {
                "time": index,
                "resource": 23,
                "note": 0,
                "lane": lane,
                "width": 4,
                "rngLow": 0,
                "rngHigh": 0,
                "crt": 0,
            },
        )
    timeline = Timeline.from_bytes(
        writer.finish(
            TimelineMeta(
                duration_seconds=4,
                note_count=0,
                unsupported=(),
                default_speed_row=0,
                appear_is_placeholder=True,
            )
        )
    )
    assert timeline.column("effect", "lane") == (-16, -1, 0, 15, 31)


@pytest.mark.parametrize(
    ("segment", "row", "message"),
    [
        ("judge", {"time": math.nan, "note": 0, "result": 0, "kind": 0}, "judge.time"),
        ("judge", {"time": 1, "note": -1, "result": 0, "kind": 0}, "judge.note"),
        ("judge", {"time": 1, "note": 2**32, "result": 0, "kind": 0}, "judge.note"),
        ("judge", {"time": 1, "note": 0, "result": 1.5, "kind": 0}, "judge.result"),
        (
            "effect",
            {
                "time": 1,
                "resource": 0,
                "note": 0,
                "lane": 2**31,
                "width": 0,
                "rngLow": 0,
                "rngHigh": 0,
                "crt": 0,
            },
            "effect.lane",
        ),
        (
            "effect",
            {
                "time": 1,
                "resource": 0x10000,
                "note": 0,
                "lane": 0,
                "width": 0,
                "rngLow": 0,
                "rngHigh": 0,
                "crt": 0,
            },
            "effect.resource",
        ),
        ("judge", {"time": math.inf, "note": 0, "result": 0, "kind": 0}, "judge.time"),
        ("cue", {"time": 1, "cue": 0, "channel": 0, "gain": -math.inf}, "cue.gain"),
    ],
)
def test_timeline_rejects_values_outside_column_ranges(segment, row, message):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        TimelineWriter,
        TimelineRangeError,
    )

    with pytest.raises(TimelineRangeError, match=message):
        TimelineWriter().push(segment, row)


def test_timeline_nan_range_and_inverted_range_never_invert():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        Timeline,
    )

    timeline = Timeline.from_bytes(_sample())
    assert timeline.range("judge", "time", math.nan, 2) == (0, 0)
    assert timeline.range("judge", "time", 1, math.nan) == (0, 0)
    start, end = timeline.range("judge", "time", 3, 1)
    assert start == 3
    assert end == start


def test_timeline_3000_notes_stays_under_one_megabyte():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        TimelineMeta,
        TimelineWriter,
    )

    writer = TimelineWriter()
    for index in range(3000):
        writer.push(
            "note",
            {
                "appear": index * 0.05,
                "judgeTime": index * 0.05 + 1,
                "end": index * 0.05 + 1,
                "record": index,
                "type": 0,
            },
        )
        writer.push(
            "judge",
            {"time": index * 0.05 + 1, "note": index, "result": 1, "kind": 0},
        )
        writer.push(
            "score",
            {
                "time": index * 0.05 + 1,
                "score": index * 300,
                "combo": index,
                "gauge": 1,
                "judgeCounts0": index,
                "judgeCounts1": 0,
                "judgeCounts2": 0,
                "judgeCounts3": 0,
            },
        )
        writer.push(
            "effect",
            {
                "time": index * 0.05 + 1,
                "resource": 23,
                "note": index,
                "lane": 0,
                "width": 4,
                "rngLow": index,
                "rngHigh": 0,
                "crt": index,
            },
        )
        writer.push(
            "cue",
            {"time": index * 0.05 + 1, "cue": 1, "channel": 0, "gain": 1},
        )
    buffer = writer.finish(
        TimelineMeta(
            duration_seconds=200,
            note_count=3000,
            unsupported=(),
            default_speed_row=0,
            appear_is_placeholder=True,
        )
    )
    assert len(buffer) < 1 << 20


def test_timeline_version4_buffer_has_empty_cuestop_segment():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_timeline import (  # noqa: E501
        SEGMENTS,
        Timeline,
    )

    meta = {
        "durationSeconds": 1,
        "noteCount": 0,
        "unsupported": [],
        "defaultSpeedRow": 0,
        "appearIsPlaceholder": True,
    }
    segments = [segment for segment in SEGMENTS if segment != "cuestop"]
    meta_bytes = json.dumps(meta, separators=(",", ":")).encode()
    table = 16 + sum(4 + 4 * len(SEGMENTS[segment][0]) for segment in segments)
    header = (table + 7) & ~7
    buffer = bytearray((header + len(meta_bytes) + 7) & ~7)
    struct.pack_into("<IIII", buffer, 0, 0x4C544843, 4, len(meta_bytes), len(segments))
    at = 16
    for segment in segments:
        struct.pack_into("<I", buffer, at, 0)
        at += 4
        for _column in SEGMENTS[segment][0]:
            struct.pack_into("<I", buffer, at, header)
            at += 4
    buffer[header : header + len(meta_bytes)] = meta_bytes
    timeline = Timeline.from_bytes(buffer)
    assert timeline.count("cue") == 0
    assert timeline.count("cuestop") == 0
    assert timeline.column("cuestop", "row") == ()
