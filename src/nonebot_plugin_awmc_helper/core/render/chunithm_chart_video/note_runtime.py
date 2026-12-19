"""中二 Notes 的 canonical plan 与逐帧 draw packet。

该模块把已解析的 ``LxchuScore`` 转成与 GL 无关的实例/band packet。算法边界按落雪：

- ``recordPlans.ts``：模型族、units、mesh 列表和 sort metadata；
- ``evaluate.ts``：placement、每帧 depth、head/tail/joint 可见性；
- ``drawGroups.ts``：pass 内 key/depth 排序与稳定 tie-break；
- ``slideBand.ts`` / ``holdBand.ts``：band 顶点由 ``bands_runtime`` 生成。

本模块只拥有 ground note 主模型与 HOLD/SLIDE/CRUSH band。普通 AIR、AIR-HOLD 与
AIR-SLIDE 由 ``air_runtime`` 单独生产，避免同一条挂接被两个 runtime 重复绘制。
"""

from __future__ import annotations

import math
from bisect import bisect_right
from typing import Any, cast
from dataclasses import dataclass

import numpy as np

from .pack import Pack
from .sort_depth import SortDepthCamera
from .motion_clock import (
    TIMELINE_ORIGIN,
    MotionTick,
    MotionSupply,
    extap_frame,
    create_motion_supply,
)
from .bands_runtime import BandDraw, SlidePoint, hold_band, slide_bands
from .note_material import (
    NoteMaterial,
    NoteMaterialError,
    NoteModelMaterials,
    read_note_model_materials,
)
from ...games.chunithm.chart_preview.lxchu_events import (
    LxchuNote,
    LxchuScore,
    LxchuTimeline,
    LxchuObjectKind,
)
from ...games.chunithm.chart_preview.lxchu_lifecycle import (
    LxchuLifecycle,
    LxchuVisibleNote,
)

FRAMES_PER_MS = np.float32(0.05999999865889549)
DEPTH_SCALE = np.float32(1.5)
MODEL_SCALE_Z = np.float32(1.2999999523162842)
SPEED = np.float32(6.4)
DEPTH_ORIGIN = np.float32(-65.0)
VIEW_MIN = -550.0
VIEW_MAX = 40.0

TAP_MODELS = (81, 80, 79, 78, 77, 76, 75, 74, 73, 72, 71, 70, 69, 68, 67, 66)
TAP_ALT0_MODELS = (97, 96, 95, 94, 93, 92, 91, 90, 89, 88, 87, 86, 85, 84, 83, 82)
TAP_ALT1_MODELS = (
    113,
    112,
    111,
    110,
    109,
    108,
    107,
    106,
    105,
    104,
    103,
    102,
    101,
    100,
    99,
    98,
)
FLICK_MODELS = (
    129,
    128,
    127,
    126,
    125,
    124,
    123,
    122,
    121,
    120,
    119,
    118,
    117,
    116,
    115,
    114,
)
MINE_MODELS = (
    145,
    144,
    143,
    142,
    141,
    140,
    139,
    138,
    137,
    136,
    135,
    134,
    133,
    132,
    131,
    130,
)
HOLD_HEAD_MODELS = (49, 48, 47, 46, 45, 44, 43, 42, 41, 40, 39, 38, 37, 36, 35, 34)
HOLD_TAIL_MODELS = (65, 64, 63, 62, 61, 60, 59, 58, 57, 56, 55, 54, 53, 52, 51, 50)
HOLD_TAIL_AIR_MODELS = (
    289,
    288,
    287,
    286,
    285,
    284,
    283,
    282,
    281,
    280,
    279,
    278,
    277,
    276,
    275,
    274,
)
SLIDE_HEAD_MODELS = (17, 16, 15, 14, 13, 12, 11, 10, 9, 8, 7, 6, 5, 4, 3, 2)
SLIDE_JOINT_MODELS = (33, 32, 31, 30, 29, 28, 27, 26, 25, 24, 23, 22, 21, 20, 19, 18)
CRUSH_FIRST_MODELS = (
    407,
    406,
    405,
    404,
    403,
    402,
    401,
    400,
    399,
    398,
    397,
    396,
    395,
    394,
    393,
    392,
)
CRUSH_REST_MODELS = (
    389,
    388,
    387,
    386,
    385,
    384,
    383,
    382,
    381,
    380,
    379,
    378,
    377,
    376,
    375,
    374,
)
SLIDE_BODY_PROFILE = "note/band/slide/4/1"
SLIDE_CENTRE_PROFILE = "note/band/slide/3/2"
SLIDE_PULSE_PROFILE = "note/band/slide/3/3"
HOLD_PROFILE = "note/band/hold"
CRUSH_BAND_PROFILE = "note/band/slide/2/13"


class NoteRuntimeError(RuntimeError):
    """资源或对象状态无法按参考语义构造 draw packet。"""


@dataclass(frozen=True, slots=True)
class ModelPlan:
    id: int
    initial_key: int
    layer: int
    pass_index: int
    width_base: int
    width_step: int
    units: float | None
    meshes: tuple[str, ...]
    suffix: str = ""

    @property
    def entry_name(self) -> str:
        return f"note/model/{self.id}{self.suffix}"


@dataclass(frozen=True, slots=True)
class NoteInstance:
    """一个 mesh 的最终 draw packet。"""

    record: int
    model: str
    mesh: str
    pass_index: int
    key: int
    depth: float
    world: tuple[float, ...]
    sort_joint: tuple[float, ...]
    sort_distance_offset: float = 0.0
    material_order: int = 0
    uv_clocked: bool = False
    uv_bytes: bool = False
    frame: float | None = None


@dataclass(frozen=True, slots=True)
class NoteEvaluateResult:
    instances: tuple[NoteInstance, ...]
    bands: tuple[BandDraw, ...]
    unsupported: tuple[str, ...]


def _f32(value: float | np.floating[Any]) -> np.float32:
    return np.float32(value)


def width_index(width: int) -> int:
    value = width - 1
    return 0 if value < 0 else 15 if value >= 15 else value


def lane_position(lane: int, width: int) -> float:
    lane_f = _f32(lane)
    return float(
        _f32(
            _f32(_f32(lane_f - np.float32(8.0)) + _f32(lane_f - np.float32(8.0)))
            + _f32(
                _f32(_f32(lane_f + np.float32(width)) - np.float32(8.0))
                + _f32(_f32(lane_f + np.float32(width)) - np.float32(8.0))
            )
        )
    )


def sort_key(initial_key: int, layer: int, width_priority: int) -> int:
    if not 0 <= initial_key <= 0xFFFF:
        raise NoteRuntimeError(f"非法 initial key {initial_key}")
    if not 0 <= layer <= 255:
        raise NoteRuntimeError(f"非法 layer {layer}")
    if not 0 <= width_priority <= 255:
        raise NoteRuntimeError(f"非法 width priority {width_priority}")
    return (initial_key & 0x8000) | ((layer << 8) & 0x7F00) | width_priority


def width_priority(width: int, base: int, step: int) -> int:
    value = (base + (width - 1) * step) & 0xFFFFFFFF
    signed = value if value < 0x80000000 else value - 0x100000000
    return 0 if signed < 0 else 255 if signed > 255 else signed


def _model_plan(pack: Pack, model_id: int | str) -> ModelPlan:
    entry_name = f"note/model/{model_id}" if isinstance(model_id, int) else model_id
    entry = pack.entries.get(entry_name)
    if entry is None:
        raise NoteRuntimeError(f"缺少模型 {entry_name}")
    prefix = "note/model/"
    base_name = entry_name.removeprefix(prefix)
    numeric, separator, suffix = base_name.partition("~")
    if not entry_name.startswith(prefix):
        raise NoteRuntimeError(f"模型名不属于 note/model：{entry_name}")
    try:
        numeric_id = int(numeric)
    except ValueError as exc:
        raise NoteRuntimeError(f"模型名不合法：{entry_name}") from exc
    model_suffix = f"~{suffix}" if separator else ""
    meta = entry.meta
    meshes = meta.get("meshes")
    if not isinstance(meshes, list) or not all(
        isinstance(mesh, str) for mesh in meshes
    ):
        raise NoteRuntimeError(f"模型 {entry_name} 缺少 meshes")
    initial_key = meta.get("initialKey", 0)
    layer = meta.get("layer", 0)
    pass_index = meta.get("pass", 0)
    width_base = meta.get("widthBase", 0)
    width_step = meta.get("widthStepI32", 0)
    units = meta.get("units")
    if not all(
        type(value) is int
        for value in (initial_key, layer, pass_index, width_base, width_step)
    ):
        raise NoteRuntimeError(f"模型 {entry_name} 排序元数据不合法")
    return ModelPlan(
        id=numeric_id,
        initial_key=cast(int, initial_key),
        layer=cast(int, layer),
        pass_index=cast(int, pass_index),
        width_base=cast(int, width_base),
        width_step=cast(int, width_step),
        units=float(units) if isinstance(units, (int, float)) and units > 0 else None,
        meshes=tuple(meshes),
        suffix=model_suffix,
    )


def _template_model(pack: Pack, model_ids: tuple[int, ...], index: int) -> ModelPlan:
    return _model_plan(pack, model_ids[min(index, len(model_ids) - 1)])


def _note_flags(
    notes: tuple[LxchuNote, ...],
) -> tuple[tuple[bool, ...], tuple[bool, ...]]:
    variant: list[bool] = []
    alternate: list[bool] = []
    seen: set[tuple[int, int, int]] = set()
    for note in notes:
        marked = (
            note.kind
            in {
                LxchuObjectKind.TAP,
                LxchuObjectKind.HOLD,
                LxchuObjectKind.SLIDE,
            }
            and note.ex_effect is not None
        )
        key = (note.start_tick, note.lane, note.width)
        variant.append(marked)
        alternate.append(marked and key in seen)
        if marked:
            seen.add(key)
    return tuple(variant), tuple(alternate)


def _head_model(
    pack: Pack,
    note: LxchuNote,
    *,
    variant: bool,
    alternate: bool,
) -> ModelPlan:
    index = width_index(note.width)
    alt = TAP_ALT1_MODELS if alternate and variant else TAP_ALT0_MODELS
    if note.kind in {LxchuObjectKind.TAP, LxchuObjectKind.CRUSH, LxchuObjectKind.SLA}:
        if note.kind is LxchuObjectKind.CRUSH:
            return _template_model(pack, CRUSH_FIRST_MODELS, index)
        if note.kind is LxchuObjectKind.SLA:
            raise NoteRuntimeError("SLA 主模型尚未覆盖")
        return _template_model(pack, alt if variant else TAP_MODELS, index)
    if note.kind is LxchuObjectKind.FLICK:
        return _template_model(pack, FLICK_MODELS, index)
    if note.kind is LxchuObjectKind.MINE:
        return _template_model(pack, MINE_MODELS, index)
    if note.kind is LxchuObjectKind.HOLD:
        return _template_model(pack, alt if variant else HOLD_HEAD_MODELS, index)
    if note.kind is LxchuObjectKind.SLIDE:
        return _template_model(pack, alt if variant else SLIDE_HEAD_MODELS, index)
    raise NoteRuntimeError(f"未知音符类型 {note.kind}")


def _matrix_translation(matrix: np.ndarray) -> tuple[float, float, float]:
    return float(matrix[3]), float(matrix[7]), float(matrix[11])


def _write_matrix(
    x: float,
    y: float,
    z: float,
    sx: float,
    sy: float,
    sz: float,
) -> tuple[float, ...]:
    x0 = _f32(x * 0)
    y0 = _f32(y * 0)
    z0 = _f32(z * 0)
    return (
        float(sx),
        float(_f32(sy * 0)),
        float(_f32(sz * 0)),
        float(_f32(_f32(y0 + x) + z0)),
        float(_f32(sx * 0)),
        float(sy),
        float(_f32(sz * 0)),
        float(_f32(_f32(x0 + y) + z0)),
        float(_f32(sx * 0)),
        float(_f32(sy * 0)),
        float(sz),
        float(_f32(_f32(x0 + y0) + z)),
    )


def _affine(values: object) -> tuple[float, ...]:
    if not isinstance(values, list) or len(values) != 12:
        return (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    return tuple(float(value) for value in values)


def _multiply_affine(
    left: tuple[float, ...], right: tuple[float, ...]
) -> tuple[float, ...]:
    out: list[float] = []
    for row in range(0, 12, 4):
        for column in range(4):
            value = _f32(
                _f32(
                    _f32(left[row + 3]) * (1.0 if column == 3 else 0.0)
                    + _f32(_f32(left[row + 2]) * _f32(right[8 + column]))
                )
                + _f32(
                    _f32(_f32(left[row + 1]) * _f32(right[4 + column]))
                    + _f32(_f32(left[row]) * _f32(right[column]))
                )
            )
            out.append(float(value))
    return tuple(out)


def _mesh_matrix(pack: Pack, mesh: str) -> tuple[float, ...]:
    entry = pack.entries.get(mesh)
    return _affine(entry.meta.get("worldMatrix3x4") if entry is not None else None)


def _effective_ms(timeline: LxchuTimeline, note_ms: float, now_ms: float) -> float:
    """未来音符按 DCM scroll 积分；过去音符保持参考的线性距离口径。"""
    if note_ms <= now_ms:
        return note_ms
    result = _f32(note_ms)
    for event in timeline.scrolls:
        start = _f32(timeline.ms_at_tick(event.start_tick))
        end = _f32(timeline.ms_at_tick(event.end_tick))
        overlap = max(
            _f32(0.0),
            min(end, _f32(note_ms)) - max(start, _f32(now_ms)),
        )
        if overlap > 0:
            result = _f32(result + _f32(overlap * _f32(event.value - 1.0)))
    return float(result)


def note_depth(
    timeline: LxchuTimeline,
    note_ms: float,
    now_ms: float,
    *,
    speed: float = float(SPEED),
) -> float:
    effective = _effective_ms(timeline, note_ms, now_ms)
    frames = _f32(_f32(_f32(effective) - _f32(now_ms)) * np.float32(0.06))
    return float(
        _f32(DEPTH_ORIGIN - _f32(_f32(_f32(DEPTH_SCALE) * frames) * _f32(speed)))
    )


def timeline_frames_at(timeline: LxchuTimeline, now_ms: float) -> float:
    """复刻 ``extapClock.ts::timelineFramesAt`` 的 DCM scroll 积分。"""
    position = _f32(now_ms)
    for event in timeline.scrolls:
        start = _f32(timeline.ms_at_tick(event.start_tick))
        if start >= _f32(now_ms):
            break
        end = _f32(timeline.ms_at_tick(event.end_tick))
        position = _f32(
            position
            + _f32(_f32(min(_f32(now_ms), end) - start) * _f32(event.value - 1.0))
        )
        if _f32(now_ms) < end:
            break
    return float(_f32(_f32(position * np.float32(0.06)) + np.float32(TIMELINE_ORIGIN)))


def _sort_instances(instances: list[NoteInstance]) -> tuple[NoteInstance, ...]:
    """复刻 NoteRenderer 在 raw pass 内的提交顺序；不改写 raw pass。"""
    buckets: dict[int, list[NoteInstance]] = {}
    for instance in instances:
        buckets.setdefault(instance.pass_index, []).append(instance)
    result: list[NoteInstance] = []
    for pass_index in sorted(buckets):
        items = buckets[pass_index]
        if pass_index == 0:
            items.sort(key=lambda item: item.depth, reverse=True)
        else:
            items.sort(key=lambda item: (item.key, -item.depth))
        result.extend(items)
    return tuple(result)


class NoteRuntime:
    """一张谱面的模型计划与逐帧 packet evaluator。"""

    def __init__(
        self,
        pack: Pack,
        score: LxchuScore,
        lifecycle: LxchuLifecycle | None = None,
        *,
        sort_depth_camera: SortDepthCamera | None = None,
    ):
        self.pack = pack
        self.score = score
        self.lifecycle = lifecycle or LxchuLifecycle(score)
        self.variant, self.alternate = _note_flags(score.notes)
        self._materials: dict[str, NoteModelMaterials] = {}
        self._uv_animations: dict[str, Any] = {}
        self._motion: MotionSupply = create_motion_supply(pack)
        self.sort_depth_camera = sort_depth_camera
        slide_events: dict[int, list[tuple[float, int]]] = {}
        for event in score.slide_events:
            slide_events.setdefault(event.note, []).append(
                (event.time_seconds, event.mode)
            )
        self._slide_events = slide_events

    def _sort_depth(self) -> SortDepthCamera:
        if self.sort_depth_camera is None:
            from .field_camera import read_field_camera_frame

            self.sort_depth_camera = read_field_camera_frame(
                self.pack,
                1280,
                720,
            ).sort_depth_camera()
        return self.sort_depth_camera

    def _model_materials(self, model: str) -> NoteModelMaterials:
        known = self._materials.get(model)
        if known is not None:
            return known
        try:
            materials = read_note_model_materials(
                self.pack,
                model,
                animations=self._uv_animations,
            )
        except NoteMaterialError as exc:
            raise NoteRuntimeError(str(exc)) from exc
        self._materials[model] = materials
        return materials

    def material_for(self, model: str, mesh: str) -> NoteMaterial:
        """供 GL 层读取同一份已校验的 material binding。"""
        return self._model_materials(model).by_mesh(mesh)

    def animation_frame_for(
        self,
        model: str,
        mesh: str,
        seconds: float,
    ) -> float | None:
        """为 AIR 等另一 producer 求 material 的 canonical 动画 frame。"""
        if not math.isfinite(seconds) or seconds < 0:
            raise NoteRuntimeError("seconds 必须是非负有限数")
        material = self.material_for(model, mesh)
        if material.uv is None:
            return None
        timeline_frames = timeline_frames_at(
            self.score.timeline,
            seconds * 1000.0,
        )
        tick = MotionTick(0.5, False)
        frame = (
            self._motion.at(timeline_frames, tick)(model)
            if material.uv.clocked
            else extap_frame(timeline_frames, tick)
        )
        if frame is None:
            raise NoteRuntimeError(
                f"{model} {mesh} 缺 recorded motion frame，不能猜 shared frame"
            )
        return frame

    def _slide_mode_at(self, record: int, step: int) -> int | None:
        values = self._slide_events.get(record)
        if not values:
            return None
        times = [value[0] for value in values]
        index = bisect_right(times, step / 120.0) - 1
        return values[index][1] if index >= 0 else None

    def _instances_for_model(
        self,
        *,
        record: int,
        model: ModelPlan,
        world: tuple[float, ...],
        depth: float,
        width: int,
        frame_of: Any,
        shared_frame: float,
    ) -> list[NoteInstance]:
        priority = width_priority(width, model.width_base, model.width_step)
        key = sort_key(model.initial_key, model.layer, priority)
        materials = self._model_materials(model.entry_name)
        instances: list[NoteInstance] = []
        for mesh in model.meshes:
            mesh_matrix = _mesh_matrix(self.pack, mesh)
            composed = _multiply_affine(world, mesh_matrix)
            material = materials.by_mesh(mesh)
            scene_depth = self._sort_depth().model(
                mesh_matrix,
                material.sort_distance_offset,
            )
            frame = None
            if material.uv is not None:
                frame = (
                    frame_of(model.entry_name) if material.uv.clocked else shared_frame
                )
            instances.append(
                NoteInstance(
                    record=record,
                    model=model.entry_name,
                    mesh=mesh,
                    pass_index=material.pass_index,
                    key=key,
                    depth=scene_depth,
                    world=composed,
                    sort_joint=mesh_matrix,
                    sort_distance_offset=material.sort_distance_offset,
                    material_order=material.order,
                    uv_clocked=(
                        material.uv.clocked if material.uv is not None else False
                    ),
                    uv_bytes=(
                        material.uv.instance_uv_bytes
                        if material.uv is not None
                        else False
                    ),
                    frame=frame,
                )
            )
        return instances

    def _points(
        self,
        note: LxchuNote,
        *,
        now_ms: float,
        speed: float,
    ) -> tuple[SlidePoint, ...]:
        lane = note.lane
        width = note.width
        points = [
            SlidePoint(
                lane=float(lane) + width * 0.5,
                width=float(width),
                z=note_depth(
                    self.score.timeline,
                    self.score.timeline.ms_at_tick(note.start_tick),
                    now_ms,
                    speed=speed,
                ),
                time_ms=self.score.timeline.ms_at_tick(note.start_tick),
                flag=1,
            )
        ]
        for segment in note.segments:
            points.append(
                SlidePoint(
                    lane=float(segment.lane) + segment.width * 0.5,
                    width=float(segment.width),
                    z=note_depth(
                        self.score.timeline,
                        self.score.timeline.ms_at_tick(segment.end_tick),
                        now_ms,
                        speed=speed,
                    ),
                    time_ms=self.score.timeline.ms_at_tick(segment.end_tick),
                    flag=1 if segment.shown else 0,
                )
            )
        return tuple(points)

    def _bands(
        self,
        state: LxchuVisibleNote,
        *,
        now_ms: float,
        speed: float,
        step: int,
    ) -> list[BandDraw]:
        note = state.note
        if note.kind in {LxchuObjectKind.HOLD, LxchuObjectKind.SLA}:
            start = self.score.timeline.ms_at_tick(note.start_tick)
            end = self.score.timeline.ms_at_tick(note.end_tick)
            draw = hold_band(
                pack=self.pack,
                sort_depth_camera=self._sort_depth(),
                lane=float(note.lane) + note.width * 0.5,
                width=float(note.width),
                start_z=note_depth(self.score.timeline, start, now_ms, speed=speed),
                end_z=note_depth(self.score.timeline, end, now_ms, speed=speed),
                mode=state.band_state,
                phase=now_ms * 0.06,
                profile=HOLD_PROFILE,
            )
            return [draw] if draw is not None else []
        if note.kind is LxchuObjectKind.SLIDE:
            mode = self._slide_mode_at(state.index, step)
            if mode is None or mode == 3:
                return []
            return list(
                slide_bands(
                    pack=self.pack,
                    sort_depth_camera=self._sort_depth(),
                    priority_width=note.width,
                    points=self._points(note, now_ms=now_ms, speed=speed),
                    now_ms=now_ms,
                    mode=mode,
                    phase=timeline_frames_at(self.score.timeline, now_ms),
                    body_profile=SLIDE_BODY_PROFILE,
                    centre_profile=SLIDE_CENTRE_PROFILE,
                    pulse_profile=SLIDE_PULSE_PROFILE,
                )
            )
        if note.kind is LxchuObjectKind.CRUSH:
            return list(
                slide_bands(
                    pack=self.pack,
                    sort_depth_camera=self._sort_depth(),
                    priority_width=note.width,
                    points=self._points(note, now_ms=now_ms, speed=speed),
                    now_ms=now_ms,
                    mode=0,
                    phase=now_ms * 0.06,
                    body_profile=None,
                    centre_profile=None,
                    pulse_profile=CRUSH_BAND_PROFILE,
                )
            )
        return []

    def evaluate(self, seconds: float) -> NoteEvaluateResult:
        if not math.isfinite(seconds):
            raise NoteRuntimeError("seconds 必须是有限数")
        now_ms = seconds * 1000.0
        step = round(seconds * 120)
        tick = MotionTick(0.5, False)
        timeline_frames = timeline_frames_at(self.score.timeline, now_ms)
        frame_of = self._motion.at(timeline_frames, tick)
        shared_frame = extap_frame(timeline_frames, tick)
        snapshot = self.lifecycle.snapshot(step)
        instances: list[NoteInstance] = []
        bands: list[BandDraw] = []
        unsupported: set[str] = set()
        for state in snapshot.notes:
            note = state.note
            index = state.index
            head_ms = self.score.timeline.ms_at_tick(note.start_tick)
            head_z = note_depth(self.score.timeline, head_ms, now_ms)
            if state.head_visible and note.kind is not LxchuObjectKind.CRUSH:
                if note.kind is LxchuObjectKind.SLA:
                    unsupported.add("SLA main model")
                else:
                    model = _head_model(
                        self.pack,
                        note,
                        variant=self.variant[index],
                        alternate=self.alternate[index],
                    )
                    sx = (
                        1.0
                        if not model.units
                        else float(_f32(note.width) / _f32(model.units))
                    )
                    world = _write_matrix(
                        lane_position(note.lane, note.width),
                        0.0,
                        head_z,
                        sx,
                        1.0,
                        float(MODEL_SCALE_Z),
                    )
                    instances.extend(
                        self._instances_for_model(
                            record=index,
                            model=model,
                            world=world,
                            depth=head_z,
                            width=note.width,
                            frame_of=frame_of,
                            shared_frame=shared_frame,
                        )
                    )

            if note.kind is LxchuObjectKind.HOLD:
                end_ms = self.score.timeline.ms_at_tick(note.end_tick)
                tail_z = note_depth(self.score.timeline, end_ms, now_ms)
                tail_models = (
                    HOLD_TAIL_AIR_MODELS if note.attachments else HOLD_TAIL_MODELS
                )
                tail = _template_model(self.pack, tail_models, width_index(note.width))
                sx = (
                    1.0
                    if not tail.units
                    else float(_f32(note.width) / _f32(tail.units))
                )
                world = _write_matrix(
                    lane_position(note.lane, note.width),
                    0.0,
                    tail_z,
                    sx,
                    1.0,
                    float(MODEL_SCALE_Z),
                )
                if state.tail_visible:
                    instances.extend(
                        self._instances_for_model(
                            record=index,
                            model=tail,
                            world=world,
                            depth=tail_z,
                            width=note.width,
                            frame_of=frame_of,
                            shared_frame=shared_frame,
                        )
                    )
            elif note.kind is LxchuObjectKind.SLIDE:
                for segment_index, segment in enumerate(note.segments):
                    end_ms = self.score.timeline.ms_at_tick(segment.end_tick)
                    end_z = note_depth(self.score.timeline, end_ms, now_ms)
                    if end_z < VIEW_MIN or end_z > VIEW_MAX:
                        continue
                    joint = _template_model(
                        self.pack,
                        SLIDE_JOINT_MODELS,
                        width_index(segment.width),
                    )
                    sx = (
                        1.0
                        if not joint.units
                        else float(_f32(segment.width) / _f32(joint.units))
                    )
                    world = _write_matrix(
                        lane_position(segment.lane, segment.width),
                        0.0,
                        end_z,
                        sx,
                        1.0,
                        float(MODEL_SCALE_Z),
                    )
                    instances.extend(
                        self._instances_for_model(
                            record=index,
                            model=joint,
                            world=world,
                            depth=end_z,
                            width=segment.width,
                            frame_of=frame_of,
                            shared_frame=shared_frame,
                        )
                    )
            elif note.kind is LxchuObjectKind.CRUSH:
                for point_index, segment in enumerate(note.segments, start=1):
                    end_ms = self.score.timeline.ms_at_tick(segment.end_tick)
                    end_z = note_depth(self.score.timeline, end_ms, now_ms)
                    if VIEW_MIN <= end_z <= VIEW_MAX:
                        model = _template_model(
                            self.pack,
                            CRUSH_FIRST_MODELS
                            if point_index == 1
                            else CRUSH_REST_MODELS,
                            width_index(segment.width),
                        )
                        height = _f32(segment.height_tenths * 0.1)
                        y = _f32(
                            _f32(
                                _f32(height - np.float32(1.0))
                                * np.float32(3.8934998512268066)
                            )
                            + np.float32(0.14999961853027344)
                        )
                        sx = (
                            1.0
                            if not model.units
                            else float(_f32(segment.width) / _f32(model.units))
                        )
                        world = _write_matrix(
                            lane_position(segment.lane, segment.width),
                            float(y),
                            end_z,
                            sx,
                            1.0,
                            1.0,
                        )
                        instances.extend(
                            self._instances_for_model(
                                record=index,
                                model=model,
                                world=world,
                                depth=end_z,
                                width=segment.width,
                                frame_of=frame_of,
                                shared_frame=shared_frame,
                            )
                        )
            bands.extend(
                self._bands(
                    state,
                    now_ms=now_ms,
                    speed=float(SPEED),
                    step=step,
                )
            )
        return NoteEvaluateResult(
            instances=_sort_instances(instances),
            bands=tuple(bands),
            unsupported=tuple(sorted(unsupported)),
        )


__all__ = [
    "DEPTH_SCALE",
    "FRAMES_PER_MS",
    "HOLD_PROFILE",
    "MODEL_SCALE_Z",
    "SLIDE_BODY_PROFILE",
    "SLIDE_CENTRE_PROFILE",
    "SLIDE_PULSE_PROFILE",
    "ModelPlan",
    "NoteEvaluateResult",
    "NoteInstance",
    "NoteRuntime",
    "NoteRuntimeError",
    "lane_position",
    "note_depth",
    "sort_key",
    "timeline_frames_at",
    "width_priority",
]
