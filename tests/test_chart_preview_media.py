"""谱面预览内部 HTTP 媒体传输测试。"""

from types import SimpleNamespace
from pathlib import Path

import httpx
import pytest
from nonebot.exception import FinishedException
from nonebot.adapters.onebot.v11.exception import ActionFailed


@pytest.fixture
def media_state(monkeypatch):
    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.plugins.chart_preview import media

    monkeypatch.setattr(media, "_grants", {})
    monkeypatch.setattr(media, "_route_registered", False)
    monkeypatch.setattr(plugin_config, "awmc_chart_preview_enabled", True)
    monkeypatch.setattr(
        plugin_config,
        "awmc_chart_preview_media_base_url",
        "http://bot-container:31000",
    )
    return media


def _preview_result(path: Path):
    from nonebot_plugin_awmc_helper.core.render.chart_stats import ChartStats
    from nonebot_plugin_awmc_helper.plugins.chart_preview.preview import PreviewResult

    stats = ChartStats(
        chart_ms=90_000,
        measures=20,
        counts={"TAP": 100, "HOLD": 10, "SLIDE": 20, "TOUCH": 0, "BREAK": 2},
        ex_counts={"TAP": 5, "HOLD": 0, "SLIDE": 1, "TOUCH": 0, "BREAK": 0},
    )
    return PreviewResult(path=path, label="13+", stats=stats)


def _song_entry():
    song = SimpleNamespace(title="ラグトレイン", id=11355)
    return (11355, song, None)


@pytest.mark.asyncio
async def test_http_media_route_serves_grant_only(media_state, tmp_path):
    """路由只按不透明 token 提供对应视频，支持 HEAD 且拒绝伪造 token。"""
    from fastapi import FastAPI

    app = FastAPI()
    video = tmp_path / "preview.mp4"
    payload = b"fake-mp4-payload"
    video.write_bytes(payload)
    assert media_state.register_media_route(app)

    url = media_state.issue_media_url(video)
    assert url is not None
    assert url.startswith("http://bot-container:31000/awmc/chart-preview/media/")
    token = url.rsplit("/", 1)[-1]
    assert str(video) not in url
    assert video.name not in url

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(f"{media_state.MEDIA_ROUTE_PREFIX}/{token}")
        assert response.status_code == 200
        assert response.content == payload
        assert response.headers["content-type"] == "video/mp4"
        assert response.headers["cache-control"] == "private, no-store"
        assert response.headers["x-content-type-options"] == "nosniff"

        head = await client.head(f"{media_state.MEDIA_ROUTE_PREFIX}/{token}")
        assert head.status_code == 200
        assert head.content == b""
        assert head.headers["content-length"] == str(len(payload))

        missing = await client.get(f"{media_state.MEDIA_ROUTE_PREFIX}/not-a-token")
        assert missing.status_code == 404


@pytest.mark.asyncio
async def test_media_url_expires_and_stops_pinning_cache(
    media_state, tmp_path, monkeypatch
):
    """过期授权立即返回 404，并解除对缓存文件的 LRU 保护。"""
    from fastapi import FastAPI

    app = FastAPI()
    video = tmp_path / "preview.mp4"
    video.write_bytes(b"mp4")
    assert media_state.register_media_route(app)
    now = [100.0]
    monkeypatch.setattr(media_state.time, "monotonic", lambda: now[0])

    url = media_state.issue_media_url(video)
    assert url is not None
    token = url.rsplit("/", 1)[-1]
    assert video.resolve() in media_state.pinned_cache_paths()

    now[0] = 100.0 + media_state.MEDIA_URL_TTL_SECONDS + 1
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(f"{media_state.MEDIA_ROUTE_PREFIX}/{token}")
    assert response.status_code == 404
    assert video.resolve() not in media_state.pinned_cache_paths()


def test_media_transport_config_validation(media_state, tmp_path, monkeypatch):
    """无效基础地址或非 FastAPI 应用自动禁用 HTTP，不影响 Base64 主路径。"""
    from fastapi import FastAPI

    from nonebot_plugin_awmc_helper.config import plugin_config

    video = tmp_path / "preview.mp4"
    video.write_bytes(b"mp4")
    monkeypatch.setattr(
        plugin_config, "awmc_chart_preview_media_base_url", "bot-container:31000"
    )
    app = FastAPI()
    assert media_state.register_media_route(app) is False
    assert media_state.issue_media_url(video) is None

    monkeypatch.setattr(
        plugin_config,
        "awmc_chart_preview_media_base_url",
        "http://bot-container:31000",
    )
    assert media_state.register_media_route(object()) is False


def test_cache_sweep_keeps_issued_media(media_state, tmp_path, monkeypatch):
    """仍有有效 URL 的视频不参与 LRU 清理，避免下载中途文件消失。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import preview

    monkeypatch.setattr(preview, "cache_dir", lambda: tmp_path)
    pinned = tmp_path / "pinned.mp4"
    evictable = tmp_path / "evictable.mp4"
    pinned.write_bytes(b"a" * 16)
    evictable.write_bytes(b"b" * 16)
    monkeypatch.setattr(media_state, "_route_registered", True)
    assert media_state.issue_media_url(pinned) is not None

    preview._sweep_cache(0)

    assert pinned.exists()
    assert not evictable.exists()


@pytest.mark.asyncio
async def test_deliver_prefers_http_url(monkeypatch, tmp_path):
    """配置生效后合并转发使用内部 URL，且不需要读取整部视频。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers

    url = "http://bot-container:31000/awmc/chart-preview/media/token"
    captured = {}

    async def fake_forward(bot, entries, *, group_id=None, user_id=None):
        captured["entries"] = entries
        return True

    monkeypatch.setattr(matchers, "issue_media_url", lambda _path: url)
    monkeypatch.setattr(matchers, "is_ob11", lambda _bot: True)
    monkeypatch.setattr(matchers, "try_send_forward", fake_forward)

    # 故意不创建文件：进入 HTTP 路径时若误读整部视频会直接失败。
    video = tmp_path / "not-needed.mp4"
    with pytest.raises(FinishedException):
        await matchers._deliver(
            SimpleNamespace(self_id="1"),
            SimpleNamespace(group_id=123, user_id=456),
            _song_entry(),
            _preview_result(video),
        )

    message = captured["entries"][0]
    assert message[0].url == url
    assert message[0].raw is None
    assert message[0].path is None


@pytest.mark.asyncio
async def test_http_action_failed_falls_back_to_base64(monkeypatch, tmp_path):
    """LLBot 无法抓取内部 URL 时，普通发送明确失败后自动改发 Base64。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers

    url = "http://bot-container:31000/awmc/chart-preview/media/token"
    video = tmp_path / "preview.mp4"
    payload = b"real-mp4-bytes"
    video.write_bytes(payload)
    forwarded = 0
    sent = []

    async def fake_forward(bot, entries, *, group_id=None, user_id=None):
        nonlocal forwarded
        forwarded += 1
        return False

    async def fake_send(self, *args, **kwargs):
        segment = self[0]
        sent.append(segment)
        if getattr(segment, "url", None) == url:
            raise ActionFailed()

    monkeypatch.setattr(matchers, "issue_media_url", lambda _path: url)
    monkeypatch.setattr(matchers, "is_ob11", lambda _bot: True)
    monkeypatch.setattr(matchers, "try_send_forward", fake_forward)
    monkeypatch.setattr(matchers.UniMessage, "send", fake_send)

    with pytest.raises(FinishedException):
        await matchers._deliver(
            SimpleNamespace(self_id="1"),
            SimpleNamespace(group_id=123, user_id=456),
            _song_entry(),
            _preview_result(video),
        )

    assert forwarded == 2  # HTTP 合并转发与 Base64 合并转发各尝试一次
    assert sent[0].url == url
    assert sent[1].raw == payload
    assert sent[1].path is None
    assert sent[2].type == "text"
