"""Stage motion 命令记录的校验与执行。"""

from __future__ import annotations

import struct
from typing import Any, NoReturn

COMMAND_BYTES = 28


def _fail(message: str) -> NoReturn:
    from .stage_runtime import StageRuntimeRangeError

    raise StageRuntimeRangeError(f"Stage command: {message}")


def check_command(graph: Any, at: int) -> None:
    operation = graph.u32(at)
    target = graph.u32(at + 4)
    if operation == 1 and target in {0, 3}:
        return
    if operation == 2 and target in {0, 2, 3, 4, 5}:
        return
    _fail(f"operation {operation} on target {target}")


def stop_schedule(node: Any, identifier: int) -> None:
    controller = node.controller
    if controller is None:
        return
    for entry in controller.schedule:
        if identifier == -1 or entry.child.id == identifier:
            entry.flags |= 4


def _kill_children(node: Any, identifier: int, match: int, stop: bool) -> None:
    if node.controller is None:
        return
    if stop:
        stop_schedule(node, identifier)
    for child in node.children:
        named = child.record.id == identifier or identifier == -1
        if named if child.id == -1 else named and child.id == match:
            from .stage_runtime import NODE_KILLED

            child.flags |= NODE_KILLED


def _kill_tree(node: Any, identifier: int, match: int, stop: bool) -> None:
    _kill_children(node, identifier, match, stop)
    for child in node.children:
        _kill_tree(child, identifier, match, stop)


def _top_of(node: Any) -> Any:
    top = node
    while top.parent is not None:
        top = top.parent
    return top


def _int32(value: int) -> int:
    return struct.unpack("<i", struct.pack("<I", value & 0xFFFFFFFF))[0]


def run_command(node: Any, at: int, match: int) -> None:
    from .stage_runtime import (
        NODE_KILLED,
        request_state,
        request_tree_state,
        request_subtree_state,
    )

    graph = node.scene.graph
    check_command(graph, at)
    operation = graph.u32(at)
    target = graph.u32(at + 4)
    identifier = graph.i32(at + 12)
    if operation == 1:
        stop = graph.u32(at + 20) != 0
        if target == 0:
            _kill_tree(node, identifier, match, stop)
        else:
            if stop:
                stop_schedule(node, identifier)
            node.flags |= NODE_KILLED
        return
    low = graph.i32(at + 20)
    state = graph.i32(at + 16)
    if low >= 0:
        state = _int32(node.scene.random.int_range(low, state))
    if target == 0:
        first = node.children[0] if node.children else None
        if first is not None:
            request_tree_state(first, first, identifier, state, -1)
        return
    if target == 2:
        top = _top_of(node)
        request_tree_state(top, top, identifier, state, -1)
        return
    if target == 3:
        request_state(node, state)
        return
    if target == 4:
        if node.parent is not None:
            request_state(node.parent, state)
        return
    request_subtree_state(node, node, identifier, state, -1)


__all__ = [
    "COMMAND_BYTES",
    "check_command",
    "run_command",
    "stop_schedule",
]
