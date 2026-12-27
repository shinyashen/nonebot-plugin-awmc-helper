"""中二 Notes 的自动/实时状态切换语义。

对应落雪 ``chart/play/noteStates.ts`` 及其依赖的 ``modelStates.ts``、
``bandAssembler.ts`` 与 ``visibility.ts``。自动播报直接回放 lifecycle
 bake 的观测列；实时播放期间只读取玩家追加的 model/band 事件和 judge 裁切，
关闭实时播放后完整恢复 recorded 状态。
"""

from __future__ import annotations

import math
from bisect import bisect_right
from typing import TYPE_CHECKING, Literal, Protocol
from dataclasses import field, dataclass
from collections.abc import Callable, Sequence

from .lxchu_events import (
    LxchuNote,
    LxchuScore,
    LxchuAirBandEvent,
    LxchuAirModelEvent,
)

if TYPE_CHECKING:
    from .lxchu_lifecycle import LxchuLifecycle

BAND_ENDED = 3
HIDDEN_BEFORE_FIRST = 0
STEPS_PER_SECOND = 120
STEP_SECONDS = 1.0 / STEPS_PER_SECOND

BandKind = Literal["band", "slide", "airband"]
LiveBandKind = Literal["slide", "airband"]

_GROUND_MAIN_PART = 0xFFF8
_GROUND_TAIL_PART = 0xFFF7
_SLIDE_JOINT_PART_BASE = 0xE000
_SLIDE_JOINT_PART_LIMIT = 0x1000


class ModelStates(Protocol):
    """模型部件与 AIR band 模式的只读状态视图。"""

    def has(self, record: int, part: int | None = None) -> bool: ...

    def shown_at(self, record: int, part: int, step: int) -> bool: ...

    def mode_at(self, record: int, step: int) -> int: ...


class BandStates(Protocol):
    """HOLD band 状态的只读视图。"""

    def has(self, record: int) -> bool: ...

    def state_at(self, record: int, step: int) -> int: ...


class LiveBandSink(Protocol):
    """接收实时或 recorded SLIDE/AIR band 事件的消费端。"""

    kind: LiveBandKind

    def append(self, record: int, time_seconds: float, state: int) -> None: ...

    def clear(self) -> None: ...


@dataclass(slots=True)
class LxchuJudgeVisibility:
    """每条记录的头部与挂接 AIR 的独立首次判定裁切时间（秒）。"""

    head: list[float]
    air: list[float]


@dataclass(frozen=True, slots=True)
class LxchuBandStateColumns:
    """``band``/``slide``/``airband`` 状态列的 Python 等价形式。"""

    time: tuple[float, ...]
    note: tuple[int, ...]
    state: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class LxchuJudgeVisibilityColumns:
    """judge 首次结果裁切所需的时间与归属列。"""

    time: tuple[float, ...]
    note: tuple[int, ...]
    phase: tuple[int, ...]
    part: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class LxchuPlayTimeline:
    """Note 状态控制器所需的最小时间轴适配层。"""

    score: LxchuScore
    judge: LxchuJudgeVisibilityColumns = field(
        default_factory=lambda: LxchuJudgeVisibilityColumns((), (), (), ())
    )

    @classmethod
    def from_lifecycle(
        cls,
        lifecycle: "LxchuLifecycle",
    ) -> "LxchuPlayTimeline":
        """从 ``LxchuLifecycle`` 的 bake 结果构造；不复制或重排任何事件。"""
        judgments = tuple(lifecycle.judgments)
        return cls(
            score=lifecycle.score,
            judge=LxchuJudgeVisibilityColumns(
                # bake 以 ``step * (1 / 120)`` 写事件，查询用
                # ``secondsForStep``；不能经过毫秒路径多做一次舍入。
                time=tuple(item.step * STEP_SECONDS for item in judgments),
                note=tuple(item.note_index for item in judgments),
                phase=tuple(int(item.phase) for item in judgments),
                part=tuple(int(item.part) for item in judgments),
            ),
        )


@dataclass(frozen=True, slots=True)
class LxchuNoteLayerLive:
    """供 Note/AIR runtime 消费的一组实时状态视图。"""

    model_states: ModelStates
    band_states: BandStates
    visibility: LxchuJudgeVisibility
    bands: "LiveBandSinkSet"


def band_columns_of(score: LxchuScore) -> LxchuBandStateColumns:
    """score 中 HOLD band 列的只读投影。"""
    events = score.band_events
    return LxchuBandStateColumns(
        time=tuple(event.time_seconds for event in events),
        note=tuple(event.note for event in events),
        state=tuple(event.state for event in events),
    )


def slide_columns_of(score: LxchuScore) -> LxchuBandStateColumns:
    """score 中 SLIDE band 列的只读投影。"""
    events = score.slide_events
    return LxchuBandStateColumns(
        time=tuple(event.time_seconds for event in events),
        note=tuple(event.note for event in events),
        state=tuple(event.mode for event in events),
    )


def air_band_columns_of(score: LxchuScore) -> LxchuBandStateColumns:
    """score 中 AIR band 列的只读投影。"""
    events = score.air_band_events
    return LxchuBandStateColumns(
        time=tuple(event.time_seconds for event in events),
        note=tuple(event.note for event in events),
        state=tuple(event.mode for event in events),
    )


def _is_ground_part(part: int) -> bool:
    return part in {_GROUND_MAIN_PART, _GROUND_TAIL_PART} or (
        _SLIDE_JOINT_PART_BASE
        <= part
        < _SLIDE_JOINT_PART_BASE + _SLIDE_JOINT_PART_LIMIT
    )


class RecordedModelStates:
    """``airmodel``/``airband`` 的 recorded 查询实现。"""

    def __init__(
        self,
        record_count: int,
        model_events: Sequence[LxchuAirModelEvent] = (),
        band_events: Sequence[LxchuAirBandEvent] = (),
    ) -> None:
        parts: dict[tuple[int, int], list[tuple[float, int]]] = {}
        records: set[int] = set()
        previous = -math.inf
        for index, event in enumerate(model_events):
            if not math.isfinite(event.time_seconds):
                raise ValueError(f"Model event {index} has a non-finite time")
            if event.time_seconds < previous:
                raise ValueError(f"Model event {index} is out of time order")
            previous = event.time_seconds
            if event.note < 0 or event.note >= record_count:
                raise ValueError(
                    f"Model event {index} names record {event.note} of {record_count}"
                )
            if not 0 <= event.part <= 0xFFFF:
                raise ValueError(f"Model event {index} has invalid part {event.part}")
            if event.shown not in (False, True):
                raise ValueError(f"Model event {index} has invalid state {event.shown}")
            shown = int(event.shown)
            parts.setdefault((event.note, event.part), []).append(
                (event.time_seconds, shown)
            )
            if not _is_ground_part(event.part):
                records.add(event.note)

        bands: dict[int, list[tuple[float, int]]] = {}
        previous = -math.inf
        for index, event in enumerate(band_events):
            if not math.isfinite(event.time_seconds):
                raise ValueError(f"Band event {index} has a non-finite time")
            if event.time_seconds < previous:
                raise ValueError(f"Band event {index} is out of time order")
            previous = event.time_seconds
            if event.note < 0 or event.note >= record_count:
                raise ValueError(
                    f"Band event {index} names record {event.note} of {record_count}"
                )
            if event.mode < 0 or event.mode > BAND_ENDED:
                raise ValueError(f"Band event {index} has invalid mode {event.mode}")
            bands.setdefault(event.note, []).append((event.time_seconds, event.mode))
        self._parts = {
            key: (
                tuple(value[0] for value in values),
                tuple(value[1] for value in values),
            )
            for key, values in parts.items()
        }
        self._records = records
        self._bands = {
            record: (
                tuple(value[0] for value in values),
                tuple(value[1] for value in values),
            )
            for record, values in bands.items()
        }

    def has(self, record: int, part: int | None = None) -> bool:
        if part is None:
            return record in self._records
        return (record, part) in self._parts

    def shown_at(self, record: int, part: int, step: int) -> bool:
        values = self._parts.get((record, part))
        if values is None:
            return False
        now = step / STEPS_PER_SECOND
        times, shown = values
        index = bisect_right(times, now) - 1
        return index >= 0 and shown[index] == 1

    def mode_at(self, record: int, step: int) -> int:
        values = self._bands.get(record)
        if values is None:
            return BAND_ENDED
        now = step / STEPS_PER_SECOND
        times, modes = values
        index = bisect_right(times, now) - 1
        return modes[index] if index >= 0 else BAND_ENDED


class RecordedBandStates:
    """``band`` 列的按记录查询实现。"""

    def __init__(
        self,
        columns: LxchuBandStateColumns,
        record_count: int,
    ) -> None:
        if not (len(columns.time) == len(columns.note) == len(columns.state)):
            raise ValueError(
                "Band columns must be parallel: "
                f"{len(columns.time)} times, {len(columns.note)} notes, "
                f"{len(columns.state)} states"
            )
        entries: list[list[tuple[float, int]]] = [[] for _ in range(record_count)]
        previous = -math.inf
        for index, (time, note, state) in enumerate(
            zip(columns.time, columns.note, columns.state, strict=True)
        ):
            if note < 0 or note >= record_count:
                raise ValueError(
                    f"Band event {index} names record {note} of {record_count}"
                )
            if time < previous:
                raise ValueError(f"Band event {index} is out of time order")
            previous = time
            entries[note].append((time, state))
        self._entries = tuple(
            (
                tuple(value[0] for value in values),
                tuple(value[1] for value in values),
            )
            for values in entries
        )
        self._count = record_count

    def has(self, record: int) -> bool:
        return 0 <= record < self._count and bool(self._entries[record][0])

    def state_at(self, record: int, step: int) -> int:
        if record < 0 or record >= self._count:
            return 0
        times, states = self._entries[record]
        index = bisect_right(times, step / STEPS_PER_SECOND) - 1
        return states[index] if index >= 0 else 0


def create_model_states(
    record_count: int,
    model_events: Sequence[LxchuAirModelEvent] = (),
    band_events: Sequence[LxchuAirBandEvent] = (),
) -> RecordedModelStates:
    """构造 ``modelStates`` 的 recorded 实现。"""
    return RecordedModelStates(record_count, model_events, band_events)


def create_band_states(
    columns: LxchuBandStateColumns,
    record_count: int,
) -> RecordedBandStates:
    """构造 ``bandStates`` 的 recorded 实现。"""
    return RecordedBandStates(columns, record_count)


def compute_judge_visibility(
    records: Sequence[LxchuNote],
    columns: LxchuJudgeVisibilityColumns,
) -> LxchuJudgeVisibility:
    """对应落雪 ``computeJudgeVisibility``：按事件归属独立裁切 head/AIR。"""
    if not (
        len(columns.time)
        == len(columns.note)
        == len(columns.phase)
        == len(columns.part)
    ):
        raise ValueError("Judge visibility columns must be parallel")
    head = [math.inf] * len(records)
    air = [math.inf] * len(records)
    for index, (time, record, phase, part) in enumerate(
        zip(
            columns.time,
            columns.note,
            columns.phase,
            columns.part,
            strict=True,
        )
    ):
        if record < 0 or record >= len(records):
            raise ValueError(f"Judge event {index} names record {record}")
        if not math.isfinite(time):
            raise ValueError(f"Judge event {index} has a non-finite time")
        if not 0 <= phase <= 2:
            raise ValueError(f"Judge event {index} has invalid phase {phase}")
        if not 0 <= part <= 2:
            raise ValueError(f"Judge event {index} has invalid part {part}")
        if part == 0 and records[record].attachments:
            raise ValueError(
                f"Judge attribution missing for record {record}; rebake the event list"
            )
        if phase != 0:
            continue
        target = air if part == 2 else head
        target[record] = min(target[record], time)
    return LxchuJudgeVisibility(head=head, air=air)


class _History:
    """单调追加的状态历史；同一 step 用后写覆盖，重复值不延长执行区间。"""

    __slots__ = ("steps", "values")

    def __init__(self) -> None:
        self.steps: list[int] = []
        self.values: list[int] = []

    def push(self, step: int, value: int) -> None:
        last = len(self.values) - 1
        if last >= 0 and self.values[last] == value:
            return
        if last >= 0 and self.steps[last] == step:
            self.values[last] = value
        else:
            self.steps.append(step)
            self.values.append(value)

    def at(self, step: int, before: int) -> int:
        index = bisect_right(self.steps, step) - 1
        return self.values[index] if index >= 0 else before


class _HistoryMap(dict[int, _History]):
    def history(self, key: int) -> _History:
        value = self.get(key)
        if value is None:
            value = _History()
            self[key] = value
        return value


@dataclass(frozen=True, slots=True)
class _BandLogEntry:
    kind: BandKind
    record: int
    step: int
    state: int


class LiveBandSinkSet(set[LiveBandSink]):
    """新 sink 加入时先回放当前事件，再进入集合。"""

    def __init__(self, replay: Callable[[LiveBandSink], None]) -> None:
        super().__init__()
        self._replay = replay

    def add(self, element: LiveBandSink) -> None:
        self._replay(element)
        super().add(element)


class _LiveModelStates:
    def __init__(self, owner: "LxchuPlayStates") -> None:
        self._owner = owner

    def has(self, record: int, part: int | None = None) -> bool:
        return self._owner.recorded_model_states.has(record, part)

    def shown_at(self, record: int, part: int, step: int) -> bool:
        if not self._owner.playing:
            return self._owner.recorded_model_states.shown_at(record, part, step)
        history = self._owner._models.get(record * 0x10000 + part)
        return history is not None and history.at(step, HIDDEN_BEFORE_FIRST) == 1

    def mode_at(self, record: int, step: int) -> int:
        if not self._owner.playing:
            return self._owner.recorded_model_states.mode_at(record, step)
        history = self._owner._air_bands.get(record)
        return history.at(step, BAND_ENDED) if history is not None else BAND_ENDED


class _LiveBandStates:
    def __init__(self, owner: "LxchuPlayStates") -> None:
        self._owner = owner

    def has(self, record: int) -> bool:
        return self._owner.recorded_band_states.has(record)

    def state_at(self, record: int, step: int) -> int:
        if not self._owner.playing:
            return self._owner.recorded_band_states.state_at(record, step)
        history = self._owner._hold_bands.get(record)
        return history.at(step, 0) if history is not None else 0


class LxchuPlayStates:
    """实时/自动 Note 状态控制器，接口对应落雪 ``createPlayStates`` 返回值。"""

    def __init__(self, timeline: LxchuPlayTimeline) -> None:
        self.timeline = timeline
        score = timeline.score
        record_count = len(score.notes)
        self.recorded_model_states = create_model_states(
            record_count,
            score.air_model_events,
            score.air_band_events,
        )
        self.recorded_band_states = create_band_states(
            band_columns_of(score),
            record_count,
        )
        self.recorded_visibility = compute_judge_visibility(
            score.notes,
            timeline.judge,
        )
        self._columns: tuple[
            tuple[Literal["slide", "airband"], LxchuBandStateColumns], ...
        ] = (
            ("slide", slide_columns_of(score)),
            ("airband", air_band_columns_of(score)),
        )
        self._playing = False
        self._models = _HistoryMap()
        self._hold_bands: dict[int, _History] = {}
        self._air_bands = _HistoryMap()
        self._visibility = LxchuJudgeVisibility(
            head=[math.inf] * record_count,
            air=[math.inf] * record_count,
        )
        self._band_log: list[_BandLogEntry] = []
        self._last_band: dict[int, int] = {}
        self._bands = LiveBandSinkSet(self._replay)
        self.live = LxchuNoteLayerLive(
            model_states=_LiveModelStates(self),
            band_states=_LiveBandStates(self),
            visibility=self._visibility,
            bands=self._bands,
        )
        self._reset()

    @property
    def playing(self) -> bool:
        return self._playing

    def _replay(self, sink: LiveBandSink) -> None:
        sink.clear()
        if not self._playing:
            for kind, column in self._columns:
                if kind != sink.kind:
                    continue
                for time, record, state in zip(
                    column.time,
                    column.note,
                    column.state,
                    strict=True,
                ):
                    sink.append(record, time, state)
            return
        for entry in self._band_log:
            if entry.kind == sink.kind:
                sink.append(
                    entry.record,
                    entry.step / STEPS_PER_SECOND,
                    entry.state,
                )

    def _reset(self) -> None:
        self._models.clear()
        self._hold_bands.clear()
        self._air_bands.clear()
        self._band_log.clear()
        self._last_band.clear()
        if self._playing:
            self._visibility.head[:] = [math.inf] * len(self._visibility.head)
            self._visibility.air[:] = [math.inf] * len(self._visibility.air)
        else:
            self._visibility.head[:] = self.recorded_visibility.head
            self._visibility.air[:] = self.recorded_visibility.air
        for sink in self._bands:
            self._replay(sink)

    def set_playing(self, value: bool) -> None:
        """切换玩家状态与 recorded 自动播放，均从空状态重建。"""
        self._playing = bool(value)
        self._reset()

    def model(self, record: int, part: int, step: int, shown: int) -> None:
        self._models.history(record * 0x10000 + part).push(step, shown)

    def band(
        self,
        kind: BandKind,
        record: int,
        step: int,
        state: int,
    ) -> None:
        if kind == "band":
            history = self._hold_bands.get(record)
            if history is None:
                history = self._hold_bands[record] = _History()
            history.push(step, state)
            return
        airband = kind == "airband"
        key = record * 2 + int(airband)
        if self._last_band.get(key) == state:
            return
        self._last_band[key] = state
        if airband:
            self._air_bands.history(record).push(step, state)
        self._band_log.append(
            _BandLogEntry(
                kind=kind,
                record=record,
                step=step,
                state=state,
            )
        )
        for sink in self._bands:
            if sink.kind == kind:
                sink.append(
                    record,
                    step / STEPS_PER_SECOND,
                    state,
                )

    def judged(self, record: int, air: bool, step: int) -> None:
        """按部件独立写入首次结果裁切时间。"""
        column = self._visibility.air if air else self._visibility.head
        column[record] = min(column[record], step / STEPS_PER_SECOND)


def create_play_states(timeline: LxchuPlayTimeline) -> LxchuPlayStates:
    """构造实时/自动可切换的 Note 状态控制器。"""
    return LxchuPlayStates(timeline)


__all__ = [
    "BAND_ENDED",
    "HIDDEN_BEFORE_FIRST",
    "STEPS_PER_SECOND",
    "STEP_SECONDS",
    "BandKind",
    "BandStates",
    "LiveBandKind",
    "LiveBandSink",
    "LiveBandSinkSet",
    "LxchuBandStateColumns",
    "LxchuJudgeVisibility",
    "LxchuJudgeVisibilityColumns",
    "LxchuNoteLayerLive",
    "LxchuPlayStates",
    "LxchuPlayTimeline",
    "ModelStates",
    "RecordedBandStates",
    "RecordedModelStates",
    "air_band_columns_of",
    "band_columns_of",
    "compute_judge_visibility",
    "create_band_states",
    "create_model_states",
    "create_play_states",
    "slide_columns_of",
]
