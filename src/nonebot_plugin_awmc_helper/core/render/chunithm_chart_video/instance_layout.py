"""落雪 ``notes/render/instanceLayout.ts`` 的实例属性布局。"""

from __future__ import annotations

from typing import Protocol
from dataclasses import dataclass
from collections.abc import Sequence

from .note_programs import INSTANCED_FLOATS, INSTANCED_ATTRIBUTES
from .render_buffers import INSTANCE_FLOATS

ATTRIBUTE_COMPONENTS = 4
_COMPONENT_BYTES = 4


@dataclass(frozen=True, slots=True)
class AttributeLayout:
    name: str
    size: int
    offset: int


class LayoutTarget(Protocol):
    def vertex_attrib_pointer(
        self,
        index: int,
        size: int,
        type: int,
        normalized: bool,
        stride: int,
        offset: int,
    ) -> None: ...

    def enable_vertex_attrib_array(self, index: int) -> None: ...

    def vertex_attrib_divisor(self, index: int, divisor: int) -> None: ...


def instance_attribute_layout() -> tuple[AttributeLayout, ...]:
    sizes = tuple(
        3 if name.startswith("aInstanceWorld") else ATTRIBUTE_COMPONENTS
        for name in INSTANCED_ATTRIBUTES
    )
    total = sum(sizes)
    if INSTANCED_FLOATS != total:
        raise ValueError(
            f"Instance stride {INSTANCED_FLOATS} does not match {total} "
            f"components across {len(INSTANCED_ATTRIBUTES)} attributes"
        )
    offset = 0
    output: list[AttributeLayout] = []
    for name, size in zip(INSTANCED_ATTRIBUTES, sizes, strict=True):
        output.append(AttributeLayout(name, size, offset))
        offset += size * _COMPONENT_BYTES
    return tuple(output)


def instance_stride_bytes() -> int:
    return INSTANCED_FLOATS * _COMPONENT_BYTES


def apply_instance_layout(
    gl: LayoutTarget,
    locations: Sequence[int],
    float_type: int,
) -> None:
    layout = instance_attribute_layout()
    if len(locations) != len(layout):
        raise ValueError(
            f"Instance layout has {len(layout)} attributes but "
            f"{len(locations)} locations were given"
        )
    stride = instance_stride_bytes()
    for attribute, location in zip(layout, locations, strict=True):
        if type(location) is not int or location < 0:
            raise ValueError(f"Attribute {attribute.name} is not active in the program")
        gl.vertex_attrib_pointer(
            location,
            attribute.size,
            float_type,
            False,
            stride,
            attribute.offset,
        )
        gl.enable_vertex_attrib_array(location)
        gl.vertex_attrib_divisor(location, 1)


__all__ = [
    "ATTRIBUTE_COMPONENTS",
    "INSTANCE_FLOATS",
    "AttributeLayout",
    "LayoutTarget",
    "apply_instance_layout",
    "instance_attribute_layout",
    "instance_stride_bytes",
]
