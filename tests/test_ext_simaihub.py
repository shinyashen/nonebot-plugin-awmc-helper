"""core/ext/simaihub 直连测试（respx mock；真实响应口径见模块文档与
``local/reference/simaihub-notes.md``）。

真实接口形态：``POST /api/chart/{id}/download``（body ``{"pv": false}``）
→ ``{"base_url": "https://storage-cdn.simaihub.dev/{id}/base.zip"}``；
zip 内 ``maidata.txt + bg.png + track.mp3``。
"""

import io
import zipfile

import respx
import pytest

SIMAIHUB = "https://simaihub.dev"

_FAKE_MAIDATA = "&title=テスト\n&inote_5=\n(120){4}1,2,3,\n"
_FAKE_AUDIO = b"fake-mp3-bytes"


def _zip_bytes(maidata: str | None, *, audio: bool = True) -> bytes:
    """构造与真实 base.zip 同构的内存包（缺 maidata 时只放别的文件）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        if maidata is not None:
            zf.writestr("maidata.txt", maidata)
        if audio:
            zf.writestr("track.mp3", _FAKE_AUDIO)
        zf.writestr("bg.png", b"fake-png")
    return buf.getvalue()


@pytest.mark.asyncio
@respx.mock
async def test_fetch_chart_text_hit():
    """双探命中主候选（SD=根 id）：下载 API → CDN zip → maidata 文本。"""
    from nonebot_plugin_awmc_helper.core.ext import simaihub

    dl = respx.post(f"{SIMAIHUB}/api/chart/199/download").respond(
        json={
            "base_url": "https://storage-cdn.simaihub.dev/199/base.zip",
            "pv_url": None,
        }
    )
    cdn = respx.get("https://storage-cdn.simaihub.dev/199/base.zip").respond(
        content=_zip_bytes(_FAKE_MAIDATA)
    )
    bundle = await simaihub.fetch_chart_text(199, dx=False)
    assert bundle.text == _FAKE_MAIDATA
    assert bundle.official_id == 199
    assert bundle.audio == _FAKE_AUDIO  # zip 内置 track.mp3 随谱带回
    # Cloudflare 必须带浏览器 UA（裸 UA 实测全断）
    assert dl.calls[0].request.headers["user-agent"].startswith("Mozilla/5.0")
    assert cdn.called
    assert dl.calls[0].request.read() == b'{"pv":false}'


@pytest.mark.asyncio
@respx.mock
async def test_fetch_chart_text_dx_fallback_probe():
    """DX 谱面双探：主候选（根+10000）404 → 根 id 兜底命中。"""
    from nonebot_plugin_awmc_helper.core.ext import simaihub

    respx.post(f"{SIMAIHUB}/api/chart/10355/download").respond(status_code=404)
    respx.post(f"{SIMAIHUB}/api/chart/355/download").respond(
        json={"base_url": "https://storage-cdn.simaihub.dev/355/base.zip"}
    )
    respx.get("https://storage-cdn.simaihub.dev/355/base.zip").respond(
        content=_zip_bytes(_FAKE_MAIDATA)
    )
    bundle = await simaihub.fetch_chart_text(355, dx=True)
    assert bundle.official_id == 355
    assert bundle.text == _FAKE_MAIDATA


@pytest.mark.asyncio
@respx.mock
async def test_fetch_chart_text_both_missing_returns_none():
    """双探 404 → None（调用方维持落雪 ChartNotAvailableError 语义）。"""
    from nonebot_plugin_awmc_helper.core.ext import simaihub

    respx.post(url__regex=rf"^{SIMAIHUB}/api/chart/\d+/download").respond(
        status_code=404
    )
    assert await simaihub.fetch_chart_text(999999, dx=False) is None


@pytest.mark.asyncio
@respx.mock
async def test_fetch_chart_text_zip_without_maidata_is_none():
    """zip 缺 maidata（异常包）→ None，不抛错。"""
    from nonebot_plugin_awmc_helper.core.ext import simaihub

    respx.post(f"{SIMAIHUB}/api/chart/8/download").respond(
        json={"base_url": "https://storage-cdn.simaihub.dev/8/base.zip"}
    )
    respx.get("https://storage-cdn.simaihub.dev/8/base.zip").respond(
        content=_zip_bytes(None)
    )
    assert await simaihub.fetch_chart_text_by_id(8) is None


@pytest.mark.asyncio
@respx.mock
async def test_fetch_chart_text_zip_without_audio_ok():
    """zip 缺 track.mp3 → audio 为 None 但命中不受影响。"""
    from nonebot_plugin_awmc_helper.core.ext import simaihub

    respx.post(f"{SIMAIHUB}/api/chart/8/download").respond(
        json={"base_url": "https://storage-cdn.simaihub.dev/8/base.zip"}
    )
    respx.get("https://storage-cdn.simaihub.dev/8/base.zip").respond(
        content=_zip_bytes(_FAKE_MAIDATA, audio=False)
    )
    bundle = await simaihub.fetch_chart_text_by_id(8)
    assert bundle.text == _FAKE_MAIDATA
    assert bundle.audio is None


@pytest.mark.asyncio
@respx.mock
async def test_fetch_chart_text_api_error_raises():
    """下载 API 5xx → ExtError（与 moant 同款透传语义）。"""
    from nonebot_plugin_awmc_helper.core.ext import ExtError, simaihub

    respx.post(f"{SIMAIHUB}/api/chart/8/download").respond(status_code=503)
    with pytest.raises(ExtError, match="SimaiHub"):
        await simaihub.fetch_chart_text_by_id(8)


@pytest.mark.asyncio
@respx.mock
async def test_fetch_chart_text_by_id_utage():
    """宴谱 diff_id 直取（100000 组合式 id 同构路径）。"""
    from nonebot_plugin_awmc_helper.core.ext import simaihub

    respx.post(f"{SIMAIHUB}/api/chart/111355/download").respond(
        json={"base_url": "https://storage-cdn.simaihub.dev/111355/base.zip"}
    )
    respx.get("https://storage-cdn.simaihub.dev/111355/base.zip").respond(
        content=_zip_bytes(_FAKE_MAIDATA)
    )
    bundle = await simaihub.fetch_chart_text_by_id(111355)
    assert bundle.text == _FAKE_MAIDATA
    assert bundle.audio == _FAKE_AUDIO
