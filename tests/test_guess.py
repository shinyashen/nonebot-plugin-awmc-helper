"""awmc.guess 猜歌测试：FFT 裁剪冒烟（曲绘底座）、对局管理、答案拦截、揭晓幂等。"""

import pytest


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


@pytest.fixture
async def chu_songs(tmp_path):
    """隔离 DB + 注入中二快照 catalog（猜歌中二池用例，C4）。"""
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


def _session(user_id: str, group_id: str = "g1", platform: str = "OneBot V11"):
    """直驱 game 层的 uninfo Session 构造（platform 须与绑定行一致）。"""
    from nonebot_plugin_uninfo import User, Scene, Session, SceneType

    return Session(
        self_id="test",
        adapter="OneBot V11",
        scope="qq_client",
        scene=Scene(id=group_id, type=SceneType.GROUP),
        user=User(id=user_id),
        member=None,
        operator=None,
        platform=platform,
    )


@pytest.mark.asyncio
async def test_guess_crop_smoke(songs):
    """FFT 裁剪冒烟：输入输出尺寸正确。"""
    from PIL import Image

    from nonebot_plugin_awmc_helper.core.render.cover import (
        frequency_weights,
        crop_cover_randomly,
    )

    img = Image.new("RGBA", (400, 400), "#336699")

    w = frequency_weights(img)
    assert w.shape == (400, 400)
    cropped = crop_cover_randomly(img)
    assert cropped.size[0] < 400
    assert cropped.size[1] < 400


@pytest.mark.asyncio
async def test_guess_manager(songs, monkeypatch):
    """猜歌对局管理：开局→提示序列→答对揭晓→清理；答案判定不区分大小写。"""
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.guess import game as guess_game

    monkeypatch.setattr(guess_game.plugin_config, "awmc_guess_interval", 60)
    monkeypatch.setattr(guess_game.plugin_config, "awmc_guess_duration", 60)

    song = await guess_game._pick_song()
    assert song is not None
    game = guess_game.GuessGame(
        song, pic_mode=False, group_id="g1", bot=None, event=None
    )
    guess_game._games["g1"] = game
    assert guess_game._game_of("g1") is game
    assert len(game.hints) == 6
    # 6 条提示后进入曲绘阶段
    for i in range(6):
        hint = game.next_hint()
        assert hint is not None
        assert hint.startswith(f"提示{i + 1}")
    assert game.next_hint() is None

    assert not game.match("完全无关的回答")
    assert game.match(song.title.upper())  # 大小写不敏感
    assert game.match(str(song.id))

    # 热门题库：无曲线数据时退化为全曲库
    all_songs = await song_service.get_all()
    assert song in all_songs


@pytest.mark.asyncio
async def test_guess_answer_flow(app, songs, monkeypatch):
    """on_message 答案拦截：命中后揭晓并清理对局。"""
    from nonebot_plugin_uninfo import User, Scene, Session, SceneType

    from nonebot_plugin_awmc_helper.plugins.guess import game as guess_game

    monkeypatch.setattr(guess_game.plugin_config, "awmc_guess_duration", 60)

    revealed: list[str] = []

    async def fake_reveal(game, prefix):
        revealed.append(prefix)
        guess_game._games.pop(game.group_id, None)

    monkeypatch.setattr(guess_game, "_reveal", fake_reveal)

    song = await guess_game._pick_song()
    assert song is not None
    game = guess_game.GuessGame(
        song, pic_mode=True, group_id="g2", bot=None, event=None
    )
    guess_game._games["g2"] = game

    session = Session(
        self_id="test",
        adapter="OneBot V11",
        scope="qq_client",
        scene=Scene(id="g2", type=SceneType.GROUP),
        user=User(id="10086"),
        member=None,
        operator=None,
        platform="unknown",
    )
    # 错误答案不触发
    assert not await guess_game._handle_answer(session, "乱答的")
    assert guess_game._game_of("g2") is game
    # 正确答案揭晓
    assert await guess_game._handle_answer(session, song.title)
    assert revealed
    assert guess_game._game_of("g2") is None


@pytest.mark.asyncio
async def test_guess_reveal_idempotent(songs, monkeypatch):
    """揭晓幂等：答对与超时并发时 _reveal 只生效一次，且取消提示循环 task。"""
    import asyncio

    from nonebot_plugin_awmc_helper.plugins.guess import game as guess_game

    # 揭晓附带的谱面卡渲染不在本测目标内（真实样例 SD 基础/高级谱无谱师，
    # draw_song_card 对 note_designer=None 会崩，属产品待修项，另测覆盖渲染）
    monkeypatch.setattr(guess_game.song_render, "song_card_bytes", lambda song: b"")

    sends: list[str] = []

    class _FakeUniMsg:
        def __init__(self, parts: list[str]):
            self.parts = parts

        @staticmethod
        def text(t: str) -> "_FakeUniMsg":
            return _FakeUniMsg([t])

        def image(self, **kw):
            return self

        async def send(self, *a, **kw):
            sends.append("".join(self.parts))

    monkeypatch.setattr(guess_game, "UniMessage", _FakeUniMsg)

    song = await guess_game._pick_song()
    assert song is not None
    game = guess_game.GuessGame(
        song, pic_mode=True, group_id="g9", bot=None, event=None
    )
    game.task = asyncio.create_task(asyncio.sleep(60))
    guess_game._games["g9"] = game
    try:
        await guess_game._reveal(game, "时间到！")
        await guess_game._reveal(game, "时间到！")  # 第二次应被 settled 挡掉
        assert len(sends) == 1
        assert "时间到" in sends[0]
        assert guess_game._game_of("g9") is None
        await asyncio.sleep(0)  # 让循环 task 处理 cancel
        assert game.task.cancelled()
    finally:
        if not game.task.done():
            game.task.cancel()


async def _run_one(app, matcher, text: str, *, finished: bool = True):
    """驱动单个 matcher：残片静默＝API 调用 + finished 无回复；
    finished=False＝裸指令走完 handler 正常返回（无 FinishedException）。
    依赖解析被 shield，UniSession 恒解析、uninfo 两次取群信息恒发生。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    event = fake_group_message_event_v11(message=text, user_id=12345678)
    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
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
            result={
                "user_id": 12345678,
                "role": "member",
                "card": "",
                "nickname": "t",
            },
        )
        if finished:
            ctx.should_finished()


@pytest.mark.asyncio
async def test_guess_cmd_stray_tail_silent(app, songs, monkeypatch):
    """「猜歌啊」类闲聊残片静默不开局（2026-10-19 误触发排查：on_command
    尾巴守卫，残片＝不是指令）。三个残片消息各打各的 matcher（猜歌/猜曲绘/
    重置猜歌本属不同指令）；规则不匹配的事件 matcher 不运行、零 API 调用，
    不可注册期望。"""
    from nonebot_plugin_awmc_helper.plugins.guess import game as guess_game
    from nonebot_plugin_awmc_helper.plugins.guess import matchers

    started: list[bool] = []

    async def fake_start(session, *, pic_mode: bool, bot, event):
        started.append(pic_mode)

    monkeypatch.setattr(matchers, "_start_game", fake_start)

    await _run_one(app, matchers.guess, "猜歌啊")
    await _run_one(app, matchers.guess_pic, "猜曲绘吗")
    await _run_one(app, matchers.guess_reset, "重置猜歌吧")
    assert not started  # 残片全部被守卫拦下，未开局
    # 按群断言（全局 _games 可能残留其他用例的对局，不作全局空断言）
    assert guess_game._game_of("87654321") is None


@pytest.mark.asyncio
async def test_guess_cmd_bare_starts(app, songs, monkeypatch):
    """裸「猜歌」照常开局（守卫只拦残片）；handler 正常返回、无 finish。"""
    from nonebot_plugin_awmc_helper.plugins.guess import matchers

    started: list[bool] = []

    async def fake_start(session, *, pic_mode: bool, bot, event):
        started.append(pic_mode)

    monkeypatch.setattr(matchers, "_start_game", fake_start)

    await _run_one(app, matchers.guess, "猜歌", finished=False)
    assert started == [False]


# ---------------------------------------------------------------------------
# C4 娱乐复用：中二曲池 + 锁开局者游戏（D4）双游戏混切回归
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_guess_chu_pool(chu_songs, monkeypatch):
    """中二池口径：CN 视图排 WE-only 独立行；答案含落雪别名；提示走中二
    特征；猜曲绘素材走中二曲绘链。"""
    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.plugins.guess import chu as guess_chu
    from nonebot_plugin_awmc_helper.plugins.guess import game as guess_game
    from nonebot_plugin_awmc_helper.core.render.chu import assets as chu_assets
    from nonebot_plugin_awmc_helper.core.chunithm_songs import (
        is_we_only,
        chu_song_service,
    )
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    # 落雪别名入库（快照真实别名：id 3 = bbkkbkk/bk）→ 服务索引热更新
    await store.save_chu_aliases("lxns", {3: ["bbkkbkk", "bk"]})
    await chu_song_service.reload_aliases()

    song = await guess_game._pick_song(GAME_CHUNITHM)
    assert song is not None
    assert song.is_cn  # WE-only 独立行不入池
    assert not is_we_only(song)

    aliases = await guess_chu.aliases_of(song)
    game = guess_game.GuessGame(
        song,
        pic_mode=False,
        group_id="c1",
        bot=None,
        event=None,
        game=GAME_CHUNITHM,
        aliases=aliases,
    )
    assert game.game == GAME_CHUNITHM
    assert str(song.id) in game.answers
    assert song.title.lower() in game.answers
    if song.id == 3:
        assert game.match("bbkkbkk")  # 落雪社区别名可作答
    hints = [game.next_hint() for _ in range(len(game.hints))]
    assert hints
    assert all(h.startswith("提示") for h in hints)
    assert game.next_hint() is None  # 提示耗尽后进曲绘阶段

    # 猜曲绘素材：中二曲绘链（下载桩掉，缓存缺失回占位图）FFT 裁剪出图
    async def _no_download(sid, **kw):
        from pathlib import Path

        return Path("/nonexistent")

    monkeypatch.setattr(chu_assets, "ensure_jacket", _no_download)
    png = await guess_chu.cover_hint_bytes(song)
    assert png.startswith(b"\x89PNG")


@pytest.mark.asyncio
async def test_guess_maimai_accepts_inherited_alias(songs):
    """舞萌猜歌答案纳入 ``music_work`` 继承的中二别名。"""
    from nonebot_plugin_awmc_helper.core import work, store
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.guess import game as guess_game

    async with store.session() as session:
        session.add(
            store.SongRow(
                id=8,
                title="True Love Song",
                artist="Kai/クラシック「G線上のアリア」",
            )
        )
        session.add(
            store.ChuSongRow(
                id=2601,
                title="True Love Song",
                artist="Kai/クラシック「G線上のアリア」",
            )
        )
        await session.commit()
    await store.save_chu_aliases("lxns", {2601: ["中二共享"]})
    await work.rebuild_music_work()

    song = await song_service.by_id(8)
    assert song is not None
    aliases = await song_service.aliases_of(8)
    game = guess_game.GuessGame(
        song,
        pic_mode=False,
        group_id="g",
        bot=None,
        event=None,
        aliases=aliases,
    )
    assert game.match("中二共享")


@pytest.mark.asyncio
async def test_guess_starter_game_lock(songs, chu_songs, monkeypatch):
    """D4 锁开局者游戏（双游戏混切回归）：
    - 中二态用户开局 → 该局锁中二、开局文案标明「中二节奏」；
    - 舞萌态用户再开局 → 提示对局所属（中二节奏），不开新局不换池；
    - 答题只匹配该局：舞萌曲名不命中、中二曲名命中揭晓（中二卡路径）；
    - 对局结束舞萌态开局 → 舞萌池 + 文案带「舞萌DX」。
    """
    from nonebot.exception import FinishedException

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.guess import game as guess_game
    from nonebot_plugin_awmc_helper.core.render.chu import adapt as chu_adapt
    from nonebot_plugin_awmc_helper.core.games.protocol import (
        GAME_MAIMAI,
        GAME_CHUNITHM,
    )

    b = await binding_service.ensure("OneBot V11", "10001")
    await binding_service.set_active_game(b, GAME_CHUNITHM)

    sends: list[str] = []

    class _FakeUniMsg:
        def __init__(self, parts):
            self.parts = parts

        @staticmethod
        def text(t):
            return _FakeUniMsg([t])

        def image(self, **kw):
            return self

        async def send(self, *a, **kw):
            sends.append("".join(self.parts))

        async def finish(self, *a, **kw):
            sends.append("".join(self.parts))
            raise FinishedException

    monkeypatch.setattr(guess_game, "UniMessage", _FakeUniMsg)

    async def _noop_loop(game_obj):
        return None

    async def _fake_detail_png(row):
        return b""

    monkeypatch.setattr(guess_game, "_game_loop", _noop_loop)
    monkeypatch.setattr(chu_adapt, "detail_png", _fake_detail_png)

    # 1) 中二态用户（10001）开局 → 锁中二 + 文案带游戏名
    await guess_game._start_game(
        _session("10001", "mix"), pic_mode=False, bot=None, event=None
    )
    assert sends[-1] == " 猜歌开始（中二节奏），直接回复曲目名称/别名/ID 作答"
    chu_game = guess_game._game_of("mix")
    assert chu_game is not None
    assert chu_game.game == GAME_CHUNITHM

    # 2) 舞萌态用户（10002，默认态）再开局 → 提示对局所属，不开新局
    with pytest.raises(FinishedException):
        await guess_game._start_game(
            _session("10002", "mix"), pic_mode=False, bot=None, event=None
        )
    assert "本群已有进行中的猜歌（中二节奏）" in sends[-1]
    assert guess_game._game_of("mix") is chu_game

    # 3) 答题只匹配该局：舞萌曲名不命中（互串防护）
    mai_song = (await song_service.get_all())[0]
    if mai_song.title.lower() not in chu_game.answers:
        assert not await guess_game._handle_answer(
            _session("10002", "mix"), mai_song.title
        )
        assert guess_game._game_of("mix") is chu_game

    # 4) 中二曲名命中 → 揭晓并清理（winner=作答者）
    assert await guess_game._handle_answer(
        _session("10002", "mix"), chu_game.song.title
    )
    assert guess_game._game_of("mix") is None
    assert any("答案是" in s for s in sends)

    # 5) 对局结束舞萌态开局 → 舞萌池 + 文案带「舞萌DX」
    await guess_game._start_game(
        _session("10002", "mix"), pic_mode=False, bot=None, event=None
    )
    assert sends[-1] == " 猜歌开始（舞萌DX），直接回复曲目名称/别名/ID 作答"
    mai_game = guess_game._game_of("mix")
    assert mai_game is not None
    assert mai_game.game == GAME_MAIMAI
    assert mai_game.song in await song_service.get_all()
    await guess_game._reveal(mai_game, "已强制结束。")  # 清理对局防泄漏


@pytest.mark.asyncio
async def test_guess_chu_pic_cover_dispatch(chu_songs, monkeypatch):
    """猜曲绘开局分派：中二局走中二曲绘链（占位图兜底）FFT 裁剪出图。"""
    from nonebot_plugin_awmc_helper.plugins.guess import game as guess_game
    from nonebot_plugin_awmc_helper.core.render.chu import assets as chu_assets
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    async def _no_download(sid, **kw):
        from pathlib import Path

        return Path("/nonexistent")

    monkeypatch.setattr(chu_assets, "ensure_jacket", _no_download)
    song = await guess_game._pick_song(GAME_CHUNITHM)
    assert song is not None
    game = guess_game.GuessGame(
        song, pic_mode=True, group_id="c2", bot=None, event=None, game=GAME_CHUNITHM
    )
    png = await guess_game._cover_hint_bytes(game)
    assert png.startswith(b"\x89PNG")
