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

    async def _fake_score_info(row, pairs, *, theme="mint"):
        rendered.append(
            {
                "kind": "minfo",
                "id": row.id,
                "title": row.title,
                "charts": len(pairs),
                "played": sum(1 for _, s in pairs if s is not None),
                "theme": theme,
            }
        )
        return _FAKE_PNG

    monkeypatch.setattr(chu_b50_render, "chu_b50_bytes", _fake_render)
    monkeypatch.setattr(chu_b50_render, "chu_combo_bytes", _fake_combo_render)
    monkeypatch.setattr(chu_score_info, "song_scores_bytes", _fake_score_info)
    # 成绩列表 e2e 断言文本降级链（渲染另走冒烟）
    from nonebot_plugin_awmc_helper.plugins.tables import chu as chu_table_mod

    monkeypatch.setattr(chu_table_mod, "_try_render", lambda fn, *a, **k: None)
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
    await binding_service.bind_lxns(b, token="jwt-self", friend_code=111)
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
    """@代查双游戏语义（D11 / §1.15）：
    - 发起人 A 为中二态，@ 未绑定中二的目标 B（QQ 平台，且 B 在舞萌态）：
      以 A 的中二为准，回退水鱼按 B 的 QQ 公开查中二，且绝不给 B 建行/建档；
    - 发起人 A @ 仅有中二落雪好友码的目标 C：走开发者 API 查 C 的中二 b50。
    """
    import nonebot

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    # 发起人 A：中二态
    a = await binding_service.ensure("OneBot V11", "20001")
    await binding_service.set_active_game(a, GAME_CHUNITHM)

    # 目标 B（20002）：完全未绑定；发起人中二态 @B → 水鱼按 QQ 20002 查中二，B 无落库行
    with respx.mock(assert_all_called=True) as m:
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
            ctx.should_call_send(ev, _img_reply(20001), result=None, bot=bot)
            ctx.should_finished()

    assert r.calls.last.request.content == b'{"qq":"20002"}'
    assert chu_env[-1]["service"] == "divingfish"
    assert chu_env[-1]["qqid"] == 20002
    assert await store.get_binding("OneBot V11", "20002") is None
    assert await store.get_profile("OneBot V11", "20002", GAME_CHUNITHM) is None

    # 目标 C（20003）：仅有中二落雪好友码（无 token）→ 走开发者 API
    c = await binding_service.ensure("OneBot V11", "20003")
    p_c = await binding_service.profile_of(c, GAME_CHUNITHM)
    await binding_service.bind_chunithm_friend_code(p_c, 1234567890123)

    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/chunithm/player/1234567890123").respond(
            json={"success": True, "code": 200, "data": _LX_PLAYER}
        )
        m.get(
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
            ctx.should_call_send(ev, _img_reply(20001), result=None, bot=bot)
            ctx.should_finished()

    assert chu_env[-1]["player_name"] == "ChuLxPlayer"
    assert chu_env[-1]["service"] == "lxns"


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
    await binding_service.bind_lxns(b, token="jwt-self", friend_code=111)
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
    await binding_service.bind_lxns(b, token="jwt-self", friend_code=111)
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
async def test_chu_score_list(app: App, chu_env):
    """中二成绩列表（C3）：全量（chu 成绩列表）与条件化（新曲成绩列表）、
    纯数字条件串静默。"""
    import nonebot

    from nonebot_plugin_awmc_helper.plugins import tables
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    b = await binding_service.ensure("OneBot V11", "51001")
    await binding_service.bind_lxns(b, token="jwt-self", friend_code=111)
    await binding_service.set_active_game(b, GAME_CHUNITHM)

    def _text_reply(user_id: int, text: str) -> Message:
        return Message(
            [
                MessageSegment.at(user_id),
                MessageSegment.text(text),
            ]
        )

    # 1) 全量列表（穿透形态）
    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player/scores").respond(
            json={"success": True, "code": 200, "data": _LX_SCORES}
        )
        async with app.test_matcher(tables.chu_score_list_cmd) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(
                user_id=51001, message=Message("chu 成绩列表")
            )
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 51001)
            ctx.should_call_send(
                ev,
                _text_reply(
                    51001,
                    " 中二 成绩列表（共 2 条，rating 降序）\n"
                    "17.05｜1,009,500 SSS+ AJ 绝｜MASTER｜2816｜RE Aoharu\n"
                    "15.55｜1,007,600 SSS｜MASTER｜3｜B.B.K.K.B.K.K.",
                ),
                result=None,
                bot=bot,
            )
            ctx.should_finished()

    # 2) 条件化列表（新曲 = 2816 键集）
    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player/scores").respond(
            json={"success": True, "code": 200, "data": _LX_SCORES}
        )
        async with app.test_matcher(tables.chu_score_list_cmd) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(
                user_id=51001, message=Message("新曲成绩列表")
            )
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 51001)
            ctx.should_call_send(
                ev,
                _text_reply(
                    51001,
                    " 中二 成绩列表（新曲）（共 1 条，rating 降序）\n"
                    "17.05｜1,009,500 SSS+ AJ 绝｜MASTER｜2816｜RE Aoharu",
                ),
                result=None,
                bot=bot,
            )
            ctx.should_finished()

    # 3) 纯数字条件串静默
    with respx.mock(assert_all_called=True):
        async with app.test_matcher(tables.chu_score_list_cmd) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            ev = fake_group_message_event_v11(
                user_id=51001, message=Message("1350成绩列表")
            )
            ctx.receive_event(bot, ev)
            _expect_session_api(ctx, 51001)
            ctx.should_finished()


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
    monkeypatch.setattr(
        chu_tables_render,
        "render_rise_sections",
        lambda *a, **k: PILImage.new("RGB", (100, 100)),
    )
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
    await binding_service.bind_lxns(b, token="jwt-self", friend_code=111)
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
