"""C2S 字节行读取，对应上游 ``chart/parse/c2s/document.ts``。"""

from __future__ import annotations

from dataclasses import dataclass

from .tables import load_table
from .commands import (
    COMMAND_NAMES,
    MAX_ACCEPTED_COMMAND_ID,
    CommandRecord,
    tokenize_line,
)

_DOCUMENT = load_table("document")
_LINE_DELIMITER = int(_DOCUMENT["lineDelimiter"])
_ACCEPTED_MAX = int(_DOCUMENT["acceptedMaxCommandId"])


@dataclass(frozen=True, slots=True)
class DocumentReadResult:
    success: bool
    records: tuple[CommandRecord, ...]
    lines_read: int


def _append_line(
    value: bytes,
    records: list[CommandRecord],
    line_number: int,
) -> None:
    nul = value.find(b"\x00")
    record = tokenize_line(value if nul < 0 else value[:nul])
    if (
        record.valid
        and record.id >= 0
        and record.id <= MAX_ACCEPTED_COMMAND_ID
        and record.id <= _ACCEPTED_MAX
    ):
        records.append(
            CommandRecord(
                line=line_number,
                id=record.id,
                name=COMMAND_NAMES[record.id],
                tokens=record.tokens,
            )
        )


def read_document_lines_result(
    value: bytes,
    line_limit: int = 0,
) -> DocumentReadResult:
    """按 LF 遍历字节流并返回 accepted 命令与读取行数。"""
    if type(line_limit) is not int or not 0 <= line_limit <= 0xFFFFFFFF:
        raise ValueError("行数上限必须是 uint32 整数")
    records: list[CommandRecord] = []
    position = 0
    lines_read = 0
    while position < len(value):
        index = value.find(bytes((_LINE_DELIMITER,)), position)
        end = len(value) if index < 0 else index
        _append_line(value[position:end], records, lines_read + 1)
        lines_read += 1
        position = end if index < 0 else end + 1
        if line_limit and lines_read >= line_limit:
            break
    return DocumentReadResult(
        success=bool(records),
        records=tuple(records),
        lines_read=lines_read,
    )


__all__ = ["DocumentReadResult", "read_document_lines_result"]
