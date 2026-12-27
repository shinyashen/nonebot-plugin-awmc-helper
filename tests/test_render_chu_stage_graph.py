# ruff: noqa: E501
"""Stage 节点图容器解析测试。"""

from __future__ import annotations

import struct

import pytest


def _container() -> bytes:
    virtual_size = 0x800
    virtual = bytearray(virtual_size)

    def u32(offset: int, value: int) -> None:
        struct.pack_into("<I", virtual, offset, value & 0xFFFFFFFF)

    def i32(offset: int, value: int) -> None:
        struct.pack_into("<i", virtual, offset, value)

    def f32(offset: int, value: float) -> None:
        struct.pack_into("<f", virtual, offset, value)

    pointers = {
        0x24: 0x100,  # AFNC root
        0x138: 0x2E0,
        0x2E4: 0x310,
        0x13C: 0x400,
        0x140: 0x280,
        0x410: 0x420,
        0x148: 0x440,
        0x440: 0x450,
        0x474: 0x4A0,
        0x150: 0x180,
        0x1B8: 0x2F0,
        0x2F4: 0x330,
        0x1C0: 0x2A0,
        0x238: 0x300,
        0x304: 0x350,
        0x240: 0x2C0,
        0x294: 0x450,
    }

    virtual[0:4] = b"AFNC"
    u32(4, 0)
    u32(8, 0x20)
    payload = 0x20
    u32(payload, 0x77ED9BB9)
    u32(payload + 0xC, 1)

    # Root node.
    data_view = memoryview(virtual)

    def view_u32(offset: int, value: int) -> None:
        struct.pack_into("<I", data_view, offset, value & 0xFFFFFFFF)

    def view_i32(offset: int, value: int) -> None:
        struct.pack_into("<i", data_view, offset, value)

    root = 0x100
    view_u32(root, 3)
    view_i32(root + 4, 7)
    view_u32(root + 8, 8)
    view_i32(root + 0x14, 1)
    view_i32(root + 0x18, 1)
    view_i32(root + 0x1C, 4)
    view_i32(root + 0x20, 9)
    view_i32(root + 0x28, -1)
    view_i32(root + 0x2C, 6)
    view_i32(root + 0x30, 2)
    view_i32(root + 0x34, 11)
    view_u32(root + 0x44, 1)
    # Pointer-backed fields are relocated below outside the virtual byte array.
    view_u32(root + 0x38, 1)
    view_u32(root + 0x3C, 1)
    view_u32(root + 0x40, 1)
    view_u32(root + 0x48, 1)
    view_u32(root + 0x50, 1)
    view_u32(payload + 4, 1)

    # Two children in their linked child records.
    first = 0x180
    view_u32(first, 6001008)
    view_i32(first + 4, 21)
    view_u32(first + 0x44, 1)
    view_u32(first + 0x50, 0)
    view_u32(first + 0x54, 1)  # second child's record
    second = 0x200
    view_u32(second, 6001009)
    view_i32(second + 4, 22)
    view_u32(second + 0x44, 1)
    # Map the second child's +0x54 relocation through the relocated pointer table.
    pointers[first + 0x54] = second

    # State tables and motion chains.
    state_root = 0x280
    view_i32(state_root, 11)
    view_u32(state_root + 4, 1)
    view_u32(state_root + 8, 2)
    view_i32(state_root + 0xC, -1)
    view_i32(state_root + 0x10, -1)
    view_u32(state_root + 0x14, 1)
    view_u32(state_root + 0x18, 1)
    for table, identifier in ((0x2A0, 21), (0x2C0, 22)):
        view_i32(table, identifier)
        view_i32(table + 0xC, -1)
        view_i32(table + 0x10, -1)

    # Controllers and parameter targets.
    for at, parameter in ((0x2E0, 0x310), (0x2F0, 0x330), (0x300, 0x350)):
        view_u32(at, 4)
        view_u32(at + 4, 1)
        view_u32(parameter, 123)

    # Root element chain.
    for at, kind in ((0x400, 101), (0x420, 300)):
        view_u32(at, kind)
    view_u32(0x420 + 0x10, 0)

    # Root before-list header and motion record.
    view_u32(0x440, 1)
    view_u32(0x444, 1)
    motion = 0x450
    view_u32(motion, 100)
    f32(motion + 8, 1.5)
    f32(motion + 12, 2.5)
    f32(motion + 16, 3.5)
    f32(motion + 20, 4.5)
    view_i32(motion + 0x1C, -1)
    view_u32(motion + 0x20, 0)
    view_u32(motion + 0x24, 1)
    view_u32(0x4A0, 0xDEADBEEF)
    virtual[0x500:0x506] = b"stage\0"

    span_count = 1
    pointer_items = sorted(pointers.items())
    payload_offset = 24 + span_count * 8 + len(pointer_items) * 8
    total = payload_offset + len(virtual)
    output = bytearray(total)
    output[:8] = b"CHSTGR01"
    struct.pack_into("<III", output, 8, virtual_size, span_count, len(pointer_items))
    struct.pack_into("<II", output, 24, 0, virtual_size)
    at = 24 + span_count * 8
    for site, target in pointer_items:
        struct.pack_into("<II", output, at, site, target)
        at += 8
    output[payload_offset:] = virtual
    return bytes(output)


def test_read_stage_graph_retains_spans_relocations_and_node_tree():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_graph import (
        read_stage_graph,
    )

    graph = read_stage_graph(_container())
    assert graph.size == 0x800
    assert graph.text(0x500) == "stage"
    assert graph.u32(0x4A0) == 0xDEADBEEF
    assert graph.i32(graph.root.offset + 0x20) == 9
    assert graph.root.type == 3
    assert graph.root.id == 7
    assert graph.root.parent is None
    assert graph.root.default_state == 11
    assert graph.root.priority == 6
    assert graph.root.controller is not None
    assert graph.root.controller.type == 4
    assert graph.u32(graph.root.controller.parameters) == 123
    assert [element.type for element in graph.root.elements] == [101, 300]
    assert len(graph.root.states) == 1
    state = graph.root.states[0]
    assert state.id == 11
    assert state.flags == 1
    assert state.carry == 2
    assert state.from_id == -1
    assert state.next_id == -1
    assert len(state.motions) == 1
    motion = state.motions[0]
    assert motion.type == 100
    assert motion.start == 1.5
    assert motion.start_range == 2.5
    assert motion.length == 3.5
    assert motion.length_range == 4.5
    assert motion.ordinal == -1
    assert graph.u32(motion.data or 0) == 0xDEADBEEF
    assert graph.root.before == state.motions
    assert [node.type for node in graph.root.children] == [6001008, 6001009]
    assert all(child.parent is graph.root for child in graph.root.children)


def test_read_stage_graph_rejects_invalid_container():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_graph import (
        StageGraphError,
        read_stage_graph,
    )

    with pytest.raises(StageGraphError, match="not a graph container"):
        read_stage_graph(b"bad")
    invalid = bytearray(_container())
    invalid[0:8] = b"BADMAGIC"
    with pytest.raises(StageGraphError):
        read_stage_graph(bytes(invalid))
