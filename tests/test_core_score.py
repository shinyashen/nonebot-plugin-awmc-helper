"""core/score 查分服务测试：B50 组装、错误映射文案、落雪 401 续期链与阶梯重试。"""

import dataclasses
from pathlib import Path

import respx
import pytest
from maimai_py.exceptions import InvalidPlayerIdentifierError

BASE_DF = "https://www.diving-fish.com/api/maimaidxprober"


@pytest.fixture
async def db(tmp_path: Path):
    from nonebot_plugin_awmc_helper.core import store

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    yield
    store.set_db_file(None)


@pytest.fixture
async def songs(db):
    from mocks import seed_service

    from nonebot_plugin_awmc_helper.core.songs import song_service

    await seed_service(song_service)
    yield
    song_service._ready.clear()


@pytest.fixture
async def df_oauth(monkeypatch):
    """水鱼 OAuth 配置桩（b50 换票走 provider 内的 OAuth 分支）。"""
    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.client import client as maimai_client
    from nonebot_plugin_awmc_helper.core.client import divingfish_provider

    monkeypatch.setattr(plugin_config, "awmc_divingfish_oauth_client_id", "cid")
    monkeypatch.setattr(plugin_config, "awmc_divingfish_oauth_client_secret", "sec")
    monkeypatch.setattr(divingfish_provider, "client_id", "cid", raising=False)
    monkeypatch.setattr(divingfish_provider, "client_secret", "sec", raising=False)
    await maimai_client._cache.clear(namespace="divingfish_oauth")
    yield
    await maimai_client._cache.clear(namespace="divingfish_oauth")


@pytest.mark.asyncio
async def test_get_b50_divingfish(db, songs, df_oauth):
    """水鱼 B50：respx mock query/player，经真实 maimai-py 客户端。"""
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.ext.divingfish import RECORDS_URL

    binding = await binding_service.ensure("qq", "10001")
    score = {
        "song_id": 10199,  # 199 的 DX 谱
        "level": "13",
        "level_index": 3,
        "achievements": 100.5,
        "fc": "ap",
        "fs": "fsd",
        "dxScore": 2000,
        "rate": "sssp",
        "ra": 300,
    }
    player_payload = {
        "username": "tester",
        "rating": 300,
        "nickname": "tester",
        "plate": "彩将",
        "additional_rating": 1,
        "charts": {"sd": [], "dx": [score]},
    }
    from mocks import seed_divingfish_oauth

    await seed_divingfish_oauth(binding, "tester")
    with respx.mock(assert_all_called=False) as m:
        m.post(f"{BASE_DF}/query/player").respond(json=player_payload)
        m.post("https://auth.diving-fish.com/oauth/token").respond(
            json={"access_token": "at", "expires_in": 300}
        )
        m.get(RECORDS_URL).respond(json={"records": [score]})
        player = await score_service.get_player(binding)
        bests = await score_service.get_b50(binding)

    assert player is not None  # get_player 经数据源适配层，类型上可空
    assert player.name == "tester"
    assert bests.rating == 300
    assert len(bests.scores_b15) == 1  # 199 DX 谱版本 26000 = 当前 CN 版本 → b15


@pytest.mark.asyncio
async def test_score_service_b50_resplit_uses_nominal_previous_generation(
    db, monkeypatch
):
    """统一门面把旧 35/15 返回重排：2026 从 b35 移入 2027 的 b15。"""
    from mocks import make_diff, make_song, make_score, seed_service
    from maimai_py import SongType, LevelIndex, PlayerBests

    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    await seed_service(
        song_service,
        [
            make_song(
                song_id,
                f"s{song_id}",
                version=version,
                diffs=[
                    make_diff(
                        type=SongType.DX,
                        level_index=LevelIndex.MASTER,
                        version=version,
                    )
                ],
            )
            for song_id, version in (
                (199, 25000),
                (200, 25500),
                (201, 26000),
            )
        ],
    )

    older = make_score(
        10199,
        version=25000,
        li=LevelIndex.MASTER,
        song_type=SongType.DX,
    )
    previous = make_score(
        10200,
        version=25500,
        li=LevelIndex.MASTER,
        song_type=SongType.DX,
    )
    current = make_score(
        10201,
        version=26000,
        li=LevelIndex.MASTER,
        song_type=SongType.DX,
    )
    result = PlayerBests(
        rating=0,
        rating_b35=0,
        rating_b15=0,
        scores_b35=[previous, older],
        scores_b15=[current],
    )
    binding = await binding_service.ensure("qq", "10001")
    source = score_service._src(binding)

    async def fake_b50(*_args, **_kwargs):
        return result

    monkeypatch.setattr(source, "get_b50", fake_b50)
    bests = await score_service.get_b50(binding)
    assert {s.version for s in bests.scores_b35} == {25000}
    assert {s.version for s in bests.scores_b15} == {25500, 26000}


@pytest.mark.asyncio
async def test_b50_row_uses_songdb_level_but_keeps_source_rating(db, monkeypatch):
    """B50 行定数按当前曲库回填；成绩源已算出的 RA 原样保留。"""
    from mocks import make_diff, make_song, make_score, seed_service
    from maimai_py import SongType, LevelIndex, PlayerBests

    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    await seed_service(
        song_service,
        [
            make_song(
                1823,
                "Zitronectar",
                diffs=[
                    make_diff(
                        type=SongType.DX,
                        level_index=LevelIndex.MASTER,
                        level_value=14.4,
                        version=26000,
                    )
                ],
            )
        ],
    )
    stale = make_score(
        11823,
        version=26000,
        li=LevelIndex.MASTER,
        song_type=SongType.DX,
        level_value=14.3,
    )
    stale = dataclasses.replace(stale, dx_rating=324)
    result = PlayerBests(
        rating=324,
        rating_b35=0,
        rating_b15=324,
        scores_b35=[],
        scores_b15=[stale],
    )
    binding = await binding_service.ensure("qq", "10001")
    source = score_service._src(binding)

    async def fake_b50(*_args, **_kwargs):
        return result

    monkeypatch.setattr(source, "get_b50", fake_b50)
    bests = await score_service.get_b50(binding)
    row = bests.scores_b15[0]
    assert row.level_value == 14.4
    assert row.dx_rating == 324


@pytest.mark.asyncio
async def test_score_service_filters_invalid_minfo_rows(db, songs, monkeypatch):
    """门面层过滤异常行：普通卡只保留能精确对应谱面的成绩。"""
    from mocks import make_score
    from maimai_py import SongType, LevelIndex, PlayerSong

    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    song = await song_service.by_id(199)
    assert song is not None
    binding = await binding_service.ensure("qq", "10001")
    invalid = make_score(
        10199,
        li=LevelIndex.BASIC,
        song_type=SongType.DX,
        dx_score=2000,
        dx_max=700,
    )
    valid = make_score(10199, song_type=SongType.DX)
    source = score_service._src(binding)

    async def fake_minfo(*_args, **_kwargs):
        return PlayerSong(song=song, scores=[invalid, valid])

    monkeypatch.setattr(source, "get_minfo", fake_minfo)
    result = await score_service.get_minfo(song, binding)
    assert result is not None
    assert len(result.scores) == 1
    assert result.scores[0].id == valid.id
    assert result.scores[0].level_value == 13.0
    assert result.scores[0].title == "チルノのパーフェクトさんすう教室"


@pytest.mark.asyncio
async def test_score_service_filters_invalid_full_scores(db, songs, monkeypatch):
    """全量成绩先清洗再进入表格/条件/star50，异常 RA 不参与分侧合计。"""
    from mocks import make_score
    from maimai_py import SongType, LevelIndex, MaimaiScores

    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.client import client
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("qq", "10001")
    invalid = make_score(
        11516,
        li=LevelIndex.BASIC,
        song_type=SongType.DX,
        dx_score=2871,
        dx_max=735,
    )
    valid = make_score(10199, song_type=SongType.DX)
    result = MaimaiScores(client)
    result.scores = [invalid, valid]
    result.scores_b35 = []
    result.scores_b15 = [invalid, valid]
    result.rating = 999
    result.rating_b35 = 0
    result.rating_b15 = 999
    source = score_service._src(binding)

    async def fake_scores(*_args, **_kwargs):
        return result

    monkeypatch.setattr(source, "get_scores_all", fake_scores)
    got = await score_service.get_scores_all(binding)
    assert len(got.scores) == 1
    assert got.scores[0].id == valid.id
    assert got.scores[0].level_value == 13.0
    assert len(got.scores_b15) == 1
    assert got.scores_b15[0].level_value == 13.0
    assert got.rating_b15 == (got.scores_b15[0].dx_rating or 0)
    assert got.rating == got.rating_b15


@pytest.mark.asyncio
async def test_error_mapping_privacy(db, songs):
    """水鱼 403（非协议类）→ 水鱼专属隐私指引（按绑定数据源给站点文案）。"""
    from mocks import seed_divingfish_oauth

    from nonebot_plugin_awmc_helper.core.score import UserScoreError, score_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("qq", "10001")
    await seed_divingfish_oauth(binding, "tester")
    with respx.mock(assert_all_called=False) as m:
        m.post(f"{BASE_DF}/query/player").respond(
            status_code=403, json={"message": "未授权"}
        )
        with pytest.raises(UserScoreError, match="水鱼查分器设置了隐私限制"):
            await score_service.get_player(binding)


@pytest.mark.asyncio
async def test_lxns_missing_credentials_rejected_without_waterfish_fallback(db, songs):
    """落雪连接无本地凭据时先被绑定层拒绝，不落到水鱼查分器取成绩。"""
    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core.score import UserScoreError, score_service
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("OneBot V11", "30001")
    binding.service = "lxns"
    await store.save_binding(binding)
    song = await song_service.by_id(199)
    assert song is not None

    with pytest.raises(
        UserScoreError,
        match="落雪查分器仅支持 OAuth 绑定",
    ):
        await score_service.get_minfo(song, binding)


@pytest.mark.asyncio
async def test_b50_lxns_not_authorized_does_not_fallback_to_divingfish(
    db, songs, monkeypatch
):
    """落雪授权失败留在落雪源报错，不拿水鱼公开 B50 冒充同一数据源。"""
    from maimai_py.exceptions import PlayerNotAuthorizedError

    from nonebot_plugin_awmc_helper.core import sources
    from nonebot_plugin_awmc_helper.core.score import UserScoreError, score_service
    from nonebot_plugin_awmc_helper.core.client import lxns_provider
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("OneBot V11", "30001")
    await binding_service.bind_lxns(
        binding, token="jwt-token", refresh_token="rt", friend_code=123
    )
    providers = []

    async def not_authorized(identifier, provider=None):
        providers.append(provider)
        raise PlayerNotAuthorizedError("not authorized")

    monkeypatch.setattr(sources.client, "bests", not_authorized)
    with pytest.raises(UserScoreError, match="落雪未授权读取该玩家成绩"):
        await score_service.get_b50(binding)
    assert providers == [lxns_provider]


@pytest.mark.asyncio
async def test_b50_divingfish_has_no_public_fallback(db, songs, monkeypatch):
    """水鱼 OAuth 未授权时不再回退公开查询，避免绕过 OAuth-only 约束。"""
    from mocks import seed_divingfish_oauth
    from maimai_py.exceptions import PlayerNotAuthorizedError

    from nonebot_plugin_awmc_helper.core import sources
    from nonebot_plugin_awmc_helper.core.score import UserScoreError, score_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("qq", "10001")
    await seed_divingfish_oauth(binding, "tester")
    providers = []

    async def oauth_denied(identifier, provider=None):
        providers.append(provider)
        raise PlayerNotAuthorizedError("consent required")

    monkeypatch.setattr(sources.client, "bests", oauth_denied)
    with pytest.raises(UserScoreError, match="未授权本 bot"):
        await score_service.get_b50(binding)
    assert providers == [sources.divingfish_provider]


@pytest.mark.asyncio
async def test_lxns_token_auto_refresh(db, songs, monkeypatch):
    """落雪 personal token 401 → refresh_token 自动续期落库 → 重试成功。

    对齐原版 maimaiDX 的 _on_unauthorized：迁移自 Hoshino 的绑定曾因
    缺刷新流程集体 401（表现为「没有找到这个玩家」），此用例守住修复。
    """
    import httpx
    import respx

    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    monkeypatch.setattr(plugin_config, "awmc_lxns_client_id", "cid")
    monkeypatch.setattr(plugin_config, "awmc_lxns_client_secret", "sec")
    monkeypatch.setattr(plugin_config, "awmc_lxns_redirect_uri", "http://localhost/cb")

    binding = await binding_service.ensure("OneBot V11", "30003")
    await binding_service.bind_lxns(
        binding,
        token="old-token",
        refresh_token="rt-old",
        friend_code=979740832727161,
    )

    score_payload = {
        "id": 10199,
        "level": "13",
        "level_index": 3,
        "achievements": 100.5,
        "fc": "ap",
        "fs": "fsd",
        "dx_score": 2000,
        "dx_rating": 300,
        "rate": "sssp",
        "type": "dx",
    }
    scores_url = "https://maimai.lxns.net/api/v0/user/maimai/player/scores"
    with respx.mock(assert_all_called=False) as m:
        m.get(scores_url).side_effect = [
            httpx.Response(
                401, json={"code": 401, "success": False, "message": "Unauthorized"}
            ),
            httpx.Response(
                200,
                json={"code": 0, "success": True, "data": [score_payload]},
            ),
        ]
        m.post("https://maimai.lxns.net/api/v0/oauth/token").respond(
            json={
                "code": 0,
                "success": True,
                "data": {
                    "access_token": "new-token",
                    "refresh_token": "rt-new",
                    "friend_code": 979740832727161,
                },
            }
        )
        result = await score_service.get_scores_all(binding)

    assert len(result.scores) == 1
    # 新 token 与可能轮换的 refresh_token 均已落库 + 内存对象同步
    assert binding.lxns_token == "new-token"
    assert binding.lxns_refresh_token == "rt-new"
    got = await binding_service.get("OneBot V11", "30003")
    assert got is not None
    assert got.lxns_token == "new-token"


@pytest.mark.asyncio
async def test_lxns_refresh_failure_falls_through(db, songs, monkeypatch):
    """refresh_token 也失效（如落雪侧轮换废弃）时不再重试，正常映射报错。"""
    import respx

    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.score import UserScoreError, score_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    monkeypatch.setattr(plugin_config, "awmc_lxns_client_id", "cid")
    monkeypatch.setattr(plugin_config, "awmc_lxns_client_secret", "sec")
    monkeypatch.setattr(plugin_config, "awmc_lxns_redirect_uri", "http://localhost/cb")

    binding = await binding_service.ensure("OneBot V11", "30003")
    await binding_service.bind_lxns(
        binding, token="old-token", refresh_token="rt-dead", friend_code=123456
    )

    scores_url = "https://maimai.lxns.net/api/v0/user/maimai/player/scores"
    with respx.mock(assert_all_called=False) as m:
        m.get(scores_url).respond(
            401, json={"code": 401, "success": False, "message": "Unauthorized"}
        )
        m.post("https://maimai.lxns.net/api/v0/oauth/token").respond(
            400, json={"code": 400, "success": False, "message": "invalid grant"}
        )
        with pytest.raises(UserScoreError):
            await score_service.get_scores_all(binding)


@pytest.mark.asyncio
async def test_lxns_refresh_dead_oauth_error_body(db, songs, monkeypatch):
    """落雪 OAuth 风格错误体（invalid_grant，无 message 字段）→ 三态 "dead"。

    查询路径对 dead 给「重新绑定落雪」文案而非「没有找到玩家」——rt 30 天
    过期死局的准确定位（Q43 ②；2026-09-28 服务器实测回归）。"""
    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.score import UserScoreError, score_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    monkeypatch.setattr(plugin_config, "awmc_lxns_client_id", "cid")
    monkeypatch.setattr(plugin_config, "awmc_lxns_client_secret", "sec")
    monkeypatch.setattr(plugin_config, "awmc_lxns_redirect_uri", "http://localhost/cb")

    binding = await binding_service.ensure("OneBot V11", "30008")
    await binding_service.bind_lxns(
        binding, token="expired-token", refresh_token="rt-dead", friend_code=123
    )

    scores_url = "https://maimai.lxns.net/api/v0/user/maimai/player/scores"
    with respx.mock(assert_all_called=False) as m:
        m.get(scores_url).respond(
            401, json={"code": 401, "success": False, "message": "unauthorized"}
        )
        m.post("https://maimai.lxns.net/api/v0/oauth/token").respond(
            400,
            json={
                "error": "invalid_grant",
                "error_description": "refresh token expired",
            },
        )
        assert await binding_service.refresh_lxns(binding) == "dead"
        binding2 = await binding_service.get("OneBot V11", "30008")
        assert binding2 is not None
        with pytest.raises(UserScoreError, match="重新「绑定落雪」"):
            await score_service.get_scores_all(binding2)


@pytest.mark.asyncio
async def test_run_retry_ladder_after_refresh(db, songs, monkeypatch):
    """续期成功后的阶梯重试（Q43）：立即 → 5s → 20s 三级；仅 401 合流异常
    继续阶梯，其余异常立即映射；skip 按原错误处理；全败给非技术兜底文案。"""
    from nonebot_plugin_awmc_helper.core import sources as sources_module
    from nonebot_plugin_awmc_helper.core.score import UserScoreError
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("OneBot V11", "30009")
    await binding_service.bind_lxns(
        binding, token="token", refresh_token="rt", friend_code=123
    )

    sleeps: list[float] = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    # 阶梯重试的 sleep 在 core.sources（管线随适配层下沉）
    monkeypatch.setattr(sources_module.asyncio, "sleep", fake_sleep)

    async def make(status: str, n_fail: int):
        sleeps.clear()
        calls = {"n": 0}

        async def fake_refresh(b):
            return status

        async def factory():
            calls["n"] += 1
            if calls["n"] <= n_fail:
                raise InvalidPlayerIdentifierError("unauthorized")
            return "ok"

        monkeypatch.setattr(binding_service, "refresh_lxns", fake_refresh)
        return factory, calls

    async def make_other_error(n_fail: int):
        sleeps.clear()
        calls = {"n": 0}

        async def fake_refresh(b):
            return "refreshed"

        async def factory():
            calls["n"] += 1
            if calls["n"] == 1:
                raise InvalidPlayerIdentifierError("unauthorized")
            if calls["n"] <= 1 + n_fail:
                from maimai_py import PrivacyLimitationError

                raise PrivacyLimitationError("private")
            return "ok"

        monkeypatch.setattr(binding_service, "refresh_lxns", fake_refresh)
        return factory, calls

    # 立即重试成功（窗口 ≈ 0 的常态）
    factory, calls = await make("refreshed", 1)
    assert await sources_module._run(binding, factory) == "ok"
    assert calls["n"] == 2
    assert sleeps == []

    # 5s 后成功
    factory, calls = await make("refreshed", 2)
    assert await sources_module._run(binding, factory) == "ok"
    assert calls["n"] == 3
    assert sleeps == [5]

    # 10s 后成功；进入 10s 档时慢查询提示触发一次
    notices = []

    async def notify_slow():
        notices.append(1)

    factory, calls = await make("refreshed", 3)
    assert await sources_module._run(binding, factory, notify_slow) == "ok"
    assert calls["n"] == 4
    assert sleeps == [5, 10]
    assert len(notices) == 1

    # 全败：非技术兜底文案（不暴露令牌/续期细节）
    factory, calls = await make("refreshed", 99)
    with pytest.raises(UserScoreError, match="暂时无法访问"):
        await sources_module._run(binding, factory, notify_slow)
    assert calls["n"] == 4
    assert sleeps == [5, 10]
    assert len(notices) == 2

    # dead：重绑文案
    factory, calls = await make("dead", 99)
    with pytest.raises(UserScoreError, match="重新「绑定落雪」"):
        await sources_module._run(binding, factory)
    assert calls["n"] == 1
    assert sleeps == []

    # skip（无凭据/网络）：按原错误映射
    factory, calls = await make("skip", 99)
    with pytest.raises(UserScoreError, match="没有找到这个玩家"):
        await sources_module._run(binding, factory)
    assert calls["n"] == 1
    assert sleeps == []

    # 续期后遇到非 401 异常：立即映射（续期阶梯只服务落雪 → 落雪专属文案），不进阶梯
    factory, calls = await make_other_error(1)
    with pytest.raises(UserScoreError, match="落雪查分器设置了隐私限制"):
        await sources_module._run(binding, factory)
    assert calls["n"] == 2
    assert sleeps == []


@pytest.mark.asyncio
async def test_b50_net_error_mapped_to_user_message(db, songs, monkeypatch):
    """NET 抓取层 NetError 经映射表转 UserScoreError 专项文案（L-1）。

    net_score_service.get_scores 抓取失败原样透传 NetError；score 层若只捕
    NetScoreError，专项文案（「SEGA ID 或密码错误」「定期维护中」等）永远
    落不到用户面前。
    """
    from maimai_py import SongType

    from nonebot_plugin_awmc_helper.core.score import UserScoreError, score_service
    from nonebot_plugin_awmc_helper.core.binding import (
        SERVICE_NET,
        binding_service,
    )
    from nonebot_plugin_awmc_helper.core.ext.net import NET_ERROR_MESSAGES, NetError
    from nonebot_plugin_awmc_helper.core.net_score import net_score_service

    binding = await binding_service.ensure("qq", "10002")
    await binding_service.bind_net(binding, sega_id="sid", password="pw")
    assert binding.service == SERVICE_NET

    # NET 适配器委托 net_score_service 单例：patch 单例方法即全链路生效
    async def raise_invalid_credentials(_binding):
        raise NetError("invalid_credentials")

    monkeypatch.setattr(net_score_service, "get_b50", raise_invalid_credentials)
    with pytest.raises(UserScoreError, match="SEGA ID 或密码错误"):
        await score_service.get_b50(binding)
    # 文案与映射表一致（未知 code 回落 str(e)）
    assert NET_ERROR_MESSAGES["invalid_credentials"] == "SEGA ID 或密码错误，请重新绑定"

    async def raise_maintenance(_binding):
        raise NetError("maintenance")

    monkeypatch.setattr(net_score_service, "get_b50", raise_maintenance)
    with pytest.raises(UserScoreError, match="定期维护中"):
        await score_service.get_b50(binding)

    # minfo NET 路径同样映射（门面 get_minfo 按 service 路由到 NET 适配器）
    async def raise_minfo(_binding, _song):
        raise NetError("maintenance")

    monkeypatch.setattr(net_score_service, "get_minfo_scores", raise_minfo)
    from mocks import make_diff, make_song

    song = make_song(199, "测试曲", diffs=[make_diff(type=SongType.STANDARD)])
    with pytest.raises(UserScoreError, match="定期维护中"):
        await score_service.get_minfo(song, binding)
