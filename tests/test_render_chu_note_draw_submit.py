"""Notes ``render/drawSubmit`` 的 binding、排序、生命周期和 GL 上下文合同。"""

from __future__ import annotations

import struct

import numpy as np
import pytest


class _FakeDrawContext:
    def __init__(self, models=("note/model/1", "note/model/2")):
        self.models = set(models)
        self.ensured = []
        self.invalidations = 0
        self.frames = []
        self.draws = []
        self.band_draws = []
        self.disposed = 0

    def ensure_models(self, models):
        self.ensured.append(set(models))
        self.models.update(models)

    def supports_model(self, model):
        return model in self.models

    def begin_frame(self, serial):
        self.frames.append(serial)

    def invalidate_state(self):
        self.invalidations += 1

    def draw_binding(self, binding, packets, view_projection):
        self.draws.append(
            {
                "model": binding.model,
                "mesh": binding.mesh,
                "pass": binding.note_pass,
                "key": binding.key,
                "instances": len(packets),
                "world": [tuple(packet.world) for packet in packets],
                "view_projection": np.asarray(view_projection).tolist(),
            }
        )
        return 1

    def upload_bands(self, data):
        self.band_uploads = [*getattr(self, "band_uploads", []), len(data)]

    def draw_band(self, profile, first, vertices, scalar, view_projection):
        self.band_draws.append(
            (profile, first, vertices, scalar, np.asarray(view_projection).tolist())
        )
        return 1

    def dispose(self):
        self.disposed += 1


def _commands():
    return (
        (7, 0),
        (8, 3),
        (14, 1),
        (15, 0),
        (19, 5),
        (20, 6),
        (22, 1),
        (23, 4),
        (24, 0),
        (25, 8),
        (27, 0),
        (52, 0),
        (168, 15),
        (174, 0),
        (171, 1),
        (175, 0),
        (193, 0xFFFFFFFF),
        (195, 0),
        (206, 0),
        (207, 5),
        (208, 6),
        (209, 1),
    )


def _material(mesh, pass_index, offset):
    return {
        "mesh": mesh,
        "program": "program/test",
        "pass": pass_index,
        "sortDistanceOffset": offset,
        "textures": [],
        "textureNames": [],
        "samplers": [],
        "uniforms": {},
        "commands": [list(command) for command in _commands()],
    }


def _pack(*, split_passes=True, band=False):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )

    entries = {}
    model = "note/model/1"
    if split_passes:
        meshes = ["mesh/m0", "mesh/m1"]
        materials = [
            _material(meshes[0], 0, 3),
            _material(meshes[1], 2, 7),
        ]
    else:
        meshes = ["mesh/m0"]
        materials = [_material(meshes[0], 2, 0)]
    entries[model] = PackEntry(
        model,
        "table",
        0,
        0,
        {
            "meshes": meshes,
            "materials": materials,
            "units": 16,
            "pass": 2,
            "layer": 20,
            "widthBase": 1,
            "initialKey": 0x8580,
            "widthStepI32": 0,
        },
    )
    entries["note/model/2"] = PackEntry(
        "note/model/2",
        "table",
        0,
        0,
        {
            "meshes": ["mesh/m2"],
            "materials": [_material("mesh/m2", 2, 0)],
            "units": 16,
            "pass": 2,
            "layer": 20,
            "widthBase": 1,
            "initialKey": 0x8580,
            "widthStepI32": 0,
        },
    )
    if band:
        entries["note/band/hold"] = PackEntry(
            "note/band/hold",
            "table",
            0,
            0,
            {
                "pass": 2,
                "layer": 20,
                "initialKey": 0x8580,
                "texture": "tex/band",
                "program": "program/band",
                "uniforms": {},
                "commands": [list(command) for command in _commands()],
                "sampler": {
                    "addressU": 1,
                    "addressV": 1,
                    "minFilter": 1,
                    "magFilter": 1,
                    "mipFilter": 0,
                    "maxMipLevel": 0,
                    "maxAnisotropy": 1,
                },
            },
        )
    return Pack(1, "chunithm", entries, b"")


def _instance(
    *,
    record=0,
    model="note/model/1",
    mesh="mesh/m0",
    key=1,
    depth=0.0,
    sort_depth=0.0,
    world=None,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate import (
        EvaluatedInstance,
    )

    values = (
        np.array(
            [
                [1, 0, 0, 0],
                [0, 1, 0, 0],
                [0, 0, 1, sort_depth],
            ],
            dtype="f4",
        ).reshape(-1)
        if world is None
        else np.asarray(world, dtype="f4")
    )
    return EvaluatedInstance(
        record=record,
        key=key,
        depth=depth,
        model=model,
        mesh=mesh,
        world=np.arange(12, dtype="f4"),
        sort_joint=values,
    )


def _renderer(context=None, pack=None, **options):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_renderer import (  # noqa: E501
        create_note_renderer,
    )

    if context is None:
        context = _FakeDrawContext()
    if pack is None:
        pack = _pack()
    renderer = create_note_renderer(
        None,
        pack,
        {
            "instance_capacity": 16,
            "band_vertex_capacity": 64,
            "pass_sort_modes": {0: "depthDescending", 2: "keyAscending"},
            "view_projection": np.eye(4, dtype="f4").reshape(-1),
            "draw_context": context,
            **options,
        },
    )
    return renderer, context


def _order(epoch=None):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        NoteFrameOrder,
    )

    return NoteFrameOrder(
        camera_position=(0, 0, 0),
        model_depth=lambda joint, offset: float(joint[11]) + float(offset),
        band_depth=lambda profile: 42.0,
        gpu_epoch=(lambda: epoch[0]) if epoch is not None else None,
    )


def test_prepare_binds_frame_submits_once_and_preserves_entry_order():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        FrameInput,
    )

    renderer, context = _renderer()
    frame = FrameInput(
        instances=(
            _instance(mesh="mesh/m0", key=17, sort_depth=10),
            _instance(mesh="mesh/m1", key=17, sort_depth=20),
        )
    )
    prepared = renderer.prepare(frame, _order())
    assert context.draws == []
    assert [
        (entry.pass_index, entry.key, entry.depth) for entry in prepared.entries
    ] == [(0, 17, 13.0), (2, 17, 27.0)]
    assert {entry.source for entry in prepared.entries} == {renderer._source}

    result = prepared.entries[1].draw()
    assert (result.draws, result.instances, result.band_vertices) == (1, 1, 0)
    assert prepared.stats.draws == 1
    result = prepared.entries[0].draw()
    assert (result.draws, result.instances, result.band_vertices) == (1, 1, 0)
    assert prepared.stats.draws == 2
    assert prepared.stats.instances == 2
    assert context.draws[0]["pass"] == 2
    assert context.draws[0]["mesh"] == "mesh/m1"
    with pytest.raises(ValueError, match="already submitted"):
        prepared.entries[0].draw()
    renderer.dispose()


def test_prepared_entries_expire_on_next_prepare_and_dispose():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        FrameInput,
    )

    renderer, context = _renderer()
    first = renderer.prepare(FrameInput(instances=(_instance(),)), _order())
    second = renderer.prepare(FrameInput(instances=(_instance(),)), _order())
    with pytest.raises(ValueError, match="expired"):
        first.entries[0].draw()
    renderer.dispose()
    with pytest.raises(ValueError, match="disposed"):
        second.entries[0].draw()
    renderer.dispose()
    assert context.disposed == 1


def test_same_sort_position_batches_one_run_and_marks_siblings_covered():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        FrameInput,
    )

    renderer, context = _renderer()
    first = _instance(record=0, key=17, sort_depth=10)
    second = _instance(record=1, key=17, sort_depth=10)
    prepared = renderer.prepare(
        FrameInput(instances=(first, second)),
        _order(),
    )
    assert len(prepared.entries) == 2
    result = prepared.entries[1].draw()
    assert (result.draws, result.instances) == (1, 2)
    result = prepared.entries[0].draw()
    assert (result.draws, result.instances, result.band_vertices) == (0, 0, 0)
    assert len(context.draws) == 1
    assert prepared.stats.draws == 1
    assert prepared.stats.instances == 2
    renderer.dispose()


def test_gpu_epoch_invalidates_once_and_missing_epoch_invalidates_each_entry():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        FrameInput,
    )

    renderer, context = _renderer()
    epoch = [5]
    prepared = renderer.prepare(
        FrameInput(
            instances=(
                _instance(record=0, key=1, sort_depth=10),
                _instance(record=1, key=2, sort_depth=20),
            )
        ),
        _order(epoch),
    )
    prepared.entries[0].draw()
    assert context.invalidations == 1
    prepared.entries[1].draw()
    assert context.invalidations == 1

    epoch[0] = 6
    changed = renderer.prepare(
        FrameInput(instances=(_instance(key=3),)),
        _order(epoch),
    )
    changed.entries[0].draw()
    assert context.invalidations == 2

    unobserved = renderer.prepare(
        FrameInput(instances=(_instance(key=4),)),
        _order(),
    )
    unobserved.entries[0].draw()
    assert context.invalidations == 3
    renderer.dispose()


def test_frame_orders_pass_key_and_band_before_equal_key_notes():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        FrameInput,
    )

    context = _FakeDrawContext()
    renderer, _ = _renderer(
        context,
        pack=_pack(split_passes=False, band=True),
        draw_context=context,
    )
    renderer._band_buffer.commit(6)
    stats = renderer.frame(
        FrameInput(
            instances=(
                _instance(model="note/model/2", mesh="mesh/m2", key=9),
                _instance(
                    model="note/model/2",
                    mesh="mesh/m2",
                    record=1,
                    key=1,
                ),
            ),
            bands=(
                {
                    "profile": "note/band/hold",
                    "first": 0,
                    "vertices": 6,
                    "key": 1,
                    "scalar": 0.5,
                },
            ),
        )
    )
    assert (stats.draws, stats.instances, stats.band_vertices) == (3, 2, 6)
    assert len(context.band_draws) == 1
    assert [entry["key"] for entry in context.draws] == [1, 9]
    # The band and the equal-key note both use key 1; the band is submitted first.
    assert context.band_draws[0][0] == "note/band/hold"
    renderer.dispose()


def test_capacity_missing_mesh_and_band_buffer_bounds_fail_explicitly():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        FrameInput,
    )

    renderer, _context = _renderer(pack=_pack(split_passes=False, band=True))
    with pytest.raises(ValueError, match="capacity"):
        renderer.prepare(
            FrameInput(instances=tuple(_instance(record=i) for i in range(17))),
            _order(),
        )
    with pytest.raises(ValueError, match="mesh"):
        renderer.prepare(
            FrameInput(instances=(_instance(mesh="mesh/missing"),)),
            _order(),
        )
    with pytest.raises(ValueError, match="vertex buffer"):
        renderer.prepare(
            FrameInput(
                instances=(),
                bands=(
                    {
                        "profile": "note/band/hold",
                        "first": 0,
                        "vertices": 6,
                        "key": 1,
                        "scalar": 0.5,
                    },
                ),
            ),
            _order(),
        )
    renderer.dispose()


def _real_pack():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )

    vertex = (
        b"#version 300 es\n"
        b"uniform mat4 uWorld;\n"
        b"uniform mat4 uViewProjection;\n"
        b"in vec3 aPosition;\n"
        b"in vec2 aUv0;\n"
        b"out vec2 vUv;\n"
        b"void main(){vUv=aUv0;gl_Position=uViewProjection*uWorld*"
        b"vec4(aPosition,1.0);}\n"
    )
    fragment = (
        b"#version 300 es\n"
        b"precision highp float;\n"
        b"in vec2 vUv;\n"
        b"out vec4 color;\n"
        b"void main(){color=vec4(vUv,0.0,1.0);}\n"
    )
    shader = vertex + b"\0" + fragment
    vertices = struct.pack(
        "<15f",
        -1.0,
        -1.0,
        0.0,
        0.0,
        0.0,
        1.0,
        -1.0,
        0.0,
        1.0,
        0.0,
        0.0,
        1.0,
        0.0,
        0.5,
        1.0,
    )
    indices = struct.pack("<3H", 0, 1, 2)
    mesh_data = vertices + indices
    data = mesh_data + shader
    entries = {
        "mesh/m0": PackEntry(
            "mesh/m0",
            "mesh",
            0,
            len(mesh_data),
            {
                "layout": "pos_uv0",
                "stride": 20,
                "vertexCount": 3,
                "indexCount": 3,
                "indexType": "u16",
            },
        ),
        "shader/program/test": PackEntry(
            "shader/program/test",
            "shader",
            len(mesh_data),
            len(shader),
            {},
        ),
        "note/model/1": PackEntry(
            "note/model/1",
            "table",
            0,
            len(data),
            {
                "meshes": ["mesh/m0"],
                "materials": [_material("mesh/m0", 2, 0)],
                "units": 1,
                "pass": 2,
                "layer": 0,
                "widthBase": 1,
                "initialKey": 0x8580,
                "widthStepI32": 0,
            },
        ),
    }
    return Pack(1, "chunithm", entries, data)


def test_moderngl_context_accepts_instanced_draw_and_owns_resources():
    moderngl = pytest.importorskip("moderngl")
    try:
        context = moderngl.create_context(standalone=True, backend="egl")
    except Exception as exc:
        pytest.skip(f"headless EGL unavailable: {exc}")
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        FrameInput,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_renderer import (  # noqa: E501
        create_note_renderer,
    )

    pack = _real_pack()
    textures_by_name = {}
    renderer = create_note_renderer(
        context,
        pack,
        {
            "instance_capacity": 4,
            "band_vertex_capacity": 12,
            "pass_sort_modes": {2: "keyAscending"},
            "view_projection": np.eye(4, dtype="f4").reshape(-1),
            "textures_by_name": textures_by_name,
        },
    )
    try:
        assert renderer._draw_context.textures_by_name is textures_by_name
        stats = renderer.frame(FrameInput(instances=(_instance(model="note/model/1"),)))
        assert (stats.draws, stats.instances) == (1, 1)
    finally:
        renderer.dispose()
        context.release()
