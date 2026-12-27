"""``notes/render/drawSubmit.test.ts`` 的 prepared submission blocks。"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest
from chu_note_draw_harness import (
    FakeTexture,
    RecordingGl,
    instance,
    material,
    pack_with,
    with_bands,
    frame_input,
    all_released,
    replace_entry,
    default_options,
    with_uv_resource,
)


def _ordered_pack():
    pack = pack_with(2)
    model = pack.entries["note/model/1"]
    return replace_entry(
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
                    material("mesh/m0", {"pass": 0, "sortDistanceOffset": 3}),
                    material("mesh/m1", {"pass": 2, "sortDistanceOffset": 7}),
                ],
            },
        ),
    )


def _two_part(passes=(2, 2), animated=False):
    pack = pack_with(2)
    if animated:
        pack = with_uv_resource(pack)
    model = pack.entries["note/model/1"]
    uv = {"uvAnimation": {"resource": "uvc/test", "tracks": [0]}}
    return replace_entry(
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
                    material(
                        "mesh/m0",
                        {
                            "pass": passes[0],
                            "sortDistanceOffset": 3,
                            **(uv if animated else {}),
                        },
                    ),
                    material(
                        "mesh/m1",
                        {"pass": passes[1], "sortDistanceOffset": 7},
                    ),
                ],
            },
        ),
    )


def _order(epoch=None):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        NoteFrameOrder,
    )

    return NoteFrameOrder(
        camera_position=(0.0, 0.0, 0.0),
        model_depth=lambda joint, offset: float(
            np.float32(float(joint[3]) + float(offset))
        ),
        band_depth=lambda _profile: 42.0,
        gpu_epoch=(lambda: epoch[0]) if epoch is not None else None,
    )


def _part(mesh, depth, world, *, key=None, frame=None):
    if key is None:
        key = 0x8580
    item = instance(world, "note/model/1", mesh, key=key, frame=frame)
    joint = np.asarray(item.sort_joint, dtype="f4").copy()
    joint[3] = float(depth - (3 if mesh == "mesh/m0" else 7))
    return dataclasses.replace(item, sort_joint=joint)


def _scene_order(entries):
    indexed = list(enumerate(entries))
    indexed.sort(
        key=lambda pair: (
            pair[1].key,
            -pair[1].depth,
            pair[0],
        )
    )
    return [entry for _index, entry in indexed]


def _renderer(gl, pack, **over):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_renderer import (  # noqa: E501
        create_note_renderer,
    )

    return create_note_renderer(
        gl,
        pack,
        default_options(
            gl,
            passOfMesh={},
            **over,
        ),
    )


def test_prepares_one_sortable_entry_per_mesh_and_counts_actual_submissions():
    gl = RecordingGl()
    renderer = _renderer(gl, _ordered_pack())
    try:
        prepared = renderer.prepare(
            frame_input(
                instances=(
                    instance(10),
                    instance(20, "note/model/1", "mesh/m1"),
                ),
                bands=(),
            ),
            _order(),
        )
        assert gl.draws == []
        assert [
            (entry.pass_index, entry.key, entry.depth) for entry in prepared.entries
        ] == [
            (0, 0x9401, 13.0),
            (2, 0x9401, 27.0),
        ]
        assert prepared.stats.draws == 0
        second = prepared.entries[1].draw()
        first = prepared.entries[0].draw()
        assert (second.draws, second.instances) == (1, 1)
        assert (first.draws, first.instances) == (1, 1)
        assert (
            prepared.stats.draws,
            prepared.stats.instances,
            prepared.stats.band_vertices,
        ) == (2, 2, 0)
        assert [draw["instances"] for draw in gl.draws] == [1, 1]
        with pytest.raises(ValueError, match="submitted"):
            prepared.entries[0].draw()
    finally:
        renderer.dispose()


def test_part_depth_comes_from_sort_joint_not_world():
    gl = RecordingGl()
    renderer = _renderer(gl, _ordered_pack())
    try:
        item = instance(10)
        joint = np.frombuffer(
            np.asarray(item.sort_joint, dtype="f4").tobytes(),
            dtype="f4",
        ).copy()
        joint[3] = 100.0
        item = dataclasses.replace(item, sort_joint=joint)
        prepared = renderer.prepare(
            frame_input(instances=(item,), bands=()),
            _order(),
        )
        assert [entry.depth for entry in prepared.entries] == [103.0]
    finally:
        renderer.dispose()


def test_entries_share_source_within_renderer_but_not_across_renderers():
    gl = RecordingGl()
    renderer = _renderer(gl, _ordered_pack())
    other = _renderer(gl, _ordered_pack())
    try:
        items = (
            instance(10),
            instance(20, "note/model/1", "mesh/m1"),
        )
        first = renderer.prepare(
            frame_input(instances=items, bands=()),
            _order(),
        ).entries
        assert first[1].source is first[0].source
        again = renderer.prepare(
            frame_input(instances=(instance(30),), bands=()),
            _order(),
        )
        assert again.entries[0].source is first[0].source
        foreign = other.prepare(
            frame_input(instances=(instance(10),), bands=()),
            _order(),
        )
        assert foreign.entries[0].source is not first[0].source
    finally:
        renderer.dispose()
        other.dispose()


def test_entries_expire_after_next_prepare_or_dispose():
    gl = RecordingGl()
    renderer = _renderer(gl, _ordered_pack())
    first = renderer.prepare(
        frame_input(instances=(instance(1),), bands=()),
        _order(),
    )
    second = renderer.prepare(
        frame_input(instances=(instance(2),), bands=()),
        _order(),
    )
    with pytest.raises(ValueError, match="expired"):
        first.entries[0].draw()
    renderer.dispose()
    with pytest.raises(ValueError, match="disposed"):
        second.entries[0].draw()


def test_reapplies_material_state_after_foreign_draw_between_entries():
    gl = RecordingGl()
    renderer = _renderer(gl, _ordered_pack())
    try:
        prepared = renderer.prepare(
            frame_input(
                instances=(instance(1), instance(1, "note/model/1", "mesh/m1")),
                bands=(),
            ),
            _order(),
        )
        prepared.entries[0].draw()
        state_count = len(gl.state_calls)
        gl.current_vao = object()
        prepared.entries[1].draw()
        assert len(gl.state_calls) > state_count
        assert (
            gl.draws[1]["vao"] is gl.draws[0]["vao"] or gl.draws[1]["vao"] is not None
        )
        assert gl.current_vao is None
    finally:
        renderer.dispose()


def test_device_state_held_between_entries_until_gpu_epoch_moves():
    gl = RecordingGl()
    renderer = _renderer(gl, _ordered_pack())
    epoch = [5]
    try:
        prepared = renderer.prepare(
            frame_input(
                instances=(
                    instance(1),
                    instance(2),
                    instance(3),
                ),
                bands=(),
            ),
            _order(epoch),
        )
        prepared.entries[0].draw()
        after_first = len(gl.state_calls)
        assert after_first > 0
        prepared.entries[1].draw()
        assert len(gl.state_calls) == after_first
        epoch[0] = 6
        prepared.entries[2].draw()
        assert len(gl.state_calls) > after_first
    finally:
        renderer.dispose()


def test_without_gpu_epoch_each_entry_assumes_unknown_state():
    gl = RecordingGl()
    renderer = _renderer(gl, _ordered_pack())
    try:
        prepared = renderer.prepare(
            frame_input(instances=(instance(1), instance(2)), bands=()),
            _order(),
        )
        prepared.entries[0].draw()
        after_first = len(gl.state_calls)
        prepared.entries[1].draw()
        assert len(gl.state_calls) == after_first * 2
    finally:
        renderer.dispose()


def test_view_projection_and_packed_uniforms_upload_once_per_program():
    gl = RecordingGl()
    renderer = _renderer(gl, _ordered_pack())

    def matrix_uploads():
        return [
            upload
            for upload in gl.uniform_uploads
            if upload["kind"] == "matrix4fv" and upload["name"] == "uViewProjection"
        ]

    try:
        first = renderer.prepare(
            frame_input(instances=(instance(1), instance(2), instance(3)), bands=()),
            _order(),
        )
        for entry in first.entries:
            entry.draw()
        assert len(matrix_uploads()) == 1
        before = len(gl.uniform_uploads)
        second = renderer.prepare(
            frame_input(instances=(instance(1), instance(2), instance(3)), bands=()),
            _order(),
        )
        for entry in second.entries:
            entry.draw()
        assert len(matrix_uploads()) == 2
        assert len(gl.uniform_uploads) - before < before
    finally:
        renderer.dispose()


@pytest.mark.parametrize("time_draws", [False, True])
def test_reads_clock_for_prepared_draw_only_when_requested(
    time_draws,
    monkeypatch,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        note_renderer as module,
    )

    gl = RecordingGl()
    calls = []

    def clock():
        calls.append(1)
        return 10.0 + len(calls) * 0.5

    monkeypatch.setattr(module.time, "perf_counter", clock)
    renderer = _renderer(gl, _ordered_pack(), timeDraws=time_draws)
    try:
        prepared = renderer.prepare(
            frame_input(instances=(instance(1),), bands=()),
            _order(),
        )
        calls.clear()
        result = prepared.entries[0].draw()
        assert bool(calls) is time_draws
        if time_draws:
            assert result.cpu_ms > 0
        else:
            assert result.cpu_ms == 0
    finally:
        renderer.dispose()


def _run(pack, instances, **over):
    gl = RecordingGl()
    renderer = _renderer(gl, pack, **over)
    prepared = renderer.prepare(
        frame_input(instances=tuple(instances), bands=()),
        _order(),
    )
    results = [entry.draw() for entry in _scene_order(prepared.entries)]
    return gl, prepared, results, renderer


def test_submits_entries_sharing_sort_position_and_mesh_as_one_draw():
    gl, prepared, results, renderer = _run(
        _two_part(),
        (
            _part("mesh/m1", 17, 1),
            _part("mesh/m1", 17, 2),
            _part("mesh/m1", 17, 3),
        ),
    )
    try:
        assert len(prepared.entries) == 3
        assert [(result.draws, result.instances) for result in results] == [
            (1, 3),
            (0, 0),
            (0, 0),
        ]
        assert [draw["instances"] for draw in gl.draws] == [3]
        assert len(gl.uploads) == 1
        assert gl.uploads[0]["length"] == 3 * 48
        assert prepared.stats.draws == 1
        assert prepared.stats.instances == 3
    finally:
        renderer.dispose()


def test_writes_merged_instances_in_arrival_order():
    gl, _prepared, _results, renderer = _run(
        _two_part(),
        (
            _part("mesh/m1", 17, 5),
            _part("mesh/m1", 17, 6),
            _part("mesh/m1", 17, 7),
        ),
    )
    try:
        rows = np.frombuffer(gl.draws[0]["instance_data"], dtype="<f4").reshape(-1, 12)
        assert rows[:, 9].tolist() == [5.0, 6.0, 7.0]
    finally:
        renderer.dispose()


def test_merges_instance_major_parts_after_sort_separates_meshes():
    gl, _prepared, results, renderer = _run(
        _two_part(),
        (
            _part("mesh/m0", 3, 1),
            _part("mesh/m1", 7, 1),
            _part("mesh/m0", 3, 2),
            _part("mesh/m1", 7, 2),
        ),
    )
    try:
        assert [draw["instances"] for draw in gl.draws] == [2, 2]
        assert sum(result.draws for result in results) == 2
    finally:
        renderer.dispose()


def test_first_submitted_merged_entry_draws_run():
    gl = RecordingGl()
    renderer = _renderer(gl, _two_part())
    try:
        prepared = renderer.prepare(
            frame_input(
                instances=(
                    _part("mesh/m1", 17, 1),
                    _part("mesh/m1", 17, 2),
                ),
                bands=(),
            ),
            _order(),
        )
        first = prepared.entries[1].draw()
        covered = prepared.entries[0].draw()
        assert (first.draws, first.instances) == (1, 2)
        assert (covered.draws, covered.instances) == (0, 0)
        with pytest.raises(ValueError, match="submitted"):
            prepared.entries[0].draw()
    finally:
        renderer.dispose()


def test_does_not_merge_entries_with_different_keys():
    gl, _prepared, _results, renderer = _run(
        _two_part(),
        (
            _part("mesh/m1", 17, 1),
            _part("mesh/m1", 17, 2, key=0x8580 | (21 << 8)),
        ),
    )
    try:
        assert [draw["instances"] for draw in gl.draws] == [1, 1]
    finally:
        renderer.dispose()


def test_does_not_merge_entries_at_different_depths():
    gl, _prepared, _results, renderer = _run(
        _two_part(),
        (
            _part("mesh/m1", 17, 1),
            _part("mesh/m1", 18, 2),
        ),
    )
    try:
        assert [draw["instances"] for draw in gl.draws] == [1, 1]
    finally:
        renderer.dispose()


def test_does_not_merge_across_other_mesh_at_same_sort_position():
    gl, _prepared, _results, renderer = _run(
        _two_part(),
        (
            _part("mesh/m0", 10, 1),
            _part("mesh/m1", 10, 1),
            _part("mesh/m0", 10, 2),
        ),
    )
    try:
        assert [draw["instances"] for draw in gl.draws] == [1, 1, 1]
    finally:
        renderer.dispose()


def test_leaves_pass_without_declared_sort_mode_unmerged():
    gl, _prepared, _results, renderer = _run(
        _two_part((0, 2)),
        (
            _part("mesh/m0", 10, 1),
            _part("mesh/m0", 10, 2),
        ),
        passSortModes={2: "keyAscending"},
    )
    try:
        assert [draw["instances"] for draw in gl.draws] == [1, 1]
    finally:
        renderer.dispose()


def test_merges_across_keys_in_depth_only_pass():
    gl, _prepared, _results, renderer = _run(
        _two_part((0, 2)),
        (
            _part("mesh/m0", 10, 1),
            _part("mesh/m0", 10, 2, key=0x8580 | (21 << 8)),
        ),
        passSortModes={0: "depthDescending", 2: "keyAscending"},
    )
    try:
        assert [draw["instances"] for draw in gl.draws] == [2]
    finally:
        renderer.dispose()


def test_does_not_merge_same_depth_other_mesh_in_depth_only_pass():
    gl, _prepared, _results, renderer = _run(
        _two_part((0, 0)),
        (
            _part("mesh/m0", 10, 1),
            _part("mesh/m1", 10, 1),
            _part("mesh/m0", 10, 2),
        ),
        passSortModes={0: "depthDescending"},
    )
    try:
        assert [draw["instances"] for draw in gl.draws] == [1, 1, 1]
    finally:
        renderer.dispose()


def test_merges_only_instances_sampling_same_animation_frame():
    same = _run(
        _two_part(animated=True),
        (
            _part("mesh/m0", 3, 1, frame=0),
            _part("mesh/m0", 3, 2, frame=0),
            _part("mesh/m0", 3, 3, frame=4),
        ),
    )
    try:
        assert [draw["instances"] for draw in same[0].draws] == [2, 1]
    finally:
        same[3].dispose()
    alternating = _run(
        _two_part(animated=True),
        (
            _part("mesh/m0", 3, 1, frame=0),
            _part("mesh/m0", 3, 2, frame=4),
            _part("mesh/m0", 3, 3, frame=0),
        ),
    )
    try:
        assert [draw["instances"] for draw in alternating[0].draws] == [1, 1, 1]
    finally:
        alternating[3].dispose()


def test_rejects_missing_ordering_metadata_and_missing_models_without_partial_draws():
    gl = RecordingGl()
    renderer = _renderer(gl, pack_with(1))
    try:
        with pytest.raises(ValueError, match="sort distance"):
            renderer.prepare(
                frame_input(instances=(instance(1),), bands=()),
                _order(),
            )
        with pytest.raises(ValueError, match="model"):
            renderer.prepare(
                frame_input(instances=(instance(1, "note/model/absent"),), bands=()),
                _order(),
            )
        assert gl.draws == []
    finally:
        renderer.dispose()


def test_required_model_rejected_before_ready_renderer():
    gl = RecordingGl()
    with pytest.raises(
        ValueError,
        match=r"(?i)required model.*absent",
    ):
        _renderer(gl, pack_with(1), requiredModels=("note/model/absent",))
    assert len(gl.deleted["programs"]) > 0
    assert all_released(gl)


def test_empty_prepared_band_is_not_counted_as_submitted_draw():
    gl = RecordingGl()
    renderer = _renderer(
        gl,
        with_bands(pack_with(1)),
        texturesByName={"band-image": FakeTexture("band-image")},
    )
    try:
        prepared = renderer.prepare(
            frame_input(
                instances=(),
                bands=(
                    {
                        "profile": "note/band/hold",
                        "first": 0,
                        "vertices": 0,
                        "key": 1,
                        "scalar": 1.0,
                    },
                ),
            ),
            _order(),
        )
        assert prepared.entries == ()
        assert prepared.stats.draws == 0
    finally:
        renderer.dispose()
