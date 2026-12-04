"""awmc.fortune 今日mai测试：同日确定性输出（文本 + 推荐曲卡）与 qqhash 稳定性。"""

import pytest
from nonebug import App


@pytest.fixture
async def songs(tmp_path):
    from mocks import seed_service

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core.songs import song_service

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    await seed_service(song_service)
    yield
    song_service._ready.clear()
    store.set_db_file(None)


def _b64(data: bytes) -> bytes:
    import base64

    return base64.b64encode(data)


@pytest.mark.asyncio
async def test_fortune(app: App, songs):
    """今日mai：同日确定性输出（文本 + 推荐曲卡）。"""
    import random as _random_mod

    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.plugins import fortune
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import song as song_render
    from nonebot_plugin_awmc_helper.plugins.fortune import FORTUNE, qqhash

    seed = int("12345678")
    fh = qqhash(seed)
    daily = _random_mod.Random(fh)
    # 与实现同口径：core random(rng=daily)（按谱面均匀、含宴谱），非整表 choice
    hit = await song_service.random(exclude_utage=False, rng=daily)
    assert hit is not None
    song, _diff = hit
    ds = "/".join(f"{d.level_value:.1f}" for d in song.get_difficulties())

    rp = fh % 100
    h = fh
    lines = [f" 今日人品值：{rp}"]
    for i in range(11):
        wm = h & 3
        h >>= 2
        if wm == 3:
            lines.append(f"宜 {FORTUNE[i]}")
        elif wm == 0:
            lines.append(f"忌 {FORTUNE[i]}")
    lines.append("打机时不要大力拍打或滑动哦")
    lines.append(f"今日推荐歌曲：ID.{song.id} - {song.title}（定数 {ds}）")
    text = "\n".join(lines)

    import nonebot as _nb

    event = fake_group_message_event_v11(message="今日mai")
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.text(text),
            MessageSegment.image(
                f"base64://{_b64(song_render.song_card_bytes(song)).decode()}"
            ),
        ]
    )
    async with app.test_matcher(fortune.today_fortune) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=_nb.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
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
            {"group_id": 87654321, "user_id": 12345678, "no_cache": True},
            result={"user_id": 12345678, "role": "member", "card": "", "nickname": "t"},
        )
        ctx.should_call_send(event, expected, result=None, bot=bot)
        ctx.should_finished()
        _ = _nb


@pytest.mark.asyncio
async def test_fortune_hash_stable():
    """同日同 QQ 哈希稳定（确定性）。"""
    from nonebot_plugin_awmc_helper.plugins.fortune import qqhash

    assert qqhash(123456) == qqhash(123456)
    assert qqhash(1) != qqhash(2)


# ---------------------------------------------------------------------------
# C4 娱乐复用：今日运势中二曲池（显式今日chu + 无词今日运势按当前游戏分派）
# ---------------------------------------------------------------------------


@pytest.fixture
async def chu_songs(tmp_path):
    """隔离 DB + 注入中二快照 catalog（运势中二池用例）。"""
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    await chu_song_service.inject(chu_fixtures.make_chu_catalog())
    yield
    chu_song_service._ready.clear()
    chu_song_service._catalog = None
    store.set_db_file(None)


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


async def _chu_fortune_expected(chu_song_service_mod):
    """按实现同口径重算中二运势期望（文本 + 桩图段）。"""
    import random as _random_mod

    from nonebot_plugin_awmc_helper.plugins.fortune import FORTUNE, qqhash
    from nonebot_plugin_awmc_helper.core.chunithm_songs import level_summary

    seed = int("12345678")
    fh = qqhash(seed)
    daily = _random_mod.Random(fh)
    hit = await chu_song_service_mod.random(include_we=True, rng=daily)
    row, _chart = hit
    rp = fh % 100
    h = fh
    lines = [f" 今日人品值：{rp}"]
    for i in range(11):
        wm = h & 3
        h >>= 2
        if wm == 3:
            lines.append(f"宜 {FORTUNE[i]}")
        elif wm == 0:
            lines.append(f"忌 {FORTUNE[i]}")
    lines.append("打机时不要大力拍打或滑动哦")
    lines.append(f"今日推荐歌曲：ID.{row.id} - {row.title}（{level_summary(row)}）")
    return "\n".join(lines), row


@pytest.mark.asyncio
async def test_fortune_chu(app: App, chu_songs, monkeypatch):
    """今日chu：同日稳定口径对齐舞萌版，推荐曲出中二池、卡走 mint 详情卡。"""
    import base64

    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.plugins import fortune
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.render.chu import adapt as chu_adapt
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    # CHU_GATE：中二态用户才响应
    b = await binding_service.ensure("OneBot V11", "12345678")
    await binding_service.set_active_game(b, GAME_CHUNITHM)

    _FAKE_PNG = b"\x89PNG\r\n\x1a\nchu-fortune-fake"

    async def _fake_detail_png(row):
        return _FAKE_PNG

    monkeypatch.setattr(chu_adapt, "detail_png", _fake_detail_png)

    text, _row = await _chu_fortune_expected(chu_song_service)
    event = fake_group_message_event_v11(message="今日chu")
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.text(text),
            MessageSegment.image(f"base64://{base64.b64encode(_FAKE_PNG).decode()}"),
        ]
    )
    async with app.test_matcher(fortune.today_fortune_chu) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        _expect_session_api(ctx)
        ctx.should_call_send(event, expected, result=None, bot=bot)
        ctx.should_finished()


@pytest.mark.asyncio
async def test_fortune_any_dispatches_by_active_game(
    app: App, songs, chu_songs, monkeypatch
):
    """「今日运势」无游戏词：中二态用户出中二池、舞萌态用户出舞萌池。"""
    import base64

    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.plugins import fortune
    from nonebot_plugin_awmc_helper.core.render.chu import adapt as chu_adapt
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    _FAKE_PNG = b"\x89PNG\r\n\x1a\nchu-fortune-fake"

    async def _fake_detail_png(row):
        return _FAKE_PNG

    monkeypatch.setattr(chu_adapt, "detail_png", _fake_detail_png)

    # 中二态绑定（无词入口按 active_game 分派）
    from nonebot_plugin_awmc_helper.core.binding import binding_service as _bs

    b = await _bs.ensure("OneBot V11", "12345678")
    await _bs.set_active_game(b, GAME_CHUNITHM)

    text, _row = await _chu_fortune_expected(chu_song_service)
    event = fake_group_message_event_v11(message="今日运势")
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.text(text),
            MessageSegment.image(f"base64://{base64.b64encode(_FAKE_PNG).decode()}"),
        ]
    )
    async with app.test_matcher(fortune.today_fortune_any) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        _expect_session_api(ctx)
        ctx.should_call_send(event, expected, result=None, bot=bot)
        ctx.should_finished()
