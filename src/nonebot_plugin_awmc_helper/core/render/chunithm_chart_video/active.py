"""落雪 ``notes/active.ts`` 的 Python 合同入口。

具体状态机已由 Notes visibility 阶段移植为 ``LxchuActiveSet``；这里提供上游命名，
供 NoteLayer 与轻量契约测试复用同一实现，不复制第二套状态机。
"""

from __future__ import annotations

from typing import Any, cast

from ...games.chunithm.chart_preview.lxchu_note_visibility import (
    LxchuActiveSet,
)


class ActiveSet(LxchuActiveSet):
    """接受任意同形 ``VisibleIntervals`` 的窄适配。"""

    def __init__(self, table: Any, removal_seconds: Any) -> None:
        super().__init__(cast(Any, table), removal_seconds)


__all__ = ["ActiveSet", "LxchuActiveSet"]
