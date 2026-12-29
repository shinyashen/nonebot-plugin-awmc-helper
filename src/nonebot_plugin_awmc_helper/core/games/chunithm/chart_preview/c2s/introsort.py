"""上游 ``chart/parse/c2s/introsort.ts`` 的公开接口。"""

from __future__ import annotations

from dataclasses import dataclass

from .score.introsort import (
    BPM_SORT_STRIDE,
    position_less,
)
from .score.introsort import (
    sort_position_records as _sort_position_records,
)


@dataclass(frozen=True, slots=True)
class SortRange:
    first: int | None = None
    last: int | None = None
    ideal: int | None = None


def sort_position_records(
    records: bytearray,
    stride: int,
    range: SortRange | None = None,
) -> None:
    options = range or SortRange()
    _sort_position_records(
        records,
        stride,
        first=options.first,
        last=options.last,
        ideal=options.ideal,
    )


__all__ = [
    "BPM_SORT_STRIDE",
    "SortRange",
    "position_less",
    "sort_position_records",
]
