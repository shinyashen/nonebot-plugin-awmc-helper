"""Stage node element 对象与 element factory。」

逐函数对应落雪 ``stage/elements.ts``。此处只保存求值和参数发布所需状态；
GL/文本发布由后续 render 层消费 ``words()``。
"""

from __future__ import annotations

import struct
from typing import Any, Protocol
from dataclasses import field, dataclass
from collections.abc import Callable

import numpy as np

from .stage_graph import StageElementRecord
from .stage_collision import (
    register_collision_shape,
    unregister_collision_shape,
)


class StageElement(Protocol):
    type: int
    record: StageElementRecord

    def words(self) -> list[tuple[int, int]]: ...

    def dispose(self) -> None: ...


class StageElementNode(Protocol):
    scene: Any
    elements: list[StageElement | None]
    record: Any


def _f32(value: float) -> float:
    return float(np.float32(value))


def _float_bits(value: float) -> int:
    return struct.unpack("<I", struct.pack("<f", _f32(value)))[0]


@dataclass(slots=True)
class MaterialElement:
    record: StageElementRecord
    node: StageElementNode
    type: int = 6003002
    values: np.ndarray = None  # type: ignore[assignment]
    data: int | None = None

    def __post_init__(self) -> None:
        self.values = np.zeros(6, dtype=np.float32)
        self.data = self.node.scene.graph.pointer(self.record.offset + 0x14)
        if self.data is not None:
            for index, word in enumerate((1, 2, 3, 4, 5, 7)):
                self.values[index] = self.node.scene.graph.f32(self.data + word * 4)

    def set_parameter(self, index: int, value: float) -> None:
        if (index & 0xFFFFFFFF) < len(self.values):
            self.values[index] = value

    def words(self) -> list[tuple[int, int]]:
        return []

    def dispose(self) -> None:
        return None


@dataclass(slots=True)
class ColorElement:
    record: StageElementRecord
    node: StageElementNode
    type: int = 101
    is_set: bool = False
    changed: bool = False
    color: int = 0xFFFFFFFF
    data: int | None = None

    def __post_init__(self) -> None:
        self.data = self.node.scene.graph.pointer(self.record.offset + 0x14)
        if self.data is not None:
            initial = self.node.scene.graph.u32(self.data)
            if initial != 0xFFFFFFFF:
                self.color = initial
                self.changed = True

    def words(self) -> list[tuple[int, int]]:
        return [
            (9, 1 if self.is_set else 0),
            (10, 1 if self.changed else 0),
            (11, self.color),
        ]

    def set_color(self, color: int) -> None:
        self.is_set = True
        color &= 0xFFFFFFFF
        if self.color != color:
            self.color = color
            self.changed = True

    def dispose(self) -> None:
        return None


@dataclass(slots=True)
class MatrixElement:
    record: StageElementRecord
    type: int = 100
    matrix: np.ndarray = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        self.matrix = np.eye(4, dtype=np.float32).reshape(-1)

    def words(self) -> list[tuple[int, int]]:
        return [
            (9 + index, int(word))
            for index, word in enumerate(self.matrix.view(np.uint32))
        ]

    def dispose(self) -> None:
        return None


@dataclass(slots=True)
class ModelElement:
    record: StageElementRecord
    node: StageElementNode
    type: int = 200
    ordinals: list[int] = None  # type: ignore[assignment]
    index: int = 0

    def __post_init__(self) -> None:
        graph = self.node.scene.graph
        self.ordinals = []
        count = graph.u32(self.record.offset + 12)
        pairs = graph.pointer(self.record.offset + 8) if count else None
        for index in range(count):
            if pairs is None:
                break
            self.ordinals.append(graph.u32(pairs + index * 8))

    @property
    def count(self) -> int:
        return len(self.ordinals)

    def select(self, index: int) -> None:
        if (index & 0xFFFFFFFF) < self.count:
            self.index = index

    def words(self) -> list[tuple[int, int]]:
        return [(6, self.index)]

    def dispose(self) -> None:
        return None


@dataclass(slots=True)
class TextureElement:
    record: StageElementRecord
    node: StageElementNode
    type: int = 300
    data: int | None = None
    textures: int = 0
    texture: int = 0
    rect: np.ndarray = None  # type: ignore[assignment]
    rect_changed: bool = False
    pattern: int = -1
    offset: np.ndarray = None  # type: ignore[assignment]
    offset_changed: bool = False
    slots: np.ndarray | None = None

    def __post_init__(self) -> None:
        graph = self.node.scene.graph
        self.data = graph.pointer(self.record.offset + 0x14)
        self.textures = graph.u32(self.record.offset + 12)
        self.rect = np.asarray((0.0, 0.0, 1.0, 1.0), dtype=np.float32)
        self.offset = np.zeros(2, dtype=np.float32)

    def words(self) -> list[tuple[int, int]]:
        result: list[tuple[int, int]] = [
            (1, 0x58455445),
            (2, 0xFFFF0002 if self.data is None else 0xFFFF0004),
            (6, self.texture),
            (15, 1 if self.rect_changed else 0),
            (16, self.pattern),
            (19, 1 if self.offset_changed else 0),
            (22, 0 if self.slots is None else self.slots.size // 2),
        ]
        result.extend(
            (11 + index, int(word))
            for index, word in enumerate(self.rect.view(np.uint32))
        )
        result.extend(
            (20 + index, int(word))
            for index, word in enumerate(self.offset.view(np.uint32))
        )
        if self.slots is None:
            result.append((23, 0))
        return result

    def selectable(self, node: StageElementNode) -> int:
        if self.data is None:
            raise ValueError("Stage texture: an element without parameters")
        return 1 if node.scene.graph.u32(self.data + 32) != 0 else self.textures

    def select_texture(self, index: int) -> None:
        if (index & 0xFFFFFFFF) < self.textures:
            self.texture = index

    def set_offset(self, u: float, v: float, slot: int) -> None:
        self._write_offset(u, v, slot, add=False)

    def add_offset(self, u: float, v: float, slot: int) -> None:
        self._write_offset(u, v, slot, add=True)

    def _write_offset(self, u: float, v: float, slot: int, *, add: bool) -> None:
        if self.slots is None:
            self.offset[0] = _f32(float(self.offset[0]) + u) if add else _f32(u)
            self.offset[1] = _f32(float(self.offset[1]) + v) if add else _f32(v)
            self.offset_changed = True
            return
        count = self.slots.size // 2
        if slot < -1 or slot >= count:
            raise ValueError(f"Stage texture: offset slot {slot}")
        start = 0 if slot == -1 else slot
        end = count if slot == -1 else slot + 1
        for index in range(start, end):
            self.slots[index * 2] = (
                _f32(float(self.slots[index * 2]) + u) if add else _f32(u)
            )
            self.slots[index * 2 + 1] = (
                _f32(float(self.slots[index * 2 + 1]) + v) if add else _f32(v)
            )
        self.offset_changed = True

    def dispose(self) -> None:
        return None


@dataclass(slots=True)
class CollisionElement:
    record: StageElementRecord
    node: StageElementNode
    type: int = 1001
    kind: int = 0
    group: int = 0
    registered: bool = False
    hit_mask: int = 0
    local: np.ndarray | None = None
    world: np.ndarray | None = None

    def __post_init__(self) -> None:
        graph = self.node.scene.graph
        data = graph.pointer(self.record.offset + 0x14)
        if data is None:
            return
        self.kind = graph.u32(data)
        self.group = graph.u32(data + 32)

        def value(offset: int) -> float:
            return graph.f32(data + offset)

        if self.kind == 3:
            self.local = np.asarray(
                (value(4), value(8), value(12), 0.0, value(16)),
                dtype=np.float32,
            )
        elif self.kind == 1:
            self.local = np.asarray(
                (
                    value(4),
                    value(8),
                    value(12),
                    0.0,
                    value(16),
                    value(20),
                    value(24),
                    0.0,
                ),
                dtype=np.float32,
            )
        else:
            raise ValueError(f"Stage collision element: shape kind {self.kind}")
        self.world = self.local.copy()
        self.registered = True
        register_collision_shape(self.node.scene, self)

    def dispose(self) -> None:
        unregister_collision_shape(self.node.scene, self)

    def words(self) -> list[tuple[int, int]]:
        return [(11, self.kind), (13, self.group)]


@dataclass(slots=True)
class RecordElement:
    type: int
    record: StageElementRecord

    def words(self) -> list[tuple[int, int]]:
        return []

    def dispose(self) -> None:
        return None


@dataclass(slots=True)
class AnimationElement:
    record: StageElementRecord
    node: StageElementNode
    type: int = 400
    ordinals: list[int] = field(default_factory=list)
    flags: int = 0
    index: int = 0
    previous: int = -1
    second: int = -1
    frame: float = 0.0
    blending: bool = False
    blend_weight: float = 1.0
    blend_source: float = -1.0

    def __post_init__(self) -> None:
        graph = self.node.scene.graph
        count = graph.u32(self.record.offset + 12)
        pairs = graph.pointer(self.record.offset + 8) if count else None
        for index in range(count):
            if pairs is None:
                break
            self.ordinals.append(graph.u32(pairs + index * 8))
        self.select(0, -1)

    @property
    def count(self) -> int:
        return len(self.ordinals)

    def select(self, index: int, second: int) -> None:
        if (index & 0xFFFFFFFF) < self.count:
            self.previous = self.index
            self.index = index
        self.second = second

    def words(self) -> list[tuple[int, int]]:
        return [
            (2, (0xFFFF0000 | self.flags) & 0xFFFFFFFF),
            (6, self.index),
            (9, _float_bits(self.frame)),
            (10, self.second & 0xFFFFFFFF),
            (11, self.previous & 0xFFFFFFFF),
            (12, 1 if self.blending else 0),
            (13, _float_bits(self.blend_source)),
            (14, _float_bits(self.blend_weight)),
        ]

    def set_frame(self, frame: float) -> None:
        self.frame = _f32(frame)

    def finish(self) -> None:
        self.flags |= 0x10

    def resume(self) -> None:
        self.flags &= ~0x20

    def pause(self) -> None:
        self.flags |= 0x20

    def dispose(self) -> None:
        return None


@dataclass(slots=True)
class CameraElement:
    record: StageElementRecord
    node: StageElementNode
    type: int = 600
    count: int = 0
    ordinals: list[int] = field(default_factory=list)
    index: int = 0
    frame: float = 0.0
    flags: int = 0

    def __post_init__(self) -> None:
        graph = self.node.scene.graph
        self.count = graph.u32(self.record.offset + 12)
        pairs = graph.pointer(self.record.offset + 8) if self.count else None
        for position in range(self.count):
            if pairs is None:
                break
            self.ordinals.append(graph.u32(pairs + position * 8))

    def animation(self) -> Any | None:
        if not self.count:
            return None
        ordinal = self.ordinals[self.index]
        resolver = getattr(self.node.scene.options, "animation", None)
        data = resolver(ordinal) if resolver is not None else None
        if not data:
            raise ValueError(f"Stage camera: missing animation resource {ordinal}")
        from .stage_model import stage_camera_animation

        return stage_camera_animation(data)

    def select(self, index: int) -> None:
        if (index & 0xFFFFFFFF) < self.count:
            self.index = index

    def set_frame(self, frame: float) -> None:
        self.frame = _f32(frame)

    def finish(self) -> None:
        self.flags |= 0x10

    def words(self) -> list[tuple[int, int]]:
        return [
            (1, 0x4D414345),
            (2, (0xFFFF0000 | self.flags) & 0xFFFFFFFF),
            (6, self.index),
            (9, 0),
            (10, _float_bits(self.frame)),
            (11, 0),
        ]

    def dispose(self) -> None:
        return None


ElementFactory = Callable[[StageElementRecord, StageElementNode], StageElement]

_FACTORIES: dict[int, ElementFactory] = {
    100: lambda record, _node: MatrixElement(record),
    101: lambda record, node: ColorElement(record, node),
    200: lambda record, node: ModelElement(record, node),
    300: lambda record, node: TextureElement(record, node),
    400: lambda record, node: AnimationElement(record, node, 400),
    402: lambda record, node: AnimationElement(record, node, 402),
    600: lambda record, node: CameraElement(record, node),
    1001: lambda record, node: CollisionElement(record, node),
    6003002: lambda record, node: MaterialElement(record, node),
}


def register_element(element_type: int, factory: ElementFactory) -> None:
    _FACTORIES[element_type] = factory


def create_elements(node: StageElementNode) -> list[StageElement]:
    if node.record is None:
        return []
    result: list[StageElement] = []
    for record in node.record.elements:
        factory = _FACTORIES.get(record.type)
        result.append(
            factory(record, node)
            if factory is not None
            else RecordElement(record.type, record)
        )
    return result


def motion_element(
    node: StageElementNode,
    motion: Any,
    element_type: int,
) -> StageElement | None:
    ordinal = motion.ordinal
    if 0 <= ordinal < len(node.elements):
        element = node.elements[ordinal]
        if element is not None and element.type == element_type:
            return element
    return next(
        (
            element
            for element in node.elements
            if element is not None and element.type == element_type
        ),
        None,
    )


def nth_element(
    node: StageElementNode,
    element_type: int,
    index: int,
) -> StageElement | None:
    seen = 0
    for element in node.elements:
        if element is not None and element.type == element_type:
            if seen == index:
                return element
            seen += 1
    return None


__all__ = [
    "AnimationElement",
    "CameraElement",
    "CollisionElement",
    "ColorElement",
    "ElementFactory",
    "MaterialElement",
    "MatrixElement",
    "ModelElement",
    "RecordElement",
    "StageElement",
    "TextureElement",
    "create_elements",
    "motion_element",
    "nth_element",
    "register_element",
]
