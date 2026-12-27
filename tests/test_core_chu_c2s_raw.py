"""C2S 原始内存布局、canonical dump 与完整 postProcess 合同。

来源：maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``，
``packages/chunithm-chart-engine/src/chart/parse/c2s/{document,decimal,float32,header,position,bpm,introsort}.ts``
及 ``c2s/score/{storage,common,tables,production,laneFit,postProcess,
loader,canonical}.ts``。
哈希与统计值由同一 commit 的上游 ``parseChart`` / ``canonicalizeScore`` 直接生成。
"""

from __future__ import annotations

import json
import hashlib

# 构造 fixture：上游仓库没有生产 C2S 文件，此组合覆盖 raw production 与全部
# postProcess 阶段，并由 commit c51d089 的 parseChart 输出生成固定哈希 oracle。
_COMPLEX_LINES = (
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
    "ALD\t6\t0\t3\t2\t0\t5.0\t96\t3\t2\t5.0\tRED",
    "ADL\t6\t96\t3\t2\tALD\tGRN",
)

_COMPLEX_STATS = (
    3,
    0,
    0,
    0,
    1,
    1,
    3,
    3,
    11,
    3,
    0,
    0,
    0,
    1,
    1,
    3,
    2,
    10,
    5,
    0,
    0,
    0,
    1,
    1,
    5,
    3,
    3,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
    1000,
    2000,
    3000,
    6000,
    5,
    0,
    0,
    96,
    0,
    101,
    2000,
    384,
    12500,
    2400,
    3,
    1,
    0,
    1,
    0,
    0,
    0,
    7,
    16,
    16,
    9,
    2,
    0,
    10,
    16,
    16,
    4,
    0,
    0,
    1,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
    0,
)

_STEP_HASHES = (
    "bef5cdfd94b0015a12e9a3a6254c03cfc9cf6229a938e187f6b3a697fb889b40",
    "bef5cdfd94b0015a12e9a3a6254c03cfc9cf6229a938e187f6b3a697fb889b40",
    "bef5cdfd94b0015a12e9a3a6254c03cfc9cf6229a938e187f6b3a697fb889b40",
    "b89e21eed525dd0a70539c39ad93e2965d54e829db77310bbecbad08f88cfc77",
    "b89e21eed525dd0a70539c39ad93e2965d54e829db77310bbecbad08f88cfc77",
    "48337c59e8ec930bf82acdeb573102c5ad4124bca20b64a3f50e61fe9bb4d750",
    "faad4508055997e65dbe1f70f059d12ef2484238014eeac17f8509d01f2c8e25",
    "38011d9b454944e71102bb75eab3a0590f177e3aa3c3a215a948049fd10bbcca",
    "38011d9b454944e71102bb75eab3a0590f177e3aa3c3a215a948049fd10bbcca",
    "38011d9b454944e71102bb75eab3a0590f177e3aa3c3a215a948049fd10bbcca",
    "974273177503afe6b4bf49a272e448edeec2cd9cf17df1c63432b00eef5638c4",
    "974273177503afe6b4bf49a272e448edeec2cd9cf17df1c63432b00eef5638c4",
    "5e2f9a5bfa8ec85a3db374e6a8862d1fb498908f254a8a42f4cd5158d50b2f5f",
)


def _source(lines: tuple[str, ...]) -> bytes:
    return ("\n".join(lines) + "\n").encode()


def _digest(parsed) -> str:
    encoded = json.dumps(
        parsed.canonical.to_dict(),
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def test_c2s_document_decimal_and_float32_port_contracts():
    """复刻 ``document.ts``、``commands.ts``、``decimal.ts`` 的基础语义。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        tokenize_line,
        decimal_float32_bits,
        read_document_lines_result,
    )

    raw = b"X\tbad\n\nTAP\t1\nBPM\t0\t0\t120\x00TAIL\n"
    complete = read_document_lines_result(raw)
    assert complete.success is True
    assert complete.lines_read == 4
    assert [(item.id, item.tokens) for item in complete.records] == [
        (21, (b"TAP", b"1")),
        (13, (b"BPM", b"0", b"0", b"120")),
    ]
    limited = read_document_lines_result(raw, 2)
    assert limited.success is False
    assert limited.records == ()
    assert limited.lines_read == 2

    tokenized = tokenize_line(b"TAP\t1\t2\ntrailing")
    assert tokenized.id == 21
    assert tokenized.valid is True
    assert tokenized.tokens == (b"TAP", b"1", b"2")

    assert decimal_float32_bits(b"1.0") == 1065353216
    assert decimal_float32_bits(b"-0") == 2147483648
    assert decimal_float32_bits(b"16777217") == 1266679808
    assert decimal_float32_bits(b"1e-30") == 228737632


def test_c2s_complex_canonical_and_postprocess_match_upstream():
    """完整夹具的 canonical SHA-256 连续锁定 owner/note/vector 全部字节。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s_chart,
    )

    parsed = parse_c2s_chart(_source(_COMPLEX_LINES))
    assert _digest(parsed) == (
        "5e2f9a5bfa8ec85a3db374e6a8862d1fb498908f254a8a42f4cd5158d50b2f5f"
    )
    assert parsed.statistics == _COMPLEX_STATS
    assert parsed.bpm_summary is not None
    assert parsed.bpm_summary.first == 120.0
    assert parsed.bpm_summary.minimum == 120.0
    assert parsed.bpm_summary.maximum == 180.0
    assert parsed.bpm_summary.mode == 120.00000762939453
    assert parsed.last_note is not None
    assert (
        parsed.last_note.measure,
        parsed.last_note.beat,
        parsed.last_note.time_ms,
    ) == (6.0, 1.0, 12500.0)
    assert parsed.last_event is not None
    assert (
        parsed.last_event.measure,
        parsed.last_event.beat,
        parsed.last_event.time_ms,
    ) == (16.0, 0.0, 32000.0)
    assert tuple(len(items) for items in parsed.lines) == (18, 69, 14, 53)
    assert len(parsed.clock_lines) == 1
    assert parsed.diagnostics == ({"sequence": 15, "kind": "air-parent-missing"},)
    assert parsed.next_sequence == 25
    assert parsed.serial == 5
    assert [
        (
            note.type_code,
            note.secondary_type,
            len(note.primary_ticks),
            len(note.primary_joints),
            len(note.secondary_ticks),
            len(note.secondary_joints),
            len(note.samples),
            (note.sla_at_start, note.sla_at_end),
            (note.flag_24, note.flag_8c),
        )
        for note in parsed.notes
    ] == [
        (0, 3, 0, 0, 0, 0, 0, (0, 0), (1, 0)),
        (2, 3, 64, 1, 0, 0, 0, (0, 0), (1, 0)),
        (0, -1, 0, 0, 0, 0, 0, (0, 0), (1, 0)),
        (0, 5, 0, 0, 48, 1, 0, (0, 0), (1, 0)),
        (1, 8, 32, 0, 48, 2, 0, (0, 0), (1, 0)),
        (9, 3, 0, 1, 0, 0, 0, (0, 0), (1, 0)),
    ]


def test_c2s_each_postprocess_prefix_matches_upstream_oracle():
    """0..12 步每一阶段后的完整 canonical 都与上游逐字节一致。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s_chart,
    )

    actual = tuple(
        _digest(
            parse_c2s_chart(
                _source(_COMPLEX_LINES),
                post_process_steps=steps,
            )
        )
        for steps in range(13)
    )
    assert actual == _STEP_HASHES


def test_c2s_mode_skip_serial_and_path_match_upstream():
    """mode=1 提前返回及 serial/path/mirror 选项写入 owner。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s_chart,
    )

    basic = b"BPM\t0\t0\t120.000\nTAP\t1\t0\t0\t4\nHLD\t2\t0\t0\t4\t384\n"
    skipped = parse_c2s_chart(
        basic,
        mode=1,
        mirror=False,
        post_process_steps=12,
    )
    assert skipped.score.post_processed == 0
    assert skipped.next_sequence == 1
    assert skipped.serial == 0
    assert _digest(skipped) == (
        "40625511e7d3fe3cfd034ede322298b899fe6d9acf8b16848a705a51d6fbcdc8"
    )

    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s.score import (
        common as score_common,
    )

    for mode in (0, 2, 4, 7):
        normal = parse_c2s_chart(basic, mode=mode)
        assert normal.score.post_processed == 12
        assert len(normal.notes) == 2
        assert score_common.i32(normal.score.run.owner, 0) == mode

    configured = parse_c2s_chart(
        basic,
        serial_base=7,
        path=b"\x01\x02\x03",
        mirror=True,
    )
    assert configured.score.post_processed == 12
    assert configured.next_sequence == 4
    assert configured.serial == 7
    assert configured.canonical.strings["0x8"] == "010203"
    assert _digest(configured) == (
        "190543bebd2e921fa24ae5b2d2985c55317eac64c35e5299a5ea558c6be2aa39"
    )


def test_c2s_header_only_chart_matches_upstream_clock_lines():
    """无 BPM/音符时仍按 CLK_DEF 生成单条 clockLine，并保留 header 位形。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        parse_c2s_chart,
    )

    source = _source(
        (
            "VERSION\t 1.13.00\t2.7.1",
            "MUSIC\t-42",
            "SEQUENCEID\t2147483647",
            "DIFFICULT\tMASTER",
            "LEVEL\t14.5",
            "CREATOR\tmaker",
            "BPM_DEF\t150\t170\t200\t220",
            "MET_DEF\t4\t3",
            "RESOLUTION\t192",
            "CLK_DEF\t7",
            "PROGJUDGE_BPM\t600",
            "PROGJUDGE_AER\t0.75",
            "TUTORIAL\t-1",
        )
    )
    parsed = parse_c2s_chart(source)
    assert _digest(parsed) == (
        "c518ae75a32aef98f47bdcb8c93019662466f13563bfd9c6c7e8d2521d5c71c0"
    )
    assert parsed.header.version == (b" 1.13.00", b"2.7.1")
    assert parsed.header.version_numbers == ((1, 13, 0), (2, 7, 1))
    assert parsed.header.music == -42
    assert parsed.header.resolution == 384
    assert parsed.header.tutorial is False
    assert parsed.bpm == ()
    assert parsed.bpm_summary is None
    assert tuple(len(items) for items in parsed.lines) == (2, 5, 2, 4)
    assert len(parsed.clock_lines) == 1


def test_c2s_all_category_three_slots_write_owner():
    """类别 3 的 44..88 全部命令写入连续 owner 槽。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        commands,
        parse_c2s_chart,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s.score import (
        common as score_common,
    )

    lines = [
        f"{commands.COMMAND_NAMES[identifier]}\t{identifier + 1000}"
        for identifier in range(44, 89)
    ]
    parsed = parse_c2s_chart(_source(tuple(lines)), post_process_steps=0)
    owner = parsed.score.run.owner
    assert tuple(
        score_common.i32(owner, 372 + index * 4) for index in range(45)
    ) == tuple(identifier + 1000 for identifier in range(44, 89))


def test_c2s_parse_entry_exposes_raw_canonical_and_lxchu_exports():
    """主入口返回真正的上游 canonical，且文档级导出保持可调用。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        is_lxchu,
        parse_lxchu_bytes,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.c2s import (
        RawCanonicalScore,
        parse_c2s,
        canonicalize_c2s,
        canonicalize_event_c2s,
    )

    parsed = parse_c2s(_source(("BPM\t0\t0\t120.000", "TAP\t1\t0\t0\t4")))
    assert isinstance(parsed.canonical, RawCanonicalScore)
    assert canonicalize_c2s(parsed) is parsed.canonical
    assert canonicalize_event_c2s(parsed) is parsed.event_canonical

    lxchu = b"&format=lxchu/1\n&id=1\n\n&chart_3=\nbpm 0 120\ntap 384 0-3\n"
    assert is_lxchu(lxchu) is True
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty

    assert parse_lxchu_bytes(lxchu, ChuDifficulty.MASTER).difficulty.value == 3
