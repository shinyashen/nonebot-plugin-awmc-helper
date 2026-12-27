"""Stage 节点 model/shape draw 的 blend 与排序状态。"""

from __future__ import annotations

from dataclasses import dataclass

_BLEND_ROWS = (
    (0, 4, 5, 0, 0, 0, 0, 0),
    (0, 4, 5, 0, 1, 0, 0, 0),
    (1, 4, 5, 0, 1, 0, 0, 0),
    (1, 4, 5, 0, 0, 0, 0, 0),
    (1, 4, 1, 0, 0, 0, 0, 0),
    (1, 4, 1, 2, 0, 0, 0, 0),
    (1, 0, 2, 0, 0, 0, 0, 0),
)
_NODE_FLAG_DEPTH_WRITE_OFF = 0x10
_NODE_FLAG_DEPTH_TEST_OFF = 0x20
_SORT_FLAG_BLEND = 0x20
_SORT_FLAG_ALPHA_TEST = 0x40


@dataclass(frozen=True, slots=True)
class StageBlend:
    enable: int
    source: int
    destination: int
    operation: int
    alpha_test: int
    depth_test: int
    depth_write: int


def stage_node_blend(flags: int, row: int) -> StageBlend | None:
    if row == 0:
        return None
    entry = _BLEND_ROWS[row] if 0 <= row < len(_BLEND_ROWS) else None
    if row < 0 or entry is None or (entry[4] & ~1) != 0:
        raise ValueError(f"Stage node: blend row {row} is not supported")
    return StageBlend(
        enable=entry[0],
        source=entry[1] + 1,
        destination=entry[2] + 1,
        operation=entry[3] + 1,
        alpha_test=entry[4] & 1,
        depth_test=0 if flags & _NODE_FLAG_DEPTH_TEST_OFF else 1,
        depth_write=0 if flags & _NODE_FLAG_DEPTH_WRITE_OFF else 1,
    )


def stage_blend_sort_flags(blend: StageBlend) -> int:
    return (_SORT_FLAG_BLEND if blend.enable else 0) | (
        _SORT_FLAG_ALPHA_TEST if blend.alpha_test else 0
    )


__all__ = ["StageBlend", "stage_blend_sort_flags", "stage_node_blend"]
