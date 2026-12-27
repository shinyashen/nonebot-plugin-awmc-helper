"""中二 GL 纹理 mip 与 Field sampler 状态契约。"""

from __future__ import annotations

import pytest


class _FakeTexture:
    def __init__(self, calls: list[object]) -> None:
        self.calls = calls
        self.filter: object = None

    def write(self, data: bytes, *, level: int = 0) -> None:
        self.calls.append(("write", level, len(data)))

    def build_mipmaps(self, *, base: int = 0, max_level: int = 1000) -> None:
        self.calls.append(("build", base, max_level))


class _FakeContext:
    def __init__(self, calls: list[object]) -> None:
        self.calls = calls

    def texture(self, size, components, *, dtype):
        self.calls.append(("texture", size, components, dtype))
        return _FakeTexture(self.calls)

    def sampler(self, **kwargs):
        self.calls.append(("sampler", kwargs))
        return object()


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


def test_field_mirrored_sampler_fails_before_draw():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.errors import (
        ChartVideoUnsupportedError,
    )

    renderer = _renderer()
    with pytest.raises(ChartVideoUnsupportedError, match="mirrored repeat"):
        renderer._field_sampler(
            {
                "addressU": 2,
                "addressV": 3,
                "minFilter": 2,
                "magFilter": 2,
                "mipFilter": 2,
                "maxMipLevel": 0,
                "maxAnisotropy": 1,
            },
            owner="field test",
        )
