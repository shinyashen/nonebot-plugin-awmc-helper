"""落雪 ``effects/textures.ts`` 的设备 tier、mobile atlas、cache 与上传合同。"""

from __future__ import annotations

import json
import struct
import hashlib

import numpy as np
import pytest

S3TC = {
    "COMPRESSED_RGBA_S3TC_DXT1_EXT": 0x83F1,
    "COMPRESSED_RGBA_S3TC_DXT5_EXT": 0x83F3,
}
ASTC = {"COMPRESSED_RGBA_ASTC_4x4_KHR": 0x93B0}
ETC = {
    "COMPRESSED_RGB8_ETC2": 0x9274,
    "COMPRESSED_RGBA8_ETC2_EAC": 0x9278,
}


class _Object:
    def __init__(self, label):
        self.label = label


class _Gl:
    TEXTURE_2D = 1
    RGBA = 2
    RGBA8 = 3
    UNSIGNED_BYTE = 4
    TEXTURE_BASE_LEVEL = 5
    TEXTURE_MAX_LEVEL = 6
    MAX_TEXTURE_SIZE = 7
    UNPACK_FLIP_Y_WEBGL = 8
    UNPACK_PREMULTIPLY_ALPHA_WEBGL = 9
    UNPACK_COLORSPACE_CONVERSION_WEBGL = 10
    NONE = 0

    def __init__(self, extensions):
        self.extensions = extensions or {}
        self.storage = []
        self.uploads = []
        self.deleted = []
        self.next = 1

    def get_extension(self, name):
        return self.extensions.get(name)

    def get_parameter(self, name):
        assert name == self.MAX_TEXTURE_SIZE
        return 16384

    def create_texture(self):
        value = _Object(f"texture{self.next}")
        self.next += 1
        return value

    def bind_texture(self, *_args):
        return None

    def delete_texture(self, texture):
        self.deleted.append(texture)

    def pixel_store_i(self, *_args):
        return None

    def tex_storage_2d(self, _target, levels, fmt, width, height):
        self.storage.append((levels, fmt, width, height))

    def tex_sub_image_2d(self, *_args):
        self.uploads.append(("image", args := _args, args[4], args[5]))

    def compressed_tex_sub_image_2d(self, *_args):
        self.uploads.append(("compressed", _args[4], _args[5]))

    def tex_parameter_i(self, *_args):
        return None


def _ktx2(vk_format, width, height, bytes_per_block=8):
    size = ((width + 3) // 4) * ((height + 3) // 4) * bytes_per_block
    index = 12 + 4 * 9 + 4 * 4 + 8 * 2
    output = bytearray(index + 24 + size)
    output[:12] = bytes.fromhex("ab4b5458203230bb0d0a1a0a")
    struct.pack_into("<I", output, 12, vk_format)
    struct.pack_into("<II", output, 20, width, height)
    struct.pack_into("<I", output, 36, 1)
    struct.pack_into("<I", output, 40, 1)
    struct.pack_into("<QQ", output, index, index + 24, size)
    return bytes(output)


def _assets(
    *,
    base_size: int,
    tiers: dict[str, int] | None,
    mobile=None,
):
    manifest_url = "https://assets.test/effects/resources.json"
    list_url = "https://assets.test/effects/textures/list.json"
    files = {
        manifest_url: json.dumps(
            {
                "schema": "web-autoplay-page-resources-v1",
                "effects": [
                    {
                        "id": 24,
                        "textures": {"url": "textures/list.json"},
                    }
                ],
            }
        ).encode(),
    }
    tier_files = {}
    formats = {
        "bc": (133, 8),
        "astc": (157, 16),
        "etc2": (147, 8),
    }
    if tiers:
        for tier, size in tiers.items():
            vk, block = formats[tier]
            url = f"images/sheet.{tier}.bin"
            tier_files[tier] = {"url": url}
            files[f"https://assets.test/effects/textures/{url}"] = _ktx2(
                vk,
                size,
                size,
                block,
            )
    levels_url = "https://assets.test/effects/textures/images/sheet.png"
    files[levels_url] = b"image"
    texture = {
        "resourceIndex": 0,
        "levels": [
            {
                "width": base_size,
                "height": base_size,
                "asset": {
                    "url": "images/sheet.png",
                    "sha256": hashlib.sha256(b"image").hexdigest(),
                },
            }
        ],
    }
    if tiers:
        texture["tiers"] = tier_files
    if mobile is not None:
        mobile_url = "images/mobile.bin"
        files[f"https://assets.test/effects/textures/{mobile_url}"] = _ktx2(
            157,
            mobile,
            mobile,
            16,
        )
        texture["mobile"] = {
            "width": mobile,
            "height": mobile,
            "tiers": {"astc": {"url": mobile_url}},
        }
    files[list_url] = json.dumps(
        {
            "schema": "web-autoplay-effect-png-v1",
            "textures": [texture],
        }
    ).encode()
    requested = []

    async def fetcher(url, _signal):
        requested.append(url)
        if url not in files:
            raise RuntimeError(f"404 {url}")
        return files[url]

    return fetcher, requested


async def test_load_effect_textures_selects_bc_tier_and_uploads_compressed():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.abort import (
        AbortController,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.texture_format import (  # noqa: E501
        DeviceEnvironment,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_textures import (  # noqa: E501
        load_effect_textures,
    )

    fetcher, requested = _assets(base_size=2048, tiers={"bc": 2048})
    gl = _Gl({"WEBGL_compressed_texture_s3tc": S3TC})
    textures = await load_effect_textures(
        gl,
        "https://assets.test/effects/resources.json",
        signal=AbortController().signal,
        fetcher=fetcher,
        device_environment=DeviceEnvironment(mobile=False),
    )
    assert any(url.endswith("sheet.bc.bin") for url in requested)
    assert not any(url.endswith("sheet.png") for url in requested)
    assert gl.storage == [(1, S3TC["COMPRESSED_RGBA_S3TC_DXT1_EXT"], 2048, 2048)]
    assert textures.reduced == ()
    assert textures.texture(24, 0) is not None
    textures.dispose()
    assert len(gl.deleted) == 1


async def test_load_effect_textures_keeps_large_phone_texture_compressed():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.abort import (
        AbortController,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.texture_format import (  # noqa: E501
        DeviceEnvironment,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_textures import (  # noqa: E501
        load_effect_textures,
    )

    fetcher, requested = _assets(
        base_size=2048,
        tiers={"bc": 2048, "astc": 2048, "etc2": 2048},
    )
    gl = _Gl(
        {
            "WEBGL_compressed_texture_astc": ASTC,
            "WEBGL_compressed_texture_etc": ETC,
        }
    )
    textures = await load_effect_textures(
        gl,
        "https://assets.test/effects/resources.json",
        signal=AbortController().signal,
        fetcher=fetcher,
        device_environment=DeviceEnvironment(mobile=True),
    )
    assert any(url.endswith("sheet.astc.bin") for url in requested)
    assert not any(url.endswith("sheet.png") for url in requested)
    assert gl.storage[0][1] == ASTC["COMPRESSED_RGBA_ASTC_4x4_KHR"]
    assert gl.storage[0][2:] == (2048, 2048)
    assert textures.reduced == ()
    textures.dispose()


async def test_load_effect_textures_uses_compressed_tier_for_small_phone_texture():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.abort import (
        AbortController,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.texture_format import (  # noqa: E501
        DeviceEnvironment,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_textures import (  # noqa: E501
        load_effect_textures,
    )

    fetcher, requested = _assets(
        base_size=512,
        tiers={"bc": 512, "astc": 512, "etc2": 512},
    )
    gl = _Gl(
        {
            "WEBGL_compressed_texture_astc": ASTC,
            "WEBGL_compressed_texture_etc": ETC,
        }
    )
    textures = await load_effect_textures(
        gl,
        "https://assets.test/effects/resources.json",
        signal=AbortController().signal,
        fetcher=fetcher,
        device_environment=DeviceEnvironment(mobile=True),
    )
    assert any(url.endswith("sheet.astc.bin") for url in requested)
    assert not any(url.endswith("sheet.png") for url in requested)
    assert gl.uploads[-1][0] == "compressed"
    assert gl.uploads[-1][1:] == (512, 512)
    textures.dispose()


async def test_load_effect_textures_reduces_large_uncompressed_image_and_honors_full(
    monkeypatch,
):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.abort import (
        AbortController,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.texture_format import (  # noqa: E501
        DeviceEnvironment,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_textures import (  # noqa: E501
        EffectTextureImage,
        load_effect_textures,
    )

    fetcher, requested = _assets(
        base_size=2048,
        tiers={"bc": 2048, "astc": 2048, "etc2": 2048},
    )
    gl = _Gl({})

    def decode(_data, width, height):
        return EffectTextureImage(width, height)

    reduced = await load_effect_textures(
        gl,
        "https://assets.test/effects/resources.json",
        signal=AbortController().signal,
        fetcher=fetcher,
        decode_image=decode,
        device_environment=DeviceEnvironment(mobile=False),
    )
    assert not any(url.endswith(".bin") for url in requested)
    assert gl.uploads[-1][0] == "image"
    assert gl.uploads[-1][2:] == (1024, 1024)
    assert reduced.reduced == ("24:0",)
    reduced.dispose()

    full = await load_effect_textures(
        gl,
        "https://assets.test/effects/resources.json",
        signal=AbortController().signal,
        fetcher=fetcher,
        decode_image=decode,
        full=True,
        device_environment=DeviceEnvironment(mobile=False),
    )
    assert gl.uploads[-1][0] == "image"
    assert gl.uploads[-1][2:] == (2048, 2048)
    assert full.reduced == ()
    full.dispose()

    explicit = await load_effect_textures(
        gl,
        "https://assets.test/effects/resources.json",
        signal=AbortController().signal,
        fetcher=fetcher,
        decode_image=decode,
        override="rgba8",
        device_environment=DeviceEnvironment(mobile=False),
    )
    assert gl.uploads[-1][0] == "image"
    assert gl.uploads[-1][2:] == (2048, 2048)
    assert explicit.reduced == ()
    explicit.dispose()


async def test_load_effect_textures_uses_mobile_atlas_unless_explicit(monkeypatch):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        effects_textures,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.abort import (
        AbortController,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.texture_format import (  # noqa: E501
        DeviceEnvironment,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_textures import (  # noqa: E501
        load_effect_textures,
    )

    monkeypatch.setattr(effects_textures, "EFFECT_TEXTURE_AUTO_LIMIT", 16)
    fetcher, _requested = _assets(
        base_size=8,
        tiers={"astc": 8},
        mobile=4,
    )
    gl = _Gl({"WEBGL_compressed_texture_astc": ASTC})
    auto = await load_effect_textures(
        gl,
        "https://assets.test/effects/resources.json",
        signal=AbortController().signal,
        fetcher=fetcher,
        device_environment=DeviceEnvironment(mobile=True),
    )
    assert gl.storage[0][2:] == (4, 4)
    assert auto.reduced == ("24:0",)
    full = await load_effect_textures(
        gl,
        "https://assets.test/effects/resources.json",
        signal=AbortController().signal,
        fetcher=fetcher,
        override="astc",
        device_environment=DeviceEnvironment(mobile=True),
    )
    assert gl.storage[1][2:] == (8, 8)
    assert full.reduced == ()
    auto.dispose()
    full.dispose()


async def test_load_effect_textures_cache_references_and_tier_size_conflict():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.abort import (
        AbortController,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.texture_format import (  # noqa: E501
        DeviceEnvironment,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_textures import (  # noqa: E501
        EffectTextureImage,
        load_effect_textures,
    )

    fetcher, requested = _assets(base_size=4, tiers=None)
    gl = _Gl({})
    cache = {}

    def decode(_data, width, height):
        return EffectTextureImage(width, height)

    options = {
        "signal": AbortController().signal,
        "fetcher": fetcher,
        "cache": cache,
        "decode_image": decode,
        "device_environment": DeviceEnvironment(mobile=False),
    }
    first = await load_effect_textures(
        gl,
        "https://assets.test/effects/resources.json",
        **options,
    )
    second = await load_effect_textures(
        gl,
        "https://assets.test/effects/resources.json",
        **options,
    )
    assert first.texture(24, 0) is second.texture(24, 0)
    assert requested.count("https://assets.test/effects/textures/images/sheet.png") == 1
    first.dispose()
    assert gl.deleted == []
    second.dispose()
    assert len(gl.deleted) == 1
    assert cache == {}

    conflict_fetcher, _ = _assets(base_size=8, tiers={"bc": 4})
    conflict_gl = _Gl({"WEBGL_compressed_texture_s3tc": S3TC})
    with pytest.raises(ValueError, match="disagrees"):
        await load_effect_textures(
            conflict_gl,
            "https://assets.test/effects/resources.json",
            signal=AbortController().signal,
            fetcher=conflict_fetcher,
            device_environment=DeviceEnvironment(mobile=False),
        )


def test_create_effect_textures_validates_mips_and_cleans_partial_upload():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_textures import (  # noqa: E501
        EffectTextureImage,
        EffectTextureLevels,
        create_effect_textures,
    )

    gl = _Gl({})
    good = EffectTextureLevels(
        1,
        0,
        (
            EffectTextureImage(4, 4, np.zeros((4, 4, 4), dtype="u1")),
            EffectTextureImage(2, 2, np.zeros((2, 2, 4), dtype="u1")),
        ),
    )
    bad = EffectTextureLevels(
        2,
        0,
        (
            EffectTextureImage(4, 4, np.zeros((4, 4, 4), dtype="u1")),
            EffectTextureImage(3, 2, np.zeros((2, 3, 4), dtype="u1")),
        ),
    )
    with pytest.raises(ValueError, match="unexpected dimensions"):
        create_effect_textures(gl, (good, bad))
    assert len(gl.deleted) == 2

    textures = create_effect_textures(gl, (good,), reduced=("1:0",))
    assert textures.texture(1, 0) is not None
    assert textures.texture(2, 0) is None
    assert textures.reduced == ("1:0",)
    with pytest.raises(ValueError, match="listed twice"):
        create_effect_textures(gl, (good, good))
    textures.dispose()
