"""水鱼 OAuth-only 绑定与查询测试。

水鱼已停止提供 Import-Token 新入口；插件两条国服源统一只接受 OAuth。
本文件验证旧 Import-Token/公开标识不会成为查询凭据、subject 装配稳定，
以及 OAuth 成功/拒绝/配额/单曲路径上的用户文案。
"""

import hashlib
from pathlib import Path

import respx
import pytest

AUTH_TOKEN = "https://auth.diving-fish.com/oauth/token"
BASE_DF = "https://www.diving-fish.com/api/maimaidxprober"
CID, SECRET = "test-client-id", "test-client-secret"

# 199 的 DX 谱（songs fixture 已种子），成绩结构对齐 maimai_py _deser_score
SCORE_JSON = {
    "song_id": 10199,
    "level": "13",
    "level_index": 3,
    "achievements": 100.5,
    "fc": "ap",
    "fs": "fsd",
    "dxScore": 2000,
    "rate": "sssp",
    "ra": 300,
}


def test_divingfish_provider_is_oauth_only():
    """开发者 Token 参数已从上游移除，防止旧注入路径回流。"""
    import inspect

    from maimai_py import DivingFishProvider

    assert "developer_token" not in inspect.signature(DivingFishProvider).parameters
    with pytest.raises(TypeError):
        DivingFishProvider(developer_token="legacy")


def _subject(external_id: str) -> str:
    return "ref:" + hashlib.sha256(f"{CID}:{external_id}".encode()).hexdigest()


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
async def oauth(monkeypatch):
    """打开 OAuth 配置并清理 client 级换票缓存。"""
    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.client import client as maimai_client
    from nonebot_plugin_awmc_helper.core.client import divingfish_provider

    monkeypatch.setattr(
        plugin_config, "awmc_divingfish_oauth_client_id", CID, raising=False
    )
    monkeypatch.setattr(
        plugin_config, "awmc_divingfish_oauth_client_secret", SECRET, raising=False
    )
    monkeypatch.setattr(divingfish_provider, "client_id", CID, raising=False)
    monkeypatch.setattr(divingfish_provider, "client_secret", SECRET, raising=False)
    await maimai_client._cache.clear(namespace="divingfish_oauth")
    yield
    await maimai_client._cache.clear(namespace="divingfish_oauth")


def _token_ok() -> dict:
    return {
        "access_token": "token-1",
        "token_type": "Bearer",
        "expires_in": 300,
        "scope": "prober.records.read",
    }


@pytest.mark.asyncio
async def test_identifier_requires_oauth_and_uses_subject(db, oauth):
    """公开用户名/QQ/旧 Import-Token 均不构成凭据；OAuth 后统一带 subject。"""
    from nonebot_plugin_awmc_helper.core.binding import (
        DF_OAUTH_ONLY_HINT,
        BindingError,
        binding_service,
    )

    binding = await binding_service.ensure("qq", "10001")
    with pytest.raises(BindingError, match=DF_OAUTH_ONLY_HINT):
        binding_service.identifier(binding)

    await binding_service.bind_divingfish_oauth(binding, sub="20560")
    ident = binding_service.identifier(binding)
    assert ident.qq == 10001
    assert ident.credentials == _subject("10001")
    assert binding_service.full_identifier(binding).credentials == _subject("10001")

    # 授权后同步用户名只改变公开资料键，不漂移冻结 subject
    await binding_service.learn_divingfish_username(binding, "tester")
    ident3 = binding_service.identifier(binding)
    assert ident3.username == "tester"
    assert ident3.qq is None
    assert ident3.credentials == _subject("10001")


@pytest.mark.asyncio
async def test_legacy_import_token_is_ignored(db, oauth):
    """旧库残留 Import-Token 不会参与 identifier 路由或可用性判定。"""
    from nonebot_plugin_awmc_helper.core.binding import (
        DF_OAUTH_ONLY_HINT,
        BindingError,
        binding_service,
    )

    binding = await binding_service.ensure("qq", "10001")
    binding.divingfish_import_token = "legacy-token"
    assert not binding_service.has_usable_credentials(binding)
    with pytest.raises(BindingError, match=DF_OAUTH_ONLY_HINT):
        binding_service.full_identifier(binding)


@pytest.mark.asyncio
async def test_identifier_without_oauth_rejected(db, monkeypatch):
    """部署未配置 OAuth 时，旧公开键绑定也直接要求重新授权。"""
    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.binding import (
        DF_OAUTH_ONLY_HINT,
        BindingError,
        binding_service,
    )

    monkeypatch.setattr(plugin_config, "awmc_divingfish_oauth_client_id", None)
    binding = await binding_service.ensure("qq", "10001")
    with pytest.raises(BindingError, match=DF_OAUTH_ONLY_HINT):
        binding_service.identifier(binding)


@pytest.mark.asyncio
async def test_scores_all_oauth_covered(db, songs, oauth):
    """设备授权用户：全量成绩走 OAuth Bearer（records 端点）。"""
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("qq", "10001")
    await binding_service.bind_divingfish_oauth(binding, sub="20560")
    with respx.mock(assert_all_called=False) as m:
        token_route = m.post(AUTH_TOKEN).respond(json=_token_ok())
        records_route = m.get(f"{BASE_DF}/player/records").respond(
            json={"records": [SCORE_JSON]}
        )
        scores = await score_service.get_scores_all(binding)

    assert token_route.called
    assert records_route.called
    assert len(scores.scores) == 1
    assert scores.scores[0].id == 199


@pytest.mark.asyncio
async def test_scores_all_requires_oauth(db, songs, oauth):
    """未授权行在全量成绩入口即被拦，不发任何水鱼请求。"""
    from nonebot_plugin_awmc_helper.core.score import UserScoreError, score_service
    from nonebot_plugin_awmc_helper.core.binding import (
        DF_OAUTH_ONLY_HINT,
        binding_service,
    )

    binding = await binding_service.ensure("qq", "10001")
    with respx.mock(assert_all_called=False) as m:
        route = m.get(f"{BASE_DF}/player/records").respond(json={"records": []})
        with pytest.raises(UserScoreError, match=DF_OAUTH_ONLY_HINT):
            await score_service.get_scores_all(binding)
    assert not route.called


@pytest.mark.asyncio
async def test_scores_oauth_denied_copy(db, songs, oauth):
    """OAuth 授权被撤销时给出重新授权文案。"""
    from nonebot_plugin_awmc_helper.core.score import UserScoreError, score_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("qq", "10001")
    await binding_service.bind_divingfish_oauth(binding, sub="20560")
    with respx.mock(assert_all_called=False) as m:
        m.post(AUTH_TOKEN).respond(
            status_code=400,
            json={"error": "consent_required", "error_description": "not consented"},
        )
        with pytest.raises(UserScoreError, match="未授权本 bot"):
            await score_service.get_scores_all(binding)


@pytest.mark.asyncio
async def test_scores_all_quota_copy(db, songs, oauth):
    """429 → 每日配额文案（不再裸抛 HTTP 错误）。"""
    from nonebot_plugin_awmc_helper.core.score import UserScoreError, score_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("qq", "10001")
    await binding_service.bind_divingfish_oauth(binding, sub="20560")
    with respx.mock(assert_all_called=False) as m:
        m.post(AUTH_TOKEN).respond(json=_token_ok())
        m.get(f"{BASE_DF}/player/records").respond(
            status_code=429, json={"message": "已超出今日请求上限"}
        )
        with pytest.raises(UserScoreError, match="配额"):
            await score_service.get_scores_all(binding)


@pytest.mark.asyncio
async def test_b50_no_public_fallback(db, songs, oauth):
    """OAuth 被拒时不再回落到公开键；显式用户名代查才走公开端点。"""
    from nonebot_plugin_awmc_helper.core.score import UserScoreError, score_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("qq", "10001")
    await binding_service.bind_divingfish_oauth(binding, sub="20560")
    with respx.mock(assert_all_called=False) as m:
        m.post(AUTH_TOKEN).respond(
            status_code=400,
            json={"error": "consent_required", "error_description": "not consented"},
        )
        public_route = m.post(f"{BASE_DF}/query/player").respond(
            json={"username": "tester"}
        )
        with pytest.raises(UserScoreError, match="未授权本 bot"):
            await score_service.get_b50(binding)
    assert not public_route.called


@pytest.mark.asyncio
async def test_minfo_oauth_covered(db, songs, oauth):
    """设备授权用户：单曲成绩走 OAuth Bearer（music_id-only 请求体）。"""
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    song = await song_service.by_id(199)
    assert song is not None
    binding = await binding_service.ensure("qq", "10001")
    await binding_service.bind_divingfish_oauth(binding, sub="20560")
    with respx.mock(assert_all_called=False) as m:
        m.post(AUTH_TOKEN).respond(json=_token_ok())
        record_route = m.post(f"{BASE_DF}/player/record").respond(
            json={"10199": [SCORE_JSON]}
        )
        result = await score_service.get_minfo(song, binding)

    assert record_route.called
    assert result is not None
    assert len(result.scores) == 1


@pytest.mark.asyncio
async def test_minfo_uncovered_copy(db, songs, oauth):
    """无 OAuth 时单曲入口直接引导授权。"""
    from nonebot_plugin_awmc_helper.core.score import UserScoreError, score_service
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.binding import (
        DF_OAUTH_ONLY_HINT,
        binding_service,
    )

    song = await song_service.by_id(199)
    assert song is not None
    binding = await binding_service.ensure("qq", "10001")
    with pytest.raises(UserScoreError, match=DF_OAUTH_ONLY_HINT):
        await score_service.get_minfo(song, binding)
