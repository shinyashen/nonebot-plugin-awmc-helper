"""``notes/render/drawSubmit.test.ts`` 的 scrolling/sampler material blocks。"""

from __future__ import annotations

import pytest
from chu_note_draw_harness import (
    MODEL_SAMPLER,
    RecordingGl,
    instance,
    material,
    pack_with,
    frame_input,
    replace_entry,
    scrolling_pack,
    create_renderer,
    with_uv_resource,
)


def _required(gl, pack, **over):
    return create_renderer(
        gl,
        pack,
        requiredModels=("note/model/1",),
        **over,
    )


def test_refuses_required_scrolling_material_without_uv_binding_or_transform():
    gl = RecordingGl()
    with pytest.raises(ValueError, match=r"note/model/1.*mesh/m0.*UV"):
        _required(gl, scrolling_pack())


def test_draws_scrolling_material_with_packed_transform():
    gl = RecordingGl()
    renderer = _required(
        gl,
        scrolling_pack(
            {
                "uniforms": {
                    "uDiffuse": {"type": "vec4", "value": [1, 1, 1, 1]},
                    "uUvOffsetScale": {
                        "type": "vec4",
                        "value": [0, 0, 1, 1],
                    },
                },
            }
        ),
    )
    try:
        renderer.frame(frame_input(instances=(instance(1),), bands=()))
        assert [draw["instances"] for draw in gl.draws] == [1]
        uploads = [
            upload["value"]
            for upload in gl.uniform_uploads
            if upload["name"] == "uUvOffsetScale"
        ]
        assert uploads == [[0.0, 0.0, 1.0, 1.0]]
    finally:
        renderer.dispose()


def test_refuses_required_instance_colour_transform_without_uv_animation():
    gl = RecordingGl()
    with pytest.raises(ValueError, match=r"note.model.1.*instance colour"):
        _required(
            gl,
            scrolling_pack(
                {
                    "instanceUvBytes": True,
                    "uniforms": {
                        "uUvOffsetScale": {
                            "type": "vec4",
                            "value": [0, 0, 1, 1],
                        },
                    },
                }
            ),
        )
    with pytest.raises(ValueError, match=r"note.model.1.*instance colour"):
        _required(
            gl,
            with_uv_resource(
                scrolling_pack(
                    {
                        "uvAnimation": {
                            "resource": "uvc/test",
                            "tracks": [0],
                        },
                        "instanceUvBytes": 1,
                    }
                )
            ),
        )


def test_draws_scrolling_material_with_uv_animation_binding():
    gl = RecordingGl()
    renderer = _required(
        gl,
        with_uv_resource(
            scrolling_pack(
                {
                    "uvAnimation": {
                        "resource": "uvc/test",
                        "tracks": [0],
                    }
                }
            )
        ),
    )
    try:
        renderer.frame(
            frame_input(
                instances=(instance(1),),
                bands=(),
                animation_frame=0,
            )
        )
        assert [draw["instances"] for draw in gl.draws] == [1]
    finally:
        renderer.dispose()


def test_material_slot_samples_through_recorded_sampler_and_releases_binding():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(1))
    try:
        renderer.frame(frame_input(instances=(instance(1),), bands=()))
        assert len(gl.samplers_created) == 1
        sampler = gl.draws[0]["sampler"]
        assert sampler is gl.samplers_created[0]
        assert sampler.params == {
            0x2800: 0x2601,
            0x2801: 0x2703,
            0x2802: 0x2901,
            0x2803: 0x2901,
        }
        assert gl.sampler_bindings[0] is None
    finally:
        renderer.dispose()


def test_shares_one_sampler_between_equal_materials_and_deletes_on_dispose():
    gl = RecordingGl()
    renderer = create_renderer(gl, pack_with(1, 1))
    assert len(gl.samplers_created) == 1
    renderer.dispose()
    assert gl.deleted["samplers"] == gl.samplers_created


def test_gives_each_material_own_sampler_when_recorded_states_differ():
    gl = RecordingGl()
    pack = pack_with(1, 1)
    extra = pack.entries["note/model/extra0"]
    changed = replace_entry(
        pack,
        extra.name,
        type(extra)(
            extra.name,
            extra.kind,
            extra.offset,
            extra.length,
            {
                **extra.meta,
                "materials": [
                    material(
                        "mesh/extra0",
                        {"samplers": [{**MODEL_SAMPLER, "addressU": 3}]},
                    )
                ],
            },
        ),
    )
    renderer = create_renderer(gl, changed)
    try:
        assert [sampler.params[0x2802] for sampler in gl.samplers_created] == [
            0x2901,
            0x812F,
        ]
    finally:
        renderer.dispose()


@pytest.mark.parametrize("samplers", [None, []])
def test_refuses_required_sampled_material_recording_no_sampler_state(samplers):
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
                "materials": [material("mesh/m0", {"samplers": samplers})],
            },
        ),
    )
    with pytest.raises(
        ValueError,
        match="note/model/1 part 0 records no sampler state",
    ):
        _required(gl, changed)


def test_refuses_required_material_sampler_that_cannot_be_reproduced():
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
                "materials": [
                    material(
                        "mesh/m0",
                        {
                            "samplers": [
                                {
                                    **MODEL_SAMPLER,
                                    "minFilter": 3,
                                    "maxAnisotropy": 16,
                                }
                            ]
                        },
                    )
                ],
            },
        ),
    )
    with pytest.raises(
        ValueError,
        match="note/model/1 part 0 slot 0 samples anisotropically",
    ):
        _required(gl, changed)
    assert gl.deleted["samplers"] == gl.samplers_created


def test_records_no_sampler_for_material_sampling_no_image():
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
                "materials": [material("mesh/m0", {"textures": [], "samplers": []})],
            },
        ),
    )
    renderer = create_renderer(gl, changed)
    try:
        renderer.frame(frame_input(instances=(instance(1),), bands=()))
        assert gl.samplers_created == []
        assert len(gl.draws) == 1
    finally:
        renderer.dispose()
