"""``lxchu/1`` 时间轴、音符对象与自动播放前置事件。

本模块把正文 DSL 转成与渲染无关的纯域事件。所有位置保留原始 tick，同时提供
按 BPM 事件确定性换算的毫秒时间；不依赖前序帧，可供任意时间点 seek。
"""

from __future__ import annotations

import re
import struct
from enum import Enum
from typing import TYPE_CHECKING, NoReturn
from dataclasses import field, replace, dataclass
from collections.abc import Callable

from .lxchu import LxchuLine, LxchuDocument, LxchuFormatError

if TYPE_CHECKING:
    from .c2s.bridge import C2sScoreBinding

RESOLUTION = 384
_METER_RE = re.compile(r"^(-?\d+)/(-?\d+)$")
_RANGE_RE = re.compile(r"^(\d+)\.\.(\d+)$")
_HEIGHT_RE = re.compile(r"^h(-?)(\d+)(?:\.(\d))?$")
_LANES_RE = re.compile(r"^(-?\d+)(?:-(-?\d+))?$")
_MAX_INT32 = 0x7FFF_FFFF
_TICK_UNIT = 0.0026041667442768812


def _f32(value: float) -> float:
    """按上游 binary32 舍入点执行 ``Math.fround``。"""
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _bpm_delta_ms(
    previous_tick: int,
    tick: int,
    bpm: float,
    elapsed_ms: float,
) -> float:
    """复刻 ``accumulateBpmTimes`` 的 position→delta→毫秒舍入序列。"""
    import math

    beat_scale = _f32(4.0)
    previous = _f32(_f32(_f32(previous_tick) * beat_scale) * _TICK_UNIT)
    position = _f32(_f32(_f32(tick) * beat_scale) * _TICK_UNIT)
    delta = _f32(_f32(_f32(position - previous) * _f32(384.0)) + _f32(0.5))
    delta = _f32(math.floor(delta) * _TICK_UNIT)
    major = _f32(math.floor(_f32(delta * _f32(0.25))) * _f32(4.0))
    delta = _f32(major + _f32(delta - major))
    return _f32(_f32(_f32(delta * _f32(60_000.0)) / bpm) + elapsed_ms)


_EX_EFFECTS = frozenset(
    {"up", "down", "center", "rcircle", "lcircle", "rside", "lside", "both"}
)
_AIR_COLORS = frozenset({"default", "green", "pink"})
_AIR_DIRECTIONS = frozenset(
    {"up", "upright", "upleft", "down", "downright", "downleft"}
)
_MIRRORED_AIR_DIRECTIONS = {
    "up": "up",
    "upright": "upleft",
    "upleft": "upright",
    "down": "down",
    "downright": "downleft",
    "downleft": "downright",
}
_CRUSH_COLORS = frozenset(
    {
        "default",
        "red",
        "orange",
        "yellow",
        "lime",
        "green",
        "aqua",
        "cyan",
        "darkgreen",
        "blue",
        "purple",
        "violet",
        "pink",
        "gray",
        "black",
        "none",
    }
)
_TIMELINE_NAMES = frozenset({"bpm", "beat", "speed", "scroll"})
_OBJECT_NAMES = frozenset({"tap", "flick", "mine", "hold", "slide", "crush", "sla"})


class LxchuObjectKind(str, Enum):
    """正文对象类型。"""

    TAP = "tap"
    FLICK = "flick"
    MINE = "mine"
    HOLD = "hold"
    SLIDE = "slide"
    CRUSH = "crush"
    SLA = "sla"


@dataclass(frozen=True, slots=True)
class LxchuBpmEvent:
    """BPM 变更。"""

    tick: int
    bpm: float


@dataclass(frozen=True, slots=True)
class LxchuMeterEvent:
    """拍号变更；仅影响视觉分区，不改变 tick→毫秒。"""

    tick: int
    upper: int
    lower: int


@dataclass(frozen=True, slots=True)
class LxchuSpeedEvent:
    """分层 note speed 变更。"""

    start_tick: int
    end_tick: int
    value: float
    layer: int


@dataclass(frozen=True, slots=True)
class LxchuScrollEvent:
    """scroll 变更。"""

    start_tick: int
    end_tick: int
    value: float


LxchuTimelineEvent = (
    LxchuBpmEvent | LxchuMeterEvent | LxchuSpeedEvent | LxchuScrollEvent
)


@dataclass(frozen=True, slots=True)
class LxchuTimeline:
    """一张谱面的确定性时间轴。"""

    bpms: tuple[LxchuBpmEvent, ...]
    meters: tuple[LxchuMeterEvent, ...]
    speeds: tuple[LxchuSpeedEvent, ...]
    scrolls: tuple[LxchuScrollEvent, ...]
    # C2S raw score 可按规范 tick 精确复原上游 binary32 时间；lxchu 输入保持 None。
    time_lookup: Callable[[int], float] | None = field(
        default=None,
        compare=False,
        repr=False,
    )
    # C2S postProcess ``lines[2]`` 的小节线原始位置；lxchu 输入继续按 meters 展开。
    canonical_barline_ticks: tuple[int, ...] | None = field(
        default=None,
        compare=False,
        repr=False,
    )

    def ms_at_tick(self, tick: int) -> float:
        """按 BPM 事件累计 tick 对应的毫秒时间。

        每个 measure 固定 384 tick、4 beat，故 tick 的 beat 长度为
        ``tick / 96``。没有 BPM 事件时沿用参考实现的零时间口径。
        """
        if tick < 0:
            raise ValueError("tick 不能为负")
        if self.time_lookup is not None:
            return _f32(self.time_lookup(tick))
        if not self.bpms:
            return 0.0
        first = self.bpms[0]
        if tick < first.tick:
            return 0.0
        current_bpm = _f32(first.bpm)
        previous_tick = first.tick
        elapsed_ms = _f32(0.0)
        for event in self.bpms[1:]:
            if event.tick > tick:
                break
            elapsed_ms = _bpm_delta_ms(
                previous_tick,
                event.tick,
                current_bpm,
                elapsed_ms,
            )
            previous_tick = event.tick
            current_bpm = _f32(event.bpm)
        return _bpm_delta_ms(
            previous_tick,
            tick,
            current_bpm,
            elapsed_ms,
        )

    def seconds_at_tick(self, tick: int) -> float:
        """tick 对应的秒数。"""
        return self.ms_at_tick(tick) / 1000.0


@dataclass(frozen=True, slots=True)
class LxchuSegment:
    """Slide/Crush/AIR-SLIDE 的一段。"""

    start_tick: int
    end_tick: int
    lane: int
    width: int
    height_tenths: int
    shown: bool


@dataclass(frozen=True, slots=True)
class LxchuAir:
    """单一 AIR 判定点。"""

    direction: str
    color: str = "default"


@dataclass(frozen=True, slots=True)
class LxchuAirHold:
    """AIR-HOLD 的一段。"""

    start_tick: int
    end_tick: int
    shown: bool
    color: str = "default"


@dataclass(frozen=True, slots=True)
class LxchuAirSlide:
    """AIR-SLIDE 及其分段。"""

    height_tenths: int
    color: str
    segments: tuple[LxchuSegment, ...]


LxchuAttachment = LxchuAir | LxchuAirHold | LxchuAirSlide


@dataclass(frozen=True, slots=True)
class LxchuNote:
    """一个正文对象及其挂接。"""

    kind: LxchuObjectKind
    start_tick: int
    end_tick: int
    lane: int
    width: int
    # 主对象自身的尾 tick；``end_tick`` 在挂接 AIR 后可能扩展到整条对象链。
    body_end_tick: int | None = None
    ex_effect: str | None = None
    sla_count: int | None = None
    crush_height_tenths: int | None = None
    crush_color: str | None = None
    crush_every: int = 0
    segments: tuple[LxchuSegment, ...] = ()
    attachments: tuple[LxchuAttachment, ...] = ()
    # bindScore 收紧后的头判定窗口；None 表示没有 judge config，沿用纯 threshold。
    judge_early: float | None = None
    judge_late: float | None = None


@dataclass(frozen=True, slots=True)
class LxchuAirModelEvent:
    """lifecycle bake 观测到的 AIR 部件显隐状态。"""

    time_seconds: float
    note: int
    part: int
    shown: bool


@dataclass(frozen=True, slots=True)
class LxchuAirBandEvent:
    """lifecycle bake 观测到的 AIR band 模式变更。"""

    time_seconds: float
    note: int
    mode: int


@dataclass(frozen=True, slots=True)
class LxchuBandEvent:
    """HOLD/SLIDE 主 band 的状态变更。"""

    time_seconds: float
    note: int
    state: int


@dataclass(frozen=True, slots=True)
class LxchuSlideEvent:
    """SLIDE band 的状态变更。"""

    time_seconds: float
    note: int
    mode: int


@dataclass(frozen=True, slots=True)
class LxchuScore:
    """文档、时间轴、对象与可选 bake 观测事件的组合。

    当前 ``lxchu/1`` 正文不直接携带 ``airmodel``/``airband``；这两列由生命周期
    bake 生成。离线器尚未重放完整生命周期时保持为空，AIR 渲染必须显式失败。
    """

    document: LxchuDocument
    timeline: LxchuTimeline
    notes: tuple[LxchuNote, ...]
    air_model_events: tuple[LxchuAirModelEvent, ...] = ()
    air_band_events: tuple[LxchuAirBandEvent, ...] = ()
    band_events: tuple[LxchuBandEvent, ...] = ()
    slide_events: tuple[LxchuSlideEvent, ...] = ()
    # C2S 完整 raw score / canonical 绑定；lxchu/1 不设置，继续走原有纯领域路径。
    c2s: "C2sScoreBinding | None" = field(
        default=None,
        compare=False,
        repr=False,
    )


def region_key_at(
    notes: tuple[LxchuNote, ...],
    tick: float,
    lane: int,
    width: int,
) -> int:
    """返回覆盖给定位置与 lane span 的最高 SLA region key。

    对应 ``bandFrame.ts::regionKeyAt``。``lxchu/1`` 的 region 就是 SLA 对象，
    其 ``sla_count`` 同时是占用区域 key。上游在 beat 坐标上加半个 tick 的容差，
    让恰好落在 region 起点的音符仍被包含。
    """
    if not (float("-inf") < tick < float("inf")):
        raise ValueError("region 查询 tick 必须是有限数")
    if type(lane) is not int or not 1 <= width <= 16:
        raise ValueError("region 查询 lane/width 不合法")

    position = tick + 0.5
    key = 0
    for note in notes:
        if note.kind is not LxchuObjectKind.SLA:
            continue
        candidate = note.sla_count or 0
        if key >= candidate:
            continue
        if position < note.start_tick or position >= note.end_tick:
            continue
        if lane < note.lane:
            continue
        if lane + width <= note.lane + note.width:
            key = candidate
    return key


def timeline_integral_ms(
    timeline: LxchuTimeline,
    key: int,
    from_ms: float,
    to_ms: float,
) -> float:
    """复刻 ``timing.ts::timelineIntegral`` 的 binary32 累加顺序。

    ``speed`` 和 ``speed:<layer>`` 都按 layer 进入 SFL 时间积分；``scroll`` 是
    depth 采样倍率，不在这里积分。没有对应 speed 行或反向查询时返回舍入后的
    ``to``。
    """
    if type(key) is not int or key < 0:
        raise ValueError("timeline key 必须是非负整数")
    start_bound = _f32(from_ms)
    end_bound = _f32(to_ms)
    if not (
        float("-inf") < start_bound < float("inf")
        and float("-inf") < end_bound < float("inf")
    ):
        raise ValueError("timeline integral 边界必须是有限数")
    if start_bound > end_bound:
        return end_bound

    rows = tuple(event for event in timeline.speeds if event.layer == key)
    if not rows:
        return end_bound

    accumulated = end_bound
    for event in rows:
        event_start = _f32(timeline.ms_at_tick(event.start_tick))
        if event_start >= end_bound:
            break
        event_end = _f32(timeline.ms_at_tick(event.end_tick))
        if start_bound >= event_end:
            continue
        overlap_start = max(event_start, start_bound)
        overlap_end = min(event_end, end_bound)
        if overlap_start > overlap_end:
            continue
        accumulated = _f32(
            _f32(_f32(overlap_end - overlap_start) * _f32(event.value - 1.0))
            + accumulated
        )
    return accumulated


def effective_time_ms(
    timeline: LxchuTimeline,
    key: int,
    note_ms: float,
    now_ms: float,
) -> float:
    """把未来音符时间按 key 对应的 speed 行重新积分。"""
    return timeline_integral_ms(timeline, key, now_ms, note_ms)


def scroll_at(timeline: LxchuTimeline, time_ms: float) -> float:
    """返回指定毫秒的 DCM scroll 倍率；无覆盖行或零值回退 1。"""
    query = _f32(_f32(time_ms) + _f32(1.0))
    for event in timeline.scrolls:
        start_ms = _f32(timeline.ms_at_tick(event.start_tick))
        if start_ms > query:
            break
        end_ms = _f32(timeline.ms_at_tick(event.end_tick))
        if query >= end_ms:
            continue
        if event.value != 0:
            return _f32(event.value)
    return 1.0


def is_speed_stop_at(timeline: LxchuTimeline, time_ms: float) -> bool:
    """上游 tutorial ``stopAt``：key 0 speed 行在查询时刻处于 0 倍速。"""
    target = _f32(time_ms)
    for event in timeline.speeds:
        if event.layer != 0:
            continue
        start_ms = _f32(timeline.ms_at_tick(event.start_tick))
        if not start_ms < target:
            return False
        end_ms = _f32(timeline.ms_at_tick(event.end_tick))
        if target >= end_ms:
            continue
        if _f32(event.value) == 0:
            return True
    return False


def chart_last_tick(score: LxchuScore) -> int:
    """规范表最后一个事件的 tick，供小节网格生成终点。"""
    binding = getattr(score, "c2s", None)
    if binding is not None and binding.last_event is not None:
        from .c2s.bridge import position_tick

        return position_tick(binding.last_event)
    candidates = [note.end_tick for note in score.notes]
    candidates.extend(event.tick for event in score.timeline.bpms)
    candidates.extend(event.tick for event in score.timeline.meters)
    candidates.extend(event.end_tick for event in score.timeline.speeds)
    candidates.extend(event.end_tick for event in score.timeline.scrolls)
    return max(candidates, default=0)


def barline_ticks(timeline: LxchuTimeline, last_tick: int) -> tuple[int, ...]:
    """按 ``beat`` 拍号把 MET 事件展开为实际小节线 tick。

    对应落雪 ``postProcess.ts::buildLines`` 的 ``lines[2]``：同一位置重复的拍号
    取最后声明；缺少 tick 0 声明时补默认 4/4；末尾补到最后一个完整 measure 之后。
    """
    if last_tick < 0:
        raise ValueError("last_tick 不能为负")
    if timeline.canonical_barline_ticks is not None:
        return timeline.canonical_barline_ticks
    deduped: list[LxchuMeterEvent] = []
    for event in sorted(timeline.meters, key=lambda item: item.tick):
        if deduped and deduped[-1].tick == event.tick:
            deduped[-1] = event
        else:
            deduped.append(event)
    if not deduped or deduped[0].tick != 0:
        deduped.insert(0, LxchuMeterEvent(tick=0, upper=4, lower=4))
    end_tick = (last_tick // RESOLUTION + 1) * RESOLUTION + 1
    ticks: list[int] = []
    for index, meter in enumerate(deduped):
        next_tick = deduped[index + 1].tick if index + 1 < len(deduped) else end_tick
        ticks.append(meter.tick)
        if meter.upper == 0 or meter.lower == 0:
            break
        step = (meter.upper * RESOLUTION) // meter.lower
        if step <= 0:
            break
        tick = meter.tick + step
        while tick < next_tick:
            ticks.append(tick)
            tick += step
    return tuple(ticks)


def timeline_frames_at(timeline: LxchuTimeline, now_ms: float) -> float:
    """返回 key 0 的绝对 60 Hz 动画时钟，包含上游 216000 origin。"""
    position = timeline_integral_ms(timeline, 0, 0.0, now_ms)
    return _f32(_f32(position * _f32(0.06)) + 216_000.0)


class _Cursor:
    def __init__(self, line: LxchuLine):
        self.line = line
        self.at = 1

    @property
    def name(self) -> str:
        return self.line.name

    def fail(self, message: str) -> NoReturn:
        raise LxchuFormatError(f"line {self.line.number}: {message}")

    def peek(self) -> str | None:
        if self.at >= len(self.line.words):
            return None
        return self.line.words[self.at]

    def next(self, what: str) -> str:
        word = self.peek()
        if word is None:
            self.fail(f"缺少 {what}")
        self.at += 1
        return word

    def end(self) -> None:
        word = self.peek()
        if word is not None:
            self.fail(f"多余参数 {word!r}")

    def tick(self, what: str) -> int:
        text = self.next(what)
        if not text.isdigit():
            self.fail(f"{text!r} 不是 tick")
        tick = int(text)
        if tick // RESOLUTION > _MAX_INT32:
            self.fail(f"tick {text} 越界")
        return tick

    def until(self, start_tick: int, what: str) -> int:
        tick = self.tick(what)
        if tick < start_tick:
            self.fail(f"结束 tick {tick} 早于起点 {start_tick}")
        if start_tick % RESOLUTION + (tick - start_tick) > _MAX_INT32:
            self.fail(f"span {start_tick}..{tick} 过长")
        return tick

    def range(self) -> tuple[int, int]:
        text = self.next("tick 范围")
        match = _RANGE_RE.fullmatch(text)
        if not match:
            self.fail(f"{text!r} 不是 tick 范围")
        start = int(match.group(1))
        end = int(match.group(2))
        if end < start:
            self.fail(f"结束 tick {end} 早于起点 {start}")
        return start, end

    def integer(self, what: str) -> int:
        text = self.next(what)
        if not re.fullmatch(r"-?\d+", text):
            self.fail(f"{text!r} 不是整数")
        value = int(text)
        if value < -_MAX_INT32 - 1 or value > _MAX_INT32:
            self.fail(f"{text!r} 不是 32 位整数")
        return value

    def decimal(self, what: str) -> float:
        text = self.next(what)
        if not re.fullmatch(r"-?\d+(?:\.\d+)?", text):
            self.fail(f"{text!r} 不是小数")
        try:
            value = _f32(float(text))
        except (OverflowError, struct.error):
            self.fail(f"{text!r} 超出范围")
        if not float("-inf") < value < float("inf"):
            self.fail(f"{text!r} 超出范围")
        return value

    def lanes(self) -> tuple[int, int]:
        text = self.next("lane 范围")
        match = _LANES_RE.fullmatch(text)
        if not match:
            self.fail(f"{text!r} 不是 lane 范围")
        lane = int(match.group(1))
        end = int(match.group(2)) if match.group(2) is not None else lane
        width = end - lane + 1
        if lane < -_MAX_INT32 - 1 or lane > _MAX_INT32:
            self.fail(f"{text!r} 不是 1 到 16 lane")
        if width < 1 or width > 16:
            self.fail("lane 宽度必须在 1..16")
        return lane, width

    def height(self) -> int:
        text = self.next("高度")
        match = _HEIGHT_RE.fullmatch(text)
        if not match:
            self.fail(f"{text!r} 不是高度")
        tenths = int(match.group(2)) * 10 + int(match.group(3) or 0)
        if tenths > _MAX_INT32:
            self.fail(f"{text!r} 不是高度")
        return -tenths if match.group(1) else tenths

    def word(self, allowed: frozenset[str], what: str, value: str | None = None) -> str:
        word = value if value is not None else self.next(what)
        if word not in allowed:
            self.fail(f"{word!r} 不是 {what}")
        return word

    def arrow(self) -> bool:
        word = self.next("箭头")
        if word not in {"->", "~>"}:
            self.fail(f"未知箭头 {word!r}")
        return word == "->"


def _is_arrow(word: str | None) -> bool:
    return word in {"->", "~>"}


def _ex_effect(cursor: _Cursor) -> str | None:
    if cursor.peek() != "ex":
        return None
    cursor.next("ex")
    return cursor.word(_EX_EFFECTS, "EX 效果")


def _timeline_event(line: LxchuLine) -> LxchuTimelineEvent:
    cursor = _Cursor(line)
    if cursor.name == "bpm":
        tick = cursor.tick("BPM tick")
        bpm = cursor.decimal("BPM")
        cursor.end()
        if bpm <= 0:
            cursor.fail("BPM 必须大于零")
        return LxchuBpmEvent(tick=tick, bpm=bpm)
    if cursor.name == "beat":
        tick = cursor.tick("拍号 tick")
        text = cursor.next("拍号")
        cursor.end()
        match = _METER_RE.fullmatch(text)
        if not match:
            cursor.fail(f"{text!r} 不是拍号")
        return LxchuMeterEvent(
            tick=tick,
            upper=int(match.group(1)),
            lower=int(match.group(2)),
        )
    if cursor.name == "scroll":
        start, end = cursor.range()
        value = cursor.decimal("scroll")
        cursor.end()
        return LxchuScrollEvent(start_tick=start, end_tick=end, value=value)
    if cursor.name.startswith("speed:"):
        layer_text = cursor.name.removeprefix("speed:")
        if not re.fullmatch(r"-?\d+", layer_text):
            cursor.fail("speed layer 不是整数")
        start, end = cursor.range()
        value = cursor.decimal("speed")
        cursor.end()
        return LxchuSpeedEvent(
            start_tick=start,
            end_tick=end,
            value=value,
            layer=int(layer_text),
        )
    if cursor.name == "speed":
        start, end = cursor.range()
        value = cursor.decimal("speed")
        cursor.end()
        return LxchuSpeedEvent(
            start_tick=start,
            end_tick=end,
            value=value,
            layer=0,
        )
    cursor.fail(f"未知时间轴命令 {cursor.name!r}")


def _parse_note(line: LxchuLine) -> LxchuNote:
    cursor = _Cursor(line)
    kind = LxchuObjectKind(cursor.name)
    if kind in {LxchuObjectKind.TAP, LxchuObjectKind.FLICK, LxchuObjectKind.MINE}:
        tick = cursor.tick("对象 tick")
        lane, width = cursor.lanes()
        ex = _ex_effect(cursor) if kind is LxchuObjectKind.TAP else None
        cursor.end()
        return LxchuNote(
            kind=kind,
            start_tick=tick,
            end_tick=tick,
            lane=lane,
            width=width,
            body_end_tick=tick,
            ex_effect=ex,
        )
    if kind in {LxchuObjectKind.HOLD, LxchuObjectKind.SLA}:
        start, end = cursor.range()
        lane, width = cursor.lanes()
        if kind is LxchuObjectKind.HOLD:
            ex = _ex_effect(cursor)
            cursor.end()
            return LxchuNote(
                kind=kind,
                start_tick=start,
                end_tick=end,
                lane=lane,
                width=width,
                body_end_tick=end,
                ex_effect=ex,
            )
        count = cursor.integer("SLA count")
        cursor.end()
        return LxchuNote(
            kind=kind,
            start_tick=start,
            end_tick=end,
            lane=lane,
            width=width,
            body_end_tick=end,
            sla_count=count,
        )
    if kind is LxchuObjectKind.SLIDE:
        start = cursor.tick("Slide 起点")
        lane, width = cursor.lanes()
        ex = _ex_effect(cursor)
        segments: list[LxchuSegment] = []
        tail = start
        while cursor.peek() is not None:
            shown = cursor.arrow()
            end = cursor.until(tail, "Slide 终点")
            segment_lane, segment_width = cursor.lanes()
            segments.append(
                LxchuSegment(
                    start_tick=tail,
                    end_tick=end,
                    lane=segment_lane,
                    width=segment_width,
                    height_tenths=0,
                    shown=shown,
                )
            )
            tail = end
        if not segments:
            cursor.fail("Slide 至少需要一段")
        return LxchuNote(
            kind=kind,
            start_tick=start,
            end_tick=tail,
            lane=lane,
            width=width,
            body_end_tick=tail,
            ex_effect=ex,
            segments=tuple(segments),
        )

    start = cursor.tick("Crush 起点")
    lane, width = cursor.lanes()
    height = cursor.height()
    word = cursor.next("Crush 箭头")
    every = 0
    if word == "every":
        every = cursor.integer("Crush 间隔")
        word = cursor.next("Crush 箭头")
    color = "default"
    if not _is_arrow(word):
        color = cursor.word(_CRUSH_COLORS, "Crush 颜色", word)
        word = cursor.next("Crush 箭头")
    crush_segments: list[LxchuSegment] = []
    tail = start
    while True:
        if word != "->":
            cursor.fail("Crush 只能使用 ->")
        end = cursor.until(tail, "Crush 终点")
        segment_lane, segment_width = cursor.lanes()
        segment_height = cursor.height()
        crush_segments.append(
            LxchuSegment(
                start_tick=tail,
                end_tick=end,
                lane=segment_lane,
                width=segment_width,
                height_tenths=segment_height,
                shown=True,
            )
        )
        tail = end
        next_word = cursor.peek()
        if next_word is None:
            break
        word = cursor.next("Crush 箭头")
    return LxchuNote(
        kind=kind,
        start_tick=start,
        end_tick=tail,
        lane=lane,
        width=width,
        body_end_tick=tail,
        crush_height_tenths=height,
        crush_color=color,
        crush_every=every,
        segments=tuple(crush_segments),
    )


def _attach(note: LxchuNote, lines: list[LxchuLine]) -> LxchuNote:
    attachments: list[LxchuAttachment] = []
    tail = note.end_tick
    family: str | None = None
    for line in lines:
        cursor = _Cursor(line)
        if cursor.name.startswith("x-"):
            continue
        if family is not None and not (
            family == "airhold" and cursor.name == "airhold"
        ):
            cursor.fail("一个对象只能挂一组 AIR/AIR-HOLD/AIR-SLIDE")
        if cursor.name == "air":
            direction = cursor.word(_AIR_DIRECTIONS, "AIR 方向")
            color = (
                cursor.word(_AIR_COLORS, "AIR 颜色")
                if cursor.peek() is not None
                else "default"
            )
            cursor.end()
            attachments.append(LxchuAir(direction=direction, color=color))
        elif cursor.name == "airhold":
            first = family is None
            word = cursor.next("AIR-HOLD 箭头")
            color = "default"
            if not _is_arrow(word):
                if not first:
                    cursor.fail("只有第一段 AIR-HOLD 能写颜色")
                color = cursor.word(_AIR_COLORS, "AIR-HOLD 颜色", word)
                word = cursor.next("AIR-HOLD 箭头")
            if word not in {"->", "~>"}:
                cursor.fail(f"未知 AIR-HOLD 箭头 {word!r}")
            end = cursor.until(tail, "AIR-HOLD 终点")
            cursor.end()
            attachments.append(
                LxchuAirHold(
                    start_tick=tail,
                    end_tick=end,
                    shown=word == "->",
                    color=color if first else "default",
                )
            )
            tail = end
        elif cursor.name == "airslide":
            height = cursor.height()
            word = cursor.next("AIR-SLIDE 箭头")
            color = "default"
            if not _is_arrow(word):
                color = cursor.word(_AIR_COLORS, "AIR-SLIDE 颜色", word)
                word = cursor.next("AIR-SLIDE 箭头")
            segments: list[LxchuSegment] = []
            while True:
                if word not in {"->", "~>"}:
                    cursor.fail(f"未知 AIR-SLIDE 箭头 {word!r}")
                end = cursor.until(tail, "AIR-SLIDE 终点")
                lane, width = cursor.lanes()
                segment_height = cursor.height()
                segments.append(
                    LxchuSegment(
                        start_tick=tail,
                        end_tick=end,
                        lane=lane,
                        width=width,
                        height_tenths=segment_height,
                        shown=word == "->",
                    )
                )
                tail = end
                if cursor.peek() is None:
                    break
                word = cursor.next("AIR-SLIDE 箭头")
            attachments.append(LxchuAirSlide(height, color, tuple(segments)))
        else:
            cursor.fail(f"未知挂接 {cursor.name!r}")
        family = cursor.name
    return replace(note, end_tick=tail, attachments=tuple(attachments))


def _mirror_note(note: LxchuNote) -> LxchuNote:
    """按 C2S ``mirrorBase=16`` 镜像主对象、滑条段与 AIR 方向。"""
    attachments: list[LxchuAttachment] = []
    for attachment in note.attachments:
        if isinstance(attachment, LxchuAir):
            attachments.append(
                replace(
                    attachment,
                    direction=_MIRRORED_AIR_DIRECTIONS[attachment.direction],
                )
            )
        else:
            attachments.append(attachment)
    return replace(
        note,
        lane=16 - note.width - note.lane,
        segments=tuple(
            replace(segment, lane=16 - segment.width - segment.lane)
            for segment in note.segments
        ),
        attachments=tuple(attachments),
    )


def parse_lxchu_score(
    document: LxchuDocument,
    *,
    mirror: bool = False,
) -> LxchuScore:
    """把已选难度的正文解析为时间轴和对象事件；镜像在绑定与烘焙前完成。"""
    timeline_lines: list[LxchuLine] = []
    object_lines: list[tuple[LxchuLine, list[LxchuLine]]] = []
    current: tuple[LxchuLine, list[LxchuLine]] | None = None
    extension = False
    for line in document.lines:
        if line.indent:
            if extension or line.name.startswith("x-"):
                continue
            if current is None:
                raise LxchuFormatError(f"line {line.number}: 挂接行上方没有对象")
            current[1].append(line)
            continue
        current = None
        extension = line.name.startswith("x-")
        if extension:
            continue
        if line.name in _TIMELINE_NAMES or line.name.startswith("speed:"):
            if object_lines:
                raise LxchuFormatError(f"line {line.number}: 时间轴必须位于对象之前")
            timeline_lines.append(line)
        elif line.name in _OBJECT_NAMES:
            current = (line, [])
            object_lines.append(current)
        else:
            raise LxchuFormatError(f"line {line.number}: 未知命令 {line.name!r}")

    bpms: list[LxchuBpmEvent] = []
    meters: list[LxchuMeterEvent] = []
    speeds: list[LxchuSpeedEvent] = []
    scrolls: list[LxchuScrollEvent] = []
    for line in timeline_lines:
        event = _timeline_event(line)
        if isinstance(event, LxchuBpmEvent):
            bpms.append(event)
        elif isinstance(event, LxchuMeterEvent):
            meters.append(event)
        elif isinstance(event, LxchuSpeedEvent):
            speeds.append(event)
        else:
            scrolls.append(event)
    timeline = LxchuTimeline(
        bpms=tuple(sorted(bpms, key=lambda item: item.tick)),
        meters=tuple(sorted(meters, key=lambda item: item.tick)),
        speeds=tuple(sorted(speeds, key=lambda item: item.start_tick)),
        scrolls=tuple(sorted(scrolls, key=lambda item: item.start_tick)),
    )
    notes = tuple(
        _mirror_note(note) if mirror else note
        for note in (
            _attach(_parse_note(line), attachments)
            for line, attachments in object_lines
        )
    )
    return LxchuScore(document=document, timeline=timeline, notes=notes)


__all__ = [
    "RESOLUTION",
    "LxchuAir",
    "LxchuAirBandEvent",
    "LxchuAirHold",
    "LxchuAirModelEvent",
    "LxchuAirSlide",
    "LxchuAttachment",
    "LxchuBandEvent",
    "LxchuBpmEvent",
    "LxchuMeterEvent",
    "LxchuNote",
    "LxchuObjectKind",
    "LxchuScore",
    "LxchuScrollEvent",
    "LxchuSegment",
    "LxchuSlideEvent",
    "LxchuSpeedEvent",
    "LxchuTimeline",
    "LxchuTimelineEvent",
    "barline_ticks",
    "chart_last_tick",
    "effective_time_ms",
    "is_speed_stop_at",
    "parse_lxchu_score",
    "region_key_at",
    "scroll_at",
    "timeline_frames_at",
    "timeline_integral_ms",
]
