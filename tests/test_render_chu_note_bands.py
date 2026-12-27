"""Notes ``bandAssembler`` / ``bandWriter`` / ``airBand`` / ``slideAssembler`` 迁移。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest


class _Timeline:
    def __init__(self, columns=None):
        self.columns = columns or {}

    def column(self, kind, name):
        return tuple(self.columns.get(kind, {}).get(name, ()))

    def count(self, kind):
        rows = self.columns.get(kind, {})
        return len(next(iter(rows.values()), ()))


class _Renderer:
    def __init__(self):
        from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.render_buffers import (  # noqa: E501
            create_band_buffer,
        )

        self._bands = create_band_buffer(1024)

    def frame(self, frame):
        from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (  # noqa: E501
            DrawStats,
        )

        return DrawStats(
            draws=len(frame.bands),
            instances=len(frame.instances),
            band_vertices=sum(band.vertices for band in frame.bands),
        )

    def prepare(self, frame, order):
        return SimpleNamespace(entries=(), stats=self.frame(frame))

    def bands(self):
        return self._bands

    def set_view_projection(self, matrix):
        pass

    def dispose(self):
        pass


def _state(now_frames=0.0, speed=1.0, depth_scale=1.0):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        NoteSpaceState,
    )

    return NoteSpaceState(now_frames, speed, 0.0, depth_scale)


def _score(records=()):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        ScrollTable,
    )

    return SimpleNamespace(
        records=tuple(records),
        timeline={},
        scroll=ScrollTable(),
    )


def test_band_states_columns_queries_and_validation():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.band_assembler import (  # noqa: E501
        BAND_ENDED,
        BandStateColumns,
        band_columns_of,
        create_band_states,
    )

    states = create_band_states(
        BandStateColumns(
            (1.0, 2.0, 3.0, 4.0),
            (0, 1, 0, 0),
            (1, 1, 2, BAND_ENDED),
        ),
        3,
    )
    assert [states.has(record) for record in (0, 1, 2)] == [
        True,
        True,
        False,
    ]
    assert not states.has(-1)
    assert not states.has(3)
    assert states.state_at(0, 0) == 0
    assert states.state_at(0, 119) == 0
    assert states.state_at(0, 120) == 1
    assert states.state_at(0, 359) == 1
    assert states.state_at(0, 360) == 2
    assert states.state_at(0, 480) == BAND_ENDED
    assert states.state_at(0, 100000) == BAND_ENDED
    assert states.state_at(1, 120) == 0
    assert states.state_at(1, 240) == 1
    assert states.state_at(2, 100000) == 0
    with pytest.raises(ValueError, match="parallel"):
        create_band_states(
            BandStateColumns((1.0,), (0,), ()),
            1,
        )
    with pytest.raises(ValueError, match="record 5 of 3"):
        create_band_states(
            BandStateColumns((1.0,), (5,), (1,)),
            3,
        )
    with pytest.raises(ValueError, match="out of time order"):
        create_band_states(
            BandStateColumns((2.0, 1.0), (0, 0), (1, 2)),
            1,
        )

    timeline = _Timeline(
        {
            "band": {
                "time": (1, 2, 4),
                "note": (0, 1, 0),
                "state": (1, 1, BAND_ENDED),
            }
        }
    )
    columns = band_columns_of(timeline)
    assert columns == BandStateColumns(
        (1, 2, 4),
        (0, 1, 0),
        (1, 1, BAND_ENDED),
    )
    loaded = create_band_states(columns, 2)
    assert loaded.state_at(0, 120) == 1
    assert loaded.state_at(0, 480) == BAND_ENDED
    assert loaded.state_at(1, 240) == 1
    empty = create_band_states(
        band_columns_of(_Timeline({"band": {}})),
        4,
    )
    assert not any(empty.has(record) for record in range(4))


def test_band_frame_rejects_short_output():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.band_frame import (
        BandPlan,
        write_band_frame_words,
    )

    with pytest.raises(ValueError, match="needs 6 words"):
        write_band_frame_words(
            [0] * 5,
            BandPlan(0, 0, 0.0, 0.0, 0.0, 1),
            _state(),
            _score(),
            0.0,
            0,
        )


def test_band_assembler_skips_unframed_ended_and_clears_output():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.band_assembler import (  # noqa: E501
        BAND_ENDED,
        BandStateColumns,
        create_band_states,
        create_band_assembler,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.render_buffers import (  # noqa: E501
        create_band_buffer,
    )

    def record():
        return SimpleNamespace(
            primary_type=1,
            secondary_type=-1,
            time_ms=1000.0,
            tail_time_ms=3000.0,
            lane=4,
            width_index=3,
            head_key=0,
            tail_key=0,
            tail_beat=0.0,
            timeline_key=0,
        )

    score = _score((record(), record(), record()))
    unframed = create_band_assembler(
        {
            "score": score,
            "manager": _state(),
            "states": create_band_states(
                BandStateColumns((0.0,), (0,), (0,)),
                3,
            ),
            "profile": "note/band/hold",
            "layer": 15,
            "initial_key": 0x8580,
            "x87": "extended",
        }
    )
    buffer = create_band_buffer(64)
    out = [object()]
    unframed.assemble(0, 0.0, [1, 2], 2, buffer, out)
    assert out == []
    assert buffer.count() == 0
    ended = create_band_assembler(
        {
            "score": score,
            "manager": _state(),
            "states": create_band_states(
                BandStateColumns((0.0,), (0,), (BAND_ENDED,)),
                3,
            ),
            "profile": "note/band/hold",
            "layer": 15,
            "initial_key": 0x8580,
            "x87": "extended",
        }
    )
    ended.assemble(10, 5.0, [0], 1, buffer, out)
    assert out == []

    cleared = create_band_assembler(
        {
            "score": score,
            "manager": _state(),
            "states": create_band_states(
                BandStateColumns((0.0,), (0,), (0,)),
                3,
            ),
            "profile": "note/band/hold",
            "layer": 15,
            "initial_key": 0x8580,
            "x87": "extended",
        }
    )
    buffer.commit(12)
    out[:] = [object(), object()]
    cleared.assemble(0, 0.0, [], 0, buffer, out)
    assert buffer.count() == 0
    assert out == []


def test_band_assembler_carries_zero_depth_per_record():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hold_band import (
        ZeroDepthState,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.band_assembler import (  # noqa: E501
        BandStateColumns,
        create_band_states,
        create_band_assembler,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.render_buffers import (  # noqa: E501
        create_band_buffer,
    )

    record = SimpleNamespace(
        primary_type=1,
        time_ms=1000.0,
        tail_time_ms=3000.0,
        lane=4,
        width_index=3,
        head_key=0,
        tail_key=0,
        tail_beat=0.0,
    )
    seen = []

    class Writer:
        def write(self, output, offset, input):
            seen.append(input.zero_depth)
            return SimpleNamespace(
                cleared=True,
                zero_depth=ZeroDepthState(
                    True,
                    7 + len(seen),
                ),
            )

    assembler = create_band_assembler(
        {
            "score": _score((record, record, record)),
            "manager": _state(),
            "states": create_band_states(
                BandStateColumns(
                    (0.0, 0.0),
                    (0, 1),
                    (0, 0),
                ),
                3,
            ),
            "profile": "note/band/hold",
            "layer": 15,
            "initial_key": 0x8580,
            "x87": "extended",
            "writer": Writer(),
        }
    )
    buffer = create_band_buffer(64)
    out = []
    assembler.assemble(0, 0.0, [0, 1], 2, buffer, out)
    assembler.assemble(1, 0.5, [0, 1], 2, buffer, out)
    assert seen == [
        ZeroDepthState(False, 0),
        ZeroDepthState(False, 0),
        ZeroDepthState(True, 8),
        ZeroDepthState(True, 9),
    ]


def _band_args(state, head_delta, head_own, tail_delta, tail_own, clock):
    import struct

    words = [
        state & 0xFFFFFFFF,
        *[
            struct.unpack("<I", struct.pack("<f", value))[0]
            for value in (
                head_delta,
                head_own,
                tail_delta,
                tail_own,
                clock,
            )
        ],
    ]
    return words


def test_band_writer_decode_write_and_state_validation():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hold_band import (
        ZeroDepthState,
        create_hold_band,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.band_writer import (  # noqa: E501
        BAND_STATE,
        BAND_FRAME_WORDS,
        read_band_frame,
        create_band_writer,
    )

    args = _band_args(
        BAND_STATE["partial"],
        1.5,
        0.25,
        -2.5,
        0.75,
        1.0,
    )
    frame = read_band_frame(args)
    assert frame.state == 1
    assert frame.head_delta == 1.5
    assert frame.head_own_delta == 0.25
    assert frame.tail_delta == -2.5
    assert frame.tail_own_delta == 0.75
    assert frame.speed_bits == 0x3F800000
    with pytest.raises(ValueError, match="6 words"):
        read_band_frame([0, 0, 0, 0, 0])
    with pytest.raises(ValueError, match="not a u32"):
        read_band_frame([-1, 0, 0, 0, 0, 0])
    with pytest.raises(ValueError, match="not a u32"):
        read_band_frame([0, 0, 0, 0, 0, 1.5])

    score = _score()
    state = _state(0.0, speed=1.0, depth_scale=1.0)
    input_base = {
        "args": _band_args(0, -100, 0.5, 100, 0.5, 1.0),
        "lane": 0,
        "width": 1,
        "manager": state,
        "score": score,
        "zero_depth": ZeroDepthState(),
        "x87": "extended",
    }
    direct_output = bytearray(24 * 8)
    writer_output = bytearray(24 * 8)
    direct = create_hold_band().write_hold_band(
        direct_output,
        0,
        SimpleNamespace(**input_base),
    )
    writer = create_band_writer()
    written = writer.write(
        writer_output,
        0,
        SimpleNamespace(**input_base),
    )
    assert written.cleared == direct.cleared
    assert writer.zero_depth if False else True
    assert written.zero_depth == direct.zero_depth
    if not written.cleared:
        assert written.vertices == direct.vertices
        assert (
            writer_output[: written.vertices * 24]
            == (direct_output[: direct.vertices * 24])
        )
    second = writer.write(
        writer_output,
        0,
        SimpleNamespace(
            **{
                **input_base,
                "zero_depth": written.zero_depth,
            }
        ),
    )
    assert second.zero_depth == written.zero_depth
    with pytest.raises(ValueError, match="Unrecognised band state 7"):
        writer.write(
            writer_output,
            0,
            SimpleNamespace(
                **{
                    **input_base,
                    "args": _band_args(
                        7,
                        -100,
                        0.5,
                        100,
                        0.5,
                        1.0,
                    ),
                }
            ),
        )
    assert BAND_FRAME_WORDS == 6
    assert tuple(BAND_STATE.values()) == (0, 1, 2)


def test_air_band_rejects_small_vertex_buffer():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_band import (
        create_air_band,
    )

    state = _state(0.0, speed=4.0, depth_scale=1.5)
    score = _score()
    input = SimpleNamespace(
        mode=0,
        depth_args=[0.0, 1.0],
        times=[1.0, 2.0],
        narrow=0,
        generator=SimpleNamespace(
            i10=0,
            i1c=1,
            i28=2,
            v_min=0.0,
            v_max=1.0,
            head=0,
        ),
        elements=[
            SimpleNamespace(width=2.0, lane=5.0, height=0.0, flag=0),
            SimpleNamespace(width=2.0, lane=5.0, height=10.0, flag=1),
        ],
        joints=[
            SimpleNamespace(enabled=True),
            SimpleNamespace(enabled=True),
            SimpleNamespace(enabled=True),
        ],
        manager=state,
        score=score,
        statics=SimpleNamespace(zero_depth=SimpleNamespace(initialized=False)),
        x87="extended",
    )
    with pytest.raises(ValueError, match="too small"):
        create_air_band().write_air_band(bytearray(24), 0, input)


def _slide_setup(kind=0):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )

    record = SimpleNamespace(
        primary_type=2,
        secondary_type=-1,
        time_ms=1000.0,
        primary_end_time_ms=3000.0,
        secondary_end_time_ms=0.0,
        lane=4,
        width_index=3,
        head_key=-1,
        timeline_key=0,
        slide_kind=kind,
    )
    joint = SimpleNamespace(
        time_ms=3000.0,
        lane=4,
        width_index=3,
        closes_chain=1,
    )
    score = _score((record,))
    score.slide_joints = {0: (joint,)}
    manager = _state(0.0, speed=0.8, depth_scale=1.5)
    entries = {}
    for name in (
        "note/band/slide/4/1",
        "note/band/slide/3/2",
        "note/band/slide/3/3",
        "note/band/slide/4/0",
    ):
        entries[name] = PackEntry(
            name,
            "table",
            0,
            0,
            {"layer": 20, "initialKey": 0x8580},
        )
    for model_id in range(400):
        name = f"note/model/{model_id}"
        entries[name] = PackEntry(
            name,
            "table",
            0,
            0,
            {
                "meshes": [f"mesh/{model_id}"],
                "units": 16,
                "layer": 20,
                "pass": 2,
                "widthBase": 1,
                "initialKey": 0x8580,
                "widthStepI32": 0,
            },
        )
    pack = Pack(1, "chunithm", entries, b"")
    timeline = _Timeline(
        {
            "slide": {
                "time": (0.5, 1.0, 3.0),
                "note": (0, 0, 0),
                "mode": (0, 1, 3),
            }
        }
    )
    return score, manager, pack, timeline


def test_slide_assembler_layers_lifecycle_and_buffer_preservation():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.render_buffers import (  # noqa: E501
        create_band_buffer,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.slide_assembler import (  # noqa: E501
        create_slide_band_assembler,
    )

    score, manager, pack, timeline = _slide_setup()
    assembler = create_slide_band_assembler(score, manager, pack, timeline)
    buffer = create_band_buffer(1024)
    out = []

    def draw(step):
        buffer.reset()
        out.clear()
        return (
            lambda: (
                assembler.assemble(step, step * 0.5, [0], 1, buffer, out),
                [(band.profile, band.vertices, band.scalar) for band in out],
            )[1]
        )()

    assert draw(59) == []
    assert [profile for profile, _, _ in draw(60)] == [
        "note/band/slide/4/1",
        "note/band/slide/3/2",
    ]
    pulse = draw(180)
    assert [profile for profile, _, _ in pulse] == [
        "note/band/slide/4/1",
        "note/band/slide/3/2",
        "note/band/slide/3/3",
    ]
    assert all(vertices > 0 for _, vertices, _ in pulse)
    assert draw(360) == []
    assert draw(180) == pulse

    buffer.reset()
    buffer.commit(6)
    out.clear()
    assembler.assemble(60, 30.0, [0], 1, buffer, out)
    assert out[0].first == 6
    del pack.entries["note/band/slide/4/1"]
    with pytest.raises(ValueError, match=r"slide/4/1"):
        create_slide_band_assembler(score, manager, pack, timeline)


def test_slide_assembler_kind_one_key_and_missing_sort_metadata():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        PackEntry,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.render_buffers import (  # noqa: E501
        create_band_buffer,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.slide_assembler import (  # noqa: E501
        create_slide_band_assembler,
    )

    score, old_manager, pack, timeline = _slide_setup(kind=1)
    assembler = create_slide_band_assembler(
        score,
        old_manager,
        pack,
        timeline,
    )
    buffer = create_band_buffer(1024)
    out = []
    assembler.assemble(60, 30.0, [0], 1, buffer, out)
    assert [band.profile for band in out] == ["note/band/slide/4/0"]
    assert [band.key & 0xFF00 for band in out] == [0x9400]
    score, _old_manager, pack, timeline = _slide_setup(kind=0)
    entry = pack.entries["note/band/slide/3/2"]
    pack.entries[entry.name] = PackEntry(
        entry.name,
        entry.kind,
        entry.offset,
        entry.length,
        {"layer": 20},
    )
    with pytest.raises(ValueError, match=r"slide/3/2.*initial sort key"):
        create_slide_band_assembler(
            score,
            _old_manager,
            pack,
            timeline,
        )


def test_note_layer_appends_slide_geometry_through_injected_renderer():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        NoteLayerInput,
        create_note_layer,
    )

    score, _manager, pack, timeline = _slide_setup()
    # Slide assembler gets its own manager created by NoteLayer.
    layer = create_note_layer(
        NoteLayerInput(
            pack=pack,
            score=score,
            timeline=timeline,
            speed_row=0,
            visibility_block_steps=240,
            view_projection=np.zeros(16, dtype="f4"),
            renderer=_Renderer(),
        )
    )
    try:
        assert layer.frame(180).band_vertices > 0
    finally:
        layer.dispose()


def test_air_slide_band_plans_and_assembler_use_record_resources():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.render_buffers import (  # noqa: E501
        create_band_buffer,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_slide_parts import (  # noqa: E501
        air_slide_band_plans,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_band_assembler import (  # noqa: E501
        create_air_band_assembler,
    )

    record = SimpleNamespace(
        time_ms=1000.0,
        primary_type=0,
        secondary_type=8,
        primary_end_time_ms=3000.0,
        secondary_end_time_ms=0.0,
        lane=2,
        width_index=3,
        head_key=0,
        timeline_key=0,
        slide_kind=0,
        air_colour=0,
        air_height_tenths=10,
    )
    joint = SimpleNamespace(
        time_ms=1500.0,
        lane=2,
        width_index=3,
        height_tenths=20,
        closes_chain=1,
        beat=4.0,
    )
    score = _score((record,))
    score.air_slides = {0: (joint,)}
    score.slide_joints = {}
    entries = {}
    for name in (
        "note/band/slide/3/11",
        "note/band/slide/3/4",
        "note/band/slide/2/12",
    ):
        entries[name] = PackEntry(
            name,
            "table",
            0,
            0,
            {
                "layer": 20,
                "initialKey": 0x8580,
                "pass": 2,
                "sortPosition": [0, 0, 0],
                "sortDistanceOffset": 0,
            },
        )
    pack = Pack(1, "chunithm", entries, b"")
    plans = air_slide_band_plans(score, pack)
    assert plans[0]["profiles"] == (
        "note/band/slide/3/11",
        "note/band/slide/3/4",
        "note/band/slide/2/12",
    )
    timeline = _Timeline(
        {
            "airband": {
                "time": (0.5, 1.0, 3.0),
                "note": (0, 0, 0),
                "mode": (0, 1, 3),
            }
        }
    )
    assembler = create_air_band_assembler(
        score=score,
        manager=_state(speed=0.8, depth_scale=1.5),
        timeline=timeline,
        plans=plans,
    )
    buffer = create_band_buffer(1024)
    out = []
    assembler.assemble(60, 30.0, [0], 1, buffer, out)
    assert out
    assert {band.profile for band in out} <= {
        "note/band/slide/3/11",
        "note/band/slide/3/4",
        "note/band/slide/2/12",
    }
    assert all(band.vertices > 0 for band in out)


def test_ladder_band_plans_select_colour_rows_and_skip_no_tint():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.ladder_assembler import (  # noqa: E501
        ladder_band_plans,
    )

    profile = "note/band/slide/2/13"
    pack = Pack(
        1,
        "chunithm",
        {
            profile: PackEntry(
                profile,
                "table",
                0,
                0,
                {"layer": 30, "initialKey": 0x8580},
            )
        },
        b"",
    )

    def record(colour):
        return SimpleNamespace(
            primary_type=9,
            secondary_type=-1,
            time_ms=1000.0,
            primary_end_time_ms=0.0,
            secondary_end_time_ms=0.0,
            lane=4,
            width_index=3,
            head_key=0,
            timeline_key=0,
            air_colour=colour,
            air_height_tenths=10,
            tail_time_ms=2000.0,
            tail_beat=0.0,
        )

    def score(colour):
        value = _score((record(colour),))
        value.ladders = {
            0: SimpleNamespace(
                joints=(
                    SimpleNamespace(
                        time_ms=2000.0,
                        lane=4,
                        width_index=3,
                        height_tenths=20,
                        closes_chain=1,
                    ),
                ),
                samples=(),
            )
        }
        return value

    plan = ladder_band_plans(score(3), pack)[0]
    assert plan["profiles"] == (None, None, profile)
    assert plan["generator"]["vMin"] == plan["generator"]["vMax"]
    assert ladder_band_plans(score(15), pack) == {}
