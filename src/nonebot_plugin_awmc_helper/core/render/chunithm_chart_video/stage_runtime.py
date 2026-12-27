"""Stage 场景运行时、节点状态机与 controller 调度。

逐函数对应落雪 ``stage/runtime.ts``。motion/node 行为通过注册对象注入，因而
本模块和已移植的 motion/node evaluator 均不依赖 WebGL。
"""

from __future__ import annotations

from typing import Any, NoReturn, Protocol
from dataclasses import field, dataclass
from collections.abc import Set as AbstractSet
from collections.abc import Mapping

import numpy as np

from .stage_graph import (
    StageGraph,
    StageNodeRecord,
    StageStateRecord,
    StageMotionRecord,
)
from .stage_random import StageRandom, floor_f32
from .stage_elements import StageElement, create_elements
from .stage_collision import run_collision_queries

NODE_KILLED = 0x1
NODE_HAS_CHILDREN = 0x2
NODE_VISIBLE = 0x400
NODE_IN_MOTIONS = 0x8000
NODE_FIXED_WORLD = 0x4000
NODE_COORDINATE_TARGET = 0x10000
NODE_UPDATED = 0x80000
NODE_PREPARED = 0x40000
_NODE_INITIAL_FLAGS = 0x1A80
_NODE_DEAD = 0x1F80
_RECORD_HALF_RATE = 0x800


class StageRuntimeRangeError(ValueError):
    """可被 ``skipUnregistered`` 跳过的未实现/越界 motion 或节点语义。"""


def _f32(value: float) -> float:
    return float(np.float32(value))


def _fail(message: str) -> NoReturn:
    raise StageRuntimeRangeError(f"Stage scene: {message}")


def _identity() -> np.ndarray:
    return np.eye(4, dtype=np.float32).reshape(-1).copy()


def _set_identity(matrix: np.ndarray) -> None:
    matrix.fill(0.0)
    matrix[0] = matrix[5] = matrix[10] = matrix[15] = 1.0


def _multiply_affine(left: np.ndarray, right: np.ndarray, output: np.ndarray) -> None:
    """与 ``math/matrix.ts::multiplyAffine`` 相同的 float32 求和顺序。"""
    output[3] = output[7] = output[11] = 0.0
    output[15] = 1.0
    for column in range(4):
        for row in range(3):
            value = _f32(
                _f32(
                    _f32(left[row + 4] * right[column * 4 + 1])
                    + _f32(left[row] * right[column * 4])
                )
                + _f32(left[row + 8] * right[column * 4 + 2])
            )
            output[column * 4 + row] = (
                _f32(value + left[row + 12]) if column == 3 else value
            )


class StageMotionInstance(Protocol):
    behavior: StageMotionBehavior
    record: StageMotionRecord

    def update(
        self,
        node: StageNode,
        scratch: np.ndarray,
        accumulate: bool = True,
    ) -> bool: ...

    def dispose(self, node: StageNode) -> None: ...

    def set_parameter(self, index: int, value: float) -> None: ...


class StageMotionBehavior(Protocol):
    type: int

    def create(
        self,
        scene: StageScene,
        node: StageNode,
        record: StageMotionRecord,
    ) -> StageMotionInstance: ...


@dataclass(slots=True)
class MotionSlot:
    record: StageMotionRecord
    instance: StageMotionInstance | None = None
    initialized: bool = False
    finished: bool = False
    start: float = 0.0
    length: float = -1.0


@dataclass(frozen=True, slots=True)
class PendingCommand:
    target: StageNode | None
    id: int
    state: int
    subtree: bool
    match: int


@dataclass(slots=True)
class ScheduleEntry:
    child: StageNodeRecord
    parameters: int
    id: int
    state_request: int
    age: float = 0.0
    flags: int = 0
    start: float = 0.0
    end: float = -1.0
    batch: int = 1
    repeat: int = 1
    next: float = -1.0
    remaining: int = -1
    interval: float = -1.0
    spawned: int = 0
    created_at_pass: int = 0


@dataclass(slots=True)
class StageController:
    type: int
    parameters: int
    age: float = 0.0
    state_age: float = 0.0
    flags: int = 0
    passes: int = 0
    life: float = -1.0
    schedule: list[ScheduleEntry] = field(default_factory=list)
    kill_when_children_done: bool = False


class StageNodeBehavior(Protocol):
    type: int

    def construct(self, node: StageNode) -> None: ...

    def update(self, node: StageNode) -> None: ...

    def set_parameter(self, node: StageNode, index: int, value: float) -> None: ...

    def post(self, node: StageNode) -> None: ...

    def after_children(self, node: StageNode) -> None: ...

    def prepare(self, node: StageNode) -> None: ...

    def dispose(self, node: StageNode) -> None: ...

    def finish_step(self, scene: StageScene) -> None: ...

    def joint(
        self,
        node: StageNode,
        world: np.ndarray,
        index: int,
        name: int,
    ) -> bool: ...

    def joint_index(self, node: StageNode, name: int) -> int: ...


@dataclass(slots=True)
class StageLightGroups:
    values: tuple[int, ...]

    def __getitem__(self, index: int) -> int:
        return self.values[index]


@dataclass(slots=True)
class StageTraversalClock:
    construction_phase: int = 0
    frame_phase: int = 0


@dataclass(frozen=True, slots=True)
class StageHeldState:
    state: int
    match: int


@dataclass(slots=True)
class StageSceneOptions:
    graph: StageGraph
    random: StageRandom
    motions: Mapping[int, StageMotionBehavior]
    nodes: Mapping[int, StageNodeBehavior]
    maximum_particles: int = 10000
    generic_nodes: bool = False
    skip_unregistered: bool = False
    model: Any = None
    animation: Any = None
    viewport: tuple[int, int] | None = None
    draw_index: int = 0
    target_scene: str | None = None
    held_states: Mapping[int, StageHeldState] | None = None
    light_groups: StageLightGroups | None = None
    unique_environment_owner: str | None = None
    traversal_clock: StageTraversalClock | None = None


@dataclass(slots=True, eq=False)
class StageNode:
    scene: StageScene
    record: StageNodeRecord | None
    parent: StageNode | None
    coordinate_parent: StageNode | None
    coordinate_mode: int
    translation_only: int
    children: list[StageNode]
    id: int
    ordinal: int
    count: int
    spawn_index: int
    birth: float
    end: float
    state_index: int
    flags: int
    delta: float
    half_rate_phase: int
    world: np.ndarray
    local: np.ndarray
    transform_epoch: int = 0
    carry: np.ndarray | None = None
    offset: np.ndarray | None = None
    fixed_world: np.ndarray | None = None
    controller: StageController | None = None
    before: list[MotionSlot] = field(default_factory=list)
    state_motions: list[MotionSlot] = field(default_factory=list)
    after: list[MotionSlot] = field(default_factory=list)
    pending: list[PendingCommand] = field(default_factory=list)
    graveyard: list[StageMotionInstance] = field(default_factory=list)
    elements: list[StageElement | None] = field(default_factory=list)
    translucent: bool = False
    extension: Any = None


@dataclass(slots=True)
class StageScene:
    graph: StageGraph
    random: StageRandom
    tick: int
    traversal_clock: StageTraversalClock
    failure: str | None
    global_color: int
    missing: set[str]
    options: StageSceneOptions
    class_state: dict[str, Any]
    top: StageNode | None = None
    root: StageNode | None = None


def scene_state(scene: StageScene, key: str, create):
    if key not in scene.class_state:
        scene.class_state[key] = create()
    return scene.class_state[key]


def _find_state(node: StageNode, identifier: int) -> int:
    record = node.record
    assert record is not None
    states = record.states
    current = node.state_index

    def preferred(state: StageStateRecord) -> bool:
        return state.from_id == -1 or (
            current > 0 and state.from_id == states[current].id
        )

    if identifier < len(states):
        candidate = states[identifier]
        if candidate.id == identifier and (
            candidate.from_id == -1 or preferred(candidate)
        ):
            return identifier
    found = -1
    for index, state in enumerate(states):
        if state.id == identifier:
            found = index
            if preferred(state):
                break
    return found


def resolve_state(node: StageNode, request: int, missing_is_none: bool) -> int:
    record = node.record
    if record is None:
        return 0
    identifier = record.default_state if request == -1 else request
    if identifier == -1:
        return 0
    if identifier == -2:
        next_id = (
            record.states[node.state_index].next_id
            if node.state_index < len(record.states)
            else -1
        )
        if next_id >= 0:
            found = next(
                (
                    index
                    for index, state in enumerate(record.states)
                    if state.id == next_id
                ),
                -1,
            )
            if found >= 0:
                return found
        identifier = record.default_state
        if identifier == -1:
            return 0
    found = _find_state(node, identifier)
    if found == -1 and record.default_state != -1:
        found = _find_state(node, record.default_state)
    if found == -1:
        return -1 if missing_is_none else 0
    return found


def _slots(records: tuple[StageMotionRecord, ...] | None) -> list[MotionSlot]:
    return [MotionSlot(record) for record in (records or ())]


def set_state(node: StageNode, index: int, keep_carry: bool) -> None:
    record = node.record
    if record is None or index < 0 or index >= len(record.states):
        return
    previous = (
        record.states[node.state_index]
        if node.state_index < len(record.states)
        else None
    )
    state = record.states[index]
    node.state_index = index
    if state.flags & 1 and node.controller is not None:
        node.controller.state_age = 0.0
    for slot in node.state_motions:
        if slot.instance is not None:
            node.graveyard.append(slot.instance)
    node.state_motions = _slots(state.motions)
    for slot in node.state_motions:
        _prepare_slot(node.scene, node, slot)
    if keep_carry:
        return
    if state.carry != 0:
        if node.carry is not None:
            if previous is not None and previous.flags & 2:
                node.carry[:] = node.local
            else:
                product = np.empty(16, dtype=np.float32)
                _multiply_affine(node.carry, node.local, product)
                node.carry[:] = product
        else:
            node.carry = node.local.copy()
        if state.carry == 1:
            carry = node.carry
            assert carry is not None
            translation = carry[12:15].copy()
            _set_identity(carry)
            carry[12:15] = translation
    else:
        node.carry = None


def _random_up_to(random: StageRandom, base: float, limit: float) -> float:
    return floor_f32(random.float_range(base, _f32(limit + 1.0)))


def _prepare_slot(scene: StageScene, node: StageNode, slot: MotionSlot) -> None:
    if not slot.initialized:
        slot.initialized = True
        slot.start = slot.record.start
        slot.length = slot.record.length
        if slot.record.start_range > 0:
            slot.start = _random_up_to(
                scene.random,
                slot.record.start,
                slot.record.start_range,
            )
        if slot.record.length_range > 0:
            slot.length = _random_up_to(
                scene.random,
                slot.record.length,
                slot.record.length_range,
            )
    controller = node.controller
    if controller is None or slot.start > controller.state_age:
        return
    behavior = scene.options.motions.get(slot.record.type)
    if behavior is None:
        if not scene.options.skip_unregistered:
            _fail(f"no evaluator for motion type {slot.record.type}")
        scene.missing.add(f"motion {slot.record.type}")
        slot.finished = True
        return
    try:
        slot.instance = behavior.create(scene, node, slot.record)
    except Exception as error:
        _skip_motion(node, slot, error)


def _skip_motion(node: StageNode, slot: MotionSlot, error: Exception) -> None:
    scene = node.scene
    if not scene.options.skip_unregistered or not isinstance(
        error, StageRuntimeRangeError
    ):
        raise error
    scene.missing.add(f"motion {slot.record.type}: {error}")
    if slot.instance is not None:
        dispose = getattr(slot.instance, "dispose", None)
        if dispose is not None:
            dispose(node)
    slot.instance = None
    slot.finished = True


def _prepare_motions(scene: StageScene, node: StageNode) -> None:
    for motion_list in (node.before, node.state_motions, node.after):
        for slot in motion_list:
            if slot.instance is None and not slot.finished:
                _prepare_slot(scene, node, slot)


def _retire_motions(node: StageNode) -> None:
    controller = node.controller
    if controller is None:
        return
    for motion_list in (node.before, node.state_motions, node.after):
        for slot in motion_list:
            if (
                slot.instance is not None
                and slot.record.length >= 0
                and controller.state_age >= _f32(_f32(slot.length + slot.start) - 1.0)
            ):
                dispose = getattr(slot.instance, "dispose", None)
                if dispose is not None:
                    dispose(node)
                slot.instance = None
                slot.finished = True


_DEFERRED_TRANSFORM: StageNode | None = None


def stage_transform_required(node: StageNode) -> bool:
    return _DEFERRED_TRANSFORM is not node


def _run_list(node: StageNode, motion_list: list[MotionSlot], accumulate: bool) -> None:
    transform = stage_transform_required(node)
    scratch = np.empty(16, dtype=np.float32)
    product = np.empty(16, dtype=np.float32)
    for slot in motion_list:
        if slot.instance is None:
            continue
        if transform:
            _set_identity(scratch)
        try:
            produced = slot.instance.update(node, scratch, accumulate)
        except Exception as error:
            _skip_motion(node, slot, error)
            continue
        if transform and accumulate and produced:
            _multiply_affine(node.local, scratch, product)
            node.local[:] = product


def _defer(owner: StageNode, command: PendingCommand) -> None:
    if owner.record is None:
        _fail("deferred state request on the scene top")
    owner.pending.append(command)


def _selects(node: StageNode, identifier: int, match: int) -> bool:
    assert node.record is not None
    record_id = node.record.id
    if match == -1:
        return record_id == identifier or identifier == -1
    return (record_id == identifier or identifier == -1) and node.id == match


def request_state(node: StageNode, request: int) -> None:
    index = resolve_state(node, request, True)
    if index < 0:
        return
    if node.flags & NODE_IN_MOTIONS:
        _defer(node, PendingCommand(None, 0, request, False, -1))
    else:
        set_state(node, index, False)


def _search_siblings(first: StageNode, identifier: int, state: int, match: int) -> None:
    siblings = first.parent.children if first.parent is not None else [first]
    start = next(
        (index for index, candidate in enumerate(siblings) if candidate is first),
        None,
    )
    if start is None:
        return
    for index in range(start, len(siblings)):
        node = siblings[index]
        if (
            node.record is not None
            and not (node.flags & NODE_KILLED)
            and _selects(node, identifier, match)
        ):
            state_index = resolve_state(node, state, True)
            if state_index >= 0:
                if node.flags & NODE_IN_MOTIONS:
                    _defer(first, PendingCommand(node, identifier, state, False, -1))
                else:
                    set_state(node, state_index, False)
        if node.children and not (node.children[0].flags & NODE_KILLED):
            _search_siblings(node.children[0], identifier, state, match)


def _search_subtree(node: StageNode, identifier: int, state: int, match: int) -> None:
    if (
        node.record is not None
        and not (node.flags & NODE_KILLED)
        and _selects(node, identifier, match)
    ):
        state_index = resolve_state(node, state, True)
        if state_index >= 0:
            if node.flags & NODE_IN_MOTIONS:
                _defer(node, PendingCommand(None, identifier, state, True, -1))
            else:
                set_state(node, state_index, False)
    if node.children and not (node.children[0].flags & NODE_KILLED):
        for child in node.children:
            _search_subtree(child, identifier, state, match)


def request_tree_state(
    caller: StageNode,
    target: StageNode,
    identifier: int,
    state: int,
    match: int,
) -> None:
    if caller.flags & NODE_IN_MOTIONS:
        _defer(caller, PendingCommand(target, identifier, state, False, match))
    else:
        _search_siblings(target, identifier, state, match)


def request_subtree_state(
    caller: StageNode,
    target: StageNode,
    identifier: int,
    state: int,
    match: int,
) -> None:
    if caller.flags & NODE_IN_MOTIONS:
        _defer(caller, PendingCommand(target, identifier, state, True, match))
    else:
        _search_subtree(target, identifier, state, -1)


def _run_pending(node: StageNode) -> None:
    pending = node.pending
    node.pending = []
    for command in pending:
        if command.target is None:
            request_state(node, command.state)
        elif command.subtree:
            request_subtree_state(
                node,
                command.target,
                command.id,
                command.state,
                command.match,
            )
        else:
            request_tree_state(
                node,
                command.target,
                command.id,
                command.state,
                command.match,
            )


def apply_motions(node: StageNode) -> None:
    node.flags |= NODE_IN_MOTIONS
    _run_list(node, node.before, False)
    node.flags &= ~NODE_IN_MOTIONS
    _run_pending(node)
    node.flags |= NODE_IN_MOTIONS
    if node.state_motions:
        _set_identity(node.local)
        _run_list(node, node.state_motions, True)
    _run_list(node, node.after, False)
    node.flags &= ~NODE_IN_MOTIONS
    _run_pending(node)


def _behavior_of(scene: StageScene, node: StageNode) -> Any:
    if node.record is None:
        return None
    if scene.options.generic_nodes and node is not scene.root:
        return None
    return scene.options.nodes.get(node.record.type)


def compute_world(node: StageNode) -> None:
    world = node.world
    if node.flags & NODE_FIXED_WORLD:
        if node.fixed_world is not None:
            world[:] = node.fixed_world
        return
    _set_identity(world)
    record = node.record
    parent = node.coordinate_parent
    if record is None:
        if parent is not None:
            world[:] = parent.world
    else:
        if node.coordinate_mode == 0:
            if parent is not None:
                world[:] = parent.world
        elif node.coordinate_mode == 2 and parent is not None:
            world[:] = parent.world
            name = node.scene.graph.pointer(record.offset + 0x20)
            behavior = _behavior_of(node.scene, parent)
            if behavior is not None and hasattr(behavior, "joint"):
                behavior.joint(
                    parent,
                    world,
                    record.joint_index,
                    name if name is not None else -1,
                )
        if (
            node.coordinate_mode != 1
            and parent is not None
            and node.translation_only == 1
        ):
            translation = world[12:15].copy()
            _set_identity(world)
            world[12:15] = translation
    if node.offset is not None:
        product = np.empty(16, dtype=np.float32)
        _multiply_affine(world, node.offset, product)
        world[:] = product
    if node.carry is not None:
        product = np.empty(16, dtype=np.float32)
        _multiply_affine(world, node.carry, product)
        world[:] = product


def _default_update(node: StageNode) -> None:
    compute_world(node)
    apply_motions(node)


# ---- controllers ---------------------------------------------------------


def _next_emission(
    scene: StageScene,
    controller: StageController,
    entry: ScheduleEntry,
) -> float:
    graph = scene.graph
    interval = graph.f32(entry.parameters + 40)
    if interval < 0:
        return -1.0
    limit = graph.f32(entry.parameters + 44)
    value = (
        _f32(interval + controller.age)
        if limit <= 0
        else floor_f32(
            _f32(scene.random.float_range(interval, _f32(limit + 1.0)) + controller.age)
        )
    )
    if not (entry.flags & 1) and graph.f32(entry.parameters + 8) > 0:
        return _f32(entry.start + interval)
    return value


def _create_schedule(
    scene: StageScene,
    controller: StageController,
    record: StageNodeRecord,
    state_request: int,
    identifier: int,
) -> None:
    graph = scene.graph
    for child in record.children:
        if not (child.flags & 1):
            continue
        assert child.controller is not None
        parameters = child.controller.parameters
        entry = ScheduleEntry(
            child=child,
            parameters=parameters,
            id=identifier,
            state_request=state_request,
            start=graph.f32(parameters + 8),
            created_at_pass=controller.passes,
        )
        spread = graph.f32(parameters + 12)
        if spread > 0:
            entry.start = _random_up_to(scene.random, entry.start, spread)
        entry.start = _f32(controller.age + entry.start)
        end = graph.f32(parameters + 24)
        if end > 0:
            value = end
            end_spread = graph.f32(parameters + 28)
            if end_spread > 0:
                value = _random_up_to(scene.random, end, end_spread)
            value = _f32(value - entry.start)
            if value < 0:
                entry.flags |= 2
            entry.end = _f32(value + controller.age)
        entry.next = _next_emission(scene, controller, entry)
        emissions = graph.i32(parameters + 52)
        if emissions > 0:
            high = graph.i32(parameters + 56)
            entry.remaining = (
                scene.random.int_range(emissions, high)
                if high > emissions
                else emissions
            )
        span = graph.f32(parameters + 60)
        if span > 0:
            limit = graph.f32(parameters + 64)
            entry.interval = (
                _random_up_to(scene.random, span, limit) if limit > 0 else span
            )
        controller.schedule.append(entry)


def _due(scene: StageScene, controller: StageController, entry: ScheduleEntry) -> int:
    graph = scene.graph
    if entry.flags & 2:
        return 0
    age = controller.age
    if entry.start > age:
        controller.flags |= 1
        return 0
    if entry.end > 0 and entry.age > entry.end:
        return 0
    if entry.remaining == -1 and entry.interval < 0:
        pending = entry.next >= 0
    elif entry.interval >= 0:
        pending = not (entry.interval <= entry.age)
    else:
        pending = entry.remaining >= 1 and not (entry.next <= 0)
    if pending:
        controller.flags |= 1
    batches = 1
    if entry.flags & 1:
        if entry.next < 0 or age <= entry.next:
            return 0
        if entry.interval > 0 and entry.age > entry.interval:
            return 0
        if entry.remaining != -1 and entry.remaining <= 0:
            return 0
        interval = graph.f32(entry.parameters + 40)
        batches = (
            int(_f32(_f32(age - entry.next) / interval)) & 0xFFFFFFFF
            if interval > 0
            else 0
        )
        if batches == 0:
            batches = 1
        if entry.remaining > 0:
            if batches > entry.remaining:
                batches = entry.remaining
            entry.remaining -= batches
        if entry.remaining > 0:
            controller.flags |= 1
        entry.next = _next_emission(scene, controller, entry)
        if entry.flags & 4:
            return 0
    else:
        entry.flags |= 1
        if entry.remaining > 0:
            entry.remaining -= 1
            if entry.remaining > 0:
                controller.flags |= 1
        if graph.u32(entry.parameters + 4) & 0x10:
            return batches
    if graph.u32(entry.parameters + 48) < scene.random.int_below(99):
        return 0
    return batches


def _spawn(
    scene: StageScene,
    parent: StageNode,
    entry: ScheduleEntry,
    batches: int,
) -> None:
    graph = scene.graph
    for _ in range(batches):
        count = 1
        low = graph.i32(entry.parameters + 32)
        if low > 0:
            count = low
            high = graph.i32(entry.parameters + 36)
            if high > low:
                count = scene.random.int_range(low, high)
        if entry.batch > 1:
            count *= entry.batch
        for ordinal in range(count):
            _create_node(
                scene,
                parent,
                entry.child,
                _Creation(
                    id=entry.id,
                    count=count,
                    ordinal=ordinal,
                    birth=entry.age,
                    end=entry.end,
                    spawn_index=entry.spawned,
                    state_request=entry.state_request,
                ),
            )
            entry.spawned += 1


def _controller_pre(scene: StageScene, node: StageNode) -> None:
    controller = node.controller
    assert controller is not None
    controller.passes += 1
    if controller.flags & 2:
        return
    controller.flags &= ~1
    if controller.flags & 4:
        controller.flags &= ~4
        return
    for entry in controller.schedule:
        batches = _due(scene, controller, entry)
        if batches == 0:
            continue
        if entry.flags & 8:
            entry.flags &= ~8
        else:
            _spawn(scene, node, entry, batches)


def _controller_age(node: StageNode) -> None:
    controller = node.controller
    assert controller is not None
    if not (controller.flags & 2):
        controller.age = _f32(controller.age + node.delta)
        controller.state_age = _f32(node.delta + controller.state_age)
        for entry in controller.schedule:
            if entry.flags & 1:
                entry.age = _f32(node.delta + entry.age)
    if controller.type == 2 and _controller_expired(node):
        node.flags |= NODE_KILLED


def _controller_expired(node: StageNode) -> bool:
    controller = node.controller
    assert controller is not None
    assert node.record is not None
    graph = node.scene.graph
    parameters = controller.parameters
    end = graph.f32(parameters + 24)
    if (
        controller.flags & 2
        or (graph.f32(parameters + 16) >= 0 and controller.age >= controller.life)
        or (end >= 0 and _f32(node.birth + controller.age) >= node.end)
    ):
        controller.flags |= 2
        node.flags |= _NODE_DEAD
        return not (node.record.flags & 0x40) or not node.children
    return False


# ---- construction ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Creation:
    id: int
    count: int
    ordinal: int
    birth: float
    end: float
    spawn_index: int
    state_request: int


def _create_controller(
    scene: StageScene,
    node: StageNode,
    record: StageNodeRecord,
    creation: _Creation,
) -> StageController:
    graph = scene.graph
    assert record.controller is not None
    kind = record.controller.type
    if kind not in {2, 4}:
        _fail(f"controller type {kind}")
    parameters = record.controller.parameters
    controller = StageController(
        type=kind,
        parameters=parameters,
        flags=1,
        kill_when_children_done=kind == 4 and graph.u32(parameters + 8) == 2,
    )
    if kind == 2:
        life = graph.f32(parameters + 16)
        if life > 0:
            controller.life = life
            life_range = graph.f32(parameters + 20)
            if life_range > 0:
                controller.life = _random_up_to(scene.random, life, life_range)
        if graph.u32(parameters + 84) != 0:
            _fail("controller sound cue")
    node.controller = controller
    _create_schedule(scene, controller, record, creation.state_request, creation.id)
    return controller


def _create_node(
    scene: StageScene,
    parent: StageNode | None,
    record: StageNodeRecord | None,
    creation: _Creation,
    constructed: bool = True,
) -> StageNode:
    clock = scene.traversal_clock
    clock.construction_phase ^= 1
    node = StageNode(
        scene=scene,
        record=record,
        parent=parent,
        coordinate_parent=parent,
        coordinate_mode=record.coordinate_mode if record is not None else 0,
        translation_only=record.translation_only if record is not None else 0,
        children=[],
        id=creation.id,
        ordinal=creation.ordinal,
        count=creation.count,
        spawn_index=creation.spawn_index,
        birth=creation.birth,
        end=creation.end,
        state_index=0,
        flags=_NODE_INITIAL_FLAGS,
        delta=1.0,
        half_rate_phase=clock.construction_phase,
        world=_identity(),
        local=_identity(),
    )
    if record is not None:
        held = (
            scene.options.held_states.get(record.id)
            if scene.options.held_states is not None
            else None
        )
        request = (
            held.state
            if held is not None and (held.match == -1 or held.match == creation.id)
            else creation.state_request
        )
        node.state_index = resolve_state(node, request, False)
    if parent is not None:
        parent.children.append(node)
        parent.flags |= NODE_HAS_CHILDREN
    if record is not None and record.flags & 8:
        node.flags |= NODE_VISIBLE
    if record is not None:
        _create_controller(scene, node, record, creation)
    if record is not None and constructed:
        node.elements = list(create_elements(node))
        set_state(node, node.state_index, True)
        node.before = _slots(record.before)
        for slot in node.before:
            _prepare_slot(scene, node, slot)
        node.after = _slots(record.after)
        for slot in node.after:
            _prepare_slot(scene, node, slot)
    behavior = _behavior_of(scene, node)
    if (
        record is not None
        and behavior is None
        and not scene.options.generic_nodes
        and node is not scene.root
    ):
        scene.missing.add(f"node {record.type}")
    construct = getattr(behavior, "construct", None)
    if construct is not None:
        construct(node)
    else:
        node.flags |= NODE_VISIBLE
    return node


def create_stage_scene(options: StageSceneOptions) -> StageScene:
    light_groups = options.light_groups
    if light_groups is not None and (
        len(light_groups.values) != 10
        or any(
            type(group) is not int or group < 0 or group > 31
            for group in light_groups.values
        )
    ):
        _fail("invalid player light-group slots")
    scene = StageScene(
        graph=options.graph,
        random=options.random,
        tick=0,
        traversal_clock=options.traversal_clock or StageTraversalClock(),
        failure=None,
        global_color=0,
        missing=set(),
        options=options,
        class_state={},
    )
    creation = _Creation(-1, 1, 0, -1.0, -1.0, 0, -1)
    scene.top = _create_node(scene, None, None, creation)
    scene.root = _create_node(
        scene,
        scene.top,
        options.graph.root,
        creation,
        constructed=False,
    )
    return scene


# ---- passes ---------------------------------------------------------------


def _pre_pass(scene: StageScene, node: StageNode) -> None:
    if not (node.flags & NODE_KILLED):
        _prepare_motions(scene, node)
    if not (node.flags & 0xD):
        if node.controller is not None:
            _controller_pre(scene, node)
        if not (node.flags & 0x80):
            node.flags |= NODE_PREPARED
        for child in node.children:
            _pre_pass(scene, child)


def _update_pass(scene: StageScene, node: StageNode, parent: StageNode | None) -> None:
    if node.flags & 0x15:
        return
    if parent is not None:
        node.delta = parent.delta
        if (
            node.flags & NODE_UPDATED
            and node.record is not None
            and node.record.flags & _RECORD_HALF_RATE
        ):
            node.delta = _f32(parent.delta + parent.delta)
            if scene.traversal_clock.frame_phase == node.half_rate_phase:
                return
    if node.flags & 0x200100:
        for child in node.children:
            _update_pass(scene, child, node)
        return
    behavior = _behavior_of(scene, node)
    update = getattr(behavior, "update", None)
    try:
        if update is not None:
            update(node)
        else:
            _default_update(node)
    finally:
        global _DEFERRED_TRANSFORM
        _DEFERRED_TRANSFORM = None
    node.flags |= NODE_UPDATED
    for child in node.children:
        _update_pass(scene, child, node)
    after_children = getattr(behavior, "after_children", None)
    if after_children is not None:
        after_children(node)
    if not (node.flags & 0x200300):
        post = getattr(behavior, "post", None)
        if post is not None:
            post(node)


def independent_seek_leaves(graph: StageGraph) -> AbstractSet[StageNodeRecord]:
    """保守返回空集：总会计算全部 transform，牺牲 seek 优化但不改变成片语义。"""
    return frozenset()


def _draw_pass(scene: StageScene, node: StageNode) -> None:
    if (
        node.flags & NODE_UPDATED
        and node.record is not None
        and node.record.flags & _RECORD_HALF_RATE
        and scene.traversal_clock.frame_phase == node.half_rate_phase
    ):
        return
    if not (node.flags & NODE_KILLED):
        _retire_motions(node)
    if node.flags & 0x45:
        return
    if node.controller is not None:
        _controller_age(node)
    if not (node.flags & 0x1000):
        behavior = _behavior_of(scene, node)
        prepare = getattr(behavior, "prepare", None)
        if prepare is not None:
            prepare(node)
    for child in node.children:
        _draw_pass(scene, child)


def _release_coordinate_target(target: StageNode) -> None:
    root = target
    while root.parent is not None:
        root = root.parent

    def visit(node: StageNode) -> None:
        if node.coordinate_parent is target:
            node.coordinate_parent = node.parent
        for child in node.children:
            visit(child)

    visit(root)


def _retire_subtree(node: StageNode) -> None:
    if node.flags & NODE_COORDINATE_TARGET:
        _release_coordinate_target(node)
    behavior = _behavior_of(node.scene, node)
    dispose = getattr(behavior, "dispose", None)
    if dispose is not None:
        dispose(node)
    for motion_list in (node.before, node.state_motions, node.after):
        for slot in motion_list:
            if slot.instance is not None:
                motion_dispose = getattr(slot.instance, "dispose", None)
                if motion_dispose is not None:
                    motion_dispose(node)
    for motion in node.graveyard:
        dispose_motion = getattr(motion, "dispose", None)
        if dispose_motion is not None:
            dispose_motion(node)
    for element in node.elements:
        if element is not None:
            dispose_element = getattr(element, "dispose", None)
            if dispose_element is not None:
                dispose_element()
    for child in node.children:
        _retire_subtree(child)


def _retire_pass(node: StageNode) -> None:
    if node.graveyard:
        dead = node.graveyard
        node.graveyard = []
        for motion in dead:
            dispose = getattr(motion, "dispose", None)
            if dispose is not None:
                dispose(node)
    for index in range(len(node.children) - 1, -1, -1):
        child = node.children[index]
        if child.flags & NODE_KILLED:
            _retire_subtree(child)
            node.children.pop(index)
        else:
            _retire_pass(child)


def step_stage_scenes(
    scenes: tuple[StageScene, ...] | list[StageScene],
    delta: float = 1.0,
    seek: bool = False,
) -> None:
    for scene in scenes:
        if scene.failure is not None:
            raise RuntimeError(f"Stage scene: failed step: {scene.failure}")
    try:
        for scene in scenes:
            run_collision_queries(scene)
        for scene in scenes:
            if scene.tick != 0:
                assert scene.top is not None
                _draw_pass(scene, scene.top)
            assert scene.top is not None
            _retire_pass(scene.top)
        for clock in {
            id(scene.traversal_clock): scene.traversal_clock for scene in scenes
        }.values():
            clock.frame_phase ^= 1
        for scene in scenes:
            assert scene.top is not None
            scene.top.delta = delta
            _pre_pass(scene, scene.top)
            _update_pass(scene, scene.top, None)
        for scene in scenes:
            scene.tick += 1
    except Exception as error:
        message = str(error)
        for scene in scenes:
            scene.failure = message
        raise


def step_stage_scene(scene: StageScene, delta: float = 1.0) -> None:
    step_stage_scenes([scene], delta)


def finish_stage_scenes(scenes: tuple[StageScene, ...] | list[StageScene]) -> None:
    for scene in scenes:
        for behavior in scene.options.nodes.values():
            finish_step = getattr(behavior, "finish_step", None)
            if finish_step is not None:
                finish_step(scene)


def stage_node_drawable(node: StageNode) -> bool:
    if (node.flags & 0xC00425) != 0 or (node.flags & NODE_UPDATED) == 0:
        return False
    parent = node.parent
    while parent is not None:
        if parent.flags & 0x25:
            return False
        parent = parent.parent
    return True


def live_nodes(scene: StageScene) -> list[StageNode]:
    result: list[StageNode] = []

    def visit(node: StageNode) -> None:
        result.append(node)
        for child in node.children:
            visit(child)

    assert scene.root is not None
    visit(scene.root)
    return result


__all__ = [
    "NODE_COORDINATE_TARGET",
    "NODE_FIXED_WORLD",
    "NODE_HAS_CHILDREN",
    "NODE_IN_MOTIONS",
    "NODE_KILLED",
    "NODE_PREPARED",
    "NODE_UPDATED",
    "NODE_VISIBLE",
    "MotionSlot",
    "PendingCommand",
    "ScheduleEntry",
    "StageController",
    "StageHeldState",
    "StageLightGroups",
    "StageMotionBehavior",
    "StageMotionInstance",
    "StageNode",
    "StageNodeBehavior",
    "StageRuntimeRangeError",
    "StageScene",
    "StageSceneOptions",
    "StageTraversalClock",
    "apply_motions",
    "compute_world",
    "create_stage_scene",
    "finish_stage_scenes",
    "independent_seek_leaves",
    "live_nodes",
    "request_state",
    "request_subtree_state",
    "request_tree_state",
    "resolve_state",
    "scene_state",
    "set_state",
    "stage_node_drawable",
    "stage_transform_required",
    "step_stage_scene",
    "step_stage_scenes",
]
