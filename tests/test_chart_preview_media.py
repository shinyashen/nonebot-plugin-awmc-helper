"""谱面预览大媒体发送测试：统一走官方 nonebot-plugin-filehost。"""

from types import SimpleNamespace
from pathlib import Path

import pytest
from nonebot.exception import FinishedException
from nonebot.adapters.onebot.v11.exception import ActionFailed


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


def _chu_item(path: Path):
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.fusion import (
        ChuSongData,
        ChuChartData,
    )
    from nonebot_plugin_awmc_helper.core.render.chu.sdvx_chart import SdvxPreview
    from nonebot_plugin_awmc_helper.plugins.chart_preview.chu_static import (
        ChuStaticPreview,
    )

    song = ChuSongData(id=2869, title="OUTRAGE", artist="USAO vs DJ Myosuke")
    chart = ChuChartData(
        song_id=2869,
        difficulty=ChuDifficulty.MASTER,
        level="15",
        note_designer='TraNsforM "AMAZON"',
    )
    return ChuStaticPreview(
        row=song,
        chart=chart,
        preview=SdvxPreview(path=path, width=4, height=3, cached=False),
        difficulty=ChuDifficulty.MASTER,
    )


@pytest.mark.asyncio
async def test_filehost_url_uses_official_plugin(monkeypatch, tmp_path):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers

    url = "http://9aa04484-26db-4474-83a7-d53af3045a47:31000/filehost/test.mp4"
    captured: list[tuple[Path, str]] = []

    class FakeFileHost:
        def __init__(self, path: Path, *, suffix: str = ""):
            captured.append((Path(path), suffix))

        async def to_url(self) -> str:
            return url

    monkeypatch.setattr(matchers, "FileHost", FakeFileHost)
    video = tmp_path / "preview.mp4"
    assert await matchers._filehost_url(video) == url
    assert captured == [(video, ".mp4")]


@pytest.mark.asyncio
async def test_filehost_real_websocket_host_context(tmp_path):
    """真实 WebSocket scope 能传入 Host，供 FileHost 生成内网下载 URL。"""
    from nonebot_plugin_filehost import FileHost, HostContextVarMiddleware

    preview = tmp_path / "preview.mp4"
    preview.write_bytes(b"video")
    scope = {
        "type": "websocket",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "scheme": "ws",
        "server": ("172.18.0.3", 31000),
        "client": ("172.18.0.4", 40448),
        "root_path": "",
        "path": "/onebot/v11/ws/",
        "raw_path": b"/onebot/v11/ws/",
        "query_string": b"",
        "headers": [(b"host", b"10.77.50.2:31000")],
        "subprotocols": [],
        "state": {},
        "extensions": {},
    }
    captured: dict[str, str] = {}

    async def app(_scope, _receive, _send):
        captured["url"] = await FileHost(preview, suffix=".mp4").to_url()

    async def receive():
        return {"type": "websocket.disconnect", "code": 1000}

    async def send(_event):
        pass

    await HostContextVarMiddleware(app)(scope, receive, send)
    assert captured["url"].startswith("http://10.77.50.2:31000/filehost/")


@pytest.mark.asyncio
async def test_filehost_failure_degrades_cleanly(monkeypatch, tmp_path):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers

    class BrokenFileHost:
        def __init__(self, _path: Path, *, suffix: str = ""):
            pass

        async def to_url(self) -> str:
            raise ValueError("no request host")

    monkeypatch.setattr(matchers, "FileHost", BrokenFileHost)
    assert await matchers._filehost_url(tmp_path / "preview.mp4") is None


@pytest.mark.asyncio
async def test_deliver_prefers_filehost_url(monkeypatch, tmp_path):
    """舞萌视频合并转发直接使用 FileHost URL，不读取视频字节。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers

    url = "http://bot-container:31000/filehost/test.mp4"
    captured = {}

    async def fake_forward(bot, entries, *, group_id=None, user_id=None):
        captured["entries"] = entries
        return True

    async def fake_filehost(_path):
        return url

    monkeypatch.setattr(matchers, "_filehost_url", fake_filehost)
    monkeypatch.setattr(matchers, "is_ob11", lambda _bot: True)
    monkeypatch.setattr(matchers, "try_send_forward", fake_forward)

    # 文件故意不存在：URL 路径不能立刻读回整部视频。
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
async def test_filehost_send_failure_falls_back_to_base64(monkeypatch, tmp_path):
    """协议端明确拒绝 URL 普通发送后，保留小文件 Base64 兜底。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers

    url = "http://bot-container:31000/filehost/test.mp4"
    video = tmp_path / "preview.mp4"
    payload = b"real-mp4-bytes"
    video.write_bytes(payload)
    forwarded = 0
    sent = []

    async def fake_forward(bot, entries, *, group_id=None, user_id=None):
        nonlocal forwarded
        forwarded += 1
        return False

    async def fake_filehost(_path):
        return url

    async def fake_send(self, *args, **kwargs):
        segment = self[0]
        sent.append(segment)
        if getattr(segment, "url", None) == url:
            raise ActionFailed()

    monkeypatch.setattr(matchers, "_filehost_url", fake_filehost)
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

    assert forwarded == 2
    assert sent[0].url == url
    assert sent[1].raw == payload
    assert sent[1].path is None
    assert sent[2].type == "text"


@pytest.mark.asyncio
async def test_onebot_large_video_refuses_unsafe_base64_fallback(
    monkeypatch,
    tmp_path,
):
    from nonebot.exception import FinishedException

    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers

    async def fake_filehost(_path):
        return None

    finished: list[str] = []

    class FakeText:
        def __init__(self, text: str):
            self.text = text

        async def finish(self, **_kwargs):
            finished.append(self.text)
            raise FinishedException

    video = tmp_path / "preview.mp4"
    video.write_bytes(b"12345")
    monkeypatch.setattr(matchers, "_MAX_ONE_BOT_INLINE_BYTES", 4)
    monkeypatch.setattr(matchers, "_filehost_url", fake_filehost)
    monkeypatch.setattr(matchers, "is_ob11", lambda _bot: True)
    monkeypatch.setattr(
        matchers.UniMessage,
        "text",
        classmethod(lambda _cls, text: FakeText(text)),
    )

    with pytest.raises(FinishedException):
        await matchers._deliver(
            SimpleNamespace(self_id="1"),
            SimpleNamespace(group_id=123, user_id=456),
            _song_entry(),
            _preview_result(video),
        )
    assert len(finished) == 1
    assert "文件过大" in finished[0]


@pytest.mark.asyncio
async def test_chu_static_delivery_prefers_filehost_url(monkeypatch, tmp_path):
    """中二原分辨率 PNG 走 FileHost URL，节点组成与舞萌一致。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers

    url = "http://bot-container:31000/filehost/chart.png"
    captured = {}

    async def fake_forward(bot, entries, *, group_id=None, user_id=None):
        captured["entries"] = entries
        return True

    async def fake_filehost(_path):
        return url

    monkeypatch.setattr(matchers, "_filehost_url", fake_filehost)
    monkeypatch.setattr(matchers, "is_ob11", lambda _bot: True)
    monkeypatch.setattr(matchers, "try_send_forward", fake_forward)

    image = tmp_path / "not-needed.png"
    with pytest.raises(FinishedException):
        await matchers._deliver_chu_static(
            SimpleNamespace(self_id="1"),
            SimpleNamespace(group_id=123, user_id=456),
            _chu_item(image),
        )

    entries = captured["entries"]
    assert len(entries) == 3
    assert entries[0][0].url == url
    assert entries[0][0].raw is None
    assert "【歌曲信息】OUTRAGE" in entries[1]
    assert "【使用提示】" in entries[2]
