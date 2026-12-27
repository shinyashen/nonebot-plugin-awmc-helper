"""中二 GL 纹理 mip 与 Field sampler 状态契约。"""

from __future__ import annotations

from types import SimpleNamespace


class _FakeTexture:
    def __init__(self, calls: list[object]) -> None:
        self.calls = calls
        self.filter: object = None

    def write(self, data: bytes, *, level: int = 0) -> None:
        self.calls.append(("write", level, len(data)))

    def build_mipmaps(self, *, base: int = 0, max_level: int = 1000) -> None:
        self.calls.append(("build", base, max_level))


class _FakeContext:
    NEAREST = "nearest"
    LINEAR = "linear"
    NEAREST_MIPMAP_NEAREST = "nearest_mipmap_nearest"
    NEAREST_MIPMAP_LINEAR = "nearest_mipmap_linear"
    LINEAR_MIPMAP_NEAREST = "linear_mipmap_nearest"
    LINEAR_MIPMAP_LINEAR = "linear_mipmap_linear"

    def __init__(self, calls: list[object]) -> None:
        self.calls = calls

    def texture(self, size, components, *, dtype):
        self.calls.append(("texture", size, components, dtype))
        return _FakeTexture(self.calls)

    def sampler(self, **kwargs):
        self.calls.append(("sampler", kwargs))
        return _FakeSampler(self.calls)


class _FakeSampler:
    _glo = 17

    def __init__(self, calls: list[object]) -> None:
        self.calls = calls

    def release(self) -> None:
        self.calls.append(("release", self._glo))


class _FakeModerngl:
    NEAREST = "nearest"
    LINEAR = "linear"
    NEAREST_MIPMAP_NEAREST = "nearest_mipmap_nearest"
    NEAREST_MIPMAP_LINEAR = "nearest_mipmap_linear"
    LINEAR_MIPMAP_NEAREST = "linear_mipmap_nearest"
    LINEAR_MIPMAP_LINEAR = "linear_mipmap_linear"


def _renderer():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_renderer import (  # noqa: E501
        ChunithmGlRenderer,
    )

    renderer = object.__new__(ChunithmGlRenderer)
    renderer.calls = []
    renderer.ctx = _FakeContext(renderer.calls)
    renderer._mgl = _FakeModerngl
    renderer._owned = []
    renderer._samplers = {}
    return renderer


def _capture_gl_sampler_calls(monkeypatch) -> list[tuple[int, int, int]]:
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        gl_sampler,
    )

    calls: list[tuple[int, int, int]] = []
    monkeypatch.setattr(
        gl_sampler,
        "_gl_sampler_parameter_i_function",
        lambda: lambda handle, name, value: calls.append((handle, name, value)),
    )
    return calls


def test_ktx2_uploads_declared_mip_chain_without_generating_fake_levels():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Ktx2Image,
        Ktx2Level,
    )

    # 8x8, 4x4, 2x2 RGBA8；用可区分字节验证逐级原样写入。
    level0 = b"\x01" * (8 * 8 * 4)
    level1 = b"\x02" * (4 * 4 * 4)
    level2 = b"\x03" * (2 * 2 * 4)
    data = level0 + level1 + level2
    image = Ktx2Image(
        vk_format=37,
        width=8,
        height=8,
        faces=1,
        levels=(
            Ktx2Level(0, len(level0), 8, 8),
            Ktx2Level(len(level0), len(level1), 4, 4),
            Ktx2Level(len(level0) + len(level1), len(level2), 2, 2),
        ),
        data=data,
    )
    renderer = _renderer()
    texture = renderer._upload_ktx2(image)
    assert renderer.calls == [
        ("texture", (8, 8), 4, "f1"),
        ("write", 0, 256),
        ("build", 0, 2),
        ("write", 1, 64),
        ("write", 2, 16),
    ]
    assert texture.filter == (
        _FakeModerngl.LINEAR_MIPMAP_LINEAR,
        _FakeModerngl.LINEAR,
    )


def test_ktx2_single_level_bounds_texture_to_level_zero():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Ktx2Image,
        Ktx2Level,
    )

    data = b"\x04" * (4 * 4 * 4)
    renderer = _renderer()
    texture = renderer._upload_ktx2(
        Ktx2Image(
            vk_format=37,
            width=4,
            height=4,
            faces=1,
            levels=(Ktx2Level(0, len(data), 4, 4),),
            data=data,
        )
    )
    assert renderer.calls == [
        ("texture", (4, 4), 4, "f1"),
        ("write", 0, 64),
        ("build", 0, 0),
    ]
    assert texture.filter == (
        _FakeModerngl.LINEAR_MIPMAP_LINEAR,
        _FakeModerngl.LINEAR,
    )


def test_field_anisotropic_repeat_sampler_matches_pack_state():
    renderer = _renderer()
    renderer._field_sampler(
        {
            "addressU": 1,
            "addressV": 1,
            "minFilter": 3,
            "magFilter": 2,
            "mipFilter": 2,
            "maxMipLevel": 0,
            "maxAnisotropy": 16,
        },
        owner="field barline",
    )
    assert renderer.calls == [
        (
            "sampler",
            {
                "repeat_x": True,
                "repeat_y": True,
                "filter": (
                    _FakeModerngl.LINEAR_MIPMAP_LINEAR,
                    _FakeModerngl.LINEAR,
                ),
                "anisotropy": 16.0,
            },
        )
    ]


def test_field_mirrored_sampler_sets_native_open_gl_address_modes(monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_sampler import (
        GL_CLAMP_TO_EDGE,
        GL_TEXTURE_WRAP_S,
        GL_TEXTURE_WRAP_T,
        GL_MIRRORED_REPEAT,
    )

    gl_calls = _capture_gl_sampler_calls(monkeypatch)
    renderer = _renderer()
    renderer._field_sampler(
        {
            "addressU": 2,
            "addressV": 3,
            "minFilter": 3,
            "magFilter": 2,
            "mipFilter": 2,
            "maxMipLevel": 0,
            "maxAnisotropy": 8,
        },
        owner="field test",
    )
    assert renderer.calls == [
        (
            "sampler",
            {
                "repeat_x": False,
                "repeat_y": False,
                "filter": (
                    _FakeModerngl.LINEAR_MIPMAP_LINEAR,
                    _FakeModerngl.LINEAR,
                ),
                "anisotropy": 8.0,
            },
        )
    ]
    assert gl_calls == [
        (17, GL_TEXTURE_WRAP_S, GL_MIRRORED_REPEAT),
        (17, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE),
    ]


def test_note_and_band_sampler_accepts_double_axis_mirror(monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_sampler import (
        GL_TEXTURE_WRAP_S,
        GL_TEXTURE_WRAP_T,
        GL_MIRRORED_REPEAT,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_material import (  # noqa: E501
        NoteSampler,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.note_gl_bindings import (  # noqa: E501
        sampler_key,
    )

    sampler = NoteSampler(
        address_u=2,
        address_v=2,
        min_filter=2,
        mag_filter=2,
        mip_filter=2,
        max_mip_level=0,
        max_anisotropy=1,
    )
    assert sampler_key(sampler) == (2, 2, 2, 2, 2, 0, 1)
    gl_calls = _capture_gl_sampler_calls(monkeypatch)
    renderer = _renderer()
    renderer._sampler(sampler_key(sampler), owner="note or band")
    assert renderer.calls == [
        (
            "sampler",
            {
                "repeat_x": False,
                "repeat_y": False,
                "filter": (
                    _FakeModerngl.LINEAR_MIPMAP_LINEAR,
                    _FakeModerngl.LINEAR,
                ),
                "anisotropy": 1.0,
            },
        )
    ]
    assert gl_calls == [
        (17, GL_TEXTURE_WRAP_S, GL_MIRRORED_REPEAT),
        (17, GL_TEXTURE_WRAP_T, GL_MIRRORED_REPEAT),
    ]


def test_effect_sampler_maps_raw_mirrored_and_clamped_axes(monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlRenderer,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.gl_sampler import (
        GL_CLAMP_TO_EDGE,
        GL_TEXTURE_WRAP_S,
        GL_TEXTURE_WRAP_T,
        GL_MIRRORED_REPEAT,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_program import (  # noqa: E501
        Sampler,
    )

    gl_calls = _capture_gl_sampler_calls(monkeypatch)
    renderer = object.__new__(EffectGlRenderer)
    renderer.ctx = _FakeContext([])
    renderer._owned = []
    renderer._samplers = {}
    binding = SimpleNamespace(
        sampler=Sampler(
            wrap_u=1,
            wrap_v=2,
            min_filter=1,
            mag_filter=1,
            mip_filter=0,
            aniso_number=1,
        )
    )
    renderer._sampler(binding, level_count=3)
    assert renderer.ctx.calls == [
        (
            "sampler",
            {
                "repeat_x": False,
                "repeat_y": False,
                "filter": (
                    _FakeModerngl.LINEAR_MIPMAP_NEAREST,
                    _FakeModerngl.LINEAR,
                ),
                "anisotropy": 1.0,
                "min_lod": 0.0,
                "max_lod": 2.0,
            },
        )
    ]
    assert gl_calls == [
        (17, GL_TEXTURE_WRAP_S, GL_MIRRORED_REPEAT),
        (17, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE),
    ]
