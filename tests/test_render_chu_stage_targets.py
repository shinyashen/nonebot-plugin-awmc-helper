# ruff: noqa: E501
"""Stage reflection/shadow target 的复用、参数与失败清理测试。"""

from __future__ import annotations

from dataclasses import dataclass

import pytest


@dataclass(frozen=True)
class _Handle:
    kind: str
    identifier: int


class _GL:
    def __init__(
        self,
        *,
        complete: bool = True,
        floating: bool = True,
        fail_framebuffer: bool = False,
    ) -> None:
        self.complete = complete
        self.floating = floating
        self.fail_framebuffer = fail_framebuffer
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.constants: dict[str, int] = {}
        self.constant_values: dict[str, int] = {}
        self.identifier = 0
        self.active = 0
        self.bindings: dict[int, object] = {}
        self.framebuffer_target = None
        self.attached: dict[object, object] = {}
        self.feedback: list[bool] = []

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        if name.isupper() or ("_" in name and name.replace("_", "").isupper()):
            if name not in self.constants:
                self.constants[name] = 0x1000 + len(self.constants) * 0x100
                self.constant_values[name] = self.constants[name]
            return self.constants[name]

        def call(*args: object) -> object:
            self.calls.append((name, args))
            if name.startswith("create"):
                if name == "createFramebuffer" and self.fail_framebuffer:
                    return None
                self.identifier += 1
                return _Handle(name, self.identifier)
            if name == "getExtension":
                return object() if self.floating else None
            if name == "checkFramebufferStatus":
                return self.FRAMEBUFFER_COMPLETE if self.complete else 0
            if name == "activeTexture":
                self.active = int(args[0])
            elif name == "bindTexture":
                self.bindings[self.active] = args[1]
            elif name == "bindFramebuffer":
                self.framebuffer_target = args[1]
            elif name == "framebufferTexture2D":
                self.attached[self.framebuffer_target] = args[3]
            elif name == "clear":
                self.feedback.append(
                    self.attached.get(self.framebuffer_target) in self.bindings.values()
                )
            return None

        return call


def test_reflection_target_retains_size_reuses_unbinds_and_hdr_transitions():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_presentation import (
        StageReflectionSizing,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_reflection_target import (
        create_stage_reflection_target,
    )

    sizing = StageReflectionSizing()
    sized = sizing.update(1920, 1080, 2, 512, 512)
    assert (sized.width, sized.height) == (960, 540)
    sized = sizing.update(1280, 720, 2, 512, 512)
    assert (sized.width, sized.height) == (960, 540)
    sized = sizing.update(1280, 720, 2, 256, 512)
    assert (sized.width, sized.height) == (640, 360)
    sizing.reset()
    sized = sizing.update(1920, 1080, 2, 256, 512)
    assert (sized.width, sized.height) == (960, 540)

    gl = _GL()
    target = create_stage_reflection_target(gl)
    first = target.begin(640, 360)
    parameters = [args for name, args in gl.calls if name == "texParameteri"]
    assert parameters == [
        (gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR),
        (gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR),
        (gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.MIRRORED_REPEAT),
        (gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.MIRRORED_REPEAT),
    ]
    assert gl.feedback == [False]
    gl.activeTexture(gl.TEXTURE0 + 7)
    gl.bindTexture(gl.TEXTURE_2D, first)
    assert target.begin(640, 360) is first
    second = target.begin(320, 180)
    assert second is not first
    second_begin = next(
        index
        for index, (name, args) in enumerate(gl.calls)
        if name == "deleteTexture" and args == (first,)
    )
    assert gl.calls[second_begin - 1] == (
        "bindTexture",
        (gl.TEXTURE_2D, None),
    )
    assert gl.calls[second_begin - 2] == (
        "activeTexture",
        (gl.TEXTURE0 + 7,),
    )
    assert all(not value for value in gl.feedback)

    floating = target.begin(64, 32, True)
    assert floating is not second
    same_floating = target.begin(64, 32, True)
    assert same_floating is floating
    normalized = target.begin(64, 32, False)
    assert normalized is not floating
    formats = [args[2] for name, args in gl.calls if name == "texStorage2D"]
    assert formats == [gl.RGBA8, gl.RGBA8, gl.RGBA16F, gl.RGBA8]
    gl.floating = False
    with pytest.raises(RuntimeError, match="half-float"):
        target.begin(64, 32, True)
    target.dispose()
    for create_name, delete_name in (
        ("createTexture", "deleteTexture"),
        ("createFramebuffer", "deleteFramebuffer"),
        ("createRenderbuffer", "deleteRenderbuffer"),
    ):
        created = sum(name == create_name for name, _args in gl.calls)
        deleted = sum(
            name == delete_name and args[0] is not None for name, args in gl.calls
        )
        assert created == 4
        assert deleted == created


def test_reflection_target_cleans_partial_allocation_on_incomplete_framebuffer():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_reflection_target import (
        create_stage_reflection_target,
    )

    gl = _GL(complete=False)
    target = create_stage_reflection_target(gl)
    with pytest.raises(RuntimeError, match="incomplete"):
        target.begin(640, 360)
    for method in (
        "deleteTexture",
        "deleteFramebuffer",
        "deleteRenderbuffer",
    ):
        assert (
            len(
                [
                    args
                    for name, args in gl.calls
                    if name == method and args[0] is not None
                ]
            )
            == 1
        )
    target.dispose()


def test_mirror_device_state_preserves_none_and_rewrites_face_culling():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_device_state import (
        CULL,
        mirror_device_state,
        compile_device_state,
    )

    commands = (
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
        (22, 1),
        (52, 0),
        (174, 0),
        (168, 15),
        (8, 3),
    )
    for value, expected in ((1, 1), (2, 3), (3, 3)):
        state = compile_device_state(
            tuple(
                (slot, value if slot == CULL else current) for slot, current in commands
            ),
            f"mirror-{value}",
        )
        mirrored = mirror_device_state(state)
        assert mirrored.values[CULL] == expected
        assert state.values[CULL] == value
        assert mirror_device_state(state) is mirrored


def test_shadow_targets_clear_rim_reuse_prefix_and_release_retired_cascades():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_shadow_targets import (
        create_stage_shadow_targets,
    )

    gl = _GL()
    targets = create_stage_shadow_targets(gl)
    first = targets.begin(0, 512, 256)
    clear_index = next(
        index for index, (name, _args) in enumerate(gl.calls) if name == "clear"
    )
    assert next(args for name, args in gl.calls if name == "texStorage2D") == (
        gl.TEXTURE_2D,
        1,
        gl.DEPTH_COMPONENT16,
        514,
        258,
    )
    assert gl.calls[clear_index - 3 : clear_index + 2] == [
        ("depthMask", (True,)),
        ("clearDepth", (1.0,)),
        ("disable", (gl.SCISSOR_TEST,)),
        ("clear", (gl.DEPTH_BUFFER_BIT,)),
        ("viewport", (1, 1, 512, 256)),
    ]
    assert targets.begin(0, 512, 256) is first
    second = targets.begin(1, 512, 256)
    assert second is not first
    assert len([1 for name, _ in gl.calls if name == "createTexture"]) == 2
    targets.begin(0, 256, 128)
    assert (
        len(
            [
                args
                for name, args in gl.calls
                if name == "deleteTexture" and args[0] is not None
            ]
        )
        == 2
    )
    targets.dispose()
    assert (
        len(
            [
                args
                for name, args in gl.calls
                if name == "deleteTexture" and args[0] is not None
            ]
        )
        == 3
    )


@pytest.mark.parametrize(
    "options",
    [{"complete": False}, {"fail_framebuffer": True}],
)
def test_shadow_target_allocation_failure_cleans_partial_resources(options):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_shadow_targets import (
        create_stage_shadow_targets,
    )

    gl = _GL(**options)
    targets = create_stage_shadow_targets(gl)
    with pytest.raises(RuntimeError, match="Stage shadow: target"):
        targets.begin(1, 512, 512)
    assert (
        len(
            [
                args
                for name, args in gl.calls
                if name == "deleteTexture" and args[0] is not None
            ]
        )
        == 1
    )
    targets.dispose()


def test_shadow_targets_retain_prefix_and_release_retired_cascades_before_reuse():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_shadow_targets import (
        create_stage_shadow_targets,
    )

    gl = _GL()
    targets = create_stage_shadow_targets(gl)
    textures = [targets.begin(index, 64, 64) for index in range(3)]
    targets.resize(1)
    deleted = [
        args[0]
        for name, args in gl.calls
        if name == "deleteTexture" and args[0] is not None
    ]
    assert deleted == textures[1:]
    assert targets.begin(0, 64, 64) is textures[0]
    assert targets.begin(1, 64, 64) is not textures[1]
    targets.resize(0)
    assert (
        len(
            [
                args
                for name, args in gl.calls
                if name == "deleteTexture" and args[0] is not None
            ]
        )
        == 4
    )
    targets.dispose()
