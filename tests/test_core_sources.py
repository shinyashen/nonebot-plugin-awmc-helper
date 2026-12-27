"""core/sources 数据源注册表测试：能力声明与实现一致性、视图、门禁与派生文案。

核心守护：``capabilities`` 显式声明 ⟺ 适配器覆写了对应方法——「支持什么」
的单一事实如果两处漂移（声明漏覆写 / 覆写漏声明），在这里显式失败。
"""

import pytest

# 能力域 → SourceBase 方法名（一致性守护的映射表；加能力域必须同步这里）
_CAP_METHODS = {
    "B50": "get_b50",
    "MINFO": "get_minfo",
    "SCORES_ALL": "get_scores_all",
    "PLATES": "get_plates",
    "PLAYER": "get_player",
    "MY_RANKING": "get_my_ranking",
    "TREND": "get_trend",
}


@pytest.fixture
async def db(tmp_path):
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


# ---------------------------------------------------------------- 注册表一致性


def test_capabilities_match_overridden_methods():
    """每个源 capabilities 声明 ⟺ 覆写了对应方法（注册表单一事实的防漂移守护）。"""
    from nonebot_plugin_awmc_helper.core.sources import SOURCES, Capability, SourceBase

    for src in SOURCES.values():
        for cap in Capability:
            declared = cap in src.capabilities
            overridden = getattr(type(src), _CAP_METHODS[cap.name]) is not getattr(
                SourceBase, _CAP_METHODS[cap.name]
            )
            assert declared == overridden, (
                f"{src.key}.{cap.name}：声明/覆写不一致"
                f"（declared={declared}, overridden={overridden}）"
            )


def test_registry_shape():
    """三源注册齐全，(game, service) 二维键（D5）与 SERVICE_* 对应；
    source_of 兼容层保签名（D13）走舞萌面。"""
    from nonebot_plugin_awmc_helper.core.binding import (
        SERVICE_NET,
        SERVICE_LXNS,
        SERVICE_DIVINGFISH,
    )
    from nonebot_plugin_awmc_helper.core.sources import (
        SOURCES,
        UserScoreError,
        source_of,
        source_for,
    )

    assert set(SOURCES) == {
        ("maimai", SERVICE_DIVINGFISH),
        ("maimai", SERVICE_LXNS),
        ("maimai", SERVICE_NET),
        # C2 中二双源落位（D5 二维注册）：键共享 service 维度，面独立
        ("chunithm", SERVICE_LXNS),
        ("chunithm", SERVICE_DIVINGFISH),
    }
    assert source_of(SERVICE_NET).view == "jp"
    assert source_of(SERVICE_LXNS).view == "cn"
    assert source_of(SERVICE_DIVINGFISH).view == "cn"
    # 未知键显式报错，不跨源回落水鱼
    with pytest.raises(UserScoreError, match="当前数据源设置已失效"):
        source_of("??")
    # 二维查表：中二双源可达、未知 game/service None（无跨游戏回落）
    assert source_for("chunithm", SERVICE_LXNS) is not None
    assert source_for("chunithm", SERVICE_DIVINGFISH) is not None
    assert source_for("chunithm", SERVICE_NET) is None  # NET 仅舞萌
    assert source_for("??", SERVICE_DIVINGFISH) is None
    assert source_for("maimai", SERVICE_NET) is source_of(SERVICE_NET)


def test_chu_sources_shape():
    """中二双源面（C2）：game 维度正确、落雪独有 TREND、水鱼无 TREND。"""
    from nonebot_plugin_awmc_helper.core.binding import SERVICE_LXNS, SERVICE_DIVINGFISH
    from nonebot_plugin_awmc_helper.core.sources import (
        Capability,
        ChuSourceBase,
        source_for,
    )
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    lx = source_for(GAME_CHUNITHM, SERVICE_LXNS)
    assert lx is not None
    assert isinstance(lx, ChuSourceBase)
    assert lx.game == GAME_CHUNITHM
    assert lx.capabilities == {
        Capability.B50,
        Capability.PLAYER,
        Capability.SCORES_ALL,
        Capability.TREND,
    }

    df = source_for(GAME_CHUNITHM, SERVICE_DIVINGFISH)
    assert df is not None
    assert isinstance(df, ChuSourceBase)
    assert df.game == GAME_CHUNITHM
    assert df.capabilities == {
        Capability.B50,
        Capability.PLAYER,
        Capability.SCORES_ALL,
    }


def test_support_note_per_game():
    """能力标注按游戏面过滤（C2 注册表跨游戏二维后的口径修正）：
    舞萌面 MINFO 全支持 → None；中二面未接 MINFO → 标两源均不支持；
    TREND 仅落雪中二支持 → 标「仅落雪数据源」。"""
    from nonebot_plugin_awmc_helper.core.sources import Capability, support_note

    assert support_note(Capability.MINFO) is None  # 舞萌面（默认参数，D13 零变化）
    note = support_note(Capability.MINFO, "chunithm")
    assert note is not None
    assert "水鱼" in note
    assert "落雪" in note
    assert support_note(Capability.B50, "chunithm") is None
    assert support_note(Capability.TREND, "chunithm") == "仅落雪数据源"


def test_capability_matrix():
    """能力矩阵：NET b50/minfo/全量/牌子；落雪缺 MY_RANKING；水鱼覆盖舞萌全能力。"""
    from nonebot_plugin_awmc_helper.core.sources import (
        Capability,
        source_of,
    )

    assert source_of("net").capabilities == {
        Capability.B50,
        Capability.MINFO,
        Capability.SCORES_ALL,
        Capability.PLATES,
    }
    assert Capability.MY_RANKING not in source_of("lxns").capabilities
    assert source_of("divingfish").capabilities == {
        Capability.B50,
        Capability.MINFO,
        Capability.SCORES_ALL,
        Capability.PLATES,
        Capability.PLAYER,
        Capability.MY_RANKING,
    }


# ---------------------------------------------------------------- 门禁与派生文案


async def test_facade_gates_unsupported(db, songs, monkeypatch):
    """门面路由：NET 牌子走本地判牌、落雪我的排名 → 统一暂不支持。"""
    from nonebot_plugin_awmc_helper.core.score import UserScoreError, score_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.net_score import net_score_service

    # NET 牌子（2026-10-04 开放）：窗口成绩 + JP 视图 → LocalPlates
    async def fake_scores(_b):
        return [], True

    async def fake_jp_all():
        return []

    monkeypatch.setattr(net_score_service, "get_scores", fake_scores)
    monkeypatch.setattr(
        "nonebot_plugin_awmc_helper.core.sources.song_service.jp_all", fake_jp_all
    )
    net_binding = await binding_service.ensure("qq", "70001")
    await binding_service.bind_net(net_binding, sega_id="sid", password="pw")
    plates = await score_service.get_plates(net_binding, "丸将")
    assert await plates.get_cleared() == []
    assert await plates.get_remained() == []

    # NET 全量成绩已接入：窗口缓存组装 → MaimaiScores 同构（b35/b15 为空库）
    ms = await score_service.get_scores_all(net_binding)
    assert ms.scores == []
    assert ms.rating == 0
    assert ms.rating_b35 == 0
    assert ms.rating_b15 == 0

    lx_binding = await binding_service.ensure("qq", "70002")
    await binding_service.bind_lxns(
        lx_binding, token="t", refresh_token="rt", friend_code=123456
    )
    with pytest.raises(UserScoreError, match="落雪数据源暂不支持RA 排名"):
        await score_service.get_my_ranking(lx_binding)


async def test_my_ranking_divingfish(db, songs, monkeypatch):
    """水鱼我的排名：榜单定位逻辑随适配器迁移后的正常路径与未上榜路径。"""
    import respx
    from mocks import seed_divingfish_oauth

    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.ext.divingfish import RankUser

    async def fake_ranking():
        return [
            RankUser(username="someone", ra=12000),
            RankUser(username="tester", ra=300),
        ]

    monkeypatch.setattr(
        "nonebot_plugin_awmc_helper.core.sources.df_ext.rating_ranking",
        fake_ranking,
    )
    payload = {
        "username": "tester",
        "rating": 300,
        "nickname": "tester",
        "plate": "彩将",
        "additional_rating": 1,
        "charts": {"sd": [], "dx": []},
    }
    binding = await binding_service.ensure("qq", "70003")
    await seed_divingfish_oauth(binding, "tester")
    with respx.mock(assert_all_called=False) as m:
        m.post("https://www.diving-fish.com/api/maimaidxprober/query/player").respond(
            json=payload
        )
        hit = await score_service.get_my_ranking(binding)
    assert hit is not None
    entry, rank = hit
    assert entry.username == "tester"
    assert rank == 2


# ---------------------------------------------------------------- 中二双源 respx（C2）


async def test_chu_lxns_source_oauth_only(db, monkeypatch):
    """落雪中二适配器（OAuth-only）：
    - OAuth Bearer 走个人 API 并自动学中二好友码落 profile(chunithm)；
    - 个人 API 404（未同步中二数据）且无好友码 → 给出同步引导文案；
    - 只有好友码而无 OAuth → 门禁不通过、不发开发者 API；
    - TREND 能力正常返回。
    """
    import respx

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core.binding import SERVICE_LXNS, binding_service
    from nonebot_plugin_awmc_helper.core.sources import (
        ChuLxnsSource,
        UserScoreError,
        source_for,
    )
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM
    from nonebot_plugin_awmc_helper.core.games.chunithm.lxns import ChunithmLxnsClient

    src = source_for(GAME_CHUNITHM, SERVICE_LXNS)
    assert isinstance(src, ChuLxnsSource)
    # 注入干净客户端（免污染全局单例的 smart transport）
    test_client = ChunithmLxnsClient(developer_token="dev-tok")
    monkeypatch.setattr(src, "_client", lambda: test_client)

    player_json = {
        "name": "ChuUser",
        "rating": 16.45,
        "friend_code": 9876543210123,
        "level": 50,
        "class_emblem": {"base": 3, "medal": 2},
        "over_power": 50000.0,
        "over_power_progress": 50.0,
    }
    bests_json = {
        "bests": [
            {
                "id": 3,
                "song_name": "B.B.K.K.B.K.K.",
                "level": "14+",
                "level_index": 3,
                "score": 1009000,
                "rating": 16.85,
                "full_combo": "alljustice",
                "rank": "sssp",
            }
        ],
        "selections": [],
        "new_bests": [
            {
                "id": 2816,
                "song_name": "RE Aoharu",
                "level": "13",
                "level_index": 3,
                "score": 1008000,
                "rating": 15.10,
                "full_combo": "fullcombo",
                "rank": "sss",
            }
        ],
    }

    # 1) OAuth Bearer 走个人 API + 自动学中二好友码
    binding = await binding_service.ensure("qq", "80001")
    await binding_service.bind_lxns(
        binding,
        token="chu-jwt",
        refresh_token="chu-rt",
        friend_code=111111,
    )
    profile = await binding_service.profile_of(binding, GAME_CHUNITHM)
    assert profile.lxns_friend_code is None

    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player").respond(
            json={"success": True, "code": 200, "data": player_json}
        )
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player/bests").respond(
            json={"success": True, "code": 200, "data": bests_json}
        )
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player/trend").respond(
            json={
                "success": True,
                "code": 200,
                "data": [
                    {
                        "rating": 16.45,
                        "bests_rating": 16.4,
                        "selections_rating": 16.3,
                        "new_bests_rating": 16.5,
                    }
                ],
            }
        )
        res = await src.chu_b50(binding, profile)
        trend = await src.get_trend(binding)

    assert res.rating == 16.45
    assert res.player is not None
    assert res.player_name == "ChuUser"
    assert len(res.bests.bests) == 1
    assert len(res.bests.new_bests) == 1
    assert len(trend) == 1
    # 自动学到的中二好友码与舞萌好友码互不串
    saved_chu = await store.get_profile("qq", "80001", GAME_CHUNITHM)
    saved_mai = await store.get_profile("qq", "80001", "maimai")
    assert saved_chu is not None
    assert saved_chu.lxns_friend_code == 9876543210123
    assert saved_mai is not None
    assert saved_mai.lxns_friend_code == 111111

    # 2) 个人 API 404（未同步中二数据）且无好友码 → 提示先同步
    b_unsync = await binding_service.ensure("qq", "80002")
    await binding_service.bind_lxns(
        b_unsync, token="chu-jwt-2", refresh_token="chu-rt-2", friend_code=None
    )
    p_unsync = await binding_service.profile_of(b_unsync, GAME_CHUNITHM)
    with respx.mock(assert_all_called=False) as m:
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player").respond(
            status_code=404
        )
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player/bests").respond(
            status_code=404
        )
        with pytest.raises(UserScoreError, match="尚未同步中二节奏数据"):
            await src.chu_b50(b_unsync, p_unsync)

    # 3) 仅好友码：不再构成 OAuth 凭据，不触发开发者 API
    b_fc = await binding_service.ensure("qq", "80003")
    p_fc = await binding_service.profile_of(b_fc, GAME_CHUNITHM)
    await binding_service.bind_chunithm_friend_code(p_fc, 9876543210123)
    with respx.mock(assert_all_called=False) as m:
        dev_route = m.get(
            "https://maimai.lxns.net/api/v0/chunithm/player/9876543210123"
        ).respond(status_code=403)
        with pytest.raises(UserScoreError, match="仅支持 OAuth"):
            await src.chu_player(b_fc, p_fc)
    assert not dev_route.called


async def test_chu_divingfish_source_public_and_records(db):
    """水鱼中二适配器（OAuth-only）：
    - 公开 query/player（用户名优先不带 qq / QQ 公开查 / b50 <用户名> 公开代查）；
    - fc 简写（fc/aj/ajc）归一为 ChuFullComboType + 分数推导 rank；
    - OAuth Bearer 读 /player/records 全量成绩；
    - TREND 走 SourceBase 默认拒答。
    """
    import respx
    from mocks import seed_divingfish_oauth

    from nonebot_plugin_awmc_helper.core.binding import (
        SERVICE_DIVINGFISH,
        binding_service,
    )
    from nonebot_plugin_awmc_helper.core.sources import (
        UserScoreError,
        ChuDivingFishSource,
        source_for,
    )
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import (
        ChuRankType,
        ChuFullComboType,
    )

    src = source_for(GAME_CHUNITHM, SERVICE_DIVINGFISH)
    assert isinstance(src, ChuDivingFishSource)

    df_payload = {
        "username": "df_tester",
        "nickname": "水鱼中二玩家",
        "rating": 15.88,
        "records": {
            "b30": [
                {
                    "cid": 100,
                    "mid": 3,
                    "title": "B.B.K.K.B.K.K.",
                    "level": "14+",
                    "level_index": 3,
                    "level_label": "Master",
                    "ds": 14.7,
                    "score": 1009500,
                    "ra": 16.85,
                    "fc": "aj",
                }
            ],
            "n20": [
                {
                    "cid": 200,
                    "mid": 2816,
                    "title": "RE Aoharu",
                    "level": "13",
                    "level_index": 3,
                    "level_label": "Master",
                    "ds": 13.0,
                    "score": 1007600,
                    "ra": 15.01,
                    "fc": "fc",
                }
            ],
        },
    }

    binding = await binding_service.ensure("qq", "80004")
    await seed_divingfish_oauth(binding, "df_tester")
    profile = await binding_service.profile_of(binding, GAME_CHUNITHM)

    with respx.mock(assert_all_called=True) as m:
        r_token = m.post("https://auth.diving-fish.com/oauth/token").respond(
            json={"access_token": "at-df", "expires_in": 300}
        )
        r_pub = m.post(
            "https://www.diving-fish.com/api/chunithmprober/query/player"
        ).respond(json=df_payload)
        r_rec = m.get(
            "https://www.diving-fish.com/api/chunithmprober/player/records"
        ).respond(
            json={
                "username": "df_tester",
                "nickname": "水鱼中二玩家",
                "rating": 15.88,
                "records": {"best": df_payload["records"]["b30"]},
            }
        )
        res = await src.chu_b50(binding, profile)
        pub = await src.get_b50_public("df_tester")
        all_scores = await src.chu_scores_all(binding, profile)

    # 有用户名时不带 qq（防聊天 QQ ≠ 水鱼 QQ 查错账号）
    assert r_pub.calls[0].request.content == b'{"username":"df_tester"}'
    assert r_token.called
    assert r_rec.calls[0].request.headers["Authorization"] == "Bearer at-df"
    assert res.rating == 15.88
    assert res.player is None
    assert res.player_name == "水鱼中二玩家"
    assert res.bests.bests[0].full_combo == ChuFullComboType.AJ
    assert res.bests.bests[0].rank == ChuRankType.SSSP
    assert res.bests.new_bests[0].full_combo == ChuFullComboType.FC
    assert res.bests.new_bests[0].rank == ChuRankType.SSS
    assert pub.qqid is None
    assert len(all_scores) == 1

    # 水鱼中二不支持 TREND → SourceBase 默认拒答
    with pytest.raises(UserScoreError, match="暂不支持Rating 趋势"):
        await src.get_trend(binding)


def test_derived_texts():
    """帮助标注 / 绑定提示清单 / 拦截文案均从注册表派生。"""
    from nonebot_plugin_awmc_helper.core.sources import (
        Capability,
        source_of,
        support_note,
        command_hints,
    )

    assert support_note(Capability.B50) is None  # 全源支持 → 无标注
    assert support_note(Capability.SCORES_ALL) is None  # 2026-09-30 起 NET 接入
    assert support_note(Capability.PLATES) is None  # 2026-10-04 起 NET 接入
    assert support_note(Capability.MY_RANKING) == "仅水鱼数据源"
    assert command_hints("net") == "b50、minfo、ap50"
    # 拦截文案 = 全名 + 能力标签（玩家信息为 NET 当前唯一保持门禁的查询能力）
    assert str(source_of("net").unsupported(Capability.PLAYER)) == (
        "日服数据源（NET）暂不支持玩家信息，敬请期待后续版本"
    )


def test_view_of_cleared_service_defaults_to_cn():
    """清空/未知 service 的纯曲库视图回落国服，实际查分仍由 source_of 拦截。"""
    from nonebot_plugin_awmc_helper.core.score import score_service

    assert score_service.view_of("") == "cn"
    assert score_service.view_of("unknown") == "cn"


async def test_net_hooks_route_via_facade(db, songs):
    """needs_fetch / player_profile / 视图与能力查询经门面按源路由。"""
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.net_score import net_score_service

    net_binding = await binding_service.ensure("qq", "70004")
    await binding_service.bind_net(net_binding, sega_id="sid", password="pw")
    net_score_service._window_cache.clear()
    net_score_service._fail_until.clear()
    assert score_service.needs_fetch(net_binding) is True
    assert score_service.player_profile(net_binding) is None

    df_binding = await binding_service.ensure("qq", "70005")
    assert score_service.needs_fetch(df_binding) is False
    assert score_service.player_profile(df_binding) is None
    # 视图与能力查询
    assert score_service.view_of(net_binding.service) == "jp"
    assert score_service.view_of(df_binding.service) == "cn"
    assert score_service.supports(net_binding.service, "b50") is True
    assert score_service.supports(net_binding.service, "scores_all") is True
    assert score_service.supports(net_binding.service, "plates") is True


@pytest.mark.asyncio
async def test_get_player_oauth_fallback(db, songs, monkeypatch):
    """水鱼 get_player 的 OAuth 资料兜底（2026-11-06 生产实况复刻）：

    - 已授权、水鱼账号未绑本 QQ、无用户名：公开按 QQ 400 → 换票读 Bearer
      记录端点顶层资料出卡头，并记下授权账号用户名（subject 冻结在 QQ 摘要），
      下次直接走公开键；
    - 账号未同意水鱼用户协议：记录端点 403 → 专项处置文案（而非「没有找到」）；
    - 未完成 OAuth：入口直接引导授权，不发任何水鱼请求。
    """
    import hashlib

    import respx

    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.score import UserScoreError, score_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.sources import DF_AGREEMENT_HINT
    from nonebot_plugin_awmc_helper.core.ext.divingfish import (
        RECORDS_URL,
        QUERY_PLAYER_URL,
    )

    monkeypatch.setattr(plugin_config, "awmc_divingfish_oauth_client_id", "cid")
    monkeypatch.setattr(plugin_config, "awmc_divingfish_oauth_client_secret", "sec")
    token_url = "https://auth.diving-fish.com/oauth/token"
    not_found = {"message": "user not exists"}

    # 已授权、无用户名、水鱼账号未绑本 QQ
    binding = await binding_service.ensure("OneBot V11", "70010")
    await binding_service.bind_divingfish_oauth(binding, sub="9")
    qq_ref = "ref:" + hashlib.sha256(b"cid:70010").hexdigest()
    with respx.mock(assert_all_called=False) as m:
        m.post(QUERY_PLAYER_URL, json={"qq": "70010"}).respond(400, json=not_found)
        exchange = m.post(token_url).respond(
            200, json={"access_token": "at-9", "expires_in": 300}
        )
        m.get(RECORDS_URL).respond(
            200,
            json={
                "username": "real_user",
                "nickname": "Real",
                "rating": 770,
                "additional_rating": 0,
                "plate": None,
                "records": [],
            },
        )
        player = await score_service.get_player(binding)
    assert (player.name, player.rating, player.nickname) == ("real_user", 770, "Real")
    assert player.plate == ""  # 资料缺省值归一为模型类型
    assert f"subject={qq_ref.replace(':', '%3A')}" in (
        exchange.calls[0].request.content.decode()
    )
    got = await binding_service.get("OneBot V11", "70010")
    assert got is not None
    assert got.divingfish_username == "real_user"
    assert binding_service.divingfish_subject(got) == qq_ref

    # 学到用户名后走回公开键：不再换票
    with respx.mock(assert_all_called=False) as m:
        public = m.post(QUERY_PLAYER_URL, json={"username": "real_user"}).respond(
            200,
            json={
                "username": "real_user",
                "rating": 770,
                "nickname": "Real",
                "plate": "",
                "additional_rating": 0,
            },
        )
        exchange = m.post(token_url).respond(500)
        assert (await score_service.get_player(got)).name == "real_user"
    assert public.called
    assert not exchange.called

    # 账号未同意水鱼用户协议：专项处置文案
    pending = await binding_service.ensure("OneBot V11", "70011")
    await binding_service.bind_divingfish_oauth(pending, sub="10")
    with respx.mock(assert_all_called=False) as m:
        m.post(QUERY_PLAYER_URL, json={"qq": "70011"}).respond(400, json=not_found)
        m.post(token_url).respond(200, json={"access_token": "at-10"})
        m.get(RECORDS_URL).respond(
            403, json={"message": "该用户未同意用户协议", "status": "error"}
        )
        with pytest.raises(UserScoreError) as ei:
            await score_service.get_player(pending)
    assert str(ei.value) == DF_AGREEMENT_HINT

    # 未完成 OAuth：入口直接引导授权（不发任何水鱼请求）
    plain = await binding_service.ensure("OneBot V11", "70012")
    with respx.mock(assert_all_called=False) as m:
        m.post(QUERY_PLAYER_URL, json={"qq": "70012"}).respond(400, json=not_found)
        exchange = m.post(token_url).respond(500)
        with pytest.raises(UserScoreError, match="仅支持 OAuth"):
            await score_service.get_player(plain)
    assert not exchange.called


def test_access_denied_hint():
    """数据站拒绝访问文案（主插件与第三方子插件共用的单一事实源）：

    maimai-py 把「未同意用户协议」与「隐私限制」一律抛 PrivacyLimitationError，
    按原话含「协议」分类、按数据源给站点专属文案——两类处置不同（前者本人去
    网页同意协议，后者改隐私开关），不得混用；非此类异常返回 None 供调用方
    继续自己的映射。
    """
    from maimai_py import RateLimitError, PrivacyLimitationError

    from nonebot_plugin_awmc_helper.core.score import access_denied_hint
    from nonebot_plugin_awmc_helper.core.binding import SERVICE_LXNS, SERVICE_DIVINGFISH
    from nonebot_plugin_awmc_helper.core.sources import DF_AGREEMENT_HINT, _map_error
    from nonebot_plugin_awmc_helper.core.ext.divingfish import (
        DivingFishAgreementRequired,
    )

    agreement = PrivacyLimitationError("该用户未同意用户协议")  # 水鱼实测原话
    privacy = PrivacyLimitationError("该玩家已设置隐私")

    # 水鱼：协议 / 隐私分开，各指水鱼自己的处置入口
    assert access_denied_hint(agreement, SERVICE_DIVINGFISH) == DF_AGREEMENT_HINT
    df_privacy = access_denied_hint(privacy, SERVICE_DIVINGFISH)
    assert df_privacy is not None
    assert "禁止第三方查询" in df_privacy
    assert "用户协议" not in df_privacy
    assert "落雪" not in df_privacy

    # 落雪：同样分开，文案指向落雪
    lx_agreement = access_denied_hint(agreement, SERVICE_LXNS)
    lx_privacy = access_denied_hint(privacy, SERVICE_LXNS)
    assert lx_agreement is not None
    assert lx_privacy is not None
    assert "落雪" in lx_agreement
    assert "协议" in lx_agreement
    assert "好友码" not in lx_privacy
    assert "第三方查询" in lx_privacy
    assert "水鱼" not in lx_privacy

    # 数据源不明：协议类按水鱼（唯一实测来源），隐私类给两站合并指引
    assert access_denied_hint(agreement) == DF_AGREEMENT_HINT
    any_privacy = access_denied_hint(privacy)
    assert any_privacy is not None
    assert "水鱼" in any_privacy
    assert "落雪" in any_privacy

    # ext 资料兜底的协议异常同归水鱼协议类
    assert (
        access_denied_hint(DivingFishAgreementRequired("该用户未同意用户协议"))
        == DF_AGREEMENT_HINT
    )

    # 非拒绝访问类：返回 None，交调用方自己的映射
    assert access_denied_hint(RateLimitError("quota")) is None
    assert access_denied_hint(ValueError("x"), SERVICE_DIVINGFISH) is None

    # _map_error 经同一函数、带数据源键；协议判断先于 ExtError 分支（ext 协议
    # 异常也是 ExtError，后判会把水鱼原话直接甩给用户）
    assert str(_map_error(agreement, SERVICE_DIVINGFISH)) == DF_AGREEMENT_HINT
    assert str(_map_error(privacy, SERVICE_LXNS)) == lx_privacy
    assert str(_map_error(DivingFishAgreementRequired("该用户未同意用户协议"))) == (
        DF_AGREEMENT_HINT
    )


def test_developer_token_error_maps_by_source():
    """InvalidDeveloperTokenError 是两端共用的部署凭据异常，文案必须按源区分。"""
    from maimai_py import InvalidDeveloperTokenError

    from nonebot_plugin_awmc_helper.core.binding import (
        SERVICE_LXNS,
        SERVICE_DIVINGFISH,
    )
    from nonebot_plugin_awmc_helper.core.sources import _map_error

    error = InvalidDeveloperTokenError("Developer token is not provided.")
    assert str(_map_error(error, SERVICE_LXNS)) == (
        "落雪开发者 Token 无效或缺失，请联系管理员检查部署配置"
    )
    assert str(_map_error(error, SERVICE_DIVINGFISH)) == (
        "水鱼 OAuth 应用凭据无效或缺失，请联系管理员检查部署配置"
    )
