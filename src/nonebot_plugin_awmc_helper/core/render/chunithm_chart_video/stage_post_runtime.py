# ruff: noqa: E501
"""落雪 ``stage/render/post`` 的显式 GL 协议 runtime。

所有对象都由调用方注入的 ``gl`` 协议创建和释放；本模块不缓存隐藏的 shader
解释状态，也不替代 semantic runtime。真实 moderngl 适配由上层统一提供，
默认测试使用记录式协议实现验证调用顺序与生命周期。
"""

from __future__ import annotations

import math
from typing import Any, Protocol
from dataclasses import dataclass
from collections.abc import Mapping, Callable, Sequence

import numpy as np

from .stage_post_plan import (
    DOF_STEPS,
    BloomDraw,
    Bloom2Draw,
    BloomClear,
    Bloom2Image,
    Bloom2Target,
    dof_uniforms,
    build_mlaa_area,
    dof_target_size,
    build_bloom_plan,
    build_bloom2_plan,
    bloom2_level_sizes,
    bloom_target_sizes,
    dof_depth_coefficients,
)
from .stage_post_pixels import (
    NO_BLUR_COC,
    FXAA3_SHADER,
    COLOR2_FRAGMENT,
    DOF_COPY_SHADER,
    DOF_DOWN_SHADER,
    DOF_NEAR_SHADER,
    DOF_DEPTH_SHADER,
    DOF_SMALL_SHADER,
    MLAA_EDGE_SHADER,
    MLAA_BLEND_SHADER,
    DOF_COMBINE_SHADER,
    mlaa_weight_shader,
    dof_gaussian_shader,
)


class StagePostGl(Protocol):
    """WebGL2 兼容的最小协议；方法统一使用 Python snake_case。"""

    def get_extension(self, name: str) -> Any: ...

    def create_program(self) -> Any: ...

    def create_shader(self, kind: int) -> Any: ...

    def shader_source(self, shader: Any, source: str) -> None: ...

    def compile_shader(self, shader: Any) -> None: ...

    def get_shader_parameter(self, shader: Any, name: int) -> Any: ...

    def get_shader_info_log(self, shader: Any) -> str: ...

    def attach_shader(self, program: Any, shader: Any) -> None: ...

    def link_program(self, program: Any) -> None: ...

    def get_program_parameter(self, program: Any, name: int) -> Any: ...

    def get_program_info_log(self, program: Any) -> str: ...

    def delete_program(self, program: Any) -> None: ...

    def delete_shader(self, shader: Any) -> None: ...

    def use_program(self, program: Any) -> None: ...

    def get_uniform_location(self, program: Any, name: str) -> Any: ...

    def uniform1i(self, location: Any, value: int) -> None: ...


def _get(value: Any, *names: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
        return default
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


@dataclass(frozen=True, slots=True)
class PostProgram:
    program: Any
    uniforms: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class PostSurface:
    texture: Any
    framebuffer: Any
    width: int
    height: int
    internal_format: int = 0


POST_VERTEX = """#version 300 es
precision highp float;
out vec2 uv;
void main(){
  vec2 corner=vec2(float((gl_VertexID<<1)&2),float(gl_VertexID&2));
  uv=corner;
  gl_Position=vec4(corner*2.0-1.0,0.0,1.0);
}"""

POST_PREFIX = """#version 300 es
precision highp float;
precision highp sampler2D;
uniform sampler2D texture0;
uniform sampler2D texture1;
uniform sampler2D texture2;
uniform vec4 textureSize0;
uniform vec4 targetSize;
uniform vec4 shaderParam0;
in vec2 uv;
out vec4 outputColor;
vec2 imageUv(vec2 p){return vec2(p.x,1.0-p.y);}
vec4 sampleImage(sampler2D s,vec2 p){return texture(s,imageUv(p));}
vec4 sampleImageLevel0(sampler2D s,vec2 p){return textureLod(s,imageUv(p),0.0);}
vec2 pixelUv(){return imageUv(uv);}"""

_POST_UNIFORMS = ("textureSize0", "targetSize", "shaderParam0")


def _compile_raw_program(gl: Any, fragment_source: str) -> Any:
    program = gl.create_program()
    if not program:
        raise RuntimeError("Stage post: cannot create a program")
    shaders: list[Any] = []

    def compile_shader(kind: int, source: str) -> Any:
        shader = gl.create_shader(kind)
        if not shader:
            raise RuntimeError("Stage post: cannot create a shader")
        shaders.append(shader)
        gl.shader_source(shader, source)
        gl.compile_shader(shader)
        if not gl.get_shader_parameter(shader, gl.COMPILE_STATUS):
            raise RuntimeError(
                gl.get_shader_info_log(shader) or "Stage post shader compilation failed"
            )
        return shader

    try:
        vertex = compile_shader(gl.VERTEX_SHADER, POST_VERTEX)
        fragment = compile_shader(gl.FRAGMENT_SHADER, fragment_source)
        gl.attach_shader(program, vertex)
        gl.attach_shader(program, fragment)
        gl.link_program(program)
        if not gl.get_program_parameter(program, gl.LINK_STATUS):
            raise RuntimeError(
                gl.get_program_info_log(program) or "Stage post program link failed"
            )
        return program
    except BaseException:
        gl.delete_program(program)
        raise
    finally:
        for shader in shaders:
            gl.delete_shader(shader)


def create_post_program(gl: StagePostGl, body: str) -> PostProgram:
    program: Any = None
    try:
        program = _compile_raw_program(
            gl,
            f"{POST_PREFIX}\n{body}",
        )
        gl.use_program(program)
        for index in range(3):
            gl.uniform1i(
                gl.get_uniform_location(program, f"texture{index}"),
                index,
            )
        uniforms = {
            name: gl.get_uniform_location(program, name) for name in _POST_UNIFORMS
        }
        return PostProgram(program, uniforms)
    except BaseException:
        if program is not None:
            gl.delete_program(program)
        raise


def create_post_surface(
    gl: Any,
    width: int,
    height: int,
    internal_format: int,
) -> PostSurface:
    texture = gl.create_texture()
    framebuffer = gl.create_framebuffer()
    try:
        if not texture or not framebuffer:
            raise RuntimeError("Stage filter: cannot create a target")
        gl.bind_texture(gl.TEXTURE_2D, texture)
        gl.tex_storage_2d(
            gl.TEXTURE_2D,
            1,
            internal_format,
            width,
            height,
        )
        gl.bind_framebuffer(gl.FRAMEBUFFER, framebuffer)
        gl.framebuffer_texture_2d(
            gl.FRAMEBUFFER,
            gl.COLOR_ATTACHMENT0,
            gl.TEXTURE_2D,
            texture,
            0,
        )
        if gl.check_framebuffer_status(gl.FRAMEBUFFER) != gl.FRAMEBUFFER_COMPLETE:
            raise RuntimeError("Stage filter: a target is incomplete")
        return PostSurface(
            texture,
            framebuffer,
            width,
            height,
            internal_format,
        )
    except BaseException:
        gl.delete_framebuffer(framebuffer)
        gl.delete_texture(texture)
        raise


def dispose_post_surface(gl: Any, surface: PostSurface | None) -> None:
    if surface is None:
        return
    gl.delete_texture(surface.texture)
    gl.delete_framebuffer(surface.framebuffer)


def create_post_sampler(gl: Any, filter_value: int) -> Any:
    sampler = gl.create_sampler()
    gl.sampler_parameter_i(
        sampler,
        gl.TEXTURE_MIN_FILTER,
        filter_value,
    )
    gl.sampler_parameter_i(
        sampler,
        gl.TEXTURE_MAG_FILTER,
        filter_value,
    )
    gl.sampler_parameter_i(
        sampler,
        gl.TEXTURE_WRAP_S,
        gl.CLAMP_TO_EDGE,
    )
    gl.sampler_parameter_i(
        sampler,
        gl.TEXTURE_WRAP_T,
        gl.CLAMP_TO_EDGE,
    )
    return sampler


def _disable_post_states(gl: Any) -> None:
    gl.disable(gl.DEPTH_TEST)
    gl.disable(gl.CULL_FACE)
    gl.disable(gl.SCISSOR_TEST)
    gl.disable(gl.STENCIL_TEST)
    gl.disable(gl.BLEND)
    gl.depth_mask(False)
    gl.color_mask(True, True, True, True)


def _uniform4f(gl: Any, location: Any, values: Sequence[float]) -> None:
    gl.uniform4f(
        location,
        float(values[0]),
        float(values[1]),
        float(values[2]),
        float(values[3]),
    )


def _uniform_array(gl: Any, location: Any, values: np.ndarray) -> None:
    gl.uniform4fv(location, values)


def _bind_blend(gl: Any, blend: str) -> None:
    if blend == "replace":
        gl.disable(gl.BLEND)
        return
    gl.enable(gl.BLEND)
    gl.blend_func(gl.ONE, gl.ONE)
    gl.blend_equation(gl.MAX if blend == "max" else gl.FUNC_ADD)


class StageMlaaPass:
    def __init__(self, gl: Any) -> None:
        self._gl = gl
        self._programs: dict[str, PostProgram] = {}
        self._vao = gl.create_vertex_array()
        self._linear = create_post_sampler(gl, gl.LINEAR)
        self._nearest = create_post_sampler(gl, gl.NEAREST)
        self._areas: dict[int, Any] = {}
        self._edges: PostSurface | None = None
        self._weights: PostSurface | None = None
        self._size = (0, 0)

    def _program(self, key: str, body: str) -> PostProgram:
        entry = self._programs.get(key)
        if entry is None:
            entry = create_post_program(self._gl, body)
            self._programs[key] = entry
        return entry

    def _area_texture(self, distance: int) -> Any:
        existing = self._areas.get(distance)
        if existing is not None:
            return existing
        gl = self._gl
        area = build_mlaa_area(distance)
        texture = gl.create_texture()
        gl.bind_texture(gl.TEXTURE_2D, texture)
        gl.tex_storage_2d(
            gl.TEXTURE_2D,
            1,
            gl.RG8,
            area.size,
            area.size,
        )
        alignment = gl.get_parameter(gl.UNPACK_ALIGNMENT)
        gl.pixel_store_i(gl.UNPACK_ALIGNMENT, 1)
        gl.tex_sub_image_2d(
            gl.TEXTURE_2D,
            0,
            0,
            0,
            area.size,
            area.size,
            gl.RG,
            gl.UNSIGNED_BYTE,
            area.texels,
        )
        gl.pixel_store_i(gl.UNPACK_ALIGNMENT, alignment)
        self._areas[distance] = texture
        return texture

    def _release(self) -> None:
        dispose_post_surface(self._gl, self._edges)
        dispose_post_surface(self._gl, self._weights)
        self._edges = None
        self._weights = None
        self._size = (0, 0)

    def _run(
        self,
        entry: PostProgram,
        target: Any,
        width: int,
        height: int,
        inputs: Sequence[tuple[Any, Any]],
        threshold: float,
    ) -> None:
        gl = self._gl
        gl.bind_framebuffer(gl.FRAMEBUFFER, target)
        gl.viewport(0, 0, width, height)
        gl.use_program(entry.program)
        for unit, (texture, sampler) in enumerate(inputs):
            gl.active_texture(gl.TEXTURE0 + unit)
            gl.bind_texture(gl.TEXTURE_2D, texture)
            gl.bind_sampler(unit, sampler)
        _uniform4f(
            gl,
            entry.uniforms["textureSize0"],
            (width, height, 1.0 / width, 1.0 / height),
        )
        _uniform4f(
            gl,
            entry.uniforms["targetSize"],
            (width, height, 1.0 / width, 1.0 / height),
        )
        _uniform4f(
            gl,
            entry.uniforms["shaderParam0"],
            (threshold, 0.0, 0.0, 0.0),
        )
        gl.draw_arrays(gl.TRIANGLES, 0, 3)

    def apply(
        self,
        mlaa: Any,
        scene: Any,
        output: Any,
        width: int,
        height: int,
    ) -> None:
        gl = self._gl
        if (
            self._edges is None
            or self._weights is None
            or self._size != (width, height)
        ):
            self._release()
            try:
                self._edges = create_post_surface(
                    gl,
                    width,
                    height,
                    gl.RGBA8,
                )
                self._weights = create_post_surface(
                    gl,
                    width,
                    height,
                    gl.RGBA8,
                )
            except BaseException:
                self._release()
                raise
            self._size = (width, height)
        gl.bind_vertex_array(self._vao)
        _disable_post_states(gl)
        distance = int(_get(mlaa, "distance"))
        threshold = float(_get(mlaa, "threshold", default=0.0))
        self._run(
            self._program("edge", MLAA_EDGE_SHADER),
            self._edges.framebuffer,
            width,
            height,
            ((scene.texture, self._nearest),),
            threshold,
        )
        self._run(
            self._program(
                f"weight{distance}",
                mlaa_weight_shader(distance),
            ),
            self._weights.framebuffer,
            width,
            height,
            (
                (self._edges.texture, self._linear),
                (self._edges.texture, self._linear),
                (self._area_texture(distance), self._nearest),
            ),
            0.0,
        )
        source = (scene.texture, self._linear)
        self._run(
            self._program("blend", MLAA_BLEND_SHADER),
            output,
            width,
            height,
            (
                source,
                source,
                (self._weights.texture, self._nearest),
            ),
            0.0,
        )
        for unit in range(3):
            gl.bind_sampler(unit, None)
        gl.bind_vertex_array(None)

    def dispose(self) -> None:
        gl = self._gl
        self._release()
        for entry in self._programs.values():
            gl.delete_program(entry.program)
        self._programs.clear()
        for texture in self._areas.values():
            gl.delete_texture(texture)
        self._areas.clear()
        gl.delete_sampler(self._linear)
        gl.delete_sampler(self._nearest)
        gl.delete_vertex_array(self._vao)


def create_stage_mlaa_pass(gl: Any) -> StageMlaaPass:
    return StageMlaaPass(gl)


@dataclass(slots=True)
class _DofProgram:
    entry: PostProgram
    locations: dict[str, Any]


class StageDofPass:
    def __init__(self, gl: Any) -> None:
        self._gl = gl
        self._programs: dict[str, _DofProgram] = {}
        self._vao = gl.create_vertex_array()
        self._linear = create_post_sampler(gl, gl.LINEAR)
        self._nearest = create_post_sampler(gl, gl.NEAREST)
        self._surfaces: list[PostSurface] = []
        self._size = (0, 0)
        self._internal_format = 0

    def _program(self, key: str, source: str) -> _DofProgram:
        existing = self._programs.get(key)
        if existing is not None:
            return existing
        entry = create_post_program(self._gl, source)
        locations = {
            name: self._gl.get_uniform_location(entry.program, name)
            for name in (
                "systemParam",
                "farAndSky",
                "noBlurCoc",
                "direction",
                "depthImage",
                "depthTexelSize",
            )
        }
        existing = _DofProgram(entry, locations)
        self._programs[key] = existing
        return existing

    def _release(self) -> None:
        for surface in self._surfaces:
            dispose_post_surface(self._gl, surface)
        self._surfaces = []
        self._size = (0, 0)
        self._internal_format = 0

    def apply(
        self,
        dof: Any,
        camera: Any,
        scene: Any,
        scene_snapshot: Any,
        depth: Any,
        output: Any,
    ) -> None:
        gl = self._gl
        divisor = int(_get(dof, "divisor"))
        scene_width = int(_get(scene, "width"))
        scene_height = int(_get(scene, "height"))
        scene_texture = _get(scene, "texture")
        scene_format = int(_get(scene, "internal_format", "internalFormat"))
        snapshot_texture = _get(scene_snapshot, "texture")
        snapshot_framebuffer = _get(scene_snapshot, "framebuffer")
        size = dof_target_size(scene_width, scene_height, divisor)
        if (
            self._size != (size["width"], size["height"])
            or self._internal_format != scene_format
        ):
            self._release()
            try:
                for _ in range(3):
                    self._surfaces.append(
                        create_post_surface(
                            gl,
                            size["width"],
                            size["height"],
                            scene_format,
                        )
                    )
            except BaseException:
                self._release()
                raise
            self._size = (size["width"], size["height"])
            self._internal_format = scene_format
        equations = dof_uniforms(
            dof,
            _get(camera, "position"),
            _get(camera, "target"),
        )
        depth_scale, depth_numerator = dof_depth_coefficients(
            _get(camera, "projection")
        )
        textures = {
            "scene": scene_texture,
            "sceneSnapshot": snapshot_texture,
            "depth": depth,
            "target0": self._surfaces[0].texture,
            "target1": self._surfaces[1].texture,
            "target2": self._surfaces[2].texture,
        }
        focus_no_blur = bool(_get(dof, "focusNoBlur", default=False))
        gaussian_source = dof_gaussian_shader(focus_no_blur)
        gl.bind_vertex_array(self._vao)
        _disable_post_states(gl)
        for step in DOF_STEPS:
            if step.shader == "down":
                source = DOF_DOWN_SHADER
            elif step.shader == "near":
                source = DOF_NEAR_SHADER
            elif step.shader == "small":
                source = DOF_SMALL_SHADER
            elif step.shader == "copy":
                source = DOF_COPY_SHADER
            elif step.shader == "combine":
                source = DOF_COMBINE_SHADER
            else:
                source = gaussian_source
            key = (
                f"gaussian-{focus_no_blur}"
                if step.shader in {"horizontal", "vertical"}
                else step.shader
            )
            cached = self._program(key, source)
            reduced = step.target.startswith("target")
            framebuffer = (
                self._surfaces[int(step.target[-1])].framebuffer
                if reduced
                else snapshot_framebuffer
                if step.target == "sceneSnapshot"
                else output
            )
            target_width = self._size[0] if reduced else scene_width
            target_height = self._size[1] if reduced else scene_height
            gl.bind_framebuffer(gl.FRAMEBUFFER, framebuffer)
            gl.viewport(0, 0, target_width, target_height)
            gl.use_program(cached.entry.program)
            for unit, image_name in enumerate(step.inputs):
                gl.active_texture(gl.TEXTURE0 + unit)
                gl.bind_texture(gl.TEXTURE_2D, textures[image_name])
                gl.bind_sampler(
                    unit,
                    self._nearest if image_name == "depth" else self._linear,
                )
            full_size = step.inputs[0] in {"scene", "sceneSnapshot"}
            source_width = scene_width if full_size else self._size[0]
            source_height = scene_height if full_size else self._size[1]
            _uniform4f(
                gl,
                cached.entry.uniforms["textureSize0"],
                (
                    source_width,
                    source_height,
                    1.0 / source_width,
                    1.0 / source_height,
                ),
            )
            _uniform4f(
                gl,
                cached.entry.uniforms["targetSize"],
                (
                    target_width,
                    target_height,
                    1.0 / target_width,
                    1.0 / target_height,
                ),
            )
            _uniform_array(
                gl,
                cached.entry.uniforms["shaderParam0"],
                equations.near_and_far,
            )
            gl.uniform2f(
                cached.locations["systemParam"],
                depth_scale,
                depth_numerator,
            )
            _uniform_array(
                gl,
                cached.locations["farAndSky"],
                equations.far_and_sky,
            )
            gl.uniform1f(cached.locations["noBlurCoc"], NO_BLUR_COC)
            gl.uniform2f(
                cached.locations["direction"],
                1.0 if step.shader == "horizontal" else 0.0,
                1.0 if step.shader == "vertical" else 0.0,
            )
            if step.shader == "combine":
                gl.uniform1i(cached.locations["depthImage"], 3)
                gl.uniform2f(
                    cached.locations["depthTexelSize"],
                    1.0 / scene_width,
                    1.0 / scene_height,
                )
            gl.draw_arrays(gl.TRIANGLES, 0, 3)
        for unit in range(4):
            gl.bind_sampler(unit, None)
        gl.bind_vertex_array(None)

    def dispose(self) -> None:
        gl = self._gl
        self._release()
        for cached in self._programs.values():
            gl.delete_program(cached.entry.program)
        self._programs.clear()
        gl.delete_sampler(self._linear)
        gl.delete_sampler(self._nearest)
        gl.delete_vertex_array(self._vao)


def create_stage_dof_pass(gl: Any) -> StageDofPass:
    return StageDofPass(gl)


class StageFxaa3Pass:
    def __init__(self, gl: Any) -> None:
        self._gl = gl
        self._entry: PostProgram | None = None
        self._vao = gl.create_vertex_array()
        self._sampler = create_post_sampler(gl, gl.LINEAR)

    def apply(
        self,
        scene: Any,
        output: Any,
        width: int,
        height: int,
    ) -> None:
        gl = self._gl
        if self._entry is None:
            self._entry = create_post_program(gl, FXAA3_SHADER)
        gl.bind_vertex_array(self._vao)
        _disable_post_states(gl)
        gl.bind_framebuffer(gl.FRAMEBUFFER, output)
        gl.viewport(0, 0, width, height)
        gl.use_program(self._entry.program)
        gl.active_texture(gl.TEXTURE0)
        gl.bind_texture(gl.TEXTURE_2D, scene.texture)
        gl.bind_sampler(0, self._sampler)
        _uniform4f(
            gl,
            self._entry.uniforms["textureSize0"],
            (width, height, 1.0 / width, 1.0 / height),
        )
        _uniform4f(
            gl,
            self._entry.uniforms["targetSize"],
            (width, height, 1.0 / width, 1.0 / height),
        )
        gl.draw_arrays(gl.TRIANGLES, 0, 3)
        gl.bind_sampler(0, None)
        gl.bind_vertex_array(None)

    def dispose(self) -> None:
        gl = self._gl
        if self._entry is not None:
            gl.delete_program(self._entry.program)
        gl.delete_sampler(self._sampler)
        gl.delete_vertex_array(self._vao)


def create_stage_fxaa3_pass(gl: Any) -> StageFxaa3Pass:
    return StageFxaa3Pass(gl)


_BLOOM_VERTEX = POST_VERTEX
_BLOOM_PREFIX = """#version 300 es
precision highp float;
uniform sampler2D sourceImage0;
uniform sampler2D sourceImage1;
uniform vec4 textureSize0;
uniform vec4 targetSize;
uniform vec4 parameters[9];
uniform vec4 argument;
in vec2 uv;
out vec4 outputColor;"""

_BLOOM_BODIES: dict[str, tuple[int, str]] = {
    "reduceDeComp": (
        0,
        """vec2 move=textureSize0.zw;
vec4 color=texture(sourceImage0,uv+vec2(-move.x,move.y));
color+=texture(sourceImage0,uv+vec2(move.x,move.y));
color+=texture(sourceImage0,uv+vec2(-move.x,-move.y));
color+=texture(sourceImage0,uv+vec2(move.x,-move.y));
outputColor=color/4.0;""",
    ),
    "reduce": (
        0,
        """vec2 move=targetSize.zw*0.25;
vec4 color=texture(sourceImage0,uv+vec2(-move.x,move.y));
color+=texture(sourceImage0,uv+vec2(move.x,move.y));
color+=texture(sourceImage0,uv+vec2(-move.x,-move.y));
color+=texture(sourceImage0,uv+vec2(move.x,-move.y));
outputColor=max(color/4.0,vec4(0.0));""",
    ),
    "shiftRgb": (
        5,
        """vec4 color=texture(sourceImage0,uv+vec2(textureSize0.z*parameters[4].x,0.0));
color.g=texture(sourceImage0,uv+vec2(textureSize0.z*parameters[4].y,0.0)).g;
color.b=texture(sourceImage0,uv+vec2(textureSize0.z*parameters[4].z,0.0)).b;
color=color*parameters[0]+parameters[1];
outputColor=clamp(color,parameters[2],parameters[3]);""",
    ),
    "shiftMax": (
        5,
        """vec4 color=texture(sourceImage0,uv+vec2(textureSize0.z*parameters[4].x,0.0));
color.g=texture(sourceImage0,uv+vec2(textureSize0.z*parameters[4].y,0.0)).g;
color.b=texture(sourceImage0,uv+vec2(textureSize0.z*parameters[4].z,0.0)).b;
color=color*parameters[0]+parameters[1];
outputColor=clamp(color,texture(sourceImage1,uv),parameters[3]);""",
    ),
    "blur": (
        7,
        """vec2 ofs=textureSize0.zw*parameters[0].xy;
vec4 color=vec4(0.0);
for(int tap=5;tap>=1;tap--)color+=texture(sourceImage0,uv+ofs*float(tap))*parameters[tap+1];
color+=texture(sourceImage0,uv)*parameters[1];
for(int tap=1;tap<=5;tap++)color+=texture(sourceImage0,uv-ofs*float(tap))*parameters[tap+1];
outputColor=color;""",
    ),
    "starLong": (
        9,
        """vec2 ofs=parameters[0].xy*argument.xy*vec2(8.0,-8.0);
vec4 color=vec4(0.0);
for(int tap=0;tap<8;tap++)color+=texture(sourceImage0,uv-ofs*float(tap))*parameters[tap+1];
outputColor=color;""",
    ),
    "starShort": (
        1,
        """vec2 ofs=parameters[0].xy*argument.xy*vec2(1.0,-1.0);
vec4 color=vec4(0.0);
for(int tap=0;tap<8;tap++)color+=texture(sourceImage0,uv-ofs*float(tap));
outputColor=color/8.0;""",
    ),
    "starSingle": (
        9,
        """vec2 ofs=parameters[0].xy*argument.xy*vec2(1.0,-1.0);
vec4 color=vec4(0.0);
for(int tap=0;tap<8;tap++)color+=texture(sourceImage0,uv-ofs*float(tap))*parameters[tap+1];
outputColor=color;""",
    ),
    "combine": (
        1,
        """vec4 bloom=texture(sourceImage1,uv);
vec4 star=texture(sourceImage0,uv);
vec4 color=bloom*parameters[0].x+star*parameters[0].y;
color.a=0.0;
outputColor=color;""",
    ),
}


@dataclass(slots=True)
class _BloomProgram:
    program: Any
    params: Any
    argument: Any
    texture_size: Any
    target_size: Any
    vectors: int


class StageBloomPass:
    def __init__(self, gl: Any) -> None:
        self._gl = gl
        self._programs: dict[str, _BloomProgram] = {}
        self._vao = gl.create_vertex_array()
        self._sampler = gl.create_sampler()
        gl.sampler_parameter_i(
            self._sampler,
            gl.TEXTURE_MIN_FILTER,
            gl.LINEAR,
        )
        gl.sampler_parameter_i(
            self._sampler,
            gl.TEXTURE_MAG_FILTER,
            gl.LINEAR,
        )
        gl.sampler_parameter_i(
            self._sampler,
            gl.TEXTURE_WRAP_S,
            gl.CLAMP_TO_EDGE,
        )
        gl.sampler_parameter_i(
            self._sampler,
            gl.TEXTURE_WRAP_T,
            gl.CLAMP_TO_EDGE,
        )
        self._targets: list[PostSurface] = []
        self._size = (0, 0)

    def _program(self, name: str) -> _BloomProgram:
        entry = self._programs.get(name)
        if entry is not None:
            return entry
        gl = self._gl
        vectors, body = _BLOOM_BODIES[name]
        program = _compile_raw_program(
            gl,
            f"{_BLOOM_PREFIX}\nvoid main(){{\n{body}\n}}",
        )
        gl.use_program(program)
        gl.uniform1i(
            gl.get_uniform_location(program, "sourceImage0"),
            0,
        )
        gl.uniform1i(
            gl.get_uniform_location(program, "sourceImage1"),
            1,
        )
        entry = _BloomProgram(
            program,
            gl.get_uniform_location(program, "parameters[0]"),
            gl.get_uniform_location(program, "argument"),
            gl.get_uniform_location(program, "textureSize0"),
            gl.get_uniform_location(program, "targetSize"),
            vectors,
        )
        self._programs[name] = entry
        return entry

    def _release_targets(self) -> None:
        for target in self._targets:
            dispose_post_surface(self._gl, target)
        self._targets = []
        self._size = (0, 0)

    def _allocate(self, width: int, height: int) -> None:
        self._release_targets()
        try:
            for dimension in bloom_target_sizes(width, height):
                self._targets.append(
                    create_post_surface(
                        self._gl,
                        dimension["width"],
                        dimension["height"],
                        self._gl.RGBA16F,
                    )
                )
            self._size = (width, height)
        except BaseException:
            self._release_targets()
            raise

    def apply(
        self,
        plan: Sequence[BloomDraw | BloomClear],
        glow: Mapping[str, int],
        source: Any,
        scene: Any,
    ) -> None:
        gl = self._gl
        if scene["width"] < 16 or scene["height"] < 16:
            return
        if self._size != (glow["width"], glow["height"]):
            self._allocate(glow["width"], glow["height"])
        gl.bind_vertex_array(self._vao)
        _disable_post_states(gl)
        gl.disable(gl.SCISSOR_TEST)
        gl.disable(gl.STENCIL_TEST)

        def as_image(value: Any) -> Mapping[str, Any]:
            if isinstance(value, Mapping):
                return value
            return {
                "texture": value.texture,
                "framebuffer": value.framebuffer,
                "width": value.width,
                "height": value.height,
            }

        def image(reference: int | str) -> Any:
            return as_image(
                source if reference == "scene" else self._targets[int(reference)]
            )

        for step in plan:
            output = as_image(
                scene if step.target == "scene" else self._targets[int(step.target)]
            )
            gl.bind_framebuffer(
                gl.FRAMEBUFFER,
                output["framebuffer"],
            )
            gl.viewport(
                0,
                0,
                output["width"],
                output["height"],
            )
            if isinstance(step, BloomClear):
                gl.clear_color(0.0, 0.0, 0.0, 0.0)
                gl.clear(gl.COLOR_BUFFER_BIT)
                continue
            entry = self._program(step.shader)
            gl.use_program(entry.program)
            _bind_blend(gl, step.blend)
            for slot, reference in enumerate(step.inputs):
                input_image = image(reference)
                gl.active_texture(gl.TEXTURE0 + slot)
                gl.bind_texture(gl.TEXTURE_2D, input_image["texture"])
                gl.bind_sampler(slot, self._sampler)
            first = image(step.inputs[0])
            _uniform4f(
                gl,
                entry.texture_size,
                (
                    first["width"],
                    first["height"],
                    1.0 / first["width"],
                    1.0 / first["height"],
                ),
            )
            _uniform4f(
                gl,
                entry.target_size,
                (
                    output["width"],
                    output["height"],
                    1.0 / output["width"],
                    1.0 / output["height"],
                ),
            )
            if entry.vectors > 0:
                gl.uniform4fv(
                    entry.params,
                    step.params,
                    0,
                    entry.vectors * 4,
                )
            gl.uniform4fv(entry.argument, step.argument)
            gl.draw_arrays(gl.TRIANGLES, 0, 3)
        gl.disable(gl.BLEND)
        gl.blend_equation(gl.FUNC_ADD)
        gl.bind_sampler(0, None)
        gl.bind_sampler(1, None)
        gl.bind_vertex_array(None)

    def dispose(self) -> None:
        gl = self._gl
        self._release_targets()
        for entry in self._programs.values():
            gl.delete_program(entry.program)
        self._programs.clear()
        gl.delete_sampler(self._sampler)
        gl.delete_vertex_array(self._vao)


def create_stage_bloom_pass(gl: Any) -> StageBloomPass:
    return StageBloomPass(gl)


@dataclass(slots=True)
class _Bloom2Program:
    program: Any
    uniforms: dict[str, Any]


_BLOOM2_PREFIX = """#version 300 es
precision highp float;
uniform sampler2D texture0;
uniform sampler2D texture1;
uniform sampler2D texture2;
uniform sampler2D texture3;
uniform vec4 textureSize0;
uniform vec4 targetSize;
uniform vec4 shaderParam0;
uniform vec4 shaderParam1;
uniform vec4 shaderParam2;
uniform vec4 starWeights[8];
uniform vec4 shaderParamArg0;
in vec2 uv;
out vec4 outputColor;"""
_BLOOM2_GAUSS = (0.008764, 0.026995, 0.064759, 0.120985, 0.176033, 0.199471)
_BLOOM2_REDUCE = """vec2 move=targetSize.zw*0.25;
vec4 color=texture(texture0,uv+vec2(-move.x,move.y));
color+=texture(texture0,uv+vec2(move.x,move.y));
color+=texture(texture0,uv+vec2(-move.x,-move.y));
color+=texture(texture0,uv+vec2(move.x,-move.y));
color/=4.0;
outputColor=max(color,vec4(0.0));"""
_BLOOM2_REDUCE16 = """vec4 color=vec4(0.0);
vec2 move=targetSize.zw*0.25;
vec2 hmove=move*0.5;
vec2 centers[4]=vec2[4](uv+vec2(-move.x,move.y),uv+vec2(move.x,move.y),uv+vec2(-move.x,-move.y),uv+vec2(move.x,-move.y));
for(int i=0;i<4;i++){
  color+=texture(texture0,centers[i]+vec2(-hmove.x,hmove.y));
  color+=texture(texture0,centers[i]+vec2(hmove.x,hmove.y));
  color+=texture(texture0,centers[i]+vec2(-hmove.x,-hmove.y));
  color+=texture(texture0,centers[i]+vec2(hmove.x,-hmove.y));
}
outputColor=max(color/16.0,vec4(0.0));"""
_BLOOM2_LUM_EXT = """vec4 color=texture(texture0,uv+vec2(shaderParam1.x,0.0));
color.g=texture(texture0,uv+vec2(shaderParam1.y,0.0)).g;
color.b=texture(texture0,uv+vec2(shaderParam1.z,0.0)).b;
float tone=texture(texture1,uv).r;
vec4 bloom=texture(texture2,uv);
color.rgb=mix(color.rgb,color.rgb*shaderParam1.w/(tone+0.001),shaderParam0.w);
color=max(color-shaderParam0.y,vec4(0.0));
float lum=dot(color.rgb,vec3(0.299,0.587,0.114));
lum-=shaderParam0.x+shaderParamArg0.x;
color=max(color*lum,vec4(0.0));
color.rgb*=shaderParam0.z;
color=max(color,bloom);
outputColor=color;"""
_BLOOM2_COPY = "outputColor=texture(texture0,uv);"
_BLOOM2_TONE_FUNCTIONS = """vec3 calcReinhard(vec3 rgb){return rgb/(1.0+rgb);}
vec3 calcFilmic(vec3 rgb){
  vec3 x=max(vec3(0.0),rgb-0.004);
  return (x*(6.2*x+0.5))/(x*(6.2*x+1.7)+0.06);
}
vec3 funcFilmic2(vec3 rgb,float A,float B,float C,float D,float E,float F){
  return ((rgb*(A*rgb+C*B)+D*E)/(rgb*(A*rgb+B)+D*F))-(E/F);
}
vec3 calcFilmic2(vec3 rgb,vec3 linearWhite,float A,float B,float C,float D,float E,float F){
  return funcFilmic2(rgb,A,B,C,D,E,F)/funcFilmic2(linearWhite,A,B,C,D,E,F);
}"""


def _bloom2_gauss_body(horizontal: bool) -> str:
    lines = [
        "vec2 ofs=textureSize0.zw;",
        "ofs.y=0.0;" if horizontal else "ofs.x=0.0;",
        "vec4 color=vec4(0.0);",
    ]
    for tap in range(5, 0, -1):
        lines.append(
            f"color+=texture(texture0,uv+ofs*{tap}.0)*{_BLOOM2_GAUSS[5 - tap]};"
        )
    lines.append(f"color+=texture(texture0,uv)*{_BLOOM2_GAUSS[5]};")
    for tap in range(1, 6):
        lines.append(
            f"color+=texture(texture0,uv-ofs*{tap}.0)*{_BLOOM2_GAUSS[5 - tap]};"
        )
    lines.append("outputColor=color;")
    return "\n".join(lines)


def _bloom2_star_body(shader: str) -> str:
    multiply = "*8.0" if shader == "starLong" else ""
    weight = "" if shader == "starShort" else "*starWeights[tap]"
    divide = "/8.0" if shader == "starShort" else ""
    return (
        "vec2 ofs=shaderParam0.xy*shaderParamArg0.xy*vec2(1.0,-1.0)"
        f"{multiply};\nvec4 color=vec4(0.0);\n"
        f"for(int tap=0;tap<8;tap++)color+=texture(texture0,uv-ofs*float(tap)){weight};\n"
        f"outputColor=color{divide};"
    )


def _bloom2_tone_body(mode: int, blue_shift: bool) -> str:
    lines = [
        "vec4 color=max(texture(texture0,uv),vec4(0.0));",
        "vec4 bloom=texture(texture1,uv);",
        "float tone=texture(texture3,uv).r;",
    ]
    if blue_shift:
        lines.extend(
            (
                "float blue=1.0-(tone+1.5)/4.1;",
                "blue*=shaderParam0.z;",
                "blue=clamp(blue,0.0,1.0);",
                "vec3 rod=dot(color.rgb,vec3(0.299,0.587,0.114))*vec3(1.05,0.97,1.27);",
                "color.rgb=mix(color.rgb,rod,blue);",
            )
        )
    if mode >= 1:
        lines.append(
            "color.rgb=mix(color.rgb,color.rgb*shaderParam0.w/(tone+0.001),shaderParam0.z);"
        )
    if mode == 2:
        lines.extend(
            (
                "color.rgb=pow(color.rgb,vec3(2.2));",
                "color.rgb=calcReinhard(color.rgb);",
                "color.rgb=pow(color.rgb,vec3(1.0/2.2));",
            )
        )
    elif mode == 3:
        lines.extend(
            (
                "color.rgb=pow(color.rgb,vec3(2.2));",
                "color.rgb=calcFilmic(color.rgb);",
            )
        )
    elif mode == 4:
        lines.extend(
            (
                "color.rgb=pow(color.rgb,vec3(2.2));",
                "color.rgb=calcFilmic2(color.rgb,vec3(shaderParam2.z),shaderParam1.x,shaderParam1.y,shaderParam1.z,shaderParam1.w,shaderParam2.x,shaderParam2.y);",
                "color.rgb=pow(color.rgb,vec3(1.0/2.2));",
            )
        )
    lines.extend(
        (
            "color.rgb+=bloom.rgb;",
            "if(any(greaterThan(color,vec4(999.9))))color=vec4(0.0);",
            "outputColor=color;",
        )
    )
    return "\n".join(lines)


_BLOOM2_TONE_WHITE = """vec2 move=textureSize0.zw;
vec2 hmove=move*0.5;
vec2 centers[4]=vec2[4](uv+vec2(-move.x,move.y),uv+vec2(move.x,move.y),uv+vec2(-move.x,-move.y),uv+vec2(move.x,-move.y));
float lumSum=0.0;
for(int i=0;i<4;i++){
  vec4 c=texture(texture0,centers[i]+vec2(-hmove.x,hmove.y));
  lumSum+=log(dot(c.rgb,vec3(0.299,0.587,0.114))+0.05);
  c=texture(texture0,centers[i]+vec2(hmove.x,hmove.y));
  lumSum+=log(dot(c.rgb,vec3(0.299,0.587,0.114))+0.05);
  c=texture(texture0,centers[i]+vec2(-hmove.x,-hmove.y));
  lumSum+=log(dot(c.rgb,vec3(0.299,0.587,0.114))+0.05);
  c=texture(texture0,centers[i]+vec2(hmove.x,-hmove.y));
  lumSum+=log(dot(c.rgb,vec3(0.299,0.587,0.114))+0.05);
}
lumSum/=16.0;
lumSum=exp(lumSum);
float tone=texture(texture1,uv).r;
lumSum=mix(tone,lumSum,shaderParam0.x);
lumSum=clamp(lumSum,0.01,999999.0);
outputColor=vec4(lumSum);"""


class StageBloom2Pass:
    def __init__(self, gl: Any) -> None:
        self._gl = gl
        self._programs: dict[str, _Bloom2Program] = {}
        self._vao = gl.create_vertex_array()
        self._sampler = create_post_sampler(gl, gl.LINEAR)
        self._black = gl.create_texture()
        gl.bind_texture(gl.TEXTURE_2D, self._black)
        gl.tex_image_2d(
            gl.TEXTURE_2D,
            0,
            gl.RGBA8,
            1,
            1,
            0,
            gl.RGBA,
            gl.UNSIGNED_BYTE,
            bytes((0, 0, 0, 255)),
        )
        self._levels: list[PostSurface] = []
        self._results: list[PostSurface] = []
        self._retina: list[PostSurface] = []
        self._stars: list[PostSurface] = []
        self._frame = -1
        self._size = (0, 0)
        self._tone_texture: Any = None

    def _program(self, key: str, body: str, functions: str = "") -> _Bloom2Program:
        existing = self._programs.get(key)
        if existing is not None:
            return existing
        gl = self._gl
        entry = _compile_raw_program(
            gl,
            f"{_BLOOM2_PREFIX}\n{functions}\nvoid main(){{\n{body}\n}}",
        )
        gl.use_program(entry)
        uniforms = {
            name: gl.get_uniform_location(entry, name)
            for name in (
                "textureSize0",
                "targetSize",
                "shaderParam0",
                "shaderParam1",
                "shaderParam2",
                "shaderParamArg0",
                "starWeights[0]",
            )
        }
        for index in range(4):
            gl.uniform1i(
                gl.get_uniform_location(entry, f"texture{index}"),
                index,
            )
        cached = _Bloom2Program(entry, uniforms)
        self._programs[key] = cached
        return cached

    def _shader_for(self, step: Bloom2Draw, bloom: Any) -> _Bloom2Program:
        if step.shader == "reduce":
            return self._program("reduce", _BLOOM2_REDUCE)
        if step.shader == "reduce16":
            return self._program("reduce16", _BLOOM2_REDUCE16)
        if step.shader == "lumExt":
            return self._program("lumExt", _BLOOM2_LUM_EXT)
        if step.shader == "gaussW":
            return self._program("gaussW", _bloom2_gauss_body(True))
        if step.shader == "gaussH":
            return self._program("gaussH", _bloom2_gauss_body(False))
        if step.shader in {"starLong", "starShort", "starSingle"}:
            return self._program(step.shader, _bloom2_star_body(step.shader))
        if step.shader == "copy":
            return self._program("copy", _BLOOM2_COPY)
        mode = int(_get(bloom, "toneMode", "tone_mode", default=0))
        blue = bool(_get(bloom, "blueShift", "blue_shift", default=False))
        return self._program(
            f"toneBright{mode}{blue}",
            _bloom2_tone_body(mode, blue),
            _BLOOM2_TONE_FUNCTIONS,
        )

    def _release(self) -> None:
        gl = self._gl
        for surface in (
            *self._levels,
            *self._results,
            *self._retina,
            *self._stars,
        ):
            dispose_post_surface(gl, surface)
        self._levels = []
        self._results = []
        self._retina = []
        self._stars = []
        self._size = (0, 0)
        self._frame = -1

    def _allocate(self, width: int, height: int) -> None:
        self._release()
        try:
            for dimension in bloom2_level_sizes(width, height):
                self._levels.append(
                    create_post_surface(
                        self._gl,
                        dimension["width"],
                        dimension["height"],
                        self._gl.RGBA16F,
                    )
                )
                self._results.append(
                    create_post_surface(
                        self._gl,
                        dimension["width"],
                        dimension["height"],
                        self._gl.RGBA16F,
                    )
                )
            for _ in range(2):
                self._retina.append(
                    create_post_surface(
                        self._gl,
                        1,
                        1,
                        self._gl.R16F,
                    )
                )
            self._size = (width, height)
        except BaseException:
            self._release()
            raise

    def reset_history(self) -> None:
        self._frame = -1
        self._tone_texture = None

    def _image_of(
        self,
        image: Bloom2Image,
        scene: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        if image.kind == "scene":
            return scene
        if image.kind == "tone":
            return {
                "texture": self._tone_texture,
                "width": 1,
                "height": 1,
            }
        if image.kind == "none":
            return {"texture": self._black, "width": 1, "height": 1}
        if image.kind == "level":
            assert image.index is not None
            surface = self._levels[image.index]
        elif image.kind == "result":
            assert image.index is not None
            surface = self._results[image.index]
        else:
            assert image.index is not None
            surface = self._stars[image.index]
        return {
            "texture": surface.texture,
            "width": surface.width,
            "height": surface.height,
        }

    def _run(
        self,
        entry: _Bloom2Program,
        target: Mapping[str, Any],
        inputs: Sequence[Mapping[str, Any]],
        params: np.ndarray,
        argument: np.ndarray,
    ) -> None:
        gl = self._gl
        gl.bind_framebuffer(gl.FRAMEBUFFER, target["framebuffer"])
        gl.viewport(0, 0, target["width"], target["height"])
        gl.use_program(entry.program)
        for slot, input_image in enumerate(inputs):
            gl.active_texture(gl.TEXTURE0 + slot)
            gl.bind_texture(gl.TEXTURE_2D, input_image["texture"])
            gl.bind_sampler(slot, self._sampler)
        first = inputs[0]
        _uniform4f(
            gl,
            entry.uniforms["textureSize0"],
            (
                first["width"],
                first["height"],
                1.0 / first["width"],
                1.0 / first["height"],
            ),
        )
        _uniform4f(
            gl,
            entry.uniforms["targetSize"],
            (
                target["width"],
                target["height"],
                1.0 / target["width"],
                1.0 / target["height"],
            ),
        )
        gl.uniform4fv(entry.uniforms["shaderParam0"], params, 0, 4)
        gl.uniform4fv(entry.uniforms["shaderParam1"], params, 4, 4)
        gl.uniform4fv(entry.uniforms["shaderParam2"], params, 8, 4)
        gl.uniform4fv(entry.uniforms["shaderParamArg0"], argument)
        if entry.uniforms["starWeights[0]"] is not None:
            gl.uniform4fv(
                entry.uniforms["starWeights[0]"],
                params,
                4,
                32,
            )
        gl.draw_arrays(gl.TRIANGLES, 0, 3)

    def _draw(
        self,
        step: Bloom2Draw,
        bloom: Any,
        scene: Mapping[str, Any],
        output: Mapping[str, Any],
    ) -> None:
        gl = self._gl
        if step.target == "output":
            target = output
        elif isinstance(step.target, Bloom2Target):
            assert step.target.index is not None
            if step.target.kind == "level":
                surface = self._levels[step.target.index]
            elif step.target.kind == "star":
                surface = self._stars[step.target.index]
            else:
                surface = self._results[step.target.index]
            target = {
                "framebuffer": surface.framebuffer,
                "width": surface.width,
                "height": surface.height,
            }
        else:
            raise ValueError("Bloom2 target differs")
        _bind_blend(gl, step.blend)
        self._run(
            self._shader_for(step, bloom),
            target,
            tuple(self._image_of(image, scene) for image in step.inputs),
            step.params,
            step.argument,
        )

    def apply(
        self,
        bloom: Any,
        glow: Mapping[str, int],
        source: Mapping[str, Any],
        scene: Mapping[str, Any],
        output: Any,
        history_frames: int = 1,
    ) -> bool:
        gl = self._gl
        if self._size != (glow["width"], glow["height"]):
            self._allocate(glow["width"], glow["height"])
        if not self._levels:
            return False
        plan = build_bloom2_plan(bloom, glow["width"], glow["height"])
        if plan.stars and not self._stars:
            try:
                for _ in range(3):
                    self._stars.append(
                        create_post_surface(
                            gl,
                            self._levels[0].width,
                            self._levels[0].height,
                            gl.RGBA16F,
                        )
                    )
            except BaseException:
                self._release()
                raise
        destination = {
            "framebuffer": output,
            "width": scene["width"],
            "height": scene["height"],
        }
        gl.bind_vertex_array(self._vao)
        _disable_post_states(gl)
        gl.disable(gl.BLEND)
        gl.depth_mask(False)
        gl.color_mask(True, True, True, True)
        for step in plan.reduction:
            self._draw(step, bloom, source, destination)
        top = len(self._levels) - 1
        tone_mode = int(_get(bloom, "toneMode", "tone_mode", default=0))
        if tone_mode != 0 and (self._frame < 0 or history_frames > 0):
            initialize = self._frame < 0
            if self._frame < 0:
                self._frame = 0
                self._run(
                    self._program("copy", _BLOOM2_COPY),
                    {
                        "framebuffer": self._retina[0].framebuffer,
                        "width": 1,
                        "height": 1,
                    },
                    (
                        {
                            "texture": self._levels[top].texture,
                            "width": self._levels[top].width,
                            "height": self._levels[top].height,
                        },
                    ),
                    np.zeros(12, dtype=np.float32),
                    np.zeros(4, dtype=np.float32),
                )
            read = self._retina[0 if self._frame % 2 == 0 else 1]
            write = self._retina[1 if self._frame % 2 == 0 else 0]
            tone_params = np.zeros(12, dtype=np.float32)
            speed = float(
                _get(bloom, "toneRetinaSpeed", "tone_retina_speed", default=0.0)
            )
            tone_params[0] = np.float32(
                speed
                if initialize or history_frames == 1
                else 1.0 - (1.0 - speed) ** history_frames
            )
            self._run(
                self._program("toneWhite", _BLOOM2_TONE_WHITE),
                {
                    "framebuffer": write.framebuffer,
                    "width": 1,
                    "height": 1,
                },
                (
                    {
                        "texture": self._levels[top].texture,
                        "width": self._levels[top].width,
                        "height": self._levels[top].height,
                    },
                    {
                        "texture": read.texture,
                        "width": 1,
                        "height": 1,
                    },
                ),
                tone_params,
                np.zeros(4, dtype=np.float32),
            )
            self._tone_texture = write.texture
            self._frame += 1
        elif tone_mode == 0:
            gl.bind_framebuffer(gl.FRAMEBUFFER, self._retina[0].framebuffer)
            gl.clear_color(1.0, 1.0, 1.0, 1.0)
            gl.clear(gl.COLOR_BUFFER_BIT)
            self._tone_texture = self._retina[0].texture
            self._frame = -1
        if plan.stars:
            gl.bind_framebuffer(gl.FRAMEBUFFER, self._stars[2].framebuffer)
            gl.clear_color(0.0, 0.0, 0.0, 0.0)
            gl.clear(gl.COLOR_BUFFER_BIT)
            for step in plan.stars:
                self._draw(step, bloom, scene, destination)
        for step in plan.bloom:
            self._draw(step, bloom, scene, destination)
        self._draw(plan.final, bloom, scene, destination)
        for slot in range(4):
            gl.bind_sampler(slot, None)
        gl.bind_vertex_array(None)
        return True

    def dispose(self) -> None:
        gl = self._gl
        self._release()
        for cached in self._programs.values():
            gl.delete_program(cached.program)
        self._programs.clear()
        gl.delete_texture(self._black)
        gl.delete_sampler(self._sampler)
        gl.delete_vertex_array(self._vao)


def create_stage_bloom2_pass(gl: Any) -> StageBloom2Pass:
    return StageBloom2Pass(gl)


_GLOW_HEIGHT = 1080


@dataclass(slots=True)
class _PostSurface:
    texture: Any
    framebuffer: Any
    internal_format: int


class StagePost:
    def __init__(self, gl: Any) -> None:
        if not gl.get_extension("EXT_color_buffer_float"):
            raise RuntimeError("Stage post: half-float render targets are unavailable")
        self._gl = gl
        color_program = _compile_raw_program(gl, COLOR2_FRAGMENT)
        self._program = PostProgram(color_program, {})
        self._uniforms = {
            "image": gl.get_uniform_location(
                self._program.program,
                "sourceImage",
            ),
            "apply": gl.get_uniform_location(
                self._program.program,
                "applyCurve",
            ),
            "color": gl.get_uniform_location(
                self._program.program,
                "colorSaturation",
            ),
            "curve": gl.get_uniform_location(
                self._program.program,
                "brightnessContrastGammaPower",
            ),
        }
        self._vao = gl.create_vertex_array()
        self._sampler = create_post_sampler(gl, gl.LINEAR)
        self._bloom_pass: StageBloomPass | None = None
        self._bloom2_pass: StageBloom2Pass | None = None
        self._mlaa_pass: StageMlaaPass | None = None
        self._fxaa3_pass: StageFxaa3Pass | None = None
        self._dof_pass: StageDofPass | None = None
        self._scene: _PostSurface | None = None
        self._aux: _PostSurface | None = None
        self._glow_copy: _PostSurface | None = None
        self._dof_copy: _PostSurface | None = None
        self._depth: Any = None
        self._depth_snapshot: tuple[Any, Any] | None = None
        self._size = (0, 0)
        self._previous_tick: int | None = None
        self._history_frames = 1

    def _create_surface(
        self,
        width: int,
        height: int,
        with_depth: bool,
    ) -> _PostSurface:
        gl = self._gl
        texture = gl.create_texture()
        framebuffer = gl.create_framebuffer()
        try:
            if not texture or not framebuffer:
                raise RuntimeError("Stage post: cannot create a target")
            gl.bind_texture(gl.TEXTURE_2D, texture)
            gl.tex_storage_2d(
                gl.TEXTURE_2D,
                1,
                gl.RGBA16F,
                width,
                height,
            )
            gl.bind_framebuffer(gl.FRAMEBUFFER, framebuffer)
            gl.framebuffer_texture_2d(
                gl.FRAMEBUFFER,
                gl.COLOR_ATTACHMENT0,
                gl.TEXTURE_2D,
                texture,
                0,
            )
            if with_depth:
                gl.framebuffer_renderbuffer(
                    gl.FRAMEBUFFER,
                    gl.DEPTH_STENCIL_ATTACHMENT,
                    gl.RENDERBUFFER,
                    self._depth,
                )
            if gl.check_framebuffer_status(gl.FRAMEBUFFER) != gl.FRAMEBUFFER_COMPLETE:
                raise RuntimeError("Stage post: a target is incomplete")
            return _PostSurface(
                texture,
                framebuffer,
                gl.RGBA16F,
            )
        except BaseException:
            gl.delete_framebuffer(framebuffer)
            gl.delete_texture(texture)
            raise

    def _release_surface(self, surface: _PostSurface | None) -> None:
        if surface is None:
            return
        self._gl.delete_texture(surface.texture)
        self._gl.delete_framebuffer(surface.framebuffer)

    def _release(self) -> None:
        gl = self._gl
        for surface in (
            self._scene,
            self._aux,
            self._glow_copy,
            self._dof_copy,
        ):
            self._release_surface(surface)
        if self._depth_snapshot is not None:
            gl.delete_texture(self._depth_snapshot[0])
            gl.delete_framebuffer(self._depth_snapshot[1])
        if self._depth is not None:
            gl.delete_renderbuffer(self._depth)
        self._scene = None
        self._aux = None
        self._glow_copy = None
        self._dof_copy = None
        self._depth = None
        self._depth_snapshot = None
        self._size = (0, 0)

    def _resolve(
        self,
        source: _PostSurface,
        destination: Any,
        curve: Any,
        width: int | None = None,
        height: int | None = None,
    ) -> None:
        gl = self._gl
        output_width = self._size[0] if width is None else width
        output_height = self._size[1] if height is None else height
        gl.bind_framebuffer(gl.FRAMEBUFFER, destination)
        gl.viewport(0, 0, output_width, output_height)
        gl.disable(gl.DEPTH_TEST)
        gl.disable(gl.BLEND)
        gl.disable(gl.CULL_FACE)
        gl.color_mask(True, True, True, True)
        gl.use_program(self._program.program)
        gl.active_texture(gl.TEXTURE0)
        gl.bind_texture(gl.TEXTURE_2D, source.texture)
        gl.bind_sampler(0, self._sampler)
        gl.uniform1i(self._uniforms["image"], 0)
        gl.uniform1i(
            self._uniforms["apply"],
            1 if curve is not None else 0,
        )
        if curve is not None:
            gl.uniform4fv(
                self._uniforms["color"],
                _get(curve, "colorSaturation", "color_saturation"),
            )
            gl.uniform4fv(
                self._uniforms["curve"],
                _get(
                    curve,
                    "brightnessContrastGammaPower",
                    "brightness_contrast_gamma_power",
                ),
            )
        gl.bind_vertex_array(self._vao)
        gl.draw_arrays(gl.TRIANGLES, 0, 3)
        gl.bind_vertex_array(None)
        gl.bind_sampler(0, None)

    def _glow_source(
        self,
        current: _PostSurface,
        glow: Mapping[str, int],
    ) -> Mapping[str, Any]:
        if self._size[1] <= _GLOW_HEIGHT:
            return {
                "texture": current.texture,
                "width": self._size[0],
                "height": self._size[1],
            }
        if self._glow_copy is None:
            self._glow_copy = self._create_surface(
                glow["width"],
                glow["height"],
                False,
            )
        self._resolve(
            current,
            self._glow_copy.framebuffer,
            None,
            glow["width"],
            glow["height"],
        )
        return {
            "texture": self._glow_copy.texture,
            "width": glow["width"],
            "height": glow["height"],
        }

    def begin(
        self,
        width: int,
        height: int,
        frame: Any = None,
    ) -> None:
        gl = self._gl
        reset = frame is not None and (
            bool(_get(frame, "reset", default=False))
            or (
                self._previous_tick is not None
                and int(_get(frame, "tick")) < self._previous_tick
            )
        )
        if reset and self._bloom2_pass is not None:
            self._bloom2_pass.reset_history()
        self._history_frames = (
            1
            if frame is None or reset or self._previous_tick is None
            else int(_get(frame, "tick")) - self._previous_tick
        )
        self._previous_tick = None if frame is None else int(_get(frame, "tick"))
        if self._scene is None or self._size != (width, height):
            if self._bloom2_pass is not None:
                self._bloom2_pass.reset_history()
            self._release()
            try:
                self._depth = gl.create_renderbuffer()
                if not self._depth:
                    raise RuntimeError("Stage post: cannot create a depth buffer")
                gl.bind_renderbuffer(gl.RENDERBUFFER, self._depth)
                gl.renderbuffer_storage(
                    gl.RENDERBUFFER,
                    gl.DEPTH24_STENCIL8,
                    width,
                    height,
                )
                self._scene = self._create_surface(
                    width,
                    height,
                    True,
                )
                self._size = (width, height)
            except BaseException:
                self._release()
                raise
        gl.bind_framebuffer(gl.FRAMEBUFFER, self._scene.framebuffer)
        gl.viewport(0, 0, width, height)
        gl.color_mask(True, True, True, True)
        gl.depth_mask(True)
        gl.clear_color(0.0, 0.0, 0.0, 1.0)
        gl.clear_depth(1.0)
        gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT)

    def snapshot_depth(self) -> Any:
        gl = self._gl
        if self._depth_snapshot is None:
            texture = gl.create_texture()
            framebuffer = gl.create_framebuffer()
            try:
                if not texture or not framebuffer:
                    raise RuntimeError("Stage post: cannot create a depth snapshot")
                gl.active_texture(gl.TEXTURE0)
                gl.bind_texture(gl.TEXTURE_2D, texture)
                gl.tex_storage_2d(
                    gl.TEXTURE_2D,
                    1,
                    gl.DEPTH24_STENCIL8,
                    self._size[0],
                    self._size[1],
                )
                gl.tex_parameter_i(
                    gl.TEXTURE_2D,
                    gl.TEXTURE_MIN_FILTER,
                    gl.NEAREST,
                )
                gl.tex_parameter_i(
                    gl.TEXTURE_2D,
                    gl.TEXTURE_MAG_FILTER,
                    gl.NEAREST,
                )
                gl.bind_framebuffer(gl.DRAW_FRAMEBUFFER, framebuffer)
                gl.framebuffer_texture_2d(
                    gl.DRAW_FRAMEBUFFER,
                    gl.DEPTH_STENCIL_ATTACHMENT,
                    gl.TEXTURE_2D,
                    texture,
                    0,
                )
                gl.draw_buffers((gl.NONE,))
                if (
                    gl.check_framebuffer_status(gl.DRAW_FRAMEBUFFER)
                    != gl.FRAMEBUFFER_COMPLETE
                ):
                    raise RuntimeError("Stage post: depth snapshot is incomplete")
                self._depth_snapshot = (texture, framebuffer)
            except BaseException:
                gl.delete_texture(texture)
                gl.delete_framebuffer(framebuffer)
                raise
        scissor = bool(gl.is_enabled(gl.SCISSOR_TEST))
        if scissor:
            gl.disable(gl.SCISSOR_TEST)
        assert self._scene is not None
        gl.bind_framebuffer(gl.READ_FRAMEBUFFER, self._scene.framebuffer)
        gl.bind_framebuffer(
            gl.DRAW_FRAMEBUFFER,
            self._depth_snapshot[1],
        )
        gl.blit_framebuffer(
            0,
            0,
            self._size[0],
            self._size[1],
            0,
            0,
            self._size[0],
            self._size[1],
            gl.DEPTH_BUFFER_BIT,
            gl.NEAREST,
        )
        gl.bind_framebuffer(gl.FRAMEBUFFER, self._scene.framebuffer)
        if scissor:
            gl.enable(gl.SCISSOR_TEST)
        return self._depth_snapshot[0]

    def end(
        self,
        filters: Sequence[Any],
        destination: Any,
        after: Callable[[], None] | None = None,
        camera: Any = None,
    ) -> None:
        gl = self._gl
        assert self._scene is not None
        current = self._scene
        kinds = [str(_get(item, "kind")) for item in filters]
        filter_depth = self.snapshot_depth() if "dof" in kinds else None
        glow = {
            "width": max(
                1,
                math.floor(self._size[0] * _GLOW_HEIGHT / self._size[1] + 0.5),
            ),
            "height": _GLOW_HEIGHT,
        }
        last_was_bloom = False

        def into_destination(index: int) -> bool:
            return after is None and index == len(filters) - 1

        for index, (filter_value, kind) in enumerate(zip(filters, kinds, strict=True)):
            if kind == "bloom":
                bloom = _get(filter_value, "bloom")
                plan = build_bloom_plan(
                    bloom,
                    glow["width"],
                    glow["height"],
                )
                if self._bloom_pass is None:
                    self._bloom_pass = create_stage_bloom_pass(gl)
                self._bloom_pass.apply(
                    plan,
                    glow,
                    self._glow_source(current, glow),
                    {
                        "framebuffer": current.framebuffer,
                        "width": self._size[0],
                        "height": self._size[1],
                    },
                )
                last_was_bloom = True
                continue
            last_was_bloom = False
            if kind == "dof":
                if camera is None:
                    raise RuntimeError("Stage depth-of-field: camera is unavailable")
                last = into_destination(index)
                if self._aux is None and not last:
                    self._aux = self._create_surface(
                        self._size[0],
                        self._size[1],
                        True,
                    )
                if self._dof_copy is None:
                    self._dof_copy = self._create_surface(
                        self._size[0],
                        self._size[1],
                        False,
                    )
                next_surface = (
                    None
                    if last
                    else self._aux
                    if current is self._scene
                    else self._scene
                )
                if self._dof_pass is None:
                    self._dof_pass = create_stage_dof_pass(gl)
                self._dof_pass.apply(
                    _get(filter_value, "dof"),
                    camera,
                    {
                        "texture": current.texture,
                        "width": self._size[0],
                        "height": self._size[1],
                        "internal_format": current.internal_format,
                    },
                    {
                        "texture": self._dof_copy.texture,
                        "framebuffer": self._dof_copy.framebuffer,
                    },
                    filter_depth,
                    (
                        next_surface.framebuffer
                        if next_surface is not None
                        else destination
                    ),
                )
                if next_surface is not None:
                    current = next_surface
                continue
            if kind == "bloom2":
                last = into_destination(index)
                if self._aux is None and not last:
                    self._aux = self._create_surface(
                        self._size[0],
                        self._size[1],
                        True,
                    )
                next_surface = (
                    None
                    if last
                    else self._aux
                    if current is self._scene
                    else self._scene
                )
                if self._bloom2_pass is None:
                    self._bloom2_pass = create_stage_bloom2_pass(gl)
                applied = self._bloom2_pass.apply(
                    _get(filter_value, "bloom2"),
                    glow,
                    self._glow_source(current, glow),
                    {
                        "texture": current.texture,
                        "width": self._size[0],
                        "height": self._size[1],
                    },
                    (
                        next_surface.framebuffer
                        if next_surface is not None
                        else destination
                    ),
                    self._history_frames,
                )
                if not applied:
                    self._resolve(
                        current,
                        (
                            next_surface.framebuffer
                            if next_surface is not None
                            else destination
                        ),
                        None,
                    )
                if next_surface is not None:
                    current = next_surface
                continue
            if kind in {"mlaa", "fxaa3"}:
                fxaa = _get(filter_value, "fxaa3")
                if kind == "fxaa3" and bool(_get(fxaa, "repeat", default=False)):
                    if self._aux is None:
                        self._aux = self._create_surface(
                            self._size[0],
                            self._size[1],
                            True,
                        )
                    intermediate = self._aux if current is self._scene else self._scene
                    if self._fxaa3_pass is None:
                        self._fxaa3_pass = create_stage_fxaa3_pass(gl)
                    self._fxaa3_pass.apply(
                        current,
                        intermediate.framebuffer,
                        self._size[0],
                        self._size[1],
                    )
                    current = intermediate
                last = into_destination(index)
                if self._aux is None and not last:
                    self._aux = self._create_surface(
                        self._size[0],
                        self._size[1],
                        True,
                    )
                next_surface = (
                    None
                    if last
                    else self._aux
                    if current is self._scene
                    else self._scene
                )
                target = (
                    next_surface.framebuffer
                    if next_surface is not None
                    else destination
                )
                if kind == "mlaa":
                    if self._mlaa_pass is None:
                        self._mlaa_pass = create_stage_mlaa_pass(gl)
                    self._mlaa_pass.apply(
                        _get(filter_value, "mlaa"),
                        current,
                        target,
                        self._size[0],
                        self._size[1],
                    )
                else:
                    if self._fxaa3_pass is None:
                        self._fxaa3_pass = create_stage_fxaa3_pass(gl)
                    self._fxaa3_pass.apply(
                        current,
                        target,
                        self._size[0],
                        self._size[1],
                    )
                if next_surface is not None:
                    current = next_surface
                continue
            if into_destination(index):
                self._resolve(
                    current,
                    destination,
                    _get(filter_value, "color2"),
                )
                continue
            if self._aux is None:
                self._aux = self._create_surface(
                    self._size[0],
                    self._size[1],
                    True,
                )
            next_surface = self._aux if current is self._scene else self._scene
            self._resolve(
                current,
                next_surface.framebuffer,
                _get(filter_value, "color2"),
            )
            current = next_surface
        if after is not None:
            gl.bind_framebuffer(gl.FRAMEBUFFER, current.framebuffer)
            gl.viewport(0, 0, self._size[0], self._size[1])
            after()
            self._resolve(current, destination, None)
        elif not filters or last_was_bloom:
            self._resolve(current, destination, None)

    def dispose(self) -> None:
        gl = self._gl
        self._release()
        for pass_ in (
            self._bloom_pass,
            self._bloom2_pass,
            self._mlaa_pass,
            self._fxaa3_pass,
            self._dof_pass,
        ):
            if pass_ is not None:
                pass_.dispose()
        gl.delete_sampler(self._sampler)
        gl.delete_vertex_array(self._vao)
        gl.delete_program(self._program.program)


def create_stage_post(gl: Any) -> StagePost:
    return StagePost(gl)


__all__ = [
    "COLOR2_FRAGMENT",
    "DOF_COMBINE_SHADER",
    "DOF_COPY_SHADER",
    "DOF_DEPTH_SHADER",
    "DOF_DOWN_SHADER",
    "DOF_NEAR_SHADER",
    "DOF_SMALL_SHADER",
    "FXAA3_SHADER",
    "MLAA_BLEND_SHADER",
    "MLAA_EDGE_SHADER",
    "NO_BLUR_COC",
    "POST_PREFIX",
    "POST_VERTEX",
    "PostProgram",
    "PostSurface",
    "StageBloom2Pass",
    "StageBloomPass",
    "StageDofPass",
    "StageFxaa3Pass",
    "StageMlaaPass",
    "StagePost",
    "StagePostGl",
    "create_post_program",
    "create_post_sampler",
    "create_post_surface",
    "create_stage_bloom2_pass",
    "create_stage_bloom_pass",
    "create_stage_dof_pass",
    "create_stage_fxaa3_pass",
    "create_stage_mlaa_pass",
    "create_stage_post",
    "dispose_post_surface",
    "dof_gaussian_shader",
    "mlaa_weight_shader",
]
