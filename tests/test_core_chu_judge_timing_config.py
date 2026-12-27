"""落雪 ``chart/bind/config.test.ts`` 的迁移。"""

from __future__ import annotations

import struct

import pytest


def test_judge_bind_rows_select_by_difficulty_and_negate_limits():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.judge_timing_config import (  # noqa: E501
        bind_rows_from_config,
    )

    config = bytearray(0xB0C)
    for row in range(8):
        base = 0x580 + 56 * row
        struct.pack_into("<i", config, base, 1)
        struct.pack_into("<i", config, base + 4, row % 2)
        struct.pack_into("<f", config, base + 8, row + 0.5)
        struct.pack_into("<f", config, base + 28, row + 0.25)
        struct.pack_into("<f", config, base + 32, 10 + row)
        struct.pack_into("<f", config, base + 52, 20 + row)
    easy = bind_rows_from_config(bytes(config), 0)
    hard = bind_rows_from_config(bytes(config), 3)
    assert [row.early_limit for row in easy] == [
        -0.5,
        -2.5,
        -4.5,
        -6.5,
    ]
    assert [row.early_limit for row in hard] == [
        -1.5,
        -3.5,
        -4.5,
        -6.5,
    ]
    assert hard[0] == type(hard[0])(
        enable=True,
        unify=True,
        early_limit=-1.5,
        early_floor=-1.25,
        late_floor=21,
        late_limit=11,
    )
    assert easy[0].unify is False


def test_judge_timing_ini_empty_fallbacks_and_derived_words():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.judge_timing_config import (  # noqa: E501
        _tables,
        compile_judge_timing_ini,
    )

    config = compile_judge_timing_ini(b"")
    assert len(config) == 0xB0C
    tables = _tables()
    for entry in tables["int_keys"]:
        assert (
            struct.unpack_from(
                "<i",
                config,
                (1 + entry["index"]) * 4,
            )[0]
            == entry["fallback"]
        )
    for entry in tables["float_keys"]:
        assert (
            struct.unpack_from(
                "<I",
                config,
                (63 + entry["index"]) * 4,
            )[0]
            == entry["fallbackBits"]
        )
    for destination, source in tables["derived"]:
        assert (
            struct.unpack_from("<I", config, destination * 4)[0]
            == struct.unpack_from("<I", config, source * 4)[0]
        )


def test_judge_timing_ini_duplicate_case_and_single_rounding():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.judge_timing_config import (  # noqa: E501
        _tables,
        compile_judge_timing_ini,
    )

    tables = _tables()
    tap = next(
        entry
        for entry in tables["float_keys"]
        if entry["section"] == "TAP.EASY" and entry["key"] == "FAST_MIS"
    )
    cut = next(
        entry
        for entry in tables["int_keys"]
        if entry["section"] == "TAP.EASY" and entry["key"] == "CUT"
    )
    config = compile_judge_timing_ini(
        (
            "[TAP.EASY]\r\n"
            "fast_mis = 1.0\r\n"
            "CUT = 7 ; note\r\n"
            "[TAP.EASY]\r\n"
            "FAST_MIS = 0.10000000521540641784667968749999"
        ).encode("shift_jis")
    )
    assert struct.unpack_from("<i", config, (1 + cut["index"]) * 4)[0] == 7
    assert struct.unpack_from("<I", config, (63 + tap["index"]) * 4)[0] == 0x3DCCCCCD


def test_judge_timing_ini_rejects_non_numbers():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.judge_timing_config import (  # noqa: E501
        compile_judge_timing_ini,
    )

    with pytest.raises(ValueError, match="invalid integer"):
        compile_judge_timing_ini(b"[TAP.EASY]\nCUT = x\n")
    with pytest.raises(ValueError, match="invalid number"):
        compile_judge_timing_ini(b"[TAP.EASY]\nFAST_MIS = .\n")
