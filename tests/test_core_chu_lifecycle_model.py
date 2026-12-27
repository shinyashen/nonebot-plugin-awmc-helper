"""落雪 ``lifecycle/{objects,tap}.test.ts`` 的对象与事件合同。"""

from __future__ import annotations

from types import SimpleNamespace


def test_note_objects_order_by_spawn_record_and_secondary_first():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.lifecycle_model import (  # noqa: E501
        note_objects,
    )

    records = [
        SimpleNamespace(primary_type=0, secondary_type=-1),
        SimpleNamespace(primary_type=6, secondary_type=3),
        SimpleNamespace(primary_type=12, secondary_type=-1),
        SimpleNamespace(primary_type=1, secondary_type=5),
        SimpleNamespace(primary_type=9, secondary_type=-1),
    ]
    objects = note_objects(records, (4, 2, 2, 2, -1))
    assert [(obj.record, obj.class_name, obj.slot, obj.spawn) for obj in objects] == [
        (1, "AirNote", 9, 2),
        (1, "FlickNote", 8, 2),
        (3, "AirHoldNote", 9, 2),
        (3, "HoldNote", 8, 2),
        (0, "TapNote", 8, 4),
    ]
    assert [obj.order for obj in objects] == [0, 1, 2, 3, 4]
    assert (
        note_objects(
            [SimpleNamespace(primary_type=12, secondary_type=3)],
            (0,),
        )
        == ()
    )


def test_lifecycle_model_events_order_deduplicate_and_track_phase():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.lifecycle_model import (  # noqa: E501
        PHASE_TICK,
        PHASE_SPAWN,
        PHASE_REMOVE,
        ObjectRun,
        NoteObject,
        JudgeEmission,
        ModelEmission,
        assemble_events,
    )

    def object_(record: int, order: int) -> NoteObject:
        return NoteObject(
            record=record,
            class_name="TapNote",
            slot=8,
            spawn=0,
            order=order,
        )

    events = assemble_events(
        (
            ObjectRun(
                object=object_(5, 1),
                removal=9,
                judges=[
                    JudgeEmission(
                        step=4,
                        phase=PHASE_TICK,
                        result=4,
                        judge_phase=0,
                        part=1,
                    )
                ],
                models=[
                    ModelEmission(0, PHASE_SPAWN, 0xFFF8, 0),
                    ModelEmission(2, PHASE_TICK, 0xFFF8, 1),
                    ModelEmission(3, PHASE_TICK, 0xFFF8, 1),
                    ModelEmission(4, PHASE_TICK, 0xFFF8, 0),
                ],
            ),
            ObjectRun(
                object=object_(2, 0),
                removal=9,
                judges=[
                    JudgeEmission(
                        step=4,
                        phase=PHASE_TICK,
                        result=4,
                        judge_phase=0,
                        part=1,
                    )
                ],
                models=[
                    ModelEmission(4, PHASE_REMOVE, 0xFFF8, 0),
                ],
            ),
        )
    )
    assert [event["note"] for event in events if event["kind"] == "judge"] == [2, 5]
    assert [
        (
            round(event["time"] * 120),
            event["note"],
            event["shown"],
        )
        for event in events
        if event["kind"] == "airmodel"
    ] == [
        (0, 5, 0),
        (2, 5, 1),
        (4, 5, 0),
        (4, 2, 0),
    ]
