"""score_query 中二节奏双游戏分派与 @代查端到端测试（D11 / D16 / Q70）。

单列 ``test_score_query_chu.py`` 遵循 D16 体量约定（``test_score_query.py``
已 1900+ 行），覆盖：
- 中二态 ``b50`` 走落雪个人 API + 渲染薄荷卡；
- 中二态 ``b50 <水鱼用户名>`` 公开代查跳过绑定建行；
- ``@代查`` 以发起人游戏为准（D11）：发起人中二态 @ 舞萌未建中二档目标 →
  不给目标建行、回退临时水鱼中二公开查、绝不跨游戏返回舞萌卡；
- ``@代查`` 目标仅有中二落雪好友码 → 走开发者 API；
- 显式前缀 ``chu b50`` 舞萌态单次穿透、群关中二静默（D3/D9）；
- ``中二50`` 字面语义分派（Q70）：舞萌态由 CHU_GATE 静默让给 combo50、
  中二态出中二 b50 卡。
"""

import base64

import respx
import pytest
from fake import fake_group_message_event_v11
from nonebug import App
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

_FAKE_PNG = b"\x89PNG\r\n\x1a\nchu-b50-fake"

_LX_PLAYER = {
    "name": "ChuLxPlayer",
    "rating": 16.88,
    "friend_code": 1234567890123,
    "level": 80,
    "class_emblem": {"base": 5, "medal": 5},
    "over_power": 90000.0,
    "over_power_progress": 75.0,
}

_LX_BESTS = {
    "bests": [
        {
            "id": 3,
            "song_name": "B.B.K.K.B.K.K.",
            "level": "14+",
            "level_index": 3,
            "score": 1009500,
            "rating": 16.85,
            "full_combo": "alljustice",
            "rank": "sssp",
        }
    ],
    "selections": [],
    "new_bests": [],
}

_DF_PAYLOAD = {
    "username": "df_pub",
    "nickname": "水鱼中二",
    "rating": 15.66,
    "records": {
        "b30": [
            {
                "cid": 1,
                "mid": 3,
                "title": "B.B.K.K.B.K.K.",
                "level": "14+",
                "level_index": 3,
                "level_label": "Master",
                "ds": 14.7,
                "score": 1008500,
                "ra": 16.75,
                "fc": "fc",
            }
        ],
        "n20": [],
    },
}


def _expect_session_api(ctx, user_id: int, group_id: int = 87654321) -> None:
    """预期 uninfo UniSession 构造时的群信息/群成员 API 调用。"""
    ctx.should_call_api(
        "get_group_info",
        {"group_id": group_id},
        result={
            "group_id": group_id,
            "group_name": "g",
            "member_count": 1,
            "max_member_count": 10,
        },
    )
    ctx.should_call_api(
        "get_group_member_info",
        {"group_id": group_id, "user_id": user_id, "no_cache": True},
        result={"user_id": user_id, "role": "member", "card": "", "nickname": "t"},
    )


@pytest.fixture
async def chu_env(tmp_path, monkeypatch):
    """隔离 DB + 注入快照中二曲库 + 桩渲染（验证端到端数据/路由/权限，不重绘大图）。"""
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core.binding import SERVICE_LXNS
    from nonebot_plugin_awmc_helper.core.sources import ChuLxnsSource, source_for
    from nonebot_plugin_awmc_helper.core.render.chu import b50 as chu_b50_render
    from nonebot_plugin_awmc_helper.core.render.chu import score_info as chu_score_info
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM
    from nonebot_plugin_awmc_helper.core.games.chunithm.lxns import ChunithmLxnsClient

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    await chu_song_service.inject(chu_fixtures.make_chu_catalog())

    src = source_for(GAME_CHUNITHM, SERVICE_LXNS)
    assert isinstance(src, ChuLxnsSource)
    test_client = ChunithmLxnsClient(developer_token="dev-tok")
    monkeypatch.setattr(src, "_client", lambda: test_client)

    rendered: list[dict] = []

    async def _fake_render(result, *, catalog=None, service="lxns", theme="mint"):
        rendered.append(
            {
                "kind": "b50",
                "player_name": result.player_name,
                "rating": result.rating,
                "service": service,
                "theme": theme,
                "qqid": result.qqid,
            }
        )
        return _FAKE_PNG

    async def _fake_combo_render(
        result,
        *,
        player=None,
        player_name="PLAYER",
        qqid=None,
        catalog=None,
        service="lxns",
        theme="mint",
    ):
        rendered.append(
            {
                "kind": "combo",
                "title": result.title,
                "flat": result.flat,
                "n": len(result.scores),
                "total": result.total_rating,
                "player_name": player_name,
                "service": service,
                "theme": theme,
                "qqid": qqid,
            }
        )
        return _FAKE_PNG

    async def _fake_score_info(row, pairs, *, theme="mint", service=None):
        rendered.append(
            {
                "kind": "minfo",
                "id": row.id,
                "title": row.title,
                "charts": len(pairs),
                "played": sum(1 for _, s in pairs if s is not None),
                "theme": theme,
                "service": service,
            }
        )
        return _FAKE_PNG

    monkeypatch.setattr(chu_b50_render, "chu_b50_bytes", _fake_render)
    monkeypatch.setattr(chu_b50_render, "chu_combo_bytes", _fake_combo_render)
    monkeypatch.setattr(chu_score_info, "song_scores_bytes", _fake_score_info)
    # 成绩列表 e2e 断言文本降级链（渲染另走冒烟）
    from nonebot_plugin_awmc_helper.plugins.tables import chu as chu_table_mod

    monkeypatch.setattr(chu_table_mod, "_try_render", lambda fn, *a, **k: None)
    # 曲绘预热离线桩（禁网）：记录每次预热集（``kind="warm"``）供断言
    from nonebot_plugin_awmc_helper.core.render.chu import assets as chu_assets

    async def _no_net(items, **_kwargs):
        rendered.append({"kind": "warm", "items": list(items)})

    monkeypatch.setattr(chu_assets, "ensure_jackets", _no_net)
    yield rendered
    # 群级开关复原（用例内的「群关中二」会把 87654321 置 False，污染同库
    # 后续用例的 session_game 降级判定）
    from nonebot_plugin_awmc_helper.core.games.registry import (
        CHUNITHM_SWITCH_FEATURE,
    )

    await store.set_group_switch("87654321", CHUNITHM_SWITCH_FEATURE, True)
    store.set_db_file(None)


def _img_reply(user_id: int) -> Message:
    return Message(
        [
            MessageSegment.at(user_id),
            MessageSegment.image(f"base64://{base64.b64encode(_FAKE_PNG).decode()}"),
        ]
    )


@pytest.mark.asyncio
async def test_game_prefix_penetration_routing(app: App, chu_env, monkeypatch):
    """「mai b50 / mai minfo / chu minfo」显式前缀穿透路由（Q76，2026-12-05
    补对称，D3 示例「mai minfo」）：

    - 中二态用户「mai b50 / mai minfo 3」单次穿透执行舞萌链（不切游戏）；
    - 舞萌态用户「chu minfo 3」穿透中二链；「chu b50」既有穿透回归；
    - 群关中二 → 「chu minfo / chu b50」静默（D9）；「mai」头无门禁
      （舞萌恒可用）。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter
    from nonebot_plugin_alconna.uniseg import UniMessage

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM
    from nonebot_plugin_awmc_helper.core.games.registry import CHUNITHM_SWITCH_FEATURE
    from nonebot_plugin_awmc_helper.plugins.score_query import (
        matchers as sq_matchers,
    )

    calls: "list[str]" = []

    def _fake(name: str):
        async def _fn(session, event, arg):
            calls.append(f"{name}:{arg}")
            await UniMessage.text(f" {name}").finish(at_sender=True)

        return _fn

    monkeypatch.setattr(sq_matchers, "_mai_b50", _fake("mai-b50"))
    monkeypatch.setattr(sq_matchers, "_mai_minfo", _fake("mai-minfo"))
    monkeypatch.setattr(sq_matchers, "_chu_minfo", _fake("chu-minfo"))
    monkeypatch.setattr(sq_matchers, "_chu_b50", _fake("chu-b50"))

    star_calls: "list[tuple[int, str]]" = []

    async def _fake_star(cap, session, event, arg):
        star_calls.append((cap, arg))
        await UniMessage.text(f" star50:{cap}:{arg}").finish(at_sender=True)

    monkeypatch.setattr(sq_matchers, "_star_query", _fake_star)

    chu_uid, mai_uid = 57001, 57002
    b = await binding_service.ensure("OneBot V11", str(chu_uid))
    await binding_service.bind_lxns(
        b, token="jwt-self", refresh_token="rt-self", friend_code=111
    )
    await binding_service.set_active_game(b, GAME_CHUNITHM)
    await binding_service.ensure("OneBot V11", str(mai_uid))

    async def _send(matcher, text: str, reply: "str | None", user: int) -> None:
        event = fake_group_message_event_v11(user_id=user, message=Message(text))
        async with app.test_matcher(matcher) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ctx.receive_event(bot, event)
            _expect_session_api(ctx, user)
            if reply is not None:
                ctx.should_call_send(
                    event,
                    Message([MessageSegment.at(user), MessageSegment.text(reply)]),
                    result=None,
                    bot=bot,
                )
            ctx.should_finished()

    # 1) 中二态：mai 头穿透舞萌；chu 头同游戏直执行
    await _send(score_query.mai_b50_prefix, "mai b50", " mai-b50", chu_uid)
    await _send(score_query.mai_minfo_prefix, "mai minfo 3", " mai-minfo", chu_uid)
    await _send(
        score_query.mai_star50_prefix, "mai 7star50 rank2", " star50:7:rank2", chu_uid
    )
    await _send(score_query.mai_star50_prefix, "mai star50", " star50:5:", chu_uid)
    assert calls[-2:] == ["mai-b50:", "mai-minfo:3"]
    assert star_calls == [(7, "rank2"), (5, "")]
    await _send(score_query.chu_minfo_prefix, "chu minfo 2816", " chu-minfo", chu_uid)
    assert calls[-1] == "chu-minfo:2816"

    # 2) 舞萌态：chu 头穿透中二（b50 既有回归 + minfo 新增）
    await _send(score_query.chu_b50_prefix, "chu b50", " chu-b50", mai_uid)
    await _send(score_query.chu_minfo_prefix, "chu minfo 3", " chu-minfo", mai_uid)
    assert calls[-2:] == ["chu-b50:", "chu-minfo:3"]

    # 3) 群关中二：chu 头静默（不落回舞萌链）；mai 头照常（舞萌恒可用）
    await store.set_group_switch("87654321", CHUNITHM_SWITCH_FEATURE, False)
    n = len(calls)
    await _send(score_query.chu_minfo_prefix, "chu minfo 3", None, mai_uid)
    await _send(score_query.chu_b50_prefix, "chu b50", None, mai_uid)
    assert len(calls) == n
    await _send(score_query.mai_b50_prefix, "mai b50", " mai-b50", mai_uid)
    assert calls[-1] == "mai-b50:"
    await store.set_group_switch("87654321", CHUNITHM_SWITCH_FEATURE, True)


@pytest.mark.asyncio
async def test_chu_b50_self_lxns_and_public_username(app: App, chu_env):
    """中二态 b50：
    1) 已绑落雪 OAuth → 走个人 API 渲染中二 b50；
    2) b50 <水鱼用户名> → 走水鱼中二公开代查，不给未绑定发送者建行。
    """
    import nonebot

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    b = await binding_service.ensure("OneBot V11", "10001")
    await binding_service.bind_lxns(
        b, token="jwt-self", refresh_token="rt-self", friend_code=111
    )
    await binding_service.set_active_game(b, GAME_CHUNITHM)

    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player").respond(
            json={"success": True, "code": 200, "data": _LX_PLAYER}
        )
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player/bests").respond(
            json={"success": True, "code": 200, "data": _LX_BESTS}
        )
        async with app.test_matcher(score_query.b50) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(user_id=10001, message=Message("b50"))
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 10001)
            ctx.should_call_send(ev, _img_reply(10001), result=None, bot=bot)
            ctx.should_finished()

    assert chu_env[-1]["player_name"] == "ChuLxPlayer"
    assert chu_env[-1]["service"] == "lxns"
    assert chu_env[-1]["theme"] == "mint"

    # 带用户名参数：公开代查水鱼中二
    with respx.mock(assert_all_called=True) as m:
        r = m.post(
            "https://www.diving-fish.com/api/chunithmprober/query/player"
        ).respond(json=_DF_PAYLOAD)
        async with app.test_matcher(score_query.b50) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(
                user_id=10001, message=Message("b50 df_pub")
            )
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 10001)
            ctx.should_call_send(ev, _img_reply(10001), result=None, bot=bot)
            ctx.should_finished()

    assert r.calls.last.request.content == b'{"username":"df_pub"}'
    assert chu_env[-1]["service"] == "divingfish"
    assert chu_env[-1]["qqid"] is None
    assert await store.get_binding("OneBot V11", "99999") is None


@pytest.mark.asyncio
async def test_chu_b50_at_target_follows_sender_game(app: App, chu_env):
    """中二 @代查也只接受目标本人的 OAuth；不再回退 QQ 或好友码。"""
    import nonebot

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    # 发起人 A：中二态
    a = await binding_service.ensure("OneBot V11", "20001")
    await binding_service.set_active_game(a, GAME_CHUNITHM)

    # 目标 B（20002）：完全未绑定；中二态 @B → 引导目标先 OAuth，且不建行
    with respx.mock(assert_all_called=False) as m:
        r = m.post(
            "https://www.diving-fish.com/api/chunithmprober/query/player"
        ).respond(json=_DF_PAYLOAD)
        async with app.test_matcher(score_query.b50) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            msg = Message([MessageSegment.text("b50 "), MessageSegment.at(20002)])
            ev = fake_group_message_event_v11(user_id=20001, message=msg)
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 20001)
            ctx.should_call_send(
                ev,
                Message(
                    [
                        MessageSegment.at(20001),
                        MessageSegment.text(
                            " 对方尚未绑定中二查分器，无法代查"
                            "（水鱼可使用「b50 <水鱼用户名>」公开代查）"
                        ),
                    ]
                ),
                result=None,
                bot=bot,
            )
            ctx.should_finished()

    assert not r.called
    assert await store.get_binding("OneBot V11", "20002") is None
    assert await store.get_profile("OneBot V11", "20002", GAME_CHUNITHM) is None

    # 目标 C（20003）：仅好友码而无 OAuth → 同样拦截，不触发开发者 API
    c = await binding_service.ensure("OneBot V11", "20003")
    p_c = await binding_service.profile_of(c, GAME_CHUNITHM)
    await binding_service.bind_chunithm_friend_code(p_c, 1234567890123)

    with respx.mock(assert_all_called=False) as m:
        player_route = m.get(
            "https://maimai.lxns.net/api/v0/chunithm/player/1234567890123"
        ).respond(json={"success": True, "code": 200, "data": _LX_PLAYER})
        bests_route = m.get(
            "https://maimai.lxns.net/api/v0/chunithm/player/1234567890123/bests"
        ).respond(json={"success": True, "code": 200, "data": _LX_BESTS})
        async with app.test_matcher(score_query.b50) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            msg = Message([MessageSegment.text("b50 "), MessageSegment.at(20003)])
            ev = fake_group_message_event_v11(user_id=20001, message=msg)
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 20001)
            ctx.should_call_send(
                ev,
                Message(
                    [
                        MessageSegment.at(20001),
                        MessageSegment.text(
                            " 对方尚未绑定中二查分器，无法代查"
                            "（水鱼可使用「b50 <水鱼用户名>」公开代查）"
                        ),
                    ]
                ),
                result=None,
                bot=bot,
            )
            ctx.should_finished()

    assert not player_route.called
    assert not bests_route.called


@pytest.mark.asyncio
async def test_chu_b50_explicit_prefix_and_zhong_er_50(app: App, chu_env):
    """显式前缀与 Q70「中二50」字面语义：
    - 舞萌态 ``chu b50 df_pub`` 单次穿透查中二；
    - 舞萌态 ``中二50`` 不触发 chu_50_cmd（CHU_GATE 静默，让给舞萌 combo50）；
    - 中二态 ``中二50 df_pub`` 触发 chu_50_cmd 出中二 b50 卡；
    - 群关中二时 ``chu b50 df_pub`` 静默不发消息（D9）。
    """
    import nonebot

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM
    from nonebot_plugin_awmc_helper.core.games.registry import CHUNITHM_SWITCH_FEATURE

    # 1) 舞萌态（默认）：chu b50 穿透
    with respx.mock(assert_all_called=True) as m:
        m.post("https://www.diving-fish.com/api/chunithmprober/query/player").respond(
            json=_DF_PAYLOAD
        )
        async with app.test_matcher(score_query.chu_b50_prefix) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(
                user_id=30001, message=Message("chu b50 df_pub")
            )
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 30001)
            ctx.should_call_send(ev, _img_reply(30001), result=None, bot=bot)
            ctx.should_finished()

    # 2) 舞萌态：中二50 不触发 chu_50_cmd（CHU_GATE 静默）
    async with app.test_matcher(score_query.chu_50_cmd) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ev = fake_group_message_event_v11(user_id=30001, message=Message("中二50"))
        ctx.receive_event(bot, ev)
        _expect_session_api(ctx, 30001)
        ctx.should_not_pass_rule()

    # 3) 中二态：中二50 df_pub 触发 chu_50_cmd
    b = await binding_service.ensure("OneBot V11", "30001")
    await binding_service.set_active_game(b, GAME_CHUNITHM)
    with respx.mock(assert_all_called=True) as m:
        m.post("https://www.diving-fish.com/api/chunithmprober/query/player").respond(
            json=_DF_PAYLOAD
        )
        async with app.test_matcher(score_query.chu_50_cmd) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(
                user_id=30001, message=Message("中二50 df_pub")
            )
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 30001)
            ctx.should_call_send(ev, _img_reply(30001), result=None, bot=bot)
            ctx.should_finished()

    # 4) 本群关闭中二：chu b50 静默（D9）
    await store.set_group_switch("87654321", CHUNITHM_SWITCH_FEATURE, False)
    async with app.test_matcher(score_query.chu_b50_prefix) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ev = fake_group_message_event_v11(
            user_id=30001, group_id=87654321, message=Message("chu b50 df_pub")
        )
        ctx.receive_event(bot, ev)
        _expect_session_api(ctx, 30001, 87654321)
        ctx.should_pass_rule()


_LX_SCORES = [
    {
        "id": 8020,
        "song_name": "B.B.K.K.B.K.K.",
        "level": "0",
        "level_index": 5,
        "score": 1005000,
        "rating": 0.0,
        "rank": "sssp",
    },
    {
        "id": 2816,
        "song_name": "RE Aoharu",
        "level": "13",
        "level_index": 3,
        "score": 1009500,
        "rating": 17.05,
        "full_combo": "alljustice",
        "clear": "absolute",
        "rank": "sssp",
    },
    {
        "id": 3,
        "song_name": "B.B.K.K.B.K.K.",
        "level": "12+",
        "level_index": 3,
        "score": 1007600,
        "rating": 15.55,
        "rank": "sss",
    },
]


def _mock_scores_apis(m) -> None:
    """个人 API 玩家资料 + 全量成绩双端点（条件50 并行拉取）。"""
    m.get("https://maimai.lxns.net/api/v0/user/chunithm/player").respond(
        json={"success": True, "code": 200, "data": _LX_PLAYER}
    )
    m.get("https://maimai.lxns.net/api/v0/user/chunithm/player/scores").respond(
        json={"success": True, "code": 200, "data": _LX_SCORES}
    )


@pytest.mark.asyncio
async def test_chu_combo50_split_and_flat(app: App, chu_env):
    """中二条件组合查询端到端（C3 §6.20）：
    - ``AJ50``（纯成绩类）→ 拆分旧30+新20 满卡、称号条条件口径；
    - ``新曲50``（含谱面类）→ flat 平铺版式；
    - ``AJ50`` 成绩过滤：AJ 徽章命中、无徽章成绩不入选。
    """
    import nonebot

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    b = await binding_service.ensure("OneBot V11", "40001")
    await binding_service.bind_lxns(
        b, token="jwt-self", refresh_token="rt-self", friend_code=111
    )
    await binding_service.set_active_game(b, GAME_CHUNITHM)

    # 1) AJ50：拆分形态
    with respx.mock(assert_all_called=True) as m:
        _mock_scores_apis(m)
        async with app.test_matcher(score_query.chu_combo50) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(user_id=40001, message=Message("AJ50"))
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 40001)
            ctx.should_call_send(ev, _img_reply(40001), result=None, bot=bot)
            ctx.should_finished()

    assert chu_env[-1]["kind"] == "combo"
    assert chu_env[-1]["title"] == "AJ"
    assert chu_env[-1]["flat"] is False
    # AJ 徽章命中 id 2816（新曲侧），id 3 无徽章不入选
    assert chu_env[-1]["n"] == 1
    assert chu_env[-1]["total"] == pytest.approx(17.05)
    assert chu_env[-1]["service"] == "lxns"
    assert chu_env[-1]["theme"] == "mint"

    # 2) 新曲50：flat 平铺形态
    with respx.mock(assert_all_called=True) as m:
        _mock_scores_apis(m)
        async with app.test_matcher(score_query.chu_combo50) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(user_id=40001, message=Message("新曲50"))
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 40001)
            ctx.should_call_send(ev, _img_reply(40001), result=None, bot=bot)
            ctx.should_finished()

    assert chu_env[-1]["kind"] == "combo"
    assert chu_env[-1]["flat"] is True
    assert chu_env[-1]["n"] == 1  # 键集只含 2816 谱面（24000 当前批次）

    # 3) 「中二新曲50」剥「中二」头同口径（Q70 条件面覆盖，2026-12-04 修复）
    with respx.mock(assert_all_called=True) as m:
        _mock_scores_apis(m)
        async with app.test_matcher(score_query.chu_combo50) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(
                user_id=40001, message=Message("中二新曲50")
            )
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 40001)
            ctx.should_call_send(ev, _img_reply(40001), result=None, bot=bot)
            ctx.should_finished()

    assert chu_env[-1]["kind"] == "combo"
    assert chu_env[-1]["title"] == "新曲"
    assert chu_env[-1]["flat"] is True
    assert chu_env[-1]["n"] == 1


@pytest.mark.asyncio
async def test_chu_combo50_guards(app: App, chu_env):
    """误触发防护与门禁（§6.20 继承舞萌）：
    - 纯数字串「1350」静默（零条件不回话、零 API 调用）；
    - 舞萌态「AJ50」被 CHU_GATE 静默（让给舞萌 combo50，D13）；
    - 群关中二 → 静默（D9）。
    """
    import nonebot

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM
    from nonebot_plugin_awmc_helper.core.games.registry import CHUNITHM_SWITCH_FEATURE

    b = await binding_service.ensure("OneBot V11", "41001")
    await binding_service.set_active_game(b, GAME_CHUNITHM)

    # 1) 纯数字静默：无 API 路由（触网即失败）、不回话
    with respx.mock(assert_all_called=True):
        async with app.test_matcher(score_query.chu_combo50) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(user_id=41001, message=Message("1350"))
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 41001)
            ctx.should_finished()

    assert not [r for r in chu_env if r["kind"] == "combo"]

    # 2) 舞萌态：CHU_GATE 静默
    await binding_service.set_active_game(b, "maimai")
    async with app.test_matcher(score_query.chu_combo50) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ev = fake_group_message_event_v11(user_id=41001, message=Message("AJ50"))
        ctx.receive_event(bot, ev)
        _expect_session_api(ctx, 41001)
        ctx.should_not_pass_rule()

    # 3) 群关中二 → 静默（D9；active_game=chunithm 被降级回舞萌）
    await binding_service.set_active_game(b, GAME_CHUNITHM)
    await store_set_group_switch_off(CHUNITHM_SWITCH_FEATURE)
    async with app.test_matcher(score_query.chu_combo50) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ev = fake_group_message_event_v11(user_id=41001, message=Message("AJ50"))
        ctx.receive_event(bot, ev)
        _expect_session_api(ctx, 41001)
        ctx.should_not_pass_rule()


async def store_set_group_switch_off(feature: str) -> None:
    from nonebot_plugin_awmc_helper.core import store

    await store.set_group_switch("87654321", feature, False)


@pytest.mark.asyncio
async def test_chu_minfo_and_we_entry(app: App, chu_env):
    """中二 minfo 单曲成绩卡（C3）：
    - ``minfo 3`` → 普通谱 + WE 谱逐谱面配对出图；
    - ``minfo 8020``（WE 条目 id）→ 归宿主行出卡（WE 归原曲展示）；
    - 未游玩曲目 → 文本提示不画卡。
    """
    import nonebot

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    b = await binding_service.ensure("OneBot V11", "50001")
    await binding_service.bind_lxns(
        b, token="jwt-self", refresh_token="rt-self", friend_code=111
    )
    await binding_service.set_active_game(b, GAME_CHUNITHM)

    # 1) 普通曲：id 3（快照锚，含 WE 戻挂宿主）
    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player/scores").respond(
            json={"success": True, "code": 200, "data": _LX_SCORES}
        )
        async with app.test_matcher(score_query.minfo) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(user_id=50001, message=Message("minfo 3"))
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 50001)
            ctx.should_call_send(ev, _img_reply(50001), result=None, bot=bot)
            ctx.should_finished()

    assert chu_env[-1]["kind"] == "minfo"
    assert chu_env[-1]["id"] == 3
    assert chu_env[-1]["played"] == 2  # MASTER(3) + WE 戻（we_id 8020 双键）；
    # MASTER(2816) 属他曲不配对、WE 成绩不入普通键
    assert chu_env[-1]["service"] == "lxns"  # 卡面署名数据源随 profile（回归：曾漏传）

    # 2) WE 条目 id 8020 → 宿主行（B.B.K.K.B.K.K.）归原曲展示
    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player/scores").respond(
            json={"success": True, "code": 200, "data": _LX_SCORES}
        )
        async with app.test_matcher(score_query.minfo) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(
                user_id=50001, message=Message("minfo 8020")
            )
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 50001)
            ctx.should_call_send(ev, _img_reply(50001), result=None, bot=bot)
            ctx.should_finished()

    assert chu_env[-1]["kind"] == "minfo"
    assert chu_env[-1]["id"] == 3
    assert chu_env[-1]["title"] == "B.B.K.K.B.K.K."

    # 3) 未游玩：成绩流不含该曲 → 文本提示
    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player/scores").respond(
            json={"success": True, "code": 200, "data": _LX_SCORES}
        )
        async with app.test_matcher(score_query.minfo) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(user_id=50001, message=Message("minfo 6"))
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 50001)
            ctx.should_call_send(
                ev,
                Message(
                    [MessageSegment.at(50001), MessageSegment.text(" 尚未游玩过该曲目")]
                ),
                result=None,
                bot=bot,
            )
            ctx.should_finished()


@pytest.mark.asyncio
async def test_chu_minfo_title_lookup_and_list(app: App, chu_env):
    """中二 minfo 曲名定位与多命中列表（Q75，对齐舞萌 entries_for_name 的
    cn_title 链与 ``entries_list_text`` 格式）：别名 miss → CN 标题 → JP 标题
    兜底；多命中出
    「找到N首曲目」+ 逐条日服限定标注 + 列表级说明，格式与「是什么歌」同源。
    取材：快照曲名（B.B.K.K.B.K.K. / Reach For The Stars / In The Blue Sky '01
    / The Metaverse… / ALIVE / Beat Eater）。"""
    from contextlib import nullcontext

    import nonebot

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    uid = 54001
    b = await binding_service.ensure("OneBot V11", str(uid))
    await binding_service.bind_lxns(
        b, token="jwt-self", refresh_token="rt-self", friend_code=111
    )
    await binding_service.set_active_game(b, GAME_CHUNITHM)

    async def _expect(text: str, reply: Message, *, scores: "list | None" = None):
        """发一条 minfo 并断言回复；``scores`` 为 None 表示歧义列表在拉成绩前
        终止（不挂成绩路由：真发了请求会以「暂时无法访问」回复而断言失败）。"""
        if scores is not None:
            respx_mock = respx.mock(assert_all_called=True)
            respx_mock.get(
                "https://maimai.lxns.net/api/v0/user/chunithm/player/scores"
            ).respond(json={"success": True, "code": 200, "data": scores})
            mock_ctx = respx_mock
        else:
            mock_ctx = nullcontext()
        with mock_ctx:
            async with app.test_matcher(score_query.minfo) as ctx:
                bot = ctx.create_bot(
                    base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
                )
                ev = fake_group_message_event_v11(user_id=uid, message=Message(text))
                ctx.receive_event(bot, ev)
                _expect_session_api(ctx, uid)
                ctx.should_call_send(ev, reply, result=None, bot=bot)
                ctx.should_finished()

    def _text(text: str) -> Message:
        return Message([MessageSegment.at(uid), MessageSegment.text(text)])

    # 1) 别名 miss、曲名前缀命中唯一曲 → 直出成绩卡（回归：此前「没有找到」）
    await _expect("minfo B.B.K.K.", _img_reply(uid), scores=_LX_SCORES)
    assert chu_env[-1]["kind"] == "minfo"
    assert chu_env[-1]["id"] == 3

    # 2) 曲名命中多曲 → 列表（舞萌 entries_list_text 同格式，单位改「首曲目」）
    await _expect(
        "minfo the",
        _text(
            " 找到3首曲目：\n"
            "6：Reach For The Stars\n"
            "304：In The Blue Sky '01\n"
            "982：The Metaverse -First story of the SeelischTact-\n"
            "※ 请使用「minfo <ID>」查询指定曲目"
        ),
    )

    # 3) JP 视图兜底命中多曲（别名同挂两首 JP-only 曲）→ 逐条日服限定标注
    #    + 列表级说明；CN 视图别名/标题均 miss 才进 JP 链
    await store.add_local_alias(2490, "测试日服双曲", "u1", game="chunithm")
    await store.add_local_alias(2510, "测试日服双曲", "u2", game="chunithm")
    await chu_song_service.reload_aliases()
    await _expect(
        "minfo 测试日服双曲",
        _text(
            " 找到2首曲目：\n"
            "2490：ALIVE（日服限定）\n"
            "2510：Beat Eater（日服限定）\n"
            "※ 请使用「minfo <ID>」查询指定曲目\n"
            "列表中曲目均为日服限定歌曲"
        ),
    )


def _jp_note_img_reply(user_id: int) -> Message:
    """日服限定单曲成绩卡回复：at + 图前标注（单源 SINGLE_JP_NOTE）+ 成绩卡。"""
    from nonebot_plugin_awmc_helper.core.songs import SINGLE_JP_NOTE

    return Message(
        [
            MessageSegment.at(user_id),
            MessageSegment.text(f" {SINGLE_JP_NOTE}\n"),
            MessageSegment.image(f"base64://{base64.b64encode(_FAKE_PNG).decode()}"),
        ]
    )


@pytest.mark.asyncio
async def test_chu_minfo_jp_note(app: App, chu_env):
    """中二 minfo 日服限定曲标注（回归：此前 id 路径才打标且文案各持副本
    「※ 该歌曲为日服限定」紧贴 at 段；别名经 JP 视图命中 JP-only 曲不打标）：
    标注在图前、措辞与前导空格同查歌族单源。锚：ALIVE（2490，快照 JP-only）。"""
    import nonebot

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    b = await binding_service.ensure("OneBot V11", "53001")
    await binding_service.bind_lxns(
        b, token="jwt-self", refresh_token="rt-self", friend_code=111
    )
    await binding_service.set_active_game(b, GAME_CHUNITHM)
    scores = [{"id": 2490, "level_index": 3, "score": 1007500}]

    async def _run(text: str) -> None:
        with respx.mock(assert_all_called=True) as m:
            m.get("https://maimai.lxns.net/api/v0/user/chunithm/player/scores").respond(
                json={"success": True, "code": 200, "data": scores}
            )
            async with app.test_matcher(score_query.minfo) as ctx:
                bot = ctx.create_bot(
                    base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
                )
                ev = fake_group_message_event_v11(user_id=53001, message=Message(text))
                ctx.receive_event(bot, ev)
                _expect_session_api(ctx, 53001)
                ctx.should_call_send(
                    ev, _jp_note_img_reply(53001), result=None, bot=bot
                )
                ctx.should_finished()

    # 1) id 路径：resolve_id 打标
    await _run("minfo 2490")
    assert chu_env[-1]["kind"] == "minfo"
    assert chu_env[-1]["id"] == 2490

    # 2) 别名路径：别名只在 JP 视图可查（JP-only 曲）→ 同样打标
    await store.add_local_alias(2490, "测试日服曲", "u1", game="chunithm")
    await chu_song_service.reload_aliases()
    await _run("minfo 测试日服曲")
    assert chu_env[-1]["kind"] == "minfo"
    assert chu_env[-1]["id"] == 2490


_URL_CHU_SCORES = "https://maimai.lxns.net/api/v0/user/chunithm/player/scores"
_CHU_DIFFS = ("BASIC", "ADVANCED", "EXPERT", "MASTER", "ULTIMA")
_PAGE_IDS = (
    3,
    6,
    27,
    163,
    242,
    304,
    408,
    608,
    805,
    982,
    2175,
    2267,
    2490,
    2510,
    2605,
    2816,
    3024,
)
"""翻页集取材：17 首快照曲（CN 13 + JP-only 4）× 5 难度 = 85 条。"""


def _page_scores(catalog) -> list[dict]:
    """翻页成绩集（真实曲目 + 合理值构造）：第 i 条 = 曲 ``_PAGE_IDS[i//5]`` 的
    第 ``i%5`` 难度、分数 1,000,000+i（全落 SS 档）——分数降序即按 i 倒排。"""
    return [
        {
            "id": sid,
            "song_name": catalog[sid].title,
            "level_index": i % 5,
            "score": 1_000_000 + i,
            "rating": 13.0,
        }
        for i in range(85)
        for sid in (_PAGE_IDS[i // 5],)
    ]


def _page_line(i: int, catalog) -> str:
    sid = _PAGE_IDS[i // 5]
    return (
        f"13.00｜{1_000_000 + i:,} SS｜{_CHU_DIFFS[i % 5]}｜{sid}｜{catalog[sid].title}"
    )


@pytest.mark.asyncio
async def test_chu_score_list(app: App, chu_env):
    """中二分数列表（Q78②③，2026-12-05 对齐舞萌）：

    - 指令名「分数列表」双游戏通用，「成绩列表」为中二旧名同效；
    - 分数降序（不再按 rating）× 80/页（``score_list_page`` 与舞萌同源）；
      越界页码钳到末页，图片与文本降级同页同序，末页不出翻页提示；
    - 显式 chu 头自舞萌态穿透（D3），群关中二静默（D9）。
    """
    import nonebot
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.plugins import tables
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM
    from nonebot_plugin_awmc_helper.core.games.registry import CHUNITHM_SWITCH_FEATURE

    catalog = chu_fixtures.make_chu_catalog()
    uid = 51001
    b = await binding_service.ensure("OneBot V11", str(uid))
    await binding_service.bind_lxns(
        b, token="jwt-self", refresh_token="rt-self", friend_code=111
    )
    await binding_service.set_active_game(b, GAME_CHUNITHM)

    def _text_reply(user: int, text: str) -> Message:
        return Message([MessageSegment.at(user), MessageSegment.text(text)])

    async def _run(
        matcher,
        text: str,
        reply: "Message | None",
        *,
        scores: "list | None",
        user: int = uid,
    ):
        """发一条消息并断言回复；``reply`` 为 None 表示静默（不挂成绩路由：
        真发了请求会以「暂时无法访问」回复而断言失败）。"""
        respx_mock = respx.mock(assert_all_called=scores is not None)
        if scores is not None:
            respx_mock.get(_URL_CHU_SCORES).respond(
                json={"success": True, "code": 200, "data": scores}
            )
        # scores=None 时不挂路由：任何请求即报错（静默分支零网络）
        with respx_mock:
            async with app.test_matcher(matcher) as ctx:
                bot = ctx.create_bot(
                    base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
                )
                ev = fake_group_message_event_v11(user_id=user, message=Message(text))
                ctx.receive_event(bot, ev)
                _expect_session_api(ctx, user)
                if reply is not None:
                    ctx.should_call_send(ev, reply, result=None, bot=bot)
                ctx.should_finished()
            assert not respx_mock.calls or scores is not None

    # 1) 排序口径：6 的分数高于 3 但 rating 更低——按分数降序 6 居前
    #    （rating 降序则是 3 在前）
    sort_scores = [
        {
            "id": 2816,
            "song_name": "RE Aoharu",
            "level_index": 3,
            "score": 1009500,
            "rating": 17.05,
            "full_combo": "alljustice",
            "clear": "absolute",
        },
        {
            "id": 3,
            "song_name": "B.B.K.K.B.K.K.",
            "level_index": 3,
            "score": 1007600,
            "rating": 15.55,
        },
        {
            "id": 6,
            "song_name": "Reach For The Stars",
            "level_index": 3,
            "score": 1008000,
            "rating": 14.5,
        },
    ]
    full = (
        " 中二 分数列表（共 3 条，分数降序）\n"
        "17.05｜1,009,500 SSS+ AJ 绝｜MASTER｜2816｜RE Aoharu\n"
        "14.50｜1,008,000 SSS｜MASTER｜6｜Reach For The Stars\n"
        "15.55｜1,007,600 SSS｜MASTER｜3｜B.B.K.K.B.K.K."
    )
    await _run(
        tables.score_list_cmd,
        "chu 分数列表",
        _text_reply(uid, full),
        scores=sort_scores,
    )
    # 曲绘预热 = 当前页行卡（分数降序序；回归：此前未预热，行卡恒为占位图）
    warms = [r for r in chu_env if r["kind"] == "warm"]
    assert warms[-1]["items"] == [
        (2816, None),
        (6, catalog[6].image),
        (3, catalog[3].image),
    ]

    # 2) 旧名「成绩列表」（中二态别名）与条件化（新曲 = 2816 键集）同效
    await _run(
        tables.chu_score_list_cmd,
        "chu 成绩列表",
        _text_reply(uid, full),
        scores=sort_scores,
    )
    await _run(
        tables.score_list_cmd,
        "新曲分数列表",
        _text_reply(
            uid,
            " 中二 分数列表（新曲）（共 1 条，分数降序）\n"
            "17.05｜1,009,500 SSS+ AJ 绝｜MASTER｜2816｜RE Aoharu",
        ),
        scores=sort_scores,
    )

    # 3) 翻页：85 条 → 第 1 页 80 行 + 翻页提示；第 2 页余 5 行无提示；
    #    越界页码 9 钳到末页（与第 2 页逐字相同）
    page_scores = _page_scores(catalog)
    head = " 中二 分数列表（共 85 条，分数降序）\n"
    await _run(
        tables.score_list_cmd,
        "chu 分数列表",
        _text_reply(
            uid,
            head
            + "\n".join(_page_line(i, catalog) for i in range(84, 4, -1))
            + "\n第 1 页，可带页码翻页（如「分数列表 2」）",
        ),
        scores=page_scores,
    )
    assert [r for r in chu_env if r["kind"] == "warm"][-1]["items"] == [
        (_PAGE_IDS[i // 5], catalog[_PAGE_IDS[i // 5]].image) for i in range(84, 4, -1)
    ]
    last = head + "\n".join(_page_line(i, catalog) for i in range(4, -1, -1))
    await _run(
        tables.score_list_cmd,
        "chu 分数列表 2",
        _text_reply(uid, last),
        scores=page_scores,
    )
    await _run(
        tables.score_list_cmd,
        "chu 分数列表 9",
        _text_reply(uid, last),
        scores=page_scores,
    )

    # 4) 纯数字条件串静默（零请求）
    await _run(tables.score_list_cmd, "1350分数列表", None, scores=None)

    # 5) 显式 chu 头自舞萌态穿透（D3）：舞萌态用户不切游戏直接查中二
    other = 51002
    b2 = await binding_service.ensure("OneBot V11", str(other))
    await binding_service.bind_lxns(
        b2, token="jwt-self", refresh_token="rt-self", friend_code=111
    )
    await _run(
        tables.score_list_cmd,
        "chu 分数列表",
        _text_reply(other, full),
        scores=sort_scores,
        user=other,
    )

    # 6) 群关中二：显式头不执行、也不落回舞萌链（D9 静默）
    await store.set_group_switch("87654321", CHUNITHM_SWITCH_FEATURE, False)
    await _run(tables.score_list_cmd, "chu 分数列表", None, scores=None, user=other)


_REC_SCORES = [
    {
        "id": 3,
        "song_name": "B.B.K.K.B.K.K.",
        "level": "13+",
        "level_index": 4,
        "score": 1005000,
        "rank": "ssp",
    }
]


@pytest.mark.asyncio
async def test_chu_recommend(app: App, chu_env, monkeypatch):
    """中二推分推荐（C3）：边际增益候选出文本图；全部无边际 → 提示文本。"""
    import nonebot
    from PIL import Image as PILImage

    from nonebot_plugin_awmc_helper.core.render.chu import tables as chu_tables_render
    from nonebot_plugin_awmc_helper.core.render.tools import image_to_bytes

    monkeypatch.setattr(
        chu_tables_render,
        "render_card_sections",
        lambda *a, **k: PILImage.new("RGB", (100, 100)),
    )
    rise_calls: "list[tuple[list, list]]" = []

    def _fake_rise(old_items, new_items, **_kwargs):
        rise_calls.append((old_items, new_items))
        return PILImage.new("RGB", (100, 100))

    monkeypatch.setattr(chu_tables_render, "render_rise_sections", _fake_rise)
    stub_png = image_to_bytes(PILImage.new("RGB", (100, 100)))

    def _stub_img_reply(user_id: int) -> Message:
        return Message(
            [
                MessageSegment.at(user_id),
                MessageSegment.image(f"base64://{base64.b64encode(stub_png).decode()}"),
            ]
        )

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    b = await binding_service.ensure("OneBot V11", "52001")
    await binding_service.bind_lxns(
        b, token="jwt-self", refresh_token="rt-self", friend_code=111
    )
    await binding_service.set_active_game(b, GAME_CHUNITHM)

    # 1) ULTIMA 13.7 @ 1005000（无 rating → 公式回算 15.20）→ 增益 0.65
    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player/scores").respond(
            json={"success": True, "code": 200, "data": _REC_SCORES}
        )
        async with app.test_matcher(score_query.chu_recommend_cmd) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(
                user_id=52001, message=Message("中二推分")
            )
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 52001)
            ctx.should_call_send(ev, _stub_img_reply(52001), result=None, bot=bot)
            ctx.should_finished()

    # 曲绘预热 = 两栏各前 5 行（回归：此前未预热，宽卡封面恒为占位图）
    import chu_fixtures

    warms = [r for r in chu_env if r["kind"] == "warm"]
    assert warms[-1]["items"] == [(3, chu_fixtures.make_chu_catalog()[3].image)]

    # Q77①/Q80：呈现 = 分数显示（非舞萌%写法）；每侧各取 5（top=None 全量
    # 候选按版本拆栏后切片，先全局截断会凑不满一侧）
    old_items, new_items = rise_calls[-1]
    shown = list(old_items) + list(new_items)
    assert shown, "推分卡应有候选行"
    for it in shown:
        assert it["old_ach"].endswith("000")
        assert "%" not in it["old_ach"]
        assert it["new_ach"] == "1,009,000"
        assert it["new_rank"] == "SSS+"

    # 3) 参数（Q77② A+B）：目标分数线 → 边际改推该档；已达目标线 → 空态
    #    文案带目标；非法参数给用法（解析在绑定解析之前，零网络）
    async def _run_text(text: str, reply: str) -> None:
        with respx.mock(assert_all_called=False) as m:
            m.get("https://maimai.lxns.net/api/v0/user/chunithm/player/scores").respond(
                json={"success": True, "code": 200, "data": _REC_SCORES}
            )
            async with app.test_matcher(score_query.chu_recommend_cmd) as ctx:
                bot = ctx.create_bot(
                    base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
                )
                ev = fake_group_message_event_v11(user_id=52001, message=Message(text))
                ctx.receive_event(bot, ev)
                _expect_session_api(ctx, 52001)
                ctx.should_call_send(
                    ev,
                    Message([MessageSegment.at(52001), MessageSegment.text(reply)]),
                    result=None,
                    bot=bot,
                )
                ctx.should_finished()

    await _run_text("中二推分 1005000", " 没有可推分的谱面（目标 1,005,000）")
    await _run_text(
        "中二推分 紫谱",
        " 「紫谱」不是标级/定数过滤（如 13+ / 14.5）"
        "或目标分数（如 1005000）\n"
        " 用法：中二推分 [标级|定数] [目标分数]"
        "（如 中二推分 / 中二推分 13+ / 中二推分 14.5 1005000）",
    )
    await _run_text(
        "中二推分 500000",
        " 目标分数应在 900,000–1,009,000（有加成档位的分数线）\n"
        " 用法：中二推分 [标级|定数] [目标分数]"
        "（如 中二推分 / 中二推分 13+ / 中二推分 14.5 1005000）",
    )

    # 4) 组合（过滤 + 目标）：ds 13.7 过滤保 ULTIMA、目标 1,007,500（SSS 档
    #    加成 2.0）→ 增益 13.7+2.0-15.2 = 0.5，新评级章 = SSS（随目标线）
    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player/scores").respond(
            json={"success": True, "code": 200, "data": _REC_SCORES}
        )
        async with app.test_matcher(score_query.chu_recommend_cmd) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(
                user_id=52001, message=Message("中二推分 13.7 1007500")
            )
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 52001)
            ctx.should_call_send(ev, _stub_img_reply(52001), result=None, bot=bot)
            ctx.should_finished()

    old_items, new_items = rise_calls[-1]
    combined = list(old_items) + list(new_items)
    assert len(combined) == 1
    assert combined[0]["song_id"] == 3
    assert combined[0]["gain"] == pytest.approx(0.5, abs=1e-6)
    assert combined[0]["new_ach"] == "1,007,500"
    assert combined[0]["new_ra"] == "15.70"  # 13.7 + SSS 加成 2.0
    assert combined[0]["new_rank"] == "SSS"

    # 2) 全员无边际（AJC 封顶）→ 提示文本
    ajc_scores = [
        {"id": 3, "level_index": 4, "score": 1010000, "rating": 15.85},
    ]
    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player/scores").respond(
            json={"success": True, "code": 200, "data": ajc_scores}
        )
        async with app.test_matcher(score_query.chu_recommend_cmd) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(
                user_id=52001, message=Message("中二推分")
            )
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 52001)
            ctx.should_call_send(
                ev,
                Message(
                    [
                        MessageSegment.at(52001),
                        MessageSegment.text(
                            " 没有可推分的谱面"
                            "（SSS+ 及以上无边际，BAS/ADV 无定数不入候选）"
                        ),
                    ]
                ),
                result=None,
                bot=bot,
            )
            ctx.should_finished()
