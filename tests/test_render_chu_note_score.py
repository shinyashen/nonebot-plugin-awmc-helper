"""落雪 ``notes/score.test.ts`` 的 noteScoreOf 迁移。"""

from __future__ import annotations

import struct
from types import SimpleNamespace

import pytest


class _Record:
    def __init__(self, primary=0, secondary=-1):
        self.values = {0x10: primary, 0x14: secondary}

    def get_int32(self, offset, little=True):
        assert little is True
        return self.values.get(offset, 0)


def _event(value):
    data = bytearray(32)
    struct.pack_into("<I", data, 0, value)
    return bytes(data)


def _hex_row(bytes_values, undefined_at=()):
    return "".join(
        "--" if index in undefined_at else f"{value:02x}"
        for index, value in enumerate(bytes_values)
    )


def test_note_score_projects_scroll_timeline_and_records():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.score import (
        note_score_of,
    )

    records = (_Record(),)
    bound = SimpleNamespace(
        records=records,
        parsed=SimpleNamespace(
            canonical=SimpleNamespace(vectors={}),
            run=SimpleNamespace(
                lines=[
                    SimpleNamespace(items=()),
                    SimpleNamespace(items=()),
                    SimpleNamespace(items=()),
                    SimpleNamespace(items=()),
                ],
                timeline=SimpleNamespace(
                    dcm=SimpleNamespace(items=[_event(1), _event(2)]),
                    map={
                        5: SimpleNamespace(items=[_event(7)]),
                        6: SimpleNamespace(items=[]),
                    },
                ),
            ),
        ),
    )
    score = note_score_of(bound)
    assert score.scroll.byte_length == 64
    assert (
        score.scroll.get_uint32(0),
        score.scroll.get_uint32(32),
    ) == (1, 2)
    assert tuple(score.timeline.keys()) == (5,)
    assert score.timeline[5].get_uint32(0) == 7
    assert score.records is records


def test_note_score_reads_slide_joints_with_undefined_bytes_as_zero():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.score import (
        CanonicalScoreError,
        note_score_of,
    )

    def joint(fill, undefined_at=()):
        return _hex_row(
            [fill, *([0] * 35)],
            undefined_at,
        )

    def bound(items):
        return SimpleNamespace(
            records=(
                _Record(0, -1),
                _Record(2, -1),
            ),
            parsed=SimpleNamespace(
                canonical=SimpleNamespace(
                    vectors={
                        "0x15c": SimpleNamespace(
                            items=[
                                SimpleNamespace(vectors={}),
                                SimpleNamespace(
                                    vectors={"0x40": SimpleNamespace(items=items)}
                                ),
                            ]
                        )
                    }
                ),
                run=SimpleNamespace(
                    lines=[],
                    timeline=SimpleNamespace(
                        dcm=SimpleNamespace(items=[]),
                        map={},
                    ),
                ),
            ),
        )

    score = note_score_of(bound([joint(1), joint(2, (1, 2))]))
    assert tuple(score.slide_joints.keys()) == (1,)
    first, second = score.slide_joints[1]
    assert (
        first.byte_length,
        first.get_uint8(0),
        second.get_uint8(0),
    ) == (36, 1, 2)
    assert (
        second.get_uint8(1),
        second.get_uint8(2),
    ) == (0, 0)
    with pytest.raises(CanonicalScoreError, match="36 bytes"):
        note_score_of(bound(["00"]))


def test_note_score_keeps_air_hold_elements_including_empty():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.score import (
        CanonicalScoreError,
        note_score_of,
    )

    def joint(fill):
        return _hex_row([fill, *([0] * 35)])

    def bound(notes):
        return SimpleNamespace(
            records=tuple(
                _Record(0, 3 if index == 2 else 5) for index in range(len(notes))
            ),
            parsed=SimpleNamespace(
                canonical=SimpleNamespace(
                    vectors={"0x15c": SimpleNamespace(items=notes)}
                ),
                run=SimpleNamespace(
                    lines=[
                        SimpleNamespace(items=()),
                        SimpleNamespace(items=()),
                        SimpleNamespace(items=()),
                        SimpleNamespace(items=()),
                    ],
                    timeline=SimpleNamespace(
                        dcm=SimpleNamespace(items=[]),
                        map={},
                    ),
                ),
            ),
        )

    holds = note_score_of(
        bound(
            [
                {"vectors": {"0x50": {"items": []}}},
                {"vectors": {"0x50": {"items": [joint(4), joint(9)]}}},
                {"vectors": {}},
            ]
        )
    ).air_holds
    assert tuple(holds.keys()) == (0, 1)
    assert holds[0] == ()
    assert [(view.byte_length, view.get_uint8(0)) for view in holds[1]] == [
        (36, 4),
        (36, 9),
    ]
    with pytest.raises(CanonicalScoreError, match="element vector"):
        note_score_of(bound([{"vectors": {}}]))
