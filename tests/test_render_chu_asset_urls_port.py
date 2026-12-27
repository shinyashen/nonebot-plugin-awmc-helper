"""落雪页面资源入口校验与谱面查询 URL 语义的迁移。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest


async def test_assets_url_keeps_stage_with_selected_release_and_override():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.asset_urls import (
        AssetDirectories,
        get_chunithm_assets_url,
    )

    assert await get_chunithm_assets_url(
        "https://preview.test/chart",
        "/candidate/",
    ) == AssetDirectories(
        base="https://preview.test/candidate/",
        stages="https://preview.test/candidate/stages/",
    )
    fetched: list[str] = []

    async def manifest(url: str):
        fetched.append(url)
        return SimpleNamespace(
            status_code=200,
            content=json.dumps(
                {
                    "version": 1,
                    "base": "releases/example/",
                    "stages": "stage-indexes/previous/",
                }
            ).encode(),
        )

    assert await get_chunithm_assets_url(
        "https://preview.test/chart",
        " ",
        fetcher=manifest,
    ) == AssetDirectories(
        base="https://assets2.lxns.net/chunithm/engine/releases/example/",
        stages=("https://assets2.lxns.net/chunithm/engine/stage-indexes/previous/"),
    )
    assert fetched == ["https://assets2.lxns.net/chunithm/engine/manifest.json"]


async def test_assets_url_rejects_bad_manifest_and_directory_urls():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.asset_urls import (
        get_chunithm_assets_url,
    )

    responses = [
        SimpleNamespace(status_code=404, content=b""),
        SimpleNamespace(status_code=200, content=b"null"),
        SimpleNamespace(
            status_code=200,
            content=json.dumps({"version": 2, "base": "releases/a/"}).encode(),
        ),
        SimpleNamespace(
            status_code=200,
            content=json.dumps({"version": 1, "base": " "}).encode(),
        ),
    ]
    messages = ["404", "格式不正确", "格式不正确", "格式不正确"]
    for response, message in zip(responses, messages, strict=True):

        async def fetcher(_url: str, value=response):
            return value

        with pytest.raises((RuntimeError, ValueError), match=message):
            await get_chunithm_assets_url(
                "https://preview.test/chart",
                fetcher=fetcher,
            )
    for base in ("javascript:alert(1)", "https://assets.test/engine?x=1"):
        with pytest.raises(ValueError, match="地址不正确"):
            await get_chunithm_assets_url(base, base)


def test_shared_asset_host_urls_and_difficulty_restart_serialization():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.asset_urls import (
        get_chunithm_chart_url,
        get_chunithm_music_url,
        get_chunithm_jacket_url,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_query import (  # noqa: E501
        start_at_difficulty,
        serialize_chart_position,
    )

    assert (
        get_chunithm_chart_url(1086)
        == "https://assets2.lxns.net/chunithm/chart/1086.txt"
    )
    assert (
        get_chunithm_music_url(1086)
        == "https://assets2.lxns.net/chunithm/music/1086.mp3"
    )
    assert (
        get_chunithm_jacket_url(1086)
        == "https://assets2.lxns.net/chunithm/jacket/1086.png"
    )
    page = (
        "https://example.test/chart?game=chunithm&chart_id=1086&difficulty=3"
        "&t=12&beat=30&speedRow=7&assets=x#preview"
    )
    selected = urlsplit(serialize_chart_position(page, start_at_difficulty(4)))
    query = parse_qs(selected.query)
    assert query["game"] == ["chunithm"]
    assert query["chart_id"] == ["1086"]
    assert query["difficulty"] == ["4"]
    assert query["speedRow"] == ["7"]
    assert query["assets"] == ["x"]
    assert "beat" not in query
    assert "t" not in query
    assert selected.fragment == "preview"
