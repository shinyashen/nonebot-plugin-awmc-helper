"""主 GL renderer 消费 GPU 基础模块的默认合同测试。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from dataclasses import replace

import numpy as np
import pytest

BASE_COMMANDS = [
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
    (24, 128),
    (25, 5),
    (7, 1),
    (14, 0),
    (23, 4),
    (195, 0x3F800000),
    (175, 0x80000000),
    (22, 2),
    (52, 0),
    (174, 0),
    (168, 15),
    (8, 3),
]


def _native(calls: list[tuple[Any, ...]]):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_moderngl import (  # noqa: E501
        NativeGLOps,
    )

    def op(name: str):
        return lambda *args: calls.append((name, *args))

    return NativeGLOps(
        color_mask=op("color_mask"),
        blend_color=op("blend_color"),
        sampler_parameter_i=op("sampler_i"),
        sampler_parameter_f=op("sampler_f"),
        bind_vertex_array=op("bind_vao"),
        bind_buffer=op("bind_buffer"),
        vertex_attrib_pointer=op("attrib_pointer"),
        enable_vertex_attrib_array=op("enable_attribute"),
    )


class _Location:
    def __init__(self) -> None:
        self.value: object = None
        self.writes: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.writes.append(bytes(data))


class _Program:
    def __init__(self, names: list[str]) -> None:
        self.locations = {name: _Location() for name in names}
        self.name = f"program-{id(self)}"

    def get(self, name: str, default: object = None) -> Any:
        return self.locations.get(name, default)

    def __str__(self) -> str:
        return self.name


class _AttributeProgram(_Program):
    def __init__(self, attributes: dict[str, int]) -> None:
        super().__init__([])
        self.attributes = attributes

    def __getitem__(self, name: str) -> Any:
        if name not in self.attributes:
            raise KeyError(name)
        return SimpleNamespace(location=self.attributes[name])


class _Framebuffer:
    def __init__(self) -> None:
        self.depth_mask = True
        self.color_mask = (True, True, True, True)


class _SamplerHandle:
    def __init__(self, handle: int) -> None:
        self._glo = handle
        self.units: list[int] = []
        self.released = False

    def use(self, unit: int) -> None:
        self.units.append(unit)

    def release(self) -> None:
        self.released = True


class _TextureHandle:
    def __init__(self) -> None:
        self.units: list[int] = []

    def use(self, unit: int) -> None:
        self.units.append(unit)


class _Context:
    def __init__(self) -> None:
        self.mglo = SimpleNamespace(depth_func="<=")
        self.enable_calls: list[int] = []
        self.disable_calls: list[int] = []
        self.blend_func: tuple[int, ...] = ()
        self.blend_equation: tuple[int, ...] = ()
        self.front_face = "ccw"
        self.cull_face = "back"
        self.max_anisotropy = 8.0
        self.samplers: list[_SamplerHandle] = []
        self.cleared_samplers: list[tuple[int, int]] = []
        self.buffers: list[_FakeModernBuffer] = []
        self.vertex_arrays: list[_FakeModernVertexArray] = []
        self.vao_programs: list[Any] = []

    def enable(self, capability: int) -> None:
        self.enable_calls.append(capability)

    def disable(self, capability: int) -> None:
        self.disable_calls.append(capability)

    def sampler(self) -> _SamplerHandle:
        handle = _SamplerHandle(len(self.samplers) + 1)
        self.samplers.append(handle)
        return handle

    def clear_samplers(self, start: int, end: int) -> None:
        self.cleared_samplers.append((start, end))

    def buffer(self, *, reserve: int = 0) -> "_FakeModernBuffer":
        assert reserve >= 0
        buffer = _FakeModernBuffer(len(self.buffers) + 100)
        self.buffers.append(buffer)
        return buffer

    def vertex_array(
        self,
        program: Any,
        content: list[Any],
        *,
        index_buffer: Any,
        index_element_size: int,
    ) -> "_FakeModernVertexArray":
        assert content == []
        assert index_element_size in {2, 4}
        vao = _FakeModernVertexArray(
            len(self.vertex_arrays) + 200,
            index_buffer,
        )
        self.vertex_arrays.append(vao)
        self.vao_programs.append(program)
        return vao


class _FakeModernBuffer:
    def __init__(self, handle: int) -> None:
        self.glo = handle
        self.orphan_sizes: list[int] = []
        self.writes: list[bytes] = []
        self.released = False

    def orphan(self, size: int) -> None:
        self.orphan_sizes.append(size)

    def write(self, data: bytes) -> None:
        self.writes.append(bytes(data))

    def release(self) -> None:
        self.released = True


class _FakeModernVertexArray:
    def __init__(self, handle: int, index_buffer: Any) -> None:
        self.glo = handle
        self.index_buffer = index_buffer
        self.render_calls: list[tuple[int, int | None, int]] = []
        self.released = False

    def render(
        self,
        mode: int,
        *,
        vertices: int | None = None,
        instances: int = 1,
    ) -> None:
        self.render_calls.append((mode, vertices, instances))

    def release(self) -> None:
        self.released = True


def test_moderngl_device_target_submits_native_mask_and_incremental_state():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_moderngl import (  # noqa: E501
        ModernglDeviceTarget,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_device_state import (  # noqa: E501
        create_device_state,
        compile_device_state,
        assert_device_uniforms,
    )

    calls: list[tuple[Any, ...]] = []
    ctx = _Context()
    framebuffer = _Framebuffer()
    target = ModernglDeviceTarget(ctx, framebuffer, native_gl=_native(calls))
    program = _Program(
        [
            "uDepthBias",
            "uAlphaTestEnabled",
            "uAlphaFunc",
            "uAlphaRef",
        ]
    )
    locations = {name: program.locations[name] for name in program.locations}
    state = compile_device_state(BASE_COMMANDS, "base")
    assert_device_uniforms(state, locations, "base")
    device = create_device_state(target)
    device.apply(state, program, locations)

    assert ctx.mglo.depth_func == "<="
    assert ctx.blend_func == (
        target.SRC_ALPHA,
        target.ONE_MINUS_SRC_ALPHA,
        target.SRC_ALPHA,
        target.ONE_MINUS_SRC_ALPHA,
    )
    assert ctx.front_face == "ccw"
    assert ctx.cull_face == "back"
    assert ("blend_color", 0.0, 0.0, 0.0, 1.0) in calls
    assert ("color_mask", True, True, True, True) in calls
    assert framebuffer.color_mask == (True, True, True, True)
    assert locations["uDepthBias"].value == 1.0
    assert locations["uAlphaTestEnabled"].value == 0
    assert locations["uAlphaFunc"].value == 5
    assert locations["uAlphaRef"].value == pytest.approx(128 / 255)

    no_color = dict(BASE_COMMANDS)
    no_color[168] = 0
    next_state = compile_device_state(tuple(no_color.items()), "mask-off")
    device.apply(next_state, program, locations)
    assert framebuffer.color_mask == (False, False, False, False)
    assert calls[-1] == ("color_mask", False, False, False, False)


def test_moderngl_uniform_and_texture_targets_dispatch_types_and_clear_slots():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_moderngl import (  # noqa: E501
        ModernglUniformTarget,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_uniforms import (  # noqa: E501
        resolve_uniforms,
        apply_packed_textures,
        apply_program_uniforms,
        create_uniform_scratch,
    )

    ctx = _Context()
    target = ModernglUniformTarget(ctx)
    program = _Program(["uI", "uV3", "uV4", "uTexture0", "uTexture1"])
    uniforms = {
        "uI": {"type": "int", "value": 7},
        "uV3": {"type": "vec3", "value": [1, 2, 3]},
        "uV4": {"type": "vec4", "value": [4, 5, 6, 7]},
    }
    locations = resolve_uniforms(target, program, uniforms)
    applied: dict[int, tuple[Any, Any]] = {}
    scratch = create_uniform_scratch()
    apply_program_uniforms(target, applied, program, locations, uniforms, scratch)
    assert program.locations["uI"].value == 7
    assert np.frombuffer(program.locations["uV3"].writes[-1], dtype="f4").tolist() == [
        1.0,
        2.0,
        3.0,
    ]
    assert np.frombuffer(program.locations["uV4"].writes[-1], dtype="f4").tolist() == [
        4.0,
        5.0,
        6.0,
        7.0,
    ]
    writes = sum(len(location.writes) for location in program.locations.values())
    apply_program_uniforms(target, applied, program, locations, uniforms, scratch)
    assert (
        sum(len(location.writes) for location in program.locations.values()) == writes
    )

    textures = {"first": _TextureHandle(), "second": _TextureHandle()}
    sampler = _SamplerHandle(9)
    apply_packed_textures(
        target,
        program,
        (0, 3),
        {},
        ("first", "second"),
        textures,
        (sampler, None),
    )
    assert textures["first"].units == [0]
    assert textures["second"].units == [1]
    assert sampler.units == [0]
    assert program.locations["uTexture0"].value == 0
    assert program.locations["uTexture1"].value == 1
    assert ctx.cleared_samplers == [(1, 2)]


def test_moderngl_mesh_target_normalizes_rgba8_and_shares_geometry():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_moderngl import (  # noqa: E501
        ModernglMeshTarget,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_mesh_binding import (  # noqa: E501
        MeshCreation,
        bind_mesh,
    )

    calls: list[tuple[Any, ...]] = []
    ctx = _Context()
    first_program = _AttributeProgram({"aPosition": 0, "aUv0": 1, "aColor": 2})
    second_program = _AttributeProgram({"aPosition": 2, "aUv0": 0, "aColor": 1})
    first_target = ModernglMeshTarget(
        ctx,
        first_program,
        index_element_size=2,
        native_gl=_native(calls),
    )
    second_target = ModernglMeshTarget(
        ctx,
        second_program,
        index_element_size=2,
        native_gl=_native(calls),
    )
    vertex = np.asarray((1.0, 2.0, 3.0, 0.25, 0.75), dtype="<f4").tobytes() + bytes(
        (128, 64, 32, 255)
    )
    data = vertex * 3 + np.asarray((0, 1, 2), dtype="<u2").tobytes()
    entry = {
        "name": "mesh/contract",
        "layout": "pos_uv0_color",
        "stride": 24,
        "vertexCount": 3,
        "indexCount": 3,
        "indexType": "u16",
    }
    created = MeshCreation([], [])
    first = bind_mesh(
        first_target,
        entry,
        data,
        {"aPosition": 0, "aUv0": 1, "aColor": 2},
        created,
    )
    second = bind_mesh(
        second_target,
        entry,
        data,
        {"aPosition": 2, "aUv0": 0, "aColor": 1},
        created,
        first.geometry,
    )
    assert first.geometry is second.geometry
    assert len(created.buffers) == 2
    assert len(created.vertex_arrays) == 2
    assert first.geometry.vertex_buffer._buffer.writes[0] == data[:72]
    assert first.geometry.index_buffer._buffer.writes[0] == data[72:]

    first.vertex_array.render(4, vertices=3)
    second.vertex_array.render(4, vertices=3)
    pointer_calls = [call for call in calls if call[0] == "attrib_pointer"]
    colors = [call for call in pointer_calls if call[2] == 4 and call[4] is True]
    assert len(colors) == 2
    assert all(call[3] == first_target.UNSIGNED_BYTE for call in colors)
    assert [call[1] for call in pointer_calls[-3:]] == [2, 0, 1]
    assert len([call for call in calls if call[0] == "bind_vao"]) == 2
    assert len([call for call in calls if call[0] == "enable_attribute"]) == 6


def test_moderngl_sampler_cache_sets_native_parameters_and_disposes():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_moderngl import (  # noqa: E501
        ModernglSamplerTarget,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_samplers import (  # noqa: E501
        create_sampler_cache,
        stage_sampler_parameters,
    )

    calls: list[tuple[Any, ...]] = []
    ctx = _Context()
    target = ModernglSamplerTarget(ctx, native_gl=_native(calls))
    cache = create_sampler_cache(target)
    recorded = {
        "addressU": 2,
        "addressV": 3,
        "minFilter": 3,
        "magFilter": 2,
        "mipFilter": 2,
        "maxMipLevel": 0,
        "maxAnisotropy": 8,
    }
    parameters = stage_sampler_parameters(target, recorded, "contract")
    first = cache.sampler_for(parameters, "a")
    second = cache.sampler_for(parameters, "b")
    assert first is second
    assert len(ctx.samplers) == 1
    assert (
        "sampler_i",
        first._glo,
        target.TEXTURE_WRAP_S,
        target.MIRRORED_REPEAT,
    ) in calls
    assert (
        "sampler_i",
        first._glo,
        target.TEXTURE_MIN_FILTER,
        target.LINEAR_MIPMAP_LINEAR,
    ) in calls
    assert (
        "sampler_f",
        first._glo,
        0x84FE,
        8.0,
    ) in calls
    cache.dispose()
    assert first.released


def test_renderer_wires_packed_mesh_sampler_and_draw_contracts():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        ChunithmGlRenderer,
        _Drawable,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_moderngl import (  # noqa: E501
        ModernglGpuRuntime,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_samplers import (  # noqa: E501
        create_sampler_cache,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_uniforms import (  # noqa: E501
        create_vec4_setter,
        create_uniform_scratch,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_device_state import (  # noqa: E501
        create_device_state,
    )

    calls: list[tuple[Any, ...]] = []
    ctx = _Context()
    framebuffer = _Framebuffer()
    runtime = ModernglGpuRuntime(
        ctx,
        framebuffer,
        native_gl=_native(calls),
    )
    renderer = object.__new__(ChunithmGlRenderer)
    renderer._mgl = SimpleNamespace(TRIANGLES=4)
    renderer._gpu_gl = runtime
    renderer._device_state = create_device_state(runtime.device)
    renderer._device_states = {}
    renderer._sampler_cache = create_sampler_cache(runtime.sampler)
    renderer._uniform_scratch = create_uniform_scratch()
    renderer._vec4_setter = create_vec4_setter(runtime.uniform)
    renderer._applied_uniforms = {}
    renderer._owned = []
    renderer._meshes = {}
    renderer._mesh_geometries = {}
    renderer._samplers = {}
    renderer._vp = np.eye(4, dtype="f4")

    vertex = np.asarray((0.0, 0.0, 0.0, 0.0, 0.0), dtype="<f4").tobytes() + bytes(
        (255, 0, 0, 255)
    )
    data = vertex * 3 + np.asarray((0, 1, 2), dtype="<u2").tobytes()
    mesh_entry = SimpleNamespace(
        meta={
            "layout": "pos_uv0_color",
            "stride": 24,
            "vertexCount": 3,
            "indexCount": 3,
            "indexType": "u16",
        },
        offset=0,
        length=len(data),
    )
    renderer.assets = SimpleNamespace(
        main=SimpleNamespace(
            entries={"mesh/contract": mesh_entry},
            data=data,
        )
    )
    first_program = _AttributeProgram({"aPosition": 0, "aUv0": 1, "aColor": 2})
    second_program = _AttributeProgram({"aPosition": 2, "aUv0": 0, "aColor": 1})
    first = renderer._mesh("mesh/contract", first_program)
    second = renderer._mesh("mesh/contract", second_program)
    assert first.buffers == second.buffers
    assert len(ctx.buffers) == 2
    first.vao.render(4, vertices=3)
    second.vao.render(4, vertices=3)
    assert len(ctx.vertex_arrays) == 2
    assert ctx.vao_programs == [first_program, second_program]

    recorded = {
        "addressU": 2,
        "addressV": 3,
        "minFilter": 3,
        "magFilter": 2,
        "mipFilter": 2,
        "maxMipLevel": 0,
        "maxAnisotropy": 8,
    }
    first_sampler = renderer._field_sampler(recorded, owner="field")
    second_sampler = renderer._field_sampler(recorded, owner="field")
    assert first_sampler is second_sampler
    with pytest.raises(ValueError, match="anisotropically"):
        renderer._recorded_sampler(
            recorded,
            owner="note",
            allow_anisotropy=False,
        )

    draw_program = _Program(
        [
            "uWorld",
            "uViewProjection",
            "uValue",
            "uTexture0",
            "uDepthBias",
            "uAlphaTestEnabled",
            "uAlphaFunc",
            "uAlphaRef",
        ]
    )
    texture = _TextureHandle()
    sampler = _SamplerHandle(99)
    mesh_vao = SimpleNamespace(
        render=lambda mode, vertices: calls.append(("draw_mesh", mode, vertices))
    )
    drawable = _Drawable(
        program=draw_program,
        mesh=SimpleNamespace(vao=mesh_vao, index_count=3),
        texture=texture,
        uniforms={"uValue": {"type": "vec3", "value": [0.25, 0.5, 0.75]}},
        world=np.eye(4, dtype="f4"),
        label="contract draw",
        commands=dict(BASE_COMMANDS),
        textures=(texture,),
        texture_units=(0,),
        texture_names=("texture",),
        texture_by_name={"texture": texture},
        samplers=(sampler,),
        clear_samplers_after=True,
    )
    renderer._draw_mesh(drawable, view_projection=np.eye(4, dtype="f4"))
    assert np.frombuffer(
        draw_program.locations["uValue"].writes[-1],
        dtype="f4",
    ).tolist() == [0.25, 0.5, 0.75]
    assert texture.units == [0]
    assert sampler.units == [0]
    assert ("draw_mesh", 4, 3) in calls
    assert ctx.cleared_samplers[-1] == (0, 1)
    assert draw_program.locations["uDepthBias"].value == 1.0


def test_renderer_close_disposes_gpu_trackers_before_context_release(monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        gl_renderer as renderer_module,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        ChunithmGlRenderer,
    )

    events: list[tuple[Any, ...]] = []

    class _Disposable:
        def __init__(self, name: str) -> None:
            self.name = name

        def dispose(self) -> None:
            events.append((self.name, "dispose"))

        def invalidate(self) -> None:
            events.append((self.name, "invalidate"))

        def release(self) -> None:
            events.append((self.name, "release"))

    class _Ctx:
        def release(self) -> None:
            events.append(("ctx", "release"))

    program = object()
    renderer = object.__new__(ChunithmGlRenderer)
    renderer._effect_gl = None
    renderer._effect_depth_snapshot = _Disposable("depth")
    renderer._effect_color_snapshot = _Disposable("color")
    renderer._sampler_cache = _Disposable("samplers")
    renderer._device_state = _Disposable("device")
    renderer._programs = {"program": program}
    renderer._owned = [_Disposable("first"), _Disposable("second")]
    renderer._textures = {"texture": object()}
    renderer._samplers = {1: object()}
    renderer._meshes = {"mesh": object()}
    renderer._mesh_geometries = {"mesh": object()}
    renderer._applied_uniforms = {1: object()}
    renderer._device_states = {(): object()}
    renderer.ctx = _Ctx()  # type: ignore[assignment]
    monkeypatch.setattr(
        renderer_module,
        "clear_packed_texture_cache",
        lambda value: events.append(("texture-cache", value)),
    )

    renderer.close()

    assert events == [
        ("depth", "dispose"),
        ("color", "dispose"),
        ("samplers", "dispose"),
        ("device", "invalidate"),
        ("texture-cache", program),
        ("second", "release"),
        ("first", "release"),
        ("ctx", "release"),
    ]
    assert not renderer._owned
    assert not renderer._programs
    assert not renderer._mesh_geometries
    assert renderer._sampler_cache is None
    assert renderer._device_state is None


def test_clear_frame_uses_native_color_mask_and_invalidates_device_tracker():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        ChunithmGlRenderer,
    )

    events: list[tuple[Any, ...]] = []

    class _Device:
        def color_mask(self, *values: bool) -> None:
            events.append(("color_mask", *values))

    class _State:
        def invalidate(self) -> None:
            events.append(("invalidate",))

    class _Fbo:
        depth_mask = False

        def use(self) -> None:
            events.append(("use",))

        @property
        def color_mask(self) -> tuple[bool, bool, bool, bool]:
            return (False, False, False, False)

        @color_mask.setter
        def color_mask(self, _value: tuple[bool, bool, bool, bool]) -> None:
            raise AssertionError(
                "真实路径不得依赖不提交 glColorMask 的 ModernGL setter"
            )

    class _Ctx:
        viewport: tuple[int, int, int, int] = ()
        depth_func = ""
        scissor: object = object()

        def enable(self, _capabilities: int) -> None:
            events.append(("enable",))

        def clear(self, *_args: object, **_kwargs: object) -> None:
            events.append(("clear",))

    renderer = object.__new__(ChunithmGlRenderer)
    renderer.fbo = _Fbo()  # type: ignore[assignment]
    renderer.ctx = _Ctx()  # type: ignore[assignment]
    renderer._mgl = SimpleNamespace(BLEND=1, DEPTH_TEST=2)
    renderer._gpu_gl = SimpleNamespace(device=_Device())
    renderer._device_state = _State()
    renderer.width = 640
    renderer.height = 360

    renderer._clear_frame()

    assert events[:2] == [("use",), ("enable",)]
    assert ("color_mask", True, True, True, True) in events
    assert ("invalidate",) in events
    assert events[-1] == ("clear",)


def test_effect_snapshot_capture_is_lazy_and_binds_gpu_snapshots(monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        gl_renderer as renderer_module,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        ChunithmGlRenderer,
    )

    events: list[tuple[Any, ...]] = []

    class _Snapshot:
        def __init__(self, name: str, binding: str) -> None:
            self.name = name
            self.binding = binding

        def capture(self, *args: Any) -> None:
            events.append((self.name, "capture", *args))

    def create_snapshot(name: str, binding: str):
        def factory(_context: Any) -> _Snapshot:
            events.append((name, "create"))
            return _Snapshot(name, binding)

        return factory

    class _Fbo:
        def use(self) -> None:
            events.append(("fbo", "use"))

    class _EffectGl:
        def set_scene_depth(self, binding: str) -> None:
            events.append(("effect", "depth", binding))

        def set_scene_color(self, binding: str) -> None:
            events.append(("effect", "color", binding))

    class _State:
        def invalidate(self) -> None:
            events.append(("device", "invalidate"))

    renderer = object.__new__(ChunithmGlRenderer)
    renderer.width = 640
    renderer.height = 360
    renderer.ctx = object()  # type: ignore[assignment]
    renderer.fbo = _Fbo()  # type: ignore[assignment]
    renderer._effect_depth_snapshot = None
    renderer._effect_color_snapshot = None
    renderer._effect_gl = _EffectGl()  # type: ignore[assignment]
    renderer._device_state = _State()  # type: ignore[assignment]
    monkeypatch.setattr(
        renderer_module,
        "create_depth_snapshot",
        create_snapshot("depth", "depth-binding"),
    )
    monkeypatch.setattr(
        renderer_module,
        "create_color_snapshot",
        create_snapshot("color", "color-binding"),
    )

    renderer._capture_effect_depth_snapshot()
    renderer._capture_effect_depth_snapshot()
    renderer._capture_effect_color_snapshot()
    renderer._capture_effect_color_snapshot()

    assert events == [
        ("depth", "create"),
        ("depth", "capture", renderer.fbo, 640, 360),
        ("fbo", "use"),
        ("device", "invalidate"),
        ("effect", "depth", "depth-binding"),
        ("depth", "capture", renderer.fbo, 640, 360),
        ("fbo", "use"),
        ("device", "invalidate"),
        ("effect", "depth", "depth-binding"),
        ("color", "create"),
        ("color", "capture"),
        ("fbo", "use"),
        ("device", "invalidate"),
        ("effect", "color", "color-binding"),
        ("color", "capture"),
        ("fbo", "use"),
        ("device", "invalidate"),
        ("effect", "color", "color-binding"),
    ]


def test_effect_scene_draw_preserves_snapshot_requirements(monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        gl_renderer as renderer_module,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        ChunithmGlRenderer,
        _EffectSceneDraw,
    )

    prepared = SimpleNamespace(
        pass_index=16,
        key=0x100,
        depth=-10.0,
        requires_depth_snapshot=True,
        requires_color_snapshot=True,
        draw=lambda: None,
    )
    renderer = object.__new__(ChunithmGlRenderer)
    renderer.width = 640
    renderer.height = 360
    renderer._frame_ms = 0.0
    renderer._field_camera = object()
    renderer._field_sort_depth = object()
    renderer._effect_scene = SimpleNamespace(packets_at_fraction=lambda _seconds: ())
    renderer._effect_gl = SimpleNamespace(prepare=lambda _packets, _frame: (prepared,))
    monkeypatch.setattr(
        renderer_module,
        "EffectGlFrame",
        lambda **kwargs: SimpleNamespace(**kwargs),
    )

    entries = renderer._effect_draws()

    assert len(entries) == 1
    assert isinstance(entries[0], _EffectSceneDraw)
    assert entries[0].requires_depth_snapshot
    assert entries[0].requires_color_snapshot


def test_stage_gpu_renderer_shares_sampler_lod_bias_mirror_and_color_snapshot():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu import (
        StageGpuDraw,
        StageGpuFrame,
        StageMirrorPass,
        StageGpuRenderer,
        StageSamplerSlot,
        StageReflectionBinding,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_moderngl import (  # noqa: E501
        ModernglGpuRuntime,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_samplers import (  # noqa: E501
        create_sampler_cache,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_snapshot import (  # noqa: E501
        SnapshotBinding,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_device_state import (  # noqa: E501
        create_device_state,
        compile_device_state,
    )

    calls: list[tuple[Any, ...]] = []
    ctx = _Context()
    framebuffer = _Framebuffer()
    runtime = ModernglGpuRuntime(ctx, framebuffer, native_gl=_native(calls))
    device = create_device_state(runtime.device)
    cache = create_sampler_cache(runtime.sampler)
    renderer = StageGpuRenderer(runtime, device, cache)
    state = compile_device_state(BASE_COMMANDS, "stage-state")
    program = _Program(
        [
            "clipEnabled",
            "clipPlane",
            "reflectionEnabled",
            "uLodBias",
            "uLodPair",
            "uBlendLodBias",
            "uDepthBias",
            "uAlphaTestEnabled",
            "uAlphaFunc",
            "uAlphaRef",
        ]
    )
    contexts: list[Any] = []
    texture = _TextureHandle()
    scene_color = _TextureHandle()
    scene_sampler = _SamplerHandle(20)
    reflection_texture = _TextureHandle()
    draw = StageGpuDraw(
        label="Stage contract",
        pass_index=16,
        key=0x100,
        depth=-10.0,
        program=program,
        state=state,
        executor=contexts.append,
        textures={0: texture, 1: texture},
        sampler_slots=(
            StageSamplerSlot(
                0,
                "shared-image",
                {
                    "addressU": 1,
                    "addressV": 1,
                    "minFilter": 2,
                    "magFilter": 1,
                    "mipFilter": 1,
                    "maxMipLevel": 0,
                    "maxAnisotropy": 1,
                    "lodBias": 0.25,
                },
            ),
            StageSamplerSlot(
                1,
                "shared-image",
                {
                    "addressU": 1,
                    "addressV": 1,
                    "minFilter": 2,
                    "magFilter": 1,
                    "mipFilter": 1,
                    "maxMipLevel": 0,
                    "maxAnisotropy": 1,
                    "lodBias": 0.25,
                },
            ),
        ),
        lod_bias_uniforms=(("uLodBias", 0),),
        lod_bias_pair_uniform=("uLodPair", 0, 1),
        lod_bias_array_uniform=("uBlendLodBias", (0, 1)),
        reflection=StageReflectionBinding(reflection_texture, 7),
        scene_color_unit=4,
        requires_color_snapshot=True,
    )
    color_binding = SnapshotBinding(scene_color, scene_sampler)

    assert renderer.draw(draw, color=color_binding) == 1
    assert contexts[-1].lod_bias == {0: 0.25, 1: 0.25}
    assert contexts[-1].color is color_binding
    assert not contexts[-1].mirror
    assert program.locations["reflectionEnabled"].value == 1
    assert program.locations["uLodBias"].value == 0.25
    assert np.frombuffer(
        program.locations["uLodPair"].writes[-1],
        dtype="f4",
    ).tolist() == [0.25, 0.25]
    assert np.frombuffer(
        program.locations["uBlendLodBias"].writes[-1],
        dtype="f4",
    ).tolist() == [0.25, 0.25]
    assert texture.units == [0, 1]
    assert scene_color.units == [4]
    assert scene_sampler.units == [4]
    assert reflection_texture.units == [7]
    assert ctx.cull_face == "back"
    assert len(ctx.samplers) == 1

    inherited = replace(
        draw,
        sampler_slots=(
            StageSamplerSlot(
                0,
                "shared-image",
                {
                    "addressU": 1,
                    "addressV": 1,
                    "minFilter": 2,
                    "mipFilter": 1,
                    "maxMipLevel": 0,
                    "maxAnisotropy": 1,
                    "lodBias": 0.75,
                },
            ),
            StageSamplerSlot(
                1,
                "shared-image",
                {
                    "addressU": 1,
                    "addressV": 1,
                    "minFilter": 2,
                    "mipFilter": 1,
                    "maxMipLevel": 0,
                    "maxAnisotropy": 1,
                    "lodBias": 0.75,
                },
            ),
        ),
        requires_color_snapshot=False,
    )
    assert renderer.draw(inherited, color=color_binding) == 1
    assert contexts[-1].lod_bias == {0: 0.75, 1: 0.75}
    assert program.locations["uLodBias"].value == 0.75
    assert np.frombuffer(
        program.locations["uLodPair"].writes[-1],
        dtype="f4",
    ).tolist() == [0.75, 0.75]
    assert len(ctx.samplers) == 1

    prepared = renderer.prepare(
        StageGpuFrame(
            draws=(draw,),
            mirror=StageMirrorPass((0.0, 1.0, 0.0, 0.0), (draw,)),
        )
    )
    assert len(prepared) == 2
    assert prepared[1].mirror
    reflection_texture.units.clear()
    assert renderer.draw(prepared[1], color=color_binding) == 1
    assert contexts[-1].mirror
    assert contexts[-1].clip_plane == (0.0, 1.0, 0.0, 0.0)
    assert ctx.cull_face == "front"
    assert program.locations["reflectionEnabled"].value == 0
    assert program.locations["clipEnabled"].value == 1
    assert np.frombuffer(
        program.locations["clipPlane"].writes[-1],
        dtype="f4",
    ).tolist() == [0.0, 1.0, 0.0, 0.0]
    assert reflection_texture.units == []
    renderer.close()
    cache.dispose()


def test_stage_main_queue_uses_shared_snapshots_and_retains_flags():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu import (
        StageGpuFrame,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        ChunithmGlRenderer,
        _EffectSceneDraw,
    )

    seen: list[tuple[Any, Any, Any]] = []
    stage_draw = SimpleNamespace(
        pass_index=16,
        key=0x100,
        depth=-5.0,
        requires_depth_snapshot=True,
        requires_color_snapshot=True,
    )

    class _StageGpu:
        def prepare(self, _frame: StageGpuFrame):
            return (stage_draw,)

        def draw(self, value, *, depth, color) -> None:
            seen.append((value, depth, color))

    renderer = object.__new__(ChunithmGlRenderer)
    renderer._frame_ms = 2000.0
    renderer._stage_frame_provider = lambda _seconds: StageGpuFrame(())
    renderer._stage_gpu = _StageGpu()  # type: ignore[assignment]
    renderer._effect_depth_snapshot = SimpleNamespace(binding="persistent-depth")
    renderer._effect_color_snapshot = SimpleNamespace(binding="persistent-color")
    renderer._frame_depth_binding = "depth-binding"
    renderer._frame_color_binding = "color-binding"

    entries = renderer._stage_draws()

    assert len(entries) == 1
    assert isinstance(entries[0], _EffectSceneDraw)
    assert entries[0].requires_depth_snapshot
    assert entries[0].requires_color_snapshot
    entries[0].draw()
    assert seen == [(stage_draw, "depth-binding", "color-binding")]
    renderer._frame_depth_binding = None
    renderer._frame_color_binding = None
    entries[0].draw()
    assert seen[-1] == (stage_draw, None, None)


def test_effect_renderer_uses_shared_device_state_and_sampler_cache():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlRenderer,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_moderngl import (  # noqa: E501
        ModernglGpuRuntime,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_samplers import (  # noqa: E501
        create_sampler_cache,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        EffectMaterialState,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_device_state import (  # noqa: E501
        create_device_state,
    )

    calls: list[tuple[Any, ...]] = []
    ctx = _Context()
    framebuffer = _Framebuffer()
    runtime = ModernglGpuRuntime(ctx, framebuffer, native_gl=_native(calls))
    device = create_device_state(runtime.device)
    cache = create_sampler_cache(runtime.sampler)
    renderer = EffectGlRenderer(
        ctx,
        framebuffer=framebuffer,
        maximum_particles=1,
        gpu_gl=runtime,
        device_state=device,
        sampler_cache=cache,
    )
    program = _Program(
        [
            "uDepthBias",
            "uAlphaTestEnabled",
            "uAlphaFunc",
            "uAlphaRef",
        ]
    )
    material = EffectMaterialState(
        additive=True,
        alpha_reference=25,
        cull=2,
    )

    renderer._apply_state(True, 25, program, material)
    assert ctx.cull_face == "back"
    renderer._apply_state(True, 25, program, material, mirror=True)
    assert ctx.cull_face == "front"
    assert program.locations["uAlphaTestEnabled"].value == 0
    assert program.locations["uAlphaRef"].value == pytest.approx(25 / 255)

    binding = SimpleNamespace(
        sampler=SimpleNamespace(
            wrap_u=0,
            wrap_v=0,
            min_filter=1,
            mag_filter=1,
            mip_filter=1,
            aniso_number=1,
        )
    )
    first = renderer._sampler(binding, 2)
    second = renderer._sampler(binding, 8)
    assert first is second
    assert len(ctx.samplers) == 1
    renderer.close()
    assert not first.released
    cache.dispose()
    assert first.released
