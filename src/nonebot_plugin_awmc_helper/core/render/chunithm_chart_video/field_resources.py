"""落雪 ``field/draw.ts`` 的公开资源工厂与逐帧 draw producer。

资源所有权、状态编译、sampler 缓存、mesh 上传和 draw 顺序都从主 renderer
抽到这里。结构 GL 目标走 WebGL 风格协议；ModernGL 目标由
:class:`ModernglFieldBackend` 适配。
"""

from __future__ import annotations

from typing import Any, Protocol
from dataclasses import dataclass
from collections.abc import Mapping, Callable, Sequence

import numpy as np

from .field_pack import (
    FieldPackData,
    FieldStaticMesh,
)
from .gpu_samplers import (
    SamplerCache,
    create_sampler_cache,
    stage_sampler_parameters,
)
from .gpu_uniforms import (
    UniformScratch,
    resolve_uniforms,
    apply_packed_textures,
    apply_packed_uniforms,
    create_uniform_scratch,
    clear_packed_texture_cache,
)
from .field_barlines import BAR_CAPACITY, barline_scale
from .shader_compile import ProgramSource, compile_program
from .field_primitives import (
    FieldFrame,
    wall_z,
    model_depth,
    affine_to_webgl,
    matrix_to_webgl,
    primitive_depth,
    wall_attributes,
    field_frame_depths,
)
from .gpu_device_state import (
    DEVICE_UNIFORMS,
    DeviceState,
    DeviceStateSet,
    compile_device_state,
    assert_device_uniforms,
)

DEVICE_LOCATIONS = ("uViewProjection", "uWorld", "uScalar", "uTexture0")


@dataclass(frozen=True, slots=True)
class FieldDrawResult:
    draws: int


@dataclass(frozen=True, slots=True)
class FieldDraw:
    """一帧的一项 Field draw。"""

    pass_index: int
    key: int
    depth: float
    _draw: Callable[[], FieldDrawResult]

    def draw(self) -> FieldDrawResult:
        return self._draw()


class FieldResources(Protocol):
    """Field 资源生命周期与逐帧 draw 合同。"""

    def draws(self, frame: FieldFrame) -> list[FieldDraw]: ...

    def dispose(self) -> None: ...


@dataclass(frozen=True, slots=True)
class FieldGlContext:
    """Field 资源创建所需的 GL、状态与外部纹理。"""

    gl: Any
    device_state: DeviceState
    textures: Mapping[str, Any]
    backend: "FieldBackend | None" = None


@dataclass(frozen=True, slots=True)
class UploadedFieldMesh:
    vao: Any
    index_count: int
    index_type: int
    buffers: Mapping[str, Any]
    index_buffer: Any


class FieldBackend(Protocol):
    """Field 资源所需的最小渲染后端；同时供结构 GL 与 ModernGL 实现。"""

    uniform_target: Any
    sampler_target: Any

    def compile_program(self, name: str, vertex: str, fragment: str) -> Any: ...

    def delete_program(self, program: Any) -> None: ...

    def upload_mesh(
        self,
        program: Any,
        attributes: Sequence[tuple[str, int, np.ndarray]],
        indices: np.ndarray,
        dynamic: frozenset[str] = frozenset(),
    ) -> UploadedFieldMesh: ...

    def update_vertex_buffer(
        self,
        mesh: UploadedFieldMesh,
        name: str,
        values: np.ndarray,
    ) -> None: ...

    def select_program(self, program: Any) -> None: ...

    def set_matrix4(self, program: Any, name: str, value: np.ndarray) -> None: ...

    def bind_texture(
        self,
        program: Any,
        unit: int,
        texture: Any,
        sampler: Any,
    ) -> None: ...

    def draw_indexed(self, mesh: UploadedFieldMesh) -> None: ...

    def delete_mesh(self, mesh: UploadedFieldMesh) -> None: ...


class StructuralFieldBackend:
    """面向 WebGL 风格结构协议的 Field 后端。"""

    FLOAT = 0x1406
    UNSIGNED_SHORT = 0x1403
    UNSIGNED_INT = 0x1405
    ARRAY_BUFFER = 0x8892
    ELEMENT_ARRAY_BUFFER = 0x8893
    STATIC_DRAW = 0x88E4
    DYNAMIC_DRAW = 0x88E8
    TRIANGLES = 0x0004
    TEXTURE_2D = 0x0DE1
    TEXTURE0 = 0x84C0

    def __init__(self, gl: Any) -> None:
        self.gl = gl
        self.uniform_target = gl
        self.sampler_target = gl

    def compile_program(self, name: str, vertex: str, fragment: str) -> Any:
        return compile_program(
            self.gl,
            ProgramSource(name, vertex, fragment),
        )

    def delete_program(self, program: Any) -> None:
        self.gl.delete_program(program)

    def upload_mesh(
        self,
        program: Any,
        attributes: Sequence[tuple[str, int, np.ndarray]],
        indices: np.ndarray,
        dynamic: frozenset[str] = frozenset(),
    ) -> UploadedFieldMesh:
        gl = self.gl
        vao = gl.create_vertex_array()
        if vao is None:
            raise RuntimeError("A vertex array object is required for field drawing")
        gl.bind_vertex_array(vao)
        buffers: dict[str, Any] = {}
        for name, size, values in attributes:
            location = gl.get_attrib_location(program, name)
            if location < 0:
                continue
            buffer = gl.create_buffer()
            if buffer is None:
                raise RuntimeError("A buffer is required for field drawing")
            buffers[name] = buffer
            gl.bind_buffer(self.ARRAY_BUFFER, buffer)
            gl.buffer_data(
                self.ARRAY_BUFFER,
                bytes(values),
                self.DYNAMIC_DRAW if name in dynamic else self.STATIC_DRAW,
            )
            gl.enable_vertex_attrib_array(location)
            gl.vertex_attrib_pointer(
                location,
                size,
                self.FLOAT,
                False,
                0,
                0,
            )
        index_buffer = gl.create_buffer()
        if index_buffer is None:
            raise RuntimeError("A buffer is required for field drawing")
        gl.bind_buffer(self.ELEMENT_ARRAY_BUFFER, index_buffer)
        gl.buffer_data(
            self.ELEMENT_ARRAY_BUFFER,
            indices.tobytes(),
            self.STATIC_DRAW,
        )
        gl.bind_vertex_array(None)
        return UploadedFieldMesh(
            vao=vao,
            index_count=len(indices),
            index_type=(
                self.UNSIGNED_SHORT
                if indices.dtype.itemsize == 2
                else self.UNSIGNED_INT
            ),
            buffers=buffers,
            index_buffer=index_buffer,
        )

    def update_vertex_buffer(
        self,
        mesh: UploadedFieldMesh,
        name: str,
        values: np.ndarray,
    ) -> None:
        buffer = mesh.buffers.get(name)
        if buffer is None:
            raise RuntimeError(f"Field mesh has no buffer {name}")
        self.gl.bind_buffer(self.ARRAY_BUFFER, buffer)
        self.gl.buffer_sub_data(
            self.ARRAY_BUFFER,
            0,
            bytes(values),
        )

    def select_program(self, program: Any) -> None:
        self.gl.use_program(program)

    def set_matrix4(self, program: Any, name: str, value: np.ndarray) -> None:
        location = self.gl.get_uniform_location(program, name)
        if location is not None:
            self.gl.uniform_matrix4fv(
                location,
                False,
                np.asarray(value, dtype="f4").reshape(-1).tolist(),
            )

    def bind_texture(
        self,
        program: Any,
        unit: int,
        texture: Any,
        sampler: Any,
    ) -> None:
        gl = self.gl
        gl.active_texture(self.TEXTURE0 + unit)
        gl.bind_texture(self.TEXTURE_2D, texture)
        gl.bind_sampler(unit, sampler)
        location = gl.get_uniform_location(program, f"uTexture{unit}")
        if location is not None:
            gl.uniform1i(location, unit)

    def draw_indexed(self, mesh: UploadedFieldMesh) -> None:
        self.gl.bind_vertex_array(mesh.vao)
        self.gl.draw_elements(
            self.TRIANGLES,
            mesh.index_count,
            mesh.index_type,
            0,
        )
        self.gl.bind_vertex_array(None)

    def delete_mesh(self, mesh: UploadedFieldMesh) -> None:
        self.gl.delete_vertex_array(mesh.vao)
        for buffer in mesh.buffers.values():
            self.gl.delete_buffer(buffer)
        self.gl.delete_buffer(mesh.index_buffer)


class ModernglFieldBackend:
    """把既有 ``ModernglGpuRuntime`` 适配为 Field backend。"""

    def __init__(self, runtime: Any) -> None:
        self.runtime = runtime
        self.context = runtime.context
        self.uniform_target = runtime.uniform
        self.sampler_target = runtime.sampler

    def compile_program(self, name: str, vertex: str, fragment: str) -> Any:
        try:
            return self.context.program(
                vertex_shader=vertex,
                fragment_shader=fragment,
            )
        except Exception as exc:
            raise RuntimeError(f"Field program {name} did not compile") from exc

    def delete_program(self, program: Any) -> None:
        release = getattr(program, "release", None)
        if callable(release):
            release()

    def upload_mesh(
        self,
        program: Any,
        attributes: Sequence[tuple[str, int, np.ndarray]],
        indices: np.ndarray,
        dynamic: frozenset[str] = frozenset(),
    ) -> UploadedFieldMesh:
        context = self.context
        content: list[tuple[Any, str, str]] = []
        buffers: dict[str, Any] = {}
        for name, size, values in attributes:
            try:
                program[name]
            except (KeyError, AttributeError):
                continue
            data = np.ascontiguousarray(values, dtype="f4").tobytes()
            buffer = context.buffer(data)
            buffers[name] = buffer
            content.append((buffer, f"{size}f", name))
        index_data = np.ascontiguousarray(indices).tobytes()
        index_buffer = context.buffer(index_data)
        element_size = int(indices.dtype.itemsize)
        vao = context.vertex_array(
            program,
            content,
            index_buffer=index_buffer,
            index_element_size=element_size,
        )
        return UploadedFieldMesh(
            vao=vao,
            index_count=len(indices),
            index_type=0x1403 if element_size == 2 else 0x1405,
            buffers=buffers,
            index_buffer=index_buffer,
        )

    def update_vertex_buffer(
        self,
        mesh: UploadedFieldMesh,
        name: str,
        values: np.ndarray,
    ) -> None:
        buffer = mesh.buffers.get(name)
        if buffer is None:
            raise RuntimeError(f"Field mesh has no buffer {name}")
        data = np.ascontiguousarray(values, dtype="f4").tobytes()
        buffer.orphan(len(data))
        buffer.write(data)

    def select_program(self, program: Any) -> None:
        # ModernGL binds the program with the VAO; uniform objects write directly
        # through their program handle.
        del program

    def set_matrix4(self, program: Any, name: str, value: np.ndarray) -> None:
        location = self.uniform_target.get_uniform_location(program, name)
        matrix = np.asarray(value, dtype="f4").reshape(4, 4)
        self.uniform_target.uniform_matrix4fv(location, False, matrix)

    def bind_texture(
        self,
        program: Any,
        unit: int,
        texture: Any,
        sampler: Any,
    ) -> None:
        target = self.uniform_target
        target.active_texture(target.TEXTURE0 + unit)
        target.bind_texture(target.TEXTURE_2D, texture)
        target.bind_sampler(unit, sampler)
        location = target.get_uniform_location(program, f"uTexture{unit}")
        target.uniform1i(location, unit)

    def draw_indexed(self, mesh: UploadedFieldMesh) -> None:
        mesh.vao.render(4, vertices=mesh.index_count)

    def delete_mesh(self, mesh: UploadedFieldMesh) -> None:
        release = getattr(mesh.vao, "release", None)
        if callable(release):
            release()
        for buffer in mesh.buffers.values():
            buffer.release()
        mesh.index_buffer.release()


def _meta_value(
    record: Any,
    snake: str,
    camel: str,
    default: Any = None,
) -> Any:
    if isinstance(record, Mapping):
        if snake in record:
            return record[snake]
        return record.get(camel, default)
    return getattr(record, snake, getattr(record, camel, default))


def _texture_entry(context: FieldGlContext, name: str) -> Any:
    entry = context.textures.get(name)
    if entry is None:
        raise ValueError(f"Field texture {name} is not uploaded")
    if isinstance(entry, Mapping):
        value = entry.get("texture")
    else:
        value = getattr(entry, "texture", entry)
    if value is None:
        raise ValueError(f"Field texture {name} is not uploaded")
    return value


def _sampler_fields(
    record: Any,
    owner: str,
) -> dict[str, Any]:
    if isinstance(record, Mapping):
        state = {
            "address_u": record.get("address_u", record.get("addressU")),
            "address_v": record.get("address_v", record.get("addressV")),
            "min_filter": record.get("min_filter", record.get("minFilter")),
            "mag_filter": record.get("mag_filter", record.get("magFilter")),
            "mip_filter": record.get("mip_filter", record.get("mipFilter")),
            "max_mip_level": record.get(
                "max_mip_level",
                record.get("maxMipLevel"),
            ),
            "max_anisotropy": record.get(
                "max_anisotropy",
                record.get("maxAnisotropy"),
            ),
        }
    else:
        state = {
            "address_u": _meta_value(record, "address_u", "addressU"),
            "address_v": _meta_value(record, "address_v", "addressV"),
            "min_filter": _meta_value(record, "min_filter", "minFilter"),
            "mag_filter": _meta_value(record, "mag_filter", "magFilter"),
            "mip_filter": _meta_value(record, "mip_filter", "mipFilter"),
            "max_mip_level": _meta_value(
                record,
                "max_mip_level",
                "maxMipLevel",
            ),
            "max_anisotropy": _meta_value(
                record,
                "max_anisotropy",
                "maxAnisotropy",
            ),
        }
    if all(type(value) is int for value in state.values()):
        return state
    raise ValueError(f"{owner} records a sampler the field cannot draw with")


def _commands(value: Any) -> tuple[tuple[int, int], ...]:
    if not isinstance(value, (tuple, list)):
        return ()
    return tuple((int(item[0]), int(item[1])) for item in value)


@dataclass(slots=True)
class _UploadedStatic:
    program: Any
    locations: dict[str, Any | None]
    state: DeviceStateSet
    mesh: UploadedFieldMesh
    textures: dict[int, Any]
    units: tuple[int, ...]
    samplers: tuple[Any, ...]
    uniforms: Mapping[str, Any]
    world: np.ndarray
    pass_index: int
    key: int
    sort_distance_offset: float
    sort_world3x4: tuple[float, ...]


class _FieldResourceSet:
    def __init__(
        self,
        context: FieldGlContext,
        data: FieldPackData,
        backend: FieldBackend,
    ) -> None:
        self.context = context
        self.data = data
        self.backend = backend
        self.device_state = context.device_state
        self._programs: dict[str, Any] = {}
        self._meshes: list[UploadedFieldMesh] = []
        self._sampler_cache: SamplerCache = create_sampler_cache(backend.sampler_target)
        self._disposed = False
        self._scratch: UniformScratch = create_uniform_scratch()

    def _compile(
        self,
        name: str,
        vertex: str,
        fragment: str,
    ) -> Any:
        program = self.backend.compile_program(name, vertex, fragment)
        self._programs[name] = program
        return program

    def _upload(
        self,
        program: Any,
        attributes: Sequence[tuple[str, int, np.ndarray]],
        indices: np.ndarray,
        dynamic: frozenset[str] = frozenset(),
    ) -> UploadedFieldMesh:
        mesh = self.backend.upload_mesh(
            program,
            attributes,
            indices,
            dynamic,
        )
        self._meshes.append(mesh)
        return mesh

    def _sampler(self, recorded: Any, owner: str) -> Any:
        state = _sampler_fields(recorded, owner)
        if state["min_filter"] != 3 and state["max_anisotropy"] != 1:
            raise ValueError(
                f"{owner} records anisotropy without anisotropic filtering"
            )
        if state["max_mip_level"] != 0:
            raise ValueError(f"{owner} samples from mip level {state['max_mip_level']}")
        parameters = stage_sampler_parameters(
            self.backend.sampler_target,
            state,
            owner,
        )
        return self._sampler_cache.sampler_for(parameters, owner)

    def _locations(
        self,
        program: Any,
        uniforms: Mapping[str, Any],
    ) -> dict[str, Any | None]:
        return resolve_uniforms(
            self.backend.uniform_target,
            program,
            uniforms,
            (*DEVICE_LOCATIONS, *DEVICE_UNIFORMS),
        )

    def _prepare_static(
        self,
        mesh: FieldStaticMesh,
        key: int,
        owner: str,
    ) -> _UploadedStatic:
        program = self._programs.get(mesh.program)
        if program is None:
            raise ValueError(f"Field program {mesh.program} did not compile")
        state = compile_device_state(
            _commands(mesh.commands),
            f"field model {owner}",
        )
        locations = self._locations(program, mesh.uniforms)
        assert_device_uniforms(state, locations, f"field model {owner}")
        attributes = [
            (
                str(name),
                int(getattr(attribute, "size")),
                np.asarray(getattr(attribute, "values"), dtype="f4"),
            )
            for name, attribute in mesh.mesh.attributes.items()
        ]
        uploaded = self._upload(program, attributes, mesh.mesh.indices)
        textures = {
            binding.unit: _texture_entry(self.context, binding.id)
            for binding in mesh.textures
        }
        return _UploadedStatic(
            program=program,
            locations=locations,
            state=state,
            mesh=uploaded,
            textures=textures,
            units=tuple(binding.unit for binding in mesh.textures),
            samplers=tuple(
                self._sampler(binding.sampler, owner) for binding in mesh.textures
            ),
            uniforms=mesh.uniforms,
            world=affine_to_webgl(mesh.world_3x4),
            pass_index=mesh.pass_index,
            key=key,
            sort_distance_offset=mesh.sort_distance_offset,
            sort_world3x4=mesh.world_3x4,
        )

    def _draw_static(self, item: _UploadedStatic) -> FieldDrawResult:
        backend = self.backend
        backend.select_program(item.program)
        self.device_state.apply(
            item.state,
            item.program,
            item.locations,
        )
        apply_packed_uniforms(
            backend.uniform_target,
            item.locations,
            item.uniforms,
            self._scratch,
        )
        apply_packed_textures(
            backend.uniform_target,
            item.program,
            item.units,
            item.textures,
            (),
            None,
            item.samplers,
        )
        backend.draw_indexed(item.mesh)
        return FieldDrawResult(1)

    def build(self) -> None:
        sources: list[tuple[str, str, str]] = []
        names: set[str] = set()

        def need(name: str) -> None:
            if name in names:
                return
            shader = self.data.shaders.get(name)
            if shader is None:
                raise ValueError(f"Field shader {name} is not in the pack")
            names.add(name)
            sources.append((name, shader.vertex, shader.fragment))

        need("wall")
        need("track")
        mask_meta = self.data.mask[0]
        need(str(_meta_value(mask_meta, "program", "program")))
        for model in self.data.statics:
            for mesh in model.meshes:
                need(mesh.program)
        for divider in self.data.dividers.models:
            need(divider.mesh.program)
        need(self.data.barline.mesh.program)
        for name, vertex, fragment in sources:
            self._compile(name, vertex, fragment)

    def create_draws(self) -> FieldResources:
        resources = self
        return _FieldResources(resources)


class _FieldResources(FieldResources):
    def __init__(self, owner: _FieldResourceSet) -> None:
        self._owner = owner
        self._disposed = False
        self._owner.build()
        try:
            self._prepare_resources()
        except BaseException:
            self.dispose()
            raise

    def _prepare_resources(self) -> None:
        owner = self._owner
        data = owner.data
        context = owner.context
        gl = context

        wall = data.wall
        wall_meta = wall.meta
        wall_program = owner._programs["wall"]
        wall_state = compile_device_state(
            _commands(wall_meta.get("commands")),
            "field wall",
        )
        wall_locations = owner._locations(wall_program, {})
        assert_device_uniforms(wall_state, wall_locations, "field wall")
        wall_attr = wall_attributes(
            wall,
            int(wall_meta.get("initialRawId", 0)),
        )
        wall_indices = np.asarray(wall_meta["indices"], dtype=np.uint16)
        wall_mesh = owner._upload(
            wall_program,
            (
                ("aPosition", 3, wall_attr.a_position),
                ("aColor", 4, wall_attr.a_color),
                ("aUv0", 2, wall_attr.a_uv0),
            ),
            wall_indices,
            frozenset(("aPosition",)),
        )
        wall_sampler = owner._sampler(wall_meta["sampler"], "field wall")
        wall_texture = _texture_entry(gl, str(wall_meta["textureId"]))
        self._wall_state = wall_state
        self._wall_program = wall_program
        self._wall_locations = wall_locations
        self._wall_mesh = wall_mesh
        self._wall_attr = wall_attr
        self._wall_sampler = wall_sampler
        self._wall_texture = wall_texture
        self._wall_raw_id = int(wall_meta.get("initialRawId", 0))

        track_meta, track_mesh_data = data.track
        track_program = owner._programs["track"]
        track_state = compile_device_state(
            _commands(track_meta.get("commands")),
            "field track surface",
        )
        track_locations = owner._locations(track_program, {})
        assert_device_uniforms(
            track_state,
            track_locations,
            "field track surface",
        )
        track_attributes = tuple(
            (
                str(name),
                int(getattr(attribute, "size")),
                np.asarray(getattr(attribute, "values"), dtype="f4"),
            )
            for name, attribute in track_mesh_data.attributes.items()
        )
        track_mesh = owner._upload(
            track_program,
            track_attributes,
            track_mesh_data.indices,
        )
        track_world = matrix_to_webgl(track_meta["world4x4"])
        self._track = (
            track_meta,
            track_program,
            track_state,
            track_locations,
            track_mesh,
            track_world,
        )

        mask_meta, mask_mesh_data = data.mask
        supported_states = mask_meta.get("supportedFieldStates", ())
        field_state = mask_meta.get("fieldState")
        if field_state not in supported_states:
            raise ValueError("The field mask state is not one the pack supports")
        mask_program = owner._programs[str(mask_meta["program"])]
        mask_state = compile_device_state(
            _commands(mask_meta.get("commands")),
            "field mask",
        )
        mask_locations = owner._locations(mask_program, {})
        assert_device_uniforms(mask_state, mask_locations, "field mask")
        mask_attributes = tuple(
            (
                str(name),
                int(getattr(attribute, "size")),
                np.asarray(getattr(attribute, "values"), dtype="f4"),
            )
            for name, attribute in mask_mesh_data.attributes.items()
        )
        mask_mesh = owner._upload(
            mask_program,
            mask_attributes,
            mask_mesh_data.indices,
        )
        mask_world = matrix_to_webgl(mask_meta["worldMatrix4x4"])
        self._mask = (
            mask_meta,
            mask_program,
            mask_state,
            mask_locations,
            mask_mesh,
            mask_world,
        )

        statics = [
            owner._prepare_static(mesh, model.key, model.model_url)
            for model in data.statics
            for mesh in model.meshes
        ]
        self._statics = statics
        self._dividers: list[
            tuple[_UploadedStatic, list[Any], list[_UploadedStatic]]
        ] = []
        for model in data.dividers.models:
            divider = owner._prepare_static(model.mesh, model.key, "divider")
            colors = [_texture_entry(gl, texture_id) for texture_id in model.by_color]
            self._dividers.append((divider, colors, [*statics, divider]))
        barline = owner._prepare_static(
            data.barline.mesh,
            data.barline.key,
            "barline",
        )
        self._barline = barline
        self._bar_colors = [
            _texture_entry(gl, texture_id) for texture_id in data.barline.by_color
        ]
        self._bar_worlds = [barline.world.copy() for _ in range(BAR_CAPACITY)]
        self._bar_sort_world = list(barline.sort_world3x4)

    def draws(self, frame: FieldFrame) -> list[FieldDraw]:
        if self._disposed:
            raise RuntimeError("Field resources have been disposed")
        owner = self._owner
        backend = owner.backend
        device_state = owner.device_state
        depths = field_frame_depths(frame)
        view_projection = matrix_to_webgl(frame.view_projection)
        result: list[FieldDraw] = []
        color = (
            frame.divider_color
            if 0 <= frame.divider_color < owner.data.dividers.colors
            else owner.data.dividers.default_color
        )
        self._barline.textures[0] = self._bar_colors[color]
        bar_positions = frame.bar_positions
        for index, z in enumerate(bar_positions if bar_positions is not None else ()):
            if index >= BAR_CAPACITY:
                raise ValueError("Field frame has too many bar positions")
            world = self._bar_worlds[index]
            world[10] = barline_scale(frame.view_projection, z)
            world[14] = float(z)
            self._bar_sort_world[10] = world[10]
            self._bar_sort_world[11] = float(z)
            depth = model_depth(
                depths,
                self._bar_sort_world,
                self._barline.sort_distance_offset,
            )
            bounding_draw = self._static_draw(
                self._barline,
                depth,
                view_projection,
                world,
            )
            result.append(bounding_draw)

        wall_meta = owner.data.wall.meta
        wall_depth = primitive_depth(
            depths,
            wall_meta["sortPosition"],
            float(wall_meta["sortDistanceOffset"]),
        )
        wall_z_value = wall_z(owner.data.wall, frame.wall_raw_id)

        def draw_wall() -> FieldDrawResult:
            if frame.wall_raw_id != self._wall_raw_id:
                self._wall_attr.a_position[2::3] = wall_z_value
                backend.update_vertex_buffer(
                    self._wall_mesh,
                    "aPosition",
                    self._wall_attr.a_position,
                )
                self._wall_raw_id = frame.wall_raw_id
            backend.select_program(self._wall_program)
            device_state.apply(
                self._wall_state,
                self._wall_program,
                self._wall_locations,
            )
            backend.set_matrix4(
                self._wall_program,
                "uViewProjection",
                view_projection,
            )
            backend.bind_texture(
                self._wall_program,
                0,
                self._wall_texture,
                self._wall_sampler,
            )
            backend.draw_indexed(self._wall_mesh)
            return FieldDrawResult(1)

        result.append(
            FieldDraw(
                int(wall_meta["passIndex"]),
                int(wall_meta["key"]),
                wall_depth,
                draw_wall,
            )
        )

        (
            track_meta,
            track_program,
            track_state,
            track_locations,
            track_mesh,
            track_world,
        ) = self._track
        track_depth = primitive_depth(
            depths,
            track_meta["sortPosition"],
            float(track_meta["sortDistanceOffset"]),
        )

        def draw_track() -> FieldDrawResult:
            backend.select_program(track_program)
            device_state.apply(track_state, track_program, track_locations)
            backend.set_matrix4(track_program, "uWorld", track_world)
            backend.set_matrix4(
                track_program,
                "uViewProjection",
                view_projection,
            )
            backend.draw_indexed(track_mesh)
            return FieldDrawResult(1)

        result.append(
            FieldDraw(
                int(track_meta["passIndex"]),
                int(track_meta["key"]),
                track_depth,
                draw_track,
            )
        )

        if frame.mask_shown:
            (
                mask_meta,
                mask_program,
                mask_state,
                mask_locations,
                mask_mesh,
                mask_world,
            ) = self._mask
            mask_depth = primitive_depth(
                depths,
                mask_meta["sortPosition"],
                float(mask_meta["sortDistanceOffset"]),
            )

            def draw_mask() -> FieldDrawResult:
                backend.select_program(mask_program)
                device_state.apply(mask_state, mask_program, mask_locations)
                backend.set_matrix4(mask_program, "uWorld", mask_world)
                backend.set_matrix4(
                    mask_program,
                    "uViewProjection",
                    view_projection,
                )
                backend.uniform_target.uniform1f(
                    mask_locations.get("uScalar"),
                    float(mask_meta["scalar"]),
                )
                backend.draw_indexed(mask_mesh)
                return FieldDrawResult(1)

            result.append(
                FieldDraw(
                    int(mask_meta["passIndex"]),
                    int(mask_meta["key"]),
                    mask_depth,
                    draw_mask,
                )
            )

        if type(frame.divider_row) is not int or not (
            0 <= frame.divider_row <= len(self._dividers)
        ):
            raise ValueError("Invalid field divider option")
        divider = self._dividers[frame.divider_row - 1] if frame.divider_row else None
        if divider is not None:
            if type(frame.divider_color) is not int:
                raise ValueError("Invalid field divider color")
            selected, colors, _items = divider
            selected.textures[0] = colors[color]
        items = divider[2] if divider is not None else self._statics
        for item in items:
            depth = model_depth(
                depths,
                item.sort_world3x4,
                item.sort_distance_offset,
            )
            result.append(
                self._static_draw(
                    item,
                    depth,
                    view_projection,
                    item.world,
                )
            )
        return result

    def _static_draw(
        self,
        item: _UploadedStatic,
        depth: float,
        view_projection: np.ndarray,
        world: np.ndarray,
    ) -> FieldDraw:
        owner = self._owner
        backend = owner.backend
        device_state = owner.device_state
        scratch = owner._scratch

        def draw() -> FieldDrawResult:
            backend.select_program(item.program)
            device_state.apply(
                item.state,
                item.program,
                item.locations,
            )
            backend.set_matrix4(item.program, "uWorld", world)
            backend.set_matrix4(
                item.program,
                "uViewProjection",
                view_projection,
            )
            for binding in item.textures:
                del binding
            apply_packed_uniforms(
                backend.uniform_target,
                item.locations,
                item.uniforms,
                scratch,
            )
            apply_packed_textures(
                backend.uniform_target,
                item.program,
                item.units,
                item.textures,
                (),
                None,
                item.samplers,
            )
            backend.draw_indexed(item.mesh)
            return FieldDrawResult(1)

        return FieldDraw(
            item.pass_index,
            item.key,
            depth,
            draw,
        )

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        owner = self._owner
        for program in owner._programs.values():
            clear_packed_texture_cache(program)
            owner.backend.delete_program(program)
        owner._programs.clear()
        for mesh in reversed(owner._meshes):
            owner.backend.delete_mesh(mesh)
        owner._meshes.clear()
        owner._sampler_cache.dispose()


def create_field_resources(
    context: FieldGlContext,
    data: FieldPackData,
) -> FieldResources:
    """编译 Field program、上传 mesh/sampler 并返回可释放资源集合。"""
    backend = context.backend or StructuralFieldBackend(context.gl)
    owner = _FieldResourceSet(context, data, backend)
    resources = _FieldResources(owner)
    return resources


__all__ = [
    "DEVICE_LOCATIONS",
    "FieldBackend",
    "FieldDraw",
    "FieldDrawResult",
    "FieldGlContext",
    "FieldResources",
    "ModernglFieldBackend",
    "StructuralFieldBackend",
    "UploadedFieldMesh",
    "create_field_resources",
]
