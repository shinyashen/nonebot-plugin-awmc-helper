"""中二谱面的 120 Hz 生命周期与任意 step 快照。

所有状态都由绝对 step 直接求得，不依赖上一帧。当前模块覆盖音符可见性、判定时刻和
自动播放 HUD 的累计值；精确判定窗口与相邻音符窗口收紧仍由后续 bind 层补足。
"""

from __future__ import annotations

from enum import Enum
from math import ceil
from bisect import bisect_right
from dataclasses import replace, dataclass

from .lxchu_events import (
    RESOLUTION,
    LxchuAir,
    LxchuNote,
    LxchuScore,
    LxchuAirHold,
    LxchuAirSlide,
    LxchuObjectKind,
    _f32,
)

STEPS_PER_SECOND = 120
ACTIVE_AFTER = 2
DEFAULT_SPEED_ROW = 28
DEFAULT_SPEED = 6.4
DEFAULT_PLAY_TIMING_ROW = 20
DEFAULT_JUDGE_TIMING_ROW = 20
DEFAULT_MUSIC_GAIN = 0.8
DEFAULT_SFX_GAIN = 0.6
DEFAULT_JUDGE_LEAD_MS = -1000.0 / STEPS_PER_SECOND
# 页面 AudioBuffer 两侧的内部余量；只用于 buffer/media 映射，绝不加到 chart step。
MUSIC_PADDING_SECONDS = 2.0

# depth=-550 的窗口下界：-550 = -65 - (frames × 1.5 × speed)。
_DEFAULT_APPROACH_MS = (550.0 - 65.0) / (1.5 * DEFAULT_SPEED) / 0.06


class LxchuJudgeComponent(str, Enum):
    """判定归属。"""

    NOTE = "note"
    AIR = "air"
    AIR_HOLD = "airhold"
    AIR_SLIDE = "airslide"


class LxchuJudgePart(int, Enum):
    """判定归属：主对象或挂接的 AIR 子对象。"""

    PRIMARY = 1
    SECONDARY = 2


@dataclass(frozen=True, slots=True)
class LxchuRenderSettings:
    """默认视频预览语义。"""

    speed_row: int = DEFAULT_SPEED_ROW
    speed: float = DEFAULT_SPEED
    play_timing_row: int = DEFAULT_PLAY_TIMING_ROW
    judge_timing_row: int = DEFAULT_JUDGE_TIMING_ROW
    music_gain: float = DEFAULT_MUSIC_GAIN
    sfx_gain: float = DEFAULT_SFX_GAIN
    approach_ms: float = _DEFAULT_APPROACH_MS
    judge_lead_ms: float = DEFAULT_JUDGE_LEAD_MS


@dataclass(frozen=True, slots=True)
class LxchuJudgment:
    """一次自动播放判定。"""

    step: int
    time_ms: float
    note_index: int
    component: LxchuJudgeComponent
    phase: int
    part: LxchuJudgePart = LxchuJudgePart.PRIMARY
    element: bool = False
    control: bool = False
    submitted: bool = True
    result: int = 4


@dataclass(frozen=True, slots=True)
class LxchuTimedNote:
    """原始对象绑定到绝对毫秒后的视图。"""

    index: int
    note: LxchuNote
    head_ms: float
    end_ms: float
    spawn_step: int
    end_step: int
    remove_step: int


@dataclass(frozen=True, slots=True)
class LxchuVisibleNote:
    """一个 step 上用于渲染的对象状态。"""

    index: int
    note: LxchuNote
    head_visible: bool
    tail_visible: bool
    band_state: int
    visible_segments: tuple[int, ...]
    air_state: int


@dataclass(frozen=True, slots=True)
class LxchuHudState:
    """HUD 在快照 step 的累计值。"""

    score: int
    combo: int
    gauge: float
    counts: tuple[int, int, int, int]
    judged: int
    total: int


@dataclass(frozen=True, slots=True)
class LxchuSnapshot:
    """任意 120 Hz step 的完整只读状态。"""

    step: int
    time_ms: float
    notes: tuple[LxchuVisibleNote, ...]
    hud: LxchuHudState


def step_for_ms(time_ms: float) -> int:
    """毫秒对应的 120 Hz step，复刻参考实现的边界修正。"""
    seconds = time_ms / 1000.0
    if not -float("inf") < seconds < float("inf") or seconds <= 0:
        return 0
    step = int(seconds * STEPS_PER_SECOND)
    if seconds < ms_for_step(step) / 1000.0:
        step -= 1
    if seconds >= ms_for_step(step + 1) / 1000.0:
        step += 1
    return max(0, step)


def ms_for_step(step: int) -> float:
    """120 Hz step 的规范时间。"""
    if step < 0:
        raise ValueError("step 不能为负")
    return step * 1000.0 / STEPS_PER_SECOND


def _spawn_step_for_ms(time_ms: float) -> int:
    """第一个进入 depth 窗口的 step；与事件时刻的 floor 语义不同。"""
    if time_ms <= 0:
        return 0
    return max(0, ceil(time_ms * STEPS_PER_SECOND / 1000.0 - 1e-9))


class LxchuLifecycle:
    """一张谱面的确定性生命周期。"""

    def __init__(
        self,
        score: LxchuScore,
        settings: LxchuRenderSettings | None = None,
    ):
        self.score = score
        self.settings = settings or LxchuRenderSettings()
        self.timed = tuple(
            self._timed_note(index, note) for index, note in enumerate(score.notes)
        )
        judgments = self._judgments()
        judgments.sort(
            key=lambda item: (
                item.step,
                item.note_index,
                item.part.value,
                item.phase,
                item.control,
                item.element,
                not item.submitted,
            )
        )
        self.judgments = tuple(judgments)
        head_steps: dict[int, int] = {}
        remove_steps: dict[int, int] = {}
        for item in judgments:
            remove_steps[item.note_index] = max(
                remove_steps.get(item.note_index, -1),
                item.step + 1,
            )
            if item.phase == 0:
                head_steps[item.note_index] = min(
                    head_steps.get(item.note_index, item.step),
                    item.step,
                )
        self._head_steps = head_steps
        self.timed = tuple(
            replace(
                timed,
                remove_step=remove_steps.get(timed.index, timed.end_step),
            )
            for timed in self.timed
        )
        self._all_judgment_steps = tuple(item.step for item in judgments)
        # HUD 的 combo/counts/score 只结算对象首次判定。长条中间 tick 与尾事件
        # 驱动音效、动画和 band 状态，但页面不会把它们重复计为 combo/判定数。
        self.hud_judgments = tuple(
            item for item in judgments if item.phase == 0 and item.submitted
        )
        self._judgment_steps = tuple(item.step for item in self.hud_judgments)
        self._judgment_times = tuple(item.time_ms for item in self.hud_judgments)
        self._gauge_prefix = self._gauge_prefixes(self.hud_judgments)
        self.last_step = (
            max(
                (note.remove_step for note in self.timed),
                default=0,
            )
            + STEPS_PER_SECOND * 2
        )

    def _timed_note(self, index: int, note: LxchuNote) -> LxchuTimedNote:
        head_ms = self.score.timeline.ms_at_tick(note.start_tick)
        end_ms = max(head_ms, self.score.timeline.ms_at_tick(note.end_tick))
        spawn_ms = max(0.0, head_ms - self.settings.approach_ms)
        return LxchuTimedNote(
            index=index,
            note=note,
            head_ms=head_ms,
            end_ms=end_ms,
            spawn_step=_spawn_step_for_ms(spawn_ms),
            end_step=step_for_ms(end_ms),
            remove_step=step_for_ms(end_ms),
        )

    def _judgments(self) -> list[LxchuJudgment]:
        result: list[LxchuJudgment] = []
        for timed in self.timed:
            note = timed.note
            result.append(
                self._judgment(
                    timed.head_ms,
                    timed.index,
                    LxchuJudgeComponent.NOTE,
                    0,
                )
            )
            if note.kind is LxchuObjectKind.HOLD:
                result.extend(
                    self._tick_judgments(
                        note.start_tick,
                        note.end_tick,
                        timed.index,
                        LxchuJudgeComponent.NOTE,
                    )
                )
                result.append(
                    self._judgment(
                        timed.end_ms,
                        timed.index,
                        LxchuJudgeComponent.NOTE,
                        2,
                    )
                )
            elif note.kind is LxchuObjectKind.SLIDE:
                result.extend(self._slide_judgments(note, timed))
            elif note.kind is LxchuObjectKind.CRUSH:
                result.extend(
                    self._judgment(
                        self.score.timeline.ms_at_tick(segment.end_tick),
                        timed.index,
                        LxchuJudgeComponent.NOTE,
                        1,
                        element=True,
                    )
                    for segment in note.segments
                )
            for attachment_index, attachment in enumerate(note.attachments):
                result.extend(
                    self._attachment_judgments(
                        timed,
                        attachment,
                        attachment_index=attachment_index,
                    )
                )
        return result

    def _slide_judgments(
        self,
        note: LxchuNote,
        timed: LxchuTimedNote,
    ) -> list[LxchuJudgment]:
        """Slide control/mid ticks与唯一最终尾判定。"""
        result: list[LxchuJudgment] = []
        for index, segment in enumerate(note.segments):
            if index > 0 and note.segments[index - 1].shown:
                result.append(
                    self._judgment(
                        self.score.timeline.ms_at_tick(segment.start_tick),
                        timed.index,
                        LxchuJudgeComponent.NOTE,
                        1,
                        control=True,
                        submitted=False,
                    )
                )
            result.extend(
                self._tick_judgments(
                    segment.start_tick,
                    segment.end_tick,
                    timed.index,
                    LxchuJudgeComponent.NOTE,
                    first_submitted=False,
                )
            )
        result.append(
            self._judgment(
                timed.end_ms,
                timed.index,
                LxchuJudgeComponent.NOTE,
                2,
            )
        )
        return result

    def _attachment_judgments(
        self,
        timed: LxchuTimedNote,
        attachment: LxchuAir | LxchuAirHold | LxchuAirSlide,
        *,
        attachment_index: int,
    ) -> list[LxchuJudgment]:
        if isinstance(attachment, LxchuAir):
            return [
                self._judgment(
                    timed.end_ms,
                    timed.index,
                    LxchuJudgeComponent.AIR,
                    0,
                    part=LxchuJudgePart.SECONDARY,
                )
            ]
        if isinstance(attachment, LxchuAirHold):
            events: list[LxchuJudgment] = []
            if attachment_index == 0:
                events.append(
                    self._judgment(
                        self.score.timeline.ms_at_tick(attachment.start_tick),
                        timed.index,
                        LxchuJudgeComponent.AIR_HOLD,
                        0,
                        part=LxchuJudgePart.SECONDARY,
                    )
                )
            else:
                events.append(
                    self._judgment(
                        self.score.timeline.ms_at_tick(attachment.start_tick),
                        timed.index,
                        LxchuJudgeComponent.AIR_HOLD,
                        1,
                        part=LxchuJudgePart.SECONDARY,
                        control=True,
                        submitted=False,
                    )
                )
            events.extend(
                self._tick_judgments(
                    attachment.start_tick,
                    attachment.end_tick,
                    timed.index,
                    LxchuJudgeComponent.AIR_HOLD,
                    part=LxchuJudgePart.SECONDARY,
                    first_submitted=False,
                )
            )
            events.append(
                self._judgment(
                    self.score.timeline.ms_at_tick(attachment.end_tick),
                    timed.index,
                    LxchuJudgeComponent.AIR_HOLD,
                    1,
                    part=LxchuJudgePart.SECONDARY,
                    element=True,
                )
            )
            return events
        result: list[LxchuJudgment] = []
        if attachment.segments:
            result.append(
                self._judgment(
                    self.score.timeline.ms_at_tick(attachment.segments[0].start_tick),
                    timed.index,
                    LxchuJudgeComponent.AIR_SLIDE,
                    0,
                    part=LxchuJudgePart.SECONDARY,
                )
            )
        for index, segment in enumerate(attachment.segments):
            if index > 0 and attachment.segments[index - 1].shown:
                result.append(
                    self._judgment(
                        self.score.timeline.ms_at_tick(segment.start_tick),
                        timed.index,
                        LxchuJudgeComponent.AIR_SLIDE,
                        1,
                        part=LxchuJudgePart.SECONDARY,
                        control=True,
                        submitted=False,
                    )
                )
            result.extend(
                self._tick_judgments(
                    segment.start_tick,
                    segment.end_tick,
                    timed.index,
                    LxchuJudgeComponent.AIR_SLIDE,
                    part=LxchuJudgePart.SECONDARY,
                    first_submitted=False,
                )
            )
            if segment.shown:
                result.append(
                    self._judgment(
                        self.score.timeline.ms_at_tick(segment.end_tick),
                        timed.index,
                        LxchuJudgeComponent.AIR_SLIDE,
                        2 if index == len(attachment.segments) - 1 else 1,
                        part=LxchuJudgePart.SECONDARY,
                        element=True,
                    )
                )
        return result

    def _tick_judgments(
        self,
        start_tick: int,
        end_tick: int,
        note_index: int,
        component: LxchuJudgeComponent,
        *,
        part: LxchuJudgePart = LxchuJudgePart.PRIMARY,
        first_submitted: bool = True,
    ) -> list[LxchuJudgment]:
        """按参考实现的 combo tempo 规则缩短短条 tick 间隔。"""
        if end_tick <= start_tick:
            return []
        result: list[LxchuJudgment] = []
        interval = self._judge_interval_at(start_tick)
        tick = start_tick + interval
        while tick < end_tick:
            submitted = first_submitted if not result else True
            result.append(
                self._judgment(
                    self.score.timeline.ms_at_tick(tick),
                    note_index,
                    component,
                    1,
                    part=part,
                    submitted=submitted,
                )
            )
            interval = self._judge_interval_at(tick)
            tick += interval
        return result

    def _judge_interval_at(self, tick: int) -> int:
        combo_bpm = self.score.document.combo_bpm
        limit = 0.0 if combo_bpm is None else _f32(combo_bpm * _f32(96.0))
        bpm = 0.0
        for event in self.score.timeline.bpms:
            if event.tick > tick:
                break
            bpm = event.bpm
        interval = RESOLUTION
        while limit > bpm:
            next_bpm = _f32(bpm + bpm)
            if next_bpm == bpm:
                break
            bpm = next_bpm
            interval //= 2
        return max(1, interval)

    def _judgment_step(
        self,
        time_ms: float,
        component: LxchuJudgeComponent,
        part: LxchuJudgePart,
    ) -> int:
        lead_ms = (
            0.0 if part is LxchuJudgePart.SECONDARY else self.settings.judge_lead_ms
        )
        return step_for_ms(time_ms + lead_ms)

    def _judgment(
        self,
        time_ms: float,
        note_index: int,
        component: LxchuJudgeComponent,
        phase: int,
        *,
        part: LxchuJudgePart = LxchuJudgePart.PRIMARY,
        element: bool = False,
        control: bool = False,
        submitted: bool = True,
    ) -> LxchuJudgment:
        step = self._judgment_step(time_ms, component, part)
        return LxchuJudgment(
            step=step,
            time_ms=ms_for_step(step),
            note_index=note_index,
            component=component,
            phase=phase,
            part=part,
            element=element,
            control=control,
            submitted=submitted,
        )

    def _visible_note(
        self,
        timed: LxchuTimedNote,
        step: int,
        time_ms: float,
    ) -> LxchuVisibleNote | None:
        if step < timed.spawn_step or step >= timed.remove_step:
            return None
        note = timed.note
        head_visible = (
            step >= timed.spawn_step + ACTIVE_AFTER
            and step < self._head_steps.get(timed.index, timed.remove_step)
        )
        tail_visible = (
            note.kind
            in {
                LxchuObjectKind.HOLD,
                LxchuObjectKind.SLIDE,
                LxchuObjectKind.CRUSH,
                LxchuObjectKind.SLA,
            }
            and step < timed.remove_step
        )
        visible_segments = tuple(
            index
            for index, segment in enumerate(note.segments)
            if (
                time_ms
                >= self.score.timeline.ms_at_tick(segment.start_tick)
                - self.settings.approach_ms
                and time_ms <= self.score.timeline.ms_at_tick(segment.end_tick)
            )
        )
        air_state = 0
        for attachment in note.attachments:
            if isinstance(attachment, LxchuAir):
                if time_ms <= timed.end_ms:
                    air_state = max(air_state, 1)
            elif isinstance(attachment, LxchuAirHold):
                if time_ms <= self.score.timeline.ms_at_tick(attachment.end_tick):
                    air_state = max(air_state, 2)
            else:
                if time_ms <= self.score.timeline.ms_at_tick(
                    attachment.segments[-1].end_tick
                ):
                    air_state = max(air_state, 3)
        return LxchuVisibleNote(
            index=timed.index,
            note=note,
            head_visible=head_visible,
            tail_visible=tail_visible,
            band_state=1 if tail_visible and not head_visible else 0,
            visible_segments=visible_segments,
            air_state=air_state,
        )

    def _judgment_gauge_weight(self, item: LxchuJudgment) -> float:
        """上游 gauge kind 权重；HOLD/SLIDE 为 50，其余自动对象与 AIR 为 100。"""
        note = self.score.notes[item.note_index]
        if item.part is LxchuJudgePart.PRIMARY and note.kind in {
            LxchuObjectKind.HOLD,
            LxchuObjectKind.SLIDE,
        }:
            return 50.0
        return 100.0

    def _gauge_prefixes(
        self,
        judgments: tuple[LxchuJudgment, ...],
    ) -> tuple[float, ...]:
        if not judgments:
            return (0.0,)
        total_weight = sum(self._judgment_gauge_weight(item) for item in judgments)
        # score.ts: gaugeWeights 以 PERCENT=0.01 为单位，perWeight=12000/gaugeWeights。
        per_weight = 12_000.0 / (total_weight * 0.01)
        gauge = 0.0
        prefixes = [0.0]
        for index, item in enumerate(judgments):
            gauge += self._judgment_gauge_weight(item) * 0.01 * per_weight
            if index == 0:
                gauge += 0.0001
            gauge = min(12_000.0, gauge)
            prefixes.append(gauge)
        return tuple(prefixes)

    def snapshot(self, step: int) -> LxchuSnapshot:
        """返回指定 step 的独立快照。"""
        time_ms = ms_for_step(step)
        visible = tuple(
            state
            for timed in self.timed
            if (state := self._visible_note(timed, step, time_ms)) is not None
        )
        judged = bisect_right(self._judgment_steps, step)
        total = len(self.hud_judgments)
        return LxchuSnapshot(
            step=step,
            time_ms=time_ms,
            notes=visible,
            hud=LxchuHudState(
                score=1_010_000 * judged // total if total else 0,
                combo=judged,
                gauge=self._gauge_prefix[judged],
                counts=(judged, 0, 0, 0),
                judged=judged,
                total=total,
            ),
        )

    def judgments_between(
        self,
        start_step: int,
        end_step: int,
    ) -> tuple[LxchuJudgment, ...]:
        """返回 ``[start_step, end_step)`` 内发生的判定。"""
        if end_step < start_step:
            raise ValueError("end_step 不能早于 start_step")
        start = bisect_right(self._all_judgment_steps, start_step - 1)
        end = bisect_right(self._all_judgment_steps, end_step - 1)
        return self.judgments[start:end]


__all__ = [
    "DEFAULT_JUDGE_LEAD_MS",
    "DEFAULT_JUDGE_TIMING_ROW",
    "DEFAULT_MUSIC_GAIN",
    "DEFAULT_PLAY_TIMING_ROW",
    "DEFAULT_SFX_GAIN",
    "DEFAULT_SPEED",
    "DEFAULT_SPEED_ROW",
    "MUSIC_PADDING_SECONDS",
    "STEPS_PER_SECOND",
    "LxchuHudState",
    "LxchuJudgeComponent",
    "LxchuJudgePart",
    "LxchuJudgment",
    "LxchuLifecycle",
    "LxchuRenderSettings",
    "LxchuSnapshot",
    "LxchuTimedNote",
    "LxchuVisibleNote",
    "ms_for_step",
    "step_for_ms",
]
