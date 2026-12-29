"""C2S 原始 score 装载与有序后处理驱动。"""

from __future__ import annotations

from dataclasses import dataclass

from .bpm import prepare_bpm
from .common import (
    UINT32_MASK,
    ScoreRun,
    ScoreTimeline,
    u32,
    set_i32,
)
from .tables import LAYOUT, STORES, K
from ..header import PATH_STRING_OFFSET, read_header_pass, initialize_header
from .storage import Vec, blob, clone_view, apply_stores
from ..commands import CommandRecord, read_integer, command_category
from .production import produce_note, produce_timeline
from .post_process import POST_PROCESS_STEPS

POST_PROCESS_STEP_COUNT = len(POST_PROCESS_STEPS)


@dataclass(slots=True)
class ScoreLoadOptions:
    mode: int = 0
    mirror: bool = False
    serial_base: int = 0
    path: bytes = b""
    post_calls: int | None = 0


@dataclass(slots=True)
class ScoreLoadResult:
    run: ScoreRun
    header: bytearray
    next_sequence: int
    serial: int
    post_processed: int


def load_score(
    tokens: tuple[CommandRecord, ...],
    options: ScoreLoadOptions | None = None,
) -> ScoreLoadResult:
    """按上游顺序构造 owner、BPM、时间轴、音符并运行指定阶段。"""
    options = options or ScoreLoadOptions()
    mode = options.mode
    mirror = options.mirror
    serial_base = options.serial_base
    path = options.path
    if type(mode) is not int or not 0 <= mode <= UINT32_MASK:
        raise ValueError("加载模式必须是 uint32 整数")
    if type(mirror) is not bool:
        raise TypeError("必须显式给出镜像开关")
    if type(serial_base) is not int or not 0 <= serial_base <= UINT32_MASK:
        raise ValueError("joint 序列号初值必须是 uint32 整数")
    if not isinstance(path, (bytes, bytearray, memoryview)):
        raise TypeError("谱面路径必须是字节串")
    owner = blob(int(LAYOUT["owner"]["size"]))
    strings: dict[int, bytes] = {}
    apply_stores(owner, STORES["ownerConstructor"])
    initialize_header(owner, strings)
    set_i32(owner, 0, mode)
    strings[PATH_STRING_OFFSET] = bytes(path)
    sequence = read_header_pass(owner, strings, tokens)
    header = clone_view(owner)
    bpm = prepare_bpm(owner, tokens, sequence, mode)
    run = ScoreRun(
        mirror=mirror,
        serial=serial_base,
        counter=0,
        diagnostics=[],
        resolution=0,
        bpm=bpm.records,
        timeline=ScoreTimeline(bpm=bpm.records),
        notes=Vec(),
        lines=[Vec(), Vec(), Vec(), Vec()],
        clock_lines=Vec(),
        owner=owner,
        strings=strings,
    )
    post_processed = 0

    def result() -> ScoreLoadResult:
        return ScoreLoadResult(
            run=run,
            header=header,
            next_sequence=sequence,
            serial=run.serial,
            post_processed=post_processed,
        )

    if bpm.skipped:
        return result()
    sequence = bpm.next_sequence
    run.resolution = u32(owner, K["resolutionOffset"])
    for record in tokens:
        category = command_category(record.id)
        accepted = False
        if category == 1:
            accepted = produce_timeline(run, record, sequence)
        elif category == 2:
            accepted = produce_note(run, record, sequence)
        elif category == 3:
            index = (record.id - K["categoryThreeFirstId"]) & UINT32_MASK
            if index < K["categoryThreeSlots"]:
                set_i32(
                    owner,
                    K["categoryThreeOffset"] + index * 4,
                    read_integer(record, 1),
                )
                accepted = True
        if accepted:
            sequence = (sequence + 1) & UINT32_MASK
    calls = (
        POST_PROCESS_STEP_COUNT if options.post_calls is None else options.post_calls
    )
    if type(calls) is not int or not 0 <= calls <= POST_PROCESS_STEP_COUNT:
        raise ValueError("后处理步骤数超出范围")
    while post_processed < calls:
        POST_PROCESS_STEPS[post_processed](run)
        post_processed += 1
    return result()


__all__ = [
    "POST_PROCESS_STEP_COUNT",
    "ScoreLoadOptions",
    "ScoreLoadResult",
    "load_score",
]
