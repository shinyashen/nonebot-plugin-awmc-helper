"""Stage 场景文件的节点图容器解析。

逐函数对应落雪 ``stage/graph.ts``。图容器保留原场景文件的虚拟偏移，并通过
span/重定位表读取字段，避免把整个节点树改造成另一套布局。
"""

from __future__ import annotations

import struct
from typing import NoReturn
from dataclasses import field, dataclass

GRAPH_MAGIC = b"CHSTGR01"
AFNC_SIGNATURE = 0x77ED9BB9
STATE_BYTES = 0x20


class StageGraphError(ValueError):
    """Stage 节点图格式或偏移不合法。"""


@dataclass(frozen=True, slots=True)
class StageMotionRecord:
    offset: int
    type: int
    start: float
    start_range: float
    length: float
    length_range: float
    ordinal: int
    data: int | None


@dataclass(frozen=True, slots=True)
class StageStateRecord:
    offset: int
    index: int
    id: int
    flags: int
    carry: int
    from_id: int
    next_id: int
    motions: tuple[StageMotionRecord, ...]


@dataclass(frozen=True, slots=True)
class StageElementRecord:
    offset: int
    type: int


@dataclass(frozen=True, slots=True)
class StageControllerRecord:
    offset: int
    type: int
    parameters: int


@dataclass(slots=True)
class StageNodeRecord:
    offset: int
    index: int
    parent: StageNodeRecord | None
    children: list[StageNodeRecord] = field(default_factory=list)
    type: int = 0
    id: int = 0
    flags: int = 0
    coordinate_mode: int = 0
    translation_only: int = 0
    joint_index: int = 0
    joint_name: int = 0
    layer: int = 0
    priority: int = 0
    draw_coordinate_mode: int = 0
    default_state: int = 0
    controller: StageControllerRecord | None = None
    elements: tuple[StageElementRecord, ...] = ()
    states: tuple[StageStateRecord, ...] = ()
    before: tuple[StageMotionRecord, ...] | None = None
    after: tuple[StageMotionRecord, ...] | None = None
    settings: int | None = None


def _fail(message: str) -> NoReturn:
    raise StageGraphError(f"Stage graph: {message}")


@dataclass(frozen=True, slots=True)
class StageGraph:
    """一个场景文件的节点图，所有查询仍使用原文件虚拟偏移。"""

    source: bytes
    size: int
    nodes: tuple[StageNodeRecord, ...]
    root: StageNodeRecord
    by_offset: dict[int, StageNodeRecord]
    spans: tuple[tuple[int, int, int], ...]
    pointers: dict[int, int]

    def _locate(self, offset: int, count: int) -> int:
        low = 0
        high = len(self.spans) - 1
        while low <= high:
            middle = (low + high) // 2
            start, length, physical = self.spans[middle]
            if offset < start:
                high = middle - 1
            elif offset >= start + length:
                low = middle + 1
            else:
                if offset + count > start + length:
                    break
                return physical + offset - start
        _fail(f"offset {offset} is not retained")
        raise AssertionError("unreachable")

    def u32(self, offset: int) -> int:
        return struct.unpack_from("<I", self.source, self._locate(offset, 4))[0]

    def i32(self, offset: int) -> int:
        return struct.unpack_from("<i", self.source, self._locate(offset, 4))[0]

    def f32(self, offset: int) -> float:
        return struct.unpack_from("<f", self.source, self._locate(offset, 4))[0]

    def pointer(self, offset: int) -> int | None:
        target = self.pointers.get(offset)
        if target is not None:
            return target
        if self.u32(offset) != 0:
            _fail(f"unrelocated pointer at {offset}")
        return None

    def target(self, offset: int) -> int:
        target = self.pointer(offset)
        if target is None:
            _fail(f"empty pointer at {offset}")
        return target

    def node(self, offset: int) -> StageNodeRecord:
        try:
            return self.by_offset[offset]
        except KeyError:
            _fail(f"no node at {offset}")
            raise AssertionError("unreachable")

    def text(self, offset: int) -> str:
        codes = bytearray()
        position = offset
        while True:
            code = self.source[self._locate(position, 1)]
            if code == 0:
                break
            codes.append(code)
            position += 1
        return codes.decode("latin1")


def read_stage_graph(container: bytes) -> StageGraph:
    """读取保留 span 与重定位表的节点图容器。"""
    if len(container) < 24 or container[:8] != GRAPH_MAGIC:
        _fail("not a graph container")
    size, span_count, pointer_count = struct.unpack_from("<III", container, 8)
    spans: list[tuple[int, int, int]] = []
    at = 24
    payload = 24 + span_count * 8 + pointer_count * 8
    for _ in range(span_count):
        start, length = struct.unpack_from("<II", container, at)
        at += 8
        spans.append((start, length, payload))
        payload += length
    if payload != len(container):
        _fail("payload length")
    pointers: dict[int, int] = {}
    for _ in range(pointer_count):
        site, target = struct.unpack_from("<II", container, at)
        at += 8
        pointers[site] = target

    graph = StageGraph(
        source=container,
        size=size,
        nodes=(),
        root=None,  # type: ignore[arg-type]
        by_offset={},
        spans=tuple(spans),
        pointers=pointers,
    )

    def motion(offset: int) -> StageMotionRecord:
        return StageMotionRecord(
            offset=offset,
            type=graph.u32(offset),
            start=graph.f32(offset + 8),
            start_range=graph.f32(offset + 12),
            length=graph.f32(offset + 16),
            length_range=graph.f32(offset + 20),
            ordinal=graph.i32(offset + 0x1C),
            data=graph.pointer(offset + 0x24),
        )

    def chain(head: int | None, count: int) -> tuple[StageMotionRecord, ...]:
        result: list[StageMotionRecord] = []
        at = head
        while len(result) < count:
            if at is None:
                _fail("motion list shorter than its count")
            result.append(motion(at))
            at = graph.pointer(at + 0x20)
        return tuple(result)

    def motion_list(site: int) -> tuple[StageMotionRecord, ...] | None:
        header = graph.pointer(site)
        if header is None:
            return None
        return chain(graph.pointer(header), graph.u32(header + 4))

    afnc_payload: int | None = None
    offset = 0
    while offset + 12 <= size:
        physical = graph._locate(offset, 4)
        tag = container[physical : physical + 4]
        header = graph.u32(offset + 8)
        if tag == b"AFNC":
            afnc_payload = offset + header
            break
        if tag in {b"FILS", b"FILE"}:
            offset += header
        else:
            offset += header + graph.u32(offset + 4)
    if afnc_payload is None:
        _fail("no node chunk")
    if graph.u32(afnc_payload) != AFNC_SIGNATURE:
        _fail("node chunk signature")
    if graph.u32(afnc_payload + 0xC) != 1:
        _fail("expected one root node")

    nodes: list[StageNodeRecord] = []
    by_offset: dict[int, StageNodeRecord] = {}

    def build(offset: int, parent: StageNodeRecord | None) -> StageNodeRecord:
        if offset in by_offset:
            _fail("node alias")
        state_count = graph.u32(offset + 0x44)
        state_table = graph.pointer(offset + 0x40)
        states: list[StageStateRecord] = []
        for index in range(state_count):
            if state_table is None:
                _fail("state table is empty")
            at = state_table + index * STATE_BYTES
            states.append(
                StageStateRecord(
                    offset=at,
                    index=index,
                    id=graph.i32(at),
                    flags=graph.u32(at + 4),
                    carry=graph.u32(at + 8),
                    from_id=graph.i32(at + 0xC),
                    next_id=graph.i32(at + 0x10),
                    motions=chain(
                        graph.pointer(at + 0x14),
                        graph.u32(at + 0x18),
                    ),
                )
            )
        elements: list[StageElementRecord] = []
        at = graph.pointer(offset + 0x3C)
        while at is not None:
            elements.append(StageElementRecord(at, graph.u32(at)))
            at = graph.pointer(at + 0x10)
        controller_offset = graph.target(offset + 0x38)
        controller = StageControllerRecord(
            offset=controller_offset,
            type=graph.u32(controller_offset),
            parameters=graph.target(controller_offset + 4),
        )
        record = StageNodeRecord(
            offset=offset,
            index=len(nodes),
            parent=parent,
            type=graph.u32(offset),
            id=graph.i32(offset + 4),
            flags=graph.u32(offset + 8),
            coordinate_mode=graph.i32(offset + 0x14),
            translation_only=graph.i32(offset + 0x18),
            joint_index=graph.i32(offset + 0x1C),
            joint_name=graph.i32(offset + 0x20),
            layer=graph.i32(offset + 0x28),
            priority=graph.i32(offset + 0x2C),
            draw_coordinate_mode=graph.i32(offset + 0x30),
            default_state=graph.i32(offset + 0x34),
            controller=controller,
            elements=tuple(elements),
            states=tuple(states),
            before=motion_list(offset + 0x48),
            after=motion_list(offset + 0x4C),
            settings=graph.pointer(offset + 0x5C),
        )
        nodes.append(record)
        by_offset[offset] = record
        child = graph.pointer(offset + 0x50)
        while child is not None:
            record.children.append(build(child, record))
            child = graph.pointer(child + 0x54)
        return record

    root = build(graph.target(afnc_payload + 4), None)
    return StageGraph(
        source=container,
        size=size,
        nodes=tuple(nodes),
        root=root,
        by_offset=by_offset,
        spans=tuple(spans),
        pointers=pointers,
    )


__all__ = [
    "AFNC_SIGNATURE",
    "GRAPH_MAGIC",
    "STATE_BYTES",
    "StageControllerRecord",
    "StageElementRecord",
    "StageGraph",
    "StageGraphError",
    "StageMotionRecord",
    "StageNodeRecord",
    "StageStateRecord",
    "read_stage_graph",
]
