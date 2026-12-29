"""兼容上游 ``chart/parse/c2s/bpm.ts`` 的公开导入面。"""

from .score.bpm import (
    BPM_OFFSET,
    RECORD_BYTES,
    SEQUENCE_OFFSET,
    BpmPassResult,
    prepare_bpm,
    produce_bpm_record,
    accumulate_bpm_times,
)

__all__ = [
    "BPM_OFFSET",
    "RECORD_BYTES",
    "SEQUENCE_OFFSET",
    "BpmPassResult",
    "accumulate_bpm_times",
    "prepare_bpm",
    "produce_bpm_record",
]
