"""AIR-HOLD、AIR-SLIDE 与 AIR band 的独立帧 packet。

语义来源：

- ``notes/airHoldParts.ts``：head/plain/body/tail/element matrix；
- ``notes/airSlideParts.ts``：head/node 模型和三层 band 资源；
- ``notes/airBand.ts``：body、ground ring、edge strips 三段式几何；
- ``notes/ladderElements.ts``：Crush marker 的高度和 width 规则。

本模块不拥有 GL 资源。输出与 ``NoteRuntime`` 相同的 mesh packet，以及
``bands_runtime.BandDraw``。任何无法由当前 lxchu 数据恢复的 observed model
state 会进入 ``unsupported``，不会用猜测状态冒充 parity。
"""

from __future__ import annotations

import math
from typing import Any, Literal, cast
from itertools import pairwise
from dataclasses import dataclass

import numpy as np

from .pack import Pack
from .note_runtime import (
    NoteInstance,
    _f32,
    note_depth,
    _model_plan,
    width_index,
    _mesh_matrix,
    _write_matrix,
    lane_position,
    _multiply_affine,
)
from .bands_runtime import BandDraw, BandVertex
from ...games.chunithm.chart_preview.lxchu_events import (
    LxchuAir,
    LxchuNote,
    LxchuScore,
    LxchuAirHold,
    LxchuAirSlide,
    LxchuObjectKind,
)
from ...games.chunithm.chart_preview.lxchu_lifecycle import (
    LxchuJudgment,
    LxchuLifecycle,
    LxchuJudgeComponent,
)

HEIGHT_BASE = np.float32(1.0)
HEIGHT_SCALE = np.float32(3.8934998512268066)
HEIGHT_OFFSET = np.float32(0.14999961853027344)
HEIGHT_STEP = np.float32(0.10000000149011612)
MODEL_SCALE_Z = np.float32(1.2999999523162842)
AIR_HOLD_ELEMENT_Y = np.float32(15.723999977111816)
NODE_TAIL_SCALE = np.float32(0.06359704583883286)
HEAD_HEIGHT_SCALE = np.float32(0.06420958042144775)
BODY_OFFSET = np.float32(9.999999747378752e-5)
HEIGHT_FACTOR = np.float32(0.25)

AIR_HOLD_HEAD = tuple(161 - index for index in range(16))
AIR_HOLD_BODY = tuple(323 - index for index in range(16))
AIR_HOLD_ELEMENT_FIRST = tuple(357 - index for index in range(16))
AIR_HOLD_ELEMENT_SECOND = tuple(373 - index for index in range(16))
AIR_HOLD_PLAIN = 306
AIR_HOLD_TAIL = 307

AIR_SLIDE_HEAD = (
    161,
    225,
    161,
    160,
    224,
    160,
    159,
    223,
    159,
    158,
    222,
    158,
    157,
    221,
    157,
    156,
    220,
    156,
    155,
    219,
    155,
    154,
    218,
    154,
    153,
    217,
    153,
    152,
    216,
    152,
    151,
    215,
    151,
    150,
    214,
    150,
    149,
    213,
    149,
    148,
    212,
    148,
    147,
    211,
    147,
    146,
    210,
    146,
)
AIR_SLIDE_NODE_FIRST = AIR_HOLD_ELEMENT_FIRST
AIR_SLIDE_NODE_SECOND = AIR_HOLD_ELEMENT_SECOND
AIR_SLIDE_BAND_RESOURCES = (7, 9, 11, 4, 4, 4, 8, 10, 12)

BAND_NEAR = np.float32(-600.0)
BAND_FAR = np.float32(50.0)
BAND_EPS = np.float32(9.999999974752427e-7)
EDGE_HALF = np.float32(18.0)
EDGE_HALF_NARROW = np.float32(12.0)
RING_COLOUR = 0x40FFFFFF
RING_HEIGHT_MAX = np.float32(15.574000358581543)
RING_SLOPE = np.float32(0.06420958042144775)
RING_SPAN = np.float32(0.10000002384185791)
RING_BASE = np.float32(0.6499999761581421)
RING_SCALE_LOW = np.float32(0.75)
RING_SCALE_HIGH = np.float32(0.6499999761581421)


class AirRuntimeError(RuntimeError):
    """AIR packet 数据不完整。"""


@dataclass(frozen=True, slots=True)
class AirUvState:
    """普通 AIR 的确定性 UV/motion 输入，供 GL renderer 更新纹理帧。"""

    note_index: int
    model: str
    direction: int
    x: float
    z: float


@dataclass(frozen=True, slots=True)
class AirEvaluateResult:
    instances: tuple[NoteInstance, ...]
    bands: tuple[BandDraw, ...]
    uv_states: tuple[AirUvState, ...]
    unsupported: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _AirPoint:
    lane: float
    width: float
    height: float
    z: float
    time_ms: float
    flag: int = 0


def _height_y(height: float) -> float:
    return float(_f32(_f32(_f32(height) - HEIGHT_BASE) * HEIGHT_SCALE) + HEIGHT_OFFSET)


def _head_height(height: float) -> float:
    return float(
        _f32(_f32(_f32(_f32(height) - HEIGHT_BASE) * HEIGHT_SCALE) * HEAD_HEIGHT_SCALE)
    )


def _ring_scale(y: float) -> float:
    if not (y > 0):
        return float(RING_SCALE_LOW)
    if not (RING_HEIGHT_MAX > y):
        return float(RING_SCALE_HIGH)
    return float(_f32(_f32(_f32(1.0 - _f32(y * RING_SLOPE)) * RING_SPAN) + RING_BASE))


def _u_coord(lane: float, width: float, lane0: float, sign: int) -> float:
    half = _f32(width * 0.5)
    edge = _f32(lane - half) if sign < 0 else _f32(half + lane)
    return float(_f32(_f32(_f32(edge - lane0) * 128.0) + 0.5))


def _clip_segments(
    points: tuple[_AirPoint, ...],
) -> list[tuple[_AirPoint, _AirPoint, float, float]]:
    result: list[tuple[_AirPoint, _AirPoint, float, float]] = []
    for first, second in pairwise(points):
        z_start = _f32(first.z)
        z_end = _f32(second.z)
        if (z_start < BAND_NEAR and z_end < BAND_NEAR) or (
            z_start > BAND_FAR and z_end > BAND_FAR
        ):
            continue
        span = _f32(z_start - z_end)
        if abs(float(span)) < float(BAND_EPS):
            continue

        def lerp(
            point: _AirPoint,
            bound: float | np.floating[Any],
            other: _AirPoint,
        ) -> _AirPoint:
            amount = float(
                np.clip(
                    _f32(_f32(bound - point.z) / span),
                    0.0,
                    1.0,
                )
            )
            inverse = 1.0 - amount
            return _AirPoint(
                lane=float(
                    _f32(_f32(point.lane * inverse) + _f32(other.lane * amount))
                ),
                width=float(
                    _f32(_f32(point.width * inverse) + _f32(other.width * amount))
                ),
                height=float(
                    _f32(_f32(point.height * inverse) + _f32(other.height * amount))
                ),
                z=float(bound),
                time_ms=float(
                    _f32(_f32(point.time_ms * inverse) + _f32(other.time_ms * amount))
                ),
                flag=point.flag,
            )

        if z_start > BAND_FAR:
            z_start = BAND_FAR
            first = lerp(first, BAND_FAR, second)
        if z_end > BAND_FAR:
            z_end = BAND_FAR
            second = lerp(second, BAND_FAR, first)
        if z_start < BAND_NEAR:
            z_start = BAND_NEAR
            first = lerp(first, BAND_NEAR, second)
        if z_end < BAND_NEAR:
            z_end = BAND_NEAR
            second = lerp(second, BAND_NEAR, first)
        result.append((first, second, float(z_start), float(z_end)))
    return result


def _quad(
    points: tuple[tuple[float, float, float, int, float, float], ...],
) -> tuple[BandVertex, ...]:
    return tuple(
        BandVertex(
            x=float(_f32(x)),
            y=float(_f32(y)),
            z=float(_f32(z)),
            color=color,
            u=float(_f32(u)),
            v=float(_f32(v)),
        )
        for x, y, z, color, u, v in points
    )


def _air_bands(
    points: tuple[_AirPoint, ...],
    *,
    profiles: tuple[str | None, str | None, str | None],
) -> tuple[BandDraw, ...]:
    segments = _clip_segments(points)
    if not segments:
        return ()
    lane0 = points[0].lane
    body: list[BandVertex] = []
    ring: list[BandVertex] = []
    edge: list[BandVertex] = []

    for first, second, z_start, z_end in segments:
        total = max(abs(float(_f32(second.time_ms - first.time_ms))), 0.001)
        v_start = 0.0
        v_end = min(1.0, abs(float(_f32(second.time_ms - first.time_ms))) / total)
        forward = z_end > z_start
        a = first
        b = second
        h_a = _f32(a.width * 0.5)
        h_b = _f32(b.width * 0.5)
        u0a = _u_coord(a.lane, a.width, lane0, -1)
        u1a = _u_coord(a.lane, a.width, lane0, 1)
        u0b = _u_coord(b.lane, b.width, lane0, -1)
        u1b = _u_coord(b.lane, b.width, lane0, 1)
        y_a = _height_y(a.height)
        y_b = _height_y(b.height)
        body_order = (
            (
                (a.lane - h_a, y_a, z_start, 0x1BFFFFFF, u0a, v_start),
                (h_a + a.lane, y_a, z_start, 0x1BFFFFFF, u1a, v_start),
                (b.lane - h_b, y_b, z_end, 0x1BFFFFFF, u0b, v_end),
                (a.lane - h_a, y_a, z_start, 0x1BFFFFFF, u0a, v_start),
                (b.lane - h_b, y_b, z_end, 0x1BFFFFFF, u0b, v_end),
                (h_b + b.lane, y_b, z_end, 0x1BFFFFFF, u1b, v_end),
            )
            if forward
            else (
                (a.lane - h_a, y_a, z_start, 0x1BFFFFFF, u0a, v_start),
                (b.lane - h_b, y_b, z_end, 0x1BFFFFFF, u0b, v_end),
                (h_a + a.lane, y_a, z_start, 0x1BFFFFFF, u1a, v_start),
                (a.lane - h_a, y_a, z_start, 0x1BFFFFFF, u0a, v_start),
                (h_a + a.lane, y_a, z_start, 0x1BFFFFFF, u1a, v_start),
                (b.lane - h_b, y_b, z_end, 0x1BFFFFFF, u0b, v_end),
            )
        )
        body.extend(_quad(body_order))

        ring_half_a = _f32(len(str(a.width)) * 0 + 24.0 * _ring_scale(y_a))
        ring_half_b = _f32(len(str(b.width)) * 0 + 24.0 * _ring_scale(y_b))
        ring.extend(
            _quad(
                (
                    (a.lane - ring_half_a, 0, z_start, RING_COLOUR, u0a, v_start),
                    (a.lane + ring_half_a, 0, z_start, RING_COLOUR, u1a, v_start),
                    (b.lane - ring_half_b, 0, z_end, RING_COLOUR, u0b, v_end),
                    (a.lane - ring_half_a, 0, z_start, RING_COLOUR, u0a, v_start),
                    (b.lane - ring_half_b, 0, z_end, RING_COLOUR, u0b, v_end),
                    (b.lane + ring_half_b, 0, z_end, RING_COLOUR, u1b, v_end),
                )
            )
        )
        edge_half = EDGE_HALF
        edge.extend(
            _quad(
                (
                    (a.lane - edge_half, y_a, z_start, 0xFFFFFFFF, 0, v_start),
                    (a.lane + edge_half, y_a, z_start, 0xFFFFFFFF, 1, v_start),
                    (b.lane - edge_half, y_b, z_end, 0xFFFFFFFF, 0, v_end),
                    (a.lane - edge_half, y_a, z_start, 0xFFFFFFFF, 0, v_start),
                    (b.lane - edge_half, y_b, z_end, 0xFFFFFFFF, 0, v_end),
                    (b.lane + edge_half, y_b, z_end, 0xFFFFFFFF, 1, v_end),
                    (a.lane - edge_half, y_a, z_start, 0xFFFFFFFF, 0, v_start),
                    (b.lane + edge_half, y_b, z_end, 0xFFFFFFFF, 1, v_end),
                    (b.lane - edge_half, y_b, z_end, 0xFFFFFFFF, 0, v_end),
                    (a.lane - edge_half, y_a, z_start, 0xFFFFFFFF, 0, v_start),
                    (a.lane + edge_half, y_a, z_start, 0xFFFFFFFF, 1, v_start),
                    (b.lane + edge_half, y_b, z_end, 0xFFFFFFFF, 1, v_end),
                )
            )
        )

    result: list[BandDraw] = []
    layers = cast(
        tuple[
            tuple[str | None, Literal["body", "centre", "pulse"], list[BandVertex]],
            ...,
        ],
        (
            (profiles[0], "body", body),
            (profiles[1], "centre", ring),
            (profiles[2], "pulse", edge),
        ),
    )
    for profile, layer, vertices in layers:
        if profile is not None and vertices:
            result.append(
                BandDraw(
                    profile=profile,
                    layer=layer,
                    vertices=tuple(vertices),
                    scalar=1.0,
                )
            )
    return tuple(result)


class AirRuntime:
    """把 lxchu 的 AIR 挂接转换成逐帧 mesh/band packet。"""

    def __init__(
        self,
        pack: Pack,
        score: LxchuScore,
        lifecycle: LxchuLifecycle | None = None,
    ) -> None:
        self.pack = pack
        self.score = score
        self.lifecycle = lifecycle or LxchuLifecycle(score)
        self._judgments: dict[
            tuple[int, LxchuJudgeComponent],
            list[LxchuJudgment],
        ] = {}
        for item in self.lifecycle.judgments:
            self._judgments.setdefault(
                (item.note_index, item.component),
                [],
            ).append(item)
        for items in self._judgments.values():
            items.sort(key=lambda item: item.step)

    def _model_instances(
        self,
        *,
        record: int,
        model_id: int,
        world: tuple[float, ...],
        depth: float,
        width: int,
    ) -> list[NoteInstance]:
        model = _model_plan(self.pack, model_id)
        key = (
            (model.initial_key & 0x8000)
            | ((model.layer << 8) & 0x7F00)
            | max(
                0,
                min(
                    255,
                    model.width_base + (width - 1) * model.width_step,
                ),
            )
        )
        return [
            NoteInstance(
                record=record,
                model=model.entry_name,
                mesh=mesh,
                pass_index=model.pass_index,
                key=key,
                depth=depth,
                world=_multiply_affine(world, _mesh_matrix(self.pack, mesh)),
                sort_joint=_mesh_matrix(self.pack, mesh),
            )
            for mesh in model.meshes
        ]

    def _parent_position(self, note: LxchuNote) -> tuple[int, int, int]:
        if note.kind is LxchuObjectKind.SLIDE and note.segments:
            last = note.segments[-1]
            return last.end_tick, last.lane, last.width
        if note.kind is LxchuObjectKind.HOLD:
            return note.end_tick, note.lane, note.width
        return note.start_tick, note.lane, note.width

    def _air_hold(
        self,
        *,
        note_index: int,
        note: LxchuNote,
        segments: list[LxchuAirHold],
        now_ms: float,
    ) -> tuple[list[NoteInstance], set[str]]:
        unsupported: set[str] = set()
        if not segments:
            return [], unsupported
        start_tick, lane, width = self._parent_position(note)
        start_ms = self.score.timeline.ms_at_tick(start_tick)
        tail_ms = self.score.timeline.ms_at_tick(segments[-1].end_tick)
        start_z = note_depth(self.score.timeline, start_ms, now_ms)
        tail_z = note_depth(self.score.timeline, tail_ms, now_ms)
        if max(start_z, tail_z) < -550.0 or min(start_z, tail_z) > 40.0:
            return [], unsupported
        x = lane_position(lane, width)
        slot = width_index(width)
        head_model = AIR_HOLD_HEAD[slot]
        head_units = _model_plan(self.pack, head_model).units or 1.0
        sx = float(_f32(width) / _f32(head_units))
        instances: list[NoteInstance] = []
        judgments = self._judgments.get(
            (note_index, LxchuJudgeComponent.AIR_HOLD),
            [],
        )
        head_done = (
            bool(judgments) and round(now_ms / (1000 / 120)) >= judgments[0].step
        )
        body_done = round(now_ms / (1000 / 120)) >= max(
            (item.step for item in judgments),
            default=0,
        )
        if not head_done:
            instances.extend(
                self._model_instances(
                    record=note_index,
                    model_id=head_model,
                    world=_write_matrix(x, 0, start_z, sx, 1.0, 1.0),
                    depth=start_z,
                    width=width,
                )
            )
        depths = [start_z, tail_z]
        element_times = [
            self.score.timeline.ms_at_tick(segment.end_tick) for segment in segments
        ]
        element_steps = [item.step for item in judgments if item.element]
        current_step = round(now_ms / (1000 / 120))
        for index, (end_ms, end_step) in enumerate(
            zip(element_times, element_steps, strict=False)
        ):
            if current_step >= end_step:
                continue
            z = note_depth(self.score.timeline, end_ms, now_ms)
            depths.append(z)
            world = _write_matrix(
                x,
                float(AIR_HOLD_ELEMENT_Y),
                z,
                sx,
                1.0,
                1.0,
            )
            for model_id in (
                AIR_HOLD_ELEMENT_FIRST[slot],
                AIR_HOLD_ELEMENT_SECOND[slot],
            ):
                instances.extend(
                    self._model_instances(
                        record=note_index,
                        model_id=model_id,
                        world=world,
                        depth=z,
                        width=width,
                    )
                )
        if not body_done and now_ms >= start_ms - 500.0:
            top = max(depths)
            low = min(depths)
            height = _f32(_f32(top - low) * HEIGHT_FACTOR)
            body_world = (
                sx,
                0.0,
                0.0,
                float(_f32(x + BODY_OFFSET)),
                0.0,
                1.0,
                0.0,
                0.0,
                0.0,
                0.0,
                float(height),
                float(top),
            )
            instances.extend(
                self._model_instances(
                    record=note_index,
                    model_id=AIR_HOLD_BODY[slot],
                    world=body_world,
                    depth=top,
                    width=width,
                )
            )
            tail_world = (
                1.0,
                0.0,
                0.0,
                float(_f32(x + BODY_OFFSET)),
                0.0,
                1.0,
                0.0,
                0.0,
                0.0,
                0.0,
                float(height),
                float(top),
            )
            instances.extend(
                self._model_instances(
                    record=note_index,
                    model_id=AIR_HOLD_TAIL,
                    world=tail_world,
                    depth=top,
                    width=width,
                )
            )
            instances.extend(
                self._model_instances(
                    record=note_index,
                    model_id=AIR_HOLD_PLAIN,
                    world=_write_matrix(x, 0, start_z, 1.0, 1.0, 1.0),
                    depth=start_z,
                    width=width,
                )
            )
        return instances, unsupported

    def _air_slide(
        self,
        *,
        note_index: int,
        note: LxchuNote,
        attachment: LxchuAirSlide,
        now_ms: float,
    ) -> tuple[list[NoteInstance], tuple[BandDraw, ...], set[str]]:
        unsupported: set[str] = set()
        if attachment.color == "pink":
            unsupported.add("AIR-SLIDE pink variant")
            return [], (), unsupported
        start_tick, lane, width = self._parent_position(note)
        start_ms = self.score.timeline.ms_at_tick(start_tick)
        start_z = note_depth(self.score.timeline, start_ms, now_ms)
        head_height = attachment.height_tenths * 0.1
        variant = 2 if attachment.color == "default" else 0
        slot = width_index(width)
        head_model_id = AIR_SLIDE_HEAD[3 * slot + variant]
        head_model = _model_plan(self.pack, head_model_id)
        sx = float(_f32(width) / _f32(head_model.units or 1.0))
        x = lane_position(lane, width)
        instances: list[NoteInstance] = []
        current_step = round(now_ms / (1000 / 120))
        head_judgments = self._judgments.get(
            (note_index, LxchuJudgeComponent.AIR_SLIDE),
            [],
        )
        if not head_judgments or current_step < head_judgments[0].step:
            instances.extend(
                self._model_instances(
                    record=note_index,
                    model_id=head_model_id,
                    world=_write_matrix(
                        x,
                        0.0,
                        start_z,
                        sx,
                        _head_height(head_height),
                        1.0,
                    ),
                    depth=start_z,
                    width=width,
                )
            )

        points = [
            _AirPoint(
                lane=float(lane) + width * 0.5,
                width=float(width),
                height=float(head_height),
                z=start_z,
                time_ms=start_ms,
                flag=1,
            )
        ]
        previous_lane = lane
        previous_width = width
        previous_height = head_height
        for segment in attachment.segments:
            end_ms = self.score.timeline.ms_at_tick(segment.end_tick)
            z = note_depth(self.score.timeline, end_ms, now_ms)
            points.append(
                _AirPoint(
                    lane=float(previous_lane) + previous_width * 0.5,
                    width=float(previous_width),
                    height=float(previous_height),
                    z=z,
                    time_ms=end_ms,
                    flag=0,
                )
            )
            if segment.shown:
                y = _height_y(segment.height_tenths * 0.1)
                node_world = _write_matrix(
                    lane_position(segment.lane, segment.width),
                    float(y),
                    z,
                    float(
                        _f32(segment.width)
                        / _f32(
                            _model_plan(
                                self.pack,
                                AIR_SLIDE_NODE_FIRST[width_index(segment.width)],
                            ).units
                            or 1.0
                        )
                    ),
                    1.0,
                    1.0,
                )
                for part, models in enumerate(
                    (AIR_SLIDE_NODE_FIRST, AIR_SLIDE_NODE_SECOND)
                ):
                    model_id = models[width_index(segment.width)]
                    matrix = list(node_world)
                    if part == 1:
                        matrix[5] = float(_f32(y * NODE_TAIL_SCALE))
                    instances.extend(
                        self._model_instances(
                            record=note_index,
                            model_id=model_id,
                            world=tuple(matrix),
                            depth=z,
                            width=segment.width,
                        )
                    )
            previous_lane = segment.lane
            previous_width = segment.width
            previous_height = segment.height_tenths * 0.1
        end_ms = self.score.timeline.ms_at_tick(attachment.segments[-1].end_tick)
        points.append(
            _AirPoint(
                lane=float(previous_lane) + previous_width * 0.5,
                width=float(previous_width),
                height=float(previous_height),
                z=note_depth(self.score.timeline, end_ms, now_ms),
                time_ms=end_ms,
                flag=1,
            )
        )
        resources = (
            AIR_SLIDE_BAND_RESOURCES[variant],
            AIR_SLIDE_BAND_RESOURCES[variant + 3],
            AIR_SLIDE_BAND_RESOURCES[variant + 6],
        )
        profiles = (
            f"note/band/slide/3/{resources[0]}",
            f"note/band/slide/3/{resources[1]}",
            f"note/band/slide/2/{resources[2]}",
        )
        bands = _air_bands(tuple(points), profiles=profiles)
        return instances, bands, unsupported

    def _plain_uv(
        self, note_index: int, note: LxchuNote, air: LxchuAir, now_ms: float
    ) -> AirUvState:
        tick = note.end_tick
        z = note_depth(
            self.score.timeline,
            self.score.timeline.ms_at_tick(tick),
            now_ms,
        )
        direction = {
            "up": 0,
            "upright": 1,
            "upleft": 2,
            "down": 3,
            "downright": 4,
            "downleft": 5,
        }.get(air.direction, 0)
        width = width_index(note.width)
        model_id = (
            161 - width,
            177 - width,
            177 - width,
            193 - width,
            209 - width,
            209 - width,
        )[direction]
        return AirUvState(
            note_index=note_index,
            model=f"note/model/{model_id}",
            direction=direction,
            x=lane_position(note.lane, note.width),
            z=z,
        )

    def evaluate(self, seconds: float) -> AirEvaluateResult:
        if not math.isfinite(seconds):
            raise AirRuntimeError("seconds 必须是有限数")
        now_ms = seconds * 1000.0
        instances: list[NoteInstance] = []
        bands: list[BandDraw] = []
        uv_states: list[AirUvState] = []
        unsupported: set[str] = set()
        for note_index, note in enumerate(self.score.notes):
            holds = [
                attachment
                for attachment in note.attachments
                if isinstance(attachment, LxchuAirHold)
            ]
            if holds:
                packets, missing = self._air_hold(
                    note_index=note_index,
                    note=note,
                    segments=holds,
                    now_ms=now_ms,
                )
                instances.extend(packets)
                unsupported.update(missing)
            for attachment in note.attachments:
                if isinstance(attachment, LxchuAirSlide):
                    packets, layers, missing = self._air_slide(
                        note_index=note_index,
                        note=note,
                        attachment=attachment,
                        now_ms=now_ms,
                    )
                    instances.extend(packets)
                    bands.extend(layers)
                    unsupported.update(missing)
                elif isinstance(attachment, LxchuAir):
                    uv_states.append(
                        self._plain_uv(note_index, note, attachment, now_ms)
                    )
        pass_map = {0: 8, 1: 12, 2: 16, 3: 4}
        instances.sort(
            key=lambda item: (
                pass_map.get(item.pass_index, item.pass_index),
                item.key,
                -item.depth,
            )
        )
        return AirEvaluateResult(
            instances=tuple(instances),
            bands=tuple(bands),
            uv_states=tuple(uv_states),
            unsupported=tuple(sorted(unsupported)),
        )


__all__ = [
    "AirEvaluateResult",
    "AirRuntime",
    "AirRuntimeError",
    "AirUvState",
]
