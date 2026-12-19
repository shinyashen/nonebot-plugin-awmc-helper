"""从 ``lxchu`` 自动判定生成真实 AFB effect 请求。

对应落雪 ``chart/sweep/effects.ts`` 的 ``collectRequests/writeEffectRequests``。
这里只生成 ``effects_schedule.EffectRequest``；资源图、动画、粒子与 draw packet
由 ``effects_runtime`` 消费。
"""

from __future__ import annotations

import math
from typing import Any
from dataclasses import dataclass
from collections.abc import Mapping, Iterable

from .effects_math import f32
from .note_runtime import lane_position
from .effects_schedule import EffectRequest, chart_steps
from ...games.chunithm.chart_preview.lxchu_events import (
    LxchuAir,
    LxchuNote,
    LxchuScore,
    LxchuAirSlide,
    LxchuObjectKind,
)
from ...games.chunithm.chart_preview.lxchu_lifecycle import (
    LxchuJudgment,
    LxchuLifecycle,
    LxchuJudgeComponent,
)

STEP_HZ = 120
EFFECT_DEPTH = -65.0
BEAM_Y = -15.574000358581543
AIR_HOLD_ELEMENT_Y = 15.723999977111816
HEIGHT_BASE = 1.0
HEIGHT_SCALE = 3.8934998512268066
HEIGHT_OFFSET = 0.14999961853027344
HEIGHT_STEP = 0.10000000149011612

EFFECT_GROUP = {
    "burst": 0,
    "reaction": 1,
    "text": 2,
    "slide_keep": 3,
    "section": 4,
    "beam": 5,
    "chara_local": 6,
    "chara_global": 7,
}

BURST_23 = 23
REACTION_24 = 24
TEXT_25 = 25
TEXT_26 = 26
BURST_27 = 27
REACTION_28 = 28
SLIDE_KEEP_RESOURCE = 44
BEAM_RESOURCE = 48
SECTION_RESOURCE = (8, 7, 6, 5, 4, 4, 3, 3, 2, 2, 2, 2, 2, 2, 2, 2)
WIDTH_BUCKETS = (1, 2, 3, 4, 6, 8, 16)
BURST_ROWS = 7

# ``effects.ts::RESULT_EFFECTS``: burst is per width bucket, then reaction and text.
BURST_RESOURCES: dict[int, tuple[int, ...]] = {
    0: (23, 23, 23, 23, 23, 23, 23),
    1: (0, 0, 0, 0, 0, 0, 0),
    2: (23, 23, 23, 23, 23, 23, 23),
    3: (23, 23, 23, 23, 23, 23, 23),
    4: (23, 23, 23, 23, 23, 23, 23),
    5: (23, 23, 23, 23, 23, 23, 23),
    6: (23, 23, 23, 23, 23, 23, 23),
    7: (29, 30, 31, 32, 33, 34, 35),
    8: (36, 37, 38, 39, 40, 41, 42),
    9: (29, 30, 31, 32, 33, 34, 35),
    10: (23, 23, 23, 23, 23, 23, 23),
    11: (0, 0, 0, 0, 0, 0, 0),
    12: (23, 23, 23, 23, 23, 23, 23),
    13: (45, 45, 45, 45, 45, 45, 45),
    14: (27, 27, 27, 27, 27, 27, 27),
    15: (27, 27, 27, 27, 27, 27, 27),
    16: (23, 23, 23, 23, 23, 23, 23),
    17: (23, 23, 23, 23, 23, 23, 23),
    18: (60, 60, 60, 60, 60, 60, 60),
}
REACTION_RESOURCES: dict[int, int] = {
    0: 24,
    1: 24,
    2: 24,
    3: 24,
    4: 24,
    5: 24,
    6: 24,
    14: 28,
    15: 28,
    17: 24,
}
TEXT_RESOURCES: dict[int, int] = {
    0: 25,
    1: 25,
    2: 25,
    3: 25,
    4: 25,
    5: 25,
    6: 25,
    7: 26,
    8: 26,
    9: 26,
    10: 25,
    11: 25,
    12: 26,
    13: 26,
    14: 25,
    15: 25,
    16: 25,
    17: 25,
    18: 25,
}
LABEL_Z = (0, 0, 0, 0, 0, 0, 0, -30, -30, -40, 0, -40, -40, 0, 0, 0, 0, -40, 0)

CHARA_LOCAL_RESOURCE = 22
CHARA_GLOBAL_RESOURCES = (14, 15, 16, 17, 18, 19, 20, 21)
CHARA_GLOBAL_RESOURCES_MIRROR = (14, 15, 16, 18, 17, 20, 19, 21)
CHARA_WINDOW = (2, 4, 6, 8, 2, 12, 2, 16, 2, 2, 2, 2, 2, 2, 2, 32)
CHARA_LOCAL_FRAMES = 1.0
CHARA_GLOBAL_FRAMES = 7.0
CHARA_LANES = 32
CHARA_INDEX = {
    "up": 0,
    "down": 1,
    "center": 2,
    "rcircle": 3,
    "lcircle": 4,
    "rside": 5,
    "lside": 6,
    "both": 7,
}

SLIDE_FRAMES_PER_MS = f32(0.05999999865889549)
BEAM_ANIMATION = 400
SLIDE_KEEP_ANIMATION = 1000
FLAG_MIRROR = 1
NO_DISPLAY = -1
ACTIVE_AFTER_BEGIN = 2


def effect_lane(lane: float) -> float:
    """``ladderElements.ts::effectLane`` 的 f32 顺序。"""
    return float(f32(f32(f32(lane) - f32(8.0)) * f32(4.0)))


def height_y(height: float) -> float:
    """``ladderElements.ts::heightY``。"""
    return float(
        f32(
            f32(f32(f32(height) - f32(HEIGHT_BASE)) * f32(HEIGHT_SCALE))
            + f32(HEIGHT_OFFSET)
        )
    )


def width_bucket(width: int) -> int:
    for index, limit in enumerate(WIDTH_BUCKETS):
        if 0 < width <= limit:
            return index
    return -1


def colour_of(width: int) -> int:
    return max(0, min(width, 16) - 1)


@dataclass(slots=True)
class _CharaGate:
    deadlines: list[float]
    global_deadline: float = 0.0

    @classmethod
    def create(cls) -> _CharaGate:
        return cls([0.0] * CHARA_LANES)

    def __call__(self, lane: int, width: int, now: float) -> tuple[bool, bool]:
        local = False
        if lane >= 0 and lane + width <= 16 and 1 <= width <= 16:
            half = CHARA_WINDOW[width - 1] // 2
            low = max(0, min(CHARA_LANES - 1, 2 * lane + width - half))
            high = max(0, min(CHARA_LANES - 1, 2 * lane - 1 + width + half))
            local = True
            for index in range(low, high):
                if self.deadlines[index] > now:
                    local = False
                    break
            if local:
                value = float(f32(now + CHARA_LOCAL_FRAMES))
                for index in range(low, high + 1):
                    self.deadlines[index] = value
        opened = self.global_deadline <= now
        if opened:
            self.global_deadline = float(f32(now + CHARA_GLOBAL_FRAMES))
        return local, opened


@dataclass(frozen=True, slots=True)
class EffectRequestPlan:
    """完整谱面的请求与显式未覆盖项。"""

    requests: tuple[EffectRequest, ...]
    possible_resources: tuple[int, ...]
    unsupported: tuple[str, ...]
    chara_resources: Mapping[int, int]
    steps: int


@dataclass(frozen=True, slots=True)
class _EffectItem:
    """上游 ``sweep/effects.ts::Item`` 的 spawn 或 judgment 行。"""

    step: int
    phase: int
    order: int
    sequence: int
    note: LxchuNote
    judgment: LxchuJudgment | None


class _Collector:
    def __init__(
        self,
        score: LxchuScore,
        lifecycle: LxchuLifecycle,
        steps: int,
    ) -> None:
        self.score = score
        self.lifecycle = lifecycle
        self.steps = steps
        self.requests: list[EffectRequest] = []
        self.unsupported: set[str] = set()
        self.chara_gate = _CharaGate.create()
        self.toggle = 0
        self.chara_resources: dict[int, int] = {}
        self._slide_tick_lanes: dict[int, tuple[float, ...]] = {}
        self._slide_tick_cursor: dict[int, int] = {}
        self._sequence = 0
        self._phase = 0

    def _push(
        self,
        *,
        step: int,
        order: int,
        group: int,
        resource: int,
        animation: int = 100,
        display_state: int = 0,
        x: float = 0.0,
        y: float = 0.0,
        z: float = EFFECT_DEPTH,
        scale_x: float = 1.0,
        mirror: bool = False,
        active_step: int | None = None,
        stop_step: int | None = None,
        moves: tuple[Any, ...] = (),
    ) -> None:
        if step >= self.steps:
            return
        self._sequence += 1
        self.requests.append(
            EffectRequest(
                step=step,
                phase=self._phase,
                order=order,
                sequence=self._sequence,
                group=group,
                resource_id=resource,
                animation=animation,
                display_state=display_state,
                position=(x, y, z),
                scale=(scale_x, 1.0, 1.0),
                mirror=mirror,
                active_step=active_step,
                stop_step=stop_step,
                moves=moves,
            )
        )

    def _result(
        self,
        *,
        step: int,
        order: int,
        kind: int,
        lane: int,
        width: int,
        x: float | None = None,
        y: float = 0.0,
        mirror: bool = False,
    ) -> None:
        x = lane_position(lane, width) if x is None else x
        text = TEXT_RESOURCES.get(kind)
        if text is None:
            self.unsupported.add(f"result kind {kind}")
            return
        self._push(
            step=step,
            order=order,
            group=EFFECT_GROUP["text"],
            resource=text,
            x=x,
            y=0.0 if kind in {12, 13} else y,
            z=float(f32(EFFECT_DEPTH + LABEL_Z[kind])),
        )
        bucket = width_bucket(width)
        burst = 0 if bucket < 0 else BURST_RESOURCES[kind][bucket]
        if burst:
            scale_x = (
                float(f32(f32(width) / f32(WIDTH_BUCKETS[bucket])))
                if 7 <= kind <= 9 and bucket >= 0
                else 1.0
            )
            self._push(
                step=step,
                order=order,
                group=EFFECT_GROUP["burst"],
                resource=burst,
                x=x,
                y=y,
                scale_x=scale_x,
                mirror=mirror,
            )
        reaction = REACTION_RESOURCES.get(kind)
        if reaction is not None and not 2 <= kind <= 6:
            self._push(
                step=step,
                order=order,
                group=EFFECT_GROUP["reaction"],
                resource=reaction,
                x=x,
                y=y,
                mirror=mirror,
            )

    def _chara(
        self,
        *,
        note: LxchuNote,
        step: int,
        order: int,
    ) -> None:
        index = CHARA_INDEX.get(note.ex_effect or "")
        if index is None:
            return
        resource = CHARA_GLOBAL_RESOURCES[index]
        self.chara_resources[note.start_tick] = resource
        local, opened = self.chara_gate(note.lane, note.width, step * 0.5)
        if local:
            self._push(
                step=step,
                order=order,
                group=EFFECT_GROUP["chara_local"],
                resource=CHARA_LOCAL_RESOURCE,
                display_state=1,
                x=lane_position(note.lane, note.width),
            )
        if opened:
            self._push(
                step=step,
                order=order,
                group=EFFECT_GROUP["chara_global"],
                resource=resource,
                z=0.0,
            )

    def _section(
        self,
        *,
        step: int,
        order: int,
        width: int,
        x: float,
        y: float,
    ) -> None:
        colour = colour_of(width)
        self._push(
            step=step,
            order=order,
            group=EFFECT_GROUP["section"],
            resource=SECTION_RESOURCE[colour],
            display_state=NO_DISPLAY,
            x=x,
            y=y,
        )
        self._push(
            step=step,
            order=order,
            group=EFFECT_GROUP["beam"],
            resource=BEAM_RESOURCE,
            animation=BEAM_ANIMATION,
            display_state=NO_DISPLAY,
            x=x,
            y=BEAM_Y,
        )

    def _slide_moves(self, note: LxchuNote) -> tuple[Any, ...]:
        from .effects_runtime import EffectMove

        result: list[EffectMove] = []
        start_ms = self.score.timeline.ms_at_tick(note.start_tick)
        end_ms = self.score.timeline.ms_at_tick(note.end_tick)
        start_step = math.ceil(start_ms * STEP_HZ / 1000.0)
        end_step = math.ceil(end_ms * STEP_HZ / 1000.0)
        for step in range(start_step, end_step):
            now_frames = step * 0.5
            result.append(
                EffectMove(
                    step,
                    (self._slide_path(note, now_frames), 0.0, EFFECT_DEPTH),
                )
            )
        return tuple(result)

    def _slide_path(self, note: LxchuNote, now: float) -> float:
        return self._segment_path(
            start_tick=note.start_tick,
            lane=note.lane,
            width=note.width,
            segments=note.segments,
            now=now,
        )

    def _slide_tick_lane_series(self, note: LxchuNote) -> tuple[float, ...]:
        """复刻 ``c2s/score/postProcess.ts::slideTicks`` 写入的 tick lane。

        结果 TAP 的 x 不是按秒重采样 band 路径，而是按 canonical tick 的整数
        插值写入的 ``tick[0x18]``；两者在控制 tick 和变速边界会不同。
        """

        def centre(lane: int, width: int) -> float:
            return float(f32(f32(f32(lane) + f32(f32(width) * f32(0.5)))))

        result: list[float] = []
        previous_tick = note.start_tick
        current_tick = note.start_tick
        previous_lane = note.lane
        previous_width = note.width
        for index, segment in enumerate(note.segments):
            interval = self.lifecycle._judge_interval_at(  # pyright: ignore[reportPrivateUsage]
                previous_tick
            )
            if index == 0:
                current_tick = previous_tick + interval
            elif note.segments[index - 1].shown:
                result.append(centre(previous_lane, previous_width))
                current_tick = previous_tick + interval
            first_centre = centre(previous_lane, previous_width)
            second_centre = centre(segment.lane, segment.width)
            span = segment.end_tick - previous_tick
            inverse = float(f32(f32(1.0) / f32(float(span))))
            while current_tick < segment.end_tick:
                a = float(f32(f32(f32(segment.end_tick - current_tick)) * first_centre))
                b = float(f32(f32(f32(current_tick - previous_tick)) * second_centre))
                result.append(float(f32(f32(f32(b + a)) * inverse)))
                current_tick += self.lifecycle._judge_interval_at(  # pyright: ignore[reportPrivateUsage]
                    current_tick
                )
            previous_tick = segment.end_tick
            previous_lane = segment.lane
            previous_width = segment.width
        result.append(centre(previous_lane, previous_width))
        if note.attachments:
            result.pop()
        return tuple(result)

    def _slide_tick_lane(self, note: LxchuNote, order: int) -> float:
        lanes = self._slide_tick_lanes.get(order)
        if lanes is None:
            lanes = self._slide_tick_lane_series(note)
            self._slide_tick_lanes[order] = lanes
        cursor = self._slide_tick_cursor.get(order, 0)
        if cursor >= len(lanes):
            raise ValueError(f"SLIDE {order} 的 tick lane 数量不足")
        self._slide_tick_cursor[order] = cursor + 1
        return lanes[cursor]

    def _segment_path(
        self,
        *,
        start_tick: int,
        lane: int,
        width: int,
        segments: Iterable[Any],
        now: float,
    ) -> float:
        path_segments: list[tuple[float, float, float, float]] = []
        time = f32(
            f32(self.score.timeline.ms_at_tick(start_tick)) * SLIDE_FRAMES_PER_MS
        )
        current_lane = float(lane)
        current_width = width
        for segment in segments:
            next_time = f32(
                f32(self.score.timeline.ms_at_tick(segment.end_tick))
                * SLIDE_FRAMES_PER_MS
            )
            path_segments.append(
                (
                    float(time),
                    float(next_time),
                    current_lane + current_width * 0.5,
                    segment.lane + segment.width * 0.5,
                )
            )
            current_lane = float(segment.lane)
            current_width = segment.width
            time = next_time
        if not path_segments:
            return effect_lane(lane + width * 0.5)
        start_time, end_time, from_lane, next_lane = path_segments[0]
        for item in path_segments:
            if item[0] <= now < item[1]:
                start_time, end_time, from_lane, next_lane = item
                break
        before = max(0.0, now - start_time)
        after = max(0.0, end_time - now)
        span = f32(before + after)
        if abs(span) < 0.0010000000474974513:
            centre = from_lane
        else:
            centre = (
                f32(f32(f32(from_lane) * after) + f32(f32(next_lane) * before)) / span
            )
        return effect_lane(float(centre))

    def collect(self) -> EffectRequestPlan:
        events_by_note: dict[int, list[LxchuJudgment]] = {}
        for judgment in self.lifecycle.judgments:
            events_by_note.setdefault(judgment.note_index, []).append(judgment)
        judgments_by_note = {
            index: tuple(
                sorted(
                    items,
                    key=lambda item: (
                        item.step,
                        item.part.value,
                        item.phase,
                        item.control,
                        item.element,
                        not item.submitted,
                    ),
                )
            )
            for index, items in events_by_note.items()
        }

        # ``effectSweep`` 的 possibleResources 还包含当前 chara gate 未放行的候选。
        possible_resources: set[int] = set()
        for note in self.score.notes:
            direction = CHARA_INDEX.get(note.ex_effect or "")
            if direction is not None:
                possible_resources.add(CHARA_GLOBAL_RESOURCES[direction])
                possible_resources.add(CHARA_LOCAL_RESOURCE)

        items: list[_EffectItem] = []
        for index, timed in enumerate(self.lifecycle.timed):
            note = timed.note
            if note.kind in {LxchuObjectKind.SLIDE, LxchuObjectKind.FLICK}:
                items.append(
                    _EffectItem(
                        step=timed.spawn_step,
                        phase=2,
                        order=index,
                        sequence=0,
                        note=note,
                        judgment=None,
                    )
                )
        for index, timed in enumerate(self.lifecycle.timed):
            for sequence, judgment in enumerate(judgments_by_note.get(index, ())):
                items.append(
                    _EffectItem(
                        step=judgment.step,
                        # 判定 emission 统一属于 PHASE.tick；生命周期 phase 只决定
                        # 选择哪种结果，不作为 effect request 的排序 phase。
                        phase=0,
                        order=index,
                        sequence=sequence,
                        note=timed.note,
                        judgment=judgment,
                    )
                )

        # 上游 effects.ts::collectRequests 的精确顺序：step、phase、order、sequence。
        items.sort(
            key=lambda item: (
                item.step,
                item.phase,
                item.order,
                item.sequence,
            )
        )
        for item in items:
            self._phase = item.phase
            if item.judgment is None:
                self._write_spawn(item.note, item.step, item.order)
            else:
                self._write_note_judgment(
                    note=item.note,
                    judgment=item.judgment,
                    order=item.order,
                )
        possible_resources.update(request.resource_id for request in self.requests)
        return EffectRequestPlan(
            requests=tuple(self.requests),
            possible_resources=tuple(sorted(possible_resources)),
            unsupported=tuple(sorted(self.unsupported)),
            chara_resources=dict(self.chara_resources),
            steps=self.steps,
        )

    def _write_spawn(self, note: LxchuNote, step: int, order: int) -> None:
        """写 SLIDE/FLICK 的 spawn 行。"""
        if note.kind is LxchuObjectKind.FLICK:
            self.toggle = 1
            return
        if note.kind is not LxchuObjectKind.SLIDE:
            return
        judgments = tuple(
            item for item in self.lifecycle.judgments if item.note_index == order
        )
        first_submitted = next(
            (item for item in judgments if item.phase == 0 and item.submitted),
            None,
        )
        tail = max(
            (item.step for item in judgments if item.phase == 2),
            default=self.lifecycle.timed[order].end_step,
        )
        self._push(
            step=step,
            order=order,
            group=EFFECT_GROUP["slide_keep"],
            resource=SLIDE_KEEP_RESOURCE,
            animation=SLIDE_KEEP_ANIMATION,
            display_state=1,
            x=lane_position(note.lane, note.width),
            active_step=(
                first_submitted.step + ACTIVE_AFTER_BEGIN
                if first_submitted is not None
                else None
            ),
            stop_step=tail,
            moves=self._slide_moves(note),
        )

    def _write_note_judgment(
        self,
        *,
        note: LxchuNote,
        judgment: LxchuJudgment,
        order: int,
    ) -> None:
        phase = judgment.phase
        if judgment.component is LxchuJudgeComponent.AIR:
            air = next(
                (item for item in note.attachments if isinstance(item, LxchuAir)),
                None,
            )
            if air is None:
                self.unsupported.add("AIR missing attachment")
                return
            lane, width = self._air_placement(note)
            self._result(
                step=judgment.step,
                order=order,
                kind=7 if air.direction in {"up", "upright", "upleft"} else 8,
                lane=lane,
                width=width,
            )
            return
        if judgment.component is LxchuJudgeComponent.AIR_HOLD:
            if judgment.element:
                lane, width = self._air_placement(note)
                self._section(
                    step=judgment.step,
                    order=order,
                    width=width,
                    x=lane_position(lane, width),
                    y=AIR_HOLD_ELEMENT_Y,
                )
            return
        if judgment.component is LxchuJudgeComponent.AIR_SLIDE:
            self._air_slide(note, judgment, order)
            return
        kind = note.kind
        extended = note.ex_effect is not None
        if kind is LxchuObjectKind.TAP:
            result_kind = 1 if extended else 0
            self._result(
                step=judgment.step,
                order=order,
                kind=result_kind,
                lane=note.lane,
                width=note.width,
            )
            if extended:
                self._chara(
                    note=note,
                    step=judgment.step,
                    order=order,
                )
        elif kind is LxchuObjectKind.FLICK:
            side = 0 if self.toggle & 0xFF else 1
            self.toggle = side
            result_kind = 14 + side
            self._result(
                step=judgment.step,
                order=order,
                kind=result_kind,
                lane=note.lane,
                width=note.width,
                mirror=result_kind == 15,
            )
        elif kind is LxchuObjectKind.MINE:
            self._result(
                step=judgment.step,
                order=order,
                kind=17,
                lane=note.lane,
                width=note.width,
            )
        elif kind is LxchuObjectKind.HOLD:
            result_kind = int(extended) if phase == 0 else 3 if phase == 2 else 2
            self._result(
                step=judgment.step,
                order=order,
                kind=result_kind,
                lane=note.lane,
                width=note.width,
            )
            if extended and phase == 0:
                self._chara(
                    note=note,
                    step=judgment.step,
                    order=order,
                )
        elif kind is LxchuObjectKind.SLIDE:
            if phase == 0:
                self._result(
                    step=judgment.step,
                    order=order,
                    kind=int(extended),
                    lane=note.lane,
                    width=note.width,
                )
                if extended:
                    self._chara(
                        note=note,
                        step=judgment.step,
                        order=order,
                    )
            else:
                lane = self._slide_tick_lane(note, order)
                self._result(
                    step=judgment.step,
                    order=order,
                    kind=4,
                    lane=min(15, math.floor(lane)),
                    width=note.width,
                    x=effect_lane(lane),
                )
        elif kind is LxchuObjectKind.CRUSH:
            sample = self._crush_sample(note, judgment)
            self._result(
                step=judgment.step,
                order=order,
                kind=18,
                lane=note.lane,
                width=note.width,
                x=effect_lane(sample[0] + sample[1] * 0.5) if sample else None,
                y=height_y(sample[2] * HEIGHT_STEP) if sample else 0.0,
            )
        elif kind is LxchuObjectKind.SLA:
            # 上游 ``lifecycle/objects.ts::PRIMARY`` 不含 type 12/SLA，因此 SLA
            # 不会生成 ObjectRun/judge；即使 lifecycle 为 HUD 保留头部事件，
            # effect sweep 也必须静默跳过而不是标记 unsupported。
            return

    def _air_slide(
        self,
        note: LxchuNote,
        judgment: LxchuJudgment,
        order: int,
    ) -> None:
        attachment = next(
            (item for item in note.attachments if isinstance(item, LxchuAirSlide)),
            None,
        )
        if attachment is None:
            self.unsupported.add("AIR-SLIDE missing attachment")
            return
        if judgment.element:
            segment = self._event_segment(attachment.segments, judgment.step)
            if segment is None:
                self.unsupported.add("AIR-SLIDE element segment")
                return
            x = lane_position(segment.lane, segment.width)
            y = height_y(segment.height_tenths * 0.1)
            result_kind = 13 if judgment.phase == 2 else 12
            self._result(
                step=judgment.step,
                order=order,
                kind=result_kind,
                lane=segment.lane,
                width=segment.width,
                x=x,
                y=y,
            )
            self._section(
                step=judgment.step,
                order=order,
                width=segment.width,
                x=x,
                y=y,
            )
        elif judgment.phase == 0:
            lane, width = self._air_placement(note)
            self._result(
                step=judgment.step,
                order=order,
                kind=9,
                lane=lane,
                width=width,
            )
        elif not judgment.control:
            lane, width = self._air_placement(note)
            self._result(
                step=judgment.step,
                order=order,
                kind=11,
                lane=lane,
                width=width,
                x=(
                    self._segment_path(
                        start_tick=attachment.segments[0].start_tick,
                        lane=note.lane,
                        width=note.width,
                        segments=attachment.segments,
                        now=judgment.step * 0.5,
                    )
                    if attachment.segments
                    else None
                ),
            )

    def _air_placement(self, note: LxchuNote) -> tuple[int, int]:
        """AIR 在 SLIDE 上使用最后一个拐点作为全局位置。"""
        if note.kind is LxchuObjectKind.SLIDE and note.segments:
            segment = note.segments[-1]
            return segment.lane, segment.width
        return note.lane, note.width

    def _event_segment(
        self,
        segments: Iterable[Any],
        step: int,
    ) -> Any | None:
        for segment in segments:
            if (
                abs(
                    round(
                        self.score.timeline.ms_at_tick(segment.end_tick)
                        * STEP_HZ
                        / 1000.0
                    )
                    - step
                )
                <= 1
            ):
                return segment
        return None

    def _crush_sample(
        self,
        note: LxchuNote,
        judgment: LxchuJudgment,
    ) -> tuple[int, int, int] | None:
        if not note.segments:
            return note.lane, note.width, note.crush_height_tenths or 0
        for segment in note.segments:
            expected = round(
                self.score.timeline.ms_at_tick(segment.end_tick) * STEP_HZ / 1000.0
            )
            if abs(expected - judgment.step) <= 1:
                return segment.lane, segment.width, segment.height_tenths
        return None


def build_effect_requests(
    score: LxchuScore,
    lifecycle: LxchuLifecycle,
    *,
    seconds: float | None = None,
) -> EffectRequestPlan:
    """为整首谱面生成 effect 请求；传入 seconds 时只覆盖到该时点。"""
    if seconds is None:
        end_ms = max((item.end_ms for item in lifecycle.timed), default=0.0)
        steps = chart_steps(end_ms)
    else:
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("seconds 必须是非负有限数")
        steps = chart_steps(seconds * 1000.0)
    return _Collector(score, lifecycle, steps).collect()


__all__ = [
    "EFFECT_GROUP",
    "EffectRequestPlan",
    "build_effect_requests",
    "effect_lane",
    "height_y",
]
