"""落雪 ``notes/evaluate.test.ts`` 的迁移。"""

from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest


def _scroll(value: float = 1.5):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        ScrollRow,
        ScrollTable,
    )

    table = ScrollTable((ScrollRow(-1e9, 1e9, value),))
    table.register_immutable()
    return table


def _score(value: float = 1.5):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_timing import (  # noqa: E501
        NoteTimelineScore,
    )

    return NoteTimelineScore((), {}, _scroll(value))


def _state(now_frames: float, speed: float = 1.5):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        NoteSpaceState,
    )

    return NoteSpaceState(
        now_frames=now_frames,
        speed=speed,
        view_offset=0.0,
        depth_scale=1.5,
    )


def _record(
    *,
    time_ms: float = 0.0,
    lane: int = 0,
    width_index: int = 0,
    timeline_key: int = 0,
    primary_type: int = 0,
    secondary_type: int = 0,
):
    return SimpleNamespace(
        time_ms=time_ms,
        lane=lane,
        width_index=width_index,
        timeline_key=timeline_key,
        primary_type=primary_type,
        secondary_type=secondary_type,
    )


def _model(
    *,
    id: int = 12,
    initial_key: int = 0x8580,
    layer: int = 20,
    pass_index: int = 2,
    width_base: int = 31,
    width_step_i32: int = -2,
    units: float | None = 16,
    model_scale_z: float = 1.0,
    meshes: tuple[str, ...] = ("mesh/a", "mesh/b"),
    instance_group=None,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate import (
        ModelPlan,
    )

    return ModelPlan(
        id=id,
        initial_key=initial_key,
        layer=layer,
        pass_index=pass_index,
        width_base=width_base,
        width_step_i32=width_step_i32,
        units=units,
        model_scale_z=model_scale_z,
        meshes=meshes,
        instance_group=instance_group,
    )


def _air_plan(model, *, direction=0, lane=0, width=1, time_frames=600.0):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.air_plan import (
        AirPlan,
    )

    return AirPlan(
        model_id=model.id,
        direction=direction,
        colour_flag=0,
        lane=lane,
        width=width,
        time_frames=time_frames,
        timeline_key=0,
        position=(0.0, 0.0, -640.0),
        scale=(1.0, 1.0, 1.0),
    )


class _States:
    def __init__(self, shown=(), has=True, records=(), mode=0):
        self._shown = set(shown)
        self._has = has
        self._records = set(records)
        self._mode = mode

    def has(self, record, part=None):
        if part is not None:
            return part == 0xFFF8 or (
                part in self._shown and (record == 0 or record in self._records)
            )
        return self._has

    def shown_at(self, record, part, step):
        return part == 0xFFF8 or (part in self._shown and record in self._records)

    def mode_at(self, record, step):
        return self._mode


def test_evaluate_width_priority_and_depth_argument_rounding():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate import (
        depth_argument,
        width_priority_for,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_matrix import (  # noqa: E501
        bits_of,
    )

    assert width_priority_for(8, 31, -2) == 17
    assert width_priority_for(1, 31, -2) == 31
    assert width_priority_for(16, 31, -2) == 1
    assert width_priority_for(999, 31, -2) == 0
    assert width_priority_for(999, 31, 200) == 255
    for width in (1, 2, 3, 8, 16):
        for base in (0, 31, -31, 255, -255):
            for step in (-2, -1, 0, 1, 2, 200, -200):
                expected = max(0, min(255, base + (width - 1) * step))
                assert width_priority_for(width, base, step) == expected

    assert depth_argument(223.137603759765625, 221.0478973388672) == (
        2.0897064208984375
    )
    assert depth_argument(1, 4) == -3
    seed = 99
    for _ in range(200):
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        first = float(np.float32(seed / 0x7FFFFFFF * 400))
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        second = float(np.float32(seed / 0x7FFFFFFF * 400))
        assert bits_of(depth_argument(first, second)) == bits_of(
            np.float32(first - second)
        )


def test_evaluate_store_slices_unique_twelve_float_views():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate import (
        create_evaluate_store,
    )

    store = create_evaluate_store(4)
    assert store.worlds.tolist() == [0.0] * 48
    assert len({instance.world.ctypes.data for instance in store.instances}) == 4
    assert all(instance.world.size == 12 for instance in store.instances)
    for slot, instance in enumerate(store.instances):
        instance.sort_joint.fill(slot + 1)
    assert [
        np.unique(instance.sort_joint).tolist() for instance in store.instances
    ] == [[1], [2], [3], [4]]
    assert np.all(store.worlds == 0)
    for invalid in (0, -1, 1.5):
        with pytest.raises(ValueError, match="positive integer"):
            create_evaluate_store(invalid)


def test_evaluate_visibility_parts_and_mesh_instances():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate import (
        AirAttachment,
        EvaluateInput,
        JudgeVisibility,
        plan_record,
        evaluate_instances,
        create_evaluate_store,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.world_matrix import (  # noqa: E501
        IDENTITY,
    )

    record = _record(time_ms=6217.61669921875, secondary_type=3)
    visibility = JudgeVisibility(
        head=(6.216666666666667,),
        air=(6.225,),
    )
    plan = plan_record(
        record,
        _model(meshes=("mesh/a",)),
        1.5,
        0,
        air=AirAttachment(
            _model(id=158, meshes=("mesh/air",)),
            _air_plan(_model(id=158), time_frames=373.5),
        ),
    )
    store = create_evaluate_store(4)
    drawn = []
    for step in (745, 746, 747, 745):
        now = step * 0.5
        count = evaluate_instances(
            EvaluateInput(
                state=_state(now),
                score=_score(),
                mesh_matrices={},
                plans=[plan],
                records=[0],
                count=1,
                now_frames=now,
                visibility=visibility,
            ),
            store,
        )
        drawn.append([item.mesh for item in store.instances[:count]])
    assert drawn == [
        ["mesh/a", "mesh/air"],
        ["mesh/air"],
        [],
        ["mesh/a", "mesh/air"],
    ]

    record = _record(width_index=7)
    mesh_matrices = {
        "mesh/a": None,
        "mesh/b": (1, 0, 0, 7, 0, 1, 0, 0, 0, 0, 1, 0),
    }
    store = create_evaluate_store(8)
    count = evaluate_instances(
        EvaluateInput(
            state=_state(100),
            score=_score(),
            mesh_matrices=mesh_matrices,
            plans=[plan_record(record, _model(), 1.5, 0)],
            records=[0],
            count=1,
            now_frames=100,
        ),
        store,
    )
    assert count == 2
    assert [item.mesh for item in store.instances[:2]] == ["mesh/a", "mesh/b"]
    assert [item.model for item in store.instances[:2]] == ["note/model/12"] * 2
    assert store.instances[0].key == store.instances[1].key
    assert store.instances[0].depth == store.instances[1].depth
    assert not np.array_equal(
        store.instances[0].world,
        store.instances[1].world,
    )
    np.testing.assert_array_equal(store.instances[0].sort_joint, IDENTITY)


def test_evaluate_sort_joint_air_and_order_keys():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate import (
        AirAttachment,
        EvaluateInput,
        plan_record,
        evaluate_instances,
        width_priority_for,
        create_evaluate_store,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.world_matrix import (  # noqa: E501
        IDENTITY,
    )

    mesh_matrices = {
        "mesh/a": None,
        "mesh/b": (1, 0, 0, 7, 0, 1, 0, 0, 0, 0, 1, 0),
        "mesh/tail": (1, 0, 0, 0, 0, 1, 0, 2, 0, 0, 1, 0),
        "mesh/joint": (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 3),
        "mesh/air": (1, 0, 0, 1, 0, 1, 0, 0, 0, 0, 1, 0),
    }
    model = _model()
    plans = [
        plan_record(_record(time_ms=2000), model, 1.5, 0),
        plan_record(_record(time_ms=3000), model, 1.5, 0),
        plan_record(
            _record(time_ms=2500),
            model,
            1.5,
            0,
            tail=__import__(
                "nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate",
                fromlist=["TailPlan"],
            ).TailPlan(
                _model(id=13, meshes=("mesh/tail",)),
                0,
                240.0,
            ),
        ),
    ]
    store = create_evaluate_store(16)
    count = evaluate_instances(
        EvaluateInput(
            state=_state(100),
            score=_score(),
            mesh_matrices=mesh_matrices,
            plans=plans,
            records=[0, 1, 2],
            count=3,
            now_frames=100,
        ),
        store,
    )
    assert [item.mesh for item in store.instances[:count]] == [
        "mesh/a",
        "mesh/b",
        "mesh/a",
        "mesh/b",
        "mesh/a",
        "mesh/b",
        "mesh/tail",
    ]
    for item in store.instances[:count]:
        expected = mesh_matrices.get(item.mesh)
        np.testing.assert_array_equal(
            item.sort_joint,
            IDENTITY if expected is None else expected,
        )
        assert not np.array_equal(item.world, item.sort_joint)

    air_record = _record(time_ms=6217.61669921875, secondary_type=3)
    air_model = _model(id=158, meshes=("mesh/air",))
    air = AirAttachment(
        air_model,
        _air_plan(air_model, time_frames=373.5),
    )
    store = create_evaluate_store(8)
    count = evaluate_instances(
        EvaluateInput(
            state=_state(372.5),
            score=_score(),
            mesh_matrices=mesh_matrices,
            plans=[
                plan_record(air_record, _model(meshes=("mesh/a",)), 1.5, 0, air=air)
            ],
            records=[0],
            count=1,
            now_frames=372.5,
            model_states=_States((0xFFF8, 0xFFFA), records=(0,)),
        ),
        store,
    )
    assert [item.mesh for item in store.instances[:count]] == [
        "mesh/a",
        "mesh/air",
    ]
    np.testing.assert_array_equal(store.instances[0].sort_joint, IDENTITY)
    np.testing.assert_array_equal(
        store.instances[1].sort_joint,
        store.instances[1].world,
    )
    assert not np.array_equal(
        store.instances[1].world,
        mesh_matrices["mesh/air"],
    )
    store = create_evaluate_store(4)
    record = _record(width_index=15)
    evaluate_instances(
        EvaluateInput(
            state=_state(0),
            score=_score(),
            mesh_matrices={},
            plans=[plan_record(record, model, 1.5, 0)],
            records=[0],
            count=1,
            now_frames=0,
        ),
        store,
    )
    priority = width_priority_for(16, 31, -2)
    assert store.instances[0].key == 0x9400 | priority


def test_evaluate_capacity_skip_and_model_z_scale():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate import (
        EvaluateInput,
        plan_record,
        evaluate_instances,
        create_evaluate_store,
    )

    record = _record()
    store = create_evaluate_store(1)
    with pytest.raises(ValueError, match="capacity is a load-time decision"):
        evaluate_instances(
            EvaluateInput(
                state=_state(0),
                score=_score(),
                mesh_matrices={},
                plans=[plan_record(record, _model(), 1.5, 0)],
                records=[0],
                count=1,
                now_frames=0,
            ),
            store,
        )
    store = create_evaluate_store(4)
    assert (
        evaluate_instances(
            EvaluateInput(
                state=_state(0),
                score=_score(),
                mesh_matrices={},
                plans=[plan_record(record, None, 1.5, 0)],
                records=[0],
                count=1,
                now_frames=0,
            ),
            store,
        )
        == 0
    )
    scaled = _model(model_scale_z=2.5)
    record = _record(width_index=7)
    evaluate_instances(
        EvaluateInput(
            state=_state(0),
            score=_score(),
            mesh_matrices={},
            plans=[plan_record(record, scaled, 1.5, 0)],
            records=[0],
            count=1,
            now_frames=0,
        ),
        store,
    )
    assert store.instances[0].world[0] == 0.5
    assert store.instances[0].world[10] == 2.5


def test_evaluate_extended_depth_for_mine_and_flick():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate import (
        EvaluateInput,
        plan_record,
        depth_argument,
        evaluate_instances,
        create_evaluate_store,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_space import (
        depth_at,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_timing import (  # noqa: E501
        effective_time,
        extended_depth_argument,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_placement import (  # noqa: E501
        compute_placement,
    )

    now_frames = 7680.5
    state = _state(now_frames)
    score = _score()
    model = _model()
    placement = compute_placement(
        _record(time_ms=128022.84),
        model.units,
    )
    single = depth_at(
        state,
        depth_argument(
            effective_time(
                state,
                score,
                placement.timeline_key,
                placement.time_frames,
            ),
            now_frames,
        ),
        1,
        1,
        score.scroll,
    )
    extended = depth_at(
        state,
        extended_depth_argument(
            state,
            score,
            placement.timeline_key,
            placement.time_frames,
        ),
        1,
        1,
        score.scroll,
    )
    assert extended != single
    drawn = []
    for primary_type in (0, 4, 6, 11):
        store = create_evaluate_store(4)
        evaluate_instances(
            EvaluateInput(
                state=state,
                score=score,
                mesh_matrices={},
                plans=[
                    plan_record(
                        _record(time_ms=128022.84, primary_type=primary_type),
                        model,
                        1.5,
                        0,
                    )
                ],
                records=[0],
                count=1,
                now_frames=now_frames,
            ),
            store,
        )
        drawn.append(store.instances[0].depth)
    assert drawn == [single, single, extended, extended]


def test_evaluate_strict_clocks_and_recorded_frames():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate import (
        AirAttachment,
        EvaluateInput,
        plan_record,
        evaluate_instances,
        create_evaluate_store,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.motion_tracks import (  # noqa: E501
        MINE_PART,
        PLAIN_AIR_PART,
    )

    parent = _model(id=66, width_base=1, width_step_i32=0, meshes=("mesh/a",))
    air_model = _model(
        id=146,
        width_base=1,
        width_step_i32=0,
        meshes=("mesh/air",),
    )
    record = _record(time_ms=10000, secondary_type=3, width_index=15)
    plan = plan_record(
        record,
        parent,
        1.5,
        0,
        air=AirAttachment(air_model, _air_plan(air_model, width=16, time_frames=600.0)),
    )

    with pytest.raises(ValueError, match="clock history"):
        evaluate_instances(
            EvaluateInput(
                state=_state(0),
                score=_score(),
                mesh_matrices={},
                plans=[plan],
                records=[0],
                count=1,
                now_frames=0,
                strict_clocks=True,
                model_states=_States(
                    (0xFFF8, 0xFFFA),
                    records=(0,),
                    mode=3,
                ),
            ),
            create_evaluate_store(8),
        )

    class Frames:
        def __init__(self, has=True, frame=7.25):
            self.calls = []
            self._has = has
            self._frame = frame

        def animated(self, model):
            return True

        def has(self, record, part):
            return self._has and record == 0 and part == PLAIN_AIR_PART

        def at(self, *args):
            self.calls.append(args)
            return self._frame

    frames = Frames()
    store = create_evaluate_store(8)
    count = evaluate_instances(
        EvaluateInput(
            state=_state(0),
            score=_score(),
            mesh_matrices={},
            plans=[plan],
            records=[0],
            count=1,
            now_frames=0,
            step=7,
            strict_clocks=True,
            motion_frames=frames,
            model_states=_States((0xFFF8, PLAIN_AIR_PART), records=(0,), mode=3),
        ),
        store,
    )
    assert count > 0
    assert [
        item.frame for item in store.instances[:count] if item.model == "note/model/146"
    ] == [7.25]
    assert frames.calls == [(0, PLAIN_AIR_PART, 146, 7)]

    frames = Frames()
    store = create_evaluate_store(8)
    count = evaluate_instances(
        EvaluateInput(
            state=_state(0),
            score=_score(),
            mesh_matrices={},
            plans=[plan],
            records=[0],
            count=1,
            now_frames=0,
            step=7,
            strict_clocks=True,
            motion_frames=frames,
            model_states=_States((0xFFF8,), records=(0,), mode=3),
        ),
        store,
    )
    assert list({item.model for item in store.instances[:count]}) == ["note/model/66"]
    assert frames.calls == []

    with pytest.raises(ValueError, match="observed display state"):
        evaluate_instances(
            EvaluateInput(
                state=_state(0),
                score=_score(),
                mesh_matrices={},
                plans=[plan],
                records=[0],
                count=1,
                now_frames=0,
                strict_clocks=True,
                motion_frames=Frames(),
                model_states=_States((0xFFF8,), has=False, records=(0,), mode=3),
            ),
            create_evaluate_store(8),
        )
    with pytest.raises(ValueError, match="recorded"):
        evaluate_instances(
            EvaluateInput(
                state=_state(0),
                score=_score(),
                mesh_matrices={},
                plans=[plan],
                records=[0],
                count=1,
                now_frames=0,
                step=7,
                strict_clocks=True,
                motion_frames=Frames(has=False),
                model_states=_States((0xFFF8, PLAIN_AIR_PART), records=(0,), mode=3),
            ),
            create_evaluate_store(8),
        )

    mine = plan_record(
        _record(time_ms=10000, primary_type=11),
        _model(id=133, width_base=1, width_step_i32=0, meshes=("mesh/a", "mesh/b")),
        1.5,
        0,
    )
    frames = Frames(has=True, frame=12)
    frames.has = lambda record, part: record == 0 and part == MINE_PART
    store = create_evaluate_store(8)
    count = evaluate_instances(
        EvaluateInput(
            state=_state(0),
            score=_score(),
            mesh_matrices={},
            plans=[mine],
            records=[0],
            count=1,
            now_frames=0,
            step=7,
            strict_clocks=True,
            motion_frames=frames,
        ),
        store,
    )
    assert [item.frame for item in store.instances[:count]] == [12, 12]
    assert frames.calls == [(0, MINE_PART, 133, 7)]

    stale = create_evaluate_store(8)
    for instance in stale.instances:
        instance.frame = 99
    count = evaluate_instances(
        EvaluateInput(
            state=_state(600),
            score=_score(),
            mesh_matrices={},
            plans=[plan],
            records=[0],
            count=1,
            now_frames=600,
            step=7,
            motion_frames=type(
                "NoClock",
                (),
                {
                    "animated": lambda self, model: False,
                    "has": lambda self, record, part: False,
                    "at": lambda self, *args: 0,
                },
            )(),
        ),
        stale,
    )
    assert [item.frame for item in stale.instances[:count]] == [None] * count
    with pytest.raises(ValueError, match="recorded"):
        evaluate_instances(
            EvaluateInput(
                state=_state(0),
                score=_score(),
                mesh_matrices={},
                plans=[mine],
                records=[0],
                count=1,
                now_frames=0,
                step=7,
                strict_clocks=True,
                motion_frames=Frames(has=False),
            ),
            create_evaluate_store(8),
        )


def test_evaluate_ground_parts_follow_observed_display_and_strictness():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate import (
        TailPlan,
        EvaluateInput,
        plan_record,
        slide_joint_part,
        evaluate_instances,
        create_evaluate_store,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.motion_tracks import (  # noqa: E501
        GROUND_MAIN_PART,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.lifecycle_model import (  # noqa: E501
        BAND_ENDED,
    )

    ground_tail = 0xFFF7

    class GroundStates:
        def __init__(self, shown):
            self.shown = shown

        def has(self, record, part=None):
            return record == 0 and (part is None or part in self.shown)

        def shown_at(self, record, part, step):
            return record == 0 and step in self.shown.get(part, ())

        def mode_at(self, record, step):
            return BAND_ENDED

    def drawn(plan, step, states=None, strict=False):
        store = create_evaluate_store(8)
        count = evaluate_instances(
            EvaluateInput(
                state=_state(step * 0.5),
                score=_score(),
                mesh_matrices={},
                plans=[plan],
                records=[0],
                count=1,
                now_frames=step * 0.5,
                step=step,
                model_states=states,
                strict_clocks=strict,
            ),
            store,
        )
        return [item.mesh for item in store.instances[:count]]

    plan = plan_record(
        _record(time_ms=5000.0, primary_type=1),
        _model(id=66, meshes=("mesh/tap",)),
        1.5,
        0,
    )
    states = GroundStates({GROUND_MAIN_PART: (12, 13)})
    assert [drawn(plan, step, states) for step in (11, 12, 13, 14)] == [
        [],
        ["mesh/tap"],
        ["mesh/tap"],
        [],
    ]
    assert drawn(plan, 12) == ["mesh/tap"]
    assert drawn(plan, 12, GroundStates({})) == ["mesh/tap"]
    with pytest.raises(ValueError, match="observed display"):
        drawn(plan, 12, GroundStates({}), strict=True)

    hold_plan = plan_record(
        _record(time_ms=5000.0, primary_type=1),
        _model(id=2, meshes=("mesh/head",)),
        1.5,
        0,
        tail=TailPlan(_model(id=3, meshes=("mesh/tail",)), 0, 400.0),
    )
    hold_states = GroundStates(
        {
            GROUND_MAIN_PART: (10,),
            ground_tail: (10, 11),
        }
    )
    assert [drawn(hold_plan, step, hold_states) for step in (10, 11, 12)] == [
        ["mesh/head", "mesh/tail"],
        ["mesh/tail"],
        [],
    ]

    joints = tuple(
        SimpleNamespace(
            model=_model(id=4 + index, meshes=(f"mesh/j{index}",)),
            x=0.0,
            sx=1.0,
            width=4.0,
            timeline_key=0,
            time_frames=300.0,
            index=index,
        )
        for index in (1, 3)
    )
    slide_plan = plan_record(
        _record(time_ms=5000.0, primary_type=2),
        _model(id=4, meshes=("mesh/head",)),
        1.5,
        0,
        slide=__import__(
            "nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate",
            fromlist=["SlidePlan"],
        ).SlidePlan(600.0, joints),
    )
    slide_states = GroundStates(
        {
            GROUND_MAIN_PART: (20,),
            slide_joint_part(1): (20,),
            slide_joint_part(3): (20, 21),
        }
    )
    assert [drawn(slide_plan, step, slide_states) for step in (20, 21)] == [
        ["mesh/head", "mesh/j1", "mesh/j3"],
        ["mesh/j3"],
    ]


def test_evaluate_instanced_group_batches_camera_and_errors():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate import (
        EvaluateInput,
        plan_record,
        evaluate_instances,
        create_evaluate_store,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.instance_groups import (  # noqa: E501
        InstanceGroup,
    )

    plain = _model(meshes=("mesh/c",))
    grouped = _model(
        id=144,
        meshes=("mesh/a", "mesh/b"),
        instance_group=InstanceGroup((0.0, 0.0, 0.0, 0.0), 2),
    )

    def record(milliseconds, lane, primary_type=0):
        return _record(
            time_ms=milliseconds,
            lane=lane,
            width_index=3,
            primary_type=primary_type,
        )

    def evaluate(plans, camera=None, frames=None):
        store = create_evaluate_store(16)
        count = evaluate_instances(
            EvaluateInput(
                state=_state(100),
                score=_score(),
                mesh_matrices={},
                plans=plans,
                records=list(range(len(plans))),
                count=len(plans),
                now_frames=100,
                camera_position=camera,
                motion_frames=frames,
            ),
            store,
        )
        return store.instances[:count]

    drawn = evaluate(
        [
            plan_record(record(3000, 4), grouped, 1.5, 0),
            plan_record(record(2000, 4), plain, 1.5, 0),
            plan_record(record(2500, 4), grouped, 1.5, 0),
            plan_record(record(2200, 4), grouped, 1.5, 0),
        ],
        (0, 0, 100),
    )
    assert [(item.record, item.mesh) for item in drawn] == [
        (1, "mesh/c"),
        (2, "mesh/a"),
        (0, "mesh/a"),
        (2, "mesh/b"),
        (0, "mesh/b"),
        (3, "mesh/a"),
        (3, "mesh/b"),
    ]

    drawn = evaluate(
        [
            plan_record(record(2500, 12), grouped, 1.5, 0),
            plan_record(record(2500, 0), grouped, 1.5, 0),
        ],
        (0, 0, 100),
    )
    assert drawn[0].world[3] == -drawn[1].world[3]
    assert [item.record for item in drawn] == [0, 1, 0, 1]

    class Frames:
        def animated(self, model):
            return True

        def has(self, record, part):
            return True

        def at(self, index, part, model, step):
            return 10 + index

    drawn = evaluate(
        [
            plan_record(record(3000, 4, 11), grouped, 1.5, 0),
            plan_record(record(2200, 4, 11), grouped, 1.5, 0),
        ],
        (0, 0, 100),
        Frames(),
    )
    assert [(item.record, item.frame) for item in drawn] == [
        (1, 11),
        (0, 10),
        (1, 11),
        (0, 10),
    ]
    for camera in ((0, 0), (0, math.nan, 0)):
        with pytest.raises(ValueError, match="camera position"):
            evaluate(
                [plan_record(record(3000, 4), grouped, 1.5, 0)],
                camera,
            )
    drawn = evaluate(
        [
            plan_record(record(3000, 4), grouped, 1.5, 0),
            plan_record(record(2200, 4), grouped, 1.5, 0),
        ]
    )
    assert [(item.record, item.mesh) for item in drawn] == [
        (0, "mesh/a"),
        (0, "mesh/b"),
        (1, "mesh/a"),
        (1, "mesh/b"),
    ]
