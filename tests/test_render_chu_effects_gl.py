"""中二 AFB effect packet 的 ModernGL dispatch 契约。"""

from __future__ import annotations

import io
import json
import math
import hashlib
from types import SimpleNamespace
from pathlib import Path
from dataclasses import replace

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).parents[1]
SCRATCH = ROOT / "local/scratch/chu_chart_video_poc"
PACKS = SCRATCH / "cache_packs"
CACHE = SCRATCH / "service-cache"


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


def _real_2862_packets():
    chart = CACHE / (
        "f4cc741ce5670109746f659a113a7865552c6d97c5275fd1a9485a808e02da33.txt"
    )
    metadata = PACKS / "effects-metadata.bin"
    resources_json = PACKS / "resources.json"
    if any(not path.exists() for path in (chart, metadata, resources_json)):
        pytest.skip("缺少本地 2862 effect 样本")

    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_requests import (  # noqa: E501
        build_effect_requests,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_decoder import (  # noqa: E501
        parse_effect_manifest,
        load_local_effect_bundle,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        EffectRuntime,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_schedule import (  # noqa: E501
        effect_sweep,
    )

    score = parse_lxchu_score(
        parse_lxchu(chart.read_text(encoding="utf-8"), ChuDifficulty.MASTER)
    )
    plan = build_effect_requests(score, LxchuLifecycle(score), seconds=20.0)
    schedule = effect_sweep(plan.requests, steps=20 * 120)
    manifest = parse_effect_manifest(
        json.loads(resources_json.read_text(encoding="utf-8"))
    )
    bundle = load_local_effect_bundle(metadata)
    resources = {
        resource_id: bundle.effect(manifest, resource_id)
        for resource_id in plan.possible_resources
        if resource_id in manifest.entries
    }
    return EffectRuntime(resources).packets_at(20 * 120, schedule.specs)


@pytest.fixture(scope="module")
def real_2862_packets():
    return _real_2862_packets()


@pytest.fixture(scope="module")
def real_2862_camera():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        read_pack,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.field_camera import (  # noqa: E501
        read_field_camera_frame,
    )

    pack_path = (
        CACHE / "2832637f19cb453bb6b218e02f9d3d0dcca386708ea6fd0ada0f8bf9993f7eb0.bin"
    )
    if not pack_path.exists():
        pytest.skip("缺少真实 2862 引擎 pack")
    return read_field_camera_frame(read_pack(pack_path.read_bytes()), 1280, 720)


def test_effect_gl_frame_shares_the_scene_field_camera(real_2862_camera):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlFrame,
    )

    class Depth:
        def primitive(self, position, offset):
            return 0.0

        def model(self, world, offset):
            return 0.0

    frame = EffectGlFrame(
        viewport=(1280, 720),
        camera=real_2862_camera,
        depth=Depth(),
    )
    assert frame.row_major_view_projection == real_2862_camera.row_major_view_projection
    assert frame.eye_position == real_2862_camera.eye == (0.0, 57.0, 44.0)
    assert real_2862_camera.up == (
        0.0,
        0.9620952606201172,
        -0.27271363139152527,
    )
    with pytest.raises(TypeError, match="FieldCameraFrame"):
        EffectGlFrame(
            viewport=(1280, 720),
            camera=object(),  # type: ignore[arg-type]
            depth=Depth(),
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


def test_real_2862_effect_png_loader_uses_cached_image_bundles():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview import (
        LxchuLifecycle,
        parse_lxchu,
        parse_lxchu_score,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        EffectBundleSet,
        select_effect_bundle_urls,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlRenderer,
        load_effect_texture_pngs,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effect_requests import (  # noqa: E501
        build_effect_requests,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_decoder import (  # noqa: E501
        parse_effect_manifest,
        load_local_effect_bundle,
    )

    chart = CACHE / (
        "f4cc741ce5670109746f659a113a7865552c6d97c5275fd1a9485a808e02da33.txt"
    )
    metadata_path = PACKS / "effects-metadata.bin"
    resources_json = PACKS / "resources.json"
    if any(not path.exists() for path in (chart, metadata_path, resources_json)):
        pytest.skip("缺少本地 2862 effect metadata")
    score = parse_lxchu_score(
        parse_lxchu(chart.read_text(encoding="utf-8"), ChuDifficulty.MASTER)
    )
    possible = build_effect_requests(
        score,
        LxchuLifecycle(score),
        seconds=20.0,
    ).possible_resources
    manifest = parse_effect_manifest(
        json.loads(resources_json.read_text(encoding="utf-8"))
    )
    manifest_url = (
        "https://assets2.lxns.net/chunithm/engine/releases/"
        "20261117-barlines/effects/resources.json"
    )
    graph_urls, texture_urls, resolved = select_effect_bundle_urls(
        manifest,
        possible,
        manifest_url=manifest_url,
    )
    metadata_urls = set(texture_urls.values())
    if len(metadata_urls) != 1:
        pytest.skip("本地 effect metadata 不是单一 bundle")
    metadata_url = next(iter(metadata_urls))
    metadata = load_local_effect_bundle(metadata_path)
    effects = EffectBundleSet(
        manifest=manifest,
        manifest_sha256="local",
        graph_bundle_urls=graph_urls,
        texture_bundle_urls=texture_urls,
        resolved_bundle_urls=resolved,
        bundles={metadata_url: metadata},
        bundle_sha256={
            metadata_url: hashlib.sha256(metadata_path.read_bytes()).hexdigest()
        },
    )
    texture_manifests = {
        resource_id: effects.textures(resource_id) for resource_id in possible
    }
    asset_urls = {
        level.asset_url
        for texture_manifest in texture_manifests.values()
        if texture_manifest is not None
        for texture in texture_manifest.textures
        for level in texture.levels
    }
    image_urls = {
        effects.texture_asset_bundle_url(asset_url) for asset_url in asset_urls
    }
    missing = [
        url
        for url in image_urls
        if not (CACHE / f"{hashlib.sha256(url.encode()).hexdigest()}.bin").exists()
    ]
    if missing:
        pytest.skip(f"缺少本地 image bundle：{', '.join(sorted(missing))}")

    calls: list[str] = []

    def fetch(url: str) -> bytes:
        calls.append(url)
        return (CACHE / f"{hashlib.sha256(url.encode()).hexdigest()}.bin").read_bytes()

    loaded = load_effect_texture_pngs(effects, possible, fetch=fetch)
    expected_slots = sum(
        len(texture_manifest.textures)
        for texture_manifest in texture_manifests.values()
        if texture_manifest is not None
    )
    assert len(loaded.slots) == expected_slots
    assert len({(slot.resource_id, slot.resource_index) for slot in loaded.slots}) == (
        expected_slots
    )
    assert set(calls) == set(loaded.image_bundle_urls)
    assert len(calls) == len(set(calls))
    assert all(
        level.data.startswith(b"\x89PNG\r\n\x1a\n")
        for slot in loaded.slots
        for level in slot.levels
    )
    _moderngl, ctx = _context()
    renderer = None
    try:
        renderer = EffectGlRenderer(ctx)
        assert renderer.upload_texture_pngs(loaded) == expected_slots
        assert ctx.error == "GL_NO_ERROR"
    finally:
        if renderer is not None:
            renderer.close()
        ctx.release()


def test_layout_texture_and_material_rejections_are_explicit(real_2862_packets):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlRenderer,
        _primitive_vertices,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_program import (  # noqa: E501
        UnsupportedEffectProgram,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        PrimitivePacket,
    )

    packet = next(
        item for item in real_2862_packets if isinstance(item, PrimitivePacket)
    )
    _moderngl, ctx = _context()
    renderer = None
    try:
        renderer = EffectGlRenderer(ctx, maximum_particles=100)
        unsupported_layout = replace(packet, draw=replace(packet.draw, layout=10))
        with pytest.raises(UnsupportedEffectProgram, match="layout 10"):
            _primitive_vertices(unsupported_layout)

        material = replace(
            packet.draw.material,
            source_flags=0xDEADBEEF,
        )
        unsupported_material = replace(
            packet,
            draw=replace(packet.draw, material=material),
        )
        with pytest.raises(UnsupportedEffectProgram, match="material"):
            renderer._material_state(unsupported_material)  # pyright: ignore[reportPrivateUsage]

        mirrored = SimpleNamespace(
            sampler=SimpleNamespace(
                wrap_u=1,
                wrap_v=2,
                min_filter=1,
                mag_filter=1,
                mip_filter=0,
                aniso_number=1,
            )
        )
        with pytest.raises(UnsupportedEffectProgram, match="mirrored repeat"):
            renderer._sampler(mirrored, 1)  # pyright: ignore[reportPrivateUsage]
    finally:
        if renderer is not None:
            renderer.close()
        ctx.release()


def test_layout5_texture_offsets_secondary_uv_and_birth_slice(
    real_2862_packets,
    real_2862_camera,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlFrame,
        EffectGlRenderer,
        _primitive_vertices,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        ParticlePacket,
        PrimitivePacket,
    )

    primitive = next(
        packet for packet in real_2862_packets if isinstance(packet, PrimitivePacket)
    )
    particle = next(
        packet for packet in real_2862_packets if isinstance(packet, ParticlePacket)
    )
    secondary = tuple(
        float(value)
        for value in (
            0.0,
            0.0,
            1.0,
            0.0,
            0.0,
            1.0,
            1.0,
            0.0,
            0.0,
            1.0,
            1.0,
            1.0,
        )
    )
    offsets = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6)
    material = replace(
        primitive.draw.material,
        material_key=(
            primitive.draw.material.material_key[0] | (2 << 26),
            primitive.draw.material.material_key[1],
        ),
    )
    layout5 = replace(
        primitive,
        draw=replace(
            primitive.draw,
            layout=5,
            material=material,
        ),
        texture_offsets=offsets,
        secondary_uv=secondary,
        bindings=(primitive.bindings[0], primitive.bindings[0]),
    )
    positions, _colors, _uvs, decoded_secondary = _primitive_vertices(layout5)
    assert positions.shape == (primitive.draw.vertex_count, 3)
    np.testing.assert_array_equal(
        decoded_secondary,
        np.asarray(secondary, dtype="f4").reshape(6, 2),
    )

    births = tuple(
        float(index) for index in range((particle.start + particle.count) * 7)
    )
    with_births = replace(particle, births=births)

    white = _png((16, 16), (255, 255, 255, 255))
    textures = {
        (packet.resource_id, binding.resource_index): white
        for packet in (layout5,)
        for binding in packet.bindings
    }
    textures.update(
        {
            (
                particle.resource_id,
                particle.draw.binding.resource_index,
            ): white
        }
    )

    class Depth:
        def primitive(self, position, offset):
            return float(np.float32(position[2] + offset))

        def model(self, world, offset):
            return float(np.float32(world[11] + offset))

    _moderngl, ctx = _context()
    framebuffer = ctx.simple_framebuffer((640, 360), components=4, samples=0)
    renderer = None
    try:
        framebuffer.use()
        framebuffer.clear(0.0, 0.0, 0.0, 0.0)
        renderer = EffectGlRenderer(
            ctx,
            framebuffer=framebuffer,
            texture_pngs=textures,
        )
        instances = renderer._particle_instances(with_births)  # pyright: ignore[reportPrivateUsage]
        np.testing.assert_array_equal(
            instances[:, 4:],
            np.asarray(births, dtype="f4").reshape(particle.count, 7),
        )
        frame = EffectGlFrame(
            viewport=(640, 360),
            camera=real_2862_camera,
            depth=Depth(),
        )
        assert (
            frame.row_major_view_projection
            == real_2862_camera.row_major_view_projection
        )
        assert frame.eye_position == real_2862_camera.eye
        assert renderer.draw((layout5,), frame) == 1
        assert ctx.error == "GL_NO_ERROR"
        pixels = np.frombuffer(
            framebuffer.read(components=4),
            dtype="u1",
        ).reshape(360, 640, 4)
        assert int(pixels[:, :, :3].max()) > 0
    finally:
        if renderer is not None:
            renderer.close()
        framebuffer.release()
        ctx.release()


def test_real_2862_t20_packets_prepare_order_and_render_non_black(
    real_2862_packets,
    real_2862_camera,
):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_gl import (
        EffectGlFrame,
        EffectGlRenderer,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_runtime import (  # noqa: E501
        ParticlePacket,
        PrimitivePacket,
    )

    primitives = [
        packet for packet in real_2862_packets if isinstance(packet, PrimitivePacket)
    ]
    particles = [
        packet for packet in real_2862_packets if isinstance(packet, ParticlePacket)
    ]
    assert real_2862_packets
    assert primitives
    assert particles
    assert {packet.pass_index for packet in real_2862_packets} == {16}
    assert {packet.draw.layout for packet in primitives} == {4}
    assert {(packet.ring_index, packet.births) for packet in particles} == {(6, None)}

    white = _png((64, 64), (255, 255, 255, 255))
    textures: dict[tuple[int, int], bytes] = {}
    for packet in real_2862_packets:
        bindings = (
            packet.bindings
            if isinstance(packet, PrimitivePacket)
            else (packet.draw.binding,)
        )
        for binding in bindings:
            textures[(packet.resource_id, binding.resource_index)] = white

    class Depth:
        def primitive(self, position, offset):
            return float(np.float32(position[2] + offset))

        def model(self, world, offset):
            return float(np.float32(world[11] + offset))

    _moderngl, ctx = _context()
    width, height = 1280, 720
    framebuffer = ctx.simple_framebuffer(
        (width, height),
        components=4,
        samples=0,
    )
    renderer = None
    try:
        framebuffer.use()
        framebuffer.clear(0.0, 0.0, 0.0, 0.0)
        renderer = EffectGlRenderer(
            ctx,
            framebuffer=framebuffer,
            texture_pngs=textures,
        )
        frame = EffectGlFrame(
            viewport=(width, height),
            camera=real_2862_camera,
            depth=Depth(),
        )
        assert (
            frame.row_major_view_projection
            == real_2862_camera.row_major_view_projection
        )
        assert frame.eye_position == (0.0, 57.0, 44.0)
        entries = renderer.prepare(real_2862_packets, frame)
        ordered = renderer.order(entries)
        assert [(entry.key, entry.depth) for entry in ordered] == sorted(
            ((entry.key, entry.depth) for entry in entries),
            key=lambda item: (item[0], -item[1]),
        )

        assert renderer.draw(real_2862_packets, frame) == len(real_2862_packets)
        assert ctx.error == "GL_NO_ERROR"
        pixels = np.frombuffer(
            framebuffer.read(components=4),
            dtype="u1",
        ).reshape(height, width, 4)
        assert int(pixels[:, :, :3].max()) > 32
        assert np.count_nonzero(pixels[:, :, :3]) > 1000
        assert all(math.isfinite(packet.parameters[0]) for packet in particles)
    finally:
        if renderer is not None:
            renderer.close()
        framebuffer.release()
        ctx.release()
