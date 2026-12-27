"""``notes/render/drawSubmit.test.ts`` 的 Notes band submission blocks。"""

from __future__ import annotations

import pytest
from chu_note_draw_harness import (
    BAND_SAMPLER,
    RecordingGl,
    instance,
    pack_with,
    with_bands,
    frame_input,
    create_renderer,
    add_band_profile,
)


def _band(first, vertices, key=0, profile="note/band/hold", scalar=0.5):
    return {
        "profile": profile,
        "first": first,
        "vertices": vertices,
        "key": key,
        "scalar": scalar,
    }


def test_draws_a_band_ahead_of_its_passes_notes_and_counts_it():
    gl = RecordingGl()
    renderer = create_renderer(gl, with_bands(pack_with(1)))
    try:
        stats = renderer.frame(
            frame_input(
                instances=(instance(1),),
                bands=(_band(0, 6),),
            )
        )
        assert gl.calls == ["drawArrays", "drawElementsInstanced"]
        assert [(draw["first"], draw["count"]) for draw in gl.band_draws] == [(0, 6)]
        assert (stats.draws, stats.band_vertices) == (2, 6)
    finally:
        renderer.dispose()


def test_draws_a_pass_that_holds_only_bands():
    gl = RecordingGl()
    renderer = create_renderer(gl, with_bands(pack_with(1)))
    try:
        stats = renderer.frame(frame_input(instances=(), bands=(_band(0, 6),)))
        assert len(gl.band_draws) == 1
        assert stats.draws == 1
    finally:
        renderer.dispose()


def test_draws_bands_by_ascending_key_and_equal_keys_in_arrival_order():
    gl = RecordingGl()
    renderer = create_renderer(gl, with_bands(pack_with(1)))
    try:
        renderer.frame(
            frame_input(
                instances=(),
                bands=(
                    _band(0, 6, 5),
                    _band(6, 6, 2),
                    _band(12, 6, 5),
                ),
            )
        )
        assert [draw["first"] for draw in gl.band_draws] == [6, 0, 12]
    finally:
        renderer.dispose()


def test_uploads_written_band_vertices_before_drawing_them():
    gl = RecordingGl()
    renderer = create_renderer(gl, with_bands(pack_with(1)))
    try:
        renderer.bands().commit(6)
        renderer.frame(frame_input(instances=(), bands=(_band(0, 6),)))
        assert gl.uploads[-1]["length"] == 6 * 36
        assert gl.calls[-1] == "drawArrays"
    finally:
        renderer.dispose()


def test_sets_bands_pulse_scalar_and_view_projection():
    gl = RecordingGl()
    renderer = create_renderer(gl, with_bands(pack_with(1)))
    try:
        renderer.frame(frame_input(instances=(), bands=(_band(0, 6),)))
        names = [upload["name"] for upload in gl.uniform_uploads]
        assert "uScalar1d4" in names
        assert "uViewProjection" in names
    finally:
        renderer.dispose()


def test_applies_the_bands_own_render_state():
    gl = RecordingGl()
    renderer = create_renderer(gl, with_bands(pack_with(1)))
    try:
        renderer.frame(frame_input(instances=(), bands=(_band(0, 6),)))
        assert any(
            name == "cull_face" and value == "back" for name, value in gl.state_calls
        )
    finally:
        renderer.dispose()


def test_draws_nothing_for_a_band_with_no_vertices():
    gl = RecordingGl()
    renderer = create_renderer(gl, with_bands(pack_with(1)))
    try:
        renderer.frame(frame_input(instances=(), bands=(_band(0, 0),)))
        assert gl.band_draws == []
    finally:
        renderer.dispose()


def test_rejects_a_band_the_pack_does_not_carry():
    gl = RecordingGl()
    renderer = create_renderer(gl, with_bands(pack_with(1)))
    try:
        with pytest.raises(ValueError, match="no band note/band/none"):
            renderer.frame(
                frame_input(
                    instances=(),
                    bands=(_band(0, 6, profile="note/band/none"),),
                )
            )
    finally:
        renderer.dispose()


def test_rejects_a_frame_with_more_bands_than_the_buffer_can_hold():
    gl = RecordingGl()
    renderer = create_renderer(
        gl,
        with_bands(pack_with(1)),
        bandVertexCapacity=6,
    )
    try:
        with pytest.raises(ValueError, match="3 bands, capacity 2"):
            renderer.frame(
                frame_input(
                    instances=(),
                    bands=(_band(0, 3), _band(3, 3), _band(6, 3)),
                )
            )
    finally:
        renderer.dispose()


def test_refuses_a_band_whose_state_the_pack_did_not_compile():
    gl = RecordingGl()
    with pytest.raises(ValueError, match="compiled render state"):
        create_renderer(
            gl,
            with_bands(pack_with(1), {"commands": None}),
        )
    assert all(resource.released for resource in gl.buffers_created)


def test_refuses_a_band_with_no_image():
    gl = RecordingGl()
    with pytest.raises(ValueError, match="names no image"):
        create_renderer(
            gl,
            with_bands(pack_with(1), {"texture": None}),
        )
    assert all(resource.released for resource in gl.buffers_created)


def test_interleaves_a_band_between_note_groups_of_its_pass_by_sort_key():
    gl = RecordingGl()
    renderer = create_renderer(
        gl,
        with_bands(pack_with(1), {"layer": 20}, model_layer=20),
    )
    try:
        low = instance(1, key=0x8000 | (18 << 8) | 1)
        high = instance(2, key=0x8000 | (22 << 8) | 1)
        renderer.frame(
            frame_input(
                instances=(high, low),
                bands=(_band(0, 6, 0x8000 | (20 << 8) | 3),),
            )
        )
        assert gl.calls == [
            "drawElementsInstanced",
            "drawArrays",
            "drawElementsInstanced",
        ]
    finally:
        renderer.dispose()


def test_draws_a_band_ahead_of_notes_that_share_its_key():
    gl = RecordingGl()
    renderer = create_renderer(
        gl,
        with_bands(pack_with(1), {"layer": 20}, model_layer=20),
    )
    try:
        renderer.frame(
            frame_input(
                instances=(instance(1),),
                bands=(_band(0, 6, 0x8000 | (20 << 8) | 1),),
            )
        )
        assert gl.calls == ["drawArrays", "drawElementsInstanced"]
    finally:
        renderer.dispose()


def test_draws_bands_above_every_note_after_the_last_group():
    gl = RecordingGl()
    renderer = create_renderer(
        gl,
        with_bands(pack_with(1), {"layer": 30}, model_layer=20),
    )
    try:
        renderer.frame(
            frame_input(
                instances=(instance(1),),
                bands=(_band(0, 6, 0x8000 | (30 << 8) | 1),),
            )
        )
        assert gl.calls == ["drawElementsInstanced", "drawArrays"]
    finally:
        renderer.dispose()


def test_refuses_a_band_in_a_pass_that_does_not_sort_by_key():
    gl = RecordingGl()
    with pytest.raises(ValueError, match="sorts by depthAscending"):
        create_renderer(
            gl,
            with_bands(pack_with(1)),
            passSortModes={2: "depthAscending"},
        )
    assert all(resource.released for resource in gl.buffers_created)
    assert all(resource.released for resource in gl.vertex_arrays_created)


def test_refuses_a_band_that_samples_an_image_that_was_not_uploaded():
    gl = RecordingGl()
    renderer = create_renderer(
        gl,
        with_bands(pack_with(1)),
        texturesByName={},
    )
    try:
        with pytest.raises(ValueError, match="not uploaded"):
            renderer.frame(frame_input(instances=(), bands=(_band(0, 6),)))
    finally:
        renderer.dispose()


def test_samples_band_image_through_recorded_sampler_and_releases_after_draw():
    gl = RecordingGl()
    renderer = create_renderer(gl, with_bands(pack_with(1)))
    try:
        renderer.frame(frame_input(instances=(), bands=(_band(0, 6),)))
        sampler = gl.band_draws[0]["sampler"]
        assert sampler in gl.samplers_created
        assert sampler.params == {
            0x2800: 0x2601,
            0x2801: 0x2701,
            0x2802: 0x2901,
            0x2803: 0x2901,
        }
        assert gl.sampler_bindings[0] is None
    finally:
        renderer.dispose()


@pytest.mark.parametrize(
    ("state", "wrap_s", "wrap_t", "minimum"),
    [
        (
            {
                "addressU": 2,
                "addressV": 3,
                "minFilter": 1,
                "magFilter": 1,
                "mipFilter": 0,
            },
            0x8370,
            0x812F,
            0x2600,
        ),
        (
            {"minFilter": 2, "mipFilter": 0},
            0x2901,
            0x2901,
            0x2601,
        ),
        (
            {"minFilter": 1, "mipFilter": 1},
            0x2901,
            0x2901,
            0x2700,
        ),
        (
            {"minFilter": 1, "mipFilter": 2},
            0x2901,
            0x2901,
            0x2702,
        ),
        (
            {"minFilter": 2, "mipFilter": 2},
            0x2901,
            0x2901,
            0x2703,
        ),
    ],
)
def test_maps_address_and_filter_modes_of_band_sampler_state(
    state,
    wrap_s,
    wrap_t,
    minimum,
):
    gl = RecordingGl()
    sampler_state = {**BAND_SAMPLER, **state}
    renderer = create_renderer(
        gl,
        with_bands(pack_with(1), {"sampler": sampler_state}),
    )
    try:
        renderer.frame(frame_input(instances=(), bands=(_band(0, 6),)))
        params = gl.band_draws[0]["sampler"].params
        assert params[0x2802] == wrap_s
        assert params[0x2803] == wrap_t
        assert params[0x2801] == minimum
        assert params[0x2800] == (0x2600 if state.get("magFilter") == 1 else 0x2601)
    finally:
        renderer.dispose()


@pytest.mark.parametrize(
    ("sampler", "pattern"),
    [
        (None, "records no sampler state"),
        ({**BAND_SAMPLER, "mipFilter": None}, "records no sampler state"),
        (
            {**BAND_SAMPLER, "minFilter": 3, "maxAnisotropy": 16},
            "anisotropic",
        ),
        ({**BAND_SAMPLER, "maxAnisotropy": 2}, "anisotropic"),
        ({**BAND_SAMPLER, "maxMipLevel": 1}, "mip level 1"),
        ({**BAND_SAMPLER, "addressU": 4}, "address mode 4"),
        ({**BAND_SAMPLER, "mipFilter": 3}, "filter"),
    ],
)
def test_refuses_band_sampler_state_missing_or_irreproducible(sampler, pattern):
    gl = RecordingGl()
    with pytest.raises(ValueError, match=pattern):
        create_renderer(
            gl,
            with_bands(pack_with(1), {"sampler": sampler}),
        )
    assert all(resource.released for resource in gl.buffers_created)


def test_shares_one_sampler_between_equal_bands_and_deletes_on_dispose():
    gl = RecordingGl()
    pack = add_band_profile(
        with_bands(pack_with(1)),
        "note/band/slide/4/1",
    )
    renderer = create_renderer(gl, pack)
    try:
        renderer.frame(
            frame_input(
                instances=(),
                bands=(
                    _band(0, 6),
                    _band(6, 6, profile="note/band/slide/4/1"),
                ),
            )
        )
        assert len(gl.band_draws) == 2
        assert gl.band_draws[1]["sampler"] is gl.band_draws[0]["sampler"]
    finally:
        renderer.dispose()
    assert set(gl.deleted["samplers"]) == set(gl.samplers_created)


def test_deletes_samplers_built_when_a_later_band_is_refused():
    gl = RecordingGl()
    pack = add_band_profile(
        with_bands(pack_with(1)),
        "note/band/slide/4/1",
        {"sampler": {**BAND_SAMPLER, "maxMipLevel": 1}},
    )
    with pytest.raises(ValueError, match="mip level 1"):
        create_renderer(gl, pack)
    assert len(gl.samplers_created) >= 1
    assert set(gl.deleted["samplers"]) == set(gl.samplers_created)
