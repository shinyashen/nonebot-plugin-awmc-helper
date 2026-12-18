"""共享「谱面预览」的中二静态分支测试。

覆盖当前游戏视图分派、中二难度前缀（含 WE）、消息组成与降级、绿/黄不被
硬编码挡在源能力判断之前，以及 sdvx 静态图缓存调用的参数传递。
"""

from types import SimpleNamespace
from pathlib import Path

import pytest
import nonebot
import chu_fixtures
from fake import fake_group_message_event_v11
from nonebug import App
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

_FAKE_PNG = (
    b"\x89PNG\r\n\x1a\n"
    + b"\x00\x00\x00\rIHDR"
    + b"\x00\x00\x00\x04\x00\x00\x00\x03\x08\x06\x00\x00\x00"
    + b"\x00\x00\x00\x00"
)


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


def _text_reply(text: str, user_id: int = 12345678) -> Message:
    return Message([MessageSegment.at(user_id), MessageSegment.text(f" {text}")])


@pytest.fixture
async def chu_env(tmp_path: Path, monkeypatch):
    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers, chu_static
    from nonebot_plugin_awmc_helper.core.render.chu.sdvx_chart import SdvxPreview

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    await store.save_chu_aliases(
        "lxns",
        {
            item["song_id"]: item["aliases"]
            for item in chu_fixtures.make_chu_lxns_aliases()["aliases"]
        },
    )
    await chu_song_service.inject(chu_fixtures.make_chu_catalog())

    image = tmp_path / "chart.png"
    image.write_bytes(_FAKE_PNG)
    calls: list[tuple[str | None, str | None, str | None, str | None]] = []

    async def _fake_preview(
        chart_link,
        *,
        title=None,
        designer=None,
        we_kanji=None,
    ):
        calls.append((chart_link, title, designer, we_kanji))
        return SdvxPreview(path=image, width=4, height=3, cached=False)

    forwarded: list[list] = []

    async def _fake_forward(bot, entries, *, group_id=None, user_id=None):
        forwarded.append(entries)
        return True

    monkeypatch.setattr(chu_static, "load_sdvx_preview", _fake_preview)
    monkeypatch.setattr(matchers, "try_send_forward", _fake_forward)

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await binding_service.set_active_game(binding, GAME_CHUNITHM)
    try:
        yield SimpleNamespace(calls=calls, forwarded=forwarded)
    finally:
        chu_song_service._catalog = None
        chu_song_service._fingerprint = None
        chu_song_service._alias_index = {}
        chu_song_service._ready.clear()
        store.set_db_file(None)


def _tips_text() -> str:
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_static

    return chu_static.chu_static_tips_text()


@pytest.mark.asyncio
async def test_shared_command_routes_chu_master_with_maimai_message_shape(
    app: App, chu_env
):
    """当前为中二视图：同一条「谱面预览」出静态图，并按舞萌三节点方式发送。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chart_preview

    event = fake_group_message_event_v11(message="谱面预览 紫+3")
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx)
        ctx.receive_event(bot, event)
        ctx.should_finished()

    assert chu_env.calls == [
        ("01/01046mst", "B.B.K.K.B.K.K.", "ロシェ＠ペンギン", ""),
    ]
    assert len(chu_env.forwarded) == 1
    entries = chu_env.forwarded[0]
    assert len(entries) == 3
    assert entries[0][0].type == "image"
    assert entries[0][0].raw == _FAKE_PNG
    assert entries[0][0].mimetype == "image/png"
    assert entries[1] == (
        "【歌曲信息】B.B.K.K.B.K.K.\n"
        "难度：MASTER 12+\n"
        "谱师：ロシェ＠ペンギン\n"
        "音符分布：TAP 521 · HOLD 101 · SLIDE 135 · AIR 57 · FLICK 146\n"
        "总音符：960"
    )
    assert entries[2] == _tips_text()


@pytest.mark.asyncio
async def test_shared_command_handles_chu_black_ultima_prefix(app: App, chu_env):
    """中二黑前缀与舞萌共用「难度+查询」形态，但映射到 ULTIMA。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chart_preview

    event = fake_group_message_event_v11(message="谱面预览 黑+3")
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx)
        ctx.receive_event(bot, event)
        ctx.should_finished()

    assert chu_env.calls == [
        ("ult/01046ult", "B.B.K.K.B.K.K.", "Redarrow", ""),
    ]
    assert "难度：ULTIMA 13+" in chu_env.forwarded[0][1]


@pytest.mark.asyncio
async def test_shared_command_we_prefix_by_entry_id(app: App, chu_env):
    """`WE+<we_id>` 直达 WE-only 条目，并把 WE 标识带入歌曲信息。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chart_preview

    event = fake_group_message_event_v11(message="谱面预览 WE+8090")
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx)
        ctx.receive_event(bot, event)
        ctx.should_finished()

    assert chu_env.calls == [
        ("end/02111end", "Title", "しばらくお待ちください。", "招"),
    ]
    info = chu_env.forwarded[0][1]
    assert "【歌曲信息】Title" in info
    assert "难度：WORLD'S END 招☆5" in info


@pytest.mark.asyncio
async def test_shared_command_we_prefix_by_song_id(app: App, chu_env):
    """`WE+<曲目 id>` 定位该曲 WE；当前无 chart_link 时统一提示暂无图。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chart_preview

    event = fake_group_message_event_v11(message="谱面预览 WE+3")
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx)
        ctx.should_call_send(
            event,
            _text_reply("该谱面暂无静态图片预览。"),
            result=None,
            bot=bot,
        )
        ctx.receive_event(bot, event)
        ctx.should_finished()
    assert chu_env.calls == []


@pytest.mark.asyncio
async def test_shared_command_we_multiple_lists_ids(app: App, chu_env):
    """同曲多张 WE 不擅自选一张，列表让用户用 WE+<we_id> 消歧。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chart_preview

    event = fake_group_message_event_v11(message="谱面预览 WE+Random")
    expected = (
        "找到多张 WORLD'S END 谱，请用「谱面预览 WE+<we_id>」指定：\n"
        + "\n".join(
            f"WE+{we_id}：Random（日服限定） 分☆5" for we_id in range(8244, 8250)
        )
    )
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx)
        ctx.should_call_send(event, _text_reply(expected), result=None, bot=bot)
        ctx.receive_event(bot, event)
        ctx.should_finished()
    assert chu_env.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("prefix", ["绿", "黄"])
async def test_green_yellow_without_image_report_unavailable(
    app: App, chu_env, prefix: str
):
    """绿/黄是合法中二难度前缀；当前无 chart_link 时只提示暂无图。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chart_preview

    event = fake_group_message_event_v11(message=f"谱面预览 {prefix}+3")
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx)
        ctx.should_call_send(
            event,
            _text_reply("该谱面暂无静态图片预览。"),
            result=None,
            bot=bot,
        )
        ctx.receive_event(bot, event)
        ctx.should_finished()
    assert chu_env.calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prefix", "difficulty", "expected_link"),
    [("绿", 0, "future/01046bsc"), ("黄", 1, "future/01046adv")],
)
async def test_green_yellow_are_not_hard_gated_before_image_source(
    chu_env, prefix: str, difficulty: int, expected_link: str
):
    """将来源补上绿/黄图片时，不需要改前缀解析或命令层门槛。"""
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_static

    hit = await chu_song_service.resolve_id(3)
    assert hit is not None
    row, _jp = hit
    chart = next(c for c in row.charts if int(c.difficulty) == difficulty)
    chart.chart_link = expected_link

    await chu_static.prepare_chu_static_preview(f"{prefix}+3")
    assert chu_env.calls[-1][0] == expected_link


@pytest.mark.asyncio
async def test_shared_command_chu_static_falls_back_to_image_plus_text(
    app: App, chu_env, monkeypatch
):
    """协议端不支持合并转发时，与舞萌一样降级为「媒体 + 文本」。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers, chart_preview

    async def _no_forward(bot, entries, *, group_id=None, user_id=None):
        return False

    sent: list = []

    async def _fake_send(self, *args, **kwargs):
        sent.append(self)

    monkeypatch.setattr(matchers, "try_send_forward", _no_forward)
    monkeypatch.setattr(matchers.UniMessage, "send", _fake_send)

    event = fake_group_message_event_v11(message="谱面预览 紫+3")
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx)
        ctx.receive_event(bot, event)
        ctx.should_finished()

    assert len(sent) == 2
    assert sent[0][0].type == "image"
    assert sent[0][0].raw == _FAKE_PNG
    assert sent[1][0].type == "text"
    assert "【歌曲信息】" in sent[1][0].text
    assert "【使用提示】" in sent[1][0].text
