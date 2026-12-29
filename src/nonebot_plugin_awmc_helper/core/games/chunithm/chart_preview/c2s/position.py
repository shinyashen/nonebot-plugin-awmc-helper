"""上游 ``chart/parse/c2s/position.ts`` 的无偏移公开接口。"""

from __future__ import annotations

from .score.position import (
    write_position as _write_position,
)
from .score.position import (
    lookup_position_time as _lookup_position_time,
)


def write_position(
    output: bytearray,
    measure: int,
    tick: int,
    resolution: int,
) -> None:
    _write_position(output, 0, measure, tick, resolution)


def lookup_position_time(
    query: bytearray,
    records: bytes | bytearray,
) -> float:
    return _lookup_position_time(query, 0, records)


__all__ = ["lookup_position_time", "write_position"]
