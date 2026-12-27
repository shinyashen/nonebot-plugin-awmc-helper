# ruff: noqa: E501
"""Stage 动画曲线、recovery blend 与 skin bounds 纯层合同。"""

from __future__ import annotations

import math
import struct
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest


def _word(value: int) -> dict[str, int]:
    return {"u32": value & 0xFFFFFFFF}


def _curve(frames, values, modes, tangents):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_model import (
        KeyedCurve,
    )

    return KeyedCurve(
        0,
        np.asarray(frames, dtype=np.int32),
        np.asarray(modes, dtype=np.uint8),
        np.asarray(values, dtype=np.float32),
        np.asarray(tangents, dtype=np.float32),
    )


def test_stage_animation_curve_mode2_hermite_and_native_frame_distance():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_model import (
        sample_curve,
    )

    held = _curve([0, 4, 10], [1, 3, -2], [0, 2, 0], [0, 0, 0])
    assert sample_curve(held, 0) == 1
    assert sample_curve(held, 4) == 3
    assert sample_curve(held, 7) == 3
    assert sample_curve(held, 10) == -2
    assert sample_curve(held, 50) == -2

    hermite = _curve([2, 6], [0, 8], [0, 0], [0, 0])
    assert sample_curve(hermite, 4) == 4
    with pytest.raises(ValueError, match="before the first key"):
        sample_curve(hermite, 1)

    native_distance = _curve([0, 10], [0, 10], [3, 0], [0, 0])
    assert sample_curve(native_distance, 2.5) == -65


def _model():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_pack import (
        StageModel,
        StageModelNode,
    )

    def words(*values: float) -> dict[str, list[int]]:
        return {
            "words": [
                struct.unpack("<I", struct.pack("<f", value))[0] for value in values
            ]
        }

    node = StageModelNode(
        ref=1,
        fields={
            "_name": "root",
            "_fullName": "root",
            "_parent": {"ref": 0},
            "_child": {"ref": 0},
            "_sibling": {"ref": 0},
            "_translation": words(0, 0, 0),
            "_quaternion": words(0, 0, 0, 1),
            "_scale": words(1, 1, 1),
        },
    )
    return StageModel("recovery", (node,), ())


def test_model_provider_recovery_blend_preserves_last_successful_origin(monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        stage_model,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_model import (
        create_stage_model_provider,
        update_stage_model_provider,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_model import (
        StageModelState,
        stage_model_pose,
    )

    class _Animation:
        def __init__(self, offset: float) -> None:
            self.offset = offset
            self.cvu = SimpleNamespace(
                frame_count=10,
                tracks=(SimpleNamespace(name="root"),),
            )

        def sample(self, index: int, frame: float, output: SimpleNamespace) -> Any:
            assert index == 0
            output.position[0] = np.float32(frame + self.offset)
            output.quaternion[:] = (0.0, 0.0, 0.0, 1.0)
            output.scale[:] = (1.0, 1.0, 1.0)
            output.active = True
            return output

    animations = {b"a": _Animation(2.0), b"b": _Animation(6.0)}
    monkeypatch.setattr(stage_model, "stage_animation", animations.__getitem__)
    model = _model()
    provider = create_stage_model_provider(model)
    update_stage_model_provider(model, b"a", 0.0, provider)
    assert provider["pose"]["worlds"][0][3] == 2

    update_stage_model_provider(model, b"b", 0.0, provider, 0.25)
    assert provider["pose"]["worlds"][0][3] == 3
    update_stage_model_provider(model, b"b", 0.0, provider, 0.5)
    assert provider["pose"]["worlds"][0][3] == 4
    update_stage_model_provider(model, b"b", 0.0, provider, 0.75)
    assert provider["pose"]["worlds"][0][3] == 5

    checkpoint = create_stage_model_provider(model)
    update_stage_model_provider(model, b"a", 0.0, checkpoint)
    update_stage_model_provider(model, b"b", 0.0, checkpoint, 0.5)
    assert checkpoint["pose"]["worlds"][0][3] == 4
    assert provider["pose"]["worlds"][0][3] == 5

    fake_state = StageModelState(resources=[0], model_selection=0)
    node = SimpleNamespace(extension=fake_state)
    assert stage_model_pose(node, model) is None


def test_skin_bounds_union_bones_and_world_sphere():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_model_skin import (
        StageShapeSkin,
        skin_bounds,
        skin_palette,
        skin_world_sphere,
    )

    def translation(xyz):
        return np.asarray(
            (1.0, 0.0, 0.0, xyz[0], 0.0, 1.0, 0.0, xyz[1], 0.0, 0.0, 1.0, xyz[2]),
            dtype=np.float32,
        )

    mesh_world = translation((2.0, -3.0, 4.0))
    bone_world = translation((2.0, -3.0, 9.0))
    skin = StageShapeSkin(
        bones=(0,),
        binds=(translation((0.0, 0.0, -5.0)),),
        adjustment=None,
        influences=2,
    )
    bounds = skin_bounds(
        skin,
        [bone_world],
        mesh_world,
        (0.0, 0.0, 0.0),
        (2.0, 2.0, 2.0),
    )
    assert bounds is not None
    assert bounds.center.tolist() == [0.0, 0.0, 2.0]
    assert bounds.size.tolist() == [2.0, 2.0, 6.0]
    radius = np.float32(math.sqrt(np.float32(np.float32(1.0**2 + 1.0**2) + 3.0**2)))
    assert bounds.sphere.tolist() == [0.0, 0.0, 2.0, float(radius)]

    assert skin_world_sphere(
        bounds.sphere,
        translation((10.0, 20.0, 30.0)),
    ).tolist() == [10.0, 20.0, 32.0, float(radius)]
    palette = np.zeros(12, dtype=np.float32)
    skin_palette(skin, [bone_world], mesh_world, palette)
    assert palette.tolist() == pytest.approx([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0])


def test_model_animation_recovery_latches_failures_and_keeps_successful_provider(
    monkeypatch,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        stage_model,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_graph import (
        StageElementRecord,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_elements import (
        ModelElement,
        AnimationElement,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_model import (
        StageModelState,
        model_node,
    )

    class _Animation:
        def __init__(self) -> None:
            self.cvu = SimpleNamespace(
                frame_count=10,
                tracks=(SimpleNamespace(name="root"),),
            )

        def sample(self, index: int, frame: float, output: SimpleNamespace) -> Any:
            output.position[0] = np.float32(frame + 6.0)
            output.quaternion[:] = (0.0, 0.0, 0.0, 1.0)
            output.scale[:] = (1.0, 1.0, 1.0)
            output.active = True
            return output

    animation = _Animation()
    animations = {11: b"valid", 12: None}
    resolve_calls: list[int] = []

    def resolve_animation(ordinal: int) -> bytes | None:
        resolve_calls.append(ordinal)
        return animations.get(ordinal)

    monkeypatch.setattr(stage_model, "stage_animation", lambda _data: animation)
    model = _model()
    graph = SimpleNamespace(
        u32=lambda _offset: 0,
        pointer=lambda _offset: None,
        f32=lambda _offset: 0.0,
    )
    scene = SimpleNamespace(
        graph=graph,
        options=SimpleNamespace(
            model=lambda ordinal: model if ordinal in {0, 1} else None,
            animation=resolve_animation,
            target_scene=None,
            draw_index=0,
        ),
        missing=set(),
        class_state={},
    )
    node = SimpleNamespace(
        scene=scene,
        record=SimpleNamespace(type=6001001, offset=0, flags=0),
        parent=None,
        coordinate_parent=None,
        coordinate_mode=1,
        translation_only=0,
        flags=0,
        delta=1.0,
        world=np.eye(4, dtype=np.float32).reshape(-1),
        local=np.eye(4, dtype=np.float32).reshape(-1),
        before=[],
        state_motions=[],
        after=[],
        pending=[],
        offset=None,
        carry=None,
        elements=[],
        extension=None,
        controller=None,
        children=[],
        id=0,
        ordinal=0,
        birth=0.0,
        end=-1.0,
        state_index=0,
        half_rate_phase=0,
        carry_phase=None,
    )
    models = ModelElement(
        StageElementRecord(0x10, 200),
        node,
    )
    models.ordinals = [0, 1]
    uv = AnimationElement(StageElementRecord(0x20, 400), node, 400)
    uv.ordinals = [10, 11, 12]
    node.elements = [models, uv]
    state = StageModelState(resources=[0], model_selection=0)
    node.extension = state

    model_node.update(node)
    assert state.provider is None
    assert state.pose_error is not None
    assert "missing animation 10" in state.pose_error
    assert state.pose_failure_animation == 10
    calls = len(resolve_calls)
    model_node.update(node)
    assert len(resolve_calls) == calls

    uv.select(1, -1)
    model_node.update(node)
    assert state.pose_error is None
    provider = state.provider
    assert provider is not None
    assert provider["pose"]["worlds"][0][3] == 6

    uv.select(2, -1)
    model_node.update(node)
    assert "missing animation 12" in state.pose_error
    assert state.provider is provider
    assert provider["pose"]["worlds"][0][3] == 6

    uv.select(1, -1)
    model_node.update(node)
    assert state.pose_error is None
    assert state.provider is provider

    uv.set_frame(math.nan)
    model_node.update(node)
    assert "non-finite frame" in state.pose_error
    uv.set_frame(0.0)
    model_node.update(node)
    assert "non-finite frame" in state.pose_error
    assert state.pose_failure_animation == 11

    models.select(1)
    model_node.update(node)
    assert state.pose_error is None
    assert state.pose_failure_animation is None
    assert state.provider is not provider
    assert state.provider["pose"]["worlds"][0][3] == 6


def test_model_animation_recovery_retries_bad_selection_once_and_clones_checkpoint(
    monkeypatch,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        stage_model,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_graph import (
        StageElementRecord,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_model import (
        StageModelError,
        update_stage_model_provider,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_elements import (
        ModelElement,
        AnimationElement,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_snapshot import (
        clone_stage_scene,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_model import (
        StageModelState,
        model_node,
    )

    class _Animation:
        def __init__(self, offset: float) -> None:
            self.offset = offset
            self.cvu = SimpleNamespace(
                frame_count=10,
                tracks=(SimpleNamespace(name="root"),),
            )

        def sample(self, _index: int, _frame: float, output: SimpleNamespace) -> Any:
            output.position[0] = np.float32(self.offset)
            output.quaternion[:] = (0.0, 0.0, 0.0, 1.0)
            output.scale[:] = (1.0, 1.0, 1.0)
            output.active = True
            return output

    animations = {
        b"first": _Animation(2.0),
        b"second": _Animation(6.0),
        b"third": _Animation(10.0),
    }
    resolve_calls: list[int] = []

    def resolve_animation(ordinal: int) -> bytes | None:
        resolve_calls.append(ordinal)
        return {
            10: b"first",
            11: b"second",
            12: None,
            13: b"bad",
            14: b"third",
        }.get(ordinal)

    def parse_animation(data: bytes) -> _Animation:
        if data == b"bad":
            raise StageModelError("Stage animation: signature")
        return animations[data]

    monkeypatch.setattr(stage_model, "stage_animation", parse_animation)
    model = _model()
    graph = SimpleNamespace(
        u32=lambda _offset: 0,
        pointer=lambda _offset: None,
        f32=lambda _offset: 0.0,
    )
    scene = SimpleNamespace(
        graph=graph,
        options=SimpleNamespace(
            model=lambda ordinal: model if ordinal in {0, 1} else None,
            animation=resolve_animation,
            target_scene=None,
            draw_index=0,
        ),
        missing=set(),
        class_state={},
    )
    node = SimpleNamespace(
        scene=scene,
        record=SimpleNamespace(type=6001001, offset=0, flags=0),
        parent=None,
        coordinate_parent=None,
        coordinate_mode=1,
        translation_only=0,
        flags=0,
        delta=1.0,
        world=np.eye(4, dtype=np.float32).reshape(-1),
        local=np.eye(4, dtype=np.float32).reshape(-1),
        before=[],
        state_motions=[],
        after=[],
        pending=[],
        offset=None,
        carry=None,
        elements=[],
        extension=None,
        controller=None,
        children=[],
        id=0,
        ordinal=0,
        birth=0.0,
        end=-1.0,
        state_index=0,
        half_rate_phase=0,
        carry_phase=None,
    )
    models = ModelElement(StageElementRecord(0x10, 200), node)
    models.ordinals = [0, 1]
    animation = AnimationElement(StageElementRecord(0x20, 400), node, 400)
    animation.ordinals = [10, 11, 12, 13, 14]
    node.elements = [models, animation]
    state = StageModelState(resources=[0], model_selection=0)
    node.extension = state

    model_node.update(node)
    provider = state.provider
    assert provider is not None
    assert provider["pose"]["worlds"][0][3] == 2

    animation.select(2, -1)
    model_node.update(node)
    assert "missing animation 12" in state.pose_error
    assert state.pose_failure_animation == 12
    assert state.provider is provider
    calls = len(resolve_calls)
    model_node.update(node)
    assert len(resolve_calls) == calls

    checkpoint = clone_stage_scene(
        SimpleNamespace(
            options=SimpleNamespace(),
            extension=state,
        )
    ).scene
    copied_state = checkpoint.extension
    assert copied_state is not state
    assert copied_state.provider is not provider
    assert copied_state.pose_error == state.pose_error
    assert copied_state.pose_failure_animation == 12
    assert copied_state.provider["pose"]["worlds"][0][3] == 2
    update_stage_model_provider(
        model,
        b"third",
        0.0,
        copied_state.provider,
    )
    assert copied_state.provider["pose"]["worlds"][0][3] == 10
    assert provider["pose"]["worlds"][0][3] == 2
    copied_state.pose_error = None
    copied_state.pose_failure_animation = None

    animation.select(3, -1)
    model_node.update(node)
    assert "signature" in state.pose_error
    assert state.pose_failure_animation == 13
    assert state.provider is provider
    calls = len(resolve_calls)
    model_node.update(node)
    assert len(resolve_calls) == calls

    animation.select(1, -1)
    model_node.update(node)
    assert state.pose_error is None
    assert state.provider is provider
    assert provider["pose"]["worlds"][0][3] == 6
    animation.select(4, -1)
    animation.blending = True
    animation.blend_weight = 0.25
    model_node.update(node)
    assert state.pose_error is None
    assert provider["pose"]["worlds"][0][3] == 7

    animation.set_frame(math.nan)
    model_node.update(node)
    animation.set_frame(0.0)
    model_node.update(node)
    assert "non-finite frame" in state.pose_error
    models.select(1)
    model_node.update(node)
    assert state.pose_error is None
    assert state.pose_failure_animation is None


@pytest.mark.parametrize("targets", [1, 31, 32, 34])
def test_skin_targets_adjustment_mesh_world_and_palette_order(targets):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_pack import (
        StageModel,
        StageShape,
        StageModelNode,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_model_skin import (
        rest_pose,
        skin_palette,
        skin_mesh_world,
        stage_shape_skin,
    )

    def words(values):
        return {
            "words": [
                struct.unpack("<I", struct.pack("<f", value))[0] for value in values
            ]
        }

    def matrix(x=0, y=0, z=0):
        return [
            1.0,
            0.0,
            0.0,
            x,
            0.0,
            1.0,
            0.0,
            y,
            0.0,
            0.0,
            1.0,
            z,
        ]

    mesh_world = matrix(2, -3, 4)

    def node(ref, name, translation, parent):
        return StageModelNode(
            ref=ref,
            fields={
                "_name": name,
                "_fullName": name,
                "_parent": {"ref": parent},
                "_child": {"ref": 2 if ref == 1 else 0},
                "_sibling": {"ref": 0},
                "_translation": words(translation),
                "_quaternion": words([0, 0, 0, 1]),
                "_scale": words([1, 1, 1]),
                "_mtxWorld": words(mesh_world if ref == 1 else matrix(2, -3, 9)),
                "_mtxBind": words(matrix() if ref == 1 else matrix(0, 0, -5)),
            },
        )

    target_name = b"bone\0"
    target_bytes = (
        struct.pack("<I", targets)
        + (struct.pack("<H", len(target_name)) + target_name) * targets
    )
    shape = StageShape(
        ref=3,
        name="skinned",
        fields={
            "_sortDistanceOffset": _word(0),
            "_meshBindMatrix": words(matrix()),
            "_blendTargetName": {"raw": target_bytes.hex()},
            "_boundingBoxCenter": words([0, 0, 0]),
            "_boundingBoxSize": words([2, 2, 2]),
            "_boundingSphere": words([0, 0, 0, 1]),
        },
        node_refs=(1,),
        vertex_count=1,
        stride=16,
        layout=(
            SimpleNamespace(semantic=0, type=2, index=0, offset=0, size=12),
            SimpleNamespace(semantic=1, type=8, index=0, offset=12, size=4),
        ),
        vertices=b"\0" * 16,
        indices=np.asarray((0, 0, 0), dtype=np.uint32),
        primitive_type=0,
        polygon_number=0,
        batch={},
        state={
            "_name": "material",
            "_lighting": "constant",
            "_shaderName": "",
            "_fillType": _word(0),
            "_alphaRef": _word(0),
        },
        render_state={},
        parameters=(),
        textures=(),
    )
    model = StageModel(
        name="translated-mesh",
        nodes=(
            node(1, "mesh", [2, -3, 4], 0),
            node(2, "bone", [0, 0, 5], 1),
        ),
        shapes=(shape,),
    )
    skin = stage_shape_skin(model, shape)
    assert skin is not None
    worlds = rest_pose(model)
    mesh = skin_mesh_world(skin, worlds, worlds[0])
    assert mesh.tolist() == pytest.approx(
        matrix(4, -6, 13) if targets >= 32 else matrix(2, -3, 4)
    )
    palette = np.zeros(64 * 12, dtype=np.float32)
    skin_palette(skin, worlds, mesh, palette)
    assert palette[:12].tolist() == pytest.approx(
        matrix(-2, 3, -9) if targets >= 32 else matrix()
    )
