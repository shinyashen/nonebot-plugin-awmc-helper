"""共享「谱面预览」的中二动态分派与静态源回归测试。"""

import asyncio
from types import SimpleNamespace
from pathlib import Path

import pytest
import nonebot
import chu_fixtures
from fake import fake_group_message_event_v11
from nonebug import App
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

_FAKE_MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32
_PROGRESS = " 中二动态谱面渲染中；完成后自动发送。"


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
    from nonebot_plugin_awmc_helper.plugins.chart_preview import (
        matchers,
        chu_video,
        chu_static,
    )
    from nonebot_plugin_awmc_helper.core.render.chu.sdvx_chart import SdvxPreview
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        ChartVideoResult,
    )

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
    image.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\rIHDR"
        + b"\x00\x00\x00\x04\x00\x00\x00\x03\x08\x06\x00\x00\x00"
        + b"\x00\x00\x00\x00"
    )
    static_calls: list[tuple[str | None, str | None, str | None, str | None]] = []

    async def _fake_static(chart_link, *, title=None, designer=None, we_kanji=None):
        static_calls.append((chart_link, title, designer, we_kanji))
        return SdvxPreview(path=image, width=4, height=3, cached=False)

    forwarded: list[list] = []
    rendered: list[int] = []

    async def _fake_forward(bot, entries, *, group_id=None, user_id=None):
        forwarded.append(entries)
        return True

    async def _fake_render(target):
        from nonebot_plugin_awmc_helper.plugins.chart_preview.chu_video import (
            ChuVideoPreview,
        )

        rendered.append(target.difficulty.value)
        target.path.parent.mkdir(parents=True, exist_ok=True)
        target.path.write_bytes(_FAKE_MP4)
        result = ChartVideoResult(
            path=target.path,
            duration_seconds=30.0,
            frames=1800,
            fingerprint="test",
            object_count=960,
            judgment_count=1000,
        )
        return ChuVideoPreview(
            row=target.row,
            chart=target.chart,
            difficulty=target.difficulty,
            result=result,
        )

    async def _no_filehost(_path: Path) -> None:
        return None

    monkeypatch.setattr(chu_static, "load_sdvx_preview", _fake_static)
    monkeypatch.setattr(matchers, "try_send_forward", _fake_forward)
    monkeypatch.setattr(matchers, "render_chu_video_target", _fake_render)
    monkeypatch.setattr(chu_video, "_cached_result", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(matchers, "_filehost_url", _no_filehost)

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await binding_service.set_active_game(binding, GAME_CHUNITHM)
    try:
        yield SimpleNamespace(
            static_calls=static_calls,
            forwarded=forwarded,
            rendered=rendered,
        )
    finally:
        chu_song_service._catalog = None
        chu_song_service._fingerprint = None
        chu_song_service._alias_index = {}
        chu_song_service._ready.clear()
        store.set_db_file(None)


def _expect_progress(ctx, event, bot) -> None:
    ctx.should_call_send(
        event,
        _text_reply(_PROGRESS.removeprefix(" ")),
        result=None,
        bot=bot,
    )


@pytest.mark.asyncio
async def test_shared_command_routes_chu_master_to_video(app: App, chu_env):
    """中二视图与舞萌共用入口，成功消息仍为媒体 + 歌曲信息 + 提示三段。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chart_preview

    event = fake_group_message_event_v11(message="谱面预览 紫+3")
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx)
        _expect_progress(ctx, event, bot)
        ctx.receive_event(bot, event)
        ctx.should_finished()

    assert chu_env.rendered == [3]
    entries = chu_env.forwarded[0]
    assert len(entries) == 3
    assert entries[0][0].type == "video"
    assert entries[0][0].raw == _FAKE_MP4
    assert "【歌曲信息】B.B.K.K.B.K.K." in entries[1]
    assert "难度：MASTER 12+" in entries[1]
    assert "自动判定 1000" in entries[1]
    assert "【使用提示】" in entries[2]


@pytest.mark.asyncio
async def test_shared_command_handles_chu_black_ultima_prefix(app: App, chu_env):
    """黑前缀映射 ULTIMA，并直接进入动态渲染。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chart_preview

    event = fake_group_message_event_v11(message="谱面预览 黑+3")
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx)
        _expect_progress(ctx, event, bot)
        ctx.receive_event(bot, event)
        ctx.should_finished()

    assert chu_env.rendered == [4]
    assert "难度：ULTIMA 13+" in chu_env.forwarded[0][1]


@pytest.mark.asyncio
async def test_shared_command_we_prefix_by_entry_id(app: App, chu_env):
    """WE+资源号直达 WE-only 条目。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chart_preview

    event = fake_group_message_event_v11(message="谱面预览 WE+8090")
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx)
        _expect_progress(ctx, event, bot)
        ctx.receive_event(bot, event)
        ctx.should_finished()

    assert chu_env.rendered == [5]
    info = chu_env.forwarded[0][1]
    assert "【歌曲信息】Title" in info
    assert "难度：WORLD'S END 招☆5" in info


@pytest.mark.asyncio
@pytest.mark.parametrize(("text", "expected_id"), [("紫+3", 3), ("WE+8090", 8090)])
async def test_chu_video_renderer_receives_chart_resource_id(
    chu_env, tmp_path, monkeypatch, text, expected_id
):
    """普通谱用曲 id；WE 用 WE 条目 id，宿主 id 不能拿来取 chart_5。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_video
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        ChartVideoResult,
    )

    captured: dict[str, object] = {}

    async def _fake_worker(job, *, timeout):
        captured["music_id"] = job.music_id
        captured["difficulty"] = job.difficulty
        out = Path(job.out_path)
        await asyncio.to_thread(out.write_bytes, b"mp4")
        return ChartVideoResult(
            path=out,
            duration_seconds=1.0,
            frames=30,
            fingerprint="test",
            object_count=1,
            judgment_count=1,
        )

    monkeypatch.setattr(chu_video, "cache_dir", lambda: tmp_path)
    monkeypatch.setattr(chu_video, "_run_render_worker", _fake_worker)

    target = await chu_video.resolve_chu_video_target(text)
    item = await chu_video.render_chu_video_target(target)
    if item.lease is not None:
        item.lease.release()

    assert captured["music_id"] == expected_id
    assert captured["difficulty"] == target.chart.difficulty.value


@pytest.mark.asyncio
async def test_shared_command_we_without_static_link_still_renders(app: App, chu_env):
    """动态渲染只依赖 lxchu，不再被 sdvx chart_link 缺失挡住。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chart_preview

    event = fake_group_message_event_v11(message="谱面预览 WE+3")
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx)
        _expect_progress(ctx, event, bot)
        ctx.receive_event(bot, event)
        ctx.should_finished()

    assert chu_env.rendered == [5]
    assert chu_env.forwarded[0][0][0].type == "video"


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

    assert chu_env.rendered == []
    assert chu_env.static_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(("prefix", "difficulty"), [("绿", 0), ("黄", 1)])
async def test_green_yellow_are_valid_dynamic_difficulties(
    app: App, chu_env, prefix: str, difficulty: int
):
    """绿/黄即使静态源缺图，也仍能走 lxchu 动态预览。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chart_preview

    event = fake_group_message_event_v11(message=f"谱面预览 {prefix}+3")
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx)
        _expect_progress(ctx, event, bot)
        ctx.receive_event(bot, event)
        ctx.should_finished()

    assert chu_env.rendered == [difficulty]
    assert chu_env.forwarded[0][0][0].type == "video"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prefix", "difficulty", "expected_link"),
    [("绿", 0, "future/01046bsc"), ("黄", 1, "future/01046adv")],
)
async def test_static_cp0_path_remains_available_as_library_api(
    chu_env, prefix: str, difficulty: int, expected_link: str
):
    """CP1 不删除 CP0 领域能力；来源补图后仍可直接调用静态加载器。"""
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chu_static

    hit = await chu_song_service.resolve_id(3)
    assert hit is not None
    row, _jp = hit
    chart = next(c for c in row.charts if int(c.difficulty) == difficulty)
    chart.chart_link = expected_link

    await chu_static.prepare_chu_static_preview(f"{prefix}+3")
    assert chu_env.static_calls[-1][0] == expected_link


@pytest.mark.asyncio
async def test_shared_command_chu_video_falls_back_to_media_plus_text(
    app: App, chu_env, monkeypatch
):
    """协议端不支持合并转发时，中二视频同样降级为「视频 + 文本」。"""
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

    assert len(sent) == 3
    assert sent[0][0].type == "text"
    assert sent[0][0].text == _PROGRESS
    assert sent[1][0].type == "video"
    assert sent[1][0].raw == _FAKE_MP4
    assert sent[2][0].type == "text"
    assert "【歌曲信息】" in sent[2][0].text
    assert "【使用提示】" in sent[2][0].text


@pytest.mark.asyncio
async def test_shared_command_chu_video_failure_prefers_static_fallback(
    app: App,
    chu_env,
    monkeypatch,
):
    from nonebot.exception import FinishedException

    from nonebot_plugin_awmc_helper.plugins.chart_preview import (
        matchers,
        chart_preview,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video.resources import (
        ChartVideoResourceError,
    )

    fallback: list[object] = []

    async def _fail(_target):
        raise ChartVideoResourceError("dynamic failed")

    async def _prepare_static(_text):
        return object()

    async def _deliver_static(_bot, _event, item, **kwargs):
        fallback.append((item, kwargs))
        raise FinishedException

    monkeypatch.setattr(matchers, "render_chu_video_target", _fail)
    monkeypatch.setattr(
        matchers,
        "prepare_chu_static_preview",
        _prepare_static,
    )
    monkeypatch.setattr(matchers, "_deliver_chu_static", _deliver_static)

    event = fake_group_message_event_v11(message="谱面预览 紫+3")
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        _expect_session_api(ctx)
        _expect_progress(ctx, event, bot)
        ctx.receive_event(bot, event)
        ctx.should_finished()

    assert len(fallback) == 1
    assert fallback[0][1]["notice"] == ("动态视频生成失败，本次已降级为静态谱面图。")
