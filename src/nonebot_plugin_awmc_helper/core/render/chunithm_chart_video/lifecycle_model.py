"""落雪 ``chart/lifecycle/{objects,emissions}.ts`` 的对象与烘焙事件。"""

from __future__ import annotations

from typing import Any, Protocol
from dataclasses import dataclass
from collections.abc import Callable, Sequence

PHASE_TICK = 0
PHASE_REMOVE = 1
PHASE_SPAWN = 2
PHASE_END = 3
ACTIVE_AFTER = 2
BAND_ENDED = 3
_STEP_SECONDS = 1 / 120

PRIMARY_CLASSES = {
    0: "TapNote",
    1: "HoldNote",
    2: "SlideNote",
    4: "CharaTapNote",
    6: "FlickNote",
    9: "AirLadderNote",
    10: "AirSolidNote",
    11: "MineNote",
}
SECONDARY_CLASSES = {
    3: "AirNote",
    5: "AirHoldNote",
    8: "AirSlideNote",
}


class RecordTypes(Protocol):
    primary_type: int
    secondary_type: int


@dataclass(frozen=True, slots=True)
class NoteObject:
    record: int
    class_name: str
    slot: int
    spawn: int
    order: int


@dataclass(frozen=True, slots=True)
class JudgeEmission:
    step: int
    phase: int
    result: int
    judge_phase: int
    part: int
    element: bool = False


@dataclass(frozen=True, slots=True)
class ModelEmission:
    step: int
    phase: int
    part: int
    shown: int


@dataclass(frozen=True, slots=True)
class BandEmission:
    step: int
    phase: int
    state: int


@dataclass(slots=True)
class BandRun:
    kind: str
    frames: list[BandEmission]
    ends: list[int]


@dataclass(slots=True)
class ObjectRun:
    object: NoteObject
    removal: int
    judges: list[JudgeEmission]
    models: list[ModelEmission]
    sound_stop: int | None = None
    band: BandRun | None = None


def note_objects(
    records: Sequence[RecordTypes],
    spawns: Sequence[int],
) -> tuple[NoteObject, ...]:
    if len(records) != len(spawns):
        raise ValueError("records and spawns must have the same length")
    built: list[tuple[int, str, int, int]] = []
    for record_index, record in enumerate(records):
        spawn = int(spawns[record_index])
        if spawn < 0:
            continue
        primary = PRIMARY_CLASSES.get(record.primary_type)
        if primary is None:
            continue
        secondary = SECONDARY_CLASSES.get(record.secondary_type)
        if secondary is not None:
            built.append((spawn, secondary, 9, record_index))
        built.append((spawn, primary, 8, record_index))
    built.sort(key=lambda item: (item[0], item[3], -item[2]))
    return tuple(
        NoteObject(
            record=record_index,
            class_name=class_name,
            slot=slot,
            spawn=spawn,
            order=order,
        )
        for order, (spawn, class_name, slot, record_index) in enumerate(built)
    )


def model_writer(
    models: list[ModelEmission],
) -> Callable[[int, int, int, int], None]:
    shown: dict[int, int] = {}

    def write(step: int, phase: int, part: int, value: int) -> None:
        if shown.get(part) == value:
            return
        shown[part] = value
        models.append(
            ModelEmission(
                step=step,
                phase=phase,
                part=part,
                shown=value,
            )
        )

    return write


def band_writer(
    band: BandRun,
) -> Callable[[int, int, int], None]:
    last: BandEmission | None = None

    def write(step: int, phase: int, state: int) -> None:
        nonlocal last
        if (
            last is not None
            and last.state == state
            and not any(last.step < end <= step for end in band.ends)
        ):
            return
        last = BandEmission(step=step, phase=phase, state=state)
        band.frames.append(last)

    return write


def _ordered(
    runs: Sequence[ObjectRun],
    pick: Callable[[ObjectRun], Sequence[Any]],
) -> list[tuple[int, int, int, int, Any]]:
    output: list[tuple[int, int, int, int, Any]] = []
    for run in runs:
        for index, value in enumerate(pick(run)):
            output.append(
                (
                    int(value.step),
                    int(value.phase),
                    run.object.order,
                    index,
                    value,
                )
            )
    output.sort(key=lambda item: item[:4])
    return output


def assemble_events(
    runs: Sequence[ObjectRun],
) -> tuple[dict[str, Any], ...]:
    events: list[dict[str, Any]] = []
    record_of = {run.object.order: run.object.record for run in runs}
    for _step, _phase, order, _index, value in _ordered(
        runs,
        lambda run: run.judges,
    ):
        events.append(
            {
                "kind": "judge",
                "time": value.step * _STEP_SECONDS,
                "note": record_of[order],
                "result": value.result,
                "phase": value.judge_phase,
                "part": value.part,
            }
        )
    model_states: dict[int, int] = {}
    for _step, _phase, order, _index, value in _ordered(
        runs,
        lambda run: run.models,
    ):
        record = record_of[order]
        key = record * 0x10000 + value.part
        if model_states.get(key) == value.shown:
            continue
        model_states[key] = value.shown
        events.append(
            {
                "kind": "airmodel",
                "time": value.step * _STEP_SECONDS,
                "note": record,
                "part": value.part,
                "shown": value.shown,
            }
        )
    for kind in ("band", "slide", "airband"):
        selected = [
            run for run in runs if run.band is not None and run.band.kind == kind
        ]
        band_states: dict[int, int] = {}

        class _Mark:
            def __init__(
                self,
                step: int,
                phase: int,
                state: int,
                ended: bool,
            ) -> None:
                self.step = step
                self.phase = phase
                self.state = state
                self.ended = ended

        ordered_marks: list[tuple[int, int, int, int, _Mark]] = []
        for run in selected:
            assert run.band is not None
            local_marks = [
                *(
                    _Mark(
                        frame.step,
                        frame.phase,
                        frame.state,
                        False,
                    )
                    for frame in run.band.frames
                ),
                *(_Mark(step, PHASE_END, BAND_ENDED, True) for step in run.band.ends),
            ]
            for index, value in enumerate(local_marks):
                ordered_marks.append(
                    (
                        value.step,
                        value.phase,
                        run.object.order,
                        index,
                        value,
                    )
                )
        ordered_marks.sort(key=lambda item: item[:4])
        for _step, _phase, order, _index, value in ordered_marks:
            record = record_of[order]
            if value.ended and (
                record not in band_states or band_states[record] == BAND_ENDED
            ):
                continue
            previous = band_states.get(record)
            if kind == "band" and previous is None:
                previous = 0
            band_states[record] = value.state
            if previous == value.state:
                continue
            event = {
                "kind": kind,
                "time": value.step * _STEP_SECONDS,
                "note": record,
            }
            if kind == "band":
                event["state"] = value.state
            else:
                event["mode"] = value.state
            events.append(event)
    return tuple(events)


__all__ = [
    "ACTIVE_AFTER",
    "BAND_ENDED",
    "PHASE_END",
    "PHASE_REMOVE",
    "PHASE_SPAWN",
    "PHASE_TICK",
    "PRIMARY_CLASSES",
    "SECONDARY_CLASSES",
    "BandEmission",
    "BandRun",
    "JudgeEmission",
    "ModelEmission",
    "NoteObject",
    "ObjectRun",
    "RecordTypes",
    "assemble_events",
    "band_writer",
    "model_writer",
    "note_objects",
]
