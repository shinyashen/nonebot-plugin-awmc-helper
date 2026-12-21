"""关闭可见 Stage 时所需元数据的最小读取契约。"""

from __future__ import annotations

import os
import json
import struct
from pathlib import Path

import httpx
import pytest

STAGE_INDEX_URL = (
    "https://assets2.lxns.net/chunithm/engine/stage-indexes/"
    "b12cd5b158f42228f9b24da10cd98f169e86aab8f5cf4345ec3f18dc0b8f6db3/"
    "stages.json"
)
STAGE_CORE_URL = (
    "https://assets2.lxns.net/chunithm/engine/stage-objects/"
    "a9b50a6ddd1f674eaf24019fe0bfe94b45b21628e8a708f5338c95cfa315bac4.bin"
)


def _pack_with_meta(meta: dict[str, object]) -> bytes:
    payload = json.dumps(meta, separators=(",", ":")).encode()
    base = 12
    for _ in range(3):
        index = json.dumps(
            {
                "version": 1,
                "engine": "chunithm-stage",
                "entries": [
                    {
                        "name": "meta",
                        "kind": "stage",
                        "offset": base,
                        "length": len(payload),
                        "meta": {},
                    }
                ],
            },
            separators=(",", ":"),
        ).encode()
        next_base = 12 + len(index)
        if next_base == base:
            break
        base = next_base
    return b"CHUNPACK" + struct.pack("<I", len(index)) + index + payload


def _stage_meta(stage_id: int = 11) -> dict[str, object]:
    return {
        "id": stage_id,
        "dataName": f"stage{stage_id:06d}",
        "name": "CHUNITHM VERSE",
        "notesFieldLine": {"id": 7, "str": "SkyBlue"},
        "files": [],
        "textures": {},
        "nodeTypes": [],
        "motionTypes": [],
    }


def _index_bytes(stage_id: int = 11) -> bytes:
    return json.dumps(
        {
            "stages": {
                str(stage_id): {
                    "name": "CHUNITHM VERSE",
                    "core": STAGE_CORE_URL,
                    "bytes": 35_610_256,
                    "tiers": {"rgba8": "https://example.invalid/textures.bin"},
                }
            }
        }
    ).encode()


def test_parse_chunpack_prefix_extracts_only_line_metadata():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_metadata import (  # noqa: E501
        parse_stage_field_metadata,
    )

    value = parse_stage_field_metadata(
        _pack_with_meta(_stage_meta()),
        stage_id=11,
        core_url=STAGE_CORE_URL,
        core_bytes=35_610_256,
        compressed_prefix_bytes=8192,
    )
    assert value.stage_id == 11
    assert value.name == "CHUNITHM VERSE"
    assert value.line_color_id == 7
    assert value.line_color_name == "SkyBlue"
    assert not value.field_mask_shown


def test_store_uses_range_and_caches_without_texture_tier(tmp_path: Path):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_metadata import (  # noqa: E501
        StageMetadataStore,
    )

    pack = _pack_with_meta(_stage_meta())
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if str(request.url) == STAGE_INDEX_URL:
            return httpx.Response(200, content=_index_bytes())
        if str(request.url) == STAGE_CORE_URL:
            assert request.headers["range"] == "bytes=0-8191"
            return httpx.Response(
                206,
                content=pack,
                headers={"content-range": f"bytes 0-8191/{len(pack)}"},
            )
        raise AssertionError(f"unexpected request: {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with StageMetadataStore(tmp_path, client=client) as store:
        first = store.field_metadata(STAGE_INDEX_URL, 11)
    assert first.line_color_id == 7
    assert len(requests) == 2
    assert all(len(request.headers["range"]) > 0 for request in requests[1:])
    assert len(list(tmp_path.glob("stage-field-*.json"))) == 1

    def offline(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"cache hit made a request: {request.url}")

    offline_client = httpx.Client(transport=httpx.MockTransport(offline))
    with StageMetadataStore(tmp_path, client=offline_client) as store:
        cached = store.field_metadata(STAGE_INDEX_URL, 11)
    assert cached == first


def test_revalidate_refreshes_core_metadata_at_same_url(tmp_path: Path):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_metadata import (  # noqa: E501
        StageMetadataStore,
    )

    calls = {"core": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == STAGE_INDEX_URL:
            return httpx.Response(200, content=_index_bytes())
        if str(request.url) == STAGE_CORE_URL:
            calls["core"] += 1
            return httpx.Response(206, content=_pack_with_meta(_stage_meta()))
        raise AssertionError(f"unexpected request: {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with StageMetadataStore(tmp_path, client=client) as store:
        first = store.field_metadata(STAGE_INDEX_URL, 11)
        assert first.line_color_id == 7

        def changed_meta() -> dict[str, object]:
            meta = _stage_meta()
            meta["notesFieldLine"] = {"id": 9, "str": "Changed"}
            return meta

        def changed_handler(request: httpx.Request) -> httpx.Response:
            if str(request.url) == STAGE_INDEX_URL:
                return httpx.Response(200, content=_index_bytes())
            if str(request.url) == STAGE_CORE_URL:
                calls["core"] += 1
                return httpx.Response(206, content=_pack_with_meta(changed_meta()))
            raise AssertionError(f"unexpected request: {request.url}")

        changed_client = httpx.Client(transport=httpx.MockTransport(changed_handler))
        with StageMetadataStore(tmp_path, client=changed_client) as store:
            refreshed = store.field_metadata(
                STAGE_INDEX_URL,
                11,
                revalidate=True,
            )

    assert refreshed.line_color_id == 9
    assert refreshed.line_color_name == "Changed"
    assert calls["core"] == 2


def test_rejects_meta_id_mismatch():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_metadata import (  # noqa: E501
        StageMetadataError,
        parse_stage_meta_prefix,
    )

    with pytest.raises(StageMetadataError, match="不匹配"):
        parse_stage_meta_prefix(_pack_with_meta(_stage_meta(12)), expected_stage=11)


@pytest.mark.skipif(
    os.environ.get("AWMC_RUN_NETWORK_TESTS") != "1",
    reason="真实 Stage 下载测试需 AWMC_RUN_NETWORK_TESTS=1",
)
def test_stage11_real_line_metadata(tmp_path: Path):
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.stage_metadata import (  # noqa: E501
        StageMetadataStore,
    )

    with StageMetadataStore(tmp_path) as store:
        value = store.field_metadata(STAGE_INDEX_URL, 11)
    assert value.stage_id == 11
    assert value.data_name == "stage000011"
    assert value.name == "CHUNITHM VERSE"
    assert (value.line_color_id, value.line_color_name) == (7, "SkyBlue")
    assert value.compressed_prefix_bytes == 8192
