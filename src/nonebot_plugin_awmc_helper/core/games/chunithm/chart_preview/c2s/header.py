"""C2S 头部命令到 owner 原始内存的写入。"""

from __future__ import annotations

import re
from typing import Any

from .tables import load_table
from .commands import (
    CommandRecord,
    token,
    read_float,
    read_integer,
    command_category,
)
from .score.common import (
    UINT32_MASK,
    u32,
    set_u8,
    set_u32,
    float_to_bits,
)

_HEADER: dict[str, Any] = load_table("header")
VERSION: dict[str, Any] = _HEADER["version"]
COMMANDS: dict[str, dict[str, Any]] = _HEADER["commands"]
SCALAR_STORES: list[dict[str, Any]] = _HEADER["scalarStores"]
PATH_STRING_OFFSET = int(_HEADER["pathStringOffset"])
SEQUENCE_INITIAL = int(_HEADER["sequenceInitial"])

HEADER_VERSION_OFFSETS: tuple[int, ...] = tuple(
    int(VERSION["offset"]) + index * int(VERSION["stride"])
    for index in range(int(VERSION["count"]))
)
HEADER_STRING_OFFSETS: tuple[int, ...] = (
    *HEADER_VERSION_OFFSETS,
    *(
        int(write["offset"])
        for command in COMMANDS.values()
        for write in command["writes"]
        if write["kind"] == "string"
    ),
)
_NUMERIC_DELTAS: tuple[int, ...] = tuple(
    int(VERSION["capacityDelta"]) + int(delta) for delta in VERSION["numericDeltas"]
)
_NUMBER_RE = re.compile(r"^[\t\n\v\f\r ]*([+-]?[0-9]+)")


def header_field(identifier: int, column: int) -> dict[str, Any] | None:
    command = COMMANDS.get(str(identifier))
    if command is None:
        return None
    for write in command["writes"]:
        if write["column"] == column:
            return write
    return None


def header_version_numbers(view: bytearray, index: int) -> tuple[int, int, int]:
    base = HEADER_VERSION_OFFSETS[index]
    return tuple(u32(view, base + delta) for delta in _NUMERIC_DELTAS)  # type: ignore[return-value]


def _version_numbers(raw: bytes) -> tuple[int, int, int]:
    nul = raw.find(0)
    data = raw if nul < 0 else raw[:nul]
    text = data.decode("latin-1")
    at = 0
    values: list[int] = []
    for index in range(int(VERSION["requiredAssignments"])):
        match = _NUMBER_RE.match(text[at:])
        if match is None:
            failure = int(VERSION["failureZero"])
            return failure, failure, failure
        number = int(match.group(1))
        if number < -(1 << 31) or number > (1 << 31) - 1:
            raise ValueError("版本号数值超出 32 位范围")
        values.append(number & UINT32_MASK)
        at += len(match.group(0))
        if index + 1 < int(VERSION["requiredAssignments"]):
            if at >= len(text) or text[at] != ".":
                failure = int(VERSION["failureZero"])
                return failure, failure, failure
            at += 1
    return values[0], values[1], values[2]


def initialize_header(view: bytearray, strings: dict[int, bytes]) -> None:
    """写入所有默认标量并建立全部字符串槽。"""
    for store in SCALAR_STORES:
        offset = int(store["offset"])
        bits = int(store["bits"])
        if store["size"] == 1:
            set_u8(view, offset, bits)
        else:
            set_u32(view, offset, bits)
    for offset in HEADER_STRING_OFFSETS:
        strings[offset] = b""
    strings[PATH_STRING_OFFSET] = b""
    failure = int(VERSION["failureZero"])
    for offset in HEADER_VERSION_OFFSETS:
        for delta in _NUMERIC_DELTAS:
            set_u32(view, offset + delta, failure)


def apply_header_record(
    view: bytearray,
    strings: dict[int, bytes],
    record: CommandRecord,
) -> bool:
    """应用一条头部命令并返回是否推进 sequence。"""
    if record.id == 0:
        for index, offset in enumerate(HEADER_VERSION_OFFSETS):
            raw = bytes(token(record, index + 1))
            strings[offset] = raw
            values = _version_numbers(raw)
            for delta, value in zip(_NUMERIC_DELTAS, values):
                set_u32(view, offset + delta, value)
        return True
    command = COMMANDS.get(str(record.id))
    if command is None:
        return False
    for write in command["writes"]:
        offset = int(write["offset"])
        column = int(write["column"])
        kind = write["kind"]
        if kind == "string":
            strings[offset] = bytes(token(record, column))
        elif kind == "float":
            set_u32(
                view,
                offset,
                float_to_bits(read_float(record, column)),
            )
        elif kind == "integer":
            set_u32(view, offset, read_integer(record, column) & UINT32_MASK)
        elif kind == "positive":
            set_u8(view, offset, 1 if read_integer(record, column) > 0 else 0)
        else:
            raise ValueError(f"不支持的头部字段类型 {kind}")
    return bool(command["returnsTrue"])


def read_header_pass(
    view: bytearray,
    strings: dict[int, bytes],
    records: tuple[CommandRecord, ...],
) -> int:
    """顺序处理类别 0 命令并返回下一个 sequence。"""
    next_sequence = SEQUENCE_INITIAL
    for record in records:
        if command_category(record.id) == 0 and apply_header_record(
            view, strings, record
        ):
            next_sequence = (next_sequence + 1) & UINT32_MASK
    return next_sequence


__all__ = [
    "HEADER_STRING_OFFSETS",
    "HEADER_VERSION_OFFSETS",
    "PATH_STRING_OFFSET",
    "SEQUENCE_INITIAL",
    "apply_header_record",
    "header_field",
    "header_version_numbers",
    "initialize_header",
    "read_header_pass",
]
