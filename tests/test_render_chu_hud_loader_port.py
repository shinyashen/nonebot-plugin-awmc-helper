"""落雪页面 HUD 资源并发装载语义测试。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest


class _Image:
    def __init__(self) -> None:
        self.closed = 0

    def close(self) -> None:
        self.closed += 1


async def test_hud_loader_requests_scene_and_jacket_before_chart_resolves():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_loader import (
        CancellationSignal,
        HudLoadAbortedError,
        load_hud_resources,
    )

    requested: list[str] = []
    song: asyncio.Future[object] = asyncio.get_running_loop().create_future()
    jacket_url: asyncio.Future[str] = asyncio.get_running_loop().create_future()
    jacket_url.set_result("/jacket/2999.png")
    signal = CancellationSignal()

    async def fetcher(url: str, _signal):
        requested.append(url)

        async def never() -> bytes:
            await asyncio.Future()
            return b""

        return await never()

    loading = asyncio.create_task(
        load_hud_resources(
            base="http://assets.test/engine/",
            page_url="http://page.test/chunithm-chart",
            song=song,
            jacket_url=jacket_url,
            signal=signal,
            fetcher=fetcher,
        )
    )
    for _ in range(20):
        if len(requested) == 2:
            break
        await asyncio.sleep(0)
    assert sorted(requested) == [
        "http://assets.test/engine/chunithm-hud.bin",
        "http://page.test/jacket/2999.png",
    ]
    signal.abort()
    with pytest.raises(HudLoadAbortedError) as raised:
        await loading
    assert raised.value.name == "AbortError"


async def test_hud_loader_owns_decoded_images_and_jacket_until_dispose():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_loader import (
        CancellationSignal,
        load_hud_resources,
    )

    images = [_Image(), _Image()]
    jacket = _Image()

    async def song():
        return {"title": "Title"}

    async def path():
        return "/jacket.png"

    async def fetcher(url: str, _signal):
        if url.endswith("chunithm-hud.bin"):
            return SimpleNamespace(status_code=200, content=b"scene")
        return SimpleNamespace(status_code=200, content=b"jacket")

    async def texture_loader(_scene, texture_base: str, _signal):
        assert texture_base == "http://assets.test/engine/hud/"
        return images

    resources = await load_hud_resources(
        base="http://assets.test/engine/",
        page_url="http://page.test/chunithm-chart",
        song=song(),
        jacket_url=path(),
        signal=CancellationSignal(),
        fetcher=fetcher,
        read_scene=lambda raw: raw.decode(),
        load_texture_images=texture_loader,
        load_jacket=lambda _raw: jacket,
    )
    assert resources.hud == "scene"
    assert resources.song == {"title": "Title"}
    assert resources.images == images
    assert resources.expects_jacket is True
    assert await resources.jacket is jacket
    resources.dispose()
    resources.dispose()
    assert [image.closed for image in images] == [1, 1]
    assert jacket.closed == 1


async def test_hud_loader_exposes_jacket_failure_without_failing_resources():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_loader import (
        CancellationSignal,
        load_hud_resources,
    )

    async def song():
        return "song"

    async def path():
        return "/broken.png"

    async def fetcher(url: str, _signal):
        if url.endswith("chunithm-hud.bin"):
            return b"scene"
        return b"bad-image"

    def decode(_raw):
        raise ValueError("bad image")

    resources = await load_hud_resources(
        base="http://assets.test/engine/",
        page_url="http://page.test/chart",
        song=song(),
        jacket_url=path(),
        signal=CancellationSignal(),
        fetcher=fetcher,
        read_scene=lambda raw: raw,
        load_jacket=decode,
    )
    assert resources.song == "song"
    with pytest.raises(ValueError, match="bad image"):
        await resources.jacket
    resources.dispose()


async def test_hud_loader_disposes_images_when_scene_fetch_fails():
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.hud_loader import (
        CancellationSignal,
        load_hud_resources,
    )

    async def song():
        return "song"

    async def path():
        return None

    async def fetcher(url: str, _signal):
        if url.endswith("chunithm-hud.bin"):
            return SimpleNamespace(status_code=500, content=b"")
        return b""

    with pytest.raises(RuntimeError, match="returned 500"):
        await load_hud_resources(
            base="http://assets.test/engine/",
            page_url="http://page.test/chart",
            song=song(),
            jacket_url=path(),
            signal=CancellationSignal(),
            fetcher=fetcher,
            read_scene=lambda raw: raw,
        )
