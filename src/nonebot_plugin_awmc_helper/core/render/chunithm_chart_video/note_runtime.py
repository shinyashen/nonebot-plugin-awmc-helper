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
import struct
from bisect import bisect_right
from typing import Any, cast
from dataclasses import dataclass
from collections.abc import Sequence

import numpy as np

from .pack import Pack
from .sort_depth import SortDepthCamera
from .motion_clock import (
    MotionTick,
    MotionSupply,
    extap_frame,
    create_motion_supply,
)
from .bands_runtime import (
    BandDraw,
    SlidePoint,
    HoldBandStatics,
    hold_band,
    slide_bands,
)
from .motion_tracks import MINE_PART, MotionTrackSet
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
    LxchuAirModelEvent,
    scroll_at,
    region_key_at,
    effective_time_ms,
    timeline_frames_at,
)
from ...games.chunithm.chart_preview.lxchu_lifecycle import (
    LxchuLifecycle,
    LxchuVisibleNote,
)
from ...games.chunithm.chart_preview.lxchu_note_states import (
    BAND_ENDED,
    BandStates,
    ModelStates,
    LiveBandKind,
    LxchuNoteLayerLive,
    RecordedBandStates,
    RecordedModelStates,
    band_columns_of,
)

FRAMES_PER_MS = np.float32(0.05999999865889549)
MS_PER_FRAME = np.float32(16.66666603088379)
DEPTH_SCALE = np.float32(1.5)
MODEL_SCALE_Z = np.float32(1.2999999523162842)
SPEED = np.float32(6.4)
DEPTH_ORIGIN = np.float32(-65.0)
VIEW_MIN = -550.0
VIEW_MAX = 40.0
GROUND_MAIN_PART = 0xFFF8
GROUND_TAIL_PART = 0xFFF7
SLIDE_JOINT_PART_BASE = 0xE000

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


class NoteRuntimeError(RuntimeError):
    """资源或对象状态无法按参考语义构造 draw packet。"""


class _SlideBandSink:
    """把 played/replayed SLIDE 事件写回 NoteRuntime 的记录索引。"""

    kind: LiveBandKind = "slide"

    def __init__(self, events: dict[int, list[tuple[float, int]]]) -> None:
        self._events = events

    def append(self, record: int, time_seconds: float, state: int) -> None:
        self._events.setdefault(record, []).append((time_seconds, state))

    def clear(self) -> None:
        self._events.clear()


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
    sort_distance_offset: float | None = 0.0
    material_order: int = 0
    uv_clocked: bool = False
    uv_bytes: bool = False
    frame: float | None = None
    part: int | None = None


@dataclass(frozen=True, slots=True)
class NoteEvaluateResult:
    instances: tuple[NoteInstance, ...]
    bands: tuple[BandDraw, ...]
    unsupported: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CrushSample:
    """AIR-LADDER 的一个采样点，对应上游 ``sampleJoints``。"""

    tick: int
    lane: float
    width: float
    height: float


def slide_joint_part(index: int) -> int:
    """上游 ``slideJointPart``。"""
    if type(index) is not int or not 0 <= index < 0x1000:
        raise NoteRuntimeError(f"SLIDE joint 索引越界：{index}")
    return SLIDE_JOINT_PART_BASE + index


class ObservedGroundStates(RecordedModelStates):
    """``airmodel`` 中 ground 部件显隐状态的只读索引。"""

    def __init__(
        self,
        record_count: int,
        events: Sequence[LxchuAirModelEvent] = (),
    ) -> None:
        try:
            super().__init__(record_count, events)
        except ValueError as exc:
            raise NoteRuntimeError(str(exc)) from exc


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


@dataclass(frozen=True, slots=True)
class _Exact:
    mantissa: int
    exponent: int


def _exact(value: float) -> _Exact:
    if not math.isfinite(value):
        raise NoteRuntimeError("x87 操作数必须是有限数")
    if value == 0:
        return _Exact(0, 0)
    bits = struct.unpack("<Q", struct.pack("<d", value))[0]
    sign = -1 if bits >> 63 else 1
    exponent = (bits >> 52) & 0x7FF
    mantissa = bits & 0xFFFFFFFFFFFFF
    if exponent == 0:
        return _Exact(sign * mantissa, -1074)
    return _Exact(
        sign * (mantissa | (1 << 52)),
        exponent - 1075,
    )


def _round_exact(value: _Exact, bits: int) -> _Exact:
    if value.mantissa == 0:
        return value
    negative = value.mantissa < 0
    magnitude = -value.mantissa if negative else value.mantissa
    drop = magnitude.bit_length() - bits
    if drop <= 0:
        return value
    quotient = magnitude >> drop
    remainder = magnitude - (quotient << drop)
    half = 1 << (drop - 1)
    if remainder > half or (remainder == half and quotient & 1):
        quotient += 1
    return _Exact(
        -quotient if negative else quotient,
        value.exponent + drop,
    )


def _subtract_exact(left: _Exact, right: _Exact) -> _Exact:
    if left.mantissa == 0:
        return _Exact(-right.mantissa, right.exponent)
    if right.mantissa == 0:
        return left
    exponent = min(left.exponent, right.exponent)
    return _Exact(
        (left.mantissa << (left.exponent - exponent))
        - (right.mantissa << (right.exponent - exponent)),
        exponent,
    )


def _to_f32_exact(value: _Exact) -> float:
    if value.mantissa == 0:
        return 0.0
    rounded = _round_exact(value, 24)
    top = rounded.mantissa.bit_length() - 1 + rounded.exponent
    if top < -126 or top > 127:
        raise NoteRuntimeError("x87 结果超出 binary32 正规数范围")
    return float(np.float32(float(rounded.mantissa) * (2.0**rounded.exponent)))


def _extended_depth_argument(
    timeline: LxchuTimeline,
    key: int,
    note_ms: float,
    now_ms: float,
) -> float:
    """复刻 ``extendedDepthArgument`` 的 64 位中间差。"""
    note_frames = _f32(_f32(note_ms) * FRAMES_PER_MS)
    now_frames = _f32(_f32(now_ms) * FRAMES_PER_MS)
    note_ms_rt = float(_f32(note_frames * MS_PER_FRAME))
    now_ms_rt = float(_f32(now_frames * MS_PER_FRAME))
    integral = effective_time_ms(timeline, key, note_ms_rt, now_ms_rt)
    product = float(integral) * float(FRAMES_PER_MS)
    difference = _round_exact(
        _subtract_exact(_exact(float(now_frames)), _exact(product)),
        64,
    )
    return -_to_f32_exact(difference)


def note_depth(
    timeline: LxchuTimeline,
    note_ms: float,
    now_ms: float,
    *,
    key: int = 0,
    speed: float = float(SPEED),
    extended: bool = False,
) -> float:
    """复刻 ``effectiveTime → depthArgument → depthAt(scroll)``。"""
    if _f32(note_ms) == _f32(now_ms):
        return float(DEPTH_ORIGIN)
    now_frames = _f32(_f32(now_ms) * FRAMES_PER_MS)
    if extended:
        delta = _extended_depth_argument(
            timeline,
            key,
            note_ms,
            now_ms,
        )
    else:
        note_frames = _f32(_f32(note_ms) * FRAMES_PER_MS)
        note_ms_rt = float(_f32(note_frames * MS_PER_FRAME))
        now_ms_rt = float(_f32(now_frames * MS_PER_FRAME))
        effective_ms = effective_time_ms(timeline, key, note_ms_rt, now_ms_rt)
        effective_frames = _f32(_f32(effective_ms) * FRAMES_PER_MS)
        delta = _f32(effective_frames - now_frames)
    scale = (
        scroll_at(
            timeline,
            float(_f32(_f32(delta + now_frames) * MS_PER_FRAME)),
        )
        if delta > 0
        else 1.0
    )
    return float(
        _f32(
            DEPTH_ORIGIN
            - _f32(_f32(_f32(DEPTH_SCALE * _f32(delta)) * _f32(speed)) * _f32(scale))
        )
    )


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
        ground_states: ObservedGroundStates | ModelStates | None = None,
        band_states: BandStates | None = None,
        live: LxchuNoteLayerLive | None = None,
    ):
        self.pack = pack
        self.lifecycle = lifecycle or LxchuLifecycle(score)
        self.score = self.lifecycle.score
        self.variant, self.alternate = _note_flags(self.score.notes)
        self._materials: dict[str, NoteModelMaterials] = {}
        self._uv_animations: dict[str, Any] = {}
        self._motion: MotionSupply = create_motion_supply(pack)
        self.motion_tracks = MotionTrackSet.build(
            self.score,
            self.lifecycle,
            speed=self.lifecycle.settings.speed,
        )
        self.sort_depth_camera = sort_depth_camera
        if live is not None:
            self.ground_states = (
                ground_states if ground_states is not None else live.model_states
            )
            self.band_states = (
                band_states if band_states is not None else live.band_states
            )
        else:
            self.ground_states = ground_states or ObservedGroundStates(
                len(self.score.notes),
                self.score.air_model_events,
            )
            self.band_states = band_states or RecordedBandStates(
                band_columns_of(self.score),
                len(self.score.notes),
            )
        self._hold_statics: dict[int, HoldBandStatics] = {}
        slide_events: dict[int, list[tuple[float, int]]] = {}
        self._slide_events = slide_events
        self._slide_sink: _SlideBandSink | None = None
        if live is not None:
            self._slide_sink = _SlideBandSink(slide_events)
            live.bands.add(self._slide_sink)
        else:
            for event in self.score.slide_events:
                slide_events.setdefault(event.note, []).append(
                    (event.time_seconds, event.mode)
                )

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
        part: int | None = None,
        step: int | None = None,
    ) -> list[NoteInstance]:
        priority = width_priority(width, model.width_base, model.width_step)
        key = sort_key(model.initial_key, model.layer, priority)
        materials = self._model_materials(model.entry_name)
        instances: list[NoteInstance] = []
        for mesh in model.meshes:
            mesh_matrix = _mesh_matrix(self.pack, mesh)
            composed = _multiply_affine(world, mesh_matrix)
            material = materials.by_mesh(mesh)
            frame = None
            if material.uv is not None:
                if part is not None and step is not None:
                    frame = self.motion_tracks.frame_at(
                        record,
                        part,
                        model.id,
                        step,
                    )
                elif material.uv.clocked:
                    frame = frame_of(model.entry_name)
                if material.uv.clocked and frame is None:
                    raise NoteRuntimeError(
                        f"{model.entry_name} {mesh} 的 motion track/frame 缺失；"
                        "不得回退 shared frame"
                    )
            instances.append(
                NoteInstance(
                    record=record,
                    model=model.entry_name,
                    mesh=mesh,
                    pass_index=material.pass_index,
                    key=key,
                    depth=depth,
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
                    part=part,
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
        head_ms = self.score.timeline.ms_at_tick(note.start_tick)
        points = [
            SlidePoint(
                lane=float(lane) + width * 0.5,
                width=float(width),
                z=note_depth(
                    self.score.timeline,
                    head_ms,
                    now_ms,
                    key=region_key_at(
                        self.score.notes,
                        note.start_tick,
                        lane,
                        width,
                    ),
                    speed=speed,
                ),
                time_ms=head_ms,
                flag=1,
            )
        ]
        for segment in note.segments:
            end_ms = self.score.timeline.ms_at_tick(segment.end_tick)
            points.append(
                SlidePoint(
                    lane=float(segment.lane) + segment.width * 0.5,
                    width=float(segment.width),
                    z=note_depth(
                        self.score.timeline,
                        end_ms,
                        now_ms,
                        key=region_key_at(
                            self.score.notes,
                            segment.end_tick,
                            segment.lane,
                            segment.width,
                        ),
                        speed=speed,
                    ),
                    time_ms=end_ms,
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
        if note.kind is LxchuObjectKind.HOLD:
            if not self.band_states.has(state.index):
                return []
            mode = self.band_states.state_at(state.index, step)
            if mode == BAND_ENDED:
                return []
            start = self.score.timeline.ms_at_tick(note.start_tick)
            body_end_tick = (
                note.body_end_tick if note.body_end_tick is not None else note.end_tick
            )
            end = self.score.timeline.ms_at_tick(body_end_tick)
            head_key = region_key_at(
                self.score.notes,
                note.start_tick,
                note.lane,
                note.width,
            )
            tail_key = region_key_at(
                self.score.notes,
                body_end_tick,
                note.lane,
                note.width,
            )
            now_frames = _f32(_f32(now_ms) * FRAMES_PER_MS)
            head_frames = _f32(_f32(start) * FRAMES_PER_MS)
            tail_frames = _f32(_f32(end) * FRAMES_PER_MS)
            draw = hold_band(
                pack=self.pack,
                sort_depth_camera=self._sort_depth(),
                lane=float(note.lane) + note.width * 0.5,
                width=float(note.width),
                start_z=note_depth(
                    self.score.timeline,
                    start,
                    now_ms,
                    key=head_key,
                    speed=speed,
                ),
                end_z=note_depth(
                    self.score.timeline,
                    end,
                    now_ms,
                    key=tail_key,
                    speed=speed,
                ),
                mode=mode,
                phase=timeline_frames_at(self.score.timeline, now_ms),
                profile=HOLD_PROFILE,
                head_frames_delta=float(_f32(head_frames - now_frames)),
                tail_frames_delta=float(_f32(tail_frames - now_frames)),
                zero_depth=float(DEPTH_ORIGIN),
                statics=self._hold_statics.setdefault(
                    state.index,
                    HoldBandStatics(),
                ),
                timeline=self.score.timeline,
                now_ms=now_ms,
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
        return []

    def _crush_samples(
        self,
        note: LxchuNote,
        note_index: int | None = None,
    ) -> tuple[CrushSample, ...]:
        """复刻 ``sampleJoints`` 的 tick、lane、width、height 插值。"""
        binding = getattr(self.score, "c2s", None)
        if (
            binding is not None
            and note_index is not None
            and 0 <= note_index < len(binding.raw_notes)
            and note.kind is LxchuObjectKind.CRUSH
        ):
            from ...games.chunithm.chart_preview.c2s.bridge import position_tick

            raw_note = binding.raw_notes[note_index]
            return tuple(
                CrushSample(
                    tick=position_tick(sample.position),
                    lane=sample.lane,
                    width=sample.width,
                    height=sample.height,
                )
                for sample in raw_note.samples
            )
        if note.crush_every <= 0 or not note.segments:
            return ()
        start = note.start_tick
        end = note.body_end_tick if note.body_end_tick is not None else note.end_tick
        if end <= start:
            return ()
        previous_lane = float(_f32(note.lane))
        previous_width = float(_f32(note.width))
        previous_height = float(
            _f32(np.float32(note.crush_height_tenths or 0) * np.float32(0.1))
        )
        previous_tick = start
        tick = start
        joint_index = 0
        samples: list[CrushSample] = []
        while tick < end:
            if joint_index >= len(note.segments):
                raise NoteRuntimeError(f"CRUSH record {note.start_tick} 采样无法结束")
            emitted = False
            while joint_index < len(note.segments):
                joint = note.segments[joint_index]
                joint_tick = joint.end_tick
                if tick < joint_tick and previous_tick != joint_tick:
                    ratio = float(
                        _f32(
                            _f32(tick - previous_tick)
                            / _f32(joint_tick - previous_tick)
                        )
                    )
                    lane = float(
                        _f32(
                            _f32(_f32(_f32(joint.lane) - previous_lane) * ratio)
                            + previous_lane
                        )
                    )
                    height = float(
                        _f32(
                            _f32(
                                _f32(_f32(joint.height_tenths) * np.float32(0.1))
                                - previous_height
                            )
                            * ratio
                        )
                        + previous_height
                    )
                    width = float(
                        _f32(
                            _f32(_f32(_f32(joint.width) - previous_width) * ratio)
                            + previous_width
                        )
                    )
                    samples.append(
                        CrushSample(
                            tick=tick,
                            lane=lane,
                            width=width,
                            height=height,
                        )
                    )
                    tick += note.crush_every
                    emitted = True
                    break
                previous_lane = float(_f32(joint.lane))
                previous_tick = joint_tick
                previous_height = float(
                    _f32(_f32(joint.height_tenths) * np.float32(0.1))
                )
                previous_width = float(_f32(joint.width))
                joint_index += 1
            if not emitted and joint_index >= len(note.segments):
                raise NoteRuntimeError(f"CRUSH record {note.start_tick} 采样无法结束")
        if tick == end:
            last = note.segments[-1]
            samples.append(
                CrushSample(
                    tick=end,
                    lane=float(_f32(last.lane)),
                    width=float(_f32(last.width)),
                    height=float(_f32(_f32(last.height_tenths) * np.float32(0.1))),
                )
            )
        return tuple(samples)

    def _ladder_region_key(
        self,
        tick: int,
        lane: float,
        width: float,
    ) -> int:
        """复刻 ``ladderRegionKey`` 的浮点 lane/width 容差。"""
        tolerance = float(np.float32(9.999999747378752e-6))
        key = 0
        for region in self.score.notes:
            if region.kind is not LxchuObjectKind.SLA:
                continue
            candidate = region.sla_count or 0
            if key >= candidate:
                continue
            if tick < region.start_tick or tick >= region.end_tick:
                continue
            if -tolerance > float(_f32(lane - region.lane)):
                continue
            right = float(_f32(_f32(lane + width) - _f32(region.lane + region.width)))
            if right <= tolerance:
                key = candidate
        return key

    @staticmethod
    def _ladder_width_index(width: float) -> int:
        value = int(np.trunc(_f32(_f32(width) + np.float32(0.9990000128746033))))
        value -= 1
        return 0 if value < 0 else 15 if value >= 15 else value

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
            if note.kind is LxchuObjectKind.SLA:
                continue
            crushing = note.kind is LxchuObjectKind.CRUSH
            if not crushing and not self.ground_states.has(
                index,
                GROUND_MAIN_PART,
            ):
                raise NoteRuntimeError(
                    f"record {index} 缺少 ground main 观测；"
                    "lifecycle 尚未 bake GROUND_MAIN_PART"
                )
            main_shown = (
                self.ground_states.shown_at(index, GROUND_MAIN_PART, step)
                if not crushing
                else False
            )
            head_key = region_key_at(
                self.score.notes,
                note.start_tick,
                note.lane,
                note.width,
            )
            head_ms = self.score.timeline.ms_at_tick(note.start_tick)
            head_z = note_depth(
                self.score.timeline,
                head_ms,
                now_ms,
                key=head_key,
                extended=note.kind in {LxchuObjectKind.FLICK, LxchuObjectKind.MINE},
            )
            if main_shown and not crushing:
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
                        part=MINE_PART if note.kind is LxchuObjectKind.MINE else None,
                        step=step,
                    )
                )

            if note.kind is LxchuObjectKind.HOLD:
                body_end_tick = (
                    note.body_end_tick
                    if note.body_end_tick is not None
                    else note.end_tick
                )
                end_ms = self.score.timeline.ms_at_tick(body_end_tick)
                tail_z = note_depth(
                    self.score.timeline,
                    end_ms,
                    now_ms,
                    key=region_key_at(
                        self.score.notes,
                        body_end_tick,
                        note.lane,
                        note.width,
                    ),
                )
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
                if self.ground_states.shown_at(index, GROUND_TAIL_PART, step):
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
                    last = segment_index == len(note.segments) - 1
                    if not last and not segment.shown:
                        continue
                    if not self.ground_states.shown_at(
                        index,
                        slide_joint_part(segment_index),
                        step,
                    ):
                        continue
                    end_ms = self.score.timeline.ms_at_tick(segment.end_tick)
                    end_z = note_depth(
                        self.score.timeline,
                        end_ms,
                        now_ms,
                        key=region_key_at(
                            self.score.notes,
                            segment.end_tick,
                            segment.lane,
                            segment.width,
                        ),
                    )
                    joint_models = (
                        HOLD_TAIL_AIR_MODELS
                        if last and note.attachments
                        else SLIDE_JOINT_MODELS
                    )
                    joint = _template_model(
                        self.pack,
                        joint_models,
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
                for point_index, sample in enumerate(self._crush_samples(note, index)):
                    if not self.ground_states.shown_at(index, point_index, step):
                        continue
                    end_ms = self.score.timeline.ms_at_tick(sample.tick)
                    end_z = note_depth(
                        self.score.timeline,
                        end_ms,
                        now_ms,
                        key=self._ladder_region_key(
                            sample.tick,
                            sample.lane,
                            sample.width,
                        ),
                    )
                    model = _template_model(
                        self.pack,
                        CRUSH_FIRST_MODELS if point_index == 0 else CRUSH_REST_MODELS,
                        self._ladder_width_index(sample.width),
                    )
                    height = _f32(sample.height)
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
                        else float(_f32(sample.width) / _f32(model.units))
                    )
                    world = _write_matrix(
                        float(
                            _f32(_f32(sample.lane - np.float32(8.0)) * np.float32(4.0))
                        ),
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
                            width=max(1, min(16, round(sample.width))),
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
