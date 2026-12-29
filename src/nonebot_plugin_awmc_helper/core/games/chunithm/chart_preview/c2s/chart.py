"""C2S 命令流入口、原始 score 与现有领域谱面的平行视图。"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .notes import C2sNoteRecord
from .bridge import position_tick, lxchu_score_from_c2s
from .commands import CommandRecord, normalize_line_endings
from .document import read_document_lines_result
from .timeline import C2sClock, C2sHeader
from .raw_chart import ParsedC2sChart, parse_c2s_chart
from ..lxchu_events import (
    LxchuNote,
    LxchuScore,
    LxchuTimeline,
)
from .score.canonical import RawCanonicalScore

_LINE_RE = re.compile(r"line\s+(\d+)", re.IGNORECASE)


class ChartParseError(ValueError):
    """C2S 解析失败，携带上游可提取的源行号。"""

    def __init__(self, message: str, line: int | None) -> None:
        super().__init__(message)
        self.line = line


@dataclass(frozen=True, slots=True)
class CanonicalC2sScore:
    """现有领域模型的规范事件视图，保留给既有调用方。"""

    header: C2sHeader
    timeline: LxchuTimeline
    notes: tuple[LxchuNote, ...]
    records: tuple[C2sNoteRecord, ...]
    clocks: tuple[C2sClock, ...]
    diagnostics: tuple[str, ...]
    next_sequence: int


@dataclass(frozen=True, slots=True)
class ParsedC2s:
    """与落雪 ``ParsedScore`` 平行的 C2S 解析结果。"""

    header: C2sHeader
    difficulty: int
    score: LxchuScore
    timeline: LxchuTimeline
    notes: tuple[LxchuNote, ...]
    records: tuple[C2sNoteRecord, ...]
    commands: tuple[CommandRecord, ...]
    clocks: tuple[C2sClock, ...]
    diagnostics: tuple[str, ...]
    next_sequence: int
    source_name: str
    canonical: RawCanonicalScore
    event_canonical: CanonicalC2sScore
    raw: ParsedC2sChart


def parse_c2s(
    data: bytes,
    *,
    difficulty: int = 3,
    mirror: bool = False,
    source_name: str = "",
    serial_base: int = 0,
    mode: int = 0,
    path: bytes = b"",
    post_process_steps: int | None = None,
) -> ParsedC2s:
    """解析 C2S 命令流为规范时间轴与领域音符。

    ``difficulty`` 仅随结果传递，不参与上游 C2S 解析；``mirror`` 在音符与
    AIR 方向进入领域对象前应用。
    """
    if type(mirror) is not bool:
        raise TypeError("必须显式给出镜像开关")
    if type(difficulty) is not int:
        raise TypeError("难度编号必须是整数")
    try:
        records = read_document_lines_result(
            normalize_line_endings(bytes(data))
        ).records
        raw = parse_c2s_chart(
            bytes(data),
            mirror=mirror,
            serial_base=serial_base,
            mode=mode,
            path=path,
            post_process_steps=post_process_steps,
        )
        combo_bpm_configured = any(record.id == 10 for record in records)
        (
            score,
            header,
            c2s_records,
            diagnostics,
        ) = lxchu_score_from_c2s(
            raw,
            difficulty=difficulty,
            combo_bpm_configured=combo_bpm_configured,
        )
        next_sequence = raw.next_sequence
        clocks = tuple(
            C2sClock(
                tick=position_tick(item.position),
                sequence=item.sequence,
            )
            for item in raw.clocks
        )
        event_canonical = CanonicalC2sScore(
            header=header,
            timeline=score.timeline,
            notes=score.notes,
            records=c2s_records,
            clocks=clocks,
            diagnostics=diagnostics,
            next_sequence=next_sequence,
        )
        return ParsedC2s(
            header=header,
            difficulty=difficulty,
            score=score,
            timeline=score.timeline,
            notes=score.notes,
            records=c2s_records,
            commands=records,
            clocks=clocks,
            diagnostics=diagnostics,
            next_sequence=next_sequence,
            source_name=source_name,
            canonical=raw.canonical,
            event_canonical=event_canonical,
            raw=raw,
        )
    except ChartParseError:
        raise
    except Exception as exc:
        message = str(exc)
        match = _LINE_RE.search(message)
        raise ChartParseError(
            message,
            int(match.group(1)) if match is not None else None,
        ) from exc


def canonicalize_c2s(parsed: ParsedC2s) -> RawCanonicalScore:
    """返回上游形状的 masked-hex canonical score。"""
    return parsed.canonical


def canonicalize_raw_c2s(parsed: ParsedC2s) -> RawCanonicalScore:
    """兼容显式原始 canonical 入口。"""
    return parsed.canonical


def canonicalize_event_c2s(parsed: ParsedC2s) -> CanonicalC2sScore:
    """返回既有领域事件视图。"""
    return parsed.event_canonical


__all__ = [
    "CanonicalC2sScore",
    "ChartParseError",
    "ParsedC2s",
    "canonicalize_c2s",
    "canonicalize_event_c2s",
    "canonicalize_raw_c2s",
    "parse_c2s",
]
