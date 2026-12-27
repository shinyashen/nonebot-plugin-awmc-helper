"""落雪资源入口地址与发布树选择语义。

对应页面侧 ``assets/urls.ts``；解析结果直接供后端资源仓库使用，避免 manifest
校验与浏览器路径选择出现两套口径。
"""

from __future__ import annotations

import json
import inspect
from typing import Any
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit, urlunsplit
from collections.abc import Mapping, Callable, Awaitable

import httpx

CHUNITHM_ASSETS_MANIFEST_URL = "https://assets2.lxns.net/chunithm/engine/manifest.json"
CHUNITHM_CHART_BASE_URL = "https://assets2.lxns.net/chunithm/chart"
CHUNITHM_MUSIC_BASE_URL = "https://assets2.lxns.net/chunithm/music"
CHUNITHM_JACKET_BASE_URL = "https://assets2.lxns.net/chunithm/jacket"


@dataclass(frozen=True, slots=True)
class AssetDirectories:
    """主发布目录与同版本的 Stage 索引目录。"""

    base: str
    stages: str


ManifestFetch = Callable[
    [str],
    Awaitable[Any] | Any,
]


def resource_directory(value: str, relative_to: str) -> str:
    """把资源目录解析为无查询串/片段的 HTTP(S) 根目录。"""
    url = urlsplit(urljoin(relative_to, value))
    if url.scheme not in {"http", "https"} or url.query or url.fragment:
        raise ValueError("CHUNITHM 资源目录地址不正确")
    path = url.path if url.path.endswith("/") else url.path + "/"
    return urlunsplit((url.scheme, url.netloc, path, "", ""))


def parse_engine_manifest(raw: Mapping[str, Any]) -> AssetDirectories:
    """校验 version=1 manifest，并解析 base/stages 目录。"""
    base = raw.get("base")
    stages = raw.get("stages")
    version = raw.get("version")
    if (
        type(version) is not int
        or version != 1
        or not isinstance(base, str)
        or not base.strip()
        or not isinstance(stages, str)
        or not stages.strip()
    ):
        raise ValueError("CHUNITHM 资源入口格式不正确")
    return AssetDirectories(
        base=resource_directory(
            base.strip(),
            CHUNITHM_ASSETS_MANIFEST_URL,
        ),
        stages=resource_directory(
            stages.strip(),
            CHUNITHM_ASSETS_MANIFEST_URL,
        ),
    )


async def _response(url: str, fetcher: ManifestFetch | None) -> Any:
    if fetcher is None:
        async with httpx.AsyncClient(follow_redirects=True) as client:
            return await client.get(
                url,
                headers={"Cache-Control": "no-cache"},
            )
    value = fetcher(url)
    return await value if inspect.isawaitable(value) else value


async def get_chunithm_assets_url(
    page_url: str,
    override: str | None = None,
    *,
    fetcher: ManifestFetch | None = None,
) -> AssetDirectories:
    """选择本地完整资源树，或从 manifest 固定同一发布的主目录/Stage 目录。"""
    override_base = override.strip() if isinstance(override, str) else ""
    if override_base:
        base = resource_directory(override_base, page_url)
        return AssetDirectories(
            base=base,
            stages=resource_directory("stages/", base),
        )

    response = await _response(CHUNITHM_ASSETS_MANIFEST_URL, fetcher)
    if isinstance(response, bytes):
        status, content = 200, response
    else:
        status = getattr(response, "status_code", getattr(response, "status", 200))
        content = getattr(response, "content", getattr(response, "body", None))
    if type(status) is not int or not 200 <= status < 300:
        raise RuntimeError(f"资源入口加载失败（{status}）")
    if not isinstance(content, bytes):
        if isinstance(response, Mapping) and isinstance(response.get("json"), Mapping):
            raw = response["json"]
        else:
            raise TypeError("资源入口响应必须提供 bytes content")
    else:
        raw = json.loads(content)
    if not isinstance(raw, Mapping):
        raise ValueError("CHUNITHM 资源入口格式不正确")
    return parse_engine_manifest(raw)


def get_chunithm_chart_url(music_id: int) -> str:
    """返回共享资源站上的单曲全难度谱面文本 URL。"""
    return f"{CHUNITHM_CHART_BASE_URL}/{music_id}.txt"


def get_chunithm_music_url(music_id: int) -> str:
    """返回共享资源站上的曲目音乐 URL。"""
    return f"{CHUNITHM_MUSIC_BASE_URL}/{music_id}.mp3"


def get_chunithm_jacket_url(jacket_id: int) -> str:
    """返回共享资源站上的曲绘 URL；WE 使用原曲 jacket id。"""
    return f"{CHUNITHM_JACKET_BASE_URL}/{jacket_id}.png"


__all__ = [
    "CHUNITHM_ASSETS_MANIFEST_URL",
    "CHUNITHM_CHART_BASE_URL",
    "CHUNITHM_JACKET_BASE_URL",
    "CHUNITHM_MUSIC_BASE_URL",
    "AssetDirectories",
    "ManifestFetch",
    "get_chunithm_assets_url",
    "get_chunithm_chart_url",
    "get_chunithm_jacket_url",
    "get_chunithm_music_url",
    "parse_engine_manifest",
    "resource_directory",
]
