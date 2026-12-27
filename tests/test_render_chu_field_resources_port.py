"""落雪 ``field/draw.ts`` 的公开资源生命周期与 draw 顺序测试。"""

from __future__ import annotations

from types import SimpleNamespace
from dataclasses import field, dataclass

import numpy as np

BASE_COMMANDS = (
    (27, 1),
    (206, 0),
    (171, 1),
    (19, 5),
    (20, 6),
    (209, 1),
    (207, 1),
    (208, 1),
    (193, 0xFF000000),
    (15, 0),
    (24, 0),
    (25, 5),
    (7, 1),
    (14, 0),
    (23, 4),
    (195, 0x80000000),
    (175, 0x80000000),
    (52, 0),
    (22, 1),
    (174, 0),
    (168, 15),
    (8, 3),
)


@dataclass
class _UniformTarget:
    FLOAT = 0x1406
    INT = 0x1404
    BOOL = 0x8B56
    TEXTURE_2D = 0x0DE1
    TEXTURE0 = 0x84C0

    calls: list[tuple[object, ...]] = field(default_factory=list)

    def get_uniform_location(self, program, name):
        return SimpleNamespace(program=program, name=name)

    def uniform1f(self, location, value):
        self.calls.append(("uniform1f", location.name, value))

    def uniform1i(self, location, value):
        self.calls.append(("uniform1i", location.name, value))

    def uniform2fv(self, location, value):
        self.calls.append(("uniform2fv", location.name, tuple(value)))

    def uniform3fv(self, location, value):
        self.calls.append(("uniform3fv", location.name, tuple(value)))

    def uniform4fv(self, location, value):
        self.calls.append(("uniform4fv", location.name, tuple(value)))

    def uniform_matrix4fv(self, location, transpose, value):
        self.calls.append(("matrix4", location.name, transpose, value.shape))

    def active_texture(self, unit):
        self.calls.append(("active", unit))

    def bind_texture(self, target, texture):
        self.calls.append(("texture", target, texture))

    def bind_sampler(self, unit, sampler):
        self.calls.append(("sampler", unit, sampler))


@dataclass
class _SamplerTarget:
    REPEAT = 0x2901
    MIRRORED_REPEAT = 0x8370
    CLAMP_TO_EDGE = 0x812F
    NEAREST = 0x2600
    LINEAR = 0x2601
    NEAREST_MIPMAP_NEAREST = 0x2700
    NEAREST_MIPMAP_LINEAR = 0x2702
    LINEAR_MIPMAP_NEAREST = 0x2701
    LINEAR_MIPMAP_LINEAR = 0x2703
    TEXTURE_WRAP_S = 0x2802
    TEXTURE_WRAP_T = 0x2803
    TEXTURE_MIN_FILTER = 0x2801
    TEXTURE_MAG_FILTER = 0x2800

    created: list[object] = field(default_factory=list)
    deleted: list[object] = field(default_factory=list)

    def get_extension(self, name):
        return None

    def get_parameter(self, name):
        raise ValueError(name)

    def create_sampler(self):
        sampler = SimpleNamespace(id=len(self.created))
        self.created.append(sampler)
        return sampler

    def sampler_parameteri(self, sampler, name, value):
        return None

    def sampler_parameterf(self, sampler, name, value):
        return None

    def delete_sampler(self, sampler):
        self.deleted.append(sampler)


@dataclass
class _DeviceState:
    applied: list[tuple[object, object]] = field(default_factory=list)

    def apply(self, state, program, locations):
        self.applied.append((state, program))

    def invalidate(self):
        return None


@dataclass
class _Backend:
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

    uniform_target: _UniformTarget = field(default_factory=_UniformTarget)
    sampler_target: _SamplerTarget = field(default_factory=_SamplerTarget)
    programs: list[SimpleNamespace] = field(default_factory=list)
    uploaded: list[object] = field(default_factory=list)
    updates: list[tuple[object, str]] = field(default_factory=list)
    draws: list[tuple[object, object, np.ndarray]] = field(default_factory=list)
    deleted_programs: list[object] = field(default_factory=list)
    deleted_meshes: list[object] = field(default_factory=list)

    @property
    def device_target(self):
        return self

    def compile_program(self, name, vertex, fragment):
        program = SimpleNamespace(name=name, vertex=vertex, fragment=fragment, used=0)
        self.programs.append(program)
        return program

    def delete_program(self, program):
        self.deleted_programs.append(program)

    def upload_mesh(self, program, attributes, indices, dynamic=frozenset()):
        mesh = SimpleNamespace(
            program=program,
            attributes=tuple(attributes),
            indices=indices,
            dynamic=dynamic,
        )
        self.uploaded.append(mesh)
        return mesh

    def update_vertex_buffer(self, mesh, name, values):
        self.updates.append((mesh, name))

    def select_program(self, program):
        program.used += 1

    def set_matrix4(self, program, name, value):
        self.uniform_target.calls.append(("set_matrix", program.name, name))

    def bind_texture(self, program, unit, texture, sampler):
        self.uniform_target.calls.append(
            ("bind_model_texture", program.name, unit, texture, sampler)
        )

    def draw_indexed(self, mesh):
        self.draws.append((mesh.program, mesh.indices.copy(), mesh.program.name))

    def delete_mesh(self, mesh):
        self.deleted_meshes.append(mesh)


def _field_pack_data():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_pack import (
        FieldMesh,
        FieldWall,
        FieldShader,
        FieldDivider,
        FieldDividers,
        FieldPackData,
        FieldAttribute,
        FieldStaticMesh,
        FieldStaticModel,
        FieldCameraResources,
    )

    sampler = {
        "addressU": 1,
        "addressV": 1,
        "minFilter": 1,
        "magFilter": 1,
        "mipFilter": 0,
        "maxMipLevel": 0,
        "maxAnisotropy": 1,
    }
    commands = BASE_COMMANDS
    mesh = FieldMesh(
        vertex_count=1,
        attributes={"aPosition": FieldAttribute(3, np.array([0, 0, 0], dtype="f4"))},
        indices=np.array([0], dtype="u2"),
    )
    world = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0)
    static_mesh = FieldStaticMesh(
        mesh=mesh,
        program="model",
        textures=(),
        uniforms={},
        commands=commands,
        pass_index=16,
        sort_distance_offset=0,
        world_3x4=world,
    )
    barline_mesh = FieldStaticMesh(
        mesh=mesh,
        program="barline",
        textures=(
            SimpleNamespace(
                uniform="uTexture0",
                unit=0,
                id="bar",
                sampler=sampler,
            ),
        ),
        uniforms={},
        commands=commands,
        pass_index=4,
        sort_distance_offset=0,
        world_3x4=world,
    )
    shaders = {
        name: FieldShader("v", "f")
        for name in ("wall", "track", "mask", "model", "barline")
    }
    return FieldPackData(
        barline=FieldDivider(barline_mesh, 7, ("bar",)),
        wall=FieldWall(
            template=bytes(24),
            z_bits=(0x00000000, 0x3F800000),
            stride=24,
            count=1,
            meta={
                "program": "wall",
                "passIndex": 8,
                "key": 1,
                "sortPosition": [0, 0, 0],
                "sortDistanceOffset": 0,
                "stride": 24,
                "count": 1,
                "indices": [0],
                "textureId": "wall",
                "sampler": sampler,
                "commands": commands,
                "initialRawId": 0,
                "defaultRawId": 0,
            },
        ),
        track=(
            {
                "program": "track",
                "passIndex": 12,
                "key": 2,
                "sortPosition": [0, 0, 0],
                "sortDistanceOffset": 0,
                "world4x4": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
                "commands": commands,
            },
            mesh,
        ),
        mask=(
            {
                "program": "mask",
                "passIndex": 12,
                "key": 3,
                "sortPosition": [0, 0, 0],
                "sortDistanceOffset": 0,
                "worldMatrix4x4": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
                "scalar": 1.0,
                "commands": commands,
                "supportedFieldStates": [0],
                "fieldState": 0,
            },
            mesh,
        ),
        shaders=shaders,
        statics=(FieldStaticModel("model", "model", 9, (static_mesh,)),),
        dividers=FieldDividers((), 0, 0, 1, ()),
        speed_options=(),
        camera=FieldCameraResources({}, {}, {}, b""),
    )


def _frame(**overrides):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.sort_depth import (
        SortDepthEnvironment,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_primitives import (  # noqa: E501
        FieldFrame,
    )

    identity = (
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
    )
    view_projection = (
        1.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.5,
        0.0,
        0.0,
        1.0,
        0.0,
        0.0,
        0.0,
        1.0,
        1.0,
    )
    values = {
        "view": identity,
        "projection": identity,
        "view_projection": view_projection,
        "environment": SortDepthEnvironment(fpcw=0x037F, mxcsr=0x1F80),
        "wall_raw_id": 0,
        "mask_shown": True,
        "divider_row": 0,
        "divider_color": 0,
        "bar_positions": (),
    }
    values.update(overrides)
    return FieldFrame(**values)


def test_create_field_resources_orders_draws_and_disposes_once():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_resources import (  # noqa: E501
        FieldGlContext,
        create_field_resources,
    )

    backend = _Backend()
    textures = {
        name: SimpleNamespace(texture=f"texture:{name}") for name in ("wall", "bar")
    }
    resources = create_field_resources(
        FieldGlContext(
            gl=backend,
            device_state=_DeviceState(),
            textures=textures,
            backend=backend,
        ),
        _field_pack_data(),
    )
    draws = resources.draws(_frame(bar_positions=(12.5,)))
    assert [(draw.pass_index, draw.key) for draw in draws] == [
        (4, 7),
        (8, 1),
        (12, 2),
        (12, 3),
        (16, 9),
    ]
    assert [draw.draw().draws for draw in draws] == [1, 1, 1, 1, 1]
    assert [entry[2] for entry in backend.draws] == [
        "barline",
        "wall",
        "track",
        "mask",
        "model",
    ]
    assert len(backend.sampler_target.created) == 1
    assert backend.updates == []

    second = resources.draws(_frame(wall_raw_id=1, mask_shown=False))
    assert [(draw.pass_index, draw.key) for draw in second] == [
        (8, 1),
        (12, 2),
        (16, 9),
    ]
    for draw in second:
        draw.draw()
    assert len(backend.updates) == 1

    resources.dispose()
    resources.dispose()
    assert len(backend.deleted_programs) == 5
    assert len(backend.deleted_meshes) == 5
    assert len(backend.sampler_target.deleted) == 1
    try:
        resources.draws(_frame())
    except RuntimeError:
        pass
    else:
        raise AssertionError("disposed resources must reject draws")


def test_create_field_resources_rejects_unsupported_mask_state_and_cleans_up():
    import pytest

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_resources import (  # noqa: E501
        FieldGlContext,
        create_field_resources,
    )

    data = _field_pack_data()
    mask_meta, _mesh = data.mask
    mask_meta["supportedFieldStates"] = [99]
    backend = _Backend()
    with pytest.raises(ValueError, match="mask state"):
        create_field_resources(
            FieldGlContext(
                gl=backend,
                device_state=_DeviceState(),
                textures={"wall": "wall", "bar": "bar"},
                backend=backend,
            ),
            data,
        )
    assert len(backend.deleted_programs) == 5
    assert len(backend.deleted_meshes) == 2


def test_structural_field_backend_dispatches_buffers_vaos_and_draws():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_resources import (  # noqa: E501
        StructuralFieldBackend,
    )

    class GL:
        FLOAT = 0x1406
        UNSIGNED_SHORT = 0x1403
        UNSIGNED_INT = 0x1405
        ARRAY_BUFFER = 0x8892
        ELEMENT_ARRAY_BUFFER = 0x8893
        STATIC_DRAW = 0x88E4
        DYNAMIC_DRAW = 0x88E8
        TRIANGLES = 0x0004

        def __init__(self):
            self.calls = []
            self.buffer_count = 0
            self.vao_count = 0

        def create_vertex_array(self):
            self.vao_count += 1
            return f"vao{self.vao_count}"

        def bind_vertex_array(self, vao):
            self.calls.append(("bind_vao", vao))

        def create_buffer(self):
            self.buffer_count += 1
            return f"buffer{self.buffer_count}"

        def bind_buffer(self, target, buffer):
            self.calls.append(("bind_buffer", target, buffer))

        def buffer_data(self, target, values, usage):
            self.calls.append(("buffer_data", target, len(values), usage))

        def buffer_sub_data(self, target, offset, values):
            self.calls.append(("buffer_sub_data", target, offset, len(values)))

        def get_attrib_location(self, program, name):
            return 2

        def enable_vertex_attrib_array(self, location):
            self.calls.append(("enable", location))

        def vertex_attrib_pointer(self, *args):
            self.calls.append(("pointer", args))

        def draw_elements(self, *args):
            self.calls.append(("draw", args))

        def delete_vertex_array(self, vao):
            self.calls.append(("delete_vao", vao))

        def delete_buffer(self, buffer):
            self.calls.append(("delete_buffer", buffer))

    gl = GL()
    backend = StructuralFieldBackend(gl)
    values = np.array([1.0, 2.0, 3.0], dtype="f4")
    mesh = backend.upload_mesh(
        object(),
        (("aPosition", 3, values),),
        np.array([0], dtype="u2"),
        frozenset(("aPosition",)),
    )
    backend.update_vertex_buffer(mesh, "aPosition", values)
    backend.draw_indexed(mesh)
    backend.delete_mesh(mesh)
    assert ("enable", 2) in gl.calls
    assert ("draw", (4, 1, 0x1403, 0)) in gl.calls
    assert any(call[0] == "buffer_sub_data" for call in gl.calls)
    assert ("delete_vao", "vao1") in gl.calls
