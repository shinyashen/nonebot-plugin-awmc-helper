"""awmc.chart_preview 谱面预览子插件测试。

- matcher 流程：patch preview 层的 prepare_preview/render_prepared/
  cached_path（不真渲染），断言 定位/多命中列表/渲染提示与视频发送 链路，
  以及「找不到」时不发渲染提示直接回错；曲库 = mocks.sample_songs
  （199 チルノ，SD/DX/宴多条目）。
- 编排（build_preview = prepare+render 直连）：respx mock assets2（谱面 =
  真实快照 199.txt，音频 = ffmpeg 生成静音 mp3）+ 真渲染 2.5s 限长（无
  ffmpeg 跳过）。
"""

from pathlib import Path

import respx
import pytest
import nonebot
from mocks import sample_songs
from nonebug import App
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

SNAPSHOTS = Path(__file__).parent / "data" / "snapshots" / "simai"
BASE = "https://assets2.lxns.net"
MOANT_ROUTE = "https://dw.moant.cn:34225/api/chartFile"
SIMAIHUB_DL = "https://simaihub.dev/api/chart/{id}/download"


def _simaihub_zip_mock(m, *, song_id: int, maidata: str, audio: bytes = b"zip-audio"):
    """SimaiHub 第三级兜底 mock：下载 API → CDN zip（内存构造，含 track.mp3）。"""
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("maidata.txt", maidata)
        zf.writestr("track.mp3", audio)
    m.post(SIMAIHUB_DL.format(id=song_id)).respond(
        json={"base_url": f"https://storage-cdn.simaihub.dev/{song_id}/base.zip"}
    )
    m.get(f"https://storage-cdn.simaihub.dev/{song_id}/base.zip").respond(
        content=buf.getvalue()
    )


def _simaihub_404_mock(m):
    """SimaiHub 全量 404（下载 API 层面）。"""
    m.post(url__regex=r"^https://simaihub\.dev/api/chart/\d+/download").respond(
        status_code=404
    )


def _preview_result(path: Path, label: str = "13+", range_text: str | None = None):
    """测试用 PreviewResult（统计字段填最小可用值）。"""
    from nonebot_plugin_awmc_helper.core.render.chart_stats import ChartStats
    from nonebot_plugin_awmc_helper.plugins.chart_preview.preview import PreviewResult

    stats = ChartStats(
        chart_ms=100_000.0,
        measures=25,
        counts={"TAP": 100, "HOLD": 20, "SLIDE": 30, "TOUCH": 5, "BREAK": 3},
        ex_counts={"TAP": 10, "HOLD": 0, "SLIDE": 2, "TOUCH": 0, "BREAK": 0},
    )
    return PreviewResult(path=path, label=label, stats=stats, range_text=range_text)


def _prepared_stub(out: Path):
    """测试用 _PreparedPreview（谱面数据占位：渲染阶段另行打桩不消费）。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview.preview import (
        _PreparedPreview,
    )

    return _PreparedPreview(
        out=out,
        song_id=8,
        hi_speed=7.0,
        site_chart=None,  # type: ignore[arg-type]
        buddy_chart=None,
        stats=_preview_result(out).stats,
        buddy_stats=None,
        level_label="13+",
        range_text=None,
        preroll_measures=0,
        clip_start=0.0,
        clip_end=None,
        notes_start=None,
    )


@pytest.fixture
async def db(tmp_path):
    from nonebot_plugin_awmc_helper.core import store

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    yield
    store.set_db_file(None)


@pytest.fixture
def cache_dir(tmp_path, monkeypatch):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import preview

    target = tmp_path / "preview_cache"
    target.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(preview, "cache_dir", lambda: target)
    return target


@pytest.fixture
def songs():
    return sample_songs()


@pytest.fixture
def fake_render(monkeypatch, tmp_path):
    """渲染打桩（抓流依赖 chromium+外网，编排测试不真渲染）。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import preview

    calls = []

    def fake(
        chart,
        *,
        audio,
        out_path,
        fps=30,
        limit_seconds=None,
        workers=0,
        supersample=2.0,
        sound_effects=None,
        sound_offset_ms=-50.0,
        loudness_lufs=-16.0,
        start_ms=0.0,
        end_ms=None,
        notes_start_ms=None,
        fade_in_ms=None,
        hi_speed=7.0,
        ffmpeg=None,
        buddy_chart=None,
    ):
        calls.append(
            {
                "chart": chart,
                "has_audio": audio is not None,
                "workers": workers,
                "start_ms": start_ms,
                "end_ms": end_ms,
                "hi_speed": hi_speed,
                "buddy_chart": buddy_chart,
            }
        )
        out = Path(out_path)
        out.write_bytes(b"\x00" * 64)
        return out

    monkeypatch.setattr(preview, "render_chart_video", fake)
    return calls


@pytest.mark.asyncio
async def test_command_not_found(app: App, db, cache_dir, songs):
    """未命中 → 未找到文案。"""
    from fake import fake_group_message_event_v11

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chart_preview

    await song_service.inject(songs)
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        event = fake_group_message_event_v11(message="谱面预览 紫+不存在的曲名xyz")
        ctx.receive_event(bot, event)
        # MAI_GATE 门禁判定构建 uninfo 会话（多游戏框架 C1）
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
            result={
                "user_id": 12345678,
                "role": "member",
                "card": "",
                "nickname": "t",
            },
        )
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(event.user_id),
                    MessageSegment.text(
                        " 未找到该歌曲，请确认曲名/别名，或先用「查歌」确认 id 后用"
                        "「谱面预览 <难度色>+id」指定"
                    ),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()


@pytest.mark.asyncio
async def test_command_missing_difficulty_no_hint(app: App, db, cache_dir, songs):
    """难度不存在（白+8，样例 8 无 Re:Master）→ 直接回错，不发「渲染中」提示。

    prepare 前置后，「找不到」类失败发生在提示之前（QoL：用户不该看到
    「渲染中 30–90 秒」后紧跟一条找不到）。
    """
    from fake import fake_group_message_event_v11

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.chart_preview.__init__ import chart_preview

    await song_service.inject(songs)
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        event = fake_group_message_event_v11(message="谱面预览 白+8")
        ctx.receive_event(bot, event)
        # MAI_GATE 门禁判定构建 uninfo 会话（多游戏框架 C1）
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
            result={
                "user_id": 12345678,
                "role": "member",
                "card": "",
                "nickname": "t",
            },
        )
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(event.user_id),
                    MessageSegment.text(" 该曲目没有 Re:Master 难度"),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()


@pytest.mark.asyncio
async def test_command_chart_data_missing_error_after_hint(
    app: App, db, cache_dir, songs
):
    """素材站无谱面（落雪/moant/SimaiHub 三源全 404）→ 先发「渲染中」提示
    （下载也算渲染前置，2026-12-06 口径），三源探毕后回错。"""
    from fake import fake_group_message_event_v11

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.chart_preview.__init__ import chart_preview

    await song_service.inject(songs)
    with respx.mock(assert_all_called=False) as m:
        m.get(url__regex=rf"^{BASE}/maimai/chart/\d+\.txt").respond(status_code=404)
        m.get(MOANT_ROUTE).respond(status_code=404)
        _simaihub_404_mock(m)
        async with app.test_matcher(chart_preview) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
            event = fake_group_message_event_v11(message="谱面预览 紫+8")
            ctx.receive_event(bot, event)
            # MAI_GATE 门禁判定构建 uninfo 会话（多游戏框架 C1）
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
                result={
                    "user_id": 12345678,
                    "role": "member",
                    "card": "",
                    "nickname": "t",
                },
            )
            ctx.should_call_send(
                event,
                Message(
                    [
                        MessageSegment.at(event.user_id),
                        MessageSegment.text(
                            " 谱面预览渲染中：约需 30–90 秒，完成后自动发送。"
                        ),
                    ]
                ),
                result=None,
                bot=bot,
            )
            ctx.should_call_send(
                event,
                Message(
                    [
                        MessageSegment.at(event.user_id),
                        MessageSegment.text(" 素材站没有该谱面数据（id 8 SD）"),
                    ]
                ),
                result=None,
                bot=bot,
            )
            ctx.should_finished()


@pytest.mark.asyncio
async def test_command_multi_hits_lists_ids(app: App, db, cache_dir, songs):
    """别名命中多条目（199 宿主：SD/DX/宴）→ 列表并提示用 id 指定。"""
    from fake import fake_group_message_event_v11

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.chart_preview import chart_preview

    await song_service.inject(songs)
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        event = fake_group_message_event_v11(message="谱面预览 紫+琪露诺")
        ctx.receive_event(bot, event)
        # MAI_GATE 门禁判定构建 uninfo 会话（多游戏框架 C1）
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
            result={
                "user_id": 12345678,
                "role": "member",
                "card": "",
                "nickname": "t",
            },
        )
        # 期望列表由同一数据源动态构造（199 宿主的多条目展开）
        from nonebot_plugin_awmc_helper.plugins.chart_preview.matchers import (
            _entry_label,
            _dedupe_entries,
        )

        entries = _dedupe_entries(await song_service.entries_for_name("琪露诺"))
        lines = "找到多首匹配曲目，请用 id 指定：\n" + "\n".join(
            _entry_label(entry) for entry in entries[:10]
        )
        ctx.should_call_send(
            event,
            Message(
                [MessageSegment.at(event.user_id), MessageSegment.text(f" {lines}")]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()


@pytest.mark.asyncio
async def test_command_single_hit_sends_video(
    app: App, db, cache_dir, songs, monkeypatch, tmp_path
):
    """单命中：渲染提示 + 视频发送（build_preview 打桩返回临时文件）。"""

    from fake import fake_group_message_event_v11

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers
    from nonebot_plugin_awmc_helper.plugins.chart_preview.__init__ import chart_preview

    fake_out = tmp_path / "fake_preview.mp4"
    fake_out.write_bytes(b"\x00" * 128)

    async def fake_prepare(entry, index, range_token=None, hi_speed=7.0):
        assert index == 3  # 紫 → Master
        assert range_token is None
        assert hi_speed == 7.0
        return _prepared_stub(fake_out)

    async def fake_render(prepared):
        return _preview_result(fake_out)

    monkeypatch.setattr(matchers, "prepare_preview", fake_prepare)
    monkeypatch.setattr(matchers, "render_prepared", fake_render)

    async def fake_deliver(bot, event, entry, result):
        from nonebot.exception import FinishedException

        raise FinishedException

    monkeypatch.setattr(matchers, "_deliver", fake_deliver)
    await song_service.inject(songs)
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        event = fake_group_message_event_v11(message="谱面预览 紫+8")
        ctx.receive_event(bot, event)
        # MAI_GATE 门禁判定构建 uninfo 会话（多游戏框架 C1）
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
            result={
                "user_id": 12345678,
                "role": "member",
                "card": "",
                "nickname": "t",
            },
        )
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(event.user_id),
                    MessageSegment.text(
                        " 谱面预览渲染中：约需 30–90 秒，完成后自动发送。"
                    ),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()


@pytest.mark.asyncio
async def test_build_preview_orchestration(
    app: App, db, cache_dir, songs, fake_render, monkeypatch
):
    """编排链路：respx 命中真实 8 快照谱面 + 音频 → 渲染打桩 → mp4 落缓存。"""
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.types import SongType
    from nonebot_plugin_awmc_helper.plugins.chart_preview import preview
    from nonebot_plugin_awmc_helper.plugins.chart_preview.preview import build_preview

    async def _no_hit_sounds():
        return None

    monkeypatch.setattr(preview, "fetch_hit_sounds", _no_hit_sounds)
    await song_service.inject(songs)
    song_8 = next(s for s in songs if s.id == 8)
    entry = (8, song_8, SongType.STANDARD)

    with respx.mock(assert_all_called=False) as m:
        m.get(f"{BASE}/maimai/chart/8.txt").respond(
            text=(SNAPSHOTS / "8.txt").read_text()
        )
        m.get(f"{BASE}/maimai/music/8.mp3").respond(content=b"fake-audio")
        result = await build_preview(entry, 2)
    out, label = result.path, result.label  # EXPERT

    assert out.exists()
    assert out.parent == cache_dir
    assert label == "10"  # TH SD EXPERT（样例库真实值）
    assert fake_render
    assert fake_render[0]["chart"].difficulty == 4  # 站内难度后缀 _4 = EXPERT
    assert fake_render[0]["start_ms"] == 0.0
    assert fake_render[0]["end_ms"] is None
    assert fake_render[0]["hi_speed"] == 7.0
    # 二次调用命中缓存（渲染打桩不再被调）
    calls_before = len(fake_render)
    result2 = await build_preview(entry, 2)
    assert result2.path == out
    assert len(fake_render) == calls_before


@pytest.mark.asyncio
async def test_build_preview_moant_fallback_hit(
    app: App, db, cache_dir, songs, fake_render, monkeypatch
):
    """落雪 404 → moant 兜底命中：谱面文本补齐，渲染/音频链路照常。"""
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.types import SongType
    from nonebot_plugin_awmc_helper.plugins.chart_preview import preview
    from nonebot_plugin_awmc_helper.plugins.chart_preview.preview import build_preview

    async def _no_hit_sounds():
        return None

    monkeypatch.setattr(preview, "fetch_hit_sounds", _no_hit_sounds)
    await song_service.inject(songs)
    song_199 = next(s for s in songs if s.id == 199)
    entry = (199, song_199, SongType.STANDARD)  # SD Master（index 3）

    with respx.mock(assert_all_called=False) as m:
        # 落雪 SD 双探（199.txt / 10199.txt）全 404
        lxns_404 = m.get(url__regex=rf"^{BASE}/maimai/chart/\d+\.txt").respond(
            status_code=404
        )
        moant_hit = m.get(
            MOANT_ROUTE, params={"musicId": "199", "file": "maidata.txt"}
        ).respond(text=(SNAPSHOTS / "199.txt").read_text())
        # 随源音频：moant 文本命中后顺带取 track.mp3，渲染不再取落雪音频
        moant_audio = m.get(
            MOANT_ROUTE, params={"musicId": "199", "file": "track.mp3"}
        ).respond(content=b"fake-audio")
        result = await build_preview(entry, 3)

    assert lxns_404.called
    assert moant_hit.called
    assert moant_audio.called
    assert fake_render[0]["has_audio"]  # 兜底音频直供渲染，不取落雪
    assert result.path.exists()
    assert result.path.parent == cache_dir
    assert result.label  # 难度标签照常构造
    assert fake_render
    assert fake_render[0]["chart"].difficulty == 5  # 后缀 _5 = Master


@pytest.mark.asyncio
async def test_build_preview_moant_fallback_disabled(
    app: App, db, cache_dir, songs, fake_render, monkeypatch
):
    """开关关闭：落雪 404 直接抛 ChartNotAvailableError，不碰 moant/SimaiHub。"""
    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.types import SongType
    from nonebot_plugin_awmc_helper.core.ext.lxns_assets import ChartNotAvailableError
    from nonebot_plugin_awmc_helper.plugins.chart_preview.preview import build_preview

    monkeypatch.setattr(plugin_config, "awmc_chart_preview_moant_fallback", False)
    monkeypatch.setattr(plugin_config, "awmc_chart_preview_simaihub_fallback", False)
    await song_service.inject(songs)
    song_199 = next(s for s in songs if s.id == 199)
    entry = (199, song_199, SongType.STANDARD)

    with respx.mock(assert_all_called=False) as m:
        lxns_404 = m.get(url__regex=rf"^{BASE}/maimai/chart/\d+\.txt").respond(
            status_code=404
        )
        moant_route = m.get(MOANT_ROUTE).respond(status_code=404)
        simaihub_route = m.post(
            url__regex=r"^https://simaihub\.dev/api/chart/\d+/download"
        ).respond(status_code=404)
        with pytest.raises(ChartNotAvailableError):
            await build_preview(entry, 3)
    assert lxns_404.called
    assert not moant_route.called
    assert not simaihub_route.called
    assert fake_render == []


@pytest.mark.asyncio
async def test_build_preview_moant_fallback_both_missing(
    app: App, db, cache_dir, songs, fake_render, monkeypatch
):
    """落雪与 moant 双缺 → 维持 ChartNotAvailableError（不进渲染）。"""
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.types import SongType
    from nonebot_plugin_awmc_helper.core.ext.lxns_assets import ChartNotAvailableError
    from nonebot_plugin_awmc_helper.plugins.chart_preview.preview import build_preview

    await song_service.inject(songs)
    song_199 = next(s for s in songs if s.id == 199)
    entry = (199, song_199, SongType.STANDARD)

    with respx.mock(assert_all_called=False) as m:
        m.get(url__regex=rf"^{BASE}/maimai/chart/\d+\.txt").respond(status_code=404)
        m.get(MOANT_ROUTE).respond(status_code=404)
        _simaihub_404_mock(m)
        with pytest.raises(ChartNotAvailableError):
            await build_preview(entry, 3)
    assert fake_render == []


@pytest.mark.asyncio
async def test_build_preview_simaihub_last_resort_hit(
    app: App, db, cache_dir, songs, fake_render, monkeypatch
):
    """落雪/moant 双缺 → SimaiHub 最后一级兜底命中：渲染链路照常。"""
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.types import SongType
    from nonebot_plugin_awmc_helper.plugins.chart_preview import preview
    from nonebot_plugin_awmc_helper.plugins.chart_preview.preview import build_preview

    async def _no_hit_sounds():
        return None

    monkeypatch.setattr(preview, "fetch_hit_sounds", _no_hit_sounds)
    await song_service.inject(songs)
    song_199 = next(s for s in songs if s.id == 199)
    entry = (199, song_199, SongType.STANDARD)

    with respx.mock(assert_all_called=False) as m:
        m.get(url__regex=rf"^{BASE}/maimai/chart/\d+\.txt").respond(status_code=404)
        m.get(MOANT_ROUTE).respond(status_code=404)
        _simaihub_zip_mock(m, song_id=199, maidata=(SNAPSHOTS / "199.txt").read_text())
        result = await build_preview(entry, 3)

    assert result.path.exists()
    assert fake_render
    assert fake_render[0]["chart"].difficulty == 5  # 后缀 _5 = Master
    assert fake_render[0]["has_audio"]  # zip 内音频直供渲染，不取落雪


@pytest.mark.asyncio
async def test_command_range_hint_and_build(
    app: App, db, cache_dir, songs, monkeypatch, tmp_path
):
    """带片段范围：提示文案走片段口径，范围 token 透传到 build_preview。"""
    from fake import fake_group_message_event_v11

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers
    from nonebot_plugin_awmc_helper.plugins.chart_preview.__init__ import chart_preview

    fake_out = tmp_path / "fake_range.mp4"
    fake_out.write_bytes(b"\x00" * 128)
    seen = {}

    async def fake_prepare(entry, index, range_token=None, hi_speed=7.0):
        seen["index"] = index
        seen["range"] = range_token
        seen["speed"] = hi_speed
        return _prepared_stub(fake_out)

    async def fake_render(prepared):
        return _preview_result(fake_out, range_text="0:35-1:20")

    monkeypatch.setattr(matchers, "prepare_preview", fake_prepare)
    monkeypatch.setattr(matchers, "render_prepared", fake_render)

    async def fake_deliver(bot, event, entry, result):
        from nonebot.exception import FinishedException

        raise FinishedException

    monkeypatch.setattr(matchers, "_deliver", fake_deliver)
    await song_service.inject(songs)
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        event = fake_group_message_event_v11(message="谱面预览 紫+8 0:35-1:20")
        ctx.receive_event(bot, event)
        # MAI_GATE 门禁判定构建 uninfo 会话（多游戏框架 C1）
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
            result={
                "user_id": 12345678,
                "role": "member",
                "card": "",
                "nickname": "t",
            },
        )
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(event.user_id),
                    MessageSegment.text(" 片段渲染中：约需 20–60 秒，完成后自动发送。"),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()
    assert seen["range"] == "0:35-1:20"
    assert seen["index"] == 3
    assert seen["speed"] == 7.0


@pytest.mark.asyncio
async def test_build_preview_range(
    app: App, db, cache_dir, songs, fake_render, monkeypatch
):
    """片段编排：范围解析→按小节对齐→start/end 透传渲染，缓存键带范围后缀。"""
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.types import SongType
    from nonebot_plugin_awmc_helper.plugins.chart_preview import preview
    from nonebot_plugin_awmc_helper.plugins.chart_preview.preview import build_preview

    async def _no_hit_sounds():
        return None

    monkeypatch.setattr(preview, "fetch_hit_sounds", _no_hit_sounds)
    await song_service.inject(songs)
    song_8 = next(s for s in songs if s.id == 8)
    entry = (8, song_8, SongType.STANDARD)

    with respx.mock(assert_all_called=False) as m:
        m.get(f"{BASE}/maimai/chart/8.txt").respond(
            text=(SNAPSHOTS / "8.txt").read_text()
        )
        m.get(f"{BASE}/maimai/music/8.mp3").respond(content=b"fake-audio")
        result = await build_preview(entry, 2, "0:05-0:10")
    out, label = result.path, result.label

    assert out.exists()
    assert "_t0m05-0m10_p2_v7" in out.name
    assert "0:06" in label
    assert "0:10" in label
    call = fake_render[-1]
    assert call["start_ms"] > 0
    assert call["end_ms"] is not None
    assert call["end_ms"] > call["start_ms"]
    assert call["end_ms"] - call["start_ms"] >= 1000  # 至少一个小节


@pytest.mark.asyncio
async def test_build_preview_range_bounds(
    app: App, db, cache_dir, songs, fake_render, monkeypatch
):
    """越界/非法范围抛可读 ValueError，不进入渲染。"""
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.types import SongType
    from nonebot_plugin_awmc_helper.plugins.chart_preview import preview
    from nonebot_plugin_awmc_helper.plugins.chart_preview.preview import build_preview

    async def _no_hit_sounds():
        return None

    monkeypatch.setattr(preview, "fetch_hit_sounds", _no_hit_sounds)
    await song_service.inject(songs)
    song_8 = next(s for s in songs if s.id == 8)
    entry = (8, song_8, SongType.STANDARD)
    fake_render.clear()

    with respx.mock(assert_all_called=False) as m:
        m.get(f"{BASE}/maimai/chart/8.txt").respond(
            text=(SNAPSHOTS / "8.txt").read_text()
        )
        m.get(f"{BASE}/maimai/music/8.mp3").respond(content=b"fake-audio")
        with pytest.raises(ValueError, match="开始 < 结束"):
            await build_preview(entry, 2, "1:20-0:35")  # 起止颠倒
        with pytest.raises(ValueError, match="超出歌曲长度"):
            await build_preview(entry, 2, "999-1000")  # 超出曲长
        with pytest.raises(ValueError, match="没有完整小节"):
            await build_preview(entry, 2, "5.1-5.5")  # 不足一个小节
    assert fake_render == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("message", "expect_speed", "expect_range"),
    [
        ("谱面预览 紫+8", 7.0, None),
        ("谱面预览 紫+8 9.5", 9.5, None),
        ("谱面预览 紫+8 9.3", 7.0, None),  # 非 0.25 步长 → 回退默认
        ("谱面预览 紫+8 12", 7.0, None),  # 越界 → 回退默认
        ("谱面预览 紫+8 9.5 0:35-1:20", 9.5, "0:35-1:20"),
        ("谱面预览 紫+8 7.25 -1:20", 7.25, "-1:20"),
    ],
)
async def test_command_speed_and_range_args(
    app: App,
    db,
    cache_dir,
    songs,
    monkeypatch,
    tmp_path,
    message,
    expect_speed,
    expect_range,
):
    """新指令格式：难度色+查询、可选流速（校验/回退）、可选范围。"""
    from fake import fake_group_message_event_v11

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers
    from nonebot_plugin_awmc_helper.plugins.chart_preview.__init__ import chart_preview

    fake_out = tmp_path / "fake_args.mp4"
    fake_out.write_bytes(b"\x00" * 64)
    seen = {}

    async def fake_prepare(entry, index, range_token=None, hi_speed=7.0):
        seen["index"] = index
        seen["range"] = range_token
        seen["speed"] = hi_speed
        return _prepared_stub(fake_out)

    async def fake_render(prepared):
        return _preview_result(fake_out)

    monkeypatch.setattr(matchers, "prepare_preview", fake_prepare)
    monkeypatch.setattr(matchers, "render_prepared", fake_render)

    async def fake_deliver(bot, event, entry, result):
        from nonebot.exception import FinishedException

        raise FinishedException

    monkeypatch.setattr(matchers, "_deliver", fake_deliver)
    await song_service.inject(songs)
    hint = (
        " 片段渲染中：约需 20–60 秒，完成后自动发送。"
        if expect_range
        else " 谱面预览渲染中：约需 30–90 秒，完成后自动发送。"
    )
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        event = fake_group_message_event_v11(message=message)
        ctx.receive_event(bot, event)
        # MAI_GATE 门禁判定构建 uninfo 会话（多游戏框架 C1）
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
            result={
                "user_id": 12345678,
                "role": "member",
                "card": "",
                "nickname": "t",
            },
        )
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(event.user_id),
                    MessageSegment.text(hint),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()
    assert seen["index"] == 3  # 紫 → Master
    assert seen["speed"] == expect_speed
    assert seen["range"] == expect_range


@pytest.mark.asyncio
async def test_command_missing_color_defaults_master(
    app: App, db, cache_dir, songs, monkeypatch, tmp_path
):
    """缺色不再报错（2026-11-29 定案与分数线/linfo 同规）：按紫（MASTER，
    index 3）解析渲染——「谱面预览 8」（8 号 SD-only）单条目直出。"""
    from fake import fake_group_message_event_v11

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers
    from nonebot_plugin_awmc_helper.plugins.chart_preview.__init__ import chart_preview

    fake_out = tmp_path / "fake_preview.mp4"
    fake_out.write_bytes(b"\x00" * 128)
    seen: "dict[str, object]" = {}

    async def fake_prepare(entry, index, range_token=None, hi_speed=7.0):
        seen["entry"] = entry
        seen["index"] = index
        return _prepared_stub(fake_out)

    async def fake_render(prepared):
        return _preview_result(fake_out)

    monkeypatch.setattr(matchers, "prepare_preview", fake_prepare)
    monkeypatch.setattr(matchers, "render_prepared", fake_render)

    async def fake_deliver(bot, event, entry, result):
        from nonebot.exception import FinishedException

        raise FinishedException

    monkeypatch.setattr(matchers, "_deliver", fake_deliver)
    await song_service.inject(songs)
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        event = fake_group_message_event_v11(message="谱面预览 8")
        ctx.receive_event(bot, event)
        # MAI_GATE 门禁判定构建 uninfo 会话（多游戏框架 C1）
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
            result={
                "user_id": 12345678,
                "role": "member",
                "card": "",
                "nickname": "t",
            },
        )
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(event.user_id),
                    MessageSegment.text(
                        " 谱面预览渲染中：约需 30–90 秒，完成后自动发送。"
                    ),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()
    entry_id, entry_song, prefer = seen["entry"]
    assert (entry_id, entry_song.id, str(prefer)) == (8, 8, "SongType.STANDARD")
    assert seen["index"] == 3  # 缺色 → 紫（MASTER）


def test_forward_texts_order_and_stats():
    """合并转发文案：歌曲信息含谱面时长/EX 分布；第 3 条为纯调参提示。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers

    base = _preview_result(
        Path("/tmp/x.mp4"), label="13+ · 0:36-1:20", range_text="0:36-1:20"
    )
    result = base.__class__(
        path=base.path,
        label=base.label,
        stats=base.stats,
        range_text=base.range_text,
        preroll_measures=2,
    )

    class Song:
        title = "ラグトレイン"
        id = 11355

    song_text = matchers._song_info_text((11355, Song(), None), result)
    assert "ラグトレイン" in song_text
    assert "1:40.0" in song_text  # chart_ms=100000
    assert "TAP 100（EX 10）" in song_text
    tips = matchers._tips_text()
    assert "3–9.75" in tips
    assert "0:35-1:20" in tips
    assert "谱面预览 紫+曲名 7.5 0:35-1:20" in tips


@pytest.mark.asyncio
async def test_command_forward_message(
    app: App, db, cache_dir, songs, monkeypatch, tmp_path
):
    """OneBot v11 下发合并转发：视频/歌曲信息/提示 3 节点同一 API。"""
    from unittest.mock import ANY

    from fake import fake_group_message_event_v11

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers
    from nonebot_plugin_awmc_helper.plugins.chart_preview.__init__ import chart_preview

    fake_out = tmp_path / "forward.mp4"
    fake_out.write_bytes(b"\x00" * 64)

    async def fake_prepare(entry, index, range_token=None, hi_speed=7.0):
        return _prepared_stub(fake_out)

    async def fake_render(prepared):
        return _preview_result(fake_out)

    monkeypatch.setattr(matchers, "prepare_preview", fake_prepare)
    monkeypatch.setattr(matchers, "render_prepared", fake_render)
    await song_service.inject(songs)
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        event = fake_group_message_event_v11(message="谱面预览 紫+8")
        ctx.receive_event(bot, event)
        # MAI_GATE 门禁判定构建 uninfo 会话（多游戏框架 C1）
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
            result={
                "user_id": 12345678,
                "role": "member",
                "card": "",
                "nickname": "t",
            },
        )
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(event.user_id),
                    MessageSegment.text(
                        " 谱面预览渲染中：约需 30–90 秒，完成后自动发送。"
                    ),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_call_api(
            "send_group_forward_msg",
            {"group_id": ANY, "message": ANY, "messages": ANY},
            result={"message_id": 1},
        )
        ctx.should_finished()


@pytest.mark.asyncio
async def test_command_forward_fallback(
    app: App, db, cache_dir, songs, monkeypatch, tmp_path
):
    """合并转发失败（协议端不支持/报错）→ 降级普通视频 + 信息文本。"""
    from unittest.mock import ANY

    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import ActionFailed

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers
    from nonebot_plugin_awmc_helper.plugins.chart_preview.__init__ import chart_preview

    fake_out = tmp_path / "fallback.mp4"
    fake_out.write_bytes(b"\x00" * 64)
    from nonebot_plugin_awmc_helper.core.types import SongType

    song_8 = next(s for s in songs if s.id == 8)
    entry = (8, song_8, SongType.STANDARD)
    result = _preview_result(fake_out)

    async def fake_prepare(entry_, index, range_token=None, hi_speed=7.0):
        return _prepared_stub(fake_out)

    async def fake_render(prepared):
        return result

    monkeypatch.setattr(matchers, "prepare_preview", fake_prepare)
    monkeypatch.setattr(matchers, "render_prepared", fake_render)
    await song_service.inject(songs)
    expected_text = (
        matchers._song_info_text(entry, result) + "\n\n" + matchers._tips_text()
    )
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        event = fake_group_message_event_v11(message="谱面预览 紫+8")
        ctx.receive_event(bot, event)
        # MAI_GATE 门禁判定构建 uninfo 会话（多游戏框架 C1）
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
            result={
                "user_id": 12345678,
                "role": "member",
                "card": "",
                "nickname": "t",
            },
        )
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(event.user_id),
                    MessageSegment.text(
                        " 谱面预览渲染中：约需 30–90 秒，完成后自动发送。"
                    ),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_call_api(
            "send_group_forward_msg",
            {"group_id": ANY, "message": ANY, "messages": ANY},
            exception=ActionFailed(),
        )
        ctx.should_call_api(
            "get_group_msg_history",
            {"group_id": 87654321, "count": 10},
            result={"messages": []},
        )
        ctx.should_call_send(
            event,
            Message([MessageSegment.video(fake_out.read_bytes())]),
            result=None,
            bot=bot,
        )
        ctx.should_call_send(
            event,
            Message([MessageSegment.text(expected_text)]),
            result=None,
            bot=bot,
        )
        ctx.should_finished()


@pytest.mark.asyncio
async def test_deliver_node_order(app: App, monkeypatch, tmp_path):
    """合并转发节点顺序：视频 → 歌曲信息 → 提示（_deliver 单测）。"""
    from types import SimpleNamespace

    from nonebot.exception import FinishedException
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter
    from nonebot_plugin_alconna.uniseg import UniMessage, FallbackStrategy

    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers

    video = tmp_path / "order.mp4"
    video.write_bytes(b"\x00" * 16)
    result = _preview_result(video)
    captured = {}
    url = "http://bot-container:31000/filehost/order.mp4"

    async def fake_forward(bot, entries, *, group_id=None, user_id=None):
        captured["entries"] = entries
        captured["group_id"] = group_id
        captured["user_id"] = user_id
        return True

    async def fake_filehost(_path):
        return url

    monkeypatch.setattr(matchers, "_filehost_url", fake_filehost)
    monkeypatch.setattr(matchers, "is_ob11", lambda bot: True)
    monkeypatch.setattr(matchers, "try_send_forward", fake_forward)
    bot = SimpleNamespace(self_id="123456")
    event = SimpleNamespace(group_id=87654321, user_id=12345678)

    class Song:
        title = "ラグトレイン"
        id = 11355

    with pytest.raises(FinishedException):
        await matchers._deliver(bot, event, (11355, Song(), None), result)

    entries = captured["entries"]
    assert len(entries) == 3
    assert isinstance(entries[0], UniMessage)
    video_segments = [seg for seg in entries[0] if seg.type == "video"]
    assert len(video_segments) == 1
    # 大媒体走 FileHost URL，不再把视频字节编码进 OneBot JSON。
    assert video_segments[0].url == url
    assert video_segments[0].raw is None
    assert video_segments[0].path is None
    adapter = nonebot.get_adapter(OnebotV11Adapter)
    export_bot = Bot(adapter=adapter, self_id="123456")
    exported = await entries[0].export(export_bot, fallback=FallbackStrategy.forbid)
    assert exported[0].data["file"] == url
    assert "【歌曲信息】" in entries[1]
    assert "【调整提示】" in entries[2]
    assert captured["group_id"] == 87654321
    assert captured["user_id"] is None


@pytest.mark.asyncio
async def test_command_ffmpeg_unavailable_message(
    app: App, db, cache_dir, songs, monkeypatch, tmp_path
):
    """ffmpeg 不可用 → 用户看到具体排查文案，而非笼统「出错了」。"""
    from fake import fake_group_message_event_v11

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers
    from nonebot_plugin_awmc_helper.core.render.chart_video import (
        FFmpegUnavailableError,
    )
    from nonebot_plugin_awmc_helper.plugins.chart_preview.__init__ import chart_preview

    async def fake_prepare(entry, index, range_token=None, hi_speed=7.0):
        return _prepared_stub(tmp_path / "ffmpeg.mp4")

    async def fake_render(prepared):
        raise FFmpegUnavailableError(
            "谱面预览需要服务器安装 ffmpeg，但当前未找到（PATH 中没有 ffmpeg）。"
        )

    monkeypatch.setattr(matchers, "prepare_preview", fake_prepare)
    monkeypatch.setattr(matchers, "render_prepared", fake_render)
    await song_service.inject(songs)
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        event = fake_group_message_event_v11(message="谱面预览 紫+8")
        ctx.receive_event(bot, event)
        # MAI_GATE 门禁判定构建 uninfo 会话（多游戏框架 C1）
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
            result={
                "user_id": 12345678,
                "role": "member",
                "card": "",
                "nickname": "t",
            },
        )
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(event.user_id),
                    MessageSegment.text(
                        " 谱面预览渲染中：约需 30–90 秒，完成后自动发送。"
                    ),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(event.user_id),
                    MessageSegment.text(
                        " 谱面预览需要服务器安装 ffmpeg，但当前未找到"
                        "（PATH 中没有 ffmpeg）。"
                    ),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()


def test_dedupe_entries_by_root_id():
    """根 id 去重：CN/日服视图同曲同类型只留一条，SD/DX 双谱保留两条。"""
    from nonebot_plugin_awmc_helper.core.types import SongType
    from nonebot_plugin_awmc_helper.plugins.chart_preview.matchers import (
        _dedupe_entries,
    )

    class Song:
        def __init__(self, song_id: int):
            self.id = song_id
            self.title = f"song-{song_id}"

    cn = Song(11355)  # 根 id 1355
    jp = Song(1355)  # 同根 id，日服视图
    sd = Song(8)
    dx = Song(10008)  # 同根 id 8 的 DX 谱
    entries = [
        (11355, cn, SongType.DX),
        (11355, jp, SongType.DX),
        (8, sd, SongType.STANDARD),
        (10008, dx, SongType.DX),
    ]
    deduped = _dedupe_entries(entries)
    assert len(deduped) == 3
    assert deduped[0][1] is cn  # 保留先出现的 CN 视图
    assert {entry[2] for entry in deduped[1:]} == {SongType.STANDARD, SongType.DX}


@pytest.mark.asyncio
async def test_command_alias_duplicate_views_not_listed(
    app: App, db, cache_dir, songs, monkeypatch, tmp_path
):
    """别名链同时命中 CN/日服视图（结果重复）→ 不再弹「用 id 指定」列表。"""
    from fake import fake_group_message_event_v11

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers
    from nonebot_plugin_awmc_helper.plugins.chart_preview.__init__ import chart_preview

    await song_service.inject(songs)
    song_8 = next(s for s in songs if s.id == 8)
    duplicated = [
        (8, song_8, None),
        (8, song_8, None),
    ]

    async def fake_entries(name, **kwargs):
        return duplicated

    fake_out = tmp_path / "dedupe.mp4"
    fake_out.write_bytes(b"\x00" * 64)

    async def fake_prepare(entry, index, range_token=None, hi_speed=7.0):
        return _prepared_stub(fake_out)

    async def fake_render(prepared):
        return _preview_result(fake_out)

    async def fake_deliver(bot, event, entry, result):
        from nonebot.exception import FinishedException

        raise FinishedException

    monkeypatch.setattr(song_service, "entries_for_name", fake_entries)
    monkeypatch.setattr(matchers, "prepare_preview", fake_prepare)
    monkeypatch.setattr(matchers, "render_prepared", fake_render)
    monkeypatch.setattr(matchers, "_deliver", fake_deliver)
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        event = fake_group_message_event_v11(message="谱面预览 紫+8")
        ctx.receive_event(bot, event)
        # MAI_GATE 门禁判定构建 uninfo 会话（多游戏框架 C1）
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
            result={
                "user_id": 12345678,
                "role": "member",
                "card": "",
                "nickname": "t",
            },
        )
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(event.user_id),
                    MessageSegment.text(
                        " 谱面预览渲染中：约需 30–90 秒，完成后自动发送。"
                    ),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()


def test_render_fingerprint_stable_and_sensitive():
    """缓存键用渲染指纹（源码/字体/配置/流速）：稳定且随流速变化。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview.preview import (
        _render_fingerprint,
    )

    fp7 = _render_fingerprint(7.0)
    assert len(fp7) == 12
    assert all(ch in "0123456789abcdef" for ch in fp7)
    assert _render_fingerprint(7.0) == fp7
    assert _render_fingerprint(7.5) != fp7


def test_utage_suffixes_normal_and_buddy():
    """宴谱后缀：普通按物量对拍；buddy 按落雪约定 2=1P、102=2P。"""
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.plugins.chart_preview.preview import (
        _pick_utage_suffixes,
    )

    text = "&bpm=120\n&inote_2=\n(120){1},1,2,3,4,\n&inote_102=\n(120){1},5,6,\n"
    normal = _pick_utage_suffixes(
        text,
        SimpleNamespace(
            tap_num=4,
            hold_num=0,
            slide_num=0,
            touch_num=0,
            break_num=0,
            is_buddy=False,
            buddy_notes=None,
        ),
    )
    assert normal == (2, None)
    buddy = _pick_utage_suffixes(
        text,
        SimpleNamespace(
            tap_num=6,
            hold_num=0,
            slide_num=0,
            touch_num=0,
            break_num=0,
            is_buddy=True,
            buddy_notes=SimpleNamespace(
                left_tap_num=4,
                left_hold_num=0,
                left_slide_num=0,
                left_touch_num=0,
                left_break_num=0,
                right_tap_num=2,
                right_hold_num=0,
                right_slide_num=0,
                right_touch_num=0,
                right_break_num=0,
            ),
        ),
    )
    assert buddy == (2, 102)


def test_buddy_song_info_shows_1p_2p():
    """buddy 歌曲信息节点分别给 1P/2P 的分布与总音符。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers
    from nonebot_plugin_awmc_helper.core.render.chart_stats import ChartStats

    class Song:
        title = "[協]テスト"
        id = 111355

    left = ChartStats(
        chart_ms=100_000.0,
        measures=25,
        counts={"TAP": 100, "HOLD": 10, "SLIDE": 5, "TOUCH": 2, "BREAK": 3},
        ex_counts={"TAP": 1, "HOLD": 0, "SLIDE": 0, "TOUCH": 0, "BREAK": 0},
    )
    right = ChartStats(
        chart_ms=100_000.0,
        measures=25,
        counts={"TAP": 90, "HOLD": 8, "SLIDE": 5, "TOUCH": 1, "BREAK": 2},
        ex_counts={"TAP": 0, "HOLD": 0, "SLIDE": 0, "TOUCH": 0, "BREAK": 0},
    )
    result = _preview_result(Path("/tmp/buddy.mp4"))
    result = type(result)(
        path=result.path,
        label="13?",
        stats=left,
        range_text=None,
        preroll_measures=0,
        buddy_stats=right,
    )
    text = matchers._song_info_text((111355, Song(), None), result)
    assert "音符分布（1P）" in text
    assert "音符分布（2P）" in text
    assert "总音符：1P 120" in text


@pytest.mark.asyncio
async def test_command_utage_resolves_diff_id_from_host(
    app: App, db, cache_dir, songs, monkeypatch, tmp_path
):
    """宴+宿主 id：定位该曲的宴谱 diff_id（而不是渲染宿主普通谱）。"""
    from fake import fake_group_message_event_v11

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers
    from nonebot_plugin_awmc_helper.plugins.chart_preview.__init__ import chart_preview

    await song_service.inject(songs)
    fake_out = tmp_path / "utage.mp4"
    fake_out.write_bytes(b"\x00" * 64)
    seen = {}

    async def fake_prepare(entry, index, range_token=None, hi_speed=7.0):
        seen["entry"] = entry
        return _prepared_stub(fake_out)

    async def fake_render(prepared):
        return _preview_result(fake_out, label="蛸")

    async def fake_deliver(bot, event, entry, result):
        from nonebot.exception import FinishedException

        raise FinishedException

    monkeypatch.setattr(matchers, "prepare_preview", fake_prepare)
    monkeypatch.setattr(matchers, "render_prepared", fake_render)
    monkeypatch.setattr(matchers, "_deliver", fake_deliver)
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        event = fake_group_message_event_v11(message="谱面预览 宴+199")
        ctx.receive_event(bot, event)
        # MAI_GATE 门禁判定构建 uninfo 会话（多游戏框架 C1）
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
            result={
                "user_id": 12345678,
                "role": "member",
                "card": "",
                "nickname": "t",
            },
        )
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(event.user_id),
                    MessageSegment.text(
                        " 谱面预览渲染中：约需 30–90 秒，完成后自动发送。"
                    ),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()
    entry_id, _song, prefer = seen["entry"]
    assert prefer is None
    assert entry_id == 100199  # 宴谱 diff_id，不是宿主 199


def test_sidecar_roundtrip_keeps_buddy_stats(tmp_path):
    """侧车读写保留 buddy_stats：缓存命中时文字节点仍能分列 1P/2P。"""
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers
    from nonebot_plugin_awmc_helper.core.render.chart_stats import ChartStats
    from nonebot_plugin_awmc_helper.plugins.chart_preview.preview import (
        PreviewResult,
        _read_stats,
        _write_stats,
    )

    left = ChartStats(
        chart_ms=100_000.0,
        measures=25,
        counts={"TAP": 100, "HOLD": 10, "SLIDE": 5, "TOUCH": 2, "BREAK": 3},
        ex_counts={"TAP": 1, "HOLD": 0, "SLIDE": 0, "TOUCH": 0, "BREAK": 0},
    )
    right = ChartStats(
        chart_ms=100_000.0,
        measures=25,
        counts={"TAP": 90, "HOLD": 8, "SLIDE": 5, "TOUCH": 1, "BREAK": 2},
        ex_counts={"TAP": 0, "HOLD": 0, "SLIDE": 0, "TOUCH": 0, "BREAK": 0},
    )
    video = tmp_path / "buddy.mp4"
    video.write_bytes(b"\x00" * 16)
    _write_stats(
        PreviewResult(
            path=video,
            label="13?",
            stats=left,
            buddy_stats=right,
        )
    )
    cached = _read_stats(video)
    assert cached is not None
    assert cached.buddy_stats is not None
    assert cached.buddy_stats.counts["TAP"] == 90

    class Song:
        title = "[協]テスト"
        id = 111355

    text = matchers._song_info_text((111355, Song(), None), cached)
    assert "音符分布（1P）" in text
    assert "音符分布（2P）" in text


@pytest.mark.asyncio
async def test_command_utage_numeric_miss_falls_back_to_name(
    app: App, db, cache_dir, songs, monkeypatch, tmp_path
):
    """宴+数字未命中 id 空间 → 回退名称链（2026-11-30 定案，与普通模式双轨同款）。"""
    from fake import fake_group_message_event_v11

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers
    from nonebot_plugin_awmc_helper.plugins.chart_preview.__init__ import chart_preview

    await song_service.inject(songs)
    song_199 = next(s for s in songs if s.id == 199)
    fake_out = tmp_path / "utage_fallback.mp4"
    fake_out.write_bytes(b"\x00" * 64)
    seen: "dict[str, object]" = {}

    async def fake_resolve(raw_id):
        return None  # 数字不是任何 id

    async def fake_entries(name, **kwargs):
        seen["name"] = name
        return [(111355, song_199, None)]  # 蛸宴条目（prefer None）

    async def fake_prepare(entry, index, range_token=None, hi_speed=7.0):
        seen["entry"] = entry
        return _prepared_stub(fake_out)

    async def fake_render(prepared):
        return _preview_result(fake_out, label="蛸")

    async def fake_deliver(bot, event, entry, result):
        from nonebot.exception import FinishedException

        raise FinishedException

    monkeypatch.setattr(song_service, "resolve_raw_chart", fake_resolve)
    monkeypatch.setattr(song_service, "entries_for_name", fake_entries)
    monkeypatch.setattr(matchers, "prepare_preview", fake_prepare)
    monkeypatch.setattr(matchers, "render_prepared", fake_render)
    monkeypatch.setattr(matchers, "_deliver", fake_deliver)
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        event = fake_group_message_event_v11(message="谱面预览 宴+999999")
        ctx.receive_event(bot, event)
        # MAI_GATE 门禁判定构建 uninfo 会话（多游戏框架 C1）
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
            result={
                "user_id": 12345678,
                "role": "member",
                "card": "",
                "nickname": "t",
            },
        )
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(event.user_id),
                    MessageSegment.text(
                        " 谱面预览渲染中：约需 30–90 秒，完成后自动发送。"
                    ),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()
    assert seen["name"] == "999999"  # 数字串作为曲名/别名参与名称链
    assert seen["entry"] == (111355, song_199, None)


@pytest.mark.asyncio
async def test_command_utage_numeric_hit_no_utage_unified_text(
    app: App, db, cache_dir, songs, monkeypatch
):
    """宴+数字命中宿主但无宴谱 → 统一「该曲目没有宴谱」文案（与名称路一致），
    且不发「渲染中」提示。"""
    from fake import fake_group_message_event_v11

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.types import SongType
    from nonebot_plugin_awmc_helper.plugins.chart_preview import matchers
    from nonebot_plugin_awmc_helper.plugins.chart_preview.__init__ import chart_preview

    await song_service.inject(songs)
    song_8 = next(s for s in songs if s.id == 8)

    async def fake_resolve(raw_id):
        return (song_8, SongType.STANDARD, False, None)  # 命中宿主、无宴谱

    monkeypatch.setattr(song_service, "resolve_raw_chart", fake_resolve)
    async with app.test_matcher(chart_preview) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        event = fake_group_message_event_v11(message="谱面预览 宴+8")
        ctx.receive_event(bot, event)
        # MAI_GATE 门禁判定构建 uninfo 会话（多游戏框架 C1）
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
            result={
                "user_id": 12345678,
                "role": "member",
                "card": "",
                "nickname": "t",
            },
        )
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(event.user_id),
                    MessageSegment.text(matchers._NO_UTAGE_TEXT),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()


def test_chu_video_cache_key_covers_full_note_distribution():
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.fusion import (
        ChuSongData,
        ChuChartData,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuNotes
    from nonebot_plugin_awmc_helper.plugins.chart_preview.chu_video import _video_path

    row = ChuSongData(
        id=2862,
        title="スパイダーダンス",
        artist="Toby Fox [UNDERTALE]",
        version_cn=24000,
    )

    def path(tap: int, limit_seconds: float | None = None) -> str:
        chart = ChuChartData(
            song_id=row.id,
            difficulty=ChuDifficulty.MASTER,
            level="14",
            level_value=14.0,
            note_designer="designer",
            notes=ChuNotes(total=10, tap=tap, hold=1, slide=1, air=1, flick=0),
        )
        return _video_path(
            row,
            chart,
            ChuDifficulty.MASTER,
            fps=60,
            limit_seconds=limit_seconds,
        ).name

    assert path(7) != path(6)
    assert path(7, None) != path(7, 60.0)


def test_chu_video_sidecar_persists_source_revision(tmp_path):
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.fusion import ChuChartData
    from nonebot_plugin_awmc_helper.plugins.chart_preview.chu_video import (
        _cached_result,
        _write_sidecar,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        ChartVideoResult,
    )

    video = tmp_path / "video.mp4"
    video.write_bytes(b"mp4")
    result = ChartVideoResult(
        path=video,
        duration_seconds=1.0,
        frames=60,
        fingerprint="fingerprint",
        object_count=10,
        judgment_count=10,
        source_revision="release:chart",
    )
    _write_sidecar(
        result,
        ChuChartData(
            song_id=1,
            difficulty=ChuDifficulty.MASTER,
            level="14",
            level_value=14.0,
            note_designer="designer",
        ),
    )
    cached = _cached_result(video, object_count=0, judgment_count=0)
    assert cached is not None
    assert cached.source_revision == "release:chart"


def test_chu_video_invalidates_cache_when_effects_manifest_changes(tmp_path):
    from nonebot_plugin_awmc_helper.plugins.chart_preview.chu_video import (
        _cache_result_for_revision,
    )
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        ChartVideoResult,
    )

    video = tmp_path / "video.mp4"
    video.write_bytes(b"mp4")
    sidecar = video.with_suffix(".json")
    sidecar.write_text("{}", encoding="utf-8")
    result = ChartVideoResult(
        path=video,
        duration_seconds=1.0,
        frames=30,
        fingerprint="fingerprint",
        object_count=1,
        judgment_count=1,
        source_revision="release=engine:chart=chart:effects=old",
    )

    kept = _cache_result_for_revision(
        video,
        result,
        "release=engine:chart=chart:effects=old",
    )
    assert kept == result
    assert video.exists()

    stale = _cache_result_for_revision(
        video,
        result,
        "release=engine:chart=chart:effects=new",
    )
    assert stale is None
    assert not video.exists()
    assert not sidecar.exists()


def test_chart_cache_sweep_covers_both_sidecars_engine_files_and_protect(
    tmp_path,
    monkeypatch,
):
    import os

    from nonebot_plugin_awmc_helper.plugins.chart_preview import preview

    monkeypatch.setattr(preview, "cache_dir", lambda: tmp_path)
    protected = tmp_path / "protected.mp4"
    protected.write_bytes(b"p" * 600_000)
    protected_json = tmp_path / "protected.json"
    protected_json.write_bytes(b"{}")
    old = tmp_path / "old.mp4"
    old.write_bytes(b"o" * 600_000)
    old_stats = tmp_path / "old.stats.json"
    old_stats.write_bytes(b"{}")
    old_json = tmp_path / "old.json"
    old_json.write_bytes(b"{}")
    engine = tmp_path / "chunithm-engine"
    engine.mkdir()
    engine_data = engine / ("a" * 64 + ".bin")
    engine_data.write_bytes(b"e" * 600_000)
    engine_meta = engine / ("a" * 64 + ".http.json")
    engine_meta.write_bytes(b"{}")
    recent = tmp_path / "recent.mp4"
    recent.write_bytes(b"r" * 600_000)
    for path, mtime in ((protected, 1), (protected_json, 1), (old, 2), (old_stats, 2)):
        os.utime(path, (mtime, mtime))
    for path in (old_json, engine_data, engine_meta):
        os.utime(path, (2, 2))

    preview.sweep_cache(1, protect=protected)

    assert protected.is_file()
    assert protected_json.is_file()
    assert recent.is_file()
    assert not old.exists()
    assert not old_stats.exists()
    assert not old_json.exists()
    assert not engine_data.exists()
    assert not engine_meta.exists()


def test_chart_cache_sweep_respects_active_lease_then_evicts(tmp_path, monkeypatch):
    import os

    from nonebot_plugin_awmc_helper.plugins.chart_preview import preview

    monkeypatch.setattr(preview, "cache_dir", lambda: tmp_path)
    active = tmp_path / "active.mp4"
    active.write_bytes(b"a" * 700_000)
    recent = tmp_path / "recent.mp4"
    recent.write_bytes(b"r" * 700_000)
    os.utime(active, (1, 1))
    lease = preview.acquire_cache_lease(active)
    try:
        preview.sweep_cache(1, protect=recent)
        assert active.is_file()
    finally:
        lease.release()
    preview.sweep_cache(1, protect=recent)
    assert not active.exists()


def test_stale_revision_invalidation_waits_for_cache_lease(tmp_path):
    from nonebot_plugin_awmc_helper.plugins.chart_preview import (
        preview,
        chu_video,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty
    from nonebot_plugin_awmc_helper.core.games.chunithm.fusion import ChuChartData
    from nonebot_plugin_awmc_helper.core.render.chunithm_chart_video import (
        ChartVideoResult,
    )

    video = tmp_path / "video.mp4"
    video.write_bytes(b"mp4")
    result = ChartVideoResult(
        path=video,
        duration_seconds=1.0,
        frames=30,
        fingerprint="f",
        object_count=1,
        judgment_count=1,
        source_revision="old",
    )
    chu_video._write_sidecar(
        result,
        ChuChartData(song_id=1, difficulty=ChuDifficulty.MASTER),
    )
    lease = preview.acquire_cache_lease(video)
    try:
        assert chu_video._cache_result_for_revision(video, result, "new") is None
        assert video.is_file()
        assert video.with_suffix(".json").is_file()
    finally:
        lease.release()
    preview.discard_cache_files(video, video.with_suffix(".json"))
    assert not video.exists()
    assert not video.with_suffix(".json").exists()


def test_chart_cache_sweep_counts_orphan_sidecars(tmp_path, monkeypatch):
    import os

    from nonebot_plugin_awmc_helper.plugins.chart_preview import preview

    monkeypatch.setattr(preview, "cache_dir", lambda: tmp_path)
    orphan = tmp_path / "orphan.json"
    orphan.write_bytes(b"x" * 700_000)
    recent = tmp_path / "recent.mp4"
    recent.write_bytes(b"r" * 700_000)
    os.utime(orphan, (1, 1))
    preview.sweep_cache(1, protect=recent)
    assert not orphan.exists()
