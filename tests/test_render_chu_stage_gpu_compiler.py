# ruff: noqa: E501
"""StageFrameCompiler 纯数据计划与 fake executor 合同。"""

from __future__ import annotations

import struct
from types import SimpleNamespace
from typing import Any
from dataclasses import replace

import numpy as np
import pytest


def _identity() -> np.ndarray:
    return np.eye(4, dtype=np.float32).reshape(-1).copy()


def _bits(value: float) -> int:
    return struct.unpack("<I", struct.pack("<f", value))[0]


def _words(*values: float) -> dict[str, list[int]]:
    return {"words": [_bits(value) for value in values]}


def _integer(name: str, value: int) -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_pack import (
        StageShapeParameter,
    )

    return StageShapeParameter(
        name,
        {
            "_variantType": {"u32": 1},
            "_valueS32": {"u32": value & 0xFFFFFFFF},
        },
    )


class _Graph:
    def i32(self, _offset: int) -> int:
        return 0

    def u32(self, _offset: int) -> int:
        return 0

    def pointer(self, _offset: int) -> int | None:
        return None

    def f32(self, _offset: int) -> float:
        return 0.0

    def text(self, _offset: int) -> str:
        return ""

    def target(self, _offset: int) -> int:
        return 0


def _scene(name: str, draw_index: int, nodes: list[Any]) -> Any:
    scene = SimpleNamespace(
        graph=_Graph(),
        options=SimpleNamespace(
            target_scene=name,
            draw_index=draw_index,
            viewport=(640, 360),
            light_groups=tuple(range(10)),
            maximum_particles=10,
            skip_unregistered=True,
        ),
        nodes=tuple(nodes),
        root=None,
        class_state={},
        missing=set(),
    )
    for node in nodes:
        node.scene = scene
    return scene


class _NodeNamespace(SimpleNamespace):
    __hash__ = object.__hash__
    __eq__ = object.__eq__


def _node(
    node_type: int,
    *,
    offset: int = 0x100,
    priority: int = 0,
    extension: Any = None,
    elements: list[Any] | None = None,
    world: np.ndarray | None = None,
    ordinal: int = 0,
) -> Any:
    node_elements = [] if elements is None else elements
    return _NodeNamespace(
        record=SimpleNamespace(
            type=node_type,
            offset=offset,
            priority=priority,
            layer=0,
            flags=0,
            settings=0x180,
            elements=tuple(node_elements),
            draw_coordinate_mode=0,
        ),
        flags=0x80000,
        parent=None,
        children=[],
        scene=None,
        elements=node_elements,
        extension=extension,
        world=_identity() if world is None else world,
        ordinal=ordinal,
        id=ordinal,
    )


def _texture_element(*, count: int = 1, offset: tuple[float, float] = (0.25, 0.5)):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_elements import (
        TextureElement,
    )

    element = object.__new__(TextureElement)
    element.type = 300
    element.data = 0x120
    element.textures = count
    element.texture = 0
    element.rect = np.asarray((0.0, 0.0, 1.0, 1.0), dtype=np.float32)
    element.rect_changed = False
    element.pattern = -1
    element.offset = np.asarray(offset, dtype=np.float32)
    element.offset_changed = False
    element.slots = None
    element.record = SimpleNamespace(offset=0x220)
    element.node = None
    return element


def _shape_texture() -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_pack import (
        StageShapeTexture,
    )

    return StageShapeTexture(
        ordinal=0,
        name="base",
        texture={
            "_textureType": "base",
            "_flag": {"u32": 0},
            "_uvSetIndex": {"u32": 0},
        },
        image={},
        id="tex/base",
        sampler={
            "addressU": 3,
            "addressV": 3,
            "minFilter": 2,
            "magFilter": 2,
            "mipFilter": 0,
            "maxAnisotropy": 1,
            "lodBias": 0.0,
            "lodBiasBits": 0,
            "maxMipLevel": 0,
            "borderColor": 0,
        },
    )


def _render_state() -> dict[str, Any]:
    return {
        "commands": (
            (27, 1),
            (206, 0),
            (171, 1),
            (19, 5),
            (20, 6),
            (209, 1),
            (207, 1),
            (208, 1),
            (193, 0xFF000000),
            (15, 0),
            (24, 0),
            (25, 5),
            (7, 1),
            (14, 0),
            (23, 4),
            (195, 0x3F800000),
            (175, 0x80000000),
            (22, 2),
            (52, 0),
            (174, 0),
            (168, 15),
            (8, 3),
        )
    }


def _shape(
    *,
    ref: int,
    name: str,
    skinned: bool = False,
    node_refs: tuple[int, ...] = (1,),
) -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_pack import (
        StageShape,
        StageVertexElement,
    )

    fields: dict[str, Any] = {
        "_sortDistanceOffset": {"words": [_bits(0.0)]},
        "_boundingBoxCenter": _words(0, 0, 0),
        "_boundingBoxSize": _words(2, 2, 2),
        "_boundingSphere": _words(0, 0, 0, 1),
    }
    layout = [
        StageVertexElement(0, 2, 0, 0, 12),
        StageVertexElement(5, 1, 0, 12, 8),
        StageVertexElement(10, 8, 0, 20, 4),
    ]
    if skinned:
        target = b"root/bone"
        raw = (struct.pack("<IH", 1, len(target)) + target).hex()
        fields["_meshBindMatrix"] = _words(
            1,
            0,
            0,
            0,
            0,
            1,
            0,
            0,
            0,
            0,
            1,
            0,
        )
        fields["_blendTargetName"] = {"raw": raw}
        layout.append(StageVertexElement(1, 8, 0, 24, 4))
    return StageShape(
        ref=ref,
        name=name,
        fields=fields,
        node_refs=node_refs,
        vertex_count=1,
        stride=28 if skinned else 24,
        layout=tuple(layout),
        vertices=b"\0" * (28 if skinned else 24),
        indices=np.asarray((0,), dtype=np.uint16),
        primitive_type=0,
        polygon_number=0,
        batch={},
        state={
            "_name": name,
            "_lighting": "phong",
            "_shaderName": "",
            "_fillType": {"u32": 0},
            "_alphaRef": {"u32": 0},
        },
        render_state=_render_state(),
        parameters=(
            _integer("tsEnableUVOffset", 1),
            _integer("tsShadowCaster", 1),
            _integer("tsShadowReceiver", 1),
        ),
        textures=(_shape_texture(),),
    )


def _model() -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_pack import (
        StageModel,
        StageModelNode,
    )

    def model_node(
        ref: int,
        name: str,
        full_name: str,
        *,
        parent: int,
        child: int,
        sibling: int,
    ) -> StageModelNode:
        return StageModelNode(
            ref=ref,
            fields={
                "_name": name,
                "_fullName": full_name,
                "_parent": {"ref": parent},
                "_child": {"ref": child},
                "_sibling": {"ref": sibling},
                "_translation": _words(0, 0, 0),
                "_quaternion": _words(0, 0, 0, 1),
                "_scale": _words(1, 1, 1),
                "_mtxBind": _words(
                    1,
                    0,
                    0,
                    0,
                    0,
                    1,
                    0,
                    0,
                    0,
                    0,
                    1,
                    0,
                ),
                "_mtxWorld": _words(
                    1,
                    0,
                    0,
                    0,
                    0,
                    1,
                    0,
                    0,
                    0,
                    0,
                    1,
                    0,
                ),
            },
        )

    return StageModel(
        name="model",
        nodes=(
            model_node(
                1,
                "root",
                "root",
                parent=0,
                child=2,
                sibling=0,
            ),
            model_node(
                2,
                "bone",
                "root/bone",
                parent=1,
                child=0,
                sibling=0,
            ),
        ),
        shapes=(
            _shape(ref=1, name="rigid"),
            _shape(ref=2, name="skinned", skinned=True),
        ),
    )


def _simple_material() -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_program import (
        SimpleMaterial,
    )

    return SimpleMaterial(
        context=bytes(112),
        source_flags=0x2DE003,
        feature_word96=0x4020,
        feature_word100=0x4020,
        material_key=(1, 0),
        environment_index=0,
        fixed_param0=(0.0, 0.0, 1.0, 0.0),
        slope_bias=0.0,
        slope_bias_bits=0,
        blend_row=(1, 0, 0, 0, 0, 0, 0, 0),
        color_write=15,
    )


class _Pack:
    def __init__(self, model: Any) -> None:
        self.model_value = model
        self.meta = SimpleNamespace(
            textures={"tex/base": SimpleNamespace(format="RGBA8")}
        )

    def model(self, _role: str, ordinal: int) -> Any | None:
        return self.model_value if ordinal in {1, 2} else None

    def texture(self, _role: str, ordinal: int) -> str | None:
        return {
            7: "tex/base",
            8: "tex/base",
            9: "tex/base",
        }.get(ordinal)


def _star_state(
    *,
    color: int = 0xFFFFFFFF,
    draw_type: int = 5,
) -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_star import (
        Words,
        StarParticleState,
        StarParticleSettings,
    )

    settings_words = Words(62)
    settings_words.i[12] = 0
    settings_words.i[17] = 0
    settings_words.i[19] = draw_type
    settings_words.i[40] = 0
    settings_words.i[41] = 0
    settings_words.u[54] = 0
    settings_words.f[32] = 2.0
    pool = Words(49)
    pool.f[0:3] = (0.0, 0.0, 0.0)
    pool.u[4] = color
    pool.f[5] = 2.0
    pool.f[6] = 4.0
    pool.f[7:11] = (0.0, 0.0, 1.0, 1.0)
    pool.i[11] = 0
    pool.i[25] = -1
    return StarParticleState(
        settings=StarParticleSettings(
            w=settings_words,
            color_keys=Words(0),
            size_keys=Words(0),
            forces=Words(0),
            path=Words(0),
            curve=Words(0),
        ),
        capacity=1,
        pool=pool,
        forces=np.zeros(0, dtype=np.float32),
        trails=np.zeros(0, dtype=np.float32),
        free_head=-1,
        live_head=0,
        draw_data=None,
        spawned=1,
        age=0.0,
        seed=0,
        since_emit=0.0,
        emit_wait=0.0,
        fraction=0.0,
        emit_state=0,
        warmed=True,
        path_velocity=np.zeros(3, dtype=np.float32),
        path_previous=np.zeros(3, dtype=np.float32),
        path_delta=np.zeros(3, dtype=np.float32),
        path_index=0,
        path_time=0.0,
        frame_columns=1,
        frame_rows=1,
        frame_count=1,
        frame_duration=1.0,
        frame_step_u=1.0,
        frame_step_v=1.0,
        size_half=np.zeros(2, dtype=np.float32),
        emitter_history=None,
        emitter_tangent=None,
        emitter_samples=0,
    )


def _camera():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_view import (
        stage_scene_camera_from_display,
    )

    return stage_scene_camera_from_display(
        {
            "eye": (0.0, 0.0, 10.0),
            "target": (0.0, 0.0, 0.0),
            "up": (0.0, 1.0, 0.0),
            "roll_code": 0,
            "fov_code": 10922,
            "near": 1.0,
            "far": 10000.0,
            "aspect": 640 / 360,
            "offset_x": 0.0,
            "offset_y": 0.0,
        }
    )


def _post_filters() -> tuple[dict[str, Any], ...]:
    return (
        {
            "kind": "fxaa3",
            "pass": 100,
            "fxaa3": {"pass": 100, "repeat": True},
        },
        {
            "kind": "bloom",
            "pass": 24,
            "bloom": {
                "glow": False,
                "stars": (),
                "range": 0.0,
                "intensity": 1.0,
                "attenuation": 0.0,
                "star_range": 0.0,
                "star_intensity": 0.0,
                "star_attenuation": 0.0,
                "shift": np.zeros(3, dtype=np.float32),
                "star_shift": np.zeros(3, dtype=np.float32),
            },
        },
        {
            "kind": "color2",
            "pass": 16,
            "color2": {
                "color_saturation": np.asarray(
                    (1.0, 1.0, 1.0, 0.0),
                    dtype=np.float32,
                ),
                "brightness_contrast_gamma_power": np.asarray(
                    (0.0, 1.0, 1.0, 1.0),
                    dtype=np.float32,
                ),
            },
        },
    )


class _FakeExecutor:
    def __init__(self) -> None:
        self.bindings: list[Any] = []
        self.binding_keys: list[str] = []
        self.plans: list[Any] = []
        self.disposed = 0

    def bind_context(self, **kwargs: Any) -> None:
        self.bindings.append(kwargs)

    def resolve_draw_binding(self, packet: Any):
        def execute(_packet: Any, _context: Any) -> None:
            return None

        self.binding_keys.append(packet.binding_key)
        return execute

    def execute(self, plan: Any) -> Any:
        from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu import (
            StageGpuFrame,
        )
        from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_provider import (
            StageFrameResult,
        )

        self.plans.append(plan)
        for draw in (*plan.base.draws, *plan.field.draws):
            callable(self.resolve_draw_binding(draw))
        return StageFrameResult(
            frame=StageGpuFrame(()),
            skipped={"backend skipped": "detail"},
        )

    def dispose(self) -> None:
        self.disposed += 1


def test_stage_gpu_compiler_builds_all_draws_and_fake_executor_contract(
    monkeypatch,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        stage_gpu_compiler as compiler_module,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_material import (
        StageMaterial,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_program import (
        Sampler,
        TextureBinding,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_mesh import (
        StageMeshPacket,
        StageSimpleDraw,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_animation import (
        ParticleState,
        ParticleProgram,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_basic import (
        StageWind,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_model import (
        StageModelState,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_compiler import (
        StageModelPayload,
        StageFrameCompiler,
        StageStarParticlePayload,
        StageInstanceBatchPayload,
        _star_color_channels,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_provider import (
        StageRimRequest,
        StageFrameResult,
        StagePostRequest,
        StageWindRequest,
        StageFrameRequest,
        StageShadowRequest,
        StageEvaluatedScene,
        StageSurfaceResources,
        StageReflectionRequest,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_ribbon import (
        StageRibbonState,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_shadow import (
        StageShadowSettings,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StageFramePlan,
        StagePresentationCameraPlan,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_particle import (
        StageParticle,
    )

    model = _model()
    pack = _Pack(model)
    camera = _camera()
    texture_binding = TextureBinding(
        element_offset=0,
        reference_ordinal=0,
        resource_index=7,
        reference_value=17,
        parameter_words=(0,) * 13,
        sampler=Sampler(),
    )
    primitive_node = _node(
        200,
        extension=SimpleNamespace(
            kind="quad",
            failure=None,
            positions=np.arange(18, dtype=np.float32),
            uvs=np.linspace(0, 1, 12, dtype=np.float32),
            colour=0xFFFFFFFF,
            settings=None,
        ),
        elements=[_texture_element()],
        ordinal=1,
    )
    screen_node = _node(
        209,
        extension=_star_state(),
        elements=[_texture_element()],
        ordinal=2,
    )
    mesh_draw = StageSimpleDraw(
        material=_simple_material(),
        layout=4,
        strip=False,
        vertex_count=6,
        sort_distance_offset=0,
    )
    mesh_packet = StageMeshPacket(
        kind=100,
        vertices=np.arange(36, dtype=np.float32),
        words=np.arange(36, dtype=np.uint32),
        draw=mesh_draw,
        bindings=(texture_binding,),
    )
    solid_node = _node(100, ordinal=3)
    ribbon_state = StageRibbonState(
        ribbon=None,
        failure=None,
        vertices=np.arange(12, dtype=np.float32),
        words=np.arange(12, dtype=np.uint32),
        draw=mesh_draw,
        draw_world=_identity(),
        endpoints=None,
    )
    ribbon_node = _node(
        103,
        extension=ribbon_state,
        elements=[_texture_element()],
        ordinal=4,
    )
    model_state = StageModelState(
        resources=[1],
        model_selection=0,
        uv_offsets=np.arange(28, dtype=np.float32) / 100.0,
    )
    model_node = _node(
        6001001,
        extension=model_state,
        ordinal=5,
    )
    group = {
        "model": model,
        "flags": 0,
        "order": 0,
        "sources": [],
        "ready": True,
        "uv_features": None,
        "target_scene": "MainScene",
        "draw_mask": 1,
    }
    instanced_a = _node(
        6001010,
        extension=StageModelState(
            resources=[1],
            model_selection=0,
            instance_group=group,
            instance_registered=True,
        ),
        ordinal=6,
    )
    instanced_b = _node(
        6001010,
        extension=StageModelState(
            resources=[1],
            model_selection=0,
            instance_group=group,
            instance_registered=True,
        ),
        world=np.asarray(
            (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 2, 0, 0, 1),
            dtype=np.float32,
        ),
        ordinal=7,
    )
    particle_program = ParticleProgram(
        rate=1.0,
        capacity=2,
        lifetime=2.0,
        time_offset=0,
        emit_mode=0,
        emit_limit=0.0,
        initially_emitting=False,
        property=0,
        reverse=False,
        box=False,
        minimum_distance=0.0,
        maximum_distance=0.0,
        parameters=[0.0] * 236,
    )
    particle_state = ParticleState(
        rotation=(0.0, 0.0, 0.0, 1.0),
        emitting=False,
        intervals=[],
        interval_count=0,
        time=1.5,
        scale=1.0,
        matrix=_identity().tolist(),
        previous_matrix=_identity().tolist(),
        births=None,
        birth_cursor=0,
        birth_wrapped=0,
        birth_capacity=0,
    )
    particle_draw = SimpleNamespace(
        binding=texture_binding,
        source_flags=0x2DE001,
        feature_word144=0x4000,
        blend_row=(1, 0, 0, 0, 0, 0, 0, 0),
        soft_edge_distance=None,
        rgb_scale=1.0,
        refraction_mode=None,
        refraction_parameter=0.0,
        pass_index=8,
    )
    particle_node = _node(
        6001008,
        extension=StageParticle(
            program=particle_program,
            state=particle_state,
            draw=particle_draw,
            material=None,
            texture=_texture_element(),
            bindings=(texture_binding,),
        ),
        ordinal=8,
    )
    star_node = _node(
        205,
        extension=_star_state(color=3),
        elements=[_texture_element()],
        ordinal=9,
    )
    point_star_node = _node(
        205,
        extension=_star_state(color=3, draw_type=7),
        elements=[_texture_element()],
        ordinal=11,
    )
    bad_model = _node(
        6001001,
        extension=StageModelState(
            resources=[99],
            model_selection=0,
        ),
        ordinal=10,
    )
    field_nodes = [
        primitive_node,
        screen_node,
        solid_node,
        ribbon_node,
        model_node,
        instanced_a,
        instanced_b,
        particle_node,
        star_node,
        point_star_node,
        bad_model,
    ]
    field_scene = _scene("MainScene", 0, field_nodes)
    base_scene = _scene("BgScene", 16, [])
    field_scopes = dict.fromkeys(field_nodes, camera)
    base_scopes: dict[Any, Any] = {}

    monkeypatch.setattr(
        compiler_module,
        "stage_instance_scenes",
        lambda scene: [scene],
    )
    monkeypatch.setattr(
        compiler_module,
        "stage_texture_binding",
        lambda _node, _index=0: texture_binding,
    )
    monkeypatch.setattr(
        compiler_module,
        "stage_mesh_packet",
        lambda _node: mesh_packet,
    )
    monkeypatch.setattr(
        compiler_module,
        "stage_solid_live",
        lambda _node: True,
    )
    monkeypatch.setattr(
        compiler_module,
        "stage_primitive_live",
        lambda _node: True,
    )
    monkeypatch.setattr(
        compiler_module,
        "stage_primitive",
        lambda node: node.extension,
    )
    monkeypatch.setattr(
        compiler_module,
        "stage_ribbon",
        lambda node: node.extension,
    )
    monkeypatch.setattr(
        compiler_module,
        "stage_ribbon_live",
        lambda _node: True,
    )
    monkeypatch.setattr(
        compiler_module,
        "stage_particle_drawable",
        lambda _node: True,
    )
    monkeypatch.setattr(
        compiler_module,
        "stage_particle",
        lambda node: node.extension,
    )
    monkeypatch.setattr(
        compiler_module,
        "star_particle_drawable",
        lambda _node: True,
    )
    monkeypatch.setattr(
        compiler_module,
        "star_particle_state",
        lambda node: node.extension,
    )
    monkeypatch.setattr(
        compiler_module,
        "shadow_box_visible",
        lambda *_args: True,
    )
    monkeypatch.setattr(
        compiler_module,
        "instance_sphere_visible",
        lambda *_args: True,
    )

    shadow_settings = StageShadowSettings(
        draw_index=0,
        width=16,
        height=16,
        type=0,
        softness=0,
        edge_hide=False,
        color_shadow=0,
        cascade_count=1,
        cascade_depths=(1.0, 10.0, 10.0, 10.0),
        length=100.0,
        bias=0,
        slope=1.0,
        alpha_reference=0,
        diffuse=0xFFFFFFFF,
        specular=0xFFFFFFFF,
        shadow_color=0xFF000000,
    )
    shadow = {
        "key": "sun",
        "settings": shadow_settings,
        "direction": (0.0, -1.0, 0.0),
        "mask": 0xFFFFFFFF,
    }
    reflection_plan = {
        "key": "mirror",
        "plane": (0.0, 1.0, 0.0, 0.0),
        "mask": 0xFFFFFFFF,
        "request_hdr": True,
    }
    camera_plan = StagePresentationCameraPlan(
        default_camera=camera,
        base_camera=camera,
        field_camera=camera,
        instance_cameras={"MainScene": camera, "BgScene": camera},
        draw_cameras={"MainScene": camera, "BgScene": camera},
        field_scopes=field_scopes,
        base_scopes=base_scopes,
        reflections=(),
        rims=(),
        shadows=(),
        missing=(),
    )
    frame_plan = StageFramePlan(
        width=640,
        height=360,
        frame=224.0,
        tick=224,
        fraction=0.0,
        field_changed=True,
        history_reset=True,
        wind_clock=224.0,
        post_tick=224,
        post_reset=True,
    )
    wind = StageWind(
        enabled=False,
        vector=np.zeros(3, dtype=np.float32),
        matrix=np.zeros(9, dtype=np.float32),
        direction=np.zeros(3, dtype=np.float32),
    )
    request = StageFrameRequest(
        plan=frame_plan,
        field=StageEvaluatedScene(
            role="field",
            scene=field_scene,
            nodes=tuple(field_nodes),
            primitives2d=(primitive_node, screen_node),
            solids=(solid_node,),
            models=(model_node, instanced_a, instanced_b, bad_model),
            particles=(particle_node,),
            star_particles=(star_node, point_star_node),
            ribbons=(ribbon_node,),
        ),
        base=StageEvaluatedScene(
            role="base",
            scene=base_scene,
            nodes=(),
            primitives2d=(),
            solids=(),
            models=(),
            particles=(),
            star_particles=(),
            ribbons=(),
        ),
        cameras=camera_plan,
        resources=StageSurfaceResources(
            pack=pack,  # type: ignore[arg-type]
            textures={"tex/base": object()},
            cube_textures=frozenset(),
        ),
        lighting={"lights": []},
        wind=StageWindRequest(state=wind, graphics_clock=224.0),
        shadows=(
            StageShadowRequest(
                shadow=shadow,
                caster_scene=field_scene,
                caster_role="field",
                source_camera=camera,
                instance_cameras={"MainScene": camera},
                history_reset=True,
            ),
        ),
        reflections=(
            StageReflectionRequest(
                reflection=reflection_plan,
                source_scene=field_scene,
                caster_scene=field_scene,
                source_camera=camera,
                camera=camera,
                scopes=field_scopes,
                reflected_scopes=field_scopes,
                width=64,
                height=32,
            ),
        ),
        rims=(
            StageRimRequest(
                key="edge",
                scene=field_scene,
                source="MainScene",
                source_camera=camera,
                scope_cameras=field_scopes,
                min_diff=0.125,
                rim_mask=3,
                mask_width=80,
                mask_height=45,
            ),
        ),
        post=StagePostRequest(
            filters=_post_filters(),
            tick=224,
            reset=True,
            width=640,
            height=360,
        ),
    )

    executor = _FakeExecutor()
    compiler = StageFrameCompiler(executor)
    compiler.bind_context(
        context="context",
        framebuffer="framebuffer",
        gpu_gl="gpu",
        device_state="state",
        sampler_cache="samplers",
        width=640,
        height=360,
    )
    result = compiler.compile_frame(request)

    assert isinstance(result, StageFrameResult)
    assert result.skipped["backend skipped"] == "detail"
    assert any("resource 99" in reason for reason in result.skipped.values())
    assert len(executor.plans) == 1
    plan = executor.plans[0]
    assert executor.bindings[0]["width"] == 640
    assert len(executor.binding_keys) == (len(plan.base.draws) + len(plan.field.draws))
    assert plan.base.role == "base"
    assert plan.field.role == "field"
    assert plan.base.capture_alpha is True
    assert plan.base.defer_front is True
    assert plan.field.capture_alpha is False
    assert plan.field.defer_front is False

    categories = {draw.category for draw in (*plan.base.draws, *plan.field.draws)}
    assert categories == {
        "primitive2d",
        "solid",
        "ribbon",
        "model",
        "instanced",
        "particle",
        "star",
    }, plan.diagnostics.skipped
    primitive_draws = [
        draw for draw in plan.field.draws if draw.category == "primitive2d"
    ]
    assert {draw.payload.kind for draw in primitive_draws} == {
        "quad",
        "screen-particle",
    }
    skinned = next(
        draw
        for draw in plan.field.draws
        if isinstance(draw.payload, StageModelPayload)
        and draw.payload.skin is not None
        and draw.category == "model"
    )
    assert isinstance(skinned.material, StageMaterial)
    assert skinned.payload.palette is not None
    assert skinned.payload.influences == 2
    assert skinned.uv_transforms is not None
    assert skinned.uv_transforms.layers[0] == pytest.approx((0.0, 0.01, 1.0, 1.0))
    batches = [
        draw.payload
        for draw in plan.field.draws
        if isinstance(draw.payload, StageInstanceBatchPayload)
    ]
    assert len(batches) == 1
    assert len(batches[0].members) == 2
    assert any(
        draw.category == "instanced"
        and isinstance(draw.payload, StageModelPayload)
        and draw.payload.skin is not None
        for draw in plan.field.draws
    )
    star_payloads = [
        draw.payload
        for draw in plan.field.draws
        if isinstance(draw.payload, StageStarParticlePayload)
    ]
    billboard = next(item for item in star_payloads if item.mode == "billboard")
    points = next(item for item in star_payloads if item.mode == "points")
    assert billboard.instances is not None
    assert points.colors is not None
    expected_byte = float(np.float32(3 * np.float32(1.0 / 255.0)))
    naive_byte = float(np.float32(3 / 255.0))
    expected_bits = int(np.asarray(expected_byte, dtype=np.float32).view(np.uint32))
    naive_bits = int(np.asarray(naive_byte, dtype=np.float32).view(np.uint32))
    assert expected_bits != naive_bits
    assert _star_color_channels(3)[0] == expected_byte
    assert (
        int(
            np.asarray(
                billboard.instances[3],
                dtype=np.float32,
            ).view(np.uint32)
        )
        == expected_bits
    )
    assert np.float32(billboard.instances[3]) != np.float32(naive_byte)
    assert (
        int(
            np.asarray(
                points.colors[0],
                dtype=np.float32,
            ).view(np.uint32)
        )
        == expected_bits
    )
    assert np.float32(points.colors[0]) != np.float32(naive_byte)

    shadow_plan = plan.shadows[0]
    assert shadow_plan.key == "sun"
    assert shadow_plan.history_reset is True
    assert shadow_plan.cascades[0].target.width == 18
    assert shadow_plan.cascades[0].caster_spheres
    assert all(
        draw.category in {"model", "instanced"}
        for draw in shadow_plan.cascades[0].draws
    )
    reflection = plan.reflections[0]
    assert reflection.target.format == "rgba16f"
    assert (reflection.target.width, reflection.target.height) == (64, 32)
    assert reflection.draws
    assert all(draw.mirror for draw in reflection.draws)
    rim = plan.rims[0]
    assert rim.target.kind == "rim"
    assert (rim.target.width, rim.target.height) == (80, 45)
    assert rim.filter.weights == compiler_module.rim_mask_weights()
    assert rim.draws

    assert plan.post.tick == 224
    assert plan.post.reset is True
    assert [item.pass_index for item in plan.post.filters] == [16, 24, 100]
    bloom = plan.post.filters[1]
    assert (bloom.glow_width, bloom.glow_height) == (1920, 1080)
    assert [step.kind for step in plan.post.order] == [
        "begin",
        "draw_base_back",
        "filter",
        "filter",
        "filter",
        "draw_base_front",
        "resolve",
        "draw_field",
    ]
    assert {target.kind for target in plan.targets.targets} >= {
        "shadow",
        "reflection",
        "rim",
        "rim.depth",
        "post.scene",
        "scene.depth-snapshot",
    }
    assert plan.targets.needs_scene_depth_snapshot is False
    assert plan.targets.needs_scene_color_snapshot is False

    compiler.dispose()
    compiler.dispose()
    assert executor.disposed == 1


def test_stage_gpu_compiler_preserves_full_bloom2_dof_and_shadow_retention(
    monkeypatch,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        stage_gpu_compiler as compiler_module,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_basic import (
        StageWind,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_compiler import (
        StageDofPostPlan,
        StageFrameCompiler,
        StageBloom2PostPlan,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_provider import (
        StagePostRequest,
        StageWindRequest,
        StageFrameRequest,
        StageEvaluatedScene,
        StageSurfaceResources,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_shadow import (
        create_stage_shadow_cameras,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StageFramePlan,
        StagePresentationCameraPlan,
    )

    monkeypatch.setattr(
        compiler_module,
        "stage_instance_scenes",
        lambda scene: [scene],
    )
    field_scene = _scene("MainScene", 0, [])
    base_scene = _scene("BgScene", 16, [])
    camera = _camera()
    cam_plan = StagePresentationCameraPlan(
        default_camera=camera,
        base_camera=camera,
        field_camera=camera,
        instance_cameras={"MainScene": camera, "BgScene": camera},
        draw_cameras={"MainScene": camera, "BgScene": camera},
        field_scopes={},
        base_scopes={},
        reflections=(),
        rims=(),
        shadows=(),
        missing=(),
    )
    bloom2 = {
        "pass": 24,
        "tone_mode": 2,
        "blue_shift": True,
        "star_count": 0,
        "stars": None,
        "star_rotation": 11.0,
        "star_length": 12.0,
        "star_retina_ratio": 13.0,
        "star_range": 14.0,
        "star_intensity": 15.0,
        "star_offset": 16.0,
        "star_shift": np.asarray((1.0, 2.0, 3.0), dtype=np.float32),
        "bloom_retina_ratio": 4.0,
        "bloom_range": 5.0,
        "bloom_level_range": 6.0,
        "bloom_intensity": 7.0,
        "bloom_offset": 8.0,
        "bloom_shift": np.asarray((9.0, 10.0, 11.0), dtype=np.float32),
        "tone_retina_ratio": 17.0,
        "tone_retina_speed": 18.0,
        "tone_middle_gray": 19.0,
        "shoulder_strength": 20.0,
        "linear_strength": 21.0,
        "linear_angle": 22.0,
        "toe_strength": 23.0,
        "toe_numerator": 24.0,
        "toe_denominator": 25.0,
        "white_point": 26.0,
    }
    dof_values = (2.0, 0.5, 0.25, 4.0, 0.5, 0.125)
    dof = {
        "pass": 16,
        "autofocus": True,
        "focus_no_blur": True,
        "divisor": 2,
        "values": np.asarray(dof_values, dtype=np.float32),
    }
    plan_value = StageFramePlan(
        width=640,
        height=360,
        frame=10.0,
        tick=10,
        fraction=0.0,
        field_changed=False,
        history_reset=False,
        wind_clock=10.0,
        post_tick=10,
        post_reset=False,
    )
    wind = StageWind(
        enabled=False,
        vector=np.zeros(3, dtype=np.float32),
        matrix=np.zeros(9, dtype=np.float32),
        direction=np.zeros(3, dtype=np.float32),
    )
    request = StageFrameRequest(
        plan=plan_value,
        field=StageEvaluatedScene(
            role="field",
            scene=field_scene,
            nodes=(),
            primitives2d=(),
            solids=(),
            models=(),
            particles=(),
            star_particles=(),
            ribbons=(),
        ),
        base=StageEvaluatedScene(
            role="base",
            scene=base_scene,
            nodes=(),
            primitives2d=(),
            solids=(),
            models=(),
            particles=(),
            star_particles=(),
            ribbons=(),
        ),
        cameras=cam_plan,
        resources=StageSurfaceResources(
            pack=_Pack(_model()),  # type: ignore[arg-type]
            textures={},
            cube_textures=frozenset(),
        ),
        lighting={"lights": []},
        wind=StageWindRequest(state=wind, graphics_clock=10.0),
        shadows=(),
        reflections=(),
        rims=(),
        post=StagePostRequest(
            filters=(
                {"kind": "bloom2", "pass": 24, "bloom2": bloom2},
                {"kind": "dof", "pass": 16, "dof": dof},
            ),
            tick=10,
            reset=False,
            width=640,
            height=360,
        ),
    )

    compiler = StageFrameCompiler()
    plan = compiler.plan_frame(request)
    assert [item.pass_index for item in plan.post.filters] == [16, 24]
    dof_plan = next(
        item for item in plan.post.filters if isinstance(item, StageDofPostPlan)
    )
    assert dof_plan.values == pytest.approx(dof_values)
    assert dof_plan.runtime_config()["values"].tolist() == pytest.approx(
        list(dof_values)
    )
    assert dof_plan.autofocus is True
    assert dof_plan.focus_no_blur is True
    bloom2_plan = next(
        item for item in plan.post.filters if isinstance(item, StageBloom2PostPlan)
    )
    assert bloom2_plan.tone_mode == 2
    assert bloom2_plan.blue_shift is True
    config = bloom2_plan.runtime_config()
    assert config["tone_mode"] == 2
    assert config["blue_shift"] is True
    assert config["star_rotation"] == 11.0
    assert config["tone_middle_gray"] == 19.0
    assert plan.post.order[2].kind == "snapshot_depth"
    assert [step.kind for step in plan.post.order] == [
        "begin",
        "draw_base_back",
        "snapshot_depth",
        "filter",
        "filter",
        "draw_base_front",
        "resolve",
        "draw_field",
    ]

    retained = create_stage_shadow_cameras()
    compiler._builder.shadow_cameras["sun"] = retained
    no_reset = replace(
        request,
        shadows=(SimpleNamespace(shadow={"key": "sun"}),),  # type: ignore[arg-type]
    )
    compiler._builder._reset_shadow_history(no_reset, 640, 360)
    assert compiler._builder.shadow_cameras["sun"] is retained
    reset = replace(
        no_reset,
        plan=replace(plan_value, history_reset=True),
    )
    compiler._builder._reset_shadow_history(reset, 640, 360)
    assert compiler._builder.shadow_cameras["sun"] is not retained
    disabled = replace(
        no_reset,
        shadows=(),
        shadow_keys=("sun",),
    )
    retained = compiler._builder.shadow_cameras["sun"]
    compiler._builder._reset_shadow_history(disabled, 640, 360)
    assert compiler._builder.shadow_cameras["sun"] is retained
    disabled_reset = replace(
        disabled,
        plan=replace(plan_value, history_reset=True),
    )
    compiler._builder._reset_shadow_history(disabled_reset, 640, 360)
    assert compiler._builder.shadow_cameras["sun"] is not retained
    detached = replace(
        disabled,
        shadow_keys=(),
    )
    compiler._builder._reset_shadow_history(
        detached,
        640,
        360,
    )
    assert compiler._builder.shadow_cameras == {}
    compiler.dispose()
