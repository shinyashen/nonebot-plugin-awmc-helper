"""random_song 中二分支测试（C4）：随机服务过滤、随个难度/分类、中二什么、
中二什么加分（复用 recommend_score_up 纯库）与双游戏门禁静默。

参照 ``test_random_song.py``（舞萌侧）与 ``test_score_query_chu.py``（中二
端到端桩法：CHU_GATE / 绑定桩 / respx）；渲染统一桩 ``adapt.detail_png``
（验证路由与文本，不重绘大图）。
"""

import base64

import respx
import pytest
from fake import fake_group_message_event_v11
from nonebug import App
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

_FAKE_PNG = b"\x89PNG\r\n\x1a\nchu-random-fake"

# 快照成绩（与 test_score_query_chu._LX_SCORES 同源裁剪）：仅 id 3
# MASTER 12+（1007600 SSS）有 SSS+ headroom，其余 WE / SSS+ 排除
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


def _expect_session_api(ctx, user_id: int = 12345678) -> None:
    ctx.should_call_api(
        "get_group_info",
        {"group_id": 87654321},
        result={
            "group_id": 87654321,
            "group_name": "g",
            "member_count": 1,
            "max_member_count": 10,
        },
    )
    ctx.should_call_api(
        "get_group_member_info",
        {"group_id": 87654321, "user_id": user_id, "no_cache": True},
        result={"user_id": user_id, "role": "member", "card": "", "nickname": "t"},
    )


def _img_reply(user_id: int, png: bytes = _FAKE_PNG) -> Message:
    return Message(
        [
            MessageSegment.at(user_id),
            MessageSegment.image(f"base64://{base64.b64encode(png).decode()}"),
        ]
    )


@pytest.fixture
async def chu_env(tmp_path, monkeypatch):
    """隔离 DB + 注入快照中二曲库 + 桩 mint 详情卡。"""
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core.render.chu import adapt as chu_adapt
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    await chu_song_service.inject(chu_fixtures.make_chu_catalog())

    async def _fake_detail_png(row):
        return _FAKE_PNG

    monkeypatch.setattr(chu_adapt, "detail_png", _fake_detail_png)
    yield
    chu_song_service._ready.clear()
    chu_song_service._catalog = None
    store.set_db_file(None)


async def _chu_user(user_id: str = "12345678"):
    """建中二态绑定（CHU_GATE 通过）。"""
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    b = await binding_service.ensure("OneBot V11", user_id)
    await binding_service.set_active_game(b, GAME_CHUNITHM)
    return b


# ---------------------------------------------------------------------------
# 服务层：chu_song_service.random 过滤与确定性
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_chu_random_service_filters(chu_env):
    """随机池过滤：难度+标级、标级、分类组、排 WE / 含 WE、rng 确定性。"""
    import random as _random

    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty

    # 紫级 13：快照 CN 行 MASTER 13 = 6 / 2605 / 2816
    for _ in range(20):
        row, chart = await chu_song_service.random(
            difficulty=ChuDifficulty.MASTER, level="13"
        )
        assert row.id in (6, 2605, 2816)
        assert chart.difficulty == ChuDifficulty.MASTER
        assert chart.level == "13"

    # 裸标级 13（跨难度）：同域候选
    row, _chart = await chu_song_service.random(level="13")
    assert row.is_cn

    # 无条件：CN 行、非 WE 谱
    row, chart = await chu_song_service.random()
    assert row.is_cn
    assert not chart.is_we

    # 分类组：其他游戏 = 3/6/304/2816（WE-only 独立行不入）
    seen = set()
    for _ in range(40):
        row, _chart = await chu_song_service.random(genre_group="其他游戏")
        seen.add(row.id)
    assert seen <= {3, 6, 304, 2816}
    assert seen  # 快照锚：其他游戏 CN 池非空

    # 未知分类组 → 空集
    assert await chu_song_service.random(genre_group="不存在的组") is None

    # 含 WE（运势口径）：可随到 WE 谱（快照含 id 3 戻 / WE-only 行）
    got_we = False
    for _ in range(200):
        row, chart = await chu_song_service.random(include_we=True)
        if chart.is_we:
            got_we = True
            break
    assert got_we

    # rng 确定性：同种子同选择
    r1 = await chu_song_service.random(rng=_random.Random(42))
    r2 = await chu_song_service.random(rng=_random.Random(42))
    assert (r1[0].id, r1[1].difficulty) == (r2[0].id, r2[1].difficulty)


# ---------------------------------------------------------------------------
# 指令端到端：随个难度/分类、中二什么、中二什么加分、门禁静默
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_chu_random_chart_cmd(app: App, chu_env):
    """随个紫13（中二态）→ mint 详情卡；无命中给提示；残片形态不响应。"""
    import nonebot

    from nonebot_plugin_awmc_helper.plugins.random_song import chu as rs_chu

    await _chu_user()

    event = fake_group_message_event_v11(message="随个紫13")
    async with app.test_matcher(rs_chu.chu_random_chart) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx)
        ctx.should_call_send(event, _img_reply(12345678), result=None, bot=bot)
        ctx.receive_event(bot, event)
        ctx.should_finished()

    # 无命中：快照无 MASTER 16（用户须中二态，否则 CHU_GATE 静默）
    await _chu_user("41002")
    event = fake_group_message_event_v11(user_id=41002, message="随个紫16")
    async with app.test_matcher(rs_chu.chu_random_chart) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx, 41002)
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(41002),
                    MessageSegment.text(" 没有符合条件的谱面，换一个试试吧"),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.receive_event(bot, event)
        ctx.should_finished()


@pytest.mark.asyncio
async def test_chu_genre_random_cmd(app: App, chu_env):
    """随个东方（中二态）：快照 CN 无东方行 → 空集提示（词表复用验证）。"""
    import nonebot

    from nonebot_plugin_awmc_helper.plugins.random_song import chu as rs_chu

    await _chu_user("41003")
    event = fake_group_message_event_v11(user_id=41003, message="随个东方")
    async with app.test_matcher(rs_chu.chu_genre_random) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx, 41003)
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(41003),
                    MessageSegment.text(" 没有符合条件的谱面，换一个试试吧"),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.receive_event(bot, event)
        ctx.should_finished()


@pytest.mark.asyncio
async def test_chu_what_cmd(app: App, chu_env):
    """中二什么（中二态）→ CN 池随机详情卡；舞萌态静默（双游戏门禁）。"""
    import nonebot

    from nonebot_plugin_awmc_helper.plugins.random_song import chu as rs_chu

    await _chu_user("41004")
    event = fake_group_message_event_v11(user_id=41004, message="中二什么")
    async with app.test_matcher(rs_chu.chu_what) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx, 41004)
        ctx.should_call_send(event, _img_reply(41004), result=None, bot=bot)
        ctx.receive_event(bot, event)
        ctx.should_finished()

    # 舞萌态（默认）用户：CHU_GATE 静默
    event = fake_group_message_event_v11(user_id=41005, message="中二什么")
    async with app.test_matcher(rs_chu.chu_what) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        _expect_session_api(ctx, 41005)
        ctx.should_not_pass_rule()


@pytest.mark.asyncio
async def test_chu_what_rise_cmd(app: App, chu_env, monkeypatch):
    """中二什么加分：落雪成绩 → recommend_score_up 候选随机单曲出图。"""
    import nonebot

    from nonebot_plugin_awmc_helper.core.binding import (
        SERVICE_LXNS,
        binding_service,
    )
    from nonebot_plugin_awmc_helper.core.sources import (
        ChuLxnsSource,
        source_for,
    )
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM
    from nonebot_plugin_awmc_helper.plugins.random_song import chu as rs_chu
    from nonebot_plugin_awmc_helper.core.games.chunithm.lxns import (
        ChunithmLxnsClient,
    )

    await _chu_user("41006")
    b = await binding_service.ensure("OneBot V11", "41006")
    await binding_service.bind_lxns(
        b, token="jwt-self", refresh_token="rt-self", friend_code=111
    )
    await binding_service.set_active_game(b, GAME_CHUNITHM)

    src = source_for(GAME_CHUNITHM, SERVICE_LXNS)
    assert isinstance(src, ChuLxnsSource)
    test_client = ChunithmLxnsClient(developer_token="dev-tok")
    monkeypatch.setattr(src, "_client", lambda: test_client)

    event = fake_group_message_event_v11(user_id=41006, message="中二什么加分")
    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player/scores").respond(
            json={"success": True, "code": 200, "data": _LX_SCORES}
        )
        async with app.test_matcher(rs_chu.chu_what_rise) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            _expect_session_api(ctx, 41006)
            ctx.should_call_send(event, _img_reply(41006), result=None, bot=bot)
            ctx.receive_event(bot, event)
            ctx.should_finished()


@pytest.mark.asyncio
async def test_chu_what_rise_fallback_random(app: App, chu_env):
    """有中二态无凭据的用户 中二什么加分 → 退化普通随机
    （对齐舞萌 mai什么加分降级口径：不拦绑定引导）。"""
    import nonebot

    from nonebot_plugin_awmc_helper.plugins.random_song import chu as rs_chu

    await _chu_user("41007")  # 中二态但未绑落雪/水鱼凭据
    event = fake_group_message_event_v11(user_id=41007, message="chu什么上分")
    async with app.test_matcher(rs_chu.chu_what_rise) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx, 41007)
        ctx.should_call_send(event, _img_reply(41007), result=None, bot=bot)
        ctx.receive_event(bot, event)
        ctx.should_finished()
