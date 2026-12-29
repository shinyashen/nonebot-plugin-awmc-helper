"""原始 score 的 masked-hex canonical 表示。"""

from __future__ import annotations

from typing import Any
from dataclasses import dataclass

from .common import ScoreRun
from .tables import LAYOUT, K
from .storage import Vec, NoteRecord, growth


def _hex_key(offset: int | str) -> str:
    return f"0x{int(offset):x}"


def _masked_hex(view: bytearray, kind: str) -> str:
    mask = bytearray(len(view))
    for start, length in LAYOUT[kind]["undefined"]:
        mask[start : start + length] = b"\x01" * length
    return "".join(
        "--" if mask[index] else f"{value:02x}" for index, value in enumerate(view)
    )


def _hex_of(value: bytes | bytearray) -> str:
    return bytes(value).hex()


def _vector(vector: Vec[bytearray], kind: str) -> dict[str, Any]:
    return {
        "cap": vector.cap,
        "items": [_masked_hex(item, kind) for item in vector.items],
    }


def _empty() -> dict[str, Any]:
    return {"cap": None, "items": []}


def _note(note: NoteRecord) -> dict[str, Any]:
    vectors: dict[str, Any] = {}
    for offset, kind in LAYOUT["note"]["vectors"].items():
        vectors[_hex_key(offset)] = _vector(note.vectors[int(offset)], kind)
    return {"vectors": vectors, "hex": _masked_hex(note.view, "note")}


@dataclass(slots=True)
class RawCanonicalScore:
    """上游 ``CanonicalScore`` 的不可变字段容器。"""

    strings: dict[str, str]
    vectors: dict[str, dict[str, Any]]
    maps: dict[str, list[dict[str, Any]]]
    hex: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "strings": self.strings,
            "vectors": self.vectors,
            "maps": self.maps,
            "hex": self.hex,
        }


def canonicalize_score(run: ScoreRun) -> RawCanonicalScore:
    """把原始运行状态转为可逐字节对拍的 masked-hex JSON。"""
    bpm_records = run.bpm
    bpm_size = int(LAYOUT["bpm"]["size"])
    bpm_count = len(bpm_records) // bpm_size
    bpm_cap = 0
    for index in range(bpm_count):
        if index == bpm_cap:
            bpm_cap = growth(bpm_cap, index + 1, K["bpmVectorMax"])
    bpm_items = [
        _hex_of(bpm_records[offset : offset + bpm_size])
        for offset in range(0, len(bpm_records), bpm_size)
    ]
    notes = {
        "cap": run.notes.cap,
        "items": [_note(note) for note in run.notes.items],
    }
    strings = {
        _hex_key(offset): _hex_of(run.strings.get(offset, b""))
        for offset in LAYOUT["owner"]["strings"]
    }
    vectors: dict[str, dict[str, Any]] = {}
    line_order = LAYOUT["owner"]["lineOrder"]
    for offset, kind in LAYOUT["owner"]["vectors"].items():
        key = _hex_key(offset)
        if kind == "bpm":
            vectors[key] = {"cap": bpm_cap, "items": bpm_items}
        elif kind == "met":
            vectors[key] = _vector(run.timeline.met, "met")
        elif kind == "dcm":
            vectors[key] = _vector(run.timeline.dcm, "dcm")
        elif kind == "clk":
            vectors[key] = _vector(run.timeline.clk, "clk")
        elif kind == "note":
            vectors[key] = notes
        elif kind == "owner108":
            vectors[key] = _vector(run.clock_lines, "owner108")
        elif kind == "line":
            vectors[key] = _vector(run.lines[line_order.index(int(offset))], "line")
        else:
            vectors[key] = _empty()
    timeline_map = [
        {
            "key": key,
            "value": _vector(run.timeline.map[key], "timelineEvent"),
        }
        for key in sorted(run.timeline.map)
    ]
    maps = {_hex_key(offset): timeline_map for offset in LAYOUT["owner"]["maps"]}
    return RawCanonicalScore(
        strings=strings,
        vectors=vectors,
        maps=maps,
        hex=_masked_hex(run.owner, "owner"),
    )


__all__ = ["RawCanonicalScore", "canonicalize_score"]
