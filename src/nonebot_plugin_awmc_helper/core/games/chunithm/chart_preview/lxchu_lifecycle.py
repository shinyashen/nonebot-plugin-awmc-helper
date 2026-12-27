"""中二谱面的 120 Hz 自动播放生命周期与任意 step 快照。

judge、score/gauge、AIR/band 观测事件均由同一张谱面确定性重建。所有查询只依赖
绝对 step，不保留跨帧游标；HUD 对应落雪 ``scoreEvents`` 的 committed judge 序列。
"""

from __future__ import annotations

import math
import struct
from enum import Enum
from math import ceil
from bisect import bisect_right
from itertools import pairwise
from dataclasses import replace, dataclass

from .lxchu_bind import spawn_steps, bind_lxchu_score
from .judge_timing import JudgeTimingConfig
from .lxchu_events import (
    RESOLUTION,
    LxchuAir,
    LxchuNote,
    LxchuScore,
    LxchuAirHold,
    LxchuAirSlide,
    LxchuBandEvent,
    LxchuObjectKind,
    LxchuSlideEvent,
    LxchuAirBandEvent,
    LxchuAirModelEvent,
    _f32,
    is_speed_stop_at,
)
from .lxchu_note_visibility import (
    LxchuVisibleIntervals,
    cover_runs,
    ground_runs_of,
    steps_for_score,
    compute_visible_intervals,
)

STEPS_PER_SECOND = 120
STEP_SECONDS = 1.0 / STEPS_PER_SECOND
ACTIVE_AFTER = 2
DEFAULT_SPEED_ROW = 28
DEFAULT_SPEED = 6.4
DEFAULT_PLAY_TIMING_ROW = 20
DEFAULT_JUDGE_TIMING_ROW = 20
DEFAULT_MUSIC_GAIN = 0.8
DEFAULT_SFX_GAIN = 0.6
DEFAULT_COMBO_BPM = 240.0
DEFAULT_PROG_JUDGE_AER = _f32(0.9990000128746033)
DEFAULT_JUDGE_LEAD_MS = -1000.0 / STEPS_PER_SECOND
# 页面 AudioBuffer 两侧的内部余量；只用于 buffer/media 映射，绝不加到 chart step。
MUSIC_PADDING_SECONDS = 2.0
JUDGE_TIMING_OFFSETS = (
    -2.0,
    -1.9,
    -1.8,
    -1.7,
    -1.6,
    -1.5,
    -1.4,
    -1.3,
    -1.2,
    -1.1,
    -1.0,
    -0.9,
    -0.8,
    -0.7,
    -0.6,
    -0.5,
    -0.4,
    -0.3,
    -0.2,
    -0.1,
    0.0,
    0.1,
    0.2,
    0.3,
    0.4,
    0.5,
    0.6,
    0.7,
    0.8,
    0.9,
    1.0,
    1.1,
    1.2,
    1.3,
    1.4,
    1.5,
    1.6,
    1.7,
    1.8,
    1.9,
    2.0,
)

# depth=-550 的窗口下界：-550 = -65 - (frames × 1.5 × speed)。
_DEFAULT_APPROACH_MS = (550.0 - 65.0) / (1.5 * DEFAULT_SPEED) / 0.06

AIR_HOLD_HEAD_PART = 0xFFFE
AIR_HOLD_BODY_PART = 0xFFFD
AIR_HOLD_PLAIN_PART = 0xFFFB
AIR_HOLD_TAIL_PART = 0xFFFC
# 旧名称对应上游 lifecycle family 的句柄名，保留给调用方迁移。
AIR_HOLD_BAR_PART = AIR_HOLD_BODY_PART
AIR_HOLD_CAP_PART = AIR_HOLD_TAIL_PART
AIR_SLIDE_HEAD_PART = 0xFFFF
PLAIN_AIR_PART = 0xFFFA
GROUND_MAIN_PART = 0xFFF8
GROUND_TAIL_PART = 0xFFF7
SLIDE_JOINT_PART_BASE = 0xE000
BAND_ENDED = 3

_CONFIG_GROUND_WINDOWS = 0x588
_CONFIG_GROUND_ROW_BYTES = 56
_CONFIG_AIR_SHIFT = 0x870
_CONFIG_AIR_ROWS = 0x898
_CONFIG_AIR_ROW_BYTES = 60
_CONFIG_HOLD_CENTRE = 0x87C
_CONFIG_HOLD_THRESHOLDS = (0x888, 0x88C, 0x890, 0x894)
_CONFIG_AUTOPLAY_THRESHOLD = 0xB04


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


class UnsupportedNoteClassError(ValueError):
    """上游 ``runs.ts`` 对无生命周期实现的音符类型显式失败。"""

    def __init__(self, class_name: str, record: int) -> None:
        self.class_name = class_name
        self.record = record
        super().__init__(
            f"Record {record} builds a {class_name}, which has no lifecycle"
        )


@dataclass(frozen=True, slots=True)
class LxchuRenderSettings:
    """默认视频预览语义。"""

    speed_row: int = DEFAULT_SPEED_ROW
    speed: float = DEFAULT_SPEED
    difficulty: int = 3
    play_timing_row: int = DEFAULT_PLAY_TIMING_ROW
    judge_timing_row: int = DEFAULT_JUDGE_TIMING_ROW
    judge_config: JudgeTimingConfig | None = None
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


@dataclass(slots=True)
class _BakeRows:
    """生命周期一次重建得到的全部 event 列。"""

    judgments: list[LxchuJudgment]
    air_models: list[tuple[int, int, int, bool, int, int]]
    bands: list[tuple[int, int, int, int]]
    slides: list[tuple[int, int, int, int]]
    air_bands: list[tuple[int, int, int, int]]
    _sequence: int

    def __init__(self) -> None:
        self.judgments = []
        self.air_models = []
        self.bands = []
        self.slides = []
        self.air_bands = []
        self._sequence = 0

    def model(
        self,
        step: int,
        note: int,
        part: int,
        shown: bool,
        phase: int = 0,
    ) -> None:
        self._sequence += 1
        self.air_models.append((step, note, part, shown, self._sequence, phase))

    def band(self, step: int, note: int, state: int) -> None:
        self._sequence += 1
        self.bands.append((step, note, state, self._sequence))

    def slide(self, step: int, note: int, mode: int) -> None:
        self._sequence += 1
        self.slides.append((step, note, mode, self._sequence))

    def air_band(self, step: int, note: int, mode: int) -> None:
        self._sequence += 1
        self.air_bands.append((step, note, mode, self._sequence))


def air_hold_element_ticks(holds: tuple[LxchuAirHold, ...]) -> tuple[int, ...]:
    """复刻 lxchu AIR-HOLD 链生成的 element joints。

    前一段以 ``->`` shown 结束时，后续对象在当前链起点生成一个 joint；最后一段
    自身 shown 时，再在最终 tail 生成 terminal element。
    """
    if not holds:
        return ()
    ticks = [
        current.start_tick for previous, current in pairwise(holds) if previous.shown
    ]
    if holds[-1].shown:
        ticks.append(holds[-1].end_tick)
    return tuple(ticks)


def air_hold_tint_mode(
    *,
    held_frames: float,
    hold_start: float,
    head_early: float,
    centre: float,
    hold_end: float,
    thresholds: tuple[float, ...],
) -> int:
    """按上游 ``holdCheck`` 计算 AIR-HOLD/AIR-SLIDE band tint。"""
    if _f32(hold_start + head_early) > held_frames:
        return 0
    if hold_start > held_frames:
        return 0
    at = min(hold_end, _f32(held_frames - hold_start))
    gap = _f32(at - max(at, centre))
    for index, threshold in enumerate(thresholds):
        if _f32(threshold) >= gap:
            return 1 if index == 0 else 2
    return 2


def slide_joint_part(index: int) -> int:
    """上游 ``slideJointPart``：ground SLIDE 闭合 joint 的 observed part。"""
    if type(index) is not int or not 0 <= index < 0x1000:
        raise ValueError(f"SLIDE joint 索引越界：{index}")
    return SLIDE_JOINT_PART_BASE + index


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
        *,
        visibility_block_steps: float | None = None,
    ):
        self.settings = settings or LxchuRenderSettings()
        if visibility_block_steps is not None:
            if (
                isinstance(visibility_block_steps, bool)
                or not isinstance(visibility_block_steps, (int, float))
                or not math.isfinite(visibility_block_steps)
                or int(visibility_block_steps) != visibility_block_steps
                or not 1 <= visibility_block_steps <= 0x1FFFFFFFFFFFFF
            ):
                raise ValueError(
                    "Visibility block size must be a positive safe integer"
                )
            visibility_block_steps = int(visibility_block_steps)
        self.visibility_block_steps = visibility_block_steps
        self.score = bind_lxchu_score(
            score,
            self.settings.judge_config,
            difficulty=score.document.difficulty.value,
            judge_timing_offset=self._judge_timing_offset(),
        )
        self.c2s = getattr(self.score, "c2s", None)
        if self.c2s is not None:
            for index, raw_note in enumerate(self.c2s.raw_notes):
                if raw_note.type_code == 10:
                    raise UnsupportedNoteClassError("AirSolidNote", index)
                if raw_note.secondary_type == 5 and raw_note.type_code not in {
                    0,
                    1,
                    2,
                    4,
                    6,
                    11,
                }:
                    raise ValueError(
                        f"AIR HOLD record {index} sits on unsupported parent type "
                        f"{raw_note.type_code}"
                    )
                if raw_note.secondary_type == 8 and raw_note.type_code not in {
                    0,
                    1,
                    2,
                    4,
                    6,
                    11,
                }:
                    raise ValueError(
                        f"AIR slide record {index} sits on unsupported parent type "
                        f"{raw_note.type_code}"
                    )
        bound_spawns = spawn_steps(self.score, speed=self.settings.speed)
        self.timed = tuple(
            self._timed_note(index, note, bound_spawns[index])
            for index, note in enumerate(self.score.notes)
        )
        objects: list[tuple[int, int, int, int, int]] = []
        for index, note in enumerate(score.notes):
            spawn = self.timed[index].spawn_step
            if note.kind is not LxchuObjectKind.SLA:
                objects.append((spawn, index, -8, index, 8))
            if note.attachments and not (
                self.c2s is not None and note.kind is LxchuObjectKind.SLA
            ):
                objects.append((spawn, index, -9, index, 9))
        objects.sort()
        self._object_ranks = {
            (note, slot): rank for rank, (_, note, _, _, slot) in enumerate(objects)
        }
        rows = self._autoplay_events()
        judgments = rows.judgments
        judgments.sort(
            key=lambda item: (
                item.step,
                self._object_ranks[
                    (
                        item.note_index,
                        9 if item.part is LxchuJudgePart.SECONDARY else 8,
                    )
                ],
            )
        )
        self.judgments = tuple(judgments)
        self.score = replace(
            score,
            air_model_events=self._air_model_events(rows),
            air_band_events=self._air_band_events(rows),
            band_events=self._band_events(rows),
            slide_events=self._slide_events(rows),
        )
        self.timed = tuple(
            self._timed_note(index, note, bound_spawns[index])
            for index, note in enumerate(self.score.notes)
        )
        head_steps: dict[int, int] = {}
        remove_steps: dict[int, int] = {}
        for item in judgments:
            remove_steps[item.note_index] = max(
                remove_steps.get(item.note_index, -1),
                item.step + 1,
            )
            if item.phase == 0 and item.part is LxchuJudgePart.PRIMARY:
                head_steps[item.note_index] = min(
                    head_steps.get(item.note_index, item.step),
                    item.step,
                )
        # AIR-HOLD/SLIDE 的末段没有 shown element 时不会提交判定，但上游仍会
        # 等末端 pending tick 到期后才移除对象；只按末次判定 + 1 会提前终止。
        for index, note in enumerate(self.score.notes):
            terminal_tick: int | None = None
            air_slide = next(
                (item for item in note.attachments if isinstance(item, LxchuAirSlide)),
                None,
            )
            air_holds = [
                item for item in note.attachments if isinstance(item, LxchuAirHold)
            ]
            if air_slide is not None and air_slide.segments:
                terminal_tick = air_slide.segments[-1].end_tick
            elif air_holds:
                terminal_tick = air_holds[-1].end_tick
            if terminal_tick is not None:
                remove_steps[index] = max(
                    remove_steps.get(index, -1),
                    self._air_tick_step(terminal_tick, index) + 1,
                )
            elif note.kind is LxchuObjectKind.CRUSH:
                # AIR-LADDER 在全部 sample 已判后还必须等最后 joint 的原始时间。
                remove_steps[index] = max(
                    remove_steps.get(index, -1),
                    self._ladder_end_step(index, note) + 1,
                )
        self._head_steps = head_steps
        self.timed = tuple(
            replace(
                timed,
                remove_step=remove_steps.get(timed.index, timed.end_step),
            )
            for timed in self.timed
        )
        self._ground_runs = ground_runs_of(
            self.score.air_model_events,
            len(self.score.notes),
        )
        # NoteLayer 的 ``lifetimes`` 路径以对象生命期裁切 active set；现有 bake
        # 已将待到期 tick、未显示元素与 native removal 汇入 ``timed.remove_step``。
        self._note_removal_steps = tuple(timed.remove_step for timed in self.timed)
        self.steps = steps_for_score(self.score)
        self._visible_table: LxchuVisibleIntervals | None = None
        self._visible_from_step = 0
        self._visible_to_step = self.steps + 1
        if self.visibility_block_steps is None:
            self._visible_table = self._build_visible_table(
                0,
                self.steps + 1,
            )
        self._all_judgment_steps = tuple(item.step for item in judgments)
        # ``scoreEvents`` 消费每个 committed judge；HOLD/SLIDE tick 与 AIR element
        # 同样进入 combo、score、gauge 与 counts。
        self.hud_judgments = tuple(judgments)
        self._judgment_steps = tuple(item.step for item in self.hud_judgments)
        self._judgment_times = tuple(item.time_ms for item in self.hud_judgments)
        (
            self._score_prefix,
            self._combo_prefix,
            self._gauge_prefix,
            self._count_prefix,
        ) = self._score_prefixes(self.hud_judgments)
        self.hud_total = len(self.hud_judgments)
        self.last_step = (
            max(
                (note.remove_step for note in self.timed),
                default=0,
            )
            + STEPS_PER_SECOND * 2
        )

    def _timed_note(
        self,
        index: int,
        note: LxchuNote,
        spawn_step: int,
    ) -> LxchuTimedNote:
        head_ms = self.score.timeline.ms_at_tick(note.start_tick)
        end_ms = max(head_ms, self.score.timeline.ms_at_tick(note.end_tick))
        return LxchuTimedNote(
            index=index,
            note=note,
            head_ms=head_ms,
            end_ms=end_ms,
            spawn_step=spawn_step,
            end_step=step_for_ms(end_ms),
            remove_step=step_for_ms(end_ms),
        )

    def _build_visible_table(
        self,
        from_step: int,
        to_step: int,
    ) -> LxchuVisibleIntervals:
        visible = compute_visible_intervals(
            self.score,
            speed=self.settings.speed,
            row=self.settings.speed_row,
            steps=self.steps,
            from_step=from_step,
            to_step=to_step,
        )
        return cover_runs(visible, self._ground_runs)

    def _visible_table_for_step(self, step: int) -> LxchuVisibleIntervals:
        if self.visibility_block_steps is None:
            assert self._visible_table is not None
            return self._visible_table
        if (
            self._visible_table is None
            or step < self._visible_from_step
            or step >= self._visible_to_step
        ):
            block = self.visibility_block_steps
            from_step = math.floor(step / block) * block
            to_step = min(from_step + block, self.steps + 1)
            self._visible_table = self._build_visible_table(from_step, to_step)
            self._visible_from_step = from_step
            self._visible_to_step = to_step
        return self._visible_table

    def _active_records_at_step(
        self,
        table: LxchuVisibleIntervals,
        step: int,
    ) -> tuple[int, ...]:
        active: list[int] = []
        at = 0
        for record, count in enumerate(table.interval_counts):
            if step < self._note_removal_steps[record]:
                for index in range(count):
                    start = table.intervals[at + index * 2]
                    finish = table.intervals[at + index * 2 + 1]
                    if start <= step < finish:
                        active.append(record)
                        break
            at += count * 2
        return tuple(active)

    def _config_float(self, offset: int) -> float:
        config = self.settings.judge_config
        if config is None:
            return 0.0
        return struct.unpack_from("<f", config.data, offset)[0]

    def _judge_timing_offset(self) -> float:
        row = self.settings.judge_timing_row
        if 0 <= row < len(JUDGE_TIMING_OFFSETS):
            return _f32(JUDGE_TIMING_OFFSETS[row])
        return 0.0

    def _autoplay_threshold(self) -> float:
        config = self.settings.judge_config
        if config is None:
            return -0.5
        return _f32(
            self._judge_timing_offset() + self._config_float(_CONFIG_AUTOPLAY_THRESHOLD)
        )

    @staticmethod
    def _first_step_from(
        from_step: int,
        guess: int,
        holds,
    ) -> int:
        """复刻 ``firstStepFrom``；结果不能早于对象首次活跃 step。"""
        if holds(from_step):
            return from_step
        step = max(from_step + 1, guess)
        while step > from_step + 1 and holds(step - 1):
            step -= 1
        while not holds(step):
            step += 1
        return step

    def _first_step(
        self,
        frames: float,
        threshold: float,
        *,
        from_step: int = 0,
    ) -> int:
        guess = math.floor(_f32(frames + threshold) / 0.5) - 2
        return self._first_step_from(
            from_step,
            guess,
            lambda step: _f32(_f32(step * 0.5) - frames) >= threshold,
        )

    @staticmethod
    def _first_commit_step(
        frames: float,
        early: float,
        late: float,
        threshold: float,
        *,
        from_step: int = 0,
    ) -> int:
        """复刻 ``autoplayJudge.ts::firstCommitStep`` 的完整判定窗收束。"""
        reach = max(early, min(threshold, late))
        guess = math.floor((frames + reach) / 0.5) - 2

        def holds(step: int) -> bool:
            delta = _f32(_f32(step * 0.5) - frames)
            return not (early > delta) and (delta >= threshold or not (delta < late))

        return LxchuLifecycle._first_step_from(from_step, guess, holds)

    def _note_head_frames(self, note: LxchuNote) -> float:
        return _f32(_f32(self.score.timeline.ms_at_tick(note.start_tick)) * _f32(0.06))

    def _primary_head_step(self, note: LxchuNote, note_index: int) -> int:
        frames = self._note_head_frames(note)
        threshold = self._autoplay_threshold()
        from_step = self.timed[note_index].spawn_step + ACTIVE_AFTER
        if (
            note.judge_early is not None
            and note.judge_late is not None
            and note.kind is not LxchuObjectKind.FLICK
        ):
            return self._first_commit_step(
                frames,
                _f32(note.judge_early),
                _f32(note.judge_late),
                threshold,
                from_step=from_step,
            )
        return self._first_step(
            frames,
            threshold,
            from_step=from_step,
        )

    def _mine_head_step(self, note: LxchuNote, note_index: int) -> int:
        """复刻 ``mineRun`` 的配置延迟与 f32 判据。"""
        config = self.settings.judge_config
        frames = self._note_head_frames(note)
        delay = self._config_float(0x720) if config is not None else 0.0
        offset = self._judge_timing_offset()
        threshold = self._autoplay_threshold()
        from_step = self.timed[note_index].spawn_step + ACTIVE_AFTER
        guess = math.floor(_f32(_f32(frames + delay) + threshold) / 0.5) - 2

        def holds(step: int) -> bool:
            delta = _f32(_f32(_f32(_f32(step * 0.5) - frames) - delay) - offset)
            return _f32(_f32(delta - threshold) + offset) >= 0

        return self._first_step_from(from_step, guess, holds)

    def _air_row(self, note: LxchuNote) -> int:
        direction = 0
        for attachment in note.attachments:
            if isinstance(attachment, (LxchuAir, LxchuAirHold, LxchuAirSlide)):
                direction_name = (
                    attachment.direction if isinstance(attachment, LxchuAir) else "up"
                )
                direction = {
                    "up": 0,
                    "upright": 1,
                    "upleft": 2,
                    "down": 3,
                    "downright": 4,
                    "downleft": 5,
                }[direction_name]
                break
        base = (
            0
            if note.kind in {LxchuObjectKind.HOLD, LxchuObjectKind.SLIDE}
            else 4
            if note.kind is LxchuObjectKind.FLICK
            else 2
        )
        return base + int(direction > 2)

    def _air_shift(self, row: int) -> float:
        if self.settings.judge_config is None:
            return 0.0
        return _f32(
            _f32(self._config_float(_CONFIG_AIR_SHIFT))
            + _f32(self._config_float(_CONFIG_AIR_ROWS + _CONFIG_AIR_ROW_BYTES * row))
        )

    def _air_centre(self, row: int) -> float:
        return _f32(_f32(0.0 + self._judge_timing_offset()) + self._air_shift(row))

    def _air_early(self, row: int) -> float:
        if self.settings.judge_config is None:
            return 0.0
        return _f32(
            _f32(
                self._config_float(
                    _CONFIG_AIR_ROWS + 0x14 + _CONFIG_AIR_ROW_BYTES * row
                )
                + self._judge_timing_offset()
            )
            + self._air_shift(row)
        )

    def _air_step(
        self,
        time_ms: float,
        row: int,
        *,
        from_step: int = 0,
    ) -> int:
        frames = _f32(_f32(time_ms) * _f32(0.06))
        centre = self._air_centre(row)
        early = self._air_early(row)
        guess = math.floor(2 * _f32(frames + centre)) - 2
        return self._first_step_from(
            from_step,
            guess,
            lambda step: (
                not (early >= _f32(_f32(step * 0.5) - frames))
                and not (centre > _f32(_f32(step * 0.5) - frames))
            ),
        )

    def _judge_at(
        self,
        *,
        step: int,
        note_index: int,
        component: LxchuJudgeComponent,
        phase: int,
        part: LxchuJudgePart = LxchuJudgePart.PRIMARY,
        element: bool = False,
        control: bool = False,
    ) -> LxchuJudgment:
        return LxchuJudgment(
            step=step,
            time_ms=ms_for_step(step),
            note_index=note_index,
            component=component,
            phase=phase,
            part=part,
            element=element,
            control=control,
        )

    def _tick_step_ms(self, time_ms: float, note_index: int) -> int:
        frames = _f32(_f32(time_ms) * _f32(0.06))
        due = _f32(frames + self._judge_timing_offset())
        from_step = self.timed[note_index].spawn_step + ACTIVE_AFTER
        return self._first_step_from(
            from_step,
            math.floor(2 * due) - 2,
            lambda step: _f32(step * 0.5) >= due,
        )

    def _tick_step(self, tick: int, note_index: int) -> int:
        return self._tick_step_ms(
            self.score.timeline.ms_at_tick(tick),
            note_index,
        )

    def _air_tick_step_ms(self, time_ms: float, note_index: int) -> int:
        config = self.settings.judge_config
        frames = _f32(_f32(time_ms) * _f32(0.06))
        due = _f32(frames + self._judge_timing_offset())
        centre = _f32(self._config_float(0x87C)) if config is not None else 0.0
        from_step = self.timed[note_index].spawn_step + ACTIVE_AFTER
        return self._first_step_from(
            from_step,
            math.floor(2 * _f32(due + centre)) - 2,
            lambda step: _f32(_f32(step * 0.5) - centre) >= due,
        )

    def _air_tick_step(self, tick: int, note_index: int) -> int:
        """复刻 AIR-HOLD/SLIDE 以 ``now-centre`` 消费 tick 的判据。"""
        return self._air_tick_step_ms(
            self.score.timeline.ms_at_tick(tick),
            note_index,
        )

    def _air_hold_mode(
        self,
        *,
        held_frames: float,
        hold_start: float,
        head_early: float,
        centre: float,
        hold_end: float,
    ) -> int:
        """上游 AIR-HOLD holdCheck 的自动播放 tint mode。"""
        thresholds = tuple(
            _f32(self._config_float(offset)) for offset in _CONFIG_HOLD_THRESHOLDS
        )
        return air_hold_tint_mode(
            held_frames=held_frames,
            hold_start=hold_start,
            head_early=head_early,
            centre=centre,
            hold_end=hold_end,
            thresholds=thresholds,
        )

    def _bpm_at_tick(self, tick: int) -> float:
        bpm = 0.0
        for event in self.score.timeline.bpms:
            if event.tick > tick:
                break
            bpm = event.bpm
        return _f32(bpm)

    def _judge_interval_at(self, tick: int) -> int:
        combo_bpm = self.score.document.combo_bpm
        target = DEFAULT_COMBO_BPM if combo_bpm is None else _f32(combo_bpm)
        limit = _f32(target * _f32(4.0))
        bpm = self._bpm_at_tick(tick)
        interval = RESOLUTION
        while limit > bpm:
            next_bpm = _f32(bpm + bpm)
            if next_bpm == bpm:
                raise ValueError("判定间隔减半循环无法结束")
            bpm = next_bpm
            interval //= 2
        return max(1, interval)

    def _late_tick_suppressed(self, tick: int, threshold_tick: int) -> bool:
        """复刻 ``tickFlags``：距末判定 tick 不足一个判定间隔时关闭 judged flag。"""
        interval = self._judge_interval_at(tick)
        advance = math.floor(_f32(_f32(float(interval)) * DEFAULT_PROG_JUDGE_AER))
        return tick + advance >= threshold_tick

    def _hold_ticks(
        self,
        note: LxchuNote,
    ) -> list[tuple[int, int]]:
        start = note.start_tick
        end = self._body_end_tick(note)
        length = end - start
        if length < 0:
            raise ValueError("Hold 长度为负")
        result: list[tuple[int, int]] = []
        accumulated = self._judge_interval_at(start)
        while accumulated < length:
            result.append((start + accumulated, 1))
            accumulated += self._judge_interval_at(start + accumulated)
        result.append((end, 2))
        if note.attachments:
            result = result[:-1]
        return result

    def _slide_ticks(
        self,
        note: LxchuNote,
    ) -> list[tuple[int, int, bool]]:
        result: list[tuple[int, int, bool]] = []
        previous = note.start_tick
        current = note.start_tick
        for index, segment in enumerate(note.segments):
            interval = self._judge_interval_at(previous)
            if index == 0:
                current = previous + interval
            elif note.segments[index - 1].shown:
                result.append((previous, 1, True))
                current = previous + interval
            while current < segment.end_tick:
                result.append((current, 1, False))
                current += self._judge_interval_at(current)
            previous = segment.end_tick
        result.append((previous, 2, False))
        if note.attachments:
            result = result[:-1]
        return result

    def _air_slide_ticks(
        self,
        attachment: LxchuAirSlide,
    ) -> list[tuple[int, int]]:
        result: list[tuple[int, int]] = []
        previous = attachment.segments[0].start_tick
        current = previous
        first = True
        for index, segment in enumerate(attachment.segments):
            interval = self._judge_interval_at(previous)
            if index == 0:
                current = previous + interval
            elif attachment.segments[index - 1].shown:
                current = previous + interval
                first = True
            while current < segment.end_tick:
                if not first:
                    result.append((current, 1))
                current += self._judge_interval_at(current)
                first = False
            previous = segment.end_tick
        return result

    def _air_hold_ticks(
        self,
        attachments: tuple[LxchuAir | LxchuAirHold | LxchuAirSlide, ...],
    ) -> list[tuple[int, int]]:
        holds = [item for item in attachments if isinstance(item, LxchuAirHold)]
        result: list[tuple[int, int]] = []
        for index, hold in enumerate(holds):
            length = hold.end_tick - hold.start_tick
            accumulated = self._judge_interval_at(hold.start_tick)
            first = True
            while accumulated < length:
                if not first:
                    result.append((hold.start_tick + accumulated, 1))
                accumulated += self._judge_interval_at(hold.start_tick + accumulated)
                first = False
        return result

    @staticmethod
    def _body_end_tick(note: LxchuNote) -> int:
        return note.body_end_tick if note.body_end_tick is not None else note.end_tick

    def _parent_air_tick(self, note: LxchuNote) -> int:
        if note.kind is LxchuObjectKind.SLIDE:
            return note.segments[-1].end_tick
        if note.kind is LxchuObjectKind.HOLD:
            return self._body_end_tick(note)
        return note.start_tick

    def _crush_sample_ticks(self, note: LxchuNote) -> list[int]:
        if note.crush_every <= 0 or not note.segments:
            return []
        result: list[int] = []
        start = note.start_tick
        end = self._body_end_tick(note)
        if end <= start:
            return []
        tick = start
        step = note.crush_every
        while tick < end:
            result.append(tick)
            tick += step
        if tick == end:
            result.append(end)
        return result

    def _ladder_end_step(self, note_index: int, note: LxchuNote) -> int:
        end_tick = self._body_end_tick(note)
        end_frames = _f32(_f32(self.score.timeline.ms_at_tick(end_tick)) * _f32(0.06))
        active = self.timed[note_index].spawn_step + ACTIVE_AFTER
        return self._first_step_from(
            active,
            math.floor(2 * end_frames) - 2,
            lambda step: _f32(step * 0.5) >= end_frames,
        )

    def _model_visibility(
        self,
        rows: _BakeRows,
        *,
        note: int,
        part: int,
        spawn: int,
        active: int,
        hide: int | None,
    ) -> None:
        rows.model(spawn, note, part, False, phase=2)
        if hide is not None and active >= hide:
            rows.model(hide, note, part, False)
            return
        if active > spawn:
            rows.model(active, note, part, True)
        if hide is not None:
            rows.model(hide, note, part, False)

    def _autoplay_events(self) -> _BakeRows:
        rows = _BakeRows()
        tutorial = self.score.document.tutorial
        binding = self.c2s

        def tutorial_hidden(tick: int) -> bool:
            return is_speed_stop_at(
                self.score.timeline,
                self.score.timeline.ms_at_tick(tick),
            )

        for index, note in enumerate(self.score.notes):
            raw_note = binding.raw_notes[index] if binding is not None else None
            if raw_note is not None and note.kind is LxchuObjectKind.SLA:
                continue
            timed = self.timed[index]
            spawn = timed.spawn_step
            active = spawn + ACTIVE_AFTER
            kind = note.kind
            plain_air = next(
                (item for item in note.attachments if isinstance(item, LxchuAir)),
                None,
            )
            plain_air_step = (
                self._air_step(
                    self.score.timeline.ms_at_tick(self._parent_air_tick(note)),
                    self._air_row(note),
                    from_step=active,
                )
                if plain_air is not None
                else None
            )
            if kind not in {LxchuObjectKind.SLA, LxchuObjectKind.CRUSH}:
                head_step = (
                    self._mine_head_step(note, index)
                    if kind is LxchuObjectKind.MINE
                    else self._primary_head_step(note, index)
                )
                rows.judgments.append(
                    self._judge_at(
                        step=head_step,
                        note_index=index,
                        component=LxchuJudgeComponent.NOTE,
                        phase=0,
                    )
                )
                if kind is LxchuObjectKind.HOLD:
                    self._model_visibility(
                        rows,
                        note=index,
                        part=GROUND_MAIN_PART,
                        spawn=spawn,
                        active=active,
                        hide=head_step,
                    )
                    self._model_visibility(
                        rows,
                        note=index,
                        part=GROUND_TAIL_PART,
                        spawn=spawn,
                        active=active,
                        hide=self._tick_step(self._body_end_tick(note), index),
                    )
                elif kind is LxchuObjectKind.SLIDE:
                    self._model_visibility(
                        rows,
                        note=index,
                        part=GROUND_MAIN_PART,
                        spawn=spawn,
                        active=active,
                        hide=head_step,
                    )
                    for segment_index, segment in enumerate(note.segments):
                        last = segment_index == len(note.segments) - 1
                        if not last and not segment.shown:
                            continue
                        self._model_visibility(
                            rows,
                            note=index,
                            part=slide_joint_part(segment_index),
                            spawn=spawn,
                            active=active,
                            hide=self._tick_step(segment.end_tick, index),
                        )
                elif kind is LxchuObjectKind.MINE:
                    # 上游 mineRun 在 spawn 即显示，不经过 ActiveAfter 才显形。
                    rows.model(spawn, index, GROUND_MAIN_PART, True, phase=2)
                    rows.model(head_step, index, GROUND_MAIN_PART, False)
                else:
                    self._model_visibility(
                        rows,
                        note=index,
                        part=GROUND_MAIN_PART,
                        spawn=spawn,
                        active=active,
                        hide=head_step,
                    )
            if kind is LxchuObjectKind.HOLD:
                head_step = self._primary_head_step(note, index)
                band_end = head_step
                if raw_note is not None:
                    for tick in raw_note.primary_ticks:
                        tick_step = self._tick_step_ms(
                            tick.position.time_ms,
                            index,
                        )
                        band_end = max(band_end, tick_step)
                        if not tick.judged:
                            continue
                        rows.judgments.append(
                            self._judge_at(
                                step=tick_step,
                                note_index=index,
                                component=LxchuJudgeComponent.NOTE,
                                phase=1 if tick.kind == 0 else 2,
                            )
                        )
                else:
                    hold_ticks = self._hold_ticks(note)
                    if tutorial:
                        if note.attachments:
                            hold_ticks = []
                        else:
                            hold_ticks = [
                                item
                                for item in hold_ticks
                                if item[1] != 1 or not tutorial_hidden(item[0])
                            ]
                    elif note.attachments:
                        terminal = self._body_end_tick(note)
                        hold_ticks = [
                            item
                            for item in hold_ticks
                            if not self._late_tick_suppressed(item[0], terminal)
                        ]
                    for tick, tick_kind in hold_ticks:
                        tick_step = self._tick_step(tick, index)
                        band_end = max(band_end, tick_step)
                        rows.judgments.append(
                            self._judge_at(
                                step=tick_step,
                                note_index=index,
                                component=LxchuJudgeComponent.NOTE,
                                phase=1 if tick_kind == 1 else 2,
                            )
                        )
                rows.band(head_step, index, 1)
                rows.band(
                    band_end
                    if raw_note is not None
                    else max(band_end, plain_air_step or 0),
                    index,
                    BAND_ENDED,
                )
            elif kind is LxchuObjectKind.SLIDE:
                head_step = self._primary_head_step(note, index)
                band_end = head_step
                if raw_note is not None:
                    for tick in raw_note.primary_ticks:
                        tick_step = self._tick_step_ms(
                            tick.position.time_ms,
                            index,
                        )
                        band_end = max(band_end, tick_step)
                        if not tick.judged:
                            continue
                        rows.judgments.append(
                            self._judge_at(
                                step=tick_step,
                                note_index=index,
                                component=LxchuJudgeComponent.NOTE,
                                phase=2 if tick.kind == 4 else 1,
                                control=tick.kind == 3,
                            )
                        )
                else:
                    slide_ticks = self._slide_ticks(note)
                    if tutorial:
                        if note.attachments:
                            slide_ticks = []
                        else:
                            slide_ticks = [
                                item
                                for item in slide_ticks
                                if not (
                                    item[1] == 1
                                    and not item[2]
                                    and tutorial_hidden(item[0])
                                )
                            ]
                    elif note.attachments:
                        terminal = self._body_end_tick(note)
                        slide_ticks = [
                            item
                            for item in slide_ticks
                            if not self._late_tick_suppressed(item[0], terminal)
                        ]
                    for tick, phase, control in slide_ticks:
                        tick_step = self._tick_step(tick, index)
                        band_end = max(band_end, tick_step)
                        rows.judgments.append(
                            self._judge_at(
                                step=tick_step,
                                note_index=index,
                                component=LxchuJudgeComponent.NOTE,
                                phase=phase,
                                control=control,
                            )
                        )
                rows.slide(active, index, 0)
                rows.slide(head_step, index, 1)
                rows.slide(
                    band_end
                    if raw_note is not None
                    else max(
                        band_end,
                        plain_air_step or 0,
                        self._tick_step(self._body_end_tick(note), index),
                    ),
                    index,
                    BAND_ENDED,
                )
            elif kind is LxchuObjectKind.CRUSH:
                if raw_note is not None:
                    sample_steps: list[int] = []
                    for part, sample in enumerate(raw_note.samples):
                        step = self._air_step(
                            sample.position.time_ms,
                            7,
                            from_step=active,
                        )
                        sample_steps.append(step)
                        rows.judgments.append(
                            self._judge_at(
                                step=step,
                                note_index=index,
                                component=LxchuJudgeComponent.NOTE,
                                phase=1,
                                element=True,
                            )
                        )
                        self._model_visibility(
                            rows,
                            note=index,
                            part=part,
                            spawn=spawn,
                            active=active,
                            hide=step,
                        )
                    rows.air_band(active, index, 0)
                    raw_end = self._ladder_end_step(index, note)
                    rows.air_band(
                        max([raw_end, *sample_steps]),
                        index,
                        BAND_ENDED,
                    )
                else:
                    samples = self._crush_sample_ticks(note)
                    for sample in samples:
                        step = self._air_step(
                            self.score.timeline.ms_at_tick(sample),
                            7,
                            from_step=active,
                        )
                        rows.judgments.append(
                            self._judge_at(
                                step=step,
                                note_index=index,
                                component=LxchuJudgeComponent.NOTE,
                                phase=1,
                                element=True,
                            )
                        )
                        part = samples.index(sample)
                        self._model_visibility(
                            rows,
                            note=index,
                            part=part,
                            spawn=spawn,
                            active=active,
                            hide=step,
                        )
                    rows.air_band(active, index, 0)
                    raw_end = self._ladder_end_step(index, note)
                    end = max(
                        [
                            raw_end,
                            *(
                                self._air_step(
                                    self.score.timeline.ms_at_tick(sample),
                                    7,
                                    from_step=active,
                                )
                                for sample in samples
                            ),
                        ]
                    )
                    rows.air_band(end, index, BAND_ENDED)

            air_slide = next(
                (item for item in note.attachments if isinstance(item, LxchuAirSlide)),
                None,
            )
            air_holds = [
                item for item in note.attachments if isinstance(item, LxchuAirHold)
            ]
            if plain_air is not None:
                step = plain_air_step
                assert step is not None
                rows.judgments.append(
                    self._judge_at(
                        step=step,
                        note_index=index,
                        component=LxchuJudgeComponent.AIR,
                        phase=0,
                        part=LxchuJudgePart.SECONDARY,
                    )
                )
                self._model_visibility(
                    rows,
                    note=index,
                    part=PLAIN_AIR_PART,
                    spawn=spawn,
                    active=active,
                    hide=step,
                )
            if air_slide is not None:
                parent_ms = self.score.timeline.ms_at_tick(self._parent_air_tick(note))
                head = self._air_step(
                    parent_ms,
                    self._air_row(note),
                    from_step=active,
                )
                rows.judgments.append(
                    self._judge_at(
                        step=head,
                        note_index=index,
                        component=LxchuJudgeComponent.AIR_SLIDE,
                        phase=0,
                        part=LxchuJudgePart.SECONDARY,
                    )
                )
                self._model_visibility(
                    rows,
                    note=index,
                    part=AIR_SLIDE_HEAD_PART,
                    spawn=spawn,
                    active=active,
                    hide=head,
                )
                element_steps: list[int] = []
                if raw_note is not None:
                    for seg_index, joint in enumerate(raw_note.secondary_joints):
                        if not joint.flag:
                            continue
                        step = self._air_step(
                            joint.position.time_ms,
                            6,
                            from_step=active,
                        )
                        element_steps.append(step)
                        final = seg_index == len(raw_note.secondary_joints) - 1
                        rows.judgments.append(
                            self._judge_at(
                                step=step,
                                note_index=index,
                                component=LxchuJudgeComponent.AIR_SLIDE,
                                phase=2 if final else 1,
                                part=LxchuJudgePart.SECONDARY,
                                element=True,
                            )
                        )
                        for model in (seg_index * 2, seg_index * 2 + 1):
                            self._model_visibility(
                                rows,
                                note=index,
                                part=model,
                                spawn=spawn,
                                active=active,
                                hide=step,
                            )
                else:
                    for seg_index, segment in enumerate(air_slide.segments):
                        if not segment.shown:
                            continue
                        step = self._air_step(
                            self.score.timeline.ms_at_tick(segment.end_tick),
                            6,
                            from_step=active,
                        )
                        element_steps.append(step)
                        final = seg_index == len(air_slide.segments) - 1
                        rows.judgments.append(
                            self._judge_at(
                                step=step,
                                note_index=index,
                                component=LxchuJudgeComponent.AIR_SLIDE,
                                phase=2 if final else 1,
                                part=LxchuJudgePart.SECONDARY,
                                element=True,
                            )
                        )
                        for model in (seg_index * 2, seg_index * 2 + 1):
                            self._model_visibility(
                                rows,
                                note=index,
                                part=model,
                                spawn=spawn,
                                active=active,
                                hide=step,
                            )
                air_slide_terminal = air_slide.segments[-1].end_tick
                air_slide_open = not air_slide.segments[-1].shown
                if raw_note is not None:
                    for tick in raw_note.secondary_ticks:
                        if not tick.judged:
                            continue
                        rows.judgments.append(
                            self._judge_at(
                                step=self._air_tick_step_ms(
                                    tick.position.time_ms,
                                    index,
                                ),
                                note_index=index,
                                component=LxchuJudgeComponent.AIR_SLIDE,
                                phase=1,
                                part=LxchuJudgePart.SECONDARY,
                                element=False,
                            )
                        )
                else:
                    for tick, _flag in self._air_slide_ticks(air_slide):
                        if air_slide_open and self._late_tick_suppressed(
                            tick,
                            air_slide_terminal,
                        ):
                            continue
                        if tutorial and tutorial_hidden(tick):
                            continue
                        rows.judgments.append(
                            self._judge_at(
                                step=self._air_tick_step(tick, index),
                                note_index=index,
                                component=LxchuJudgeComponent.AIR_SLIDE,
                                phase=1,
                                part=LxchuJudgePart.SECONDARY,
                                element=False,
                            )
                        )
                rows.air_band(active, index, 0)
                if raw_note is not None:
                    end = max(
                        [
                            head,
                            *(
                                self._air_tick_step_ms(
                                    tick.position.time_ms,
                                    index,
                                )
                                for tick in raw_note.secondary_ticks
                            ),
                            *element_steps,
                        ],
                        default=head,
                    )
                else:
                    end = max(
                        [head, timed.end_step + 1, *element_steps],
                        default=head,
                    )
                row = self._air_row(note)
                head_frames = _f32(_f32(parent_ms) * _f32(0.06))
                tail_frames = _f32(
                    _f32(
                        self.score.timeline.ms_at_tick(air_slide.segments[-1].end_tick)
                    )
                    * _f32(0.06)
                )
                centre = (
                    _f32(self._config_float(0x87C))
                    if self.settings.judge_config is not None
                    else 0.0
                )
                head_early = self._air_early(row)
                hold_end = _f32(_f32(tail_frames - head_frames) + centre)
                rows.air_band(max(active, head - 1), index, 1)
                for step in range(max(active, head), end):
                    mode = self._air_hold_mode(
                        held_frames=_f32(_f32(step * 0.5) - centre),
                        hold_start=_f32(head_frames + self._judge_timing_offset()),
                        head_early=head_early,
                        centre=centre,
                        hold_end=hold_end,
                    )
                    rows.air_band(step, index, mode)
                rows.air_band(end, index, BAND_ENDED)
            if air_holds:
                parent_ms = self.score.timeline.ms_at_tick(self._parent_air_tick(note))
                head = self._air_step(
                    parent_ms,
                    self._air_row(note),
                    from_step=active,
                )
                hold_elements = air_hold_element_ticks(tuple(air_holds))
                raw_element_times = (
                    tuple(joint.position.time_ms for joint in raw_note.secondary_joints)
                    + ((raw_note.air_end.time_ms,) if raw_note.flag_24 else ())
                    if raw_note is not None
                    else None
                )
                final_ms = self.score.timeline.ms_at_tick(air_holds[-1].end_tick)
                final_step = self._air_step(final_ms, 6, from_step=active)
                raw_tick_steps = (
                    tuple(
                        self._air_tick_step_ms(
                            tick.position.time_ms,
                            index,
                        )
                        for tick in raw_note.secondary_ticks
                    )
                    if raw_note is not None
                    else ()
                )
                raw_element_steps = (
                    tuple(
                        self._air_step(time_ms, 6, from_step=active)
                        for time_ms in raw_element_times
                    )
                    if raw_element_times is not None
                    else ()
                )
                hold_end_step = (
                    max(
                        [head, *raw_tick_steps, *raw_element_steps],
                        default=head,
                    )
                    if raw_note is not None
                    else final_step
                )
                rows.judgments.append(
                    self._judge_at(
                        step=head,
                        note_index=index,
                        component=LxchuJudgeComponent.AIR_HOLD,
                        phase=0,
                        part=LxchuJudgePart.SECONDARY,
                    )
                )
                self._model_visibility(
                    rows,
                    note=index,
                    part=AIR_HOLD_HEAD_PART,
                    spawn=spawn,
                    active=active,
                    hide=head,
                )
                for part in (
                    AIR_HOLD_PLAIN_PART,
                    AIR_HOLD_BODY_PART,
                    AIR_HOLD_TAIL_PART,
                ):
                    self._model_visibility(
                        rows,
                        note=index,
                        part=part,
                        spawn=spawn,
                        active=active,
                        hide=hold_end_step,
                    )
                air_hold_terminal = air_holds[-1].end_tick
                air_hold_open = not air_holds[-1].shown
                if raw_note is not None:
                    for tick in raw_note.secondary_ticks:
                        if not tick.judged:
                            continue
                        rows.judgments.append(
                            self._judge_at(
                                step=self._air_tick_step_ms(
                                    tick.position.time_ms,
                                    index,
                                ),
                                note_index=index,
                                component=LxchuJudgeComponent.AIR_HOLD,
                                phase=1,
                                part=LxchuJudgePart.SECONDARY,
                            )
                        )
                else:
                    for tick, _flag in self._air_hold_ticks(note.attachments):
                        if air_hold_open and self._late_tick_suppressed(
                            tick,
                            air_hold_terminal,
                        ):
                            continue
                        if tutorial and tutorial_hidden(tick):
                            continue
                        rows.judgments.append(
                            self._judge_at(
                                step=self._air_tick_step(tick, index),
                                note_index=index,
                                component=LxchuJudgeComponent.AIR_HOLD,
                                phase=1,
                                part=LxchuJudgePart.SECONDARY,
                            )
                        )
                for element_index in range(
                    len(raw_element_times)
                    if raw_element_times is not None
                    else len(hold_elements)
                ):
                    if raw_element_times is not None:
                        step = raw_element_steps[element_index]
                        final = element_index == len(raw_element_times) - 1
                    else:
                        step = self._air_step(
                            self.score.timeline.ms_at_tick(
                                hold_elements[element_index]
                            ),
                            6,
                            from_step=active,
                        )
                        final = element_index == len(hold_elements) - 1
                    rows.judgments.append(
                        self._judge_at(
                            step=step,
                            note_index=index,
                            component=LxchuJudgeComponent.AIR_HOLD,
                            phase=2 if final else 1,
                            part=LxchuJudgePart.SECONDARY,
                            element=True,
                        )
                    )
                    for model in (
                        element_index * 2,
                        element_index * 2 + 1,
                    ):
                        self._model_visibility(
                            rows,
                            note=index,
                            part=model,
                            spawn=spawn,
                            active=active,
                            hide=step,
                        )
                rows.air_band(spawn, index, 0)
                rows.air_band(spawn + 1, index, BAND_ENDED)
                rows.air_band(active, index, 0)
                row = self._air_row(note)
                head_frames = _f32(_f32(parent_ms) * _f32(0.06))
                tail_frames = _f32(_f32(final_ms) * _f32(0.06))
                centre = (
                    _f32(self._config_float(0x87C))
                    if self.settings.judge_config is not None
                    else 0.0
                )
                hold_start = _f32(head_frames + self._judge_timing_offset())
                hold_end = _f32(_f32(tail_frames - head_frames) + centre)
                head_early = self._air_early(row)
                for step in range(active, hold_end_step):
                    mode = self._air_hold_mode(
                        held_frames=_f32(_f32(step * 0.5) - centre),
                        hold_start=hold_start,
                        head_early=head_early,
                        centre=centre,
                        hold_end=hold_end,
                    )
                    rows.air_band(step, index, mode)
                rows.air_band(hold_end_step, index, BAND_ENDED)

        return rows

    @staticmethod
    def _dedupe_states(
        rows: list[tuple[int, int, int, int]],
        *,
        initial: int | None,
    ) -> tuple[tuple[int, int, int], ...]:
        by_note: dict[int, list[tuple[int, int, int, int]]] = {}
        for step, note, state, sequence in rows:
            by_note.setdefault(note, []).append((step, note, state, sequence))
        out: list[tuple[int, int, int]] = []
        for note in sorted(by_note):
            previous = initial
            for step, _, state, _ in sorted(
                by_note[note],
                key=lambda item: (item[0], item[3]),
            ):
                if state == previous and state != BAND_ENDED:
                    continue
                if state == BAND_ENDED and previous == BAND_ENDED:
                    continue
                out.append((step, note, state))
                previous = state
        out.sort(key=lambda item: item[0])
        return tuple(out)

    def _air_model_events(
        self,
        rows: _BakeRows,
    ) -> tuple[LxchuAirModelEvent, ...]:
        if self.c2s is not None:

            def model_slot(note_index: int, part: int) -> int:
                note = self.score.notes[note_index]
                if note.kind is LxchuObjectKind.CRUSH and part < SLIDE_JOINT_PART_BASE:
                    return 8
                if part in {GROUND_MAIN_PART, GROUND_TAIL_PART} or (
                    SLIDE_JOINT_PART_BASE <= part < SLIDE_JOINT_PART_BASE + 0x1000
                ):
                    return 8
                return 9

            ordered: list[tuple[int, int, int, bool, int, int, int]] = []
            for event in rows.air_models:
                step, note, part, shown, sequence, phase = event
                kind = self.score.notes[note].kind
                if phase == 2 and kind is LxchuObjectKind.FLICK:
                    continue
                if (
                    phase == 2
                    and kind is LxchuObjectKind.SLIDE
                    and SLIDE_JOINT_PART_BASE <= part < SLIDE_JOINT_PART_BASE + 0x1000
                ):
                    continue
                rank = self._object_ranks[(note, model_slot(note, part))]
                order = sequence
                if self.c2s.raw_notes[note].secondary_type == 5:
                    if phase == 2 or not shown:
                        order = {
                            AIR_HOLD_HEAD_PART: 0,
                            AIR_HOLD_PLAIN_PART: 1,
                            AIR_HOLD_BODY_PART: 2,
                            AIR_HOLD_TAIL_PART: 3,
                        }.get(part, 4 + part)
                    else:
                        if part == AIR_HOLD_PLAIN_PART:
                            order = 0
                        elif part == AIR_HOLD_HEAD_PART:
                            order = 1
                        elif part < GROUND_TAIL_PART:
                            order = 2 + part
                        elif part == AIR_HOLD_TAIL_PART:
                            order = 20_000
                        elif part == AIR_HOLD_BODY_PART:
                            order = 20_001
                ordered.append((step, phase, rank, shown, note, part, order))
            ordered.sort(key=lambda item: (item[0], item[1], item[2], item[6]))
            c2s_states: dict[tuple[int, int], bool] = {}
            c2s_events: list[LxchuAirModelEvent] = []
            for step, _phase, _rank, shown, note, part, _sequence in ordered:
                key = (note, part)
                if key in c2s_states and c2s_states[key] == shown:
                    continue
                c2s_states[key] = shown
                c2s_events.append(
                    LxchuAirModelEvent(step * STEP_SECONDS, note, part, shown)
                )
            return tuple(c2s_events)

        by_key: dict[tuple[int, int], list[tuple[int, int, bool]]] = {}
        for step, note, part, shown, sequence, _phase in rows.air_models:
            by_key.setdefault((note, part), []).append((step, sequence, shown))
        events: list[LxchuAirModelEvent] = []
        for (note, part), states in sorted(by_key.items()):
            previous: bool | None = None
            for step, _, shown in sorted(states, key=lambda item: (item[0], item[1])):
                if shown == previous:
                    continue
                events.append(
                    LxchuAirModelEvent(step * STEP_SECONDS, note, part, shown)
                )
                previous = shown
        events.sort(key=lambda item: (item.time_seconds, item.note, item.part))
        return tuple(events)

    def _air_band_events(
        self,
        rows: _BakeRows,
    ) -> tuple[LxchuAirBandEvent, ...]:
        return tuple(
            LxchuAirBandEvent(step * STEP_SECONDS, note, mode)
            for step, note, mode in self._dedupe_states(
                rows.air_bands,
                initial=BAND_ENDED,
            )
        )

    def _band_events(
        self,
        rows: _BakeRows,
    ) -> tuple[LxchuBandEvent, ...]:
        return tuple(
            LxchuBandEvent(step * STEP_SECONDS, note, state)
            for step, note, state in self._dedupe_states(
                rows.bands,
                initial=0,
            )
        )

    def _slide_events(
        self,
        rows: _BakeRows,
    ) -> tuple[LxchuSlideEvent, ...]:
        return tuple(
            LxchuSlideEvent(step * STEP_SECONDS, note, mode)
            for step, note, mode in self._dedupe_states(
                rows.slides,
                initial=None,
            )
        )

    def _visible_note(
        self,
        timed: LxchuTimedNote,
        step: int,
        time_ms: float,
    ) -> LxchuVisibleNote | None:
        remove_step = self._note_removal_steps[timed.index]
        if step >= remove_step:
            return None
        note = timed.note
        head_visible = (
            step >= timed.spawn_step + ACTIVE_AFTER
            and step < self._head_steps.get(timed.index, remove_step)
        )
        tail_visible = (
            note.kind
            in {
                LxchuObjectKind.HOLD,
                LxchuObjectKind.SLIDE,
                LxchuObjectKind.CRUSH,
                LxchuObjectKind.SLA,
            }
            and step < remove_step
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

    def _judgment_type(self, item: LxchuJudgment) -> int:
        """对应 ``sweep/score.ts::judgmentType``。"""
        if item.part is LxchuJudgePart.SECONDARY:
            return 3
        note = self.score.notes[item.note_index]
        if note.kind in {
            LxchuObjectKind.HOLD,
            LxchuObjectKind.SLIDE,
        }:
            if item.phase == 0:
                return 4 if note.ex_effect is not None else 0
            return 1 if note.kind is LxchuObjectKind.HOLD else 2
        return {
            LxchuObjectKind.TAP: 4 if note.ex_effect is not None else 0,
            LxchuObjectKind.FLICK: 6,
            LxchuObjectKind.MINE: 11,
            LxchuObjectKind.CRUSH: 9,
            LxchuObjectKind.SLA: 12,
        }[note.kind]

    def _score_prefixes(
        self,
        judgments: tuple[LxchuJudgment, ...],
    ) -> tuple[
        tuple[int, ...],
        tuple[int, ...],
        tuple[float, ...],
        tuple[tuple[int, int, int, int], ...],
    ]:
        """逐 judgment 复刻 ``createScoreKeeper`` 的 score/combo/gauge/counts。"""
        type_category = (0, 1, 2, 3, 0, 3, 4, 3, 3, 3, 3, 0, 3)
        type_gauge_kind = (0, 1, 2, 3, 4, 5, 6, 7, 5, 7, 7, 8, 7)
        gauge_kind_weight = (100, 50, 50, 100, 100, 100, 100, 100, 100)
        grade_gauge_gain = (0, 10, 80, 100, 100)
        grade_weight = (0, 50, 100, 101, 101)
        score_scale = 1_010_000
        combo_limit = 99_999
        per_category = [0] * 5
        per_kind = [0] * len(gauge_kind_weight)
        types = [self._judgment_type(item) for item in judgments]
        for item_type in types:
            per_category[type_category[item_type]] += 1
            per_kind[type_gauge_kind[item_type]] += 1
        denominator = sum(value * grade_weight[3] for value in per_category)
        gauge_weights = sum(
            count * gauge_kind_weight[index] * 0.01
            for index, count in enumerate(per_kind)
        )
        per_weight = 12_000.0 / gauge_weights if gauge_weights else 0.0

        graded = [[0] * 5 for _ in range(5)]
        weighted = [0] * 5
        score = 0
        combo = 0
        gauge = 0.0
        gauge_empty = True
        counts = [0, 0, 0, 0]
        score_prefix = [0]
        combo_prefix = [0]
        gauge_prefix = [0.0]
        count_prefix: list[tuple[int, int, int, int]] = [(0, 0, 0, 0)]
        for item_type, grade in zip(types, (item.result for item in judgments)):
            category = type_category[item_type]
            graded[category][grade] += 1
            weighted[category] = sum(
                grade_weight[index] * value
                for index, value in enumerate(graded[category])
            )
            if denominator:
                score = (sum(weighted) * score_scale // denominator) & 0xFFFFFFFF
            combo = min(combo + 1, combo_limit)
            share = gauge_kind_weight[type_gauge_kind[item_type]] * 0.01 * per_weight
            gauge += grade_gauge_gain[grade] * share * 0.01
            if gauge_empty and gauge > 0:
                gauge_empty = False
                gauge += 0.0001
            gauge = max(0.0, min(12_000.0, gauge))
            if gauge <= 0:
                gauge_empty = True
            counts = [
                sum(graded[index][4] + graded[index][3] for index in range(5)),
                sum(graded[index][2] for index in range(5)),
                sum(graded[index][1] for index in range(5)),
                sum(graded[index][0] for index in range(5)),
            ]
            score_prefix.append(score)
            combo_prefix.append(combo)
            gauge_prefix.append(gauge)
            count_prefix.append((counts[0], counts[1], counts[2], counts[3]))
        return (
            tuple(score_prefix),
            tuple(combo_prefix),
            tuple(gauge_prefix),
            tuple(count_prefix),
        )

    def snapshot(self, step: int) -> LxchuSnapshot:
        """返回指定 step 的独立快照。"""
        time_ms = ms_for_step(step)
        if 0 <= step <= self.steps:
            table = self._visible_table_for_step(step)
            visible = tuple(
                state
                for index in self._active_records_at_step(table, step)
                if (state := self._visible_note(self.timed[index], step, time_ms))
                is not None
            )
        else:
            visible = ()
        judged = bisect_right(self._judgment_steps, step)
        return LxchuSnapshot(
            step=step,
            time_ms=time_ms,
            notes=visible,
            hud=LxchuHudState(
                score=self._score_prefix[judged],
                combo=self._combo_prefix[judged],
                gauge=self._gauge_prefix[judged],
                counts=self._count_prefix[judged],
                judged=judged,
                total=self.hud_total,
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
    "AIR_HOLD_BAR_PART",
    "AIR_HOLD_BODY_PART",
    "AIR_HOLD_CAP_PART",
    "AIR_HOLD_HEAD_PART",
    "AIR_HOLD_PLAIN_PART",
    "AIR_HOLD_TAIL_PART",
    "AIR_SLIDE_HEAD_PART",
    "BAND_ENDED",
    "DEFAULT_JUDGE_LEAD_MS",
    "DEFAULT_JUDGE_TIMING_ROW",
    "DEFAULT_MUSIC_GAIN",
    "DEFAULT_PLAY_TIMING_ROW",
    "DEFAULT_SFX_GAIN",
    "DEFAULT_SPEED",
    "DEFAULT_SPEED_ROW",
    "MUSIC_PADDING_SECONDS",
    "PLAIN_AIR_PART",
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
    "UnsupportedNoteClassError",
    "air_hold_element_ticks",
    "air_hold_tint_mode",
    "ms_for_step",
    "slide_joint_part",
    "step_for_ms",
]
