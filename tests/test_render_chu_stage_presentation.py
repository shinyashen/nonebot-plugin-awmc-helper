# ruff: noqa: E501
"""Stage 页面表现层的纯宿主合同与相机规划测试。"""

from __future__ import annotations

import json
import struct
from types import SimpleNamespace

import numpy as np
import pytest


def _identity() -> np.ndarray:
    return np.eye(4, dtype=np.float32).reshape(-1).copy()


def _environment() -> dict[str, object]:
    return {
        "eye": (3.0, 5.0, 7.0),
        "target": (-2.0, 4.0, 6.0),
        "up": (0.0, 1.0, 0.0),
        "roll_code": 0,
        "fov_code": 8192,
        "near": 1.0,
        "far": 10000.0,
        "aspect": 16 / 9,
        "offset_x": 0.0,
        "offset_y": 0.0,
    }


def _scene(draw_index: int, target: str):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_runtime import (
        StageNode,
    )

    scene = SimpleNamespace(
        graph=SimpleNamespace(u32=lambda _at: 0),
        options=SimpleNamespace(
            draw_index=draw_index,
            target_scene=target,
            viewport=None,
            nodes={},
            generic_nodes=False,
        ),
        class_state={},
        missing=set(),
        root=None,
        tick=0,
    )

    def make() -> StageNode:
        node = StageNode(
            scene=scene,
            record=None,
            parent=None,
            coordinate_parent=None,
            coordinate_mode=0,
            translation_only=0,
            children=[],
            id=0,
            ordinal=0,
            count=1,
            spawn_index=0,
            birth=0.0,
            end=-1.0,
            state_index=0,
            flags=0x80000,
            delta=1.0,
            half_rate_phase=0,
            world=_identity(),
            local=_identity(),
        )
        return node

    root = make()
    root.children = []
    scene.root = root
    return scene, root


def test_stage_index_selection_tiers_urls_and_async_cancellation_state():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StageTextureSignals,
        StagePresentationError,
        StagePresentationState,
        parse_stage_index,
        select_stage_record,
        stage_asset_request,
        stage_pack_http_error,
        stage_index_http_error,
    )

    payload = {
        "engine": "stage",
        "fieldOptions": [{"label": "1", "state": 7}],
        "stages": {
            "1": {
                "name": "first",
                "core": "https://assets.test/stage-objects/first.bin",
                "tiers": {
                    "rgba8": "first-textures.bin",
                    "bc": "first-bc.bin",
                    "astc": "first-astc.bin",
                    "etc2": "first-etc2.bin",
                },
            }
        },
    }
    index = parse_stage_index(json.dumps(payload).encode())
    assert index.engine == "stage"
    assert len(index.field_options) == 1
    assert index.field_options[0].value == "1"
    assert index.field_options[0].label == "1"
    assert index.field_options[0].state == 7
    record = select_stage_record(index, 1)
    assert record.name == "first"

    for signals, tier in [
        (StageTextureSignals(s3tc=True, astc=True, etc2=True), "bc"),
        (StageTextureSignals(astc=True, etc2=True), "astc"),
        (StageTextureSignals(etc2=True), "etc2"),
        (StageTextureSignals(), "rgba8"),
    ]:
        request = stage_asset_request(
            index,
            1,
            "/stages/",
            "https://preview.test/",
            signals,
        )
        assert request.tier == tier
        assert request.core_url == "https://assets.test/stage-objects/first.bin"
        assert request.texture_url == (
            f"https://preview.test/stages/first-{tier if tier != 'rgba8' else 'textures'}.bin"
        )
    with pytest.raises(StagePresentationError, match="No stage pack"):
        select_stage_record(index, None)
    assert stage_index_http_error(503) == "Stage index: 503"
    assert (
        stage_pack_http_error("https://preview.test/a.bin", 502)
        == "Stage pack https://preview.test/a.bin: 502"
    )

    state = StagePresentationState("/stages/")
    assert state.enabled
    state.begin_load()
    loaded_token = state.begin_load()
    stale_token = loaded_token - 1
    assert not state.finish_load(index, 1, token=stale_token)
    assert state.status == "loading"
    assert state.finish_load(index, 1, token=loaded_token)
    assert state.status == "ready"
    assert state.field_options == index.field_options
    assert not state.select_field("missing")
    assert state.select_field("1")
    state.select_background(False)
    assert not state.show_background
    assert not state.fail_load("aborted", aborted=True)
    assert state.status == "ready"


def test_stage_presentation_clock_matches_hidden_seek_field_and_post_reset_rules():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StagePresentationClock,
    )

    clock = StagePresentationClock()
    assert (
        clock.plan(
            60,
            1920,
            1080,
            visible=False,
        )
        is None
    )
    resumed = clock.plan(60, 1920, 1080)
    assert resumed is not None
    assert resumed.tick == 3824
    assert resumed.history_reset
    assert resumed.post_tick == 3824
    assert resumed.post_reset
    assert resumed.wind_clock == 3824.0
    ordinary = clock.plan(60, 1920, 1080)
    assert ordinary is not None
    assert not ordinary.history_reset
    explicit = clock.plan(10, 1920, 1080, reset_history=True)
    assert explicit is not None
    assert explicit.history_reset
    resized = clock.plan(10, 1280, 720)
    assert resized is not None
    assert resized.history_reset
    field = clock.plan(
        10,
        1280,
        720,
        field_changed=True,
        reset_history=True,
    )
    assert field is not None
    assert field.history_reset
    assert field.post_reset
    clock.skip()
    shown = clock.plan(90, 1280, 720)
    assert shown is not None
    assert shown.tick == 5624
    assert shown.history_reset


def test_stage_coordinate_and_scene_camera_binding_share_seeded_state():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_view import (
        stage_scene_camera_from_display,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_play_camera import (
        StageCameraEnvironment,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        stage_incoming_camera,
        stage_presentation_registry,
        bind_stage_presentation_cameras,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_scene_camera import (
        scene_camera,
        coordinate_camera,
    )

    field, _field_root = _scene(0, "MainScene")
    base, _base_root = _scene(16, "BgScene")
    environment = _environment()
    bind_stage_presentation_cameras([field, base], environment)
    assert coordinate_camera(field) is coordinate_camera(base)
    assert scene_camera(field) is scene_camera(base)
    assert coordinate_camera(field)["eye"].tolist() == [3.0, 5.0, 7.0]
    assert coordinate_camera(field)["target"].tolist() == [-2.0, 4.0, 6.0]
    assert scene_camera(field)["eye"].tolist() == [3.0, 5.0, 7.0]
    assert scene_camera(field)["at"].tolist() == [-2.0, 4.0, 6.0]
    assert scene_camera(field)["up"].tolist() == [0.0, 1.0, 0.0]
    assert scene_camera(field)["fov_code"] == 8192
    assert scene_camera(field)["parallel"] is False
    environment_object = StageCameraEnvironment(
        eye=(3.0, 5.0, 7.0),
        target=(-2.0, 4.0, 6.0),
        up=(0.0, 1.0, 0.0),
        fov_code=8192,
        near=1.0,
        far=10000.0,
        aspect=16 / 9,
        roll_code=0,
        offset_x=0.0,
        offset_y=0.0,
    )
    incoming = stage_incoming_camera(
        SimpleNamespace(
            camera_a=np.eye(4, dtype=np.float32).reshape(-1),
            camera_b=np.eye(4, dtype=np.float32).reshape(-1),
            view_projection=np.eye(4, dtype=np.float32).reshape(-1),
            stage_environment=environment_object,
        ),
        (1.0, 2.0, 3.0),
    )
    assert incoming["position"] == (1.0, 2.0, 3.0)
    assert incoming["environment"]["eye"] == (3.0, 5.0, 7.0)
    assert incoming["environment"]["fov_code"] == 8192
    from_object = stage_scene_camera_from_display(environment_object)
    assert from_object["position"] == (3.0, 5.0, 7.0)
    assert from_object["target"] == (-2.0, 4.0, 6.0)
    with pytest.raises(ValueError, match="already initialized"):
        bind_stage_presentation_cameras([field, base], environment)
    motion_types, node_types = stage_presentation_registry()
    assert 100 in node_types
    assert 6001008 in node_types
    assert len(motion_types) == len(set(motion_types))


def test_stage_camera_scopes_scale_depth_and_publish_named_reflections():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_view import (
        stage_scene_camera_from_display,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_runtime import (
        StageNode,
        StageNodeRecord,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_light import (
        REFLECTION_TYPE,
        ReflectionLight,
        ReflectionOwner,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_camera_scopes import (
        stage_camera_scopes,
    )

    scene, root = _scene(0, "BgScene")
    environment = _environment()
    incoming = stage_scene_camera_from_display(environment)
    assert stage_camera_scopes(scene, incoming)[root] is incoming
    scaled = stage_camera_scopes(scene, incoming, 0.5)[root]
    expected_half = stage_scene_camera_from_display(environment, 0.5)
    assert not np.array_equal(
        scaled["projection"],
        incoming["projection"],
    )
    assert np.array_equal(
        scaled["projection"],
        expected_half["projection"],
    )
    assert scaled["environment"] is incoming["environment"]

    named = stage_scene_camera_from_display(
        {**environment, "eye": (9.0, 7.0, 5.0), "offset_x": 0.25, "aspect": 1.0}
    )
    published = {"Mirror": named, "BgScene": incoming}

    def reflection_node(name: str):
        node = StageNode(
            scene=scene,
            record=StageNodeRecord(
                0,
                0,
                None,
                type=REFLECTION_TYPE,
                flags=0,
            ),
            parent=root,
            coordinate_parent=root,
            coordinate_mode=0,
            translation_only=0,
            children=[],
            id=0,
            ordinal=0,
            count=1,
            spawn_index=0,
            birth=0.0,
            end=-1.0,
            state_index=0,
            flags=0x80000,
            delta=1.0,
            half_rate_phase=0,
            world=_identity(),
            local=_identity(),
            extension=ReflectionOwner(
                name,
                ReflectionLight(1),
                True,
                True,
            ),
        )
        child = StageNode(
            scene=scene,
            record=None,
            parent=node,
            coordinate_parent=node,
            coordinate_mode=0,
            translation_only=0,
            children=[],
            id=1,
            ordinal=0,
            count=1,
            spawn_index=0,
            birth=0.0,
            end=-1.0,
            state_index=0,
            flags=0x80000,
            delta=1.0,
            half_rate_phase=0,
            world=_identity(),
            local=_identity(),
        )
        node.children = [child]
        return node, child

    first, first_child = reflection_node("Mirror")
    second, second_child = reflection_node("Mirror")
    root.children = [first, second]
    scopes = stage_camera_scopes(scene, incoming, 0.5, published)
    assert scopes[first_child] is scopes[second_child]
    assert scopes[first_child]["position"] == named["position"]
    assert published["Mirror"] is scopes[second]
    assert scopes[root] is not incoming
    assert scopes[root]["position"] == incoming["position"]


def test_stage_camera_scopes_apply_a_live_camera_node_to_following_siblings():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_view import (
        CAMERA_TYPE,
        StageCameraState,
        stage_scene_camera_from_display,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_graph import (
        StageNodeRecord,
        StageElementRecord,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_runtime import (
        StageNode,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_elements import (
        MatrixElement,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_motion_math import (
        set_identity,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_camera_scopes import (
        stage_camera_scopes,
    )

    class Graph:
        def __init__(self) -> None:
            self.data = bytearray(0x400)

        def u32(self, at: int) -> int:
            return struct.unpack_from("<I", self.data, at)[0]

        def i32(self, at: int) -> int:
            return struct.unpack_from("<i", self.data, at)[0]

        def f32(self, at: int) -> float:
            return struct.unpack_from("<f", self.data, at)[0]

        def set_u32(self, at: int, value: int) -> None:
            struct.pack_into("<I", self.data, at, value & 0xFFFFFFFF)

        def set_i32(self, at: int, value: int) -> None:
            struct.pack_into("<i", self.data, at, value)

        def set_f32(self, at: int, value: float) -> None:
            struct.pack_into("<f", self.data, at, value)

    graph = Graph()
    settings = 0x100
    graph.set_f32(settings, -1.0)
    graph.set_u32(settings + 4, 0)
    graph.set_u32(settings + 8, 0)
    graph.set_f32(settings + 12, -1.0)
    graph.set_f32(settings + 16, -1.0)
    graph.set_f32(settings + 20, -1.0)
    graph.set_f32(settings + 24, -1.0)
    graph.set_i32(settings + 68, -1)
    graph.set_i32(settings + 80, -1)
    graph.set_i32(settings + 92, -1)
    graph.set_u32(settings + 44, 0)
    graph.set_u32(settings + 64, 0)
    scene, root = _scene(0, "")
    scene.graph = graph

    def stage_node(record, parent, identifier):
        return StageNode(
            scene=scene,
            record=record,
            parent=parent,
            coordinate_parent=parent,
            coordinate_mode=0,
            translation_only=0,
            children=[],
            id=identifier,
            ordinal=0,
            count=1,
            spawn_index=0,
            birth=0.0,
            end=-1.0,
            state_index=0,
            flags=0x80000,
            delta=1.0,
            half_rate_phase=0,
            world=_identity(),
            local=_identity(),
        )

    camera = stage_node(
        StageNodeRecord(
            0,
            0,
            None,
            type=CAMERA_TYPE,
            flags=0,
            settings=settings,
        ),
        root,
        1,
    )
    camera.extension = StageCameraState(
        parameter_fov=-1.0,
        parameter_near=-1.0,
        parameter_far=-1.0,
        parameter_aspect=-1.0,
        parameter_roll=-1.0,
        fov_code=8192,
        near=1.0,
        far=10000.0,
        aspect=None,
        roll=0,
    )
    camera.world[12:15] = (5.0, 6.0, 0.0)
    unused = MatrixElement(StageElementRecord(0, 100))
    eye = MatrixElement(StageElementRecord(0, 100))
    target = MatrixElement(StageElementRecord(16, 100))
    for element in (unused, eye, target):
        set_identity(element.matrix)
    eye.matrix[12:15] = (0.0, 0.0, 200.0)
    target.matrix[12:15] = (0.0, 10.0, 0.0)
    camera.elements = [unused, eye, target]
    child = stage_node(None, camera, 2)
    camera.children = [child]
    sibling = stage_node(None, root, 3)
    root.children = [camera, sibling]
    incoming = stage_scene_camera_from_display(_environment())
    scopes = stage_camera_scopes(scene, incoming)
    camera_view = scopes[camera]
    assert camera_view is not incoming
    assert camera_view["position"] == (5.0, 6.0, 200.0)
    assert scopes[child] is camera_view
    assert scopes[sibling] is camera_view


def test_stage_presentation_camera_plan_covers_roles_reflections_shadows_and_rims():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_view import (
        stage_scene_camera_from_display,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_light import (
        ReflectionLight,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        STAGE_SCENE_CREATE_ROLES,
        stage_presentation_cameras,
    )

    field, field_root = _scene(0, "MainScene")
    base, base_root = _scene(16, "BgScene")
    environment = _environment()
    incoming = stage_scene_camera_from_display(environment)
    base_named = stage_scene_camera_from_display(
        {**environment, "eye": (10.0, 20.0, 30.0)}
    )
    mirror_named = stage_scene_camera_from_display(
        {**environment, "eye": (11.0, 21.0, 31.0)}
    )
    base.class_state["camera.scene-publication"] = {
        "display": environment,
        "targets": {
            "BgScene": base_named,
            "Mirror": mirror_named,
        },
    }
    plane = np.asarray((0.0, 1.0, 0.0, 0.0), dtype=np.float32)
    base.class_state["reflection"] = {
        "Mirror": ReflectionLight(
            1,
            {
                "key": "Mirror",
                "source_draw_index": 0,
                "draw_index": 16,
                "plane": plane,
                "size_mode": 1,
                "width": 16,
                "height": 9,
                "request_hdr": False,
            },
        )
    }
    base.class_state["lights.scene"] = {
        "RimBg": SimpleNamespace(
            owners=1,
            value={"kind": "rim", "rim_mask": 3},
            rim_depth={
                "scene": base,
                "source": "",
                "min_diff": 0.125,
            },
        ),
        "RimMain": SimpleNamespace(
            owners=1,
            value={"kind": "rim", "rim_mask": 4},
            rim_depth={
                "scene": base,
                "source": "MainScene",
                "min_diff": 0.25,
            },
        ),
        "RimMissing": SimpleNamespace(
            owners=1,
            value={"kind": "rim", "rim_mask": 3},
            rim_depth={
                "scene": base,
                "source": "Missing",
                "min_diff": 0.5,
            },
        ),
    }
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_shadow import (
        StageShadowSettings,
    )

    shadow_settings = StageShadowSettings(
        draw_index=16,
        width=64,
        height=64,
        type=0,
        softness=0,
        edge_hide=False,
        color_shadow=0,
        cascade_count=1,
        cascade_depths=(0.0, 0.0, 0.0, 0.0),
        length=1.0,
        bias=0,
        slope=0.0,
        alpha_reference=0,
        diffuse=0xFFFFFFFF,
        specular=0,
        shadow_color=0,
    )
    base.class_state["shadow.scene"] = {
        "Shadow": {
            "owners": 1,
            "light": {
                "key": "Shadow",
                "source_scene": base,
                "settings": shadow_settings,
                "direction": (0.0, -1.0, 0.0),
                "diffuse": [1.0, 1.0, 1.0, 1.0],
                "specular": [1.0, 1.0, 1.0, 1.0],
                "color": [0.0, 0.0, 0.0],
                "mask": 31,
                "source_draw_index": 0,
            },
        }
    }
    plan = stage_presentation_cameras(
        field,
        base,
        incoming,
    )
    assert [spec.role for spec in STAGE_SCENE_CREATE_ROLES] == [
        "field",
        "base",
    ]
    assert [
        spec.role
        for spec in sorted(STAGE_SCENE_CREATE_ROLES, key=lambda item: item.draw_order)
    ] == [
        "base",
        "field",
    ]
    assert plan.instance_cameras["MainScene"] is plan.field_camera
    assert plan.instance_cameras["BgScene"] is base_named
    assert plan.instance_cameras["Mirror"] is mirror_named
    assert plan.field_scopes[field_root]["position"] == incoming["position"]
    assert plan.base_scopes[base_root]["position"] == incoming["position"]
    assert len(plan.reflections) == 1
    reflection = plan.reflections[0]
    assert reflection.source_scene is field
    assert reflection.caster_scene is base
    assert reflection.source_camera is plan.field_camera
    assert np.array_equal(
        reflection.camera["projection"],
        plan.field_camera["projection"],
    )
    assert reflection.cull_projection is not None
    assert len(plan.shadows) == 1
    assert plan.shadows[0].caster_role == "base"
    assert plan.shadows[0].source_camera is plan.field_camera
    assert [rim.key for rim in plan.rims] == ["RimBg", "RimMain"]
    assert plan.rims[0].source == "BgScene"
    assert plan.rims[0].scope_incoming["environment"] is base_named["environment"]
    assert plan.rims[1].source_camera is plan.field_camera
    assert plan.rims[1].scope_incoming["environment"] is incoming["environment"]
    assert plan.missing == ("Stage rim: unavailable source scene Missing",)


def test_stage_presentation_cameras_rebuild_defaults_and_half_far_reflection():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_view import (
        stage_scene_camera_from_display,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_light import (
        ReflectionLight,
        reflection_render_camera,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        stage_presentation_cameras,
    )

    field, _field_root = _scene(0, "MainScene")
    base, _base_root = _scene(16, "BgScene")
    environment = _environment()
    plane = np.asarray((0.0, 1.0, 0.0, 0.0), dtype=np.float32)
    base.class_state["reflection"] = {
        "Mirror": ReflectionLight(
            1,
            {
                "key": "Mirror",
                "source_draw_index": 0,
                "draw_index": 16,
                "plane": plane,
                "size_mode": 1,
                "width": 16,
                "height": 9,
                "request_hdr": False,
            },
        )
    }
    raw_identity = np.eye(4, dtype=np.float32).reshape(-1)
    incoming = {
        "view": raw_identity,
        "projection": raw_identity,
        "view_projection": raw_identity,
        "position": (1.0, 2.0, 3.0),
        "environment": environment,
    }
    plan = stage_presentation_cameras(field, base, incoming)
    expected = stage_scene_camera_from_display(environment)
    half = stage_scene_camera_from_display(environment, 0.5)
    assert np.array_equal(plan.base_camera["view"], expected["view"])
    assert np.array_equal(plan.field_camera["view"], expected["view"])
    assert not np.array_equal(plan.base_camera["view"], incoming["view"])
    assert plan.instance_cameras["MainScene"] is plan.field_camera
    assert plan.instance_cameras["BgScene"] is plan.base_camera
    reflection = plan.reflections[0]
    assert reflection.source_scene is field
    assert reflection.caster_scene is base
    assert reflection.source_camera is plan.field_camera
    assert np.array_equal(reflection.cull_projection, half["projection"])
    mirrored = reflection_render_camera(
        plan.field_camera,
        half["projection"],
        plane,
    )
    assert np.array_equal(reflection.camera["view"], plan.field_camera["view"])
    assert np.array_equal(
        reflection.camera["projection"],
        plan.field_camera["projection"],
    )
    assert np.array_equal(
        reflection.camera["view_projection"],
        mirrored["view_projection"],
    )


def test_stage_field_brightness_static_update_and_diagnostics_replacement():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_graph import (
        StageNodeRecord,
        StageStateRecord,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_runtime import (
        StageNode,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_basic import (
        root_node,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        FIELD_BRIGHTNESS_RECORD,
        StageFieldHold,
        StageFieldOption,
        StageDiagnosticsState,
        apply_stage_field_brightness,
    )

    scene = SimpleNamespace(
        class_state={},
        options=SimpleNamespace(nodes={2: root_node}),
    )
    states = (
        StageStateRecord(0, 0, 0, 0, 0, -1, -1, ()),
        StageStateRecord(0x20, 1, 1, 0, 0, 0, -1, ()),
    )
    node = StageNode(
        scene=scene,
        record=StageNodeRecord(
            0,
            0,
            None,
            type=2,
            id=FIELD_BRIGHTNESS_RECORD,
            states=states,
        ),
        parent=None,
        coordinate_parent=None,
        coordinate_mode=0,
        translation_only=0,
        children=[],
        id=1,
        ordinal=0,
        count=1,
        spawn_index=0,
        birth=0.0,
        end=-1.0,
        state_index=0,
        flags=0,
        delta=1.0,
        half_rate_phase=0,
        world=_identity(),
        local=_identity(),
    )
    disposed: list[object] = []
    motion = SimpleNamespace(
        dispose=lambda owner: disposed.append(owner),
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_runtime import (
        MotionSlot,
    )

    node.state_motions = [MotionSlot(SimpleNamespace(), motion)]
    hold = StageFieldHold()
    options = (StageFieldOption("1", "1", 1),)
    assert hold.update("1", options)
    assert not hold.update("1", options)
    assert hold.held_states[FIELD_BRIGHTNESS_RECORD].state == 1
    assert apply_stage_field_brightness(scene, [node], hold) == 1
    assert node.state_index == 1
    assert disposed == [node]
    assert node.graveyard == []
    assert node.delta == 1.0
    assert hold.update("missing", options)
    assert hold.held_states == {}
    assert apply_stage_field_brightness(scene, [node], hold) == 0

    diagnostics = StageDiagnosticsState()
    text, changed = diagnostics.refresh([{"first stage unsupported"}], {})
    assert changed
    assert text == "first stage unsupported"
    text, changed = diagnostics.refresh([set()], {})
    assert changed
    assert text == ""
    text, changed = diagnostics.refresh(
        [{"second stage unsupported"}],
        {"where": "skipped reason"},
    )
    assert changed
    assert text == "second stage unsupported\nskipped reason"
    _, changed = diagnostics.refresh(
        [{"second stage unsupported"}],
        {"where": "skipped reason"},
    )
    assert not changed


def test_stage_reflection_sizing_reuses_unchanged_properties_across_viewports():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StageReflectionSize,
        StageReflectionSizing,
        stage_reflection_size,
    )

    assert stage_reflection_size(1920, 1080, 2, 512, 512) == StageReflectionSize(
        960, 540
    )
    sizing = StageReflectionSizing()
    assert sizing.update(1920, 1080, 2, 512, 512) == StageReflectionSize(960, 540)
    assert sizing.update(1280, 720, 2, 512, 512) == StageReflectionSize(960, 540)
    assert sizing.update(1280, 720, 2, 256, 512) == StageReflectionSize(640, 360)
    sizing.reset()
    assert sizing.update(1920, 1080, 2, 256, 512) == StageReflectionSize(960, 540)
    assert stage_reflection_size(1, 1, 0, 1, 8192) == StageReflectionSize(16, 8192)
