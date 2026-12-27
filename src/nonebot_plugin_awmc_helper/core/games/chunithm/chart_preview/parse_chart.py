"""按格式头自动分派 ``lxchu/1`` 或 C2S 的统一入口。"""

from __future__ import annotations

import re
from typing import Literal

from .c2s import ParsedC2s, ChartParseError, parse_c2s
from .lxchu import LxchuFormatError, is_lxchu, parse_lxchu_bytes
from ..enums import ChuDifficulty
from .lxchu_events import LxchuScore, parse_lxchu_score

_LINE_RE = re.compile(r"line\s+(\d+)", re.IGNORECASE)


def chart_format(data: bytes | bytearray | memoryview) -> Literal["lxchu", "c2s"]:
    """只检查格式分派所需的文件头，不解析正文。"""
    return "lxchu" if is_lxchu(data) else "c2s"


def parse_chart(
    data: bytes | bytearray | memoryview,
    *,
    difficulty: int | ChuDifficulty = ChuDifficulty.MASTER,
    mirror: bool = False,
    source_name: str = "",
    serial_base: int = 0,
    mode: int = 0,
    path: bytes = b"",
    post_process_steps: int | None = None,
) -> LxchuScore:
    """按落雪 worker 的分派规则返回生命周期可消费的统一 score。

    ``lxchu/1`` 继续逐字走既有 ``parse_lxchu_bytes → parse_lxchu_score``
    路径；C2S 走完整 raw postProcess 后生成的 ``ParsedC2s.score``，其
    ``score.c2s`` 保留 owner、ticks、sequences、statistics 和 lines。
    ``loadChart`` 的浏览器 Worker 创建、消息 id、超时/取消和 transfer 属于
    前端宿主协议，本同步服务端只复刻其格式自动分派与解析错误收口。
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("谱面输入必须是 bytes、bytearray 或 memoryview")
    if chart_format(data) == "lxchu":
        selected = (
            difficulty
            if isinstance(difficulty, ChuDifficulty)
            else ChuDifficulty(difficulty)
        )
        try:
            document = parse_lxchu_bytes(data, selected)
            return parse_lxchu_score(document, mirror=mirror)
        except LxchuFormatError as exc:
            message = str(exc)
            match = _LINE_RE.search(message)
            raise ChartParseError(
                message,
                int(match.group(1)) if match is not None else None,
            ) from exc
    if type(difficulty) is bool or not isinstance(difficulty, (int, ChuDifficulty)):
        raise TypeError("难度编号必须是整数或 ChuDifficulty")
    parsed: ParsedC2s = parse_c2s(
        bytes(data),
        difficulty=int(difficulty),
        mirror=mirror,
        source_name=source_name,
        serial_base=serial_base,
        mode=mode,
        path=path,
        post_process_steps=post_process_steps,
    )
    return parsed.score


__all__ = ["chart_format", "parse_chart"]
