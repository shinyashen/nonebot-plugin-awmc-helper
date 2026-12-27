"""Stage 帧计划的真实 GL executor。

纯数据编译由 :mod:`stage_gpu_compiler` 完成；本模块只把 typed draw、离屏 target
与 post 顺序物化为 Mesa/桌面 OpenGL 调用，并复用主 GPU DeviceState、SamplerCache、
EffectGlRenderer 与 StagePost runtime。
"""

from __future__ import annotations

import math
import struct
from typing import Any
from dataclasses import dataclass
from collections.abc import Mapping, Sequence

import numpy as np

from .stage_gpu import (
    StageGpuDraw,
    StageGpuFrame,
    StageDrawContext,
    StageGpuRenderer,
    StageSamplerSlot,
    StageReflectionBinding,
)
from .effects_gl import (
    EffectFog,
    EffectShadow,
    EffectGlFrame,
    EffectGlRenderer,
    EffectDrawContext,
)
from .sort_depth import SortDepthEnvironment
from .field_camera import FieldCameraFrame
from .gpu_samplers import SamplerCache, sampler_parameters
from .gpu_snapshot import SnapshotBinding
from .stage_material import StageMaterial, stage_material, stage_uv_transforms
from .stage_model_gl import StageModelGl
from .effects_program import PrimitiveDraw, TextureBinding
from .effects_runtime import (
    ParallelLight,
    ParticlePacket,
    BillboardPacket,
    PrimitivePacket,
)
from .stage_post_plan import dof_depth_coefficients
from .gpu_device_state import (
    BLEND,
    ALPHA_TEST,
    DEPTH_TEST,
    DEPTH_WRITE,
    DeviceStateSet,
)
from .stage_model_skin import rest_pose, stage_shape_skin
from .stage_model_skin import compose_affine as skin_compose_affine
from .stage_motion_math import f32
from .stage_nodes_basic import StageWind, stage_wind_phases
from .stage_nodes_light import light_color, lighting_for_group
from .stage_nodes_model import stage_model_state
from .stage_render_pure import (
    RIM_DEPTH_EDGE_SHADER,
    RIM_MASK_GAUSS_SHADER,
)
from .gpu_texture_upload import TEXTURE_2D
from .stage_gpu_compiler import (
    StageMeshPayload,
    StageModelPayload,
    StageParticlePayload,
    StageStarParticlePayload,
    StageInstanceBatchPayload,
)
from .stage_gpu_provider import StageFrameResult
from .stage_post_runtime import (
    create_stage_post,
    create_post_program,
    create_post_sampler,
    create_post_surface,
    dispose_post_surface,
)
from .stage_post_moderngl import StagePostNativeGl, raw_gl_handle
from .stage_shadow_targets import StageShadowTargets
from .stage_instance_motion import instance_bone_layout

_IDENTITY = np.eye(4, dtype=np.float32).reshape(-1)
_ROLE_INDEX = {"base": 0, "field": 1}
_TEXTURE_UNITS = 13
_SHADOW_UNITS = (11, 12, 14)
_RIM_UNIT = 13
_ENVIRONMENT_CUBE_UNIT = 6
_DEPTH_COMPONENT24 = 0x81A6
_DEPTH_ATTACHMENT = 0x8D00
_FRAMEBUFFER_BINDING = 0x8CA6
_COLOR_BUFFER_BIT = 0x4000
_DEPTH_BUFFER_BIT = 0x0100
_FRAMEBUFFER = 0x8D40
_READ_FRAMEBUFFER = 0x8CA8
_DRAW_FRAMEBUFFER = 0x8CA9
_NEAREST = 0x2600
_LINEAR = 0x2601
_CLAMP_TO_EDGE = 0x812F
_TEXTURE_MIN_FILTER = 0x2801
_TEXTURE_MAG_FILTER = 0x2800
_TEXTURE_WRAP_S = 0x2802
_TEXTURE_WRAP_T = 0x2803
_TEXTURE_COMPARE_MODE = 0x884C
_NONE = 0
_RGBA8 = 0x8058
_RGBA = 0x1908
_UNSIGNED_BYTE = 0x1401
_DEPTH_TEST = 0x0B71
_BLEND = 0x0BE2
_CULL_FACE = 0x0B44
_SCISSOR_TEST = 0x0C11
_STENCIL_TEST = 0x0B90
_POLYGON_OFFSET_FILL = 0x8037
_ZERO = 0
_ONE = 1
_SRC_COLOR = 0x0300
_ONE_MINUS_SRC_COLOR = 0x0301
_SRC_ALPHA = 0x0302
_ONE_MINUS_SRC_ALPHA = 0x0303
_DST_ALPHA = 0x0304
_ONE_MINUS_DST_ALPHA = 0x0305
_DST_COLOR = 0x0306
_ONE_MINUS_DST_COLOR = 0x0307
_FUNC_ADD = 0x8006
_FUNC_SUBTRACT = 0x800A
_FUNC_REVERSE_SUBTRACT = 0x800B
_TRIANGLES = 0x0004
_LEQUAL = 0x0203
_COLOR_SCALE = f32(1.0 / 255.0)
_PRIMITIVE_BLEND_FACTORS = (
    _ZERO,
    _ONE,
    _SRC_COLOR,
    _ONE_MINUS_SRC_COLOR,
    _SRC_ALPHA,
    _ONE_MINUS_SRC_ALPHA,
    _DST_COLOR,
    _ONE_MINUS_DST_COLOR,
)
_UNIFORM_TYPES = {
    "float": "float",
    "int": "int",
    "bool": "bool",
    "vec2": "vec2",
    "vec3": "vec3",
    "vec4": "vec4",
}


def _vec3(value: Any, name: str) -> tuple[float, float, float]:
    values = tuple(float(item) for item in value)
    if len(values) != 3:
        raise ValueError(f"{name} 必须包含 3 项")
    return values[0], values[1], values[2]


def _vec4(value: Any, name: str) -> tuple[float, float, float, float]:
    values = tuple(float(item) for item in value)
    if len(values) != 4:
        raise ValueError(f"{name} 必须包含 4 项")
    return values[0], values[1], values[2], values[3]


def _matrix16(value: Any, name: str) -> tuple[float, ...]:
    values = tuple(float(item) for item in value)
    if len(values) != 16:
        raise ValueError(f"{name} 必须包含 16 项")
    return values


def _primitive_blend_factor(value: int) -> int:
    if not 0 <= value < len(_PRIMITIVE_BLEND_FACTORS):
        raise ValueError(f"Stage primitive blend factor {value} 不受支持")
    return _PRIMITIVE_BLEND_FACTORS[value]


def _primitive_pixel_offset(
    *,
    instanced: bool,
    fill: bool,
    width: int,
    height: int,
) -> tuple[float, float]:
    if instanced:
        # Screen particles keep the upstream wrapper's two half-pixel shifts.
        return -1.0 + 1920.0 * 0.5 / width, -1.0 + 1080.0 * 0.5 / height
    size_x = float(width if fill else 1920)
    size_y = float(height if fill else 1080)
    return -0.5 + size_x * 0.5 / width, -0.5 + size_y * 0.5 / height


@dataclass(frozen=True, slots=True)
class _StageDepthOrder:
    """把 Stage packet 已求值深度适配到 Effect renderer 排序接口。"""

    value: float

    def primitive(
        self,
        sort_position: Sequence[float],
        offset: float,
    ) -> float:
        return self.value

    def model(
        self,
        joint_matrix_3x4: Sequence[float],
        offset: float,
    ) -> float:
        return self.value


@dataclass(slots=True)
class _StageInstanceBatchView:
    """instance batch 在 model shader 中使用的已求值视图。"""

    shape_index: int
    instance: bool
    instance_group_key: str | None
    instance_group_flags: int
    instance_animation: Any
    diffuse: int | None
    specular: int | None
    instance_uv: tuple[float, float, float, float] | None
    instance_uv_feature: bool | None
    skin: Any
    palette: np.ndarray | None
    world: np.ndarray
    sort_world: np.ndarray
    model: Any
    shape: Any
    material: Any
    static_uv: Any
    uv_transforms: Any
    uv_offsets: tuple[float, ...] | None
    uv_mask: int
    influences: int
    sphere: np.ndarray | None
    box_center: np.ndarray
    box_size: np.ndarray


STAGE_PRIMITIVE_VERTEX = """#version 300 es
precision highp float;
layout(location=0) in vec3 position;
layout(location=1) in vec4 uv;
layout(location=2) in vec4 color;
layout(location=3) in vec4 extent;
uniform bool screenInstance;
uniform vec2 screenSize;
uniform vec2 screenOffset;
uniform vec2 uvOffset;
out vec2 vUv;
out vec4 vColor;
void main(){
  vec2 p=position.xy;
  vec2 tc=uv.xy;
  if(screenInstance){
    const int corners[6]=int[6](0,1,2,1,3,2);
    int corner=corners[gl_VertexID];
    vec2 offsets[4]=vec2[4](vec2(-extent.x,-extent.w),vec2(-extent.y,extent.z),
      vec2(extent.y,-extent.z),vec2(extent.x,extent.w));
    p+=offsets[corner];
    tc=vec2(corner<2?uv.x:uv.z,(corner&1)==0?uv.y:uv.w);
  }
  p+=screenOffset;
  gl_Position=vec4(p.x*2.0/screenSize.x-1.0,1.0-p.y*2.0/screenSize.y,-1.0,1.0);
  vUv=tc+uvOffset;
  vColor=color;
}"""

STAGE_PRIMITIVE_FRAGMENT = """#version 300 es
precision highp float;
uniform sampler2D image;
uniform bool hasImage;
in vec2 vUv;
in vec4 vColor;
out vec4 outputColor;
void main(){
  vec4 c=(hasImage?texture(image,vUv):vec4(1.0))*vColor;
  if(any(greaterThan(c,vec4(999.9))))c=vec4(0.0);
  outputColor=c;
}"""


class StageRawTexture:
    """可被 ModernGL/EffectGl 状态层调用的原生纹理包装。"""

    __slots__ = ("_disposed", "gl", "handle", "owned", "target")

    def __init__(
        self,
        gl: StagePostNativeGl,
        handle: int,
        *,
        target: int = TEXTURE_2D,
        owned: bool = False,
    ) -> None:
        self.gl = gl
        self.handle = int(handle)
        self.target = target
        self.owned = owned
        self._disposed = False

    def use(self, unit: int) -> None:
        if self._disposed:
            raise RuntimeError("Stage raw texture 已释放")
        self.gl.active_texture(0x84C0 + int(unit))
        self.gl.bind_texture(self.target, self.handle)

    def release(self) -> None:
        if self._disposed or not self.owned:
            return
        self._disposed = True
        self.gl.delete_texture(self.handle)

    def dispose(self) -> None:
        self.release()


class _RawSurface:
    __slots__ = ("framebuffer", "gl", "texture")

    def __init__(self, gl: StagePostNativeGl, handle: int, framebuffer: int) -> None:
        self.gl = gl
        self.texture = handle
        self.framebuffer = int(framebuffer)

    def release(self) -> None:
        if self.texture:
            self.gl.delete_texture(self.texture)
            self.texture = 0
        if self.framebuffer:
            self.gl.delete_framebuffer(self.framebuffer)
            self.framebuffer = 0


class _RawSnapshot:
    __slots__ = (
        "captured",
        "depth",
        "framebuffer",
        "gl",
        "height",
        "sampler",
        "texture",
        "width",
        "wrapper",
    )

    def __init__(
        self,
        gl: StagePostNativeGl,
        context: Any,
        width: int,
        height: int,
        *,
        depth: bool,
    ) -> None:
        self.gl = gl
        self.width = width
        self.height = height
        self.depth = depth
        self.captured: int | None = None
        self.sampler: Any | None = None
        self.texture = gl.create_texture()
        self.framebuffer = gl.create_framebuffer()
        if not self.texture or not self.framebuffer:
            raise RuntimeError("Stage snapshot allocation failed")
        try:
            gl.bind_texture(TEXTURE_2D, self.texture)
            gl.tex_storage_2d(
                TEXTURE_2D,
                1,
                _DEPTH_COMPONENT24 if depth else _RGBA8,
                width,
                height,
            )
            gl.tex_parameter_i(
                TEXTURE_2D,
                _TEXTURE_MIN_FILTER,
                _NEAREST if depth else _LINEAR,
            )
            gl.tex_parameter_i(
                TEXTURE_2D,
                _TEXTURE_MAG_FILTER,
                _NEAREST if depth else _LINEAR,
            )
            gl.tex_parameter_i(TEXTURE_2D, _TEXTURE_WRAP_S, _CLAMP_TO_EDGE)
            gl.tex_parameter_i(TEXTURE_2D, _TEXTURE_WRAP_T, _CLAMP_TO_EDGE)
            if depth:
                gl.tex_parameter_i(TEXTURE_2D, _TEXTURE_COMPARE_MODE, _NONE)
            gl.bind_texture(TEXTURE_2D, None)
            gl.bind_framebuffer(_FRAMEBUFFER, self.framebuffer)
            gl.framebuffer_texture_2d(
                _FRAMEBUFFER,
                _DEPTH_ATTACHMENT if depth else 0x8CE0,
                TEXTURE_2D,
                self.texture,
                0,
            )
            if depth:
                gl.draw_buffers((_NONE,))
            if gl.check_framebuffer_status(_FRAMEBUFFER) != 0x8CD5:
                raise RuntimeError("Stage snapshot is incomplete")
        except BaseException:
            self.release()
            raise
        self.sampler = context.sampler(
            repeat_x=False,
            repeat_y=False,
            filter=(
                context.NEAREST if depth else context.LINEAR,
                context.NEAREST if depth else context.LINEAR,
            ),
        )
        self.wrapper = StageRawTexture(gl, self.texture, owned=False)

    def capture(self, source_framebuffer: int) -> None:
        if self.captured == source_framebuffer:
            return
        self.captured = source_framebuffer
        self.gl.bind_framebuffer(_READ_FRAMEBUFFER, source_framebuffer)
        self.gl.bind_framebuffer(_DRAW_FRAMEBUFFER, self.framebuffer)
        self.gl.blit_framebuffer(
            0,
            0,
            self.width,
            self.height,
            0,
            0,
            self.width,
            self.height,
            _DEPTH_BUFFER_BIT if self.depth else _COLOR_BUFFER_BIT,
            _NEAREST,
        )
        self.gl.bind_framebuffer(_FRAMEBUFFER, source_framebuffer)

    @property
    def binding(self) -> SnapshotBinding:
        sampler = self.sampler
        if sampler is None:
            raise RuntimeError("Stage snapshot sampler 尚未初始化")
        return SnapshotBinding(self.wrapper, sampler)

    def release(self) -> None:
        sampler = self.sampler
        if sampler is not None:
            sampler.release()
            self.sampler = None
        if getattr(self, "texture", 0):
            self.gl.delete_texture(self.texture)
            self.texture = 0
        if getattr(self, "framebuffer", 0):
            self.gl.delete_framebuffer(self.framebuffer)
            self.framebuffer = 0


class _RimFilter:
    __slots__ = (
        "_blur_direction",
        "_blur_weights",
        "_edge_mono",
        "_edge_system",
        "_size",
        "blur",
        "edge",
        "gl",
        "linear",
        "nearest",
        "surfaces",
        "vao",
    )

    def __init__(self, gl: StagePostNativeGl) -> None:
        self.gl = gl
        self.edge = create_post_program(gl, RIM_DEPTH_EDGE_SHADER)
        self.blur = create_post_program(gl, RIM_MASK_GAUSS_SHADER)
        self.vao = gl.create_vertex_array()
        self.nearest = create_post_sampler(gl, gl.NEAREST)
        self.linear = create_post_sampler(gl, gl.LINEAR)
        self.surfaces: list[Any] = []
        self._size = (0, 0)
        self._edge_system = gl.get_uniform_location(
            self.edge.program,
            "systemParam",
        )
        self._edge_mono = gl.get_uniform_location(
            self.edge.program,
            "monochrome",
        )
        self._blur_direction = gl.get_uniform_location(
            self.blur.program,
            "direction",
        )
        self._blur_weights = gl.get_uniform_location(
            self.blur.program,
            "weights",
        )

    def _allocate(self, width: int, height: int) -> None:
        for surface in self.surfaces:
            dispose_post_surface(self.gl, surface)
        self.surfaces = []
        try:
            for _ in range(2):
                surface = create_post_surface(self.gl, width, height, _RGBA8)
                self.gl.bind_texture(TEXTURE_2D, surface.texture)
                self.gl.tex_parameter_i(
                    TEXTURE_2D,
                    _TEXTURE_MIN_FILTER,
                    _LINEAR,
                )
                self.gl.tex_parameter_i(
                    TEXTURE_2D,
                    _TEXTURE_MAG_FILTER,
                    _LINEAR,
                )
                for parameter in (_TEXTURE_WRAP_S, _TEXTURE_WRAP_T):
                    self.gl.tex_parameter_i(
                        TEXTURE_2D,
                        parameter,
                        _CLAMP_TO_EDGE,
                    )
                self.surfaces.append(surface)
            self._size = (width, height)
        except BaseException:
            for surface in self.surfaces:
                dispose_post_surface(self.gl, surface)
            self.surfaces = []
            raise

    def apply(
        self,
        depth: int,
        colour: int | None,
        width: int,
        height: int,
        projection: Sequence[float] | np.ndarray,
        min_diff: float,
        weights: Sequence[float],
    ) -> StageRawTexture:
        gl = self.gl
        if self._size != (width, height):
            self._allocate(width, height)
        gl.bind_vertex_array(self.vao)
        for capability in (
            _DEPTH_TEST,
            _BLEND,
            _CULL_FACE,
            _SCISSOR_TEST,
            _STENCIL_TEST,
        ):
            gl.disable(capability)
        gl.depth_mask(False)
        gl.color_mask(True, True, True, True)
        gl.viewport(0, 0, width, height)
        for index in range(3):
            output = self.surfaces[1 if index == 1 else 0]
            gl.bind_framebuffer(_FRAMEBUFFER, output.framebuffer)
            entry = self.edge if index == 0 else self.blur
            gl.use_program(entry.program)
            gl.uniform4f(
                entry.uniforms["textureSize0"],
                width,
                height,
                1.0 / width,
                1.0 / height,
            )
            if index == 0:
                gl.uniform1i(self._edge_mono, 0 if colour is not None else 1)
                if colour is not None:
                    gl.active_texture(gl.TEXTURE0)
                    gl.bind_texture(TEXTURE_2D, colour)
                    gl.bind_sampler(0, self.linear)
                gl.active_texture(gl.TEXTURE0 + 1)
                gl.bind_texture(TEXTURE_2D, depth)
                gl.bind_sampler(1, self.nearest)
                gl.uniform2fv(
                    self._edge_system,
                    dof_depth_coefficients(
                        tuple(
                            float(value)
                            for value in np.asarray(
                                projection,
                                dtype=np.float32,
                            ).reshape(-1)
                        )
                    ),
                )
                gl.uniform4f(
                    entry.uniforms["shaderParam0"],
                    min_diff,
                    0.0,
                    0.0,
                    0.0,
                )
            else:
                source = self.surfaces[0 if index == 1 else 1]
                gl.active_texture(gl.TEXTURE0)
                gl.bind_texture(TEXTURE_2D, source.texture)
                gl.bind_sampler(0, self.linear)
                gl.uniform2f(
                    self._blur_direction,
                    1.0 if index == 1 else 0.0,
                    1.0 if index == 2 else 0.0,
                )
                gl.uniform1fv(self._blur_weights, weights)
            gl.draw_arrays(_TRIANGLES, 0, 3)
        gl.bind_sampler(0, None)
        gl.bind_sampler(1, None)
        gl.bind_texture(TEXTURE_2D, None)
        gl.bind_vertex_array(None)
        return StageRawTexture(
            gl,
            self.surfaces[0].texture,
            owned=False,
        )

    def release(self) -> None:
        for surface in self.surfaces:
            dispose_post_surface(self.gl, surface)
        self.surfaces = []
        self.gl.delete_sampler(self.nearest)
        self.gl.delete_sampler(self.linear)
        self.gl.delete_vertex_array(self.vao)
        self.gl.delete_program(self.edge.program)
        self.gl.delete_program(self.blur.program)


class _RimTarget:
    __slots__ = ("_size", "colour", "depth", "filter", "gl")

    def __init__(self, gl: StagePostNativeGl) -> None:
        self.gl = gl
        self.colour: Any | None = None
        self.depth: _RawSurface | None = None
        self.filter = _RimFilter(gl)
        self._size = (0, 0)

    def _allocate(self, width: int, height: int) -> None:
        self.release_targets()
        gl = self.gl
        colour = create_post_surface(gl, width, height, _RGBA8)
        try:
            depth_texture = gl.create_texture()
            depth_framebuffer = gl.create_framebuffer()
            if not depth_texture or not depth_framebuffer:
                raise RuntimeError("Stage rim depth target allocation failed")
            gl.bind_texture(TEXTURE_2D, depth_texture)
            gl.tex_storage_2d(TEXTURE_2D, 1, _DEPTH_COMPONENT24, width, height)
            gl.tex_parameter_i(TEXTURE_2D, _TEXTURE_MIN_FILTER, _NEAREST)
            gl.tex_parameter_i(TEXTURE_2D, _TEXTURE_MAG_FILTER, _NEAREST)
            gl.tex_parameter_i(TEXTURE_2D, _TEXTURE_WRAP_S, _CLAMP_TO_EDGE)
            gl.tex_parameter_i(TEXTURE_2D, _TEXTURE_WRAP_T, _CLAMP_TO_EDGE)
            gl.bind_framebuffer(_FRAMEBUFFER, depth_framebuffer)
            gl.framebuffer_texture_2d(
                _FRAMEBUFFER,
                _DEPTH_ATTACHMENT,
                TEXTURE_2D,
                depth_texture,
                0,
            )
            gl.draw_buffers((_NONE,))
            if gl.check_framebuffer_status(_FRAMEBUFFER) != 0x8CD5:
                raise RuntimeError("Stage rim depth target is incomplete")
            self.depth = _RawSurface(gl, depth_texture, depth_framebuffer)
        except BaseException:
            dispose_post_surface(gl, colour)
            if self.depth is not None:
                self.depth.release()
                self.depth = None
            raise
        self.colour = colour
        self._size = (width, height)

    def begin(self, width: int, height: int) -> tuple[int, int]:
        if self._size != (width, height) or self.depth is None:
            self._allocate(width, height)
        assert self.colour is not None
        assert self.depth is not None
        gl = self.gl
        gl.bind_framebuffer(_FRAMEBUFFER, self.colour.framebuffer)
        gl.framebuffer_texture_2d(
            _FRAMEBUFFER,
            _DEPTH_ATTACHMENT,
            TEXTURE_2D,
            self.depth.texture,
            0,
        )
        gl.draw_buffers((0x8CE0,))
        gl.viewport(0, 0, width, height)
        gl.color_mask(True, True, True, True)
        gl.depth_mask(True)
        gl.clear_color(0.0, 0.0, 0.0, 1.0)
        gl.clear_depth(1.0)
        gl.clear(_COLOR_BUFFER_BIT | _DEPTH_BUFFER_BIT)
        return self.colour.framebuffer, self.depth.texture

    def release_targets(self) -> None:
        if self.colour is not None:
            dispose_post_surface(self.gl, self.colour)
            self.colour = None
        if self.depth is not None:
            self.depth.release()
            self.depth = None
        self._size = (0, 0)

    def dispose(self) -> None:
        self.release_targets()
        self.filter.release()


def _transpose_effect_matrix(
    value: Sequence[float] | np.ndarray,
) -> tuple[float, ...]:
    array = np.asarray(value, dtype=np.float32)
    if array.size != 16:
        raise ValueError("Stage effect matrix 必须是 16 项")
    return tuple(float(array[(index % 4) * 4 + index // 4]) for index in range(16))


def _packed_uniform(kind: str, value: Any) -> Any:
    return type(
        "_PackedUniform",
        (),
        {"type": kind, "value": value},
    )()


def _unpack_color(packed: int) -> tuple[float, float, float, float]:
    return (
        f32((packed & 255) * _COLOR_SCALE),
        f32(((packed >> 8) & 255) * _COLOR_SCALE),
        f32(((packed >> 16) & 255) * _COLOR_SCALE),
        f32(((packed >> 24) & 255) * _COLOR_SCALE),
    )


def _unpack_argb(packed: int) -> tuple[float, float, float, float]:
    return (
        f32(((packed >> 16) & 255) * _COLOR_SCALE),
        f32(((packed >> 8) & 255) * _COLOR_SCALE),
        f32((packed & 255) * _COLOR_SCALE),
        f32(((packed >> 24) & 255) * _COLOR_SCALE),
    )


def _field(value: Any, *names: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
        return default
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _scene_has_semantic(shape: Any, semantic: int, index: int = 0) -> bool:
    return any(
        int(getattr(element, "semantic", -1)) == semantic
        and int(getattr(element, "index", -1)) == index
        for element in getattr(shape, "layout", ())
    )


def _preprocess_instance_vertices(
    shape: Any,
    model: Any,
    skin: Any,
    mapping: tuple[int, ...],
) -> tuple[bytes, bool]:
    """逐字节移植 ``instanceVertexPreprocess.ts`` 的实例顶点预处理。"""

    def element(semantic: int) -> Any | None:
        return next(
            (
                item
                for item in shape.layout
                if int(item.semantic) == semantic and int(item.index) == 0
            ),
            None,
        )

    position = element(0)
    weight = element(1)
    secondary = element(2)
    if position is None or weight is None:
        raise ValueError("Stage instance shape 缺少 position/blendWeights")
    stride = int(shape.stride)
    source = bytes(shape.vertices)
    output = bytearray(source)
    count = len(source) // stride
    if count <= 0:
        raise ValueError("Stage instance shape 顶点数必须为正")
    position_offset = int(position.offset)
    weight_offset = int(weight.offset)
    secondary_offset = None if secondary is None else int(secondary.offset)
    second_weights = sum(
        1 for index in range(count) if output[index * stride + weight_offset + 2] != 0
    )
    blending = f32(second_weights / count) > f32(0.05)
    rest = rest_pose(model)
    matrices: list[np.ndarray] = []
    for bone, bind in zip(skin.bones, skin.binds, strict=True):
        matrices.append(
            skin_compose_affine(
                rest[bone],
                bind,
                np.zeros(12, dtype=np.float32),
            )
        )
    weight_offsets = [weight_offset]
    if secondary_offset is not None:
        weight_offsets.append(secondary_offset)

    def transform(
        matrix: np.ndarray,
        original: tuple[float, float, float],
        row: int,
    ) -> float:
        at = row * 4
        return f32(
            f32(
                f32(f32(matrix[at + 1] * original[1]) + f32(matrix[at] * original[0]))
                + f32(matrix[at + 2] * original[2])
            )
            + matrix[at + 3]
        )

    for index in range(count):
        base = index * stride
        at = base + position_offset
        original = _vec3(
            tuple(
                float(value)
                for value in np.frombuffer(
                    output,
                    dtype="<f4",
                    count=3,
                    offset=at,
                )
            ),
            "Stage instance vertex position",
        )
        accumulated = [0.0, 0.0, 0.0]
        for offset in weight_offsets:
            for influence in range(2):
                weight_value = output[base + offset + influence * 2]
                bone = output[base + offset + influence * 2 + 1]
                for row in range(3):
                    value = (
                        transform(matrices[bone], original, row)
                        if bone < len(matrices)
                        else original[row]
                    )
                    accumulated[row] = f32(
                        accumulated[row]
                        + f32(f32(value * weight_value) * f32(1.0 / 255.0))
                    )
        if mapping:
            high = 0
            for influence in range(2):
                at_index = base + weight_offset + influence * 2 + 1
                source_bone = output[at_index]
                target = mapping[source_bone] if source_bone < len(mapping) else 0
                output[at_index] = target % 255
                high |= int(target / 255) << (4 * influence)
            if not blending:
                output[base + weight_offset] = 255
            output[base + weight_offset + 2] = high
        for row in range(3):
            struct.pack_into("<f", output, at + row * 4, accumulated[row])
    return bytes(output), blending


class StageGlExecutor:
    """StageFrameExecutor 生产实现。"""

    def __init__(
        self,
        pack: Any,
        textures: Mapping[str, Any],
        cube_textures: Sequence[Any] = (),
    ) -> None:
        self.pack = pack
        self.source_textures = dict(textures)
        self.source_cube_textures = frozenset(cube_textures)
        self.context: Any | None = None
        self.framebuffer: Any | None = None
        self.gpu_gl: Any | None = None
        self.device_state: Any | None = None
        self.sampler_cache: SamplerCache | None = None
        self.width = 0
        self.height = 0
        self.raw_gl = StagePostNativeGl()
        self.stage_renderer: StageGpuRenderer | None = None
        self.model_gl: StageModelGl | None = None
        self.primitive_program: Any | None = None
        self.effect_renderer: EffectGlRenderer | None = None
        self.blank_texture: Any | None = None
        self.post: Any | None = None
        self._draw_bindings: dict[str, Any] = {}
        self._reflection_targets: dict[str, Any] = {}
        self._shadow_targets: dict[str, StageShadowTargets] = {}
        self._rim_targets: dict[str, _RimTarget] = {}
        self._motion_textures: dict[tuple[Any, ...], Any] = {}
        self._preprocessed: dict[tuple[Any, ...], tuple[bytes, bool]] = {}
        self._snapshots: list[_RawSnapshot] = []
        self._snapshot_depth: dict[int, _RawSnapshot] = {}
        self._snapshot_color: dict[int, _RawSnapshot] = {}
        self._shadow_state: dict[str, Any] = {}
        self._reflection_state: dict[str, Any] = {}
        self._rim_state: dict[str, StageRawTexture] = {}
        self._current_target_fbo = 0
        self._pending_post: Any | None = None
        self._active_frame: dict[str, Any] | None = None
        self._disposed = False

    @property
    def ready(self) -> bool:
        return self.context is not None

    def bind_context(
        self,
        *,
        context: Any,
        framebuffer: Any,
        gpu_gl: Any,
        device_state: Any,
        sampler_cache: SamplerCache,
        width: int,
        height: int,
    ) -> None:
        if self._disposed:
            raise RuntimeError("Stage GL executor 已关闭")
        self.context = context
        self.framebuffer = framebuffer
        self.gpu_gl = gpu_gl
        self.device_state = device_state
        self.sampler_cache = sampler_cache
        self.width = int(width)
        self.height = int(height)
        self.stage_renderer = StageGpuRenderer(gpu_gl, device_state, sampler_cache)
        self.model_gl = StageModelGl(context)
        self.primitive_program = context.program(
            vertex_shader=STAGE_PRIMITIVE_VERTEX,
            fragment_shader=STAGE_PRIMITIVE_FRAGMENT,
        )
        self.effect_renderer = EffectGlRenderer(
            context,
            framebuffer=framebuffer,
            maximum_particles=10_000,
            gpu_gl=gpu_gl,
            device_state=device_state,
            sampler_cache=sampler_cache,
        )
        self.blank_texture = context.texture(
            (1, 1),
            4,
            bytes((255, 255, 255, 255)),
        )
        self.post = create_stage_post(self.raw_gl)

    def _source_texture(self, key: str | None, fallback: Any | None) -> Any:
        if fallback is not None and hasattr(fallback, "use"):
            return fallback
        if key is not None and key in self.source_textures:
            return self.source_textures[key]
        raise RuntimeError(f"Stage texture {key!r} 尚未上传")

    def resolve_draw_binding(self, packet: Any) -> Any:
        key = str(packet.binding_key)
        known = self._draw_bindings.get(key)
        if known is not None:
            return known
        category = str(packet.category)
        if category == "primitive2d":

            def binding(draw_packet: Any, context: StageDrawContext) -> None:
                self._draw_primitive2d(draw_packet, context)
        elif category in {"solid", "ribbon", "particle", "star"}:

            def binding(draw_packet: Any, context: StageDrawContext) -> None:
                self._draw_effect_packet(draw_packet, context)
        else:

            def binding(draw_packet: Any, context: StageDrawContext) -> None:
                self._draw_model_packet(draw_packet, context)

        self._draw_bindings[key] = binding
        return binding

    def execute(self, plan: Any) -> StageFrameResult | StageGpuFrame:
        if self._disposed or self.context is None:
            raise RuntimeError("Stage GL executor 尚未绑定 GL context")
        self._reset_snapshots()
        self._execute_rims(plan)
        self._execute_shadows(plan)
        self._execute_reflections(plan, plan.shadows)
        self._execute_post_and_scenes(plan)
        return StageFrameResult(
            frame=StageGpuFrame(()), skipped=plan.diagnostics.skipped
        )

    # The remaining execution methods are below.

    def _execute_rims(self, plan: Any) -> None:
        device_state = self._require_device_state()
        active = {str(item.key) for item in plan.rims}
        for key in tuple(self._rim_targets):
            if key not in active:
                self._rim_targets.pop(key).dispose()
        self._rim_state.clear()
        for item in plan.rims:
            target = self._rim_targets.get(str(item.key))
            if target is None:
                target = self._rim_targets[str(item.key)] = _RimTarget(self.raw_gl)
            width = int(item.target.width)
            height = int(item.target.height)
            colour_fbo, depth_texture = target.begin(width, height)
            self._current_target_fbo = colour_fbo
            self._reset_snapshots()
            self._execute_draws(
                item.draws,
                lighting=item.lighting,
                wind=item.wind,
                viewport_scale=(width, height),
            )
            projection = _matrix16(
                item.source_camera.get(
                    "projection",
                    item.source_camera.get("view_projection", _IDENTITY),
                ),
                "Stage rim source projection",
            )
            mask = target.filter.apply(
                depth_texture,
                target.colour.texture
                if item.filter.colour_source and target.colour
                else None,
                width,
                height,
                projection,
                float(item.filter.min_diff),
                item.filter.weights,
            )
            self._rim_state[str(item.key)] = mask
            self._bind_main_framebuffer()
            device_state.invalidate()

    def _execute_shadows(self, plan: Any) -> None:
        device_state = self._require_device_state()
        active = {str(item.key) for item in plan.shadows}
        for key in tuple(self._shadow_targets):
            if key not in active:
                self._shadow_targets.pop(key).dispose()
        self._shadow_state.clear()
        for item in plan.shadows:
            key = str(item.key)
            targets = self._shadow_targets.get(key)
            if targets is None:
                targets = self._shadow_targets[key] = StageShadowTargets(self.raw_gl)
            targets.resize(len(item.cascades))
            textures: list[Any] = []
            matrices: list[tuple[float, ...]] = []
            moments: Any | None = None
            for cascade in item.cascades:
                width = int(cascade.width)
                height = int(cascade.height)
                depth = targets.begin(
                    int(cascade.index),
                    width,
                    height,
                    int(cascade.softness),
                )
                self._current_target_fbo = int(
                    targets._targets[cascade.index].framebuffer
                )
                self._reset_snapshots()
                self._execute_draws(
                    cascade.draws,
                    lighting=plan.request.lighting,
                    wind=plan.request.wind,
                    shadow=cascade,
                    viewport_scale=(width, height),
                )
                textures.append(
                    StageRawTexture(
                        self.raw_gl,
                        int(depth),
                        owned=False,
                    )
                )
                camera = cascade.camera
                matrices.append(
                    _matrix16(
                        camera.get(
                            "texture_matrix",
                            camera.get("view_projection", _IDENTITY),
                        ),
                        "Stage shadow texture matrix",
                    )
                )
                finished = targets.finish(int(cascade.index))
                if finished:
                    moments = StageRawTexture(
                        self.raw_gl,
                        int(finished),
                        target=0x8C1A,
                        owned=False,
                    )
            settings = item.settings
            self._shadow_state[key] = {
                "matrices": tuple(matrices),
                "textures": tuple(textures),
                "moments": moments,
                "color": tuple(light_color(int(settings.shadow_color))),
                "diffuse": tuple(light_color(int(settings.diffuse))),
                "specular": tuple(light_color(int(settings.specular))),
                "direction": tuple(float(value) for value in item.direction),
                "edge_hide": bool(settings.edge_hide),
                "softness": int(settings.softness),
                "color_shadow": int(settings.color_shadow),
            }
            self._bind_main_framebuffer()
            device_state.invalidate()

    def _execute_reflections(self, plan: Any, shadows: Sequence[Any]) -> None:
        device_state = self._require_device_state()
        gpu_gl = self.gpu_gl
        if gpu_gl is None:
            raise RuntimeError("Stage reflection 需要已绑定的 GPU context")
        active = {str(item.key) for item in plan.reflections}
        for key in tuple(self._reflection_targets):
            if key not in active:
                self._reflection_targets.pop(key).dispose()
        self._reflection_state.clear()
        for item in plan.reflections:
            key = str(item.key)
            target = self._reflection_targets.get(key)
            if target is None:
                from .stage_gpu import StageReflectionTarget

                target = StageReflectionTarget(gpu_gl)
                self._reflection_targets[key] = target
            width = int(item.target.width)
            height = int(item.target.height)
            texture = target.begin(
                width,
                height,
                str(item.target.format) == "rgba16f",
            )
            self._current_target_fbo = raw_gl_handle(target._framebuffer)
            self._reset_snapshots()
            self._execute_draws(
                item.draws,
                lighting=plan.request.lighting,
                wind=plan.request.wind,
                mirror=True,
                clip_plane=item.clip_plane,
                viewport_scale=(width, height),
            )
            target.finish()
            self._current_target_fbo = raw_gl_handle(self.framebuffer)
            self._reflection_state[key] = {
                "texture": texture,
                "plane": tuple(float(value) for value in item.clip_plane),
                "color": tuple(
                    float(value)
                    for value in item.reflection.get("color", (1.0, 1.0, 1.0))
                ),
                "refractive": float(item.reflection.get("refractive", 0.0)),
            }
            device_state.invalidate()

    def _execute_post_and_scenes(self, plan: Any) -> None:
        device_state = self._require_device_state()
        post = self.post
        assert post is not None
        width = int(plan.post.width)
        height = int(plan.post.height)
        post.begin(
            width,
            height,
            {"tick": plan.post.tick, "reset": plan.post.reset},
        )
        self._current_target_fbo = raw_gl_handle(post._scene.framebuffer)
        self._reset_snapshots()
        base_depth_needed = any(
            packet.requires_depth_snapshot for packet in plan.base.draws
        )
        base_depth, base_color = self._execute_draws(
            plan.base.back_draws,
            lighting=plan.base.lighting,
            wind=plan.base.wind,
            capture_alpha=plan.base.capture_alpha,
            viewport_scale=(width, height),
            depth_needed=base_depth_needed,
        )
        destination = raw_gl_handle(self.framebuffer)
        filters = sorted(
            plan.request.post.filters,
            key=lambda item: int(
                item.get("pass", 0)
                if isinstance(item, Mapping)
                else getattr(item, "pass", 0)
            ),
        )

        def after() -> None:
            self.raw_gl.viewport(0, 0, width, height)
            self.raw_gl.depth_mask(True)
            self.raw_gl.clear(_DEPTH_BUFFER_BIT)
            self._current_target_fbo = raw_gl_handle(post._scene.framebuffer)
            self._execute_draws(
                plan.base.front_draws,
                lighting=plan.base.lighting,
                wind=plan.base.wind,
                capture_alpha=plan.base.capture_alpha,
                viewport_scale=(width, height),
                front_only=True,
                depth_needed=base_depth_needed,
                depth_binding=base_depth,
                color_binding=base_color,
            )

        post.end(
            filters,
            destination,
            after if plan.base.front_draws else None,
            camera=plan.request.cameras.base_camera,
        )
        self._bind_main_framebuffer()
        self.raw_gl.viewport(0, 0, width, height)
        self.raw_gl.depth_mask(True)
        self.raw_gl.clear(_DEPTH_BUFFER_BIT)
        self._current_target_fbo = destination
        self._reset_snapshots()
        self._execute_draws(
            plan.field.draws,
            lighting=plan.field.lighting,
            wind=plan.field.wind,
            capture_alpha=plan.field.capture_alpha,
            viewport_scale=(width, height),
        )
        self._bind_main_framebuffer()
        self.raw_gl.viewport(0, 0, width, height)
        self.raw_gl.depth_mask(True)
        self.raw_gl.clear(_DEPTH_BUFFER_BIT)
        device_state.invalidate()

    def _require_device_state(self) -> Any:
        state = self.device_state
        if state is None:
            raise RuntimeError("Stage GL executor 尚未绑定 DeviceState")
        return state

    def _bind_main_framebuffer(self) -> None:
        self.raw_gl.bind_framebuffer(
            _FRAMEBUFFER,
            raw_gl_handle(self.framebuffer),
        )
        self._current_target_fbo = raw_gl_handle(self.framebuffer)

    def _reset_snapshots(self) -> None:
        for snapshot in self._snapshots:
            snapshot.release()
        self._snapshots.clear()
        self._snapshot_depth.clear()
        self._snapshot_color.clear()

    def _snapshot_for(
        self,
        *,
        depth: bool,
        width: int,
        height: int,
    ) -> _RawSnapshot:
        target = self._snapshot_depth if depth else self._snapshot_color
        known = target.get(self._current_target_fbo)
        if known is not None:
            known.capture(self._current_target_fbo)
            return known
        snapshot = _RawSnapshot(
            self.raw_gl,
            self.context,
            width,
            height,
            depth=depth,
        )
        self._snapshots.append(snapshot)
        target[self._current_target_fbo] = snapshot
        snapshot.capture(self._current_target_fbo)
        return snapshot

    def _execute_draws(
        self,
        draws: Sequence[Any],
        *,
        lighting: Mapping[str, Any],
        wind: Mapping[str, Any],
        shadow: Any | None = None,
        mirror: bool = False,
        clip_plane: tuple[float, float, float, float] | None = None,
        capture_alpha: bool = False,
        viewport_scale: tuple[int, int] | None = None,
        back_only: bool = False,
        front_only: bool = False,
        depth_needed: bool | None = None,
        depth_binding: SnapshotBinding | None = None,
        color_binding: SnapshotBinding | None = None,
    ) -> tuple[SnapshotBinding | None, SnapshotBinding | None]:
        if self.device_state is not None:
            self.device_state.invalidate()
        if viewport_scale is not None:
            sx = viewport_scale[0] / max(1, self.width)
            sy = viewport_scale[1] / max(1, self.height)
        else:
            sx = sy = 1.0
        snapshot_width = max(1, math.trunc(self.width * sx))
        snapshot_height = max(1, math.trunc(self.height * sy))
        executable = tuple(
            packet
            for packet in draws
            if not (back_only and packet.pass_index == 24)
            and not (front_only and packet.pass_index != 24)
        )
        if depth_needed is None:
            depth_needed = any(packet.requires_depth_snapshot for packet in executable)
        for packet in executable:
            if packet.requires_depth_snapshot and packet.pass_index < 16:
                raise RuntimeError("深度快照只服务 pass 16 及之后")
        for packet in executable:
            frame = self._frame_for(
                packet,
                lighting=lighting,
                wind=wind,
                shadow=shadow,
                mirror=mirror,
                clip_plane=clip_plane,
                capture_alpha=capture_alpha,
                viewport_scale=(sx, sy),
            )
            if depth_needed and depth_binding is None and packet.pass_index >= 16:
                depth_binding = self._snapshot_for(
                    depth=True,
                    width=snapshot_width,
                    height=snapshot_height,
                ).binding
            if packet.requires_color_snapshot and color_binding is None:
                color_binding = self._snapshot_for(
                    depth=False,
                    width=snapshot_width,
                    height=snapshot_height,
                ).binding
            context = StageDrawContext(
                depth=depth_binding,
                color=color_binding,
                lod_bias={},
                mirror=mirror,
                clip_plane=clip_plane,
            )
            self._active_frame = frame
            try:
                self.resolve_draw_binding(packet)(packet, context)
            finally:
                self._active_frame = None
        if depth_needed and depth_binding is None:
            # FrameHost 在遍历到 pass 16 时捕获，即使本段没有 pass 16 draw。
            depth_binding = self._snapshot_for(
                depth=True,
                width=snapshot_width,
                height=snapshot_height,
            ).binding
        return depth_binding, color_binding

    def _frame_for(
        self,
        packet: Any,
        *,
        lighting: Mapping[str, Any],
        wind: Mapping[str, Any],
        shadow: Any | None,
        mirror: bool,
        clip_plane: tuple[float, float, float, float] | None,
        capture_alpha: bool,
        viewport_scale: tuple[float, float],
    ) -> dict[str, Any]:
        lights = lighting_for_group(
            dict(lighting),
            int(packet.light_group),
            int(packet.pass_index),
        )
        fog = None
        if lights.get("fog"):
            value = lights["fog"]
            fog = EffectFog(
                int(value["mode"]),
                _vec4(value["range"], "Stage fog range"),
                _vec4(value["height"], "Stage fog height"),
                _vec3(value["color"], "Stage fog color"),
            )
        return {
            "lights": lights,
            "fog": fog,
            "wind": wind,
            "shadow": shadow,
            "mirror": mirror,
            "clip_plane": clip_plane,
            "capture_alpha": capture_alpha,
            "viewport_scale": viewport_scale,
        }

    def _viewport(self, packet: Any) -> tuple[int, int, int, int]:
        """返回纯编译器已按当前 target 求好的实际视口。"""

        x, y, width, height = (int(value) for value in packet.viewport)
        return x, y, max(1, width), max(1, height)

    def _draw_primitive2d(self, packet: Any, context: StageDrawContext) -> None:
        program = self.primitive_program
        ctx = self.context
        gpu = self.gpu_gl
        assert program is not None
        assert ctx is not None
        assert gpu is not None
        payload = packet.payload
        viewport = self._viewport(packet)
        previous_viewport = tuple(int(value) for value in ctx.viewport)
        ctx.viewport = viewport
        texture_req = packet.textures[0] if packet.textures else None
        textured = False
        texture = None
        if texture_req is not None and not texture_req.blank:
            texture = self._source_texture(
                texture_req.texture_key,
                texture_req.texture,
            )
            textured = True
        sampler = None
        if textured and texture_req is not None:
            assert self.gpu_gl is not None
            assert self.sampler_cache is not None
            sampler = self.sampler_cache.sampler_for(
                sampler_parameters(
                    self.gpu_gl.sampler,
                    texture_req.sampler,
                    f"Stage primitive {texture_req.name}",
                ),
                f"Stage primitive {texture_req.name}",
            )
        buffers: list[Any] = []
        vao = None
        stream: np.ndarray | None = None
        try:
            instanced = int(payload.screen_instances is not None)
            if instanced:
                assert payload.screen_instances is not None
                stream = np.ascontiguousarray(
                    payload.screen_instances,
                    dtype=np.float32,
                ).reshape(-1)
                if not len(stream) or len(stream) % 15:
                    raise ValueError("Stage screen particle instances 布局不合法")
                data_buffer = ctx.buffer(stream.tobytes())
                buffers.append(data_buffer)
                vao = ctx.vertex_array(program, [])
                stride = 15 * 4
                for location, fmt, offset in (
                    (0, "3f", 0),
                    (1, "4f", 11 * 4),
                    (2, "4f", 3 * 4),
                    (3, "4f", 7 * 4),
                ):
                    vao.mglo.bind(
                        location,
                        "f",
                        data_buffer.mglo,
                        fmt,
                        offset,
                        stride,
                        1,
                        False,
                    )
            else:
                positions = np.asarray(payload.positions, dtype=np.float32).reshape(
                    6,
                    3,
                )
                uvs = np.asarray(payload.uvs, dtype=np.float32).reshape(6, 2)
                colour = _unpack_argb(int(payload.colour))
                vertex = np.zeros((6, 9), dtype=np.float32)
                vertex[:, :3] = positions
                vertex[:, 3:5] = uvs
                vertex[:, 5:9] = colour
                data_buffer = ctx.buffer(np.ascontiguousarray(vertex).tobytes())
                buffers.append(data_buffer)
                vao = ctx.vertex_array(program, [])
                stride = 9 * 4
                for location, fmt, offset in (
                    (0, "3f", 0),
                    (1, "2f", 3 * 4),
                    (2, "4f", 5 * 4),
                ):
                    vao.mglo.bind(
                        location,
                        "f",
                        data_buffer.mglo,
                        fmt,
                        offset,
                        stride,
                        0,
                        False,
                    )
            if vao is None:
                raise RuntimeError("Stage primitive VAO allocation failed")
            viewport_width = max(1, viewport[2])
            viewport_height = max(1, viewport[3])
            fill = str(payload.kind) == "fill"
            screen_size = (
                (viewport_width, viewport_height) if fill else (1920.0, 1080.0)
            )
            pixel_offset = _primitive_pixel_offset(
                instanced=bool(instanced),
                fill=fill,
                width=viewport_width,
                height=viewport_height,
            )
            uv_offset = texture_req.offset if texture_req is not None else (0.0, 0.0)
            for name, value in (
                ("screenSize", screen_size),
                ("screenOffset", pixel_offset),
                ("uvOffset", uv_offset),
            ):
                uniform = program.get(name, None)
                if uniform is not None:
                    uniform.value = (float(value[0]), float(value[1]))
            for name, value in (
                ("image", 0),
                ("hasImage", int(textured)),
                ("screenInstance", instanced),
            ):
                uniform = program.get(name, None)
                if uniform is not None:
                    uniform.value = int(value)
            if textured and texture is not None:
                texture.use(0)
                if sampler is not None:
                    sampler.use(0)
            else:
                ctx.clear_samplers(0, 1)
            device = gpu.device
            device.disable(_CULL_FACE)
            state = packet.state
            if state.blend:
                device.enable(_BLEND)
                source = _primitive_blend_factor(int(state.source))
                destination = _primitive_blend_factor(int(state.destination))
                device.blend_func_separate(
                    source,
                    destination,
                    source,
                    destination,
                )
                operation = (
                    _FUNC_ADD,
                    _FUNC_SUBTRACT,
                    _FUNC_REVERSE_SUBTRACT,
                )[int(state.operation)]
                device.blend_equation_separate(operation, operation)
            else:
                device.disable(_BLEND)
            if state.depth_test:
                device.enable(_DEPTH_TEST)
                device.depth_func(_LEQUAL)
            else:
                device.disable(_DEPTH_TEST)
            device.depth_mask(bool(state.depth_write))
            mask = int(state.color_mask)
            device.color_mask(
                bool(mask & 1),
                bool(mask & 2),
                bool(mask & 4),
                bool(mask & 8),
            )
            if instanced:
                assert stream is not None
                vao.render(_TRIANGLES, vertices=6, instances=len(stream) // 15)
            else:
                vao.render(_TRIANGLES, vertices=6)
            device.color_mask(True, True, True, True)
            device.depth_mask(True)
            if self.device_state is not None:
                self.device_state.invalidate()
        finally:
            if vao is not None:
                vao.release()
            for buffer in buffers:
                buffer.release()
            ctx.clear_samplers(0, 1)
            ctx.viewport = previous_viewport

    # Effect and model draw methods below.

    def _effect_frame(self, packet: Any) -> EffectGlFrame:
        camera = packet.camera
        environment = dict(_field(camera, "environment", default={}) or {})
        view = _matrix16(
            _field(camera, "view", default=_IDENTITY),
            "Stage effect view",
        )
        projection = _matrix16(
            _field(camera, "projection", default=_IDENTITY),
            "Stage effect projection",
        )
        view_projection = _matrix16(
            _field(
                camera,
                "view_projection",
                "viewProjection",
                default=_IDENTITY,
            ),
            "Stage effect view-projection",
        )
        position = _vec3(
            (
                _field(camera, "position", default=None)
                or environment.get("eye", (0.0, 0.0, 0.0))
            ),
            "Stage effect camera position",
        )
        up = _vec3(
            environment.get("up", (0.0, 1.0, 0.0)),
            "Stage effect camera up",
        )
        field_camera = FieldCameraFrame(
            view,
            projection,
            view_projection,
            position,
            up,
            SortDepthEnvironment(0x037F, 0x1F80),
            "stage",
            "stage",
        )
        active = self._active_frame or {}
        scale = active.get("viewport_scale", (1.0, 1.0))
        target_width = max(1, math.trunc(self.width * scale[0]))
        target_height = max(1, math.trunc(self.height * scale[1]))
        x, y, width, height = self._viewport(packet)
        depth = _StageDepthOrder(float(packet.depth))
        shadow = None
        if packet.shadow_key is not None:
            known = self._shadow_state.get(str(packet.shadow_key))
            if known is not None:
                shadow = EffectShadow(
                    matrices=known["matrices"],
                    textures=known["textures"],
                    moments=known["moments"],
                    color=known["color"],
                    edge_hide=known["edge_hide"],
                    softness=known["softness"],
                )
        return EffectGlFrame(
            viewport=(target_width, target_height),
            camera=field_camera,
            depth=depth,
            fog=active.get("fog"),
            shadow=shadow,
            depth_uv_transform=(
                width / target_width,
                height / target_height,
                x / target_width,
                y / target_height,
            ),
            mirror=bool(active.get("mirror") or packet.mirror),
        )

    def _effect_lights(self) -> tuple[ParallelLight, ...]:
        active = self._active_frame or {}
        lights = active.get("lights") or {}
        return tuple(
            ParallelLight(
                _vec3(light["direction"], "Effect parallel light direction"),
                _vec3(light["diffuse"], "Effect parallel light diffuse"),
            )
            for light in lights.get("parallel", ())
        )

    def _bind_effect_texture(self, packet: Any, unit: int, req: Any) -> Any:
        renderer = self.effect_renderer
        context = self.context
        if renderer is None or context is None:
            raise RuntimeError("Stage effect renderer 尚未初始化")
        role = _ROLE_INDEX[str(packet.role)]
        if req.blank:
            texture = self.blank_texture
        else:
            texture = self._source_texture(req.texture_key, req.texture)
        renderer._textures[(role, int(unit))] = texture
        renderer._texture_level_counts[(role, int(unit))] = int(
            getattr(texture, "levels", 1)
        )
        return texture

    def _effect_packet_for(
        self,
        packet: Any,
    ) -> PrimitivePacket | ParticlePacket | BillboardPacket:
        role = _ROLE_INDEX[str(packet.role)]
        payload = packet.payload
        requirements = tuple(packet.textures)
        if isinstance(payload, StageMeshPayload):
            nonblank = [req for req in requirements if not req.blank]
            for req in nonblank:
                self._bind_effect_texture(packet, int(req.unit), req)
            offsets = [0.0] * 6
            bindings: list[TextureBinding] = []
            for req in nonblank:
                offsets[int(req.unit) * 2 : int(req.unit) * 2 + 2] = [
                    float(req.offset[0]),
                    float(req.offset[1]),
                ]
                bindings.append(self._effect_binding(req, int(req.unit)))
            material = payload.draw.material
            draw = PrimitiveDraw(
                node=packet.node,
                layout=int(payload.draw.layout),
                strip=bool(payload.draw.strip),
                vertex_count=int(payload.draw.vertex_count),
                element_offsets=tuple(int(req.unit) for req in nonblank),
                slots=tuple((binding,) for binding in bindings),
                animated_texture_offsets=False,
                material=material,
                layer=0,
                priority=0,
                order_key=int(packet.key),
                sort_distance_offset=int(payload.draw.sort_distance_offset),
            )
            vertices = (
                payload.normal_vertices
                if payload.normal_vertices is not None
                else payload.vertices
            )
            normal_lights = (
                self._effect_lights() if int(payload.draw.layout) == 10 else None
            )
            return PrimitivePacket(
                resource_id=role,
                instance_id=int(getattr(packet.node, "ordinal", 0)),
                interpolation_key=packet.label,
                node=packet.node,
                draw=draw,
                world_matrix=_transpose_effect_matrix(payload.world),
                sort_position=(0.0, 0.0, 0.0),
                vertices=tuple(
                    int(value) if isinstance(value, (int, np.integer)) else float(value)
                    for value in np.asarray(vertices).reshape(-1)
                ),
                texture_offsets=tuple(offsets),
                secondary_uv=(),
                bindings=tuple(bindings),
                layer=0,
                priority=0,
                order_key=int(packet.key),
                pass_index=int(packet.pass_index),
                shadow=packet.shadow_key is not None,
                normal_lights=normal_lights,
                state=packet.state,
            )
        if isinstance(payload, StageParticlePayload):
            requirement = requirements[0]
            self._bind_effect_texture(packet, 0, requirement)
            binding = self._effect_binding(requirement, 0)
            return ParticlePacket(
                resource_id=role,
                instance_id=int(getattr(packet.node, "ordinal", 0)),
                interpolation_key=packet.label,
                node=packet.node,
                draw=payload.draw,
                world_matrix=_transpose_effect_matrix(payload.world_matrix),
                parameters=tuple(float(value) for value in payload.parameters),
                births=payload.births,
                start=int(payload.start),
                count=int(payload.count),
                ring_index=int(payload.ring),
                layer=0,
                priority=0,
                order_key=int(packet.key),
                pass_index=int(packet.pass_index),
                shadow=packet.shadow_key is not None,
                soft_edge_distance=payload.draw.soft_edge_distance,
                rgb_scale=payload.draw.rgb_scale,
                refraction_mode=payload.draw.refraction_mode,
                refraction_parameter=payload.draw.refraction_parameter,
                material_fog=(int(payload.draw.feature_word144) & 0x4000) == 0,
                state=packet.state,
                bindings=(binding,),
            )
        if isinstance(payload, StageStarParticlePayload):
            requirement = requirements[0]
            self._bind_effect_texture(packet, 0, requirement)
            binding = self._effect_binding(requirement, 0)
            offsets = [0.0] * 6
            offsets[:2] = [
                float(requirement.offset[0]),
                float(requirement.offset[1]),
            ]
            material = packet.material
            world_matrix = _transpose_effect_matrix(payload.world_matrix)
            if payload.mode == "points":
                assert payload.positions is not None
                assert payload.colors is not None
                positions = np.asarray(payload.positions, dtype=np.float32).reshape(
                    -1,
                    3,
                )
                colours = np.asarray(payload.colors, dtype=np.float32).reshape(
                    -1,
                    4,
                )
                count = len(positions)
                draw = PrimitiveDraw(
                    node=packet.node,
                    layout=4,
                    strip=False,
                    vertex_count=count,
                    element_offsets=(0,),
                    slots=((binding,),),
                    animated_texture_offsets=False,
                    material=material,
                    layer=0,
                    priority=0,
                    order_key=int(packet.key),
                    sort_distance_offset=0,
                )
                return PrimitivePacket(
                    resource_id=role,
                    instance_id=int(getattr(packet.node, "ordinal", 0)),
                    interpolation_key=packet.label,
                    node=packet.node,
                    draw=draw,
                    world_matrix=world_matrix,
                    sort_position=(0.0, 0.0, 0.0),
                    vertices=(0.0,) * (count * 6),
                    texture_offsets=tuple(offsets),
                    secondary_uv=(),
                    bindings=(binding,),
                    layer=0,
                    priority=0,
                    order_key=int(packet.key),
                    pass_index=int(packet.pass_index),
                    shadow=packet.shadow_key is not None,
                    state=packet.state,
                    topology="points",
                    point_size=float(payload.point_size),
                    interpolated_positions=tuple(
                        float(value) for value in positions.reshape(-1)
                    ),
                    interpolated_colors=tuple(
                        float(value) for value in colours.reshape(-1)
                    ),
                )
            assert payload.instances is not None
            layout = 10 if payload.normal is not None else 4
            draw = PrimitiveDraw(
                node=packet.node,
                layout=layout,
                strip=False,
                vertex_count=6,
                element_offsets=(0,),
                slots=((binding,),),
                animated_texture_offsets=False,
                material=material,
                layer=0,
                priority=0,
                order_key=int(packet.key),
                sort_distance_offset=0,
            )
            return BillboardPacket(
                resource_id=role,
                instance_id=int(getattr(packet.node, "ordinal", 0)),
                interpolation_key=packet.label,
                node=packet.node,
                draw=draw,
                world_matrix=world_matrix,
                sort_position=(0.0, 0.0, 0.0),
                texture_offsets=tuple(offsets),
                bindings=(binding,),
                instances=tuple(
                    float(value) for value in np.asarray(payload.instances).reshape(-1)
                ),
                layer=0,
                priority=0,
                order_key=int(packet.key),
                pass_index=int(packet.pass_index),
                normal_lights=(
                    self._effect_lights() if payload.normal is not None else None
                ),
                shadow=packet.shadow_key is not None,
                state=packet.state,
            )
        raise TypeError(f"未知 Stage effect payload {type(payload).__name__}")

    @staticmethod
    def _effect_binding(requirement: Any, resource_index: int) -> TextureBinding:
        sampler = requirement.sampler
        if sampler is None:
            raise ValueError("Stage effect texture requirement 缺少 sampler")
        return TextureBinding(
            element_offset=0,
            reference_ordinal=0,
            resource_index=int(resource_index),
            reference_value=0,
            parameter_words=(),
            sampler=sampler,
        )

    def _draw_effect_packet(self, packet: Any, context: StageDrawContext) -> None:
        renderer = self.effect_renderer
        ctx = self.context
        assert renderer is not None
        assert ctx is not None
        viewport = self._viewport(packet)
        previous_viewport = tuple(int(value) for value in ctx.viewport)
        ctx.viewport = viewport
        try:
            frame = self._effect_frame(packet)
            effect_packet = self._effect_packet_for(packet)
            renderer.draw(
                (effect_packet,),
                frame,
                EffectDrawContext(
                    depth=context.depth,
                    color=context.color,
                ),
            )
        finally:
            ctx.viewport = previous_viewport

    def _model_metadata(
        self,
        packet: Any,
    ) -> tuple[Any, Any, Any, tuple[Any, ...]]:
        payload = packet.payload
        if isinstance(payload, StageModelPayload):
            return payload.model, payload.shape, payload.material, ()
        if isinstance(payload, StageInstanceBatchPayload):
            members = tuple(payload.members)
            if not members:
                raise ValueError("Stage instance batch 为空")
            first = members[0]
            state = stage_model_state(first.node)
            if state is None or not state.resources:
                raise ValueError("Stage instance batch member 缺少 model resource")
            role = str(packet.role)
            model = self.pack.model(role, int(state.resources[0]))
            if model is None:
                raise ValueError("Stage instance batch model resource 缺失")
            parts = str(packet.binding_key).split(":")
            ref = int(parts[2]) if len(parts) > 2 else -1
            shape = next((item for item in model.shapes if item.ref == ref), None)
            if shape is None and model.shapes:
                shape = model.shapes[0]
            if shape is None:
                raise ValueError("Stage instance batch shape 缺失")
            material = packet.material
            if not isinstance(material, StageMaterial):
                material = stage_material(shape)
            return model, shape, material, members
        raise TypeError(f"模型 draw 收到未知 payload {type(payload).__name__}")

    def _model_view(
        self,
        packet: Any,
        members: tuple[Any, ...],
    ) -> Any:
        if isinstance(packet.payload, StageModelPayload):
            return packet.payload
        first = members[0]
        state = stage_model_state(first.node)
        group = None if state is None else state.instance_group
        return _StageInstanceBatchView(
            shape_index=next(
                (
                    index
                    for index, shape in enumerate(
                        getattr(
                            self.pack.model(str(packet.role), int(state.resources[0])),
                            "shapes",
                            (),
                        )
                    )
                    if shape.ref == int(str(packet.binding_key).split(":")[2])
                ),
                0,
            )
            if state is not None and state.resources
            else 0,
            instance=True,
            instance_group_key=(
                f"instance:{group.get('flags', 0)}:{group.get('order', 0)}"
                if group is not None
                else None
            ),
            instance_group_flags=int(group.get("flags", 0)) if group else 0,
            instance_animation=first.instance_animation,
            diffuse=first.diffuse,
            specular=None,
            instance_uv=first.instance_uv,
            instance_uv_feature=None,
            skin=None,
            palette=None,
            world=first.world,
            sort_world=first.sort_world,
            model=None,
            shape=None,
            material=None,
            static_uv=None,
            uv_transforms=None,
            uv_offsets=None,
            uv_mask=0,
            influences=0,
            sphere=first.sphere,
            box_center=np.zeros(3, dtype=np.float32),
            box_size=np.zeros(3, dtype=np.float32),
        )

    def _instance_motion_texture(self, animation: Any) -> Any:
        if animation is None:
            return None
        key = (
            tuple(id(clip.source) for clip in animation.clips),
            int(animation.width),
            int(animation.height),
            int(animation.bones),
        )
        known = self._motion_textures.get(key)
        if known is not None:
            return known
        context = self.context
        if context is None:
            raise RuntimeError("Stage instance motion 需要 GL context")
        pixels = np.asarray(animation.pixels, dtype=np.uint16)
        expected = int(animation.width) * int(animation.height) * 4
        if pixels.size != expected:
            raise ValueError("Stage instance motion 像素数不匹配")
        texture = context.texture(
            (int(animation.width), int(animation.height)),
            4,
            dtype="f2",
        )
        texture.write(np.ascontiguousarray(pixels, dtype="<u2").tobytes())
        texture.filter = (context.NEAREST, context.NEAREST)
        texture.repeat_x = False
        texture.repeat_y = False
        self._motion_textures[key] = texture
        return texture

    def _animation_frame(
        self,
        animation: Any,
        width: int,
    ) -> tuple[float, float, float]:
        if animation is None:
            return (0.0, 0.0, 1.0)
        selected = animation.selected_source
        clip = next(
            (item for item in animation.clips if item.source is selected),
            None,
        )
        if clip is None:
            raise ValueError("Stage instance motion 缺少当前 clip")
        position = f32(clip.offset + float(animation.selected_frame))
        coordinate = f32(position / width)
        previous_coordinate = coordinate
        if float(animation.weight) < 1.0:
            previous_source = animation.previous_source
            previous_clip = next(
                (item for item in animation.clips if item.source is previous_source),
                None,
            )
            previous_offset = 0 if previous_clip is None else previous_clip.offset
            previous_position = f32(previous_offset + float(animation.previous_frame))
            previous_coordinate = f32(previous_position / width)
        return (
            coordinate,
            previous_coordinate,
            float(animation.weight) if float(animation.weight) < 1.0 else 1.0,
        )

    def _instance_stream(
        self,
        members: tuple[Any, ...],
        width: int,
    ) -> np.ndarray:
        stream = np.zeros((len(members), 27), dtype=np.float32)
        for index, member in enumerate(members):
            stream[index, :16] = np.asarray(member.world, dtype=np.float32)
            stream[index, 16:20] = _unpack_color(
                0xFFFFFFFF if member.diffuse is None else int(member.diffuse)
            )
            stream[index, 20:24] = (
                (0.0, 0.0, 1.0, 1.0)
                if member.instance_uv is None
                else tuple(float(value) for value in member.instance_uv)
            )
            animation = member.instance_animation
            if animation is not None:
                stream[index, 24:27] = self._animation_frame(
                    animation,
                    width,
                )
            else:
                stream[index, 24:27] = (0.0, 0.0, 1.0)
        return stream

    def _draw_model_packet(
        self,
        packet: Any,
        draw_context: StageDrawContext,
    ) -> None:
        model_gl = self.model_gl
        stage_renderer = self.stage_renderer
        assert model_gl is not None
        assert stage_renderer is not None
        model, shape, material, members = self._model_metadata(packet)
        payload = packet.payload
        view = (
            payload
            if isinstance(payload, StageModelPayload)
            else self._model_view(packet, members)
        )
        instanced = isinstance(payload, StageInstanceBatchPayload) or (
            isinstance(payload, StageModelPayload) and payload.instance
        )
        skin = (
            payload.skin
            if isinstance(payload, StageModelPayload)
            else stage_shape_skin(model, shape)
        )
        first_animation = (
            payload.instance_animation
            if isinstance(payload, StageModelPayload)
            else next(
                (
                    member.instance_animation
                    for member in members
                    if member.instance_animation is not None
                ),
                None,
            )
        )
        vertices: bytes | None = None
        blending = False
        if instanced and first_animation is not None and skin is not None:
            cache = (id(shape), id(model), id(skin))
            processed = self._preprocessed.get(cache)
            if processed is None:
                owner_layout = instance_bone_layout(model)
                mapping = owner_layout.mapping_for(shape)
                if mapping is None:
                    raise ValueError("Stage instance shape 缺少 owner bone mapping")
                processed = _preprocess_instance_vertices(
                    shape,
                    model,
                    skin,
                    mapping,
                )
                self._preprocessed[cache] = processed
            vertices, blending = processed
        binding = model_gl.bind_shape(
            shape,
            material,
            vertices=vertices,
            cache_key=(id(shape), "instance") if vertices is not None else None,
        )
        textures: dict[int, Any] = {}
        sampler_slots: list[StageSamplerSlot] = []
        cube_req: Any | None = None
        for req in packet.textures:
            source_unit = int(req.unit)
            unit = source_unit
            image_key = str(req.texture_key or req.name or f"stage-unit-{source_unit}")
            if req.cube:
                cube_req = req
                sampler_slots.append(
                    StageSamplerSlot(
                        unit=2,
                        image=image_key,
                        state=req.sampler,
                    )
                )
                sampler_slots.append(
                    StageSamplerSlot(
                        unit=_ENVIRONMENT_CUBE_UNIT,
                        image=image_key,
                        state=req.sampler,
                        texture=None,
                    )
                )
                continue
            texture = (
                self.blank_texture
                if req.blank
                else self._source_texture(req.texture_key, req.texture)
            )
            textures[unit] = texture
            sampler_slots.append(
                StageSamplerSlot(
                    unit=unit,
                    image=image_key,
                    state=req.sampler,
                    texture=None,
                )
            )
        rim_texture = None
        if packet.rim_mask_key is not None:
            rim_texture = self._rim_state.get(str(packet.rim_mask_key))
            if rim_texture is not None:
                textures[_RIM_UNIT] = rim_texture
        mirror = bool((self._active_frame or {}).get("mirror") or packet.mirror)
        reflection = None
        if packet.reflection_key is not None and not mirror:
            state = self._reflection_state.get(str(packet.reflection_key))
            if state is not None:
                reflection = StageReflectionBinding(
                    state["texture"],
                    unit=7,
                )
        shadow_pass = (self._active_frame or {}).get("shadow_pass")
        draw_state = packet.state
        if shadow_pass is not None:
            values = list(draw_state.values)
            values[DEPTH_TEST] = 1
            values[DEPTH_WRITE] = 1
            draw_state = DeviceStateSet(tuple(values))
        shadow_key = str(packet.shadow_key) if packet.shadow_key is not None else None
        instance_texture = self._instance_motion_texture(first_animation)

        def execute(context: StageDrawContext) -> None:
            self._render_model(
                packet=packet,
                view=view,
                shape=shape,
                model=model,
                material=material,
                binding=binding,
                members=members,
                instanced=instanced,
                batch=isinstance(packet.payload, StageInstanceBatchPayload),
                skin=skin,
                blending=blending,
                first_animation=first_animation,
                instance_texture=instance_texture,
                cube_req=cube_req,
                reflection=reflection,
                shadow_key=shadow_key,
                shadow_pass=shadow_pass,
                draw_context=context,
            )

        clip_plane = (self._active_frame or {}).get("clip_plane")
        draw = StageGpuDraw(
            label=str(packet.label),
            pass_index=int(packet.pass_index),
            key=int(packet.key),
            depth=float(packet.depth),
            program=model_gl.program,
            state=draw_state,
            executor=execute,
            uniforms={},
            textures=textures,
            sampler_slots=tuple(sampler_slots),
            clear_sampler_units=(13, 14, 15),
            reflection=reflection,
            mirror=mirror,
            mirror_clip_plane=(
                _vec4(clip_plane, "Stage mirror clip plane")
                if clip_plane is not None
                else None
            ),
        )
        stage_renderer.draw(
            draw,
            depth=draw_context.depth,
            color=draw_context.color,
        )

    def _write_model_uniform(
        self,
        name: str,
        value: Any,
        *,
        integer_array: bool = False,
    ) -> None:
        assert self.model_gl is not None
        uniform = self.model_gl.uniform(name)
        if uniform is None:
            return
        if type(value) is bool:
            uniform.value = int(value)
            return
        if isinstance(value, (int, float)):
            uniform.value = value
            return
        array = np.asarray(value)
        if array.ndim == 0:
            if array.dtype.kind in {"i", "u", "b"}:
                uniform.value = int(array)
            else:
                uniform.value = float(array)
            return
        dtype = "<i4" if integer_array or array.dtype.kind in {"i", "u", "b"} else "<f4"
        uniform.write(np.ascontiguousarray(array, dtype=dtype).tobytes())

    def _matrix_bytes(
        self, value: Sequence[float], *, already_columns: bool = False
    ) -> bytes:
        array = np.asarray(value, dtype=np.float32)
        if array.size != 16:
            raise ValueError("Stage model matrix 必须是 16 项")
        if not already_columns:
            array = array.reshape(4, 4).T
        return np.ascontiguousarray(array).tobytes()

    def _render_model(
        self,
        *,
        packet: Any,
        view: Any,
        shape: Any,
        model: Any,
        material: StageMaterial,
        binding: Any,
        members: tuple[Any, ...],
        instanced: bool,
        batch: bool,
        skin: Any,
        blending: bool,
        first_animation: Any,
        instance_texture: Any,
        cube_req: Any | None,
        reflection: Any | None,
        shadow_key: str | None,
        shadow_pass: Any | None,
        draw_context: StageDrawContext,
    ) -> None:
        context = self.context
        gpu = self.gpu_gl
        model_gl = self.model_gl
        assert context is not None
        assert gpu is not None
        assert model_gl is not None
        frame = self._active_frame or {}
        lights = frame.get("lights") or {}
        viewport = self._viewport(packet)
        previous_viewport = tuple(int(value) for value in context.viewport)
        context.viewport = viewport
        camera = packet.camera
        environment = dict(_field(camera, "environment", default={}) or {})
        position = tuple(
            float(value)
            for value in (
                _field(camera, "position", default=None)
                or environment.get("eye", (0.0, 0.0, 0.0))
            )
        )
        view_projection = tuple(
            float(value)
            for value in _field(
                camera,
                "view_projection",
                "viewProjection",
                default=_IDENTITY,
            )
        )
        camera_view = tuple(
            float(value) for value in _field(camera, "view", default=_IDENTITY)
        )
        for name, value in (
            ("world", self._matrix_bytes(view.world, already_columns=True)),
            ("viewProjection", self._matrix_bytes(view_projection)),
            ("cameraView", self._matrix_bytes(camera_view)),
        ):
            uniform = model_gl.uniform(name)
            if uniform is not None:
                uniform.write(value)
        self._write_model_uniform("screenViewport", viewport)
        self._write_model_uniform("eyePosition", position)
        self._write_model_uniform(
            "instanceBatch", isinstance(packet.payload, StageInstanceBatchPayload)
        )
        has_colors = _scene_has_semantic(shape, 10, 0)
        has_color1 = _scene_has_semantic(shape, 10, 1)
        self._write_model_uniform("hasColors", has_colors)
        self._write_model_uniform("hasColor1", has_color1)
        self._write_model_uniform(
            "shakeShader",
            bool(material.vertex_shake and has_colors),
        )
        wind = frame.get("wind") or {}
        wind_state = wind.get("state")
        shake_enabled = bool(isinstance(wind_state, StageWind) and wind_state.enabled)
        self._write_model_uniform("shakeEnabled", shake_enabled)
        if isinstance(wind_state, StageWind):
            frequency0, frequency1 = stage_wind_phases(
                wind_state,
                float(wind.get("graphics_clock", 0.0)),
            )
            self._write_model_uniform("shakeDirection", wind_state.vector)
            self._write_model_uniform("shakeTheta", wind_state.direction)
            self._write_model_uniform("shakeFrequency0", frequency0)
            self._write_model_uniform("shakeFrequency1", frequency1)
        palette = getattr(view, "palette", None)
        self._write_model_uniform("skinned", palette is not None)
        if palette is not None:
            self._write_model_uniform("skinInfluences", int(skin.influences))
            model_gl.write_skin_rows(palette)
        flags = int(getattr(view, "instance_group_flags", 0) or 0)
        instance_color_enabled = bool(instanced and flags & 2)
        self._write_model_uniform("instanceColorEnabled", instance_color_enabled)
        self._write_model_uniform("instanceColorAdd", bool(flags & 0x2000))
        self._write_model_uniform("instanceColorEdge", bool(flags & 0x8000))
        if instance_color_enabled:
            diffuse = getattr(view, "diffuse", None)
            self._write_model_uniform(
                "instanceColor",
                _unpack_color(0xFFFFFFFF if diffuse is None else int(diffuse)),
            )
        motion = bool(first_animation is not None and instance_texture is not None)
        self._write_model_uniform("instanceMotion", motion)
        if first_animation is not None and instance_texture is not None:
            instance_texture.use(8)
            self._write_model_uniform(
                "instanceMotionTextureSize",
                (
                    float(first_animation.bones),
                    2.0 / float(first_animation.height),
                    0.5 / float(first_animation.width),
                    0.5 / float(first_animation.height),
                ),
            )
            self._write_model_uniform(
                "instanceMotionFrame",
                self._animation_frame(first_animation, int(first_animation.width)),
            )
            self._write_model_uniform(
                "instanceMotionHasWeight1",
                _scene_has_semantic(shape, 2, 0),
            )
            self._write_model_uniform(
                "instanceMotionSingleWeight",
                not blending,
            )
            self._write_model_uniform(
                "instanceMotionBlend",
                bool(flags & 8),
            )
        instance_uv = getattr(view, "instance_uv", None)
        self._write_model_uniform(
            "instanceUvOffsetScale",
            (0.0, 0.0, 1.0, 1.0)
            if instance_uv is None
            else tuple(float(value) for value in instance_uv),
        )
        transforms = packet.uv_transforms or getattr(view, "uv_transforms", None)
        if transforms is None:
            transforms = stage_uv_transforms(material, None)
        layers = tuple(
            tuple(float(value) for value in layer) for layer in transforms.layers
        )
        self._write_model_uniform("layerCount", len(material.layers))
        self._write_model_uniform(
            "uvSets",
            (
                int(material.layers[0].uv) if len(material.layers) > 0 else 0,
                int(material.layers[1].uv) if len(material.layers) > 1 else 0,
            ),
            integer_array=True,
        )
        self._write_model_uniform("uvOffsetScale0", layers[0])
        self._write_model_uniform("uvOffsetScale1", layers[1])
        self._write_model_uniform("specularOffsetScale", transforms.specular)
        self._write_model_uniform("normalOffsetScale", transforms.normal)
        self._write_model_uniform(
            "incandescenceOffsetScale",
            transforms.incandescence,
        )
        lods = draw_context.lod_bias
        self._write_model_uniform(
            "lodBias",
            (
                float(lods.get(0, 0.0)),
                float(lods.get(1, 0.0)),
            ),
        )
        self._write_model_uniform(
            "layerBlend",
            tuple(int(value) for value in material.layer_blend),
            integer_array=True,
        )
        self._write_model_uniform("baseMapType", int(material.base_map_type))
        lighting_index = {"constant": 0, "lambert": 1, "phong": 2}.get(
            material.lighting,
            -1,
        )
        if lighting_index < 0:
            raise ValueError(f"Stage material lighting {material.lighting!r}")
        self._write_model_uniform("lighting", lighting_index)
        self._write_model_uniform("lightModel", int(material.light_model))
        self._write_model_uniform("hasNormals", material.has_normals)
        self._write_model_uniform("hasTexcoords", material.has_texcoords)
        self._write_model_uniform("diffuseBase", material.diffuse_base)
        self._write_model_uniform("specularBase", material.specular_base)
        self._write_model_uniform(
            "incandescenceBase",
            material.incandescence_base,
        )
        diffuse_override = getattr(view, "diffuse", None)
        specular_override = getattr(view, "specular", None)
        self._write_model_uniform(
            "systemDiffuse",
            (1.0, 1.0, 1.0, 1.0)
            if instanced or diffuse_override is None
            else _unpack_color(int(diffuse_override)),
        )
        self._write_model_uniform(
            "systemSpecular",
            (1.0, 1.0, 1.0, 1.0)
            if instanced or specular_override is None
            else _unpack_color(int(specular_override)),
        )
        self._write_model_uniform(
            "pixelAlphaTest",
            bool(packet.state.values[ALPHA_TEST]),
        )
        self._write_model_uniform("pixelAlphaRef", float(material.pixel_alpha_ref))
        self._write_model_uniform("ambientEnabled", bool(lights.get("ambient")))
        if lights.get("ambient"):
            self._write_model_uniform("ambient", tuple(lights["ambient"]))
        hemisphere = lights.get("hemisphere")
        self._write_model_uniform("hemisphereEnabled", bool(hemisphere))
        if hemisphere:
            self._write_model_uniform(
                "hemisphereDirection",
                tuple(hemisphere["direction"]),
            )
            self._write_model_uniform("hemisphereSky", tuple(hemisphere["sky"]))
            self._write_model_uniform(
                "hemisphereGround",
                tuple(hemisphere["ground"]),
            )
        parallel = tuple(lights.get("parallel", ()))[:3]
        point = tuple(lights.get("point", ()))[:3]
        self._write_model_uniform("parallelCount", len(parallel))
        if parallel:
            directions = np.zeros(9, dtype=np.float32)
            diffuse = np.zeros((3, 4), dtype=np.float32)
            specular = np.zeros((3, 4), dtype=np.float32)
            for index, light in enumerate(parallel):
                directions[index * 3 : index * 3 + 3] = light["direction"][:3]
                diffuse[index] = light["diffuse"][:4]
                specular[index] = light["specular"][:4]
            self._write_model_uniform("parallelDirection", directions)
            self._write_model_uniform("parallelDiffuse", diffuse)
            self._write_model_uniform("parallelSpecular", specular)
        self._write_model_uniform("pointCount", len(point))
        if point:
            positions = np.zeros((3, 4), dtype=np.float32)
            diffuse = np.zeros((3, 4), dtype=np.float32)
            specular = np.zeros((3, 4), dtype=np.float32)
            for index, light in enumerate(point):
                positions[index] = light["position"][:4]
                diffuse[index] = light["diffuse"][:4]
                specular[index] = light["specular"][:4]
            self._write_model_uniform("pointPosition", positions)
            self._write_model_uniform("pointDiffuse", diffuse)
            self._write_model_uniform("pointSpecular", specular)
        rim = lights.get("rim")
        rim_enabled = bool(
            rim and int(rim.get("mode", 0)) != 0 and material.rim_rate != 0.0
        )
        self._write_model_uniform("rimEnabled", rim_enabled)
        self._write_model_uniform(
            "rimMask",
            int(rim.get("rim_mask", 0)) if material.rim_rate != 0.0 and rim else 0,
        )
        self._write_model_uniform(
            "rimRate",
            float(material.rim_rate),
        )
        if rim:
            self._write_model_uniform("rimMode", int(rim.get("mode", 0)))
            self._write_model_uniform(
                "rimDirection",
                tuple(rim.get("direction", (0.0, 0.0, 0.0))),
            )
            self._write_model_uniform(
                "rimColorBias",
                tuple(rim.get("color_bias", (0.0, 0.0, 0.0, 0.0))),
            )
            self._write_model_uniform(
                "rimOffset",
                float(rim.get("offset", 0.0)),
            )
        if (
            shadow_pass is None
            and rim is not None
            and material.rim_rate != 0.0
            and int(rim.get("rim_mask", 0)) == 3
            and int(rim.get("mode", 0)) != 0
            and material.has_normals
            and material.lighting != "constant"
        ):
            if packet.rim_mask_key is None:
                raise RuntimeError("Stage rim depth mask key 缺失")
            mask_texture = self._rim_state.get(str(packet.rim_mask_key))
            if mask_texture is None:
                raise RuntimeError("Stage rim depth mask 尚未执行")
            mask_texture.use(_RIM_UNIT)
        fog = lights.get("fog")
        fog_enabled = bool(fog and material.fog_rate > 1.1920928955078125e-7)
        self._write_model_uniform("fogEnabled", fog_enabled)
        self._write_model_uniform("fogRate", float(material.fog_rate))
        if fog:
            self._write_model_uniform(
                "fogMode",
                int(fog.get("mode", 0)),
            )
            self._write_model_uniform(
                "fogRange",
                tuple(fog.get("range", (0.0, 0.0, 1.0, 0.0))),
            )
            self._write_model_uniform(
                "fogHeight",
                tuple(fog.get("height", (0.0, 0.0, 1.0, 0.0))),
            )
            self._write_model_uniform(
                "fogColor",
                tuple(fog.get("color", (1.0, 1.0, 1.0))),
            )
        self._write_model_uniform(
            "edgeAlphaEnabled",
            material.edge_alpha is not None,
        )
        self._write_model_uniform(
            "edgeAlpha",
            material.edge_alpha or (0.0, 0.0, 0.0),
        )
        self._write_model_uniform("fresnelEnabled", material.fresnel is not None)
        self._write_model_uniform(
            "fresnel",
            material.fresnel or (1.0, 0.0, 4.0),
        )
        environment_map = material.environment
        environment_kind = (
            1
            if environment_map is not None and environment_map.kind == "sphere"
            else 2
            if environment_map is not None and environment_map.kind == "cube"
            else 0
        )
        if draw_context.mirror:
            environment_kind = 0
        self._write_model_uniform("environmentKind", environment_kind)
        self._write_model_uniform(
            "environmentMapType",
            int(environment_map.map_type) if environment_map is not None else 0,
        )
        self._write_model_uniform("environmentLodBias", float(lods.get(2, 0.0)))
        self._write_model_uniform(
            "hasSpecularMap",
            material.specular_map is not None,
        )
        if material.specular_map is not None:
            self._write_model_uniform("specularUv", int(material.specular_map.uv))
            self._write_model_uniform(
                "specularMapType",
                int(material.specular_map.map_type),
            )
        else:
            self._write_model_uniform("specularUv", 0)
            self._write_model_uniform("specularMapType", 0)
        self._write_model_uniform("specularLodBias", float(lods.get(3, 0.0)))
        self._write_model_uniform("hasNormalMap", material.normal_map is not None)
        self._write_model_uniform(
            "normalMapCompressed",
            bool(material.normal_map and material.normal_map.compressed),
        )
        self._write_model_uniform(
            "normalUv",
            int(material.normal_map.uv) if material.normal_map is not None else 0,
        )
        self._write_model_uniform("normalLodBias", float(lods.get(4, 0.0)))
        self._write_model_uniform(
            "hasIncandescenceMap",
            material.incandescence_map is not None,
        )
        self._write_model_uniform(
            "incandescenceUv",
            int(material.incandescence_map.uv)
            if material.incandescence_map is not None
            else 0,
        )
        self._write_model_uniform(
            "incandescenceMapType",
            int(material.incandescence_map.map_type)
            if material.incandescence_map is not None
            else 0,
        )
        self._write_model_uniform(
            "incandescenceLodBias",
            float(lods.get(5, 0.0)),
        )
        blend_maps = material.blend_maps
        self._write_model_uniform("blendShader", blend_maps is not None)
        if blend_maps is not None:
            self._write_model_uniform(
                "blendOffsetScale",
                transforms.blend or ((0.0, 0.0, 1.0, 1.0),) * 7,
            )
            self._write_model_uniform(
                "blendUv",
                tuple(int(item.uv) for item in blend_maps),
                integer_array=True,
            )
            self._write_model_uniform(
                "blendLodBias",
                tuple(float(lods.get(unit, 0.0)) for unit in (0, 1, 2, 3, 5, 9, 10)),
            )
        self._write_model_uniform(
            "writeOpaqueAlpha",
            bool(frame.get("capture_alpha") and packet.state.values[BLEND] == 0),
        )
        if reflection is not None and not draw_context.mirror:
            state = self._reflection_state.get(str(packet.reflection_key))
            if state is not None:
                self._write_model_uniform(
                    "reflectionNormalRefractive",
                    (
                        *state["plane"][:3],
                        state["refractive"],
                    ),
                )
                self._write_model_uniform(
                    "reflectionColor",
                    state["color"],
                )
        if cube_req is not None:
            cube = self._source_texture(cube_req.texture_key, cube_req.texture)
            cube.use(_ENVIRONMENT_CUBE_UNIT)
            self.raw_gl.active_texture(0x84C0 + 2)
            self.raw_gl.bind_texture(TEXTURE_2D, 0)
        shadow = None
        if shadow_key is not None:
            shadow = self._shadow_state.get(shadow_key)
        self._write_model_uniform("shadowCascadeCount", 0)
        self._write_model_uniform("shadowEdgeHide", False)
        self._write_model_uniform("shadowSoftness", 0)
        self._write_model_uniform("shadowMomentMode", False)
        self._write_model_uniform("shadowLightEnabled", False)
        self._write_model_uniform("shadowReceiver", False)
        self._write_model_uniform("shadowColorMode", 0)
        self._write_model_uniform("shadowDirection", (0.0, 0.0, 0.0))
        self._write_model_uniform("shadowDiffuse", (0.0, 0.0, 0.0))
        self._write_model_uniform("shadowSpecular", (0.0, 0.0, 0.0))
        self._write_model_uniform("shadowColor", (0.0, 0.0, 0.0))
        if shadow is not None:
            textures = shadow["textures"]
            for index, unit in enumerate(_SHADOW_UNITS):
                textures[min(index, len(textures) - 1)].use(unit)
            moments = shadow["moments"]
            if moments is not None:
                self.raw_gl.active_texture(0x84C0 + 15)
                self.raw_gl.bind_texture(0x8C1A, moments.handle)
            self._write_model_uniform(
                "shadowCascadeCount",
                len(textures),
            )
            self._write_model_uniform("shadowEdgeHide", shadow["edge_hide"])
            self._write_model_uniform("shadowSoftness", shadow["softness"])
            self._write_model_uniform("shadowMomentMode", moments is not None)
            self._write_model_uniform(
                "shadowLightEnabled",
                shadow_key is not None,
            )
            self._write_model_uniform(
                "shadowReceiver",
                bool(packet.shadow_receiver),
            )
            self._write_model_uniform("shadowColorMode", shadow["color_shadow"])
            self._write_model_uniform(
                "shadowDirection",
                shadow["direction"],
            )
            self._write_model_uniform("shadowDiffuse", shadow["diffuse"])
            self._write_model_uniform("shadowSpecular", shadow["specular"])
            self._write_model_uniform("shadowColor", shadow["color"])
            for index in range(3):
                matrix = shadow["matrices"][min(index, len(shadow["matrices"]) - 1)]
                self._write_model_uniform(
                    f"shadowMatrix{index}",
                    np.asarray(matrix, dtype=np.float32).reshape(4, 4).T,
                )
        if shadow_pass is not None:
            softness = int(_field(shadow_pass, "softness", default=0))
            alpha_reference = float(_field(shadow_pass, "alpha_reference", default=0))
            bias = float(_field(shadow_pass, "bias", default=0.0))
            slope = float(_field(shadow_pass, "slope", default=0.0))
            self._write_model_uniform("shadowDepthPass", True)
            self._write_model_uniform("shadowOutputMode", softness)
            self._write_model_uniform(
                "shadowAlphaRef",
                alpha_reference / 255.0,
            )
            self._write_model_uniform("uDepthBias", f32(bias * -0.000001))
            gpu.device.enable(_DEPTH_TEST)
            gpu.device.depth_mask(True)
            write_colour = softness >= 3
            self.raw_gl.color_mask(
                write_colour,
                write_colour,
                write_colour,
                write_colour,
            )
            self.raw_gl.enable(_POLYGON_OFFSET_FILL)
            self.raw_gl.polygon_offset(-slope, 0.0)
        else:
            self._write_model_uniform("shadowDepthPass", False)
        if batch:
            stream = self._instance_stream(
                members,
                int(first_animation.width) if first_animation is not None else 1,
            )
            binding.draw(context, instances=stream)
        else:
            binding.draw(context)
        if shadow_pass is not None:
            self.raw_gl.disable(_POLYGON_OFFSET_FILL)
            self.raw_gl.color_mask(True, True, True, True)
            self.raw_gl.depth_mask(True)
            if self.device_state is not None:
                self.device_state.invalidate()
        if shadow is not None and shadow["moments"] is not None:
            self.raw_gl.active_texture(0x84C0 + 15)
            self.raw_gl.bind_texture(0x8C1A, None)
        for unit in (13, 14, 15):
            gpu.uniform.bind_sampler(unit, None)
        context.viewport = previous_viewport

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self._reset_snapshots()
        for target in self._reflection_targets.values():
            target.dispose()
        self._reflection_targets.clear()
        for target in self._shadow_targets.values():
            target.dispose()
        self._shadow_targets.clear()
        for target in self._rim_targets.values():
            target.dispose()
        self._rim_targets.clear()
        if self.post is not None:
            self.post.dispose()
            self.post = None
        if self.effect_renderer is not None:
            self.effect_renderer.close()
            self.effect_renderer = None
        if self.model_gl is not None:
            self.model_gl.release()
            self.model_gl = None
        if self.primitive_program is not None:
            self.primitive_program.release()
            self.primitive_program = None
        if self.blank_texture is not None:
            self.blank_texture.release()
            self.blank_texture = None
        if self.stage_renderer is not None:
            self.stage_renderer.close()
            self.stage_renderer = None
        for texture in self._motion_textures.values():
            texture.release()
        self._motion_textures.clear()


__all__ = [
    "STAGE_PRIMITIVE_FRAGMENT",
    "STAGE_PRIMITIVE_VERTEX",
    "StageGlExecutor",
    "StageRawTexture",
]
