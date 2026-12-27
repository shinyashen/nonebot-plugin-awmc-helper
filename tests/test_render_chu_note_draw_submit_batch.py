"""``notes/render/drawSubmit.test.ts`` 的实例分组合批 blocks。"""

from __future__ import annotations

import numpy as np
import pytest
from chu_note_draw_harness import (
    RecordingGl,
    instance,
    material,
    pack_with,
    frame_input,
    replace_entry,
    create_renderer,
)


def _worlds(draw: dict) -> list[float]:
    payload = draw["instance_data"]
    if not payload:
        return []
    rows = np.frombuffer(payload, dtype="<f4").reshape(-1, 12)
    return [float(row[11]) for row in rows]


def test_draws_a_whole_group_of_one_model_in_a_single_instanced_call():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(1))
    try:
        stats = renderer.frame(
            frame_input(
                instances=(instance(1), instance(2), instance(3)),
                bands=(),
            )
        )
        assert len(gl.draws) == 1
        assert gl.draws[0]["instances"] == 3
        assert gl.draws[0]["indexCount"] == 3
        assert (stats.draws, stats.instances) == (1, 3)
    finally:
        renderer.dispose()


def test_splits_a_draw_when_the_material_changes_inside_one_group():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(1, 1))
    try:
        stats = renderer.frame(
            frame_input(
                instances=(
                    instance(1, "note/model/1", "mesh/m0"),
                    instance(2, "note/model/extra0", "mesh/extra0"),
                    instance(3, "note/model/1", "mesh/m0"),
                ),
                bands=(),
            )
        )
        assert len(gl.draws) == 3
        assert stats.draws == 3
        assert stats.instances == 3
        assert [draw["instances"] for draw in gl.draws] == [1, 1, 1]
    finally:
        renderer.dispose()


def test_batches_consecutive_instances_of_one_mesh_into_a_single_draw():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(2))
    try:
        renderer.frame(
            frame_input(
                instances=(
                    instance(2, "note/model/1", "mesh/m0"),
                    instance(2, "note/model/1", "mesh/m0"),
                    instance(1, "note/model/1", "mesh/m1"),
                    instance(1, "note/model/1", "mesh/m1"),
                ),
                bands=(),
            )
        )
        assert [draw["instances"] for draw in gl.draws] == [2, 2]
    finally:
        renderer.dispose()


def test_reports_draw_call_count_not_group_count():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(1))
    try:
        stats = renderer.frame(
            frame_input(
                instances=tuple(instance(value) for value in (1, 2, 3, 4)),
                bands=(),
            )
        )
        assert len(gl.draws) == stats.draws
    finally:
        renderer.dispose()


def test_draws_each_instances_own_mesh_not_every_mesh_the_model_references():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(3))
    try:
        stats = renderer.frame(
            frame_input(
                instances=(
                    instance(1, "note/model/1", "mesh/m0"),
                    instance(1, "note/model/1", "mesh/m1"),
                    instance(1, "note/model/1", "mesh/m2"),
                ),
                bands=(),
            )
        )
        assert len(gl.draws) == 3
        assert stats.draws == 3
        assert len({draw["vao"] for draw in gl.draws}) == 3
        assert [draw["instances"] for draw in gl.draws] == [1, 1, 1]
    finally:
        renderer.dispose()


def test_rebatches_one_sort_position_so_each_mesh_is_drawn_once():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(3))
    try:
        parts = ("mesh/m0", "mesh/m1", "mesh/m2")
        renderer.frame(
            frame_input(
                instances=tuple(
                    instance(7, "note/model/1", parts[index])
                    for index in (0, 1, 2, 0, 1, 2)
                ),
                bands=(),
            )
        )
        assert len(gl.draws) == 3
        assert [draw["instances"] for draw in gl.draws] == [2, 2, 2]
    finally:
        renderer.dispose()


def test_leaves_a_span_alone_when_its_mesh_pattern_is_ragged():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(3))
    try:
        renderer.frame(
            frame_input(
                instances=(
                    instance(7, "note/model/1", "mesh/m0"),
                    instance(7, "note/model/1", "mesh/m1"),
                    instance(7, "note/model/1", "mesh/m2"),
                    instance(7, "note/model/1", "mesh/m0"),
                ),
                bands=(),
            )
        )
        assert len(gl.draws) == 4
    finally:
        renderer.dispose()


def test_does_not_rebatch_across_two_depths():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(2))
    try:
        renderer.frame(
            frame_input(
                instances=(
                    instance(9, "note/model/1", "mesh/m0"),
                    instance(9, "note/model/1", "mesh/m1"),
                    instance(3, "note/model/1", "mesh/m0"),
                    instance(3, "note/model/1", "mesh/m1"),
                ),
                bands=(),
            )
        )
        assert len(gl.draws) == 4
    finally:
        renderer.dispose()


def test_rejects_an_instance_naming_a_mesh_its_model_does_not_carry():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(1))
    try:
        with pytest.raises(ValueError, match="no mesh named mesh/absent"):
            renderer.frame(
                frame_input(
                    instances=(instance(1, "note/model/1", "mesh/absent"),),
                    bands=(),
                )
            )
    finally:
        renderer.dispose()


def test_rejects_a_model_that_lists_the_same_mesh_twice():
    gl = RecordingGl()
    pack = pack_with(1)
    model = pack.entries["note/model/1"]
    changed = replace_entry(
        pack,
        model.name,
        type(model)(
            model.name,
            model.kind,
            model.offset,
            model.length,
            {
                **model.meta,
                "meshes": [*model.meta["meshes"], model.meta["meshes"][0]],
                "materials": [
                    *model.meta["materials"],
                    model.meta["materials"][0],
                ],
            },
        ),
    )
    with pytest.raises(ValueError, match="more than once"):
        create_renderer(gl, changed)
    assert all(buffer.released for buffer in gl.buffers_created)


def test_takes_pass_from_the_mesh_material_so_one_model_spans_two_passes():
    gl = RecordingGl()
    pack = pack_with(2)
    model = pack.entries["note/model/1"]
    changed = replace_entry(
        pack,
        model.name,
        type(model)(
            model.name,
            model.kind,
            model.offset,
            model.length,
            {
                **model.meta,
                "materials": [
                    material("mesh/m0", {"pass": 0}),
                    material("mesh/m1", {"pass": 2, "program": "test"}),
                ],
            },
        ),
    )
    renderer = create_renderer(
        gl,
        changed,
        passOfMesh={},
        passSortModes={0: "depthAscending", 2: "keyAscending"},
    )
    try:
        renderer.frame(
            frame_input(
                instances=(
                    instance(5, "note/model/1", "mesh/m0"),
                    instance(1, "note/model/1", "mesh/m1"),
                ),
                bands=(),
            )
        )
        assert len(gl.draws) == 2
        assert [_worlds(draw) for draw in gl.draws] == [[5.0], [1.0]]
    finally:
        renderer.dispose()


def test_selects_the_program_the_model_entry_names():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(1))
    try:
        renderer.frame(frame_input(instances=(instance(1),), bands=()))
        assert len(gl.programs_created) == 1
        assert gl.draws[0]["program"] is gl.programs_created[0]
    finally:
        renderer.dispose()


def test_uploads_each_draws_instances_from_its_own_base():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(1, 1))
    try:
        renderer.frame(
            frame_input(
                instances=(
                    instance(1, "note/model/1", "mesh/m0"),
                    instance(2, "note/model/1", "mesh/m0"),
                    instance(3, "note/model/extra0", "mesh/extra0"),
                ),
                bands=(),
            )
        )
        assert [draw["instanceData"] for draw in gl.draws] == [0, 1]
        assert [draw["instances"] for draw in gl.draws] == [1, 2]
        assert [_worlds(draw) for draw in gl.draws] == [[3.0], [2.0, 1.0]]
    finally:
        renderer.dispose()


def test_skips_a_model_whose_shader_could_not_be_instantiated():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(1))
    try:
        stats = renderer.frame(
            frame_input(
                instances=(instance(1, "note/model/does-not-exist"),),
                bands=(),
            )
        )
        assert gl.draws == []
        assert stats.instances == 0
    finally:
        renderer.dispose()
