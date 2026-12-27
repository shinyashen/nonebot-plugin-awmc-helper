"""中二运行时资源缓存测试。"""

import json
import pickle
import hashlib

import httpx
import pytest


def test_resource_store_caches_successful_download(tmp_path):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        ChartResourceStore,
    )

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, content=b"payload")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with ChartResourceStore(tmp_path, client=client) as store:
        assert store.fetch("https://example.invalid/a.bin") == b"payload"
        assert store.fetch("https://example.invalid/a.bin") == b"payload"
    assert calls == ["https://example.invalid/a.bin"]
    assert len(list(tmp_path.glob("*.bin"))) == 1


def test_resource_store_rejects_empty_response(tmp_path):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        ChartResourceStore,
        ChartVideoResourceError,
    )

    client = httpx.Client(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, content=b""))
    )
    with ChartResourceStore(tmp_path, client=client) as store:
        with pytest.raises(ChartVideoResourceError, match="资源为空"):
            store.fetch("https://example.invalid/empty")
    assert not list(tmp_path.glob("*.bin"))


def test_video_source_revision_includes_effects_manifest_and_handles_none():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        effect_manifest_sha256,
        build_video_source_revision,
    )

    first_manifest = {
        "schema": "web-autoplay-page-resources-v1",
        "effects": [{"id": 2, "runtimeGraph": {"url": "a"}}],
    }
    second_manifest = {
        "effects": [{"id": 2, "runtimeGraph": {"url": "b"}}],
        "schema": "web-autoplay-page-resources-v1",
    }
    first_sha = effect_manifest_sha256(first_manifest)
    second_sha = effect_manifest_sha256(second_manifest)
    assert first_sha != second_sha
    assert first_sha == effect_manifest_sha256(
        {
            "effects": [{"runtimeGraph": {"url": "a"}, "id": 2}],
            "schema": "web-autoplay-page-resources-v1",
        }
    )

    base = build_video_source_revision(
        engine_release="release",
        chart_sha256="chart",
        effects_manifest_sha256=first_sha,
        stage_id=11,
        line_color_id=7,
    )
    changed = build_video_source_revision(
        engine_release="release",
        chart_sha256="chart",
        effects_manifest_sha256=second_sha,
        stage_id=11,
        line_color_id=7,
    )
    no_effects = build_video_source_revision(
        engine_release="release",
        chart_sha256="chart",
        effects_manifest_sha256=None,
    )
    assert base != changed
    assert first_sha in base
    assert ":stage=11:line=7" in base
    assert no_effects.endswith(":effects=none")

    with_content = build_video_source_revision(
        engine_release="release",
        chart_sha256="chart",
        effects_manifest_sha256=first_sha,
        resources_fingerprint="assets-a",
        audio_sha256="audio-a",
        jacket_sha256="jacket-a",
    )
    changed_content = build_video_source_revision(
        engine_release="release",
        chart_sha256="chart",
        effects_manifest_sha256=first_sha,
        resources_fingerprint="assets-b",
        audio_sha256="audio-a",
        jacket_sha256="jacket-a",
    )
    assert with_content != changed_content
    assert ":resources=assets-a:audio=audio-a:jacket=jacket-a" in with_content


def test_optional_revision_digest_distinguishes_404_from_server_failure(tmp_path):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        ChartResourceStore,
        ChartVideoResourceError,
    )

    status = 404

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status)

    with ChartResourceStore(
        tmp_path,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    ) as store:
        assert (
            store._optional_digest("https://example.test/a", suffix=".bin") == "missing"
        )
        status = 500
        with pytest.raises(ChartVideoResourceError) as caught:
            store._optional_digest("https://example.test/b", suffix=".bin")
    assert caught.value.status_code == 500


def test_resource_error_preserves_status_across_worker_pickle():
    """Pebble 传播异常时仍须保留 404/410，供缓存失效策略分流。"""
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        ChartVideoResourceError,
    )

    restored = pickle.loads(
        pickle.dumps(ChartVideoResourceError("资源已删除", status_code=410))
    )
    assert str(restored) == "资源已删除"
    assert restored.status_code == 410


def test_chart_assets_only_treats_explicit_missing_as_absent(tmp_path):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        ChartResourceStore,
        ChartVideoResourceError,
    )

    mode = "missing"

    def handler(request: httpx.Request) -> httpx.Response:
        if mode == "missing":
            return httpx.Response(404)
        if request.url.path.endswith("/music/3.mp3"):
            return httpx.Response(
                500 if mode == "server" else 200,
                content=b"" if mode == "empty" else b"music",
            )
        if request.url.path.endswith("/jacket/3.png"):
            return httpx.Response(
                500 if mode == "jacket" else 200,
                content=b"jacket",
            )
        raise AssertionError(f"unexpected URL: {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with ChartResourceStore(tmp_path / "missing", client=client) as store:
        absent = store.chart_assets(3, chart_text="chart")
    assert absent.audio is None
    assert absent.jacket is None

    for failure in ("server", "empty", "jacket"):
        mode = failure
        with ChartResourceStore(tmp_path / failure, client=client) as store:
            with pytest.raises(ChartVideoResourceError):
                store.chart_assets(3, chart_text="chart")


def test_effect_manifest_revision_revalidates_same_release(tmp_path):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        EngineManifest,
        ChartResourceStore,
    )

    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "schema": "web-autoplay-page-resources-v1",
                "effects": [{"id": 2, "runtimeGraph": {"url": f"v{calls}"}}],
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    manifest = EngineManifest(
        "https://example.test/release/",
        "https://example.test/stages/",
    )
    with ChartResourceStore(tmp_path, client=client) as store:
        first = store.effect_manifest_sha256(manifest)
        second = store.effect_manifest_sha256(manifest)
    assert first != second
    assert calls == 2


def test_no_possible_effects_downloads_no_bundles():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        load_effect_bundle_set,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_decoder import (  # noqa: E501
        EffectResourceManifest,
    )

    manifest = EffectResourceManifest(entries={}, bundle_urls={})
    effects = load_effect_bundle_set(
        manifest,
        (),
        manifest_url="https://example.test/effects/resources.json",
        manifest_sha256="manifest",
        fetch=lambda url: pytest.fail(f"empty effects requested {url}"),
    )
    assert effects.bundles == {}
    assert effects.bundle_sha256 == {}


def test_engine_assets_without_effects_remains_fingerprintable():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import Pack
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        EngineAssets,
        EngineManifest,
    )

    pack = Pack(1, "chunithm", {}, b"pack")
    assets = EngineAssets(
        EngineManifest(
            "https://example.test/release/",
            "https://example.test/stages/",
        ),
        pack,
        pack,
        pack,
        pack,
        b"judge",
        effects=None,
    )
    assert len(assets.fingerprint) == 64


def test_hud_file_sources_are_resolved_and_included_in_asset_fingerprint():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import (
        Pack,
        PackEntry,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        EngineAssets,
        EngineManifest,
        _load_hud_texture_files,
    )

    hud = Pack(
        1,
        "chunithm",
        {
            "hud/scene": PackEntry(
                "hud/scene",
                "hud",
                0,
                0,
                {
                    "textures": [
                        {"source": {"kind": "file", "url": "images/panel.png"}},
                        {"source": {"kind": "encoded", "offset": 0, "length": 1}},
                    ]
                },
            )
        },
        b"",
    )
    requests: list[str] = []

    def fetch(url: str) -> bytes:
        requests.append(url)
        return b"png"

    files = _load_hud_texture_files(
        hud,
        "https://example.test/release/chunithm-hud.bin",
        fetch=fetch,
    )
    assert files == {"images/panel.png": b"png"}
    assert requests == ["https://example.test/release/images/panel.png"]

    pack = Pack(1, "chunithm", {}, b"pack")
    manifest = EngineManifest(
        "https://example.test/release/",
        "https://example.test/stages/",
    )
    first = EngineAssets(
        manifest,
        pack,
        pack,
        hud,
        pack,
        b"judge",
        hud_texture_files=files,
    )
    second = EngineAssets(
        manifest,
        pack,
        pack,
        hud,
        pack,
        b"judge",
        hud_texture_files={"images/panel.png": b"changed"},
    )
    assert first.fingerprint != second.fingerprint


def _pack(entries: dict[str, bytes]) -> bytes:
    """构造只满足 EffectBundle 索引契约的 CHUNPACK。"""
    offset = 12
    while True:
        records = []
        cursor = offset
        for name in sorted(entries):
            data = entries[name]
            records.append(
                {"name": name, "offset": cursor, "length": len(data), "meta": {}}
            )
            cursor += len(data)
        index = json.dumps({"entries": records}).encode()
        next_offset = 12 + len(index)
        if next_offset == offset:
            break
        offset = next_offset
    payload = b"".join(entries[name] for name in sorted(entries))
    return b"CHUNPACK" + len(index).to_bytes(4, "little") + index + payload


def test_effect_bundles_follow_graph_mapping_and_texture_sha_contract():
    from dataclasses import replace

    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.pack import Pack
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        EngineAssets,
        EngineManifest,
        load_effect_bundle_set,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_decoder import (  # noqa: E501
        EffectManifestEntry,
        EffectResourceManifest,
    )

    png = b"published-png"
    texture = {
        "schema": "web-autoplay-effect-png-v1",
        "textures": [
            {
                "resourceIndex": 0,
                "levels": [
                    {
                        "width": 128,
                        "height": 128,
                        "asset": {
                            "url": "images/a.png",
                            "sha256": hashlib.sha256(png).hexdigest(),
                        },
                    }
                ],
                "tiers": {},
            }
        ],
    }
    graph = b"graph"
    metadata_url = "https://example.test/effects/bundles/metadata.bin"
    images_url = "https://example.test/effects/bundles/images.bin"
    manifest = EffectResourceManifest(
        entries={
            7: EffectManifestEntry(
                id=7,
                graph_url="graphs/a.bin",
                graph_sha256=hashlib.sha256(graph).hexdigest(),
                textures_url="textures/a.json",
                textures_sha256=hashlib.sha256(
                    json.dumps(texture, separators=(",", ":")).encode()
                ).hexdigest(),
            )
        },
        bundle_urls={
            "graphs/a.bin": "bundles/metadata.bin",
            "textures/a.json": "bundles/metadata.bin",
            "textures/images/a.png": "bundles/images.bin",
        },
    )
    metadata = _pack(
        {
            "graphs/a.bin": graph,
            "textures/a.json": json.dumps(texture, separators=(",", ":")).encode(),
        }
    )
    images = _pack({"textures/images/a.png": png})
    calls: list[str] = []

    def fetch(url: str) -> bytes:
        calls.append(url)
        return {metadata_url: metadata, images_url: images}[url]

    effects = load_effect_bundle_set(
        manifest,
        [7],
        manifest_url="https://example.test/effects/resources.json",
        manifest_sha256="manifest",
        fetch=fetch,
    )
    assert effects.graph_bundle_urls == {7: metadata_url}
    assert effects.texture_bundle_urls == {7: metadata_url}
    assert calls == [metadata_url]
    texture_manifest = effects.textures(7)
    assert texture_manifest is not None
    level = texture_manifest.textures[0].levels[0]
    assert level.asset_url == "textures/images/a.png"
    assert level.asset_sha256 == hashlib.sha256(png).hexdigest()
    assert effects.texture_asset_bundle_url(level.asset_url) == images_url
    assert (
        effects.read_texture_asset(
            level.asset_url,
            level.asset_sha256,
            fetch=fetch,
        )
        == png
    )
    with pytest.raises(ValueError, match="SHA-256"):
        effects.read_texture_asset(level.asset_url, "0" * 64, fetch=fetch)
    assert (
        replace(
            effects,
            bundle_sha256={metadata_url: "0" * 64},
        ).fingerprint
        != effects.fingerprint
    )
    pack = Pack(1, "chunithm", {}, b"pack")
    base = EngineAssets(
        EngineManifest("https://example.test/release/", "https://example.test/stages/"),
        pack,
        pack,
        pack,
        pack,
        b"judge",
        effects,
    )
    changed = replace(
        base,
        effects=replace(
            effects,
            bundle_sha256={metadata_url: "0" * 64},
        ),
    )
    assert base.fingerprint != changed.fingerprint


def test_effect_bundle_selection_rejects_unbundled_required_graph():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        select_effect_bundle_urls,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_decoder import (  # noqa: E501
        EffectFormatError,
        EffectManifestEntry,
        EffectResourceManifest,
    )

    manifest = EffectResourceManifest(
        entries={
            1: EffectManifestEntry(1, "graphs/one.bin", "a", None, None),
            2: EffectManifestEntry(2, "graphs/two.bin", "b", None, None),
        },
        bundle_urls={"graphs/one.bin": "bundles/one.bin"},
    )
    with pytest.raises(EffectFormatError, match="effect 2 graph"):
        select_effect_bundle_urls(
            manifest,
            [2],
            manifest_url="https://example.test/effects/resources.json",
        )


def test_effect_bundle_selection_is_driven_by_requested_resource_mapping():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        select_effect_bundle_urls,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.effects_decoder import (  # noqa: E501
        EffectManifestEntry,
        EffectResourceManifest,
    )

    manifest = EffectResourceManifest(
        entries={
            1: EffectManifestEntry(
                1,
                "graphs/one.bin",
                "one",
                "textures/one.json",
                "one-texture",
            ),
            2: EffectManifestEntry(
                2,
                "graphs/two.bin",
                "two",
                "textures/two.json",
                "two-texture",
            ),
        },
        bundle_urls={
            "graphs/one.bin": "bundles/one.bin",
            "textures/one.json": "bundles/one.bin",
            "graphs/two.bin": "bundles/two.bin",
            "textures/two.json": "bundles/two.bin",
        },
    )
    graphs, textures, _resolved = select_effect_bundle_urls(
        manifest,
        [2],
        manifest_url="https://example.test/effects/resources.json",
    )
    assert graphs == {2: "https://example.test/effects/bundles/two.bin"}
    assert textures == {2: "https://example.test/effects/bundles/two.bin"}
