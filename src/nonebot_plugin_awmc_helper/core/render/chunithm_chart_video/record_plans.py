"""落雪 ``notes/recordPlans.ts`` 的 Pack 模型与记录计划构建。"""

from __future__ import annotations

import re
import math
from types import SimpleNamespace
from typing import Any
from dataclasses import replace, dataclass

import numpy as np

from .air_plan import air_prepare, air_model_for
from .evaluate import (
    TailPlan,
    ModelPlan,
    SlidePlan,
    RecordPlan,
    AirAttachment,
    SlideJointPlan,
    plan_record,
)
from .band_frame import plan_band, region_key_at, region_records
from .note_space import lane_position
from .note_matrix import NOTE_WIDTHS, width_index
from .record_fields import int_field, float_field, uint8_field
from .air_hold_parts import plan_air_hold
from .note_placement import (
    flat_model_for,
    placement_scale,
    placement_width,
    hold_tail_model_for,
    slide_head_model_for,
    slide_joint_model_for,
)
from .air_slide_parts import plan_air_slide
from .instance_groups import InstanceGroup
from .ladder_elements import plan_ladder_elements
from .note_model_flags import model_flags

DEPTH_SCALE = 1.5
MODEL_SCALE_Z = 1.2999999523162842
HOLD = 1
LADDER = 9
SLIDE = 2
AIR_SOLID = 10
AIR_HOLD_SECONDARY = 5
AIR_SECONDARY = 3
RECORD_SLIDE_KIND = 0x98
JOINT_TIME = 0x08
JOINT_LANE = 0x10
JOINT_WIDTH_INDEX = 0x20
JOINT_CLOSES_CHAIN = 0x14
AIR_PARENTS = frozenset((0, 1, 2, 4, 6, 11))
AIR_HOLD_MODES = (0, 1, 2)
MODEL_NAME = re.compile(r"^note/model/([0-9]+)$")
_F32 = np.float32


def _f32(value: float) -> float:
    return float(_F32(value))


def _frames(milliseconds: float) -> float:
    return _f32(_f32(milliseconds) * 0.05999999865889549)


@dataclass(frozen=True, slots=True)
class BuildRecordPlans:
    plans: tuple[RecordPlan, ...]
    mesh_matrices: dict[str, tuple[float, ...] | None]
    required_models: frozenset[str]


def _meta_mapping(meta: Any) -> Any:
    return meta


def _instance_group_of(id: int, recorded: Any, present: bool) -> InstanceGroup | None:
    if not present:
        return None
    try:
        sphere = recorded["sphere"] if isinstance(recorded, dict) else recorded.sphere
        capacity = (
            recorded["capacity"] if isinstance(recorded, dict) else recorded.capacity
        )
    except (AttributeError, KeyError, TypeError) as error:
        raise ValueError(
            f"Model note/model/{id} records a malformed instance group; "
            "rebuild the pack"
        ) from error
    if (
        not isinstance(sphere, (list, tuple))
        or len(sphere) != 4
        or not all(
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(float(value))
            and _f32(float(value)) == float(value)
            for value in sphere
        )
        or type(capacity) is not int
        or capacity <= 0
    ):
        raise ValueError(
            f"Model note/model/{id} records a malformed instance group; "
            "rebuild the pack"
        )
    return InstanceGroup(
        (float(sphere[0]), float(sphere[1]), float(sphere[2]), float(sphere[3])),
        capacity,
    )


def model_plan(id: int, meta: Any) -> ModelPlan:
    """由 Pack model entry 元数据构造求值模型计划。"""
    initial_key = meta.get("initialKey") if hasattr(meta, "get") else None
    if type(initial_key) is not int or not 0 <= initial_key <= 0xFFFF:
        raise ValueError(
            f"Model note/model/{id} records no initial sort key; rebuild the pack"
        )
    meshes = meta.get("meshes") if hasattr(meta, "get") else None
    if not isinstance(meshes, (list, tuple)) or not all(
        isinstance(mesh, str) for mesh in meshes
    ):
        raise ValueError(f"Model note/model/{id} has no mesh list")
    present = hasattr(meta, "keys") and "instanceGroup" in meta
    return ModelPlan(
        id=id,
        initial_key=initial_key,
        layer=int(meta.get("layer", 0)),
        pass_index=int(meta.get("pass", 0)),
        width_base=int(meta.get("widthBase", 0)),
        width_step_i32=int(meta.get("widthStepI32", 0)),
        units=meta.get("units"),
        model_scale_z=MODEL_SCALE_Z,
        meshes=tuple(meshes),
        instance_group=_instance_group_of(
            id,
            meta.get("instanceGroup"),
            present,
        ),
    )


def _flag_records(records: Any) -> tuple[Any, ...]:
    output = []
    for record in records:
        output.append(
            SimpleNamespace(
                primary_type=int_field(record, 0x10, ("primary_type", "type")),
                secondary_type=int_field(
                    record, 0x14, ("secondary_type", "secondary"), default=0
                ),
                marker=uint8_field(record, 0x8C, ("marker",), default=0),
                group=float_field(record, 0x00, ("group",), default=0.0),
                beat=float_field(record, 0x04, ("beat",), default=0.0),
                lane=int_field(record, 0x28, ("lane",)),
                width_index=int_field(record, 0x2C, ("width_index",)),
            )
        )
    return tuple(output)


def _joints(score: Any, index: int) -> Any:
    mapping = getattr(score, "slide_joints", None)
    return mapping.get(index) if mapping is not None else None


def _air_slides(score: Any) -> Any:
    return getattr(score, "air_slides", None) or {}


def _air_holds(score: Any) -> Any:
    return getattr(score, "air_holds", None) or {}


def _ladders(score: Any) -> Any:
    return getattr(score, "ladders", None) or {}


def build_record_plans(
    pack: Any,
    score: Any,
) -> BuildRecordPlans:
    """为 score 的每条记录冻结模型、放置、附属 AIR 与 ladder 计划。"""
    required_models: set[str] = set()
    models: dict[int, Any] = {}
    mesh_matrices: dict[str, tuple[float, ...] | None] = {}
    for name, entry in pack.entries.items():
        match = MODEL_NAME.fullmatch(name)
        if match is not None:
            models[int(match.group(1))] = entry.meta
        elif entry.kind == "mesh":
            value = entry.meta.get("worldMatrix3x4")
            mesh_matrices[name] = None if value is None else tuple(value)

    flags = model_flags(_flag_records(score.records))
    regions = region_records(score)

    def required_model(id: int, index: int, part: str) -> Any:
        required_models.add(f"note/model/{id}")
        meta = models.get(id)
        if meta is None:
            raise ValueError(f"record {index} {part} model {id} is missing")
        return meta

    def air_of(record: Any, index: int) -> AirAttachment | None:
        secondary = int_field(record, 0x14, ("secondary_type", "secondary"), default=-1)
        primary = int_field(record, 0x10, ("primary_type", "type"))
        if secondary != AIR_SECONDARY or primary not in AIR_PARENTS:
            return None
        joints = _joints(score, index)
        id = air_model_for(record, joints)
        meta = required_model(id, index, "AIR")
        input = SimpleNamespace(
            model_units=lambda _model_id: meta.get("units"),
            model_scale_z=MODEL_SCALE_Z,
            joints40=joints,
        )
        plan = air_prepare(record, input)
        return AirAttachment(model=model_plan(id, meta), plan=plan)

    def slide_of(record: Any, index: int) -> SlidePlan | None:
        joints = _joints(score, index) or ()
        kind = int_field(record, RECORD_SLIDE_KIND, ("slide_kind", "kind"))
        parts: list[SlideJointPlan] = []
        for k, joint in enumerate(joints):
            last = k == len(joints) - 1
            closes = uint8_field(
                joint,
                JOINT_CLOSES_CHAIN,
                ("closes_chain", "shown", "closes"),
                default=0,
            )
            if not last and closes == 0:
                continue
            raw_width_index = int_field(
                joint,
                JOINT_WIDTH_INDEX,
                ("width_index", "end_width_index"),
            )
            width = (
                NOTE_WIDTHS[raw_width_index]
                if 0 <= raw_width_index < len(NOTE_WIDTHS)
                else 0
            )
            lane = int_field(joint, JOINT_LANE, ("lane", "end_lane"))
            attached = int_field(
                record,
                0x14,
                ("secondary_type", "secondary"),
                default=0,
            ) in {3, 5, 8}
            id = slide_joint_model_for(
                kind,
                last and attached,
                width_index(width),
            )
            meta = required_model(id, index, f"SLIDE joint {k}")
            model = model_plan(id, meta)
            parts.append(
                SlideJointPlan(
                    model=model,
                    x=lane_position(lane, _f32(width)),
                    sx=placement_scale(width, model.units),
                    width=float(width),
                    timeline_key=region_key_at(regions, joint, lane, float(width)),
                    time_frames=_frames(
                        float_field(
                            joint,
                            JOINT_TIME,
                            ("time_ms", "time", "end_time_ms"),
                        )
                    ),
                    index=k,
                )
            )
        return SlidePlan(
            head_end_frames=_frames(float_field(record, 0x08, ("time_ms", "time"))),
            joints=tuple(parts),
        )

    def ladder_of(index: int) -> Any:
        ladder = _ladders(score).get(index)
        if ladder is None:
            raise ValueError(f"AIR ladder record {index} has no samples vector")
        samples = getattr(ladder, "samples", ladder)
        return plan_ladder_elements(
            samples,
            SimpleNamespace(
                regions=regions,
                width_of=lambda sample_index: (
                    NOTE_WIDTHS[sample_index]
                    if 0 <= sample_index < len(NOTE_WIDTHS)
                    else 0
                ),
                model=lambda id: model_plan(
                    id,
                    required_model(id, index, "AIR ladder marker"),
                ),
            ),
        )

    plans: list[RecordPlan] = []
    for index, record in enumerate(score.records):
        primary = int_field(record, 0x10, ("primary_type", "type"))
        secondary = int_field(record, 0x14, ("secondary_type", "secondary"), default=-1)
        if primary not in {0, 1, 2, 4, 6, 9, 10, 11, 12}:
            raise ValueError(f"record {index} has unsupported primary type {primary}")
        if secondary not in {-1, 0, 3, 5, 8}:
            raise ValueError(
                f"record {index} has unsupported secondary type {secondary}"
            )
        if secondary == 8 and index not in _air_slides(score):
            raise ValueError(f"record {index} AIR slide element vector is missing")
        if primary == AIR_SOLID:
            raise ValueError(f"record {index} AIR solid rendering is not supported")
        if secondary == AIR_HOLD_SECONDARY and index not in _air_holds(score):
            raise ValueError(f"record {index} AIR HOLD element vector is missing")
        if primary == LADDER:
            plans.append(
                plan_record(
                    record,
                    None,
                    DEPTH_SCALE,
                    0,
                    ladder=ladder_of(index),
                )
            )
            continue
        width = width_index(placement_width(record))
        air = air_of(record, index)
        if primary == SLIDE:
            id = slide_head_model_for(
                int_field(record, RECORD_SLIDE_KIND, ("slide_kind", "kind")),
                flags.variant[index],
                flags.alternate[index] != 0,
                width,
            )
            meta = required_model(id, index, "SLIDE head")
            plans.append(
                plan_record(
                    record,
                    model_plan(id, meta),
                    DEPTH_SCALE,
                    0,
                    air=air,
                    slide=slide_of(record, index),
                )
            )
            continue
        head_id = flat_model_for(
            primary,
            flags.variant[index],
            flags.alternate[index] != 0,
            width,
        )
        if head_id is None:
            plans.append(plan_record(record, None, DEPTH_SCALE, 0))
            continue
        head = model_plan(
            head_id,
            required_model(head_id, index, "head"),
        )
        if primary != HOLD:
            plans.append(
                plan_record(
                    record,
                    head,
                    DEPTH_SCALE,
                    0,
                    air=air,
                )
            )
            continue
        attached = secondary in {3, 5, 8}
        tail_id = hold_tail_model_for(attached, width)
        tail_meta = required_model(tail_id, index, "HOLD tail")
        band = plan_band(record, regions)
        plans.append(
            plan_record(
                record,
                head,
                DEPTH_SCALE,
                0,
                tail=TailPlan(
                    model_plan(tail_id, tail_meta),
                    band.tail_key,
                    band.tail_frames,
                ),
                air=air,
            )
        )

    for index in _air_slides(score):
        plans[index] = replace(
            plans[index],
            air_slide=plan_air_slide(
                score.records[index],
                index,
                score,
                regions,
                SimpleNamespace(
                    model=lambda id, index=index: model_plan(
                        id,
                        required_model(id, index, "AIR slide marker"),
                    )
                ),
            ),
        )
    for index in _air_holds(score):
        air_hold = plan_air_hold(
            score.records[index],
            index,
            score,
            regions,
            SimpleNamespace(
                model=lambda id, index=index: model_plan(
                    id,
                    required_model(id, index, "AIR HOLD part"),
                )
            ),
        )
        for id in (air_hold.body.id, air_hold.tail.id):
            for mode in AIR_HOLD_MODES:
                name = f"note/model/{id}~{mode}"
                required_models.add(name)
                if name not in pack.entries:
                    raise ValueError(
                        f"record {index} AIR HOLD tint variant {id}~{mode} is missing"
                    )
        plans[index] = replace(plans[index], air_hold=air_hold)
    return BuildRecordPlans(
        tuple(plans),
        mesh_matrices,
        frozenset(required_models),
    )


__all__ = [
    "AIR_HOLD_MODES",
    "AIR_PARENTS",
    "DEPTH_SCALE",
    "MODEL_SCALE_Z",
    "BuildRecordPlans",
    "build_record_plans",
    "model_plan",
]
