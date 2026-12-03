"""落雪 CHUNITHM 客户端测试（纯 pytest + respx；导入放函数内）。

响应形态按 **真实协议** mock（2026-12-03 部署实勘：chunithm 公开端点为裸数据
直出 ``{"songs": [...]}``，无 success 包装——与 maimai 系端点的 success/data
包装不同；本文件「裸形态」用例即真实形态，「包装形态」用例防上游改回）。
教训：mock 必须按真实抓包构造，不能按参考实现的假设构造。
"""

import httpx
import respx
import pytest

BASE = "https://maimai.lxns.net/api/v0/chunithm"

_SONG = {
    "id": 3,
    "title": "B.B.K.K.B.K.K.",
    "artist": "nora2r",
    "genre": "其他游戏",
    "bpm": 170,
    "version": 10000,
    "release_date": "2022-09-08",
    "difficulties": [
        {
            "difficulty": 0,
            "level": "4",
            "level_value": 4,
            "note_designer": "ロシェ＠ペンギン",
            "version": 10000,
            "release_date": "2022-09-08",
            "notes": {
                "total": 333,
                "tap": 219,
                "hold": 24,
                "slide": 48,
                "air": 42,
                "flick": 0,
            },
        }
    ],
}


@respx.mock
@pytest.mark.asyncio
async def test_song_list_parses_bare_payload():
    """song/list 解析（真实裸形态）：{"songs": [...]} → ChuSong 列表。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.lxns import ChunithmLxnsClient

    with respx.mock(assert_all_called=True) as m:
        m.get(f"{BASE}/song/list?notes=true").respond(json={"songs": [_SONG]})
        songs = await ChunithmLxnsClient().song_list()
    assert len(songs) == 1
    assert songs[0].id == 3
    assert songs[0].difficulties[0].notes.total == 333


@respx.mock
@pytest.mark.asyncio
async def test_wrapped_payload_still_supported():
    """success 包装形态兼容（maimai 系口径/上游改回时）：校验解包 data。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.lxns import ChunithmLxnsClient

    with respx.mock(assert_all_called=True) as m:
        m.get(f"{BASE}/song/list?notes=true").respond(
            json={"success": True, "code": 0, "data": {"songs": [_SONG]}}
        )
        songs = await ChunithmLxnsClient().song_list()
    assert len(songs) == 1
    assert songs[0].id == 3


@respx.mock
@pytest.mark.asyncio
async def test_alias_list_and_collections():
    """alias/list（song_id → 别名列表）与收藏品列表端点解析（真实裸形态）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.lxns import ChunithmLxnsClient

    with respx.mock(assert_all_called=True) as m:
        m.get(f"{BASE}/alias/list").respond(
            json={"aliases": [{"song_id": 3, "aliases": ["bk", "bbkkbkk"]}]}
        )
        m.get(f"{BASE}/trophy/list").respond(
            json={"trophies": [{"id": 1, "name": "NEW COMER", "color": "normal"}]}
        )
        client = ChunithmLxnsClient()
        aliases = await client.alias_list()
        trophies = await client.trophy_list()
    assert aliases == {3: ["bk", "bbkkbkk"]}
    assert trophies[0].name == "NEW COMER"


@respx.mock
@pytest.mark.asyncio
async def test_error_paths():
    """非 200 / success=false（包装形态）/ 网络异常 → LxnsError 族。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.lxns import (
        LxnsError,
        LxnsNetworkError,
        ChunithmLxnsClient,
    )

    with respx.mock(assert_all_called=True) as m:
        m.get(f"{BASE}/song/list?notes=true").respond(status_code=503)
        with pytest.raises(LxnsError, match="503"):
            await ChunithmLxnsClient().song_list()

    with respx.mock(assert_all_called=True) as m:
        route = m.get(f"{BASE}/song/list?notes=true")
        route.mock(side_effect=httpx.ConnectError("boom"))
        with pytest.raises(LxnsNetworkError):
            await ChunithmLxnsClient().song_list()
    assert route.call_count == 3  # 幂等 GET 共 3 次尝试

    with respx.mock(assert_all_called=True) as m:
        m.get(f"{BASE}/alias/list").respond(
            json={"success": False, "code": 401, "message": "unauthorized"}
        )
        with pytest.raises(LxnsError, match="unauthorized"):
            await ChunithmLxnsClient().alias_list()


@respx.mock
@pytest.mark.asyncio
async def test_developer_token_header_no_bearer():
    """开发者 token 的 Authorization 头**不带 Bearer**（落雪中二 API 口径）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.lxns import ChunithmLxnsClient

    with respx.mock(assert_all_called=True) as m:
        route = m.get(f"{BASE}/plate/list").respond(json={"plates": []})
        client = ChunithmLxnsClient(developer_token="dev-token")
        await client.plate_list()
    assert route.calls.last.request.headers["Authorization"] == "dev-token"


@pytest.mark.asyncio
async def test_client_injection():
    """注入 client 归调用方（客户端属性即注入件，不另建）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.lxns import ChunithmLxnsClient

    injected = httpx.AsyncClient()
    client = ChunithmLxnsClient(injected)
    assert client.client is injected  # 不替换注入件
    await client.aclose()  # 注入件不被关闭（生命周期归调用方）
    assert not injected.is_closed
    await injected.aclose()
