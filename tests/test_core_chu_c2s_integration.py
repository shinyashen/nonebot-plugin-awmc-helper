"""C2S 自动分派、raw binding 与 lifecycle/renderer 接线合同。

来源：maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``，
``chart/{bind/hexByte.ts,worker/loadChart.ts,worker/computeChart.ts}``、
``chart/parse/{parseChart.ts,lxchu.ts}`` 与 ``chart/lifecycle/**``。
"""

from __future__ import annotations

import json
import hashlib

import pytest

# 构造夹具：上游没有生产 C2S 文件；这里组合 lxchu.test.ts 的 C2S 命令段，
# 覆盖 tutorial、多 BPM、速度、DCM、HOLD/SLIDE、普通 AIR、AIR-HOLD/AIR-SLIDE。
_C2S_LIFECYCLE_LINES = (
    "TUTORIAL\t1",
    "PROGJUDGE_BPM\t1200.000",
    "PROGJUDGE_AER\t0.75",
    "BPM\t0\t0\t120.000",
    "BPM\t16\t0\t180.000",
    "MET\t4\t0\t3\t4",
    "SFL\t1\t0\t2\t1.5",
    "SLP\t2\t0\t96\t0.5\t1",
    "DCM\t3\t0\t48\t2.0",
    "CLK\t3\t0",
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
)

_LIFECYCLE_EVENT_HASH = (
    "07e8d3f42cd0ac7dfef7380a26e51ffbcfa742a50f90dbfb3ee2e9d8692dfdb8"
)


def _source(lines: tuple[str, ...]) -> bytes:
    return ("\n".join(lines) + "\n").encode()


def test_hex_byte_matches_upstream_and_rejects_invalid_pairs():
    """迁移 ``bind/hexByte.test.ts`` 全部值域与非法 pair。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        hex_byte,
    )

    for value in range(256):
        text = f"{value:02x}"
        assert hex_byte(f"--{text}", 2) == value
        assert hex_byte(text.upper(), 0) == value
    assert hex_byte("ab--", 2) == 0

    for invalid in ("g0", "0-", "0", "é0", "-é"):
        with pytest.raises(ValueError, match="Invalid canonical hex"):
            hex_byte(invalid, 0)


def test_parse_chart_dispatches_lxchu_without_changing_existing_path():
    """``loadChart`` 的分派规则在 Python 入口复刻为 ``chart_format``。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_chart,
        chart_format,
        parse_lxchu_bytes,
        parse_lxchu_score,
    )

    source = b"&format=lxchu/1\n&id=1\n\n&chart_3=\nbpm 0 120\ntap 384 0-3\n"
    assert chart_format(source) == "lxchu"
    expected = parse_lxchu_score(
        parse_lxchu_bytes(source, ChuDifficulty.MASTER),
        mirror=True,
    )
    actual = parse_chart(source, difficulty=ChuDifficulty.MASTER, mirror=True)
    assert actual == expected
    assert actual.c2s is None


def test_parse_chart_dispatches_c2s_and_uses_raw_postprocess_score():
    """C2S 分派直接返回 raw postProcess 生成的 score，不回退旧领域近似。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_chart,
        chart_format,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s,
    )

    source = _source(_C2S_LIFECYCLE_LINES)
    assert chart_format(source) == "c2s"
    parsed = parse_c2s(source, difficulty=3, mirror=False)
    score = parse_chart(source, difficulty=3, mirror=False)
    assert score.notes == parsed.notes
    assert score.timeline == parsed.timeline
    assert score.c2s is not None
    assert score.c2s.chart.canonical == parsed.canonical


def test_parse_chart_normalizes_parse_error_payload_fields():
    """对应 ``handleChartRequest`` 的 ``ChartParseError`` 名称与 line 字段。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_chart,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        ChartParseError,
    )

    lxchu = b"&format=lxchu/1\nstray\n&chart_3=\nbpm 0 120\n"
    with pytest.raises(ChartParseError) as exc:
        parse_chart(lxchu)
    assert type(exc.value).__name__ == "ChartParseError"
    assert exc.value.line == 2
    assert str(exc.value)

    c2s = b"BPM\t0\t0\tnot-a-number\n"
    with pytest.raises(ChartParseError) as c2s_exc:
        parse_chart(c2s)
    assert c2s_exc.value.line is None


def test_c2s_score_binding_preserves_raw_owner_ticks_sequences_and_lines():
    """lifecycle/renderer 消费的 score 不静默丢失 raw postProcess 字段。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuScore,
        barline_ticks,
        chart_last_tick,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        bridge,
        parse_c2s,
    )

    parsed = parse_c2s(_source(_C2S_LIFECYCLE_LINES))
    score = parsed.score
    assert isinstance(score, LxchuScore)
    binding = score.c2s
    assert binding is not None
    assert binding.chart is parsed.raw
    assert binding.owner == bytes(parsed.raw.score.run.owner)
    assert binding.owner_canonical == parsed.canonical.hex
    assert binding.statistics == parsed.raw.statistics
    assert binding.lines == parsed.raw.lines
    assert binding.clock_lines == parsed.raw.clock_lines
    assert binding.note_sequences == tuple(item.sequence for item in parsed.raw.notes)
    assert binding.next_sequence == parsed.raw.next_sequence
    assert binding.serial == parsed.raw.serial
    assert binding.bpm_records == bytes(parsed.raw.score.run.bpm)
    raw_barline_ticks = tuple(
        bridge.position_tick(line.position) for line in parsed.raw.lines[2]
    )
    assert score.timeline.canonical_barline_ticks == raw_barline_ticks
    assert barline_ticks(score.timeline, chart_last_tick(score)) == raw_barline_ticks
    assert parsed.raw.last_event is not None
    assert chart_last_tick(score) == bridge.position_tick(parsed.raw.last_event)
    assert len(score.notes) == len(binding.raw_notes)

    raw_ticks = [
        tick
        for note in binding.raw_notes
        for tick in (*note.primary_ticks, *note.secondary_ticks)
    ]
    assert any(not tick.judged for tick in raw_ticks)
    assert any(tick.judged for tick in raw_ticks)
    for note in binding.raw_notes:
        positions = [note.start, note.end, note.air_end]
        positions.extend(joint.position for joint in note.primary_joints)
        positions.extend(joint.position for joint in note.secondary_joints)
        positions.extend(sample.position for sample in note.samples)
        positions.extend(tick.position for tick in note.primary_ticks)
        positions.extend(tick.position for tick in note.secondary_ticks)
        for position in positions:
            assert score.timeline.ms_at_tick(bridge.position_tick(position)) == (
                position.time_ms
            )


def test_c2s_lifecycle_uses_raw_ticks_and_matches_upstream_event_bake():
    """零配置上游差分夹具锁定 raw ticks 驱动的完整生命周期事件。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuJudgePart,
        LxchuLifecycle,
        JudgeTimingConfig,
        LxchuRenderSettings,
        parse_chart,
    )

    score = parse_chart(_source(_C2S_LIFECYCLE_LINES))
    config = JudgeTimingConfig.from_bytes(bytes(0xB0C))
    lifecycle = LxchuLifecycle(
        score,
        LxchuRenderSettings(
            speed_row=0,
            speed=0.8,
            judge_config=config,
        ),
    )
    assert lifecycle.c2s is score.c2s
    assert lifecycle.score.c2s is score.c2s

    event_contract = {
        "steps": lifecycle.steps,
        "judgments": [
            (
                item.step,
                item.note_index,
                item.result,
                item.phase,
                int(item.part),
                item.component.value,
                item.element,
                item.control,
            )
            for item in lifecycle.judgments
        ],
        "air_model_events": [
            (
                round(event.time_seconds * 120),
                event.note,
                event.part,
                event.shown,
            )
            for event in lifecycle.score.air_model_events
        ],
        "band_events": [
            (round(event.time_seconds * 120), event.note, event.state)
            for event in lifecycle.score.band_events
        ],
        "slide_events": [
            (round(event.time_seconds * 120), event.note, event.mode)
            for event in lifecycle.score.slide_events
        ],
        "air_band_events": [
            (round(event.time_seconds * 120), event.note, event.mode)
            for event in lifecycle.score.air_band_events
        ],
    }
    digest = hashlib.sha256(
        json.dumps(event_contract, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert digest == _LIFECYCLE_EVENT_HASH
    assert len(lifecycle.judgments) == 100
    assert len(lifecycle.score.air_model_events) == 59
    assert len(lifecycle.score.band_events) == 2
    assert len(lifecycle.score.slide_events) == 3
    assert len(lifecycle.score.air_band_events) == 8

    raw_hold = lifecycle.c2s.raw_notes[3]
    expected_ticks = sum(tick.judged for tick in raw_hold.secondary_ticks)
    actual_ticks = sum(
        1
        for item in lifecycle.judgments
        if item.note_index == 3
        and item.part is LxchuJudgePart.SECONDARY
        and item.phase == 1
        and not item.element
    )
    assert actual_ticks == expected_ticks

    assert lifecycle.snapshot(420) == lifecycle.snapshot(420)
    assert lifecycle.judgments_between(300, 500) == lifecycle.judgments_between(
        300, 500
    )


def test_c2s_renderer_crush_samples_use_raw_sample_records():
    """renderer 的 CRUSH 插值样本直接消费 raw ``sampleJoints``。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        note_runtime,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_chart,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        bridge,
    )

    source = _source(
        (
            "BPM\t0\t0\t120.000",
            "ALD\t1\t0\t3\t2\t24\t5.0\t384\t15\t2\t7.5\tBLK",
        )
    )
    score = parse_chart(source)
    raw_samples = score.c2s.raw_notes[0].samples
    runtime = object.__new__(note_runtime.NoteRuntime)
    runtime.score = score
    actual = runtime._crush_samples(score.notes[0], 0)
    assert [
        (sample.tick, sample.lane, sample.width, sample.height) for sample in actual
    ] == [
        (
            bridge.position_tick(sample.position),
            sample.lane,
            sample.width,
            sample.height,
        )
        for sample in raw_samples
    ]


def test_c2s_type10_air_solid_fails_explicitly_in_lifecycle():
    """上游 ``runs.ts`` 对 AirSolidNote 没有生命周期，不能静默降级成 CRUSH。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        UnsupportedNoteClassError,
        parse_chart,
    )

    score = parse_chart(
        _source(
            (
                "BPM\t0\t0\t120.000",
                "ASO\t1\t0\t2\t4\t5.0\t7.5\t192\t6\t3\t8.0\t9.5\tRED",
            )
        )
    )
    with pytest.raises(UnsupportedNoteClassError) as exc:
        LxchuLifecycle(score)
    assert exc.value.class_name == "AirSolidNote"
    assert exc.value.record == 0


def test_c2s_plain_air_on_air_ladder_fails_in_motion_build():
    """上游 ``airModelFor`` 拒绝 AIR-LADDER 上的普通 AIR 父类型。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        motion_tracks,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_chart,
    )

    score = parse_chart(
        _source(
            (
                "BPM\t0\t0\t120.000",
                "ALD\t1\t0\t3\t2\t0\t5.0\t384\t15\t2\t5.0\tBLK",
                "ADL\t1\t384\t15\t2\tALD\tGRN",
            )
        )
    )
    lifecycle = LxchuLifecycle(score)
    with pytest.raises(ValueError, match="AIR part on a parent of type 9"):
        motion_tracks.MotionTrackSet.build(score, lifecycle)
