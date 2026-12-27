"""``notes/render/drawSubmit.test.ts`` 的基础提交、恢复与资源归属 blocks。"""

from __future__ import annotations

import numpy as np
import pytest
from chu_note_draw_harness import (
    FakeTexture,
    RecordingGl,
    instance,
    pack_with,
    with_bands,
    frame_input,
    all_released,
    create_renderer,
    default_options,
)


def _create(gl, pack, **over):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_renderer import (  # noqa: E501
        create_note_renderer,
    )

    return create_note_renderer(gl, pack, default_options(gl, **over))


def test_issues_no_draw_for_an_empty_frame():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(1))
    try:
        stats = renderer.frame(frame_input(instances=(), bands=()))
        assert gl.draws == []
        assert stats.draws == 0
    finally:
        renderer.dispose()


def test_orders_draws_by_pass_sort_mode():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(1))
    try:
        low = instance(1, key=0x8580 | (20 << 8) | 3)
        high = instance(2, key=0x8580 | (20 << 8) | 9)
        renderer.frame(frame_input(instances=(high, low), bands=()))
        rows = [
            np.frombuffer(draw["instance_data"], dtype="<f4").reshape(-1, 12)
            for draw in gl.draws
        ]
        assert [int(row[0, 11]) for row in rows] == [1, 2]
    finally:
        renderer.dispose()


def test_reports_zero_draws_when_model_shader_is_unusable():
    gl = RecordingGl()
    gl.attribute_locations["aInstanceWorld3"] = -1
    renderer = create_renderer(gl, pack_with(1))
    try:
        assert len(renderer.per_note_only()) == 1
        stats = renderer.frame(frame_input(instances=(instance(1),), bands=()))
        assert gl.draws == []
        assert stats.draws == 0
    finally:
        renderer.dispose()


def test_uses_index_type_packed_with_mesh():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(1))
    try:
        renderer.frame(frame_input(instances=(instance(1),), bands=()))
        assert gl.draws[0]["indexType"] == 0x1403
    finally:
        renderer.dispose()


def test_uploads_models_own_uniforms_before_drawing():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(1))
    try:
        renderer.frame(frame_input(instances=(instance(1),), bands=()))
        assert any(
            upload["name"] == "uViewProjection" and upload["kind"] == "matrix4fv"
            for upload in gl.uniform_uploads
        )
        assert any(
            upload["name"] == "uDiffuse" and upload["kind"] == "4fv"
            for upload in gl.uniform_uploads
        )
    finally:
        renderer.dispose()


def test_transposes_view_projection_on_upload():
    gl = RecordingGl()
    values = np.arange(1, 17, dtype="f4")
    renderer = _create(gl, pack_with(1), viewProjection=values)
    try:
        renderer.frame(frame_input(instances=(instance(1),), bands=()))
        uploaded = next(
            upload["value"]
            for upload in gl.uniform_uploads
            if upload["name"] == "uViewProjection" and upload["kind"] == "matrix4fv"
        )
        assert uploaded == [1, 5, 9, 13, 2, 6, 10, 14, 3, 7, 11, 15, 4, 8, 12, 16]
    finally:
        renderer.dispose()


def test_widens_3x4_view_projection_into_same_columns():
    gl = RecordingGl()
    values = np.arange(1, 13, dtype="f4")
    renderer = _create(gl, pack_with(1), viewProjection=values)
    try:
        renderer.frame(frame_input(instances=(instance(1),), bands=()))
        uploaded = next(
            upload["value"]
            for upload in gl.uniform_uploads
            if upload["name"] == "uViewProjection" and upload["kind"] == "matrix4fv"
        )
        assert uploaded == [1, 5, 9, 0, 2, 6, 10, 0, 3, 7, 11, 0, 4, 8, 12, 1]
    finally:
        renderer.dispose()


def test_draws_every_pass_again_after_rejecting_view_projection():
    gl = RecordingGl()
    pack = pack_with(1, 1)
    configuration = default_options(
        gl,
        viewProjection=np.arange(5, dtype="f4"),
        passOfMesh={
            "note/model/1|mesh/m0": 2,
            "note/model/extra0|mesh/extra0": 3,
        },
        passSortModes={2: "keyAscending", 3: "keyAscending"},
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_renderer import (  # noqa: E501
        create_note_renderer,
    )

    renderer = create_note_renderer(gl, pack, configuration)
    frame = frame_input(
        instances=(
            instance(1),
            instance(2),
            instance(3, "note/model/extra0", "mesh/extra0"),
        ),
        bands=(),
    )
    try:
        with pytest.raises(ValueError, match="twelve or sixteen"):
            renderer.frame(frame)
        configuration["viewProjection"] = np.zeros(16, dtype="f4")
        stats = renderer.frame(frame)
        assert len(gl.draws) == 2
        assert stats.instances == 3
    finally:
        renderer.dispose()


@pytest.mark.parametrize("failed_draw", [1, 2])
def test_clears_passes_and_bound_vertex_array_when_draw_throws(failed_draw):
    gl = RecordingGl()
    gl.fail_draw_at = failed_draw
    pack = pack_with(1, 1)
    renderer = _create(
        gl,
        pack,
        passOfMesh={
            "note/model/1|mesh/m0": 2,
            "note/model/extra0|mesh/extra0": 3,
        },
    )
    frame = frame_input(
        instances=(instance(1), instance(2, "note/model/extra0", "mesh/extra0")),
        bands=(),
    )
    try:
        with pytest.raises(RuntimeError, match="draw rejected"):
            renderer.frame(frame)
        assert gl.current_vao is None
        gl.fail_draw_at = None
        gl.draws.clear()
        renderer.frame(frame)
        assert len(gl.draws) == 2
    finally:
        renderer.dispose()


def test_draws_band_only_pass_again_after_missing_texture_arrives():
    gl = RecordingGl()
    textures = {}
    renderer = _create(
        gl,
        with_bands(pack_with(1)),
        texturesByName=textures,
    )
    frame = frame_input(
        instances=(),
        bands=(
            {
                "profile": "note/band/hold",
                "first": 0,
                "vertices": 3,
                "key": 0x8580,
                "scalar": 1.0,
            },
        ),
    )
    try:
        with pytest.raises(ValueError, match="not uploaded"):
            renderer.frame(frame)
        textures["band-image"] = FakeTexture("band-image")
        stats = renderer.frame(frame)
        assert len(gl.band_draws) == 1
        assert stats.draws == 1
    finally:
        renderer.dispose()


def test_releases_all_gpu_resources_when_late_band_placement_fails():
    gl = RecordingGl()
    with pytest.raises(ValueError, match="sorts by"):
        _create(
            gl,
            with_bands(pack_with(1)),
            passSortModes={2: "depthAscending"},
        )
    assert all_released(gl)
    assert gl.current_vao is None


def test_releases_band_vertex_array_when_band_metadata_rejected():
    gl = RecordingGl()
    with pytest.raises(ValueError, match="names no image"):
        _create(gl, with_bands(pack_with(1), {"texture": None}))
    assert all_released(gl)


def test_releases_every_resource_when_band_attribute_missing():
    gl = RecordingGl()
    gl.attribute_locations["aColor"] = -1
    with pytest.raises(ValueError, match="lost a vertex attribute"):
        _create(gl, with_bands(pack_with(1)))
    assert all_released(gl)


@pytest.mark.parametrize("failed_buffer", [1, 2, 3, 4])
def test_releases_successful_allocations_when_buffer_unavailable(failed_buffer):
    gl = RecordingGl()
    gl.fail_buffer_at = failed_buffer
    with pytest.raises(ValueError, match="buffer"):
        _create(gl, pack_with(1))
    assert all_released(gl)


@pytest.mark.parametrize("failed_array", [1, 2])
def test_releases_successful_allocations_when_vertex_array_unavailable(failed_array):
    gl = RecordingGl()
    gl.fail_vao_at = failed_array
    with pytest.raises(ValueError, match="vertex array"):
        _create(gl, pack_with(2))
    assert all_released(gl)


@pytest.mark.parametrize("failed_shader", [1, 2])
def test_releases_other_shader_when_shader_allocation_fails(failed_shader):
    gl = RecordingGl()
    gl.fail_shader_allocation_at = failed_shader
    with pytest.raises(RuntimeError, match="Shader allocation failed"):
        _create(gl, pack_with(1))
    assert all_released(gl)


@pytest.mark.parametrize("failed_check", [1, 2])
def test_releases_both_shaders_when_compile_check_fails(failed_check):
    gl = RecordingGl()
    gl.fail_shader_compile_at = failed_check
    with pytest.raises(RuntimeError, match="shader failed to compile"):
        _create(gl, pack_with(1))
    assert all_released(gl)


def test_releases_shaders_when_program_allocation_fails():
    gl = RecordingGl()
    gl.fail_program_at = 1
    with pytest.raises(RuntimeError, match="Program allocation failed"):
        _create(gl, pack_with(1))
    assert all_released(gl)


def test_releases_unlinked_program_and_shaders():
    gl = RecordingGl()
    gl.fail_program_link = True
    with pytest.raises(RuntimeError, match="Program failed to link"):
        _create(gl, pack_with(1))
    assert all_released(gl)


def test_disposes_successful_renderer_only_once():
    gl = RecordingGl()
    renderer = _create(gl, with_bands(pack_with(1)))
    renderer.dispose()
    renderer.dispose()
    assert all_released(gl)
    with pytest.raises(ValueError, match="disposed"):
        renderer.frame(frame_input(instances=(), bands=()))
