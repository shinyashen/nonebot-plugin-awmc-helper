"""Notes ``motionClock``/``motionFrames``/``bakedSpeed``/AIR 部件纯层测试。"""

from __future__ import annotations

import math
from types import SimpleNamespace
from dataclasses import dataclass

import numpy as np
import pytest


def _model(model_id: int, *, units=16, meshes=()):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate import (
        ModelPlan,
    )

    return ModelPlan(
        id=model_id,
        initial_key=0x8580,
        layer=20,
        pass_index=2,
        width_base=1,
        width_step_i32=0,
        units=units,
        model_scale_z=1.2999999523162842,
        meshes=tuple(meshes),
    )


def test_motion_clock_and_extap_match_generic_float32_ticks():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.motion_clock import (  # noqa: E501
        MotionTick,
        MotionBinding,
        MotionClockError,
        extap_frame,
        motion_seed,
        motion_frame,
        motion_accumulate,
    )

    for absolute in (216000, 216049.5, 216049, 216001.25):
        for tick in (
            MotionTick(0.5, False),
            MotionTick(1, True),
        ):
            assert extap_frame(absolute, tick) == motion_frame(
                MotionBinding(50, True),
                absolute,
                tick,
            )
    assert motion_seed(216000.5, 1) == 216000.5
    expected = float(np.float32(np.float32(216000.5) * np.float32(0.4000000059604645)))
    assert motion_seed(216000.5, 0.4000000059604645) == expected
    assert (
        motion_accumulate(
            MotionBinding(50, True),
            49.5,
            2,
            MotionTick(0.5, False),
        )
        == 0.5
    )
    for call in (
        lambda: motion_seed(math.nan, 1),
        lambda: motion_frame(
            MotionBinding(20, True),
            math.inf,
            MotionTick(0.5, False),
        ),
        lambda: motion_frame(
            MotionBinding(-1, True),
            1,
            MotionTick(0.5, False),
        ),
    ):
        with pytest.raises(MotionClockError):
            call()
    with pytest.raises(TypeError, match="pause gate"):
        motion_frame(
            MotionBinding(20, True),
            1,
            MotionTick(0.5, 1),
        )
    with pytest.raises(MotionClockError, match="tick count"):
        motion_accumulate(
            MotionBinding(20, True),
            0,
            2**53,
            MotionTick(0.5, False),
        )


class _Timeline:
    def __init__(self, columns=None, default_speed=4):
        self.meta = SimpleNamespace(default_speed_row=default_speed)
        self.events = columns or {}

    def count(self, kind):
        return len(self.events.get(kind, ()))

    def column(self, kind, name):
        return self.events[kind][name]


@dataclass
class _Tracks:
    speed_row: int
    records: tuple[int, ...]
    parts: tuple[int, ...]
    models: tuple[int, ...]
    firsts: tuple[int, ...]
    offsets: tuple[int, ...]
    frames: tuple[float, ...]


def test_baked_speed_and_recorded_or_computed_motion_frames():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.baked_speed import (  # noqa: E501
        BakedSpeedMismatchError,
        assert_baked_speed,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.motion_frames import (  # noqa: E501
        motion_frames_of,
        create_motion_frames,
    )

    no_rows = _Timeline(
        {"judge": {"time": (0.5,), "note": (0,), "kind": (), "result": (), "part": ()}}
    )
    assert_baked_speed(no_rows, 9)
    for kind, row in (
        ("slide", {"mode": (1,)}),
        ("airband", {"mode": (1,)}),
        ("airmodel", {"shown": (1,)}),
        ("motion", {"frame": (0.5,)}),
    ):
        timeline = _Timeline({kind: row})
        assert_baked_speed(timeline, 4)
        with pytest.raises(BakedSpeedMismatchError) as error:
            assert_baked_speed(timeline, 9)
        assert (error.value.baked, error.value.requested) == (4, 9)

    timeline = _Timeline(
        {
            "motion": {
                "time": (0.0, 1 / 120, 1 / 120),
                "note": (1, 1, 1),
                "part": (0xFFFA, 0xFFFA, 0),
                "model": (146, 146, 342),
                "frame": (0.5, 1.0, 2.25),
            }
        }
    )
    frames = create_motion_frames(timeline, 4)
    assert frames.at(1, 0xFFFA, 146, 1) == 1
    assert frames.at(1, 0xFFFA, 146, 0) == 0.5
    assert frames.at(1, 0, 342, 1) == 2.25
    assert frames.at(1, 0xFFFA, 146, 1) == 1
    with pytest.raises(ValueError, match="not recorded"):
        frames.at(1, 0xFFFA, 146, 2)
    with pytest.raises(ValueError, match="binding"):
        frames.at(1, 0xFFFA, 147, 1)
    with pytest.raises(BakedSpeedMismatchError, match="speed"):
        create_motion_frames(timeline, 0)
    empty = create_motion_frames(_Timeline({}), 9)
    assert not empty.has(0, 0xFFFA)

    tracks = _Tracks(
        speed_row=4,
        records=(1, 1),
        parts=(0xFFFA, 0),
        models=(146, 342),
        firsts=(10, 20),
        offsets=(0, 3, 4),
        frames=(0.5, math.nan, 1.5, 2.25),
    )
    computed = motion_frames_of(tracks, 4)
    assert computed.has(1, 0xFFFA)
    assert not computed.has(1, 1)
    assert computed.at(1, 0xFFFA, 146, 12) == 1.5
    assert computed.at(1, 0xFFFA, 146, 10) == 0.5
    assert computed.at(1, 0, 342, 20) == 2.25
    with pytest.raises(ValueError, match="not advanced"):
        computed.at(1, 0xFFFA, 146, 11)
    with pytest.raises(ValueError, match="not advanced"):
        computed.at(1, 0xFFFA, 146, 13)
    with pytest.raises(ValueError, match="binding"):
        computed.at(1, 0xFFFA, 147, 10)
    with pytest.raises(BakedSpeedMismatchError, match="speed row"):
        motion_frames_of(tracks, 0)


def test_air_slide_plan_colour_models_band_and_pink_rejection():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_slide_parts import (  # noqa: E501
        plan_air_slide,
    )

    def record(colour):
        return SimpleNamespace(
            time_ms=1000.0,
            primary_type=0,
            secondary_type=8,
            lane=2,
            width_index=3,
            timeline_key=0,
            slide_kind=0,
            air_colour=colour,
            air_height_tenths=10,
        )

    joint = SimpleNamespace(
        time_ms=1500.0,
        lane=2,
        height_tenths=20,
        width_index=3,
        closes_chain=1,
        beat=4.0,
    )
    score = SimpleNamespace(air_slides={0: (joint,)}, slide_joints={})
    default = plan_air_slide(record(0), 0, score, (), _model)
    green = plan_air_slide(record(1), 0, score, (), _model)
    assert default.band.resources == (11, 4, 12)
    assert green.band.resources == (7, 4, 8)
    assert default.head.model.id == 158
    assert default.nodes[0].models[0].id == 357 - 3
    assert default.nodes[0].models[1].id == 373 - 3
    assert default.band.points[0].flag == 0
    assert default.band.points[-1].flag == 1
    with pytest.raises(ValueError, match="colour PNK"):
        plan_air_slide(record(2), 0, score, (), _model)


def test_air_hold_plan_parents_elements_models_and_frames():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_matrix import (  # noqa: E501
        NOTE_WIDTHS,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_hold_parts import (  # noqa: E501
        plan_air_hold,
    )

    def record(primary=0, lane=4, width_index=3, flag=0):
        return SimpleNamespace(
            time_ms=5000.0,
            primary_type=primary,
            secondary_type=5,
            lane=lane,
            width_index=width_index,
            head_key=11,
            tail_key=22,
            timeline_key=0,
            hold_tail_time_ms=6000.0,
            tail_time_ms=9000.0,
            tail_element=flag,
            tail_beat=8.0,
        )

    def joint(time_ms, lane=0, width_index=0):
        return SimpleNamespace(
            time_ms=time_ms,
            lane=lane,
            width_index=width_index,
            beat=time_ms / 1000,
        )

    def score(holds=None, joints=None):
        return SimpleNamespace(
            air_holds={} if holds is None else holds,
            slide_joints={} if joints is None else joints,
        )

    tap = plan_air_hold(record(), 0, score({0: ()}), (), _model)
    expected = float(np.float32(np.float32(5000.0) * np.float32(0.05999999865889549)))
    assert tap.head_frames == expected
    assert tap.head_key == 11
    hold = plan_air_hold(record(primary=1), 0, score({0: ()}), (), _model)
    assert hold.head_frames == float(
        np.float32(np.float32(6000.0) * np.float32(0.05999999865889549))
    )
    assert hold.head_key == 22
    assert tap.tail_frames == float(
        np.float32(np.float32(9000.0) * np.float32(0.05999999865889549))
    )
    chain = (joint(6000, 2, 1), joint(7000, 8, 3))
    slide = plan_air_hold(
        record(primary=2),
        4,
        score({4: ()}, {4: chain}),
        (),
        _model,
    )
    assert slide.head_frames == float(
        np.float32(np.float32(7000.0) * np.float32(0.05999999865889549))
    )
    assert slide.width == NOTE_WIDTHS[3]
    assert slide.head_key == 22
    with pytest.raises(ValueError, match="parent joints"):
        plan_air_hold(record(primary=2), 4, score({4: ()}), (), _model)
    with pytest.raises(ValueError, match="parent type 3"):
        plan_air_hold(record(primary=3), 0, score({0: ()}), (), _model)
    with pytest.raises(ValueError, match="element vector"):
        plan_air_hold(record(), 0, score(), (), _model)
    elements = plan_air_hold(
        record(flag=1),
        0,
        score({0: (joint(6000), joint(7000))}),
        (),
        _model,
    )
    assert [element.k for element in elements.elements] == [0, 1, 2]
    assert elements.elements[2].time_frames == elements.tail_frames
    assert elements.elements[0].time_frames == float(
        np.float32(np.float32(6000.0) * np.float32(0.05999999865889549))
    )
    ids = []
    for width in (1, 4, 16):
        width_index = NOTE_WIDTHS.index(width)
        plan = plan_air_hold(
            record(width_index=width_index, flag=1),
            0,
            score({0: ()}),
            (),
            _model,
        )
        ids.append(
            (
                plan.head.id,
                plan.body.id,
                plan.elements[0].models[0].id,
                plan.elements[0].models[1].id,
                plan.plain.id,
                plan.tail.id,
            )
        )
    assert ids == [
        (161, 323, 357, 373, 306, 307),
        (158, 320, 354, 370, 306, 307),
        (146, 308, 342, 358, 306, 307),
    ]


def test_air_hold_frame_depths_and_matrix_shapes():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        ScrollRow,
        ScrollTable,
        NoteSpaceState,
        depth_at,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_timing import (  # noqa: E501
        NoteTimelineScore,
        effective_time,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_hold_parts import (  # noqa: E501
        AirHoldVisibility,
        plan_air_hold,
        air_hold_frame,
        air_hold_body_matrix,
        air_hold_head_matrix,
        create_air_hold_frame,
        air_hold_element_matrix,
    )

    record = SimpleNamespace(
        time_ms=1000.0,
        primary_type=0,
        secondary_type=5,
        lane=4,
        width_index=3,
        head_key=0,
        tail_key=0,
        timeline_key=0,
        tail_time_ms=2000.0,
        tail_beat=8.0,
        tail_element=0,
    )
    joint = SimpleNamespace(
        time_ms=1500.0,
        lane=4,
        width_index=3,
        beat=4.0,
    )
    plan = plan_air_hold(
        record,
        0,
        SimpleNamespace(air_holds={0: (joint,)}),
        (),
        _model,
    )
    scroll = ScrollTable((ScrollRow(-1e9, 1e9, 1.5),))
    scroll.register_immutable()
    score = NoteTimelineScore((), {}, scroll)
    state = NoteSpaceState(30.0, 1.5, 0.0, 1.5)
    frame = create_air_hold_frame()
    air_hold_frame(
        plan,
        state,
        score,
        30.0,
        AirHoldVisibility(False, lambda k: True),
        frame,
    )
    assert frame.top >= frame.head
    tail_depth = depth_at(
        state,
        np.float32(
            effective_time(state, score, plan.tail_key, plan.tail_frames) - 30.0
        ),
        1,
        1,
        scroll,
    )
    assert frame.height == np.float32(
        np.float32(frame.top - tail_depth) * np.float32(0.25)
    )
    assert np.isfinite(frame.elements[0])
    out = np.empty(12, dtype="f4")
    air_hold_head_matrix(plan, frame, out)
    assert out[0] == np.float32(plan.sx)
    assert out[11] == np.float32(frame.head)
    air_hold_body_matrix(plan, frame, out)
    assert out[10] == np.float32(frame.height)
    assert out[11] == np.float32(frame.top)
    air_hold_element_matrix(plan, frame, 0, out)
    assert out[7] == np.float32(
        np.float32(0.0 + 15.723999977111816) + np.float32(float(frame.elements[0]) * 0)
    )


def test_ladder_elements_models_regions_and_matrix():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        ScrollRow,
        ScrollTable,
        NoteSpaceState,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_timing import (  # noqa: E501
        NoteTimelineScore,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.ladder_elements import (  # noqa: E501
        REST,
        FIRST,
        height_y,
        effect_lane,
        ladder_region_key,
        ladder_width_index,
        plan_ladder_elements,
        ladder_element_matrix,
    )

    assert ladder_width_index(1.0) == 0
    assert ladder_width_index(4.0) == 3
    assert ladder_width_index(16.0) == 15
    assert ladder_width_index(99.0) == 15
    assert effect_lane(8.0) == 0.0
    assert height_y(1.0) == np.float32(0.14999961853027344)

    region = SimpleNamespace(
        beat=0.0,
        tail_beat=16.0,
        region_key=7,
        lane=0,
        width_index=15,
    )
    sample0 = SimpleNamespace(
        beat=1.0,
        time_ms=1000.0,
        lane=2.0,
        height=10.0,
        width=4.0,
    )
    sample1 = SimpleNamespace(
        beat=2.0,
        time_ms=2000.0,
        lane=4.0,
        height=8.0,
        width=8.0,
    )
    assert ladder_region_key((region,), sample0, 2.0, 4.0) == 7
    plans = plan_ladder_elements(
        (sample0, sample1),
        SimpleNamespace(
            regions=(region,),
            width_of=lambda index: index + 1,
            model=_model,
        ),
    )
    assert [plan.model.id for plan in plans] == [FIRST[3], REST[7]]
    assert plans[0].timeline_key == 7
    assert plans[0].x == effect_lane(np.float32(np.float32(4.0 * 0.5) + 2.0))
    assert plans[0].sx == 0.25
    assert plans[0].time_frames == float(
        np.float32(np.float32(1000.0) * np.float32(0.05999999865889549))
    )

    scroll = ScrollTable((ScrollRow(-1e9, 1e9, 1.5),))
    scroll.register_immutable()
    score = NoteTimelineScore((), {}, scroll)
    state = NoteSpaceState(0.0, 1.5, 0.0, 1.5)
    out = np.empty(12, dtype="f4")
    depth = ladder_element_matrix(plans[0], state, score, 0.0, out)
    assert math.isfinite(depth)
    assert out[0] == plans[0].sx
    assert out[11] == np.float32(depth)


def _pack(models):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )

    entries = {}
    for model_id, units in models:
        name = f"note/model/{model_id}"
        entries[name] = PackEntry(
            name,
            "table",
            0,
            0,
            {
                "units": units,
                "meshes": [f"mesh/{model_id}"],
                "layer": 20,
                "pass": 2,
                "widthBase": 15,
                "initialKey": 0x8580,
                "widthStepI32": -1,
            },
        )
    return Pack(1, "chunithm", entries, b"")


def _tap_with_air():
    return SimpleNamespace(
        time_ms=1000.0,
        primary_type=0,
        secondary_type=3,
        lane=4,
        width_index=3,
        timeline_key=0,
        head_key=0,
        tail_key=0,
        slide_kind=0,
        air_direction=0,
        air_colour=0,
        air_height_tenths=0,
        marker=0,
        group=0.0,
        beat=0.0,
    )


def test_record_plans_models_validation_air_and_draw_order_metadata():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.record_plans import (  # noqa: E501
        build_record_plans,
    )

    def score(record, **extra):
        return SimpleNamespace(
            records=[record],
            air_slides=extra.get("air_slides", {}),
            air_holds=extra.get("air_holds", {}),
            slide_joints=extra.get("slide_joints", {}),
            ladders=extra.get("ladders", {}),
        )

    solid = _tap_with_air()
    solid.primary_type = 10
    solid.secondary_type = -1
    with pytest.raises(ValueError, match=r"record 0.*AIR solid.*not supported"):
        build_record_plans(_pack([]), score(solid))
    region = _tap_with_air()
    region.primary_type = 12
    region.secondary_type = -1
    assert build_record_plans(_pack([]), score(region)).plans[0].model is None
    hold = _tap_with_air()
    hold.secondary_type = 5
    with pytest.raises(ValueError, match=r"record 0.*AIR HOLD.*element vector"):
        build_record_plans(_pack([(78, 16)]), score(hold))
    with pytest.raises(ValueError, match=r"record 0.*AIR.*158"):
        build_record_plans(_pack([(78, 16)]), score(_tap_with_air()))
    with pytest.raises(ValueError, match=r"record 0.*AIR.*158"):
        build_record_plans(
            _pack([(78, 16), (161, 16)]),
            score(_tap_with_air()),
        )
    with pytest.raises(ValueError, match=r"record 0.*78"):
        build_record_plans(_pack([(158, 16)]), score(_tap_with_air()))

    hold = _tap_with_air()
    hold.primary_type = 1
    hold.secondary_type = -1
    with pytest.raises(ValueError, match=r"record 0.*tail"):
        build_record_plans(
            _pack([(index + 34, 16) for index in range(16)]),
            score(hold),
        )
    result = build_record_plans(
        _pack([(78, 16), (158, 8)]),
        score(_tap_with_air()),
    )
    assert result.plans[0].model.id == 78
    assert result.plans[0].air.model.id == 158
    assert result.plans[0].air.plan.scale[0] == 0.5

    for field, value, pattern in (
        ("air_direction", 6, "direction"),
        ("air_colour", 3, "colour"),
        ("lane", 33, "lane"),
        ("width_index", 16, "lane"),
    ):
        malformed = _tap_with_air()
        setattr(malformed, field, value)
        with pytest.raises(ValueError, match=pattern):
            build_record_plans(
                _pack([(78, 16)]),
                score(malformed),
            )
    for invalid in (None, 1.5, math.nan):
        with pytest.raises(ValueError, match="Model units"):
            build_record_plans(
                _pack([(78, 16), (158, invalid)]),
                score(_tap_with_air()),
            )

    slide = _tap_with_air()
    slide.primary_type = 2
    joint = SimpleNamespace(
        time_ms=5000.0,
        lane=8,
        width_index=7,
        closes_chain=1,
        height_tenths=0,
        beat=8.0,
    )
    pack = _pack([(index, 16) for index in range(400)])
    result = build_record_plans(
        pack,
        score(slide, slide_joints={0: [joint]}),
    )
    assert result.plans[0].air.plan.time_frames == 300.0
    assert result.plans[0].air.plan.lane == 8
    assert result.plans[0].air.plan.width == 8
    assert result.plans[0].air.model.id == 154

    unknown = _tap_with_air()
    unknown.primary_type = 99
    with pytest.raises(ValueError, match=r"unsupported.*primary"):
        build_record_plans(_pack([]), score(unknown))
    unknown = _tap_with_air()
    unknown.secondary_type = 99
    with pytest.raises(ValueError, match=r"unsupported.*secondary"):
        build_record_plans(_pack([(78, 16)]), score(unknown))

    pack = _pack([(78, 16), (158, 16)])
    result = build_record_plans(pack, score(_tap_with_air()))
    assert result.plans[0].model.initial_key == 0x8580
    assert result.plans[0].air.model.instance_group is None
    entry = pack.entries["note/model/78"]
    meta = dict(entry.meta)
    del meta["initialKey"]
    pack.entries["note/model/78"] = type(entry)(
        entry.name,
        entry.kind,
        entry.offset,
        entry.length,
        meta,
    )
    with pytest.raises(ValueError, match=r"note/model/78.*initial sort key"):
        build_record_plans(pack, score(_tap_with_air()))


def test_record_plans_instance_group_validation():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.record_plans import (  # noqa: E501
        build_record_plans,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.instance_groups import (  # noqa: E501
        InstanceGroup,
    )

    pack = _pack([(78, 16), (158, 16)])
    entry = pack.entries["note/model/78"]

    def with_group(value):
        pack.entries["note/model/78"] = type(entry)(
            entry.name,
            entry.kind,
            entry.offset,
            entry.length,
            {**entry.meta, "instanceGroup": value},
        )

    with_group({"sphere": [0, 2.5, 3, 56.5], "capacity": 2048})
    result = build_record_plans(pack, SimpleNamespace(records=[_tap_with_air()]))
    assert result.plans[0].model.instance_group == InstanceGroup(
        (0.0, 2.5, 3.0, 56.5),
        2048,
    )
    assert result.plans[0].air.model.instance_group is None
    for malformed in (
        {"sphere": [0, 1, 2], "capacity": 4},
        {"sphere": [0, 1, 2, math.nan], "capacity": 4},
        {"sphere": [0, 1, 2, 0.1], "capacity": 4},
        {"sphere": [0, 1, 2, 3], "capacity": 0},
        None,
    ):
        with_group(malformed)
        with pytest.raises(ValueError, match=r"note/model/78.*instance group"):
            build_record_plans(pack, SimpleNamespace(records=[_tap_with_air()]))
