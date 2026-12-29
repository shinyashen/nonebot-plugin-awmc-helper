"""落雪 ``chart/bind/config.ts`` 的 JudgeTiming.ini 编译语义。"""

from __future__ import annotations

import re
import json
import math
import struct
from typing import Any
from pathlib import Path
from fractions import Fraction
from functools import lru_cache
from dataclasses import dataclass

from .lxchu_bind import _exact_f32
from .judge_timing import JUDGE_TIMING_SIZE, JudgeTimingConfig

INT_BASE = 1
FLOAT_BASE = 63
DERIVED_BASE = 352
INT_DEFAULT = 9999
FLOAT_DEFAULT_BITS = 0x501502F9
_SECTION_RE = re.compile(r"^\[(.+)\]$")
_INT_PREFIX_RE = re.compile(r"^[+-]?\d+")
_FLOAT_PREFIX_RE = re.compile(r"^([+-]?)(\d*)(?:\.(\d*))?(?:[eE]([+-]?\d+))?")


@lru_cache(maxsize=1)
def _tables() -> dict[str, Any]:
    path = Path(__file__).with_name("judge_timing_tables.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("JudgeTiming tables 顶层必须是对象")
    return data


def _parse_ini(text: str) -> dict[str, dict[str, str]]:
    output: dict[str, dict[str, str]] = {}
    section: dict[str, str] | None = None
    for raw in re.split(r"\r\n|\r|\n", text):
        line = raw.strip()
        if not line or line.startswith(";") or line.startswith("#"):
            continue
        head = _SECTION_RE.fullmatch(line)
        if head:
            name = head.group(1)
            section = output.setdefault(name, {})
            continue
        equals = line.find("=")
        if equals < 0 or section is None:
            continue
        key = line[:equals].strip().lower()
        value = line[equals + 1 :].split(";", 1)[0].strip()
        section[key] = value
    return output


def _parse_int_strict(
    text: str,
    section: str,
    key: str,
) -> int:
    match = _INT_PREFIX_RE.match(text)
    if match is None:
        raise ValueError(f'JudgeTiming {section}.{key}: invalid integer "{text}"')
    value = int(match.group(0))
    if value < -0x80000000 or value > 0x7FFFFFFF:
        raise ValueError(f'JudgeTiming {section}.{key}: integer out of range "{text}"')
    return value


def _parse_float_strict(
    text: str,
    section: str,
    key: str,
) -> float:
    match = _FLOAT_PREFIX_RE.match(text)
    whole = match.group(2) if match is not None else ""
    fraction = match.group(3) if match is not None and match.group(3) else ""
    if match is None or len(whole) + len(fraction) == 0:
        raise ValueError(f'JudgeTiming {section}.{key}: invalid number "{text}"')
    digits = int(whole + fraction)
    negative = match.group(1) == "-"
    if digits == 0:
        return -0.0 if negative else 0.0
    exponent = int(match.group(4) or 0) - len(fraction)
    if exponent >= 0:
        value = Fraction(digits * (10**exponent))
    else:
        value = Fraction(digits, 10**-exponent)
    if negative:
        value = -value
    result = _exact_f32(value)
    if result == 0 or not math.isfinite(result):
        raise ValueError(f'JudgeTiming {section}.{key}: number out of range "{text}"')
    return result


def compile_judge_timing_ini(data: bytes) -> bytes:
    """把 Shift_JIS INI 编译为 0xb0c 字节的判定配置。"""
    ini = _parse_ini(data.decode("shift_jis", errors="replace"))
    output = bytearray(JUDGE_TIMING_SIZE)
    for word in range(INT_BASE, FLOAT_BASE):
        struct.pack_into("<i", output, word * 4, INT_DEFAULT)
    for word in range(FLOAT_BASE, DERIVED_BASE):
        struct.pack_into("<I", output, word * 4, FLOAT_DEFAULT_BITS)
    tables = _tables()
    for entry in tables["int_keys"]:
        section, key = str(entry["section"]), str(entry["key"])
        text = ini.get(section, {}).get(key.lower())
        value = (
            int(entry["fallback"])
            if text is None
            else _parse_int_strict(text, section, key)
        )
        struct.pack_into(
            "<i",
            output,
            (INT_BASE + int(entry["index"])) * 4,
            value,
        )
    for entry in tables["float_keys"]:
        section, key = str(entry["section"]), str(entry["key"])
        text = ini.get(section, {}).get(key.lower())
        if text is None:
            bits = int(entry["fallbackBits"])
            struct.pack_into(
                "<I",
                output,
                (FLOAT_BASE + int(entry["index"])) * 4,
                bits,
            )
        else:
            struct.pack_into(
                "<f",
                output,
                (FLOAT_BASE + int(entry["index"])) * 4,
                _parse_float_strict(text, section, key),
            )
    for dword, bits in tables["fixed"]:
        struct.pack_into("<I", output, int(dword) * 4, int(bits))
    for destination, source in tables["derived"]:
        bits = struct.unpack_from("<I", output, int(source) * 4)[0]
        struct.pack_into("<I", output, int(destination) * 4, bits)
    return bytes(output)


@dataclass(frozen=True, slots=True)
class JudgeBindRow:
    enable: bool
    unify: bool
    early_limit: float
    early_floor: float
    late_floor: float
    late_limit: float


def bind_rows_from_config(
    config: bytes | JudgeTimingConfig,
    difficulty: int,
) -> tuple[JudgeBindRow, JudgeBindRow, JudgeBindRow, JudgeBindRow]:
    data = config.data if isinstance(config, JudgeTimingConfig) else config
    hard = 1 if difficulty >= 2 else 0
    rows: list[JudgeBindRow] = []
    for row in (hard, 2 + hard, 4, 6):
        base = DERIVED_BASE * 4 + 56 * row
        rows.append(
            JudgeBindRow(
                enable=struct.unpack_from("<i", data, base)[0] == 1,
                unify=struct.unpack_from("<i", data, base + 4)[0] == 1,
                early_limit=float(struct.unpack_from("<f", data, base + 8)[0] * -1),
                early_floor=float(struct.unpack_from("<f", data, base + 28)[0] * -1),
                late_floor=struct.unpack_from("<f", data, base + 52)[0],
                late_limit=struct.unpack_from("<f", data, base + 32)[0],
            )
        )
    return rows[0], rows[1], rows[2], rows[3]


__all__ = [
    "FLOAT_DEFAULT_BITS",
    "INT_DEFAULT",
    "JudgeBindRow",
    "bind_rows_from_config",
    "compile_judge_timing_ini",
]
