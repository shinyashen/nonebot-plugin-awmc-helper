"""落雪 ``notes/visibility.ts`` 的独立 head/AIR 判定裁切。"""

from __future__ import annotations

import math
from typing import Any
from collections.abc import Sequence

from .evaluate import JudgeVisibility
from .record_fields import int_field
from .note_model_flags import ATTACHED_AIR_TYPES


def compute_judge_visibility(
    *,
    records: Sequence[Any],
    times: Sequence[float],
    notes: Sequence[int],
    phases: Sequence[int],
    parts: Sequence[int],
) -> JudgeVisibility:
    """按 owner 与 part 裁切 head/plain AIR；tick/tail 结果不隐藏部件。"""
    if not (len(notes) == len(times) == len(phases) == len(parts)):
        raise ValueError("Judge visibility columns must be parallel")
    head = [math.inf] * len(records)
    air = [math.inf] * len(records)
    for index, (raw_time, raw_note, raw_phase, raw_part) in enumerate(
        zip(times, notes, phases, parts, strict=True)
    ):
        note = int(raw_note)
        phase = int(raw_phase)
        part = int(raw_part)
        time = float(raw_time)
        if note < 0 or note >= len(records):
            raise ValueError(f"Judge event {index} names record {note}")
        if not math.isfinite(time):
            raise ValueError(f"Judge event {index} has a non-finite time")
        if phase < 0 or phase > 2:
            raise ValueError(f"Judge event {index} has invalid phase {phase}")
        if part < 0 or part > 2:
            raise ValueError(f"Judge event {index} has invalid part {part}")
        secondary = int_field(
            records[note],
            0x14,
            ("secondary_type", "secondary"),
            default=-1,
        )
        if part == 0 and secondary in ATTACHED_AIR_TYPES:
            raise ValueError(
                f"Judge attribution missing for record {note}; rebake the event list"
            )
        if phase != 0:
            continue
        target = air if part == 2 else head
        target[note] = min(target[note], time)
    return JudgeVisibility(tuple(head), tuple(air))


__all__ = ["compute_judge_visibility"]
