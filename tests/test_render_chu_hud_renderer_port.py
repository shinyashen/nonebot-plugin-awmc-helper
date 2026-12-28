"""落雪 HUD GL renderer 的 target、material run 与纹理合同迁移。"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest


class _Handle:
    def __init__(self, label: str) -> None:
        self.label = label


class _RecordingGl:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[object, ...]]] = []
        self.counter = 1

    def _record(self, name: str, *args: object) -> None:
        self.calls.append((name, args))

    def _create(self, kind: str):
        value = _Handle(f"{kind}#{self.counter}")
        self.counter += 1
        return value

    def get_shader_parameter(self, *_args):
        return True

    def get_program_parameter(self, *_args):
        return True

    def get_parameter(self, _name):
        return 8

    def get_attrib_location(self, _program, attribute):
        return attribute

    def get_uniform_location(self, _program, uniform):
        return uniform

    def create_program(self):
        return self._create("program")

    def create_shader(self, _kind):
        return self._create("shader")

    def delete_program(self, value):
        self._record("delete_program", value)

    def delete_shader(self, value):
        self._record("delete_shader", value)

    def shader_source(self, *_args):
        self._record("shader_source", *_args)

    def compile_shader(self, *_args):
        self._record("compile_shader", *_args)

    def get_shader_info_log(self, *_args):
        return ""

    def attach_shader(self, *_args):
        self._record("attach_shader", *_args)

    def link_program(self, *_args):
        self._record("link_program", *_args)

    def get_program_info_log(self, *_args):
        return ""

    def create_texture(self):
        return self._create("texture")

    def delete_texture(self, value):
        self._record("delete_texture", value)

    def bind_texture(self, *_args):
        self._record("bind_texture", *_args)

    def tex_parameteri(self, *_args):
        self._record("tex_parameteri", *_args)

    def pixel_store_i(self, *_args):
        self._record("pixel_store_i", *_args)

    def tex_image_2d(self, *args):
        self._record("tex_image_2d", *args)

    def create_sampler(self):
        return self._create("sampler")

    def delete_sampler(self, value):
        self._record("delete_sampler", value)

    def sampler_parameter_i(self, *_args):
        self._record("sampler_parameter_i", *_args)

    def bind_sampler(self, *_args):
        self._record("bind_sampler", *_args)

    def create_vertex_array(self):
        return self._create("vao")

    def delete_vertex_array(self, value):
        self._record("delete_vertex_array", value)

    def bind_vertex_array(self, *_args):
        self._record("bind_vertex_array", *_args)

    def create_buffer(self):
        return self._create("buffer")

    def delete_buffer(self, value):
        self._record("delete_buffer", value)

    def bind_buffer(self, *_args):
        self._record("bind_buffer", *_args)

    def buffer_data(self, *_args):
        self._record("buffer_data", *_args)

    def enable_vertex_attrib_array(self, *_args):
        self._record("enable_vertex_attrib_array", *_args)

    def vertex_attrib_pointer(self, *_args):
        self._record("vertex_attrib_pointer", *_args)

    def create_framebuffer(self):
        return self._create("framebuffer")

    def delete_framebuffer(self, value):
        self._record("delete_framebuffer", value)

    def bind_framebuffer(self, *_args):
        self._record("bind_framebuffer", *_args)

    def framebuffer_texture_2d(self, *_args):
        self._record("framebuffer_texture_2d", *_args)

    def create_renderbuffer(self):
        return self._create("renderbuffer")

    def delete_renderbuffer(self, value):
        self._record("delete_renderbuffer", value)

    def bind_renderbuffer(self, *_args):
        self._record("bind_renderbuffer", *_args)

    def renderbuffer_storage_multisample(self, *_args):
        self._record("renderbuffer_storage_multisample", *_args)

    def framebuffer_renderbuffer(self, *_args):
        self._record("framebuffer_renderbuffer", *_args)

    def tex_storage_2d(self, *_args):
        self._record("tex_storage_2d", *_args)

    def is_enabled(self, _capability):
        return False

    def enable(self, *_args):
        self._record("enable", *_args)

    def disable(self, *_args):
        self._record("disable", *_args)

    def color_mask(self, *_args):
        self._record("color_mask", *_args)

    def blend_color(self, *_args):
        self._record("blend_color", *_args)

    def blend_equation_separate(self, *_args):
        self._record("blend_equation_separate", *_args)

    def blend_func_separate(self, *_args):
        self._record("blend_func_separate", *_args)

    def viewport(self, *_args):
        self._record("viewport", *_args)

    def clear_color(self, *_args):
        self._record("clear_color", *_args)

    def clear(self, *_args):
        self._record("clear", *_args)

    def use_program(self, *_args):
        self._record("use_program", *_args)

    def active_texture(self, *_args):
        self._record("active_texture", *_args)

    def uniform_matrix_4fv(self, *_args):
        self._record("uniform_matrix_4fv", *_args)

    def uniform_1i(self, *_args):
        self._record("uniform_1i", *_args)

    def uniform_2f(self, *_args):
        self._record("uniform_2f", *_args)

    def uniform_1f(self, *_args):
        self._record("uniform_1f", *_args)

    def draw_arrays(self, *_args):
        self._record("draw_arrays", *_args)

    def buffer_sub_data(self, *_args):
        self._record("buffer_sub_data", *_args)

    def blit_framebuffer(self, *_args):
        self._record("blit_framebuffer", *_args)


def _material(**overrides):
    values = {
        "texture": 0,
        "sampling": None,
        "blend": 0,
        "secondary": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _scene(materials):
    return SimpleNamespace(
        meta=SimpleNamespace(
            view=SimpleNamespace(width=1920, height=1080),
            textures=[
                SimpleNamespace(
                    id="a",
                    width=4,
                    height=4,
                    channels=None,
                ),
                SimpleNamespace(
                    id="b",
                    width=4,
                    height=4,
                    channels=None,
                ),
            ],
            materials=materials,
            fonts=[],
            primitives=SimpleNamespace(count=0, offset=0),
            gauge_limit=12000,
            slots=[],
        ),
        capacity=4,
    )


def _geometry(materials):
    count = len(materials)
    return SimpleNamespace(
        count=count,
        positions=np.zeros(count * 18, dtype=np.float32),
        uvs=np.zeros(count * 12, dtype=np.float32),
        secondary_uvs=np.zeros(count * 12, dtype=np.float32),
        multiply=np.zeros(count * 24, dtype=np.uint8),
        add=np.zeros(count * 24, dtype=np.uint8),
        materials=np.asarray(materials, dtype=np.uint16),
    )


def _images():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_renderer import (  # noqa: E501
        HudTextureImage,
    )

    return [
        HudTextureImage(4, 4, bytes(64)),
        HudTextureImage(4, 4, bytes(64)),
    ]


def test_hud_renderer_material_runs_blending_textures_and_target_state():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        hud_renderer as hr,
    )

    gl = _RecordingGl()
    renderer = hr.create_hud_renderer(
        gl,
        _scene(
            [
                _material(),
                _material(blend=3, texture=1),
                _material(blend=4, texture=-1),
                _material(
                    sampling=SimpleNamespace(
                        min_filter="nearest",
                        mag_filter="nearest",
                        wrap_s="clamp",
                        wrap_t="clamp",
                    ),
                    secondary=SimpleNamespace(
                        texture=1,
                        blend_mode=12,
                        sampling=None,
                    ),
                ),
            ]
        ),
        _images(),
        mobile=False,
    )
    assert (
        "pixel_store_i",
        (hr.UNPACK_PREMULTIPLY_ALPHA_WEBGL, False),
    ) in gl.calls
    assert ("pixel_store_i", (hr.UNPACK_FLIP_Y_WEBGL, False)) in gl.calls
    assert (
        "pixel_store_i",
        (hr.UNPACK_COLORSPACE_CONVERSION_WEBGL, hr.NONE),
    ) in gl.calls
    renderer.resize(640, 360)
    assert ("tex_storage_2d", (hr.TEXTURE_2D, 1, hr.RGBA8, 640, 360)) in gl.calls
    gl.calls.clear()
    renderer.draw(_geometry([0, 0, 1, 2, 2, 2, 3, 0]), 1)
    draws = [args for name, args in gl.calls if name == "draw_arrays"]
    assert draws == [
        (hr.TRIANGLES, 0, 12),
        (hr.TRIANGLES, 12, 6),
        (hr.TRIANGLES, 18, 18),
        (hr.TRIANGLES, 36, 6),
        (hr.TRIANGLES, 42, 6),
    ]
    blends = [args for name, args in gl.calls if name == "blend_func_separate"]
    assert blends == [
        (hr.ONE, hr.ONE_MINUS_SRC_ALPHA, hr.ONE, hr.ONE_MINUS_SRC_ALPHA),
        (hr.SRC_ALPHA, hr.ONE_MINUS_SRC_ALPHA, hr.ONE, hr.ONE_MINUS_SRC_ALPHA),
        (hr.SRC_ALPHA, hr.ONE, hr.ONE, hr.ONE_MINUS_SRC_ALPHA),
        (hr.ONE, hr.ONE_MINUS_SRC_ALPHA, hr.ONE, hr.ONE_MINUS_SRC_ALPHA),
        (hr.ONE, hr.ONE_MINUS_SRC_ALPHA, hr.ONE, hr.ONE_MINUS_SRC_ALPHA),
    ]
    assert [args for name, args in gl.calls if name == "active_texture"][:10] == [
        (hr.TEXTURE0 + 1,),
        (hr.TEXTURE0,),
        (hr.TEXTURE0 + 1,),
        (hr.TEXTURE0,),
        (hr.TEXTURE0 + 1,),
        (hr.TEXTURE0,),
        (hr.TEXTURE0 + 1,),
        (hr.TEXTURE0,),
        (hr.TEXTURE0 + 1,),
        (hr.TEXTURE0,),
    ]
    assert [
        args[1]
        for name, args in gl.calls
        if name == "uniform_1i" and args[0] == "uPremultiplied"
    ] == [1, 0, 0, 1, 1]
    assert [
        args[1]
        for name, args in gl.calls
        if name == "uniform_1i" and args[0] == "uTextured"
    ] == [1, 1, 0, 1, 1]
    assert [
        args[1]
        for name, args in gl.calls
        if name == "uniform_1i" and args[0] == "uSecondaryBlendMode"
    ] == [0, 0, 0, 12, 0]
    assert ("uniform_2f", ("uScreenParam", 960, 540)) in gl.calls
    assert ("viewport", (0, 0, 640, 360)) in gl.calls


def test_hud_renderer_revision_msaa_composite_replace_and_dispose():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        hud_renderer as hr,
    )

    gl = _RecordingGl()
    renderer = hr.create_hud_renderer(
        gl,
        _scene([_material(texture=1)]),
        [_images()[0], hr.HudTextureImage(2, 2, bytes(16))],
        mobile=False,
    )
    uploads = [args for name, args in gl.calls if name == "tex_image_2d"]
    assert uploads[-1][-1] == bytes(16)
    renderer.resize(640, 360)
    assert next(
        args[1:]
        for name, args in gl.calls
        if name == "renderbuffer_storage_multisample"
    ) == (4, hr.RGBA8, 640, 360)

    def clears() -> int:
        return sum(name == "clear" for name, _ in gl.calls)

    renderer.draw(_geometry([0]), 1)
    renderer.draw(_geometry([0]), 1)
    assert clears() == 1
    renderer.draw(_geometry([0]), 2)
    assert clears() == 2
    renderer.resize(640, 360)
    renderer.draw(_geometry([0]), 2)
    assert clears() == 2
    renderer.resize(800, 450)
    renderer.draw(_geometry([0]), 2)
    assert clears() == 3

    gl.calls.clear()
    renderer.composite()
    assert next(args for name, args in gl.calls if name == "blend_func_separate") == (
        hr.ONE,
        hr.ONE_MINUS_SRC_ALPHA,
        hr.ONE,
        hr.ONE_MINUS_SRC_ALPHA,
    )
    assert (
        "bind_framebuffer",
        (hr.FRAMEBUFFER, None),
    ) not in gl.calls
    assert [args for name, args in gl.calls if name == "draw_arrays"] == [
        (hr.TRIANGLES, 0, 3)
    ]

    gl.calls.clear()
    renderer.replace_texture(1, hr.HudTextureImage(8, 2, bytes(64)))
    replacement = [args for name, args in gl.calls if name == "tex_image_2d"]
    assert replacement[-1][-1] == bytes(64)
    renderer.draw(_geometry([0]), 2)
    assert sum(name == "clear" for name, _ in gl.calls) == 1

    renderer.dispose()
    assert sum(name == "delete_program" for name, _ in gl.calls) >= 2


def test_hud_renderer_mobile_msaa_missing_texture_and_luminance_alpha():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        hud_renderer as hr,
    )

    mobile_gl = _RecordingGl()
    mobile = hr.create_hud_renderer(
        mobile_gl,
        _scene([_material()]),
        _images(),
        mobile=True,
    )
    mobile.resize(640, 360)
    assert any(
        name == "renderbuffer_storage_multisample" and args[1] == 2
        for name, args in mobile_gl.calls
    )

    with pytest.raises(ValueError, match="b missing"):
        hr.create_hud_renderer(
            _RecordingGl(),
            _scene([_material(texture=1)]),
            [_images()[0], None],
        )

    gl = _RecordingGl()
    scene = _scene([_material(texture=0), _material(texture=1)])
    scene.meta.textures[0].channels = "luminance-alpha"
    scene.meta.textures[1].channels = "luminance-alpha"
    decoded = object()
    renderer = hr.create_hud_renderer(
        gl,
        scene,
        [decoded, _images()[1]],
        mobile=False,
    )
    assert any(
        name == "tex_image_2d" and args[2] == hr.RG8 and args[-1] is None
        for name, args in gl.calls
    )
    assert (
        "draw_arrays",
        (hr.TRIANGLES, 0, 3),
    ) in gl.calls
    assert any(
        name == "tex_image_2d"
        and args[2] == hr.RG8
        and isinstance(args[-1], bytes)
        and len(args[-1]) == 32
        for name, args in gl.calls
    )
    renderer.resize(640, 360)
    gl.calls.clear()
    renderer.draw(_geometry([0, 1]), 1)
    assert [
        args[1]
        for name, args in gl.calls
        if name == "uniform_1i" and args[0] == "uLuminanceAlpha"
    ] == [1, 1]
    gl.calls.clear()
    normal = hr.create_hud_renderer(
        _RecordingGl(),
        _scene([_material()]),
        _images(),
        mobile=False,
    )
    normal.resize(640, 360)
    normal_gl = normal._gl
    normal_gl.calls.clear()
    normal.draw(_geometry([0]), 1)
    assert (
        "uniform_1i",
        ("uLuminanceAlpha", 0),
    ) in normal_gl.calls
    assert hr.luminance_alpha_pixels(
        np.asarray([10, 10, 10, 200, 255, 255, 255, 0], dtype=np.uint8)
    ).tolist() == [10, 200, 255, 0]


def test_hud_renderer_accepts_typed_scene_meta_and_texture_contracts():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_scene import (
        HudView,
        HudTexture,
        HudMaterial,
        HudSceneMeta,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_renderer import (  # noqa: E501
        HudTextureImage,
        create_hud_renderer,
    )

    meta = HudSceneMeta(
        view=HudView(1920, 1080),
        textures=(
            HudTexture(
                "panel",
                2,
                2,
                {"kind": "packed", "offset": 0, "length": 16},
            ),
        ),
        materials=(HudMaterial(texture=0, blend=0),),
        fonts=(),
        primitives={"count": 0, "offset": 0},
        gauge_limit=12000,
        slots=(),
    )
    scene = SimpleNamespace(meta=meta, capacity=0)
    gl = _RecordingGl()
    renderer = create_hud_renderer(
        gl,
        scene,
        [HudTextureImage(2, 2, bytes([10, 20, 30, 255] * 4))],
        mobile=False,
    )
    assert len(renderer._textures) == 1
    assert renderer._materials[0]["texture"] is renderer._textures[0]
    renderer.dispose()
