"""中二谱面的 120 Hz 生命周期与任意 step 快照。

所有状态都由绝对 step 直接求得，不依赖上一帧。当前模块覆盖音符可见性、判定时刻和
自动播放 HUD 的累计值；精确判定窗口与相邻音符窗口收紧仍由后续 bind 层补足。
"""

from __future__ import annotations

from enum import Enum
from math import ceil
from bisect import bisect_right
from dataclasses import dataclass

from .lxchu_events import (
    RESOLUTION,
    LxchuAir,
    LxchuNote,
    LxchuScore,
    LxchuAirHold,
    LxchuAirSlide,
    LxchuObjectKind,
)

STEPS_PER_SECOND = 120
DEFAULT_SPEED_ROW = 28
DEFAULT_SPEED = 6.4
DEFAULT_PLAY_TIMING_ROW = 20
DEFAULT_JUDGE_TIMING_ROW = 20
DEFAULT_MUSIC_GAIN = 0.8
DEFAULT_SFX_GAIN = 0.6
DEFAULT_JUDGE_LEAD_MS = -1000.0 / STEPS_PER_SECOND
MUSIC_PADDING_SECONDS = 2.0

# 6.4 流速下，未来音符从 depth=-550 进入窗口约需 50.5 个 60Hz frame。
_DEFAULT_APPROACH_MS = 50.5 / 60 * 1000
_JUDGED_HOLD_MS = 250.0


class LxchuJudgeComponent(str, Enum):
    """判定归属。"""

    NOTE = "note"
    AIR = "air"
    AIR_HOLD = "airhold"
    AIR_SLIDE = "airslide"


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
    """毫秒对应的 120 Hz step。"""
    if time_ms <= 0:
        return 0
    return int(time_ms * STEPS_PER_SECOND / 1000.0)


def ms_for_step(step: int) -> float:
    """120 Hz step 的规范时间。"""
    if step < 0:
        raise ValueError("step 不能为负")
    return step * 1000.0 / STEPS_PER_SECOND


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
        judgments.sort(key=lambda item: (item.step, item.note_index, item.phase))
        self.judgments = tuple(judgments)
        self._all_judgment_steps = tuple(item.step for item in judgments)
        # HUD 的连击/分数只结算对象与 AIR 的“首次判定”；
        # 长条中间 tick 和尾判定驱动音效/特效，但不重复计入 combo。
        self.hud_judgments = tuple(item for item in judgments if item.phase == 0)
        self._judgment_steps = tuple(item.step for item in self.hud_judgments)
        self._judgment_times = tuple(item.time_ms for item in self.hud_judgments)
        self.last_step = (
            max(
                (note.end_step for note in self.timed),
                default=0,
            )
            + STEPS_PER_SECOND * 2
        )

    def _timed_note(self, index: int, note: LxchuNote) -> LxchuTimedNote:
        head_ms = self.score.timeline.ms_at_tick(note.start_tick)
        end_ms = max(head_ms, self.score.timeline.ms_at_tick(note.end_tick))
        spawn_ms = max(0.0, head_ms - self.settings.approach_ms)
        end_ms = end_ms + _JUDGED_HOLD_MS
        return LxchuTimedNote(
            index=index,
            note=note,
            head_ms=head_ms,
            end_ms=end_ms,
            spawn_step=step_for_ms(spawn_ms),
            end_step=step_for_ms(end_ms),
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
            if note.kind in {
                LxchuObjectKind.HOLD,
                LxchuObjectKind.SLIDE,
                LxchuObjectKind.CRUSH,
                LxchuObjectKind.SLA,
            }:
                for segment_index, segment in enumerate(note.segments):
                    if not segment.shown and segment_index < len(note.segments) - 1:
                        continue
                    result.append(
                        self._judgment(
                            self.score.timeline.ms_at_tick(segment.end_tick),
                            timed.index,
                            LxchuJudgeComponent.NOTE,
                            1 if segment_index < len(note.segments) - 1 else 2,
                        )
                    )
                    result.extend(
                        self._tick_judgments(
                            segment.start_tick,
                            segment.end_tick,
                            timed.index,
                            LxchuJudgeComponent.NOTE,
                        )
                    )
                if not note.segments:
                    result.extend(
                        self._tick_judgments(
                            note.start_tick,
                            note.end_tick,
                            timed.index,
                            LxchuJudgeComponent.NOTE,
                        )
                    )
            for attachment in note.attachments:
                result.extend(self._attachment_judgments(timed, attachment))
        return result

    def _attachment_judgments(
        self,
        timed: LxchuTimedNote,
        attachment: LxchuAir | LxchuAirHold | LxchuAirSlide,
    ) -> list[LxchuJudgment]:
        if isinstance(attachment, LxchuAir):
            return [
                self._judgment(
                    timed.end_ms - _JUDGED_HOLD_MS,
                    timed.index,
                    LxchuJudgeComponent.AIR,
                    0,
                )
            ]
        if isinstance(attachment, LxchuAirHold):
            return [
                self._judgment(
                    self.score.timeline.ms_at_tick(attachment.start_tick),
                    timed.index,
                    LxchuJudgeComponent.AIR_HOLD,
                    0,
                ),
                *self._tick_judgments(
                    attachment.start_tick,
                    attachment.end_tick,
                    timed.index,
                    LxchuJudgeComponent.AIR_HOLD,
                ),
                self._judgment(
                    self.score.timeline.ms_at_tick(attachment.end_tick),
                    timed.index,
                    LxchuJudgeComponent.AIR_HOLD,
                    2,
                ),
            ]
        result: list[LxchuJudgment] = []
        if attachment.segments:
            result.append(
                self._judgment(
                    self.score.timeline.ms_at_tick(attachment.segments[0].start_tick),
                    timed.index,
                    LxchuJudgeComponent.AIR_SLIDE,
                    0,
                )
            )
        for index, segment in enumerate(attachment.segments):
            result.extend(
                self._tick_judgments(
                    segment.start_tick,
                    segment.end_tick,
                    timed.index,
                    LxchuJudgeComponent.AIR_SLIDE,
                )
            )
            result.append(
                self._judgment(
                    self.score.timeline.ms_at_tick(segment.end_tick),
                    timed.index,
                    LxchuJudgeComponent.AIR_SLIDE,
                    2 if index == len(attachment.segments) - 1 else 1,
                )
            )
        return result

    def _tick_judgments(
        self,
        start_tick: int,
        end_tick: int,
        note_index: int,
        component: LxchuJudgeComponent,
    ) -> list[LxchuJudgment]:
        """生成长条在 384-tick 间隔上的中间判定。"""
        if end_tick <= start_tick:
            return []
        return [
            self._judgment(
                self.score.timeline.ms_at_tick(tick),
                note_index,
                component,
                1,
            )
            for tick in range(start_tick + RESOLUTION, end_tick, RESOLUTION)
        ]

    def _judgment_step(self, time_ms: float, component: LxchuJudgeComponent) -> int:
        lead_ms = (
            0.0
            if component is not LxchuJudgeComponent.NOTE
            else self.settings.judge_lead_ms
        )
        return max(0, ceil((time_ms + lead_ms) * STEPS_PER_SECOND / 1000.0))

    def _judgment(
        self,
        time_ms: float,
        note_index: int,
        component: LxchuJudgeComponent,
        phase: int,
    ) -> LxchuJudgment:
        step = self._judgment_step(time_ms, component)
        return LxchuJudgment(
            step=step,
            time_ms=ms_for_step(step),
            note_index=note_index,
            component=component,
            phase=phase,
        )

    def _visible_note(
        self,
        timed: LxchuTimedNote,
        time_ms: float,
    ) -> LxchuVisibleNote | None:
        if time_ms < ms_for_step(timed.spawn_step) or time_ms > timed.end_ms:
            return None
        note = timed.note
        head_visible = time_ms <= timed.head_ms + _JUDGED_HOLD_MS
        tail_visible = (
            note.kind
            in {
                LxchuObjectKind.HOLD,
                LxchuObjectKind.SLIDE,
                LxchuObjectKind.CRUSH,
                LxchuObjectKind.SLA,
            }
            and time_ms <= timed.end_ms
        )
        visible_segments = tuple(
            index
            for index, segment in enumerate(note.segments)
            if (
                time_ms
                >= self.score.timeline.ms_at_tick(segment.start_tick)
                - self.settings.approach_ms
                and time_ms
                <= self.score.timeline.ms_at_tick(segment.end_tick) + _JUDGED_HOLD_MS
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

    def snapshot(self, step: int) -> LxchuSnapshot:
        """返回指定 step 的独立快照。"""
        time_ms = ms_for_step(step)
        visible = tuple(
            state
            for timed in self.timed
            if (state := self._visible_note(timed, time_ms)) is not None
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
                gauge=100.0 * judged / total if total else 0.0,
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
    "LxchuJudgment",
    "LxchuLifecycle",
    "LxchuRenderSettings",
    "LxchuSnapshot",
    "LxchuTimedNote",
    "LxchuVisibleNote",
    "ms_for_step",
    "step_for_ms",
]
