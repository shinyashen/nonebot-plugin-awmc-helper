"""AIR 观测状态、唯一 producer 与 canonical band packet 契约。"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path
from dataclasses import replace

import pytest

ROOT = Path(__file__).parents[1]
CAMERA_A = (
    1.0,
    0.0,
    0.0,
    0.0,
    0.0,
    0.9620936512947083,
    -0.27271944284439087,
    -42.83967971801758,
    0.0,
    0.27271944284439087,
    0.9620936512947083,
    -57.87712860107422,
    0.0,
    0.0,
    0.0,
    1.0,
)
CAMERA_B = (
    2.298853635787964,
    0.0,
    0.0,
    0.0,
    0.0,
    4.086851119995117,
    0.0,
    0.0,
    0.0,
    0.0,
    -1.0006670951843262,
    -1.0006670951843262,
    0.0,
    0.0,
    -1.0,
    0.0,
)


def _sort_depth():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sort_depth import (
        SortDepthEnvironment,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_camera import (  # noqa: E501
        FIELD_CAMERA_UP,
        FIELD_CAMERA_EYE,
        FIELD_VIEW_PROJECTION,
        FieldCameraFrame,
    )

    return FieldCameraFrame(
        camera_a=CAMERA_A,
        camera_b=CAMERA_B,
        view_projection=FIELD_VIEW_PROJECTION,
        eye=FIELD_CAMERA_EYE,
        up=FIELD_CAMERA_UP,
        environment=SortDepthEnvironment(fpcw=0x037F, mxcsr=0x1F80),
        sample_sha256="",
        initial_sha256="",
    ).sort_depth_camera()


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


def _model_entry(name: int | str) -> dict[str, object]:
    entry_name = f"note/model/{name}"
    return {
        "name": entry_name,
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
            "meshes": [f"mesh/air-{entry_name.rsplit('/', 1)[-1]}"],
        },
    }


def _band_entry(name: str, layer: int) -> dict[str, object]:
    return {
        "name": name,
        "kind": "table",
        "offset": 0,
        "length": 0,
        "meta": {
            "initialKey": 34176,
            "layer": layer,
            "pass": 2,
            "sortPosition": [0, 0, 0],
            "sortDistanceOffset": 0,
        },
    }


def _parse(chart: str):
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )

    return parse_lxchu_score(parse_lxchu(chart, ChuDifficulty.MASTER))


def _observed(
    score,
    *,
    parts: tuple[int, ...] = (),
    mode: int | None = None,
    part_states: dict[int, bool] | None = None,
):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.lxchu_events import (  # noqa: E501
        LxchuAirBandEvent,
        LxchuAirModelEvent,
    )

    states = part_states or dict.fromkeys(parts, True)
    model_events = tuple(
        LxchuAirModelEvent(0.0, 0, part, shown) for part, shown in states.items()
    )
    band_events = (LxchuAirBandEvent(0.0, 0, mode),) if mode is not None else ()
    return replace(
        score,
        air_model_events=model_events,
        air_band_events=band_events,
    )


def test_air_without_observed_model_events_hard_fails():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        AirRuntime,
        AirRuntimeError,
    )

    chart = """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-3
  air up
""".lstrip()
    pack = read_pack(_pack_with([_model_entry(158)]))
    with pytest.raises(AirRuntimeError, match="airmodel"):
        AirRuntime(pack, _parse(chart)).evaluate(1.9)


def test_plain_air_is_one_canonical_instance_group():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        PLAIN_AIR_PART,
        AirRuntime,
    )

    chart = """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-3
  air up
""".lstrip()
    score = _observed(_parse(chart), parts=(PLAIN_AIR_PART,))
    pack = read_pack(_pack_with([_model_entry(158)]))
    result = AirRuntime(pack, score).evaluate(1.9)
    assert [item.model for item in result.instances] == ["note/model/158"]
    assert result.instances[0].sort_joint == result.instances[0].world


def test_plain_air_uses_live_part_cutoff_visibility():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuPlayTimeline,
        create_play_states,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        PLAIN_AIR_PART,
        AirRuntime,
    )

    chart = """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-3
  air up
""".lstrip()
    score = _observed(_parse(chart), parts=(PLAIN_AIR_PART,))
    pack = read_pack(_pack_with([_model_entry(158)]))
    states = create_play_states(LxchuPlayTimeline(score))
    states.set_playing(True)
    states.model(0, PLAIN_AIR_PART, 0, 1)
    runtime = AirRuntime(pack, score, live=states.live)

    assert len(runtime.evaluate(1.9).instances) == 1
    states.judged(0, True, 240)
    assert len(runtime.evaluate(1.9).instances) == 1
    states.judged(0, True, 228)
    assert runtime.evaluate(1.9).instances == ()


def test_air_hold_reads_each_observed_part_and_tint_variant():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        AIR_HOLD_BODY_PART,
        AIR_HOLD_HEAD_PART,
        AIR_HOLD_TAIL_PART,
        AIR_HOLD_PLAIN_PART,
        AirRuntime,
    )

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
    score = _observed(
        _parse(chart),
        part_states={
            AIR_HOLD_HEAD_PART: True,
            AIR_HOLD_BODY_PART: True,
            AIR_HOLD_TAIL_PART: True,
            AIR_HOLD_PLAIN_PART: True,
            0: True,
            1: False,
            2: True,
            3: False,
        },
        mode=0,
    )
    ids = (158, "320~0", 306, "307~0", 354, 355, 370, 371)
    pack = read_pack(_pack_with([_model_entry(model_id) for model_id in ids]))
    result = AirRuntime(pack, score).evaluate(1.9)
    models = {item.model for item in result.instances}
    assert {
        "note/model/158",
        "note/model/320~0",
        "note/model/306",
        "note/model/307~0",
        "note/model/354",
    } <= models
    assert "note/model/370" not in models
    assert "note/model/371" not in models
    assert not result.unsupported
    plain = next(item for item in result.instances if item.model == "note/model/306")
    body = next(item for item in result.instances if item.model == "note/model/320~0")
    assert plain.sort_joint != plain.world
    assert body.sort_joint == body.world


def test_air_hold_body_requires_observed_tint():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        AIR_HOLD_BODY_PART,
        AirRuntime,
        AirRuntimeError,
    )

    chart = """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-3
  airhold -> 768
""".lstrip()
    score = _observed(_parse(chart), parts=(AIR_HOLD_BODY_PART,))
    pack = read_pack(
        _pack_with(
            [
                _model_entry(158),
                _model_entry("320~0"),
                _model_entry(357),
                _model_entry(373),
            ]
        )
    )
    with pytest.raises(AirRuntimeError, match="tint"):
        AirRuntime(pack, score).evaluate(1.9)


def test_air_slide_nodes_bands_and_sort_packet_follow_observed_mode():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        AIR_SLIDE_HEAD_PART,
        AirRuntime,
    )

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
    score = _observed(
        _parse(chart),
        part_states={AIR_SLIDE_HEAD_PART: True, 0: True, 1: False},
        mode=1,
    )
    ids = (158, 354, 370)
    pack = read_pack(
        _pack_with(
            [_model_entry(model_id) for model_id in ids]
            + [
                _band_entry("note/band/slide/3/11", 30),
                _band_entry("note/band/slide/3/4", 28),
                _band_entry("note/band/slide/2/12", 30),
            ]
        )
    )
    result = AirRuntime(
        pack,
        score,
        sort_depth_camera=_sort_depth(),
    ).evaluate(3.0)
    models = {item.model for item in result.instances}
    assert "note/model/158" in models
    assert "note/model/354" in models
    assert "note/model/370" not in models
    assert [band.layer for band in result.bands] == ["body", "centre", "pulse"]
    assert [band.profile for band in result.bands] == [
        "note/band/slide/3/11",
        "note/band/slide/3/4",
        "note/band/slide/2/12",
    ]
    assert all(band.pass_index == 2 for band in result.bands)
    expected_depth = _sort_depth().primitive((0, 0, 0), 0)
    assert all(band.depth == pytest.approx(expected_depth) for band in result.bands)
    assert all(
        math.isfinite(value)
        for band in result.bands
        for vertex in band.vertices
        for value in (vertex.x, vertex.y, vertex.z, vertex.u, vertex.v)
    )
    body_alpha = {(vertex.color >> 24) & 0xFF for vertex in result.bands[0].vertices}
    assert body_alpha == {80}


def test_air_slide_pink_remains_explicitly_unsupported():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        AirRuntime,
        unsupported_air_semantics,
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
    score = _parse(chart)
    assert unsupported_air_semantics(score) == ("AIR-SLIDE pink variant",)
    result = AirRuntime(read_pack(_pack_with([])), score).evaluate(3.0)
    assert result.unsupported == ("AIR-SLIDE pink variant",)
    assert not result.bands


def test_render_rejects_pink_air_slide_before_effect_setup(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import service
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.errors import (
        ChartVideoUnsupportedError,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        unsupported_air_semantics,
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
    document = parse_lxchu(chart, ChuDifficulty.MASTER)
    score = parse_lxchu_score(document)

    class _Store:
        def __init__(self, _cache_dir):
            self.cache_dir = _cache_dir

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def engine(self, **_kwargs):
            return SimpleNamespace(
                manifest=SimpleNamespace(
                    release="test",
                    stage_url="",
                ),
                judge_timing=b"",
            )

        def chart(self, _music_id):
            return chart

        def chart_assets(self, *_args, **_kwargs):
            return SimpleNamespace(audio=None, jacket=None)

    class _JudgeTiming:
        autoplay_threshold_ms = 0.0

        @classmethod
        def from_bytes(cls, _raw):
            return cls()

    class _Lifecycle:
        def __init__(self, value, _settings):
            self.score = value

    monkeypatch.setattr(service, "ChartResourceStore", _Store)
    monkeypatch.setattr(service, "JudgeTimingConfig", _JudgeTiming)
    monkeypatch.setattr(service, "LxchuLifecycle", _Lifecycle)
    # 该用例只验证 AIR 语义预检发生在 effect 之前；不要在无 ffmpeg 的 CI
    # runner 上提前停在环境检查。
    monkeypatch.setattr(service.shutil, "which", lambda _name: "/fake/ffmpeg")

    assert unsupported_air_semantics(score) == ("AIR-SLIDE pink variant",)
    with pytest.raises(ChartVideoUnsupportedError, match="AIR-SLIDE pink variant"):
        service.render_chunithm_chart_video(
            music_id=1,
            difficulty=3,
            cache_dir=tmp_path / "cache",
            out_path=tmp_path / "out.mp4",
        )
    assert not (tmp_path / "out.mp4").exists()


def test_air_band_chain_v_zero_depth_and_tiny_segment_split():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        AirBandStatics,
        _AirPoint,
        air_band_layers,
    )

    pack = read_pack(
        _pack_with(
            [
                _band_entry("note/band/slide/3/11", 30),
                _band_entry("note/band/slide/3/4", 28),
                _band_entry("note/band/slide/2/12", 30),
            ]
        )
    )
    timeline = _parse(
        """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-3
""".lstrip()
    ).timeline
    points = (
        _AirPoint(8.0, 4.0, 1.5, -300.0, 1000.0, 1),
        _AirPoint(8.0, 4.0, 1.5, -250.0, 2000.0, 0),
        _AirPoint(8.0, 4.0, 1.5, -200.0, 3000.0, 1),
    )
    statics = AirBandStatics()
    bands = air_band_layers(
        pack=pack,
        timeline=timeline,
        points=points,
        mode=2,
        narrow=0,
        profiles=(
            "note/band/slide/3/11",
            "note/band/slide/3/4",
            "note/band/slide/2/12",
        ),
        priority=12,
        now_ms=2000.0,
        sort_depth_camera=_sort_depth(),
        statics=statics,
    )
    assert [band.layer for band in bands] == ["body", "centre", "pulse"]
    # laneX 将 lane-unit 坐标转换成世界空间；body 半宽不是旧实现的 width/2。
    assert all(abs(vertex.x) <= 3.0 for vertex in bands[0].vertices)
    # chain V 保持累计时间比例，而不是每段重置为 0..1。
    assert 0.5 in {vertex.v for vertex in bands[0].vertices}
    # mode 2 分别使用 body alpha 3 和 edge alpha 128。
    assert {(vertex.color >> 24) & 0xFF for vertex in bands[0].vertices} == {3}
    assert {(vertex.color >> 24) & 0xFF for vertex in bands[2].vertices} == {128}
    # now 落在第二段起点，触发 zero-depth 拆分，因此第二段产生两个 body quad。
    assert len(bands[0].vertices) == 18
    assert statics.zero_depth == -65.0
    air_band_layers(
        pack=pack,
        timeline=timeline,
        points=points,
        mode=2,
        narrow=0,
        profiles=(
            "note/band/slide/3/11",
            "note/band/slide/3/4",
            "note/band/slide/2/12",
        ),
        priority=12,
        now_ms=3000.0,
        sort_depth_camera=_sort_depth(),
        statics=statics,
    )
    assert statics.zero_depth == -65.0


def test_air_band_edge_strip_uses_upstream_96_source_half_width():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        _AirPoint,
        air_band_layers,
    )

    pack = read_pack(_pack_with([_band_entry("note/band/slide/2/13", 30)]))
    timeline = _parse(
        """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-3
""".lstrip()
    ).timeline
    points = (
        _AirPoint(8.0, 4.0, 1.0, -100.0, 1000.0, 0),
        _AirPoint(8.0, 4.0, 1.0, -200.0, 2000.0, 1),
    )
    normal = air_band_layers(
        pack=pack,
        timeline=timeline,
        points=points,
        mode=0,
        narrow=0,
        profiles=(None, None, "note/band/slide/2/13"),
        priority=12,
        now_ms=1000.0,
        sort_depth_camera=_sort_depth(),
        generator_head=False,
        v_min=0.09399998188018799,
        v_max=0.09399998188018799,
    )[0]
    narrow = air_band_layers(
        pack=pack,
        timeline=timeline,
        points=points,
        mode=0,
        narrow=1,
        profiles=(None, None, "note/band/slide/2/13"),
        priority=12,
        now_ms=1000.0,
        sort_depth_camera=_sort_depth(),
        generator_head=False,
        v_min=0.09399998188018799,
        v_max=0.09399998188018799,
    )[0]
    first_quad = normal.vertices[:4]
    first_quad_narrow = narrow.vertices[:4]
    assert max(vertex.x for vertex in first_quad) - min(
        vertex.x for vertex in first_quad
    ) == pytest.approx(3.9200000762939453)
    assert max(vertex.x for vertex in first_quad_narrow) - min(
        vertex.x for vertex in first_quad_narrow
    ) == pytest.approx(1.9600000381469727)
    assert {vertex.v for vertex in normal.vertices} == {0.09399998188018799}


def test_air_hold_parent_uses_body_end_and_observed_elements():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        AIR_HOLD_HEAD_PART,
        AirRuntime,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_runtime import (  # noqa: E501
        note_depth,
    )

    chart = """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
hold 384..768 0-3
  airhold -> 1152
  airhold -> 1536
""".lstrip()
    score = _observed(
        _parse(chart),
        part_states={
            AIR_HOLD_HEAD_PART: True,
            0: True,
            1: True,
            2: True,
            3: True,
        },
        mode=1,
    )
    pack = read_pack(
        _pack_with(
            [
                _model_entry(158),
                _model_entry(354),
                _model_entry(370),
            ]
        )
    )
    result = AirRuntime(pack, score).evaluate(3.0)
    head = next(item for item in result.instances if item.model == "note/model/158")
    parent = score.notes[0]
    body_end_ms = score.timeline.ms_at_tick(parent.body_end_tick)
    chain_end_ms = score.timeline.ms_at_tick(parent.end_tick)
    assert head.world[11] == pytest.approx(
        note_depth(score.timeline, body_end_ms, 3000.0)
    )
    assert head.world[11] != pytest.approx(
        note_depth(score.timeline, chain_end_ms, 3000.0)
    )
    assert head.sort_joint == head.world
    assert sum(item.model == "note/model/354" for item in result.instances) == 2
    assert sum(item.model == "note/model/370" for item in result.instances) == 2


def test_air_slide_skips_nonclosed_nodes_even_with_observed_event():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_runtime import (  # noqa: E501
        AirRuntime,
    )

    chart = """
&format=lxchu/1
&title=TEST
&artist=TEST
&lv_3=1
&chart_3=
bpm 0 120
tap 384 0-3
  airslide h5 -> 576 4-7 h5 ~> 768 8-11 h5
""".lstrip()
    score = _observed(
        _parse(chart),
        part_states={0: True, 1: True, 2: True, 3: True},
    )
    pack = read_pack(
        _pack_with(
            [
                _model_entry(158),
                _model_entry(354),
                _model_entry(370),
            ]
        )
    )
    result = AirRuntime(pack, score).evaluate(3.0)
    assert sum(item.model == "note/model/354" for item in result.instances) == 1
    assert sum(item.model == "note/model/370" for item in result.instances) == 1
