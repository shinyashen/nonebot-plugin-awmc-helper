"""CHUNITHM 关闭 Stage 后的 Field、音符与长条渲染。

渲染器直接执行资源包中的公开 shader，并使用参考页的固定 play camera。这里刻意
不读取 Stage 索引；世界坐标、轨道、Wall、Mask、divider 与音符均来自主 pack。
"""

from __future__ import annotations

import math
import random
from types import SimpleNamespace
from typing import Any, cast
from pathlib import Path
from dataclasses import replace, dataclass
from collections.abc import Mapping, Callable, Iterable
from typing_extensions import Self

import numpy as np
from PIL import Image

from .hud import HudOverlay, HudChartInfo, composite_hud_over
from .pack import Pack, Ktx2Image, PackFormatError, parse_ktx2
from .scene import read_mesh
from .errors import ChartVideoEnvironmentError, ChartVideoUnsupportedError
from .resources import EngineAssets
from .stage_gpu import (
    StageGpuDraw,
    StageGpuFrame,
    StageGpuRenderer,
    StageFrameProvider,
)
from .draw_queue import SceneDraw, scene_draw, order_draws
from .effects_gl import (
    EffectGlFrame,
    EffectGlRenderer,
    EffectTexturePngSet,
    upload_effect_texture_pngs,
)
from .field_pack import read_field_pack
from .gl_sampler import apply_sampler_address_modes
from .note_layer import NoteFrameOrder
from .note_space import ScrollTable
from .air_runtime import AirRuntime
from .note_camera import NOTE_CAMERA
from .note_camera import camera_view_projection as _note_camera_vp
from .effect_scene import EffectScene
from .field_camera import read_field_camera_frame
from .gpu_moderngl import ModernglGpuRuntime
from .gpu_samplers import (
    SamplerCache,
    slot_samplers,
    sampler_parameters,
    create_sampler_cache,
    stage_sampler_parameters,
)
from .gpu_snapshot import SnapshotBinding
from .gpu_uniforms import (
    UniformScratch,
    AppliedUniforms,
    UniformLocations,
    resolve_uniforms,
    create_vec4_setter,
    apply_packed_textures,
    apply_program_uniforms,
    create_uniform_scratch,
    clear_packed_texture_cache,
)
from .hud_renderer import create_hud_renderer
from .note_runtime import NoteRuntime, NoteInstance, note_depth
from .bands_runtime import BandDraw
from .field_barlines import barline_scale, create_barline_positions
from .field_resources import (
    FieldDraw,
    FieldGlContext,
    FieldResources,
    ModernglFieldBackend,
    create_field_resources,
)
from .note_gpu_bridge import (
    prepared_scene_draws,
    build_note_frame_input,
    create_production_note_renderer,
)
from .field_primitives import FieldFrame
from .gpu_device_state import (
    DEVICE_UNIFORMS,
    DeviceState,
    DeviceStateSet,
    create_device_state,
    compile_device_state,
    assert_device_uniforms,
)
from .gpu_mesh_binding import (
    MESH_LAYOUTS,
    BoundMesh,
    MeshCreation,
    MeshGeometry,
    bind_mesh,
    mesh_binding_of,
)
from .note_gl_bindings import NoteGlBinding
from .gpu_color_snapshot import ColorSnapshot, create_color_snapshot
from .gpu_depth_snapshot import DepthSnapshot, create_depth_snapshot
from .stage_post_moderngl import StagePostNativeGl
from ...games.chunithm.chart_preview.lxchu_events import (
    LxchuAir,
    LxchuNote,
    LxchuScore,
    LxchuAirHold,
    LxchuSegment,
    LxchuAirSlide,
    LxchuTimeline,
    LxchuObjectKind,
    barline_ticks,
    chart_last_tick,
    timeline_integral_ms,
)

_FRAMES_PER_MS = float(np.float32(0.05999999865889549))
_MS_PER_FRAME = float(np.float32(16.66666603088379))
_DEFAULT_NOTE_SPEED = float(np.float32(6.4))
from ...games.chunithm.chart_preview.lxchu_lifecycle import (
    LxchuLifecycle,
    LxchuJudgeComponent,
)

NOTE_CAMERA_SQUARE = np.asarray(NOTE_CAMERA.base, dtype="f4")

_TAP_MODELS = (81, 80, 79, 78, 77, 76, 75, 74, 73, 72, 71, 70, 69, 68, 67, 66)
_TAP_ALT0_MODELS = (
    97,
    96,
    95,
    94,
    93,
    92,
    91,
    90,
    89,
    88,
    87,
    86,
    85,
    84,
    83,
    82,
)
_TAP_ALT1_MODELS = (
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
_FLICK_MODELS = (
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
_MINE_MODELS = (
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
_HOLD_HEAD_MODELS = (
    49,
    48,
    47,
    46,
    45,
    44,
    43,
    42,
    41,
    40,
    39,
    38,
    37,
    36,
    35,
    34,
)
_HOLD_TAIL_MODELS = (
    65,
    64,
    63,
    62,
    61,
    60,
    59,
    58,
    57,
    56,
    55,
    54,
    53,
    52,
    51,
    50,
)
_HOLD_TAIL_AIR_MODELS = (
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
_SLIDE_HEAD_MODELS = (
    17,
    16,
    15,
    14,
    13,
    12,
    11,
    10,
    9,
    8,
    7,
    6,
    5,
    4,
    3,
    2,
)
_SLIDE_JOINT_MODELS = (
    33,
    32,
    31,
    30,
    29,
    28,
    27,
    26,
    25,
    24,
    23,
    22,
    21,
    20,
    19,
    18,
)
_AIR_MODELS = (
    161,
    160,
    159,
    158,
    157,
    156,
    155,
    154,
    153,
    152,
    151,
    150,
    149,
    148,
    147,
    146,
    177,
    176,
    175,
    174,
    173,
    172,
    171,
    170,
    169,
    168,
    167,
    166,
    165,
    164,
    163,
    162,
    177,
    176,
    175,
    174,
    173,
    172,
    171,
    170,
    169,
    168,
    167,
    166,
    165,
    164,
    163,
    162,
    193,
    192,
    191,
    190,
    189,
    188,
    187,
    186,
    185,
    184,
    183,
    182,
    181,
    180,
    179,
    178,
    209,
    208,
    207,
    206,
    205,
    204,
    203,
    202,
    201,
    200,
    199,
    198,
    197,
    196,
    195,
    194,
    209,
    208,
    207,
    206,
    205,
    204,
    203,
    202,
    201,
    200,
    199,
    198,
    197,
    196,
    195,
    194,
)
_AIR_DIRECTION = {
    "up": 0,
    "upright": 1,
    "upleft": 2,
    "down": 3,
    "downright": 4,
    "downleft": 5,
}
# `runtime/session.ts` 先采用 pack 的 `dividers.defaultColor`，仅在 Stage 成功加载后
# 才覆盖为 Stage 的 `notesFieldLine.id`。本项目不加载 Stage，因此固定使用 pack 默认色。
_WALL_DEFAULT_RAW_ID = 0

_STATE_DEPTH_TEST = 7
_STATE_DEPTH_WRITE = 14
_STATE_ALPHA_TEST = 15
_STATE_SRC_BLEND = 19
_STATE_DST_BLEND = 20
_STATE_CULL = 22
_STATE_DEPTH_FUNC = 23
_STATE_ALPHA_REF = 24
_STATE_ALPHA_FUNC = 25
_STATE_BLEND = 27
_STATE_COLOR_MASK = 168
_STATE_BLEND_OP = 171
_STATE_SEPARATE_ALPHA = 206
_STATE_SRC_BLEND_ALPHA = 207
_STATE_DST_BLEND_ALPHA = 208
_STATE_BLEND_OP_ALPHA = 209


def _alpha_test_state(
    commands: Mapping[int, int] | None,
    *,
    present: Callable[[str], bool],
) -> tuple[int, int, float]:
    """把 device-state 15/24/25 转为 shader 的 alpha-test uniform。"""
    values = commands or {}
    enabled = values.get(_STATE_ALPHA_TEST, 0)
    alpha_ref = values.get(_STATE_ALPHA_REF, 0)
    alpha_func = values.get(_STATE_ALPHA_FUNC, 8)
    if type(enabled) is not int or enabled not in {0, 1}:
        raise RuntimeError(f"render state alpha test 不合法：{enabled}")
    if type(alpha_ref) is not int or not 0 <= alpha_ref <= 255:
        raise RuntimeError(f"render state alpha reference 不合法：{alpha_ref}")
    if type(alpha_func) is not int or not 1 <= alpha_func <= 8:
        raise RuntimeError(f"render state alpha function 不合法：{alpha_func}")
    if enabled and not all(
        present(name) for name in ("uAlphaTestEnabled", "uAlphaFunc", "uAlphaRef")
    ):
        raise RuntimeError("启用 alpha test 但 shader 缺少 required uniform")
    return enabled, alpha_func, alpha_ref / 255.0


def _color_mask_state(
    commands: Mapping[int, int] | None,
) -> tuple[bool, bool, bool, bool]:
    """把 device-state 168 转为 GL colorMask。"""
    value = (commands or {}).get(_STATE_COLOR_MASK, 15)
    if type(value) is not int or not 0 <= value <= 15:
        raise RuntimeError(f"render state color mask 不合法：{value}")
    return (
        bool(value & 1),
        bool(value & 2),
        bool(value & 4),
        bool(value & 8),
    )


def _scene_effect_packets(packets: Iterable[Any]) -> tuple[Any, ...]:
    """过滤只属于 Stage 背景通道的 field effects。"""
    return tuple(packet for packet in packets if packet.order_key >= 0x100)


# 仅供 `approximate_effects=True` 的诊断模式使用；正式 parity 路径不创建也不会绘制它。
_APPROX_BAND_VERTEX = """
#version 300 es
in vec3 aPosition;
in vec2 aUv;
uniform mat4 uViewProjection;
out vec2 vUv;
void main() {
    vUv = aUv;
    gl_Position = uViewProjection * vec4(aPosition, 1.0);
}
"""
_APPROX_BAND_FRAGMENT = """
#version 300 es
precision highp float;
uniform sampler2D uTexture0;
uniform vec4 uColorNear;
uniform vec4 uColorFar;
in vec2 vUv;
out vec4 color;
void main() {
    vec4 texel = texture(uTexture0, vUv);
    vec4 tint = mix(uColorNear, uColorFar, vUv.y);
    color = vec4(tint.rgb, texel.a * tint.a);
}
"""


def camera_view_projection(width: int, height: int) -> np.ndarray:
    """参考页的 play camera；仅宽屏时缩放 x，与页面逐位一致到 float32。"""
    return _note_camera_vp(NOTE_CAMERA, float(width), float(height))


def lane_position(lane: int, width: int) -> float:
    """16 分割 lane 的模型中心，保持参考实现的 float32 运算顺序。"""
    lane_f = np.float32(lane)
    return float(
        np.float32(
            np.float32(np.float32(lane_f - 8) + np.float32(lane_f - 8))
            + np.float32(
                np.float32(np.float32(lane_f + np.float32(width)) - 8)
                + np.float32(np.float32(lane_f + np.float32(width)) - 8)
            )
        )
    )


def depth_at(note_ms: float, now_ms: float, speed: float = 6.4) -> float:
    """默认无 display offset 时的判定线深度。"""
    frame_delta = np.float32(np.float32(note_ms) - np.float32(now_ms)) * np.float32(
        0.06
    )
    value = np.float32(np.float32(np.float32(1.5) * frame_delta) * np.float32(speed))
    return float(np.float32(-65.0 - value))


def _depth_from_frame_delta(
    delta_frames: float,
    speed: float = _DEFAULT_NOTE_SPEED,
    scale: float = 1.0,
) -> float:
    value = np.float32(
        np.float32(
            np.float32(np.float32(1.5) * np.float32(delta_frames)) * np.float32(speed)
        )
        * np.float32(scale)
    )
    return float(np.float32(np.float32(-65.0) - value))


def effective_note_ms(
    timeline: LxchuTimeline,
    note_ms: float,
    now_ms: float,
) -> float:
    """复刻 key 0 的 SFL speed 时间积分；scroll 倍率在 depth 阶段单独消费。"""
    return timeline_integral_ms(timeline, 0, now_ms, note_ms)


def _width_index(width: int) -> int:
    return max(0, min(15, width - 1))


def _model_for_note(
    note: LxchuNote,
    *,
    variant: bool = False,
    alternate: bool = False,
    tail: bool = False,
) -> int:
    index = _width_index(note.width)
    tap_models = (
        _TAP_ALT1_MODELS
        if alternate and variant
        else _TAP_ALT0_MODELS
        if variant
        else _TAP_MODELS
    )
    if note.kind is LxchuObjectKind.TAP:
        return tap_models[index]
    if note.kind is LxchuObjectKind.FLICK:
        return _FLICK_MODELS[index]
    if note.kind is LxchuObjectKind.MINE:
        return _MINE_MODELS[index]
    if note.kind is LxchuObjectKind.HOLD:
        if variant:
            return tap_models[index]
        if tail:
            return (_HOLD_TAIL_AIR_MODELS if note.attachments else _HOLD_TAIL_MODELS)[
                index
            ]
        return _HOLD_HEAD_MODELS[index]
    if variant:
        return tap_models[index]
    return _SLIDE_HEAD_MODELS[index]


def _note_model_flags(notes: Iterable[LxchuNote]) -> tuple[tuple[bool, ...], ...]:
    """复刻 EX tap/hold/slide 的模型变体与同位置 alternate 选择。"""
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


def _air_model(direction: str, width: int) -> int:
    direction_index = _AIR_DIRECTION.get(direction, 0)
    return _AIR_MODELS[direction_index * 16 + _width_index(width)]


def _texture_key(name: str) -> str:
    return f"tex/{name}/rgba8"


def _world_matrix(
    x: float, y: float, z: float, sx: float, sy: float, sz: float
) -> np.ndarray:
    return np.array(
        [
            [sx, 0.0, 0.0, x],
            [0.0, sy, 0.0, y],
            [0.0, 0.0, sz, z],
            [0.0, 0.0, 0.0, 1.0],
        ],
        dtype="f4",
    )


def _affine_matrix(values: Iterable[float]) -> np.ndarray:
    values = tuple(values)
    if len(values) != 12:
        return np.eye(4, dtype="f4")
    return np.array(
        [
            [values[0], values[1], values[2], values[3]],
            [values[4], values[5], values[6], values[7]],
            [values[8], values[9], values[10], values[11]],
            [0.0, 0.0, 0.0, 1.0],
        ],
        dtype="f4",
    )


@dataclass(slots=True)
class _UploadedMesh:
    vao: Any
    buffers: tuple[Any, ...]
    index_count: int
    index_type: str


@dataclass(slots=True)
class _Drawable:
    program: Any
    mesh: _UploadedMesh
    texture: Any | None
    uniforms: Mapping[str, Any]
    world: np.ndarray
    label: str = "GL draw"
    color: tuple[float, float, float, float] = (1.0, 1.0, 1.0, 1.0)
    commands: Mapping[int, int] | None = None
    textures: tuple[Any, ...] = ()
    texture_units: tuple[int, ...] = ()
    texture_names: tuple[str | None, ...] = ()
    texture_by_name: Mapping[str, Any] | None = None
    samplers: tuple[Any, ...] = ()
    scalar_uniform: tuple[str, float] | None = None
    uv_transform: tuple[float, float, float, float] | None = None
    clear_samplers_after: bool = False


@dataclass(frozen=True, slots=True)
class _FieldStaticDraw:
    drawable: _Drawable
    pass_index: int
    key: int
    sort_world3x4: tuple[float, ...]
    sort_distance_offset: float


@dataclass(frozen=True, slots=True)
class _EffectSceneDraw(SceneDraw):
    """携带 Effect/Stage 快照需求字段的统一队列项。"""

    requires_depth_snapshot: bool = False
    requires_color_snapshot: bool = False


@dataclass(frozen=True, slots=True)
class _FieldOrder:
    pass_index: int
    key: int
    sort_distance_offset: float
    sort_world3x4: tuple[float, ...]


@dataclass(frozen=True, slots=True)
class _BarlineScore:
    timeline: LxchuTimeline
    bar_times: tuple[float, ...]
    scroll: ScrollTable


@dataclass(frozen=True, slots=True)
class FieldDrawPlan:
    """参考 `field/draw.ts` 在一个 Field frame 上提交的绘制集合。"""

    barline: bool
    wall: bool
    track: bool
    mask: bool
    divider: bool
    statics: bool


def field_draw_plan(
    *,
    field_mask_shown: bool,
    divider_row: int,
    divider_count: int,
) -> FieldDrawPlan:
    """Field 的固定 draw producer 顺序与条件。

    `session.ts` 关闭 Stage 背景只停止 Stage renderer。wall/track/barline/
    divider/static 仍由 Field 无条件提交，只有 Field mask 受 maskShown 控制。
    """
    if type(divider_row) is not int or not 0 <= divider_row <= divider_count:
        raise RuntimeError("Field dividerRow 超出 pack 提供的选项")
    return FieldDrawPlan(
        barline=True,
        wall=True,
        track=True,
        mask=field_mask_shown,
        divider=divider_row > 0,
        statics=True,
    )


def resolve_field_line_color(
    requested: int | None,
    *,
    default: int,
    color_count: int,
) -> int:
    """`draw.ts` 对非法 Stage line id 回退 Field pack 默认色。"""
    if requested is not None and 0 <= requested < color_count:
        return requested
    return default


class ChunithmGlRenderer:
    """一个线程独占的 headless GL 渲染器。"""

    def __init__(
        self,
        assets: EngineAssets,
        score: LxchuScore,
        *,
        width: int = 1280,
        height: int = 720,
        backend: str = "egl",
        hud_chart: HudChartInfo | None = None,
        jacket: bytes | None = None,
        font_path: Path | None = None,
        hud_identity_player_name: str = "",
        hud_identity_avatar_png: bytes | None = None,
        hud_identity_font_path: Path | None = None,
        approximate_effects: bool = False,
        line_color_id: int | None = None,
        field_mask_shown: bool = True,
        effect_scene: EffectScene | None = None,
        effect_textures: EffectTexturePngSet | None = None,
        lifecycle: LxchuLifecycle | None = None,
        stage_frame_provider: (
            StageFrameProvider | Callable[[float], StageGpuFrame | None] | None
        ) = None,
    ) -> None:
        try:
            import moderngl
        except (ImportError, OSError) as exc:
            raise ChartVideoEnvironmentError("中二动态谱面需要安装 moderngl") from exc
        if width <= 0 or height <= 0:
            raise ValueError("画布尺寸必须为正")
        self._mgl = moderngl
        self.assets = assets
        self.score = score
        self.width = width
        self.height = height
        try:
            self.ctx = moderngl.create_context(
                standalone=True,
                backend=backend,  # type: ignore[arg-type]
            )
        except Exception as exc:
            raise ChartVideoEnvironmentError("无法创建中二动态谱面 GL 上下文") from exc
        self._owned: list[Any] = []
        self._effect_gl: EffectGlRenderer | None = None
        try:
            self.ctx.enable(moderngl.BLEND | moderngl.DEPTH_TEST)
            self.ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA
            self.ctx.depth_func = "<="
            self._fbo_color = self.ctx.texture((width, height), components=4)
            self._fbo_depth = self.ctx.depth_texture((width, height))
            self._owned.extend((self._fbo_color, self._fbo_depth))
            self.fbo = self.ctx.framebuffer(
                color_attachments=[self._fbo_color],
                depth_attachment=self._fbo_depth,
            )
            self._owned.append(self.fbo)
            self._effect_depth_snapshot: DepthSnapshot | None = None
            self._effect_color_snapshot: ColorSnapshot | None = None
            self._frame_depth_binding: SnapshotBinding | None = None
            self._frame_color_binding: SnapshotBinding | None = None
            self._gpu_gl = ModernglGpuRuntime(self.ctx, self.fbo)
            self._device_state: DeviceState = create_device_state(self._gpu_gl.device)
            self._sampler_cache: SamplerCache = create_sampler_cache(
                self._gpu_gl.sampler
            )
            self._uniform_scratch: UniformScratch = create_uniform_scratch()
            self._vec4_setter = create_vec4_setter(self._gpu_gl.uniform)
            self._applied_uniforms: AppliedUniforms = {}
            self._device_states: dict[tuple[tuple[int, int], ...], DeviceStateSet] = {}
            if stage_frame_provider is not None and not callable(stage_frame_provider):
                raise TypeError("stage_frame_provider 必须可调用")
            self._stage_frame_provider = stage_frame_provider
            dispose_stage = getattr(stage_frame_provider, "dispose", None)
            if not callable(dispose_stage):
                dispose_stage = getattr(stage_frame_provider, "close", None)
            self._dispose_stage_provider: Callable[[], None] | None = (
                cast(Callable[[], None], dispose_stage)
                if callable(dispose_stage)
                else None
            )
            self._stage_gpu: StageGpuRenderer | None = StageGpuRenderer(
                self._gpu_gl,
                self._device_state,
                self._sampler_cache,
            )
            bind_stage_context = getattr(stage_frame_provider, "bind_context", None)
            if callable(bind_stage_context):
                bind_stage_context(
                    context=self.ctx,
                    framebuffer=self.fbo,
                    gpu_gl=self._gpu_gl,
                    device_state=self._device_state,
                    sampler_cache=self._sampler_cache,
                    width=self.width,
                    height=self.height,
                )
            self._programs: dict[str, Any] = {}
            self._textures: dict[str, Any] = {}
            self._samplers: dict[tuple[int, ...], Any] = {}
            self._mesh_geometries: dict[str, MeshGeometry] = {}
            self._meshes: dict[tuple[str, str], _UploadedMesh] = {}
            self._upload_textures()
            field_data = read_field_pack(self.assets.main)
            texture_ids = {
                str(field_data.wall.meta["textureId"]),
                *(
                    binding.id
                    for model in field_data.statics
                    for mesh in model.meshes
                    for binding in mesh.textures
                ),
                *(binding.id for binding in field_data.barline.mesh.textures),
                *field_data.barline.by_color,
                *(
                    texture_id
                    for model in field_data.dividers.models
                    for texture_id in model.by_color
                ),
            }
            field_backend = ModernglFieldBackend(self._gpu_gl)
            self._field_resources: FieldResources = create_field_resources(
                FieldGlContext(
                    gl=field_backend,
                    device_state=self._device_state,
                    textures={
                        texture_id: SimpleNamespace(texture=self._texture(texture_id))
                        for texture_id in texture_ids
                    },
                    backend=field_backend,
                ),
                field_data,
            )
            self._approx_band_program = None
            if approximate_effects:
                self._approx_band_program = self.ctx.program(
                    vertex_shader=_APPROX_BAND_VERTEX,
                    fragment_shader=_APPROX_BAND_FRAGMENT,
                )
                self._owned.append(self._approx_band_program)
            divider_options = _meta(self.assets.main, "field/divider-options")
            default_line_color = int(divider_options.get("defaultColor", 8))
            color_count = int(divider_options.get("colors", 0))
            self._line_color = resolve_field_line_color(
                line_color_id,
                default=default_line_color,
                color_count=color_count,
            )
            self._field_mask_shown = field_mask_shown
            self._field_camera = read_field_camera_frame(
                self.assets.main,
                width,
                height,
            )
            self._field_sort_depth = self._field_camera.sort_depth_camera()
            self._field_vp = np.asarray(
                self._field_camera.view_projection,
                dtype="f4",
            )
            self._vp = camera_view_projection(width, height)
            self._vp_upload = np.ascontiguousarray(self._vp.reshape(4, 4).T)
            self._hud = (
                HudOverlay(
                    assets.hud,
                    hud_chart,
                    jacket=jacket,
                    width=width,
                    height=height,
                    identity_player_name=hud_identity_player_name,
                    identity_avatar_png=hud_identity_avatar_png,
                    identity_font_path=(
                        str(hud_identity_font_path)
                        if hud_identity_font_path is not None
                        else None
                    ),
                    texture_files=assets.hud_texture_files,
                )
                if hud_chart is not None
                else None
            )
            self._hud_renderer: Any = None
            self._hud_native_gl: StagePostNativeGl | None = None
            self._hud_revision = 0
            if self._hud is not None and all(
                texture is not None for texture in self._hud.textures
            ):
                self._hud_native_gl = StagePostNativeGl()
                self._hud_renderer = create_hud_renderer(
                    self._hud_native_gl,
                    self._hud.scene,
                    self._hud.textures,
                )
                self._hud_renderer.resize(width, height)
            self._hud_score = 0
            self._hud_combo = 0
            self._effect_font_path = font_path
            self._approximate_effects = approximate_effects
            # HUD、Notes、AIR 与 Effects 必须消费同一次 lifecycle bake；否则
            # judge timing 配置变化时各层会悄悄落在不同时间轴上。
            self._lifecycle = lifecycle or LxchuLifecycle(score)
            score = self._lifecycle.score
            self.score = score
            last_tick = chart_last_tick(score)
            self._barline_times_ms = tuple(
                float(np.float32(score.timeline.ms_at_tick(tick)))
                for tick in barline_ticks(score.timeline, last_tick)
            )
            self._barline_score = _BarlineScore(
                timeline=score.timeline,
                bar_times=self._barline_times_ms,
                scroll=ScrollTable(),
            )
            self._barline_positions = create_barline_positions()
            self._note_runtime = NoteRuntime(
                assets.main,
                score,
                self._lifecycle,
                sort_depth_camera=self._field_sort_depth,
            )
            self._air_runtime = AirRuntime(
                assets.main,
                score,
                self._lifecycle,
                sort_depth_camera=self._field_sort_depth,
                motion_tracks=self._note_runtime.motion_tracks,
            )
            note_textures_by_name: dict[str, Any] = {}
            for name, texture in self._textures.items():
                if name.startswith("tex/") and name.endswith("/rgba8"):
                    note_textures_by_name[name[4:-6]] = texture
            self._note_textures_by_name = note_textures_by_name
            self._note_band_depths: dict[str, float] = {}
            self._note_renderer = create_production_note_renderer(
                self.ctx,
                assets.main,
                view_projection=self._vp,
                textures_by_name=note_textures_by_name,
            )
            self._effect_scene = effect_scene
            if effect_scene is not None:
                self._effect_gl = EffectGlRenderer(
                    self.ctx,
                    framebuffer=self.fbo,
                    gpu_gl=self._gpu_gl,
                    device_state=self._device_state,
                    sampler_cache=self._sampler_cache,
                )
                if effect_textures is not None:
                    upload_effect_texture_pngs(self._effect_gl, effect_textures)
            elif effect_textures is not None:
                raise RuntimeError("提供了 effect 纹理但没有配置 EffectScene")
            self.note_unsupported: tuple[str, ...] = ()
            self.air_unsupported: tuple[str, ...] = ()
            self._judgments = self._lifecycle.judgments
            self._note_variant, self._note_alternate = _note_model_flags(score.notes)
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        hud_renderer = getattr(self, "_hud_renderer", None)
        if hud_renderer is not None:
            try:
                hud_renderer.dispose()
            except Exception:
                pass
            self._hud_renderer = None
        self._hud_native_gl = None
        note_renderer = getattr(self, "_note_renderer", None)
        if note_renderer is not None:
            try:
                note_renderer.dispose()
            except Exception:
                pass
            self._note_renderer = None
        self._last_note_prepared = None
        field_resources = getattr(self, "_field_resources", None)
        if field_resources is not None:
            field_resources.dispose()
            self._field_resources = None  # type: ignore[assignment]
        if self._effect_gl is not None:
            self._effect_gl.close()
            self._effect_gl = None
        dispose_stage = getattr(self, "_dispose_stage_provider", None)
        if dispose_stage is not None:
            try:
                dispose_stage()
            except Exception:
                pass
            self._dispose_stage_provider = None
        stage_gpu = getattr(self, "_stage_gpu", None)
        if stage_gpu is not None:
            stage_gpu.close()
            self._stage_gpu = None  # type: ignore[assignment]
        depth_snapshot = getattr(self, "_effect_depth_snapshot", None)
        if depth_snapshot is not None:
            depth_snapshot.dispose()
            self._effect_depth_snapshot = None
        color_snapshot = getattr(self, "_effect_color_snapshot", None)
        if color_snapshot is not None:
            color_snapshot.dispose()
            self._effect_color_snapshot = None
        self._frame_depth_binding = None
        self._frame_color_binding = None
        sampler_cache = getattr(self, "_sampler_cache", None)
        if sampler_cache is not None:
            try:
                sampler_cache.dispose()
            except Exception:
                pass
            self._sampler_cache = None  # type: ignore[assignment]
        device_state = getattr(self, "_device_state", None)
        if device_state is not None:
            device_state.invalidate()
            self._device_state = None  # type: ignore[assignment]
        for program in getattr(self, "_programs", {}).values():
            clear_packed_texture_cache(program)
        for resource in reversed(self._owned):
            try:
                resource.release()
            except Exception:
                pass
        self._owned.clear()
        for mapping in (
            getattr(self, "_programs", None),
            getattr(self, "_textures", None),
            getattr(self, "_samplers", None),
            getattr(self, "_meshes", None),
            getattr(self, "_mesh_geometries", None),
            getattr(self, "_applied_uniforms", None),
            getattr(self, "_device_states", None),
        ):
            if isinstance(mapping, dict):
                mapping.clear()
        try:
            self.ctx.release()
        except Exception:
            pass

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def _upload_textures(self) -> None:
        for entry in self.assets.textures.entries.values():
            if entry.kind != "texture":
                continue
            try:
                image = parse_ktx2(self.assets.textures.read(entry.name))
                self._textures[entry.name] = self._upload_ktx2(image)
            except (PackFormatError, ValueError):
                # 桌面端 BC 纹理不会进入 rgba8 档；该项仍保留明确失败点。
                continue

    def _upload_ktx2(self, image: Ktx2Image) -> Any:
        if image.faces != 1:
            raise ValueError("动态谱面不支持 cubemap 纹理")
        if image.vk_format != 37:
            raise ValueError(f"不支持 KTX2 vkFormat {image.vk_format}")
        texture = self.ctx.texture(
            (image.width, image.height),
            4,
            dtype="f1",
        )
        self._owned.append(texture)
        level_data: list[bytes] = []
        for index, level in enumerate(image.levels):
            data = image.read_level(index)
            expected = level.width * level.height * 4
            if len(data) != expected:
                raise ValueError(
                    f"KTX2 mip {index} 大小不匹配：{len(data)} != {expected}"
                )
            level_data.append(data)
        # 先写基级，再按随包声明的最大 level 分配 mip 链；随后逐级覆盖为
        # KTX2 原始 payload，避免用 GPU 下采样结果替代发布资源。即使只有
        # 基级也必须显式把 MAX_LEVEL 固定为 0：上游 texStorage2D 会这样建立
        # 完整纹理，否则继续使用 mipmap sampler 的材质会采成黑色。
        texture.write(level_data[0])
        texture.build_mipmaps(base=0, max_level=len(level_data) - 1)
        for index, data in enumerate(level_data[1:], start=1):
            texture.write(data, level=index)
        texture.filter = self._mgl.LINEAR_MIPMAP_LINEAR, self._mgl.LINEAR
        texture.repeat_x = False
        texture.repeat_y = False
        return texture

    def _texture(self, name: str) -> Any:
        try:
            return self._textures[_texture_key(name)]
        except KeyError as exc:
            raise RuntimeError(f"缺少纹理 {name}") from exc

    def _recorded_sampler(
        self,
        raw: object,
        *,
        owner: str,
        allow_anisotropy: bool,
    ) -> Any:
        gpu = getattr(self, "_gpu_gl", None)
        cache = getattr(self, "_sampler_cache", None)
        if gpu is not None and cache is not None:
            converter = (
                stage_sampler_parameters if allow_anisotropy else sampler_parameters
            )
            parameters = converter(gpu.sampler, raw, owner)
            return cache.sampler_for(parameters, owner)
        if not isinstance(raw, Mapping):
            raise ChartVideoUnsupportedError(f"{owner} 缺少 sampler 状态")
        values = tuple(
            raw.get(key)
            for key in (
                "addressU",
                "addressV",
                "minFilter",
                "magFilter",
                "mipFilter",
                "maxMipLevel",
                "maxAnisotropy",
            )
        )
        if not all(type(value) is int for value in values):
            raise ChartVideoUnsupportedError(f"{owner} sampler 字段不合法")
        return self._legacy_sampler(cast(tuple[int, ...], values), owner=owner)

    @staticmethod
    def _sampler_record(key: tuple[int, ...]) -> dict[str, int]:
        (
            address_u,
            address_v,
            min_filter,
            mag_filter,
            mip_filter,
            max_mip_level,
            max_anisotropy,
        ) = key
        return {
            "addressU": address_u,
            "addressV": address_v,
            "minFilter": min_filter,
            "magFilter": mag_filter,
            "mipFilter": mip_filter,
            "maxMipLevel": max_mip_level,
            "maxAnisotropy": max_anisotropy,
        }

    def _sampler(
        self,
        key: tuple[int, ...],
        *,
        owner: str = "GL",
        allow_anisotropy: bool = False,
    ) -> Any:
        gpu = getattr(self, "_gpu_gl", None)
        cache = getattr(self, "_sampler_cache", None)
        if gpu is not None and cache is not None:
            return self._recorded_sampler(
                self._sampler_record(key),
                owner=owner,
                allow_anisotropy=allow_anisotropy,
            )
        return self._legacy_sampler(key, owner=owner)

    def _legacy_sampler(self, key: tuple[int, ...], *, owner: str) -> Any:
        known = self._samplers.get(key)
        if known is not None:
            return known
        (
            address_u,
            address_v,
            min_filter,
            mag_filter,
            mip_filter,
            max_mip_level,
            max_anisotropy,
        ) = key
        if address_u not in {1, 2, 3} or address_v not in {1, 2, 3}:
            raise ChartVideoUnsupportedError(
                f"{owner} address mode {address_u}/{address_v} 不受支持"
            )
        if max_mip_level != 0:
            raise ChartVideoUnsupportedError(f"{owner} 非零 maxMipLevel 尚未实现")
        if min_filter == 3:
            if type(max_anisotropy) is not int or max_anisotropy < 1:
                raise ChartVideoUnsupportedError(f"{owner} anisotropy 参数不合法")
            effective_min_filter = 2
        else:
            if max_anisotropy != 1:
                raise ChartVideoUnsupportedError(
                    f"{owner} 需要 anisotropy 但 minFilter 不是 3"
                )
            effective_min_filter = min_filter
        filters = {
            (1, 0): self._mgl.NEAREST,
            (1, 1): self._mgl.NEAREST_MIPMAP_NEAREST,
            (1, 2): self._mgl.NEAREST_MIPMAP_LINEAR,
            (2, 0): self._mgl.LINEAR,
            (2, 1): self._mgl.LINEAR_MIPMAP_NEAREST,
            (2, 2): self._mgl.LINEAR_MIPMAP_LINEAR,
        }
        try:
            minimum = filters[(effective_min_filter, mip_filter)]
        except KeyError as exc:
            raise ChartVideoUnsupportedError(
                f"{owner} sampler filter 不受支持"
            ) from exc
        maximum = self._mgl.NEAREST if mag_filter == 1 else self._mgl.LINEAR
        try:
            sampler = self.ctx.sampler(
                repeat_x=address_u == 1,
                repeat_y=address_v == 1,
                filter=(minimum, maximum),
                anisotropy=float(max_anisotropy),
            )
        except Exception as exc:
            raise ChartVideoUnsupportedError(
                f"{owner} anisotropy={max_anisotropy} 不受当前 GL 支持"
            ) from exc
        try:
            apply_sampler_address_modes(
                sampler,
                address_u=address_u,
                address_v=address_v,
            )
        except BaseException:
            sampler.release()
            raise
        self._owned.append(sampler)
        self._samplers[key] = sampler
        return sampler

    def _field_sampler(
        self,
        raw: object,
        *,
        owner: str,
    ) -> Any:
        return self._recorded_sampler(
            raw,
            owner=owner,
            allow_anisotropy=True,
        )

    def _program(self, name: str, pack: Pack | None = None) -> Any:
        if name in self._programs:
            return self._programs[name]
        source_pack = pack or self.assets.main
        entry = source_pack.entries.get(f"shader/{name}")
        if entry is None:
            entry = source_pack.entries.get(f"field/shader/{name}")
        if entry is None:
            raise RuntimeError(f"缺少 shader {name}")
        vertex, fragment = source_pack.read(entry.name).split(b"\0", 1)
        program = self.ctx.program(
            vertex_shader=vertex.decode(),
            fragment_shader=fragment.decode(),
        )
        self._programs[name] = program
        self._owned.append(program)
        return program

    def _field_programs(self) -> None:
        for name in (
            "track",
            "wall",
            "80bd236c_1e297a2e",
            "8922abef_8d4b65cb",
        ):
            if self.assets.main.entries.get(f"field/shader/{name}"):
                self._program(name)

    def _packed_mesh(self, name: str, program: Any) -> _UploadedMesh:
        fields = mesh_binding_of(self.assets.main, name)
        layout = MESH_LAYOUTS.get(fields.layout)
        locations = (
            {
                attribute: _attribute_location(program, attribute)
                for attribute in layout.attributes
            }
            if layout is not None
            else {}
        )
        index_element_size = 2 if fields.index_type == "u16" else 4
        target = self._gpu_gl.mesh_target(
            program,
            index_element_size=index_element_size,
        )
        created = MeshCreation([], [])
        try:
            bound: BoundMesh = bind_mesh(
                target,
                {
                    "name": name,
                    "layout": fields.layout,
                    "stride": fields.stride,
                    "vertexCount": fields.vertex_count,
                    "indexCount": fields.index_count,
                    "indexType": fields.index_type,
                },
                fields.bytes,
                locations,
                created,
                self._mesh_geometries.get(name),
            )
        except BaseException:
            for vertex_array in reversed(created.vertex_arrays):
                try:
                    vertex_array.release()
                except Exception:
                    pass
            for buffer in reversed(created.buffers):
                try:
                    buffer.release()
                except Exception:
                    pass
            raise
        if name not in self._mesh_geometries:
            self._mesh_geometries[name] = bound.geometry
        # 先登记 buffers、后登记 VAO；close() 逆序释放时先解绑 VAO 再释放 buffers。
        self._owned.extend([*created.buffers, *created.vertex_arrays])
        return _UploadedMesh(
            vao=bound.vertex_array,
            buffers=(
                bound.geometry.vertex_buffer,
                bound.geometry.index_buffer,
            ),
            index_count=fields.index_count,
            index_type=fields.index_type,
        )

    def _field_mesh(self, name: str, program: Any) -> _UploadedMesh:
        mesh = read_mesh(self.assets.main, name)
        buffers: list[Any] = []
        content: list[tuple[Any, str, str]] = []
        for attr_name, attr in mesh.attributes.items():
            location = _attribute_location(program, attr_name)
            if location < 0:
                continue
            if (
                attr_name == "aColor"
                and mesh.layout is not None
                and "color" in mesh.layout
                and mesh.stride is not None
            ):
                color = np.ndarray(
                    shape=(mesh.vertex_count, 4),
                    dtype="u1",
                    buffer=mesh.vertex_data,
                    offset=attr.offset,
                    strides=(mesh.stride, 1),
                )
                data = np.ascontiguousarray(color.astype("f4") / 255.0)
            else:
                data = np.ascontiguousarray(mesh.attribute(attr_name).astype("f4"))
            buffer = self.ctx.buffer(data.tobytes())
            buffers.append(buffer)
            content.append((buffer, f"{attr.size}f", attr_name))
        index_dtype = "<u2" if mesh.index_type == "u16" else "<u4"
        index_data = np.ascontiguousarray(mesh.indices().astype(index_dtype))
        index_buffer = self.ctx.buffer(index_data.tobytes())
        buffers.append(index_buffer)
        vao = self.ctx.vertex_array(
            program,
            content,
            index_buffer=index_buffer,
            index_element_size=2 if mesh.index_type == "u16" else 4,
        )
        self._owned.extend([*buffers, vao])
        return _UploadedMesh(
            vao=vao,
            buffers=tuple(buffers),
            index_count=mesh.index_count,
            index_type=mesh.index_type,
        )

    def _mesh(self, name: str, program: Any) -> _UploadedMesh:
        key = (name, str(program))
        known = self._meshes.get(key)
        if known:
            return known
        entry = self.assets.main.entries.get(name)
        meta = entry.meta if entry is not None else None
        if isinstance(meta, Mapping) and (
            "attributes" not in meta or meta.get("layout") is not None
        ):
            uploaded = self._packed_mesh(name, program)
        else:
            uploaded = self._field_mesh(name, program)
        self._meshes[key] = uploaded
        return uploaded

    def _uniform_matrix(self, program: Any, name: str, matrix: np.ndarray) -> None:
        uniform = program.get(name, None)
        if uniform is None:
            return
        gpu = getattr(self, "_gpu_gl", None)
        if gpu is not None:
            gpu.uniform.uniform_matrix4fv(uniform, True, matrix.reshape(4, 4))
            return
        uniform.write(np.ascontiguousarray(matrix.reshape(4, 4).T).tobytes())

    def _set_uniform(self, program: Any, name: str, value: object) -> None:
        uniform = program.get(name, None)
        if uniform is None:
            return
        if hasattr(uniform, "value"):
            try:
                uniform.value = value
            except (TypeError, ValueError):
                pass

    def _apply_material_uniforms(
        self,
        program: Any,
        uniforms: Mapping[str, Any],
        *,
        locations: UniformLocations | None = None,
    ) -> None:
        resolved = (
            resolve_uniforms(
                self._gpu_gl.uniform,
                program,
                uniforms,
                ("uUvOffsetScale", *DEVICE_UNIFORMS),
            )
            if locations is None
            else locations
        )
        apply_program_uniforms(
            self._gpu_gl.uniform,
            self._applied_uniforms,
            program,
            resolved,
            uniforms,
            self._uniform_scratch,
        )

    def _device_state_for(
        self,
        commands: Mapping[int, int] | None,
        label: str,
    ) -> DeviceStateSet:
        pairs = () if commands is None else tuple(commands.items())
        known = self._device_states.get(pairs)
        if known is None:
            known = compile_device_state(pairs, label)
            self._device_states[pairs] = known
        return known

    def _apply_render_state(
        self,
        commands: Mapping[int, int] | None,
        *,
        program: Any,
        locations: UniformLocations,
        label: str,
    ) -> None:
        """编译并增量提交 pack 的完整 256 槽 fixed-function 状态。"""
        state = self._device_state_for(commands, label)
        assert_device_uniforms(state, locations, label)
        self._device_state.apply(state, program, locations)

    def _draw_mesh(
        self,
        drawable: _Drawable,
        *,
        view_projection: np.ndarray | None = None,
    ) -> None:
        locations = resolve_uniforms(
            self._gpu_gl.uniform,
            drawable.program,
            drawable.uniforms,
            ("uUvOffsetScale", *DEVICE_UNIFORMS),
        )
        self._apply_render_state(
            drawable.commands,
            program=drawable.program,
            locations=locations,
            label=drawable.label,
        )
        self._uniform_matrix(drawable.program, "uWorld", drawable.world)
        self._uniform_matrix(
            drawable.program,
            "uViewProjection",
            self._vp if view_projection is None else view_projection,
        )
        self._apply_material_uniforms(
            drawable.program,
            drawable.uniforms,
            locations=locations,
        )
        if drawable.scalar_uniform is not None:
            name, value = drawable.scalar_uniform
            self._gpu_gl.uniform.uniform1f(
                locations.get(name),
                value,
            )
        if drawable.uv_transform is not None:
            location = locations.get("uUvOffsetScale")
            if location is None:
                raise RuntimeError(
                    f"{drawable.label} 的 UV 动画 shader 缺少 uUvOffsetScale"
                )
            self._vec4_setter(
                location,
                drawable.uv_transform,
            )
        textures = drawable.textures
        if not textures and drawable.texture is not None:
            textures = (drawable.texture,)
        units = drawable.texture_units or tuple(range(len(textures)))
        if len(units) != len(textures):
            raise RuntimeError("纹理 unit 数量与纹理数量不一致")
        if len(drawable.samplers) not in {0, len(units)}:
            raise RuntimeError("sampler 数量与纹理 unit 数量不一致")
        if textures:
            names = drawable.texture_names
            by_name = drawable.texture_by_name
            if names and by_name is None:
                by_name = {
                    name: texture
                    for name, texture in zip(names, textures, strict=False)
                    if name is not None
                }
            apply_packed_textures(
                self._gpu_gl.uniform,
                drawable.program,
                units,
                dict(zip(units, textures, strict=True)),
                names,
                by_name,
                drawable.samplers,
            )
        drawable.mesh.vao.render(
            self._mgl.TRIANGLES,
            vertices=drawable.mesh.index_count,
        )
        if drawable.clear_samplers_after:
            for slot in range(len(drawable.samplers)):
                self._gpu_gl.uniform.bind_sampler(slot, None)

    def _field_drawable(
        self,
        *,
        mesh_name: str,
        program_name: str,
        texture_name: str | None,
        uniforms: Mapping[str, Any] | None = None,
        world: np.ndarray | None = None,
        commands: Mapping[int, int] | None = None,
        sampler: Mapping[str, Any] | None = None,
        label: str | None = None,
        scalar_uniform: tuple[str, float] | None = None,
    ) -> _Drawable:
        program = self._program(program_name)
        return _Drawable(
            program=program,
            mesh=self._mesh(mesh_name, program),
            texture=self._texture(texture_name) if texture_name else None,
            uniforms=uniforms if uniforms is not None else {},
            world=world if world is not None else np.eye(4, dtype="f4"),
            label=label or f"Field {mesh_name}",
            commands=commands,
            texture_names=(texture_name,) if texture_name else (),
            samplers=(
                (self._field_sampler(sampler, owner=f"Field {mesh_name}"),)
                if texture_name and sampler is not None
                else ()
            ),
            scalar_uniform=scalar_uniform,
        )

    def _wall_drawable(self) -> _Drawable:
        """按 wall template 构造 12 个顶点的动态 ground wall。"""
        meta = _meta(self.assets.main, "field/wall/meta")
        stride = int(meta["stride"])
        count = int(meta["count"])
        template = self.assets.main.read("field/wall/template")
        z_bytes = self.assets.main.read("field/wall/z")
        z_values = np.frombuffer(z_bytes, dtype="<u4")
        raw_id = _WALL_DEFAULT_RAW_ID
        if not 0 <= raw_id < len(z_values):
            raise ValueError("field wall raw id 越界")
        z = float(
            np.frombuffer(z_values[raw_id : raw_id + 1].tobytes(), dtype="<f4")[0]
        )
        positions = np.empty((count, 3), dtype="f4")
        colors = np.empty((count, 4), dtype="f4")
        uvs = np.empty((count, 2), dtype="f4")
        for vertex in range(count):
            offset = vertex * stride
            positions[vertex] = np.frombuffer(
                template[offset : offset + 12], dtype="<f4"
            )
            positions[vertex, 2] = z
            # 模板按 b,g,r,a 存色；引擎上传为线性 float。
            colors[vertex] = np.frombuffer(
                template[offset + 12 : offset + 16],
                dtype="u1",
            )[::-1] / np.float32(255.0)
            uvs[vertex] = np.frombuffer(
                template[offset + 16 : offset + 24],
                dtype="<f4",
            )
        indices = np.asarray(meta["indices"], dtype="<u2")
        program = self._program("wall")
        buffers = [
            self.ctx.buffer(np.ascontiguousarray(positions).tobytes()),
            self.ctx.buffer(np.ascontiguousarray(colors).tobytes()),
            self.ctx.buffer(np.ascontiguousarray(uvs).tobytes()),
            self.ctx.buffer(np.ascontiguousarray(indices).tobytes()),
        ]
        vao = self.ctx.vertex_array(
            program,
            [
                (buffers[0], "3f", "aPosition"),
                (buffers[1], "4f", "aColor"),
                (buffers[2], "2f", "aUv0"),
            ],
            index_buffer=buffers[3],
            index_element_size=2,
        )
        self._owned.extend([vao, *buffers])
        return _Drawable(
            program=program,
            mesh=_UploadedMesh(
                vao=vao,
                buffers=tuple(buffers),
                index_count=len(indices),
                index_type="u16",
            ),
            texture=self._texture(str(meta["textureId"])),
            uniforms={},
            world=np.eye(4, dtype="f4"),
            label="field wall",
            commands=_commands(meta),
            texture_names=(str(meta["textureId"]),),
            samplers=(self._field_sampler(meta.get("sampler"), owner="field wall"),),
        )

    def _field_draws(self) -> list[SceneDraw]:
        divider_options = _meta(
            self.assets.main,
            "field/divider-options",
        )
        default_row = divider_options.get("defaultRow")
        if type(default_row) is not int:
            raise RuntimeError("field/divider-options 元数据不合法")
        seconds = float(np.float32(self._frame_ms / 1000.0))
        bar_positions = tuple(
            float(value)
            for value in (
                self._barline_positions(
                    self._barline_score,
                    seconds,
                    28,
                    1.0,
                )
                if self._barline_times_ms
                else ()
            )
        )
        frame = FieldFrame(
            view=self._field_camera.view,
            projection=self._field_camera.projection,
            view_projection=self._field_camera.view_projection,
            environment=self._field_camera.environment,
            wall_raw_id=_WALL_DEFAULT_RAW_ID,
            mask_shown=self._field_mask_shown,
            divider_row=default_row,
            divider_color=self._line_color,
            bar_positions=bar_positions,
        )

        def commit(draw: FieldDraw) -> None:
            draw.draw()

        return [
            scene_draw(
                pass_index=draw.pass_index,
                key=draw.key,
                depth=draw.depth,
                action=lambda draw=draw: commit(draw),
            )
            for draw in self._field_resources.draws(frame)
        ]

    def _field_primitive_draw(
        self,
        drawable: _Drawable,
        meta: Mapping[str, Any],
    ) -> SceneDraw:
        pass_index, key, sort_distance_offset = _field_head(meta, "Field primitive")
        sort_position = _field_sort_numbers(
            meta.get("sortPosition"),
            3,
            "Field primitive sortPosition",
        )
        depth = self._field_sort_depth.primitive(
            sort_position,
            sort_distance_offset,
        )
        return scene_draw(
            pass_index=pass_index,
            key=key,
            depth=depth,
            action=lambda: self._draw_mesh(
                drawable,
                view_projection=self._field_vp,
            ),
        )

    def _field_model_draw(
        self,
        drawable: _Drawable,
        *,
        pass_index: int,
        key: int,
        sort_world3x4: tuple[float, ...],
        sort_distance_offset: float,
    ) -> SceneDraw:
        depth = self._field_sort_depth.model(
            sort_world3x4,
            sort_distance_offset,
        )
        return scene_draw(
            pass_index=pass_index,
            key=key,
            depth=depth,
            action=lambda: self._draw_mesh(
                drawable,
                view_projection=self._field_vp,
            ),
        )

    def _barline_draws(self) -> list[SceneDraw]:
        bar_meta = _meta(self.assets.main, "field/barline")
        if not self.score.notes or not self._barline_times_ms:
            return []
        color_index = min(len(bar_meta["byColor"]) - 1, self._line_color)
        program = self._program(str(bar_meta["program"]))
        mesh = self._mesh(str(bar_meta["mesh"]), program)
        texture = self._texture(str(bar_meta["byColor"][color_index]))
        uniforms = bar_meta.get("uniforms", {})
        order = _field_order(bar_meta, "field/barline")
        base_world = _field_affine(bar_meta, "world3x4", "field/barline")
        base_sort_world3x4 = order.sort_world3x4
        result: list[SceneDraw] = []
        seconds = float(np.float32(self._frame_ms / 1000.0))
        for z in self._barline_positions(
            self._barline_score,
            seconds,
            28,
            1.0,
        ):
            scale = barline_scale(self._vp, z)
            world = base_world.copy()
            world[2, 2] = scale
            world[2, 3] = z
            sort_world3x4 = list(base_sort_world3x4)
            sort_world3x4[10] = float(np.float32(scale))
            sort_world3x4[11] = float(np.float32(z))
            result.append(
                self._field_model_draw(
                    _Drawable(
                        program=program,
                        mesh=mesh,
                        texture=texture,
                        uniforms=uniforms,
                        world=world,
                        label="field barline",
                        commands=_commands(bar_meta),
                        texture_names=(str(bar_meta["byColor"][color_index]),),
                        samplers=(
                            self._field_sampler(
                                bar_meta.get("sampler"),
                                owner="field barline",
                            ),
                        ),
                    ),
                    pass_index=order.pass_index,
                    key=order.key,
                    sort_world3x4=tuple(sort_world3x4),
                    sort_distance_offset=order.sort_distance_offset,
                )
            )
        return result

    def _render_note(
        self,
        model_id: int,
        matrix: np.ndarray,
    ) -> None:
        entry = self.assets.main.entries.get(f"note/model/{model_id}")
        if entry is None:
            return
        meta = entry.meta
        program_name = str(meta.get("program", ""))
        if not program_name:
            return
        program = self._program(program_name)
        meshes = meta.get("meshes")
        materials = meta.get("materials")
        if not isinstance(meshes, list) or not isinstance(materials, list):
            return
        for mesh_name in meshes:
            mesh_id = str(mesh_name)
            material = next(
                (
                    item
                    for item in materials
                    if isinstance(item, Mapping) and item.get("mesh") == mesh_id
                ),
                {},
            )
            raw_texture_names = material.get("textureNames", ())
            textures: list[Any] = []
            names: list[str] = []
            if isinstance(raw_texture_names, list):
                for texture_name in raw_texture_names:
                    if isinstance(texture_name, str) and texture_name:
                        textures.append(self._texture(texture_name))
                        names.append(texture_name)
            raw_units = material.get("textures", ())
            if (
                isinstance(raw_units, list)
                and len(raw_units) == len(textures)
                and all(type(unit) is int for unit in raw_units)
            ):
                units = tuple(int(unit) for unit in raw_units)
            else:
                units = tuple(range(len(textures)))
            raw_samplers = material.get("samplers", ())
            samplers: tuple[Any, ...] = ()
            if textures and isinstance(raw_samplers, list):
                if len(raw_samplers) == len(textures):
                    samplers = tuple(
                        self._recorded_sampler(
                            raw_sampler,
                            owner=f"Model {model_id} mesh {mesh_id}",
                            allow_anisotropy=False,
                        )
                        for raw_sampler in raw_samplers
                    )
            mesh_matrix = _mesh_matrix(self.assets.main, mesh_id)
            composed = matrix @ mesh_matrix
            self._draw_mesh(
                _Drawable(
                    program=program,
                    mesh=self._mesh(mesh_id, program),
                    texture=textures[0] if textures else None,
                    uniforms=material.get("uniforms", {}),
                    world=composed,
                    label=f"Note model {model_id} mesh {mesh_id}",
                    commands=_commands(material),
                    textures=tuple(textures),
                    texture_units=units,
                    texture_names=tuple(names),
                    texture_by_name=dict(zip(names, textures, strict=True)),
                    samplers=samplers,
                    clear_samplers_after=True,
                ),
            )

    def _note_depth(self, note_ms: float) -> float:
        return note_depth(
            self.score.timeline,
            note_ms,
            self._frame_ms,
        )

    def _render_flat_note(self, index: int, note: LxchuNote, note_ms: float) -> None:
        if note.kind is LxchuObjectKind.CRUSH:
            return
        z = self._note_depth(note_ms)
        if not -550.0 <= z <= 40.0:
            return
        model_id = _model_for_note(
            note,
            variant=self._note_variant[index],
            alternate=self._note_alternate[index],
        )
        x = lane_position(note.lane, note.width)
        sx = np.float32(note.width) / np.float32(
            _model_units(self.assets.main, model_id)
        )
        matrix = _world_matrix(x, 0.0, z, float(sx), 1.0, 1.0)
        self._render_note(model_id, matrix)

    def _render_long_band(self, note: LxchuNote) -> None:
        if (
            note.kind in {LxchuObjectKind.SLIDE, LxchuObjectKind.CRUSH}
            and note.segments
        ):
            previous_lane = note.lane
            previous_width = note.width
            for segment in note.segments:
                self._render_segment_band(
                    note,
                    segment,
                    start_lane=previous_lane,
                    start_width=previous_width,
                )
                previous_lane = segment.lane
                previous_width = segment.width
            return
        head_ms = self.score.timeline.ms_at_tick(note.start_tick)
        end_ms = self.score.timeline.ms_at_tick(note.end_tick)
        head_z = self._note_depth(head_ms)
        tail_z = self._note_depth(end_ms)
        if tail_z < -550.0 or head_z > 40.0:
            return
        clamped_head = min(40.0, head_z)
        clamped_tail = max(-550.0, tail_z)
        if clamped_head - clamped_tail > 0.25:
            self._render_band(note, clamped_tail, clamped_head)

    def _render_segment_band(
        self,
        note: LxchuNote,
        segment: LxchuSegment,
        *,
        start_lane: int,
        start_width: int,
    ) -> None:
        """按两个关节的中心和宽度裁出可见 band，而不是把整条谱面压到单 lane。"""
        start_ms = self.score.timeline.ms_at_tick(segment.start_tick)
        end_ms = self.score.timeline.ms_at_tick(segment.end_tick)
        start_z = self._note_depth(start_ms)
        end_z = self._note_depth(end_ms)
        if max(start_z, end_z) < -550.0 or min(start_z, end_z) > 40.0:
            return
        start_x = lane_position(start_lane, start_width)

        def clipped(axis: float, z: float) -> tuple[float, float]:
            if -550.0 <= z <= 40.0:
                return axis, z
            other_z = end_z if z == start_z else start_z
            other_axis = end_x if z == start_z else start_x
            bound = -550.0 if z < -550.0 else 40.0
            span = z - other_z
            if abs(span) < 1e-8:
                return axis, bound
            ratio = (bound - z) / span
            return axis + (other_axis - axis) * ratio, bound

        end_x = lane_position(segment.lane, segment.width)
        start_x, start_z = clipped(start_x, start_z)
        end_x, end_z = clipped(end_x, end_z)
        near_x, far_x, near_z, far_z = (
            (start_x, end_x, start_z, end_z)
            if start_z >= end_z
            else (end_x, start_x, end_z, start_z)
        )
        start_half = np.float32(start_width) * np.float32(2.0)
        end_half = np.float32(segment.width) * np.float32(2.0)
        near_half, far_half = (
            (start_half, end_half) if start_z >= end_z else (end_half, start_half)
        )
        if note.kind is LxchuObjectKind.CRUSH:
            profiles = ("note/band/slide/2/13",)
        else:
            # SLIDE kind 0 的三层：body 4/1、centre 3/2、pulse 3/3。当前 CP1
            # 没有 band mode 事件，先提交始终存在的 body 与 centre，pulse 留待
            # 生命周期事件接入后按 mode=1 绘制。
            profiles = ("note/band/slide/4/1", "note/band/slide/3/2")
        for profile in profiles:
            self._draw_band_quad(
                near_x=near_x,
                far_x=far_x,
                near_z=near_z,
                far_z=far_z,
                near_half=float(near_half),
                far_half=float(far_half),
                profile=profile,
            )

    def _render_long_markers(self, index: int, note: LxchuNote) -> None:
        head_ms = self.score.timeline.ms_at_tick(note.start_tick)
        end_ms = self.score.timeline.ms_at_tick(note.end_tick)
        head_z = self._note_depth(head_ms)
        tail_z = self._note_depth(end_ms)
        if head_z <= 40.0 and head_z >= -550.0:
            self._render_flat_note(index, note, head_ms)
        if tail_z <= 40.0 and tail_z >= -550.0:
            model_id = _model_for_note(
                note,
                variant=self._note_variant[index],
                alternate=self._note_alternate[index],
                tail=True,
            )
            x = lane_position(note.lane, note.width)
            sx = np.float32(note.width) / np.float32(
                _model_units(self.assets.main, model_id)
            )
            self._render_note(
                model_id,
                _world_matrix(x, 0.0, tail_z, float(sx), 1.0, 1.0),
            )
        if note.kind is LxchuObjectKind.SLIDE:
            self._render_slide_joints(index, note)

    def _render_slide_joints(self, index: int, note: LxchuNote) -> None:
        """在闭合关节处绘制滑块标记；仅链尾关节受挂接 AIR 的模型变体影响。"""
        for segment_index, segment in enumerate(note.segments):
            last = segment_index == len(note.segments) - 1
            if not segment.shown and not last:
                continue
            end_ms = self.score.timeline.ms_at_tick(segment.end_tick)
            z = self._note_depth(end_ms)
            if not -550.0 <= z <= 40.0:
                continue
            if last and note.attachments:
                model_id = _HOLD_TAIL_AIR_MODELS[_width_index(segment.width)]
            else:
                model_id = _SLIDE_JOINT_MODELS[_width_index(segment.width)]
            x = lane_position(segment.lane, segment.width)
            sx = np.float32(segment.width) / np.float32(
                _model_units(self.assets.main, model_id)
            )
            self._render_note(
                model_id,
                _world_matrix(x, 0.0, z, float(sx), 1.0, 1.0),
            )

    def _render_crush(self, note: LxchuNote) -> None:
        """Crush 是 AIR ladder 式分段轨迹；每个采样点使用独立的第一/后续模型。"""
        previous_lane = note.lane
        previous_width = note.width
        for segment in note.segments:
            self._render_segment_band(
                note,
                segment,
                start_lane=previous_lane,
                start_width=previous_width,
            )
            previous_lane = segment.lane
            previous_width = segment.width
        points: list[tuple[int, int, int, float]] = [
            (
                note.start_tick,
                note.lane,
                note.width,
                float(note.crush_height_tenths or 10) * 0.1,
            )
        ]
        points.extend(
            (
                segment.end_tick,
                segment.lane,
                segment.width,
                float(segment.height_tenths) * 0.1,
            )
            for segment in note.segments
        )
        # Crush 标记由 `_compose_crush_marker` 在屏幕空间合成。它的 pack 模型由
        # 多条实例化 effect pass 组成，直接逐个 mesh 绘制会把辅助特效当成实体格子。

    def _compose_crush_marker(self, frame: np.ndarray) -> np.ndarray:
        """绘制离判定线最近的 Crush 采样；marker 在 CP1 中保持可读的铬色 X 轮廓。"""
        candidates: list[tuple[float, float, int, int, float]] = []
        for note in self.score.notes:
            if note.kind is not LxchuObjectKind.CRUSH:
                continue
            note_ms = self.score.timeline.ms_at_tick(note.start_tick)
            z = self._note_depth(note_ms)
            if -550.0 <= z <= 40.0:
                candidates.append(
                    (
                        z,
                        note_ms,
                        note.lane,
                        note.width,
                        float(note.crush_height_tenths or 10) * 0.1,
                    )
                )
        if not candidates:
            return frame

        from PIL import Image, ImageDraw, ImageFilter

        _z, note_ms, lane, width, height = min(
            candidates,
            key=lambda item: abs(item[0] + 120.0),
        )
        z = self._note_depth(note_ms)
        y = np.float32(
            np.float32(
                np.float32(np.float32(height) - np.float32(1.0))
                * np.float32(3.8934998512268066)
            )
            + np.float32(0.14999961853027344)
        )
        point = self._vp.reshape(4, 4) @ np.array(
            [lane_position(lane, width), float(y), z, 1.0],
            dtype="f4",
        )
        center_x = float((point[0] / point[3] + 1.0) * 0.5 * self.width)
        center_y = float((1.0 - point[1] / point[3]) * 0.5 * self.height)
        size = float(np.clip(38.0 + abs(z) * 0.22, 48.0, 120.0))
        margin = round(size * 0.35)
        layer_width = round(size * 2 + margin * 2)
        layer_height = round(size * 1.1 + margin * 2)
        layer = Image.new("RGBA", (layer_width, layer_height))
        draw = ImageDraw.Draw(layer)
        dark = (42, 42, 48, 235)
        chrome = (228, 228, 232, 255)
        local_x = layer_width * 0.5
        local_y = layer_height * 0.5
        for angle in (-1.0, 1.0):
            draw.line(
                (
                    local_x - size,
                    local_y - angle * size * 0.42,
                    local_x + size,
                    local_y + angle * size * 0.42,
                ),
                fill=chrome,
                width=max(3, round(size * 0.07)),
            )
            draw.line(
                (
                    local_x - size * 0.72,
                    local_y - angle * size * 0.3,
                    local_x + size * 0.72,
                    local_y + angle * size * 0.3,
                ),
                fill=dark,
                width=max(1, round(size * 0.025)),
            )
        glow = layer.filter(ImageFilter.GaussianBlur(size * 0.08))
        image = Image.fromarray(frame, "RGB").convert("RGBA")
        offset = (
            round(center_x - layer_width * 0.5),
            round(center_y - layer_height * 0.5),
        )
        image.alpha_composite(glow, offset)
        image.alpha_composite(layer, offset)
        return np.asarray(image.convert("RGB"))

    def _render_band(self, note: LxchuNote, far_z: float, near_z: float) -> None:
        x = lane_position(note.lane, note.width)
        half_width = float(np.float32(note.width) * 2.0)
        self._draw_band_quad(
            near_x=x,
            far_x=x,
            near_z=near_z,
            far_z=far_z,
            near_half=half_width,
            far_half=half_width,
            profile="note/band/hold",
        )

    def _draw_band_quad(
        self,
        *,
        near_x: float,
        far_x: float,
        near_z: float,
        far_z: float,
        near_half: float,
        far_half: float,
        profile: str,
    ) -> None:
        meta = _meta(self.assets.main, profile)
        texture_name = meta.get("texture")
        program_name = meta.get("program")
        if not isinstance(texture_name, str) or not isinstance(program_name, str):
            raise RuntimeError(f"band {profile} 元数据不完整")
        texture = self._texture(texture_name)
        program = self._program(program_name)
        positions = np.array(
            [
                near_x - near_half,
                0.0,
                near_z,
                near_x + near_half,
                0.0,
                near_z,
                far_x - far_half,
                0.0,
                far_z,
                near_x + near_half,
                0.0,
                near_z,
                far_x + far_half,
                0.0,
                far_z,
                far_x - far_half,
                0.0,
                far_z,
            ],
            dtype="f4",
        ).reshape(6, 3)
        uvs = np.array(
            [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)],
            dtype="f4",
        )
        colors = np.ones((6, 4), dtype="f4")
        position_buffer = self.ctx.buffer(positions.tobytes())
        uv_buffer = self.ctx.buffer(uvs.tobytes())
        color_buffer = self.ctx.buffer(colors.tobytes())
        vao = self.ctx.vertex_array(
            program,
            [
                (position_buffer, "3f", "aPosition"),
                (uv_buffer, "2f", "aUv0"),
                (color_buffer, "4f", "aColor"),
            ],
        )
        try:
            commands = _commands(meta)
            uniforms = meta.get("uniforms", {})
            locations = resolve_uniforms(
                self._gpu_gl.uniform,
                program,
                uniforms,
                ("uViewProjection", "uScalar1d4", *DEVICE_UNIFORMS),
            )
            self._apply_render_state(
                commands,
                program=program,
                locations=locations,
                label=f"band {profile}",
            )
            self._uniform_matrix(program, "uViewProjection", self._vp)
            self._gpu_gl.uniform.uniform1f(locations.get("uScalar1d4"), 1.0)
            self._apply_material_uniforms(
                program,
                uniforms,
                locations=locations,
            )
            sampler_state = meta.get("sampler")
            if not isinstance(sampler_state, Mapping):
                raise RuntimeError(f"band {profile} 缺少 sampler")
            sampler = self._recorded_sampler(
                sampler_state,
                owner=f"band {profile}",
                allow_anisotropy=False,
            )
            apply_packed_textures(
                self._gpu_gl.uniform,
                program,
                (0,),
                {},
                (texture_name,),
                {texture_name: texture},
                (sampler,),
            )
            vao.render(self._mgl.TRIANGLES, vertices=6)
            self._gpu_gl.uniform.bind_sampler(0, None)
        finally:
            vao.release()
            position_buffer.release()
            uv_buffer.release()
            color_buffer.release()

    def _render_air(
        self,
        note: LxchuNote,
        attachment: LxchuAir | LxchuAirHold | LxchuAirSlide,
    ) -> None:
        if isinstance(attachment, LxchuAir):
            tick = note.end_tick
            direction = attachment.direction
        elif isinstance(attachment, LxchuAirHold):
            tick = attachment.end_tick
            direction = "up"
        else:
            tick = attachment.segments[-1].end_tick
            direction = "up"
        air_ms = self.score.timeline.ms_at_tick(tick)
        z = self._note_depth(air_ms)
        if not -550.0 <= z <= 40.0:
            return
        model_id = _air_model(direction, note.width)
        x = lane_position(note.lane, note.width)
        sx = np.float32(note.width) / np.float32(
            _model_units(self.assets.main, model_id)
        )
        if direction in {"upleft", "downright"}:
            sx = -sx
        self._render_note(
            model_id,
            _world_matrix(x, 0.0, z, float(sx), 1.0, 1.2999999523162842),
        )

    def _render_note_instance(
        self,
        packet: NoteInstance,
        binding: NoteGlBinding,
    ) -> None:
        """按已验证 material binding 消费 canonical note packet。"""
        model = self.assets.main.entries.get(packet.model)
        if model is None:
            raise RuntimeError(f"缺少模型 {packet.model}")
        del model
        program = self._program(binding.program)
        textures = tuple(
            self._texture(cast(str, name)) for name in binding.texture_names
        )
        gpu = getattr(self, "_gpu_gl", None)
        cache = getattr(self, "_sampler_cache", None)
        if gpu is not None and cache is not None:
            recorded_samplers = [
                self._sampler_record(key) for key in binding.sampler_keys
            ]
            samplers = tuple(
                slot_samplers(
                    gpu.sampler,
                    cache,
                    recorded_samplers,
                    len(binding.units),
                    f"Model {binding.model} part {packet.mesh}",
                )
            )
        else:
            samplers = tuple(
                self._sampler(
                    key,
                    owner=f"Model {binding.model} part {packet.mesh}",
                    allow_anisotropy=False,
                )
                for key in binding.sampler_keys
            )
        world = np.eye(4, dtype="f4")
        world[:3, :4] = np.asarray(packet.world, dtype="f4").reshape(3, 4)
        self._draw_mesh(
            _Drawable(
                program=program,
                mesh=self._mesh(packet.mesh, program),
                texture=textures[0] if textures else None,
                uniforms=binding.uniforms,
                world=world,
                label=f"Note {binding.model} mesh {binding.mesh}",
                commands=dict(binding.commands),
                textures=tuple(textures),
                texture_units=binding.units,
                texture_names=binding.texture_names,
                texture_by_name={
                    name: texture
                    for name, texture in zip(
                        binding.texture_names,
                        textures,
                        strict=True,
                    )
                    if name is not None
                },
                samplers=samplers,
                uv_transform=binding.uv_transform(),
                clear_samplers_after=True,
            ),
            view_projection=self._field_vp,
        )

    def _render_band_draw(self, band: BandDraw) -> None:
        """消费 ``bands_runtime`` 的 24-byte 顶点与真实 pack profile。"""
        meta = _meta(self.assets.main, band.profile)
        texture_name = meta.get("texture")
        program_name = meta.get("program")
        if not isinstance(texture_name, str) or not isinstance(program_name, str):
            raise RuntimeError(f"band {band.profile} 元数据不完整")
        program = self._program(program_name)
        texture = self._texture(texture_name)
        sampler_state = meta.get("sampler")
        if not isinstance(sampler_state, Mapping):
            raise RuntimeError(f"band {band.profile} 缺少 sampler")
        sampler = self._recorded_sampler(
            sampler_state,
            owner=f"band {band.profile}",
            allow_anisotropy=False,
        )
        positions = np.asarray(
            [(item.x, item.y, item.z) for item in band.vertices],
            dtype="f4",
        )
        uvs = np.asarray([(item.u, item.v) for item in band.vertices], dtype="f4")
        colors = np.asarray(
            [
                np.frombuffer(item.color.to_bytes(4, "little"), dtype="u1")
                for item in band.vertices
            ],
            dtype="u1",
        ).astype("f4") / np.float32(255.0)
        position_buffer = self.ctx.buffer(positions.tobytes())
        uv_buffer = self.ctx.buffer(uvs.tobytes())
        color_buffer = self.ctx.buffer(colors.tobytes())
        vao = self.ctx.vertex_array(
            program,
            [
                (position_buffer, "3f", "aPosition"),
                (uv_buffer, "2f", "aUv0"),
                (color_buffer, "4f", "aColor"),
            ],
        )
        try:
            commands = _commands(meta)
            uniforms = meta.get("uniforms", {})
            locations = resolve_uniforms(
                self._gpu_gl.uniform,
                program,
                uniforms,
                ("uViewProjection", "uScalar1d4", *DEVICE_UNIFORMS),
            )
            self._apply_render_state(
                commands,
                program=program,
                locations=locations,
                label=f"band {band.profile}",
            )
            self._uniform_matrix(program, "uViewProjection", self._field_vp)
            self._gpu_gl.uniform.uniform1f(
                locations.get("uScalar1d4"),
                band.scalar,
            )
            self._apply_material_uniforms(
                program,
                uniforms,
                locations=locations,
            )
            apply_packed_textures(
                self._gpu_gl.uniform,
                program,
                (0,),
                {},
                (texture_name,),
                {texture_name: texture},
                (sampler,),
            )
            vao.render(self._mgl.TRIANGLES, vertices=len(band.vertices))
            self._gpu_gl.uniform.bind_sampler(0, None)
        finally:
            vao.release()
            position_buffer.release()
            uv_buffer.release()
            color_buffer.release()

    def _note_draws(self) -> list[SceneDraw]:
        if not self._approximate_effects:
            result = self._note_runtime.evaluate(self._frame_ms / 1000.0)
            air = self._air_runtime.evaluate(self._frame_ms / 1000.0)
            unsupported = result.unsupported + air.unsupported
            if unsupported:
                raise ChartVideoUnsupportedError(
                    "中二谱面正式渲染存在未覆盖语义："
                    + "；".join(dict.fromkeys(unsupported))
                )
            bands = (*result.bands, *air.bands)
            for band in bands:
                if band.pass_index is None or band.key is None or band.depth is None:
                    raise RuntimeError(f"band {band.profile} 缺少最终排序字段")
                if band.pass_index == 0:
                    raise RuntimeError(
                        f"band {band.profile} 位于按 depth 排序的 pass 0"
                    )
            prepared_instances: list[NoteInstance] = []
            for packet in (*result.instances, *air.instances):
                material = self._note_runtime.material_for(
                    packet.model,
                    packet.mesh,
                )
                if material.uv is not None and packet.frame is None:
                    packet = replace(
                        packet,
                        frame=self._note_runtime.animation_frame_for(
                            packet.model,
                            packet.mesh,
                            self._frame_ms / 1000.0,
                        ),
                    )
                prepared_instances.append(packet)
            renderer = getattr(self, "_note_renderer", None)
            if renderer is None:
                raise RuntimeError("Notes renderer 已关闭")
            frame_input = build_note_frame_input(
                renderer,
                instances=prepared_instances,
                bands=bands,
            )

            def model_depth(joint: Any, offset: float) -> float:
                return float(self._field_sort_depth.model(joint, offset))

            def band_depth(profile: str) -> float:
                known = self._note_band_depths.get(profile)
                if known is not None:
                    return known
                entry = self.assets.main.entries.get(profile)
                meta = getattr(entry, "meta", {}) if entry is not None else {}
                position = meta.get("sortPosition")
                offset = meta.get("sortDistanceOffset")
                if (
                    not isinstance(position, (list, tuple))
                    or len(position) != 3
                    or not isinstance(offset, (int, float))
                ):
                    raise ValueError(
                        f"Band {profile} has no primitive sort inputs; "
                        "rebuild the note pack"
                    )
                value = float(self._field_sort_depth.primitive(position, float(offset)))
                self._note_band_depths[profile] = value
                return value

            prepared = renderer.prepare(
                frame_input,
                NoteFrameOrder(
                    camera_position=self._field_camera.eye,
                    model_depth=model_depth,
                    band_depth=band_depth,
                ),
            )
            self._last_note_prepared = prepared
            self.note_unsupported = ()
            self.air_unsupported = ()
            return list(
                prepared_scene_draws(
                    prepared.entries,
                    scene_pass_of=_scene_note_pass,
                )
            )
        self._render_approximate_notes()
        return []

    def _stage_draws(self) -> list[SceneDraw]:
        provider = getattr(self, "_stage_frame_provider", None)
        if provider is None:
            return []
        frame = provider(self._frame_ms / 1000.0)
        if frame is None:
            return []
        stage_gpu = self._stage_gpu
        if stage_gpu is None:
            raise RuntimeError("Stage GPU renderer 已关闭")
        prepare_frame = getattr(stage_gpu, "prepare_frame", None)
        prepared_draws = (
            prepare_frame(
                frame,
                width=self.width,
                height=self.height,
            )
            if callable(prepare_frame)
            else stage_gpu.prepare(frame)
        )
        result: list[SceneDraw] = []
        for stage_draw in cast(Iterable[Any], prepared_draws):
            draw = scene_draw(
                pass_index=stage_draw.pass_index,
                key=stage_draw.key,
                depth=stage_draw.depth,
                action=lambda stage_draw=stage_draw: self._draw_stage_entry(stage_draw),
            )
            result.append(
                _EffectSceneDraw(
                    draw.pass_index,
                    draw.key,
                    draw.depth,
                    draw.action,
                    requires_depth_snapshot=stage_draw.requires_depth_snapshot,
                    requires_color_snapshot=stage_draw.requires_color_snapshot,
                )
            )
        return result

    def _draw_stage_entry(self, draw: StageGpuDraw) -> None:
        depth = getattr(self, "_frame_depth_binding", None)
        color = getattr(self, "_frame_color_binding", None)
        stage_gpu = self._stage_gpu
        if stage_gpu is None:
            raise RuntimeError("Stage GPU renderer 已关闭")
        stage_gpu.draw(draw, depth=depth, color=color)

    def _effect_draws(self) -> list[SceneDraw]:
        if self._effect_scene is None:
            return []
        if self._effect_gl is None:
            raise RuntimeError("effect scene 已配置但 GL renderer 未初始化")
        packets = self._effect_scene.packets_at_fraction(
            self._frame_ms / 1000.0,
        )
        # 上游 notes.ts 把 key < 0x100 的 packet 交给 Stage 的 fieldEffects
        # 通道；本产品不创建 Stage，关闭谱面背景时该通道根本不会执行。
        packets = _scene_effect_packets(packets)
        frame = EffectGlFrame(
            viewport=(self.width, self.height),
            camera=self._field_camera,
            depth=self._field_sort_depth,
        )
        entries = self._effect_gl.prepare(packets, frame)
        result: list[SceneDraw] = []
        for entry in entries:
            draw = scene_draw(
                pass_index=entry.pass_index,
                key=entry.key,
                depth=entry.depth,
                action=lambda entry=entry: self._draw_effect_entry(entry),
            )
            result.append(
                _EffectSceneDraw(
                    draw.pass_index,
                    draw.key,
                    draw.depth,
                    draw.action,
                    requires_depth_snapshot=bool(
                        getattr(entry, "requires_depth_snapshot", False)
                    ),
                    requires_color_snapshot=bool(
                        getattr(entry, "requires_color_snapshot", False)
                    ),
                )
            )
        return result

    def _draw_effect_entry(self, entry: Any) -> None:
        """执行 effect packet 后使主 tracker 失效，避免沿用其外部状态写入。"""
        try:
            entry.draw()
        finally:
            self._device_state.invalidate()

    def _render_approximate_notes(self) -> None:
        """显式诊断模式；不得用于一比一产物。"""
        visible: list[tuple[float, int, LxchuNote, float]] = []
        for index, note in enumerate(self.score.notes):
            note_ms = self.score.timeline.ms_at_tick(note.start_tick)
            z = self._note_depth(note_ms)
            end_ms = self.score.timeline.ms_at_tick(note.end_tick)
            end_z = self._note_depth(end_ms)
            if (-550.0 <= z <= 40.0) or (-550.0 <= end_z <= 40.0):
                visible.append((z, index, note, note_ms))
        visible.sort(key=lambda item: item[0])
        # 所有 band 先画，再由音符头/尾/AIR 覆盖；否则同刻长条会吞掉 TAP。
        for _z, _index, note, _note_ms in visible:
            if note.kind is LxchuObjectKind.CRUSH:
                continue
            if note.end_tick > note.start_tick:
                self._render_long_band(note)
        for _z, index, note, note_ms in visible:
            if note.kind is LxchuObjectKind.CRUSH:
                self._render_crush(note)
                continue
            if note.end_tick > note.start_tick:
                self._render_long_markers(index, note)
            else:
                self._render_flat_note(index, note, note_ms)
            for attachment in note.attachments:
                self._render_air(note, attachment)

    def _render_effects(self) -> None:
        """自动播放判定线打击光效；按绝对时刻重建，不依赖上一帧。"""
        program = self._approx_band_program
        if program is None:
            return
        texture = self._texture("chu_notes_tap_01_v110")
        try:
            for judgment in self._judgments:
                age_ms = self._frame_ms - judgment.time_ms
                if age_ms < -8.0 or age_ms > 240.0:
                    continue
                progress = max(0.0, min(1.0, age_ms / 240.0))
                note = self.score.notes[judgment.note_index]
                x = lane_position(note.lane, note.width)
                width = max(4.0, float(note.width) * 5.0 * (1.0 + progress * 1.6))
                z = -55.0
                alpha = 0.72 * (1.0 - progress)
                vertices = np.array(
                    [
                        x - width,
                        -5.5,
                        z,
                        0.0,
                        0.0,
                        x + width,
                        -5.5,
                        z,
                        1.0,
                        0.0,
                        x - width,
                        5.5,
                        z,
                        0.0,
                        1.0,
                        x + width,
                        -5.5,
                        z,
                        1.0,
                        0.0,
                        x + width,
                        5.5,
                        z,
                        1.0,
                        1.0,
                        x - width,
                        5.5,
                        z,
                        0.0,
                        1.0,
                    ],
                    dtype="f4",
                )
                buffer = self.ctx.buffer(vertices.tobytes())
                vao = self.ctx.vertex_array(
                    program,
                    [(buffer, "3f 2f", "aPosition", "aUv")],
                )
                try:
                    texture.use(0)
                    self._uniform_matrix(
                        program,
                        "uViewProjection",
                        self._vp,
                    )
                    self._set_uniform(program, "uTexture0", 0)
                    self._set_uniform(
                        program,
                        "uColorNear",
                        (1.0, 0.86, 0.2, alpha),
                    )
                    self._set_uniform(
                        program,
                        "uColorFar",
                        (1.0, 0.86, 0.2, alpha),
                    )
                    self.ctx.enable(self._mgl.BLEND)
                    self.ctx.blend_func = self._mgl.SRC_ALPHA, self._mgl.ONE
                    self.ctx.enable(self._mgl.DEPTH_TEST)
                    self.fbo.depth_mask = False
                    vao.render(self._mgl.TRIANGLES, vertices=6)
                finally:
                    vao.release()
                    buffer.release()
        finally:
            self._device_state.invalidate()

    def _compose_judgment_overlay(self, frame: np.ndarray) -> np.ndarray:
        """合成自动判定文字、火花与冲击环。

        effect graph 尚未接入时，这一层仍完全由绝对判定事件决定，保证 seek 与
        后续线程池分段可复现。
        """
        from PIL import Image, ImageDraw, ImageFont, ImageFilter

        recent = [
            item
            for item in self._judgments
            if item.phase == 0 and -8.0 <= self._frame_ms - item.time_ms <= 520.0
        ]
        if not recent:
            return frame
        image = Image.fromarray(frame, "RGB").convert("RGBA")
        glow = Image.new("RGBA", image.size)
        draw = ImageDraw.Draw(glow)
        font_path = self._effect_font_path
        title_font = (
            ImageFont.truetype(str(font_path), max(20, round(self.height * 0.04)))
            if font_path is not None and font_path.exists()
            else ImageFont.load_default()
        )
        small_font = (
            ImageFont.truetype(str(font_path), max(12, round(self.height * 0.021)))
            if font_path is not None and font_path.exists()
            else ImageFont.load_default()
        )
        view = self._vp.reshape(4, 4)
        for item in recent[-6:]:
            note = self.score.notes[item.note_index]
            point = view @ np.array(
                [lane_position(note.lane, note.width), 0.0, -65.0, 1.0],
                dtype="f4",
            )
            center_x = float((point[0] / point[3] + 1.0) * 0.5 * self.width)
            base_y = float((1.0 - point[1] / point[3]) * 0.5 * self.height)
            age = self._frame_ms - item.time_ms
            fade = max(0.0, 1.0 - age / 520.0)
            alpha = round(230 * fade)
            gold = (255, 214, 36, alpha)
            outline = (94, 47, 0, alpha)
            rng = random.Random(item.note_index * 1009 + item.step)
            # 参考页的自动判定是持续约半秒的发光粒子云，而非单圈闪光。
            halo_margin = round(self.height * 0.04)
            halo_width = round(self.height * 0.12)
            halo_height = round(self.height * 0.055)
            halo = Image.new(
                "RGBA", (halo_width + halo_margin * 2, halo_height + halo_margin * 2)
            )
            halo_draw = ImageDraw.Draw(halo)
            halo_draw.ellipse(
                (
                    halo_margin,
                    halo_margin,
                    halo_margin + halo_width,
                    halo_margin + halo_height,
                ),
                fill=(255, 205, 36, round(90 * fade)),
            )
            halo = halo.filter(ImageFilter.GaussianBlur(self.height * 0.008))
            glow.alpha_composite(
                halo,
                (
                    round(center_x - halo_width / 2 - halo_margin),
                    round(base_y - halo_height / 2 - halo_margin),
                ),
            )
            for particle in range(30):
                spread = (rng.random() - 0.5) * self.width * 0.16
                rise = self.height * (0.02 + rng.random() * 0.14) * (0.25 + age / 520)
                px = center_x + spread
                py = base_y - rise
                size = 1 + rng.random() * 2.4
                draw.ellipse(
                    (px - size, py - size, px + size, py + size),
                    fill=(255, rng.randint(210, 245), 32, round(alpha * 0.85)),
                )
            for ray in range(10):
                angle = math.tau * ray / 10 + rng.random() * 0.28
                inner = 18 + rng.random() * 16
                outer = 52 + rng.random() * 120
                draw.line(
                    (
                        center_x + math.cos(angle) * inner,
                        base_y + math.sin(angle) * inner * 0.45,
                        center_x + math.cos(angle) * outer,
                        base_y + math.sin(angle) * outer * 0.45,
                    ),
                    fill=gold,
                    width=2,
                )
            for radius in (24, 38, 56):
                draw.arc(
                    (
                        center_x - radius,
                        base_y - radius * 0.34,
                        center_x + radius,
                        base_y + radius * 0.34,
                    ),
                    start=0,
                    end=360,
                    fill=gold,
                    width=2,
                )
            text_y = base_y - self.height * 0.24 - age / 520.0 * self.height * 0.05
            if item.component is not LxchuJudgeComponent.NOTE:
                draw.text(
                    (center_x, text_y - 46),
                    "AIR",
                    font=small_font,
                    anchor="mm",
                    fill=gold,
                    stroke_width=2,
                    stroke_fill=outline,
                )
            draw.text(
                (center_x, text_y),
                "JUSTICE!",
                font=title_font,
                anchor="mm",
                fill=gold,
                stroke_width=2,
                stroke_fill=outline,
            )
            draw.text(
                (center_x, text_y + 30),
                "CRITICAL",
                font=small_font,
                anchor="mm",
                fill=gold,
                stroke_width=1,
                stroke_fill=outline,
            )
        glow = glow.filter(ImageFilter.GaussianBlur(self.height * 0.004))
        image.alpha_composite(glow)
        return np.asarray(image.convert("RGB"))

    def _clear_frame(self) -> None:
        """按上游 FrameHost.clearFrame 恢复写掩码并清空一帧目标。"""
        self.fbo.use()
        self.ctx.viewport = (0, 0, self.width, self.height)
        # effect material 会关闭 depthWrite。上游 FrameHost.clearFrame 在每帧
        # 清屏前重新打开各写掩码；漏掉这一步会让后续帧不能再清 depth，残留
        # 深度从某一帧起持续遮挡 Notes/Effects。
        self.ctx.enable(self._mgl.BLEND | self._mgl.DEPTH_TEST)
        self.ctx.depth_func = "<="
        self.fbo.depth_mask = True
        gpu = getattr(self, "_gpu_gl", None)
        if gpu is not None:
            gpu.device.color_mask(True, True, True, True)
        else:
            # 轻量合同测试只提供 Framebuffer 属性；真实 GL 路径走上方的原生调用。
            self.fbo.color_mask = (True, True, True, True)
        self.ctx.scissor = None
        device_state = getattr(self, "_device_state", None)
        if device_state is not None:
            device_state.invalidate()
        # 关闭背景并隐藏 Stage 后，画布基准仍是纯黑；轨道/墙体自己提供所有层次。
        self.ctx.clear(0.0, 0.0, 0.0, 1.0, depth=1.0)

    def render(self, seconds: float) -> bytes:
        """渲染一个 RGB24 帧。"""
        self._frame_ms = seconds * 1000.0
        snapshot = self._lifecycle.snapshot(_step_for_seconds(seconds))
        self._hud_score = snapshot.hud.score
        self._hud_combo = snapshot.hud.combo
        self._frame_depth_binding = None
        self._frame_color_binding = None
        self._clear_frame()
        entries = [
            *self._field_draws(),
            *self._stage_draws(),
            *self._note_draws(),
            *self._effect_draws(),
        ]
        ordered = order_draws(entries)
        depth_needed = any(
            getattr(draw, "requires_depth_snapshot", False) for draw in ordered
        )
        depth_snapshot_ready = False
        color_snapshot_ready = False
        for draw in ordered:
            needs_depth = bool(getattr(draw, "requires_depth_snapshot", False))
            needs_color = bool(getattr(draw, "requires_color_snapshot", False))
            if needs_depth and draw.pass_index < 16:
                raise RuntimeError("深度快照只服务 pass 16 及之后")
            if depth_needed and not depth_snapshot_ready and draw.pass_index >= 16:
                self._capture_effect_depth_snapshot()
                depth_snapshot_ready = True
            if needs_color and not color_snapshot_ready:
                self._capture_effect_color_snapshot()
                color_snapshot_ready = True
            draw.draw()
        if self._approximate_effects:
            self._render_effects()
        # 近似效果是 Python 后处理，必须位于 HUD 下方；该诊断路径继续走 CPU
        # HUD 合成以保持既有图层顺序。一比一主路径直接在 GL 内叠 HUD。
        gpu_hud = self._draw_gpu_hud(snapshot, seconds)
        self.ctx.finish()
        data = self.fbo.read(components=3)
        # GL 原点在左下，视频帧原点在左上。
        frame = np.frombuffer(data, dtype="u1").reshape(self.height, self.width, 3)
        frame = np.ascontiguousarray(frame[::-1])
        if self._approximate_effects:
            frame = self._compose_crush_marker(frame)
            frame = self._compose_judgment_overlay(frame)
            frame = self._compose_hud(frame, snapshot, seconds)
        elif gpu_hud and self._hud is not None:
            # 玩家名/头像覆盖框在当前 HUD pack 中是固定不透明面板，GPU 合成后
            # 在最终帧上擦写与把覆盖层放进 HUD 目标再合成具有相同结果。
            covered = self._hud.apply_identity(Image.fromarray(frame, "RGB"))
            frame = np.asarray(covered, dtype="u1")
        elif self._hud is not None:
            frame = self._compose_hud(frame, snapshot, seconds)
        return np.ascontiguousarray(frame).tobytes()

    def _draw_gpu_hud(self, snapshot: Any, seconds: float) -> bool:
        """通过落雪 HudRenderer 绘制并合成 HUD；诊断近似模式返回 False。"""
        hud_overlay = getattr(self, "_hud", None)
        hud_renderer = getattr(self, "_hud_renderer", None)
        if (
            hud_overlay is None
            or hud_renderer is None
            or getattr(self, "_approximate_effects", False)
        ):
            return False
        geometry = hud_overlay.assemble_geometry(
            score=max(0, self._hud_score),
            combo=max(0, self._hud_combo),
            counts=snapshot.hud.counts,
            gauge=snapshot.hud.gauge,
            text_seconds=max(0.0, seconds),
        )
        self._hud_revision = getattr(self, "_hud_revision", 0) + 1
        hud_renderer.draw(geometry, self._hud_revision)
        self.fbo.use()
        self.ctx.viewport = (0, 0, self.width, self.height)
        hud_renderer.composite()
        self._device_state.invalidate()
        return True

    def _compose_hud(
        self,
        frame: np.ndarray,
        snapshot: Any,
        seconds: float,
    ) -> np.ndarray:
        """CPU HUD 兼容/近似效果路径。"""
        hud_overlay = getattr(self, "_hud", None)
        if hud_overlay is None:
            return frame
        hud = hud_overlay.render(
            score=max(0, self._hud_score),
            combo=max(0, self._hud_combo),
            counts=snapshot.hud.counts,
            gauge=snapshot.hud.gauge,
            text_seconds=max(0.0, seconds),
        )
        return composite_hud_over(frame, hud)

    def _capture_effect_depth_snapshot(self) -> None:
        """在首个 pass 16 绘制前按需冻结场景深度。"""
        if self._effect_depth_snapshot is None:
            self._effect_depth_snapshot = create_depth_snapshot(self.ctx)
        self._effect_depth_snapshot.capture(
            self.fbo,
            self.width,
            self.height,
        )
        self.fbo.use()
        self._device_state.invalidate()
        self._frame_depth_binding = self._effect_depth_snapshot.binding
        if self._effect_gl is not None:
            self._effect_gl.set_scene_depth(self._effect_depth_snapshot.binding)

    def _capture_effect_color_snapshot(self) -> None:
        """在首个 refraction effect 前按需冻结场景颜色。"""
        if self._effect_color_snapshot is None:
            self._effect_color_snapshot = create_color_snapshot(self.ctx)
        self._effect_color_snapshot.capture()
        self.fbo.use()
        self._device_state.invalidate()
        self._frame_color_binding = self._effect_color_snapshot.binding
        if self._effect_gl is not None:
            self._effect_gl.set_scene_color(self._effect_color_snapshot.binding)

    def set_hud(self, *, score: int, combo: int) -> None:
        """设置下一帧 HUD 的分数与连击。"""
        self._hud_score = score
        self._hud_combo = combo


def _attribute_location(program: Any, name: str) -> int:
    try:
        return int(program[name].location)
    except (KeyError, AttributeError):
        return -1


def _scene_note_pass(raw_pass: int, key: int) -> int:
    """把 Note pack 的 model pass 映射到 scene pass。

    对应落雪 ``Chart/chunithm/rendering/notes.ts`` 对 note frame entries 的映射：
    0→8、1→12、2→16、3 按 key bit15 分到 4 或 24。
    """
    if raw_pass == 0:
        return 8
    if raw_pass == 1:
        return 12
    if raw_pass == 2:
        return 16
    if raw_pass == 3:
        return 4 if key < 0x8000 else 24
    raise RuntimeError(f"不支持的 note pass {raw_pass}")


def _step_for_seconds(seconds: float) -> int:
    """对应落雪 ``audioClock.ts::stepForSeconds``。"""
    if not math.isfinite(seconds) or seconds <= 0:
        return 0
    step = math.floor(seconds * 120)
    if seconds < step / 120.0:
        step -= 1
    if seconds >= (step + 1) / 120.0:
        step += 1
    return max(0, step)


def _meta(pack: Pack, name: str) -> Mapping[str, Any]:
    entry = pack.entries.get(name)
    if entry is None or not isinstance(entry.meta, Mapping):
        raise RuntimeError(f"缺少资源表 {name}")
    return entry.meta


def _field_finite_numbers(value: object, length: int, owner: str) -> tuple[float, ...]:
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise RuntimeError(f"{owner} 必须是 {length} 个有限数")
    result: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise RuntimeError(f"{owner} 必须是 {length} 个有限数")
        number = float(item)
        if not math.isfinite(number):
            raise RuntimeError(f"{owner} 必须是 {length} 个有限数")
        result.append(number)
    return tuple(result)


def _field_sort_numbers(value: object, length: int, owner: str) -> tuple[float, ...]:
    values = _field_finite_numbers(value, length, owner)
    for number in values:
        if float(np.float32(number)) != number:
            raise RuntimeError(f"{owner} 必须由 binary32 值组成")
    return values


def _field_render_numbers(value: object, length: int, owner: str) -> tuple[float, ...]:
    result: list[float] = []
    for number in _field_finite_numbers(value, length, owner):
        rounded = float(np.float32(number))
        if not math.isfinite(rounded):
            raise RuntimeError(f"{owner} 转成 binary32 后必须有限")
        result.append(rounded)
    return tuple(result)


def _field_head(
    meta: Mapping[str, Any],
    owner: str,
    *,
    key_override: int | None = None,
) -> tuple[int, int, float]:
    pass_index = meta.get("passIndex")
    key = meta.get("key") if key_override is None else key_override
    offset = meta.get("sortDistanceOffset")
    if type(pass_index) is not int:
        raise RuntimeError(f"{owner} passIndex 不合法")
    if type(key) is not int or not 0 <= key <= 0xFFFF:
        raise RuntimeError(f"{owner} key 不合法")
    if isinstance(offset, bool) or not isinstance(offset, (int, float)):
        raise RuntimeError(f"{owner} sortDistanceOffset 不合法")
    return pass_index, key, float(offset)


def _field_order(meta: Mapping[str, Any], owner: str) -> _FieldOrder:
    pass_index, key, offset = _field_head(meta, owner)
    return _FieldOrder(
        pass_index=pass_index,
        key=key,
        sort_distance_offset=offset,
        sort_world3x4=_field_sort_numbers(
            meta.get("world3x4"),
            12,
            f"{owner} world3x4",
        ),
    )


def _field_affine(
    meta: Mapping[str, Any],
    key: str,
    owner: str,
) -> np.ndarray:
    return _affine_matrix(_field_render_numbers(meta.get(key), 12, f"{owner} {key}"))


def _field_matrix4(
    meta: Mapping[str, Any],
    key: str,
    owner: str,
) -> np.ndarray:
    return np.asarray(
        _field_render_numbers(meta.get(key), 16, f"{owner} {key}"),
        dtype="f4",
    ).reshape(4, 4)


def _commands(source: Mapping[str, Any]) -> dict[int, int]:
    """把 pack `renderState.commands` 的重复状态压成“最后写入生效”的映射。"""
    raw = source.get("commands")
    if not isinstance(raw, list):
        render_state = source.get("renderState")
        raw = (
            render_state.get("commands") if isinstance(render_state, Mapping) else None
        )
    if not isinstance(raw, list):
        return {}
    result: dict[int, int] = {}
    for row in raw:
        if (
            not isinstance(row, (list, tuple))
            or len(row) != 2
            or type(row[0]) is not int
            or type(row[1]) is not int
        ):
            raise RuntimeError("renderState.commands 包含非法二元组")
        result[row[0]] = row[1]
    return result


def _field_static_drawables(
    renderer: ChunithmGlRenderer, pack: Pack
) -> list[_FieldStaticDraw]:
    result: list[_FieldStaticDraw] = []
    for entry in pack.entries.values():
        if not entry.name.startswith("field/static/"):
            continue
        model_key = entry.meta.get("key")
        if type(model_key) is not int or not 0 <= model_key <= 0xFFFF:
            raise RuntimeError(f"{entry.name} key 不合法")
        meshes = entry.meta.get("meshes")
        if not isinstance(meshes, list):
            raise RuntimeError(f"{entry.name} 缺少 meshes")
        for raw in meshes:
            if not isinstance(raw, Mapping):
                raise RuntimeError(f"{entry.name} mesh 元数据不合法")
            textures = raw.get("textures")
            texture_name: str | None = None
            sampler: Mapping[str, Any] | None = None
            if isinstance(textures, list) and textures:
                first = textures[0]
                if isinstance(first, Mapping) and isinstance(first.get("id"), str):
                    texture_name = str(first["id"])
                    raw_sampler = first.get("sampler")
                    if isinstance(raw_sampler, Mapping):
                        sampler = raw_sampler
            if texture_name is not None and sampler is None:
                raise RuntimeError(f"{entry.name} 纹理缺少 sampler")
            drawable = renderer._field_drawable(
                mesh_name=str(raw["mesh"]),
                program_name=str(raw["program"]),
                texture_name=texture_name,
                uniforms=raw.get("uniforms", {}),
                world=_field_affine(raw, "world3x4", entry.name),
                commands=_commands(raw),
                sampler=sampler,
            )
            pass_index, _, offset = _field_head(
                raw,
                entry.name,
                key_override=model_key,
            )
            result.append(
                _FieldStaticDraw(
                    drawable=drawable,
                    pass_index=pass_index,
                    key=model_key,
                    sort_world3x4=_field_sort_numbers(
                        raw.get("world3x4"),
                        12,
                        f"{entry.name} world3x4",
                    ),
                    sort_distance_offset=offset,
                )
            )
    return result


def _mesh_matrix(pack: Pack, mesh_name: str) -> np.ndarray:
    entry = pack.entries.get(mesh_name)
    if entry is None:
        return np.eye(4, dtype="f4")
    values = entry.meta.get("worldMatrix3x4")
    return _affine_matrix(values if isinstance(values, list) else ())


def _model_units(pack: Pack, model_id: int) -> float:
    entry = pack.entries.get(f"note/model/{model_id}")
    if entry is None:
        return 1.0
    units = entry.meta.get("units")
    if isinstance(units, (int, float)) and units > 0:
        return float(units)
    return 1.0


def _barline_scale(view_projection: np.ndarray, z: float) -> float:
    return barline_scale(view_projection, z)


def probe_gl(backend: str = "egl") -> dict[str, str]:
    """初始化和释放一个最小上下文，供启动诊断使用。"""
    try:
        import moderngl
    except ImportError as exc:
        raise RuntimeError("未安装 moderngl") from exc
    context = moderngl.create_context(
        standalone=True,
        backend=backend,  # type: ignore[arg-type]
    )
    try:
        return {
            key: str(context.info.get(key))
            for key in ("GL_VENDOR", "GL_RENDERER", "GL_VERSION")
        }
    finally:
        context.release()


__all__ = [
    "NOTE_CAMERA_SQUARE",
    "ChunithmGlRenderer",
    "camera_view_projection",
    "depth_at",
    "lane_position",
    "probe_gl",
]
