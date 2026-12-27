"""Stage GL executor 默认入口与绑定缓存合同。"""

from __future__ import annotations

from types import SimpleNamespace


def test_default_stage_uploader_factory_composes_uploader_and_compiler(monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        stage_gpu_texture,
        stage_gpu_compiler,
        stage_gpu_executor,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_service import (  # noqa: E501
        resolve_stage_uploader_factory,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_compiler import (  # noqa: E501
        StageFrameCompiler,
        _upload_stage_resources,
        create_stage_resource_uploader,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation_runtime import (  # noqa: E501
        StageCleanupStack,
        StageUploadedPresentation,
    )

    assert resolve_stage_uploader_factory()() is _upload_stage_resources
    assert callable(create_stage_resource_uploader())

    disposed = []

    expected_textures = {"base": object()}
    expected_cubes = (object(),)

    class TextureSet:
        textures = expected_textures
        cube_textures = expected_cubes

        def dispose(self):
            disposed.append("textures")

    class Executor:
        def __init__(self, pack, textures, cubes):
            self.arguments = (pack, textures, cubes)

        def dispose(self):
            disposed.append("executor")

    monkeypatch.setattr(
        stage_gpu_texture,
        "create_native_stage_texture_gl",
        lambda: object(),
    )
    monkeypatch.setattr(
        stage_gpu_texture,
        "upload_stage_texture_pack",
        lambda _gl, _pack: TextureSet(),
    )
    monkeypatch.setattr(stage_gpu_executor, "StageGlExecutor", Executor)
    cleanup = StageCleanupStack()
    context = SimpleNamespace(
        pack=object(),
        textures=object(),
        cleanup=cleanup,
    )
    uploaded = stage_gpu_compiler._upload_stage_resources(context)
    assert isinstance(uploaded, StageUploadedPresentation)
    assert isinstance(uploaded.stage_compiler, StageFrameCompiler)
    assert uploaded.uploaded_textures is expected_textures
    assert uploaded.cube_textures is expected_cubes
    cleanup.release()
    assert disposed == ["executor", "textures"]


def test_executor_resolve_draw_binding_dispatches_and_caches_by_key():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_gpu_executor import (  # noqa: E501
        StageGlExecutor,
    )

    executor = object.__new__(StageGlExecutor)
    executor._draw_bindings = {}
    calls = []
    executor._draw_primitive2d = lambda packet, context: calls.append(
        ("primitive2d", packet, context)
    )
    executor._draw_effect_packet = lambda packet, context: calls.append(
        ("effect", packet, context)
    )
    executor._draw_model_packet = lambda packet, context: calls.append(
        ("model", packet, context)
    )
    for category, expected in (
        ("primitive2d", "primitive2d"),
        ("solid", "effect"),
        ("particle", "effect"),
        ("star", "effect"),
        ("model", "model"),
        ("instanced", "model"),
    ):
        packet = SimpleNamespace(binding_key=f"key:{category}", category=category)
        binding = executor.resolve_draw_binding(packet)
        assert binding is executor.resolve_draw_binding(packet)
        binding(packet, object())
        assert calls[-1][0] == expected
