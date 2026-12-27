"""Notes drawSubmit 迁移共用的记录型 ModernGL 上下文与 fixture。"""

from __future__ import annotations

import struct
from types import SimpleNamespace
from typing import Any
from collections.abc import Mapping

import numpy as np

STATE_COMMANDS = (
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
    (24, 25),
    (25, 5),
    (7, 1),
    (14, 0),
    (23, 4),
    (195, 0x80000000),
    (175, 0x80000000),
    (52, 0),
    (22, 2),
    (174, 0),
    (168, 15),
    (8, 3),
)
MODEL_SAMPLER = {
    "addressU": 1,
    "addressV": 1,
    "minFilter": 2,
    "magFilter": 2,
    "mipFilter": 2,
    "maxMipLevel": 0,
    "maxAnisotropy": 1,
}
BAND_SAMPLER = {
    "addressU": 1,
    "addressV": 1,
    "minFilter": 2,
    "magFilter": 2,
    "mipFilter": 1,
    "maxMipLevel": 0,
    "maxAnisotropy": 1,
}
DEFAULT_ATTRIBUTES = {
    "aPosition": 0,
    "aUv0": 1,
    "aUv1": -1,
    "aColor": 2,
    "aInstanceWorld0": 3,
    "aInstanceWorld1": 4,
    "aInstanceWorld2": 5,
    "aInstanceWorld3": 6,
}


class _UniformLocation:
    def __init__(self, context: "RecordingGl", name: str) -> None:
        self._context = context
        self.name = name
        self._value: Any = None

    @property
    def value(self) -> Any:
        return self._value

    @value.setter
    def value(self, value: Any) -> None:
        self._value = value
        if isinstance(value, bool):
            kind = "1i"
        elif isinstance(value, int):
            kind = "1i"
        else:
            kind = "1f"
        self._context.uniform_uploads.append(
            {"name": self.name, "kind": kind, "value": value}
        )

    def write(self, data: Any) -> None:
        raw = bytes(data)
        count = len(raw) // 4
        values = list(struct.unpack(f"<{count}f", raw)) if count else []
        kind = "matrix4fv" if count == 16 else f"{count}fv"
        self._context.uniform_uploads.append(
            {"name": self.name, "kind": kind, "value": values}
        )


class FakeProgram:
    def __init__(self, context: "RecordingGl", vertex: str, fragment: str) -> None:
        self.context = context
        self.vertex = vertex
        self.fragment = fragment
        self.id = len(context.programs_created)
        self._attribute_locations = dict(context.attribute_locations)
        self._locations: dict[str, _UniformLocation] = {}
        self.released = False

    def get(self, name: str, default: Any = None) -> Any:
        location = self._locations.get(name)
        if location is None:
            location = _UniformLocation(self.context, name)
            self._locations[name] = location
        return location

    def release(self) -> None:
        if self.released:
            return
        self.released = True
        self.context.deleted["programs"].append(self)


class FakeBuffer:
    def __init__(
        self,
        context: "RecordingGl",
        role: str,
        initial: bytes | None = None,
        reserve: int | None = None,
    ) -> None:
        self.context = context
        self.role = role
        self.id = len(context.buffers_created)
        self.data = bytearray(initial or b"")
        self.reserved = reserve
        self.released = False
        context.buffers_created.append(self)

    def orphan(self, size: int) -> None:
        self.data = bytearray(size)
        self.reserved = size
        self.context.orphans.append((self, size))

    def write(self, data: Any) -> None:
        raw = bytes(data)
        if self.reserved is not None and len(raw) <= self.reserved:
            self.data[: len(raw)] = raw
            self.data = (
                self.data[: len(raw)] if self.reserved == len(raw) else self.data
            )
        else:
            self.data = bytearray(raw)
            self.reserved = len(raw)
        self.context.uploads.append({"buffer": self, "length": len(raw)})
        self.context.last_upload = (self, raw)

    def release(self) -> None:
        if self.released:
            return
        self.released = True
        self.context.deleted["buffers"].append(self)


class FakeSampler:
    def __init__(self, context: "RecordingGl") -> None:
        self.context = context
        self._glo = len(context.samplers_created) + 100
        self.id = len(context.samplers_created)
        self.params: dict[int, int] = {}
        self.released = False
        context.samplers_created.append(self)
        context._samplers_by_handle[self._glo] = self

    def use(self, unit: int) -> None:
        self.context.sampler_bindings[int(unit)] = self
        self.context.bound_sampler_calls.append((int(unit), self))

    def release(self) -> None:
        if self.released:
            return
        self.released = True
        self.context.deleted["samplers"].append(self)


class FakeTexture:
    def __init__(self, name: str = "") -> None:
        self.name = name
        self.units: list[int] = []

    def use(self, unit: int) -> None:
        self.units.append(int(unit))


class FakeVAO:
    def __init__(
        self,
        context: "RecordingGl",
        program: FakeProgram,
        content: list[tuple[Any, ...]],
        index_buffer: Any | None,
        index_element_size: int | None,
    ) -> None:
        self.context = context
        self.program = program
        self.content = content
        self.index_buffer = index_buffer
        self.index_element_size = index_element_size
        self.id = len(context.vertex_arrays_created)
        self.released = False
        self.buffers = [item[0] for item in content]
        context.vertex_arrays_created.append(self)

    def render(
        self,
        mode: int,
        vertices: int | None = None,
        instances: int = 1,
        first: int = 0,
    ) -> None:
        self.context.current_vao = self
        self.context.draw_attempt += 1
        if self.context.fail_draw_at == self.context.draw_attempt:
            self.context.current_vao = None
            raise RuntimeError("draw rejected")
        try:
            upload = self.context.last_upload
            record = {
                "program": self.program,
                "vao": self,
                "mode": mode,
                "vertices": vertices,
                "indexCount": vertices,
                "instances": instances,
                "indexType": (
                    0x1403
                    if self.index_element_size == 2
                    else 0x1405
                    if self.index_element_size == 4
                    else None
                ),
                "sampler": self.context.sampler_bindings.get(0),
            }
            if self.index_buffer is not None:
                record["instanceData"] = self.context.next_instance_base
                self.context.next_instance_base += int(instances)
                record["instance_data"] = (
                    bytes(upload[1]) if upload and upload[0] in self.buffers else b""
                )
                self.context.draws.append(record)
                self.context.calls.append("drawElementsInstanced")
            else:
                record["first"] = first
                record["count"] = vertices
                self.context.band_draws.append(record)
                self.context.calls.append("drawArrays")
        finally:
            self.context.current_vao = None

    def release(self) -> None:
        if self.released:
            return
        self.released = True
        self.context.deleted["arrays"].append(self)


class _Framebuffer:
    def __init__(self, context: "RecordingGl") -> None:
        object.__setattr__(self, "_context", context)
        object.__setattr__(self, "_ready", False)
        object.__setattr__(self, "depth_mask", True)
        object.__setattr__(self, "color_mask", (True, True, True, True))
        object.__setattr__(self, "_ready", True)

    def __setattr__(self, name: str, value: Any) -> None:
        if getattr(self, "_ready", False) and name in {"depth_mask", "color_mask"}:
            object.__getattribute__(self, "_context").state_calls.append((name, value))
        object.__setattr__(self, name, value)

    def use(self) -> None:
        pass


class _NativeGl:
    def __init__(self, context: "RecordingGl") -> None:
        self.context = context

    def color_mask(self, *values: bool) -> None:
        self.context.state_calls.append(("colorMask", tuple(values)))

    def blend_color(self, *values: float) -> None:
        self.context.state_calls.append(("blendColor", tuple(values)))

    def sampler_parameter_i(self, handle: int, name: int, value: int) -> None:
        sampler = self.context._samplers_by_handle[handle]
        sampler.params[int(name)] = int(value)
        self.context.sampler_calls.append((sampler, int(name), int(value)))

    def sampler_parameter_f(self, handle: int, name: int, value: float) -> None:
        sampler = self.context._samplers_by_handle[handle]
        sampler.params[int(name)] = int(value)
        self.context.sampler_calls.append((sampler, int(name), float(value)))

    def bind_vertex_array(self, _value: int) -> None:
        pass

    def bind_buffer(self, _target: int, _value: int) -> None:
        pass

    def vertex_attrib_pointer(
        self,
        index: int,
        size: int,
        kind: int,
        normalized: bool,
        stride: int,
        offset: int,
    ) -> None:
        self.context.native_attrib_calls.append(
            (
                int(index),
                int(size),
                int(kind),
                bool(normalized),
                int(stride),
                int(offset),
            )
        )

    def enable_vertex_attrib_array(self, _value: int) -> None:
        pass


class RecordingGl:
    """记录 ModernGL 提交、状态、uniform 与资源生命周期的假上下文。"""

    DEPTH_TEST = 0x0B71
    TRIANGLES = 0x0004

    def __init__(self, *, fbo: bool = True) -> None:
        self.state_calls: list[tuple[str, Any]] = []
        self.uniform_uploads: list[dict[str, Any]] = []
        self.uploads: list[dict[str, Any]] = []
        self.orphans: list[tuple[FakeBuffer, int]] = []
        self.draws: list[dict[str, Any]] = []
        self.band_draws: list[dict[str, Any]] = []
        self.buffers_created: list[FakeBuffer] = []
        self.vertex_arrays_created: list[FakeVAO] = []
        self.programs_created: list[FakeProgram] = []
        self.samplers_created: list[FakeSampler] = []
        self.deleted: dict[str, list[Any]] = {
            "programs": [],
            "buffers": [],
            "arrays": [],
            "samplers": [],
        }
        self.attribute_locations = dict(DEFAULT_ATTRIBUTES)
        self.native_gl = _NativeGl(self)
        self._samplers_by_handle: dict[int, FakeSampler] = {}
        self.sampler_bindings: dict[int, Any] = {}
        self.bound_sampler_calls: list[tuple[int, Any]] = []
        self.sampler_calls: list[tuple[Any, int, Any]] = []
        self.native_attrib_calls: list[tuple[int, int, int, bool, int, int]] = []
        self.last_upload: tuple[FakeBuffer, bytes] | None = None
        self.current_vao: FakeVAO | None = None
        self.draw_attempt = 0
        self.calls: list[str] = []
        self.next_instance_base = 0
        self.fail_draw_at: int | None = None
        self.fail_buffer_at: int | None = None
        self.fail_vao_at: int | None = None
        self.fail_program_at: int | None = None
        self.fail_shader_allocation_at: int | None = None
        self.fail_shader_compile_at: int | None = None
        self.fail_program_link = False
        self._shader_compiles = 0
        self.max_anisotropy = 1
        self.fbo = _Framebuffer(self) if fbo else None
        self.screen = None
        self.mglo = self
        self._ready = True

    def __setattr__(self, name: str, value: Any) -> None:
        if getattr(self, "_ready", False) and name in {
            "depth_func",
            "blend_func",
            "blend_equation",
            "front_face",
            "cull_face",
        }:
            object.__getattribute__(self, "state_calls").append((name, value))
        object.__setattr__(self, name, value)

    def enable(self, mode: int) -> None:
        self.state_calls.append(("enable", int(mode)))

    def disable(self, mode: int) -> None:
        self.state_calls.append(("disable", int(mode)))

    def program(self, *, vertex_shader: str, fragment_shader: str) -> FakeProgram:
        if self.fail_program_at == len(self.programs_created) + 1:
            raise RuntimeError("Program allocation failed")
        for source in (vertex_shader, fragment_shader):
            self._shader_compiles += 1
            if self.fail_shader_allocation_at == self._shader_compiles:
                raise RuntimeError("Shader allocation failed")
            if (
                self.fail_shader_compile_at is not None
                and self._shader_compiles == self.fail_shader_compile_at
            ):
                raise RuntimeError("shader failed to compile")
        if self.fail_program_link:
            raise RuntimeError("Program failed to link")
        program = FakeProgram(self, vertex_shader, fragment_shader)
        self.programs_created.append(program)
        return program

    def buffer(
        self,
        data: bytes | bytearray | memoryview | None = None,
        *,
        reserve: int | None = None,
    ) -> FakeBuffer | None:
        call = len(self.buffers_created) + 1
        if self.fail_buffer_at == call:
            return None
        if reserve is not None:
            role = "instance" if call == 1 else "band"
            return FakeBuffer(self, role, reserve=reserve)
        return FakeBuffer(self, "data", initial=bytes(data or b""))

    def vertex_array(
        self,
        program: FakeProgram,
        content: list[tuple[Any, ...]],
        *,
        index_buffer: Any | None = None,
        index_element_size: int | None = None,
    ) -> FakeVAO | None:
        call = len(self.vertex_arrays_created) + 1
        if self.fail_vao_at == call:
            return None
        return FakeVAO(
            self,
            program,
            content,
            index_buffer,
            index_element_size,
        )

    def sampler(self) -> FakeSampler:
        return FakeSampler(self)

    def clear_samplers(self, first: int, second: int) -> None:
        for unit in range(int(first), int(second)):
            self.sampler_bindings[unit] = None

    def framebuffer(
        self,
        *,
        color_attachments: Any,
        depth_attachment: Any,
    ) -> _Framebuffer:
        return _Framebuffer(self)

    def texture(self, size: Any, *, components: int = 4) -> FakeTexture:
        return FakeTexture(f"texture-{size}-{components}")

    def depth_texture(self, size: Any) -> FakeTexture:
        return FakeTexture(f"depth-{size}")


def material(
    mesh: str,
    over: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    value = {
        "mesh": mesh,
        "program": "test",
        "pass": 2,
        "textures": [0],
        "samplers": [dict(MODEL_SAMPLER)],
        "textureNames": [],
        "uniforms": {"uDiffuse": {"type": "vec4", "value": [1, 1, 1, 1]}},
        "renderState": {"commands": [list(item) for item in STATE_COMMANDS]},
    }
    if over:
        value.update(dict(over))
    return value


def _mesh_entry(name: str, offset: int, length: int) -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        PackEntry,
    )

    return PackEntry(
        name,
        "mesh",
        offset,
        length,
        {
            "layout": "pos_uv0",
            "stride": 20,
            "vertexCount": 1,
            "indexCount": 3,
            "indexType": "u16",
        },
    )


def _shader_bytes(
    vertex: str | None = None,
    fragment: str | None = None,
) -> bytes:
    vertex_source = vertex or (
        "#version 300 es\n"
        "uniform mat4 uWorld;\n"
        "void main(){ gl_Position = uWorld * vec4(0.0); }"
    )
    fragment_source = fragment or "#version 300 es\nvoid main(){}"
    return (vertex_source + "\0" + fragment_source).encode()


def pack_with(
    mesh_count: int = 1,
    extra_models: int = 0,
    *,
    vertex: str | None = None,
    fragment: str | None = None,
) -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )

    mesh_bytes = bytes(20 + 6)
    shader_bytes = _shader_bytes(vertex, fragment)
    data = mesh_bytes + shader_bytes
    entries: dict[str, PackEntry] = {
        "shader/test": PackEntry(
            "shader/test",
            "shader",
            len(mesh_bytes),
            len(shader_bytes),
            {},
        )
    }
    mesh_names = [f"mesh/m{i}" for i in range(mesh_count)]
    extra_names = [f"mesh/extra{i}" for i in range(extra_models)]
    for name in (*mesh_names, *extra_names):
        entries[name] = _mesh_entry(name, 0, len(mesh_bytes))
    entries["note/model/1"] = PackEntry(
        "note/model/1",
        "table",
        0,
        0,
        {
            "program": "test",
            "meshes": mesh_names,
            "materials": [material(name) for name in mesh_names],
        },
    )
    for index, name in enumerate(extra_names):
        model_name = f"note/model/extra{index}"
        entries[model_name] = PackEntry(
            model_name,
            "table",
            0,
            0,
            {
                "program": "test",
                "meshes": [name],
                "materials": [material(name)],
            },
        )
    return Pack(1, "chunithm", entries, data)


def replace_entry(pack: Any, name: str, entry: Any) -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import Pack

    entries = dict(pack.entries)
    entries[name] = entry
    return Pack(pack.version, pack.engine, entries, pack.data)


def append_entry(
    pack: Any,
    name: str,
    kind: str,
    data: bytes,
    meta: Mapping[str, object],
) -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )

    offset = len(pack.data)
    entries = dict(pack.entries)
    entries[name] = PackEntry(name, kind, offset, len(data), dict(meta))
    return Pack(pack.version, pack.engine, entries, pack.data + data)


def _bytes_helper() -> Any:
    class Writer:
        def __init__(self) -> None:
            self.values = bytearray()

        def u8(self, value: int) -> None:
            self.values.append(value & 0xFF)

        def u16(self, value: int) -> None:
            self.values.extend(struct.pack("<H", value & 0xFFFF))

        def u32(self, value: int) -> None:
            self.values.extend(struct.pack("<I", value & 0xFFFFFFFF))

        def raw(self, value: bytes) -> None:
            self.values.extend(value)

        def string(self, value: str, *, wide: bool = False) -> None:
            encoded = value.encode()
            if wide:
                self.u16(len(encoded) + 1)
            else:
                self.u8(len(encoded) + 1)
            self.raw(encoded)
            self.u8(0)

        def bytes(self) -> bytes:
            return bytes(self.values)

    return Writer


def _uv_metadata(frame_count: int, tracks: int) -> bytes:
    Writer = _bytes_helper()
    body = Writer()
    body.u8(7)
    body.string("uva::AnimDatabase", wide=True)
    body.u8(0)
    body.string("fixture")
    body.u8(0)
    body.string("yabukita::Object")
    body.raw(bytes((1, 0, 0)))
    body.u8(0)
    body.string("uva::AnimDatabase")
    body.raw(bytes((1, 1, 0)))
    body.string("_pSceneProperty")
    body.u8(1)
    body.u16(2)
    body.u8(0)
    body.string("uva::SceneProperty")
    body.raw(bytes((1, 1, 0)))
    for name in ("_magicWord", "_frameNumber", "_uvOffsetAnimationNumber"):
        body.string(name)
        body.u8(1)
        body.u16(4)
    body.u8(0)
    body.u8(0)
    body.u16(0)
    body.u16(2)
    body.u16(2)
    body.u32(2)
    body.u16(10002)
    body.u16(3)
    body.u32(12)
    body.u32(0x30414D48)
    body.u32(frame_count)
    body.u32(tracks)
    header = Writer()
    header.raw(b"YABX")
    header.u32(1)
    header.u32(len(body.values))
    header.u32(0)
    header.raw(body.bytes())
    return header.bytes()


def uv_animation_bytes() -> bytes:
    names = ("image", "UV0", "effect", "image", "Others", "body")
    name_bytes = ("\0".join(names) + "\0").encode()
    tracks = bytearray(4 + 2 * 68)
    struct.pack_into("<I", tracks, 0, 2)
    for index in range(2):
        at = 4 + index * 68
        struct.pack_into("<f", tracks, at + 52, 7.0 if index else -0.0)
        struct.pack_into("<f", tracks, at + 56, 8.0 if index else 1.0)
        struct.pack_into("<f", tracks, at + 60, 99.0)
        struct.pack_into("<f", tracks, at + 64, 88.0)
    key_rows = ((0, 2.0, 0.5, 0), (8, 4.0, -0.25, 2))
    struct.pack_into("<I", tracks, 4 + 12, 0)
    struct.pack_into("<I", tracks, 4 + 12 + 8, len(key_rows))
    struct.pack_into("<I", tracks, 4 + 48, 0x4000)
    pool = bytearray(4 + len(key_rows) * 12)
    struct.pack_into("<I", pool, 0, len(key_rows))
    for index, (frame, value, tangent, mode) in enumerate(key_rows):
        at = 4 + index * 12
        struct.pack_into("<f", pool, at, value)
        struct.pack_into("<f", pool, at + 4, tangent)
        struct.pack_into("<HH", pool, at + 8, frame, mode)
    chunks = [
        (6, name_bytes),
        (2, bytes(pool)),
        (0, _uv_metadata(9, 2)),
        (10, bytes((0x57, 0x2C, 0x33, 0x01))),
        (9, bytes(tracks)),
    ]
    offset = 0x80 + len(chunks) * 0x100 + 32
    positions: dict[int, int] = {}
    for kind, data in chunks:
        positions[kind] = offset
        offset += len(data) + 17
    output = bytearray(offset)
    output[:4] = b"CVU\0"
    struct.pack_into("<I", output, 4, len(chunks))
    for index, (kind, data) in enumerate(chunks):
        at = 0x80 + index * 0x100
        struct.pack_into(
            "<IIII",
            output,
            at,
            kind,
            index,
            len(data),
            positions[kind],
        )
        output[positions[kind] : positions[kind] + len(data)] = data
    return bytes(output)


def with_uv_resource(pack: Any) -> Any:
    return append_entry(pack, "uvc/test", "uvc", uv_animation_bytes(), {})


def animated_pack(
    *,
    with_animation: bool = True,
    loop: Any = None,
    extra_models: int = 0,
    texture_names: list[str | None] | None = None,
) -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        PackEntry,
    )

    pack = with_uv_resource(pack_with(1, extra_models))
    material_over: dict[str, Any] = {}
    if with_animation:
        binding: dict[str, Any] = {"resource": "uvc/test", "tracks": [0]}
        if loop is not None:
            binding["loop"] = loop
        material_over["uvAnimation"] = binding
    if texture_names is not None:
        material_over["textureNames"] = texture_names
    model = pack.entries["note/model/1"]
    return replace_entry(
        pack,
        model.name,
        PackEntry(
            model.name,
            "table",
            model.offset,
            model.length,
            {**model.meta, "materials": [material("mesh/m0", material_over)]},
        ),
    )


def scrolling_pack(over: Mapping[str, Any] | None = None) -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        PackEntry,
    )

    fragment = "#version 300 es\nuniform vec4 uUvOffsetScale;\nvoid main(){}"
    pack = pack_with(1, fragment=fragment)
    model = pack.entries["note/model/1"]
    return replace_entry(
        pack,
        model.name,
        PackEntry(
            model.name,
            "table",
            model.offset,
            model.length,
            {**model.meta, "materials": [material("mesh/m0", over or {})]},
        ),
    )


def with_bands(
    pack: Any,
    over: Mapping[str, Any] | None = None,
    *,
    model_layer: int | None = None,
) -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )

    meta: dict[str, Any] = {
        "program": "test",
        "texture": "band-image",
        "uniforms": {},
        "commands": [list(item) for item in STATE_COMMANDS],
        "layer": 15,
        "pass": 2,
        "profileUrl": "hold-band.json",
        "sampler": dict(BAND_SAMPLER),
    }
    if over:
        for key, value in over.items():
            if value is None:
                meta.pop(key, None)
            else:
                meta[key] = value
    entries = dict(pack.entries)
    entries["note/band/hold"] = PackEntry(
        "note/band/hold",
        "table",
        0,
        0,
        meta,
    )
    if model_layer is not None:
        model = entries["note/model/1"]
        entries["note/model/1"] = PackEntry(
            model.name,
            "table",
            model.offset,
            model.length,
            {**model.meta, "layer": model_layer},
        )
    return Pack(pack.version, pack.engine, entries, pack.data)


def add_band_profile(
    pack: Any, name: str, over: Mapping[str, Any] | None = None
) -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )

    base = pack.entries["note/band/hold"].meta
    meta = dict(base)
    if over:
        meta.update(dict(over))
    entries = dict(pack.entries)
    entries[name] = PackEntry(name, "table", 0, 0, meta)
    return Pack(pack.version, pack.engine, entries, pack.data)


def default_options(
    context: RecordingGl,
    **over: Any,
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "instanceCapacity": 64,
        "bandVertexCapacity": 256,
        "passOfMesh": {"note/model/1|mesh/m0": 2},
        "passSortModes": {2: "keyAscending"},
        "viewProjection": np.zeros(16, dtype="f4"),
        "textures": {0: FakeTexture("unit-0")},
        "texturesByName": {"band-image": FakeTexture("band-image")},
    }
    value.update(over)
    return value


def all_released(gl: RecordingGl) -> bool:
    """核对假 GL 创建的 program/buffer/VAO/sampler 均只释放一次。"""
    collections = (
        (gl.programs_created, gl.deleted["programs"]),
        (gl.buffers_created, gl.deleted["buffers"]),
        (gl.vertex_arrays_created, gl.deleted["arrays"]),
        (gl.samplers_created, gl.deleted["samplers"]),
    )
    return all(
        len(deleted) == len(created)
        and all(deleted.count(resource) == 1 for resource in created)
        for created, deleted in collections
    )


def create_renderer(
    gl: RecordingGl,
    pack: Any,
    **over: Any,
) -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        note_renderer,
    )

    return note_renderer.create_note_renderer(
        gl,
        pack,
        default_options(gl, **over),
    )


def frame_input(**kwargs: Any) -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        FrameInput,
    )

    return FrameInput(**kwargs)


def frame_order(
    *,
    epoch: list[int] | None = None,
    model_depth: Any = None,
    band_depth: Any = None,
) -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        NoteFrameOrder,
    )

    return NoteFrameOrder(
        camera_position=(0, 0, 0),
        model_depth=model_depth or ORDER.model_depth,
        band_depth=band_depth or ORDER.band_depth,
        gpu_epoch=(lambda: epoch[0]) if epoch is not None else None,
    )


def instance(
    world: float,
    model: str = "note/model/1",
    mesh: str = "mesh/m0",
    *,
    key: int = (0x8000 | (20 << 8) | 1),
    frame: float | None = None,
) -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate import (
        EvaluatedInstance,
    )

    matrix = np.array(
        [
            1,
            0,
            0,
            world,
            0,
            1,
            0,
            world,
            0,
            0,
            1,
            world,
        ],
        dtype="f4",
    )
    return EvaluatedInstance(
        record=round(float(world) * 1000) if world >= 0 else 0,
        key=int(key),
        depth=float(world),
        model=model,
        mesh=mesh,
        world=matrix.copy(),
        sort_joint=matrix,
        frame=frame,
    )


ORDER = SimpleNamespace(
    model_depth=lambda joint, offset: float(np.float32(joint[11] + offset)),
    band_depth=lambda _profile: 0.0,
    camera_position=(0.0, 0.0, 0.0),
)


__all__ = [
    "BAND_SAMPLER",
    "DEFAULT_ATTRIBUTES",
    "MODEL_SAMPLER",
    "ORDER",
    "STATE_COMMANDS",
    "FakeBuffer",
    "FakeProgram",
    "FakeSampler",
    "FakeTexture",
    "FakeVAO",
    "RecordingGl",
    "add_band_profile",
    "all_released",
    "animated_pack",
    "create_renderer",
    "default_options",
    "frame_input",
    "frame_order",
    "instance",
    "material",
    "pack_with",
    "replace_entry",
    "scrolling_pack",
    "with_bands",
    "with_uv_resource",
]
