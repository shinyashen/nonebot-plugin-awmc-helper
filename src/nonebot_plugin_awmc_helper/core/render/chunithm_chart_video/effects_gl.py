# ruff: noqa: E501

"""AFB effect packet 的 ModernGL 执行与材质状态。

对应上游 ``effects/render.ts``、``effects/shaders.ts``、``effects/renderState.ts``
与 ``effects/passes.ts``。本模块只消费 ``EffectRuntime`` 已生成的
``PrimitivePacket`` / ``ParticlePacket``；world、顶点、粒子 birth ring 与动画参数
均不再重新推导。

逐项来源：

* ``particle_tangent_rings``：``effects/eval/random.ts::particleTangentRings``；
* ``_primitive_vertices``：``effects/publish.ts::primitive``；
* ``_primitive_shaders`` / ``_PARTICLE_*``：``effects/shaders.ts::effectShaders``；
* ``_sampler``：``effects/publish.ts::samplerState`` 与 ``gpu/samplers.ts``；
* ``_PRIMITIVE_STATES`` / ``_PARTICLE_STATES`` / ``_apply_state``：
  ``effects/renderState.ts``；
* ``prepare`` / ``_order_effect_entries``：``effects/render.ts::prepare`` 与
  ``render/passOrder.ts``；
* ``_draw_primitive`` / ``_draw_particle``：``effects/render.ts::preparePrimitive``、
  ``prepareParticle`` 与 ``submit``。

实现上游公开 packet 的 layout 4/5/10、simple/billboard/particle、point/line/
triangle topology、parallel lights、fog、shadow、soft-edge 与 refraction。只有
上游 renderState/sampler/packet 合同本身拒绝的损坏或非法输入才显式失败。
"""

from __future__ import annotations

import io
import math
import ctypes
import struct
import hashlib
import ctypes.util
from typing import TYPE_CHECKING, Any, Protocol, TypeAlias
from dataclasses import dataclass
from collections.abc import Mapping, Callable, Iterable, Sequence
from typing_extensions import Self

import numpy as np
from PIL import Image

from .gl_sampler import apply_sampler_address_modes
from .field_camera import FieldCameraFrame
from .gpu_moderngl import ModernglGpuRuntime
from .gpu_samplers import SamplerCache, sampler_parameters
from .gpu_uniforms import resolve_uniforms
from .effects_decoder import EffectFormatError
from .effects_program import UnsupportedEffectProgram
from .effects_runtime import (
    EffectPacket,
    ParallelLight,
    ParticlePacket,
    BillboardPacket,
    PrimitivePacket,
    EffectSamplerState,
    EffectMaterialState,
)
from .gpu_device_state import (
    CULL,
    BLEND,
    BLEND_OP,
    ALPHA_REF,
    DST_BLEND,
    SRC_BLEND,
    ALPHA_FUNC,
    ALPHA_TEST,
    COLOR_MASK,
    DEPTH_BIAS,
    DEPTH_FUNC,
    DEPTH_TEST,
    BLEND_COLOR,
    DEPTH_WRITE,
    BLEND_OP_ALPHA,
    SEPARATE_ALPHA,
    DEVICE_UNIFORMS,
    DST_BLEND_ALPHA,
    SRC_BLEND_ALPHA,
    DeviceState,
    DeviceStateSet,
    mirror_device_state,
    compile_device_state,
    assert_device_uniforms,
)
from .effect_interpolation import EFFECT_COLOR
from .effects_render_state import (
    ADDITIVE_DESTINATION,
    particle_effect_state,
    primitive_effect_state,
    depth_particle_effect_state,
    depth_primitive_effect_state,
)

if TYPE_CHECKING:
    from .resources import EffectBundleSet

PARTICLE_REGISTER_COUNT = 59
PARTICLE_PARAMETER_COUNT = PARTICLE_REGISTER_COUNT * 4
MAX_EFFECT_TEXTURES = 3

# 上游 effects/render/passOrder.ts。effect packet 只可能提交到下列 pass。
_PASS_SORT_MODES = {
    4: 5,
    8: 3,
    12: 3,
    16: 6,
    24: 5,
}

_QUAD_INDICES = np.array([0, 1, 2, 1, 2, 3], dtype="u1")
_CORNER_ALPHA = np.array([0.0, 85.0 / 255.0, 170.0 / 255.0, 1.0], dtype="f4")

PngLevel: TypeAlias = bytes | Sequence[bytes]
TextureKey: TypeAlias = tuple[int, int]


def _gl_color_mask_function() -> Any | None:
    """ModernGL 的 Framebuffer.color_mask setter 不提交 glColorMask；按平台直调。"""
    try:
        library = ctypes.util.find_library("GL")
        if library is None and hasattr(ctypes, "WinDLL"):
            candidate = ctypes.WinDLL("opengl32")
        elif library:
            candidate = ctypes.CDLL(library)
        else:
            candidate = ctypes.CDLL(
                "/System/Library/Frameworks/OpenGL.framework/OpenGL"
            )
        function = candidate.glColorMask
    except (OSError, AttributeError):
        return None
    function.argtypes = [ctypes.c_uint8] * 4
    function.restype = None
    return function


_GL_COLOR_MASK = _gl_color_mask_function()


def _gl_depth_func_function() -> Any | None:
    try:
        library = ctypes.util.find_library("GL")
        if library is None and hasattr(ctypes, "WinDLL"):
            candidate = ctypes.WinDLL("opengl32")
        elif library:
            candidate = ctypes.CDLL(library)
        else:
            candidate = ctypes.CDLL(
                "/System/Library/Frameworks/OpenGL.framework/OpenGL"
            )
        function = candidate.glDepthFunc
    except (OSError, AttributeError):
        return None
    function.argtypes = [ctypes.c_uint32]
    function.restype = None
    return function


_GL_DEPTH_FUNC = _gl_depth_func_function()


class EffectDepthOrder(Protocol):
    """由主渲染器提供的上游排序深度接口。"""

    def primitive(
        self,
        sort_position: Sequence[float],
        offset: float,
    ) -> float: ...

    def model(
        self,
        joint_matrix_3x4: Sequence[float],
        offset: float,
    ) -> float: ...


@dataclass(frozen=True, slots=True)
class EffectGlFrame:
    """一帧 effect draw 所需的相机与排序环境。"""

    viewport: tuple[int, int]
    camera: FieldCameraFrame
    depth: EffectDepthOrder
    fog: "EffectFog | None" = None
    shadow: "EffectShadow | None" = None
    depth_uv_transform: tuple[float, float, float, float] = (1.0, 1.0, 0.0, 0.0)
    scene_mask: int = 1
    mirror: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.camera, FieldCameraFrame):
            raise TypeError("effect frame 必须使用已验证的 FieldCameraFrame")

    @property
    def row_major_view_projection(self) -> tuple[float, ...]:
        """直接复用场景 play camera，不允许 effect 另造 view-projection。"""
        return self.camera.row_major_view_projection

    @property
    def row_major_projection(self) -> tuple[float, ...]:
        return self.camera.row_major_projection

    @property
    def eye_position(self) -> tuple[float, float, float]:
        """直接复用同一 play camera 的 eye。"""
        return self.camera.eye

    @property
    def up_vector(self) -> tuple[float, float, float]:
        """billboard 粒子使用的相机 up。"""
        return self.camera.up


@dataclass(frozen=True, slots=True)
class EffectFog:
    """上游 ``EffectFrame.fog``。"""

    mode: int
    range: tuple[float, float, float, float]
    height: tuple[float, float, float, float]
    color: tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class EffectShadow:
    """上游 ``EffectShadow``；纹理对象由主渲染器提供。"""

    matrices: tuple[tuple[float, ...], ...]
    textures: tuple[Any, ...]
    color: tuple[float, float, float]
    moments: Any | None = None
    edge_hide: bool = False
    softness: int = 0


@dataclass(frozen=True, slots=True)
class EffectDrawContext:
    """单次 ``draw`` 提供的场景快照；缺省时使用主 renderer 已冻结的快照。"""

    depth: "EffectSnapshot | Any | None" = None
    color: "EffectSnapshot | Any | None" = None


@dataclass(frozen=True, slots=True)
class EffectSnapshot:
    """上游 ``{texture, sampler}`` 场景快照绑定。"""

    texture: Any
    sampler: Any | None = None


@dataclass(frozen=True, slots=True)
class EffectTexturePngAsset:
    """一个经 SHA、PNG 解码尺寸和 manifest 尺寸共同校验的共享 asset。"""

    asset_url: str
    sha256: str
    width: int
    height: int
    data: bytes


@dataclass(frozen=True, slots=True)
class EffectTexturePngSlot:
    """一个 ``(resource_id, resource_index)`` 槽及其有序 PNG mip 链。"""

    resource_id: int
    resource_index: int
    levels: tuple[EffectTexturePngAsset, ...]


@dataclass(frozen=True, slots=True)
class EffectTexturePngSet:
    """一次批量加载中实际需要的去重 asset、唯一 slot 与 image bundle。"""

    assets: tuple[EffectTexturePngAsset, ...]
    slots: tuple[EffectTexturePngSlot, ...]
    image_bundle_urls: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _EffectProgramKey:
    textures: int
    blend0: int
    blend1: int
    separate_uv: bool
    particle: bool = False
    billboard: bool = False
    points: bool = False
    soft_edge: bool = False
    refraction: bool = False
    uniform_color: bool = False
    parallel_lights: int = 0
    shadow: bool = False
    fog: bool = False


_PrimitiveProgramKey = _EffectProgramKey
EffectProgramKey = _EffectProgramKey


@dataclass(slots=True)
class EffectGlDraw:
    """已 prepare 的一条 effect draw；可加入场景统一 draw queue。"""

    source: EffectPacket
    frame: EffectGlFrame
    pass_index: int
    key: int
    depth: float
    _renderer: EffectGlRenderer
    _stamp: int
    requires_depth_snapshot: bool = False
    requires_color_snapshot: bool = False

    def draw(self, context: EffectDrawContext | None = None) -> int:
        if self._stamp != self._renderer._stamp:
            raise RuntimeError("已 prepare 的 effect draw 已失效")
        if isinstance(self.source, BillboardPacket):
            self._renderer._draw_billboard(self.source, self.frame, context)
        elif isinstance(self.source, PrimitivePacket):
            self._renderer._draw_primitive(self.source, self.frame, context)
        else:
            self._renderer._draw_particle(self.source, self.frame, context)
        return 1


def _f32(value: float) -> float:
    return float(np.float32(value))


def _imul(left: int, right: int) -> int:
    return (left * right) & 0xFFFFFFFF


def _sin_polynomial(value: float) -> float:
    square = value * value
    return (
        (
            (
                (square * 0.000002755731922398589 - 0.0001984126984126984) * square
                + 0.008333333333333333
            )
            * square
            - 0.1666666666666667
        )
        * square
        + 1.0
    ) * value


def _cos_polynomial(value: float) -> float:
    square = value * value
    return (
        (
            (square * 0.0000248015873015873 - 0.001388888888888889) * square
            + 0.04166666666666666
        )
        * square
        - 0.5
    ) * square + 1.0


def _turn_fraction(value: float) -> float:
    turns = value * 0.1591549430918953 + 0.125
    return turns - math.trunc(turns) - 0.125


def _sin_cos(angle: float) -> tuple[float, float]:
    """上游 eval/random.ts::sinCos，返回 float32 sine、cosine。"""
    cosine_turn = _turn_fraction(abs(angle))
    sine_turn = _turn_fraction(math.pi - angle if angle < 0 else angle)
    if cosine_turn >= 0.625:
        cosine = _sin_polynomial((cosine_turn - 0.75) * (2 * math.pi))
    elif cosine_turn >= 0.375:
        cosine = -_cos_polynomial((cosine_turn - 0.5) * (2 * math.pi))
    elif cosine_turn >= 0.125:
        cosine = -_sin_polynomial((cosine_turn - 0.25) * (2 * math.pi))
    else:
        cosine = _cos_polynomial(cosine_turn * (2 * math.pi))
    if sine_turn >= 0.625:
        sine = -_cos_polynomial((sine_turn - 0.75) * (2 * math.pi))
    elif sine_turn >= 0.375:
        sine = -_sin_polynomial((sine_turn - 0.5) * (2 * math.pi))
    elif sine_turn >= 0.125:
        sine = _cos_polynomial((sine_turn - 0.25) * (2 * math.pi))
    else:
        sine = _sin_polynomial(sine_turn * (2 * math.pi))
    return _f32(sine), _f32(cosine)


def _rotation_matrix(x: float, y: float, z: float) -> list[float]:
    matrix = [0.0] * 12
    matrix[0] = matrix[5] = matrix[10] = 1.0
    for axis, angle in enumerate((x, y, z)):
        sine, cosine = _sin_cos(angle)
        first = 1 if axis == 0 else 0
        second = 1 if axis == 2 else 2
        for row in range(3):
            a = matrix[row * 4 + first]
            b = matrix[row * 4 + second]
            if axis == 1:
                matrix[row * 4 + first] = _f32(_f32(b * -sine) + _f32(a * cosine))
                matrix[row * 4 + second] = _f32(_f32(a * sine) + _f32(b * cosine))
            else:
                matrix[row * 4 + first] = _f32(_f32(b * sine) + _f32(a * cosine))
                matrix[row * 4 + second] = _f32(_f32(a * -sine) + _f32(b * cosine))
    return matrix


def particle_tangent_rings(maximum_particles: int) -> tuple[np.ndarray, ...]:
    """生成与上游 ``particleTangentRings`` 相同的八个方向 ring。

    每个返回项的 shape 为 ``(2 * capacity, 4)``，最后一列为 birth token。GL
    上传时只截取 ``start:start+count``，与上游 published ring 的索引一致。
    """
    if maximum_particles <= 0:
        raise ValueError("maximum_particles 必须为正")
    words = np.zeros(624, dtype="u4")
    words[0] = 1
    for index in range(1, 624):
        previous = int(words[index - 1])
        words[index] = (
            index + _imul(1812433253, previous ^ (previous >> 30))
        ) & 0xFFFFFFFF
    cursor = 0

    def next_value() -> int:
        nonlocal cursor
        following = cursor + 1 if cursor < 623 else 0
        joined = (int(words[cursor]) & 0x80000000) | (
            int(words[following]) & 0x7FFFFFFF
        )
        remote = cursor - 227 if cursor >= 227 else cursor + 397
        value = (
            (joined >> 1)
            ^ (2567483615 if int(words[following]) & 1 else 0)
            ^ int(words[remote])
        ) & 0xFFFFFFFF
        words[cursor] = value
        cursor = following
        tempered = value ^ (value >> 11)
        tempered ^= (tempered & 4282013869) << 7
        tempered &= 0xFFFFFFFF
        tempered ^= (tempered & 4294958988) << 15
        tempered &= 0xFFFFFFFF
        tempered ^= tempered >> 18
        return (tempered & 0xFFFFFFFF) % 0xFFFF

    unit = _f32(0.000015259022)
    turn = _f32(0.00038350106)
    rings: list[np.ndarray] = []
    for shape in range(2):
        for small in range(2):
            for reverse in range(2):
                count = maximum_particles // 5 if small else maximum_particles
                ring = np.empty((count * 2, 4), dtype="f4")
                step = -1 if reverse else 1
                start = 2 * count if reverse else 0
                for index in range(count):
                    value = _f32(_f32(next_value()) * unit)
                    x = _f32(_f32(value + value) - 1.0)
                    value = _f32(_f32(next_value()) * unit)
                    y = _f32(_f32(value + value) - 1.0)
                    value = _f32(_f32(next_value()) * unit)
                    z = _f32(_f32(value + value) - 1.0)
                    if shape == 0:
                        ax = _f32(_f32(next_value()) * turn)
                        ay = _f32(_f32(next_value()) * turn)
                        az = _f32(_f32(next_value()) * turn)
                        matrix = _rotation_matrix(ax, ay, az)
                        rx = _f32(
                            _f32(_f32(matrix[1] * y) + _f32(matrix[0] * x))
                            + _f32(matrix[2] * z)
                        )
                        ry = _f32(
                            _f32(_f32(matrix[5] * y) + _f32(matrix[4] * x))
                            + _f32(matrix[6] * z)
                        )
                        rz = _f32(
                            _f32(_f32(matrix[9] * y) + _f32(matrix[8] * x))
                            + _f32(matrix[10] * z)
                        )
                        x, y, z = rx, ry, rz
                        length = _f32(
                            math.sqrt(
                                _f32(_f32(_f32(x * x) + _f32(y * y)) + _f32(z * z))
                            )
                        )
                        if length != 0:
                            inverse = _f32(1.0 / length)
                            x = _f32(x * inverse)
                            y = _f32(y * inverse)
                            z = _f32(z * inverse)
                        radius = _f32(_f32(next_value()) * unit)
                        x = _f32(x * radius)
                        y = _f32(y * radius)
                        z = _f32(z * radius)
                    first = start + step * index
                    second = start + step * (index + count)
                    ring[index] = (x, y, z, first)
                    ring[index + count] = (x, y, z, second)
                rings.append(ring)
    return tuple(rings)


def _primitive_attributes(
    packet: PrimitivePacket,
) -> tuple[
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray | None,
    np.ndarray | None,
]:
    draw = packet.draw
    if draw.layout not in {4, 5, 10}:
        raise UnsupportedEffectProgram(
            f"effect primitive layout {draw.layout} 尚未实现"
        )
    stride = 9 if draw.layout == 10 else 6
    if draw.vertex_count < 0 or len(packet.vertices) != draw.vertex_count * stride:
        raise UnsupportedEffectProgram("effect primitive 顶点流长度不匹配")
    positions = np.empty((draw.vertex_count, 3), dtype="f4")
    colors = np.empty((draw.vertex_count, 4), dtype="f4")
    uvs = np.empty((draw.vertex_count, 2), dtype="f4")
    normals = (
        np.empty((draw.vertex_count, 3), dtype="f4") if draw.layout == 10 else None
    )
    if packet.interpolated_positions is not None:
        if len(packet.interpolated_positions) != draw.vertex_count * 3:
            raise UnsupportedEffectProgram("插值后的 primitive position 长度不匹配")
        positions = np.asarray(
            packet.interpolated_positions,
            dtype="f4",
        ).reshape(draw.vertex_count, 3)
    if packet.interpolated_colors is not None:
        if len(packet.interpolated_colors) != draw.vertex_count * 4:
            raise UnsupportedEffectProgram("插值后的 primitive color 长度不匹配")
        colors = np.asarray(
            packet.interpolated_colors,
            dtype="f4",
        ).reshape(draw.vertex_count, 4)
    if normals is not None and packet.interpolated_normals is not None:
        if len(packet.interpolated_normals) != draw.vertex_count * 3:
            raise UnsupportedEffectProgram("插值后的 primitive normal 长度不匹配")
        normals = np.asarray(
            packet.interpolated_normals,
            dtype="f4",
        ).reshape(draw.vertex_count, 3)
    for index in range(draw.vertex_count):
        at = index * stride
        color_at = at + (6 if draw.layout == 10 else 3)
        if packet.interpolated_positions is None:
            positions[index] = packet.vertices[at : at + 3]
        if normals is not None and packet.interpolated_normals is None:
            normals[index] = packet.vertices[at + 3 : at + 6]
        if packet.interpolated_colors is None:
            packed = packet.vertices[color_at]
            word = (
                packed
                if isinstance(packed, int)
                else struct.unpack("<I", struct.pack("<f", packed))[0]
            )
            colors[index] = (
                EFFECT_COLOR[(word >> 16) & 255],
                EFFECT_COLOR[(word >> 8) & 255],
                EFFECT_COLOR[word & 255],
                EFFECT_COLOR[word >> 24],
            )
        uv_at = color_at + 1
        uvs[index] = packet.vertices[uv_at : uv_at + 2]
    secondary = None
    if draw.layout == 5:
        if len(packet.secondary_uv) != draw.vertex_count * 2:
            raise UnsupportedEffectProgram("第二纹理 UV 长度不匹配")
        secondary = np.asarray(packet.secondary_uv, dtype="f4").reshape(
            draw.vertex_count,
            2,
        )
    return positions, colors, uvs, secondary, normals


def _primitive_vertices(
    packet: PrimitivePacket,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray | None]:
    """兼容既有 effect oracle 的四列返回值；layout 10 normal 由 attributes 返回。"""
    positions, colors, uvs, secondary, _normals = _primitive_attributes(packet)
    return positions, colors, uvs, secondary


def _primitive_indices(packet: PrimitivePacket) -> np.ndarray | None:
    """返回显式索引或 triangle-strip 展开后的 u32 索引。"""
    if packet.indices is not None:
        values = tuple(packet.indices)
        if any(
            type(value) is not int or not 0 <= value < packet.draw.vertex_count
            for value in values
        ):
            raise ValueError("effect primitive index 必须是顶点范围内的整数")
        return np.asarray(values, dtype="u4")
    if not packet.draw.strip:
        return None
    indices: list[int] = []
    for index in range(max(0, packet.draw.vertex_count - 2)):
        if index % 2:
            indices.extend((index + 1, index, index + 2))
        else:
            indices.extend((index, index + 1, index + 2))
    return np.asarray(indices, dtype="u4")


def _parallel_lights(
    lights: Sequence[ParallelLight] | None,
    *,
    owner: str,
) -> tuple[np.ndarray, np.ndarray, int]:
    """把 0..3 个 parallel light 压成上游 shader 的定长数组。"""
    values = tuple(lights or ())
    if len(values) > 3:
        raise ValueError(f"{owner} accepts at most three parallel lights")
    directions = np.zeros((3, 3), dtype="f4")
    diffuse = np.zeros((3, 3), dtype="f4")
    for index, light in enumerate(values):
        direction = tuple(float(value) for value in light.direction)
        color = tuple(float(value) for value in light.diffuse)
        if len(direction) != 3 or len(color) != 3:
            raise ValueError(f"{owner} parallel light 必须各有 3 个分量")
        directions[index] = direction
        diffuse[index] = color
    return directions, diffuse, len(values)


def _billboard_instances(
    packet: BillboardPacket,
) -> tuple[np.ndarray, int, int]:
    """解析 billboard 的 15/18-float 实例布局，返回二维数组、stride 与 lights 数。"""
    _directions, _diffuse, lights = _parallel_lights(
        packet.normal_lights,
        owner="Effect billboard",
    )
    stride = 18 if packet.normal_lights is not None else 15
    if len(packet.instances) % stride:
        raise ValueError("Billboard instances disagree with their vertex layout")
    count = len(packet.instances) // stride
    instances = np.asarray(packet.instances, dtype="f4").reshape(count, stride)
    return instances, lights, stride


_MULTI_TEX_BLEND = """
vec4 multiTexBlend(vec4 src, vec4 dest, int mode) {
  if (mode == 2) return src;
  if (mode == 3) return mix(dest, src, src.a);
  if (mode == 4) return dest + src;
  if (mode == 5) return dest - src;
  if (mode == 6) return dest * src;
  if (mode == 7) return 1.0 - dest;
  if (mode == 9) return vec4(src.rgb, src.a + dest.a * 0.00001);
  if (mode == 10) return vec4(mix(dest.rgb, src.rgb, src.a), dest.a);
  if (mode == 11) return vec4(dest.rgb, src.r);
  if (mode == 12) return vec4(dest.rgb, dest.a * src.r);
  return dest;
}
"""

_SOFT_EDGE = """
vec4 effectSoftEdge(vec4 color, float targetDepth, float fragmentDistance, vec4 systemParam, vec4 fixedParam0) {
  float distance = systemParam.w / (targetDepth + systemParam.z);
  color.a *= clamp((distance - fragmentDistance) / fixedParam0.x, 0.0, 1.0);
  return color;
}
"""

_STAGE_FOG = """
float stageFogVisibility(int mode, vec4 range, vec4 height, float distance, float worldY, float rate){
  float value=mode==1?clamp((range.x-distance)*range.y,0.0,1.0):clamp((range.x-distance)*range.y+range.w,range.w,range.z);
  if(mode==3){
    float ratio=clamp((worldY-height.x)/(height.y-height.x),0.0,1.0);
    float heightFactor=ratio*ratio*(3.0-2.0*ratio);
    float heightDistance=clamp((height.z-distance)*height.w,0.0,1.0);
    value=clamp(value-(1.0-heightDistance)*heightFactor,0.0,1.0);
  }
  return mix(1.0,value,rate);
}
"""

_SHADOW_SAMPLE = """
uniform highp sampler2DArray shadowMomentImage;
uniform bool shadowMomentMode;
float shadowSample(sampler2DShadow image, vec4 projected, int layer){
  vec3 coord=projected.xyz/projected.w;
  vec2 size=vec2(textureSize(image,0));
  vec2 uv=(vec2(coord.x,1.0-coord.y)*(size-2.0)+1.0)/size;
  if(shadowMomentMode)return texture(shadowMomentImage,vec3(uv,float(layer))).r;
  return texture(image,vec3(uv,coord.z));
}
float shadowFilteredSample(sampler2DShadow image, vec4 projected, int mode, int layer){
  if(mode>=3){
    vec3 coord=projected.xyz/projected.w;
    vec2 size=vec2(textureSize(shadowMomentImage,0).xy);
    vec2 uv=(vec2(coord.x,1.0-coord.y)*(size-2.0)+1.0)/size;
    vec2 moments=texture(shadowMomentImage,vec3(uv,float(layer))).rg;
    if(mode==4)return clamp(exp(-projected.z*64.0)*moments.x,0.0,1.0);
    float depth=projected.z-0.001;
    float variance=moments.y-moments.x*moments.x;
    float delta=moments.x-depth;
    float probability=variance/(variance+delta*delta);
    return clamp(max(probability,float(depth<moments.x))-0.5,0.0,1.0)*2.0;
  }
  if(mode==0)return shadowSample(image,projected,layer);
  vec2 texel=1.0/(vec2(textureSize(image,0))-2.0);
  float shadow=0.0;
  if(mode==1){
    const vec2 offsets[5]=vec2[5](vec2(0.0),vec2(0.5,0.866),vec2(0.866,-0.5),vec2(-0.5,-0.866),vec2(-0.866,0.5));
    for(int i=0;i<5;i++)shadow+=shadowSample(image,projected+vec4(offsets[i]*texel*projected.w,0.0,0.0),layer);
    return shadow/5.0;
  }
  for(int y=0;y<4;y++)for(int x=0;x<4;x++)
    shadow+=shadowSample(image,projected+vec4((vec2(float(x),float(y))-1.5)*texel*projected.w,0.0,0.0),layer);
  return shadow/16.0;
}
"""

_SHADOW_CASCADE = """
float shadowCascade(sampler2DShadow image, vec4 projected, float nextShadow, bool edgeHide, int mode, int layer){
  vec2 edge=abs(projected.xy/projected.w*2.0-1.0);
  float rate=edgeHide?clamp(dot(pow(edge,vec2(4.0)),vec2(1.0)),0.0,1.0):step(1.0,edge.x+edge.y);
  return mix(shadowFilteredSample(image,projected,mode,layer),nextShadow,rate);
}
float shadowCascades(sampler2DShadow image0, sampler2DShadow image1, sampler2DShadow image2,
  mat4 matrix0, mat4 matrix1, mat4 matrix2, int count, bool edgeHide, int softness, vec3 position){
  vec4 world=vec4(position,1.0);
  float shadow=1.0;
  if(count>2)shadow=shadowFilteredSample(image2,matrix2*world,max(min(softness,2)-2,0),2);
  if(count>1)shadow=shadowCascade(image1,matrix1*world,shadow,edgeHide,max(min(softness,2)-1,0),1);
  if(count>0)shadow=shadowCascade(image0,matrix0*world,shadow,edgeHide,softness,0);
  return shadow;
}
"""

_SHADOW_FUNCTIONS = (
    """
uniform sampler2DShadow uShadowImage0;
uniform sampler2DShadow uShadowImage1;
uniform sampler2DShadow uShadowImage2;
uniform mat4 uShadowMatrix0;
uniform mat4 uShadowMatrix1;
uniform mat4 uShadowMatrix2;
uniform int uShadowCascadeCount;
uniform bool uShadowEdgeHide;
uniform int uShadowSoftness;
uniform vec3 uShadowColor;
"""
    + _SHADOW_SAMPLE
    + _SHADOW_CASCADE
    + """
float effectShadow() {
  return shadowCascades(uShadowImage0,uShadowImage1,uShadowImage2,
    uShadowMatrix0,uShadowMatrix1,uShadowMatrix2,uShadowCascadeCount,uShadowEdgeHide,uShadowSoftness,vWorldPosition);
}
"""
)


def _primitive_shaders(key: _PrimitiveProgramKey) -> tuple[str, str]:
    billboard = key.billboard
    layout_declarations = (
        "layout(location = 0) in vec3 aPosition;\n"
        "layout(location = 2) in vec2 aTexCoord;"
        if not billboard
        else "layout(location = 0) in vec3 aPosition;"
    )
    billboard_declarations = (
        "layout(location = 2) in vec4 aUvRect;\nlayout(location = 3) in vec4 aExtent;"
        if billboard
        else ""
    )
    uniforms = (
        "uniform vec4 uEffectColor;"
        if key.uniform_color
        else "layout(location = 1) in vec4 aColor;"
    )
    secondary_source = (
        "aTexCoord1" if key.separate_uv else "uv" if billboard else "aTexCoord"
    )
    lights_declaration = ""
    if key.parallel_lights:
        lights_declaration = f"""layout(location = 4) in vec3 aNormal;
uniform vec3 uParallelDirection[{key.parallel_lights}];
uniform vec3 uParallelDiffuse[{key.parallel_lights}];"""
    fog_vertex = ""
    if key.fog:
        fog_vertex = (
            "uniform vec3 uEyePosition;\n"
            "uniform int uFogMode;\n"
            "uniform vec4 uFogRange;\n"
            "uniform vec4 uFogHeight;\n"
            "out float vFogVisibility;\n" + _STAGE_FOG
        )
    separate_uv = "layout(location = 3) in vec2 aTexCoord1;" if key.separate_uv else ""
    point_size = "uniform float uPointSize;" if key.points else ""
    shadow_output_declaration = "out vec3 vWorldPosition;" if key.shadow else ""
    shadow_output_value = "vWorldPosition = position;" if key.shadow else ""
    point_size_value = "gl_PointSize = uPointSize;" if key.points else ""
    fog_output_value = ""
    if key.fog:
        fog_output_value = (
            "vFogVisibility = stageFogVisibility("
            "uFogMode, uFogRange, uFogHeight, "
            "length(position - uEyePosition), position.y, 1.0);"
        )
    geometry = """const int corners[6] = int[6](0, 1, 2, 2, 1, 3);
  int corner = corners[gl_VertexID];
  vec2 offsets[4] = vec2[4](vec2(-aExtent.x, aExtent.w), vec2(-aExtent.y, -aExtent.z),
    vec2(aExtent.y, aExtent.z), vec2(aExtent.x, -aExtent.w));
  vec3 localPosition = aPosition + vec3(offsets[corner], 0.0);
  vec3 position = (uWorld * vec4(localPosition, 1.0)).xyz;
  vec4 p = uViewProjection * vec4(position, 1.0);
  vec2 uv = vec2(corner < 2 ? aUvRect.x : aUvRect.z,
    (corner & 1) == 0 ? aUvRect.y : aUvRect.w);
  vColor = aColor;
  vUv = uv + uVertexParam0.zw;"""
    if not billboard:
        color_source = "uEffectColor" if key.uniform_color else "aColor"
        geometry = f"""vec4 p = uViewProjection * uWorld * vec4(aPosition, 1.0);
  vec3 position = (uWorld * vec4(aPosition, 1.0)).xyz;
  vColor = {color_source};
  vUv = aTexCoord + uVertexParam0.zw;"""
    light_source = ""
    if key.parallel_lights:
        corner_normal = (
            "vec3 cornerNormal = aNormal * vec3("
            "corner < 2 ? -1.0 : 1.0, "
            "(corner & 1) == 0 ? 1.0 : -1.0, 1.0);"
            if billboard
            else ""
        )
        normal_source = "cornerNormal" if billboard else "aNormal"
        light_source = f"""{corner_normal}
  vec3 normal = mat3(uWorld) * {normal_source};
  vec3 diffuse = vec3(0.0);
  for (int i = 0; i < {key.parallel_lights}; i++) {{
    float light = dot(normal, uParallelDirection[i]) * 0.5 + 0.5;
    diffuse += light * light * uParallelDiffuse[i];
  }}
  vColor.rgb *= diffuse;"""
    vertex = f"""#version 300 es
precision highp float;
{layout_declarations}
{billboard_declarations}
{fog_vertex}
{uniforms}
{separate_uv}
{lights_declaration}
uniform mat4 uWorld;
uniform mat4 uViewProjection;
{point_size}
uniform vec4 uVertexParam0;
uniform vec4 uVertexParam1;
uniform vec4 uScreenParam;
out vec4 vColor;
out vec2 vUv;
out vec2 vUv1;
out vec2 vUv2;
out vec4 vScreen;
{shadow_output_declaration}
void main() {{
  {geometry}
  {light_source}
  vUv1 = {secondary_source} + uVertexParam1.xy;
  {shadow_output_value}
  {fog_output_value}
  vUv2 = {secondary_source} + uVertexParam1.zw;
  gl_Position = vec4(p.xy, 2.0 * p.z - p.w, p.w);
  {point_size_value}
  vScreen = vec4(p.xy * vec2(0.5, -0.5) + 0.5 * p.w + 0.25 / uScreenParam.xy * p.w, p.zw);
}}
"""
    blend0 = key.blend0 if key.textures > 1 and key.blend0 else 0
    blend1 = key.blend1 if key.textures > 2 and key.blend1 else 0
    shadow_input = "in vec3 vWorldPosition;" if key.shadow else ""
    fog_input = "in float vFogVisibility;\nuniform vec3 uFogColor;" if key.fog else ""
    shadow_functions = _SHADOW_FUNCTIONS if key.shadow else ""
    texture_sample = (
        "texture(uTexture0, gl_PointCoord)"
        if key.textures and key.points
        else "texture(uTexture0, vUv)"
        if key.textures
        else "vec4(1.0)"
    )
    second_texture = (
        f"color = multiTexBlend(texture(uTexture1, vUv1), color, {blend0});"
        if blend0
        else ""
    )
    third_texture = (
        f"color = multiTexBlend(texture(uTexture2, vUv2), color, {blend1});"
        if blend1
        else ""
    )
    soft_edge_code = ""
    if key.soft_edge:
        soft_edge_code = """vec2 depthUv = vScreen.xy / vScreen.w;
  if (uDepthFlipY != 0) depthUv.y = 1.0 - depthUv.y;
  depthUv = depthUv * uDepthUvTransform.xy + uDepthUvTransform.zw;
  color = effectSoftEdge(color, texture(uSceneDepth, depthUv).r, vScreen.w, uSystemParam, uFixedParam0);"""
    shadow_code = (
        "color.rgb *= mix(uShadowColor, vec3(1.0), effectShadow());"
        if key.shadow
        else ""
    )
    refraction_code = ""
    if key.refraction:
        refraction_code = """vec2 offset=(color.rg-0.5)*color.a*uFixedParam0.x*vScreen.w;
  if(abs(offset.x)<0.05 || abs(offset.y)<0.05) discard;
  vec2 colorUv=(vScreen.xy+offset/uScreenParam.xy)/vScreen.w;
  colorUv.y=1.0-colorUv.y;
  colorUv=colorUv*uDepthUvTransform.xy+uDepthUvTransform.zw;
  color.rgb=texture(uSceneColor,colorUv).rgb;
  color.a=1.0;"""
    fog_code = (
        "color.rgb = mix(uFogColor, color.rgb, vFogVisibility);" if key.fog else ""
    )
    fragment = f"""#version 300 es
precision highp float;
precision highp sampler2DShadow;
in vec4 vColor;
in vec2 vUv;
in vec2 vUv1;
in vec2 vUv2;
in vec4 vScreen;
uniform sampler2D uTexture0;
uniform sampler2D uTexture1;
uniform sampler2D uTexture2;
uniform sampler2D uSceneDepth;
uniform sampler2D uSceneColor;
uniform vec4 uScreenParam;
uniform vec4 uSystemParam;
uniform vec4 uFixedParam0;
uniform int uDepthFlipY;
uniform vec4 uDepthUvTransform;
uniform float uDepthBias;
uniform int uAlphaTestEnabled;
uniform int uAlphaFunc;
uniform float uAlphaRef;
out vec4 outColor;
{shadow_input}
{fog_input}
{shadow_functions}
{_MULTI_TEX_BLEND}
{_SOFT_EDGE}
bool alphaPass(float a) {{
  if (uAlphaFunc == 1) return false;
  if (uAlphaFunc == 2) return a < uAlphaRef;
  if (uAlphaFunc == 3) return a == uAlphaRef;
  if (uAlphaFunc == 4) return a <= uAlphaRef;
  if (uAlphaFunc == 5) return a > uAlphaRef;
  if (uAlphaFunc == 6) return a != uAlphaRef;
  if (uAlphaFunc == 7) return a >= uAlphaRef;
  return true;
}}
void main() {{
  vec4 color = {texture_sample};
  {second_texture}
  {third_texture}
  color *= vColor;
  {soft_edge_code}
  color.rgb *= uFixedParam0.z;
  {shadow_code}
  {refraction_code}
  {fog_code}
  if (any(greaterThan(color, vec4(999.9)))) color = vec4(0.0);
  if (uAlphaTestEnabled != 0 && !alphaPass(color.a)) discard;
  outColor = color;
  gl_FragDepth = gl_FragCoord.z + uDepthBias;
}}
"""
    return vertex, fragment


_PARTICLE = """
struct ParticleVertex {
  vec3 position;
  vec4 tangent;
  vec4 color;
  vec4 rotation;
  vec2 uv;
};
float particleFmod(float x, float y) {
  float magnitude = y == 0.0 ? 0.0 : fract(abs(x * (1.0 / y))) * abs(y);
  return x < 0.0 ? -magnitude : magnitude;
}
vec3 particleFmod(vec3 x, vec3 y) {
  return vec3(particleFmod(x.x,y.x),particleFmod(x.y,y.y),particleFmod(x.z,y.z));
}
float particleSmoothstep(float a, float b, float x) {
  float t = clamp((x - a) / (b - a), 0.0, 1.0);
  return t * t * (3.0 - 2.0 * t);
}
vec4 particleRand(ParticleVertex v, float seed) {
  return fract(v.tangent.xyzx * (vec4(700.0,800.0,900.0,1000.0) + seed));
}
mat3 particleRotation(vec4 q) {
  return transpose(mat3(
    1.0-2.0*q.y*q.y-2.0*q.z*q.z, 2.0*q.x*q.y-2.0*q.w*q.z, 2.0*q.x*q.z+2.0*q.w*q.y,
    2.0*q.x*q.y+2.0*q.w*q.z, 1.0-2.0*q.x*q.x-2.0*q.z*q.z, 2.0*q.y*q.z-2.0*q.w*q.x,
    2.0*q.x*q.z-2.0*q.w*q.y, 2.0*q.y*q.z+2.0*q.w*q.x, 1.0-2.0*q.x*q.x-2.0*q.y*q.y));
}
void particleColor(inout vec4 color, inout float time, vec4 a, vec4 b, float duration, ParticleVertex v) {
  if(time>0.0) {
    float next=time-duration;
    vec4 target=particleRand(v,0.789)*a+b;
    color=next<0.0?mix(color,target,time/duration):target;
    time=next;
  }
}
void particleScale(inout vec4 scale, inout float time, vec4 target) {
  if(time>0.0) {
    float next=time-target.w;
    scale=next<0.0?mix(scale,target,time/target.w):target;
    time=next;
  }
}
void particleVelocity(inout vec3 position, float time, vec4 a, vec4 b, ParticleVertex v) {
  vec3 velocity=particleRand(v,0.234).xyz*a.xyz+b.xyz;
  if(a.w>=time) {} else if(time>=b.w) position+=velocity*(b.w-a.w);
  else position+=velocity*(time-a.w);
}
void particleAccel(inout vec3 position, float time, vec4 a, vec4 b, ParticleVertex v) {
  vec3 velocity=particleRand(v,0.345).xyz*a.xyz+b.xyz;
  if(a.w>=time) {} else if(time>=b.w) position+=0.5*velocity*pow(b.w-a.w,2.0);
  else position+=0.5*velocity*pow(time-a.w,2.0);
}
void particleRadial(inout vec3 position, float time, vec4 a, vec4 b, ParticleVertex v) {
  vec4 r=particleRand(v,0.456);
  vec3 velocity=normalize(r.xyz-0.5)*(r.w*a.x+b.x);
  if(a.w>=time) {} else if(time>=b.w) position+=velocity*(b.w-a.w);
  else position+=velocity*(time-a.w);
}
void particleForce(inout vec3 position, inout vec3 force, inout float time, vec4 a, vec4 b, ParticleVertex v, bool last) {
  if(time>0.0) {
    float next=time-a.w;
    vec3 accel=particleRand(v,0.567).xyz*a.xyz+b.xyz;
    if(next<0.0||last) {
      force=mix(force,accel,clamp(time/a.w,0.0,1.0));
      position+=force*time;
    } else {force=accel;position+=force*a.w;}
    time=next;
  }
}
void particleDecel(inout vec2 target, inout float time, vec4 a, bool last) {
  if(time>0.0) {
    float next=time-a.w;
    if(next<0.0) {
      float speed=mix(target.y,a.x,clamp(time/a.w,0.0,1.0));
      target.x+=time*mix(target.y,speed,0.5);target.y=speed;
    } else if(last) {
      float speed=mix(target.y,a.x,clamp(time/a.w,0.0,1.0));
      target.x+=a.w*mix(target.y,speed,0.5);target.y=speed;target.x+=next*a.x;
    } else {target.x+=a.w*mix(target.y,a.x,0.5);target.y=a.x;}
    time=next;
  }
}
vec2 particlePattern(vec2 uv, float time, ParticleVertex v) {
  float index=floor(time/uParticles[55].x+uParticles[54].z*uParticles[54].w*particleRand(v,0.17934).z);
  index=uParticles[55].y!=0.0?particleFmod(index,uParticles[54].w):min(index,uParticles[54].w);
  vec2 rect=uParticles[54].xy;
  uv*=rect;index*=uParticles[54].x;
  uv.x+=rect.x*(fract(index)/uParticles[54].x);uv.y+=rect.y*floor(index);
  return uv;
}
float particleCreate(float birth, float time, vec2 interval) {
  vec2 bounds=interval+time;
  return birth>=bounds.x&&birth<bounds.y?1.0:0.0;
}
void particleWorld(out vec3 result, inout ParticleVertex v, mat4 world, vec3 eye, vec3 direction, vec3 up) {
  v.tangent.xyz=particleRotation(uParticles[5])*v.tangent.xyz;
  float birth=v.tangent.w*uParticles[0].y, current=uParticles[0].x;
  float time=current-birth;
  vec4 randTime=particleRand(v,0.634);
  time*=1.0+uParticles[6].z*randTime.x;
  float create=particleCreate(birth,current,uParticles[52].xy)+particleCreate(birth,current,uParticles[52].zw)
    +particleCreate(birth,current,uParticles[53].xy)+particleCreate(birth,current,uParticles[53].zw);
  float ratio=fract(v.tangent.x*randTime.y+randTime.z);
  if(mix(1.0,ratio,uParticles[6].w)<0.5) create=0.0;
  if(create<=0.0) {result=vec3(-99999999.0);return;}
  vec3 position=particleFmod(v.tangent.xyz*uParticles[3].w,uParticles[3].xyz);
  if(uParticles[0].z>=1.5) position=particleRotation(v.rotation)*position+v.position;
  float decTime=time;
  vec2 target=vec2(0.0,1.0);
  particleDecel(target,decTime,uParticles[46],false);
  particleDecel(target,decTime,uParticles[48],false);
  particleDecel(target,decTime,uParticles[50],true);
  decTime=target.x;
  particleVelocity(position,decTime,uParticles[22],uParticles[23],v);
  particleVelocity(position,decTime,uParticles[24],uParticles[24],v);
  particleVelocity(position,decTime,uParticles[26],uParticles[25],v);
  particleAccel(position,decTime,uParticles[28],uParticles[29],v);
  particleAccel(position,decTime,uParticles[30],uParticles[31],v);
  particleAccel(position,decTime,uParticles[32],uParticles[33],v);
  particleRadial(position,decTime,uParticles[34],uParticles[35],v);
  particleRadial(position,decTime,uParticles[36],uParticles[37],v);
  particleRadial(position,decTime,uParticles[38],uParticles[39],v);
  float forceTime=decTime;
  vec3 force=vec3(0.0);
  particleForce(position,force,forceTime,uParticles[40],uParticles[41],v,false);
  particleForce(position,force,forceTime,uParticles[42],uParticles[43],v,false);
  particleForce(position,force,forceTime,uParticles[44],uParticles[45],v,true);
  vec2 uv=v.color.w<0.15?vec2(0.0):v.color.w<0.45?vec2(1.0,0.0):v.color.w<0.75?vec2(0.0,1.0):vec2(1.0);
  vec2 separate=uv-0.5;
  vec4 r=particleRand(v,0.123);
  separate.x*=r.x*uParticles[1].x+uParticles[1].y;
  separate.y*=uParticles[1].z<0.0?r.x*uParticles[1].x+uParticles[1].y:r.y*uParticles[1].z+uParticles[1].w;
  vec4 scale=vec4(1.0,1.0,0.0,0.0);float scaleTime=time;
  particleScale(scale,scaleTime,uParticles[18]);particleScale(scale,scaleTime,uParticles[19]);
  particleScale(scale,scaleTime,uParticles[20]);particleScale(scale,scaleTime,uParticles[21]);
  separate*=scale.xy;separate*=uParticles[55].w;
  vec2 angle=vec2(r.z*uParticles[2].x+uParticles[2].y,(r.w*uParticles[2].z+uParticles[2].w)*time);
  vec2 s=sin(angle),c=cos(angle),original=separate;
  separate=vec2(c.x*original.x-s.x*original.y,s.x*original.x+c.x*original.y);
  original=separate;separate=vec2(c.y*original.x-s.y*original.y,s.y*original.x+c.y*original.y);
  vec4 color=vec4(1.0,1.0,1.0,0.0);float colorTime=time;
  particleColor(color,colorTime,uParticles[8],uParticles[9],uParticles[7].x,v);
  particleColor(color,colorTime,uParticles[10],uParticles[11],uParticles[7].y,v);
  particleColor(color,colorTime,uParticles[12],uParticles[13],uParticles[7].z,v);
  particleColor(color,colorTime,uParticles[14],uParticles[15],uParticles[7].w,v);
  particleColor(color,colorTime,uParticles[16],uParticles[17],uParticles[6].x,v);
  v.uv=particlePattern(uv,time,v);
  if(uParticles[0].z<0.5) result=(world*vec4(position,1.0)).xyz;
  else if(uParticles[0].z<1.5) result=particleRotation(v.rotation)*position+v.position;
  else result=position;
  result-=uParticles[56].xyz;result=particleFmod(result,uParticles[57].xyz);
  result+=uParticles[58].xyz;result=particleFmod(result,uParticles[57].xyz);result+=uParticles[56].xyz;
  float dist=distance(eye,result);
  color.a*=particleSmoothstep(0.0,uParticles[56].w,dist);
  color.a*=particleSmoothstep(uParticles[57].w,uParticles[57].w*0.5,dist);
  if(uParticles[0].w>0.5) {
    if(uParticles[0].w>1.5) up=mat3(world)*vec3(0.0,1.0,0.0);
    vec3 y=normalize(up),z=normalize(direction),x=normalize(cross(y,z));
    result+=mat3(x,y,z)*vec3(separate,0.0);
  } else result+=mat3(world)*vec3(separate,0.0);
  v.color=color*uParticles[4];v.rotation=vec4(0.0);
}
"""


def _particle_shaders(key: _EffectProgramKey) -> tuple[str, str]:
    """上游 ``effectShaders`` 的 particle 分支，按 effect program key 编译。"""
    if not key.particle:
        raise ValueError("particle shader 必须使用 particle program key")
    fog_vertex = ""
    if key.fog:
        fog_vertex = (
            "uniform int uFogMode;\n"
            "uniform vec4 uFogRange;\n"
            "uniform vec4 uFogHeight;\n"
            "out float vFogVisibility;\n" + _STAGE_FOG
        )
    shadow_output_declaration = "out vec3 vWorldPosition;" if key.shadow else ""
    shadow_output_value = "vWorldPosition = position;" if key.shadow else ""
    fog_output_value = ""
    if key.fog:
        fog_output_value = (
            "vFogVisibility = stageFogVisibility("
            "uFogMode, uFogRange, uFogHeight, "
            "length(position - uEyePosition), position.y, 1.0);"
        )
    vertex = f"""#version 300 es
precision highp float;
layout(location = 0) in vec4 aTangent;
layout(location = 1) in vec3 aBirthPosition;
layout(location = 2) in vec4 aBirthRotation;
{fog_vertex}
uniform vec3 uEyePosition;
uniform vec4 uCornerAlpha;
uniform vec4 uParticles[{PARTICLE_REGISTER_COUNT}];
{_PARTICLE}
uniform mat4 uWorld;
uniform mat4 uViewProjection;
uniform vec4 uVertexParam0;
uniform vec4 uVertexParam1;
uniform vec4 uScreenParam;
out vec4 vColor;
out vec2 vUv;
out vec2 vUv1;
out vec2 vUv2;
out vec4 vScreen;
{shadow_output_declaration}
void main() {{
  ParticleVertex v = ParticleVertex(
    aBirthPosition,
    aTangent,
    vec4(0.0, 0.0, 0.0, uCornerAlpha[gl_VertexID & 3]),
    aBirthRotation,
    vec2(0.0)
  );
  vec3 position;
  particleWorld(
    position,
    v,
    uWorld,
    uEyePosition,
    vec3(uViewProjection[0][2],uViewProjection[1][2],uViewProjection[2][2]),
    vec3(uViewProjection[0][1],uViewProjection[1][1],uViewProjection[2][1])
  );
  vec4 p = uViewProjection * vec4(position, 1.0);
  vColor = v.color;
  vUv = v.uv + uVertexParam0.zw;
  vUv1 = v.uv + uVertexParam1.xy;
  vUv2 = v.uv + uVertexParam1.zw;
  {shadow_output_value}
  {fog_output_value}
  gl_Position = vec4(p.xy, 2.0 * p.z - p.w, p.w);
  vScreen = vec4(p.xy * vec2(0.5, -0.5) + 0.5 * p.w + 0.25 / uScreenParam.xy * p.w, p.zw);
}}
"""
    shadow_input = "in vec3 vWorldPosition;" if key.shadow else ""
    fog_input = "in float vFogVisibility;\nuniform vec3 uFogColor;" if key.fog else ""
    shadow_functions = _SHADOW_FUNCTIONS if key.shadow else ""
    soft_edge_code = ""
    if key.soft_edge:
        soft_edge_code = """vec2 depthUv = vScreen.xy / vScreen.w;
  if (uDepthFlipY != 0) depthUv.y = 1.0 - depthUv.y;
  depthUv = depthUv * uDepthUvTransform.xy + uDepthUvTransform.zw;
  color = effectSoftEdge(color, texture(uSceneDepth, depthUv).r, vScreen.w, uSystemParam, uFixedParam0);"""
    shadow_code = (
        "color.rgb *= mix(uShadowColor, vec3(1.0), effectShadow());"
        if key.shadow
        else ""
    )
    refraction_code = ""
    if key.refraction:
        refraction_code = """vec2 offset=(color.rg-0.5)*color.a*uFixedParam0.x*vScreen.w;
  if(abs(offset.x)<0.05 || abs(offset.y)<0.05) discard;
  vec2 colorUv=(vScreen.xy+offset/uScreenParam.xy)/vScreen.w;
  colorUv.y=1.0-colorUv.y;
  colorUv=colorUv*uDepthUvTransform.xy+uDepthUvTransform.zw;
  color.rgb=texture(uSceneColor,colorUv).rgb;
  color.a=1.0;"""
    fog_code = (
        "color.rgb = mix(uFogColor, color.rgb, vFogVisibility);" if key.fog else ""
    )
    fragment = f"""#version 300 es
precision highp float;
precision highp sampler2DShadow;
in vec4 vColor;
in vec2 vUv;
in vec2 vUv1;
in vec2 vUv2;
in vec4 vScreen;
uniform sampler2D uTexture0;
uniform sampler2D uTexture1;
uniform sampler2D uTexture2;
uniform sampler2D uSceneDepth;
uniform sampler2D uSceneColor;
uniform vec4 uScreenParam;
uniform vec4 uSystemParam;
uniform vec4 uFixedParam0;
uniform int uDepthFlipY;
uniform vec4 uDepthUvTransform;
uniform float uDepthBias;
uniform int uAlphaTestEnabled;
uniform int uAlphaFunc;
uniform float uAlphaRef;
out vec4 outColor;
{shadow_input}
{fog_input}
{shadow_functions}
{_SOFT_EDGE}
bool alphaPass(float a) {{
  if (uAlphaFunc == 1) return false;
  if (uAlphaFunc == 2) return a < uAlphaRef;
  if (uAlphaFunc == 3) return a == uAlphaRef;
  if (uAlphaFunc == 4) return a <= uAlphaRef;
  if (uAlphaFunc == 5) return a > uAlphaRef;
  if (uAlphaFunc == 6) return a != uAlphaRef;
  if (uAlphaFunc == 7) return a >= uAlphaRef;
  return true;
}}
void main() {{
  vec4 color = texture(uTexture0, vUv) * vColor;
  {soft_edge_code}
  color.rgb *= uFixedParam0.z;
  {shadow_code}
  {refraction_code}
  {fog_code}
  if (any(greaterThan(color, vec4(999.9)))) color = vec4(0.0);
  if (uAlphaTestEnabled != 0 && !alphaPass(color.a)) discard;
  outColor = color;
  gl_FragDepth = gl_FragCoord.z + uDepthBias;
}}
"""
    return vertex, fragment


def _normalise_png_levels(levels: PngLevel) -> tuple[bytes, ...]:
    if isinstance(levels, bytes):
        result = (levels,)
    else:
        result = tuple(levels)
    if not result or any(not isinstance(level, bytes) or not level for level in result):
        raise ValueError("effect texture 至少需要一个非空 PNG level")
    return result


def _validate_effect_png(
    level: Any,
    data: bytes,
    *,
    owner: str,
) -> None:
    actual = hashlib.sha256(data).hexdigest()
    if actual != level.asset_sha256:
        raise EffectFormatError(f"{owner} SHA-256 不匹配")
    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.format != "PNG":
                raise EffectFormatError(f"{owner} 不是 PNG")
            source.load()
            source.convert("RGBA").load()
            decoded_width, decoded_height = source.size
    except EffectFormatError:
        raise
    except Exception as exc:
        raise EffectFormatError(f"{owner} 无法解码 PNG") from exc
    if (decoded_width, decoded_height) != (level.width, level.height):
        raise EffectFormatError(
            f"{owner} 解码尺寸 {decoded_width}x{decoded_height} "
            f"!= manifest {level.width}x{level.height}"
        )


def load_effect_texture_pngs(
    effects: EffectBundleSet,
    resource_ids: Iterable[int],
    *,
    fetch: Callable[[str], bytes],
) -> EffectTexturePngSet:
    """只加载指定 resources 的 level PNG，不读取任何 KTX2 tier。

    fetch 由调用方注入；同一次批量加载内按 URL memoize，因此多个 slot 共享的
    image bundle 和 PNG 都只读取一次。持久缓存、ETag 和原子替换仍完全由
    ``ChartResourceStore`` 负责。
    """
    fetched: dict[str, bytes] = {}

    def fetch_once(url: str) -> bytes:
        data = fetched.get(url)
        if data is None:
            data = fetch(url)
            if not data:
                raise EffectFormatError(f"effect asset bundle 为空：{url}")
            fetched[url] = data
        return data

    assets: dict[str, EffectTexturePngAsset] = {}
    slots: list[EffectTexturePngSlot] = []
    used_slots: set[tuple[int, int]] = set()
    for resource_id in sorted(set(resource_ids)):
        texture_manifest = effects.textures(resource_id)
        if texture_manifest is None:
            continue
        resource_indices: set[int] = set()
        for texture in texture_manifest.textures:
            slot_key = (resource_id, texture.resource_index)
            if texture.resource_index in resource_indices or slot_key in used_slots:
                raise EffectFormatError(
                    f"effect texture slot {resource_id}:{texture.resource_index} 重复"
                )
            resource_indices.add(texture.resource_index)
            used_slots.add(slot_key)

            base_width = texture.levels[0].width
            base_height = texture.levels[0].height
            loaded_levels: list[EffectTexturePngAsset] = []
            for index, level in enumerate(texture.levels):
                expected = (
                    max(1, base_width >> index),
                    max(1, base_height >> index),
                )
                if (level.width, level.height) != expected:
                    raise EffectFormatError(
                        f"effect texture {resource_id}:{texture.resource_index} "
                        f"level {index} manifest 尺寸 {level.width}x{level.height} "
                        f"!= mip 链 {expected[0]}x{expected[1]}"
                    )
                owner = (
                    f"effect texture {resource_id}:{texture.resource_index} "
                    f"level {index} {level.asset_url}"
                )
                shared = assets.get(level.asset_url)
                if shared is None:
                    data = effects.read_texture_asset(
                        level.asset_url,
                        level.asset_sha256,
                        fetch=fetch_once,
                    )
                    _validate_effect_png(level, data, owner=owner)
                    shared = EffectTexturePngAsset(
                        asset_url=level.asset_url,
                        sha256=level.asset_sha256,
                        width=level.width,
                        height=level.height,
                        data=data,
                    )
                    assets[level.asset_url] = shared
                elif (shared.width, shared.height) != (level.width, level.height):
                    raise EffectFormatError(
                        f"{owner} 与同 URL 共享 asset 的 manifest 尺寸冲突"
                    )
                elif shared.sha256 != level.asset_sha256:
                    raise EffectFormatError(
                        f"{owner} 与同 URL 共享 asset 的 SHA-256 冲突"
                    )
                loaded_levels.append(shared)
            slots.append(
                EffectTexturePngSlot(
                    resource_id=resource_id,
                    resource_index=texture.resource_index,
                    levels=tuple(loaded_levels),
                )
            )

    image_bundle_urls = tuple(
        sorted(
            {
                effects.texture_asset_bundle_url(asset.asset_url)
                for asset in assets.values()
            }
        )
    )
    return EffectTexturePngSet(
        assets=tuple(assets.values()),
        slots=tuple(slots),
        image_bundle_urls=image_bundle_urls,
    )


def upload_effect_texture_pngs(
    renderer: EffectGlRenderer,
    textures: EffectTexturePngSet,
) -> int:
    """把纯加载结果逐 slot 接入 ``EffectGlRenderer.texture_png``。"""
    keys: set[TextureKey] = set()
    for slot in textures.slots:
        key = (slot.resource_id, slot.resource_index)
        if key in keys:
            raise EffectFormatError(
                f"effect texture slot {slot.resource_id}:{slot.resource_index} 重复"
            )
        keys.add(key)
        renderer.texture_png(
            slot.resource_id,
            slot.resource_index,
            tuple(level.data for level in slot.levels),
        )
    return len(textures.slots)


def _order_effect_entries(entries: Sequence[EffectGlDraw]) -> list[EffectGlDraw]:
    """按上游 RENDER_PASSES 的固定 pass 与 sort mode 排序。"""
    result: list[EffectGlDraw] = []
    for pass_index in sorted({entry.pass_index for entry in entries}):
        group = [entry for entry in entries if entry.pass_index == pass_index]
        mode = _PASS_SORT_MODES.get(pass_index)
        if mode is None:
            # createEffectRenderer 本身不限制 pass；无场景 pass 表时保持输入顺序。
            result.extend(group)
            continue
        if mode == 3:
            group.sort(key=lambda entry: entry.depth)
        elif mode == 5:
            group.sort(key=lambda entry: entry.key)
        else:
            group.sort(key=lambda entry: (entry.key, -entry.depth))
        result.extend(group)
    return result


def _effect_sampler_state(sampler: Any) -> tuple[int, int, str, str, float]:
    """复刻 ``publish.ts::samplerState`` 与 ``gpu/samplers.ts`` 的 filter 映射。

    返回 ``(wrapU, wrapV, gl_min_filter, gl_mag_filter, anisotropy)``；上游
    publish 对 raw filter 0/1/2 的映射不能简化成“仅支持无 mip”。
    """

    if isinstance(sampler, EffectSamplerState):
        linear = sampler.min_filter in {2, 3}
        gl_min = (
            ("LINEAR_MIPMAP_LINEAR" if linear else "NEAREST_MIPMAP_LINEAR")
            if sampler.mip_filter == 2
            else ("LINEAR_MIPMAP_NEAREST" if linear else "NEAREST_MIPMAP_NEAREST")
            if sampler.mip_filter == 1
            else "LINEAR"
            if linear
            else "NEAREST"
        )
        gl_mag = "LINEAR" if sampler.mag_filter == 2 else "NEAREST"
        return (
            sampler.address_u,
            sampler.address_v,
            gl_min,
            gl_mag,
            float(sampler.max_anisotropy) if sampler.min_filter == 3 else 1.0,
        )

    def address(value: int) -> int:
        if value in {0, 1, 2}:
            return value + 1
        if value == 3:
            raise UnsupportedEffectProgram(
                "effect sampler address mode 3 映射为无效的 4"
            )
        return 3

    def filter_index(value: int) -> int:
        return 1 if value == 1 else 2 if value == 2 else 0

    address_u = address(int(sampler.wrap_u))
    address_v = address(int(sampler.wrap_v))
    min_index = filter_index(int(sampler.min_filter))
    mag_index = filter_index(int(sampler.mag_filter))
    if mag_index == 2:
        raise UnsupportedEffectProgram(
            "effect magnification filter 2 重复前一过滤状态，上游拒绝"
        )
    mip_index = filter_index(int(sampler.mip_filter))
    # publish.ts FILTER = [1, 2, 3, 0]；mip==2 被显式折算成 index 1。
    min_state = (1, 2, 3)[min_index]
    mip_state = 2 if mip_index in {1, 2} else 1
    linear = min_state in {2, 3}
    if mip_state == 1:
        gl_min = "LINEAR_MIPMAP_NEAREST" if linear else "NEAREST_MIPMAP_NEAREST"
    else:
        gl_min = "LINEAR_MIPMAP_LINEAR" if linear else "NEAREST_MIPMAP_LINEAR"
    gl_mag = "LINEAR" if mag_index == 1 else "NEAREST"
    anisotropy = float(sampler.aniso_number) if min_state == 3 else 1.0
    if min_state == 3 and (
        not isinstance(sampler.aniso_number, int) or anisotropy < 1.0
    ):
        raise UnsupportedEffectProgram("effect sampler anisotropy 必须为正整数")
    return address_u, address_v, gl_min, gl_mag, anisotropy


def _effect_sampler_record(sampler: Any) -> dict[str, int]:
    """把 effect pack 的 raw sampler 先还原成 ``publish.ts::samplerState`` 记录。"""
    if isinstance(sampler, EffectSamplerState):
        return {
            "addressU": sampler.address_u,
            "addressV": sampler.address_v,
            "minFilter": sampler.min_filter,
            "magFilter": sampler.mag_filter,
            "mipFilter": sampler.mip_filter,
            "maxMipLevel": sampler.max_mip_level,
            "maxAnisotropy": sampler.max_anisotropy,
        }

    def filter_index(value: int) -> int:
        return 1 if value == 1 else 2 if value == 2 else 0

    def address(value: int) -> int:
        if value == 3:
            return 4
        return value + 1 if 0 <= value <= 2 else 3

    min_index = filter_index(int(sampler.min_filter))
    mag_index = filter_index(int(sampler.mag_filter))
    mip_index = filter_index(int(sampler.mip_filter))
    if mag_index == 2:
        raise UnsupportedEffectProgram(
            "effect magnification filter 2 重复前一过滤状态，上游拒绝"
        )
    return {
        "addressU": address(int(sampler.wrap_u)),
        "addressV": address(int(sampler.wrap_v)),
        "minFilter": (1, 2, 3)[min_index],
        "magFilter": (1, 2)[mag_index] if mag_index < 2 else 3,
        "mipFilter": 2 if mip_index in {1, 2} else 1,
        "maxMipLevel": 0,
        "maxAnisotropy": int(sampler.aniso_number),
    }


def _primitive_context(
    packet: PrimitivePacket | BillboardPacket,
) -> tuple[bytes, tuple[float, ...], tuple[float, ...]]:
    """返回材质 context、uVertexParam0 与 uVertexParam1。"""
    context = (
        packet.interpolated_material_context
        if isinstance(packet, PrimitivePacket)
        else None
    )
    if context is None:
        context = packet.draw.material.context
    if len(context) != 112:
        raise UnsupportedEffectProgram("effect primitive 材质 context 必须为 112 字节")
    if len(packet.texture_offsets) != 6:
        raise UnsupportedEffectProgram("effect texture offsets 必须有 6 项")
    context_floats = struct.unpack("<28f", context)
    vertex_param0 = (
        context_floats[7],
        context_floats[8],
        packet.texture_offsets[0],
        packet.texture_offsets[1],
    )
    vertex_param1 = tuple(float(value) for value in packet.texture_offsets[2:])
    return context, vertex_param0, vertex_param1


def _primitive_program_key(
    packet: PrimitivePacket | BillboardPacket,
    frame: EffectGlFrame,
    *,
    uniform_color: bool,
    parallel_lights: int,
) -> _EffectProgramKey:
    context, _vp0, _vp1 = _primitive_context(packet)
    material = packet.draw.material
    feature96 = int.from_bytes(context[96:100], "little")
    return _EffectProgramKey(
        textures=len(packet.bindings),
        blend0=(material.material_key[0] >> 26) & 15,
        blend1=material.material_key[1] & 7,
        separate_uv=(isinstance(packet, PrimitivePacket) and packet.draw.layout == 5),
        particle=False,
        billboard=isinstance(packet, BillboardPacket),
        points=isinstance(packet, PrimitivePacket) and packet.topology == "points",
        soft_edge=material.environment_index == 1,
        refraction=material.environment_index in {2, 3},
        uniform_color=uniform_color,
        parallel_lights=parallel_lights,
        shadow=packet.shadow and (feature96 & 8) != 0,
        fog=frame.fog is not None and (feature96 & 0x4000) == 0,
    )


def _particle_program_key(
    packet: ParticlePacket,
    frame: EffectGlFrame,
) -> _EffectProgramKey:
    fog = (
        packet.material_fog
        if packet.material_fog is not None
        else (packet.draw.feature_word144 & 0x4000) == 0
    )
    return _EffectProgramKey(
        textures=1,
        blend0=0,
        blend1=0,
        separate_uv=False,
        particle=True,
        soft_edge=packet.soft_edge_distance is not None,
        refraction=packet.refraction_mode is not None,
        shadow=packet.shadow,
        fog=frame.fog is not None and fog,
    )


class EffectGlRenderer:
    """消费 effect packet 的逐 draw GL renderer。

    ``ctx`` 由主渲染器持有；本对象只释放自己创建的 shader、纹理、sampler 与临时
    buffer。纹理可预先以 ``(resource_id, resource_index) -> PNG levels`` 注入，也可
    在绘制前调用 :meth:`texture_png` 上传。``maximum_particles`` 必须与产生 packet
    的 :class:`~.effects_runtime.EffectRuntime` 相同：上游 direction ring 的种子和
    capacity 都由该值决定，不能由 packet 自身反推或事后缩放。
    """

    def __init__(
        self,
        ctx: Any,
        *,
        framebuffer: Any | None = None,
        maximum_particles: int = 10_000,
        texture_pngs: Mapping[TextureKey, PngLevel] | None = None,
        gpu_gl: ModernglGpuRuntime | None = None,
        device_state: DeviceState | None = None,
        sampler_cache: SamplerCache | None = None,
    ) -> None:
        self.ctx = ctx
        self._framebuffer = framebuffer
        self._gpu_gl = gpu_gl
        self._device_state = device_state
        self._sampler_cache = sampler_cache
        self.maximum_particles = maximum_particles
        self._closed = False
        self._owned: list[Any] = []
        self._programs: dict[Any, Any] = {}
        self._textures: dict[TextureKey, Any] = {}
        self._texture_level_counts: dict[TextureKey, int] = {}
        self._samplers: dict[tuple[Any, ...], Any] = {}
        self._device_states: dict[EffectMaterialState, DeviceStateSet] = {}
        self._rings = particle_tangent_rings(maximum_particles)
        self._scene_depth: Any | None = None
        self._scene_color: Any | None = None
        self._shadow_sampler: Any | None = None
        self._requires_depth_snapshot = False
        self._requires_color_snapshot = False
        self._stamp = 0
        for (resource_id, resource_index), levels in (texture_pngs or {}).items():
            self.texture_png(resource_id, resource_index, levels)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._stamp += 1
        for resource in reversed(self._owned):
            try:
                resource.release()
            except Exception:
                pass
        self._owned.clear()
        self._programs.clear()
        self._textures.clear()
        self._texture_level_counts.clear()
        self._samplers.clear()
        self._device_states.clear()
        self._scene_depth = None
        self._scene_color = None
        self._shadow_sampler = None

    def texture_png(
        self,
        resource_id: int,
        resource_index: int,
        png_levels: PngLevel,
    ) -> None:
        """解码并上传一个 effect 的 PNG mip 链，不预乘、不翻转、不做色彩转换。"""
        if self._closed:
            raise RuntimeError("effect GL renderer 已关闭")
        key = (resource_id, resource_index)
        if key in self._textures:
            raise ValueError(f"effect texture {resource_id}:{resource_index} 重复上传")
        levels = _normalise_png_levels(png_levels)
        decoded: list[np.ndarray] = []
        for index, data in enumerate(levels):
            try:
                with Image.open(io.BytesIO(data)) as source:
                    source.load()
                    image = source.convert("RGBA")
            except Exception as exc:
                raise ValueError(
                    f"effect texture {resource_id}:{resource_index} level {index} "
                    "不是可解码 PNG"
                ) from exc
            decoded.append(np.asarray(image, dtype="u1"))
        base_height, base_width, channels = decoded[0].shape
        if channels != 4:
            raise ValueError("effect texture 必须解码为 RGBA")
        for index, image in enumerate(decoded):
            expected = (
                max(1, base_height >> index),
                max(1, base_width >> index),
                4,
            )
            if image.shape != expected:
                raise ValueError(
                    f"effect texture {resource_id}:{resource_index} level {index} "
                    f"尺寸 {image.shape[1]}x{image.shape[0]} != "
                    f"{expected[1]}x{expected[0]}"
                )
        texture = self.ctx.texture(
            (base_width, base_height),
            4,
            np.ascontiguousarray(decoded[0]).tobytes(),
        )
        self._owned.append(texture)
        # WebGL 侧以 texStorage2D 分配 levels.length 层；ModernGL 没有对应的
        # public constructor，因此先生成完整链，再把 manifest 给出的层逐层覆盖。
        texture.build_mipmaps()
        if len(decoded) > 1:
            for index, image in enumerate(decoded[1:], start=1):
                texture.write(np.ascontiguousarray(image).tobytes(), level=index)
        self._textures[key] = texture
        self._texture_level_counts[key] = len(decoded)

    def upload_texture_pngs(self, textures: EffectTexturePngSet) -> int:
        """批量上传纯加载层结果；每个 resource slot 只上传一次。"""
        return upload_effect_texture_pngs(self, textures)

    def set_scene_depth(self, texture: Any | None) -> None:
        """设置 pass 16 前捕获的场景深度纹理。"""
        self._scene_depth = texture

    def set_scene_color(self, texture: Any | None) -> None:
        """设置 pass 16 前捕获的场景颜色纹理，供 refraction 采样。"""
        self._scene_color = texture

    @property
    def requires_depth_snapshot(self) -> bool:
        """上一帧 prepare 是否包含 soft-edge primitive。"""
        return self._requires_depth_snapshot

    @property
    def requires_color_snapshot(self) -> bool:
        """上一帧 prepare 是否包含 refractive effect。"""
        return self._requires_color_snapshot

    def _sampler(
        self,
        binding: Any,
        level_count: int,
        *,
        owner: str = "Effect texture",
    ) -> Any:
        sampler = binding.sampler
        sampler_cache = getattr(self, "_sampler_cache", None)
        gpu_gl = getattr(self, "_gpu_gl", None)
        if sampler_cache is not None and gpu_gl is not None:
            parameters = sampler_parameters(
                gpu_gl.sampler,
                _effect_sampler_record(sampler),
                owner,
            )
            return sampler_cache.sampler_for(parameters, owner)
        address_u, address_v, min_name, mag_name, anisotropy = _effect_sampler_state(
            sampler
        )
        key = (
            address_u,
            address_v,
            min_name,
            mag_name,
            anisotropy,
            level_count,
        )
        known = self._samplers.get(key)
        if known is not None:
            return known
        min_filters = {
            "NEAREST_MIPMAP_NEAREST": self.ctx.NEAREST_MIPMAP_NEAREST,
            "NEAREST_MIPMAP_LINEAR": self.ctx.NEAREST_MIPMAP_LINEAR,
            "LINEAR_MIPMAP_NEAREST": self.ctx.LINEAR_MIPMAP_NEAREST,
            "LINEAR_MIPMAP_LINEAR": self.ctx.LINEAR_MIPMAP_LINEAR,
        }
        mag_filters = {
            "NEAREST": self.ctx.NEAREST,
            "LINEAR": self.ctx.LINEAR,
        }
        created = self.ctx.sampler(
            repeat_x=address_u == 1,
            repeat_y=address_v == 1,
            filter=(min_filters[min_name], mag_filters[mag_name]),
            anisotropy=anisotropy,
            min_lod=0.0,
            # 上游 texStorage2D 的最后一层是 levels.length-1；夹住 LOD 可避免
            # build_mipmaps 生成但 manifest 未提供的尾层参与采样。
            max_lod=float(level_count - 1),
        )
        try:
            apply_sampler_address_modes(
                created,
                address_u=address_u,
                address_v=address_v,
            )
        except BaseException:
            created.release()
            raise
        self._owned.append(created)
        self._samplers[key] = created
        return created

    def _texture_for(self, resource_id: int, resource_index: int) -> Any:
        try:
            return self._textures[(resource_id, resource_index)]
        except KeyError as exc:
            raise RuntimeError(
                f"effect texture {resource_id}:{resource_index} 尚未上传"
            ) from exc

    def _effect_program(self, key: _EffectProgramKey) -> Any:
        known = self._programs.get(key)
        if known is not None:
            return known
        vertex, fragment = (
            _particle_shaders(key) if key.particle else _primitive_shaders(key)
        )
        program = self.ctx.program(vertex_shader=vertex, fragment_shader=fragment)
        self._owned.append(program)
        self._set_uniform(program, "uTexture0", 0)
        self._set_uniform(program, "uTexture1", 1)
        self._set_uniform(program, "uTexture2", 2)
        self._set_uniform(program, "uSceneDepth", 3)
        self._set_uniform(program, "uSceneColor", 4)
        for index, unit in enumerate((11, 12, 14)):
            self._set_uniform(program, f"uShadowImage{index}", unit)
        self._set_uniform(program, "shadowMomentImage", 15)
        if key.particle:
            self._write_uniform(program, "uCornerAlpha", _CORNER_ALPHA)
        self._programs[key] = program
        return program

    def _primitive_program(self, key: _PrimitiveProgramKey) -> Any:
        return self._effect_program(key)

    @staticmethod
    def _uniform(program: Any, name: str) -> Any | None:
        uniform = program.get(name, None)
        if uniform is None and name.endswith("[0]"):
            uniform = program.get(name[:-3], None)
        return uniform

    @staticmethod
    def _set_uniform(program: Any, name: str, value: object) -> None:
        uniform = EffectGlRenderer._uniform(program, name)
        if uniform is None:
            return
        if isinstance(value, np.ndarray):
            uniform.write(np.ascontiguousarray(value).tobytes())
        else:
            uniform.value = value

    @staticmethod
    def _write_uniform(program: Any, name: str, value: Any) -> None:
        uniform = EffectGlRenderer._uniform(program, name)
        if uniform is None:
            # GLSL 编译器会删除未参与该 variant 的 uniform；上游同样允许 location
            # 为空。矩阵和主数据 uniform 在下方绘制时另行依赖实际 shader 路径。
            return
        uniform.write(np.ascontiguousarray(value).tobytes())

    @staticmethod
    def _matrix(row_major: Sequence[float]) -> np.ndarray:
        if len(row_major) != 16:
            raise ValueError("effect matrix 必须包含 16 项")
        return np.asarray(row_major, dtype="f4").reshape(4, 4).T

    def _get_shadow_sampler(self) -> Any:
        if self._shadow_sampler is None:
            sampler = self.ctx.sampler(compare_func="<=")
            self._owned.append(sampler)
            self._shadow_sampler = sampler
        return self._shadow_sampler

    def _write_frame_uniforms(
        self,
        program: Any,
        frame: EffectGlFrame,
        key: _EffectProgramKey,
        *,
        vertex_param0: Sequence[float],
        vertex_param1: Sequence[float],
        fixed_param0: Sequence[float],
        alpha_reference: float,
        effect_color: Sequence[float] | None = None,
        point_size: float | None = None,
        parallel_direction: np.ndarray | None = None,
        parallel_diffuse: np.ndarray | None = None,
    ) -> None:
        """写入单条 draw 的 frame/material uniforms，不缓存跨 packet 的可变状态。"""
        self._write_uniform(
            program,
            "uViewProjection",
            self._matrix(frame.row_major_view_projection),
        )
        self._write_uniform(
            program,
            "uScreenParam",
            np.asarray(
                (frame.viewport[0] * 0.5, frame.viewport[1] * 0.5, 0.0, 0.0),
                dtype="f4",
            ),
        )
        if key.particle or key.fog:
            self._write_uniform(
                program,
                "uEyePosition",
                np.asarray(frame.eye_position, dtype="f4"),
            )
        if key.fog:
            fog = frame.fog
            if fog is None:
                raise ValueError("fog program 缺少 frame.fog")
            self._set_uniform(program, "uFogMode", fog.mode)
            self._write_uniform(program, "uFogRange", np.asarray(fog.range, dtype="f4"))
            self._write_uniform(
                program, "uFogHeight", np.asarray(fog.height, dtype="f4")
            )
            self._write_uniform(program, "uFogColor", np.asarray(fog.color, dtype="f4"))
        if key.soft_edge or key.refraction:
            projection = frame.row_major_projection
            self._write_uniform(
                program,
                "uSystemParam",
                np.asarray(
                    (0.0, 0.0, projection[10], projection[11]),
                    dtype="f4",
                ),
            )
            self._set_uniform(program, "uDepthFlipY", 1)
            self._write_uniform(
                program,
                "uDepthUvTransform",
                np.asarray(frame.depth_uv_transform, dtype="f4"),
            )
        if key.shadow:
            shadow = frame.shadow
            if shadow is None:
                raise ValueError("shadow-receiving effect needs its frame shadow maps")
            count = len(shadow.matrices)
            for index in range(3):
                self._write_uniform(
                    program,
                    f"uShadowMatrix{index}",
                    self._matrix(shadow.matrices[min(index, count - 1)]),
                )
            self._write_uniform(
                program,
                "uShadowColor",
                np.asarray(shadow.color, dtype="f4"),
            )
            self._set_uniform(program, "uShadowCascadeCount", count)
            self._set_uniform(program, "uShadowEdgeHide", bool(shadow.edge_hide))
            self._set_uniform(
                program,
                "uShadowSoftness",
                int(shadow.softness),
            )
            self._set_uniform(program, "shadowMomentMode", shadow.moments is not None)
        self._write_uniform(
            program,
            "uVertexParam0",
            np.asarray(vertex_param0, dtype="f4"),
        )
        self._write_uniform(
            program,
            "uVertexParam1",
            np.asarray(vertex_param1, dtype="f4"),
        )
        self._write_uniform(
            program,
            "uFixedParam0",
            np.asarray(fixed_param0, dtype="f4"),
        )
        self._set_uniform(program, "uDepthBias", 0.0)
        self._set_uniform(program, "uAlphaTestEnabled", False)
        self._set_uniform(program, "uAlphaFunc", 8)
        self._set_uniform(program, "uAlphaRef", float(alpha_reference))
        if effect_color is not None:
            self._write_uniform(
                program,
                "uEffectColor",
                np.asarray(effect_color, dtype="f4"),
            )
        if point_size is not None:
            self._set_uniform(program, "uPointSize", float(point_size))
        if key.parallel_lights:
            if parallel_direction is None or parallel_diffuse is None:
                raise ValueError("parallel-light program 缺少 light 数据")
            self._write_uniform(
                program,
                "uParallelDirection[0]",
                np.ascontiguousarray(
                    parallel_direction[: key.parallel_lights],
                    dtype="f4",
                ),
            )
            self._write_uniform(
                program,
                "uParallelDiffuse[0]",
                np.ascontiguousarray(
                    parallel_diffuse[: key.parallel_lights],
                    dtype="f4",
                ),
            )

    def _bind_scene_and_shadow(
        self,
        key: _EffectProgramKey,
        frame: EffectGlFrame,
        context: EffectDrawContext | None,
    ) -> None:
        if key.soft_edge:
            scene_depth = (
                context.depth
                if context is not None and context.depth is not None
                else self._scene_depth
            )
            if scene_depth is None:
                raise UnsupportedEffectProgram(
                    "soft-edge effect 缺少 pass 16 场景深度快照"
                )
            self._bind_scene_snapshot(scene_depth, 3)
        if key.refraction:
            scene_color = (
                context.color
                if context is not None and context.color is not None
                else self._scene_color
            )
            if scene_color is None:
                raise UnsupportedEffectProgram(
                    "refractive effect 缺少 pass 16 场景颜色快照"
                )
            self._bind_scene_snapshot(scene_color, 4)
        if key.shadow:
            shadow = frame.shadow
            if shadow is None:
                raise UnsupportedEffectProgram(
                    "shadow-receiving effect 缺少 frame shadow"
                )
            compare = self._get_shadow_sampler()
            for index, unit in enumerate((11, 12, 14)):
                texture = shadow.textures[min(index, len(shadow.textures) - 1)]
                texture.use(unit)
                compare.use(unit)
            if shadow.moments is not None:
                shadow.moments.use(15)

    @staticmethod
    def _bind_scene_snapshot(binding: Any, unit: int) -> None:
        if isinstance(binding, EffectSnapshot):
            texture = binding.texture
            sampler = binding.sampler
        elif hasattr(binding, "texture"):
            texture = binding.texture
            sampler = getattr(binding, "sampler", None)
        else:
            texture = binding
            sampler = None
        texture.use(unit)
        if sampler is not None:
            sampler.use(unit)

    def _clear_aux_samplers(self, key: _EffectProgramKey, texture_count: int) -> None:
        self.ctx.clear_samplers(0, max(1, texture_count))
        if key.soft_edge:
            self.ctx.clear_samplers(3, 1)
        if key.refraction:
            self.ctx.clear_samplers(4, 1)
        if key.shadow:
            for unit in (11, 12, 14, 15):
                self.ctx.clear_samplers(unit, 1)

    def _validate_bindings(
        self,
        packet: EffectPacket,
        bindings: Sequence[Any],
    ) -> None:
        count = len(bindings)
        if count > MAX_EFFECT_TEXTURES or (
            isinstance(packet, ParticlePacket) and count != 1
        ):
            raise ValueError("An effect draw has an unsupported texture count")
        for binding in bindings:
            if not hasattr(binding, "resource_index") or not hasattr(
                binding, "sampler"
            ):
                raise TypeError("effect binding 缺少 resource_index/sampler")
            _effect_sampler_state(binding.sampler)
            if (
                self.ctx is not None
                and (packet.resource_id, binding.resource_index) not in self._textures
            ):
                raise RuntimeError(
                    f"effect texture {packet.resource_id}:{binding.resource_index} 尚未上传"
                )

    def _validate_frame(self, frame: EffectGlFrame) -> None:
        width, height = frame.viewport
        if width <= 0 or height <= 0:
            raise ValueError("effect viewport 必须为正")
        if len(frame.row_major_view_projection) != 16:
            raise ValueError("effect view-projection 必须包含 16 项")
        if len(frame.row_major_projection) != 16:
            raise ValueError("effect projection 必须包含 16 项")
        if len(frame.eye_position) != 3:
            raise ValueError("effect eye position 必须包含 3 项")
        if len(frame.up_vector) != 3:
            raise ValueError("effect up 必须包含 3 项")
        if len(frame.depth_uv_transform) != 4:
            raise ValueError("effect depth UV transform 必须包含 4 项")
        if not all(
            math.isfinite(float(value)) for value in frame.row_major_view_projection
        ):
            raise ValueError("effect view-projection 必须有限")
        if not all(math.isfinite(float(value)) for value in frame.row_major_projection):
            raise ValueError("effect projection 必须有限")
        if not all(math.isfinite(float(value)) for value in frame.eye_position):
            raise ValueError("effect eye position 必须有限")
        if not all(math.isfinite(float(value)) for value in frame.up_vector):
            raise ValueError("effect up 必须有限")
        if not all(math.isfinite(float(value)) for value in frame.depth_uv_transform):
            raise ValueError("effect depth UV transform 必须有限")
        if type(frame.scene_mask) is not int or frame.scene_mask < 0:
            raise ValueError("effect sceneMask 必须是非负整数")
        if frame.fog is not None:
            fog = frame.fog
            if len(fog.range) != 4 or len(fog.height) != 4 or len(fog.color) != 3:
                raise ValueError("effect fog 参数长度不合法")
            if not all(
                math.isfinite(float(value))
                for value in (*fog.range, *fog.height, *fog.color)
            ):
                raise ValueError("effect fog 参数必须有限")
        if frame.shadow is not None:
            shadow = frame.shadow
            if not 1 <= len(shadow.matrices) <= 3:
                raise ValueError("effect shadow 需要 1..3 个 cascade")
            if len(shadow.textures) != len(shadow.matrices):
                raise ValueError("effect shadow maps 与 matrices 数量不一致")
            if len(shadow.color) != 3:
                raise ValueError("effect shadow color 必须包含 3 项")
            if any(len(matrix) != 16 for matrix in shadow.matrices):
                raise ValueError("effect shadow matrix 必须包含 16 项")
            if not all(
                math.isfinite(float(value))
                for matrix in shadow.matrices
                for value in matrix
            ):
                raise ValueError("effect shadow matrix 必须有限")
            if not all(math.isfinite(float(value)) for value in shadow.color):
                raise ValueError("effect shadow color 必须有限")

    @staticmethod
    def _resolved_material_state(
        packet: EffectPacket,
    ) -> tuple[DeviceStateSet | None, bool, int]:
        if isinstance(packet.state, DeviceStateSet):
            values = packet.state.values
            return (
                packet.state,
                int(values[DST_BLEND]) == ADDITIVE_DESTINATION,
                int(values[ALPHA_REF]),
            )
        if isinstance(packet.state, EffectMaterialState):
            return (
                None,
                packet.state.additive,
                packet.state.alpha_reference,
            )
        if packet.state is not None:
            raise TypeError(
                "effect packet.state 必须是 EffectMaterialState 或 DeviceStateSet"
            )
        if isinstance(packet, (PrimitivePacket, BillboardPacket)):
            context = (
                packet.interpolated_material_context
                if isinstance(packet, PrimitivePacket)
                else None
            )
            if context is None:
                context = packet.draw.material.context
            if len(context) != 112:
                raise UnsupportedEffectProgram(
                    "effect primitive 材质 context 必须为 112 字节"
                )
            source_flags = int.from_bytes(context[0:4], "little")
            feature96 = int.from_bytes(context[96:100], "little")
            try:
                state = primitive_effect_state(source_flags, feature96)
            except ValueError as exc:
                raise UnsupportedEffectProgram(
                    "effect primitive material "
                    f"{source_flags:08x}/{feature96:08x} "
                    "不在上游支持集"
                ) from exc
            return (
                state,
                int(state.values[DST_BLEND]) == ADDITIVE_DESTINATION,
                int(state.values[ALPHA_REF]),
            )
        try:
            state = particle_effect_state(packet.draw.source_flags)
        except ValueError as exc:
            raise UnsupportedEffectProgram(
                f"effect particle material {packet.draw.source_flags:08x} 不在上游支持集"
            ) from exc
        return (
            state,
            int(state.values[DST_BLEND]) == ADDITIVE_DESTINATION,
            int(state.values[ALPHA_REF]),
        )

    @staticmethod
    def _material_state(packet: EffectPacket) -> tuple[bool, int]:
        """兼容既有材质检查调用，返回 additive 与 alpha reference。"""
        _state, additive, alpha_reference = EffectGlRenderer._resolved_material_state(
            packet
        )
        return additive, alpha_reference

    @staticmethod
    def _material_state_from_device_state(
        state: DeviceStateSet,
    ) -> EffectMaterialState:
        values = state.values
        return EffectMaterialState(
            additive=int(values[DST_BLEND]) == ADDITIVE_DESTINATION,
            alpha_reference=int(values[ALPHA_REF]),
            depth_test=bool(values[DEPTH_TEST]),
            depth_write=bool(values[DEPTH_WRITE]),
            alpha_test=bool(values[ALPHA_TEST]),
            depth_func=int(values[DEPTH_FUNC]),
            blend=bool(values[BLEND]),
            source_rgb=int(values[SRC_BLEND]),
            destination_rgb=int(values[DST_BLEND]),
            separate_alpha=bool(values[SEPARATE_ALPHA]),
            source_alpha=int(values[SRC_BLEND_ALPHA]),
            destination_alpha=int(values[DST_BLEND_ALPHA]),
            blend_equation_rgb=int(values[BLEND_OP]),
            blend_equation_alpha=int(values[BLEND_OP_ALPHA]),
            blend_color=int(values[BLEND_COLOR]),
            cull=int(values[CULL]),
            color_mask=int(values[COLOR_MASK]),
            alpha_func=int(values[ALPHA_FUNC]),
            depth_bias_bits=int(values[DEPTH_BIAS]),
        )

    def _device_state_set(
        self,
        state: EffectMaterialState,
        label: str,
    ) -> DeviceStateSet:
        known = self._device_states.get(state)
        if known is not None:
            return known
        destination_rgb = state.destination_blend
        if state.separate_alpha:
            source_alpha = (
                state.source_rgb if state.source_alpha is None else state.source_alpha
            )
            destination_alpha = (
                destination_rgb
                if state.destination_alpha is None
                else state.destination_alpha
            )
            equation_alpha = (
                state.blend_equation_rgb
                if state.blend_equation_alpha is None
                else state.blend_equation_alpha
            )
        else:
            # 与上游 ``renderState.ts::blended`` 相同：非分离混合保留占位值 1，
            # 实际 alpha 因子由 separate=0 决定。
            source_alpha = destination_alpha = equation_alpha = 1
        commands: list[tuple[int, int]] = [
            (27, int(state.blend)),
            (206, int(state.separate_alpha)),
            (171, state.blend_equation_rgb),
            (19, state.source_rgb),
            (20, destination_rgb),
            (209, equation_alpha),
            (207, source_alpha),
            (208, destination_alpha),
            (193, state.blend_color),
            (15, int(state.alpha_test)),
            (24, state.alpha_reference),
            (25, state.alpha_func),
            (7, int(state.depth_test)),
            (14, int(state.depth_write)),
            (23, state.depth_func),
            (195, state.depth_bias_bits),
            (175, 0x80000000),
            (52, 0),
            (22, state.cull),
            (174, 0),
            (168, state.color_mask),
            (8, 3),
        ]
        compiled = compile_device_state(commands, label)
        self._device_states[state] = compiled
        return compiled

    def _apply_state(
        self,
        additive: bool,
        alpha_reference: int,
        program: Any,
        explicit: EffectMaterialState | DeviceStateSet | None = None,
        *,
        class_state: DeviceStateSet | None = None,
        mirror: bool = False,
    ) -> None:
        ctx = self.ctx
        if isinstance(explicit, DeviceStateSet):
            compiled_explicit = explicit
            state = self._material_state_from_device_state(explicit)
        elif isinstance(explicit, EffectMaterialState):
            compiled_explicit = None
            state = explicit
        else:
            compiled_explicit = None
            state = EffectMaterialState(
                additive=additive,
                alpha_reference=alpha_reference,
            )
        device_state = getattr(self, "_device_state", None)
        gpu_gl = getattr(self, "_gpu_gl", None)
        if device_state is not None and gpu_gl is not None:
            compiled = (
                compiled_explicit
                if compiled_explicit is not None
                else class_state
                if explicit is None and class_state is not None
                else self._device_state_set(
                    state, f"Effect material alpha {alpha_reference}"
                )
            )
            locations = resolve_uniforms(
                gpu_gl.uniform,
                program,
                {},
                DEVICE_UNIFORMS,
            )
            assert_device_uniforms(compiled, locations, "Effect material")
            device_state.apply(
                mirror_device_state(compiled) if mirror else compiled,
                program,
                locations,
            )
            return
        if state.depth_test:
            ctx.enable(ctx.DEPTH_TEST)
        else:
            ctx.disable(ctx.DEPTH_TEST)
        if state.blend:
            ctx.enable(ctx.BLEND)
        else:
            ctx.disable(ctx.BLEND)
        cull = 3 if mirror and state.cull != 1 else state.cull
        if cull == 1:
            ctx.disable(ctx.CULL_FACE)
        else:
            ctx.enable(ctx.CULL_FACE)
            ctx.front_face = "ccw"
            ctx.cull_face = "back" if cull == 2 else "front"
        if self._framebuffer is not None:
            self._framebuffer.depth_mask = state.depth_write
            mask = state.color_mask
        else:
            mask = state.color_mask
        self._set_color_mask(mask)
        comparison = (
            "never",
            "<",
            "==",
            "<=",
            ">",
            "!=",
            ">=",
            "always",
        )[state.depth_func - 1]
        if _GL_DEPTH_FUNC is not None:
            _GL_DEPTH_FUNC(0x0200 + state.depth_func - 1)
        else:
            ctx.depth_func = comparison
        factors = [
            ctx.ZERO,
            ctx.ONE,
            ctx.SRC_COLOR,
            ctx.ONE_MINUS_SRC_COLOR,
            ctx.SRC_ALPHA,
            ctx.ONE_MINUS_SRC_ALPHA,
            ctx.DST_ALPHA,
            ctx.ONE_MINUS_DST_ALPHA,
            ctx.DST_COLOR,
            ctx.ONE_MINUS_DST_COLOR,
            getattr(ctx, "SRC_ALPHA_SATURATE", 0x0308),
        ]
        equations = [
            ctx.FUNC_ADD,
            ctx.FUNC_SUBTRACT,
            ctx.FUNC_REVERSE_SUBTRACT,
            ctx.MIN,
            ctx.MAX,
        ]
        destination_rgb = state.destination_blend
        source_alpha = (
            state.source_rgb
            if not state.separate_alpha or state.source_alpha is None
            else state.source_alpha
        )
        destination_alpha = (
            destination_rgb
            if not state.separate_alpha or state.destination_alpha is None
            else state.destination_alpha
        )
        ctx.blend_func = (
            factors[state.source_rgb - 1],
            factors[destination_rgb - 1],
            factors[source_alpha - 1],
            factors[destination_alpha - 1],
        )
        equation_alpha = (
            state.blend_equation_rgb
            if state.blend_equation_alpha is None
            else state.blend_equation_alpha
        )
        ctx.blend_equation = (
            equations[state.blend_equation_rgb - 1],
            equations[equation_alpha - 1],
        )
        depth_bias = struct.unpack("<f", struct.pack("<I", state.depth_bias_bits))[0]
        if not math.isfinite(depth_bias):
            raise ValueError("effect depth bias 必须是有限 binary32")
        self._set_uniform(program, "uDepthBias", depth_bias)
        self._set_uniform(program, "uAlphaTestEnabled", int(state.alpha_test))
        self._set_uniform(program, "uAlphaFunc", state.alpha_func)
        self._set_uniform(
            program,
            "uAlphaRef",
            state.alpha_reference / 255.0,
        )

    def _set_color_mask(self, mask: int) -> None:
        values = (
            (mask & 1) != 0,
            (mask & 2) != 0,
            (mask & 4) != 0,
            (mask & 8) != 0,
        )
        if _GL_COLOR_MASK is not None:
            _GL_COLOR_MASK(*values)
        if self._framebuffer is not None:
            # 保留 ModernGL 状态对象一致；真实提交由上面的 glColorMask 完成。
            self._framebuffer.color_mask = values

    def _bind_textures(
        self,
        program: Any,
        resource_id: int,
        bindings: Iterable[Any],
    ) -> int:
        count = 0
        for unit, binding in enumerate(bindings):
            if unit >= MAX_EFFECT_TEXTURES:
                raise UnsupportedEffectProgram("effect draw 最多绑定三张纹理")
            texture = self._texture_for(resource_id, binding.resource_index)
            texture_key = (resource_id, binding.resource_index)
            texture.use(unit)
            self._sampler(
                binding,
                self._texture_level_counts[texture_key],
                owner=f"Effect texture {resource_id}:{binding.resource_index}",
            ).use(unit)
            count += 1
        return count

    def _draw_primitive(
        self,
        packet: PrimitivePacket,
        frame: EffectGlFrame,
        context: EffectDrawContext | None = None,
    ) -> None:
        draw = packet.draw
        class_state, additive, alpha_reference = self._resolved_material_state(packet)
        if packet.topology not in {None, "lines", "points"}:
            raise ValueError(f"未知 effect primitive topology {packet.topology!r}")
        if packet.topology == "points" and not (
            packet.point_size is not None
            and math.isfinite(packet.point_size)
            and packet.point_size > 0
        ):
            raise ValueError("Effect points need a positive finite pixel diameter")
        positions, colors, uvs, secondary, normals = _primitive_attributes(packet)
        if draw.layout == 10 and (normals is None or packet.normal_lights is None):
            raise ValueError(
                "Effect normal primitive streams disagree on their vertex count"
            )
        directions, diffuse, light_count = _parallel_lights(
            packet.normal_lights if draw.layout == 10 else (),
            owner="Effect primitive",
        )
        uniform_color = bool(len(colors) and np.all(colors == colors[0]))
        key = _primitive_program_key(
            packet,
            frame,
            uniform_color=uniform_color,
            parallel_lights=light_count,
        )
        program = self._effect_program(key)
        _context, vertex_param0, vertex_param1 = _primitive_context(packet)
        if draw.vertex_count == 0:
            return
        buffers: list[Any] = []
        vao = None
        try:
            if key.points:
                # WebGL 始终按 gl_PointSize 光栅化；桌面 OpenGL core 必须显式打开。
                self.ctx.enable(self.ctx.PROGRAM_POINT_SIZE)
            position_buffer = self.ctx.buffer(np.ascontiguousarray(positions).tobytes())
            uv_buffer = self.ctx.buffer(np.ascontiguousarray(uvs).tobytes())
            buffers.extend((position_buffer, uv_buffer))
            content: list[tuple[Any, str, str]] = [
                (position_buffer, "3f", "aPosition"),
                (uv_buffer, "2f", "aTexCoord"),
            ]
            if not uniform_color:
                color_buffer = self.ctx.buffer(np.ascontiguousarray(colors).tobytes())
                buffers.append(color_buffer)
                content.append((color_buffer, "4f", "aColor"))
            if secondary is not None:
                secondary_buffer = self.ctx.buffer(
                    np.ascontiguousarray(secondary).tobytes()
                )
                buffers.append(secondary_buffer)
                content.append((secondary_buffer, "2f", "aTexCoord1"))
            if light_count:
                normal_buffer = self.ctx.buffer(np.ascontiguousarray(normals).tobytes())
                buffers.append(normal_buffer)
                content.append((normal_buffer, "3f", "aNormal"))
            index_buffer = None
            index_data = _primitive_indices(packet)
            if index_data is not None:
                index_buffer = self.ctx.buffer(index_data.tobytes())
                buffers.append(index_buffer)
            vao = self.ctx.vertex_array(
                program,
                content,
                index_buffer=index_buffer,
                index_element_size=4,
            )
            self._write_uniform(
                program,
                "uWorld",
                self._matrix(packet.world_matrix),
            )
            self._write_frame_uniforms(
                program,
                frame,
                key,
                vertex_param0=vertex_param0,
                vertex_param1=vertex_param1,
                fixed_param0=draw.material.fixed_param0,
                alpha_reference=alpha_reference / 255.0,
                effect_color=colors[0] if uniform_color else None,
                point_size=packet.point_size if key.points else None,
                parallel_direction=directions,
                parallel_diffuse=diffuse,
            )
            self._bind_textures(program, packet.resource_id, packet.bindings)
            self._bind_scene_and_shadow(key, frame, context)
            self._apply_state(
                additive,
                alpha_reference,
                program,
                packet.state,
                class_state=class_state,
                mirror=frame.mirror,
            )
            mode = (
                self.ctx.POINTS
                if key.points
                else self.ctx.LINES
                if packet.topology == "lines"
                else self.ctx.TRIANGLES
            )
            if index_buffer is None:
                vao.render(mode, vertices=draw.vertex_count)
            else:
                vao.render(mode, vertices=index_buffer.size // 4)
        finally:
            if vao is not None:
                vao.release()
            for buffer in buffers:
                buffer.release()
            if key.points:
                self.ctx.disable(self.ctx.PROGRAM_POINT_SIZE)
            self._set_color_mask(15)
            self._clear_aux_samplers(key, len(packet.bindings))

    def _draw_billboard(
        self,
        packet: BillboardPacket,
        frame: EffectGlFrame,
        context: EffectDrawContext | None = None,
    ) -> None:
        class_state, additive, alpha_reference = self._resolved_material_state(packet)
        directions, diffuse, light_count = _parallel_lights(
            packet.normal_lights,
            owner="Effect billboard",
        )
        instances = np.asarray(packet.instances, dtype="f4")
        stride = 18 if packet.normal_lights is not None else 15
        if len(packet.instances) % stride:
            raise ValueError("Billboard instances disagree with their vertex layout")
        count = len(instances) // stride
        instances = instances.reshape(count, stride)
        key = _primitive_program_key(
            packet,
            frame,
            uniform_color=False,
            parallel_lights=light_count,
        )
        program = self._effect_program(key)
        _context, vertex_param0, vertex_param1 = _primitive_context(packet)
        if count == 0:
            return
        buffers: list[Any] = []
        vao = None
        try:
            instance_buffer = self.ctx.buffer(np.ascontiguousarray(instances).tobytes())
            buffers.append(instance_buffer)
            vao = self.ctx.vertex_array(program, [])
            byte_stride = stride * 4
            # 与上游 billboardVao 的 location/offset 完全一致：
            # position=0、uvRect=11、extent=7、color=3、normal=15（仅 lit）。
            for location, fmt, offset in (
                (0, "3f", 0),
                (1, "4f", 3 * 4),
                (2, "4f", 11 * 4),
                (3, "4f", 7 * 4),
            ):
                vao.mglo.bind(
                    location,
                    "f4",
                    instance_buffer.mglo,
                    fmt,
                    offset,
                    byte_stride,
                    1,
                    False,
                )
            if light_count:
                vao.mglo.bind(
                    4,
                    "f4",
                    instance_buffer.mglo,
                    "3f",
                    15 * 4,
                    byte_stride,
                    1,
                    False,
                )
            self._write_uniform(
                program,
                "uWorld",
                self._matrix(packet.world_matrix),
            )
            self._write_frame_uniforms(
                program,
                frame,
                key,
                vertex_param0=vertex_param0,
                vertex_param1=vertex_param1,
                fixed_param0=packet.draw.material.fixed_param0,
                alpha_reference=alpha_reference / 255.0,
                parallel_direction=directions,
                parallel_diffuse=diffuse,
            )
            self._bind_textures(program, packet.resource_id, packet.bindings)
            self._bind_scene_and_shadow(key, frame, context)
            self._apply_state(
                additive,
                alpha_reference,
                program,
                packet.state,
                class_state=class_state,
                mirror=frame.mirror,
            )
            vao.render(self.ctx.TRIANGLES, vertices=6, instances=count)
        finally:
            if vao is not None:
                vao.release()
            for buffer in buffers:
                buffer.release()
            self._set_color_mask(15)
            self._clear_aux_samplers(key, len(packet.bindings))

    def _particle_instances(self, packet: ParticlePacket) -> np.ndarray:
        if len(packet.parameters) != PARTICLE_PARAMETER_COUNT:
            raise UnsupportedEffectProgram("particle draw 必须携带 236 个参数")
        end = packet.start + packet.count
        if packet.start < 0 or packet.count < 0:
            raise UnsupportedEffectProgram("particle draw range 越界")
        instances = np.zeros((packet.count, 11), dtype="f4")
        if packet.tangents is not None:
            tangents = np.asarray(packet.tangents, dtype="f4")
            if tangents.ndim != 1 or len(tangents) % 16 or end * 16 > len(tangents):
                raise UnsupportedEffectProgram(
                    "particle tangent stream 长度与粒子范围不匹配"
                )
            instances[:, :4] = tangents.reshape(-1, 16)[packet.start : end][:, :4]
        else:
            if not 0 <= packet.ring_index < len(self._rings):
                raise UnsupportedEffectProgram("particle ring index 越界")
            ring = self._rings[packet.ring_index]
            if end > len(ring):
                raise UnsupportedEffectProgram("particle draw range 越界")
            instances[:, :4] = ring[packet.start : end]
        if packet.births is not None:
            full_required = end * 7
            slice_required = packet.count * 7
            births = np.asarray(packet.births, dtype="f4")
            if (
                births.ndim == 1
                and len(births) == slice_required
                and len(births) < full_required
            ):
                instances[:, 4:11] = births.reshape(packet.count, 7)
            elif len(births) >= full_required:
                instances[:, 4:11] = births[packet.start * 7 : end * 7].reshape(
                    packet.count, 7
                )
            else:
                raise UnsupportedEffectProgram("particle birth ring 长度不足")
        return instances

    def _draw_particle(
        self,
        packet: ParticlePacket,
        frame: EffectGlFrame,
        context: EffectDrawContext | None = None,
    ) -> None:
        class_state, additive, alpha_reference = self._resolved_material_state(packet)
        instances = self._particle_instances(packet)
        if packet.parameters[2] != 0 and packet.births is None:
            raise UnsupportedEffectProgram("固定坐标 particle 需要 birth transform")
        key = _particle_program_key(packet, frame)
        program = self._effect_program(key)
        if packet.count == 0:
            return
        buffers: list[Any] = []
        vao = None
        try:
            instance_buffer = self.ctx.buffer(np.ascontiguousarray(instances).tobytes())
            index_buffer = self.ctx.buffer(_QUAD_INDICES.tobytes())
            buffers.extend((instance_buffer, index_buffer))
            vao = self.ctx.vertex_array(
                program,
                [],
                index_buffer=index_buffer,
                index_element_size=1,
            )
            # ModernGL 的公开 layout 字符串没有 divisor 语法；低层 bind 直接
            # 对应上游 vertexAttribPointer/vertexAttribDivisor(1) 的三条设置。
            stride = 11 * 4
            vao.mglo.bind(0, "f4", instance_buffer.mglo, "4f", 0, stride, 1, False)
            vao.mglo.bind(1, "f4", instance_buffer.mglo, "3f", 16, stride, 1, False)
            vao.mglo.bind(2, "f4", instance_buffer.mglo, "4f", 28, stride, 1, False)
            self._write_uniform(program, "uWorld", self._matrix(packet.world_matrix))
            soft_edge_distance = (
                float(packet.soft_edge_distance)
                if packet.soft_edge_distance is not None
                else 0.0
            )
            self._write_frame_uniforms(
                program,
                frame,
                key,
                vertex_param0=(0.0, 0.0, 0.0, 0.0),
                vertex_param1=(0.0, 0.0, 0.0, 0.0),
                fixed_param0=(
                    soft_edge_distance,
                    float(packet.refraction_parameter),
                    float(packet.rgb_scale),
                    0.0,
                ),
                alpha_reference=alpha_reference,
            )
            particle_uniform = self._uniform(program, "uParticles[0]")
            if particle_uniform is None:
                raise UnsupportedEffectProgram("particle shader 缺少 uParticles")
            particle_uniform.write(np.asarray(packet.parameters, dtype="f4").tobytes())
            bindings = packet.bindings or (packet.draw.binding,)
            self._bind_textures(program, packet.resource_id, bindings)
            self._bind_scene_and_shadow(key, frame, context)
            self._apply_state(
                additive,
                alpha_reference,
                program,
                packet.state,
                class_state=class_state,
                mirror=frame.mirror,
            )
            vao.render(
                self.ctx.TRIANGLES,
                vertices=len(_QUAD_INDICES),
                instances=packet.count,
            )
        finally:
            if vao is not None:
                vao.release()
            for buffer in buffers:
                buffer.release()
            self._set_color_mask(15)
            self._clear_aux_samplers(key, 1)

    def warm(self, keys: Sequence[_EffectProgramKey]) -> None:
        """预编译 program variant；与上游公共 renderer 一样幂等复用。"""
        if self._closed:
            raise RuntimeError("effect GL renderer 已关闭")
        for key in keys:
            if not isinstance(key, _EffectProgramKey):
                raise TypeError("effect warm key 必须是 _EffectProgramKey")
            self._effect_program(key)

    def prepare(
        self,
        packets: Sequence[EffectPacket],
        frame: EffectGlFrame,
    ) -> list[EffectGlDraw]:
        """为一帧 packet 建立 draw 描述；返回值保持 packet 到达顺序。"""
        if self._closed:
            raise RuntimeError("effect GL renderer 已关闭")
        if not isinstance(frame, EffectGlFrame):
            raise TypeError("effect frame 必须是 EffectGlFrame")
        self._validate_frame(frame)
        self._stamp += 1
        self._frame = frame
        self._frame_matrix = self._matrix(frame.row_major_view_projection)
        self._requires_depth_snapshot = False
        self._requires_color_snapshot = False
        entries: list[EffectGlDraw] = []
        for packet in packets:
            if type(packet.pass_index) is not int:
                raise ValueError("effect pass index 必须是整数")
            if type(packet.scene_mask) is not int or packet.scene_mask < 0:
                raise ValueError("effect packet sceneMask 必须是非负整数")
            if type(packet.order_key) is not int or not 0 <= packet.order_key <= 0xFFFF:
                raise ValueError("effect order key 必须是 u16")
            # 上游 mask 始终使用 prepare 的外层 frame；packet.frame 只替换相机与
            # sort-depth scope，不能让 packet 自己改变外层 sceneMask。
            if (packet.scene_mask & frame.scene_mask) == 0:
                continue
            packet_frame = packet.frame if packet.frame is not None else frame
            if not isinstance(packet_frame, EffectGlFrame):
                raise TypeError("packet.frame 必须是 EffectGlFrame")
            self._validate_frame(packet_frame)
            self._material_state(packet)
            if isinstance(packet, ParticlePacket):
                self._validate_bindings(
                    packet,
                    packet.bindings or (packet.draw.binding,),
                )
            else:
                self._validate_bindings(packet, packet.bindings)
            if isinstance(packet, (PrimitivePacket, BillboardPacket)):
                if isinstance(packet, PrimitivePacket):
                    if packet.topology not in {None, "lines", "points"}:
                        raise ValueError(
                            f"未知 effect primitive topology {packet.topology!r}"
                        )
                    if packet.topology == "points" and not (
                        packet.point_size is not None
                        and math.isfinite(packet.point_size)
                        and packet.point_size > 0
                    ):
                        raise ValueError(
                            "Effect points need a positive finite pixel diameter"
                        )
                    _p, _c, _uv, _secondary, normals = _primitive_attributes(packet)
                    _primitive_indices(packet)
                    if packet.draw.layout == 10 and (
                        normals is None or packet.normal_lights is None
                    ):
                        raise ValueError(
                            "Effect normal primitive streams disagree on their vertex count"
                        )
                    lights = packet.normal_lights if packet.draw.layout == 10 else ()
                    _direction, _diffuse, light_count = _parallel_lights(
                        lights,
                        owner="Effect primitive",
                    )
                    _prefix, _vp0, _vp1 = _primitive_context(packet)
                    uniform_color = bool(len(_c) and np.all(_c == _c[0]))
                    key = _primitive_program_key(
                        packet,
                        packet_frame,
                        uniform_color=uniform_color,
                        parallel_lights=light_count,
                    )
                else:
                    _direction, _diffuse, light_count = _parallel_lights(
                        packet.normal_lights,
                        owner="Effect billboard",
                    )
                    stride = 18 if packet.normal_lights is not None else 15
                    if len(packet.instances) % stride:
                        raise ValueError(
                            "Billboard instances disagree with their vertex layout"
                        )
                    _prefix, _vp0, _vp1 = _primitive_context(packet)
                    key = _primitive_program_key(
                        packet,
                        packet_frame,
                        uniform_color=False,
                        parallel_lights=light_count,
                    )
                if len(packet.world_matrix) != 16:
                    raise ValueError("effect world matrix 必须包含 16 项")
                depth = packet_frame.depth.primitive(
                    packet.sort_position,
                    packet.draw.sort_distance_offset,
                )
            else:
                if len(packet.parameters) != PARTICLE_PARAMETER_COUNT:
                    raise UnsupportedEffectProgram("particle draw 必须携带 236 个参数")
                self._particle_instances(packet)
                if packet.parameters[2] != 0 and packet.births is None:
                    raise UnsupportedEffectProgram(
                        "固定坐标 particle 需要 birth transform"
                    )
                if len(packet.world_matrix) != 16:
                    raise ValueError("effect world matrix 必须包含 16 项")
                key = _particle_program_key(packet, packet_frame)
                depth = packet_frame.depth.model(
                    packet.world_matrix[:12],
                    0.0,
                )
            if key.shadow and packet_frame.shadow is None:
                raise ValueError(
                    "A shadow-receiving effect needs its frame shadow maps"
                )
            depth = float(depth)
            if not math.isfinite(depth) or float(np.float32(depth)) != depth:
                raise ValueError("effect draw depth 必须是有限 binary32")
            if key.soft_edge:
                self._requires_depth_snapshot = True
            if key.refraction:
                self._requires_color_snapshot = True
            entries.append(
                EffectGlDraw(
                    source=packet,
                    frame=packet_frame,
                    pass_index=packet.pass_index,
                    key=packet.order_key,
                    depth=depth,
                    requires_depth_snapshot=key.soft_edge,
                    requires_color_snapshot=key.refraction,
                    _renderer=self,
                    _stamp=self._stamp,
                )
            )
        return entries

    @staticmethod
    def order(entries: Sequence[EffectGlDraw]) -> list[EffectGlDraw]:
        """按场景 pass 表与稳定 sort mode 返回 draw 顺序。"""
        return _order_effect_entries(entries)

    def draw(
        self,
        packets: Sequence[EffectPacket],
        frame: EffectGlFrame,
        context: EffectDrawContext | None = None,
    ) -> int:
        """独立绘制一帧 effect；主场景可改用 prepare 合并到自己的 draw queue。"""
        entries = self.order(self.prepare(packets, frame))
        for entry in entries:
            entry.draw(context)
        return len(entries)


__all__ = [
    "PARTICLE_PARAMETER_COUNT",
    "PARTICLE_REGISTER_COUNT",
    "EffectDepthOrder",
    "EffectDrawContext",
    "EffectFog",
    "EffectGlDraw",
    "EffectGlFrame",
    "EffectGlRenderer",
    "EffectProgramKey",
    "EffectShadow",
    "EffectSnapshot",
    "EffectTexturePngAsset",
    "EffectTexturePngSet",
    "EffectTexturePngSlot",
    "depth_particle_effect_state",
    "depth_primitive_effect_state",
    "load_effect_texture_pngs",
    "particle_tangent_rings",
    "upload_effect_texture_pngs",
]
