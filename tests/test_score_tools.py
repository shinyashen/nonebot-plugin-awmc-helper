"""awmc.score_tools 分数线指令测试（2026-10-10 图片卡版）。

样例取自 mocks 真实快照构造（199 チルノ SD+DX 双谱 + 8 True Love Song
SD-only）；「白雪样例」为颜色字开头别名的构造补位（快照无原型，注明）。
解析语义：难度色与别名可连写；色字归属由命中下标反推（剥色候选命中才算
难度色，整串命中 = 色字属于别名 → 缺失反馈）。
"""

import base64
from pathlib import Path

import pytest
from mocks import sample_songs, requires_assets
from nonebug import App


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


def _dx_199_master():
    from mocks import sample_songs
    from maimai_py import SongType, LevelIndex

    song = next(s for s in sample_songs() if s.id == 199)
    diff = next(
        d
        for d in song.get_difficulties(SongType.DX)
        if d.level_index == LevelIndex.MASTER
    )
    return song, diff


def _card_of(song, diff, line: float = 100.0):
    from nonebot_plugin_awmc_helper.core.calc import score_line
    from nonebot_plugin_awmc_helper.core.render.score_line import score_line_card

    result = score_line(diff, line)
    assert result is not None
    return score_line_card(song, diff, line, result)


def _purple_199_card():
    """「分数线 紫199 100」期望图：DX 优先（与旧版行为一致）。"""
    song, diff = _dx_199_master()
    return _card_of(song, diff)


async def _assert_reply(
    app: App, matcher, text: str, reply: str, *, user_id=12345678, with_session=True
):
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    event = fake_group_message_event_v11(message=text, user_id=user_id)
    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        if with_session:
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
                result={
                    "user_id": user_id,
                    "role": "member",
                    "card": "",
                    "nickname": "t",
                },
            )
        ctx.should_call_send(
            event,
            Message([MessageSegment.at(user_id), MessageSegment.text(f" {reply}")]),
            result=None,
            bot=bot,
        )
        ctx.should_finished()


async def _assert_image_reply(
    app: App, matcher, text: str, expect_png, *, user_id=12345678, suffix: str = ""
):
    """断言回复为渲染图（bytes 与同一渲染函数一致）+ 可选文本后缀。"""
    import inspect

    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    result = expect_png()
    if inspect.isawaitable(result):
        result = await result
    png = result
    segments = [
        MessageSegment.at(user_id),
        MessageSegment.image(f"base64://{base64.b64encode(png).decode()}"),
    ]
    expected = (
        Message([*segments, MessageSegment.text(suffix)])
        if suffix
        else Message(segments)
    )
    event = fake_group_message_event_v11(message=text, user_id=user_id)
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
            {"group_id": 87654321, "user_id": user_id, "no_cache": True},
            result={"user_id": user_id, "role": "member", "card": "", "nickname": "t"},
        )
        ctx.should_call_send(event, expected, result=None, bot=bot)
        ctx.should_finished()


@requires_assets
@pytest.mark.asyncio
async def test_score_line_command_draws_card(app: App, songs):
    """「分数线 紫199 100」：图片出分数线计算卡（旧「色+id」连写兼容，DX 优先）。"""
    from nonebot_plugin_awmc_helper.plugins import score_tools

    await _assert_image_reply(
        app, score_tools.score_line_cmd, "分数线 紫199 100", _purple_199_card
    )


@requires_assets
@pytest.mark.asyncio
async def test_score_line_alias_unique_after_color_filter(app: App, songs):
    """颜色+别名连写出卡：8 号 SD-only，红（EXPERT）过滤后唯一 → 出卡。"""
    from mocks import sample_songs
    from maimai_py import LevelIndex

    from nonebot_plugin_awmc_helper.plugins import score_tools

    song = next(s for s in sample_songs() if s.id == 8)
    diff = next(
        d for d in song.difficulties.standard if d.level_index == LevelIndex.EXPERT
    )
    await _assert_image_reply(
        app,
        score_tools.score_line_cmd,
        "分数线 红会员制餐厅 100",
        lambda: _card_of(song, diff),
    )


@pytest.mark.asyncio
async def test_score_line_alias_dual_type_lists_entries(app: App, songs):
    """颜色+双谱曲别名：SD/DX 都有该难度 → 列条目请用户指定 id。"""
    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.songs import (
        cn_song_map,
        song_service,
        entries_list_text,
    )

    entries = await song_service.entries_for_name("琪露诺", cn_title=True)
    songs_list = [s for _, s, _ in entries]
    cn_songs = await cn_song_map(songs_list)
    flags = [cn_songs[s.id] is None for s in songs_list]
    expected = entries_list_text(
        entries,
        flags,
        hint="※ 请使用「分数线 <难度色><id> <线>」指定谱面",
    )
    await _assert_reply(
        app,
        score_tools.score_line_cmd,
        "分数线 紫琪露诺 100",
        expected,
    )


@pytest.mark.asyncio
async def test_score_line_digits_fallback_to_full_query(app: App, songs):
    """数字候选未命中不阻塞：剥色数字非 id（如 紫90299）时回「未找到」。"""
    from nonebot_plugin_awmc_helper.plugins import score_tools

    await _assert_reply(
        app,
        score_tools.score_line_cmd,
        "分数线 紫90299 100",
        "未找到「90299」或「紫90299」对应的乐曲，可用「查歌」确认后再试",
    )


def _utage_host(**utage_kw):
    """宴谱宿主：蛸チルノ（快照真实物量），别名「蛸」供宴前缀按名查找。"""
    from mocks import make_song, make_utage

    return make_song(
        199,
        "チルノのパーフェクトさんすう教室",
        aliases=["蛸"],
        utage=[make_utage(**utage_kw)],
    )


def _utage_kw_for_card(**overrides):
    """与 _utage_host 默认一致的宴谱构造参数（期望图与实际发送同源）。"""
    from mocks import make_utage

    return make_utage(**overrides)


def _utage_card(utage_diff, line: float = 100.0, jp: bool = False):
    from nonebot_plugin_awmc_helper.core.calc import score_line
    from nonebot_plugin_awmc_helper.core.render.score_line import score_line_card

    result = score_line(utage_diff, line)
    assert result is not None
    from mocks import make_song

    song = make_song(
        199, "チルノのパーフェクトさんすう教室", aliases=["蛸"], utage=[utage_diff]
    )
    return score_line_card(song, utage_diff, line, result, jp=jp)


@requires_assets
@requires_assets
@pytest.mark.asyncio
async def test_score_line_circle_theme_draws_card(app: App, songs):
    """circle 主题出卡：粉底图 + 粉系表头（用户绑定主题跟随渲染）。"""
    song, diff = _dx_199_master()
    from nonebot_plugin_awmc_helper.core.calc import score_line

    result = score_line(diff, 100)
    assert result is not None
    from nonebot_plugin_awmc_helper.core.render.score_line import score_line_card

    png = score_line_card(song, diff, 100, result, theme="circle")
    # circle 主题：底图为 circle/b50.png 缩放（与 prism 渐变底不同源）
    assert png != score_line_card(song, diff, 100, result, theme="prism_plus")
    assert png.startswith(b"\x89PNG")


@pytest.mark.asyncio
@requires_assets
@pytest.mark.asyncio
async def test_score_line_utage_direct_id(app: App, db):
    """6 位宴谱 diff_id 直查（无色无前缀）：diff_id 即完整规格，直接出卡。"""
    from mocks import seed_service

    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.songs import song_service

    await seed_service(song_service, [_utage_host()])
    await _assert_image_reply(
        app,
        score_tools.score_line_cmd,
        "分数线 100199 100",
        lambda: _utage_card(_utage_kw_for_card()),
    )


@requires_assets
@pytest.mark.asyncio
async def test_score_line_utage_prefix_single(app: App, db):
    """宴前缀 + 别名：唯一宴谱直出卡。"""
    from mocks import make_utage, seed_service

    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.songs import song_service

    utage = make_utage()
    await seed_service(song_service, [_utage_host()])
    await _assert_image_reply(
        app, score_tools.score_line_cmd, "分数线 宴蛸 100", lambda: _utage_card(utage)
    )


@pytest.mark.asyncio
async def test_score_line_utage_prefix_multi_lists_ids(app: App, db):
    """宴前缀 + 多宴谱（GDP 类）：候选列表只列宴谱 diff_id。"""
    from mocks import make_song, make_utage, seed_service

    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.songs import (
        cn_song_map,
        song_service,
        entries_list_text,
    )

    host = make_song(
        199,
        "チルノのパーフェクトさんすう教室",
        aliases=["蛸"],
        utage=[
            make_utage(diff_id=100199, kanji="蛸"),
            make_utage(diff_id=100901, kanji="宴"),
        ],
    )
    await seed_service(song_service, [host])
    chosen = [(100199, host, None), (100901, host, None)]
    cn_songs = await cn_song_map([host])
    jp = cn_songs[host.id] is None
    expected = entries_list_text(
        chosen,
        [jp, jp],
        hint="※ 请使用「分数线 宴<id> <线>」指定谱面",
    )
    await _assert_reply(app, score_tools.score_line_cmd, "分数线 宴蛸 100", expected)


@pytest.mark.asyncio
async def test_score_line_utage_prefix_none_hints(app: App, songs):
    """宴前缀命中无宴谱的曲：给出「没有宴谱」提示。"""
    from nonebot_plugin_awmc_helper.plugins import score_tools

    await _assert_reply(
        app,
        score_tools.score_line_cmd,
        "分数线 宴会员制餐厅 100",
        "该乐曲没有宴谱",
    )


@pytest.mark.asyncio
async def test_score_line_white_missing_hint(app: App, songs):
    """色前缀命中但该难度不存在（8 号无白谱）：给出「没有 Re:Master 谱」提示。"""
    from nonebot_plugin_awmc_helper.plugins import score_tools

    await _assert_reply(
        app,
        score_tools.score_line_cmd,
        "分数线 白会员制餐厅 100",
        "该乐曲没有Re:Master谱",
    )


@requires_assets
@pytest.mark.asyncio
async def test_score_line_utage_buddy_card(app: App, db):
    """buddy 宴谱：202 上限口径出卡（物量字段即左右机台合计，直算）。"""
    from mocks import seed_service

    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.songs import song_service

    kw = {
        "diff_id": 100902,
        "kanji": "協",
        "is_buddy": True,
        "tap_num": 649,
        "hold_num": 76,
        "slide_num": 53,
        "touch_num": 164,
        "break_num": 10,
    }
    await seed_service(song_service, [_utage_host(**kw)])
    await _assert_image_reply(
        app,
        score_tools.score_line_cmd,
        "分数线 100902 101.5",
        lambda: _utage_card(_utage_kw_for_card(**kw), 101.5),
    )


@requires_assets
@pytest.mark.asyncio
async def test_score_line_missing_color_defaults_master(app: App, db):
    """色字属于别名（白雪）→ 等效缺色：缺色默认紫（MASTER，2026-11-29 定案）。

    「白雪」首字符为颜色字（白）但剥色后「雪」不命中、整串命中别名 →
    白属于别名，不算难度色（快照无颜色开头别名原型，构造补位并注明）；
    归属判明后按缺色处理，等效紫出 MASTER 卡（2026-10-16 起不出「是什么歌」
    查歌卡的口径不变——等效紫卡与带色卡同版式，不存在误读 info 的问题）。"""
    from mocks import make_diff, make_song, seed_service
    from maimai_py import SongType, LevelIndex

    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.songs import song_service

    song = make_song(
        903,
        "（构造）白雪样例",
        aliases=["白雪"],
        diffs=[
            make_diff(
                type=SongType.STANDARD,
                level_index=LevelIndex.MASTER,
                level="12",
                level_value=12.5,
            )
        ],
    )
    await seed_service(song_service, [song])
    diff = song.difficulties.standard[0]
    await _assert_image_reply(
        app, score_tools.score_line_cmd, "分数线 白雪 100", lambda: _card_of(song, diff)
    )


@requires_assets
@pytest.mark.asyncio
async def test_score_line_color_alias_conflict_prefers_full(app: App, db):
    """剥色命中异曲的冲突：整串命中优先、色字属于别名（绿9 形态）。

    服务器合并别名库实证 22 例（绿9→剥色「9」命中ケロ⑨destiny）：构造
    曲 904 别名「绿9」+ 曲 905 别名「9」，「分数线 绿9 100」必须落在 904
    （整串别名），而不是 905；色字属于别名等效缺色 → 缺色默认紫出 904 的
    MASTER 卡（2026-11-29 定案）。"""
    from mocks import make_diff, make_song, seed_service
    from maimai_py import SongType, LevelIndex

    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.songs import song_service

    host = make_song(
        904,
        "（构造）绿9样例",
        aliases=["绿9"],
        diffs=[
            make_diff(
                type=SongType.STANDARD,
                level_index=LevelIndex.MASTER,
                level="12",
                level_value=12.5,
            )
        ],
    )
    decoy = make_song(
        905,
        "（构造）九样例",
        aliases=["9"],
        diffs=[
            make_diff(
                type=SongType.DX,
                level_index=LevelIndex.MASTER,
                level="13",
                level_value=13.0,
            )
        ],
    )
    await seed_service(song_service, [host, decoy])
    diff = host.difficulties.standard[0]
    await _assert_image_reply(
        app, score_tools.score_line_cmd, "分数线 绿9 100", lambda: _card_of(host, diff)
    )


@pytest.mark.asyncio
async def test_score_line_help(app: App):
    """「分数线 帮助」：渲染注册表里的分数线详情页（文案单源）。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.help import (
        CommandPage,
        page_entries,
        help_registry,
    )

    entry = page_entries(help_registry, CommandPage(spec=score_tools._score_line_spec))[
        0
    ]
    assert isinstance(entry, str)  # 指令详情页恒为纯文本节点
    text = entry
    event = fake_group_message_event_v11(message="分数线 帮助")
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.text(" " + text),
        ]
    )
    async with app.test_matcher(score_tools.score_line_cmd) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        # handler 带 SessionBinding 依赖（无色回退复用查歌回复），需 mock 群信息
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


# ---------------------------------------------------------------- linfo 定数历史

# 199 チルノ DX MASTER 定数历史样例（旧框末值折 DX 基线 + DX 世代调整点；
# 值为构造的合理数值——快照无该曲定数历史断言原型，取值参照 BAD∞END∞NIGHT
# 真实形态）
_LINFO_POINTS = [
    (20000, 12.3),
    (20500, 12.5),
    (22000, 12.8),
    (22500, 13.0),
    (25000, 13.5),
]


async def _seed_levels(song_id: int, kind: str, level_id: int, points):
    """向 store 种入指定谱面的定数历史（linfo 测试共用；db fixture 仅初始化
    库文件，会话走 store 模块单例）。"""
    from nonebot_plugin_awmc_helper.core import store

    async with store.session() as session:
        for ver, val in points:
            session.add(
                store.SongChartLevel(
                    song_id=song_id,
                    kind=kind,
                    level_id=level_id,
                    version=ver,
                    level_value=val,
                )
            )
        await session.commit()


async def _seed_199_levels(db, points):
    """199 DX MASTER 定数历史种入（便捷入口，委托 :func:`_seed_levels`）。"""
    await _seed_levels(199, "dx", 3, points)


def _expected_linfo_card():
    """「linfo 紫199」期望图：与 handler 同管线（dx 裁剪 → 渲染）。"""
    from nonebot_plugin_awmc_helper.constants import DEFAULT_THEME
    from nonebot_plugin_awmc_helper.core.songdb import dx_history_points
    from nonebot_plugin_awmc_helper.core.render.linfo import linfo_card

    song, diff = _dx_199_master()
    return linfo_card(
        song,
        diff,
        dx_history_points(_LINFO_POINTS),
        cn_current=25500,
        jp=False,
        theme=DEFAULT_THEME,
    )


@requires_assets
@pytest.mark.asyncio
async def test_linfo_renders_history_card(app: App, songs, db):
    """「linfo 紫199」：多变化点 → 图片出定数历史时间轴卡。"""
    from nonebot_plugin_awmc_helper.plugins import score_tools

    await _seed_199_levels(db, _LINFO_POINTS)
    await _assert_image_reply(
        app, score_tools.linfo_cmd, "linfo 紫199", _expected_linfo_card
    )


@requires_assets
@pytest.mark.asyncio
async def test_linfo_color_prefix_no_space_alias(app: App, songs, db):
    """「linfo 紫会员制餐厅」：难度色与别名无空格连写，与分数线同一分离口径。

    解析链单源（resolve.split_args）：色字前缀产出「剥色键 + 整串」双候选，
    剥色候选按色过滤后唯一 → 直接出卡（会员制餐厅 = 8 号 True Love Song，
    SD-only，紫 = MASTER 唯一谱面）。双谱曲（琪露诺）无空格连写仍列条目
    请指定 id——与分数线一致，属正确行为。
    """
    from mocks import sample_songs
    from maimai_py import LevelIndex

    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.constants import DEFAULT_THEME
    from nonebot_plugin_awmc_helper.core.render.linfo import linfo_card

    await _seed_levels(8, "sd", 3, _LINFO_POINTS)
    song = next(s for s in sample_songs() if s.id == 8)
    diff = next(
        d for d in song.difficulties.standard if d.level_index == LevelIndex.MASTER
    )
    await _assert_image_reply(
        app,
        score_tools.linfo_cmd,
        "linfo 紫会员制餐厅",
        lambda: linfo_card(
            song,
            diff,
            _LINFO_POINTS,
            cn_current=25500,
            jp=False,
            theme=DEFAULT_THEME,
        ),
    )


@pytest.mark.asyncio
async def test_linfo_color_prefix_ignores_single_han_fuzzy_decoy(
    app: App, db, monkeypatch
):
    """「linfo 白coy」：白是难度色，不能被「白」字曲名的模糊命中劫持。

    ``coy`` 精确命中 23 号 Crush On You，且该曲有 Re:MASTER；整串 ``白coy``
    进入公共查歌链时曾丢掉拉丁字母、只以汉字骨架「白」命中标题含白的异曲。
    公共标题匹配修正后，整串不再命中，颜色所有权回到剥色候选。
    """
    from mocks import make_diff, make_song, seed_service
    from maimai_py import SongType, LevelIndex

    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.score_tools import linfo as linfo_mod

    song = make_song(
        23,
        "Crush On You",
        aliases=["coy"],
        version=18000,
        diffs=[
            make_diff(
                type=SongType.STANDARD,
                level_index=LevelIndex.MASTER,
                level="13",
                level_value=13.0,
                version=18000,
            ),
            make_diff(
                type=SongType.STANDARD,
                level_index=LevelIndex.ReMASTER,
                level="13+",
                level_value=13.7,
                version=19900,
            ),
        ],
    )
    decoy = make_song(
        902,
        "（构造）白色标题模糊命中",
        diffs=[
            make_diff(
                type=SongType.STANDARD,
                level_index=LevelIndex.MASTER,
                level="13",
                level_value=13.0,
                version=18000,
            )
        ],
    )
    await seed_service(song_service, [song, decoy])

    async def fake_jp_map():
        return {song.id: song, decoy.id: decoy}

    monkeypatch.setattr(song_service, "_jp_songs_map", fake_jp_map)
    await _seed_levels(23, "sd", 4, [(23000, 13.7), (24000, 13.8)])

    png = b"\x89PNG\r\n\x1a\nlinfo-remaster"
    captured = {}

    def fake_linfo_card(resolved_song, diff, points, **kwargs):
        captured.update(song=resolved_song, diff=diff)
        return png

    monkeypatch.setattr(linfo_mod, "linfo_card", fake_linfo_card)
    await _assert_image_reply(app, score_tools.linfo_cmd, "linfo 白coy", lambda: png)
    assert captured["song"].id == 23
    assert captured["diff"].level_index == LevelIndex.ReMASTER


@pytest.mark.asyncio
async def test_linfo_single_point_text(app: App, songs, db):
    """DX 世代全程未调整：不出卡，纯文本告知现行定数。"""
    from nonebot_plugin_awmc_helper.plugins import score_tools

    await _seed_199_levels(db, [(20500, 12.5)])
    song, _diff = _dx_199_master()
    await _assert_reply(
        app,
        score_tools.linfo_cmd,
        "linfo 紫199",
        f"「{song.title}」紫谱面定数没变过（国服现行 12.5）",
    )


@pytest.mark.asyncio
async def test_linfo_cn_merged_package_marks_circle_plus_current(
    app: App, db, monkeypatch
):
    """11823 国服定数使用 CiRCLE PLUS；linfo 的“现行”截点同步为 26500。"""
    from mocks import make_diff, make_song, seed_service
    from maimai_py import LevelIndex

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.plugins.score_tools import linfo as linfo_mod

    song = make_song(
        1823,
        "Zitronectar",
        diffs=[
            make_diff(
                level_index=LevelIndex.MASTER,
                level_value=14.4,
                version=26000,
            )
        ],
    )
    await seed_service(song_service, [song])
    async with store.session() as session:
        for version, value in [(25500, 14.3), (26500, 14.4)]:
            session.add(
                store.SongChartLevel(
                    song_id=1823,
                    kind="dx",
                    level_id=LevelIndex.MASTER.value,
                    version=version,
                    level_value=value,
                )
            )
        await session.commit()

    captured = {}
    png = b"\x89PNG\r\n\x1a\ncircle-plus"

    def fake_linfo_card(song, diff, points, **kwargs):
        captured.update(points=points, **kwargs)
        return png

    monkeypatch.setattr(linfo_mod, "linfo_card", fake_linfo_card)
    await _assert_image_reply(app, score_tools.linfo_cmd, "linfo 紫11823", lambda: png)
    assert captured["points"][-1] == (26500, 14.4)
    assert captured["cn_current"] == 26500
    assert captured["jp"] is False


@pytest.mark.asyncio
async def test_linfo_utage_rejected(app: App, songs):
    """宴前缀入口即拦截：宴谱定数不采信、规范表不存其历史。"""
    from nonebot_plugin_awmc_helper.plugins import score_tools

    await _assert_reply(app, score_tools.linfo_cmd, "linfo 宴蛸", "宴谱不提供定数历史")


@pytest.mark.asyncio
async def test_linfo_utage_direct_id(app: App, db):
    """6 位宴 diff_id 直查形态：解析链直出宴谱后同样拦截。"""
    from mocks import seed_service

    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.songs import song_service

    await seed_service(song_service, [_utage_host()])
    await _assert_reply(
        app, score_tools.linfo_cmd, "linfo 100199", "宴谱不提供定数历史"
    )


@pytest.mark.asyncio
async def test_linfo_missing_color_defaults_master(app: App, songs):
    """缺色默认紫（MASTER，2026-11-29 定案）：别名命中 8 号（SD-only）→
    取 SD MASTER，无定数历史 → 「定数没变过」文本（现行值取谱面定数）。"""
    from nonebot_plugin_awmc_helper.plugins import score_tools

    await _assert_reply(
        app,
        score_tools.linfo_cmd,
        "linfo 会员制餐厅",
        "「True Love Song」紫谱面定数没变过（国服现行 12.4）",
    )


@pytest.mark.asyncio
async def test_linfo_maimai_gate_and_help_view(app: App, db):
    """linfo 为舞萌专属（D5）：中二态静默（MAI_GATE，D3）、帮助中二视角不
    展示——与同插件其余四条指令同口径（回归：此前漏挂门禁与 games 声明，
    中二态「linfo 紫199」仍按舞萌曲库出卡）；分数线帮助声明同步补 games。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core import binding as binding_mod
    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.help import _in_view, help_registry
    from nonebot_plugin_awmc_helper.core.games.protocol import (
        GAME_MAIMAI,
        GAME_CHUNITHM,
    )

    binding = await binding_mod.binding_service.ensure("OneBot V11", "12345678")
    await binding_mod.binding_service.set_active_game(binding, "chunithm")
    event = fake_group_message_event_v11(message="linfo 紫199")
    async with app.test_matcher(score_tools.linfo_cmd) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        # 门禁经 UniSession 判定会话生效游戏（群/成员信息实时拉取）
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
        ctx.should_not_pass_rule()

    for matcher in (score_tools.linfo_cmd, score_tools.score_line_cmd):
        spec = help_registry.spec_of(matcher)
        assert spec is not None
        assert spec.games == frozenset({GAME_MAIMAI})
        assert _in_view(spec, GAME_CHUNITHM) is False
        assert _in_view(spec, GAME_MAIMAI) is True


@requires_assets
@pytest.mark.asyncio
async def test_score_line_numeric_title_falls_back_to_name(app: App, db, songs):
    """纯数字输入未命中 id 空间时回退名称链（纯数字曲名 39，2026-11-29）。

    根 id 空间无 39 号曲：旧逻辑「未找到」终止；现标题匹配命中 39（146），
    缺色默认紫 → DX MASTER 卡。39 = 真实曲（id/曲名取实测），样例库未收录
    故构造补位（谱面按合理值）。"""
    from mocks import make_diff, make_song, seed_service
    from maimai_py import Genre, SongType

    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.songs import song_service

    song = make_song(
        146,
        "39",
        artist="sasakure.UK x DECO*27",
        genre=Genre.niconicoボーカロイド,
        version=12000,
        diffs=[
            make_diff(type=SongType.DX, level="10", level_value=10.7, version=12000)
        ],
    )
    await seed_service(song_service, [*sample_songs(), song])
    diff = song.difficulties.dx[0]
    await _assert_image_reply(
        app, score_tools.score_line_cmd, "分数线 39 100", lambda: _card_of(song, diff)
    )


@requires_assets
@pytest.mark.asyncio
async def test_score_line_color_digit_falls_back_to_stripped_name(app: App, db, songs):
    """「色+数字」id 未命中时剥色数字当名称再试（紫39 → 曲名 39）。

    id 优先级不变（紫799 形态先按 id 799 命中）；id 空间无 39 号 → 整串
    「紫39」非别名 → 剥色「39」按标题命中 → 紫（MASTER）卡。"""
    from mocks import make_diff, make_song, seed_service
    from maimai_py import Genre, SongType

    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.songs import song_service

    song = make_song(
        146,
        "39",
        artist="sasakure.UK x DECO*27",
        genre=Genre.niconicoボーカロイド,
        version=12000,
        diffs=[
            make_diff(type=SongType.DX, level="10", level_value=10.7, version=12000)
        ],
    )
    await seed_service(song_service, [*sample_songs(), song])
    diff = song.difficulties.dx[0]
    await _assert_image_reply(
        app, score_tools.score_line_cmd, "分数线 紫39 100", lambda: _card_of(song, diff)
    )


@pytest.mark.asyncio
async def test_score_line_no_color_multi_song_lists_entries(app: App, songs):
    """缺色命中多曲（糖糖 = 8 与 624 共持）：列条目引导指定 id（缺色默认
    紫只对唯一曲生效，多曲歧义提示不变）。"""
    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.songs import (
        cn_song_map,
        song_service,
        entries_list_text,
    )

    entries = await song_service.entries_for_name("糖糖", cn_title=True)
    songs_list = [s for _, s, _ in entries]
    cn_songs = await cn_song_map(songs_list)
    flags = [cn_songs[s.id] is None for s in songs_list]
    expected = entries_list_text(
        entries,
        flags,
        hint="※ 请使用「分数线 <难度色><id> <线>」指定谱面",
    )
    await _assert_reply(app, score_tools.score_line_cmd, "分数线 糖糖 100", expected)


def _numeric_alias_song():
    """纯数字别名样例：「411Ψ892」（根 id 1469，Tanchiky，DX-only）+ 真实
    社区别名「985211」（部署别名库实测）。6 位数字 ≥ 宴谱 id 下限 100000：
    数字入口先按宴 diff_id 判定（miss 即 None，不落 %10000 折根），再回退
    名称链——本曲钉住该路径不与 id 语义互串。"""
    from mocks import make_diff, make_song
    from maimai_py import Genre, SongType, LevelIndex

    return make_song(
        1469,
        '"411Ψ892"',
        artist="Tanchiky",
        genre=Genre.ゲームバラエティ,
        aliases=["985211"],
        version=25000,
        diffs=[
            make_diff(
                type=SongType.DX,
                level_index=LevelIndex.MASTER,
                level="14",
                level_value=14.6,
                version=25000,
            )
        ],
    )


@requires_assets
@pytest.mark.asyncio
async def test_score_line_numeric_alias_falls_back_to_name(app: App, db, songs):
    """纯数字别名（985211 → 411Ψ892）：数字入口 miss 后回退别名链出卡。

    分数线 985211 100：6 位数字先按 id 形态解析（宴 diff_id miss → None），
    回退后别名精确命中 1469，缺色默认紫 → DX MASTER 卡。"""
    from mocks import seed_service

    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.songs import song_service

    song = _numeric_alias_song()
    await seed_service(song_service, [*sample_songs(), song])
    diff = song.difficulties.dx[0]
    await _assert_image_reply(
        app,
        score_tools.score_line_cmd,
        "分数线 985211 100",
        lambda: _card_of(song, diff),
    )


@requires_assets
@pytest.mark.asyncio
async def test_score_line_bare_id_uses_shape_type(app: App, db, songs):
    """缺色裸数字 id 双谱曲按 id 形状定谱面（363 形事故回归，2026-12-01）。

    样例 199 双谱（SD 紫 13.3 / DX 紫 13.0）：分数线 199 → SD 紫（199）、
    分数线 10199 → DX 紫（10199）——定谱收进解析链前，裸 id 曾丢形状偏好，
    DX 兜底胜出，SD 形状 id 错出 DX 谱数据（Oshama Scramble! 363 实测：
    SD 紫 14 被出成 10363 的 DX 紫 13+）。"""
    from maimai_py import LevelIndex

    from nonebot_plugin_awmc_helper.plugins import score_tools

    song = next(s for s in sample_songs() if s.id == 199)
    sd = next(
        d for d in song.difficulties.standard if d.level_index == LevelIndex.MASTER
    )
    dx = next(d for d in song.difficulties.dx if d.level_index == LevelIndex.MASTER)
    await _assert_image_reply(
        app, score_tools.score_line_cmd, "分数线 199 100.0", lambda: _card_of(song, sd)
    )
    await _assert_image_reply(
        app, score_tools.score_line_cmd, "分数线 10199 100", lambda: _card_of(song, dx)
    )


@pytest.mark.asyncio
async def test_score_line_bare_number_without_line_silent(app: App, db, songs):
    """末 token 纯数字被当线吃掉后无查询键（分数线 985211）：维持静默。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.plugins import score_tools

    await seed_service_with_alias_song()
    for text in ("分数线 985211", "分数线 39"):
        event = fake_group_message_event_v11(message=text, user_id=12345678)
        async with app.test_matcher(score_tools.score_line_cmd) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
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
            ctx.should_finished()


async def seed_service_with_alias_song():
    from mocks import seed_service

    from nonebot_plugin_awmc_helper.core.songs import song_service

    await seed_service(song_service, [*sample_songs(), _numeric_alias_song()])


@pytest.mark.asyncio
async def test_linfo_numeric_alias_falls_back_to_name(app: App, db, songs):
    """linfo 985211：无线形态数字被 split_args 当线吃掉后还原为查询键，
    回退别名链命中 1469（DX-only），无定数历史 → 「定数没变过」文本。"""
    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.core.songs import song_service

    await seed_service_with_alias_song()
    song = await song_service.by_id(1469)
    assert song is not None
    await _assert_reply(
        app,
        score_tools.linfo_cmd,
        "linfo 985211",
        f"「{song.title}」紫谱面定数没变过（国服现行 14.6）",
    )


@requires_assets
@pytest.mark.asyncio
async def test_linfo_cn_absent_uses_jp_scope(app: App, songs, db, monkeypatch):
    """国服缺席曲（仅日服视图）：日服口径出卡 + 回复附日服限定提示。

    テリトリーバトル(1396) 真实日服限定曲形态（构造定数历史补位，注明）；
    国服缺席判定走 cn_song_map（国服视图无此曲）。
    """
    from mocks import make_diff, make_song
    from maimai_py import SongType, LevelIndex

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.plugins import score_tools
    from nonebot_plugin_awmc_helper.constants import DEFAULT_THEME
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.chart_card import JP_ONLY_NOTE
    from nonebot_plugin_awmc_helper.core.render.linfo import linfo_card

    territory = make_song(
        1396,
        "テリトリーバトル",
        artist="MASAKI",
        aliases=["领土战争"],
        diffs=[make_diff(type=SongType.DX)],
    )
    await store.save_song_aliases("munet", {1396: ["领土战争"]})

    async def fake_jp_map():
        return {1396: territory}

    monkeypatch.setattr(song_service, "_jp_songs_map", fake_jp_map)
    async with store.session() as session:
        for ver, val in [(22500, 13.0), (23000, 13.2), (23500, 13.5)]:
            session.add(
                store.SongChartLevel(
                    song_id=1396, kind="dx", level_id=3, version=ver, level_value=val
                )
            )
        await session.commit()

    def expected():
        diff = next(
            d
            for d in territory.get_difficulties(SongType.DX)
            if d.level_index == LevelIndex.MASTER
        )
        return linfo_card(
            territory,
            diff,
            [(22500, 13.0), (23000, 13.2), (23500, 13.5)],
            cn_current=25500,
            jp=True,
            theme=DEFAULT_THEME,
        )

    await _assert_image_reply(
        app,
        score_tools.linfo_cmd,
        "linfo 紫 领土战争",
        expected,
        suffix=JP_ONLY_NOTE,
    )


@pytest.mark.asyncio
async def test_score_line_stray_tail_silent(app: App, songs):
    """「分数线多少」类闲聊残片静默（2026-10-19 误触发排查）：格式错误
    分支不再回话，裸「分数线」仍出用法（既有用例覆盖）。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.plugins import score_tools

    for text in ("分数线多少", "分数线啊", "分数线 是什么"):
        event = fake_group_message_event_v11(message=text, user_id=12345678)
        async with app.test_matcher(score_tools.score_line_cmd) as ctx:
            bot = ctx.create_bot(
                base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter)
            )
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
            ctx.should_finished()


def test_rise_score_regex_matches_documented_examples():
    """「我要上N分」正则与帮助示例互证（第七次审查：示例「紫13+」永不触发）。

    正则与基准 mai_base.py 同式，不支持颜色字；示例文案须与真实可触发
    形态一致，用户照抄帮助即应命中。
    """
    import re

    from nonebot_plugin_awmc_helper.plugins.score_tools import RISE_SCORE_PATTERN

    pat = re.compile(RISE_SCORE_PATTERN)
    # 帮助文档形态（双连接字「上…加」，基准正则下单字类永不匹配）
    assert pat.search("我要在13+上加10分")
    assert pat.search("我要在13上加10分")
    # 基准既有形态全保留（超集）
    assert pat.search("我要上20分")
    assert pat.search("我要加20分")
    assert pat.search("我要在13加10分")
    assert pat.search("我要在13+10分")
    assert pat.search("我要在13上10分")
    # 颜色字不受支持——帮助示例不得出现该形态
    assert not pat.search("我要在紫13+上加10分")
