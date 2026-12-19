"""AIR-HOLD、AIR-SLIDE 与 AIR band packet 契约。"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRATCH = ROOT / "local/scratch/chu_chart_video_poc"
CACHE = SCRATCH / "service-cache"


def _pack_with(entries: list[dict[str, object]], payload: bytes = b"") -> bytes:
    base = 12
    for _ in range(3):
        adjusted = [
            {**entry, "offset": base + int(entry["offset"])} for entry in entries
        ]
        index = json.dumps(
            {"version": 1, "engine": "chunithm", "entries": adjusted}
        ).encode()
        next_base = 12 + len(index)
        if next_base == base:
            break
        base = next_base
    return b"CHUNPACK" + struct.pack("<I", len(index)) + index + payload


def _model_entry(model_id: int) -> dict[str, object]:
    return {
        "name": f"note/model/{model_id}",
        "kind": "table",
        "offset": 0,
        "length": 0,
        "meta": {
            "units": 1,
            "initialKey": 34176,
            "layer": 30,
            "pass": 2,
            "widthBase": 255,
            "widthStepI32": 0,
            "meshes": [f"mesh/air-{model_id}"],
        },
    }


def _parse(chart: str):
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )

    return parse_lxchu_score(parse_lxchu(chart, ChuDifficulty.MASTER))


def test_air_hold_emits_head_body_tail_and_elements():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        AirRuntime,
    )

    ids = (158, 320, 306, 307, 354, 370)
    pack = read_pack(_pack_with([_model_entry(model_id) for model_id in ids]))
    chart = """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-3
  airhold -> 768
  airhold -> 1152
""".lstrip()
    result = AirRuntime(pack, _parse(chart)).evaluate(1.9)
    assert not result.unsupported
    models = {item.model for item in result.instances}
    assert "note/model/158" in models
    assert "note/model/320" in models
    assert "note/model/307" in models
    assert "note/model/354" in models
    assert "note/model/370" in models
    assert all(
        math.isfinite(value) for item in result.instances for value in item.world
    )


def test_air_slide_emits_head_nodes_and_three_band_layers():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        AirRuntime,
    )

    ids = (158, 354, 370)
    pack = read_pack(_pack_with([_model_entry(model_id) for model_id in ids]))
    chart = """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-3
  airslide h5 -> 768 0-3 h5
""".lstrip()
    result = AirRuntime(pack, _parse(chart)).evaluate(3.0)
    assert not result.unsupported
    assert result.instances
    assert {band.layer for band in result.bands} == {"body", "centre", "pulse"}
    assert all(len(band.vertices) % 6 == 0 for band in result.bands)
    assert all(
        math.isfinite(vertex.z) for band in result.bands for vertex in band.vertices
    )


def test_air_slide_pink_is_explicitly_unsupported():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        AirRuntime,
    )

    pack = read_pack(
        _pack_with([_model_entry(156), _model_entry(357), _model_entry(373)])
    )
    chart = """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-3
  airslide h5 pink -> 768 0-3 h5
""".lstrip()
    result = AirRuntime(pack, _parse(chart)).evaluate(3.0)
    assert "AIR-SLIDE pink variant" in result.unsupported
    assert not result.bands


def test_real_2862_air_slide_has_packets_at_95_seconds():
    main = CACHE / (
        "2832637f19cb453bb6b218e02f9d3d0dcca386708ea6fd0ada0f8bf9993f7eb0.bin"
    )
    chart_path = CACHE / (
        "f4cc741ce5670109746f659a113a7865552c6d97c5275fd1a9485a808e02da33.txt"
    )
    if not main.exists() or not chart_path.exists():
        pytest.skip("缺少本地 2862 样本")

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        AirRuntime,
    )

    score = _parse(chart_path.read_text(encoding="utf-8"))
    result = AirRuntime(read_pack(main.read_bytes()), score).evaluate(95.0)
    assert not result.unsupported
    assert result.instances
    assert result.bands
    assert result.uv_states
    assert all(
        math.isfinite(value) for item in result.instances for value in item.world
    )
