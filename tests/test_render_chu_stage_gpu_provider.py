# ruff: noqa: E501
"""Stage 回放 provider 到主 renderer ``StageFrameProvider`` 的集成合同测试。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest


def _scene(draw_index: int, target_scene: str, node_types: tuple[int, ...]):
    root = SimpleNamespace(
        record=None,
        parent=None,
        children=[],
        flags=0x80000,
        flags_state=None,
    )
    children = []
    for index, node_type in enumerate(node_types):
        child = SimpleNamespace(
            record=SimpleNamespace(type=node_type, id=index + 1),
            parent=root,
            children=[],
            flags=0x80000,
            world=np.eye(4, dtype=np.float32).reshape(-1),
        )
        children.append(child)
    root.children = children
    return SimpleNamespace(
        graph=SimpleNamespace(u32=lambda _at: 0),
        options=SimpleNamespace(
            draw_index=draw_index,
            target_scene=target_scene,
        ),
        class_state={},
        missing={"scene missing"},
        root=root,
        tick=0,
    )


def _pack() -> Any:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_pack import (
        StagePack,
    )

    pack = object.__new__(StagePack)
    pack.meta = SimpleNamespace(id=1)
    pack.graphs = {}
    pack.core = None
    pack._models = {}
    pack._animations = {}
    return pack


def _camera() -> dict[str, Any]:
    identity = np.eye(4, dtype=np.float32).reshape(-1)
    return {
        "view": identity,
        "projection": identity,
        "view_projection": identity,
        "position": (3.0, 5.0, 7.0),
        "environment": {
            "eye": (3.0, 5.0, 7.0),
            "target": (-2.0, 4.0, 6.0),
            "up": (0.0, 1.0, 0.0),
            "roll_code": 0,
            "fov_code": 8192,
            "near": 1.0,
            "far": 10000.0,
            "aspect": 1.0,
            "offset_x": 0.0,
            "offset_y": 0.0,
        },
    }


class _Compiler:
    def __init__(self, result: Any):
        self.result = result
        self.bindings: list[dict[str, Any]] = []
        self.requests: list[Any] = []
        self.disposed = 0

    def bind_context(self, **kwargs: Any) -> None:
        self.bindings.append(kwargs)

    def compile_frame(self, request: Any) -> Any:
        self.requests.append(request)
        return self.result

    def dispose(self) -> None:
        self.disposed += 1


def test_stage_gpu_provider_collects_all_render_semantics_before_compiling(
    monkeypatch,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu import (
        StageGpuDraw,
        StageGpuFrame,
        StageMirrorPass,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_device_state import (
        compile_device_state,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_basic import (
        StageWind,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_provider import (
        StageFrameResult,
        StageGpuFrameProvider,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StageRimCameraPlan,
        StageShadowCameraPlan,
        StageReflectionCameraPlan,
        StagePresentationCameraPlan,
    )

    module = __import__(
        "nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_provider",
        fromlist=["*"],
    )
    field = _scene(
        0,
        "MainScene",
        (200, 100, 6001001, 6001008, 205, 103, 204, 106),
    )
    base = _scene(16, "BgScene", (6001020, 6001010, 209, 102))
    camera = _camera()
    reflection_plan = StageReflectionCameraPlan(
        reflection={
            "key": "Mirror",
            "plane": (0.0, 1.0, 0.0, 0.0),
            "size_mode": 1,
            "width": 16,
            "height": 9,
            "source_draw_index": 0,
            "draw_index": 16,
        },
        source_scene=field,
        caster_scene=base,
        source_camera=dict(camera),
        cull_projection=np.eye(4, dtype=np.float32),
        camera=dict(camera),
        scopes={},
        reflected_scopes={},
    )
    shadow = {
        "key": "shadow",
        "settings": SimpleNamespace(draw_index=0),
    }
    camera_plan = StagePresentationCameraPlan(
        default_camera=dict(camera),
        base_camera=dict(camera),
        field_camera=dict(camera),
        instance_cameras={
            "MainScene": dict(camera),
            "BgScene": dict(camera),
        },
        draw_cameras={"MainScene": dict(camera)},
        field_scopes={object(): dict(camera)},
        base_scopes={object(): dict(camera)},
        reflections=(reflection_plan,),
        rims=(
            StageRimCameraPlan(
                key="rim",
                scene=field,
                source="MainScene",
                source_camera=dict(camera),
                scope_incoming=dict(camera),
                scope_cameras={object(): dict(camera)},
                min_diff=0.125,
                rim_mask=3,
            ),
        ),
        shadows=(
            StageShadowCameraPlan(
                shadow=shadow,
                caster_scene=field,
                caster_role="field",
                source_camera=dict(camera),
            ),
        ),
        missing=("camera missing",),
    )

    class _FakeRewind:
        def sample(self, tick: int, fraction: float, presentation_changed=False):
            assert tick == 224
            assert fraction == 0.0
            return [field, base]

    monkeypatch.setattr(
        module,
        "create_stage_rewind",
        lambda _build: _FakeRewind(),
    )
    monkeypatch.setattr(
        module,
        "stage_presentation_cameras",
        lambda _field, _base, _incoming: camera_plan,
    )
    monkeypatch.setattr(
        module,
        "stage_wind",
        lambda _scene: StageWind(
            enabled=True,
            vector=np.asarray((1.0, 0.0, 0.0), dtype=np.float32),
            matrix=np.ones(9, dtype=np.float32),
            direction=np.asarray((1.0, 1.0, 1.0), dtype=np.float32),
        ),
    )
    monkeypatch.setattr(
        module,
        "stage_lighting",
        lambda _scene: {"lights": []},
    )
    monkeypatch.setattr(
        module,
        "stage_post_filters",
        lambda _scene, _nodes: [{"kind": "bloom", "pass": 24}],
    )

    state = compile_device_state(
        (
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
            (24, 128),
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
        ),
        "stage-provider",
    )
    draw = StageGpuDraw(
        label="compiled Stage draw",
        pass_index=24,
        key=0x100,
        depth=0.0,
        program=SimpleNamespace(get=lambda _name, _default=None: None),
        state=state,
        executor=lambda _context: None,
    )
    frame = StageGpuFrame(
        draws=(draw,),
        mirror=StageMirrorPass((0.0, 1.0, 0.0, 0.0), (draw,)),
    )
    compiler = _Compiler(
        StageFrameResult(frame=frame, skipped={"backend skipped": "detail"})
    )
    textures = {"background": object()}
    cube = object()
    provider = StageGpuFrameProvider(
        pack=_pack(),
        textures=textures,
        cube_textures=(cube,),
        compiler=compiler,
        read_camera=lambda _seconds, _width, _height: _camera(),
        read_field_options=lambda: (),
        build_scenes=lambda _environment, _viewport, _held: (field, base),
    )
    context = object()
    framebuffer = object()
    gpu_gl = object()
    device_state = object()
    sampler_cache = object()
    provider.bind_context(
        context=context,
        framebuffer=framebuffer,
        gpu_gl=gpu_gl,
        device_state=device_state,
        sampler_cache=sampler_cache,
        width=16,
        height=16,
    )

    compiled = provider(0.0)

    assert compiled is frame
    assert compiler.bindings == [
        {
            "context": context,
            "framebuffer": framebuffer,
            "gpu_gl": gpu_gl,
            "device_state": device_state,
            "sampler_cache": sampler_cache,
            "width": 16,
            "height": 16,
        }
    ]
    request = compiler.requests[0]
    assert request.field.role == "field"
    assert request.base.role == "base"
    assert tuple(node.record.type for node in request.field.primitives2d) == (200,)
    assert tuple(node.record.type for node in request.base.primitives2d) == (6001020,)
    assert tuple(node.record.type for node in request.field.solids) == (
        100,
        204,
        106,
    )
    assert tuple(node.record.type for node in request.field.models) == (6001001,)
    assert tuple(node.record.type for node in request.field.particles) == (6001008,)
    assert tuple(node.record.type for node in request.field.star_particles) == (205,)
    assert tuple(node.record.type for node in request.field.ribbons) == (103,)
    assert tuple(node.record.type for node in request.base.models) == (6001010,)
    assert tuple(node.record.type for node in request.base.star_particles) == (209,)
    assert tuple(node.record.type for node in request.base.ribbons) == (102,)
    assert request.cameras.instance_cameras["MainScene"]["position"] == (
        3.0,
        5.0,
        7.0,
    )
    assert request.cameras.draw_cameras["MainScene"]["position"] == (
        3.0,
        5.0,
        7.0,
    )
    assert request.resources.textures == textures
    assert request.resources.cube_textures == frozenset((cube,))
    assert request.lighting == {"lights": []}
    assert request.wind.graphics_clock == 224.0
    assert request.shadows[0].caster_scene is field
    assert request.shadows[0].history_reset is True
    assert request.reflections[0].width == 16
    assert request.reflections[0].height == 16
    assert request.rims[0].mask_width == 2
    assert request.rims[0].mask_height == 2
    assert request.post.tick == 224
    assert request.post.reset is True
    assert request.post.filters == ({"kind": "bloom", "pass": 24},)
    assert provider.diagnostics.listed_key.splitlines() == [
        "camera missing",
        "detail",
        "scene missing",
    ]
    provider.dispose()
    provider.dispose()
    assert compiler.disposed == 1


def test_stage_gpu_provider_hidden_background_and_invalid_compiler_result(
    monkeypatch,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu import (
        StageGpuFrame,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_basic import (
        StageWind,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_provider import (
        StageGpuFrameProvider,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StagePresentationCameraPlan,
    )

    module = __import__(
        "nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_provider",
        fromlist=["*"],
    )
    field = _scene(0, "MainScene", ())
    base = _scene(16, "BgScene", ())
    camera = _camera()
    empty_cameras = StagePresentationCameraPlan(
        default_camera=dict(camera),
        base_camera=dict(camera),
        field_camera=dict(camera),
        instance_cameras={},
        draw_cameras={},
        field_scopes={},
        base_scopes={},
        reflections=(),
        rims=(),
        shadows=(),
        missing=(),
    )

    class _FakeRewind:
        def sample(self, _tick: int, _fraction: float, presentation_changed=False):
            return [field, base]

    monkeypatch.setattr(
        module,
        "create_stage_rewind",
        lambda _build: _FakeRewind(),
    )
    monkeypatch.setattr(
        module,
        "stage_presentation_cameras",
        lambda _field, _base, _incoming: empty_cameras,
    )
    monkeypatch.setattr(
        module,
        "stage_wind",
        lambda _scene: StageWind(
            enabled=False,
            vector=np.zeros(3, dtype=np.float32),
            matrix=np.zeros(9, dtype=np.float32),
            direction=np.zeros(3, dtype=np.float32),
        ),
    )
    monkeypatch.setattr(
        module,
        "stage_lighting",
        lambda _scene: {"lights": []},
    )
    monkeypatch.setattr(
        module,
        "stage_post_filters",
        lambda _scene, _nodes: [],
    )
    visible = False
    compiler = _Compiler(StageGpuFrame(()))
    provider = StageGpuFrameProvider(
        pack=_pack(),
        textures={},
        compiler=compiler,
        read_visible=lambda: visible,
        build_scenes=lambda _environment, _viewport, _held: (field, base),
    )
    provider.bind_context(
        context=object(),
        framebuffer=object(),
        gpu_gl=object(),
        device_state=object(),
        sampler_cache=object(),
        width=16,
        height=16,
    )
    assert provider(60.0) is None
    assert compiler.requests == []
    visible = True
    provider(0.0)
    assert len(compiler.requests) == 1
    compiler.result = object()
    with pytest.raises(TypeError, match=r"StageFrameResult|StageGpuFrame"):
        provider(0.0)


def test_stage_gpu_provider_attaches_after_upload_and_owns_compiler_dispose():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_provider import (
        StageGpuFrameProvider,
    )

    first = _Compiler(SimpleNamespace())
    second = _Compiler(SimpleNamespace())
    third = _Compiler(SimpleNamespace())
    pack11 = _pack()
    pack11.meta = SimpleNamespace(id=11)
    pack12 = _pack()
    pack12.meta = SimpleNamespace(id=12)
    provider = StageGpuFrameProvider()
    context = object()
    provider.bind_context(
        context=context,
        framebuffer="fbo",
        gpu_gl="gpu",
        device_state="state",
        sampler_cache="samplers",
        width=16,
        height=9,
    )
    assert not provider.ready
    assert provider.diagnostics.read().messages == ()
    assert provider(0.0) is None

    provider.attach_presentation(
        pack=pack11,
        textures={"first": object()},
        compiler=first,
        cube_textures=(object(),),
    )
    assert provider.ready
    assert provider.diagnostics.read().stage_id == 11
    assert first.bindings == [
        {
            "context": context,
            "framebuffer": "fbo",
            "gpu_gl": "gpu",
            "device_state": "state",
            "sampler_cache": "samplers",
            "width": 16,
            "height": 9,
        }
    ]
    provider.diagnostics.refresh(({"first missing"},), {"old": "old skipped"})
    assert provider.diagnostics.read().messages == (
        "first missing",
        "old skipped",
    )

    provider.attach_presentation(
        pack=pack12,
        textures={"second": object()},
        compiler=second,
    )
    assert first.disposed == 1
    assert provider.diagnostics.read().stage_id == 12
    assert provider.diagnostics.read().messages == ()
    assert len(second.bindings) == 1

    provider.detach_presentation()
    assert not provider.ready
    assert second.disposed == 1
    provider.detach_presentation()
    assert second.disposed == 1

    provider.attach_presentation(
        pack=pack12,
        textures={},
        compiler=third,
    )
    provider.dispose()
    assert third.disposed == 1
    assert not provider.ready
    with pytest.raises(RuntimeError, match="已关闭"):
        provider(0.0)


def test_stage_gpu_provider_retains_disabled_effect_keys_and_resets_histories(
    monkeypatch,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu import (
        StageGpuFrame,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_nodes_basic import (
        StageWind,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_provider import (
        StageGpuFrameProvider,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StageReflectionCameraPlan,
        StagePresentationCameraPlan,
    )

    module = __import__(
        "nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_provider",
        fromlist=["*"],
    )
    field = _scene(0, "MainScene", ())
    base = _scene(16, "BgScene", ())
    base.class_state["shadow.scene"] = {
        "sun": {"owners": 1, "light": None},
    }
    base.class_state["reflection"] = {
        "mirror": {"owners": 1, "value": None},
    }
    camera = _camera()
    active = [True]
    reflection_plan = StageReflectionCameraPlan(
        reflection={
            "key": "mirror",
            "plane": (0.0, 1.0, 0.0, 0.0),
            "size_mode": 0,
            "width": 16,
            "height": 9,
            "source_draw_index": 0,
            "draw_index": 16,
        },
        source_scene=field,
        caster_scene=base,
        source_camera=dict(camera),
        cull_projection=np.eye(4, dtype=np.float32),
        camera=dict(camera),
        scopes={},
        reflected_scopes={},
    )

    def cameras(_field, _base, _incoming):
        return StagePresentationCameraPlan(
            default_camera=dict(camera),
            base_camera=dict(camera),
            field_camera=dict(camera),
            instance_cameras={"MainScene": dict(camera), "BgScene": dict(camera)},
            draw_cameras={"MainScene": dict(camera)},
            field_scopes={},
            base_scopes={},
            reflections=(reflection_plan,) if active[0] else (),
            rims=(),
            shadows=(),
            missing=(),
        )

    class _Rewind:
        def sample(self, _tick: int, _fraction: float, presentation_changed=False):
            return [field, base]

    monkeypatch.setattr(module, "create_stage_rewind", lambda _build: _Rewind())
    monkeypatch.setattr(module, "stage_presentation_cameras", cameras)
    monkeypatch.setattr(
        module,
        "stage_wind",
        lambda _scene: StageWind(
            enabled=False,
            vector=np.zeros(3, dtype=np.float32),
            matrix=np.zeros(9, dtype=np.float32),
            direction=np.zeros(3, dtype=np.float32),
        ),
    )
    monkeypatch.setattr(module, "stage_lighting", lambda _scene: {"lights": []})
    monkeypatch.setattr(module, "stage_post_filters", lambda *_args: [])
    compiler = _Compiler(StageGpuFrame(()))
    provider = StageGpuFrameProvider(
        pack=_pack(),
        textures={},
        compiler=compiler,
        build_scenes=lambda _environment, _viewport, _held: (field, base),
    )
    provider.bind_context(
        context=object(),
        framebuffer=object(),
        gpu_gl=object(),
        device_state=object(),
        sampler_cache=object(),
        width=16,
        height=9,
    )

    provider(0.0)
    request = compiler.requests[-1]
    assert request.shadow_keys == ("sun",)
    assert request.reflection_keys == ("mirror",)
    assert request.reflections[0].width == 16
    sizing = provider._reflection_sizing["mirror"]
    assert sizing._state is not None

    active[0] = False
    provider(0.0)
    request = compiler.requests[-1]
    assert request.shadow_keys == ("sun",)
    assert request.reflection_keys == ("mirror",)
    assert request.shadows == ()
    assert request.reflections == ()
    assert provider._reflection_sizing["mirror"] is sizing
    assert sizing._state is not None

    provider.reset_history()
    provider(0.0)
    assert provider._reflection_sizing["mirror"] is sizing
    assert sizing._state is None
    assert compiler.requests[-1].plan.history_reset is True

    active[0] = True
    provider(0.0)
    assert sizing._state is not None
    assert compiler.requests[-1].reflections[0].width == 16
