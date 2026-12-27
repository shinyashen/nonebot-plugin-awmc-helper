"""落雪 ``chart/lifecycle/motion.ts`` 的动画部件描述。"""

from __future__ import annotations

from typing import Any
from dataclasses import dataclass

from .air_plan import air_model_for
from .note_matrix import width_index
from .motion_clock import MotionBinding
from .notes_tables import NOTE_WIDTHS, MODEL_INDICES
from .record_fields import int_field, float_field, uint8_field
from .air_hold_parts import AIR_HOLD_PART
from .air_slide_parts import AIR_PARENT_KIND, AIR_SLIDE_MODEL_TABLES

STEP_FRAMES = 0.5
ACTIVE_AFTER = 2
SHARED_BELOW = 210
DOWN_SEED_SCALE = 0.4000000059604645
DOWN_FROM = 178
DOWN_TO = 209
AIR_HOLD_HEAD_FIRST = 161
AIR_HOLD_ELEMENT_FIRST = (357, 373)
MINE_PART = 0xFFF9
GROUND_MAIN_PART = 0xFFF8
PLAIN_AIR_PART = 0xFFFA
AIR_SLIDE_HEAD_PART = 0xFFFF
MINE_TICK = 1.0
MINE_UPPER = 49.0


def _f32(value: float) -> float:
    import numpy as np

    return float(np.float32(value))


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)


@dataclass(frozen=True, slots=True)
class StepWindow:
    key: int
    time_frames: float
    from_step: int
    memo: list[int]


@dataclass(slots=True, eq=False)
class MotionPart:
    run: Any
    part: int
    model: int
    clock: MotionBinding
    tick: float
    pool: str | None
    initial: float | None
    seed: str | None
    seed_scale: float
    window: StepWindow | None
    transform_from: int
    bind: int
    release: int
    shown_steps: tuple[int, ...]
    shown_values: tuple[int, ...]
    inherited: float = 0.0
    slot: Any = None


def _clock(upper: float, mine: bool = False) -> MotionBinding | None:
    if mine:
        return MotionBinding(MINE_UPPER, True)
    if 146 <= upper <= 225:
        return MotionBinding(120.0, True)
    if 342 <= upper <= 357:
        return MotionBinding(20.0, True)
    if 358 <= upper <= 373:
        return MotionBinding(60.0, True)
    return None


def _shown_changes(run: Any, part: int) -> tuple[tuple[int, ...], tuple[int, ...]]:
    steps: list[int] = []
    values: list[int] = []
    models = _field(run, "models", ())
    for model in models:
        if int(_field(model, "part")) != part:
            continue
        step = int(_field(model, "step"))
        shown = int(_field(model, "shown"))
        if steps and steps[-1] == step:
            values[-1] = shown
        else:
            steps.append(step)
            values.append(shown)
    return tuple(steps), tuple(values)


def _parent_kind(record: Any) -> int:
    primary = int_field(record, 0x10, ("primary_type", "type"))
    kind = AIR_PARENT_KIND[primary] if 0 <= primary < len(AIR_PARENT_KIND) else 3
    if kind == 3:
        raise ValueError(f"An AIR part on a parent of type {primary}")
    return kind


def _head_timing(
    record: Any,
    joints: Any,
) -> tuple[int, float]:
    kind = _parent_kind(record)
    if kind == 0:
        time_ms = float_field(record, 0x08, ("time_ms", "time"))
        key = int_field(
            record,
            0x70,
            ("head_key", "timeline_key", "key"),
        )
    elif kind == 1:
        time_ms = float_field(
            record,
            0x38,
            ("hold_tail_time_ms", "tail_time_ms", "head_time_ms"),
        )
        key = int_field(
            record,
            0x74,
            ("tail_key", "head_key", "timeline_key", "key"),
        )
    else:
        if not joints:
            raise ValueError("An attached AIR on a SLIDE needs the SLIDE's joints")
        last = joints[-1]
        time_ms = float_field(
            last,
            0x08,
            ("time_ms", "time", "end_time_ms"),
        )
        key = int_field(
            record,
            0x74,
            ("tail_key", "head_key", "timeline_key", "key"),
        )
    return key, _f32(_f32(time_ms) * 0.05999999865889549)


def _attached_slot(record: Any, joints: Any) -> int:
    if _parent_kind(record) != 2:
        raw = int_field(record, 0x2C, ("width_index",))
    else:
        if not joints:
            raise ValueError("An attached AIR on a SLIDE needs the SLIDE's joints")
        raw = int_field(
            joints[-1],
            0x20,
            ("width_index", "end_width_index"),
        )
    width = NOTE_WIDTHS[raw] if 0 <= raw < len(NOTE_WIDTHS) else 0
    return width_index(width)


def motion_parts(
    score: Any,
    runs: Any,
    steps: int,
) -> tuple[MotionPart, ...]:
    del steps
    output: list[MotionPart] = []

    def add(
        run: Any,
        part: int,
        model: int,
        *,
        pool: str | None,
        initial: float | None,
        seed: str | None,
        window: StepWindow | None,
        release: int,
        tick: float = STEP_FRAMES,
        mine: bool = False,
    ) -> None:
        binding = _clock(model, mine=mine)
        if binding is None:
            return
        shown_part = GROUND_MAIN_PART if pool is None else part
        shown_steps, shown_values = _shown_changes(
            run,
            shown_part,
        )
        obj = _field(run, "object")
        spawn = int(_field(obj, "spawn"))
        output.append(
            MotionPart(
                run=run,
                part=part,
                model=model,
                clock=binding,
                tick=tick,
                pool=pool,
                initial=initial,
                seed=seed,
                seed_scale=(DOWN_SEED_SCALE if DOWN_FROM <= model <= DOWN_TO else 1.0),
                window=window,
                transform_from=spawn + ACTIVE_AFTER,
                bind=spawn,
                release=release,
                shown_steps=shown_steps,
                shown_values=shown_values,
            )
        )

    def pool_of(model: int, family: str) -> str:
        return f"shared/{model}" if model < SHARED_BELOW else f"{family}/{model}"

    def window_of(
        record: Any,
        joints: Any,
        run: Any,
    ) -> StepWindow:
        key, time_frames = _head_timing(record, joints)
        obj = _field(run, "object")
        spawn = int(_field(obj, "spawn"))
        removal = int(_field(run, "removal"))
        return StepWindow(
            key=key,
            time_frames=time_frames,
            from_step=spawn,
            memo=[0] * max(0, removal - spawn),
        )

    for run in runs:
        obj = _field(run, "object")
        index = int(_field(obj, "record"))
        record = score.records[index]
        joints = (
            score.slide_joints.get(index, ()) if hasattr(score, "slide_joints") else ()
        )
        class_name = _field(obj, "class_name", _field(obj, "className"))
        removal = int(_field(run, "removal"))
        if class_name == "AirNote":
            model = air_model_for(record, joints)
            judges = _field(run, "judges", ())
            judged = judges[0] if judges else None
            if judged is None:
                raise ValueError(f"AIR record {index} is never judged")
            add(
                run,
                PLAIN_AIR_PART,
                model,
                pool=pool_of(model, "shared"),
                initial=None,
                seed="displayed-in-window",
                window=window_of(record, joints, run),
                release=int(_field(judged, "step")),
            )
        elif class_name == "AirHoldNote":
            slot = _attached_slot(record, joints)
            window = window_of(record, joints, run)
            release = removal - 1
            head = AIR_HOLD_HEAD_FIRST - slot
            add(
                run,
                AIR_HOLD_PART["body"],
                head,
                pool=pool_of(head, "hold"),
                initial=None,
                seed="in-window",
                window=window,
                release=release,
            )
            elements = (
                score.air_holds.get(index, ()) if hasattr(score, "air_holds") else ()
            )
            times = [
                _f32(
                    _f32(
                        float_field(
                            joint,
                            0x08,
                            ("time_ms", "time", "end_time_ms"),
                        )
                    )
                    * 0.05999999865889549
                )
                for joint in elements
            ]
            if uint8_field(
                record,
                0x24,
                ("tail_element", "tail_flag", "tail_present"),
                default=0,
            ):
                times.append(
                    _f32(
                        _f32(
                            float_field(
                                record,
                                0x20,
                                ("tail_time_ms", "tail_ms", "end_time_ms"),
                            )
                        )
                        * 0.05999999865889549
                    )
                )
            for element_index, time in enumerate(times):
                for sub_index, first in enumerate(AIR_HOLD_ELEMENT_FIRST):
                    model = first - slot
                    add(
                        run,
                        element_index * 2 + sub_index,
                        model,
                        pool=pool_of(model, "hold"),
                        initial=time,
                        seed="displayed-or-in-window",
                        window=window,
                        release=release,
                    )
        elif class_name == "AirSlideNote":
            slot = _attached_slot(record, joints)
            colour = int_field(
                record,
                0x94,
                ("air_colour", "air_color", "colour", "color"),
            )
            variant = 2 if colour == 0 else 1 if colour == 2 else 0
            window = window_of(record, joints, run)
            release = removal - 1
            head = AIR_SLIDE_MODEL_TABLES["head"][3 * slot + variant]
            add(
                run,
                AIR_SLIDE_HEAD_PART,
                head,
                pool=pool_of(head, "slide"),
                initial=None,
                seed="in-window",
                window=window,
                release=release,
            )
            for node_index, joint in enumerate(score.air_slides.get(index, ())):
                if not uint8_field(
                    joint,
                    0x14,
                    ("closes_chain", "shown", "closes"),
                    default=0,
                ):
                    continue
                raw_width = int_field(
                    joint,
                    0x20,
                    ("width_index", "end_width_index"),
                )
                width = (
                    NOTE_WIDTHS[raw_width] if 0 <= raw_width < len(NOTE_WIDTHS) else 0
                )
                slot_index = width_index(width)
                time = _f32(
                    _f32(
                        float_field(
                            joint,
                            0x08,
                            ("time_ms", "time", "end_time_ms"),
                        )
                    )
                    * 0.05999999865889549
                )
                for sub_index, table in enumerate(
                    (
                        AIR_SLIDE_MODEL_TABLES["node_first"],
                        AIR_SLIDE_MODEL_TABLES["node_second"],
                    )
                ):
                    model = table[slot_index]
                    add(
                        run,
                        node_index * 2 + sub_index,
                        model,
                        pool=pool_of(model, "slide"),
                        initial=time,
                        seed="displayed-or-in-window",
                        window=window,
                        release=release,
                    )
        elif class_name == "MineNote":
            raw_width = int_field(record, 0x2C, ("width_index",))
            width = NOTE_WIDTHS[raw_width] if 0 <= raw_width < len(NOTE_WIDTHS) else 0
            model = MODEL_INDICES["mine"][width_index(width)]
            add(
                run,
                MINE_PART,
                model,
                pool=None,
                initial=0.0,
                seed=None,
                window=None,
                release=removal,
                tick=MINE_TICK,
                mine=True,
            )
    return tuple(output)


__all__ = [
    "ACTIVE_AFTER",
    "AIR_HOLD_ELEMENT_FIRST",
    "AIR_HOLD_HEAD_FIRST",
    "AIR_SLIDE_HEAD_PART",
    "MINE_PART",
    "PLAIN_AIR_PART",
    "MotionPart",
    "StepWindow",
    "motion_parts",
]
