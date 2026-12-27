"""Stage 帧编译器的纯数据规划层。

本模块把 :class:`StageFrameRequest` 展开为可直接交给后端 executor 的类型化
draw、预 pass、target 与 post 计划，不创建 shader、VAO、纹理或 framebuffer。
真正实现 WebGL/ModernGL 资源的 ``StageResourceUploader`` 只需在
``StageFrameExecutor.execute`` 中消费这些结构，并按 ``binding_key`` 缓存 shader
变体与顶点设备。

生产契约分为两层：

* ``compile_stage_frame`` / :meth:`StageFrameCompiler.plan_frame` 是纯数据层；
* :class:`StageFrameExecutor` 是 GL 层边界，负责把计划物化为
  ``StageFrameResult`` 或 ``StageGpuFrame``。

``StageFrameCompiler`` 自身仅保存上游要求跨帧保留的纯相机状态（shadow cascade
pose），因此 executor 可以保持无状态；它不保存任何 GL 对象。
"""

from __future__ import annotations

import math
from typing import Any, Protocol, cast
from dataclasses import replace, dataclass
from collections.abc import Mapping, Sequence

import numpy as np

from .stage_gpu import StageGpuFrame
from .stage_blend import StageBlend, stage_blend_sort_flags
from .stage_model import StageModelError, stage_animation
from .stage_order import (
    STAGE_PASSES,
    stage_draw_key,
    sort_stage_pass,
    stage_mesh_pass,
    stage_model_depth,
)
from .stage_runtime import StageRuntimeRangeError
from .stage_elements import TextureElement, nth_element
from .stage_material import (
    StageMaterial,
    StageUvTransforms,
    StageMaterialError,
    stage_material,
    stage_uv_transforms,
)
from .effects_program import (
    SimpleMaterial,
    particle_pass,
    primitive_pass,
)
from .stage_post_plan import (
    DOF_STEPS,
    MlaaArea,
    BloomDraw,
    Bloom2Plan,
    BloomClear,
    dof_uniforms,
    build_mlaa_area,
    dof_target_size,
    build_bloom_plan,
    build_bloom2_plan,
    dof_depth_coefficients,
)
from .gpu_device_state import (
    BLEND,
    BLEND_OP,
    DST_BLEND,
    SRC_BLEND,
    ALPHA_TEST,
    DEPTH_TEST,
    DEPTH_WRITE,
    BLEND_OP_ALPHA,
    SEPARATE_ALPHA,
    DST_BLEND_ALPHA,
    SRC_BLEND_ALPHA,
    DeviceStateSet,
    mirror_device_state,
    compile_device_state,
)
from .stage_model_skin import (
    StageShapeSkin,
    rest_pose,
    skin_bounds,
    skin_palette,
    skin_mesh_world,
    stage_shape_skin,
    stage_provider_nodes,
)
from .stage_nodes_mesh import (
    SOLID_TYPE,
    BLANK_TEXTURE,
    PRIMITIVE_3D_TYPE,
    MULTI_PRIMITIVE_TYPE,
    StageSimpleDraw,
    stage_solid_live,
    stage_mesh_packet,
    stage_simple_draw,
    stage_simple_material,
    stage_texture_binding,
)
from .stage_nodes_star import (
    STAR_PARTICLE_TYPE,
    SCREEN_PARTICLE_TYPE,
    StarParticleState,
    star_particle_state,
    star_particle_drawable,
    star_particle_draw_data,
    screen_particle_instances,
)
from .effects_animation import particle_draw_range
from .stage_camera_math import sin_cos_code
from .stage_motion_math import f32, inverse_affine, multiply_affine
from .stage_nodes_basic import (
    FILL_TYPE,
    PRIMITIVE_TYPE,
    fill_positions,
    stage_primitive,
    stage_primitive_live,
)
from .stage_nodes_light import stage_light_scope, light_reaches_group
from .stage_nodes_model import (
    MODEL_TYPE,
    INSTANCED_TYPE,
    StageModelState,
    stage_model_live,
    stage_model_pose,
    stage_model_state,
    stage_instance_scenes,
)
from .stage_render_pure import (
    RIM_DEPTH_EDGE_SHADER,
    RIM_MASK_GAUSS_SHADER,
    rim_mask_weights,
    particle_camera_error,
    stage_viewport_region,
)
from .stage_gpu_provider import (
    StageRimRequest,
    StageFrameResult,
    StageFrameRequest,
    StageShadowRequest,
    StageEvaluatedScene,
    StageReflectionRequest,
)
from .stage_model_shader import BLEND_TEXTURE_UNITS
from .stage_nodes_ribbon import (
    RIBBON_TYPE,
    RIBBON_102_TYPE,
    stage_ribbon,
    stage_ribbon102,
    stage_ribbon_live,
    stage_ribbon102_live,
)
from .stage_nodes_shadow import (
    StageShadowCameras,
    StageShadowSettings,
    shadow_cull_box,
    shadow_box_visible,
    shadow_cascade_count,
    shadow_frustum_planes,
    create_stage_shadow_cameras,
)
from .effects_render_state import (
    depth_particle_effect_state,
    depth_primitive_effect_state,
)
from .stage_nodes_particle import (
    PARTICLE_TYPE,
    StageParticle,
    stage_particle,
    stage_particle_color,
    stage_particle_drawable,
    stage_particle_frame_parameters,
)
from .stage_instance_motion import (
    instance_bone_layout,
    instance_cull_sphere,
    pack_instance_motion,
    instance_group_sphere,
    instance_sphere_visible,
    build_instance_motion_samples,
)

_IDENTITY = np.eye(4, dtype=np.float32).reshape(-1)
_PROVIDER_VIEW = "run-stage"
_GLOW_HEIGHT = 1080
_MODEL_TYPES = frozenset((MODEL_TYPE, INSTANCED_TYPE))
_PRIMITIVE_TYPES = frozenset((PRIMITIVE_TYPE, FILL_TYPE))
_SOLID_TYPES = frozenset((PRIMITIVE_3D_TYPE, SOLID_TYPE, MULTI_PRIMITIVE_TYPE))
_RIBBON_TYPES = frozenset((RIBBON_TYPE, RIBBON_102_TYPE))
_PARTICLE_TYPES = frozenset((PARTICLE_TYPE,))
_STAR_TYPES = frozenset((STAR_PARTICLE_TYPE, SCREEN_PARTICLE_TYPE))
_COLOR_SCALE = f32(1.0 / 255.0)
_COLOR_BYTE = tuple(f32(byte * _COLOR_SCALE) for byte in range(256))
_BLEND_ROWS = (
    (0, 4, 5, 0, 0),
    (0, 4, 5, 0, 1),
    (1, 4, 5, 0, 1),
    (1, 4, 5, 0, 0),
    (1, 4, 1, 0, 0),
    (1, 4, 1, 2, 0),
    (1, 0, 2, 0, 0),
    (1, 7, 0, 0, 0),
)


def _field(value: object, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _scene_nodes(scene: Any) -> tuple[Any, ...]:
    nodes = getattr(scene, "nodes", None)
    if nodes is not None:
        return tuple(nodes)
    root = getattr(scene, "root", None)
    if root is None:
        return ()
    result: list[Any] = []
    stack = [root]
    while stack:
        node = stack.pop()
        result.append(node)
        stack.extend(reversed(getattr(node, "children", ())))
    return tuple(result)


def _scene_role(scene: Any) -> str:
    target = getattr(getattr(scene, "options", None), "target_scene", "")
    if target == "MainScene":
        return "field"
    if target == "BgScene":
        return "base"
    if target in {"field", "base"}:
        return str(target)
    return "base"


def _node_type(node: Any) -> int:
    record = getattr(node, "record", None)
    return -1 if record is None else int(getattr(record, "type", -1))


def _node_label(node: Any) -> str:
    record = getattr(node, "record", None)
    offset = getattr(record, "offset", 0) if record is not None else 0
    return f"{_node_type(node)}@{offset}"


def _matrix16(value: Any) -> np.ndarray:
    array = np.asarray(value, dtype=np.float32)
    if array.size != 16:
        raise ValueError("Stage matrix must contain 16 values")
    return array.reshape(16).copy()


def _rows_to_columns(rows: Any) -> np.ndarray:
    value = np.asarray(rows, dtype=np.float32)
    if value.size < 12:
        raise ValueError("Stage affine matrix must contain 12 values")
    return np.asarray(
        (
            value[0],
            value[4],
            value[8],
            0.0,
            value[1],
            value[5],
            value[9],
            0.0,
            value[2],
            value[6],
            value[10],
            0.0,
            value[3],
            value[7],
            value[11],
            1.0,
        ),
        dtype=np.float32,
    )


def _affine_rows(matrix: Any) -> np.ndarray:
    value = _matrix16(matrix)
    output = np.empty(12, dtype=np.float32)
    for row in range(3):
        for column in range(4):
            output[row * 4 + column] = value[column * 4 + row]
    return output


def _multiply_affine16(first: Any, second: Any) -> np.ndarray:
    output = np.empty(16, dtype=np.float32)
    multiply_affine(
        _matrix16(first),
        _matrix16(second),
        output,
    )
    return output


def _transpose16(value: Any) -> np.ndarray:
    source = _matrix16(value)
    return np.asarray(
        [source[(index % 4) * 4 + index // 4] for index in range(16)],
        dtype=np.float32,
    )


def _normalize3(value: np.ndarray) -> None:
    square = f32(
        f32(f32(value[0] * value[0]) + f32(value[1] * value[1]))
        + f32(value[2] * value[2])
    )
    if abs(square) < f32(1e-7) or abs(f32(square - 1.0)) < f32(1e-7):
        return
    inverse = f32(1.0 / f32(math.sqrt(square)))
    for index in range(3):
        value[index] = f32(value[index] * inverse)


def _word_float(fields: Mapping[str, Any], name: str, length: int) -> np.ndarray:
    raw = fields.get(name)
    words = raw.get("words") if isinstance(raw, Mapping) else None
    if not isinstance(words, Sequence) or isinstance(words, (str, bytes)):
        raise ValueError(f"Stage model shape: missing {name}")
    if len(words) != length:
        raise ValueError(f"Stage model shape: {name} has an invalid length")
    return np.asarray(
        [
            float(
                np.frombuffer(
                    int(int(word) & 0xFFFFFFFF).to_bytes(4, "little"),
                    dtype="<f4",
                )[0]
            )
            for word in words
        ],
        dtype=np.float32,
    )


def _pack_float(value: int) -> float:
    return float(
        np.frombuffer(
            int(int(value) & 0xFFFFFFFF).to_bytes(4, "little"),
            dtype="<f4",
        )[0]
    )


def _star_color_channels(
    packed: int,
) -> tuple[
    float,
    float,
    float,
    float,
]:
    """落雪逐项 ``f32(byte * f32(1 / 255))`` 的精确颜色表。"""

    return (
        _COLOR_BYTE[packed & 255],
        _COLOR_BYTE[(packed >> 8) & 255],
        _COLOR_BYTE[(packed >> 16) & 255],
        _COLOR_BYTE[(packed >> 24) & 255],
    )


@dataclass(frozen=True, slots=True)
class StageTextureRequirement:
    """一条 draw 所需的纹理与 sampler 绑定。

    ``texture`` 是上传结果中的实际对象（测试中可为任意 sentinel）；纯规划层
    只做存在性和 surface 类型校验，不访问 GL API。
    """

    unit: int
    slot: int = 0
    name: str | None = None
    texture_key: str | None = None
    texture: Any | None = None
    sampler: Any | None = None
    sampler_kind: str = ""
    blank: bool = False
    swapped: bool = False
    cube: bool = False
    offset: tuple[float, float] = (0.0, 0.0)


@dataclass(frozen=True, slots=True)
class StagePrimitive2DState:
    """落雪 2D primitive/fill 的固定功能状态。"""

    blend: bool
    source: int
    destination: int
    operation: int
    depth_test: bool
    depth_write: bool
    color_mask: int


@dataclass(frozen=True, slots=True)
class StageUvTransformPacket:
    layers: tuple[tuple[float, float, float, float], ...]
    specular: tuple[float, float, float, float]
    normal: tuple[float, float, float, float]
    incandescence: tuple[float, float, float, float]
    blend: tuple[tuple[float, float, float, float], ...] | None


@dataclass(frozen=True, slots=True)
class StagePrimitive2DPayload:
    kind: str
    positions: np.ndarray
    uvs: np.ndarray
    colour: int
    depth: float
    screen_instances: np.ndarray | None = None


@dataclass(frozen=True, slots=True)
class StageMeshPayload:
    kind: int
    vertices: np.ndarray
    words: np.ndarray
    normal_vertices: np.ndarray | None
    normal_words: np.ndarray | None
    world: np.ndarray
    draw: StageSimpleDraw
    sort_position: np.ndarray


@dataclass(frozen=True, slots=True)
class StageInstanceMotionClip:
    source: bytes
    offset: int
    frames: int


@dataclass(frozen=True, slots=True)
class StageInstanceMotionPacket:
    width: int
    height: int
    bones: int
    pixels: np.ndarray
    clips: tuple[StageInstanceMotionClip, ...]
    selected_source: bytes | None
    selected_frame: float
    previous_source: bytes | None
    previous_frame: float
    weight: float


@dataclass(frozen=True, slots=True)
class StageModelPayload:
    model: Any
    shape: Any
    shape_index: int
    world: np.ndarray
    sort_world: np.ndarray
    palette: np.ndarray | None
    sphere: np.ndarray | None
    box_center: np.ndarray
    box_size: np.ndarray
    material: StageMaterial
    static_uv: StageUvTransformPacket
    uv_transforms: StageUvTransformPacket
    uv_offsets: tuple[float, ...] | None
    uv_mask: int
    instance_uv: tuple[float, float, float, float] | None
    instance_uv_feature: bool | None
    instance: bool
    instance_group_key: str | None
    instance_group_flags: int
    instance_group_order: int
    instance_group_model: Any | None
    instance_animation: StageInstanceMotionPacket | None
    skin: StageShapeSkin | None
    influences: int
    diffuse: int | None
    specular: int | None
    vertices: bytes
    indices: np.ndarray
    stride: int
    layout: tuple[Any, ...]
    primitive_type: int
    polygon_number: int


@dataclass(frozen=True, slots=True)
class StageInstanceMember:
    node: Any
    world: np.ndarray
    sort_world: np.ndarray
    diffuse: int | None
    instance_uv: tuple[float, float, float, float] | None
    instance_animation: StageInstanceMotionPacket | None
    sphere: np.ndarray | None


@dataclass(frozen=True, slots=True)
class StageInstanceBatchPayload:
    members: tuple[StageInstanceMember, ...]


@dataclass(frozen=True, slots=True)
class StageParticlePayload:
    program: Any
    draw: Any
    parameters: tuple[float, ...]
    world_matrix: tuple[float, ...]
    state_matrix: tuple[float, ...]
    births: tuple[float, ...] | None
    start: int
    count: int
    ring: int
    shader_time: float


@dataclass(frozen=True, slots=True)
class StageStarParticlePayload:
    mode: str
    draw_data: np.ndarray | None
    instances: np.ndarray | None
    positions: np.ndarray | None
    colors: np.ndarray | None
    world_matrix: tuple[float, ...]
    point_size: float
    normal: tuple[float, float, float] | None


@dataclass(frozen=True, slots=True)
class StageDrawPacket:
    """一条已求值、可按 pass/key/depth 排序的 draw 请求。"""

    label: str
    category: str
    binding_key: str
    node: Any
    scene: Any
    role: str
    pass_index: int
    key: int
    depth: float
    state: DeviceStateSet | StagePrimitive2DState
    mirror_state: DeviceStateSet | None
    camera: Mapping[str, Any]
    viewport: tuple[int, int, int, int]
    textures: tuple[StageTextureRequirement, ...]
    material: StageMaterial | SimpleMaterial | Any | None
    uv_transforms: StageUvTransformPacket | None
    payload: (
        StagePrimitive2DPayload
        | StageMeshPayload
        | StageModelPayload
        | StageInstanceBatchPayload
        | StageParticlePayload
        | StageStarParticlePayload
    )
    requires_depth_snapshot: bool = False
    requires_color_snapshot: bool = False
    capture_alpha: bool = False
    mirror: bool = False
    light_group: int = 0
    shadow_receiver: bool = False
    shadow_key: str | None = None
    reflection_key: str | None = None
    rim_mask_key: str | None = None
    instance_batch_first: bool = False


@dataclass(frozen=True, slots=True)
class StageColor2PostPlan:
    pass_index: int
    color_saturation: tuple[float, float, float, float]
    brightness_contrast_gamma_power: tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class StageBloomPostPlan:
    pass_index: int
    glow_width: int
    glow_height: int
    glow: bool
    stars: tuple[Any, ...]
    range_value: float
    intensity: float
    attenuation: float
    star_rotation: float
    star_range: float
    star_intensity: float
    star_length: float
    star_attenuation: float
    shift: tuple[float, float, float]
    star_shift: tuple[float, float, float]
    draws: tuple[BloomDraw | BloomClear, ...]

    def runtime_config(self) -> dict[str, Any]:
        return {
            "glow": self.glow,
            "stars": self.stars,
            "range": self.range_value,
            "intensity": self.intensity,
            "attenuation": self.attenuation,
            "star_rotation": self.star_rotation,
            "star_range": self.star_range,
            "star_intensity": self.star_intensity,
            "star_length": self.star_length,
            "star_attenuation": self.star_attenuation,
            "shift": np.asarray(self.shift, dtype=np.float32),
            "star_shift": np.asarray(self.star_shift, dtype=np.float32),
        }


@dataclass(frozen=True, slots=True)
class StageBloom2PostPlan:
    pass_index: int
    tone_mode: int
    blue_shift: bool
    star_count: int
    stars: tuple[Any, ...]
    star_rotation: float
    star_length: float
    star_retina_ratio: float
    star_range: float
    star_intensity: float
    star_offset: float
    star_shift: tuple[float, float, float]
    bloom_retina_ratio: float
    bloom_range: float
    bloom_level_range: float
    bloom_intensity: float
    bloom_offset: float
    bloom_shift: tuple[float, float, float]
    tone_retina_ratio: float
    tone_retina_speed: float
    tone_middle_gray: float
    shoulder_strength: float
    linear_strength: float
    linear_angle: float
    toe_strength: float
    toe_numerator: float
    toe_denominator: float
    white_point: float
    plan: Bloom2Plan

    def runtime_config(self) -> dict[str, Any]:
        return {
            "pass": self.pass_index,
            "tone_mode": self.tone_mode,
            "blue_shift": self.blue_shift,
            "star_count": self.star_count,
            "stars": self.stars,
            "star_rotation": self.star_rotation,
            "star_length": self.star_length,
            "star_retina_ratio": self.star_retina_ratio,
            "star_range": self.star_range,
            "star_intensity": self.star_intensity,
            "star_offset": self.star_offset,
            "star_shift": np.asarray(self.star_shift, dtype=np.float32),
            "bloom_retina_ratio": self.bloom_retina_ratio,
            "bloom_range": self.bloom_range,
            "bloom_level_range": self.bloom_level_range,
            "bloom_intensity": self.bloom_intensity,
            "bloom_offset": self.bloom_offset,
            "bloom_shift": np.asarray(self.bloom_shift, dtype=np.float32),
            "tone_retina_ratio": self.tone_retina_ratio,
            "tone_retina_speed": self.tone_retina_speed,
            "tone_middle_gray": self.tone_middle_gray,
            "shoulder_strength": self.shoulder_strength,
            "linear_strength": self.linear_strength,
            "linear_angle": self.linear_angle,
            "toe_strength": self.toe_strength,
            "toe_numerator": self.toe_numerator,
            "toe_denominator": self.toe_denominator,
            "white_point": self.white_point,
        }


@dataclass(frozen=True, slots=True)
class StageMlaaPostPlan:
    pass_index: int
    distance: int
    threshold: float
    area: MlaaArea


@dataclass(frozen=True, slots=True)
class StageFxaa3PostPlan:
    pass_index: int
    repeat: bool


@dataclass(frozen=True, slots=True)
class StageDofPostPlan:
    pass_index: int
    divisor: int
    values: tuple[
        float,
        float,
        float,
        float,
        float,
        float,
    ]
    target_width: int
    target_height: int
    steps: tuple[Any, ...]
    near_and_far: tuple[float, float, float, float]
    far_and_sky: tuple[float, float, float, float]
    near_coefficient: float
    far_coefficient: float
    autofocus: bool
    focus_no_blur: bool

    def runtime_config(self) -> dict[str, Any]:
        return {
            "pass": self.pass_index,
            "divisor": self.divisor,
            "values": np.asarray(self.values, dtype=np.float32),
            "autofocus": self.autofocus,
            "focus_no_blur": self.focus_no_blur,
        }


StagePostFilterPlan = (
    StageColor2PostPlan
    | StageBloomPostPlan
    | StageBloom2PostPlan
    | StageMlaaPostPlan
    | StageFxaa3PostPlan
    | StageDofPostPlan
)


@dataclass(frozen=True, slots=True)
class StagePostOrderStep:
    """显式后处理宿主顺序，避免 executor 自行猜测 front 绘制时机。"""

    kind: str
    index: int | None = None


@dataclass(frozen=True, slots=True)
class StagePostExecutionPlan:
    width: int
    height: int
    tick: int
    reset: bool
    filters: tuple[StagePostFilterPlan, ...]
    order: tuple[StagePostOrderStep, ...]


@dataclass(frozen=True, slots=True)
class StageTargetRequest:
    kind: str
    key: str
    width: int
    height: int
    format: str
    with_depth: bool = False
    layers: int = 1


@dataclass(frozen=True, slots=True)
class StageTargetPlan:
    """整帧离屏资源和 snapshot 的声明，实际生命周期由 executor 管理。"""

    targets: tuple[StageTargetRequest, ...]
    needs_scene_depth_snapshot: bool
    needs_scene_color_snapshot: bool


@dataclass(frozen=True, slots=True)
class StageRenderPassPlan:
    role: str
    scene: Any
    camera: Mapping[str, Any]
    lighting: Mapping[str, Any]
    wind: Mapping[str, Any]
    draws: tuple[StageDrawPacket, ...]
    back_draws: tuple[StageDrawPacket, ...]
    front_draws: tuple[StageDrawPacket, ...]
    capture_alpha: bool = False
    defer_front: bool = False
    mirror: bool = False
    target_key: str | None = None


@dataclass(frozen=True, slots=True)
class StageShadowCascadeRequest:
    index: int
    width: int
    height: int
    softness: int
    alpha_reference: int
    bias: float
    slope: float
    initial_camera: Mapping[str, Any]
    camera: Mapping[str, Any]
    caster_spheres: tuple[tuple[float, float, float, float], ...]
    draws: tuple[StageDrawPacket, ...]
    target: StageTargetRequest


@dataclass(frozen=True, slots=True)
class StageShadowPassPlan:
    key: str
    shadow: Mapping[str, Any]
    roles: tuple[str, ...]
    scene: Any
    source_camera: Mapping[str, Any]
    settings: Any
    direction: tuple[float, float, float]
    history_reset: bool
    cascades: tuple[StageShadowCascadeRequest, ...]


@dataclass(frozen=True, slots=True)
class StageReflectionPassPlan:
    key: str
    reflection: Mapping[str, Any]
    source_scene: Any
    caster_scene: Any
    source_camera: Mapping[str, Any]
    camera: Mapping[str, Any]
    scopes: Mapping[Any, dict[str, Any]]
    reflected_scopes: Mapping[Any, dict[str, Any]]
    draws: tuple[StageDrawPacket, ...]
    target: StageTargetRequest
    clip_plane: tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class StageRimFilterPlan:
    min_diff: float
    rim_mask: int
    projection: Mapping[str, Any]
    weights: tuple[float, float, float, float, float, float]
    colour_source: bool
    edge_shader: str = RIM_DEPTH_EDGE_SHADER
    gauss_shader: str = RIM_MASK_GAUSS_SHADER


@dataclass(frozen=True, slots=True)
class StageRimPassPlan:
    key: str
    declared_scene: Any
    scene: Any
    source: str
    source_camera: Mapping[str, Any]
    lighting: Mapping[str, Any]
    wind: Mapping[str, Any]
    scopes: Mapping[Any, dict[str, Any]]
    draws: tuple[StageDrawPacket, ...]
    target: StageTargetRequest
    depth_target: StageTargetRequest
    filter: StageRimFilterPlan


@dataclass(frozen=True, slots=True)
class StageFrameDiagnostics:
    skipped: Mapping[str, str]
    draw_counts: Mapping[str, int]
    bound_draw_executors: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class StageFrameExecutionPlan:
    request: StageFrameRequest
    base: StageRenderPassPlan
    field: StageRenderPassPlan
    shadows: tuple[StageShadowPassPlan, ...]
    reflections: tuple[StageReflectionPassPlan, ...]
    rims: tuple[StageRimPassPlan, ...]
    post: StagePostExecutionPlan
    targets: StageTargetPlan
    diagnostics: StageFrameDiagnostics


class StageDrawBinding(Protocol):
    """GL 层按 ``binding_key`` 解析出的可调用绘制绑定。

    典型实现持有 shader program、VAO/索引与固定功能输入；调用时不重新解析
    节点语义，只提交 ``StageDrawPacket`` 已求值的数据。
    """

    def __call__(self, packet: StageDrawPacket, context: Any) -> None: ...


class StageFrameExecutor(Protocol):
    """语义层 GL executor 边界。

    ``execute`` 可完成 shadow/Rim/reflection 预 pass、后处理以及主 pass 的
    ``StageGpuDraw`` 物化，再把最终主 pass 交回 ``StageFrameResult`` 或
    ``StageGpuFrame``。纯层绝不调用 shader 编译或资源创建。
    """

    def bind_context(
        self,
        *,
        context: Any,
        framebuffer: Any,
        gpu_gl: Any,
        device_state: Any,
        sampler_cache: Any,
        width: int,
        height: int,
    ) -> None: ...

    def resolve_draw_binding(self, packet: StageDrawPacket) -> StageDrawBinding: ...

    def execute(
        self,
        plan: StageFrameExecutionPlan,
    ) -> StageFrameResult | StageGpuFrame: ...

    def dispose(self) -> None: ...


class _StagePlanBuilder:
    """一帧计划器；仅持有需要跨帧保留的 shadow cascade 状态。"""

    def __init__(
        self,
        shadow_cameras: dict[str, StageShadowCameras] | None = None,
    ) -> None:
        self.shadow_cameras = {} if shadow_cameras is None else shadow_cameras
        self.shadow_camera_serial = 0
        self._instance_motion_cache: dict[
            tuple[Any, ...],
            StageInstanceMotionPacket,
        ] = {}
        self.skipped: dict[str, str] = {}

    def build(self, request: StageFrameRequest) -> StageFrameExecutionPlan:
        width = int(request.plan.width)
        height = int(request.plan.height)
        if width < 1 or height < 1:
            raise ValueError("Stage frame viewport must be positive")
        self.skipped = {}
        self.shadow_camera_serial = 0

        self._reset_shadow_history(request, width, height)
        shadow_passes = tuple(
            self._compile_shadow(request, item, width, height)
            for item in request.shadows
        )
        reflection_passes = tuple(
            self._compile_reflection(request, item, shadow_passes, width, height)
            for item in request.reflections
        )
        rim_passes = tuple(
            self._compile_rim(request, item, width, height) for item in request.rims
        )

        base = self._compile_render_pass(
            request=request,
            evaluated=request.base,
            role="base",
            camera=request.cameras.base_camera,
            scopes=request.cameras.base_scopes,
            shadows=shadow_passes,
            reflections=reflection_passes,
            width=width,
            height=height,
            capture_alpha=True,
            defer_front=True,
            target_key="post.scene",
        )
        field = self._compile_render_pass(
            request=request,
            evaluated=request.field,
            role="field",
            camera=request.cameras.field_camera,
            scopes=request.cameras.field_scopes,
            shadows=shadow_passes,
            reflections=reflection_passes,
            width=width,
            height=height,
        )
        post = self._compile_post(request, width, height)
        targets = self._compile_targets(
            request,
            base,
            field,
            shadow_passes,
            reflection_passes,
            rim_passes,
            post,
            width,
            height,
        )
        requested_bindings = tuple(
            draw.binding_key for draw in (*base.draws, *field.draws)
        )
        counts: dict[str, int] = {}
        for draw in (*base.draws, *field.draws):
            counts[draw.category] = counts.get(draw.category, 0) + 1
        diagnostics = StageFrameDiagnostics(
            skipped=dict(self.skipped),
            draw_counts=dict(sorted(counts.items())),
            bound_draw_executors=requested_bindings,
        )
        return StageFrameExecutionPlan(
            request=request,
            base=base,
            field=field,
            shadows=shadow_passes,
            reflections=reflection_passes,
            rims=rim_passes,
            post=post,
            targets=targets,
            diagnostics=diagnostics,
        )

    # ------------------------------------------------------------------
    # Frame lifecycle and pre-passes

    def _reset_shadow_history(
        self,
        request: StageFrameRequest,
        width: int,
        height: int,
    ) -> None:
        active = {str(item.shadow.get("key", "")) for item in request.shadows}
        declared = (
            {str(key) for key in request.shadow_keys} if request.shadow_keys else active
        )
        for key in tuple(self.shadow_cameras):
            if key not in declared:
                self.shadow_cameras.pop(key, None)
            elif request.plan.history_reset:
                self.shadow_cameras[key] = create_stage_shadow_cameras()

    def _compile_shadow(
        self,
        request: StageFrameRequest,
        item: StageShadowRequest,
        width: int,
        height: int,
    ) -> StageShadowPassPlan:
        shadow = item.shadow
        key = str(shadow.get("key", ""))
        settings = shadow["settings"]
        if not isinstance(settings, StageShadowSettings):
            cascade_depths = cast(
                tuple[float, float, float, float],
                tuple(
                    float(value)
                    for value in _field(
                        settings,
                        "cascade_depths",
                        (1.0, 1000.0, 1000.0, 1000.0),
                    )
                ),
            )
            if len(cascade_depths) != 4:
                raise ValueError("Stage shadow cascade depths must have four entries")
            settings = StageShadowSettings(
                draw_index=int(_field(settings, "draw_index", 0)),
                type=int(_field(settings, "type", 0)),
                cascade_count=shadow_cascade_count(
                    int(_field(settings, "cascade_count", 1))
                ),
                cascade_depths=cascade_depths,
                length=float(_field(settings, "length", 1000.0)),
                width=int(_field(settings, "width", 1024)),
                height=int(_field(settings, "height", 1024)),
                softness=int(_field(settings, "softness", 0)),
                edge_hide=bool(_field(settings, "edge_hide", False)),
                bias=int(_field(settings, "bias", 0)),
                slope=float(_field(settings, "slope", 0.0)),
                alpha_reference=int(_field(settings, "alpha_reference", 0)),
                diffuse=int(_field(settings, "diffuse", 0xFFFFFFFF)),
                specular=int(_field(settings, "specular", 0xFFFFFFFF)),
                shadow_color=int(_field(settings, "shadow_color", 0xFF000000)),
                color_shadow=int(_field(settings, "color_shadow", 0)),
            )
        camera_state = self.shadow_cameras.get(key)
        if camera_state is None:
            camera_state = create_stage_shadow_cameras()
            self.shadow_cameras[key] = camera_state
        count = shadow_cascade_count(settings.cascade_count)
        camera_state.resize(count)
        direction_raw = shadow.get("direction", (0.0, 0.0, 0.0))
        direction = (
            float(direction_raw[0]),
            float(direction_raw[1]),
            float(direction_raw[2]),
        )
        casters_scene = item.caster_scene
        shadow_settings_width = max(1, int(settings.width))
        shadow_settings_height = max(1, int(settings.height))
        cascades: list[StageShadowCascadeRequest] = []
        for index in range(count):
            initial = camera_state._update_cascade(
                index,
                settings,
                item.source_camera,
                direction,
                (),
            )
            raw_draws = self._compile_scene_draws(
                request=request,
                evaluated=self._scene_evaluation(request, casters_scene),
                role=item.caster_role,
                camera=item.source_camera,
                scopes=None,
                shadows=(),
                reflections=(),
                rims=(),
                width=width,
                height=height,
                mirror=False,
                capture_alpha=False,
                shadow_only=True,
                cull_view_projection=initial["cull_view_projection"],
                depth_projection=initial["sort_projection"],
                instance_cameras=item.instance_cameras,
                coalesce_instances=False,
            )
            caster_spheres = self._caster_spheres(raw_draws)
            camera = camera_state._update_cascade(
                index,
                settings,
                item.source_camera,
                direction,
                caster_spheres,
            )
            draws = tuple(replace(draw, camera=camera) for draw in raw_draws)
            target_width = shadow_settings_width + 2
            target_height = shadow_settings_height + 2
            target = StageTargetRequest(
                kind="shadow",
                key=f"shadow.{key}.{index}",
                width=target_width,
                height=target_height,
                format="depth16",
                with_depth=True,
            )
            cascades.append(
                StageShadowCascadeRequest(
                    index=index,
                    width=shadow_settings_width,
                    height=shadow_settings_height,
                    softness=int(settings.softness),
                    alpha_reference=int(settings.alpha_reference),
                    bias=float(settings.bias),
                    slope=float(settings.slope),
                    initial_camera=initial,
                    camera=camera,
                    caster_spheres=caster_spheres,
                    draws=draws,
                    target=target,
                )
            )
        return StageShadowPassPlan(
            key=key,
            shadow=shadow,
            roles=(item.caster_role,),
            scene=casters_scene,
            source_camera=item.source_camera,
            settings=settings,
            direction=direction,
            history_reset=request.plan.history_reset,
            cascades=tuple(cascades),
        )

    def _caster_spheres(
        self,
        draws: Sequence[StageDrawPacket],
    ) -> tuple[tuple[float, float, float, float], ...]:
        result: list[tuple[float, float, float, float]] = []
        seen_instances: set[tuple[Any, Any, Any]] = set()
        for draw in draws:
            payload = draw.payload
            if not isinstance(payload, StageModelPayload):
                continue
            sphere = payload.sphere
            if sphere is None or len(sphere) != 4:
                continue
            if payload.instance:
                identity = (
                    id(payload.instance_group_model),
                    id(payload.model),
                    id(payload.shape),
                )
                if identity in seen_instances:
                    continue
                seen_instances.add(identity)
            result.append(
                (
                    float(sphere[0]),
                    float(sphere[1]),
                    float(sphere[2]),
                    float(sphere[3]),
                )
            )
        return tuple(result)

    def _compile_reflection(
        self,
        request: StageFrameRequest,
        item: StageReflectionRequest,
        shadows: Sequence[StageShadowPassPlan],
        width: int,
        height: int,
    ) -> StageReflectionPassPlan:
        role = _scene_role(item.caster_scene)
        draws = self._compile_scene_draws(
            request=request,
            evaluated=self._scene_evaluation(request, item.caster_scene),
            role=role,
            camera=item.camera,
            scopes=item.reflected_scopes,
            shadows=shadows,
            reflections=(),
            rims=request.rims,
            width=width,
            height=height,
            mirror=True,
            capture_alpha=False,
            instance_cameras=request.cameras.instance_cameras,
        )
        plane_raw = item.reflection.get("plane", (0.0, 1.0, 0.0, 0.0))
        if len(plane_raw) != 4:
            raise ValueError("Stage reflection clip plane must have four values")
        plane = tuple(float(value) for value in plane_raw)
        hdr = bool(
            item.reflection.get(
                "request_hdr",
                item.reflection.get("hdr", False),
            )
        )
        return StageReflectionPassPlan(
            key=str(item.reflection.get("key", "")),
            reflection=item.reflection,
            source_scene=item.source_scene,
            caster_scene=item.caster_scene,
            source_camera=item.source_camera,
            camera=item.camera,
            scopes=item.scopes,
            reflected_scopes=item.reflected_scopes,
            draws=draws,
            target=StageTargetRequest(
                kind="reflection",
                key=f"reflection.{item.reflection.get('key', '')}",
                width=int(item.width),
                height=int(item.height),
                format="rgba16f" if hdr else "rgba8",
                with_depth=True,
            ),
            clip_plane=plane,  # type: ignore[arg-type]
        )

    def _compile_rim(
        self,
        request: StageFrameRequest,
        item: StageRimRequest,
        width: int,
        height: int,
    ) -> StageRimPassPlan:
        # 页面始终以 fieldScene 的 draw-index 0 队列生成 Rim depth，named source
        # 只替换相机与相机 scopes。
        evaluated = request.field
        lighting = dict(request.lighting)
        raw_lights = lighting.get("lights", ())
        lighting["lights"] = [
            light for light in raw_lights if _field(light, "kind") != "rim"
        ]
        draws = self._compile_scene_draws(
            request=request,
            evaluated=evaluated,
            role="field",
            camera=item.source_camera,
            scopes=item.scope_cameras,
            shadows=(),
            reflections=(),
            rims=(),
            width=width,
            height=height,
            mirror=False,
            capture_alpha=False,
            instance_cameras=request.cameras.instance_cameras,
            lighting=lighting,
        )
        return StageRimPassPlan(
            key=item.key,
            declared_scene=item.scene,
            scene=evaluated.scene,
            source=item.source,
            source_camera=item.source_camera,
            lighting=lighting,
            wind={
                "state": request.wind.state,
                "graphics_clock": request.wind.graphics_clock,
            },
            scopes=item.scope_cameras,
            draws=draws,
            target=StageTargetRequest(
                kind="rim",
                key=f"rim.{item.key}.mask",
                width=max(1, int(item.mask_width)),
                height=max(1, int(item.mask_height)),
                format="rgba8",
            ),
            depth_target=StageTargetRequest(
                kind="rim.depth",
                key=f"rim.{item.key}.depth",
                width=max(1, int(item.mask_width)),
                height=max(1, int(item.mask_height)),
                format="depth24",
                with_depth=True,
            ),
            filter=StageRimFilterPlan(
                min_diff=float(item.min_diff),
                rim_mask=int(item.rim_mask),
                projection=item.source_camera["projection"],
                weights=rim_mask_weights(),
                colour_source=int(item.rim_mask) == 4,
            ),
        )

    # ------------------------------------------------------------------
    # Main render passes, shared nodes, and ordering

    def _compile_render_pass(
        self,
        *,
        request: StageFrameRequest,
        evaluated: StageEvaluatedScene,
        role: str,
        camera: Mapping[str, Any],
        scopes: Mapping[Any, dict[str, Any]],
        shadows: Sequence[StageShadowPassPlan],
        reflections: Sequence[StageReflectionPassPlan],
        width: int,
        height: int,
        capture_alpha: bool = False,
        defer_front: bool = False,
        target_key: str | None = None,
    ) -> StageRenderPassPlan:
        draws = self._compile_scene_draws(
            request=request,
            evaluated=evaluated,
            role=role,
            camera=camera,
            scopes=scopes,
            shadows=shadows,
            reflections=reflections,
            rims=request.rims,
            width=width,
            height=height,
            mirror=False,
            capture_alpha=capture_alpha,
            instance_cameras=request.cameras.instance_cameras,
        )
        back = tuple(draw for draw in draws if draw.pass_index != 24)
        front = tuple(draw for draw in draws if draw.pass_index == 24)
        return StageRenderPassPlan(
            role=role,
            scene=evaluated.scene,
            camera=camera,
            lighting=request.lighting,
            wind={
                "state": request.wind.state,
                "graphics_clock": request.wind.graphics_clock,
            },
            draws=draws,
            back_draws=back,
            front_draws=front,
            capture_alpha=capture_alpha,
            defer_front=defer_front,
            mirror=False,
            target_key=target_key,
        )

    def _scene_evaluation(
        self,
        request: StageFrameRequest,
        scene: Any,
    ) -> StageEvaluatedScene:
        if scene is request.field.scene:
            return request.field
        if scene is request.base.scene:
            return request.base
        return StageEvaluatedScene(
            role=_scene_role(scene),
            scene=scene,
            nodes=_scene_nodes(scene),
            primitives2d=(),
            solids=(),
            models=(),
            particles=(),
            star_particles=(),
            ribbons=(),
        )

    def _scene_evaluations(
        self,
        request: StageFrameRequest,
    ) -> dict[int, StageEvaluatedScene]:
        return {
            id(request.field.scene): request.field,
            id(request.base.scene): request.base,
        }

    def _pass_nodes(
        self,
        request: StageFrameRequest,
        evaluated: StageEvaluatedScene,
        *,
        scopes: Mapping[Any, dict[str, Any]] | None,
    ) -> list[Any]:
        pass_scene = evaluated.scene
        evaluations = self._scene_evaluations(request)
        shared = stage_instance_scenes(pass_scene)
        scene_mask = (
            1 << int(getattr(getattr(pass_scene, "options", None), "draw_index", 0))
        ) & 0x7FFFFFFF
        nodes: list[Any] = []
        for scene in shared:
            scene_eval = evaluations.get(id(scene))
            scene_nodes = (
                scene_eval.nodes if scene_eval is not None else _scene_nodes(scene)
            )
            for node in scene_nodes:
                state = stage_model_state(node)
                group = None if state is None else state.instance_group
                if group is not None:
                    if int(group.get("draw_mask", 0)) & scene_mask == 0:
                        continue
                elif scene is not pass_scene:
                    continue
                nodes.append(node)
        nodes.sort(key=lambda node: self._instance_group_order(node))
        return nodes

    def _instance_group_of(self, node: Any) -> dict[str, Any] | None:
        state = stage_model_state(node)
        return None if state is None else state.instance_group

    def _instance_group_order(self, node: Any) -> int:
        group = self._instance_group_of(node)
        return -1 if group is None else int(group.get("order", -1))

    def _visible_instances(
        self,
        request: StageFrameRequest,
        nodes: Sequence[Any],
        instance_cameras: Mapping[str, Mapping[str, Any]],
    ) -> tuple[set[Any], dict[Any, np.ndarray]]:
        visible: set[Any] = set()
        bounds: dict[Any, np.ndarray] = {}
        by_group: dict[int, dict[str, Any]] = {}
        for node in nodes:
            state = stage_model_state(node)
            if state is None or state.instance_group is None:
                continue
            by_group[id(state.instance_group)] = state.instance_group
        for group in by_group.values():
            members = [node for node in nodes if self._instance_group_of(node) is group]
            source_name = str(group.get("target_scene") or "MainScene")
            source_camera = instance_cameras.get(source_name)
            if source_camera is None:
                for node in members:
                    self.skipped[f"instance@{_node_label(node)}"] = (
                        f"Stage instance: unavailable source scene {source_name}"
                    )
                continue
            try:
                model = group["model"]
                group_sphere = self._instance_group_sphere(model)
                planes = shadow_frustum_planes(
                    np.asarray(
                        source_camera.get(
                            "view_projection",
                            source_camera.get("viewProjection"),
                        ),
                        dtype=np.float32,
                    )
                )
            except (KeyError, TypeError, ValueError, StageModelError) as error:
                reason = str(error)
                for node in members:
                    self.skipped[f"instance@{_node_label(node)}"] = reason
                continue
            accepted = 0
            for node in members:
                if accepted >= 2048:
                    break
                sphere = instance_cull_sphere(group_sphere, node.world, 1.0)
                if instance_sphere_visible(sphere, planes):
                    visible.add(node)
                    bounds[node] = sphere
                    accepted += 1
        return visible, bounds

    def _instance_group_sphere(self, model: Any) -> np.ndarray:
        if len(model.shapes) == 0:
            return np.zeros(4, dtype=np.float32)
        worlds = rest_pose(model)
        provider = stage_provider_nodes(model)
        by_ref = {model.nodes[index].ref: at for at, index in enumerate(provider)}
        draws: list[dict[str, Any]] = []
        for shape in model.shapes:
            if len(shape.node_refs) != 1 or shape.node_refs[0] not in by_ref:
                raise ValueError(f"Stage model {model.name}: unknown shape node")
            at = by_ref[shape.node_refs[0]]
            skin = stage_shape_skin(model, shape)
            world = (
                _rows_to_columns(skin_mesh_world(skin, worlds, worlds[at]))
                if skin is not None
                else _rows_to_columns(worlds[at])
            )
            sphere = _word_float(shape.fields, "_boundingSphere", 4)
            draws.append({"sphere": sphere, "world": world})
        return instance_group_sphere(draws)

    def _compile_scene_draws(
        self,
        *,
        request: StageFrameRequest,
        evaluated: StageEvaluatedScene,
        role: str,
        camera: Mapping[str, Any],
        scopes: Mapping[Any, dict[str, Any]] | None,
        shadows: Sequence[StageShadowPassPlan],
        reflections: Sequence[StageReflectionPassPlan],
        rims: Sequence[StageRimRequest],
        width: int,
        height: int,
        mirror: bool,
        capture_alpha: bool,
        shadow_only: bool = False,
        cull_view_projection: Any | None = None,
        depth_projection: Any | None = None,
        instance_cameras: Mapping[str, Mapping[str, Any]] | None = None,
        lighting: Mapping[str, Any] | None = None,
        coalesce_instances: bool = True,
    ) -> tuple[StageDrawPacket, ...]:
        if shadow_only:
            # shadow pass 只绘制影子模型，且不消费粒子/2D primitive。
            pass
        nodes = self._pass_nodes(request, evaluated, scopes=scopes)
        instance_cameras = (
            request.cameras.instance_cameras
            if instance_cameras is None
            else instance_cameras
        )
        visible_instances, _instance_spheres = self._visible_instances(
            request,
            nodes,
            instance_cameras,
        )
        pass_scene = evaluated.scene
        raw: list[StageDrawPacket] = []
        for node in nodes:
            node_type = _node_type(node)
            model_state = stage_model_state(node)
            is_shared_model = model_state is not None and node.scene is not pass_scene
            if scopes is not None and not is_shared_model and node not in scopes:
                continue
            if (
                model_state is not None
                and model_state.instance_group is not None
                and node not in visible_instances
            ):
                continue
            if node_type in _MODEL_TYPES:
                raw.extend(
                    self._compile_model_node(
                        request=request,
                        node=node,
                        evaluated=evaluated,
                        role=role,
                        camera=camera,
                        scopes=scopes,
                        pass_scene=pass_scene,
                        shadows=shadows,
                        reflections=reflections,
                        rims=rims,
                        width=width,
                        height=height,
                        mirror=mirror,
                        capture_alpha=capture_alpha,
                        shadow_only=shadow_only,
                        cull_view_projection=cull_view_projection,
                        depth_projection=depth_projection,
                        lighting=request.lighting if lighting is None else lighting,
                    )
                )
                continue
            if shadow_only:
                continue
            if node_type in _PRIMITIVE_TYPES or node_type == SCREEN_PARTICLE_TYPE:
                draw = self._compile_primitive2d(
                    request=request,
                    node=node,
                    evaluated=evaluated,
                    role=_scene_role(node.scene),
                    camera=camera,
                    scopes=scopes,
                    width=width,
                    height=height,
                    capture_alpha=capture_alpha,
                    mirror=mirror,
                )
                if draw is not None:
                    raw.append(draw)
                continue
            if node_type in _SOLID_TYPES:
                draw = self._compile_solid(
                    request=request,
                    node=node,
                    evaluated=evaluated,
                    role=_scene_role(node.scene),
                    camera=camera,
                    scopes=scopes,
                    width=width,
                    height=height,
                    shadows=shadows,
                    rims=rims,
                    capture_alpha=capture_alpha,
                    mirror=mirror,
                    lighting=request.lighting if lighting is None else lighting,
                )
                if draw is not None:
                    raw.append(draw)
                continue
            if node_type in _RIBBON_TYPES:
                draw = self._compile_ribbon(
                    request=request,
                    node=node,
                    evaluated=evaluated,
                    role=_scene_role(node.scene),
                    camera=camera,
                    scopes=scopes,
                    width=width,
                    height=height,
                    shadows=shadows,
                    rims=rims,
                    capture_alpha=capture_alpha,
                    mirror=mirror,
                    lighting=request.lighting if lighting is None else lighting,
                )
                if draw is not None:
                    raw.append(draw)
                continue
            if node_type in _PARTICLE_TYPES:
                draw = self._compile_particle(
                    request=request,
                    node=node,
                    evaluated=evaluated,
                    role=_scene_role(node.scene),
                    camera=camera,
                    scopes=scopes,
                    width=width,
                    height=height,
                    shadows=shadows,
                    capture_alpha=capture_alpha,
                    mirror=mirror,
                )
                if draw is not None:
                    raw.append(draw)
                continue
            if node_type == STAR_PARTICLE_TYPE:
                draw = self._compile_star_particle(
                    request=request,
                    node=node,
                    evaluated=evaluated,
                    role=_scene_role(node.scene),
                    camera=camera,
                    scopes=scopes,
                    width=width,
                    height=height,
                    shadows=shadows,
                    capture_alpha=capture_alpha,
                    mirror=mirror,
                )
                if draw is not None:
                    raw.append(draw)
        if coalesce_instances:
            raw = self._coalesce_instances_per_pass(raw)
        return self._order_draws(raw)

    def _order_draws(
        self,
        draws: Sequence[StageDrawPacket],
    ) -> tuple[StageDrawPacket, ...]:
        by_pass: dict[int, list[StageDrawPacket]] = {}
        for draw in draws:
            by_pass.setdefault(int(draw.pass_index), []).append(draw)
        result: list[StageDrawPacket] = []
        for item in STAGE_PASSES:
            entries = by_pass.pop(item.index, None)
            if not entries:
                continue
            result.extend(sort_stage_pass(cast(list[Any], entries), item.sort))
        for pass_index in sorted(by_pass):
            entries = by_pass[pass_index]
            result.extend(sort_stage_pass(cast(list[Any], entries), 5))
        return tuple(result)

    def _coalesce_instances_per_pass(
        self,
        draws: Sequence[StageDrawPacket],
    ) -> list[StageDrawPacket]:
        by_pass: dict[int, list[StageDrawPacket]] = {}
        for draw in draws:
            by_pass.setdefault(int(draw.pass_index), []).append(draw)
        output: list[StageDrawPacket] = []
        for pass_index in sorted(by_pass):
            entries = by_pass[pass_index]
            by_group: dict[tuple[Any, ...], int] = {}
            output_for_pass: list[StageDrawPacket] = []
            for entry in entries:
                payload = entry.payload
                if entry.category != "instanced" or not isinstance(
                    payload, StageModelPayload
                ):
                    output_for_pass.append(entry)
                    continue
                group = payload.instance_group_key
                if group is None or (
                    payload.skin is not None and payload.instance_animation is None
                ):
                    output_for_pass.append(entry)
                    continue
                if any(texture.swapped for texture in entry.textures):
                    output_for_pass.append(entry)
                    continue
                batch_key = (
                    group,
                    id(payload.shape),
                    payload.sort_world.tobytes(),
                )
                member = StageInstanceMember(
                    node=entry.node,
                    world=payload.world,
                    sort_world=payload.sort_world,
                    diffuse=payload.diffuse,
                    instance_uv=payload.instance_uv,
                    instance_animation=payload.instance_animation,
                    sphere=payload.sphere,
                )
                at = by_group.get(batch_key)
                if at is None:
                    by_group[batch_key] = len(output_for_pass)
                    output_for_pass.append(
                        replace(
                            entry,
                            payload=StageInstanceBatchPayload((member,)),
                            instance_batch_first=True,
                        )
                    )
                else:
                    existing = output_for_pass[at]
                    batch = existing.payload
                    if isinstance(batch, StageInstanceBatchPayload):
                        output_for_pass[at] = replace(
                            existing,
                            payload=StageInstanceBatchPayload((*batch.members, member)),
                        )
            output.extend(output_for_pass)
        return output

    # ------------------------------------------------------------------
    # Primitive, mesh, ribbon, particle and star packet production

    def _viewport_region(
        self,
        *,
        evaluated: StageEvaluatedScene,
        node: Any,
        camera: Mapping[str, Any],
        scopes: Mapping[Any, dict[str, Any]] | None,
        width: int,
        height: int,
    ) -> tuple[int, int, int, int]:
        if scopes is None:
            rectangle = _field(camera, "viewport")
        else:
            selected = scopes.get(node)
            rectangle = (
                _field(selected, "viewport")
                if selected is not None
                else _field(camera, "viewport")
            )
        display = getattr(
            getattr(evaluated.scene, "options", None),
            "viewport",
            None,
        )
        return stage_viewport_region(
            rectangle,
            display,
            width,
            height,
        )

    def _skip(self, key: str, reason: str) -> None:
        self.skipped[key] = reason

    def _primitive2d_state(
        self,
        node: Any,
    ) -> StagePrimitive2DState:
        record = node.record
        row = int(node.scene.graph.i32(record.offset + 12))
        row = min(max(row, 0), 7)
        entry = _BLEND_ROWS[row]
        if entry[4] != 0:
            raise ValueError(f"blend row {row} uses separate alpha factors")
        write = 0xF
        if record.flags & 4:
            write = 7
        elif record.flags & 0x80:
            write = 8
        if record.flags & 0x84 == 0x84:
            write = 0
        return StagePrimitive2DState(
            blend=entry[0] != 0,
            source=entry[1],
            destination=entry[2],
            operation=entry[3],
            depth_test=(record.flags & 0x20) == 0,
            depth_write=(record.flags & 0x10) == 0,
            color_mask=write,
        )

    def _primitive2d_texture(
        self,
        request: StageFrameRequest,
        node: Any,
        role: str,
    ) -> tuple[StageTextureRequirement, str | None]:
        texture = nth_element(node, 300, 0)
        if not isinstance(texture, TextureElement) or texture.data is None:
            return StageTextureRequirement(unit=0), "texture element without parameters"
        graph = node.scene.graph
        sampler = {
            "address_u": 3 if graph.u32(texture.data) != 0 else 1,
            "address_v": 3 if graph.u32(texture.data + 4) != 0 else 1,
            "min_filter": 2 if graph.u32(texture.data + 12) != 0 else 1,
            "mag_filter": 2 if graph.u32(texture.data + 20) != 0 else 1,
            "mip_filter": 0,
            "max_anisotropy": 1,
            "max_mip_level": 0,
        }
        offset = (float(texture.offset[0]), float(texture.offset[1]))
        binding = stage_texture_binding(node, 0)
        if binding is None:
            return StageTextureRequirement(unit=0), (
                "primitive without a selected texture at slot 0"
            )
        if texture.textures == 0 or binding.resource_index == BLANK_TEXTURE:
            return (
                StageTextureRequirement(
                    unit=0,
                    blank=True,
                    sampler=sampler,
                    sampler_kind="primitive2d",
                    offset=offset,
                ),
                None,
            )
        texture_id = request.resources.pack.texture(
            role,
            int(binding.resource_index),
        )
        if texture_id is None:
            return StageTextureRequirement(unit=0), (
                f"texture resource {binding.resource_index} is not an image"
            )
        image = request.resources.textures.get(texture_id)
        if image is None:
            return StageTextureRequirement(unit=0), (
                f"texture resource {binding.resource_index} is not loaded"
            )
        return (
            StageTextureRequirement(
                unit=0,
                name=texture_id,
                texture_key=texture_id,
                texture=image,
                sampler=sampler,
                sampler_kind="primitive2d",
                offset=offset,
            ),
            None,
        )

    def _compile_primitive2d(
        self,
        *,
        request: StageFrameRequest,
        node: Any,
        evaluated: StageEvaluatedScene,
        role: str,
        camera: Mapping[str, Any],
        scopes: Mapping[Any, dict[str, Any]] | None,
        width: int,
        height: int,
        capture_alpha: bool,
        mirror: bool,
    ) -> StageDrawPacket | None:
        node_type = _node_type(node)
        key = stage_draw_key(node)
        pass_index = 4 if key < 0x8000 else 24
        viewport = self._viewport_region(
            evaluated=evaluated,
            node=node,
            camera=camera,
            scopes=scopes,
            width=width,
            height=height,
        )
        try:
            state = self._primitive2d_state(node)
        except (TypeError, ValueError, IndexError) as error:
            self._skip(f"primitive@{_node_label(node)}", str(error))
            return None
        texture, reason = self._primitive2d_texture(request, node, role)
        if reason is not None:
            self._skip(f"primitive@{_node_label(node)}", reason)
            return None
        if node_type == SCREEN_PARTICLE_TYPE:
            particle_state = star_particle_state(node)
            if (
                particle_state is None
                or not star_particle_drawable(node)
                or particle_state.live_head < 0
            ):
                return None
            instances = screen_particle_instances(node, particle_state)
            payload = StagePrimitive2DPayload(
                kind="screen-particle",
                positions=np.zeros(18, dtype=np.float32),
                uvs=np.zeros(12, dtype=np.float32),
                colour=0xFFFFFFFF,
                depth=0.0,
                screen_instances=instances,
            )
            binding_key = "stage.primitive2d.screen"
            label = f"screen-particle@{_node_label(node)}"
        else:
            primitive = stage_primitive(node)
            if primitive is None or not stage_primitive_live(node):
                return None
            positions = (
                fill_positions(viewport[2], viewport[3])
                if primitive.kind == "fill"
                else primitive.positions.copy()
            )
            payload = StagePrimitive2DPayload(
                kind=primitive.kind,
                positions=positions,
                uvs=primitive.uvs.copy(),
                colour=int(primitive.colour),
                depth=float(
                    0.0 if primitive.settings is None else primitive.settings.depth
                ),
            )
            binding_key = (
                "stage.primitive2d.fill"
                if primitive.kind == "fill"
                else "stage.primitive2d.quad"
            )
            label = f"primitive@{_node_label(node)}"
        return StageDrawPacket(
            label=label,
            category="primitive2d",
            binding_key=binding_key,
            node=node,
            scene=node.scene,
            role=role,
            pass_index=pass_index,
            key=key,
            depth=0.0,
            state=state,
            mirror_state=None,
            camera=camera,
            viewport=viewport,
            textures=(texture,),
            material=None,
            uv_transforms=None,
            payload=payload,
            capture_alpha=capture_alpha,
            mirror=mirror,
            shadow_receiver=False,
        )

    def _effect_texture_requirements(
        self,
        *,
        request: StageFrameRequest,
        node: Any,
        role: str,
        count: int,
        allow_blank: bool,
    ) -> tuple[tuple[StageTextureRequirement, ...] | None, str | None]:
        result: list[StageTextureRequirement] = []
        for slot in range(count):
            binding = stage_texture_binding(node, slot)
            if binding is None:
                return None, f"primitive without a selected texture at slot {slot}"
            texture = nth_element(node, 300, slot)
            offset = (
                (float(texture.offset[0]), float(texture.offset[1]))
                if isinstance(texture, TextureElement)
                else (0.0, 0.0)
            )
            if binding.resource_index == BLANK_TEXTURE:
                if not allow_blank:
                    return None, "particle without a selected texture"
                result.append(
                    StageTextureRequirement(
                        unit=slot,
                        slot=slot,
                        blank=True,
                        sampler=binding.sampler,
                        sampler_kind="effect",
                        offset=offset,
                    )
                )
                continue
            texture_id = request.resources.pack.texture(
                role,
                int(binding.resource_index),
            )
            if texture_id is None:
                return None, (
                    f"texture resource {binding.resource_index} is not an image"
                )
            image = request.resources.textures.get(texture_id)
            if image is None:
                return None, (
                    f"texture resource {binding.resource_index} is not loaded"
                )
            result.append(
                StageTextureRequirement(
                    unit=slot,
                    slot=slot,
                    name=texture_id,
                    texture_key=texture_id,
                    texture=image,
                    sampler=binding.sampler,
                    sampler_kind="effect",
                    offset=offset,
                )
            )
        return tuple(result), None

    def _effect_pass(
        self,
        material: SimpleMaterial,
        key: int,
    ) -> int | None:
        try:
            return primitive_pass(
                int(material.feature_word96),
                int(material.feature_word100),
                key,
            )
        except Exception as error:
            self._skip("primitive-pass", str(error))
            return None

    def _compile_solid(
        self,
        *,
        request: StageFrameRequest,
        node: Any,
        evaluated: StageEvaluatedScene,
        role: str,
        camera: Mapping[str, Any],
        scopes: Mapping[Any, dict[str, Any]] | None,
        width: int,
        height: int,
        shadows: Sequence[StageShadowPassPlan],
        rims: Sequence[StageRimRequest],
        capture_alpha: bool,
        mirror: bool,
        lighting: Mapping[str, Any],
    ) -> StageDrawPacket | None:
        if not stage_solid_live(node):
            return None
        camera_error = particle_camera_error(camera)
        if camera_error is not None:
            self._skip("primitives3d", camera_error)
            return None
        packet = stage_mesh_packet(node)
        if packet is None or packet.draw is None:
            return None
        textures, reason = self._effect_texture_requirements(
            request=request,
            node=node,
            role=role,
            count=1,
            allow_blank=True,
        )
        if reason is not None:
            self._skip(f"solid@{_node_label(node)}", reason)
            return None
        assert textures is not None
        nonblank = sum(not texture.blank for texture in textures)
        try:
            material = stage_simple_material(
                node,
                packet.draw.material,
                packet.draw.layout,
                nonblank,
            )
            state = depth_primitive_effect_state(material.source_flags)
        except (ValueError, StageRuntimeRangeError) as error:
            self._skip(f"solid@{_node_label(node)}", str(error))
            return None
        key = stage_draw_key(node)
        pass_index = self._effect_pass(material, key)
        if pass_index is None:
            return None
        projection = np.asarray(
            _field(camera, "projection", np.eye(4, dtype=np.float32)),
            dtype=np.float32,
        )
        depth = stage_model_depth(
            _matrix16(node.world),
            np.asarray(camera.get("view", _IDENTITY), dtype=np.float32),
            projection,
            float(packet.draw.sort_distance_offset),
        )
        light_group = self._light_group(node)
        shadow_key = self._shadow_key(
            shadows,
            light_group,
            receiver=bool(material.feature_word96 & 8),
        )
        viewport = self._viewport_region(
            evaluated=evaluated,
            node=node,
            camera=camera,
            scopes=scopes,
            width=width,
            height=height,
        )
        return StageDrawPacket(
            label=f"solid@{_node_label(node)}",
            category="solid",
            binding_key=(
                f"stage.solid:{material.material_key[0]:x}:"
                f"{material.material_key[1]}:{material.context.hex()}"
            ),
            node=node,
            scene=node.scene,
            role=role,
            pass_index=pass_index,
            key=key,
            depth=depth,
            state=state,
            mirror_state=mirror_device_state(state) if mirror else None,
            camera=camera,
            viewport=viewport,
            textures=textures,
            material=material,
            uv_transforms=None,
            payload=StageMeshPayload(
                kind=_node_type(node),
                vertices=packet.vertices.copy(),
                words=packet.words.copy(),
                normal_vertices=(
                    packet.normal_vertices.copy()
                    if packet.normal_vertices is not None
                    else None
                ),
                normal_words=(
                    packet.normal_words.copy()
                    if packet.normal_words is not None
                    else None
                ),
                world=_matrix16(node.world),
                draw=packet.draw,
                sort_position=_matrix16(node.world),
            ),
            requires_depth_snapshot=int(material.environment_index) == 1,
            requires_color_snapshot=int(material.environment_index) in {2, 3},
            capture_alpha=capture_alpha,
            mirror=mirror,
            light_group=light_group,
            shadow_receiver=shadow_key is not None,
            shadow_key=shadow_key,
            reflection_key=None,
        )

    def _compile_ribbon(
        self,
        *,
        request: StageFrameRequest,
        node: Any,
        evaluated: StageEvaluatedScene,
        role: str,
        camera: Mapping[str, Any],
        scopes: Mapping[Any, dict[str, Any]] | None,
        width: int,
        height: int,
        shadows: Sequence[StageShadowPassPlan],
        rims: Sequence[StageRimRequest],
        capture_alpha: bool,
        mirror: bool,
        lighting: Mapping[str, Any],
    ) -> StageDrawPacket | None:
        state_object = stage_ribbon(node)
        ribbon102 = False
        if state_object is None:
            state_object = stage_ribbon102(node)
            ribbon102 = True
        live = stage_ribbon102_live(node) if ribbon102 else stage_ribbon_live(node)
        if state_object is None or not live or state_object.draw is None:
            return None
        camera_error = particle_camera_error(camera)
        if camera_error is not None:
            self._skip("primitives3d", camera_error)
            return None
        texture_count = sum(
            getattr(element, "type", None) == 300
            for element in getattr(node, "elements", ())
        )
        textures, reason = self._effect_texture_requirements(
            request=request,
            node=node,
            role=role,
            count=max(1, texture_count),
            allow_blank=True,
        )
        if reason is not None:
            self._skip(f"solid@{_node_label(node)}", reason)
            return None
        assert textures is not None
        nonblank = sum(not texture.blank for texture in textures)
        try:
            material = stage_simple_material(
                node,
                state_object.draw.material,
                state_object.draw.layout,
                nonblank,
            )
            state = depth_primitive_effect_state(material.source_flags)
        except (ValueError, StageRuntimeRangeError) as error:
            self._skip(f"solid@{_node_label(node)}", str(error))
            return None
        key = stage_draw_key(node)
        pass_index = self._effect_pass(material, key)
        if pass_index is None:
            return None
        sort_position = _matrix16(node.world)
        view = np.asarray(camera.get("view", _IDENTITY), dtype=np.float32)
        projection = np.asarray(
            _field(
                camera,
                "projection",
                np.eye(4, dtype=np.float32),
            ),
            dtype=np.float32,
        )
        depth = stage_model_depth(
            sort_position,
            view,
            projection,
            float(state_object.draw.sort_distance_offset),
        )
        light_group = self._light_group(node)
        shadow_key = self._shadow_key(
            shadows,
            light_group,
            receiver=bool(material.feature_word96 & 8),
        )
        return StageDrawPacket(
            label=f"solid@{_node_label(node)}",
            category="ribbon",
            binding_key=(
                f"stage.ribbon:{material.material_key[0]:x}:"
                f"{material.material_key[1]}:{material.context.hex()}"
            ),
            node=node,
            scene=node.scene,
            role=role,
            pass_index=pass_index,
            key=key,
            depth=depth,
            state=state,
            mirror_state=mirror_device_state(state) if mirror else None,
            camera=camera,
            viewport=self._viewport_region(
                evaluated=evaluated,
                node=node,
                camera=camera,
                scopes=scopes,
                width=width,
                height=height,
            ),
            textures=textures,
            material=material,
            uv_transforms=None,
            payload=StageMeshPayload(
                kind=_node_type(node),
                vertices=state_object.vertices.copy(),
                words=state_object.words.copy(),
                normal_vertices=None,
                normal_words=None,
                world=(
                    _matrix16(_field(state_object, "draw_world"))
                    if _field(state_object, "draw_world") is not None
                    else _IDENTITY.copy()
                ),
                draw=state_object.draw,
                sort_position=sort_position,
            ),
            requires_depth_snapshot=int(material.environment_index) == 1,
            requires_color_snapshot=int(material.environment_index) in {2, 3},
            capture_alpha=capture_alpha,
            mirror=mirror,
            light_group=light_group,
            shadow_receiver=shadow_key is not None,
            shadow_key=shadow_key,
            reflection_key=None,
        )

    def _compile_particle(
        self,
        *,
        request: StageFrameRequest,
        node: Any,
        evaluated: StageEvaluatedScene,
        role: str,
        camera: Mapping[str, Any],
        scopes: Mapping[Any, dict[str, Any]] | None,
        width: int,
        height: int,
        shadows: Sequence[StageShadowPassPlan],
        capture_alpha: bool,
        mirror: bool,
    ) -> StageDrawPacket | None:
        if not stage_particle_drawable(node):
            return None
        particle: StageParticle | None = stage_particle(node)
        if particle is None:
            return None
        camera_error = particle_camera_error(camera)
        if camera_error is not None:
            self._skip("particles", camera_error)
            return None
        maximum = int(
            getattr(
                getattr(node.scene, "options", None),
                "maximum_particles",
                10000,
            )
        )
        try:
            start, count, ring, shader_time = particle_draw_range(
                particle.program,
                particle.state.time,
                maximum,
            )
        except (ValueError, StageRuntimeRangeError) as error:
            self._skip(f"particle@{_node_label(node)}", str(error))
            return None
        if count == 0:
            return None
        binding = particle.draw.binding
        offset = (
            float(particle.texture.offset[0]),
            float(particle.texture.offset[1]),
        )
        if binding.resource_index == BLANK_TEXTURE:
            texture = StageTextureRequirement(
                unit=0,
                blank=True,
                sampler=binding.sampler,
                sampler_kind="effect",
                offset=offset,
            )
        else:
            texture_id = request.resources.pack.texture(
                role,
                int(binding.resource_index),
            )
            if texture_id is None:
                self._skip(
                    f"particle@{_node_label(node)}",
                    f"texture resource {binding.resource_index} is not an image",
                )
                return None
            image = request.resources.textures.get(texture_id)
            if image is None:
                self._skip(
                    f"particle@{_node_label(node)}",
                    f"texture resource {binding.resource_index} is not loaded",
                )
                return None
            texture = StageTextureRequirement(
                unit=0,
                name=texture_id,
                texture_key=texture_id,
                texture=image,
                sampler=binding.sampler,
                sampler_kind="effect",
                offset=offset,
            )
        try:
            state = depth_particle_effect_state(particle.draw.source_flags)
            parameters = stage_particle_frame_parameters(
                particle,
                shader_time,
                stage_particle_color(node),
            )
            pass_index = particle_pass(
                particle.draw.feature_word144,
                stage_draw_key(node),
            )
        except (ValueError, StageRuntimeRangeError) as error:
            self._skip(f"particle@{_node_label(node)}", str(error))
            return None
        key = stage_draw_key(node)
        view = np.asarray(camera.get("view", _IDENTITY), dtype=np.float32)
        projection = np.asarray(
            _field(camera, "projection", np.eye(4, dtype=np.float32)),
            dtype=np.float32,
        )
        depth = stage_model_depth(
            _matrix16(particle.state.matrix),
            view,
            projection,
            -float(node.record.priority),
        )
        births_source = particle.state.births
        births = (
            None
            if births_source is None
            else tuple(
                float(value) for value in births_source[start * 7 : (start + count) * 7]
            )
        )
        light_group = self._light_group(node)
        shadow_key = self._shadow_key(shadows, light_group, receiver=True)
        return StageDrawPacket(
            label=f"particle@{_node_label(node)}",
            category="particle",
            binding_key=(
                f"stage.particle:{particle.draw.source_flags:x}:"
                f"{particle.draw.feature_word144:x}"
            ),
            node=node,
            scene=node.scene,
            role=role,
            pass_index=pass_index,
            key=key,
            depth=depth,
            state=state,
            mirror_state=mirror_device_state(state) if mirror else None,
            camera=camera,
            viewport=self._viewport_region(
                evaluated=evaluated,
                node=node,
                camera=camera,
                scopes=scopes,
                width=width,
                height=height,
            ),
            textures=(texture,),
            material=particle.draw,
            uv_transforms=None,
            payload=StageParticlePayload(
                program=particle.program,
                draw=particle.draw,
                parameters=tuple(float(value) for value in parameters),
                world_matrix=tuple(float(value) for value in particle.state.matrix),
                state_matrix=tuple(float(value) for value in particle.state.matrix),
                births=births,
                start=int(start),
                count=int(count),
                ring=int(ring),
                shader_time=float(shader_time),
            ),
            requires_depth_snapshot=particle.draw.soft_edge_distance is not None,
            requires_color_snapshot=particle.draw.refraction_mode is not None,
            capture_alpha=capture_alpha,
            mirror=mirror,
            light_group=light_group,
            shadow_receiver=shadow_key is not None,
            shadow_key=shadow_key,
        )

    def _star_billboard_data(
        self,
        node: Any,
        state: StarParticleState,
        selected_camera: Mapping[str, Any],
    ) -> tuple[np.ndarray, np.ndarray]:
        settings = state.settings
        words = settings.w
        view = _transpose16(selected_camera.get("view", _IDENTITY))
        placement = view
        local = int(words.i[40]) != 0 and int(words.i[17]) < 2 and int(words.i[12]) != 6
        if local:
            placement = _multiply_affine16(view, _matrix16(node.world))
        inverse = np.zeros(16, dtype=np.float32)
        inverse_affine(view, inverse)
        data = star_particle_draw_data(
            state,
            np.eye(4, dtype=np.float32).reshape(-1)
            if int(words.i[40]) == 0
            else placement,
        )
        raw_words = data.view(np.uint32)
        normals = (
            np.asarray((-1.0, 1.0, float(words.f[20])), dtype=np.float32)
            if int(words.i[19]) == 6
            else None
        )
        if normals is not None:
            _normalize3(normals)
        stride = 18 if normals is not None else 15
        instances = np.zeros((data.size // 11) * stride, dtype=np.float32)
        at = 0
        for offset in range(0, data.size, 11):
            packed = int(raw_words[offset + 3])
            half_x = f32(float(data[offset + 4]) * 0.5)
            half_y = f32(float(data[offset + 5]) * 0.5)
            a = bb = half_x
            c = d = half_y
            angle = int(data.view(np.int32)[offset + 10])
            sine = cosine = 0.0
            if angle != 0:
                sine, cosine = sin_cos_code(angle)
                sine, cosine = f32(sine), f32(cosine)
                d = f32(f32(cosine * half_y) - f32(sine * half_x))
                c = f32(f32(sine * half_x) + f32(cosine * half_y))
                bb = f32(f32(cosine * half_x) - f32(sine * half_y))
                a = f32(f32(cosine * half_x) + f32(sine * half_y))
            x = float(data[offset])
            y = float(data[offset + 1])
            z = float(data[offset + 2])
            vx = f32(
                f32(
                    f32(
                        f32(f32(y * placement[4]) + f32(x * placement[0]))
                        + f32(z * placement[8])
                    )
                    + placement[12]
                )
            )
            vy = f32(
                f32(
                    f32(
                        f32(f32(x * placement[1]) + f32(y * placement[5]))
                        + f32(z * placement[9])
                    )
                    + placement[13]
                )
            )
            vz = f32(
                f32(
                    f32(
                        f32(f32(y * placement[6]) + f32(x * placement[2]))
                        + f32(z * placement[10])
                    )
                    + placement[14]
                )
            )
            instances[at] = vx
            instances[at + 1] = vy
            instances[at + 2] = vz
            instances[at + 3 : at + 7] = _star_color_channels(packed)
            instances[at + 7 : at + 11] = (a, bb, c, d)
            instances[at + 11 : at + 15] = data[offset + 6 : offset + 10]
            if normals is not None:
                nx, ny = float(normals[0]), float(normals[1])
                if angle != 0:
                    nx = f32(f32(normals[0] * cosine) - f32(normals[1] * sine))
                    ny = f32(f32(normals[1] * cosine) + f32(normals[0] * sine))
                instances[at + 15 : at + 18] = (
                    nx,
                    ny,
                    float(normals[2]),
                )
            at += stride
        return instances, inverse

    def _compile_star_particle(
        self,
        *,
        request: StageFrameRequest,
        node: Any,
        evaluated: StageEvaluatedScene,
        role: str,
        camera: Mapping[str, Any],
        scopes: Mapping[Any, dict[str, Any]] | None,
        width: int,
        height: int,
        shadows: Sequence[StageShadowPassPlan],
        capture_alpha: bool,
        mirror: bool,
    ) -> StageDrawPacket | None:
        if not star_particle_drawable(node):
            return None
        particle = star_particle_state(node)
        if particle is None or particle.live_head < 0:
            return None
        camera_error = particle_camera_error(camera)
        if camera_error is not None:
            self._skip("particles", camera_error)
            return None
        binding = stage_texture_binding(node, 0)
        if binding is None or binding.resource_index == BLANK_TEXTURE:
            self._skip(
                f"particle@{_node_label(node)}",
                "particle without a selected texture",
            )
            return None
        texture_id = request.resources.pack.texture(
            role,
            int(binding.resource_index),
        )
        if texture_id is None:
            self._skip(
                f"particle@{_node_label(node)}",
                f"texture resource {binding.resource_index} is not an image",
            )
            return None
        image = request.resources.textures.get(texture_id)
        if image is None:
            self._skip(
                f"particle@{_node_label(node)}",
                f"texture resource {binding.resource_index} is not loaded",
            )
            return None
        texture_element = nth_element(node, 300, 0)
        offset = (
            (
                float(texture_element.offset[0]),
                float(texture_element.offset[1]),
            )
            if isinstance(texture_element, TextureElement)
            else (0.0, 0.0)
        )
        words = particle.settings.w
        point_mode = int(words.i[19]) == 7
        layout = 16 if point_mode else 10 if int(words.i[19]) == 6 else 4
        try:
            simple = stage_simple_draw(
                node,
                0,
                False,
                layout,
                1,
            )
            material = stage_simple_material(
                node,
                simple.material,
                layout,
                1,
            )
            state = depth_primitive_effect_state(material.source_flags)
        except (ValueError, StageRuntimeRangeError) as error:
            self._skip(f"particle@{_node_label(node)}", str(error))
            return None
        key = stage_draw_key(node)
        pass_index = self._effect_pass(material, key)
        if pass_index is None:
            return None
        selected_camera = (
            scopes[node] if scopes is not None and node in scopes else camera
        )
        view = _transpose16(selected_camera.get("view", _IDENTITY))
        local = int(words.i[40]) != 0 and int(words.i[17]) < 2 and int(words.i[12]) != 6
        if point_mode:
            placement = view
            if local:
                placement = _multiply_affine16(view, _matrix16(node.world))
            data = star_particle_draw_data(
                particle,
                np.eye(4, dtype=np.float32).reshape(-1)
                if int(words.i[40]) == 0
                else placement,
            )
            raw_words = data.view(np.uint32)
            count = data.size // 5
            positions = np.zeros(count * 3, dtype=np.float32)
            colors = np.zeros(count * 4, dtype=np.float32)
            for index in range(count):
                positions[index * 3 : index * 3 + 3] = data[index * 5 : index * 5 + 3]
                packed = int(raw_words[index * 5 + 3])
                colors[index * 4 : index * 4 + 4] = _star_color_channels(packed)
            payload = StageStarParticlePayload(
                mode="points",
                draw_data=data.copy(),
                instances=None,
                positions=positions,
                colors=colors,
                world_matrix=tuple(
                    float(value)
                    for value in (_matrix16(node.world) if local else _IDENTITY)
                ),
                point_size=float(words.f[32]),
                normal=None,
            )
        else:
            data = star_particle_draw_data(
                particle,
                np.eye(4, dtype=np.float32).reshape(-1)
                if int(words.i[40]) == 0
                else (
                    _multiply_affine16(view, _matrix16(node.world)) if local else view
                ),
            )
            instances, inverse = self._star_billboard_data(
                node,
                particle,
                selected_camera,
            )
            payload = StageStarParticlePayload(
                mode="billboard",
                draw_data=data.copy(),
                instances=instances,
                positions=None,
                colors=None,
                world_matrix=tuple(float(value) for value in inverse),
                point_size=0.0,
                normal=(
                    (-1.0, 1.0, float(words.f[20])) if int(words.i[19]) == 6 else None
                ),
            )
        view_camera = np.asarray(
            camera.get("view", _IDENTITY),
            dtype=np.float32,
        )
        projection = np.asarray(
            _field(camera, "projection", np.eye(4, dtype=np.float32)),
            dtype=np.float32,
        )
        depth = stage_model_depth(
            _matrix16(node.world),
            view_camera,
            projection,
            -float(node.record.priority),
        )
        light_group = self._light_group(node)
        shadow_key = self._shadow_key(
            shadows,
            light_group,
            receiver=bool(material.feature_word96 & 8),
        )
        return StageDrawPacket(
            label=f"particle@{_node_label(node)}",
            category="star",
            binding_key=(
                f"stage.star:{payload.mode}:{material.material_key[0]:x}:"
                f"{material.context.hex()}"
            ),
            node=node,
            scene=node.scene,
            role=role,
            pass_index=pass_index,
            key=key,
            depth=depth,
            state=state,
            mirror_state=mirror_device_state(state) if mirror else None,
            camera=camera,
            viewport=self._viewport_region(
                evaluated=evaluated,
                node=node,
                camera=camera,
                scopes=scopes,
                width=width,
                height=height,
            ),
            textures=(
                StageTextureRequirement(
                    unit=0,
                    name=texture_id,
                    texture_key=texture_id,
                    texture=image,
                    sampler=binding.sampler,
                    sampler_kind="effect",
                    offset=offset,
                ),
            ),
            material=material,
            uv_transforms=None,
            payload=payload,
            requires_depth_snapshot=int(material.environment_index) == 1,
            requires_color_snapshot=int(material.environment_index) in {2, 3},
            capture_alpha=capture_alpha,
            mirror=mirror,
            light_group=light_group,
            shadow_receiver=shadow_key is not None,
            shadow_key=shadow_key,
        )

    # ------------------------------------------------------------------
    # Stage model / instanced model packets

    def _model_label(self, model: Any, shape: Any) -> str:
        return f"{model.name}/{shape.name}@{shape.ref}"

    def _model_shape_worlds(
        self,
        model: Any,
        pose: Mapping[str, Any] | None,
    ) -> tuple[list[np.ndarray], list[bool], dict[int, int]]:
        rest = rest_pose(model)
        worlds = (
            [np.asarray(value, dtype=np.float32) for value in pose["worlds"]]
            if pose is not None
            else rest
        )
        active = (
            [bool(value) for value in pose["active"]]
            if pose is not None
            else [True] * len(worlds)
        )
        provider_nodes = stage_provider_nodes(model)
        by_ref = {
            int(model.nodes[index].ref): at for at, index in enumerate(provider_nodes)
        }
        return worlds, active, by_ref

    def _model_static_sort_world(
        self,
        model: Any,
        shape: Any,
        skin: StageShapeSkin | None,
        by_ref: Mapping[int, int],
        rest_worlds: Sequence[np.ndarray],
    ) -> np.ndarray:
        ref = shape.node_refs[0] if shape.node_refs else -1
        at = by_ref.get(ref)
        if at is None:
            raise ValueError(f"Stage model {model.name}: unknown shape node {ref}")
        world = rest_worlds[at]
        if skin is not None:
            world = skin_mesh_world(skin, list(rest_worlds), world)
        return _rows_to_columns(world)

    def _transform_sphere(
        self,
        sphere: Any,
        world: np.ndarray,
    ) -> np.ndarray:
        x, y, z, radius = (
            float(sphere[0]),
            float(sphere[1]),
            float(sphere[2]),
            float(sphere[3]),
        )
        return np.asarray(
            (
                f32(
                    f32(f32(f32(world[4] * y) + f32(world[0] * x)) + f32(world[8] * z))
                    + world[12]
                ),
                f32(
                    f32(f32(f32(world[5] * y) + f32(world[1] * x)) + f32(world[9] * z))
                    + world[13]
                ),
                f32(
                    f32(f32(f32(world[6] * y) + f32(world[2] * x)) + f32(world[10] * z))
                    + world[14]
                ),
                radius,
            ),
            dtype=np.float32,
        )

    def _blended_device_state(
        self,
        base: DeviceStateSet,
        blend: StageBlend,
    ) -> DeviceStateSet:
        values = list(base.values)
        values[BLEND] = blend.enable
        values[SRC_BLEND] = blend.source
        values[DST_BLEND] = blend.destination
        values[BLEND_OP] = blend.operation
        values[SEPARATE_ALPHA] = 0
        values[SRC_BLEND_ALPHA] = 1
        values[DST_BLEND_ALPHA] = 1
        values[BLEND_OP_ALPHA] = 1
        values[ALPHA_TEST] = blend.alpha_test
        values[DEPTH_TEST] = blend.depth_test
        values[DEPTH_WRITE] = blend.depth_write
        return DeviceStateSet(tuple(values))

    def _shape_has_semantic(
        self,
        shape: Any,
        semantic: int,
        index: int = 0,
        type_code: int | None = None,
    ) -> bool:
        for element in shape.layout:
            if (
                int(_field(element, "semantic", -1)) == semantic
                and int(_field(element, "index", -1)) == index
                and (type_code is None or int(_field(element, "type", -1)) == type_code)
            ):
                return True
        return False

    def _model_material(
        self,
        request: StageFrameRequest,
        shape: Any,
    ) -> StageMaterial:
        material = stage_material(shape)
        normal_format: str | None = None
        if material.normal_map is not None:
            slot = material.normal_map.slot
            if slot >= len(shape.textures):
                raise StageMaterialError("normal map texture slot")
            texture_id = _field(shape.textures[slot], "id")
            meta = getattr(request.resources.pack.meta, "textures", {})
            metadata = meta.get(texture_id) if isinstance(meta, Mapping) else None
            normal_format = _field(metadata, "format")
            if normal_format == "DXT5":
                material = replace(
                    material,
                    normal_map=replace(
                        material.normal_map,
                        compressed=True,
                    ),
                )
        if material.blend_maps:
            if material.normal_map is None:
                raise StageMaterialError("Blend normal texture format")
            if not material.normal_map.compressed and normal_format != "DXT1":
                raise StageMaterialError("Blend normal texture format")
        return material

    def _model_textures(
        self,
        request: StageFrameRequest,
        node: Any,
        shape: Any,
        material: StageMaterial,
        state: StageModelState,
        role: str,
    ) -> tuple[tuple[StageTextureRequirement, ...] | None, str | None]:
        routes: list[tuple[int, int, bool]] = []
        for unit, layer in enumerate(material.layers):
            routes.append((unit, int(layer.slot), False))
        if material.environment is not None:
            routes.append(
                (
                    2,
                    int(material.environment.slot),
                    material.environment.kind == "cube",
                )
            )
        if material.specular_map is not None:
            routes.append((3, int(material.specular_map.slot), False))
        if material.normal_map is not None:
            routes.append((4, int(material.normal_map.slot), False))
        if material.incandescence_map is not None:
            routes.append((5, int(material.incandescence_map.slot), False))
        if material.blend_maps:
            for index, blend_map in enumerate(material.blend_maps):
                routes.append(
                    (
                        BLEND_TEXTURE_UNITS[index],
                        int(blend_map.slot),
                        False,
                    )
                )
        result: list[StageTextureRequirement] = []
        cube_textures = request.resources.cube_textures
        textures = request.resources.textures
        for unit, slot, cube in routes:
            if slot < 0 or slot >= len(shape.textures):
                return None, f"texture slot {slot} is missing"
            descriptor = shape.textures[slot]
            name = _field(descriptor, "name", "")
            unit_name = (
                str(name)[len("__HndToSvo__") :]
                if str(name).startswith("__HndToSvo__")
                else str(name)
            )
            texture_id = _field(descriptor, "id")
            image = textures.get(texture_id) if isinstance(texture_id, str) else None
            if image is None:
                return None, f"texture {unit_name} is not loaded"
            try:
                is_cube = image in cube_textures
            except TypeError:
                is_cube = False
            if is_cube != cube:
                return None, (f"texture {unit_name} has the wrong surface type")
            sampler = _field(descriptor, "sampler")
            if sampler is None or (
                isinstance(sampler, Mapping) and "unsupported" in sampler
            ):
                reason = (
                    _field(sampler, "unsupported") if sampler is not None else "missing"
                )
                return None, f"sampler {reason}"
            mag_filter = _field(
                sampler,
                "magFilter",
                _field(sampler, "mag_filter"),
            )
            if mag_filter is None:
                image_fields = _field(descriptor, "image", {})
                if not (
                    isinstance(_field(image_fields, "_fullName"), str)
                    and _field(image_fields, "_fullName")
                    and isinstance(
                        _field(image_fields, "_chunkFileName"),
                        str,
                    )
                    and _field(image_fields, "_chunkFileName")
                ):
                    return None, (
                        "inherited magnification requires backing image identity"
                    )
            selected_key = texture_id
            selected_image = image
            swapped = False
            for swap in state.texture_swaps:
                if str(_field(swap, "name", "")) != unit_name:
                    continue
                ordinal = int(_field(swap, "ordinal", -1))
                swapped_id = request.resources.pack.texture(role, ordinal)
                swapped_image = (
                    textures.get(swapped_id) if swapped_id is not None else None
                )
                if swapped_id is None or swapped_image is None:
                    return None, f"swapped texture {ordinal} is not loaded"
                try:
                    swapped_cube = swapped_image in cube_textures
                except TypeError:
                    swapped_cube = False
                if swapped_cube != cube:
                    return None, (
                        f"swapped texture {ordinal} has the wrong surface type"
                    )
                selected_key = swapped_id
                selected_image = swapped_image
                swapped = True
            result.append(
                StageTextureRequirement(
                    unit=unit,
                    slot=slot,
                    name=unit_name,
                    texture_key=selected_key,
                    texture=selected_image,
                    sampler=sampler,
                    sampler_kind="model",
                    swapped=swapped,
                    cube=cube,
                )
            )
        return tuple(result), None

    def _instance_motion_packet(
        self,
        node: Any,
        state: StageModelState,
        model: Any,
        shape: Any,
        skin: StageShapeSkin,
        group: Mapping[str, Any],
        sources: Sequence[bytes],
    ) -> tuple[StageInstanceMotionPacket | None, str | None]:
        if not (
            any(
                int(_field(element, "semantic", -1)) == 1
                and int(_field(element, "type", -1)) == 8
                for element in shape.layout
            )
        ) or (
            any(int(_field(element, "semantic", -1)) == 2 for element in shape.layout)
            and not any(
                int(_field(element, "semantic", -1)) == 2
                and int(_field(element, "type", -1)) == 8
                for element in shape.layout
            )
        ):
            return None, "instanced skin layout is not supported"
        layout = instance_bone_layout(model)
        if layout.mapping_for(shape) is None:
            return None, "instanced skin layout is not supported"
        if len(layout.bones) > 4095:
            return None, "instanced bone layout is not supported"
        cache_key = (
            id(model),
            tuple(id(source) for source in sources),
        )
        cached = self._instance_motion_cache.get(cache_key)
        if not isinstance(cached, StageInstanceMotionPacket):
            provider = None
            from .stage_model import create_stage_model_provider

            provider = create_stage_model_provider(model)
            samples = []
            try:
                for source in sources:
                    frames = stage_animation(source).cvu.frame_count + 1
                    samples.append(
                        build_instance_motion_samples(
                            model,
                            source,
                            layout,
                            frames,
                            provider,
                        )
                    )
                packed = pack_instance_motion(samples)
            except (StageModelError, ValueError) as error:
                return None, str(error)
            cached = StageInstanceMotionPacket(
                width=int(packed["width"]),
                height=int(packed["height"]),
                bones=len(layout.bones),
                pixels=np.asarray(packed["pixels"], dtype=np.uint16).copy(),
                clips=tuple(
                    StageInstanceMotionClip(
                        source=source,
                        offset=int(offset),
                        frames=int(sample.frames),
                    )
                    for source, offset, sample in zip(
                        sources,
                        packed["offsets"],
                        samples,
                        strict=True,
                    )
                ),
                selected_source=None,
                selected_frame=0.0,
                previous_source=None,
                previous_frame=0.0,
                weight=1.0,
            )
            self._instance_motion_cache[cache_key] = cached
        animation = state.instance_animation
        if animation is None:
            return cached, None
        resolve = getattr(
            getattr(node.scene, "options", None),
            "animation",
            None,
        )
        if resolve is None:
            return None, "Stage animation resolver is missing"
        current = resolve(animation.get("ordinal"))
        if current is None or not any(clip.source is current for clip in cached.clips):
            return None, "Stage animation: missing shared instance clip"
        previous = None
        previous_ordinal = animation.get("previous_ordinal")
        if previous_ordinal is not None:
            previous = resolve(previous_ordinal)
            if previous is None or not any(
                clip.source is previous for clip in cached.clips
            ):
                return None, "Stage animation: missing shared instance clip"
        return (
            replace(
                cached,
                selected_source=current,
                selected_frame=float(animation.get("frame", 0.0)),
                previous_source=previous,
                previous_frame=float(animation.get("previous_frame", 0.0)),
                weight=float(animation.get("weight", 1.0)),
            ),
            None,
        )

    def _compile_model_node(
        self,
        *,
        request: StageFrameRequest,
        node: Any,
        evaluated: StageEvaluatedScene,
        role: str,
        camera: Mapping[str, Any],
        scopes: Mapping[Any, dict[str, Any]] | None,
        pass_scene: Any,
        shadows: Sequence[StageShadowPassPlan],
        reflections: Sequence[StageReflectionPassPlan],
        rims: Sequence[StageRimRequest],
        width: int,
        height: int,
        mirror: bool,
        capture_alpha: bool,
        shadow_only: bool,
        cull_view_projection: Any | None,
        depth_projection: Any | None,
        lighting: Mapping[str, Any],
    ) -> list[StageDrawPacket]:
        state = stage_model_state(node)
        if state is None or not stage_model_live(node):
            return []
        if state.material_uv_error:
            self._skip(f"model node {_node_label(node)}", state.material_uv_error)
            return []
        if state.material_uv is not None and (
            list(state.material_uv.get("resources", ())) != list(state.resources)
        ):
            self._skip(
                f"model node {_node_label(node)}",
                "UV animation: stale model resources",
            )
            return []
        if state.blend_error:
            self._skip(f"model node {_node_label(node)}", state.blend_error)
            return []
        group = state.instance_group if node.record.type == INSTANCED_TYPE else None
        animation_state = state.instance_animation
        if animation_state is not None and (
            group is None or not bool(group.get("ready", False))
        ):
            self._skip(
                f"model node {_node_label(node)}",
                "Stage animation: shared instance group is not ready",
            )
            return []
        sources = (
            tuple(group.get("sources", ()))
            if group is not None and animation_state is not None
            else ()
        )
        node_role = _scene_role(node.scene)
        model_draws: list[StageDrawPacket] = []
        draw_index = 0
        first_entry = 0
        for ordinal in state.resources:
            try:
                model = request.resources.pack.model(node_role, int(ordinal))
            except (AttributeError, ValueError) as error:
                self._skip(f"model node {_node_label(node)}", str(error))
                continue
            if model is None:
                self._skip(
                    f"model node {_node_label(node)}",
                    f"Stage model resource {ordinal} is not a model",
                )
                continue
            pose = None
            pose_error: str | None = None
            try:
                pose = stage_model_pose(node, model)
            except StageRuntimeRangeError as error:
                pose_error = str(error)
            try:
                worlds, active, by_ref = self._model_shape_worlds(model, pose)
                rest_worlds = rest_pose(model)
            except (ValueError, StageModelError, KeyError) as error:
                self._skip(
                    self._model_label(model, model.shapes[0])
                    if model.shapes
                    else f"model@{_node_label(node)}",
                    str(error),
                )
                continue
            for shape in model.shapes:
                shape_index = draw_index
                draw_index += 1
                label = self._model_label(model, shape)
                instance_uv_feature: bool | None = None
                if (
                    node.record.type == INSTANCED_TYPE
                    and group is not None
                    and int(group.get("flags", 0)) & 0x20
                ):
                    features = group.get("uv_features")
                    if features is not None and shape_index < len(features):
                        instance_uv_feature = bool(features[shape_index])
                    else:
                        self._skip(label, "UV animation: missing instance UV feature")
                        continue
                try:
                    skin = stage_shape_skin(model, shape)
                    material = self._model_material(request, shape)
                except (StageMaterialError, StageModelError, ValueError) as error:
                    self._skip(label, str(error))
                    continue
                if skin is not None:
                    if len(shape.node_refs) != 1:
                        self._skip(label, "skinned draw requires one model node")
                        continue
                    if group is None and len(skin.bones) > 64:
                        self._skip(label, f"{len(skin.bones)} bones")
                        continue
                    if group is not None and len(skin.bones) > 4095:
                        self._skip(label, "instanced bone layout is not supported")
                        continue
                recorded = shape.render_state
                if not recorded or (
                    isinstance(recorded, Mapping) and "unsupported" in recorded
                ):
                    reason = (
                        _field(recorded, "unsupported")
                        if recorded is not None
                        else "missing"
                    )
                    self._skip(label, f"device state {reason}")
                    continue
                try:
                    commands = _field(recorded, "commands")
                    if not isinstance(commands, Sequence):
                        raise ValueError("render state commands are missing")
                    state_set = compile_device_state(
                        ((int(command[0]), int(command[1])) for command in commands),
                        label,
                    )
                    if state.blend is not None:
                        state_set = self._blended_device_state(
                            state_set,
                            state.blend,
                        )
                except (TypeError, ValueError, IndexError) as error:
                    self._skip(label, str(error))
                    continue
                textures, reason = self._model_textures(
                    request,
                    node,
                    shape,
                    material,
                    state,
                    node_role,
                )
                if reason is not None:
                    self._skip(label, reason)
                    continue
                assert textures is not None
                if shadow_only and not material.shadow_caster:
                    continue
                if pose_error is not None:
                    self._skip(label, pose_error)
                    continue
                instance_motion: StageInstanceMotionPacket | None = None
                if group is not None and sources:
                    if skin is None:
                        self._skip(
                            label,
                            "instanced skin layout is not supported",
                        )
                        continue
                    instance_motion, motion_error = self._instance_motion_packet(
                        node,
                        state,
                        model,
                        shape,
                        skin,
                        group,
                        sources,
                    )
                    if motion_error is not None:
                        self._skip(label, motion_error)
                        continue
                if material.vertex_shake:
                    owner = node.parent
                    while owner is not None and _node_type(owner) != INSTANCED_TYPE:
                        owner = owner.parent
                    has_colors = self._shape_has_semantic(shape, 10, 0)
                    instance_owner = (
                        node.record.type == INSTANCED_TYPE
                        and group is not None
                        and group.get("model") is model
                        and has_colors
                    )
                    shared_owner = not instance_owner and (
                        node.record.type != MODEL_TYPE
                        or node.record.settings is None
                        or int(node.scene.graph.u32(node.record.settings)) != 0
                    )
                    if owner is not None or shared_owner:
                        self._skip(
                            label,
                            "Stage material: feature seaVertexShake with "
                            "unverified model ownership",
                        )
                        continue
                key = 0x8580 if group is not None else stage_draw_key(node)
                fill = self._word_int(
                    _field(
                        getattr(shape, "state", {}),
                        "_fillType",
                        0,
                    )
                )
                flags = (
                    stage_blend_sort_flags(state.blend)
                    if state.blend is not None
                    else (0, 0x40, 0x60)[min(max(fill, 0), 2)]
                )
                pass_index = stage_mesh_pass(flags, 0, key)
                if pass_index is None:
                    self._skip(label, "no default pass")
                    continue
                sort_offset = self._sort_offset(shape)
                try:
                    source_center = _word_float(
                        shape.fields,
                        "_boundingBoxCenter",
                        3,
                    )
                    source_size = _word_float(
                        shape.fields,
                        "_boundingBoxSize",
                        3,
                    )
                    source_sphere = _word_float(
                        shape.fields,
                        "_boundingSphere",
                        4,
                    )
                    if group is not None:
                        sort_world = self._model_static_sort_world(
                            model,
                            shape,
                            skin,
                            by_ref,
                            rest_worlds,
                        )
                    else:
                        sort_world = _IDENTITY.copy()
                except (ValueError, StageModelError, KeyError) as error:
                    self._skip(label, str(error))
                    continue
                planes: Sequence[Sequence[float]] | None = None
                if not group:
                    try:
                        cull_matrix = (
                            cull_view_projection
                            if cull_view_projection is not None
                            else _field(
                                camera,
                                "cull_view_projection",
                                _field(
                                    camera,
                                    "view_projection",
                                    _field(
                                        camera,
                                        "viewProjection",
                                        _field(
                                            camera,
                                            "projection",
                                            _IDENTITY,
                                        ),
                                    ),
                                ),
                            )
                        )
                        planes = shadow_frustum_planes(
                            np.asarray(
                                cull_matrix,
                                dtype=np.float32,
                            )
                        )
                    except (TypeError, ValueError):
                        planes = None
                model_uv = (
                    state.material_uv if node.record.type != INSTANCED_TYPE else None
                )
                palette: np.ndarray | None = None
                mesh_world: np.ndarray | None = None
                skin_bound_values = None
                if skin is not None:
                    skin_ref = shape.node_refs[0]
                    at = by_ref.get(skin_ref)
                    if at is None or not active[at]:
                        continue
                    try:
                        mesh_world = skin_mesh_world(
                            skin,
                            worlds,
                            worlds[at],
                        )
                        if instance_motion is None:
                            palette = np.zeros(64 * 12, dtype=np.float32)
                            skin_palette(
                                skin,
                                worlds,
                                mesh_world,
                                palette,
                            )
                        skin_bound_values = skin_bounds(
                            skin,
                            worlds,
                            mesh_world,
                            source_center,
                            source_size,
                        )
                    except (ValueError, StageModelError) as error:
                        self._skip(label, str(error))
                        continue
                joint_refs = shape.node_refs
                for ref in joint_refs:
                    at = by_ref.get(int(ref))
                    if at is None or not active[at]:
                        continue
                    if instance_motion is not None:
                        world = _matrix16(node.world)
                    elif mesh_world is not None:
                        world = _multiply_affine16(
                            _matrix16(node.world),
                            _rows_to_columns(mesh_world),
                        )
                    else:
                        world = _multiply_affine16(
                            _matrix16(node.world),
                            _rows_to_columns(worlds[at]),
                        )
                    if group is not None:
                        current_sort_world = sort_world
                    else:
                        current_sort_world = world
                    center = (
                        skin_bound_values.center
                        if skin_bound_values is not None
                        else source_center
                    )
                    size = (
                        skin_bound_values.size
                        if skin_bound_values is not None
                        else source_size
                    )
                    sphere_local = (
                        skin_bound_values.sphere
                        if skin_bound_values is not None
                        else source_sphere
                    )
                    sphere = self._transform_sphere(
                        sphere_local,
                        current_sort_world,
                    )
                    if planes is not None and not group:
                        cull_world = np.zeros(16, dtype=np.float32)
                        cull_world[:12] = _affine_rows(world)
                        box = shadow_cull_box(
                            center,
                            size,
                            cull_world,
                            1.0,
                        )
                        if box[15] > 1.1920928955078125e-7 and not shadow_box_visible(
                            box,
                            planes,
                        ):
                            continue
                    projection = np.asarray(
                        depth_projection
                        if depth_projection is not None
                        else _field(
                            camera,
                            "projection",
                            np.eye(4, dtype=np.float32),
                        ),
                        dtype=np.float32,
                    )
                    depth = stage_model_depth(
                        current_sort_world,
                        np.asarray(
                            camera.get("view", _IDENTITY),
                            dtype=np.float32,
                        ),
                        projection,
                        sort_offset,
                    )
                    instance_uv = (
                        cast(
                            tuple[float, float, float, float],
                            (
                                float(state.instance_uv[0]),
                                float(state.instance_uv[1]),
                                float(state.instance_uv[2]),
                                float(state.instance_uv[3]),
                            ),
                        )
                        if instance_uv_feature and state.instance_uv is not None
                        else None
                    )
                    uv_animation = (
                        None
                        if instance_uv is not None
                        else (
                            {
                                "state": model_uv["cells"],
                                "draw": shape_index,
                            }
                            if model_uv is not None
                            else None
                        )
                    )
                    uv_mask = (
                        material.uv_offset_mask
                        if instance_uv_feature is None
                        else int(instance_uv_feature)
                    )
                    try:
                        static_uv = stage_uv_transforms(material, None)
                        uv_transforms = stage_uv_transforms(
                            material,
                            None if instance_uv is not None else state.uv_offsets,
                            uv_animation,
                            uv_mask,
                        )
                    except (StageMaterialError, ValueError) as error:
                        self._skip(label, str(error))
                        continue
                    light_group = self._light_group(node)
                    shadow_key = self._shadow_key(
                        shadows,
                        light_group,
                        receiver=material.shadow_receiver,
                    )
                    reflection_key = self._reflection_key(
                        reflections,
                        light_group,
                        enabled=(
                            not mirror
                            and material.environment is not None
                            and material.reflection_override
                        ),
                    )
                    annotation = f"{model.name}/{shape.name}@{shape.ref}"
                    model_draws.append(
                        StageDrawPacket(
                            label=annotation,
                            category=("instanced" if group is not None else "model"),
                            binding_key=(
                                f"stage.model:{node_role}:{shape.ref}:"
                                f"{'instance' if group is not None else 'rigid'}"
                            ),
                            node=node,
                            scene=node.scene,
                            role=node_role,
                            pass_index=pass_index,
                            key=key,
                            depth=depth,
                            state=state_set,
                            mirror_state=(
                                mirror_device_state(state_set) if mirror else None
                            ),
                            camera=camera,
                            viewport=self._viewport_region(
                                evaluated=evaluated,
                                node=node,
                                camera=camera,
                                scopes=scopes if node.scene is pass_scene else None,
                                width=width,
                                height=height,
                            ),
                            textures=textures,
                            material=material,
                            uv_transforms=self._uv_snapshot(uv_transforms),
                            payload=StageModelPayload(
                                model=model,
                                shape=shape,
                                shape_index=shape_index,
                                world=world,
                                sort_world=current_sort_world,
                                palette=palette,
                                sphere=sphere,
                                box_center=np.asarray(center, dtype=np.float32),
                                box_size=np.asarray(size, dtype=np.float32),
                                material=material,
                                static_uv=self._uv_snapshot(static_uv),
                                uv_transforms=self._uv_snapshot(uv_transforms),
                                uv_offsets=(
                                    tuple(float(value) for value in state.uv_offsets)
                                    if state.uv_offsets is not None
                                    else None
                                ),
                                uv_mask=uv_mask,
                                instance_uv=instance_uv,
                                instance_uv_feature=instance_uv_feature,
                                instance=group is not None,
                                instance_group_key=(
                                    f"instance:{group.get('flags', 0)}:"
                                    f"{group.get('order', 0)}:{id(group)}"
                                    if group is not None
                                    else None
                                ),
                                instance_group_flags=int(
                                    group.get("flags", 0) if group is not None else 0
                                ),
                                instance_group_order=int(
                                    group.get("order", 0) if group is not None else 0
                                ),
                                instance_group_model=(
                                    group.get("model") if group is not None else None
                                ),
                                instance_animation=instance_motion,
                                skin=skin,
                                influences=skin.influences if skin is not None else 0,
                                diffuse=state.diffuse,
                                specular=state.specular,
                                vertices=shape.vertices,
                                indices=np.asarray(
                                    shape.indices,
                                    dtype=np.uint32,
                                ).copy(),
                                stride=int(shape.stride),
                                layout=tuple(shape.layout),
                                primitive_type=int(shape.primitive_type),
                                polygon_number=int(shape.polygon_number),
                            ),
                            capture_alpha=capture_alpha,
                            mirror=mirror,
                            light_group=light_group,
                            shadow_receiver=shadow_key is not None,
                            shadow_key=shadow_key,
                            reflection_key=reflection_key,
                            rim_mask_key=self._rim_mask_key(
                                node,
                                material,
                                light_group,
                                lighting,
                                rims,
                            ),
                        )
                    )
        if state.material_uv is not None:
            cells = state.material_uv["cells"]
            if draw_index != len(cells.values):
                self._skip(
                    f"model node {_node_label(node)}",
                    "UV animation: draw count changed",
                )
                del model_draws[first_entry:]
        return model_draws

    # ------------------------------------------------------------------
    # Post filters, target declarations, and small pure helpers

    def _compile_post(
        self,
        request: StageFrameRequest,
        width: int,
        height: int,
    ) -> StagePostExecutionPlan:
        ordered = sorted(
            request.post.filters,
            key=lambda item: int(_field(item, "pass", 0)),
        )
        camera = request.cameras.base_camera
        environment = _field(camera, "environment", {}) or {}
        eye = _field(environment, "eye", _field(camera, "position", (0.0, 0.0, 0.0)))
        target = _field(environment, "target", (0.0, 0.0, 0.0))
        projection = np.asarray(
            _field(camera, "projection", _IDENTITY),
            dtype=np.float32,
        )
        filters: list[StagePostFilterPlan] = []
        for filter_value in ordered:
            kind = str(_field(filter_value, "kind", ""))
            pass_index = int(_field(filter_value, "pass", 0))
            if kind == "color2":
                color2 = filter_value["color2"]
                filters.append(
                    StageColor2PostPlan(
                        pass_index=pass_index,
                        color_saturation=cast(
                            tuple[float, float, float, float],
                            tuple(float(value) for value in color2["color_saturation"]),
                        ),
                        brightness_contrast_gamma_power=cast(
                            tuple[float, float, float, float],
                            tuple(
                                float(value)
                                for value in color2["brightness_contrast_gamma_power"]
                            ),
                        ),
                    )
                )
            elif kind == "bloom":
                bloom = filter_value["bloom"]
                glow_width = max(
                    1,
                    math.floor(width * _GLOW_HEIGHT / height + 0.5),
                )
                filters.append(
                    StageBloomPostPlan(
                        pass_index=pass_index,
                        glow_width=glow_width,
                        glow_height=_GLOW_HEIGHT,
                        glow=bool(_field(bloom, "glow", False)),
                        stars=tuple(_field(bloom, "stars", ()) or ()),
                        range_value=float(_field(bloom, "range", 0.0)),
                        intensity=float(_field(bloom, "intensity", 0.0)),
                        attenuation=float(_field(bloom, "attenuation", 0.0)),
                        star_rotation=float(_field(bloom, "star_rotation", 45.0)),
                        star_range=float(_field(bloom, "star_range", 0.0)),
                        star_intensity=float(_field(bloom, "star_intensity", 0.0)),
                        star_length=float(_field(bloom, "star_length", 0.0)),
                        star_attenuation=float(_field(bloom, "star_attenuation", 0.0)),
                        shift=cast(
                            tuple[float, float, float],
                            tuple(
                                float(value)
                                for value in _field(
                                    bloom,
                                    "shift",
                                    (0.0, 0.0, 0.0),
                                )
                            ),
                        ),
                        star_shift=cast(
                            tuple[float, float, float],
                            tuple(
                                float(value)
                                for value in _field(
                                    bloom,
                                    "star_shift",
                                    (0.0, 0.0, 0.0),
                                )
                            ),
                        ),
                        draws=tuple(
                            build_bloom_plan(
                                bloom,
                                glow_width,
                                _GLOW_HEIGHT,
                            )
                        ),
                    )
                )
            elif kind == "bloom2":
                bloom2 = filter_value["bloom2"]
                filters.append(
                    StageBloom2PostPlan(
                        pass_index=pass_index,
                        tone_mode=int(_field(bloom2, "tone_mode", 0)),
                        blue_shift=bool(_field(bloom2, "blue_shift", False)),
                        star_count=int(_field(bloom2, "star_count", 0)),
                        stars=tuple(_field(bloom2, "stars", ()) or ()),
                        star_rotation=float(_field(bloom2, "star_rotation", 0.0)),
                        star_length=float(_field(bloom2, "star_length", 0.0)),
                        star_retina_ratio=float(
                            _field(bloom2, "star_retina_ratio", 0.0)
                        ),
                        star_range=float(_field(bloom2, "star_range", 0.0)),
                        star_intensity=float(_field(bloom2, "star_intensity", 0.0)),
                        star_offset=float(_field(bloom2, "star_offset", 0.0)),
                        star_shift=cast(
                            tuple[float, float, float],
                            tuple(
                                float(value)
                                for value in _field(
                                    bloom2,
                                    "star_shift",
                                    (0.0, 0.0, 0.0),
                                )
                            ),
                        ),
                        bloom_retina_ratio=float(
                            _field(bloom2, "bloom_retina_ratio", 0.0)
                        ),
                        bloom_range=float(_field(bloom2, "bloom_range", 0.0)),
                        bloom_level_range=float(
                            _field(bloom2, "bloom_level_range", 0.0)
                        ),
                        bloom_intensity=float(_field(bloom2, "bloom_intensity", 0.0)),
                        bloom_offset=float(_field(bloom2, "bloom_offset", 0.0)),
                        bloom_shift=cast(
                            tuple[float, float, float],
                            tuple(
                                float(value)
                                for value in _field(
                                    bloom2,
                                    "bloom_shift",
                                    (0.0, 0.0, 0.0),
                                )
                            ),
                        ),
                        tone_retina_ratio=float(
                            _field(bloom2, "tone_retina_ratio", 0.0)
                        ),
                        tone_retina_speed=float(
                            _field(bloom2, "tone_retina_speed", 0.0)
                        ),
                        tone_middle_gray=float(_field(bloom2, "tone_middle_gray", 0.0)),
                        shoulder_strength=float(
                            _field(bloom2, "shoulder_strength", 0.0)
                        ),
                        linear_strength=float(_field(bloom2, "linear_strength", 0.0)),
                        linear_angle=float(_field(bloom2, "linear_angle", 0.0)),
                        toe_strength=float(_field(bloom2, "toe_strength", 0.0)),
                        toe_numerator=float(_field(bloom2, "toe_numerator", 0.0)),
                        toe_denominator=float(_field(bloom2, "toe_denominator", 0.0)),
                        white_point=float(_field(bloom2, "white_point", 0.0)),
                        plan=build_bloom2_plan(
                            bloom2,
                            width,
                            height,
                        ),
                    )
                )
            elif kind == "mlaa":
                mlaa = filter_value["mlaa"]
                distance = int(_field(mlaa, "distance", 17))
                filters.append(
                    StageMlaaPostPlan(
                        pass_index=pass_index,
                        distance=distance,
                        threshold=float(_field(mlaa, "threshold", 0.0)),
                        area=build_mlaa_area(distance),
                    )
                )
            elif kind == "fxaa3":
                fxaa = filter_value["fxaa3"]
                filters.append(
                    StageFxaa3PostPlan(
                        pass_index=pass_index,
                        repeat=bool(_field(fxaa, "repeat", False)),
                    )
                )
            elif kind == "dof":
                dof = filter_value["dof"]
                divisor = int(_field(dof, "divisor", 2))
                raw_values = _field(dof, "values", (0.0,) * 6)
                if len(raw_values) != 6:
                    raise ValueError(
                        "Stage depth-of-field values must have six entries"
                    )
                values = cast(
                    tuple[
                        float,
                        float,
                        float,
                        float,
                        float,
                        float,
                    ],
                    tuple(float(value) for value in raw_values),
                )
                target_size = dof_target_size(width, height, divisor)
                uniforms = dof_uniforms(dof, eye, target)
                near_coefficient, far_coefficient = dof_depth_coefficients(
                    projection.tolist()
                )
                filters.append(
                    StageDofPostPlan(
                        pass_index=pass_index,
                        divisor=divisor,
                        values=values,
                        target_width=int(target_size["width"]),
                        target_height=int(target_size["height"]),
                        steps=tuple(DOF_STEPS),
                        near_and_far=cast(
                            tuple[float, float, float, float],
                            tuple(float(value) for value in uniforms.near_and_far),
                        ),
                        far_and_sky=cast(
                            tuple[float, float, float, float],
                            tuple(float(value) for value in uniforms.far_and_sky),
                        ),
                        near_coefficient=float(near_coefficient),
                        far_coefficient=float(far_coefficient),
                        autofocus=bool(_field(dof, "autofocus", False)),
                        focus_no_blur=bool(_field(dof, "focus_no_blur", False)),
                    )
                )
            else:
                raise ValueError(f"Stage post filter kind {kind} is not supported")
        order: list[StagePostOrderStep] = [
            StagePostOrderStep("begin"),
            StagePostOrderStep("draw_base_back"),
        ]
        if any(isinstance(item, StageDofPostPlan) for item in filters):
            order.append(StagePostOrderStep("snapshot_depth"))
        for index in range(len(filters)):
            order.append(StagePostOrderStep("filter", index))
        order.extend(
            (
                StagePostOrderStep("draw_base_front"),
                StagePostOrderStep("resolve"),
                StagePostOrderStep("draw_field"),
            )
        )
        return StagePostExecutionPlan(
            width=width,
            height=height,
            tick=int(request.post.tick),
            reset=bool(request.post.reset),
            filters=tuple(filters),
            order=tuple(order),
        )

    def _compile_targets(
        self,
        request: StageFrameRequest,
        base: StageRenderPassPlan,
        field: StageRenderPassPlan,
        shadows: Sequence[StageShadowPassPlan],
        reflections: Sequence[StageReflectionPassPlan],
        rims: Sequence[StageRimPassPlan],
        post: StagePostExecutionPlan,
        width: int,
        height: int,
    ) -> StageTargetPlan:
        targets: list[StageTargetRequest] = []
        for reflection in reflections:
            targets.append(reflection.target)
        for rim in rims:
            targets.extend((rim.depth_target, rim.target))
        for shadow in shadows:
            for cascade in shadow.cascades:
                targets.append(cascade.target)
            if shadow.cascades and int(shadow.settings.softness) >= 3:
                cascade = shadow.cascades[0]
                targets.append(
                    StageTargetRequest(
                        kind="shadow.moments",
                        key=f"shadow.{shadow.key}.moments",
                        width=cascade.target.width,
                        height=cascade.target.height,
                        format=(
                            "rg32f" if int(shadow.settings.softness) == 3 else "r32f"
                        ),
                        layers=3,
                    )
                )
        glow_width = max(
            1,
            math.floor(width * _GLOW_HEIGHT / height + 0.5),
        )
        targets.extend(
            (
                StageTargetRequest(
                    kind="post.scene",
                    key="post.scene",
                    width=width,
                    height=height,
                    format="rgba16f",
                    with_depth=True,
                ),
                StageTargetRequest(
                    kind="post.aux",
                    key="post.aux",
                    width=width,
                    height=height,
                    format="rgba16f",
                    with_depth=True,
                ),
                StageTargetRequest(
                    kind="post.glow",
                    key="post.glow",
                    width=glow_width,
                    height=_GLOW_HEIGHT,
                    format="rgba16f",
                ),
                StageTargetRequest(
                    kind="post.dof-copy",
                    key="post.dof-copy",
                    width=width,
                    height=height,
                    format="rgba16f",
                ),
                StageTargetRequest(
                    kind="post.depth-snapshot",
                    key="post.depth-snapshot",
                    width=width,
                    height=height,
                    format="depth24",
                    with_depth=True,
                ),
            )
        )
        snapshot_draws = (
            *base.draws,
            *field.draws,
            *(draw for pass_ in reflections for draw in pass_.draws),
            *(draw for pass_ in rims for draw in pass_.draws),
        )
        needs_depth = any(draw.requires_depth_snapshot for draw in snapshot_draws)
        needs_color = any(draw.requires_color_snapshot for draw in snapshot_draws)
        targets.extend(
            (
                StageTargetRequest(
                    kind="scene.depth-snapshot",
                    key="scene.depth-snapshot",
                    width=width,
                    height=height,
                    format="depth24",
                    with_depth=True,
                ),
                StageTargetRequest(
                    kind="scene.color-snapshot",
                    key="scene.color-snapshot",
                    width=width,
                    height=height,
                    format="rgba8",
                ),
            )
        )
        return StageTargetPlan(
            targets=tuple(targets),
            needs_scene_depth_snapshot=needs_depth,
            needs_scene_color_snapshot=needs_color,
        )

    def _word_int(self, value: Any) -> int:
        raw = _field(value, "u32", value)
        if type(raw) is int:
            return raw & 0xFFFFFFFF
        return int(raw)

    def _sort_offset(self, shape: Any) -> float:
        raw = shape.fields.get("_sortDistanceOffset")
        words = _field(raw, "words", (0,))
        return _pack_float(self._word_int(words[0]))

    def _uv_snapshot(self, transforms: StageUvTransforms) -> StageUvTransformPacket:
        def vector(value: Sequence[float]) -> tuple[float, float, float, float]:
            return (
                float(value[0]),
                float(value[1]),
                float(value[2]),
                float(value[3]),
            )

        return StageUvTransformPacket(
            layers=tuple(vector(layer) for layer in transforms.layers),
            specular=vector(transforms.specular),
            normal=vector(transforms.normal),
            incandescence=vector(transforms.incandescence),
            blend=(
                tuple(
                    vector(transforms.blend[index : index + 4])
                    for index in range(
                        0,
                        len(transforms.blend),
                        4,
                    )
                )
                if transforms.blend is not None
                else None
            ),
        )

    def _light_group(self, node: Any) -> int:
        return int(stage_light_scope(node).group)

    def _shadow_key(
        self,
        shadows: Sequence[StageShadowPassPlan],
        group: int,
        *,
        receiver: bool,
    ) -> str | None:
        if not receiver:
            return None
        for shadow in shadows:
            mask = int(shadow.shadow.get("mask", 0))
            if light_reaches_group(mask, group):
                return shadow.key
        return None

    def _reflection_key(
        self,
        reflections: Sequence[StageReflectionPassPlan],
        group: int,
        *,
        enabled: bool,
    ) -> str | None:
        if not enabled:
            return None
        for reflection in reversed(reflections):
            mask = int(reflection.reflection.get("mask", 0))
            if light_reaches_group(mask, group):
                return reflection.key
        return None

    def _rim_mask_key(
        self,
        node: Any,
        material: StageMaterial,
        group: int,
        lighting: Mapping[str, Any],
        rims: Sequence[StageRimRequest],
    ) -> str | None:
        if (
            material.rim_rate == 0.0
            or not material.has_normals
            or material.lighting == "constant"
        ):
            return None
        keys = {rim.key for rim in rims}
        for light in lighting.get("lights", ()):
            if _field(light, "kind") != "rim":
                continue
            if not light_reaches_group(int(_field(light, "mask", 0)), group):
                continue
            if (
                int(_field(light, "mode", 0)) != 0
                and int(_field(light, "rim_mask", 0)) == 3
            ):
                key = _field(light, "depth_key")
                return str(key) if key is not None and str(key) in keys else None
        return None


def build_stage_frame_plan(
    request: StageFrameRequest,
    *,
    shadow_cameras: dict[str, StageShadowCameras] | None = None,
) -> StageFrameExecutionPlan:
    """纯数据入口：不要求 executor，也不创建任何 GL 对象。"""

    return _StagePlanBuilder(shadow_cameras).build(request)


compile_stage_frame = build_stage_frame_plan


class StageFrameCompiler:
    """生产 ``StageFrameCompiler`` 的纯规划层与 executor 适配器。

    本类不依赖 GL。构造时可注入语义层的 ``StageFrameExecutor``；未注入时仍可
    使用 :meth:`plan_frame` 检查完整计划。默认 uploader/factory 由语义层在同一
    模块追加，避免纯数据层私自创建 shader 资源。
    """

    def __init__(self, executor: StageFrameExecutor | None = None) -> None:
        self.executor = executor
        self._shadow_cameras: dict[str, StageShadowCameras] = {}
        self._builder = _StagePlanBuilder(self._shadow_cameras)
        self._disposed = False
        self._bound = False

    @property
    def ready(self) -> bool:
        return self.executor is not None

    def bind_context(
        self,
        *,
        context: Any,
        framebuffer: Any,
        gpu_gl: Any,
        device_state: Any,
        sampler_cache: Any,
        width: int,
        height: int,
    ) -> None:
        if self._disposed:
            raise RuntimeError("Stage frame compiler 已关闭")
        if self.executor is None:
            raise RuntimeError("Stage frame compiler 缺少 GL executor")
        self.executor.bind_context(
            context=context,
            framebuffer=framebuffer,
            gpu_gl=gpu_gl,
            device_state=device_state,
            sampler_cache=sampler_cache,
            width=int(width),
            height=int(height),
        )
        self._bound = True

    def plan_frame(self, request: StageFrameRequest) -> StageFrameExecutionPlan:
        """只编译本帧数据；可用于无 GPU 预检与语义层测试。"""

        if self._disposed:
            raise RuntimeError("Stage frame compiler 已关闭")
        return self._builder.build(request)

    def compile_frame(
        self,
        request: StageFrameRequest,
    ) -> StageFrameResult | StageGpuFrame:
        if self._disposed:
            raise RuntimeError("Stage frame compiler 已关闭")
        executor = self.executor
        if executor is None:
            raise RuntimeError("Stage frame compiler 缺少 GL executor")
        plan = self._builder.build(request)
        result = executor.execute(plan)
        if isinstance(result, StageFrameResult):
            skipped = dict(plan.diagnostics.skipped)
            skipped.update(result.skipped)
            return StageFrameResult(frame=result.frame, skipped=skipped)
        if isinstance(result, StageGpuFrame):
            return StageFrameResult(
                frame=result,
                skipped=dict(plan.diagnostics.skipped),
            )
        raise TypeError(
            "StageFrameExecutor.execute 必须返回 StageFrameResult 或 StageGpuFrame"
        )

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        try:
            if self.executor is not None:
                self.executor.dispose()
        finally:
            self._bound = False
            self._shadow_cameras.clear()


def _upload_stage_resources(context: Any) -> Any:
    """生产 uploader：上传 texture pack，并建立绑定同一 GL 的帧编译器。"""
    from .stage_gpu_service import StageUploadedPresentation
    from .stage_gpu_texture import (
        upload_stage_texture_pack,
        create_native_stage_texture_gl,
    )
    from .stage_gpu_executor import StageGlExecutor

    textures = upload_stage_texture_pack(
        create_native_stage_texture_gl(),
        context.textures,
    )
    try:
        executor = StageGlExecutor(
            context.pack,
            textures.textures,
            textures.cube_textures,
        )
        compiler = StageFrameCompiler(executor)
    except BaseException:
        textures.dispose()
        raise
    context.cleanup.push(textures.dispose)
    context.cleanup.push(compiler.dispose)
    return StageUploadedPresentation(
        stage_compiler=compiler,
        uploaded_textures=textures.textures,
        cube_textures=textures.cube_textures,
    )


def create_stage_resource_uploader() -> Any:
    """``stage_gpu_service`` 延迟发现的生产 Stage 资源上传工厂。"""
    return _upload_stage_resources


__all__ = [
    "StageBloom2PostPlan",
    "StageBloomPostPlan",
    "StageColor2PostPlan",
    "StageDofPostPlan",
    "StageDrawBinding",
    "StageDrawPacket",
    "StageFrameCompiler",
    "StageFrameDiagnostics",
    "StageFrameExecutionPlan",
    "StageFrameExecutor",
    "StageFxaa3PostPlan",
    "StageInstanceBatchPayload",
    "StageInstanceMember",
    "StageInstanceMotionClip",
    "StageInstanceMotionPacket",
    "StageMeshPayload",
    "StageMlaaPostPlan",
    "StageModelPayload",
    "StagePostExecutionPlan",
    "StagePostFilterPlan",
    "StagePostOrderStep",
    "StagePrimitive2DPayload",
    "StagePrimitive2DState",
    "StageReflectionPassPlan",
    "StageRenderPassPlan",
    "StageRimFilterPlan",
    "StageRimPassPlan",
    "StageShadowCascadeRequest",
    "StageShadowPassPlan",
    "StageStarParticlePayload",
    "StageTargetPlan",
    "StageTargetRequest",
    "StageTextureRequirement",
    "StageUvTransformPacket",
    "build_stage_frame_plan",
    "compile_stage_frame",
    "create_stage_resource_uploader",
]
