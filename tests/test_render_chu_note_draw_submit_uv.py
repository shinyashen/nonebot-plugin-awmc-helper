"""``notes/render/drawSubmit.test.ts`` 的 UV 动画帧 blocks。"""

from __future__ import annotations

import math

import pytest
from chu_note_draw_harness import (
    RecordingGl,
    instance,
    animated_pack,
    default_options,
)


def FrameInput(**kwargs):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        FrameInput as value,
    )

    return value(**kwargs)


def create_note_renderer(gl, pack, options):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        note_renderer,
    )

    return note_renderer.create_note_renderer(gl, pack, options)


def _uv_uploads(gl: RecordingGl) -> list[list[float]]:
    return [
        upload["value"]
        for upload in gl.uniform_uploads
        if upload["name"] == "uUvOffsetScale"
    ]


def test_samples_and_uploads_animated_uv_before_every_draw_including_backward_seeks():
    gl = RecordingGl()
    renderer = create_note_renderer(
        gl,
        animated_pack(),
        default_options(gl),
    )
    try:
        for animation_frame in (0, 4, 0):
            renderer.frame(
                FrameInput(
                    instances=(instance(1), instance(2)),
                    animation_frame=animation_frame,
                )
            )
        assert [draw["instances"] for draw in gl.draws] == [2, 2, 2]
        values = _uv_uploads(gl)
        assert values[0] == pytest.approx([-0.0, 2, 1, 1])
        assert values[1] == pytest.approx([-0.0, 3.75, 1, 1])
        assert values[2] == pytest.approx([-0.0, 2, 1, 1])
    finally:
        renderer.dispose()


def test_rejects_missing_animation_phases_without_poisoning_the_next_frame():
    gl = RecordingGl()
    renderer = create_note_renderer(
        gl,
        animated_pack(),
        default_options(gl),
    )
    try:
        with pytest.raises(ValueError, match="animation frame"):
            renderer.frame(FrameInput(instances=(instance(1),)))
        with pytest.raises(ValueError, match="frame"):
            renderer.frame(FrameInput(instances=(instance(1),), animation_frame=9))
        renderer.frame(FrameInput(instances=(instance(1),), animation_frame=4))
        assert [draw["instances"] for draw in gl.draws] == [1]
    finally:
        renderer.dispose()


def test_draws_each_run_of_equal_frames_with_that_frames_transform():
    gl = RecordingGl()
    renderer = create_note_renderer(
        gl,
        animated_pack(),
        default_options(gl),
    )
    try:
        renderer.frame(
            FrameInput(
                instances=(
                    instance(1, frame=0),
                    instance(2, frame=0),
                    instance(3, frame=4),
                )
            )
        )
        assert [draw["instances"] for draw in gl.draws] == [1, 2]
        values = _uv_uploads(gl)
        assert values[0] == pytest.approx([-0.0, 3.75, 1, 1])
        assert values[1] == pytest.approx([-0.0, 2, 1, 1])
    finally:
        renderer.dispose()


def test_never_merges_instances_across_a_frame_change_inside_a_group():
    gl = RecordingGl()
    renderer = create_note_renderer(
        gl,
        animated_pack(),
        default_options(gl),
    )
    try:
        renderer.frame(
            FrameInput(
                instances=(
                    instance(1, frame=0),
                    instance(2, frame=4),
                    instance(3, frame=0),
                )
            )
        )
        assert [draw["instances"] for draw in gl.draws] == [1, 1, 1]
        values = _uv_uploads(gl)
        assert values[0] == pytest.approx([-0.0, 2, 1, 1])
        assert values[1] == pytest.approx([-0.0, 3.75, 1, 1])
        assert values[2] == pytest.approx([-0.0, 2, 1, 1])
    finally:
        renderer.dispose()


def test_takes_shared_frame_for_an_instance_that_names_none_and_prefers_own():
    gl = RecordingGl()
    renderer = create_note_renderer(
        gl,
        animated_pack(),
        default_options(gl),
    )
    try:
        renderer.frame(
            FrameInput(
                instances=(instance(1), instance(2, frame=4)),
                animation_frame=0,
            )
        )
        assert [draw["instances"] for draw in gl.draws] == [1, 1]
        values = _uv_uploads(gl)
        assert values[0] == pytest.approx([-0.0, 3.75, 1, 1])
        assert values[1] == pytest.approx([-0.0, 2, 1, 1])
    finally:
        renderer.dispose()


def test_rejects_animated_instance_with_no_frame_and_recovers_next_frame():
    gl = RecordingGl()
    renderer = create_note_renderer(
        gl,
        animated_pack(),
        default_options(gl),
    )
    try:
        with pytest.raises(ValueError, match="animation frame"):
            renderer.frame(FrameInput(instances=(instance(1, frame=0), instance(2))))
        with pytest.raises(ValueError, match="frame"):
            renderer.frame(FrameInput(instances=(instance(1, frame=9),)))
        renderer.frame(FrameInput(instances=(instance(1, frame=4),)))
        assert [draw["instances"] for draw in gl.draws] == [1]
    finally:
        renderer.dispose()


def test_resolves_instance_frame_by_model_between_own_and_shared():
    gl = RecordingGl()
    renderer = create_note_renderer(
        gl,
        animated_pack(),
        default_options(gl),
    )
    asked: list[str] = []

    def frame_of(model: str) -> float | None:
        asked.append(model)
        return 4 if model == "note/model/1" else None

    try:
        renderer.frame(
            FrameInput(
                instances=(instance(1), instance(2, frame=0)),
                animation_frame_of=frame_of,
                animation_frame=0,
            )
        )
        assert [draw["instances"] for draw in gl.draws] == [1, 1]
        values = _uv_uploads(gl)
        assert values[0] == pytest.approx([-0.0, 2, 1, 1])
        assert values[1] == pytest.approx([-0.0, 3.75, 1, 1])
        assert set(asked) == {"note/model/1"}
        gl.uniform_uploads.clear()
        renderer.frame(
            FrameInput(
                instances=(instance(1), instance(2)),
                animation_frame_of=lambda _model: None,
                animation_frame=0,
            )
        )
        assert _uv_uploads(gl) == [pytest.approx([-0.0, 2, 1, 1])]
        with pytest.raises(ValueError, match="animation frame"):
            renderer.frame(
                FrameInput(
                    instances=(instance(1),),
                    animation_frame_of=lambda _model: None,
                )
            )
        with pytest.raises(ValueError, match="frame"):
            renderer.frame(
                FrameInput(
                    instances=(instance(1),),
                    animation_frame_of=lambda _model: math.nan,
                )
            )
    finally:
        renderer.dispose()


def test_does_not_consult_resolver_for_nonanimated_material():
    gl = RecordingGl()
    renderer = create_note_renderer(
        gl,
        animated_pack(with_animation=False),
        default_options(gl),
    )
    asked = 0

    def frame_of(_model: str) -> float:
        nonlocal asked
        asked += 1
        return 4

    try:
        renderer.frame(
            FrameInput(
                instances=(instance(1), instance(2)),
                animation_frame_of=frame_of,
            )
        )
        assert asked == 0
        assert [draw["instances"] for draw in gl.draws] == [2]
    finally:
        renderer.dispose()


def test_never_gives_clock_bound_material_the_shared_frame():
    gl = RecordingGl()
    renderer = create_note_renderer(
        gl,
        animated_pack(loop=True),
        default_options(gl),
    )
    try:
        with pytest.raises(ValueError, match="animation frame"):
            renderer.frame(FrameInput(instances=(instance(1),), animation_frame=0))
        with pytest.raises(ValueError, match="animation frame"):
            renderer.frame(
                FrameInput(
                    instances=(instance(1),),
                    animation_frame=0,
                    animation_frame_of=lambda _model: None,
                )
            )
        renderer.frame(
            FrameInput(
                instances=(instance(1), instance(2, frame=0)),
                animation_frame=0,
                animation_frame_of=lambda _model: 4,
            )
        )
        assert [draw["instances"] for draw in gl.draws] == [1, 1]
        values = _uv_uploads(gl)
        assert values[0] == pytest.approx([-0.0, 2, 1, 1])
        assert values[1] == pytest.approx([-0.0, 3.75, 1, 1])
    finally:
        renderer.dispose()


@pytest.mark.parametrize("loop", [False, 1, "yes"])
def test_refuses_clock_binding_that_does_not_loop(loop):
    gl = RecordingGl()
    with pytest.raises(ValueError, match="clock"):
        create_note_renderer(
            gl,
            animated_pack(loop=loop),
            default_options(gl),
        )


def test_rejects_nonfinite_frame_instead_of_looping_and_recovers():
    gl = RecordingGl()
    renderer = create_note_renderer(
        gl,
        animated_pack(),
        default_options(gl),
    )
    try:
        for bad in (math.nan, math.inf, -1):
            with pytest.raises(ValueError, match="frame"):
                renderer.frame(FrameInput(instances=(instance(1, frame=bad),)))
        renderer.frame(FrameInput(instances=(instance(1, frame=4),)))
        assert gl.draws[-1]["instances"] == 1
    finally:
        renderer.dispose()


def test_ignores_frames_on_nonanimated_material():
    gl = RecordingGl()
    renderer = create_note_renderer(
        gl,
        animated_pack(with_animation=False),
        default_options(gl),
    )
    try:
        renderer.frame(
            FrameInput(
                instances=(
                    instance(1, frame=0),
                    instance(2, frame=4),
                    instance(3),
                )
            )
        )
        assert [draw["instances"] for draw in gl.draws] == [3]
        assert _uv_uploads(gl) == []
    finally:
        renderer.dispose()
