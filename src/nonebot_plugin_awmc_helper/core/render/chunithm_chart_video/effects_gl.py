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

当前只接收上游已经验证过的 effect 材质类、layout 4/5 与普通 particle。未知
layout、材质、sampler 或需要场景深度/颜色的路径都显式失败，不使用默认状态近似。
"""

from __future__ import annotations

import io
import math
import struct
import hashlib
from typing import TYPE_CHECKING, Any, Protocol, TypeAlias
from dataclasses import dataclass
from collections.abc import Mapping, Callable, Iterable, Sequence
from typing_extensions import Self

import numpy as np
from PIL import Image

from .gl_sampler import apply_sampler_address_modes
from .field_camera import FieldCameraFrame
from .effects_decoder import EffectFormatError
from .effects_program import UnsupportedEffectProgram
from .effects_runtime import EffectPacket, ParticlePacket, PrimitivePacket
from .effect_interpolation import EFFECT_COLOR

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

# 上游 effects/renderState.ts::PRIMITIVE_CLASSES。值依次为
# (material source flags, feature word 96, additive destination, alpha reference)。
_PRIMITIVE_STATES = {
    (0x2DE004, 0x4020): (True, 1),
    (0x2DE004, 0x4420): (True, 1),
    (0x2DE184, 0x4020): (True, 1),
    (0x2DE003, 0x4020): (False, 1),
}
# 上游 effects/renderState.ts::PARTICLE_CLASSES。
_PARTICLE_STATES = {
    0x2DE004: (True, 0),
}

_QUAD_INDICES = np.array([0, 1, 2, 1, 2, 3], dtype="u1")
_CORNER_ALPHA = np.array([0.0, 85.0 / 255.0, 170.0 / 255.0, 1.0], dtype="f4")

PngLevel: TypeAlias = bytes | Sequence[bytes]
TextureKey: TypeAlias = tuple[int, int]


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

    def __post_init__(self) -> None:
        if not isinstance(self.camera, FieldCameraFrame):
            raise TypeError("effect frame 必须使用已验证的 FieldCameraFrame")

    @property
    def row_major_view_projection(self) -> tuple[float, ...]:
        """直接复用场景 play camera，不允许 effect 另造 view-projection。"""
        return self.camera.row_major_view_projection

    @property
    def eye_position(self) -> tuple[float, float, float]:
        """直接复用同一 play camera 的 eye。"""
        return self.camera.eye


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
class _PrimitiveProgramKey:
    textures: int
    blend0: int
    blend1: int
    separate_uv: bool
    soft_edge: bool


@dataclass(slots=True)
class EffectGlDraw:
    """已 prepare 的一条 effect draw；可加入场景统一 draw queue。"""

    source: PrimitivePacket | ParticlePacket
    pass_index: int
    key: int
    depth: float
    _renderer: EffectGlRenderer
    _stamp: int

    def draw(self) -> int:
        if self._stamp != self._renderer._stamp:
            raise RuntimeError("已 prepare 的 effect draw 已失效")
        if isinstance(self.source, PrimitivePacket):
            self._renderer._draw_primitive(self.source)
        else:
            self._renderer._draw_particle(self.source)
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


def _primitive_vertices(
    packet: PrimitivePacket,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray | None]:
    draw = packet.draw
    if draw.layout not in {4, 5}:
        raise UnsupportedEffectProgram(
            f"effect primitive layout {draw.layout} 尚未实现"
        )
    if draw.vertex_count <= 0 or len(packet.vertices) != draw.vertex_count * 6:
        raise UnsupportedEffectProgram("effect primitive 顶点流长度不匹配")
    positions = np.empty((draw.vertex_count, 3), dtype="f4")
    colors = np.empty((draw.vertex_count, 4), dtype="f4")
    uvs = np.empty((draw.vertex_count, 2), dtype="f4")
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
    for index in range(draw.vertex_count):
        at = index * 6
        if packet.interpolated_positions is None:
            positions[index] = packet.vertices[at : at + 3]
        if packet.interpolated_colors is None:
            packed = packet.vertices[at + 3]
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
        uvs[index] = packet.vertices[at + 4 : at + 6]
    secondary = None
    if draw.layout == 5:
        if len(packet.secondary_uv) != draw.vertex_count * 2:
            raise UnsupportedEffectProgram("第二纹理 UV 长度不匹配")
        secondary = np.asarray(packet.secondary_uv, dtype="f4").reshape(
            draw.vertex_count,
            2,
        )
    return positions, colors, uvs, secondary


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


def _primitive_shaders(key: _PrimitiveProgramKey) -> tuple[str, str]:
    secondary_source = "aTexCoord1" if key.separate_uv else "aTexCoord"
    secondary_declaration = (
        "layout(location = 3) in vec2 aTexCoord1;" if key.separate_uv else ""
    )
    vertex = f"""#version 300 es
precision highp float;
layout(location = 0) in vec3 aPosition;
layout(location = 1) in vec4 aColor;
layout(location = 2) in vec2 aTexCoord;
{secondary_declaration}
uniform mat4 uWorld;
uniform mat4 uViewProjection;
uniform vec4 uScreenParam;
uniform vec4 uVertexParam0;
uniform vec4 uVertexParam1;
out vec4 vColor;
out vec2 vUv;
out vec2 vUv1;
out vec2 vUv2;
out vec4 vScreen;
void main() {{
  vec4 p = uViewProjection * uWorld * vec4(aPosition, 1.0);
  vColor = aColor;
  vUv = aTexCoord + uVertexParam0.zw;
  vUv1 = {secondary_source} + uVertexParam1.xy;
  vUv2 = {secondary_source} + uVertexParam1.zw;
  gl_Position = vec4(p.xy, 2.0 * p.z - p.w, p.w);
  vScreen = vec4(
    p.xy * vec2(0.5, -0.5) + 0.5 * p.w
      + 0.25 / uScreenParam.xy * p.w,
    p.zw
  );
}}
"""
    blend0 = key.blend0 if key.textures > 1 and key.blend0 else 0
    blend1 = key.blend1 if key.textures > 2 and key.blend1 else 0
    fragment = f"""#version 300 es
precision highp float;
in vec4 vColor;
in vec2 vUv;
in vec2 vUv1;
in vec2 vUv2;
in vec4 vScreen;
uniform sampler2D uTexture0;
uniform sampler2D uTexture1;
uniform sampler2D uTexture2;
uniform sampler2D uSceneDepth;
uniform vec4 uSystemParam;
uniform vec4 uFixedParam0;
uniform int uDepthFlipY;
uniform vec4 uDepthUvTransform;
uniform float uDepthBias;
out vec4 outColor;
{_MULTI_TEX_BLEND}
vec4 effectSoftEdge(
  vec4 color,
  float targetDepth,
  float fragmentDistance,
  vec4 systemParam,
  vec4 fixedParam0
) {{
  float distance = systemParam.w / (targetDepth + systemParam.z);
  color.a *= clamp(
    (distance - fragmentDistance) / fixedParam0.x,
    0.0,
    1.0
  );
  return color;
}}
void main() {{
  vec4 color = {"texture(uTexture0, vUv)" if key.textures else "vec4(1.0)"};
  {f"color = multiTexBlend(texture(uTexture1, vUv1), color, {blend0});" if blend0 else ""}
  {f"color = multiTexBlend(texture(uTexture2, vUv2), color, {blend1});" if blend1 else ""}
  color *= vColor;
  color.rgb *= uFixedParam0.z;
  {"vec2 depthUv = vScreen.xy / vScreen.w; if (uDepthFlipY != 0) depthUv.y = 1.0 - depthUv.y; depthUv = depthUv * uDepthUvTransform.xy + uDepthUvTransform.zw; color = effectSoftEdge(color, texture(uSceneDepth, depthUv).r, vScreen.w, uSystemParam, uFixedParam0);" if key.soft_edge else ""}
  if (any(greaterThan(color, vec4(999.9)))) color = vec4(0.0);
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


_PARTICLE_VERTEX = f"""#version 300 es
precision highp float;
layout(location = 0) in vec4 aTangent;
layout(location = 1) in vec3 aBirthPosition;
layout(location = 2) in vec4 aBirthRotation;
uniform vec3 uEyePosition;
uniform vec4 uCornerAlpha;
uniform vec4 uParticles[{PARTICLE_REGISTER_COUNT}];
{_PARTICLE}
uniform mat4 uWorld;
uniform mat4 uViewProjection;
uniform vec4 uVertexParam0;
uniform vec4 uVertexParam1;
out vec4 vColor;
out vec2 vUv;
out vec2 vUv1;
out vec2 vUv2;
out vec4 vScreen;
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
  gl_Position = vec4(p.xy, 2.0 * p.z - p.w, p.w);
  vScreen = vec4(p.xy * vec2(0.5, -0.5) + 0.5 * p.w, p.zw);
}}
"""

_PARTICLE_FRAGMENT = """#version 300 es
precision highp float;
in vec4 vColor;
in vec2 vUv;
uniform sampler2D uTexture0;
uniform vec4 uFixedParam0;
uniform float uDepthBias;
out vec4 outColor;
void main() {
  vec4 color = texture(uTexture0, vUv);
  color *= vColor;
  color.rgb *= uFixedParam0.z;
  if (any(greaterThan(color, vec4(999.9)))) color = vec4(0.0);
  outColor = color;
  gl_FragDepth = gl_FragCoord.z + uDepthBias;
}
"""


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
        mode = _PASS_SORT_MODES[pass_index]
        if mode == 3:
            group.sort(key=lambda entry: entry.depth)
        elif mode == 5:
            group.sort(key=lambda entry: entry.key)
        else:
            group.sort(key=lambda entry: (entry.key, -entry.depth))
        result.extend(group)
    return result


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
    ) -> None:
        self.ctx = ctx
        self._framebuffer = framebuffer
        self.maximum_particles = maximum_particles
        self._closed = False
        self._owned: list[Any] = []
        self._programs: dict[Any, Any] = {}
        self._textures: dict[TextureKey, Any] = {}
        self._texture_level_counts: dict[TextureKey, int] = {}
        self._samplers: dict[tuple[int, int, int, int, int], Any] = {}
        self._rings = particle_tangent_rings(maximum_particles)
        self._scene_depth: Any | None = None
        self._requires_depth_snapshot = False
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

    @property
    def requires_depth_snapshot(self) -> bool:
        """上一帧 prepare 是否包含 soft-edge primitive。"""
        return self._requires_depth_snapshot

    def _sampler(self, binding: Any, level_count: int) -> Any:
        sampler = binding.sampler
        if sampler.mip_filter != 0 or sampler.aniso_number != 1:
            raise UnsupportedEffectProgram("effect texture mip/anisotropy 尚未实现")

        def address_mode(value: int) -> int:
            if value == 0:
                return 1
            if value == 1:
                return 2
            if value == 2:
                return 3
            if value == 3:
                raise UnsupportedEffectProgram(
                    "effect sampler address mode 3 映射为无效的 4"
                )
            if value > 3:
                # publish.ts 将越界 wrap 钳到索引 2，即 clamp-to-edge。
                return 3
            raise UnsupportedEffectProgram(f"effect sampler address mode {value} 无效")

        if sampler.min_filter not in {0, 1} or sampler.mag_filter not in {0, 1}:
            raise UnsupportedEffectProgram(
                "effect sampler filter 2 会映射到上游拒绝的 filter"
            )
        address_u = address_mode(sampler.wrap_u)
        address_v = address_mode(sampler.wrap_v)
        key = (
            address_u,
            address_v,
            sampler.min_filter,
            sampler.mag_filter,
            level_count,
        )
        known = self._samplers.get(key)
        if known is not None:
            return known
        # publish.ts 先经 FILTER 表映射，samplerParameters 随后把默认 mipFilter=0
        # 映射成 mipFilter=1；因此 raw minFilter 0/1 分别是
        # NEAREST_MIPMAP_NEAREST / LINEAR_MIPMAP_NEAREST。
        min_filters = {
            0: self.ctx.NEAREST_MIPMAP_NEAREST,
            1: self.ctx.LINEAR_MIPMAP_NEAREST,
        }
        mag_filters = {
            0: self.ctx.NEAREST,
            1: self.ctx.LINEAR,
        }
        created = self.ctx.sampler(
            repeat_x=address_u == 1,
            repeat_y=address_v == 1,
            filter=(min_filters[key[2]], mag_filters[key[3]]),
            anisotropy=1.0,
            min_lod=0.0,
            # 上游 texStorage2D 的最后一层是 levels.length-1；夹住 LOD 可避免
            # build_mipmaps 生成但 manifest 未提供的尾层参与采样。
            max_lod=float(key[4] - 1),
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

    def _primitive_program(self, key: _PrimitiveProgramKey) -> Any:
        known = self._programs.get(key)
        if known is not None:
            return known
        vertex, fragment = _primitive_shaders(key)
        program = self.ctx.program(vertex_shader=vertex, fragment_shader=fragment)
        self._owned.append(program)
        self._set_uniform(program, "uTexture0", 0)
        self._set_uniform(program, "uTexture1", 1)
        self._set_uniform(program, "uTexture2", 2)
        self._set_uniform(program, "uSceneDepth", 3)
        self._programs[key] = program
        return program

    def _particle_program(self) -> Any:
        known = self._programs.get("particle")
        if known is not None:
            return known
        program = self.ctx.program(
            vertex_shader=_PARTICLE_VERTEX,
            fragment_shader=_PARTICLE_FRAGMENT,
        )
        self._owned.append(program)
        self._set_uniform(program, "uTexture0", 0)
        self._write_uniform(program, "uCornerAlpha", _CORNER_ALPHA)
        self._programs["particle"] = program
        return program

    @staticmethod
    def _set_uniform(program: Any, name: str, value: object) -> None:
        uniform = program.get(name, None)
        if uniform is None:
            return
        if isinstance(value, np.ndarray):
            uniform.write(np.ascontiguousarray(value).tobytes())
        else:
            uniform.value = value

    @staticmethod
    def _write_uniform(program: Any, name: str, value: Any) -> None:
        uniform = program.get(name, None)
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

    def _validate_frame(self, frame: EffectGlFrame) -> None:
        width, height = frame.viewport
        if width <= 0 or height <= 0:
            raise ValueError("effect viewport 必须为正")
        if len(frame.row_major_view_projection) != 16:
            raise ValueError("effect view-projection 必须包含 16 项")
        if len(frame.eye_position) != 3:
            raise ValueError("effect eye position 必须包含 3 项")
        if not all(
            math.isfinite(float(value)) for value in frame.row_major_view_projection
        ):
            raise ValueError("effect view-projection 必须有限")
        if not all(math.isfinite(float(value)) for value in frame.eye_position):
            raise ValueError("effect eye position 必须有限")

    @staticmethod
    def _material_state(packet: PrimitivePacket | ParticlePacket) -> tuple[bool, int]:
        if isinstance(packet, PrimitivePacket):
            material = packet.draw.material
            if material.environment_index not in {0, 1}:
                raise UnsupportedEffectProgram(
                    "effect refraction 需要场景颜色快照，尚未实现"
                )
            key = (material.source_flags, material.feature_word96)
            state = _PRIMITIVE_STATES.get(key)
            if state is None:
                raise UnsupportedEffectProgram(
                    "effect primitive material "
                    f"{material.source_flags:08x}/{material.feature_word96:08x} "
                    "不在上游支持集"
                )
            return state
        state = _PARTICLE_STATES.get(packet.draw.source_flags)
        if state is None:
            raise UnsupportedEffectProgram(
                f"effect particle material {packet.draw.source_flags:08x} 不在上游支持集"
            )
        return state

    def _apply_state(self, additive: bool) -> None:
        ctx = self.ctx
        ctx.enable(ctx.BLEND | ctx.DEPTH_TEST)
        ctx.disable(ctx.CULL_FACE)
        if self._framebuffer is not None:
            self._framebuffer.depth_mask = False
        ctx.depth_func = "<="
        ctx.color_mask = (True, True, True, True)
        if additive:
            ctx.blend_func = (ctx.SRC_ALPHA, ctx.ONE, ctx.ONE, ctx.ONE)
        else:
            ctx.blend_func = (
                ctx.SRC_ALPHA,
                ctx.ONE_MINUS_SRC_ALPHA,
                ctx.ONE,
                ctx.ONE,
            )
        ctx.blend_equation = (ctx.FUNC_ADD, ctx.FUNC_ADD)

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
            self._sampler(binding, self._texture_level_counts[texture_key]).use(unit)
            count += 1
        return count

    def _draw_primitive(self, packet: PrimitivePacket) -> None:
        draw = packet.draw
        _material = draw.material
        additive, alpha_reference = self._material_state(packet)
        if len(packet.texture_offsets) != 6:
            raise UnsupportedEffectProgram("effect texture offsets 必须有 6 项")
        blend0 = (draw.material.material_key[0] >> 26) & 15
        blend1 = draw.material.material_key[1] & 7
        key = _PrimitiveProgramKey(
            textures=len(packet.bindings),
            blend0=blend0,
            blend1=blend1,
            separate_uv=draw.layout == 5,
            soft_edge=draw.material.environment_index == 1,
        )
        program = self._primitive_program(key)
        scene_depth = self._scene_depth if key.soft_edge else None
        positions, colors, uvs, secondary = _primitive_vertices(packet)
        buffers: list[Any] = []
        vao = None
        try:
            position_buffer = self.ctx.buffer(np.ascontiguousarray(positions).tobytes())
            color_buffer = self.ctx.buffer(np.ascontiguousarray(colors).tobytes())
            uv_buffer = self.ctx.buffer(np.ascontiguousarray(uvs).tobytes())
            buffers.extend((position_buffer, color_buffer, uv_buffer))
            content: list[tuple[Any, str, str]] = [
                (position_buffer, "3f", "aPosition"),
                (color_buffer, "4f", "aColor"),
                (uv_buffer, "2f", "aTexCoord"),
            ]
            if secondary is not None:
                secondary_buffer = self.ctx.buffer(
                    np.ascontiguousarray(secondary).tobytes()
                )
                buffers.append(secondary_buffer)
                content.append((secondary_buffer, "2f", "aTexCoord1"))
            index_buffer = None
            if draw.strip:
                indices: list[int] = []
                for index in range(max(0, draw.vertex_count - 2)):
                    if index % 2:
                        indices.extend((index + 1, index, index + 2))
                    else:
                        indices.extend((index, index + 1, index + 2))
                index_data = np.asarray(indices, dtype="u4")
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
            self._write_uniform(program, "uViewProjection", self._frame_matrix)
            self._write_uniform(
                program,
                "uScreenParam",
                np.asarray(
                    (
                        self._frame.viewport[0] * 0.5,
                        self._frame.viewport[1] * 0.5,
                        0.0,
                        0.0,
                    ),
                    dtype="f4",
                ),
            )
            if key.soft_edge:
                if scene_depth is None:
                    raise UnsupportedEffectProgram(
                        "soft-edge effect 缺少 pass 16 场景深度快照"
                    )
                self._write_uniform(
                    program,
                    "uSystemParam",
                    np.asarray(
                        (
                            0.0,
                            0.0,
                            self._frame.camera.row_major_projection[10],
                            self._frame.camera.row_major_projection[11],
                        ),
                        dtype="f4",
                    ),
                )
                self._set_uniform(program, "uDepthFlipY", 1)
                self._write_uniform(
                    program,
                    "uDepthUvTransform",
                    np.asarray((1.0, 1.0, 0.0, 0.0), dtype="f4"),
                )
            self._write_uniform(
                program,
                "uVertexParam0",
                np.asarray(
                    (0.0, 0.0, packet.texture_offsets[0], packet.texture_offsets[1]),
                    dtype="f4",
                ),
            )
            self._write_uniform(
                program,
                "uVertexParam1",
                np.asarray(packet.texture_offsets[2:], dtype="f4"),
            )
            self._write_uniform(
                program,
                "uFixedParam0",
                np.asarray(draw.material.fixed_param0, dtype="f4"),
            )
            self._set_uniform(program, "uDepthBias", 0.0)
            self._set_uniform(program, "uAlphaTestEnabled", False)
            self._set_uniform(program, "uAlphaFunc", 8)
            self._set_uniform(program, "uAlphaRef", alpha_reference / 255.0)
            self._bind_textures(
                program,
                packet.resource_id,
                packet.bindings,
            )
            if scene_depth is not None:
                scene_depth.use(3)
            self._apply_state(additive)
            if index_buffer is None:
                vao.render(self.ctx.TRIANGLES, vertices=draw.vertex_count)
            else:
                vao.render(self.ctx.TRIANGLES, vertices=index_buffer.size // 4)
        finally:
            if vao is not None:
                vao.release()
            for buffer in buffers:
                buffer.release()
            self.ctx.clear_samplers(0, max(1, len(packet.bindings)))
            if key.soft_edge:
                self.ctx.clear_samplers(3, 1)

    def _particle_instances(self, packet: ParticlePacket) -> np.ndarray:
        if len(packet.parameters) != PARTICLE_PARAMETER_COUNT:
            raise UnsupportedEffectProgram("particle draw 必须携带 236 个参数")
        if not 0 <= packet.ring_index < len(self._rings):
            raise UnsupportedEffectProgram("particle ring index 越界")
        ring = self._rings[packet.ring_index]
        end = packet.start + packet.count
        if packet.start < 0 or packet.count <= 0 or end > len(ring):
            raise UnsupportedEffectProgram("particle draw range 越界")
        instances = np.zeros((packet.count, 11), dtype="f4")
        instances[:, :4] = ring[packet.start : end]
        if packet.births is not None:
            required = end * 7
            if len(packet.births) < required:
                raise UnsupportedEffectProgram("particle birth ring 长度不足")
            instances[:, 4:11] = np.asarray(
                packet.births[packet.start * 7 : end * 7],
                dtype="f4",
            ).reshape(packet.count, 7)
        return instances

    def _draw_particle(self, packet: ParticlePacket) -> None:
        additive, _alpha_reference = self._material_state(packet)
        instances = self._particle_instances(packet)
        if packet.parameters[2] != 0 and packet.births is None:
            raise UnsupportedEffectProgram("固定坐标 particle 需要 birth transform")
        program = self._particle_program()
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
            self._write_uniform(program, "uViewProjection", self._frame_matrix)
            self._write_uniform(
                program,
                "uEyePosition",
                np.asarray(self._frame.eye_position, dtype="f4"),
            )
            self._write_uniform(
                program,
                "uVertexParam0",
                np.asarray((0.0, 0.0, 0.0, 0.0), dtype="f4"),
            )
            self._write_uniform(
                program,
                "uVertexParam1",
                np.asarray((0.0, 0.0, 0.0, 0.0), dtype="f4"),
            )
            self._write_uniform(
                program,
                "uFixedParam0",
                np.asarray((0.0, 0.0, 1.0, 0.0), dtype="f4"),
            )
            self._set_uniform(program, "uDepthBias", 0.0)
            self._set_uniform(program, "uAlphaTestEnabled", False)
            self._set_uniform(program, "uAlphaFunc", 8)
            self._set_uniform(program, "uAlphaRef", 0.0)
            particle_uniform = program.get("uParticles[0]", None)
            if particle_uniform is None:
                particle_uniform = program.get("uParticles", None)
            if particle_uniform is None:
                raise UnsupportedEffectProgram("particle shader 缺少 uParticles")
            particle_uniform.write(np.asarray(packet.parameters, dtype="f4").tobytes())
            self._bind_textures(
                program,
                packet.resource_id,
                (packet.draw.binding,),
            )
            self._apply_state(additive)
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
            self.ctx.clear_samplers(0, 1)

    def prepare(
        self,
        packets: Sequence[EffectPacket],
        frame: EffectGlFrame,
    ) -> list[EffectGlDraw]:
        """为一帧 packet 建立 draw 描述；返回值保持 packet 到达顺序。"""
        if self._closed:
            raise RuntimeError("effect GL renderer 已关闭")
        self._validate_frame(frame)
        self._stamp += 1
        self._frame = frame
        self._frame_matrix = self._matrix(frame.row_major_view_projection)
        self._requires_depth_snapshot = False
        entries: list[EffectGlDraw] = []
        for packet in packets:
            if packet.pass_index not in _PASS_SORT_MODES:
                raise UnsupportedEffectProgram(
                    f"effect pass {packet.pass_index} 不在上游 pass 表"
                )
            if (
                not isinstance(packet.order_key, int)
                or not 0 <= packet.order_key <= 0xFFFF
            ):
                raise ValueError("effect order key 必须是 u16")
            self._material_state(packet)
            if isinstance(packet, PrimitivePacket):
                if packet.draw.material.environment_index == 1:
                    self._requires_depth_snapshot = True
                if len(packet.world_matrix) != 16:
                    raise ValueError("effect world matrix 必须包含 16 项")
                depth = frame.depth.primitive(
                    packet.sort_position,
                    packet.draw.sort_distance_offset,
                )
            else:
                if len(packet.world_matrix) != 16:
                    raise ValueError("effect world matrix 必须包含 16 项")
                depth = frame.depth.model(packet.world_matrix[:12], 0.0)
            depth = float(depth)
            if not math.isfinite(depth) or float(np.float32(depth)) != depth:
                raise ValueError("effect draw depth 必须是有限 binary32")
            entries.append(
                EffectGlDraw(
                    source=packet,
                    pass_index=packet.pass_index,
                    key=packet.order_key,
                    depth=depth,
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
    ) -> int:
        """独立绘制一帧 effect；主场景可改用 prepare 合并到自己的 draw queue。"""
        entries = self.order(self.prepare(packets, frame))
        for entry in entries:
            entry.draw()
        return len(entries)


__all__ = [
    "PARTICLE_PARAMETER_COUNT",
    "PARTICLE_REGISTER_COUNT",
    "EffectDepthOrder",
    "EffectGlDraw",
    "EffectGlFrame",
    "EffectGlRenderer",
    "EffectTexturePngAsset",
    "EffectTexturePngSet",
    "EffectTexturePngSlot",
    "load_effect_texture_pngs",
    "particle_tangent_rings",
    "upload_effect_texture_pngs",
]
