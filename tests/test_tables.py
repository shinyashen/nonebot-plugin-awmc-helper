"""awmc.tables 指令测试：`更新定数表` 刷新必须执行（finish 截断回归）、
牌子牌单校验（不存在的牌名拒答）、13定数表、牌子条件帮助。"""

import base64
from typing import ClassVar
from pathlib import Path

import pytest
from mocks import requires_assets, seed_divingfish_oauth
from nonebug import App
from maimai_py import SongType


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


@pytest.mark.asyncio
async def test_plate_invalid_kind_rejected(app: App):
    """真将不存在（素材包无此牌头，原版 Hoshino 亦硬编码拒答「真系没有真将哦」）。

    拒答文案由牌单派生：真代真实牌种只有 极/神/舞舞。
    """
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import (
        Bot,
        Message,
        MessageSegment,
    )
    from nonebot.adapters.onebot.v11 import (
        Adapter as OnebotV11Adapter,
    )

    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    event = fake_group_message_event_v11(message="真将进度")
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.text(" 没有找到「真将」牌子。真代牌为 真极/真神/真舞舞"),
        ]
    )
    # P2-b 收编：进度尾缀统一走条件化进度 matcher 的牌子身份回认
    async with app.test_matcher(plugin.progress_cmd) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        # UniSession 依赖注入触发群信息/成员信息拉取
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
async def test_update_rating_continues_after_progress(app: App, monkeypatch):
    import nonebot
    from fake import fake_private_message_event_v11
    from nonebot.adapters.onebot.v11 import (
        Bot,
        Message,
        MessageSegment,
    )
    from nonebot.adapters.onebot.v11 import (
        Adapter as OnebotV11Adapter,
    )

    from nonebot_plugin_awmc_helper.plugins import tables as plugin
    from nonebot_plugin_awmc_helper.core.render import table_template

    monkeypatch.setattr(nonebot.get_driver().config, "superusers", {"12345678"})

    async def fake_refresh(_service) -> tuple[int, list[str]]:
        return 5, []

    monkeypatch.setattr(table_template, "refresh_all_rating_tables", fake_refresh)

    event = fake_private_message_event_v11(message="更新定数表", user_id=12345678)
    async with app.test_matcher(plugin.update_rating) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        # 私聊：无 at，发送层去前导空格
        ctx.should_call_send(
            event,
            Message([MessageSegment.text("正在生成定数表底图，请稍候……")]),
            result=None,
            bot=bot,
        )
        ctx.should_call_send(
            event,
            Message([MessageSegment.text("定数表底图生成完成（5 谱面次）。")]),
            result=None,
            bot=bot,
        )
        ctx.should_finished()


@pytest.mark.asyncio
@requires_assets
async def test_ds_table_command(app: App, songs):
    import base64

    from nonebot_plugin_awmc_helper.plugins import tables
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(binding, "tester")

    # 与 handler 相同的调用路径 → 相同数据 → 相同渲染（NB 版式网格）；
    # 先清掉真实目录可能残留的预渲染底图，固定走实时生成分支（xdist 下
    # 期望图与 handler 渲染必须基于同一磁盘状态）
    (table_template.rating_table_dir() / "13.png").unlink(missing_ok=True)
    entries = []
    for song in await song_service.get_all():
        for d in song.get_difficulties():
            if d.type != SongType.UTAGE and d.level == "13":
                entries.append((song, d))
    png = await table_template.rating_table_text_bytes("13", entries)

    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    event = fake_group_message_event_v11(message="13定数表")
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.image(f"base64://{base64.b64encode(png).decode()}"),
        ]
    )
    async with app.test_matcher(tables.progress_cmd) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        # 统一 handler 带 SessionQueryBinding（定数表 @ 代查）：会话注入触
        # 发群信息/成员信息拉取（定数表无凭据语义，绑定解析成功即放行）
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


@pytest.mark.asyncio
async def test_plate_help(app: App):
    import base64

    from nonebot_plugin_awmc_helper.plugins import tables
    from nonebot_plugin_awmc_helper.constants import PLATE_KIND_ZH
    from nonebot_plugin_awmc_helper.core.render.tools import (
        text_to_image,
        image_to_bytes,
    )

    lines = ["牌子达成条件说明："]
    lines += [f"{kind}：{desc}" for kind, desc in PLATE_KIND_ZH.items()]
    lines.append("舞/霸：旧作（含 Re:MASTER 单列）全曲谱面")
    png = image_to_bytes(text_to_image("\n".join(lines)))

    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    event = fake_group_message_event_v11(message="牌子条件")
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.image(f"base64://{base64.b64encode(png).decode()}"),
        ]
    )
    async with app.test_matcher(tables.plate_help) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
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
        ctx.should_call_send(event, expected, result=None, bot=bot)
        ctx.should_finished()


@pytest.mark.asyncio
async def test_plate_traditional_alias_reachable(app: App, monkeypatch):
    """繁体/和制牌写法可达且入口归一（L-3）：暁将 → 晓将 正常走查库渲染。

    正则层扩 core.plates 别名字符识别，handler 归一后校验/查库/渲染全按
    简体口径（PLATE_CHARS 预渲染迭代不受扩容影响）。
    """
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import (
        Adapter as OnebotV11Adapter,
    )
    from nonebot_plugin_alconna.uniseg import UniMessage

    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    async def fake_get_plates(binding, plate, notify_slow=None):
        assert plate == "晓将"
        return ("sentinel",)

    async def fake_overview(binding, plates, version, kind, page):
        assert plates == ("sentinel",)
        assert (version, kind) == ("晓", "将")
        await UniMessage.text("进度 OK").finish(at_sender=True)

    monkeypatch.setattr(plugin.score_service, "get_plates", fake_get_plates)
    monkeypatch.setattr(plugin, "plate_progress_overview", fake_overview)

    event = fake_group_message_event_v11(message="暁将进度")
    expected = Message([MessageSegment.at(12345678), MessageSegment.text(" 进度 OK")])
    # P2-b 收编：进度尾缀统一走条件化进度 matcher 的牌子身份回认
    async with app.test_matcher(plugin.progress_cmd) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        # UniSession 依赖注入触发群信息/成员信息拉取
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


def test_plan_spp_removed():
    """「spp」计划档删除（L-32）：游戏无 S++ 档，原实现与 s 同阈值静默等同。"""
    from nonebot_plugin_awmc_helper.core import combo

    assert "spp" not in combo._PLAN_WORD


@pytest.mark.asyncio
async def test_score_table_at_target(app: App, db, songs, monkeypatch):
    """完成表 @代查（2026-09-30 扩展）：成绩按 at 目标绑定行拉取
    （resolve_query_binding 单源，目标只读不建行）。"""
    from types import SimpleNamespace

    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import sheet as sheet_mod
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    target = await binding_service.ensure("OneBot V11", "99999999")
    await seed_divingfish_oauth(target, "fishuser")

    captured = {}

    async def fake_scores_all(binding, notify_slow=None):
        captured["user_id"] = binding.user_id
        return SimpleNamespace(scores=[])

    async def fake_base_image(entries, level=None, *, use_file=True, theme="circle"):
        captured["level"] = level
        captured["use_file"] = use_file
        return "im-sentinel"

    def fake_cond(
        im,
        plan,
        scores,
        entries,
        *,
        header_text,
        header_prefix=None,
        theme=None,
        checker=None,
        by_level=None,
        suffix=None,
    ):
        captured["header"] = header_text
        captured["header_prefix"] = header_prefix
        captured["plan"] = plan
        captured["by_level"] = by_level
        return b"png"

    monkeypatch.setattr(plugin.score_service, "get_scores_all", fake_scores_all)
    monkeypatch.setattr(table_template, "rating_table_base_image", fake_base_image)
    monkeypatch.setattr(sheet_mod, "draw_rating_table_cond", fake_cond)

    event = fake_group_message_event_v11(
        message=Message(
            [MessageSegment.text("13fc完成表"), MessageSegment.at(99999999)]
        ),
        user_id=12345678,
    )
    async with app.test_matcher(plugin.progress_cmd) as ctx:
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
        ctx.should_call_send(
            event,
            Message(
                [MessageSegment.at(12345678), MessageSegment.image("base64://cG5n")]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()
    assert captured["user_id"] == "99999999"
    assert captured["level"] == "13"  # 单等级条件 → 文件底图优先
    # 表头拆段：单等级传等级串 + Level. 前缀（「Level. xx」整段日文字体口径，
    # 2026-10-01 QoL），表型说明由渲染层补
    assert captured["header"] == "13"
    assert captured["header_prefix"] == "Level."
    assert captured["by_level"] is False  # 单等级+判型混合 → 定数节盖章（防错位）


@pytest.mark.asyncio
async def test_plate_at_net_target_routes(app: App, db, songs, monkeypatch):
    """牌子 @日服 NET 目标（2026-10-04 起 NET 开放牌子）：随目标绑定路由，
    版本/牌种归一后进入完成表编排（口径转日服由 sheet 侧消费）。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter
    from nonebot_plugin_alconna.uniseg import UniMessage

    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    target = await binding_service.ensure("OneBot V11", "99999999")
    await binding_service.bind_net(target, sega_id="sid", password="pw")

    captured = {}

    async def fake_sheet(
        bot, session, binding, version, kind, page, *, preview=False, explicit=False
    ):
        captured["user_id"] = binding.user_id
        captured["vk"] = (version, kind, page)
        await UniMessage.text("完成表 OK").finish(at_sender=True)

    monkeypatch.setattr(plugin, "plate_completion_sheet", fake_sheet)

    event = fake_group_message_event_v11(
        message=Message(
            [MessageSegment.text("晓将完成表"), MessageSegment.at(99999999)]
        ),
        user_id=12345678,
    )
    async with app.test_matcher(plugin.progress_cmd) as ctx:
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
        ctx.should_call_send(
            event,
            Message([MessageSegment.at(12345678), MessageSegment.text(" 完成表 OK")]),
            result=None,
            bot=bot,
        )
        ctx.should_finished()
    assert captured["user_id"] == "99999999"
    assert captured["vk"] == ("晓", "将", 1)


@pytest.mark.asyncio
async def test_plate_cn_circle_roster_accepted(app: App, db, monkeypatch):
    """国服「舞萌DX2027」合并 CiRCLE / CiRCLE PLUS：丸/回均进入国服正式
    牌单，查询应进入正常进度链路而非日服领先预览。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import (
        Bot,
        Message,
        MessageSegment,
    )
    from nonebot.adapters.onebot.v11 import (
        Adapter as OnebotV11Adapter,
    )
    from nonebot_plugin_alconna.uniseg import UniMessage

    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    # 显式钉水鱼绑定：口径限制按绑定数据源收口（默认残留行不可依赖）
    binding = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(binding, "tester")

    async def fake_get_plates(b, plate, notify_slow=None):
        assert plate == "丸将"
        return ("sentinel",)

    async def fake_overview(binding, plates, version, kind, page):
        assert plates == ("sentinel",)
        assert (version, kind) == ("丸", "将")
        await UniMessage.text("进度 OK").finish(at_sender=True)

    monkeypatch.setattr(plugin.score_service, "get_plates", fake_get_plates)
    monkeypatch.setattr(plugin, "plate_progress_overview", fake_overview)

    event = fake_group_message_event_v11(message="丸将进度", user_id=12345678)
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.text(" 进度 OK"),
        ]
    )
    async with app.test_matcher(plugin.progress_cmd) as ctx:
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
async def test_plate_jp_roster_progress(app: App, db, monkeypatch):
    """日服数据源查 丸将进度（JP 牌单）：查库路由到门面 get_plates（NET
    侧本地判牌由 test_core_sources 覆盖）。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter
    from nonebot_plugin_alconna.uniseg import UniMessage

    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await binding_service.bind_net(binding, sega_id="sid", password="pw")

    async def fake_get_plates(b, plate, notify_slow=None):
        assert plate == "丸将"
        return ("sentinel",)

    async def fake_overview(binding, plates, version, kind, page):
        assert plates == ("sentinel",)
        assert (version, kind) == ("丸", "将")
        await UniMessage.text("进度 OK").finish(at_sender=True)

    monkeypatch.setattr(plugin.score_service, "get_plates", fake_get_plates)
    monkeypatch.setattr(plugin, "plate_progress_overview", fake_overview)

    event = fake_group_message_event_v11(message="丸将进度", user_id=12345678)
    expected = Message([MessageSegment.at(12345678), MessageSegment.text(" 进度 OK")])
    async with app.test_matcher(plugin.progress_cmd) as ctx:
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


@pytest.mark.asyncio
async def test_plate_completion_sheet_scope_split(app: App, db, songs, monkeypatch):
    """完成表口径分流（2026-10-04）：日服绑定 → JP 视图曲集 + JP 区间
    （丸 将命中样例库 CiRCLE 段谱面）；国服绑定维持 CN 视图与 CN 区间。"""
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.constants import THEME_CIRCLE, THEME_PRISM_PLUS
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import sheet

    class _Sentinel(Exception):
        pass

    calls = {}
    real_get_all = song_service.get_all

    async def fake_jp_all():
        calls["view"] = "jp"
        return await real_get_all()

    async def fake_cn_all():
        calls["view"] = "cn"
        return await real_get_all()

    async def fake_draw(
        version, kind, scores, entries, *, page, song_service, jp=False, **kwargs
    ):
        calls["draw"] = (version, kind, len(entries), jp)
        calls["theme"] = kwargs.get("theme")
        raise _Sentinel

    async def fake_scores(b, notify_slow=None):
        return SimpleNamespace(scores=[])

    monkeypatch.setattr(song_service, "jp_all", fake_jp_all)
    monkeypatch.setattr(song_service, "get_all", fake_cn_all)
    monkeypatch.setattr(table_template, "draw_plate_table_with_fallback", fake_draw)
    monkeypatch.setattr(sheet.score_service, "get_scores_all", fake_scores)

    jp_binding = await binding_service.ensure("OneBot V11", "12345678")
    await binding_service.bind_net(jp_binding, sega_id="sid", password="pw")
    await binding_service.set_theme(jp_binding, THEME_PRISM_PLUS)
    with pytest.raises(_Sentinel):
        await sheet.plate_completion_sheet(None, None, jp_binding, "丸", "将", 1)
    assert calls["view"] == "jp"
    assert calls["theme"] == THEME_PRISM_PLUS
    version, kind, n_entries, jp = calls["draw"]
    assert (version, kind, jp) == ("丸", "将", True)
    assert n_entries > 0  # 样例库 CiRCLE 段（version=26000）谱面进入丸范围

    calls.clear()
    cn_binding = await binding_service.ensure("OneBot V11", "12345679")
    await seed_divingfish_oauth(cn_binding, "tester")
    await binding_service.set_theme(cn_binding, THEME_CIRCLE)
    with pytest.raises(_Sentinel):
        await sheet.plate_completion_sheet(None, None, cn_binding, "超", "将", 1)
    assert calls["view"] == "cn"
    assert calls["theme"] == THEME_CIRCLE
    assert calls["draw"] == ("超", "将", calls["draw"][2], False)
    assert calls["draw"][2] > 0  # 样例库 Splash 段（version=12000）谱面进入超范围


@pytest.mark.asyncio
async def test_plate_cn_preview_routing(app: App, db, monkeypatch):
    """国服牌单路由：丸/回随 2027 正式实装走普通完成表；仅「未」保留
    preview=True 的日服领先代预览。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter
    from nonebot_plugin_alconna.uniseg import UniMessage

    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(binding, "tester")

    captured = {}

    async def fake_sheet(
        bot, session, binding, version, kind, page, *, preview=False, explicit=False
    ):
        captured["args"] = (version, kind, preview)
        await UniMessage.text("完成表 OK").finish(at_sender=True)

    monkeypatch.setattr(plugin, "plate_completion_sheet", fake_sheet)

    async def _run(message: str, version: str, kind: str, preview: bool):
        captured.clear()
        event = fake_group_message_event_v11(message=message, user_id=12345678)
        expected = Message(
            [MessageSegment.at(12345678), MessageSegment.text(" 完成表 OK")]
        )
        async with app.test_matcher(plugin.progress_cmd) as ctx:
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
        assert captured["args"] == (version, kind, preview)

    await _run("丸将完成表", "丸", "将", False)
    await _run("回将完成表", "回", "将", False)
    await _run("未将完成表", "未", "将", True)


@pytest.mark.asyncio
async def test_plate_completion_cn_preview_sheet(app: App, db, songs, monkeypatch):
    """完成表预览语义（2026-10-05）：强制 JP 视图、不取成绩不盖标志，
    发图前提示待实装；「未」提示须带具体版本名（非官方牌名）。"""
    from types import SimpleNamespace

    from nonebot.exception import FinishedException

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import sheet

    calls = {}
    real_get_all = song_service.get_all

    async def fake_jp_all():
        calls["view"] = "jp"
        return await real_get_all()

    async def fake_draw(
        version, kind, scores, entries, *, page, song_service, jp=False, **kwargs
    ):
        calls.setdefault("draw_pages", []).append(page)
        return b"png"

    async def fake_scores(b, notify_slow=None):
        calls["scores"] = True
        return SimpleNamespace(scores=[])

    class FakeUniMessage:
        sent: ClassVar[list] = []

        def __init__(self, *parts):
            self.parts = parts

        @classmethod
        def text(cls, s):
            return cls(s)

        @classmethod
        def image(cls, **kw):
            return cls(kw)

        async def send(self, **kw):
            FakeUniMessage.sent.append(("send", self.parts))

        async def finish(self, **kw):
            FakeUniMessage.sent.append(("finish", self.parts))
            raise FinishedException

    monkeypatch.setattr(song_service, "jp_all", fake_jp_all)
    monkeypatch.setattr(table_template, "draw_plate_table_with_fallback", fake_draw)
    monkeypatch.setattr(sheet.score_service, "get_scores_all", fake_scores)
    monkeypatch.setattr(sheet, "UniMessage", FakeUniMessage)

    # 样例库补一首 MAGiCAL 段曲（未 = 现行代占位，27000）：缺曲则空范围提前收尾
    from mocks import make_diff, make_song, sample_songs, seed_service

    magical = make_song(8010, "（构造）MAGiCAL 曲", diffs=[make_diff(version=27000)])
    await seed_service(song_service, [*sample_songs(), magical])

    cn = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(cn, "tester")

    async def _call(*args, **kw):
        with pytest.raises(FinishedException):
            await sheet.plate_completion_sheet(*args, **kw)

    # 未将预览：JP 视图、成绩零拉取（无章可盖），提示须带具体版本名
    # （未 非官方名）与待实装。
    FakeUniMessage.sent.clear()
    await _call(None, None, cn, "未", "将", 1, preview=True)
    assert calls["view"] == "jp"
    assert calls["draw_pages"] == [1]
    assert "scores" not in calls
    (mode, parts), (finish_mode, _img) = FakeUniMessage.sent
    assert mode == "send"
    assert finish_mode == "finish"
    assert "MAGiCAL" in parts[0]
    assert "待实装" in parts[0]

    # 日服源查 未将（非预览）：成绩照取，提示占位字与版本名
    jp = await binding_service.ensure("OneBot V11", "12345679")
    await binding_service.bind_net(jp, sega_id="sid", password="pw")
    FakeUniMessage.sent.clear()
    calls.pop("draw_pages", None)
    await _call(None, None, jp, "未", "将", 1)
    assert calls["scores"] is True
    assert calls["draw_pages"] == [1]  # 未单页牌：只渲一页
    _mode, parts = FakeUniMessage.sent[0]
    assert "MAGiCAL" in parts[0]
    assert "待实装" not in parts[0]

    # 范围保护（2026-10-29）：单页牌带页码 2 → 提示共 1 页，不渲染
    FakeUniMessage.sent.clear()
    calls.pop("draw_pages", None)
    await _call(None, None, jp, "未", "将", 2)
    assert "draw_pages" not in calls
    (mode, parts), (finish_mode, f_parts) = FakeUniMessage.sent
    assert mode == "send"  # 未将占位 notice 照发
    assert finish_mode == "finish"
    assert "共 1 页" in f_parts[0]


@pytest.mark.asyncio
async def test_score_list_at_trailing_space(app: App, db, songs, monkeypatch):
    """@代查回归（2026-09-30 线上实测）：QQ 客户端在 at 段后自动留空格，
    消息串以尾随空格结束——锚定正则必须容忍，否则指令完全不触发
    （消息形状原样取自服务器日志）。

    P2-b 收编后「13+」经解析器成为等级条件（键集过滤，样例库无 13+ 谱面），
    空态文案为谱面集口径「没有符合条件的谱面」。
    """
    from types import SimpleNamespace

    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    target = await binding_service.ensure("OneBot V11", "99999999")
    await seed_divingfish_oauth(target, "fishuser")

    captured = {}

    async def fake_scores_all(binding, notify_slow=None):
        captured["user_id"] = binding.user_id
        return SimpleNamespace(scores=[])

    monkeypatch.setattr(plugin.score_service, "get_scores_all", fake_scores_all)

    event = fake_group_message_event_v11(
        message=Message(
            [
                MessageSegment.text("13+分数列表"),
                MessageSegment("at", {"qq": "99999999", "name": "你的避税有点多了"}),
                MessageSegment.text(" "),
            ]
        ),
        user_id=12345678,
    )
    async with app.test_matcher(plugin.score_list_cmd) as ctx:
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
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(12345678),
                    MessageSegment.text(" 没有符合条件的谱面"),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()
    # 收编后「13+」在样例库无谱面，空键集于 get_scores_all 之前短路（captured
    # 不再有值）；at 代查目标可达性由 test_score_table_at_target 继续覆盖
    assert captured == {}


# ------------------------------------------------- P2-b 条件化进度/分数列表


def _fake_scores():
    """样例成绩（真实曲目 + 合理值）：199 SD 紫（东方曲、13 级锚）。"""
    from maimai_py import FCType, RateType, SongType, LevelIndex, ScoreExtend
    from maimai_py.utils import ScoreCoefficient

    def score(song_id, type_, li, ach, level_value, *, fc=None):
        return ScoreExtend(
            id=song_id,
            level="13",
            level_index=li,
            achievements=ach,
            fc=fc,
            fs=None,
            dx_score=2000,
            dx_rating=int(ScoreCoefficient(ach).ra(level_value)),
            play_count=None,
            play_time=None,
            rate=RateType._from_achievement(ach),
            type=type_,
            title="t",
            level_value=level_value,
            level_dx_score=3000,
            dx_star=None,
            version=26000,
        )

    return [
        score(199, SongType.STANDARD, LevelIndex.MASTER, 100.5, 13.3, fc=FCType.AP),
        score(199, SongType.DX, LevelIndex.MASTER, 97.0, 13.0),
    ]


def _combo_progress_expected(cond_text: str, completed: list) -> "tuple[int, int, int]":
    """进度总览几何（handler 同 NB 公式），供预期图构造。"""

    def played_rows(count: int) -> int:
        return max(4, -(-count // 5))

    comp_limit = 60 if True else 30
    c_y = played_rows(len(completed[:comp_limit])) * 109 + 140
    u_y = played_rows(0) * 109 + 140
    n_y = max(4, -(-0 // 20)) * 65 + 140
    return c_y, u_y, n_y


@pytest.mark.asyncio
@requires_assets
async def test_combo_progress_renders(app: App, db, songs, monkeypatch):
    """东方进度：条件化三段总览（评级章默认判型，199 SD 紫 100.5% 已完成）。"""
    import base64 as _b64
    from types import SimpleNamespace

    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin
    from nonebot_plugin_awmc_helper.core.render.score import DrawScore

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(binding, "tester")

    scores = _fake_scores()
    completed = [scores[0]]  # 199 SD 紫（东方曲、≥80%）

    async def fake_scores_all(b, notify_slow=None):
        return SimpleNamespace(scores=scores)

    monkeypatch.setattr(plugin.score_service, "get_scores_all", fake_scores_all)

    c_y, u_y, n_y = _combo_progress_expected("东方", completed)
    card = DrawScore(150 + c_y + u_y + n_y, service="Diving-Fish")
    expected_png = card.draw_plan("东方", completed, c_y, [], u_y, [], "", 60, goal="A")

    event = fake_group_message_event_v11(message="东方进度", user_id=12345678)
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.image(f"base64://{_b64.b64encode(expected_png).decode()}"),
        ]
    )
    async with app.test_matcher(plugin.progress_cmd) as ctx:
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


@pytest.mark.asyncio
async def test_combo_progress_inapplicable_rejected(app: App, db, songs, monkeypatch):
    """理想进度：修改类条件不适用于进度（§9.7 C 类）→ 拒绝并提示。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.plugins import tables as plugin

    event = fake_group_message_event_v11(message="理想进度", user_id=12345678)
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.text(" 理想 不适用于进度"),
        ]
    )
    async with app.test_matcher(plugin.progress_cmd) as ctx:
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


@pytest.mark.asyncio
async def test_combo_score_table_cond(app: App, db, songs, monkeypatch):
    """东方fc完成表：条件底图现算链路（draw_rating_table_cond 消费）。"""
    from types import SimpleNamespace

    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import sheet as sheet_mod
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(binding, "tester")

    async def fake_scores_all(b, notify_slow=None):
        return SimpleNamespace(scores=[])

    captured = {}

    async def fake_base_image(entries, level=None, *, use_file=True, theme="circle"):
        captured["level"] = level
        captured["base_theme"] = theme
        return "im-sentinel"

    def fake_cond(
        im,
        plan,
        scores,
        entries,
        *,
        header_text,
        header_prefix=None,
        theme=None,
        checker=None,
        by_level=None,
        suffix=None,
    ):
        captured["header"] = header_text
        captured["header_prefix"] = header_prefix
        captured["plan"] = plan
        captured["by_level"] = by_level
        captured["overlay_theme"] = theme
        return b"png"

    monkeypatch.setattr(plugin.score_service, "get_scores_all", fake_scores_all)
    monkeypatch.setattr(table_template, "rating_table_base_image", fake_base_image)
    monkeypatch.setattr(sheet_mod, "draw_rating_table_cond", fake_cond)

    event = fake_group_message_event_v11(message="东方fc完成表", user_id=12345678)
    expected = Message(
        [MessageSegment.at(12345678), MessageSegment.image("base64://cG5n")]
    )
    async with app.test_matcher(plugin.progress_cmd) as ctx:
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
    # 条件版：无等级条件 → 底图现算（level=None）；表头=规范化 label 串
    # （评级档大写，QoL3），无 Level. 前缀；plan=fc 判型；跨等级 → 标级大类盖章
    assert captured == {
        "level": None,
        "header": "东方·FC",
        "header_prefix": None,
        "plan": "fc",
        "by_level": True,
        "base_theme": "circle",
        "overlay_theme": "circle",
    }


@pytest.mark.asyncio
async def test_combo_score_table_single_level_not_emptied(
    app: App, db, songs, monkeypatch
):
    """回归（2026-10-07 实机 0/0）：13+ap完成表——等级条件谱面集 220 张曾被
    图长收缩（ds≥14）整组滤空（13+ 定数全 <14.0），渲染 0/0 且无盖章；
    谱面级精确条件必须全量保留（§9.0 完成表不收缩难度）。"""
    from types import SimpleNamespace

    import nonebot
    from fake import fake_group_message_event_v11
    from mocks import make_bulk_level_songs
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import sheet as sheet_mod
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(binding, "tester")
    # 全库替换为 220 张 13+（定数 13.7）：>200 触发旧收缩、<400 不触发 MASTER 收缩
    await song_service.inject(make_bulk_level_songs(220))

    captured = {}

    async def fake_scores_all(b, notify_slow=None):
        return SimpleNamespace(scores=[])

    async def fake_base_image(entries, level=None, *, use_file=True, theme="circle"):
        captured["level"] = level
        return "im-sentinel"

    def fake_cond(
        im,
        plan,
        scores,
        entries,
        *,
        header_text,
        header_prefix=None,
        theme=None,
        checker=None,
        by_level=None,
        suffix=None,
    ):
        captured["entries_len"] = len(entries)
        captured["plan"] = plan
        captured["header"] = header_text
        return b"png"

    monkeypatch.setattr(plugin.score_service, "get_scores_all", fake_scores_all)
    monkeypatch.setattr(table_template, "rating_table_base_image", fake_base_image)
    monkeypatch.setattr(sheet_mod, "draw_rating_table_cond", fake_cond)

    event = fake_group_message_event_v11(message="13+ap完成表", user_id=12345678)
    async with app.test_matcher(plugin.progress_cmd) as ctx:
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
        ctx.should_call_send(
            event,
            Message(
                [MessageSegment.at(12345678), MessageSegment.image("base64://cG5n")]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()
    # 220 张全量到渲染层（旧逻辑此处为 0 → 底图满网格却 0/0 无盖章）
    assert captured["entries_len"] == 220
    assert captured["plan"] == "ap"
    assert captured["level"] == "13+"
    assert captured["header"] == "13+"


@pytest.mark.asyncio
async def test_combo_score_table_paged_forward(app: App, db, songs, monkeypatch):
    """条件完成表超 40 行按等级组分页（2026-10-27）：合并转发发送——首节点
    纯文本「东方完成表 共800张：」+ 每页一图；页内 suffix「完成表 i/n」。

    两组各 400 张（14 / 13+，13 列各 31 行）：打包 31+31 > 40 → 拆两页，
    整组不拆（组内谱面零丢弃）。"""
    from types import SimpleNamespace

    import nonebot
    from fake import fake_group_message_event_v11
    from mocks import make_bulk_level_songs
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter
    from nonebot_plugin_alconna.uniseg import UniMessage

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import sheet as sheet_mod
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(binding, "tester")
    await song_service.inject(
        make_bulk_level_songs(400, level="14", level_value=14.2)
        + make_bulk_level_songs(400, level="13+", level_value=13.7, song_id_base=31000)
    )

    async def fake_scores_all(b, notify_slow=None):
        return SimpleNamespace(scores=[])

    base_calls: list[int] = []

    async def fake_base_image(entries, level=None, *, use_file=True, theme="circle"):
        base_calls.append(len(entries))
        return "im-sentinel"

    draw_calls: list[tuple[int, str, str]] = []
    counter = {"n": 0}

    def fake_cond(im, plan, scores, entries, *, header_text, suffix, **kw):
        counter["n"] += 1
        draw_calls.append((len(entries), header_text, suffix))
        return f"png{counter['n']}".encode()

    forward_calls: list[tuple] = []

    async def fake_forward(bot, entries, session):
        forward_calls.append((bot, list(entries), session))
        return True

    monkeypatch.setattr(plugin.score_service, "get_scores_all", fake_scores_all)
    monkeypatch.setattr(table_template, "rating_table_base_image", fake_base_image)
    monkeypatch.setattr(sheet_mod, "draw_rating_table_cond", fake_cond)
    monkeypatch.setattr(sheet_mod, "try_send_forward_session", fake_forward)

    event = fake_group_message_event_v11(message="东方完成表", user_id=12345678)
    async with app.test_matcher(plugin.progress_cmd) as ctx:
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
        ctx.should_finished()

    # 两页各 400 张（整组不拆），页序随组序（14 → 13+），suffix 带 i/n
    assert base_calls == [400, 400]
    assert draw_calls == [
        (400, "东方", "完成表 1/2"),
        (400, "东方", "完成表 2/2"),
    ]
    ((fbot, entries, fsession),) = forward_calls
    assert fbot is bot
    assert fsession is not None
    assert len(entries) == 3
    assert entries[0] == "东方完成表 共800张："
    assert all(isinstance(e, UniMessage) for e in entries[1:])


@pytest.mark.asyncio
async def test_combo_score_table_paged_forward_fallback(
    app: App, db, songs, monkeypatch
):
    """分页转发送失败/非 OB11 → 降级为多图普通消息（at_sender 一并附）。"""
    from types import SimpleNamespace

    import nonebot
    from fake import fake_group_message_event_v11
    from mocks import make_bulk_level_songs
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import sheet as sheet_mod
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(binding, "tester")
    await song_service.inject(
        make_bulk_level_songs(400, level="14", level_value=14.2)
        + make_bulk_level_songs(400, level="13+", level_value=13.7, song_id_base=31000)
    )

    async def fake_scores_all(b, notify_slow=None):
        return SimpleNamespace(scores=[])

    async def fake_base_image(entries, level=None, *, use_file=True, theme="circle"):
        return "im-sentinel"

    counter = {"n": 0}

    def fake_cond(im, plan, scores, entries, *, header_text, suffix, **kw):
        counter["n"] += 1
        return f"png{counter['n']}".encode()

    async def fake_forward(bot, entries, session):
        return False

    monkeypatch.setattr(plugin.score_service, "get_scores_all", fake_scores_all)
    monkeypatch.setattr(table_template, "rating_table_base_image", fake_base_image)
    monkeypatch.setattr(sheet_mod, "draw_rating_table_cond", fake_cond)
    monkeypatch.setattr(sheet_mod, "try_send_forward_session", fake_forward)

    event = fake_group_message_event_v11(message="东方完成表", user_id=12345678)
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.image("base64://cG5nMQ=="),
            MessageSegment.image("base64://cG5nMg=="),
        ]
    )
    async with app.test_matcher(plugin.progress_cmd) as ctx:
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


@pytest.mark.asyncio
async def test_wu_plate_completion_full_pages_forward(app: App, db, songs, monkeypatch):
    """舞/霸双页完成表默认发全（2026-10-29）：合并转发首节点「舞将完成表
    共n张：」（n=曲数，一格一曲）+ 两页图；显式页码只渲对应页单图直发；
    页码越界提示范围（范围保护）。"""
    from types import SimpleNamespace

    import nonebot
    from fake import fake_group_message_event_v11
    from mocks import make_diff, make_bulk_level_songs
    from maimai_py import SongType, LevelIndex
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter
    from nonebot_plugin_alconna.uniseg import UniMessage

    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import sheet as sheet_mod
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(binding, "tester")
    # 舞牌范围 = 旧作全集（≤19900）：两组各 300 曲（14 级 → 页1 / 12 级 → 页2，
    # 按等级 13 分界），SD 条目；曲数 600 与页界无关（首节点计数按曲）

    def sd_diff(level: str, level_value: float):
        return make_diff(
            type=SongType.STANDARD,
            level_index=LevelIndex.MASTER,
            level=level,
            level_value=level_value,
            version=15000,
        )

    await song_service.inject(
        make_bulk_level_songs(
            300,
            level="14",
            level_value=14.2,
            make_diffs=lambda i: [sd_diff("14", 14.2)],
        )
        + make_bulk_level_songs(
            300,
            level="12",
            level_value=12.5,
            song_id_base=31000,
            make_diffs=lambda i: [sd_diff("12", 12.5)],
        )
    )

    async def fake_scores_all(b, notify_slow=None):
        return SimpleNamespace(scores=[])

    draw_pages: list[int] = []

    async def fake_draw(
        version, kind, scores, entries, *, page, song_service, jp=False, **kwargs
    ):
        draw_pages.append(page)
        return f"png{page}".encode()

    forward_calls: list[tuple] = []

    async def fake_forward(bot, entries, session):
        forward_calls.append((bot, list(entries), session))
        return True

    monkeypatch.setattr(plugin.score_service, "get_scores_all", fake_scores_all)
    monkeypatch.setattr(table_template, "draw_plate_table_with_fallback", fake_draw)
    monkeypatch.setattr(sheet_mod, "try_send_forward_session", fake_forward)

    def _api_mocks(ctx):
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

    # 默认：两页都渲 → 合并转发（首节点文本 + 2 图）
    event = fake_group_message_event_v11(message="舞将完成表", user_id=12345678)
    async with app.test_matcher(plugin.progress_cmd) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        _api_mocks(ctx)
        ctx.should_finished()
    assert draw_pages == [1, 2]
    ((fbot, entries, _session),) = forward_calls
    assert fbot is bot
    assert len(entries) == 3
    assert entries[0] == "舞将完成表 共600张："
    assert all(isinstance(e, UniMessage) for e in entries[1:])

    # 显式页码 2：只渲第 2 页，单图直发（不走转发）
    draw_pages.clear()
    forward_calls.clear()
    event = fake_group_message_event_v11(message="舞将完成表 2", user_id=12345678)
    expected = Message(
        [MessageSegment.at(12345678), MessageSegment.image("base64://cG5nMg==")]
    )
    async with app.test_matcher(plugin.progress_cmd) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        _api_mocks(ctx)
        ctx.should_call_send(event, expected, result=None, bot=bot)
        ctx.should_finished()
    assert draw_pages == [2]
    assert forward_calls == []

    # 范围保护：页码 3 > 2 → 提示共 2 页，零渲染
    draw_pages.clear()
    event = fake_group_message_event_v11(message="舞将完成表 3", user_id=12345678)
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.text(" 舞将完成表共 2 页，页码超出范围"),
        ]
    )
    async with app.test_matcher(plugin.progress_cmd) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        _api_mocks(ctx)
        ctx.should_call_send(event, expected, result=None, bot=bot)
        ctx.should_finished()
    assert draw_pages == []


@pytest.mark.asyncio
async def test_wu_plate_progress_keeps_all_levels(app: App, db, monkeypatch):
    """舞将进度不按 13 级截断：高、低标级未完成谱面都进入同一张总览图。

    Hoshino 的 ``PlateTable.process`` 虽会为完成表算 ``display_levels``，
    ``DrawPlateProgress.draw`` 并不消费它，而是绘制全部 difficulty_results。
    本仓旧移植误把完成表分页集合套到进度图，普通「舞将进度」因此只剩
    13 级及以上，低标级歌曲看起来缺失。
    """
    import nonebot
    from fake import fake_group_message_event_v11
    from mocks import make_diff, make_song
    from maimai_py import SongType, LevelIndex, PlateObject
    from nonebot.adapters.onebot.v11 import (
        Bot,
        Message,
        MessageSegment,
    )
    from nonebot.adapters.onebot.v11 import (
        Adapter as OnebotV11Adapter,
    )

    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import sheet as sheet_mod
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(binding, "tester")

    high = make_song(
        8101,
        "（构造）舞将高标级未完成",
        version=15000,
        diffs=[
            make_diff(
                type=SongType.STANDARD,
                level_index=LevelIndex.MASTER,
                level="14",
                level_value=14.0,
                version=15000,
            )
        ],
    )
    low = make_song(
        8102,
        "（构造）舞将低标级未完成",
        version=15000,
        diffs=[
            make_diff(
                type=SongType.STANDARD,
                level_index=LevelIndex.MASTER,
                level="12",
                level_value=12.0,
                version=15000,
            )
        ],
    )

    class FakePlates:
        async def get_cleared(self):
            return []

        async def get_remained(self):
            return [
                PlateObject(high, {LevelIndex.MASTER}, []),
                PlateObject(low, {LevelIndex.MASTER}, []),
            ]

    async def fake_get_plates(b, plate, notify_slow=None):
        assert plate == "舞将"
        return FakePlates()

    captured = {}
    png = b"\x89PNG\r\n\x1a\nwu-progress-all"

    def fake_progress_bytes(version, kind, *, service, slots, **kwargs):
        captured.update(version=version, kind=kind, slots=slots, **kwargs)
        return png

    monkeypatch.setattr(plugin.score_service, "get_plates", fake_get_plates)
    monkeypatch.setattr(sheet_mod, "plate_progress_bytes", fake_progress_bytes)

    event = fake_group_message_event_v11(message="舞将进度", user_id=12345678)
    expected = Message(
        [
            MessageSegment.at(12345678),
            MessageSegment.image("base64://" + base64.b64encode(png).decode()),
        ]
    )
    async with app.test_matcher(plugin.progress_cmd) as ctx:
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

    master = next(slot for slot in captured["slots"] if slot["level_index"] == 3)
    assert {item[0] for item in master["items"]} == {8101, 8102}


@pytest.mark.asyncio
async def test_combo_score_table_jp_view_fresh_base_image(app: App, db, monkeypatch):
    """回归：日服视图单等级完成表禁用国服预渲染底图（网格=国服全量谱面，
    与日服曲集不一致 → 盖章错位），按 JP entries 现算（use_file=False）。"""
    from types import SimpleNamespace

    import nonebot
    from fake import fake_group_message_event_v11
    from songdb_fixtures import (
        make_lxns,
        make_all_data,
        make_dschange,
        make_divingfish,
        make_otoge_live,
        make_otoge_deleted,
    )
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core import songdb
    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import sheet as sheet_mod
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    await songdb.rebuild(
        {
            "maimaiinfo": make_all_data(),
            "dschange": make_dschange(),
            "otoge_db": make_otoge_live(),
            "otoge_deleted": make_otoge_deleted(),
            "lxns": make_lxns(),
            "divingfish": make_divingfish(),
        }
    )
    binding = await binding_service.ensure("OneBot V11", "12345678")
    await binding_service.bind_net(binding, sega_id="sid", password="pw")

    captured = {}

    async def fake_scores_all(b, notify_slow=None):
        return SimpleNamespace(scores=[])

    async def fake_base_image(entries, level=None, *, use_file=True, theme="circle"):
        captured["level"] = level
        captured["use_file"] = use_file
        captured["entries_len"] = len(entries)
        return "im-sentinel"

    def fake_cond(im, plan, scores, entries, **kw):
        return b"png"

    monkeypatch.setattr(plugin.score_service, "get_scores_all", fake_scores_all)
    monkeypatch.setattr(table_template, "rating_table_base_image", fake_base_image)
    monkeypatch.setattr(sheet_mod, "draw_rating_table_cond", fake_cond)

    event = fake_group_message_event_v11(message="13+ap完成表", user_id=12345678)
    async with app.test_matcher(plugin.progress_cmd) as ctx:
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
        ctx.should_call_send(
            event,
            Message(
                [MessageSegment.at(12345678), MessageSegment.image("base64://cG5n")]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()
    # JP 视图：现算底图（不读国服文件），曲集=日服 13+（含日限 チルノ DX）
    assert captured["use_file"] is False
    assert captured["level"] == "13+"
    assert captured["entries_len"] > 0


@pytest.mark.asyncio
async def test_combo_ds_table_jp_view_fresh_base_image(app: App, db, monkeypatch):
    """日服视图单等级定数表同样禁用国服预渲染底图（曲集缺日限谱面）。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from songdb_fixtures import (
        make_lxns,
        make_all_data,
        make_dschange,
        make_divingfish,
        make_otoge_live,
        make_otoge_deleted,
    )
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.core import songdb
    from nonebot_plugin_awmc_helper.core.render import table_template
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    await songdb.rebuild(
        {
            "maimaiinfo": make_all_data(),
            "dschange": make_dschange(),
            "otoge_db": make_otoge_live(),
            "otoge_deleted": make_otoge_deleted(),
            "lxns": make_lxns(),
            "divingfish": make_divingfish(),
        }
    )
    binding = await binding_service.ensure("OneBot V11", "12345678")
    await binding_service.bind_net(binding, sega_id="sid", password="pw")

    captured = {}

    async def fake_text_bytes(level, entries, *, use_file=True, theme="circle"):
        captured["level"] = level
        captured["use_file"] = use_file
        return b"png"

    monkeypatch.setattr(table_template, "rating_table_text_bytes", fake_text_bytes)

    event = fake_group_message_event_v11(message="13+定数表", user_id=12345678)
    async with app.test_matcher(plugin.progress_cmd) as ctx:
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
        ctx.should_call_send(
            event,
            Message(
                [MessageSegment.at(12345678), MessageSegment.image("base64://cG5n")]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()
    assert captured == {"level": "13+", "use_file": False}


@pytest.mark.asyncio
async def test_combo_ds_table_inapplicable(app: App, db, songs):
    """fc定数表：达标型成绩条件不适用于定数表（§9.7 B1）→ 拒绝提示。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.plugins import tables as plugin

    event = fake_group_message_event_v11(message="fc定数表", user_id=12345678)
    expected = Message(
        [MessageSegment.at(12345678), MessageSegment.text(" FC 不适用于定数表")]
    )
    async with app.test_matcher(plugin.progress_cmd) as ctx:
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


# ---------------------------------------------------------------------------
# 中二定数表（C1）：中二态 active_game 分支 + chu 前缀穿透 + 舞萌语义守护
# ---------------------------------------------------------------------------


@pytest.fixture
async def chu_env(tmp_path, monkeypatch):
    """中二态环境：独立库 + 快照 catalog 注入 + active_game=chunithm 绑定行。

    C3 起定数表/完成表/进度带成绩染色——``_score_map_of`` 打桩为可变
    score_map（用例内按键 ``{(id, level_index): ChuScore}`` 填充；真实
    数据源链路由 test_score_query_chu 覆盖，本文件只测文本装配）；
    ``chu_env.warmed`` 记录各指令的曲绘预热集。"""
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core import binding as binding_mod
    from nonebot_plugin_awmc_helper.plugins.tables import chu as chu_table_mod
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    await chu_song_service.inject(chu_fixtures.make_chu_catalog())
    binding = await binding_mod.binding_service.ensure("OneBot V11", "12345678")
    await binding_mod.binding_service.set_active_game(binding, "chunithm")
    # C3 成绩染色门禁：中二源也只认 OAuth；成绩本体走 _score_map_of 桩，不触 API
    await binding_mod.binding_service.bind_lxns(
        binding,
        token="jwt-chu",
        refresh_token="rt-chu",
        friend_code=1234567890123,
    )
    profile = await binding_mod.binding_service.profile_of(binding, "chunithm")
    await binding_mod.binding_service.bind_chunithm_friend_code(profile, 1234567890123)

    class _ScoreMap(dict):
        """成绩键表 + 曲绘预热记录（``warmed``，每次 ensure_jackets 的入参快照）。"""

        warmed: list

    score_map = _ScoreMap()
    score_map.warmed = []

    async def _fake_score_map(_binding, _profile):
        return score_map

    monkeypatch.setattr(chu_table_mod, "_score_map_of", _fake_score_map)
    # C3 图片对接：本文件只测数据装配与文本降级链——渲染桩置 None
    monkeypatch.setattr(chu_table_mod, "_try_render", lambda fn, *a, **k: None)
    # 曲绘预热离线桩：禁网（此前定数表/完成表用例会真连 CDN 往真实数据区
    # 写缓存），并记录每次预热集供断言
    from nonebot_plugin_awmc_helper.core.render.chu import assets as chu_assets

    async def _no_net(items, **_kwargs):
        score_map.warmed.append(list(items))

    monkeypatch.setattr(chu_assets, "ensure_jackets", _no_net)
    yield score_map
    chu_song_service._catalog = None
    chu_song_service._fingerprint = None
    chu_song_service._alias_index = {}
    chu_song_service._ready.clear()
    store.set_db_file(None)


async def _assert_text_reply(app, matcher, text: str, body: str):
    """中二定数表的纯文本回复断言（at + 单段文本）。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    event = fake_group_message_event_v11(message=text)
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
            result={"user_id": 12345678, "role": "member", "card": "", "nickname": "t"},
        )
        ctx.should_call_send(
            event,
            Message([MessageSegment.at(12345678), MessageSegment.text(f" {body}")]),
            result=None,
            bot=bot,
        )
        ctx.should_finished()


@pytest.mark.asyncio
async def test_chu_ds_table_active_game(app: App, chu_env):
    """中二态「13定数表」→ 中二曲库文本表（真实锚：Reach For The Stars
    MAS 13 / 13.1），无舞萌 combo 语义。"""
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "13定数表",
        "中二 标级 13 定数表（3 谱面，按定数降序）\n"
        "13.3｜2605｜優勝Princess♡｜MASTER｜未游玩\n"
        "13.2｜2816｜RE Aoharu｜MASTER｜未游玩\n"
        "13.1｜6｜Reach For The Stars｜MASTER｜未游玩",
    )


@pytest.mark.asyncio
async def test_chu_ds_table_score_tinting(app: App, chu_env):
    """中二定数表成绩染色（C3）：有成绩行追加达成标（CLEAR 徽章汉字优先，
    缺席回落评级档）。"""
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuClearType
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuScore

    chu_env[(2605, 3)] = ChuScore(
        id=2605, level_index=3, score=1009100, clear=ChuClearType.ABSOLUTE
    )
    chu_env[(2816, 3)] = ChuScore(id=2816, level_index=3, score=1007600)
    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "13定数表",
        "中二 标级 13 定数表（3 谱面，按定数降序）\n"
        "13.3｜2605｜優勝Princess♡｜MASTER｜绝\n"
        "13.2｜2816｜RE Aoharu｜MASTER｜SSS\n"
        "13.1｜6｜Reach For The Stars｜MASTER｜未游玩",
    )


@pytest.mark.asyncio
async def test_chu_ds_table_prefix_penetrates(app: App, chu_env):
    """舞萌态「chu 13定数表」显式前缀穿透（D3）：同款中二文本表。"""
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    binding = await binding_service.get("OneBot V11", "12345678")
    if binding is not None:
        await binding_service.set_active_game(binding, "maimai")
    await _assert_text_reply(
        app,
        plugin.chunithm_ds_table_cmd,
        "chu 13定数表",
        "中二 标级 13 定数表（3 谱面，按定数降序）\n"
        "13.3｜2605｜優勝Princess♡｜MASTER｜未游玩\n"
        "13.2｜2816｜RE Aoharu｜MASTER｜未游玩\n"
        "13.1｜6｜Reach For The Stars｜MASTER｜未游玩",
    )


async def _assert_silent_with_session(app, matcher, text: str):
    """handler 静默 return（无发送无 finish）+ UniSession 构建的 API 声明。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    event = fake_group_message_event_v11(message=text)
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
            result={"user_id": 12345678, "role": "member", "card": "", "nickname": "t"},
        )
        ctx.should_finished()


@pytest.mark.asyncio
async def test_chu_ds_table_unbound_and_conditional(app: App, chu_env):
    """定数表条件化与免绑定（Q73，2026-12-05）：

    - 未绑定用户（无绑定行）「chu 13定数表」照常出文本表，行尾无成绩染色、
      附绑定提示（图片 = 纯曲库封面网格，主路径不依赖成绩）；
    - 条件化：「chu 紫定数表」（MASTER 全标级）按标级大组分节（文本表头注明），
      单一定数/标级以外的谱面类条件均适用；
    - 显式页码越界：文案提示页数（Q74 对齐舞萌），不再静默钳到末页。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    async def _reply(matcher, text: str, body: str, user: int = 12345678) -> None:
        event = fake_group_message_event_v11(user_id=user, message=text)
        async with app.test_matcher(matcher) as ctx:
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
                {"group_id": 87654321, "user_id": user, "no_cache": True},
                result={"user_id": user, "role": "member", "card": "", "nickname": "t"},
            )
            ctx.should_call_send(
                event,
                Message([MessageSegment.at(user), MessageSegment.text(f" {body}")]),
                result=None,
                bot=bot,
            )
            ctx.should_finished()

    # 1) 未绑定（新 user，无绑定行）→ 文本表 + 染色提示；行无「｜达成标」尾
    await _reply(
        plugin.chunithm_ds_table_cmd,
        "chu 13定数表",
        "中二 标级 13 定数表（3 谱面，按定数降序）\n"
        "13.3｜2605｜優勝Princess♡｜MASTER\n"
        "13.2｜2816｜RE Aoharu｜MASTER\n"
        "13.1｜6｜Reach For The Stars｜MASTER\n"
        "※ 绑定查分器后行尾附成绩染色",
        user=56001,
    )

    # 2) 条件化（紫 = MASTER 全标级）：头注明条件、组内定数降序
    await _reply(
        plugin.chunithm_ds_table_cmd,
        "chu 紫定数表",
        "中二 紫 定数表（8 谱面，标级大组内按定数降序）\n"
        "15.7｜982｜The Metaverse -First story of the SeelischTact-｜MASTER\n"
        "13.7｜27｜タイガーランペイジ｜MASTER\n"
        "13.3｜2605｜優勝Princess♡｜MASTER\n"
        "13.2｜2816｜RE Aoharu｜MASTER\n"
        "13.1｜6｜Reach For The Stars｜MASTER\n"
        "12.6｜2175｜シル・ヴ・プレジデント｜MASTER\n"
        "12.5｜3｜B.B.K.K.B.K.K.｜MASTER\n"
        "11.6｜304｜In The Blue Sky '01｜MASTER\n"
        "※ 绑定查分器后行尾附成绩染色",
        user=56001,
    )

    # 3) 显式页码越界 → 提示页数（对齐舞萌 cond_table_reply）
    await _reply(
        plugin.chunithm_ds_table_cmd,
        "chu 13定数表 9",
        "Level. 13 定数表共 1 页，页码超出范围",
    )


@pytest.mark.asyncio
async def test_chu_ds_table_non_level_condition_silent(app: App, chu_env):
    """中二态非标级条件（「紫谱定数表」）静默；「中二定数表」裸形态同样静默
    （舞萌侧 combo 类别语义不被夺走，D13）。"""
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    await _assert_silent_with_session(app, plugin.progress_cmd, "紫谱定数表")
    await _assert_silent_with_session(app, plugin.progress_cmd, "中二定数表")


@pytest.mark.asyncio
async def test_chu_sheet_out_of_range_and_progress_categories(app: App, chu_env):
    """完成表越界提示 + 进度分类段（Q74，2026-12-05 对齐舞萌）：

    - 「13完成表 9」显式页码越界 → 文案提示页数（不再静默钳到末页）；
    - 「13已完成进度」= 行卡分数列表文本（80/页・分数降序，Q78 口径）；
    - 「13未游玩进度」= 未游玩清单文本（与封面网格同页边界）。"""
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuClearType
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuScore

    chu_env[(2605, 3)] = ChuScore(
        id=2605, level_index=3, score=1009100, clear=ChuClearType.ABSOLUTE
    )

    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "13完成表 9",
        "Level. 13 完成表共 1 页，页码超出范围",
    )
    # 类别段语法 = <条件><类别>进度（舞萌同款「东方未完成进度」形态）
    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "13已完成进度",
        "13级进度 · 已完成（共 1 条，分数降序）\n"
        "-｜1,009,100 SSS+ 绝｜MASTER｜2605｜優勝Princess♡",
    )
    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "13未游玩进度",
        "13级进度 · 未游玩（共 2 谱面，按定数降序）\n"
        "13｜2816｜RE Aoharu｜MASTER\n"
        "13｜6｜Reach For The Stars｜MASTER",
    )


def test_progress_cmd_rule_keeps_maimai_genre_forms():
    """前缀排除 rule 只让「chu/chunithm + 空白」；「中二」类别形态放行
    （既有 combo 语义，D13）。"""
    import asyncio

    from fake import fake_group_message_event_v11

    from nonebot_plugin_awmc_helper.plugins.tables.matchers import (
        _not_chu_game_prefixed,
    )

    assert asyncio.run(
        _not_chu_game_prefixed(fake_group_message_event_v11(message="中二定数表"))
    )
    assert asyncio.run(
        _not_chu_game_prefixed(fake_group_message_event_v11(message="中二 13定数表"))
    )
    assert not asyncio.run(
        _not_chu_game_prefixed(fake_group_message_event_v11(message="chu 13定数表"))
    )
    assert not asyncio.run(
        _not_chu_game_prefixed(fake_group_message_event_v11(message="Chunithm 定数表"))
    )


@pytest.mark.asyncio
async def test_chu_sheet_and_version_progress(app: App, chu_env):
    """中二完成表 / 版本进度（C3）：条件谱面集盖章与 CN 批次分区统计
    （13级 = 快照锚 3 谱面：2605/2816/6，真实值对拍）。"""
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuClearType
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuScore

    chu_env[(2605, 3)] = ChuScore(
        id=2605, level_index=3, score=1009100, clear=ChuClearType.ABSOLUTE
    )

    # 1) 标级完成表：按 (id, difficulty) 排序、CLEAR 徽章盖章
    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "13完成表",
        "中二 完成表（13级）：1/3（33.3%）\n"
        "MASTER 13｜6｜Reach For The Stars｜未游玩\n"
        "MASTER 13｜2605｜優勝Princess♡｜绝\n"
        "MASTER 13｜2816｜RE Aoharu｜未游玩",
    )

    # 2) 版本进度（条件化 13）：CN 批次分区、码降序
    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "13进度",
        "中二 进度（13级）：1/3（33.3%）\n"
        "CHUNITHM X-VERSE（24000）0/1（0.0%）\n"
        "CHUNITHM LUMINOUS PLUS（22500）1/1（100.0%）\n"
        "CHUNITHM（10000）0/1（0.0%）",
    )

    # 3) 盖章后 X-VERSE 批次计数推进（2816 MASTER 达成）
    chu_env[(2816, 3)] = ChuScore(id=2816, level_index=3, score=1009500)
    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "13进度",
        "中二 进度（13级）：2/3（66.7%）\n"
        "CHUNITHM X-VERSE（24000）1/1（100.0%）\n"
        "CHUNITHM LUMINOUS PLUS（22500）1/1（100.0%）\n"
        "CHUNITHM（10000）0/1（0.0%）",
    )


@pytest.mark.asyncio
async def test_chu_progress_prefetches_shown_jackets(app: App, chu_env):
    """中二版本进度的曲绘预热（回归：此前未预热，行卡/封面小卡恒为占位图）
    ——预热集 = 三段展示切片内的曲（按谱面集首现序去重，带落雪 image 哈希），
    且先于行卡 dict 装配；全库分区真实锚（快照 8 曲 CN 视图全谱面）。"""
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin
    from nonebot_plugin_awmc_helper.core.chunithm_score import cn_rows_of
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service
    from nonebot_plugin_awmc_helper.core.games.chunithm import combo as chu_combo
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuClearType
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuScore

    chu_env[(2605, 3)] = ChuScore(
        id=2605, level_index=3, score=1009100, clear=ChuClearType.ABSOLUTE
    )
    catalog = await chu_song_service.ensure_loaded()
    entries = chu_combo.chart_chu_entries([], cn_rows_of(catalog))
    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "全进度",
        "中二 进度（全库）：1/35（2.9%）\n"
        "CHUNITHM X-VERSE（24000）0/4（0.0%）\n"
        "CHUNITHM LUMINOUS PLUS（22500）1/4（25.0%）\n"
        "CHUNITHM NEW PLUS（20500）0/4（0.0%）\n"
        "CHUNITHM CRYSTAL PLUS（14500）0/4（0.0%）\n"
        "CHUNITHM AIR（11000）0/4（0.0%）\n"
        "CHUNITHM（10000）0/15（0.0%）",
    )
    # 预热序 = 三段顺序（已完成 → 未完成 → 未游玩），段内沿谱面集首现序去重；
    # image 仅 otoge 侧行有官方哈希名（落雪行为 None，走 CDN 候选）
    warm: dict = {}
    for row, chart in entries:
        if row.id != 2605:  # 2605 有通关成绩 → 已完成段，排最前
            warm.setdefault(row.id, row.image)
    assert chu_env.warmed[-1] == [(2605, None), *warm.items()]


@pytest.mark.asyncio
async def test_chu_zhonger_head_strip_tables(app: App, chu_env):
    """中二态「中二<标级>定数表 / 中二<标级>完成表」剥「中二」头按中二执行
    （Q70 分派原则覆盖条件面，2026-12-04 真机缺口修复——此前静默吞消息）；
    舞萌态语义零改动（D13，由 maimai 分支承接）。"""
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "中二13定数表",
        "中二 标级 13 定数表（3 谱面，按定数降序）\n"
        "13.3｜2605｜優勝Princess♡｜MASTER｜未游玩\n"
        "13.2｜2816｜RE Aoharu｜MASTER｜未游玩\n"
        "13.1｜6｜Reach For The Stars｜MASTER｜未游玩",
    )

    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuClearType
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuScore

    chu_env[(2605, 3)] = ChuScore(
        id=2605, level_index=3, score=1009100, clear=ChuClearType.ABSOLUTE
    )
    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "中二节奏13完成表",
        "中二 完成表（13级）：1/3（33.3%）\n"
        "MASTER 13｜6｜Reach For The Stars｜未游玩\n"
        "MASTER 13｜2605｜優勝Princess♡｜绝\n"
        "MASTER 13｜2816｜RE Aoharu｜未游玩",
    )


# ---------------------------------------------------------------------------
# 版本制霸完成表 / 进度总览（C3 补做，定稿场景②）：形状回认 + 文本装配
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_chu_conquest_sheet(app: App, chu_env):
    """「中二xverse银完成表」→ 24000 批次每曲一槽（锚 id 2816 RE Aoharu
    恰为该批次独曲）MASTER 排列文本链；行尾 n/4 = 四难度达成点数。"""
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuScore

    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "中二xverse银完成表",
        "中二 X-VERSE银完成表（SPIRIT OF）：0/1（0.0%）\n"
        "MASTER 13｜2816｜RE Aoharu｜未游玩",
    )

    chu_env[(2816, 3)] = ChuScore(id=2816, level_index=3, score=1_007_600)
    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "中二xverse银完成表",
        "中二 X-VERSE银完成表（SPIRIT OF）：0/1（0.0%）\n"
        "MASTER 13｜2816｜RE Aoharu｜1/4",
    )

    # 四难度全达标 → 官方制霸语义计数 1/1
    for li, sc in ((0, 980_000), (1, 985_000), (2, 990_000)):
        chu_env[(2816, li)] = ChuScore(id=2816, level_index=li, score=sc)
    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "中二xverse银完成表",
        "中二 X-VERSE银完成表（SPIRIT OF）：1/1（100.0%）\n"
        "MASTER 13｜2816｜RE Aoharu｜4/4",
    )


@pytest.mark.asyncio
async def test_chu_conquest_progress_and_empty_batch(app: App, chu_env):
    """「中二xverse神进度」四难度分节剩余清单（MAS→BAS）；空批次（SUN
    21000 快照缺席）点破终止。"""
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import (
        ChuClearType,
        ChuFullComboType,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuScore

    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "中二sun银完成表",
        "国服曲库没有 SUN 批次的谱面，无法统计制霸进度",
    )

    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "中二xverse神进度",
        "中二 X-VERSE神进度（LEGEND OF）：0/4（0.0%）\n"
        "MASTER 0/1\n"
        "  13｜2816｜RE Aoharu\n"
        "EXPERT 0/1\n"
        "  10｜2816｜RE Aoharu\n"
        "ADVANCED 0/1\n"
        "  6｜2816｜RE Aoharu\n"
        "BASIC 0/1\n"
        "  2｜2816｜RE Aoharu",
    )

    for li in range(4):
        chu_env[(2816, li)] = ChuScore(
            id=2816,
            level_index=li,
            score=1_010_200,
            full_combo=ChuFullComboType.AJC,
            clear=ChuClearType.CATASTROPHY,
        )
    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "中二xverse神进度",
        "中二 X-VERSE神进度（LEGEND OF）：4/4（100.0%） —— X-VERSE 已全神制霸！",
    )


@pytest.mark.asyncio
async def test_chu_conquest_routing(app: App, chu_env, monkeypatch):
    """制霸形状回认优先级（版本字必带）：「X-VERSE银完成表」进制霸、「中二
    xverse神进度」进制霸进度；「13sss完成表」「aj完成表」落回条件链零回归。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter
    from nonebot_plugin_alconna.uniseg import UniMessage

    from nonebot_plugin_awmc_helper.plugins.tables import chu as chu_table_mod
    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    calls: "list[tuple]" = []

    async def _fake_conquest(query, page, bot, session, binding, profile, *, explicit):
        calls.append(("conquest", query.code, query.tier.key))
        await UniMessage.text(" 制霸").finish(at_sender=True)

    async def _fake_sheet(conds, page, bot, session, binding, profile, *, explicit):
        calls.append(("sheet", len(conds)))
        await UniMessage.text(" 条件").finish(at_sender=True)

    async def _fake_conquest_progress(query, binding, profile):
        calls.append(("conquest_progress", query.tier.key))
        await UniMessage.text(" 制霸进度").finish(at_sender=True)

    monkeypatch.setattr(chu_table_mod, "chunithm_conquest", _fake_conquest)
    monkeypatch.setattr(chu_table_mod, "chunithm_sheet", _fake_sheet)
    monkeypatch.setattr(
        chu_table_mod, "chunithm_conquest_progress", _fake_conquest_progress
    )

    async def _send(text: str, reply: str) -> None:
        event = fake_group_message_event_v11(message=text)
        async with app.test_matcher(plugin.progress_cmd) as ctx:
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
            ctx.should_call_send(
                event,
                Message([MessageSegment.at(12345678), MessageSegment.text(reply)]),
                result=None,
                bot=bot,
            )
            ctx.should_finished()

    await _send("中二xverse银完成表", " 制霸")
    assert calls[-1] == ("conquest", 24000, "spirit")
    await _send("中二xvx银完成表", " 制霸")
    assert calls[-1] == ("conquest", None, "spirit")
    await _send("中二verse金完成表", " 制霸")
    assert calls[-1] == ("conquest", 23000, "tribute")
    await _send("中二xverse神进度", " 制霸进度")
    assert calls[-1] == ("conquest_progress", "legend")
    # 日服领先代 = 预览查询（code=None，同 handler 入口）
    await _send("中二xversex银完成表", " 制霸")
    assert calls[-1] == ("conquest", None, "spirit")
    n = len(calls)
    await _send("中二13sss完成表", " 条件")
    assert calls[-1][0] == "sheet"
    await _send("中二aj完成表", " 条件")
    assert calls[-1][0] == "sheet"
    assert all(c[0] == "sheet" for c in calls[n:])


@pytest.mark.asyncio
async def test_chu_conquest_jp_preview(app: App, chu_env):
    """日服领先代预览（舞萌「未」牌同构，2026-12-04 用户拍板）：
    「mate银完成表」→ 预览提示 + 日服视图 0 完成清单（锚 3024 SOMA TONE =
    Mate 代 JP-only）；「xversex银完成表」夹具无该代曲 → 点破。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.plugins.tables import matchers as plugin

    event = fake_group_message_event_v11(message="中二mate银完成表")
    async with app.test_matcher(plugin.progress_cmd) as ctx:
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
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at(12345678),
                    MessageSegment.text(
                        " 「Mate」（日服现行世代）官方制霸牌尚未发放"
                        "（牌随版本完结隔代发放），图为日服口径预览、不计达成标志"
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
                    MessageSegment.at(12345678),
                    MessageSegment.text(
                        " 中二 Mate银完成表（SPIRIT OF · 预览）：1 曲\n"
                        "MASTER 14｜3024｜SOMA TONE｜预览"
                    ),
                ]
            ),
            result=None,
            bot=bot,
        )
        ctx.should_finished()

    await _assert_text_reply(
        app,
        plugin.progress_cmd,
        "中二xversex银完成表",
        "日服曲库也没有 X-VERSE-X 的谱面（世代尚未实装）",
    )
