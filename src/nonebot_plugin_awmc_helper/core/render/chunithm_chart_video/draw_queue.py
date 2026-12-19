"""中二谱面帧的统一绘制队列。

对应落雪 ``render/passOrder.ts`` 与 ``render/frameHost.ts``。Note、Band、
Effect 和 Field 在各自模块内只生产 ``SceneDraw``；帧尾统一按 pass、key、depth
排序后提交，避免图层顺序依赖调用顺序。
"""

from __future__ import annotations

import math
from typing import Protocol
from dataclasses import dataclass
from collections.abc import Callable, Iterable

import numpy as np

PASS_SORT_MODES: dict[int, int] = {
    4: 5,
    8: 3,
    12: 3,
    16: 6,
    24: 5,
}


class DrawQueueError(ValueError):
    """绘制项不符合落雪 scene queue 的契约。"""


class Drawable(Protocol):
    """可提交到共享 pass 队列的一条绘制。"""

    @property
    def pass_index(self) -> int: ...

    @property
    def key(self) -> int: ...

    @property
    def depth(self) -> float: ...

    def draw(self) -> None: ...


@dataclass(frozen=True, slots=True)
class SceneDraw:
    """一条场景绘制，和 ``FrameDraw`` 的排序字段同构。"""

    pass_index: int
    key: int
    depth: float
    action: Callable[[], None]

    def draw(self) -> None:
        self.action()


def scene_draw(
    *,
    pass_index: int,
    key: int,
    depth: float,
    action: Callable[[], None],
) -> SceneDraw:
    """构造并立即校验一条绘制。"""
    if pass_index not in PASS_SORT_MODES:
        raise DrawQueueError(f"不支持的绘制 pass {pass_index}")
    if type(key) is not int or not 0 <= key <= 0xFFFF:
        raise DrawQueueError("绘制 key 必须是 0..0xffff 的整数")
    if not math.isfinite(depth):
        raise DrawQueueError("绘制 depth 必须是有限数")
    rounded = float(np.float32(depth))
    if rounded != depth:
        raise DrawQueueError("绘制 depth 必须是 binary32")
    return SceneDraw(pass_index, key, depth, action)


def order_draws(entries: Iterable[Drawable]) -> tuple[Drawable, ...]:
    """按落雪 pass 表稳定排序，保留同键同深度的到达顺序。

    pass 的访问顺序是升序；每个 pass 的 mode 对应 ``RENDER_PASSES``：

    * 3：depth 升序；
    * 5：key 升序；
    * 6：key 升序，同 key 时 depth 降序。

    ``FrameHost`` 对完整 ``key`` 做数值排序，不把它拆成 layer 和 width；
    这里同样不解释 key 的位。
    """
    buckets: dict[int, list[Drawable]] = {}
    for entry in entries:
        if entry.pass_index not in PASS_SORT_MODES:
            raise DrawQueueError(f"不支持的绘制 pass {entry.pass_index}")
        if type(entry.key) is not int or not 0 <= entry.key <= 0xFFFF:
            raise DrawQueueError("绘制 key 必须是 0..0xffff 的整数")
        if (
            not math.isfinite(entry.depth)
            or float(np.float32(entry.depth)) != entry.depth
        ):
            raise DrawQueueError("绘制 depth 必须是有限 binary32")
        if not callable(getattr(entry, "draw", None)):
            raise DrawQueueError("绘制项缺少 draw")
        buckets.setdefault(entry.pass_index, []).append(entry)

    ordered: list[Drawable] = []
    for pass_index in sorted(buckets):
        group = buckets[pass_index]
        mode = PASS_SORT_MODES[pass_index]
        if mode == 3:
            group.sort(key=lambda item: item.depth)
        elif mode == 5:
            group.sort(key=lambda item: item.key)
        else:
            group.sort(key=lambda item: (item.key, -item.depth))
        ordered.extend(group)
    return tuple(ordered)


__all__ = [
    "PASS_SORT_MODES",
    "DrawQueueError",
    "SceneDraw",
    "order_draws",
    "scene_draw",
]
