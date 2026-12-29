"""中二 lxchu 正文事件与确定性时间轴测试。"""

import pytest


def _chart(*body: str) -> str:
    return "\n".join(
        [
            "&format=lxchu/1",
            "&id=2862",
            "&title=Spider Dance",
            "&artist=Toby Fox",
            "",
            "&lv_3=15",
            "&chart_3=",
            *body,
            "",
        ]
    )


def _score(*body: str):
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )

    text = _chart(*body)
    document = parse_lxchu(text, ChuDifficulty.MASTER)
    return parse_lxchu_score(document)


def test_timeline_tick_time_and_events():
    score = _score(
        "bpm 0 120",
        "beat 0 4/4",
        "speed:1 0..96 0.5",
        "speed 192..288 0.25",
        "scroll 576..672 2",
        "bpm 768 240",
        "tap 384 0-3",
    )
    assert score.timeline.seconds_at_tick(0) == 0
    assert score.timeline.seconds_at_tick(384) == pytest.approx(2.0)
    assert score.timeline.seconds_at_tick(768) == pytest.approx(4.0)
    assert score.timeline.seconds_at_tick(1152) == pytest.approx(5.0)
    assert score.timeline.bpms[-1].bpm == 240
    assert score.timeline.meters[0].upper == 4
    assert score.timeline.speeds[0].layer == 1
    assert score.timeline.scrolls[0].value == 2


def test_timeline_bpm_values_and_accumulation_use_binary32():
    score = _score("bpm 0 120.123456789", "tap 96 0-3")
    assert score.timeline.bpms[0].bpm == pytest.approx(
        120.123456789,
        abs=1e-5,
    )
    assert score.timeline.ms_at_tick(96) == pytest.approx(
        96 / 96 * 60_000.0 / score.timeline.bpms[0].bpm,
        abs=0.001,
    )


def test_time_before_first_bpm_is_zero_like_position_lookup():
    score = _score("bpm 384 120", "tap 768 0-3")
    assert score.timeline.ms_at_tick(0) == 0
    assert score.timeline.ms_at_tick(384) == 0
    assert score.timeline.ms_at_tick(480) == pytest.approx(500.0)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (("tap 999999999999999999999 0-3",), "越界"),
        (("tap 384 2147483648",), "lane"),
        (("crush 384 0-3 h214748365 -> 480 0-3 h1",), "高度"),
    ],
)
def test_tick_and_integer_domains_reject_reference_overflows(body, message):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuFormatError,
    )

    with pytest.raises(LxchuFormatError, match=message):
        _score(*body)


def test_parse_notes_segments_and_attachments():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuAir,
        LxchuAirHold,
        LxchuAirSlide,
        LxchuObjectKind,
    )

    score = _score(
        "bpm 0 120",
        "tap 384 0-3 ex up",
        "  air up",
        "hold 768..960 4-7 ex center",
        "  airhold green -> 1056",
        "  airhold ~> 1152",
        "slide 1152 0-3 -> 1344 4-7 ~> 1536 8-11",
        "crush 1536 3-4 h5 black -> 1728 15-16 h5 -> 1824 0 h2.5",
        "sla 1920..2304 0-15 2",
    )
    assert [note.kind for note in score.notes] == [
        LxchuObjectKind.TAP,
        LxchuObjectKind.HOLD,
        LxchuObjectKind.SLIDE,
        LxchuObjectKind.CRUSH,
        LxchuObjectKind.SLA,
    ]
    tap, hold, slide, crush, sla = score.notes
    assert tap.ex_effect == "up"
    assert len(tap.attachments) == 1
    assert isinstance(tap.attachments[0], LxchuAir)
    assert tap.attachments[0].direction == "up"

    assert hold.ex_effect == "center"
    assert hold.end_tick == 1152
    assert len(hold.attachments) == 2
    assert all(isinstance(item, LxchuAirHold) for item in hold.attachments)
    assert hold.attachments[0].shown is True
    assert hold.attachments[1].shown is False

    assert [(segment.lane, segment.width) for segment in slide.segments] == [
        (4, 4),
        (8, 4),
    ]
    assert slide.end_tick == 1536
    assert crush.crush_color == "black"
    assert crush.crush_height_tenths == 50
    assert crush.end_tick == 1824
    assert [(segment.lane, segment.height_tenths) for segment in crush.segments] == [
        (15, 50),
        (0, 25),
    ]
    assert sla.sla_count == 2
    assert all(not isinstance(item, LxchuAirSlide) for item in hold.attachments)


def test_airslide_is_kept_as_deterministic_segments():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuAirSlide,
    )

    score = _score(
        "bpm 0 120",
        "hold 384..576 0-3",
        "  airslide h5 pink -> 768 4-7 h10.5 ~> 864 -2-1 h0",
    )
    note = score.notes[0]
    assert note.end_tick == 864
    attachment = note.attachments[0]
    assert isinstance(attachment, LxchuAirSlide)
    assert attachment.height_tenths == 50
    assert attachment.color == "pink"
    assert [segment.end_tick for segment in attachment.segments] == [768, 864]
    assert [segment.shown for segment in attachment.segments] == [True, False]


def test_score_mirror_reflects_lanes_segments_and_air_directions():
    """复刻 ``lxchu.ts::buildRun`` 的 ``mirrorBase=16`` 镜像。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuAir,
        parse_lxchu,
        parse_lxchu_score,
    )

    document = parse_lxchu(
        _chart(
            "bpm 0 120",
            "tap 0 1-4",
            "  air upright",
            "slide 384 4-7 -> 768 8-11 -> 960 13-15",
            "  air downright",
            "crush 1152 3-4 h5 -> 1248 15-16 h5",
        ),
        ChuDifficulty.MASTER,
    )
    score = parse_lxchu_score(document, mirror=True)
    tap, slide, crush = score.notes
    assert (tap.lane, tap.width) == (11, 4)
    assert isinstance(tap.attachments[0], LxchuAir)
    assert tap.attachments[0].direction == "upleft"
    assert (slide.lane, slide.width) == (8, 4)
    assert [(segment.lane, segment.width) for segment in slide.segments] == [
        (4, 4),
        (0, 3),
    ]
    assert isinstance(slide.attachments[0], LxchuAir)
    assert slide.attachments[0].direction == "downleft"
    assert (crush.lane, crush.width) == (11, 2)
    assert [(segment.lane, segment.width) for segment in crush.segments] == [
        (-1, 2),
    ]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (("tap 384 0-3", "bpm 576 150"), "时间轴必须位于对象之前"),
        (("  air up",), "上方没有对象"),
        (("tap 384 0-16",), "宽度"),
        (("tap 384 0-3 ex spin",), "EX 效果"),
        (("crush 384 0-3 h1 ~> 480 0-3 h1",), "只能使用 ->"),
        (("tap 384 0-3", "  air up", "  airhold -> 480"), "只能挂一组"),
        (("tap 384 0-3", "  spin"), "未知挂接"),
    ],
)
def test_rejects_invalid_body_events(body, message):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuFormatError,
    )

    with pytest.raises(LxchuFormatError, match=message):
        _score(*body)
