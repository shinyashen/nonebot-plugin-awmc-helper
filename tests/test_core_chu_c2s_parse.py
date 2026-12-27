"""落雪 C2S 解析的纯命令流与领域规范化契约。

来源：maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``，
``packages/chunithm-chart-engine/src/chart/parse/parseChart.ts``、
``c2s/**`` 与 ``lxchu.test.ts`` 中全部 C2S 对照夹具。
"""

from __future__ import annotations

import pytest


def _bytes(lines: tuple[str, ...], *, crlf: bool = False) -> bytes:
    return ("\r\n" if crlf else "\n").join(lines).encode() + (
        b"\r\n" if crlf else b"\n"
    )


def _lxchu_score(body: tuple[str, ...], *, keys: tuple[str, ...] = (), mirror=False):
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )

    document = parse_lxchu(
        "\n".join(
            (
                "&format=lxchu/1",
                "&id=1",
                *keys,
                "",
                "&chart_3=",
                *body,
                "",
            )
        ),
        ChuDifficulty.MASTER,
    )
    return parse_lxchu_score(document, mirror=mirror)


def _assert_same_domain(parsed, expected) -> None:
    assert parsed.timeline == expected.timeline
    assert parsed.notes == expected.notes


def test_c2s_empty_version_source_is_valid_zero_note_chart():
    """迁移 ``parseC2s / accepts an empty chart without throwing``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/parse/parseChart.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s,
    )

    parsed = parse_c2s(b"VERSION\t1.13.00\t1.13.00\n")
    assert parsed.notes == ()
    assert parsed.timeline.bpms == ()
    assert parsed.header.version_numbers == ((1, 13, 0), (1, 13, 0))


def test_c2s_reads_all_header_commands_and_default_resolution():
    """迁移 ``c2s/header.ts`` 的头部写入顺序与默认值。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/parse/parseChart.ts`` 与
    ``c2s/header.ts`` 的 C2S 契约。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s,
    )

    parsed = parse_c2s(
        _bytes(
            (
                "VERSION\t1.13.2\t2.7.0",
                "MUSIC\t42",
                "SEQUENCEID\t9",
                "DIFFICULT\tMASTER",
                "LEVEL\t14.5",
                "CREATOR\tchart maker",
                "BPM_DEF\t150\t170\t200\t220",
                "MET_DEF\t4\t3",
                "RESOLUTION\t192",
                "CLK_DEF\t7",
                "PROGJUDGE_BPM\t600",
                "PROGJUDGE_AER\t0.75",
                "TUTORIAL\t1",
            )
        )
    )
    header = parsed.header
    assert header.version_numbers == ((1, 13, 2), (2, 7, 0))
    assert header.music == 42
    assert header.sequence_id == 9
    assert header.difficult == "MASTER"
    assert header.level == 14.5
    assert header.creator == "chart maker"
    assert header.bpm_def == (150.0, 170.0, 200.0, 220.0)
    assert header.met_def == (4, 3)
    # 上游 RESOLUTION 命令没有 header write；owner 保持初始化值 384。
    assert header.resolution == 384
    assert header.clock_def == 7
    assert header.prog_judge_bpm == 600.0
    assert header.prog_judge_aer == 0.75
    assert header.tutorial is True


def test_c2s_wraps_arbitrary_binary_as_parse_result_or_chart_error():
    """迁移 ``wraps arbitrary binary input in ChartParseError``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/parse/parseChart.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        ChartParseError,
        parse_c2s,
    )

    junk = bytes((index * 37) & 255 for index in range(256))
    try:
        parsed = parse_c2s(junk)
    except ChartParseError:
        return
    assert parsed.notes == ()


def test_c2s_matches_lxchu_timeline_and_single_notes():
    """迁移 ``reads timeline events and single notes as the c2s reader does``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/parse/lxchu.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s,
    )

    source = _bytes(
        (
            "BPM\t0\t0\t193.000",
            "BPM\t8\t192\t120.625",
            "MET\t0\t0\t4\t4",
            "MET\t4\t0\t4\t3",
            "SFL\t134\t0\t192\t1.500000",
            "SLP\t2\t0\t96\t0.5\t1",
            "SLP\t2\t192\t96\t0.25\t0",
            "DCM\t3\t0\t48\t2.000000",
            "CLK\t0\t0",
            "TAP\t6\t0\t4\t4",
            "CHR\t6\t192\t2\t4\tUP",
            "HLD\t7\t0\t0\t4\t192",
            "HXD\t7\t96\t4\t2\t96\tCE",
            "FLK\t7\t192\t6\t3\tL",
            "MNE\t7\t288\t9\t1",
            "SLA\t8\t0\t0\t16\t384\t2",
            "TAP\t8\t96\t-2\t4",
            "TAP\t8\t192\t15\t2",
        ),
        crlf=True,
    )
    body = (
        "bpm 0 193",
        "beat 0 4/4",
        "speed:1 768..864 0.5",
        "speed 960..1056 0.25",
        "scroll 1152..1200 2",
        "beat 1536 3/4",
        "bpm 3264 120.625",
        "speed 51456..51648 1.5",
        "tap 2304 4-7",
        "tap 2496 2-5 ex up",
        "hold 2688..2880 0-3",
        "hold 2784..2880 4-5 ex center",
        "flick 2880 6-8",
        "mine 2976 9",
        "sla 3072..3456 0-15 2",
        "tap 3168 -2-1",
        "tap 3264 15-16",
    )
    for mirror in (False, True):
        _assert_same_domain(
            parse_c2s(source, mirror=mirror),
            _lxchu_score(body, mirror=mirror),
        )


def test_c2s_joins_slide_and_air_ladder_segments():
    """迁移 ``reads whole slides and crushes as c2s joins their segments``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/parse/lxchu.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s,
    )

    source = _bytes(
        (
            "BPM\t0\t0\t120.000",
            "SXD\t1\t0\t2\t4\t192\t8\t4\tSLD\tDW",
            "SLC\t1\t192\t8\t4\t192\t10\t4\tSLD",
            "SLD\t2\t0\t10\t4\t96\t12\t4\tSLD",
            "SLD\t3\t0\t0\t2\t384\t0\t2",
            "ALD\t4\t0\t3\t2\t0\t5.0\t384\t15\t2\t5.0\tBLK",
            "ALD\t5\t0\t15\t2\t0\t5.0\t192\t0\t1\t2.5\tBLK",
            "ALD\t6\t0\t0\t4\t48\t1.0\t96\t0\t4\t1.0",
        ),
        crlf=True,
    )
    body = (
        "bpm 0 120",
        "slide 384 2-5 ex down -> 576 8-11 ~> 768 10-13 -> 864 12-15",
        "slide 1152 0-1 -> 1536 0-1",
        "crush 1536 3-4 h5 black -> 1920 15-16 h5 -> 2112 0 h2.5",
        "crush 2304 0-3 h1 every 48 -> 2400 0-3 h1",
    )
    for mirror in (False, True):
        _assert_same_domain(
            parse_c2s(source, mirror=mirror),
            _lxchu_score(body, mirror=mirror),
        )


def test_c2s_attaches_air_hold_and_slide_to_parent_objects():
    """迁移 ``applies AIR, AIR-HOLD and AIR-SLIDE lines to the object above``。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/parse/lxchu.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s,
    )

    source = _bytes(
        (
            "BPM\t0\t0\t120.000",
            "TAP\t1\t0\t0\t4",
            "AIR\t1\t0\t0\t4\tTAP\tDEF",
            "SLD\t1\t0\t4\t4\t384\t8\t4\tSLD",
            "TAP\t1\t192\t12\t4",
            "ADR\t1\t192\t12\t4\tCHR\tDEF",
            "AUL\t2\t0\t8\t4\tSLD\tPNK",
            "TAP\t3\t0\t0\t4",
            "AHD\t3\t0\t0\t4\tTAP\t96\tGRN",
            "AHX\t3\t96\t0\t4\tAHD\t96",
            "AHD\t3\t192\t0\t4\tAHX\t96",
            "HLD\t4\t0\t0\t4\t192",
            "ASD\t4\t192\t0\t4\tHLD\t5.0\t192\t4\t4\t10.5\tPNK",
            "ASC\t5\t0\t4\t4\tASD\t10.5\t96\t-2\t4\t0.0\tDEF",
            "ALD\t6\t0\t3\t2\t0\t5.0\t96\t3\t2\t5.0\tRED",
            "ADL\t6\t96\t3\t2\tALD\tGRN",
        ),
        crlf=True,
    )
    body = (
        "bpm 0 120",
        "tap 384 0-3",
        "  air up",
        "slide 384 4-7 -> 768 8-11",
        "  air upleft pink",
        "tap 576 12-15",
        "tap 1152 0-3",
        "  airhold green -> 1248",
        "  airhold ~> 1344",
        "  airhold -> 1440",
        "hold 1536..1728 0-3",
        "  airslide h5 pink -> 1920 4-7 h10.5 ~> 2016 -2-1 h0",
        "crush 2304 3-4 h5 red -> 2400 3-4 h5",
        "  air downleft green",
    )
    parsed = parse_c2s(source)
    expected = _lxchu_score(body)
    assert parsed.timeline == expected.timeline
    for index in (0, 1, 2, 4, 5):
        assert parsed.notes[index] == expected.notes[index]
    # 上游 raw AIR-HOLD 只保留 shown 边界的 J50 joint，因此三次 AHD/AHX 命令
    # 在 score 中折叠为“shown 边界 + 最终 shown 状态”对应的两段。
    raw_hold = parsed.raw.notes[3]
    assert len(raw_hold.secondary_joints) == 1
    assert raw_hold.flag_24 == 1
    assert [
        (item.start_tick, item.end_tick, item.shown, item.color)
        for item in parsed.notes[3].attachments
    ] == [
        (1152, 1248, True, "green"),
        (1248, 1440, True, "default"),
    ]


def test_c2s_carries_tutorial_and_combo_tempo_header_metadata():
    """迁移 ``carries the tutorial flag and combo tempo`` 的 header 契约。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/parse/lxchu.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s,
    )

    source = _bytes(
        (
            "TUTORIAL\t1",
            "PROGJUDGE_BPM\t1200.000",
            "BPM\t0\t0\t120.000",
            "HLD\t1\t0\t0\t4\t384",
            "AHD\t2\t0\t0\t4\tHLD\t384",
        )
    )
    body = (
        "bpm 0 120",
        "hold 384..768 0-3",
        "  airhold -> 1152",
    )
    parsed = parse_c2s(source)
    expected = _lxchu_score(
        body,
        keys=(
            "&tutorial_3=1",
            "&combo_bpm_3=1200",
        ),
    )
    assert parsed.header.tutorial is True
    assert parsed.header.prog_judge_bpm == 1200.0
    assert parsed.score.document.tutorial is True
    assert parsed.score.document.combo_bpm == 1200.0
    _assert_same_domain(parsed, expected)
    assert LxchuLifecycle(parsed.score).judgments == LxchuLifecycle(expected).judgments
    without_combo = _lxchu_score(body)
    assert (
        LxchuLifecycle(parsed.score).judgments
        != LxchuLifecycle(without_combo).judgments
    )


def test_c2s_ignores_unknown_commands_and_normalizes_crlf():
    """迁移 ``ignores unknown keys/comments`` 与 ``accepts CRLF line ends`` 的 C2S 面。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/parse/lxchu.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s,
    )

    plain = parse_c2s(
        _bytes(
            (
                "BPM\t0\t0\t120.000",
                "TAP\t1\t0\t0\t4",
            )
        )
    )
    extended = parse_c2s(
        _bytes(
            (
                "# ignored",
                "",
                "X-UNKNOWN\t1\t2",
                "BPM\t0\t0\t120.000",
                "TAP\t1\t0\t0\t4",
            ),
            crlf=True,
        )
    )
    _assert_same_domain(plain, extended)


def test_c2s_mirror_matches_upstream_lane_and_air_direction_contract():
    """验证上游 ``expectSameScore(mirror=true)`` 的基本镜像语义。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/parse/lxchu.test.ts``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s,
    )

    parsed = parse_c2s(
        _bytes(
            (
                "BPM\t0\t0\t120.000",
                "TAP\t1\t0\t0\t4",
                "AIR\t1\t0\t0\t4\tTAP\tDEF",
                "SLD\t1\t0\t4\t4\t384\t8\t4\tSLD",
                "AUL\t2\t0\t8\t4\tSLD\tPNK",
            )
        ),
        mirror=True,
    )
    assert parsed.notes[0].lane == 12
    assert parsed.notes[0].attachments[0].direction == "up"
    assert parsed.notes[1].lane == 8
    assert parsed.notes[1].segments[0].lane == 4
    assert parsed.notes[1].attachments[0].direction == "upright"


def test_c2s_mirror_applies_to_air_slide_and_ladder_joints():
    """验证 ``c2s/score/production.ts`` 对所有 joint 的镜像。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/parse/lxchu.test.ts`` 的
    ``expectSameScore(mirror=true)``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s,
    )

    parsed = parse_c2s(
        _bytes(
            (
                "BPM\t0\t0\t120.000",
                "HLD\t4\t0\t0\t4\t192",
                "ASD\t4\t192\t0\t4\tHLD\t5.0\t192\t4\t4\t10.5\tPNK",
                "ASC\t5\t0\t4\t4\tASD\t10.5\t96\t-2\t4\t0.0\tDEF",
                "ALD\t6\t0\t3\t2\t0\t5.0\t96\t3\t2\t5.0\tRED",
            )
        ),
        mirror=True,
    )
    hold = parsed.notes[0]
    assert hold.lane == 12
    air_slide = hold.attachments[0]
    assert [segment.lane for segment in air_slide.segments] == [8, 14]
    crush = parsed.notes[1]
    assert crush.lane == 11
    assert crush.segments[0].lane == 11


def test_c2s_preserves_aso_type10_and_both_heights_in_canonical_record():
    """验证上游 ``produceNote`` 的 type10 双高度链未被领域对象折叠掉。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/parse/c2s/score/production.ts``
    的 ``case 10``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s,
    )

    parsed = parse_c2s(
        _bytes(
            (
                "BPM\t0\t0\t120.000",
                "ASO\t1\t0\t2\t4\t5.0\t7.5\t192\t6\t3\t8.0\t9.5\tRED",
            )
        )
    )
    record = parsed.records[0]
    assert record.type_code == 10
    assert record.secondary_type == -1
    assert record.start_tick == 384
    assert record.end_tick == 576
    assert record.height == 50
    assert record.height2 == 75
    assert record.color == "red"
    assert record.sample_step == 0
    assert [
        (segment.lane, segment.width, segment.height_tenths)
        for segment in record.segments
    ] == [(6, 3, 80)]
    assert record.segment_heights2 == (95,)


def test_c2s_difficulty_option_does_not_filter_c2s_commands():
    """适配 ``reads only the requested difficulty`` 的 C2S 契约。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/parse/lxchu.test.ts``。
    C2S 文件本身不按难度分段，``difficulty`` 只随解析结果传递。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s,
    )

    source = _bytes(
        (
            "BPM\t0\t0\t120.000",
            "TAP\t1\t0\t0\t4",
        )
    )
    easy = parse_c2s(source, difficulty=0)
    master = parse_c2s(source, difficulty=3)
    assert easy.timeline == master.timeline
    assert easy.notes == master.notes
    assert easy.score.document.difficulty.value == 0
    assert master.score.document.difficulty.value == 3


def test_c2s_postprocess_fits_note_heads_and_chain_joints():
    """迁移 ``c2s/score/laneFit.ts::fitLanes`` 的边界修正。

    来源：maimai-prober-frontend commit
    ``c51d089593d211e877a6deaa283f2fc13ae2f739``，
    ``packages/chunithm-chart-engine/src/chart/parse/c2s/score/laneFit.ts``。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s,
    )

    parsed = parse_c2s(
        _bytes(
            (
                "BPM\t0\t0\t120.000",
                "TAP\t1\t0\t-20\t4",
                "SLD\t1\t0\t30\t4\t192\t31\t4\tSLD",
            )
        )
    )
    assert parsed.notes[0].lane == 0
    assert parsed.notes[0].width == 1
    assert parsed.notes[1].lane == 30
    assert parsed.notes[1].width == 2
    assert parsed.notes[1].segments[0].lane == 28
    assert any(
        item.startswith("note-position-fixed:-20>0:4>1") for item in parsed.diagnostics
    )


def test_lxchu_format_line_contract():
    """迁移 ``lxchu.test.ts`` 的 format 行识别与兼容版本块。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu import (
        LxchuFormatError,
        is_lxchu,
        parse_lxchu,
    )

    assert is_lxchu(b"&format=lxchu/1\n&chart_3=\n")
    assert not is_lxchu(b"BPM\t0\t0\t120.000\n")
    for text in (
        "&id=1\n&chart_3=\n",
        "&format=lxchu/2\n&chart_3=\n",
    ):
        with pytest.raises(LxchuFormatError, match=r"line 1|首行"):
            parse_lxchu(text, ChuDifficulty.MASTER)
    minor = parse_lxchu(
        "&format=lxchu/1.4\n&chart_3=\nbpm 0 120\n",
        ChuDifficulty.MASTER,
    )
    assert minor.header.format_version == "1.4"
    assert minor.lines


def test_lxchu_extensions_crlf_and_body_error_lines_match_upstream():
    """迁移 ``lxchu.test.ts`` 的未知键/扩展行、CRLF 与正文错误行号块。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu import (
        LxchuFormatError,
    )

    def text(body: tuple[str, ...], keys: tuple[str, ...] = ()) -> str:
        return "\n".join(
            (
                "&format=lxchu/1",
                "&id=1",
                *keys,
                "",
                "&chart_3=",
                *body,
                "",
            )
        )

    plain_text = text(("bpm 0 120", "tap 384 0-3", "  air up"))
    plain = parse_lxchu_score(parse_lxchu(plain_text, ChuDifficulty.MASTER))
    extended_text = text(
        (
            "# opening",
            "bpm 0 120",
            "",
            "x-marker 0 intro",
            "  x-detail 1",
            "  air down",
            "tap 384 0-3",
            "  x-glow",
            "  air up",
        ),
        ("&x-editor=1", "&lv_3=13", "&unknown=value"),
    )
    for mirror in (False, True):
        plain_mirrored = parse_lxchu_score(
            parse_lxchu(plain_text, ChuDifficulty.MASTER),
            mirror=mirror,
        )
        extended = parse_lxchu_score(
            parse_lxchu(extended_text, ChuDifficulty.MASTER),
            mirror=mirror,
        )
        assert extended.timeline == plain_mirrored.timeline
        assert extended.notes == plain_mirrored.notes
    assert plain.notes

    crlf = parse_lxchu_score(
        parse_lxchu(
            text(("bpm 0 120", "hold 384..768 0-3", "  airhold -> 1152")).replace(
                "\n",
                "\r\n",
            ),
            ChuDifficulty.MASTER,
        )
    )
    lf = parse_lxchu_score(
        parse_lxchu(
            text(("bpm 0 120", "hold 384..768 0-3", "  airhold -> 1152")),
            ChuDifficulty.MASTER,
        )
    )
    assert crlf.timeline == lf.timeline
    assert crlf.notes == lf.notes

    cases = (
        (("drag 384 0-3",), 6),
        (("  air up",), 6),
        (("tap 384 0-3", "  air up", "  airhold -> 480"), 8),
        (
            ("tap 384 0-3", "  airhold -> 480", "  airhold pink -> 576"),
            8,
        ),
        (("tap 384 0-3", "  spin"), 7),
        (("crush 384 0-3 h1 ~> 480 0-3 h1",), 6),
        (("tap 384 0-3", "bpm 480 150"), 7),
        (("tap 384 0-16",), 6),
        (("hold 480..384 0-3",), 6),
        (("slide 384 0-3",), 6),
        (("tap 384 0-3 extra",), 6),
    )
    for body, line in cases:
        with pytest.raises(LxchuFormatError, match=f"line {line}"):
            parse_lxchu_score(
                parse_lxchu(
                    text(("bpm 0 120", *body)),
                    ChuDifficulty.MASTER,
                )
            )
    with pytest.raises(LxchuFormatError, match=r"line 3|combo_bpm"):
        parse_lxchu(text(("bpm 0 120",), ("&combo_bpm_3=0",)), ChuDifficulty.MASTER)
