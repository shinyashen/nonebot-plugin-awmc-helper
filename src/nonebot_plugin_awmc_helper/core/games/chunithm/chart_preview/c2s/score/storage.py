"""与上游 ``c2s/score/storage.ts`` 相同的紧凑记录容器。"""

from __future__ import annotations

import struct
from typing import Any, Generic, TypeVar
from dataclasses import field, dataclass
from collections.abc import Callable, Sequence

from .tables import LAYOUT, STORES

T = TypeVar("T")


@dataclass(slots=True)
class Vec(Generic[T]):
    """保持元素序列和逻辑容量；容量参与 canonical 输出。"""

    items: list[T] = field(default_factory=list)
    cap: int = 0


@dataclass(slots=True)
class NoteRecord:
    """一条原始 note 内存及其 joint/sample/tick 向量。"""

    view: bytearray
    vectors: dict[int, Vec[bytearray]]


def blob(size: int) -> bytearray:
    """分配一块和 JS ``ArrayBuffer`` 一样以零填充的原始记录。"""
    return bytearray(size)


def clone_view(view: bytearray) -> bytearray:
    """复制原始记录。"""
    return bytearray(view)


def subview(view: bytearray, offset: int, size: int) -> bytearray:
    """复制记录中的一段；调用方需要修改时再写回原记录。"""
    return bytearray(view[offset : offset + size])


def growth(cap: int, need: int, maximum: int) -> int:
    """复刻上游 3/2 扩容序列。"""
    if cap > maximum - (cap >> 1):
        return need
    geometric = cap + (cap >> 1)
    return need if geometric < need else geometric


def push(
    vec: Vec[T],
    item: T,
    maximum: int,
    on_reallocate: Callable[[Vec[T]], None] | None = None,
) -> None:
    """追加一个元素，并在首次达到旧容量时运行扩容回调。"""
    if len(vec.items) == vec.cap:
        vec.cap = growth(vec.cap, len(vec.items) + 1, maximum)
        if on_reallocate is not None:
            on_reallocate(vec)
    vec.items.append(item)


def apply_stores(
    view: bytearray,
    stores: Sequence[dict[str, Any]],
    extra: dict[str, int] | None = None,
) -> None:
    """按表执行构造期字段写入；后写入值覆盖先写入值。"""
    extra = extra or {}
    for store in stores:
        if "from" in store:
            name = store["from"]
            if name not in extra:
                raise ValueError(f"构造参数 {name} 缺失")
            value = extra[name]
        else:
            value = store["value"]
        offset = int(store["offset"])
        size = int(store["size"])
        value = int(value) & 0xFFFFFFFF
        if size == 1:
            view[offset] = value & 0xFF
        elif size == 4:
            view[offset : offset + 4] = struct.pack("<I", value)
        else:
            raise ValueError("不支持的字段宽度")


def new_note() -> NoteRecord:
    """构造一条带默认值的 note 记录及空向量。"""
    view = blob(int(LAYOUT["note"]["size"]))
    apply_stores(view, STORES["noteConstructor"])
    vectors = {int(offset): Vec() for offset in LAYOUT["note"]["vectors"]}
    return NoteRecord(view=view, vectors=vectors)


def copy_note(note: NoteRecord) -> NoteRecord:
    """深拷贝 note；向量容量重置为当前元素数，和上游一致。"""
    vectors = {
        offset: Vec(
            items=[clone_view(item) for item in vector.items],
            cap=len(vector.items),
        )
        for offset, vector in note.vectors.items()
    }
    return NoteRecord(view=clone_view(note.view), vectors=vectors)


__all__ = [
    "NoteRecord",
    "Vec",
    "apply_stores",
    "blob",
    "clone_view",
    "copy_note",
    "growth",
    "new_note",
    "push",
    "subview",
]
