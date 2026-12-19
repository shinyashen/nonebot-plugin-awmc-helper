"""中二运行时资源缓存测试。"""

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
