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


USER_BASE = "https://maimai.lxns.net/api/v0/user/chunithm"

_PLAYER = {
    "name": "PLAYER",
    "rating": 16.52,
    "friend_code": 1122334455667,
    "level": 68,
    "class_emblem": {"base": 5, "medal": 5},
    "over_power": 82450.5,
    "over_power_progress": 64.2,
    "trophy": {"id": 100, "name": "NEW COMER", "color": "rainbow"},
    "character": {"id": 10, "name": "ChuniPenguin"},
    "name_plate": {"id": 20, "name": "Default"},
}

_SCORE = {
    "id": 3,
    "song_name": "B.B.K.K.B.K.K.",
    "level": "14+",
    "level_index": 3,
    "score": 1009200,
    "rating": 16.85,
    "clear": "clear",
    "full_combo": "alljustice",
    "rank": "sssp",
}


@respx.mock
@pytest.mark.asyncio
async def test_user_and_dev_player_endpoints():
    """C2 玩家族端点：个人 API 走 /api/v0/user/chunithm + Bearer 头；
    开发者 API 走 /api/v0/chunithm/player/{fc} + 无 Bearer 头。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.lxns import (
        LxnsAuthError,
        LxnsNotFoundError,
        ChunithmLxnsClient,
    )

    with respx.mock(assert_all_called=True) as m:
        r_up = m.get(f"{USER_BASE}/player").respond(
            json={"success": True, "code": 200, "data": _PLAYER}
        )
        r_ub = m.get(f"{USER_BASE}/player/bests").respond(
            json={
                "success": True,
                "code": 200,
                "data": {"bests": [_SCORE], "selections": [], "new_bests": [_SCORE]},
            }
        )
        r_us = m.get(f"{USER_BASE}/player/scores").respond(
            json={"success": True, "code": 200, "data": [_SCORE]}
        )
        r_ut = m.get(f"{USER_BASE}/player/trend?version=24000").respond(
            json={
                "success": True,
                "code": 200,
                "data": [
                    {
                        "rating": 16.52,
                        "bests_rating": 16.50,
                        "selections_rating": 16.40,
                        "new_bests_rating": 16.60,
                        "date": "2026-12-03",
                    }
                ],
            }
        )
        r_dp = m.get(f"{BASE}/player/1122334455667").respond(
            json={"success": True, "code": 200, "data": _PLAYER}
        )
        r_db = m.get(f"{BASE}/player/1122334455667/bests").respond(
            json={
                "success": True,
                "code": 200,
                "data": {"bests": [_SCORE], "selections": [], "new_bests": []},
            }
        )

        client = ChunithmLxnsClient(developer_token="dev-secret")
        p = await client.user_player("oauth-jwt")
        b = await client.user_bests("oauth-jwt")
        s = await client.user_scores("oauth-jwt")
        t = await client.user_trend("oauth-jwt", version=24000)
        dp = await client.player(1122334455667)
        db = await client.bests(1122334455667)

    assert p.friend_code == 1122334455667
    assert len(b.bests) == 1
    assert len(b.new_bests) == 1
    assert len(s) == 1
    assert t[0].rating == 16.52
    assert dp.name == "PLAYER"
    assert len(db.bests) == 1
    assert r_up.calls.last.request.headers["Authorization"] == "Bearer oauth-jwt"
    assert r_ub.calls.last.request.headers["Authorization"] == "Bearer oauth-jwt"
    assert r_us.calls.last.request.headers["Authorization"] == "Bearer oauth-jwt"
    assert r_ut.calls.last.request.headers["Authorization"] == "Bearer oauth-jwt"
    assert r_dp.calls.last.request.headers["Authorization"] == "dev-secret"
    assert r_db.calls.last.request.headers["Authorization"] == "dev-secret"

    # 错误分类：404 → LxnsNotFoundError（未同步），403 → LxnsAuthError（隐私）
    with respx.mock(assert_all_called=True) as m:
        m.get(f"{USER_BASE}/player").respond(status_code=404)
        with pytest.raises(LxnsNotFoundError):
            await ChunithmLxnsClient().user_player("oauth-jwt")

    with respx.mock(assert_all_called=True) as m:
        m.get(f"{BASE}/player/1122334455667").respond(status_code=403)
        with pytest.raises(LxnsAuthError) as exc_info:
            await ChunithmLxnsClient(developer_token="dev").player(1122334455667)
    assert exc_info.value.status_code == 403
