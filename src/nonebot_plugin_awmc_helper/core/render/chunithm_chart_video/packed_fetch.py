"""落雪 ``assets/packedFetch.ts`` 的共享 bundle 下载入口。"""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urljoin
from collections.abc import Mapping, Callable, Awaitable

from .pack import Pack, read_pack, pack_slice
from .hud_loader import Fetcher, _fetch_ok
from ...games.chunithm.chart_preview.abort import throw_if_aborted

PackedFetch = Callable[[str], Awaitable[bytes]]


def create_packed_fetch(
    base: str,
    bundles: Mapping[str, str],
    signal: Any,
    fetcher: Fetcher | None = None,
    *,
    expected_engine: str = "chunithm",
) -> PackedFetch:
    """创建同一资源加载周期内去重 bundle 下载的 fetch 入口。

    返回函数对映射内 URL 返回对应 ``CHUNPACK`` entry 的字节；未知 URL
    直接交给底层 fetcher。Python 侧统一返回 ``bytes``。
    """
    files = {
        urljoin(base, file): (file, urljoin(base, bundle))
        for file, bundle in bundles.items()
    }
    pending: dict[str, asyncio.Task[Pack]] = {}

    async def fetch_pack(bundle_url: str) -> Pack:
        raw = await _fetch_ok(
            bundle_url,
            signal,
            fetcher,
        )
        return read_pack(raw, expected_engine=expected_engine)

    async def fetch(url: str) -> bytes:
        entry = files.get(url)
        if entry is None:
            return await _fetch_ok(url, signal, fetcher)
        throw_if_aborted(signal)
        file, bundle_url = entry
        loading = pending.get(bundle_url)
        if loading is None:
            loading = asyncio.create_task(fetch_pack(bundle_url))
            pending[bundle_url] = loading
        pack = await loading
        throw_if_aborted(signal)
        return pack_slice(pack, file)

    return fetch


createPackedFetch = create_packed_fetch

__all__ = ["PackedFetch", "createPackedFetch", "create_packed_fetch"]
