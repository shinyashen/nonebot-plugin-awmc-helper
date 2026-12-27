"""落雪 ``notes/evaluate.ts`` 的 RecordPlan 与逐帧实例求值。"""

from __future__ import annotations

import math
from typing import Any, Protocol
from dataclasses import field, dataclass
from collections.abc import Mapping, Sequence

import numpy as np

from .note_space import depth_at, select_hit_depth
from .note_matrix import write_matrix
from .note_timing import (
    NoteTimelineScore,
    effective_time,
    extended_depth_argument,
)
from .world_matrix import IDENTITY, compose_world_matrix
from .motion_tracks import (
    MINE_PART,
    PLAIN_AIR_PART,
    GROUND_MAIN_PART,
)
from .air_hold_parts import (
    AIR_HOLD_PART,
    AirHoldVisibility,
    air_hold_frame,
    air_hold_body_matrix,
    air_hold_head_matrix,
    air_hold_tail_matrix,
    air_hold_plain_matrix,
    create_air_hold_frame,
    air_hold_element_matrix,
)
from .note_placement import placement_width, compute_placement
from .air_slide_parts import (
    AIR_SLIDE_HEAD_PART,
    air_slide_head_matrix,
    air_slide_node_matrix,
)
from .instance_groups import InstanceGroup, member_distance
from .ladder_elements import ladder_element_matrix
from .lifecycle_model import BAND_ENDED

# 上游的 GROUND_TAIL_PART 与逐 joint part 在 NoteRuntime 公开；此处复制事件常量，
# 避免 evaluate 与旧整合式 runtime 形成反向依赖。
GROUND_TAIL_PART = 0xFFF7
SLIDE_JOINT_PART_BASE = 0xE000
SLIDE_HEAD_LEAD_FRAMES = 0.5
MINE = 11
EXTENDED_DEPTH_TYPES = frozenset((6, MINE))


class EvaluationError(ValueError):
    """实例计划、状态观测或输出容量不符合参考语义。"""


def slide_joint_part(index: int) -> int:
    if type(index) is not int or not 0 <= index < 0x1000:
        raise EvaluationError(f"SLIDE joint index is out of range: {index}")
    return SLIDE_JOINT_PART_BASE + index


def _f32(value: float) -> float:
    return float(np.float32(value))


def _int32(value: int) -> int:
    unsigned = value & 0xFFFFFFFF
    return unsigned - 0x100000000 if unsigned >= 0x80000000 else unsigned


def depth_argument(te: float, now_frames: float) -> float:
    """求深度查询参数 ``f32(te - now)``。"""
    return _f32(float(te) - float(now_frames))


def width_priority_for(
    width: int,
    width_base: int,
    width_step_i32: int,
) -> int:
    """按 ``imul`` 与字节 clamp 计算 width priority。"""
    left = _int32(int(width) - 1)
    right = _int32(width_step_i32)
    value = _int32(width_base + _int32(left * right))
    return 0 if value < 0 else 255 if value > 255 else value


def _sort_key(initial_key: int, layer: int, width_priority: int) -> int:
    if not 0 <= initial_key <= 0xFFFF:
        raise EvaluationError(f"Invalid initial sort key {initial_key}")
    if not 0 <= layer <= 255 or not 0 <= width_priority <= 255:
        raise EvaluationError("Invalid draw-order key operands")
    return (initial_key & 0x8000) | ((layer << 8) & 0x7F00) | width_priority


@dataclass(frozen=True, slots=True)
class ModelPlan:
    id: int
    initial_key: int
    layer: int
    pass_index: int
    width_base: int
    width_step_i32: int
    units: float | None
    model_scale_z: float
    meshes: tuple[str, ...]
    instance_group: InstanceGroup | None = None

    @property
    def entry_name(self) -> str:
        return f"note/model/{self.id}"


MeshMatrices = Mapping[str, Sequence[float] | None]


@dataclass(slots=True)
class EvaluatedInstance:
    record: int = -1
    key: int = 0
    depth: float = 0.0
    model: str = ""
    mesh: str = ""
    world: np.ndarray = field(default_factory=lambda: np.empty(0, dtype="f4"))
    sort_joint: np.ndarray = field(default_factory=lambda: np.empty(0, dtype="f4"))
    frame: float | None = None


@dataclass(frozen=True, slots=True)
class EvaluateStore:
    worlds: np.ndarray
    sort_joints: np.ndarray
    instances: tuple[EvaluatedInstance, ...]
    capacity: int


def create_evaluate_store(capacity: int) -> EvaluateStore:
    if type(capacity) is not int or capacity <= 0:
        raise ValueError(
            f"Evaluate capacity must be a positive integer, got {capacity}"
        )
    worlds = np.zeros(capacity * 12, dtype="f4")
    sort_joints = np.zeros(capacity * 12, dtype="f4")
    instances = tuple(
        EvaluatedInstance(
            world=worlds[index * 12 : index * 12 + 12],
            sort_joint=sort_joints[index * 12 : index * 12 + 12],
        )
        for index in range(capacity)
    )
    return EvaluateStore(worlds, sort_joints, instances, capacity)


@dataclass(frozen=True, slots=True)
class TailPlan:
    model: ModelPlan
    timeline_key: int
    time_frames: float


@dataclass(frozen=True, slots=True)
class SlideJointPlan:
    model: ModelPlan
    x: float
    sx: float
    width: float
    timeline_key: int
    time_frames: float
    index: int


@dataclass(frozen=True, slots=True)
class SlidePlan:
    head_end_frames: float
    joints: tuple[SlideJointPlan, ...]


@dataclass(frozen=True, slots=True)
class AirAttachment:
    model: ModelPlan
    plan: Any


@dataclass(frozen=True, slots=True)
class RecordPlan:
    record: Any
    model: ModelPlan | None
    placement: Any
    depth_scale: float
    secondary_flag: int
    tail: TailPlan | None = None
    air: AirAttachment | None = None
    slide: SlidePlan | None = None
    ladder: Any = None
    air_slide: Any = None
    air_hold: Any = None


def plan_record(
    record: Any,
    model: ModelPlan | None,
    depth_scale: float,
    secondary_flag: int,
    tail: TailPlan | None = None,
    air: AirAttachment | None = None,
    slide: SlidePlan | None = None,
    ladder: Any = None,
    air_slide: Any = None,
    air_hold: Any = None,
) -> RecordPlan:
    """冻结一条记录的 placement 与所有附属绘制计划。"""
    return RecordPlan(
        record=record,
        model=model,
        placement=compute_placement(
            record,
            None if model is None else model.units,
        ),
        depth_scale=depth_scale,
        secondary_flag=secondary_flag,
        tail=tail,
        air=air,
        slide=slide,
        ladder=ladder,
        air_slide=air_slide,
        air_hold=air_hold,
    )


@dataclass(frozen=True, slots=True)
class JudgeVisibility:
    head: Sequence[float]
    air: Sequence[float]


class EvaluateMotionFrames(Protocol):
    def animated(self, model: str) -> bool: ...

    def has(self, record: int, part: int) -> bool: ...

    def at(self, record: int, part: int, model: int, step: int) -> float: ...


@dataclass(frozen=True, slots=True)
class EvaluateInput:
    state: Any
    score: NoteTimelineScore
    mesh_matrices: MeshMatrices
    plans: Sequence[RecordPlan]
    records: Sequence[int]
    count: int | None
    now_frames: float
    band_states: Any = None
    visibility: JudgeVisibility | None = None
    step: int | None = None
    model_states: Any = None
    strict_clocks: bool = False
    motion_frames: Any = None
    camera_position: Sequence[float] | None = None


@dataclass(frozen=True, slots=True)
class _GroupMember:
    sorting: str
    note: np.ndarray
    key: int
    depth: float
    frame: float | None
    record: int
    distance: float


@dataclass(slots=True)
class _HeldGroup:
    group: InstanceGroup
    meshes: tuple[str, ...]
    members: list[_GroupMember]


def _motion_has(motion_frames: Any, record: int, part: int) -> bool:
    method = getattr(motion_frames, "has", None)
    if method is None:
        raise TypeError("Motion frame provider has no has method")
    return bool(method(record, part))


def _motion_at(
    motion_frames: Any,
    record: int,
    part: int,
    model: int,
    step: int,
) -> float:
    method = getattr(motion_frames, "at", None)
    if method is None:
        raise TypeError("Motion frame provider has no at method")
    return float(method(record, part, model, step))


def _motion_animated(motion_frames: Any, model: str) -> bool:
    method = getattr(motion_frames, "animated", None)
    return bool(method(model)) if method is not None else False


def _states_has(states: Any, record: int, part: int | None = None) -> bool:
    method = getattr(states, "has", None)
    if method is None:
        method = getattr(states, "has_record", None)
        return bool(method(record)) if method is not None else False
    try:
        return bool(method(record, part))
    except TypeError:
        return bool(method(record))


def _states_shown(states: Any, record: int, part: int, step: int) -> bool:
    method = getattr(states, "shown_at", None)
    if method is None:
        method = getattr(states, "shownAt")
    return bool(method(record, part, step))


def _states_mode(states: Any, record: int, step: int) -> int:
    method = getattr(states, "mode_at", None)
    if method is None:
        method = getattr(states, "modeAt")
    return int(method(record, step))


def _band_state(band_states: Any, record: int, step: int) -> int:
    method = getattr(band_states, "state_at", None)
    if method is None:
        method = getattr(band_states, "stateAt")
    return int(method(record, step))


def _primary_type(record: Any) -> int:
    value = getattr(record, "primary_type", None)
    if value is None:
        value = getattr(record, "type", 0)
    return int(value)


def _model_name(model: ModelPlan, variant: str = "") -> str:
    return f"note/model/{model.id}{variant}"


def evaluate_instances(
    evaluate_input: EvaluateInput,
    store: EvaluateStore,
) -> int:
    """把一帧活动记录写成调用方存储中的实例，并返回实际数量。"""
    state = evaluate_input.state
    score = evaluate_input.score
    mesh_matrices = evaluate_input.mesh_matrices
    plans = evaluate_input.plans
    records = evaluate_input.records
    count = len(records) if evaluate_input.count is None else evaluate_input.count
    if count < 0 or count > len(records):
        raise EvaluationError("Evaluation record count is outside the input array")
    camera = evaluate_input.camera_position
    if camera is not None and (
        len(camera) != 3 or not all(math.isfinite(float(value)) for value in camera)
    ):
        raise ValueError("The camera position must be three finite numbers")
    state_now = _f32(getattr(state, "now_frames"))
    now = (
        state_now
        if not math.isfinite(evaluate_input.now_frames)
        else float(evaluate_input.now_frames)
    )
    step = 0 if evaluate_input.step is None else int(evaluate_input.step)
    written = 0
    scratch = np.empty(12, dtype="f4")
    groups: dict[str, _HeldGroup] = {}

    def write(
        sorting: str,
        model_name: str,
        mesh: str,
        note: np.ndarray,
        key: int,
        z: float,
        frame: float | None,
        record: int,
    ) -> None:
        nonlocal written
        if written >= store.capacity:
            raise ValueError(
                f"Evaluation produced more than {store.capacity} instances; "
                "the capacity is a load-time decision"
            )
        slot = store.instances[written]
        mesh_matrix = mesh_matrices.get(mesh)
        compose_world_matrix(note, mesh_matrix, slot.world)
        joint = slot.world if sorting == "own" else mesh_matrix
        slot.sort_joint[:] = (
            IDENTITY if joint is None else np.asarray(joint, dtype="f4")
        )
        slot.record = record
        slot.key = key
        slot.depth = float(z)
        slot.model = model_name
        slot.mesh = mesh
        slot.frame = frame
        written += 1

    def emit(
        sorting: str,
        model: ModelPlan,
        note: np.ndarray,
        key: int,
        z: float,
        variant: str = "",
        part: int | None = None,
        record: int = -1,
    ) -> None:
        model_name = _model_name(model, variant)
        frame: float | None = None
        motion_frames = evaluate_input.motion_frames
        if part is not None and motion_frames is not None:
            if _motion_has(motion_frames, record, part):
                frame = _motion_at(
                    motion_frames,
                    record,
                    part,
                    model.id,
                    step,
                )
            elif evaluate_input.strict_clocks and _motion_animated(
                motion_frames, model_name
            ):
                raise EvaluationError(
                    f"Record {record} part {part} has no recorded animation clock"
                )
        group = model.instance_group
        if group is not None and camera is not None:
            held = groups.get(model_name)
            if held is None:
                held = _HeldGroup(group, model.meshes, [])
                groups[model_name] = held
            held.members.append(
                _GroupMember(
                    sorting=sorting,
                    note=np.asarray(note, dtype="f4").copy(),
                    key=key,
                    depth=z,
                    frame=frame,
                    record=record,
                    distance=member_distance(note, group, camera),
                )
            )
            return
        for mesh in model.meshes:
            write(sorting, model_name, mesh, note, key, z, frame, record)

    def emit_air_hold(hold: Any, record: int) -> None:
        states = evaluate_input.model_states

        def shown(part: int) -> bool:
            return _states_shown(states, record, part, step)

        head_shown = shown(AIR_HOLD_PART["head"])
        body_shown = shown(AIR_HOLD_PART["body"])
        tail_shown = shown(AIR_HOLD_PART["tail"])
        plain_shown = shown(AIR_HOLD_PART["plain"])
        element_shown = any(
            shown(element.k * 2) or shown(element.k * 2 + 1)
            for element in hold.elements
        )
        if not (head_shown or body_shown or tail_shown or plain_shown or element_shown):
            return
        frame = create_air_hold_frame()
        visibility = AirHoldVisibility(
            head_done=body_shown and not head_shown,
            element_shown=lambda k: shown(k * 2) or shown(k * 2 + 1),
        )
        air_hold_frame(hold, state, score, now, visibility, frame)

        def key_of(model: ModelPlan) -> int:
            return _sort_key(
                model.initial_key,
                model.layer,
                width_priority_for(
                    int(hold.width),
                    model.width_base,
                    model.width_step_i32,
                ),
            )

        head_time = effective_time(
            state,
            score,
            hold.head_key,
            hold.head_frames,
        )
        if (
            head_shown
            and evaluate_input.strict_clocks
            and evaluate_input.motion_frames is None
            and not _window_predicate(state, score, -1, head_time)
        ):
            raise EvaluationError(
                f"Record {record} AIR HOLD head needs clock history outside "
                "its synchronization window"
            )
        if head_shown:
            air_hold_head_matrix(hold, frame, scratch)
            emit(
                "own",
                hold.head,
                scratch,
                key_of(hold.head),
                frame.head,
                part=AIR_HOLD_PART["head"],
                record=record,
            )
        if plain_shown:
            air_hold_plain_matrix(hold, frame, scratch)
            emit(
                "group",
                hold.plain,
                scratch,
                key_of(hold.plain),
                frame.head,
                part=AIR_HOLD_PART["plain"],
                record=record,
            )
        if body_shown or tail_shown:
            mode = _states_mode(states, record, step)
            if mode > 2:
                raise EvaluationError(
                    f"AIR HOLD {record} body is shown without an observed tint"
                )
            variant = f"~{mode}"
            if body_shown:
                air_hold_body_matrix(hold, frame, scratch)
                emit(
                    "own",
                    hold.body,
                    scratch,
                    key_of(hold.body),
                    frame.top,
                    variant=variant,
                    part=AIR_HOLD_PART["body"],
                    record=record,
                )
            if tail_shown:
                air_hold_tail_matrix(hold, frame, scratch)
                emit(
                    "own",
                    hold.tail,
                    scratch,
                    key_of(hold.tail),
                    frame.top,
                    variant=variant,
                    part=AIR_HOLD_PART["tail"],
                    record=record,
                )
        for element in hold.elements:
            for element_part in (0, 1):
                part = element.k * 2 + element_part
                if not shown(part):
                    continue
                air_hold_element_matrix(hold, frame, element.k, scratch)
                model = element.models[element_part]
                emit(
                    "own",
                    model,
                    scratch,
                    key_of(model),
                    float(frame.elements[element.k]),
                    part=part,
                    record=record,
                )

    for position in range(count):
        record_index = int(records[position])
        select_hit_depth(state, record_index)
        plan = plans[record_index]
        states = evaluate_input.model_states
        if plan.ladder is not None:
            if states is None:
                raise EvaluationError("Ladder markers need the observed model states")
            for part, element in enumerate(plan.ladder):
                if element is None or not _states_shown(
                    states, record_index, part, step
                ):
                    continue
                z = ladder_element_matrix(element, state, score, now, scratch)
                priority = min(
                    16,
                    max(1, math.floor(float(element.width) + 0.5)),
                )
                emit(
                    "own",
                    element.model,
                    scratch,
                    _sort_key(
                        element.model.initial_key,
                        element.model.layer,
                        width_priority_for(
                            priority,
                            element.model.width_base,
                            element.model.width_step_i32,
                        ),
                    ),
                    z,
                    record=record_index,
                )
            continue

        if plan.air_slide is not None:
            if states is None:
                raise EvaluationError(
                    "AIR slide markers need the observed model states"
                )
            head = plan.air_slide.head
            if _states_shown(states, record_index, AIR_SLIDE_HEAD_PART, step):
                head_time = effective_time(
                    state,
                    score,
                    head.timeline_key,
                    head.time_frames,
                )
                if (
                    evaluate_input.strict_clocks
                    and evaluate_input.motion_frames is None
                    and not _window_predicate(state, score, -1, head_time)
                ):
                    raise EvaluationError(
                        f"Record {record_index} AIR slide head needs clock history "
                        "outside its synchronization window"
                    )
                z = air_slide_head_matrix(head, state, score, scratch)
                emit(
                    "own",
                    head.model,
                    scratch,
                    _sort_key(
                        head.model.initial_key,
                        head.model.layer,
                        width_priority_for(
                            int(head.width),
                            head.model.width_base,
                            head.model.width_step_i32,
                        ),
                    ),
                    z,
                    part=AIR_SLIDE_HEAD_PART,
                    record=record_index,
                )
            for node in plan.air_slide.nodes:
                for part, model in enumerate(node.models):
                    if model is None or not _states_shown(
                        states, record_index, node.k * 2 + part, step
                    ):
                        continue
                    z = air_slide_node_matrix(
                        node,
                        part,
                        state,
                        score,
                        now,
                        scratch,
                    )
                    emit(
                        "own",
                        model,
                        scratch,
                        _sort_key(
                            model.initial_key,
                            model.layer,
                            width_priority_for(
                                int(node.width),
                                model.width_base,
                                model.width_step_i32,
                            ),
                        ),
                        z,
                        part=node.k * 2 + part,
                        record=record_index,
                    )

        if plan.air_hold is not None:
            if states is None:
                raise EvaluationError("AIR HOLD parts need the observed model states")
            if not _states_has(states, record_index):
                raise EvaluationError(
                    f"AIR HOLD {record_index} has no model observations"
                )
            emit_air_hold(plan.air_hold, record_index)

        if plan.model is None:
            continue
        model = plan.model
        placement = plan.placement
        record = plan.record
        tail = plan.tail
        air = plan.air
        slide = plan.slide
        band_state = (
            _band_state(evaluate_input.band_states, record_index, step)
            if tail is not None and evaluate_input.band_states is not None
            else 0
        )
        width = placement_width(record)
        seconds = now / 60.0
        head_visible = (
            evaluate_input.visibility is None
            or seconds < evaluate_input.visibility.head[record_index]
        )
        ground_observed = states is not None and _states_has(
            states, record_index, GROUND_MAIN_PART
        )
        if states is not None and evaluate_input.strict_clocks and not ground_observed:
            raise EvaluationError(
                f"Record {record_index} has no observed display state for its models"
            )

        def ground_shown(part: int) -> bool:
            return states is not None and _states_shown(
                states, record_index, part, step
            )

        if slide is not None:
            show_head = (
                ground_shown(GROUND_MAIN_PART)
                if ground_observed
                else (
                    head_visible
                    and now + SLIDE_HEAD_LEAD_FRAMES < slide.head_end_frames
                )
            )
            if show_head:
                te = effective_time(
                    state,
                    score,
                    placement.timeline_key,
                    placement.time_frames,
                )
                z = depth_at(
                    state,
                    depth_argument(te, now),
                    1,
                    1,
                    score.scroll,
                )
                write_matrix(
                    scratch,
                    0,
                    placement.x,
                    placement.y,
                    z,
                    placement.sx,
                    placement.sy,
                    model.model_scale_z,
                )
                emit(
                    "group",
                    model,
                    scratch,
                    _sort_key(
                        model.initial_key,
                        model.layer,
                        width_priority_for(
                            width,
                            model.width_base,
                            model.width_step_i32,
                        ),
                    ),
                    z,
                    record=record_index,
                )
            for joint in slide.joints:
                if (
                    not ground_shown(slide_joint_part(joint.index))
                    if ground_observed
                    else now >= joint.time_frames
                ):
                    continue
                te = effective_time(
                    state,
                    score,
                    joint.timeline_key,
                    joint.time_frames,
                )
                z = depth_at(
                    state,
                    depth_argument(te, now),
                    1,
                    1,
                    score.scroll,
                )
                write_matrix(
                    scratch,
                    0,
                    joint.x,
                    0,
                    z,
                    joint.sx,
                    1,
                    joint.model.model_scale_z,
                )
                emit(
                    "group",
                    joint.model,
                    scratch,
                    _sort_key(
                        joint.model.initial_key,
                        joint.model.layer,
                        width_priority_for(
                            int(joint.width),
                            joint.model.width_base,
                            joint.model.width_step_i32,
                        ),
                    ),
                    z,
                    record=record_index,
                )
        elif (
            ground_shown(GROUND_MAIN_PART)
            if ground_observed
            else head_visible and band_state == 0
        ):
            primary_type = _primary_type(record)
            z = record_depth(
                state,
                score,
                placement,
                now,
                primary_type,
            )
            write_matrix(
                scratch,
                0,
                placement.x,
                placement.y,
                z,
                placement.sx,
                placement.sy,
                model.model_scale_z,
            )
            emit(
                "group",
                model,
                scratch,
                _sort_key(
                    model.initial_key,
                    model.layer,
                    width_priority_for(
                        width,
                        model.width_base,
                        model.width_step_i32,
                    ),
                ),
                z,
                part=MINE_PART if primary_type == MINE else None,
                record=record_index,
            )

        if tail is not None and (
            ground_shown(GROUND_TAIL_PART)
            if ground_observed
            else band_state != BAND_ENDED
        ):
            te = effective_time(
                state,
                score,
                tail.timeline_key,
                tail.time_frames,
            )
            z = depth_at(
                state,
                depth_argument(te, now),
                1,
                1,
                score.scroll,
            )
            write_matrix(
                scratch,
                0,
                placement.x,
                placement.y,
                z,
                placement.sx,
                placement.sy,
                tail.model.model_scale_z,
            )
            emit(
                "group",
                tail.model,
                scratch,
                _sort_key(
                    tail.model.initial_key,
                    tail.model.layer,
                    width_priority_for(
                        width,
                        tail.model.width_base,
                        tail.model.width_step_i32,
                    ),
                ),
                z,
                record=record_index,
            )

        air_observed = (
            air is not None and states is not None and _states_has(states, record_index)
        )
        if air is not None and evaluate_input.strict_clocks and not air_observed:
            raise EvaluationError(
                f"Record {record_index} AIR has no observed display state"
            )
        if (
            air is not None
            and (
                evaluate_input.visibility is None
                or seconds < evaluate_input.visibility.air[record_index]
            )
            and (
                not air_observed
                or _states_shown(states, record_index, PLAIN_AIR_PART, step)
            )
        ):
            placed = air.plan
            te = effective_time(
                state,
                score,
                placed.timeline_key,
                placed.time_frames,
            )
            if (
                evaluate_input.strict_clocks
                and evaluate_input.motion_frames is None
                and not _window_predicate(state, score, -1, te)
            ):
                raise EvaluationError(
                    f"Record {record_index} AIR needs clock history outside "
                    "its synchronization window"
                )
            z = depth_at(
                state,
                depth_argument(te, now),
                1,
                1,
                score.scroll,
            )
            write_matrix(
                scratch,
                0,
                placed.position[0],
                placed.position[1],
                z,
                placed.scale[0],
                placed.scale[1],
                placed.scale[2],
            )
            emit(
                "own",
                air.model,
                scratch,
                _sort_key(
                    air.model.initial_key,
                    air.model.layer,
                    width_priority_for(
                        int(placed.width),
                        air.model.width_base,
                        air.model.width_step_i32,
                    ),
                ),
                z,
                part=PLAIN_AIR_PART,
                record=record_index,
            )

    for model_name, held in groups.items():
        for start in range(0, len(held.members), held.group.capacity):
            batch = sorted(
                held.members[start : start + held.group.capacity],
                key=lambda member: member.distance,
            )
            for mesh in held.meshes:
                for member in batch:
                    write(
                        member.sorting,
                        model_name,
                        mesh,
                        member.note,
                        member.key,
                        member.depth,
                        member.frame,
                        member.record,
                    )
    return written


def _window_predicate(
    state: Any,
    score: NoteTimelineScore,
    key: int,
    time: float,
) -> bool:
    from .note_timing import window_predicate

    return window_predicate(state, score, key, time, 0, 1)


def record_depth(
    state: Any,
    score: NoteTimelineScore,
    placement: Any,
    now_frames: float,
    primary_type: int,
) -> float:
    """求普通记录在给定帧时刻的深度。"""
    argument = (
        extended_depth_argument(
            state,
            score,
            placement.timeline_key,
            placement.time_frames,
        )
        if primary_type in EXTENDED_DEPTH_TYPES
        else depth_argument(
            effective_time(
                state,
                score,
                placement.timeline_key,
                placement.time_frames,
            ),
            now_frames,
        )
    )
    return depth_at(state, argument, 1, 1, score.scroll)


__all__ = [
    "EXTENDED_DEPTH_TYPES",
    "GROUND_MAIN_PART",
    "GROUND_TAIL_PART",
    "MINE",
    "MINE_PART",
    "PLAIN_AIR_PART",
    "SLIDE_HEAD_LEAD_FRAMES",
    "AirAttachment",
    "EvaluateInput",
    "EvaluateMotionFrames",
    "EvaluateStore",
    "EvaluatedInstance",
    "EvaluationError",
    "JudgeVisibility",
    "MeshMatrices",
    "ModelPlan",
    "RecordPlan",
    "SlideJointPlan",
    "SlidePlan",
    "TailPlan",
    "create_evaluate_store",
    "depth_argument",
    "evaluate_instances",
    "plan_record",
    "record_depth",
    "slide_joint_part",
    "width_priority_for",
]
