"""depth/color snapshot 结构化 WebGL 目标的合同测试。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest


class DepthFake:
    READ_FRAMEBUFFER_BINDING = 1
    DRAW_FRAMEBUFFER_BINDING = 2
    SCISSOR_TEST = 3
    FRAMEBUFFER = 4
    DEPTH_BITS = 5
    STENCIL_BITS = 6
    TEXTURE_2D = 7
    DEPTH24_STENCIL8 = 8
    DEPTH_STENCIL = 9
    UNSIGNED_INT_24_8 = 10
    TEXTURE_BASE_LEVEL = 11
    TEXTURE_MAX_LEVEL = 12
    DRAW_FRAMEBUFFER = 13
    DEPTH_STENCIL_ATTACHMENT = 14
    NONE = 15
    FRAMEBUFFER_COMPLETE = 16
    DEPTH_BUFFER_BIT = 17
    NEAREST = 18
    TEXTURE_BINDING_2D = 19
    READ_FRAMEBUFFER = 20
    REPEAT = 21
    TEXTURE_WRAP_S = 22
    TEXTURE_WRAP_T = 23
    TEXTURE_MIN_FILTER = 24
    TEXTURE_MAG_FILTER = 25

    def __init__(self) -> None:
        self.canvas = SimpleNamespace(width=32, height=16)
        self.calls: list[tuple[object, ...]] = []
        self.read = object()
        self.draw = object()
        self.texture_before = object()
        self.current_texture = object()

    def create_texture(self):
        return object()

    def create_sampler(self):
        return object()

    def create_framebuffer(self):
        return object()

    def sampler_parameteri(self, *args):
        self.calls.append(("sampler", *args))

    def get_parameter(self, name):
        return {
            self.READ_FRAMEBUFFER_BINDING: self.read,
            self.DRAW_FRAMEBUFFER_BINDING: self.draw,
            self.DEPTH_BITS: 24,
            self.STENCIL_BITS: 8,
            self.TEXTURE_BINDING_2D: self.texture_before,
        }[name]

    def is_enabled(self, capability):
        return capability == self.SCISSOR_TEST

    def bind_framebuffer(self, target, framebuffer):
        self.calls.append(("bind_fb", target, framebuffer))

    def bind_texture(self, target, texture):
        self.calls.append(("bind_tex", target, texture))

    def tex_image_2d(self, *args):
        self.calls.append(("tex_image", *args))

    def tex_parameteri(self, *args):
        self.calls.append(("tex_param", *args))

    def framebuffer_texture_2d(self, *args):
        self.calls.append(("fb_tex", *args))

    def draw_buffers(self, buffers):
        self.calls.append(("draw_buffers", tuple(buffers)))

    def check_framebuffer_status(self, target):
        return self.FRAMEBUFFER_COMPLETE

    def disable(self, capability):
        self.calls.append(("disable", capability))

    def enable(self, capability):
        self.calls.append(("enable", capability))

    def blit_framebuffer(self, *args):
        self.calls.append(("blit", *args))

    def delete_texture(self, texture):
        self.calls.append(("delete_tex", texture))

    def delete_sampler(self, sampler):
        self.calls.append(("delete_sampler", sampler))

    def delete_framebuffer(self, framebuffer):
        self.calls.append(("delete_fb", framebuffer))


def test_structural_depth_snapshot_resizes_blits_restores_and_disposes():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_depth_snapshot import (  # noqa: E501
        create_depth_snapshot,
    )

    target = DepthFake()
    snapshot = create_depth_snapshot(target)
    binding = snapshot.binding
    assert target.calls[:4] == [
        ("sampler", binding.sampler, target.TEXTURE_WRAP_S, target.REPEAT),
        ("sampler", binding.sampler, target.TEXTURE_WRAP_T, target.REPEAT),
        ("sampler", binding.sampler, target.TEXTURE_MIN_FILTER, target.NEAREST),
        ("sampler", binding.sampler, target.TEXTURE_MAG_FILTER, target.NEAREST),
    ]
    target.calls.clear()
    snapshot.capture(None, 16, 8, 2, 3)
    assert (
        "tex_image",
        target.TEXTURE_2D,
        0,
        target.DEPTH24_STENCIL8,
        16,
        8,
        0,
        target.DEPTH_STENCIL,
        target.UNSIGNED_INT_24_8,
        None,
    ) in target.calls
    assert ("draw_buffers", (target.NONE,)) in target.calls
    assert (
        "blit",
        2,
        3,
        18,
        11,
        0,
        0,
        16,
        8,
        target.DEPTH_BUFFER_BIT,
        target.NEAREST,
    ) in target.calls
    assert ("disable", target.SCISSOR_TEST) in target.calls
    assert target.calls[-2:] == [
        ("bind_tex", target.TEXTURE_2D, target.texture_before),
        ("enable", target.SCISSOR_TEST),
    ]
    target.calls.clear()
    snapshot.capture(None, 16, 8)
    assert not any(call[0] == "tex_image" for call in target.calls)
    snapshot.dispose()
    snapshot.dispose()
    assert sum(call[0] == "delete_tex" for call in target.calls) == 1
    with pytest.raises(RuntimeError, match="已释放"):
        snapshot.capture()


class ColorFake:
    DRAW_FRAMEBUFFER_BINDING = 1
    READ_FRAMEBUFFER_BINDING = 2
    TEXTURE_BINDING_2D = 3
    VIEWPORT = 4
    TEXTURE_MIN_FILTER = 5
    TEXTURE_MAG_FILTER = 6
    TEXTURE_WRAP_S = 7
    TEXTURE_WRAP_T = 8
    LINEAR = 9
    CLAMP_TO_EDGE = 10
    DRAW_FRAMEBUFFER = 11
    COLOR_ATTACHMENT0 = 12
    FRAMEBUFFER_ATTACHMENT_COMPONENT_TYPE = 13
    FLOAT = 14
    RGBA16F = 15
    RGBA8 = 16
    RGBA = 17
    HALF_FLOAT = 18
    UNSIGNED_BYTE = 19
    SCISSOR_TEST = 20
    FRAMEBUFFER_COMPLETE = 21
    COLOR_BUFFER_BIT = 22
    NEAREST = 23
    TEXTURE_2D = 24
    READ_FRAMEBUFFER = 25

    def __init__(self) -> None:
        self.framebuffer = object()
        self.read = object()
        self.previous = object()
        self.calls: list[tuple[object, ...]] = []

    def create_texture(self):
        return object()

    def create_sampler(self):
        return object()

    def create_framebuffer(self):
        return object()

    def sampler_parameteri(self, *args):
        self.calls.append(("sampler", *args))

    def get_parameter(self, name):
        return {
            self.VIEWPORT: (2, 4, 32, 16),
            self.DRAW_FRAMEBUFFER_BINDING: self.framebuffer,
            self.READ_FRAMEBUFFER_BINDING: self.read,
            self.TEXTURE_BINDING_2D: self.previous,
        }[name]

    def get_framebuffer_attachment_parameter(self, *args):
        return self.FLOAT

    def is_enabled(self, capability):
        return capability == self.SCISSOR_TEST

    def bind_framebuffer(self, *args):
        self.calls.append(("bind_fb", *args))

    def bind_texture(self, *args):
        self.calls.append(("bind_tex", *args))

    def tex_image_2d(self, *args):
        self.calls.append(("tex_image", *args))

    def framebuffer_texture_2d(self, *args):
        self.calls.append(("fb_tex", *args))

    def check_framebuffer_status(self, target):
        return self.FRAMEBUFFER_COMPLETE

    def disable(self, capability):
        self.calls.append(("disable", capability))

    def enable(self, capability):
        self.calls.append(("enable", capability))

    def blit_framebuffer(self, *args):
        self.calls.append(("blit", *args))

    def delete_texture(self, *args):
        self.calls.append(("delete_tex", *args))

    def delete_sampler(self, *args):
        self.calls.append(("delete_sampler", *args))

    def delete_framebuffer(self, *args):
        self.calls.append(("delete_fb", *args))


def test_structural_color_snapshot_selects_float_format_blits_and_reuses():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gpu_color_snapshot import (  # noqa: E501
        create_color_snapshot,
    )

    target = ColorFake()
    snapshot = create_color_snapshot(target)
    binding = snapshot.binding
    assert [call[1:] for call in target.calls] == [
        (binding.sampler, target.TEXTURE_MIN_FILTER, target.LINEAR),
        (binding.sampler, target.TEXTURE_MAG_FILTER, target.LINEAR),
        (binding.sampler, target.TEXTURE_WRAP_S, target.CLAMP_TO_EDGE),
        (binding.sampler, target.TEXTURE_WRAP_T, target.CLAMP_TO_EDGE),
    ]
    target.calls.clear()
    snapshot.capture()
    assert (
        "tex_image",
        target.TEXTURE_2D,
        0,
        target.RGBA16F,
        32,
        16,
        0,
        target.RGBA,
        target.HALF_FLOAT,
        None,
    ) in target.calls
    assert (
        "blit",
        2,
        4,
        34,
        20,
        0,
        0,
        32,
        16,
        target.COLOR_BUFFER_BIT,
        target.NEAREST,
    ) in target.calls
    assert ("enable", target.SCISSOR_TEST) in target.calls
    assert ("bind_fb", target.DRAW_FRAMEBUFFER, target.framebuffer) in target.calls[-3:]
    target.calls.clear()
    snapshot.capture()
    assert not any(call[0] == "tex_image" for call in target.calls)
    snapshot.dispose()
    snapshot.dispose()
    assert sum(call[0] == "delete_tex" for call in target.calls) == 1
    with pytest.raises(RuntimeError, match="已释放"):
        snapshot.capture()
