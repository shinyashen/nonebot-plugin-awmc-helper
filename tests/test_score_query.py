"""awmc.score_query 查分子插件测试。"""

import asyncio

import pytest
from mocks import sample_songs, requires_assets, seed_divingfish_oauth
from nonebug import App

BASE_DF = "https://www.diving-fish.com/api/maimaidxprober"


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


async def _assert_reply(
    app: App, matcher, text: str, reply: str, *, user_id=12345678, with_session=True
):
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("OneBot V11", str(user_id))
    if not binding_service.has_usable_credentials(binding):
        await seed_divingfish_oauth(binding, "tester")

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


@pytest.mark.asyncio
async def test_b50_unbound_hint(db):
    """默认 source 仅表示偏好；未完成 OAuth 时不能装配查询凭据。"""
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("OneBot V11", "12345678")
    assert binding_service.identifier_or_none(binding) is None
    await seed_divingfish_oauth(binding, "tester")
    assert binding_service.identifier_or_none(binding) is not None


def _curve_song():
    """带拟合统计的样例曲（ginfo 用，MASTER DX 谱挂 CurveObject）。"""
    from mocks import make_diff, make_song
    from maimai_py import FCType, RateType, SongType, LevelIndex
    from maimai_py.models import CurveObject

    curve = CurveObject(
        sample_size=12345,
        fit_level_value=13.8,
        avg_achievements=98.76,
        stdev_achievements=2.34,
        avg_dx_score=2555.0,
        rate_sample_size={RateType.SSS: 100, RateType.SSP: 50},
        fc_sample_size={FCType.FC: 80, FCType.AP: 20},
    )
    return make_song(
        199,
        "チルノのパーフェクトさんすう教室",
        aliases=["琪露诺"],
        diffs=[
            make_diff(
                type=SongType.STANDARD,
                level_index=LevelIndex.EXPERT,
                level="10",
                level_value=10.4,
            ),
            make_diff(
                type=SongType.DX,
                level_index=LevelIndex.MASTER,
                level="13",
                level_value=13.2,
                curve=curve,
            ),
        ],
    )


async def _send_image_reply(
    app, matcher, text: str, expected, user_id=12345678, *, with_session=True
):
    """带图/文本回复的通用断言。with_session=True 用于无 UniSession 依赖的
    matcher（如 ginfo）：发送前不会触发群信息 API 调用。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("OneBot V11", str(user_id))
    if not binding_service.has_usable_credentials(binding):
        await seed_divingfish_oauth(binding, "tester")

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
        ctx.should_call_send(event, expected, result=None, bot=bot)
        ctx.should_finished()


@requires_assets
@pytest.mark.asyncio
async def test_ginfo_rich_chart_card(app: App, db, songs):
    """ginfo 富谱面卡 + 双环统计卡（R2/R9）：紫231 → DX 主类型卡 + 统计卡。"""
    import base64

    from mocks import seed_service
    from maimai_py import SongType, LevelIndex
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.constants import DEFAULT_THEME
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import stats as stats_render
    from nonebot_plugin_awmc_helper.core.render import nb_chart
    from nonebot_plugin_awmc_helper.plugins.score_query.render import _ginfo_image

    seeded = await seed_service(song_service, [_curve_song()])
    song = seeded[0]
    diff = song.get_difficulty(SongType.DX, LevelIndex.MASTER)
    assert diff is not None
    assert diff.curve is not None

    # 与 handler 相同的调用路径 → 相同数据 → 相同渲染（R9 统计卡）
    card = nb_chart.song_chart_info(song, False, False, [], DEFAULT_THEME, None)
    expected_png = _ginfo_image(card, stats_render.song_global_data(song, diff))
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.image(f"base64://{base64.b64encode(expected_png).decode()}"),
        ]
    )
    await _send_image_reply(
        app, score_query.ginfo, "ginfo 199", expected, with_session=True
    )


@requires_assets
@pytest.mark.asyncio
async def test_ginfo_follows_binding_theme(app: App, db, songs):
    """公开谱面统计卡也按绑定主题取底图与 logo，不再固定默认主题。"""
    import base64

    from mocks import seed_service
    from maimai_py import SongType, LevelIndex
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.constants import THEME_PRISM_PLUS
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import stats as stats_render
    from nonebot_plugin_awmc_helper.core.render import nb_chart
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.score_query.render import _ginfo_image

    seeded = await seed_service(song_service, [_curve_song()])
    song = seeded[0]
    diff = song.get_difficulty(SongType.DX, LevelIndex.MASTER)
    assert diff is not None
    assert diff.curve is not None
    binding = await binding_service.ensure("OneBot V11", "12345678")
    await binding_service.set_theme(binding, THEME_PRISM_PLUS)

    card = nb_chart.song_chart_info(song, False, False, [], THEME_PRISM_PLUS, None)
    expected_png = _ginfo_image(card, stats_render.song_global_data(song, diff))
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.image(f"base64://{base64.b64encode(expected_png).decode()}"),
        ]
    )
    await _send_image_reply(
        app, score_query.ginfo, "ginfo 199", expected, with_session=True
    )


@pytest.mark.asyncio
async def test_ginfo_sd_chart_without_curve(app: App, db, songs):
    """ginfo 指定 SD 色谱（红231，无曲线数据）→ 提示暂无游玩统计。"""
    from mocks import seed_service
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.songs import song_service

    await seed_service(song_service, [_curve_song()])
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.text(" 该谱面暂无游玩统计（新谱样本不足或曲线数据未加载）"),
        ]
    )
    await _send_image_reply(
        app, score_query.ginfo, "ginfo 红199", expected, with_session=True
    )


@requires_assets
@pytest.mark.asyncio
async def test_b50_username_lookup(app: App, db, songs):
    """b50 <水鱼用户名> 公开代查：respx mock 水鱼接口，期望图与真实渲染同源。"""
    import base64

    import respx
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.utils import player_display_name
    from nonebot_plugin_awmc_helper.core.render.best50 import best50_bytes

    payload = {
        "username": "someone",
        "rating": 350,
        "nickname": "昵称酱",  # 卡片显示昵称而非账号用户名（原版 df_to_player 同款）
        "plate": "彩将",
        "additional_rating": 1,
        "charts": {
            "sd": [],
            "dx": [
                {
                    "song_id": 10199,  # 199 的 DX 谱
                    "level": "13",
                    "level_index": 3,
                    "achievements": 100.5,
                    "fc": "ap",
                    "fs": "fsd",
                    "dxScore": 2000,
                    "rate": "sssp",
                    "ra": 350,
                }
            ],
        },
    }
    with respx.mock(assert_all_called=False) as m:
        m.post(f"{BASE_DF}/query/player").respond(json=payload)
        # 与 handler 相同的调用路径 → 相同数据 → 相同渲染
        player, bests = await score_service.get_b50_by_username("someone")
        expected_png = await best50_bytes(
            player_display_name(player),
            bests.rating,
            bests.rating_b35,
            bests.rating_b15,
            bests.scores_b35,
            bests.scores_b15,
            player=player,
            service="divingfish",
        )

        event = fake_group_message_event_v11(message="b50 someone")
        expected = Message(
            [
                MessageSegment.at(12345678),
                MessageSegment.image(
                    f"base64://{base64.b64encode(expected_png).decode()}"
                ),
            ]
        )
        async with app.test_matcher(score_query.b50) as ctx:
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
            ctx.should_call_send(event, expected, result=None, bot=bot)
            ctx.should_finished()


def _score_extend(
    song_id: int,
    type_,
    level_index,
    *,
    level: str = "13",
    level_value: float = 13.2,
    achievements: float = 100.5,
    fc=None,
    fs=None,
    dx_score: int = 2900,
    dx_rating: float = 350,
    rate="sssp",
):
    """构造 ScoreExtend（minfo 成绩卡/推分卡用）。"""
    import dataclasses

    from maimai_py import Score, FCType, FSType, RateType, ScoreExtend

    base = Score(
        id=song_id,
        level=level,
        level_index=level_index,
        achievements=achievements,
        fc=FCType(fc) if isinstance(fc, int) else fc,
        fs=FSType(fs) if isinstance(fs, int) else fs,
        dx_score=dx_score,
        dx_rating=dx_rating,
        play_count=None,
        play_time=None,
        rate=RateType[rate.upper()] if isinstance(rate, str) else rate,
        type=type_,
    )
    return ScoreExtend(
        **dataclasses.asdict(base),
        title="チルノのパーフェクトさんすう教室",
        level_value=level_value,
        level_dx_score=3000,
        dx_star=None,
        version=25000,
    )


@requires_assets
def test_minfo_card_layout(db):
    """minfo 成绩卡（R1）：NB play_info 版式 1200×900，含已玩/未玩灰行。"""
    import io

    from PIL import Image
    from maimai_py import FCType, FSType, SongType, LevelIndex

    from nonebot_plugin_awmc_helper.core.render import info as info_render

    song = _curve_song()
    scores = [
        _score_extend(
            231,
            SongType.DX,
            LevelIndex.MASTER,
            fc=FCType.AP,
            fs=FSType.FSD,
            dx_score=2900,
            dx_rating=350,
        ),
        _score_extend(
            231,
            SongType.DX,
            LevelIndex.BASIC,
            level="6",
            level_value=6.0,
            achievements=97.12,
            dx_score=900,
            dx_rating=120,
            rate="sss",
        ),
    ]
    png = info_render.song_play_data(song, scores, service="divingfish")
    im = Image.open(io.BytesIO(png))
    assert im.size == (1200, 900)


@requires_assets
def test_minfo_card_unplayed_all_slots(db):
    """未绑定（scores 空）时只展示谱面信息：全部槽灰行 + 4 槽曲「没有该难度」。"""
    import io

    from PIL import Image
    from mocks import make_diff, make_song
    from maimai_py import SongType, LevelIndex

    from nonebot_plugin_awmc_helper.core.render import info as info_render

    song = make_song(
        700,
        "OLD SONG",
        diffs=[
            make_diff(
                type=SongType.STANDARD,
                level_index=li,
                level="9",
                level_value=9.0,
            )
            for li in (
                LevelIndex.BASIC,
                LevelIndex.ADVANCED,
                LevelIndex.EXPERT,
                LevelIndex.MASTER,
            )
        ],
    )
    png = info_render.song_play_data(song, [], prefer_type=SongType.STANDARD)
    assert Image.open(io.BytesIO(png)).size == (1200, 900)


@requires_assets
def test_minfo_card_renders_given_prefer_type(db):
    """成绩卡只按传入的偏好渲染（渲染层不猜类型）：偏好切换即换卡片主类型。"""
    from maimai_py import SongType, LevelIndex

    from nonebot_plugin_awmc_helper.core.render import info as info_render

    song = _curve_song()  # SD EXPERT + DX MASTER
    sd_score = _score_extend(199, SongType.STANDARD, LevelIndex.EXPERT)
    # 主类型由指令侧定好后传入（数字 id 形状 / 条目类型），未指定偏好时 DX 优先
    assert info_render.song_play_data(song, [sd_score]) == info_render.song_play_data(
        song, [sd_score], prefer_type=SongType.DX
    )
    assert info_render.song_play_data(
        song, [sd_score], prefer_type=SongType.STANDARD
    ) != info_render.song_play_data(song, [sd_score])


@pytest.mark.asyncio
async def test_get_minfo_unplayed_maps_to_none(songs, monkeypatch):
    """core 契约：已绑定且无成绩 → None（未游玩）；未绑定 → 空成绩 PlayerSong。"""
    from maimai_py import PlayerSong

    from nonebot_plugin_awmc_helper.core import client as client_mod
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    async def fake_minfo(song, identifier, provider=None, **kwargs):
        return PlayerSong(song, [])

    monkeypatch.setattr(client_mod.client, "minfo", fake_minfo)
    song = await song_service.by_id(199)
    assert song is not None

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(binding, "tester")
    assert binding_service.identifier_or_none(binding) is not None
    assert await score_service.get_minfo(song, binding) is None
    # 未绑定：纯谱面视图（PlayerSong 原样返回，scores 为空）
    unbound = await score_service.get_minfo(song, None)
    assert unbound is not None
    assert unbound.scores == []


@pytest.mark.asyncio
async def test_get_minfo_type_scoped_unplayed(songs, monkeypatch):
    """core 契约：指定谱面类型时该类型无成绩即未游玩（另一类型有分不算）。

    双谱曲「标准谱有分、DX 谱没分」查 DX → None（提示未游玩），而不是把这曲的
    标准谱成绩当成 DX 成绩、画出全「未游玩」的空卡。
    """
    from maimai_py import SongType, LevelIndex, PlayerSong

    from nonebot_plugin_awmc_helper.core import client as client_mod
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    sd_scores = [_score_extend(199, SongType.STANDARD, LevelIndex.EXPERT, dx_score=0)]

    async def fake_minfo(song, identifier, provider=None, **kwargs):
        return PlayerSong(song, sd_scores)

    monkeypatch.setattr(client_mod.client, "minfo", fake_minfo)
    song = await song_service.by_id(199)
    assert song is not None
    binding = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(binding, "tester")

    assert await score_service.get_minfo(song, binding, SongType.DX) is None
    sd_hit = await score_service.get_minfo(song, binding, SongType.STANDARD)
    assert sd_hit is not None
    assert len(sd_hit.scores) == 1
    assert sd_hit.scores[0].id == 199
    assert sd_hit.scores[0].type == SongType.STANDARD
    assert sd_hit.scores[0].level_index == LevelIndex.EXPERT
    # 不指定类型（名称命中多条目）时任一类型有成绩即算玩过
    any_hit = await score_service.get_minfo(song, binding)
    assert any_hit is not None


@pytest.mark.asyncio
async def test_minfo_unplayed_hint(app: App, db, songs, monkeypatch):
    """已绑定但无成绩 → 不渲染成绩卡，提示未游玩（对齐 Hoshino 原版）。"""
    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.score import score_service

    async def fake_minfo(song, binding, song_type=None, notify_slow=None):
        return None

    monkeypatch.setattr(score_service, "get_minfo", fake_minfo)
    await _assert_reply(app, score_query.minfo, "minfo 199", "尚未游玩过该曲目")


def _numeric_title_song():
    """纯数字曲名样例：39（根 id 146）——真实曲（id/曲名/曲师取实测），
    样例库未收录故构造补位；谱面按合理值给 SD+DX 双组（真实 39 同为双谱）。"""
    from mocks import make_diff, make_song
    from maimai_py import Genre, SongType, LevelIndex

    return make_song(
        146,
        "39",
        artist="sasakure.UK x DECO*27",
        genre=Genre.niconicoボーカロイド,
        version=12000,
        diffs=[
            make_diff(
                type=SongType.STANDARD,
                level_index=LevelIndex.MASTER,
                level="9",
                level_value=9.6,
                version=12000,
            ),
            make_diff(
                type=SongType.DX,
                level_index=LevelIndex.MASTER,
                level="10",
                level_value=10.7,
                version=12000,
            ),
        ],
    )


@pytest.mark.asyncio
async def test_minfo_numeric_title_falls_back_to_name(app: App, db, songs, monkeypatch):
    """纯数字输入未命中 id 空间时回退名称链（纯数字曲名 39，2026-11-29）。

    minfo 39：根 id 空间无 39 号曲，旧逻辑直接「未找到ID」终止；现回退
    标题匹配命中 39（146）——双谱曲整曲未玩过 → 既有「尚未游玩」文案。
    """
    from mocks import seed_service

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.songs import song_service

    await seed_service(song_service, [*sample_songs(), _numeric_title_song()])

    async def fake_minfo(song, binding, song_type=None, notify_slow=None):
        return None

    monkeypatch.setattr(score_service, "get_minfo", fake_minfo)
    await _assert_reply(app, score_query.minfo, "minfo 39", "尚未游玩过该曲目")


@pytest.mark.asyncio
async def test_ginfo_numeric_title_falls_back_to_name(app: App, db, songs):
    """ginfo 39 同款名称回退：紫谱缺省（ginfo 既有口径）下命中 39 的谱面，
    无游玩统计 → 暂无统计文案（旧逻辑此输入直接「未找到ID」终止）。"""
    from mocks import seed_service
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.songs import song_service

    await seed_service(song_service, [*sample_songs(), _numeric_title_song()])
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.text(" 该谱面暂无游玩统计（新谱样本不足或曲线数据未加载）"),
        ]
    )
    await _send_image_reply(
        app, score_query.ginfo, "ginfo 39", expected, with_session=True
    )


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


@pytest.mark.asyncio
async def test_minfo_numeric_alias_falls_back_to_name(app: App, db, songs, monkeypatch):
    """纯数字别名（985211 → 411Ψ892）数字入口 miss 后回退别名链。

    minfo 985211：6 位数字先按 id 形态解析（宴 diff_id miss → None），
    回退后别名精确命中 1469——DX-only 单条目、整曲未玩过 → 「尚未游玩」。"""
    from mocks import seed_service

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.songs import song_service

    await seed_service(song_service, [*sample_songs(), _numeric_alias_song()])

    async def fake_minfo(song, binding, song_type=None, notify_slow=None):
        return None

    monkeypatch.setattr(score_service, "get_minfo", fake_minfo)
    await _assert_reply(app, score_query.minfo, "minfo 985211", "尚未游玩过该曲目")


@pytest.mark.asyncio
async def test_minfo_utage_diff_id_resolves_host(app: App, db, songs, monkeypatch):
    """6 位宴谱 diff_id（100199）→ 宴成绩卡分支，未游玩按 UTAGE 类型收窄。

    宴谱一个 kanji 只对应一张谱面：get_minfo 按 SongType.UTAGE 收窄（宿主
    普通谱有分不算玩过宴谱），无成绩 → 纯文本（2026-11-30 拍板，单谱宴
    条目无「任一难度玩过即渲染」的对应物）。"""
    from maimai_py import SongType

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.score import score_service

    seen: list = []

    async def fake_minfo(song, binding, song_type=None, notify_slow=None):
        seen.append(song_type)
        return None

    monkeypatch.setattr(score_service, "get_minfo", fake_minfo)
    await _assert_reply(app, score_query.minfo, "minfo 100199", "尚未游玩过该曲目")
    assert seen == [SongType.UTAGE]


def _curve_sd_master_song():
    """双谱样例（SD 紫 13.3 / DX 紫 13.0），拟合数据只挂 SD 紫——裸数字
    id 形状回归锚（ginfo 363 形事故，2026-12-01）：ginfo 199 必须选中
    SD 紫（有 curve → 统计卡）；修复前 DX 兜底胜出 → 无 curve → 文本。"""
    from mocks import make_diff, make_song
    from maimai_py import FCType, RateType, SongType, LevelIndex
    from maimai_py.models import CurveObject

    curve = CurveObject(
        sample_size=12345,
        fit_level_value=13.8,
        avg_achievements=98.76,
        stdev_achievements=2.34,
        avg_dx_score=2555.0,
        rate_sample_size={RateType.SSS: 100, RateType.SSP: 50},
        fc_sample_size={FCType.FC: 80, FCType.AP: 20},
    )
    return make_song(
        199,
        "チルノのパーフェクトさんすう教室",
        aliases=["琪露诺"],
        diffs=[
            make_diff(
                type=SongType.STANDARD,
                level_index=LevelIndex.MASTER,
                level="13",
                level_value=13.3,
                curve=curve,
            ),
            make_diff(
                type=SongType.DX,
                level_index=LevelIndex.MASTER,
                level="13",
                level_value=13.0,
            ),
        ],
    )


@requires_assets
@pytest.mark.asyncio
async def test_ginfo_bare_id_uses_shape_type(app: App, db, songs):
    """ginfo 裸数字 id 双谱曲按 id 形状定谱面（363 形事故同款回归）。

    ginfo 199 → SD 紫（有 curve，出统计卡）；ginfo 10199 → DX 紫（无
    curve）→ 暂无统计文本——裸 id 曾丢形状偏好，双谱曲恒落 DX 侧。"""
    import base64

    from mocks import seed_service
    from maimai_py import SongType, LevelIndex
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.constants import DEFAULT_THEME
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import stats as stats_render
    from nonebot_plugin_awmc_helper.core.render import nb_chart
    from nonebot_plugin_awmc_helper.plugins.score_query.render import _ginfo_image

    song = _curve_sd_master_song()
    await seed_service(song_service, [song])
    sd = next(
        d for d in song.difficulties.standard if d.level_index == LevelIndex.MASTER
    )
    card = nb_chart.song_chart_info(
        song, False, False, [], DEFAULT_THEME, SongType.STANDARD
    )
    expected_png = _ginfo_image(card, stats_render.song_global_data(song, sd))
    await _send_image_reply(
        app,
        score_query.ginfo,
        "ginfo 199",
        Message(
            [
                MessageSegment.at(12345678),
                MessageSegment.image(
                    f"base64://{base64.b64encode(expected_png).decode()}"
                ),
            ]
        ),
        with_session=True,
    )

    await _send_image_reply(
        app,
        score_query.ginfo,
        "ginfo 10199",
        Message(
            [
                MessageSegment.at(12345678),
                MessageSegment.text(
                    " 该谱面暂无游玩统计（新谱样本不足或曲线数据未加载）"
                ),
            ]
        ),
        with_session=True,
    )


def _utage_score_extend(diff_id: int, *, buddy: bool = False):
    """宴谱成绩行（ScoreExtend，id=diff_id；buddy 达成率为左右合计构造值）。"""
    import dataclasses

    from maimai_py import (
        Score,
        FCType,
        FSType,
        RateType,
        SongType,
        LevelIndex,
        ScoreExtend,
    )

    achievements = 196.4412 if buddy else 99.1234
    base = Score(
        id=diff_id,
        level="13?" if buddy else "12+",
        level_index=LevelIndex.BASIC,
        achievements=achievements,
        fc=FCType.FC,
        fs=FSType.FSD if buddy else None,
        dx_score=3520 if buddy else 900,
        dx_rating=0,
        play_count=None,
        play_time=None,
        rate=RateType._from_achievement(achievements / 2 if buddy else achievements),
        type=SongType.UTAGE,
    )
    return ScoreExtend(
        **dataclasses.asdict(base),
        title="チルノのパーフェクトさんすう教室",
        level_value=13.0 if buddy else 12.7,
        level_dx_score=3765 if buddy else 927,
        dx_star=3 if buddy else 4,
        version=24000,
    )


@requires_assets
@pytest.mark.asyncio
async def test_minfo_utage_played_draws_banquet_card(app: App, db, songs, monkeypatch):
    """minfo 100199 已游玩 → 宴成绩卡（song_play_banquet_data 同路径渲染）。"""
    import base64

    from maimai_py import PlayerSong
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render.info import song_play_banquet_data

    host = await song_service.by_id(199)
    assert host is not None
    diff = host.difficulties.utage[0]
    score = _utage_score_extend(diff.diff_id)
    expected_png = song_play_banquet_data(host, score, diff, service="divingfish")

    async def fake_minfo(song, binding, song_type=None, notify_slow=None):
        return PlayerSong(song, [score])

    monkeypatch.setattr(score_service, "get_minfo", fake_minfo)
    await _send_image_reply(
        app,
        score_query.minfo,
        "minfo 100199",
        Message(
            [
                MessageSegment.at(12345678),
                MessageSegment.image(
                    f"base64://{base64.b64encode(expected_png).decode()}"
                ),
            ]
        ),
    )


@requires_assets
@pytest.mark.asyncio
async def test_minfo_dx_star_follows_theme(db, songs, monkeypatch):
    """单曲成绩卡与宴谱成绩卡的 DX 星图标都按主题取素材。"""
    import dataclasses

    from maimai_py import SongType, LevelIndex

    from nonebot_plugin_awmc_helper.constants import THEME_PRISM_PLUS
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import info as info_render

    calls: list[tuple[int, str]] = []

    def spy(star: int, theme: str = "circle"):
        calls.append((star, theme))
        return None

    monkeypatch.setattr(info_render.assets, "dx_star_icon", spy)
    song = _curve_song()
    score = dataclasses.replace(
        _score_extend(
            199,
            SongType.DX,
            LevelIndex.MASTER,
            dx_score=2900,
            dx_rating=350,
        ),
        dx_star=3,
    )
    info_render.song_play_data(song, [score], theme=THEME_PRISM_PLUS)
    assert (3, THEME_PRISM_PLUS) in calls

    calls.clear()
    host = await song_service.by_id(199)
    assert host is not None
    diff = host.difficulties.utage[0]
    utage_score = _utage_score_extend(diff.diff_id, buddy=True)
    info_render.song_play_banquet_data(host, utage_score, diff, theme=THEME_PRISM_PLUS)
    assert (3, THEME_PRISM_PLUS) in calls


def test_banquet_score_forwards_theme(monkeypatch):
    """宴成绩卡把主题传给宴会卡共享绘制体。"""
    from types import SimpleNamespace

    from mocks import make_song, make_utage

    from nonebot_plugin_awmc_helper.constants import THEME_PRISM_PLUS
    from nonebot_plugin_awmc_helper.core.render import info as info_render

    class _StopRender(Exception):
        pass

    seen = {}

    def fake_banquet(*_args, **kwargs):
        seen.update(kwargs)
        raise _StopRender

    monkeypatch.setattr(info_render, "banquet_card_image", fake_banquet)
    with pytest.raises(_StopRender):
        info_render.song_play_banquet_data(
            make_song(199, "チルノ"),
            SimpleNamespace(),  # type: ignore[arg-type]
            make_utage(),
            theme=THEME_PRISM_PLUS,
        )
    assert seen["theme"] == THEME_PRISM_PLUS


@pytest.mark.asyncio
async def test_minfo_utage_card_uses_binding_theme(app: App, db, songs, monkeypatch):
    """minfo 宴成绩卡使用用户保存的主题（不依赖素材包即可回归）。"""
    import base64

    from maimai_py import PlayerSong
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.constants import THEME_PRISM_PLUS
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import info as info_render
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(binding, "tester")
    await binding_service.set_theme(binding, THEME_PRISM_PLUS)
    host = await song_service.by_id(199)
    assert host is not None
    diff = host.difficulties.utage[0]
    score = _utage_score_extend(diff.diff_id)
    seen = {}

    async def fake_minfo(song, binding, song_type=None, notify_slow=None):
        return PlayerSong(song, [score])

    def fake_banquet(_song, _score, _diff, **kwargs):
        seen.update(kwargs)
        return b"png"

    monkeypatch.setattr(score_service, "get_minfo", fake_minfo)
    monkeypatch.setattr(info_render, "song_play_banquet_data", fake_banquet)
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.image(f"base64://{base64.b64encode(b'png').decode()}"),
        ]
    )
    await _send_image_reply(app, score_query.minfo, "minfo 100199", expected)
    assert seen["theme"] == THEME_PRISM_PLUS


@requires_assets
def test_minfo_utage_buddy_card_renders(db):
    """buddy 宴成绩卡：合计达成率 >100 如实显示、评级按 ÷2 档位落章。"""
    import io

    from PIL import Image
    from mocks import make_utage, make_buddy_notes

    from nonebot_plugin_awmc_helper.core.render.info import song_play_banquet_data

    song = next(s for s in sample_songs() if s.id == 199)
    diff = make_utage(
        is_buddy=True,
        buddy_notes=make_buddy_notes(),
        tap_num=355,
        hold_num=139,
        slide_num=106,
        touch_num=266,
        break_num=389,
    )
    png = song_play_banquet_data(
        song, _utage_score_extend(100199, buddy=True), diff, service="divingfish"
    )
    assert Image.open(io.BytesIO(png)).size == (1200, 1200)


@pytest.mark.asyncio
async def test_ginfo_numeric_alias_falls_back_to_name(app: App, db, songs):
    """ginfo 985211 同款回退：别名命中 1469（DX-only）→ 紫谱缺省 → 无曲线
    → 暂无统计文案；id 语义（11469=DX 展示 id）不受别名干扰。"""
    from mocks import seed_service
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.songs import song_service

    await seed_service(song_service, [*sample_songs(), _numeric_alias_song()])
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.text(" 该谱面暂无游玩统计（新谱样本不足或曲线数据未加载）"),
        ]
    )
    await _send_image_reply(
        app, score_query.ginfo, "ginfo 985211", expected, with_session=True
    )


@requires_assets
@pytest.mark.asyncio
async def test_minfo_alias_lists_entry_ids(app: App, db, songs, monkeypatch):
    """别名查双谱曲（玩过）→ 不猜卡片主类型，列出 SD/DX 条目 id 交用户指定。

    「相信彩虹」场景（标准谱有分）：与「是什么歌」同格式同语义（对齐 Hoshino
    基准 info 的多 id 分支）。
    """
    from maimai_py import SongType, LevelIndex, PlayerSong

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.score import score_service

    sd_scores = [_score_extend(199, SongType.STANDARD, LevelIndex.EXPERT)]

    async def fake_minfo(song_key, binding_key, song_type=None, notify_slow=None):
        return PlayerSong(song_key, sd_scores)

    monkeypatch.setattr(score_service, "get_minfo", fake_minfo)
    await _assert_reply(
        app,
        score_query.minfo,
        "minfo 琪露诺",
        "找到3个谱面："
        "\n199：チルノのパーフェクトさんすう教室"
        "\n10199：チルノのパーフェクトさんすう教室"
        "\n100199：チルノのパーフェクトさんすう教室"
        "\n※ 请使用「minfo <ID>」查询指定谱面",
    )


@requires_assets
@pytest.mark.asyncio
async def test_minfo_unplayed_song_hints_not_id_list(app: App, db, songs, monkeypatch):
    """别名查双谱曲但**整曲未游玩** → 文本提示，而非 id 列表或全灰卡。"""
    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.score import score_service

    async def fake_minfo(song_key, binding_key, song_type=None, notify_slow=None):
        return None

    monkeypatch.setattr(score_service, "get_minfo", fake_minfo)
    await _assert_reply(app, score_query.minfo, "minfo 琪露诺", "尚未游玩过该曲目")


@requires_assets
@pytest.mark.asyncio
async def test_minfo_unplayed_chart_type_hints(app: App, db, songs, monkeypatch):
    """查**没打过的谱面类型**（dx 前缀 / DX id）→ 文本提示，不画全「未游玩」空卡。

    双谱曲标准谱有分而 DX 谱没分时，按类型收窄的「未游玩」判定在 core
    （``get_minfo`` 的 ``song_type``）；此处同时断言 handler 传对了类型。
    """
    from maimai_py import SongType

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.score import score_service

    seen: list = []

    async def fake_minfo(song_key, binding_key, song_type=None, notify_slow=None):
        seen.append(song_type)
        return None  # 该类型无成绩

    monkeypatch.setattr(score_service, "get_minfo", fake_minfo)
    await _assert_reply(app, score_query.minfo, "minfo dx琪露诺", "尚未游玩过该曲目")
    await _assert_reply(app, score_query.minfo, "minfo 10199", "尚未游玩过该曲目")
    # 单条目/数字 id 均按主类型收窄；双条目（名称无前缀）不指定类型
    assert seen == [SongType.DX, SongType.DX]


@requires_assets
@pytest.mark.asyncio
async def test_minfo_entry_prefix_pins_card_type(app: App, db, songs, monkeypatch):
    """minfo 带谱面前缀（dx/标）时条目收敛到该类型 → 直接出该类型成绩卡。"""
    import base64

    from maimai_py import SongType, LevelIndex, PlayerSong
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.constants import DEFAULT_THEME
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import info as info_render
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(binding, "tester")
    song = await song_service.by_id(199)
    assert song is not None
    dx_scores = [_score_extend(199, SongType.DX, LevelIndex.MASTER)]

    async def fake_minfo(song_key, binding_key, song_type=None, notify_slow=None):
        assert song_type == SongType.DX  # dx 前缀须把类型收敛到 DX
        return PlayerSong(song, dx_scores)

    monkeypatch.setattr(score_service, "get_minfo", fake_minfo)
    expected_png = info_render.song_play_data(
        song,
        dx_scores,
        service=binding.service,
        theme=binding.theme or DEFAULT_THEME,
        prefer_type=SongType.DX,
    )
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.image(f"base64://{base64.b64encode(expected_png).decode()}"),
        ]
    )
    await _send_image_reply(app, score_query.minfo, "minfo dx琪露诺", expected)


@requires_assets
@pytest.mark.parametrize(
    ("key", "type_name", "level_index"),
    [("199", "STANDARD", "EXPERT"), ("10199", "DX", "MASTER")],
)
@pytest.mark.asyncio
async def test_minfo_digit_id_pins_card_type(
    app: App, db, songs, monkeypatch, key, type_name, level_index
):
    """数字 id 按其形状定卡片主类型：根 id → SD 卡，+10000 → DX 卡。"""
    import base64

    from maimai_py import SongType, LevelIndex, PlayerSong
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.constants import DEFAULT_THEME
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import info as info_render
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(binding, "tester")
    song = await song_service.by_id(199)
    assert song is not None
    expected_type = SongType[type_name]
    scores = [_score_extend(199, expected_type, LevelIndex[level_index])]

    async def fake_minfo(song_key, binding_key, queried_type=None, notify_slow=None):
        assert queried_type is expected_type  # id 形状推断的类型须原样传入 core
        return PlayerSong(song, scores)

    monkeypatch.setattr(score_service, "get_minfo", fake_minfo)
    expected_png = info_render.song_play_data(
        song,
        scores,
        service=binding.service,
        theme=binding.theme or DEFAULT_THEME,
        prefer_type=expected_type,
    )
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.image(f"base64://{base64.b64encode(expected_png).decode()}"),
        ]
    )
    await _send_image_reply(app, score_query.minfo, f"minfo {key}", expected)


_B50_PAYLOAD = {
    "username": "someone",
    "rating": 350,
    "nickname": "昵称酱",
    "plate": "彩将",
    "additional_rating": 1,
    "charts": {
        "sd": [],
        "dx": [
            {
                "song_id": 10199,
                "level": "13",
                "level_index": 3,
                "achievements": 100.5,
                "fc": "ap",
                "fs": "fsd",
                "dxScore": 2000,
                "rate": "sssp",
                "ra": 350,
            }
        ],
    },
}


@requires_assets
@pytest.mark.asyncio
async def test_b50_at_unbound_target_requires_oauth(app: App, db, songs):
    """b50 @未绑定目标：不再按 QQ 临时公开查询，引导目标先完成 OAuth。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.plugins import score_query

    event = fake_group_message_event_v11(
        message=Message([MessageSegment.text("b50 "), MessageSegment.at(99999999)]),
        user_id=12345678,
    )
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.text(
                " 对方尚未绑定查分器，无法代查"
                "（水鱼可使用「b50 <水鱼用户名>」公开代查）"
            ),
        ]
    )
    async with app.test_matcher(score_query.b50) as ctx:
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
            result={"user_id": 12345678, "role": "member", "card": "", "nickname": "t"},
        )
        ctx.should_call_send(event, expected, result=None, bot=bot)
        ctx.should_finished()


@requires_assets
@pytest.mark.asyncio
async def test_b50_at_bound_username_target(app: App, db, songs, monkeypatch):
    """b50 @已授权目标：资料公开键优先用户名，成绩走 OAuth Bearer。"""
    import json
    import base64

    import respx
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.constants import DEFAULT_THEME
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.utils import player_display_name
    from nonebot_plugin_awmc_helper.core.client import divingfish_provider
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.render.best50 import best50_bytes
    from nonebot_plugin_awmc_helper.core.ext.divingfish import RECORDS_URL

    monkeypatch.setattr(plugin_config, "awmc_divingfish_oauth_client_id", "cid")
    monkeypatch.setattr(plugin_config, "awmc_divingfish_oauth_client_secret", "sec")
    monkeypatch.setattr(divingfish_provider, "client_id", "cid", raising=False)
    monkeypatch.setattr(divingfish_provider, "client_secret", "sec", raising=False)
    binding = await binding_service.ensure("OneBot V11", "99999999")
    await seed_divingfish_oauth(binding, "fishuser")

    with respx.mock(assert_all_called=False) as m:
        route = m.post(f"{BASE_DF}/query/player").respond(json=_B50_PAYLOAD)
        token_route = m.post("https://auth.diving-fish.com/oauth/token").respond(
            json={"access_token": "at-b50", "expires_in": 300}
        )
        records_route = m.get(RECORDS_URL).respond(
            json={"records": _B50_PAYLOAD["charts"]["dx"]}
        )
        player, bests = await asyncio.gather(
            score_service.get_player(binding), score_service.get_b50(binding)
        )
        expected_png = await best50_bytes(
            player_display_name(player),
            bests.rating,
            bests.rating_b35,
            bests.rating_b15,
            bests.scores_b35,
            bests.scores_b15,
            player=player,
            qqid=99999999,
            service="divingfish",
            theme=binding.theme or DEFAULT_THEME,
        )
        assert token_route.called
        assert records_route.called
        for call in route.calls:
            body = json.loads(call.request.content)
            assert body.get("username") == "fishuser"
            assert "qq" not in body  # 用户名优先，不带聊天 QQ

        event = fake_group_message_event_v11(
            message=Message([MessageSegment.text("b50 "), MessageSegment.at(99999999)]),
            user_id=12345678,
        )
        expected = Message(
            [
                MessageSegment.at(12345678),
                MessageSegment.image(
                    f"base64://{base64.b64encode(expected_png).decode()}"
                ),
            ]
        )
        async with app.test_matcher(score_query.b50) as ctx:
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
            ctx.should_call_send(event, expected, result=None, bot=bot)
            ctx.should_finished()


@pytest.mark.asyncio
async def test_minfo_at_target_uses_target_binding(app: App, db, songs, monkeypatch):
    """minfo 199 @某人：曲目键不混入 at 段（CQ 码污染回归），成绩按目标绑定查询。"""
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    target = await binding_service.ensure("OneBot V11", "99999999")
    await seed_divingfish_oauth(target, "fishuser")

    captured: dict = {}

    async def fake_minfo(song, binding, song_type=None, notify_slow=None):
        captured["platform"] = binding.platform
        captured["user_id"] = binding.user_id
        return None  # 未游玩 → 提示文案

    monkeypatch.setattr(score_service, "get_minfo", fake_minfo)

    event = fake_group_message_event_v11(
        message=Message(
            [MessageSegment.text("minfo 199 "), MessageSegment.at(99999999)]
        ),
        user_id=12345678,
    )
    import nonebot
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    async with app.test_matcher(score_query.minfo) as ctx:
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
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(12345678),
                    MessageSegment.text(" 尚未游玩过该曲目"),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()
    assert captured["platform"] == "OneBot V11"
    assert captured["user_id"] == "99999999"  # 代查目标而非发送者


# ---------------------------------------------------------------------------
# ginfo 数字入口（L-7）：6 位宴谱 diff_id 不再渲染宿主曲统计卡；
# 数字入口接 core 解析获得日服兜底
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ginfo_utage_id_no_stats(app: App, db):
    """ginfo 6 位宴谱 diff_id → 「宴谱没有游玩统计」而非宿主曲统计卡。

    修复前 by_id 对 6 位 id 取模命中同号普通曲，渲染出与提示语矛盾的
    宿主曲统计卡（L-7）。
    """
    from mocks import make_song, make_utage, seed_service

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.core.songs import song_service

    host = make_song(199, "チルノのパーフェクトさんすう教室", utage=[make_utage()])
    await seed_service(song_service, [host])
    await _assert_reply(
        app, score_query.ginfo, "ginfo 100199", "宴谱没有游玩统计", with_session=True
    )


@requires_assets
@pytest.mark.asyncio
async def test_ginfo_jp_only_numeric_fallback(app: App, db, songs, monkeypatch):
    """ginfo 数字入口接 core 解析：JP-only 曲不再「未找到」，出日服曲统计卡。

    ``songs`` 夹具必带：resolve_raw_chart 走 by_id 先查 CN 视图，
    未种子化会卡死在 ensure_loaded 的 _ready Event 上。
    """
    import base64

    from mocks import make_diff, make_song
    from maimai_py import FCType, RateType, SongType, LevelIndex
    from maimai_py.models import CurveObject
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.constants import DEFAULT_THEME
    from nonebot_plugin_awmc_helper.core.render import stats as stats_render
    from nonebot_plugin_awmc_helper.core.render import nb_chart
    from nonebot_plugin_awmc_helper.plugins.score_query.render import _ginfo_image

    curve = CurveObject(
        sample_size=12345,
        fit_level_value=13.8,
        avg_achievements=98.76,
        stdev_achievements=2.34,
        avg_dx_score=2555.0,
        rate_sample_size={RateType.SSS: 100, RateType.SSP: 50},
        fc_sample_size={FCType.FC: 80, FCType.AP: 20},
    )
    jp_song = make_song(
        1634,
        "[協]青春コンプレックス",
        version=24000,
        diffs=[
            make_diff(
                type=SongType.DX,
                level_index=LevelIndex.MASTER,
                level="13",
                level_value=13.2,
                curve=curve,
            )
        ],
    )

    async def fake_jp_map():
        return {1634: jp_song}

    from nonebot_plugin_awmc_helper.core.songs import song_service

    monkeypatch.setattr(song_service, "_jp_songs_map", fake_jp_map)

    diff = jp_song.get_difficulty(SongType.DX, LevelIndex.MASTER)
    assert diff is not None
    assert diff.curve is not None
    card = nb_chart.song_chart_info(jp_song, False, False, [], DEFAULT_THEME, None)
    expected_png = _ginfo_image(card, stats_render.song_global_data(jp_song, diff))
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.image(f"base64://{base64.b64encode(expected_png).decode()}"),
        ]
    )
    await _send_image_reply(
        app, score_query.ginfo, "ginfo 1634", expected, with_session=True
    )


# ------------------------------------------------------------- 条件50（combo50）

import re as _re


def test_combo_regex_captures():
    """at_tolerant 包装不改变捕获组：尾缀前为条件串、末尾 50 为尾缀。"""
    from nonebot_plugin_awmc_helper.core.binding import at_tolerant

    pat = _re.compile(at_tolerant(r"^(.+?)(40|50)$"))
    assert pat.match("东方50").groups() == ("东方", "50")
    # 「b50」「1350」同形状命中松匹配——分别被 priority 1 的 b50 命令与
    # 解析静默兜住（正则层只保证捕获正确，不保证最终响应）
    assert pat.match("b50").groups() == ("b", "50")
    assert pat.match("1350").groups() == ("13", "50")
    # P3：40 尾缀。「b40」的 b 留在条件串由 tokenizer 跳过吸收——nb40=牛逼、
    # dx2024b40=回到过去，零歧义（b 不进尾缀正则，避免 nb40 被拆成 n+b40）
    assert pat.match("dx2024b40").groups() == ("dx2024b", "40")
    assert pat.match("nb40").groups() == ("nb", "40")
    assert pat.match("祝将b40").groups() == ("祝将b", "40")
    assert pat.match("b40").groups() == ("b", "40")
    assert pat.match("超b40").groups() == ("超b", "40")
    # 裸「40」/「50」不满足 ≥1 字符条件串 → matcher 层不触发
    assert pat.match("40") is None
    assert pat.match("50") is None


def test_combo50_priority_below_all_existing():
    """combo50 注册优先级必须低于全部既有指令（b50/完成表等先命中即 block）。"""
    from nonebot_plugin_awmc_helper.plugins.score_query import matchers as sq

    assert sq.combo50.priority == 5
    assert sq.combo50.priority > sq.b50.priority
    assert sq.combo50.priority > sq.ap50.priority
    assert sq.combo50.block is True


def test_combo50_help_declared():
    """帮助声明：capability=SCORES_ALL（水鱼/落雪/NET 均支持全量成绩）。"""
    from nonebot_plugin_awmc_helper.core.help import help_registry
    from nonebot_plugin_awmc_helper.plugins.score_query import matchers as sq

    spec = help_registry.spec_of(sq.combo50)
    assert spec is not None
    assert spec.capability == "scores_all"
    assert spec.name == "条件50"


# ------------------------------------------------- b40（无条件全量旧系数卡）


def test_b40_command_registered():
    """裸 b40 独立指令（karenbot-combo-notes §13.2「未做」项补齐）：priority 1
    先于 combo50 松匹配（松匹配下裸「b40」零条件静默）；nb40/dx2024b40 等
    带条件的组合不以 b40 开头，不冲突。"""
    from nonebot_plugin_awmc_helper.core.help import help_registry
    from nonebot_plugin_awmc_helper.plugins.score_query import matchers as sq

    assert sq.b40.priority < sq.combo50.priority
    assert sq.b40.block is True
    spec = help_registry.spec_of(sq.b40)
    assert spec is not None
    assert spec.name == "b40"
    assert spec.capability == "scores_all"


@pytest.mark.asyncio
async def test_render_combo_b40_trophy_and_rating(monkeypatch):
    """b40 称号固定「底分: X + 段位分: 2100」、头部 rating = 底分 + 2100
    （旧口径 rating = 底分 + 段位 Rating；查分器不下发段位，按最高 2100 定值，
    2026-10-02）。分区小计保持底分口径。"""
    from types import SimpleNamespace

    from maimai_py import PlayerBests

    from nonebot_plugin_awmc_helper.core.combo import (
        B40_DAN_SCORE,
        OutputKind,
        ComboResult,
    )
    from nonebot_plugin_awmc_helper.core.store import UserBinding
    from nonebot_plugin_awmc_helper.core.render import best50 as b50mod
    from nonebot_plugin_awmc_helper.plugins.score_query import matchers as sq

    bests = PlayerBests(
        rating=5000,
        rating_b35=4000,
        rating_b15=1000,
        scores_b35=[],
        scores_b15=[],
    )
    binding = UserBinding(platform="OneBot V11", user_id="1", service="divingfish")
    captured: dict = {}

    async def fake_bytes(_name, head_rating, b35, b15, _s35, _s15, **kwargs):
        captured["head_rating"] = head_rating
        captured["rating_b35"] = b35
        captured["rating_b15"] = b15
        captured.update(kwargs)
        return b"png"

    async def fake_player(_binding):
        return SimpleNamespace(name="tester")

    monkeypatch.setattr(b50mod, "best50_bytes", fake_bytes)
    monkeypatch.setattr(sq.score_service, "get_player", fake_player)

    for title, expected_label in (
        ("辉40", "辉40·底分: 5000 + 段位分: 2100"),
        ("", "底分: 5000 + 段位分: 2100"),
    ):
        result = ComboResult(
            title=title, bests=bests, flat=False, total_ra=5000, scores=[]
        )
        await sq._render_combo(result, binding, OutputKind.B40)
        assert captured["head_rating"] == 5000 + B40_DAN_SCORE
        assert captured["trophy_name"] == expected_label
        assert captured["force_trophy_name"] is True
        assert captured["rating_b35"] == 4000  # 分区小计保持底分口径
        assert captured["rating_b15"] == 1000
        assert captured["layout"] == "b40"  # 收窄版式（行距 125/b15 起 941）


# --------------------------------------- max50/b40max（理论最大曲库上界卡）


def test_max_commands_registered():
    """priority 1（on_command 缺省）先于 combo50 松匹配（max50/max40 否则会被
    当作条件串「max」吸收；Trie 最长前缀使 b50max 不被 b50 截胡）；帮助
    capability 空 = 与查分数据源无关（纯曲库卡，不取成绩）。"""
    from nonebot_plugin_awmc_helper.core.help import help_registry
    from nonebot_plugin_awmc_helper.plugins.score_query import matchers as sq

    for matcher in (sq.b50max, sq.b40max):
        assert matcher.priority < sq.combo50.priority
        assert matcher.block is True
    spec = help_registry.spec_of(sq.b50max)
    assert spec is not None
    assert spec.name == "b50max"
    assert "max50" in spec.aliases
    assert "b50maxscore" in spec.aliases
    assert spec.capability == ""
    spec40 = help_registry.spec_of(sq.b40max)
    assert spec40 is not None
    assert spec40.name == "b40max"
    assert "max40" in spec40.aliases


def _patch_max_render(monkeypatch, captured: dict) -> None:
    """max 卡渲染替身：捕获 best50_bytes 实参 + 封面预取置空（零网络）。"""
    from nonebot_plugin_awmc_helper.core.render import best50 as b50mod

    async def fake_bytes(_name, head_rating, b35, b15, _s35, _s15, **kwargs):
        captured["name"] = _name
        captured["head_rating"] = head_rating
        captured["rating_b35"] = b35
        captured["rating_b15"] = b15
        captured.update(kwargs)
        return b"png"

    async def no_prefetch(_scores):
        return None

    monkeypatch.setattr(b50mod, "best50_bytes", fake_bytes)
    monkeypatch.setattr(b50mod, "prefetch_score_covers", no_prefetch)


async def _assert_max_image_reply(app: App, matcher, text: str):
    """max 卡图片回复断言（未绑定即出图 = 通用卡不要求绑定）。"""
    import base64

    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    event = fake_group_message_event_v11(message=text)
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.image(f"base64://{base64.b64encode(b'png').decode()}"),
        ]
    )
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
        ctx.should_call_send(event, expected, result=None, bot=bot)
        ctx.should_finished()


@pytest.mark.asyncio
async def test_max50_card_params(app: App, db, songs, monkeypatch):
    """b50max 出图参数：通用卡头部（player 缺省链）、b50 版式、称号条缺省
    「B35: X + B15: Y = Z」（彩虹条）；nonebug 假 bot self_id="test" 非数字
    → 不传 qqid（头像落渲染层默认素材，测试零网络）。"""
    from nonebot_plugin_awmc_helper.constants import DEFAULT_THEME
    from nonebot_plugin_awmc_helper.plugins.score_query import matchers as sq

    captured: dict = {}
    _patch_max_render(monkeypatch, captured)
    await _assert_max_image_reply(app, sq.b50max, "b50max")
    assert captured["name"] == "理论最大B50"
    assert captured["layout"] == "b50"
    assert captured["trophy_name"] is None
    assert captured["force_trophy_name"] is False
    assert captured["qqid"] is None
    assert captured["theme"] is DEFAULT_THEME
    # 头部 rating 位 = 理论合计（曲库行 RA 之和）
    assert captured["head_rating"] == captured["rating_b35"] + captured["rating_b15"]


@pytest.mark.asyncio
async def test_b40max_card_params(app: App, db, songs, monkeypatch):
    """b40max 出图参数：b40 收窄版式、称号条「底分 + 段位分 2100」、
    头部 rating = 底分 + 2100（与裸 b40 的 _render_combo B40 分支同口径）。"""
    from nonebot_plugin_awmc_helper.core.combo import B40_DAN_SCORE
    from nonebot_plugin_awmc_helper.plugins.score_query import matchers as sq

    captured: dict = {}
    _patch_max_render(monkeypatch, captured)
    await _assert_max_image_reply(app, sq.b40max, "b40max")
    assert captured["name"] == "理论最大B40"
    assert captured["layout"] == "b40"
    base_ra = captured["rating_b35"] + captured["rating_b15"]
    assert captured["trophy_name"] == f"底分: {base_ra} + 段位分: {B40_DAN_SCORE}"
    assert captured["force_trophy_name"] is True
    assert captured["head_rating"] == base_ra + B40_DAN_SCORE


@pytest.mark.asyncio
async def test_max50_card_follows_binding_theme(app: App, db, songs, monkeypatch):
    """理论最大卡不取成绩，但有绑定时仍按用户主题出图。"""
    from nonebot_plugin_awmc_helper.constants import THEME_PRISM_PLUS
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.score_query import matchers as sq

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await binding_service.set_theme(binding, THEME_PRISM_PLUS)
    captured: dict = {}
    _patch_max_render(monkeypatch, captured)
    await _assert_max_image_reply(app, sq.b50max, "b50max")
    assert captured["theme"] == THEME_PRISM_PLUS


@pytest.mark.asyncio
async def test_max50_alias_routing(app: App, db, songs, monkeypatch):
    """别名路由：max50/B50MAX/b50maxscore 都命中 b50max matcher——能跑通
    CommandRule 即证明 Trie 最长前缀生效（不被 b50 截胡）。"""
    from nonebot_plugin_awmc_helper.plugins.score_query import matchers as sq

    captured: dict = {}
    _patch_max_render(monkeypatch, captured)
    for text in ("max50", "MAX50", "B50MAX", "b50maxscore"):
        await _assert_max_image_reply(app, sq.b50max, text)


@pytest.mark.asyncio
async def test_max50_bot_avatar_qqid(app: App, db, songs, monkeypatch):
    """bot self_id 为数字（QQ 适配器）→ qqid 传 bot 号（头像取 bot 头像）。"""
    import base64

    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core.render import best50 as b50mod
    from nonebot_plugin_awmc_helper.plugins.score_query import matchers as sq

    captured: dict = {}
    _patch_max_render(monkeypatch, captured)

    async def fake_qq_avatar(_qqid):
        return None  # 头像素材链替身：只验证 qqid 传递，不真取图

    monkeypatch.setattr(b50mod, "_qq_avatar", fake_qq_avatar)
    event = fake_group_message_event_v11(message="b50max")
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.image(f"base64://{base64.b64encode(b'png').decode()}"),
        ]
    )
    async with app.test_matcher(sq.b50max) as ctx:
        bot = ctx.create_bot(
            base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter), self_id="12345"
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
        ctx.should_call_send(event, expected, result=None, bot=bot)
        ctx.should_finished()
    assert captured["qqid"] == 12345


@requires_assets
@pytest.mark.asyncio
async def test_max50_generic_card_renders(app: App, db, songs, monkeypatch):
    """未绑定 b50max 全链路出图：期望图与 handler 同路径渲染（max_bests(None)
    + 同参 best50_bytes）逐字节一致——未绑定不终止、CN 视图、无身份头部。"""
    import base64

    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.constants import DEFAULT_THEME
    from nonebot_plugin_awmc_helper.core.maxbest import max_bests
    from nonebot_plugin_awmc_helper.core.render.best50 import best50_bytes
    from nonebot_plugin_awmc_helper.plugins.score_query import matchers as sq

    async def no_prefetch(_scores):
        return None

    monkeypatch.setattr(
        "nonebot_plugin_awmc_helper.core.render.best50.prefetch_score_covers",
        no_prefetch,
    )
    # 期望渲染与 handler 同参（nonebug 假 bot self_id="test" 非数字 → qqid=None）
    bests = await max_bests(None)
    expected_png = await best50_bytes(
        "理论最大B50",
        bests.rating,
        bests.rating_b35,
        bests.rating_b15,
        bests.scores_b35,
        bests.scores_b15,
        qqid=None,
        theme=DEFAULT_THEME,
    )
    event = fake_group_message_event_v11(message="b50max")
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.image(f"base64://{base64.b64encode(expected_png).decode()}"),
        ]
    )
    async with app.test_matcher(sq.b50max) as ctx:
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
        ctx.should_call_send(event, expected, result=None, bot=bot)
        ctx.should_finished()


# ------------------------------------------------- star50（DX 分数☆自制 rating）


def test_star50_commands_registered():
    """star50 系指令：priority 1 压住 combo50 松匹配（block）；帮助声明
    capability=SCORES_ALL（水鱼/落雪/NET 均支持全量成绩）。"""
    from nonebot_plugin_awmc_helper.core.help import help_registry
    from nonebot_plugin_awmc_helper.plugins.score_query import matchers as sq

    for cmd in (sq.star5_cmd, sq.star6_cmd, sq.star7_cmd):
        assert cmd.priority < sq.combo50.priority
        assert cmd.block is True
    spec = help_registry.spec_of(sq.star5_cmd)
    assert spec is not None
    assert spec.capability == "scores_all"
    assert spec.name == "star50"
    assert help_registry.spec_of(sq.star6_cmd).name == "6star50"
    assert help_registry.spec_of(sq.star7_cmd).name == "7star50"


@requires_assets
@pytest.mark.asyncio
async def test_star50_help_image(app: App, db):
    """star50 帮助 → 主题说明图（不触成绩链，未绑定也可看）。"""
    import base64

    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.constants import DEFAULT_THEME
    from nonebot_plugin_awmc_helper.core.render.star_rate import star50_help

    expected_png = star50_help(DEFAULT_THEME)
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.image(f"base64://{base64.b64encode(expected_png).decode()}"),
        ]
    )
    await _send_image_reply(app, score_query.star5_cmd, "star50 帮助", expected)


@requires_assets
@pytest.mark.asyncio
async def test_star50_query_rendered(app: App, db, songs, monkeypatch):
    """star50 查询：全量成绩 mock → 三档计算 → flat 卡出图（期望图与真实
    渲染同源同参）。6/7★ 合成仅在 star50 卡生效，行 dx_star 0-7 刻度。"""
    import base64

    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.core import star_rate
    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.constants import DEFAULT_THEME
    from nonebot_plugin_awmc_helper.core.score import score_service
    from nonebot_plugin_awmc_helper.core.songs import song_service

    # 行 id 取自种子规范表（handler 按视图 id 集过滤，期望渲染须同参）
    view_ids = {s.id for s in await song_service.get_all()}
    seed_ids = sorted(view_ids)[:3]

    def _score(i, dx):
        from mocks import make_score

        return make_score(seed_ids[i], dx_score=dx, dx_max=3000, level_value=13.5)

    rows = [_score(0, 3000), _score(1, 2970), _score(2, 2500)]  # ☆7 / ☆6.x / ☆4.x
    with monkeypatch.context() as m:
        m.setattr(
            score_service,
            "get_scores_all",
            _scores_all(rows),
        )
        m.setattr(
            score_service,
            "get_player",
            _player_none,
        )
        m.setattr(score_service, "notify_fetch_if_needed", _noop)
        expected_png = await star_rate.star50_card(
            rows,
            5,
            player_name="PLAYER",
            player=None,
            qqid=12345678,
            service="divingfish",
            theme=DEFAULT_THEME,
            view_ids=view_ids,
        )
        expected = Message(
            [
                MessageSegment.at(12345678),
                MessageSegment.image(
                    f"base64://{base64.b64encode(expected_png).decode()}"
                ),
            ]
        )
        await _send_image_reply(app, score_query.star5_cmd, "star50", expected)


def _scores_all(rows):
    async def _fake(binding, notify_slow=None):
        from types import SimpleNamespace

        return SimpleNamespace(scores=rows)

    return _fake


async def _player_none(binding, notify_slow=None):
    return None


async def _noop(binding):
    return None


# --------------------------------------------- star50 rk（2fRATE 排行榜查询）


def _rank_raw(idx, *, full, has_top50=True, cap6=None, cap5=None):
    """最小榜单条目（v3 + magical，rk 分支用）。"""
    return {
        "id": f"rkid{idx}",
        "name": f"rk{idx}",
        "icon": None,
        "anonymous": False,
        "rateFull": full,
        "rateCap6": cap6,
        "rateCap5": cap5,
        "hasTop50": has_top50,
        "updatedAt": "2026-12-06T00:00:00Z",
        "formulaVersion": "v3",
        "constVersion": "magical",
    }


def _rank_frame():
    """单人两行帧（标题与 patched 索引键对齐，解析 seed id）。"""
    return [
        {
            "name": "カゲロウデイズ",
            "kind": "ST",
            "diff": "Re:MASTER",
            "level": "14",
            "const": 14.1,
            "estimated": False,
            "score": 2628,
            "max": 2628,
            "star": 7,
            "value": 14.017,
            "rare": 0,
        },
        {
            "name": "ViRTUS",
            "kind": "DX",
            "diff": "MASTER",
            "level": "14+",
            "const": 14.6,
            "estimated": False,
            "score": 3187,
            "max": 3189,
            "star": 6.9,
            "value": 13.749,
            "rare": 0.15,
        },
    ]


def _rank_patches(m, entries, frame):
    """rk 分支外网/库全 mock：榜单、帧、头像、JP 视图索引（seed id 1/2）。"""
    from nonebot_plugin_awmc_helper.core import star_rate
    from nonebot_plugin_awmc_helper.core.ext import two_frate

    async def _entries():
        from nonebot_plugin_awmc_helper.core.ext.two_frate import _entries as parse

        return parse(entries)

    async def _top50(pid):
        return {"full": frame, "cap6": [], "cap5": []}

    async def _icon(name):
        return None

    async def _index():
        return {
            ("カゲロウデイズ", "sd", 4): [(1, 14.1)],
            ("ViRTUS", "dx", 3): [(2, 14.6)],
        }

    m.setattr(two_frate, "fetch_ranking_list", _entries)
    m.setattr(two_frate, "fetch_player_top50", _top50)
    m.setattr(two_frate, "fetch_player_icon", _icon)
    m.setattr(star_rate, "_rank_chart_index", _index)


@requires_assets
@pytest.mark.asyncio
async def test_rank_query_rendered(app: App, db, monkeypatch):
    """7star50 rk1：榜单视图 → 单人帧 → 排行榜卡（图前固定口径说明文本）。

    期望图与真实渲染同源同参（rank50_card 同参调用，索引/头像全 mock）。"""
    import base64

    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.core import star_rate
    from nonebot_plugin_awmc_helper.plugins import score_query
    from nonebot_plugin_awmc_helper.constants import DEFAULT_THEME

    entries = [_rank_raw(1, full=13.324, cap6=12.288, cap5=11.037)]
    frame = _rank_frame()
    with monkeypatch.context() as m:
        _rank_patches(m, entries, frame)
        from nonebot_plugin_awmc_helper.core.ext.two_frate import (
            _entries as parse_entries,
        )

        entry = star_rate.board_of(parse_entries(entries), 7).entries[0]
        expected_png = await star_rate.rank50_card(
            entry, frame, 7, 1, theme=DEFAULT_THEME
        )
        expected = Message(
            [
                MessageSegment.at(12345678),
                MessageSegment.text(" 图内达成率为非官方达成率（DX 分比例计算）\n"),
                MessageSegment.image(
                    f"base64://{base64.b64encode(expected_png).decode()}"
                ),
            ]
        )
        await _send_image_reply(app, score_query.star7_cmd, "7star50 rk1", expected)


@pytest.mark.asyncio
async def test_rank_query_unpublished_summary(app: App, db, monkeypatch):
    """rk 命中未公开 b50 玩家：文本摘要（位次/段位/三档 rate），无图。"""
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.plugins import score_query

    entries = [_rank_raw(1, full=13.324, cap6=12.288, cap5=11.037, has_top50=False)]
    with monkeypatch.context() as m:
        _rank_patches(m, entries, [])
        expected = Message(
            [
                MessageSegment.at(12345678),
                MessageSegment.text(
                    " 「rk1」☆7まで 榜第 1 位（LEGEND）\n"
                    "rating：☆7まで 13.32 ／ ☆6まで 12.29 ／ ☆5まで 11.04\n"
                    "该玩家未公开 b50（自行登记快照，非实时）"
                ),
            ]
        )
        await _send_image_reply(app, score_query.star7_cmd, "7star50 rk1", expected)


@pytest.mark.asyncio
async def test_rank_query_tie_skipped(app: App, db, monkeypatch):
    """同分并列跳号：rk2 命中并列组（同位次）→ 提示并列不存在。"""
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.plugins import score_query

    entries = [_rank_raw(1, full=12.0), _rank_raw(2, full=12.0)]
    with monkeypatch.context() as m:
        _rank_patches(m, entries, [])
        expected = Message(
            [
                MessageSegment.at(12345678),
                MessageSegment.text(" 第 2 位因并列不存在（同分并列第 1 位）"),
            ]
        )
        await _send_image_reply(app, score_query.star7_cmd, "7star50 rk2", expected)


@pytest.mark.asyncio
async def test_rank_query_out_of_range_and_zero(app: App, db, monkeypatch):
    """越界与 rk0：人数提示 / 用法提示（公开数据，未绑定也可查）。"""
    from nonebot.adapters.onebot.v11 import Message, MessageSegment

    from nonebot_plugin_awmc_helper.plugins import score_query

    entries = [_rank_raw(1, full=13.0)]
    with monkeypatch.context() as m:
        _rank_patches(m, entries, [])
        expected = Message(
            [
                MessageSegment.at(12345678),
                MessageSegment.text(" ☆7まで 榜当前共 1 人登记，无第 9 位"),
            ]
        )
        await _send_image_reply(app, score_query.star7_cmd, "7star50 rk9", expected)
        expected0 = Message(
            [
                MessageSegment.at(12345678),
                MessageSegment.text(" 位次从 1 起：如「7star50 rk1」查榜上第 1 名"),
            ]
        )
        await _send_image_reply(app, score_query.star7_cmd, "7star50 rk0", expected0)
