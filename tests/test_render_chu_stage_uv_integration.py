# ruff: noqa: E501
"""Stage ``model/uvAnimation.ts`` 与节点/模型资源状态组合合同。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np


def _uv_animation(values=(0.25, 0.5, 1.0, 1.0)):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.uv_animation import (
        UvTrack,
        UvAnimation,
    )

    return UvAnimation(
        1,
        (
            UvTrack(
                "image",
                "UV0",
                "material",
                1,
                values,
                (None, None, None, None),
            ),
        ),
    )


def _node(model, *, node_type=6001001, flags=0):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_graph import (
        StageElementRecord,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_elements import (
        TextureElement,
        AnimationElement,
    )

    graph = SimpleNamespace(
        u32=lambda _offset: flags,
        pointer=lambda _offset: None,
    )
    scene = SimpleNamespace(
        graph=graph,
        options=SimpleNamespace(
            model=lambda ordinal: model[ordinal] if ordinal < len(model) else None,
            animation=lambda _ordinal: b"animation",
        ),
        class_state={},
    )
    node = SimpleNamespace(
        scene=scene,
        record=SimpleNamespace(
            type=node_type, settings=0 if node_type == 6001010 else None
        ),
        elements=[],
    )
    texture = TextureElement(StageElementRecord(0x20, 300), node)
    texture.slots = np.zeros(28, dtype=np.float32)
    uv = AnimationElement(StageElementRecord(0x40, 402), node, 402)
    uv.ordinals[:] = [10]
    uv.index = 0
    node.elements = [uv, texture]
    return node, uv, texture


def _shape(name, textures=()):
    return SimpleNamespace(
        name=name,
        state={"_name": name},
        textures=[
            {
                "texture": {
                    "_name": texture,
                    "_textureType": role,
                }
            }
            for texture, role in textures
        ],
        node_refs=(1,),
    )


def test_uv_integration_binds_model_draws_rebinds_resources_and_publishes_offsets(
    monkeypatch,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        stage_material_uv,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_material_uv import (
        apply_model_uv,
    )

    animation = _uv_animation()
    monkeypatch.setattr(
        stage_material_uv,
        "_material_animation",
        lambda _resolve, _ordinal: animation,
    )
    first_model = SimpleNamespace(
        shapes=(
            _shape("material", [("image", "base")]),
            _shape("other"),
        )
    )
    second_model = SimpleNamespace(
        shapes=(
            _shape("material", [("image", "base")]),
            _shape("other"),
            _shape("extra"),
        )
    )
    node, uv, texture = _node([first_model, second_model])
    state = SimpleNamespace(
        resources=[0],
        material_uv=None,
        instance_uv=None,
        uv_offsets=None,
    )
    apply_model_uv(node, state)
    assert state.material_uv is not None
    cells = state.material_uv["cells"]
    assert cells.parameter(0, 0).tolist() == [0.25, 0.5, 1.0, 1.0]
    assert cells.parameter(1, 0) is None
    unchanged = state.material_uv
    apply_model_uv(node, state)
    assert state.material_uv is unchanged

    texture.set_offset(0.25, 0.5, 0)
    apply_model_uv(node, state)
    assert cells.offsets_published
    assert cells.parameter(0, 0).tolist() == [0.25, 0.5, 1.0, 1.0]
    texture.offset_changed = False
    texture.slots.fill(1.0)
    apply_model_uv(node, state)
    assert cells.parameter(0, 0).tolist() == [0.25, 0.5, 1.0, 1.0]

    state.resources = [1]
    apply_model_uv(node, state)
    assert state.material_uv is not None
    assert state.material_uv["cells"] is not cells
    assert state.material_uv["cells"].parameter(2, 0) is None

    uv.ordinals.clear()
    apply_model_uv(node, state)
    assert state.material_uv is not unchanged


def test_uv_integration_no_texture_and_latent_animation(monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        stage_material_uv,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_material_uv import (
        apply_model_uv,
    )

    animation = _uv_animation((0.75, -0.5, 2.0, 3.0))
    monkeypatch.setattr(
        stage_material_uv,
        "_material_animation",
        lambda _resolve, _ordinal: animation,
    )
    model = SimpleNamespace(shapes=(_shape("material"),))
    node, uv, texture = _node([model])
    state = SimpleNamespace(
        resources=[0],
        material_uv=None,
        instance_uv=None,
        uv_offsets=None,
    )
    apply_model_uv(node, state)
    assert state.material_uv["cells"].parameter(0, 0).tolist() == [
        0.75,
        -0.5,
        2.0,
        3.0,
    ]

    uv.ordinals.clear()
    texture.set_offset(0.25, 0.5, 0)
    apply_model_uv(node, state)
    assert state.material_uv["cells"].offsets_published
    assert state.material_uv["cells"].parameter(0, 0).tolist() == [
        0.25,
        0.5,
        1.0,
        1.0,
    ]


def test_uv_instance_provider_without_animation_retains_identity():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_material_uv import (
        apply_model_uv,
    )

    model = SimpleNamespace(shapes=(_shape("material"),))
    node, _uv, _texture = _node([model], node_type=6001010, flags=0)
    node.elements = []
    state = SimpleNamespace(
        resources=[0],
        material_uv=None,
        instance_uv=None,
        uv_offsets=None,
        instance_group=None,
    )
    apply_model_uv(node, state)
    assert state.material_uv is None
    assert state.instance_uv.tolist() == [0.0, 0.0, 1.0, 1.0]
