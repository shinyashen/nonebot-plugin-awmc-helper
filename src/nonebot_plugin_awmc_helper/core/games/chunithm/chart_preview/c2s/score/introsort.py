"""上游自定义 introsort 的逐步骤移植。"""

from __future__ import annotations

import math
import struct
from typing import Any

from .common import fround
from ..tables import load_table

_SORT: dict[str, Any] = load_table("sort")
P: dict[str, Any] = _SORT["parameters"]
C: dict[str, Any] = _SORT["constants"]
L: dict[str, Any] = _SORT["fields"]
BPM_SORT_STRIDE = int(P["stride"])

_POSITION_MULTIPLIER = float(C["positionMultiplier"])
_TOLERANCE = float(C["comparisonTolerance"])


def _f32(buffer: bytes | bytearray, offset: int) -> float:
    return struct.unpack_from("<f", buffer, offset)[0]


def position_less(
    left: bytearray,
    left_offset: int,
    right: bytearray,
    right_offset: int,
) -> bool:
    a = fround(
        fround(_f32(left, left_offset + int(L["position0"])) * _POSITION_MULTIPLIER)
        + _f32(left, left_offset + int(L["position4"]))
    )
    b = fround(
        fround(_f32(right, right_offset + int(L["position0"])) * _POSITION_MULTIPLIER)
        + _f32(right, right_offset + int(L["position4"]))
    )
    return b > fround(a + _TOLERANCE)


def sort_position_records(
    records: bytearray,
    stride: int,
    *,
    first: int | None = None,
    last: int | None = None,
    ideal: int | None = None,
) -> None:
    """原地排序 ``records``；整数溢出和比较行为均与上游一致。"""
    size = stride
    if len(records) % size or len(records) > 0x7FFFFFFF:
        raise TypeError("排序记录跨度必须是步长的倍数且不超过有符号 32 位")
    count = len(records) // size
    first_value = 0 if first is None else first
    last_value = count if last is None else last
    ideal_value = last_value - first_value if ideal is None else ideal
    if (
        type(first_value) is not int
        or type(last_value) is not int
        or first_value < 0
        or last_value < first_value
        or last_value > count
    ):
        raise ValueError("排序区间非法")
    if (
        type(ideal_value) is not int
        or ideal_value < -0x80000000
        or ideal_value > 0x7FFFFFFF
    ):
        raise ValueError("排序深度必须是有符号 32 位整数")
    for index in range(first_value, last_value):
        if not math.isfinite(_f32(records, index * size)) or not math.isfinite(
            _f32(records, index * size + 4)
        ):
            raise ValueError("排序键包含非有限值")

    def field(index: int) -> bytearray:
        return records[index * size : (index + 1) * size]

    def snapshot(index: int) -> bytearray:
        return bytearray(records[index * size : (index + 1) * size])

    def put(index: int, value: bytearray) -> None:
        start = index * size
        records[start : start + size] = value

    def copy(to: int, source: int) -> None:
        to_start = to * size
        source_start = source * size
        value = bytearray(records[source_start : source_start + size])
        records[to_start : to_start + size] = value

    def swap(a: int, b: int) -> None:
        value = snapshot(a)
        copy(a, b)
        put(b, value)

    def cmp(a: int | bytearray, b: int | bytearray) -> bool:
        left = field(a) if isinstance(a, int) else a
        right = field(b) if isinstance(b, int) else b
        return position_less(left, 0, right, 0)

    def median3(a: int, b: int, c: int) -> None:
        if cmp(b, a):
            swap(b, a)
        if cmp(c, b):
            swap(c, b)
            if cmp(b, a):
                swap(b, a)

    def pivot(lo: int, mid: int, hi: int) -> None:
        if hi - lo > P["pivotLastIndexLimit"]:
            step = (hi - lo + 1) >> P["pivotStepShift"]
            median3(lo, lo + step, lo + step * 2)
            median3(mid - step, mid, mid + step)
            median3(hi - step * 2, hi - step, hi)
            median3(lo + step, mid, hi - step)
        else:
            median3(lo, mid, hi)

    def partition(lo: int, hi: int) -> tuple[int, int]:
        mid = lo + ((hi - lo) >> P["depthHalfShift"])
        pivot(lo, mid, hi - 1)
        pfirst = mid
        plast = mid + 1
        while (
            lo < pfirst and not cmp(pfirst - 1, pfirst) and not cmp(pfirst, pfirst - 1)
        ):
            pfirst -= 1
        while plast < hi and not cmp(plast, pfirst) and not cmp(pfirst, plast):
            plast += 1
        gfirst = plast
        glast = pfirst
        while True:
            while gfirst < hi:
                if cmp(pfirst, gfirst):
                    gfirst += 1
                    continue
                if cmp(gfirst, pfirst):
                    break
                if plast != gfirst:
                    swap(plast, gfirst)
                plast += 1
                gfirst += 1
            while lo < glast:
                if cmp(glast - 1, pfirst):
                    glast -= 1
                    continue
                if cmp(pfirst, glast - 1):
                    break
                pfirst -= 1
                if pfirst != glast - 1:
                    swap(pfirst, glast - 1)
                glast -= 1
            if glast == lo and gfirst == hi:
                return pfirst, plast
            if glast == lo:
                if plast != gfirst:
                    swap(pfirst, plast)
                plast += 1
                swap(pfirst, gfirst)
                pfirst += 1
                gfirst += 1
            elif gfirst == hi:
                glast -= 1
                pfirst -= 1
                if glast != pfirst:
                    swap(glast, pfirst)
                plast -= 1
                swap(pfirst, plast)
            else:
                gfirst += 1
                glast -= 1
                swap(gfirst - 1, glast)

    def move_backward(lo: int, hi: int, end: int) -> None:
        while lo != hi:
            end -= 1
            hi -= 1
            copy(end, hi)

    def insertion(lo: int, hi: int) -> None:
        for at in range(lo + 1, hi):
            value = snapshot(at)
            if cmp(value, lo):
                move_backward(lo, at, at + 1)
                put(lo, value)
            else:
                hole = at
                previous = at - 1
                while cmp(value, previous):
                    copy(hole, previous)
                    hole = previous
                    previous -= 1
                put(hole, value)

    def push_heap(lo: int, hole: int, top: int, value: bytearray) -> None:
        parent = int((hole - 1) / (1 << P["heapParentShift"]))
        while top < hole and cmp(lo + parent, value):
            copy(lo + hole, lo + parent)
            hole = parent
            parent = int((hole - 1) / (1 << P["heapParentShift"]))
        put(lo + hole, value)

    def descend(lo: int, hole: int, heap_size: int, value: bytearray) -> None:
        top = hole
        last_parent = int((heap_size - 1) / (1 << P["heapParentShift"]))
        while hole < last_parent:
            child = hole * 2 + 2
            if cmp(lo + child, lo + child - 1):
                child -= 1
            copy(lo + hole, lo + child)
            hole = child
        if hole == last_parent and (heap_size & P["heapParityMask"]) == 0:
            copy(lo + hole, lo + heap_size - 1)
            hole = heap_size - 1
        push_heap(lo, hole, top, value)

    def make_heap(lo: int, hi: int) -> None:
        heap_size = hi - lo
        if heap_size < P["minimumSortCount"]:
            return
        at = heap_size >> P["heapParentShift"]
        while at > 0:
            at -= 1
            descend(lo, at, heap_size, snapshot(lo + at))

    def sort_heap(lo: int, hi: int) -> None:
        while hi - lo >= P["minimumSortCount"]:
            hi -= 1
            value = snapshot(hi)
            copy(hi, lo)
            descend(lo, 0, hi - lo, value)

    def sort_range(lo: int, hi: int, depth: int) -> None:
        while hi - lo > P["insertionLimit"]:
            if depth <= 0:
                make_heap(lo, hi)
                sort_heap(lo, hi)
                return
            a, b = partition(lo, hi)
            half = depth >> P["depthHalfShift"]
            depth = half + (half >> P["depthQuarterShift"])
            if a - lo < hi - b:
                sort_range(lo, a, depth)
                lo = b
            else:
                sort_range(b, hi, depth)
                hi = a
        if hi - lo >= P["minimumSortCount"]:
            insertion(lo, hi)

    sort_range(first_value, last_value, ideal_value)


__all__ = ["BPM_SORT_STRIDE", "position_less", "sort_position_records"]
