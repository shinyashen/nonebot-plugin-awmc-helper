# ruff: noqa: E501
"""落雪 Stage post target、pass 与生命周期协议的合成合同。

来源：maimai-prober-frontend commit
``c51d089593d211e877a6deaa283f2fc13ae2f739``，
``stage/render/post/{postKit,stagePost}.test.ts``。
"""

from __future__ import annotations

import re
from typing import Any
from dataclasses import dataclass

import numpy as np
import pytest

_COMMIT = "c51d089593d211e877a6deaa283f2fc13ae2f739"
_POST = "packages/chunithm-chart-engine/src/stage/render/post"


@dataclass(frozen=True, slots=True)
class _Handle:
    kind: str
    id: int


@dataclass(frozen=True, slots=True)
class _Location:
    name: str


@dataclass(slots=True)
class _Call:
    name: str
    args: tuple[Any, ...]
    result: Any = None


class _RecordingGl:
    def __init__(
        self,
        incomplete_at: int = 0,
        *,
        shader_failure: str | None = None,
        scissor: bool = False,
    ) -> None:
        self.incomplete_at = incomplete_at
        self.shader_failure = shader_failure
        self.scissor = scissor
        self.calls: list[_Call] = []
        self.created: list[_Handle] = []
        self.deleted: list[_Handle] = []
        self.events: list[Any] = []
        self.draws: list[dict[str, Any]] = []
        self.attached: dict[Any, Any] = {}
        self.depth_attached: dict[Any, Any] = {}
        self.storage: list[int] = []
        self.shader_sources: list[str] = []
        self._constants: dict[str, int] = {}
        self._next = 1
        self._checks = 0
        self._bound: Any = "screen"
        self._viewport = ""
        self._unit = 0
        self._units: dict[int, Any] = {}
        self._shaders: list[_Handle] = []

    def _constant(self, name: str) -> int:
        if name not in self._constants:
            self._constants[name] = 0x1000 + len(self._constants)
        return self._constants[name]

    def __getattr__(self, name: str):
        if name.isupper():
            return self._constant(name)
        if name.startswith("create_"):
            return lambda *_args: self._create(name[7:])
        if name.startswith("delete_"):
            return lambda handle=None, *_args: self._delete(handle)
        return lambda *args: self._invoke(name, *args)

    def _create(self, kind: str) -> _Handle:
        handle = _Handle(kind, self._next)
        self._next += 1
        self.created.append(handle)
        self.calls.append(_Call(f"create_{kind}", (), handle))
        if kind == "shader":
            self._shaders.append(handle)
        return handle

    def _delete(self, handle: Any) -> None:
        self.calls.append(_Call("delete", (handle,)))
        if isinstance(handle, _Handle):
            self.deleted.append(handle)

    def _invoke(self, name: str, *args: Any) -> Any:
        call = _Call(name, args)
        self.calls.append(call)
        if name == "get_extension":
            return True
        if name == "shader_source":
            self.shader_sources.append(str(args[1]))
            return None
        if name == "get_shader_parameter":
            if self.shader_failure == "vertex":
                return args[0] is not self._shaders[0]
            if self.shader_failure == "fragment":
                return len(self._shaders) < 2 or args[0] is not self._shaders[1]
            return True
        if name in {
            "get_shader_info_log",
            "get_program_info_log",
        }:
            return ""
        if name == "get_program_parameter":
            return self.shader_failure != "link"
        if name == "check_framebuffer_status":
            self._checks += 1
            return (
                0
                if self.incomplete_at and self._checks == self.incomplete_at
                else self.FRAMEBUFFER_COMPLETE
            )
        if name == "get_uniform_location":
            return _Location(str(args[1]))
        if name == "get_parameter":
            return 4
        if name == "is_enabled":
            return self.scissor and args[0] == self.SCISSOR_TEST
        if name == "bind_framebuffer":
            self._bound = "screen" if args[1] is None else args[1]
            return None
        if name == "framebuffer_texture_2d":
            target = (
                self.depth_attached
                if args[1] == self.DEPTH_STENCIL_ATTACHMENT
                else self.attached
            )
            target[self._bound] = args[3]
            return None
        if name == "framebuffer_renderbuffer":
            self.depth_attached[self._bound] = args[3]
            return None
        if name == "viewport":
            self._viewport = f"{args[2]}x{args[3]}"
            return None
        if name == "active_texture":
            self._unit = int(args[0]) - self.TEXTURE0
            return None
        if name == "bind_texture":
            self._units[self._unit] = args[1]
            return None
        if name == "draw_arrays":
            self.events.append(self._bound)
            self.draws.append(
                {
                    "target": self._bound,
                    "size": self._viewport,
                    "input": self._units.get(0),
                    "inputs": [self._units.get(index) for index in range(4)],
                }
            )
            return None
        if name == "tex_storage_2d":
            self.storage.append(int(args[2]))
        return None

    def bound(self) -> Any:
        return self._bound

    def calls_named(self, name: str) -> list[_Call]:
        return [call for call in self.calls if call.name == name]

    def reset_log(self) -> None:
        self.calls.clear()
        self.events.clear()
        self.draws.clear()


def _fail_program(failure: str):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_post_program,
    )

    gl = _RecordingGl(0, shader_failure=failure)
    with pytest.raises(
        RuntimeError,
        match="program link failed"
        if failure == "link"
        else "shader compilation failed",
    ):
        create_post_program(gl, "void main(){}")
    created_programs = [item for item in gl.created if item.kind == "program"]
    assert len(created_programs) == 1
    assert set(gl.deleted) == set(gl.created)
    for handle in gl.created:
        assert gl.deleted.count(handle) == 1


@pytest.mark.parametrize("failure", ["vertex", "fragment", "link"])
def test_post_program_releases_program_and_shaders_on_failure(failure):
    """来源：postKit.test.ts，program/shader 失败清理。"""
    _fail_program(failure)


def test_post_surface_releases_handles_when_target_incomplete():
    """来源：postKit.test.ts，target creation failure。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_post_surface,
    )

    gl = _RecordingGl(1)
    with pytest.raises(RuntimeError, match="incomplete"):
        create_post_surface(gl, 32, 16, gl.RGBA16F)
    assert gl.deleted == [gl.created[1], gl.created[0]]


def test_mlaa_pass_releases_first_target_when_second_fails():
    """来源：postKit.test.ts，第二 AA target 失败释放。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_mlaa_pass,
    )

    gl = _RecordingGl(2)
    pass_ = create_stage_mlaa_pass(gl)
    source = {"texture": object()}
    mlaa = {"pass": 20, "distance": 9, "threshold": 0.1}
    with pytest.raises(RuntimeError, match="incomplete"):
        pass_.apply(mlaa, source, None, 64, 32)
    targets = [
        handle for handle in gl.created if handle.kind in {"texture", "framebuffer"}
    ]
    assert len(targets) == 4
    for handle in targets:
        assert gl.deleted.count(handle) == 1
    pass_.dispose()
    for handle in gl.created:
        assert gl.deleted.count(handle) == 1


def _dof_camera() -> dict[str, Any]:
    return {
        "position": (0.0, 0.0, 0.0),
        "target": (0.0, 0.0, -1.0),
        "up": (0.0, 1.0, 0.0),
        "fovDegrees": 45.0,
        "aspect": 2.0,
        "parallel": False,
        "view": (0.0,) * 16,
        "projection": (0.0,) * 16,
        "viewProjection": (0.0,) * 16,
    }


def test_dof_pass_releases_partial_targets_before_retry_and_reuses():
    """来源：postKit.test.ts，DOF partial cleanup/retry。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_dof_pass,
    )

    gl = _RecordingGl(3)
    pass_ = create_stage_dof_pass(gl)
    dof = {
        "pass": 20,
        "autofocus": False,
        "focusNoBlur": False,
        "divisor": 2,
        "values": (100.0, 50.0, 0.0, 50.0, 0.0, 1000.0),
    }
    camera = _dof_camera()
    camera["projection"] = (0.0,) * 12 + (1.0, 0.0, 0.0) + (0.0,) * 2 + (0.0,)
    texture = object()
    scene = {
        "texture": texture,
        "width": 64,
        "height": 32,
        "internalFormat": gl.RGBA8,
    }
    snapshot = {"texture": texture, "framebuffer": object()}
    with pytest.raises(RuntimeError, match="incomplete"):
        pass_.apply(dof, camera, scene, snapshot, texture, None)
    targets = [
        handle for handle in gl.created if handle.kind in {"texture", "framebuffer"}
    ]
    assert len(targets) == 6
    assert set(gl.deleted) == set(targets)

    pass_.apply(dof, camera, scene, snapshot, texture, None)
    count = len(gl.created)
    pass_.apply(dof, camera, scene, snapshot, texture, None)
    assert len(gl.created) == count
    assert gl.storage == [gl.RGBA8] * 6
    pass_.apply(
        dof,
        camera,
        {**scene, "internalFormat": gl.RGBA16F},
        snapshot,
        texture,
        None,
    )
    assert gl.storage == [gl.RGBA8] * 6 + [gl.RGBA16F] * 3
    pass_.dispose()
    for handle in gl.created:
        assert gl.deleted.count(handle) == 1


_BLOOM2 = {
    "pass": 10,
    "toneMode": 1,
    "blueShift": False,
    "starCount": 0,
    "starRotation": 0,
    "starLength": 1,
    "starRetinaRatio": 0,
    "starRange": 1,
    "starIntensity": 1,
    "starOffset": 0,
    "starShift": (0.0, 0.0, 0.0),
    "bloomRetinaRatio": 0,
    "bloomRange": 0.5,
    "bloomLevelRange": 0.1,
    "bloomIntensity": 1,
    "bloomOffset": 0,
    "bloomShift": (0.0, 0.0, 0.0),
    "toneRetinaRatio": 0,
    "toneRetinaSpeed": 0.1,
    "toneMiddleGray": 0.18,
    "shoulderStrength": 0,
    "linearStrength": 0,
    "linearAngle": 0,
    "toeStrength": 0,
    "toeNumerator": 0,
    "toeDenominator": 1,
    "whitePoint": 1,
}
_BLOOM = {
    "glow": True,
    "range": 1,
    "intensity": 1,
    "attenuation": 1,
    "shift": (0.0, 0.0, 0.0),
    "starCount": 4,
    "starRotation": 45,
    "starRange": 1,
    "starIntensity": 1,
    "starLength": 1.5,
    "starAttenuation": 1,
    "starShift": (0.0, 0.0, 0.0),
}
_DOF_FILTER = {
    "kind": "dof",
    "pass": 20,
    "dof": {
        "pass": 20,
        "autofocus": True,
        "focusNoBlur": False,
        "divisor": 4,
        "values": (1000.0, 1000.0, 0.0, 1000.0, 0.0, 100000.0),
    },
}


def _filter(kind: str, **values: Any) -> dict[str, Any]:
    return {"kind": kind, "pass": 20, **values}


def _stage_post_frame(filters: list[dict[str, Any]], width: int, height: int):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_post,
    )

    gl = _RecordingGl()
    post = create_stage_post(gl)
    post.begin(width, height)
    gl.events.clear()
    post.end(filters, None)
    return gl, post, list(gl.events)


def test_stage_post_preserves_hdr_targets():
    """来源：stagePost.test.ts，HDR colour targets。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_post,
    )

    gl = _RecordingGl()
    post = create_stage_post(gl)
    post.begin(64, 36)
    post.end(
        [
            _filter(
                "fxaa3",
                fxaa3={"pass": 20, "repeat": True},
            )
        ],
        None,
    )
    color_targets = gl.calls_named("tex_storage_2d")
    # scene 与 FXAA repeat 的 aux 都是 RGBA16F；FXAA 自身的 surface 不在此处分配。
    assert len(color_targets) == 2
    assert all(call.args[2] == gl.RGBA16F for call in color_targets)
    post.dispose()


def test_stage_post_mlaa_draws_three_passes_and_ends_screen():
    """来源：stagePost.test.ts，MLAA 三 pass。"""
    _gl, post, events = _stage_post_frame(
        [
            _filter(
                "mlaa",
                mlaa={"pass": 20, "distance": 33, "threshold": 0.1},
            )
        ],
        64,
        36,
    )
    assert len(events) == 3
    assert events[0] != "screen"
    assert events[1] != "screen"
    assert events[0] != events[1]
    assert events[2] == "screen"
    post.dispose()


def test_stage_post_fxaa_draws_once_to_destination():
    """来源：stagePost.test.ts，FXAA 单 pass。"""
    _, post, events = _stage_post_frame(
        [
            _filter(
                "fxaa3",
                fxaa3={"pass": 20, "repeat": False},
            )
        ],
        64,
        36,
    )
    assert events == ["screen"]
    post.dispose()


def test_stage_post_repeated_fxaa_reads_first_result_before_screen():
    """来源：stagePost.test.ts，FXAA repeat handoff。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_post,
    )

    gl = _RecordingGl()
    post = create_stage_post(gl)
    post.begin(64, 36)
    post.end(
        [
            _filter(
                "fxaa3",
                fxaa3={"pass": 20, "repeat": True},
            )
        ],
        None,
    )
    draws = [draw for draw in gl.draws if draw["target"] != "screen"]
    assert len(gl.draws) == 2
    assert gl.draws[0]["target"] != "screen"
    assert gl.draws[1]["target"] == "screen"
    assert gl.draws[1]["input"] == gl.attached[gl.draws[0]["target"]]
    assert draws[0]["input"] != gl.draws[1]["input"]
    post.dispose()


def test_stage_post_nonlast_filter_pingpongs_to_other_surface():
    """来源：stagePost.test.ts，filter ping-pong。"""
    _, post, events = _stage_post_frame(
        [
            _filter(
                "fxaa3",
                fxaa3={"pass": 20, "repeat": False},
            ),
            _filter(
                "color2",
                color2={
                    "enabled": True,
                    "colorSaturation": (1.0, 1.0, 1.0, 1.0),
                    "brightnessContrastGammaPower": (0.0, 1.0, 1.0, 1.0),
                },
            ),
        ],
        64,
        36,
    )
    assert len(events) == 2
    assert events[0] != "screen"
    assert events[1] == "screen"
    post.dispose()


def test_stage_post_after_draws_filtered_then_copies_to_destination():
    """来源：stagePost.test.ts，after draws into filtered image。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_post,
    )

    gl = _RecordingGl()
    post = create_stage_post(gl)
    post.begin(64, 36)
    scene_depth = gl.depth_attached[gl.bound()]
    gl.events.clear()
    post.end(
        [
            _filter(
                "color2",
                color2={
                    "enabled": True,
                    "colorSaturation": (1.0, 1.0, 1.0, 1.0),
                    "brightnessContrastGammaPower": (0.0, 1.0, 1.0, 1.0),
                },
            )
        ],
        None,
        lambda: gl.draw_arrays(gl.TRIANGLES, 0, 3),
    )
    assert len(gl.events) == 3
    assert gl.events[0] != "screen"
    assert gl.events[1] == gl.events[0]
    assert gl.events[2] == "screen"
    assert gl.depth_attached[gl.events[1]] == scene_depth
    post.dispose()


def test_stage_post_dof_chain_between_filters_never_samples_attached_target():
    """来源：stagePost.test.ts，DOF chain between filters。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_post,
    )

    gl = _RecordingGl()
    post = create_stage_post(gl)
    post.begin(64, 36)
    scene_target = gl.bound()
    scene_depth = gl.depth_attached[scene_target]
    gl.draws.clear()
    filters = [
        _filter(
            "fxaa3",
            fxaa3={"pass": 19, "repeat": False},
        ),
        _DOF_FILTER,
        _filter(
            "fxaa3",
            fxaa3={"pass": 21, "repeat": False},
        ),
    ]
    post.end(
        filters,
        None,
        lambda: gl.draw_arrays(gl.TRIANGLES, 0, 3),
        _dof_camera(),
    )
    assert len(gl.calls_named("blit_framebuffer")) == 1
    assert len(gl.draws) == 11
    assert [draw["size"] for draw in gl.draws[1:6]] == ["16x9"] * 5
    assert gl.draws[1]["input"] == gl.attached[gl.draws[0]["target"]]
    assert gl.draws[6]["input"] == gl.attached[gl.draws[0]["target"]]
    assert gl.draws[7]["input"] == gl.attached[gl.draws[6]["target"]]
    assert gl.draws[8]["input"] == gl.attached[gl.draws[7]["target"]]
    for draw in gl.draws[:9]:
        assert gl.attached.get(draw["target"]) not in draw["inputs"]
    assert gl.draws[9]["target"] == gl.draws[8]["target"]
    assert gl.depth_attached[gl.draws[9]["target"]] == scene_depth
    assert gl.draws[10]["target"] == "screen"
    post.dispose()


def test_stage_post_dof_requires_camera():
    """来源：stagePost.test.ts，camera unavailable。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_post,
    )

    gl = _RecordingGl()
    post = create_stage_post(gl)
    post.begin(64, 36)
    with pytest.raises(RuntimeError, match="camera is unavailable"):
        post.end([_DOF_FILTER], None)
    post.dispose()


def test_stage_post_nearest_depth_sampler_releases_dof_targets_on_resize():
    """来源：stagePost.test.ts，nearest depth / resize release。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_post,
    )

    gl = _RecordingGl()
    post = create_stage_post(gl)
    persistent = [
        call.result
        for call in gl.calls
        if call.name in {"create_texture", "create_framebuffer"}
        and call.result is not None
    ]
    post.begin(64, 36)
    post.end([_DOF_FILTER], None, None, _dof_camera())
    dof_storage = [
        call for call in gl.calls_named("tex_storage_2d") if call.args[3] == 16
    ]
    assert len(dof_storage) == 3
    assert all(
        call.args
        == (
            gl.TEXTURE_2D,
            1,
            gl.RGBA16F,
            16,
            9,
        )
        for call in dof_storage
    )
    nearest = [
        call.args[0]
        for call in gl.calls_named("sampler_parameter_i")
        if call.args[1] == gl.TEXTURE_MAG_FILTER and call.args[2] == gl.NEAREST
    ]
    assert nearest
    assert any(
        call.args[0] == 1 and call.args[1] in nearest
        for call in gl.calls_named("bind_sampler")
    )
    old_targets = [
        call.result
        for call in gl.calls
        if call.name in {"create_texture", "create_framebuffer"}
        and call.result is not None
        and call.result not in persistent
    ]
    post.begin(32, 16)
    post.end([_DOF_FILTER], None, None, _dof_camera())
    for target in old_targets:
        assert gl.deleted.count(target) == 1
    post.dispose()
    created = [
        call.result
        for call in gl.calls
        if call.name in {"create_texture", "create_framebuffer"}
        and call.result is not None
    ]
    for target in created:
        assert gl.deleted.count(target) == 1


def test_stage_post_releases_partial_scene_and_retries():
    """来源：stagePost.test.ts，partial scene cleanup/retry。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_post,
    )

    gl = _RecordingGl(1)
    post = create_stage_post(gl)
    before = len(gl.calls)
    with pytest.raises(RuntimeError, match="incomplete"):
        post.begin(64, 36)
    operations = gl.calls[before:]
    for kind in ("texture", "framebuffer", "renderbuffer"):
        assert len([call for call in operations if call.name == f"create_{kind}"]) == 1
        assert (
            len(
                [
                    call
                    for call in operations
                    if call.name == "delete"
                    and isinstance(call.args[0], _Handle)
                    and call.args[0].kind == kind
                ]
            )
            == 1
        )
    after_failure = len(gl.calls)
    post.begin(64, 36)
    post.dispose()
    for kind in ("texture", "framebuffer", "renderbuffer"):
        created = next(
            call.result
            for call in gl.calls[after_failure:]
            if call.name == f"create_{kind}"
        )
        assert gl.deleted.count(created) == 1


def test_stage_post_reuses_depth_buffer_and_replaces_on_resize():
    """来源：stagePost.test.ts，depth buffer reuse/resize。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_post,
    )

    gl = _RecordingGl()
    post = create_stage_post(gl)
    post.begin(64, 36)
    first = gl.depth_attached[gl.bound()]
    post.begin(64, 36)
    assert gl.depth_attached[gl.bound()] is first
    post.begin(32, 18)
    assert gl.depth_attached[gl.bound()] is not first
    assert len(gl.calls_named("create_renderbuffer")) == 2
    assert len([call for call in gl.deleted if call.kind == "renderbuffer"]) == 1
    post.dispose()
    assert len([call for call in gl.deleted if call.kind == "renderbuffer"]) == 2


def test_stage_post_snapshots_depth_once_until_resize_with_scissor_guard():
    """来源：stagePost.test.ts，snapshot depth cache/scissor。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_post,
    )

    gl = _RecordingGl(0, scissor=True)
    post = create_stage_post(gl)
    post.begin(64, 36)
    scene = gl.bound()
    scene_depth = gl.depth_attached[scene]
    depth = post.snapshot_depth()
    assert gl.depth_attached[gl.bound()] == scene_depth
    texture_creates = len(gl.calls_named("create_texture"))
    assert post.snapshot_depth() is depth
    assert len(gl.calls_named("create_texture")) == texture_creates
    assert [call.args for call in gl.calls_named("blit_framebuffer")] == [
        (
            0,
            0,
            64,
            36,
            0,
            0,
            64,
            36,
            gl.DEPTH_BUFFER_BIT,
            gl.NEAREST,
        )
    ] * 2
    blit_index = next(
        index for index, call in enumerate(gl.calls) if call.name == "blit_framebuffer"
    )
    disable_index = next(
        index
        for index, call in enumerate(gl.calls)
        if call.name == "disable" and call.args[0] == gl.SCISSOR_TEST
    )
    enable_index = next(
        index
        for index, call in enumerate(gl.calls)
        if call.name == "enable" and call.args[0] == gl.SCISSOR_TEST
    )
    assert disable_index < blit_index < enable_index
    post.begin(32, 18)
    assert gl.deleted.count(depth) == 1
    assert post.snapshot_depth() is not depth
    post.dispose()
    assert gl.deleted.count(depth) == 1


def test_stage_post_incomplete_depth_snapshot_cleans_and_retries_without_scene_rebuild():
    """来源：stagePost.test.ts，snapshot failure retry。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_post,
    )

    gl = _RecordingGl(2)
    post = create_stage_post(gl)
    post.begin(64, 36)
    scene = gl.bound()
    with pytest.raises(RuntimeError, match="depth snapshot is incomplete"):
        post.snapshot_depth()
    textures = gl.calls_named("create_texture")
    framebuffers = gl.calls_named("create_framebuffer")
    failed_texture = textures[-1].result
    failed_framebuffer = framebuffers[-1].result
    assert gl.deleted.count(failed_texture) == 1
    assert gl.deleted.count(failed_framebuffer) == 1
    assert post.snapshot_depth() is not failed_texture
    assert gl.bound() is scene
    assert len(gl.calls_named("create_renderbuffer")) == 1
    post.dispose()


_BLOOM_FILTERS = {
    "bloom": _filter("bloom", bloom=_BLOOM),
    "bloom2": _filter("bloom2", bloom2=_BLOOM2),
}


def test_stage_post_bloom2_exposure_holds_and_reseeds_without_reallocating():
    """来源：stagePost.test.ts，exposure tick/seek。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_post,
    )

    gl = _RecordingGl()
    post = create_stage_post(gl)

    def render(tick: int, reset: bool = False, width: int = 960, height: int = 540):
        post.begin(width, height, {"tick": tick, "reset": reset})
        gl.draws.clear()
        post.end([_BLOOM_FILTERS["bloom2"]], None)
        return [draw for draw in gl.draws if draw["size"] == "1x1"]

    first = render(824, True)
    assert len(first) == 2
    assert first[1]["inputs"][1] == gl.attached[first[0]["target"]]
    assert render(824) == []
    advance = render(825)
    assert len(advance) == 1
    assert advance[0]["inputs"][1] == gl.attached[first[1]["target"]]
    allocated = len(gl.calls_named("create_texture"))
    assert len(render(824, True)) == 2
    assert len(gl.calls_named("create_texture")) == allocated
    assert render(824) == []
    assert len(render(824, True)) == 2
    assert len(render(824, False, 1920, 1080)) == 2
    post.dispose()
    for call in gl.calls_named("create_texture"):
        assert gl.deleted.count(call.result) == 1


def test_stage_post_bloom2_retina_adapts_by_ticks_and_resets_backwards():
    """来源：stagePost.test.ts，retina adaptation/backwards tick。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_post,
    )

    gl = _RecordingGl()
    post = create_stage_post(gl)

    def render(tick: int, reset: bool = False) -> float | None:
        post.begin(960, 540, {"tick": tick, "reset": reset})
        gl.calls.clear()
        gl.draws.clear()
        post.end([_BLOOM_FILTERS["bloom2"]], None)
        retina = False
        speeds: list[float] = []
        for call in gl.calls:
            if call.name == "viewport":
                retina = call.args[2] == 1 and call.args[3] == 1
            if (
                retina
                and call.name == "uniform4fv"
                and getattr(call.args[0], "name", None) == "shaderParam0"
            ):
                speeds.append(float(call.args[1][0]))
        return speeds[-1] if speeds else None

    speed = _BLOOM2["toneRetinaSpeed"]
    assert render(100, True) == pytest.approx(float(np.float32(speed)))
    assert render(101) == pytest.approx(float(np.float32(speed)))
    assert render(105) == pytest.approx(float(np.float32(1.0 - (1.0 - speed) ** 4)))
    render(105)
    assert len([draw for draw in gl.draws if draw["size"] == "1x1"]) == 0
    render(100)
    assert len([draw for draw in gl.draws if draw["size"] == "1x1"]) == 2
    post.dispose()


def test_stage_post_bloom_routes_authored_single_pass_streaks():
    """来源：stagePost.test.ts，single-pass streak executor。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_post,
    )

    gl = _RecordingGl()
    post = create_stage_post(gl)
    post.begin(960, 540)
    post.end(
        [
            _filter(
                "bloom",
                bloom={
                    **_BLOOM,
                    "starCount": -1,
                    "stars": [
                        {
                            "rotation": 20,
                            "length": 0.5,
                            "twoPass": False,
                        }
                    ],
                },
            )
        ],
        None,
    )
    shaders = gl.shader_sources
    assert any(
        "vec2 ofs=parameters[0].xy*argument.xy*vec2(1.0,-1.0);" in source
        for source in shaders
    )
    assert not any("outputColor=color/8.0;" in source for source in shaders)
    assert any(
        call.name == "blend_equation" and call.args[0] == gl.MAX for call in gl.calls
    )
    post.dispose()


def _bloom_size_frame(kind: str, width: int, height: int):
    gl = _RecordingGl()
    # 直接构造 stagePost，避免 helper 归零 created draw 后再丢失 attached。
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_runtime import (
        create_stage_post,
    )

    post = create_stage_post(gl)
    post.begin(width, height)
    target = gl.bound()
    scene = gl.attached.get(target)
    gl.draws.clear()
    post.end([_BLOOM_FILTERS[kind]], None)
    return gl, post, list(gl.draws), scene, target


def _sizes(draws, source: str, replacement: str):
    return [replacement if draw["size"] == source else draw["size"] for draw in draws]


@pytest.mark.parametrize("kind", ["bloom", "bloom2"])
def test_stage_post_glow_at_4k_matches_1080p_from_downsampled_copy(kind):
    """来源：stagePost.test.ts，4K glow at 1080p。"""
    _ref_gl, ref_post, reference, ref_scene, _ = _bloom_size_frame(
        kind,
        1920,
        1080,
    )
    assert reference[0]["input"] == ref_scene
    large_gl, large_post, large, scene, target = _bloom_size_frame(
        kind,
        3840,
        2160,
    )
    copy, *glow = large
    assert copy["size"] == "1920x1080"
    assert copy["input"] == scene
    assert glow[0]["input"] == large_gl.attached.get(copy["target"])
    assert _sizes(
        glow,
        "3840x2160",
        "4K",
    ) == _sizes(reference, "1920x1080", "4K")
    onto = (
        [draw for draw in glow if draw["target"] == target]
        if kind == "bloom"
        else [draw for draw in glow if draw["target"] == "screen"]
    )
    assert len(onto) == 1
    assert onto[0]["size"] == "3840x2160"
    assert isinstance(onto[0]["input"], _Handle)
    if kind == "bloom2":
        assert onto[0]["input"] == scene
    ref_post.dispose()
    large_post.dispose()


@pytest.mark.parametrize("kind", ["bloom", "bloom2"])
def test_stage_post_glow_on_smaller_canvas_reads_own_image(kind):
    """来源：stagePost.test.ts，smaller canvas glow。"""
    _, ref_post, reference, _, _ = _bloom_size_frame(kind, 1920, 1080)
    _gl, post, small, scene, _ = _bloom_size_frame(kind, 1280, 720)
    assert small[0]["input"] == scene
    assert _sizes(small, "1280x720", "S") == _sizes(
        reference,
        "1920x1080",
        "S",
    )
    ref_post.dispose()
    post.dispose()


@pytest.mark.parametrize("kind", ["bloom", "bloom2"])
def test_stage_post_glow_other_aspect_at_1080_height(kind):
    """来源：stagePost.test.ts，other aspect 1080。"""
    _, ref_post, reference, _, _ = _bloom_size_frame(kind, 1080, 1080)
    _, post, large, _, _ = _bloom_size_frame(kind, 2160, 2160)
    assert _sizes(large[1:], "2160x2160", "N") == _sizes(
        reference,
        "1080x1080",
        "N",
    )
    ref_post.dispose()
    post.dispose()


def test_filter_shader_sources_have_no_integer_literals():
    """来源：stagePost.test.ts，filter shader source hygiene。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_post_pixels import (
        FXAA3_SHADER,
        MLAA_EDGE_SHADER,
        MLAA_BLEND_SHADER,
        mlaa_weight_shader,
    )

    sources = {
        "edge": MLAA_EDGE_SHADER,
        "weight9": mlaa_weight_shader(9),
        "weight33": mlaa_weight_shader(33),
        "blend": MLAA_BLEND_SHADER,
        "fxaa3": FXAA3_SHADER,
    }
    for name, source in sources.items():
        stripped = re.sub(
            r"\d+(?:\.\d*)?[eE][+-]?\d+",
            "F",
            source,
        )
        assert (
            re.search(
                r"(?<![\w.])\d+(?![\w.])",
                stripped,
            )
            is None
        ), name
