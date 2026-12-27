"""NoteLayer 实例到既有 Note GL binding 的纯适配契约。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np


def _material(*, uv=None, pass_index=2):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_material import (  # noqa: E501
        NoteSampler,
        NoteMaterial,
    )

    return NoteMaterial(
        model="note/model/66",
        mesh="mesh/a",
        program="program/test",
        pass_index=pass_index,
        sort_distance_offset=0.5,
        units=(0,),
        texture_names=("tex/test",),
        samplers=(
            NoteSampler(
                address_u=1,
                address_v=1,
                min_filter=1,
                mag_filter=1,
                mip_filter=0,
                max_mip_level=0,
                max_anisotropy=1,
            ),
        ),
        uniforms={},
        commands=((0, 0),),
        uv=uv,
        order=3,
    )


def _instance(frame=None):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.evaluate import (
        EvaluatedInstance,
    )

    return EvaluatedInstance(
        record=4,
        key=0x9401,
        depth=-12.0,
        model="note/model/66",
        mesh="mesh/a",
        world=np.arange(12, dtype="f4"),
        sort_joint=np.eye(3, 4, dtype="f4").reshape(-1),
        frame=frame,
    )


def test_adapter_converts_instance_and_generates_existing_gl_binding():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        FrameInput,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_binding_adapter import (  # noqa: E501
        bind_frame,
        runtime_instance_for,
    )

    material = _material()
    packet = runtime_instance_for(_instance(), material, None)
    assert packet.pass_index == 2
    assert packet.sort_distance_offset == 0.5
    assert packet.material_order == 3
    assert packet.world == tuple(float(value) for value in range(12))
    bindings = bind_frame(
        FrameInput(instances=(_instance(),)),
        lambda model, mesh: material,
    )
    assert len(bindings) == 1
    binding = bindings[0]
    assert binding.record == 4
    assert binding.model == "note/model/66"
    assert binding.mesh == "mesh/a"
    assert binding.note_pass == 2
    assert binding.scene_pass == 16
    assert binding.key == 0x9401
    assert binding.depth == -12.0


def test_adapter_frame_selection_prefers_own_model_and_shared_clock():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_layer import (
        FrameInput,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_binding_adapter import (  # noqa: E501
        selected_frame,
    )

    uv = SimpleNamespace(clocked=False)
    material = _material(uv=uv)
    frame_input = FrameInput(
        instances=(),
        animation_frame=7.5,
    )
    assert selected_frame(_instance(frame=3.25), material, frame_input) == 3.25
    assert selected_frame(_instance(), material, frame_input) == 7.5
    by_model = FrameInput(
        instances=(),
        animation_frame=7.5,
        animation_frame_of=lambda model: 2.25,
    )
    assert selected_frame(_instance(), material, by_model) == 2.25
    clocked = _material(uv=SimpleNamespace(clocked=True))
    no_shared = FrameInput(
        instances=(),
        animation_frame=7.5,
    )
    assert selected_frame(_instance(), clocked, no_shared) is None
    assert selected_frame(_instance(), clocked, by_model) == 2.25
