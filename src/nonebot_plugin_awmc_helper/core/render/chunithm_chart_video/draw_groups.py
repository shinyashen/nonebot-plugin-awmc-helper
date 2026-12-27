"""落雪 ``notes/render/drawGroups.ts`` 的 pass 内排序与分组。"""

from __future__ import annotations

from typing import Any, Literal
from dataclasses import dataclass
from collections.abc import Callable, Sequence

import numpy as np

PassSortMode = Literal[
    "depthAscending",
    "depthDescending",
    "keyAscending",
    "keyDescending",
]


def sort_key(initial_key: int, layer: int, width_priority: int) -> int:
    """把 u16 initial key 的 bit15、layer 和 width priority 固化为 u16。"""
    if type(initial_key) is not int or not 0 <= initial_key <= 0xFFFF:
        raise ValueError(
            f"An initial sort key is an integer in 0..0xffff, got {initial_key}"
        )
    if type(layer) is not int or not 0 <= layer <= 255:
        raise ValueError(f"A draw layer is an integer in 0..255, got {layer}")
    if type(width_priority) is not int or not 0 <= width_priority <= 255:
        raise ValueError(
            f"A width priority is an integer in 0..255, got {width_priority}"
        )
    return (initial_key & 0x8000) | ((layer << 8) & 0x7F00) | width_priority


def layer_of(key: int) -> int:
    return (key >> 8) & 0x7F


def priority_of(key: int) -> int:
    return key & 0xFF


@dataclass(frozen=True, slots=True)
class DrawGroup:
    key: int
    first: int
    count: int


@dataclass(frozen=True, slots=True)
class GroupOrderState:
    order: np.ndarray
    scratch: np.ndarray
    group_starts: np.ndarray
    group_keys: np.ndarray


def create_group_order(capacity: int) -> GroupOrderState:
    if type(capacity) is not int or capacity <= 0:
        raise ValueError(
            f"Group order capacity must be a positive integer, got {capacity}"
        )
    return GroupOrderState(
        order=np.empty(capacity, dtype="i4"),
        scratch=np.empty(capacity, dtype="i4"),
        group_starts=np.empty(capacity, dtype="i4"),
        group_keys=np.empty(capacity, dtype="i4"),
    )


def _orders_by_key(mode: str) -> bool:
    return mode in {"keyAscending", "keyDescending"}


def order_instances(
    keys: Sequence[int] | np.ndarray,
    depths: Sequence[float] | np.ndarray,
    count: int,
    mode: PassSortMode,
    state: GroupOrderState,
) -> int:
    """按 pass 模式稳定排序索引，并写入 group-run 边界。"""
    if type(count) is not int or count < 0 or count > len(state.order):
        raise ValueError(
            f"Ordering {count} instances exceeds the {len(state.order)} slots"
        )
    if len(keys) < count or len(depths) < count:
        raise ValueError(f"Ordering {count} instances needs {count} keys and depths")
    by_key = _orders_by_key(mode)
    key_descending = mode == "keyDescending"
    depth_descending = mode != "depthAscending"

    def rank(index: int) -> Any:
        key_rank = -int(keys[index]) if key_descending else int(keys[index])
        depth_rank = -float(depths[index]) if depth_descending else float(depths[index])
        return (key_rank, depth_rank, index) if by_key else (depth_rank, index)

    ordered = sorted(range(count), key=rank)
    for position, index in enumerate(ordered):
        state.order[position] = index

    groups = 0
    at = 0
    while at < count:
        key = int(keys[int(state.order[at])])
        end = at + 1
        while end < count and int(keys[int(state.order[end])]) == key:
            end += 1
        state.group_starts[groups] = at
        state.group_keys[groups] = key
        groups += 1
        at = end
    return groups


def build_groups(
    instances: Sequence[Any],
    order: np.ndarray,
    mode: PassSortMode,
) -> tuple[DrawGroup, ...]:
    """物化为测试/离线探针使用的 group 列表，并写回调用方 order。"""
    if len(order) < len(instances):
        raise ValueError(
            "Instance order buffer holds "
            f"{len(order)} but {len(instances)} instances were given"
        )
    count = len(instances)
    if count == 0:
        return ()
    keys = np.asarray(
        [
            instance["key"] if isinstance(instance, dict) else instance.key
            for instance in instances
        ],
        dtype="i4",
    )
    depths = np.asarray(
        [
            instance["depth"] if isinstance(instance, dict) else instance.depth
            for instance in instances
        ],
        dtype="f8",
    )
    state = create_group_order(count)
    groups = order_instances(keys, depths, count, mode, state)
    order[:count] = state.order[:count]
    output: list[DrawGroup] = []
    for group in range(groups):
        first = int(state.group_starts[group])
        end = int(state.group_starts[group + 1]) if group + 1 < groups else count
        output.append(
            DrawGroup(
                int(state.group_keys[group]),
                first,
                end - first,
            )
        )
    return tuple(output)


def rebatch_by_mesh(
    order: np.ndarray,
    from_index: int,
    to_index: int,
    model_of: Callable[[int], str],
    depth_of: Callable[[int], float],
    mesh_order_of: Callable[[int], int],
    target: np.ndarray,
) -> tuple[int, bool]:
    """将同一 model/depth 的重复 mesh 模式整体重排为逐 mesh 连续。"""
    span = to_index - from_index
    if span <= 1:
        if span == 1:
            target[0] = order[from_index]
        return span, False
    first_slot = int(order[from_index])
    model = model_of(first_slot)
    depth = depth_of(first_slot)
    for position in range(from_index, to_index):
        slot = int(order[position])
        if model_of(slot) != model or depth_of(slot) != depth:
            target[:span] = order[from_index:to_index]
            return span, False

    block_start = from_index
    pattern_length = 0
    blocks = 0
    for position in range(from_index, to_index + 1):
        ends_block = position == to_index or (
            position > from_index
            and mesh_order_of(int(order[position]))
            <= mesh_order_of(int(order[position - 1]))
        )
        if not ends_block:
            continue
        length = position - block_start
        if blocks == 0:
            pattern_length = length
        elif length != pattern_length:
            target[:span] = order[from_index:to_index]
            return span, False
        if blocks > 0:
            for index in range(length):
                if mesh_order_of(int(order[block_start + index])) != mesh_order_of(
                    int(order[from_index + index])
                ):
                    target[:span] = order[from_index:to_index]
                    return span, False
        blocks += 1
        block_start = position
    if blocks <= 1 or pattern_length == 0:
        target[:span] = order[from_index:to_index]
        return span, False
    written = 0
    for mesh_index in range(pattern_length):
        for block in range(blocks):
            target[written] = order[from_index + block * pattern_length + mesh_index]
            written += 1
    return written, True


__all__ = [
    "DrawGroup",
    "GroupOrderState",
    "PassSortMode",
    "build_groups",
    "create_group_order",
    "layer_of",
    "order_instances",
    "priority_of",
    "rebatch_by_mesh",
    "sort_key",
]
