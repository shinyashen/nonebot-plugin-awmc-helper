"""C2S 文本命令流的第一层解码。

对应落雪 ``chart/parse/c2s/{document,commands,decimal}.ts``。本层只处理
字节行、命令编号、字段类型和数字的 binary32 解析，不构造渲染状态。
"""

from __future__ import annotations

from dataclasses import dataclass

from .decimal import decimal_int32, decimal_float32_bits
from .float32 import bits_to_float

COMMAND_NAMES = (
    "VERSION",
    "MUSIC",
    "SEQUENCEID",
    "DIFFICULT",
    "LEVEL",
    "CREATOR",
    "BPM_DEF",
    "MET_DEF",
    "RESOLUTION",
    "CLK_DEF",
    "PROGJUDGE_BPM",
    "PROGJUDGE_AER",
    "TUTORIAL",
    "BPM",
    "MET",
    "STP",
    "SFL",
    "SFE",
    "SLP",
    "DCM",
    "CLK",
    "TAP",
    "CHR",
    "FLK",
    "MNE",
    "HLD",
    "HXD",
    "SLD",
    "SXD",
    "SLC",
    "SXC",
    "AIR",
    "AUR",
    "AUL",
    "ADW",
    "ADR",
    "ADL",
    "AHD",
    "AHX",
    "ASD",
    "ASC",
    "ALD",
    "ASO",
    "SLA",
    "T_REC_TAP",
    "T_REC_CHR",
    "T_REC_FLK",
    "T_REC_MNE",
    "T_REC_HLD",
    "T_REC_SLD",
    "T_REC_AIR",
    "T_REC_AHD",
    "T_REC_ALL",
    "T_NOTE_TAP",
    "T_NOTE_CHR",
    "T_NOTE_FLK",
    "T_NOTE_MNE",
    "T_NOTE_HLD",
    "T_NOTE_SLD",
    "T_NOTE_AIR",
    "T_NOTE_AHD",
    "T_NOTE_ALL",
    "T_NUM_TAP",
    "T_NUM_CHR",
    "T_NUM_FLK",
    "T_NUM_MNE",
    "T_NUM_HLD",
    "T_NUM_SLD",
    "T_NUM_AIR",
    "T_NUM_AHD",
    "T_NUM_AAC",
    "T_CHRTYPE_UP",
    "T_CHRTYPE_DW",
    "T_CHRTYPE_CE",
    "T_CHRTYPE_RC",
    "T_CHRTYPE_LC",
    "T_CHRTYPE_RS",
    "T_CHRTYPE_LS",
    "T_CHRTYPE_BS",
    "T_LEN_HLD",
    "T_LEN_SLD",
    "T_LEN_AHD",
    "T_LEN_ALL",
    "T_JUDGE_TAP",
    "T_JUDGE_HLD",
    "T_JUDGE_SLD",
    "T_JUDGE_AIR",
    "T_JUDGE_FLK",
    "T_JUDGE_ALL",
)

# 0=字符串，1=float，2=int32，-1=不存在。
_COLUMN_TYPES = (
    (0, 0, 0, -1, -1, -1, -1, -1, -1, -1, -1, -1),
    (0, 2, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1),
    (0, 2, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1),
    (0, 0, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1),
    (0, 1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1),
    (0, 0, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1),
    (0, 1, 1, 1, 1, 1, -1, -1, -1, -1, -1, -1),
    (0, 2, 2, -1, -1, -1, -1, -1, -1, -1, -1, -1),
    (0, 2, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1),
    (0, 2, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1),
    (0, 1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1),
    (0, 1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1),
    (0, 2, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1),
    (0, 2, 2, 1, -1, -1, -1, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 2, -1, -1, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, -1, -1, -1, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 1, -1, -1, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 1, -1, -1, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 1, 2, -1, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 1, -1, -1, -1, -1, -1, -1, -1),
    (0, 2, 2, -1, -1, -1, -1, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 2, -1, -1, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 2, 0, -1, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 2, 4, -1, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 2, -1, -1, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 2, 2, -1, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 2, 2, 0, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 2, 2, 2, 2, 0, -1, -1, -1),
    (0, 2, 2, 2, 2, 2, 2, 2, 0, 0, -1, -1),
    (0, 2, 2, 2, 2, 2, 2, 2, 0, -1, -1, -1),
    (0, 2, 2, 2, 2, 2, 2, 2, 0, 0, -1, -1),
    (0, 2, 2, 2, 2, 3, 0, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 2, 3, 0, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 2, 3, 0, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 2, 3, 0, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 2, 3, 0, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 2, 3, 0, -1, -1, -1, -1, -1),
    (0, 2, 2, 2, 2, 3, 2, 0, -1, -1, -1, -1),
    (0, 2, 2, 2, 2, 3, 2, 0, -1, -1, -1, -1),
    (0, 2, 2, 2, 2, 3, 1, 2, 2, 2, 1, 0),
    (0, 2, 2, 2, 2, 3, 1, 2, 2, 2, 1, 0),
    (0, 2, 2, 2, 2, 2, 1, 2, 2, 2, 1, 0),
    (0, 2, 2, 2, 2, 1, 1, 2, 2, 2, 1, 1),
    (0, 2, 2, 2, 2, 2, 2, -1, -1, -1, -1, -1),
)

COMMAND_IDS = {name: index for index, name in enumerate(COMMAND_NAMES)}
MAX_ACCEPTED_COMMAND_ID = 88


@dataclass(frozen=True, slots=True)
class CommandRecord:
    """一条已识别且编号在落雪范围内的 C2S 命令。"""

    line: int
    id: int
    name: str
    tokens: tuple[bytes, ...]


@dataclass(frozen=True, slots=True)
class TokenizedLine:
    """``tokenizeLine`` 的结果；未知/空命令也保留 ``valid=False``。"""

    id: int
    valid: bool
    tokens: tuple[bytes, ...]


def command_id(name: bytes) -> int:
    """返回 ASCII 命令名对应的 uint32 编号，未识别返回 -1。"""
    try:
        text = name.decode("ascii")
    except UnicodeDecodeError:
        return -1
    return COMMAND_IDS.get(text, -1)


def find_bytes(value: bytes, needle: bytes, start: int) -> int:
    """查找字节串，找不到返回 -1。"""
    if not needle:
        return start
    outer = range(max(0, start), len(value) - len(needle) + 1)
    for index in outer:
        if value[index : index + len(needle)] == needle:
            return index
    return -1


def _until_nul(value: bytes) -> bytes:
    nul = value.find(b"\x00")
    return value if nul < 0 else value[:nul]


def tokenize_line(value: bytes) -> TokenizedLine:
    """按 tab 分列，并在首行尾分隔符处停止。"""
    tokens: list[bytes] = []
    if not value:
        return TokenizedLine(-1, False, ())
    position = 0
    while True:
        next_position = find_bytes(value, b"\t", position)
        if next_position == -1:
            break
        tokens.append(value[position:next_position])
        position = next_position + 1
    tail = find_bytes(value, b"\n", position)
    tokens.append(value[position:] if tail == -1 else value[position:tail])
    identifier = command_id(_until_nul(tokens[0]))
    return TokenizedLine(
        id=identifier,
        valid=0 <= identifier <= MAX_ACCEPTED_COMMAND_ID,
        tokens=tuple(tokens),
    )


def command_category(identifier: int) -> int:
    if 0 <= identifier <= 12:
        return 0
    if 13 <= identifier <= 20:
        return 1
    if 21 <= identifier <= 43:
        return 2
    if 44 <= identifier <= MAX_ACCEPTED_COMMAND_ID:
        return 3
    return -1


def command_column_type(identifier: int, index: int) -> int:
    if not 0 <= identifier <= MAX_ACCEPTED_COMMAND_ID:
        return -1
    if identifier >= len(_COLUMN_TYPES):
        return 2 if index == 1 else 0 if index == 0 else -1
    row = _COLUMN_TYPES[identifier]
    return row[index] if 0 <= index < len(row) else -1


def decimal_float32(value: bytes) -> float:
    """复刻 ``decimalFloat32Bits``；拒绝十六进制、inf、nan 和下溢。"""
    return bits_to_float(decimal_float32_bits(value))


def token(record: CommandRecord, index: int) -> bytes:
    return record.tokens[index] if 0 <= index < len(record.tokens) else b""


def c_string(value: bytes) -> bytes:
    nul = value.find(b"\x00")
    return value if nul < 0 else value[:nul]


def read_integer(record: CommandRecord, index: int) -> int:
    if (
        index < 0
        or index >= len(record.tokens)
        or command_column_type(record.id, index) != 2
    ):
        return 0
    value = c_string(record.tokens[index])
    return decimal_int32(value) if value else 0


def read_float(record: CommandRecord, index: int) -> float:
    if (
        index < 0
        or index >= len(record.tokens)
        or command_column_type(record.id, index) != 1
    ):
        return 0.0
    value = c_string(record.tokens[index])
    return decimal_float32(value) if value else 0.0


def read_text(record: CommandRecord, index: int) -> bytes:
    return c_string(token(record, index))


def normalize_line_endings(data: bytes) -> bytes:
    """仅删除 CRLF 中的 CR，与落雪 ``normalizeLineEndings`` 一致。"""
    output = bytearray(len(data))
    size = 0
    for index, byte in enumerate(data):
        if byte == 13 and index + 1 < len(data) and data[index + 1] == 10:
            continue
        output[size] = byte
        size += 1
    return bytes(output[:size])


def read_document_lines(
    data: bytes,
    line_limit: int = 0,
) -> tuple[CommandRecord, ...]:
    """按 LF 切分命令，并忽略空行、未知命令和 NUL 后的内容。"""
    if type(line_limit) is not int or not 0 <= line_limit <= 0xFFFFFFFF:
        raise ValueError("行数上限必须是 uint32 整数")
    records: list[CommandRecord] = []
    lines = normalize_line_endings(data).split(b"\n")
    lines_read = 0
    for line_number, line in enumerate(lines, start=1):
        if line_number > 1 and lines_read == len(lines) - 1 and not line:
            # 与 ``pos < bytes.length`` 循环一致：末尾 LF 后不额外计一行。
            break
        line = line.split(b"\x00", 1)[0]
        tokenized = tokenize_line(line)
        lines_read += 1
        if tokenized.valid:
            records.append(
                CommandRecord(
                    line=line_number,
                    id=tokenized.id,
                    name=COMMAND_NAMES[tokenized.id],
                    tokens=tokenized.tokens,
                )
            )
        if line_limit and lines_read >= line_limit:
            break
    return tuple(records)


__all__ = [
    "COMMAND_IDS",
    "COMMAND_NAMES",
    "MAX_ACCEPTED_COMMAND_ID",
    "CommandRecord",
    "TokenizedLine",
    "c_string",
    "command_category",
    "command_column_type",
    "command_id",
    "decimal_float32",
    "decimal_float32_bits",
    "decimal_int32",
    "find_bytes",
    "normalize_line_endings",
    "read_document_lines",
    "read_float",
    "read_integer",
    "read_text",
    "token",
    "tokenize_line",
]
