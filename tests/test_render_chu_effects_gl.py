"""中二 AFB effect packet 的 ModernGL dispatch 契约。"""

from __future__ import annotations

import io
import json
import hashlib
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).parents[1]


def _context():
    try:
        import moderngl
    except ImportError:
        pytest.skip("未安装 moderngl")
    try:
        return moderngl, moderngl.create_context(standalone=True, backend="egl")
    except Exception as exc:
        pytest.skip(f"headless EGL 不可用：{exc}")


def _png(size: tuple[int, int], color: tuple[int, int, int, int]) -> bytes:
    output = io.BytesIO()
    Image.new("RGBA", size, color).save(output, format="PNG")
    return output.getvalue()


def _pack(entries: dict[str, bytes]) -> bytes:
    offset = 12
    index = b""
    while True:
        records = []
        cursor = offset
        for name in sorted(entries):
            data = entries[name]
            records.append({"name": name, "offset": cursor, "length": len(data)})
            cursor += len(data)
        index = json.dumps({"entries": records}, separators=(",", ":")).encode()
        next_offset = 12 + len(index)
        if next_offset == offset:
            break
        offset = next_offset
    return (
        b"CHUNPACK"
        + len(index).to_bytes(4, "little")
        + index
        + b"".join(entries[name] for name in sorted(entries))
    )


def _synthetic_effect_texture_set(
    *,
    actual_base_size: tuple[int, int] = (4, 4),
    manifest_mip_size: tuple[int, int] = (2, 2),
    corrupt_base_sha: bool = False,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        EffectBundleSet,
        select_effect_bundle_urls,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_decoder import (  # noqa: E501
        EffectBundle,
        EffectManifestEntry,
        EffectResourceManifest,
    )

    base = _png(actual_base_size, (255, 0, 0, 255))
    mip = _png((2, 2), (0, 255, 0, 255))
    other = _png((8, 8), (0, 0, 255, 255))
    assets = {
        "textures/images/base.png": base,
        "textures/images/mip.png": mip,
        "textures/images/other.png": other,
    }

    def level(url: str, size: tuple[int, int]):
        sha256 = hashlib.sha256(assets[url]).hexdigest()
        if corrupt_base_sha and url == "textures/images/base.png":
            sha256 = "0" * 64
        return {
            "width": size[0],
            "height": size[1],
            "asset": {
                "url": url.removeprefix("textures/"),
                "sha256": sha256,
            },
        }

    shared_chain = {
        "schema": "web-autoplay-effect-png-v1",
        "textures": [
            {
                "resourceIndex": 0,
                "levels": [
                    level("textures/images/base.png", (4, 4)),
                    level("textures/images/mip.png", manifest_mip_size),
                ],
                "tiers": {"astc": {"url": "images/tier.bin"}},
            }
        ],
    }
    second = {
        "schema": "web-autoplay-effect-png-v1",
        "textures": [
            {
                "resourceIndex": 0,
                "levels": [
                    level("textures/images/base.png", (4, 4)),
                    level("textures/images/mip.png", manifest_mip_size),
                ],
                "tiers": {},
            },
            {
                "resourceIndex": 1,
                "levels": [level("textures/images/other.png", (8, 8))],
                "tiers": {},
            },
        ],
    }
    textures = {
        "textures/shared.json": json.dumps(
            shared_chain, separators=(",", ":")
        ).encode(),
        "textures/second.json": json.dumps(second, separators=(",", ":")).encode(),
    }
    bundles = {
        "graphs/shared.bin": b"graph-1",
        "graphs/second.bin": b"graph-2",
        **textures,
    }
    entries = {
        resource_id: EffectManifestEntry(
            id=resource_id,
            graph_url=graph_url,
            graph_sha256=hashlib.sha256(bundles[graph_url]).hexdigest(),
            textures_url=texture_url,
            textures_sha256=hashlib.sha256(textures[texture_url]).hexdigest(),
        )
        for resource_id, graph_url, texture_url in (
            (1, "graphs/shared.bin", "textures/shared.json"),
            (2, "graphs/second.bin", "textures/second.json"),
        )
    }
    manifest = EffectResourceManifest(
        entries=entries,
        bundle_urls={
            "graphs/shared.bin": "bundles/metadata.bin",
            "graphs/second.bin": "bundles/metadata.bin",
            "textures/shared.json": "bundles/metadata.bin",
            "textures/second.json": "bundles/metadata.bin",
            "textures/images/base.png": "bundles/images.bin",
            "textures/images/mip.png": "bundles/images.bin",
            "textures/images/other.png": "bundles/images.bin",
            "textures/images/tier.bin": "bundles/tier.bin",
        },
    )
    manifest_url = "https://example.test/effects/resources.json"
    graph_urls, texture_urls, resolved = select_effect_bundle_urls(
        manifest,
        (1, 2),
        manifest_url=manifest_url,
    )
    metadata_url = texture_urls[1]
    image_url = resolved["textures/images/base.png"]
    tier_url = resolved["textures/images/tier.bin"]
    effect_set = EffectBundleSet(
        manifest=manifest,
        manifest_sha256="manifest",
        graph_bundle_urls=graph_urls,
        texture_bundle_urls=texture_urls,
        resolved_bundle_urls=resolved,
        bundles={metadata_url: EffectBundle(_pack(bundles))},
        bundle_sha256={metadata_url: "bundle"},
    )
    image_bundle = _pack(assets)
    return (
        effect_set,
        image_url,
        tier_url,
        image_bundle,
        assets,
        shared_chain,
        second,
    )


def test_particle_tangent_rings_match_upstream_seeded_layout():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        particle_tangent_rings,
    )

    rings = particle_tangent_rings(5)
    assert [len(ring) for ring in rings] == [10, 10, 2, 2, 10, 10, 2, 2]
    np.testing.assert_array_equal(
        rings[0][:3],
        np.array(
            [
                [0.1791270822, -0.1615392715, 0.9390119910, 0.0],
                [0.1761277318, -0.4724361002, -0.0448217057, 1.0],
                [-0.4138194621, -0.4605918825, -0.4253380001, 2.0],
            ],
            dtype="f4",
        ),
    )
    np.testing.assert_array_equal(
        rings[1][:2],
        np.array(
            [
                [0.1150928140, -0.0290662479, 0.5466400385, 10.0],
                [-0.6370184422, 0.5374487638, -0.3787617385, 9.0],
            ],
            dtype="f4",
        ),
    )


def test_effect_png_batch_loader_shares_assets_and_ignores_tiers():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        load_effect_texture_pngs,
        upload_effect_texture_pngs,
    )

    effects, image_url, tier_url, image_bundle, _assets, _shared, _second = (
        _synthetic_effect_texture_set()
    )
    calls: list[str] = []

    def fetch(url: str) -> bytes:
        calls.append(url)
        assert url == image_url
        return image_bundle

    loaded = load_effect_texture_pngs(effects, (2, 1, 2), fetch=fetch)
    assert calls == [image_url]
    assert tier_url not in calls
    assert len(loaded.assets) == 3
    assert len(loaded.slots) == 3
    assert loaded.image_bundle_urls == (image_url,)
    assert [(slot.resource_id, slot.resource_index) for slot in loaded.slots] == [
        (1, 0),
        (2, 0),
        (2, 1),
    ]
    assert loaded.slots[0].levels[0] is loaded.slots[1].levels[0]
    assert loaded.slots[0].levels[1] is loaded.slots[1].levels[1]

    class Recorder:
        def __init__(self):
            self.calls = []

        def texture_png(self, resource_id, resource_index, levels):
            self.calls.append(
                (
                    resource_id,
                    resource_index,
                    tuple(levels),
                )
            )

    recorder = Recorder()
    assert upload_effect_texture_pngs(recorder, loaded) == 3
    assert [
        (resource_id, resource_index)
        for resource_id, resource_index, _levels in recorder.calls
    ] == [(1, 0), (2, 0), (2, 1)]


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"actual_base_size": (8, 8)}, "解码尺寸"),
        ({"manifest_mip_size": (4, 2)}, "mip 链"),
        ({"corrupt_base_sha": True}, "SHA-256"),
    ],
)
def test_effect_png_batch_loader_rejects_dimension_chain_and_sha(kwargs, error):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        load_effect_texture_pngs,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_decoder import (  # noqa: E501
        EffectFormatError,
    )

    effects, image_url, _tier_url, image_bundle, *_rest = _synthetic_effect_texture_set(
        **kwargs
    )

    def fetch(url: str) -> bytes:
        assert url == image_url
        return image_bundle

    with pytest.raises(EffectFormatError, match=error):
        load_effect_texture_pngs(effects, (1,), fetch=fetch)


def test_effect_png_upload_facade_connects_to_texture_png():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlRenderer,
        load_effect_texture_pngs,
    )

    effects, image_url, _tier_url, image_bundle, *_rest = (
        _synthetic_effect_texture_set()
    )
    loaded = load_effect_texture_pngs(
        effects,
        (1, 2),
        fetch=lambda url: image_bundle if url == image_url else b"",
    )
    _moderngl, ctx = _context()
    renderer = None
    try:
        renderer = EffectGlRenderer(ctx)
        assert renderer.upload_texture_pngs(loaded) == 3
        assert ctx.error == "GL_NO_ERROR"
        with pytest.raises(ValueError, match="重复上传"):
            renderer.upload_texture_pngs(loaded)
    finally:
        if renderer is not None:
            renderer.close()
        ctx.release()


def test_effect_png_upload_allocates_exact_manifest_mip_levels():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlRenderer,
    )

    calls: list[tuple[object, ...]] = []

    class Texture:
        def build_mipmaps(self, *, base: int = 0, max_level: int = 1000) -> None:
            calls.append(("build_mipmaps", base, max_level))

        def write(self, data: bytes, *, level: int = 0) -> None:
            calls.append(("write", level, len(data)))

        def release(self) -> None:
            calls.append(("release",))

    class Context:
        def texture(self, size, components, data):
            calls.append(("texture", size, components, len(data)))
            return Texture()

    renderer = EffectGlRenderer(Context())
    renderer.texture_png(25, 0, (_png((4, 4), (255, 0, 0, 255)),))
    renderer.texture_png(
        25,
        1,
        (
            _png((4, 4), (255, 0, 0, 255)),
            _png((2, 2), (0, 255, 0, 255)),
        ),
    )
    renderer.close()
    assert calls == [
        ("texture", (4, 4), 4, 64),
        ("build_mipmaps", 0, 0),
        ("texture", (4, 4), 4, 64),
        ("build_mipmaps", 0, 1),
        ("write", 1, 16),
        ("release",),
        ("release",),
    ]
