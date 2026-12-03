"""awmc.bind 绑定子插件测试。"""

import base64

import pytest
from nonebug import App


@pytest.fixture
async def db(tmp_path):
    from nonebot_plugin_awmc_helper.core import store

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    yield
    store.set_db_file(None)


async def _assert_reply(app: App, matcher, text: str, reply: str, *, user_id=12345678):
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    event = fake_group_message_event_v11(message=text, user_id=user_id)
    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        ctx.should_call_api(
            "get_group_info",
            {"group_id": 87654321},
            result={
                "group_id": 87654321,
                "group_name": "测试群",
                "member_count": 10,
                "max_member_count": 100,
            },
        )
        ctx.should_call_api(
            "get_group_member_info",
            {"group_id": 87654321, "user_id": user_id, "no_cache": True},
            result={
                "user_id": user_id,
                "role": "member",
                "card": "",
                "nickname": "test",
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
async def test_bind_divingfish_username(app: App, db):
    """「绑定水鱼用户名 <用户名>」：用户名公开查询档绑定（绑定即验证）。"""
    import respx

    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.ext.divingfish import QUERY_PLAYER_URL

    with respx.mock(assert_all_called=False) as m:
        m.post(QUERY_PLAYER_URL).respond(
            200,
            json={
                "username": "测试者",
                "rating": 3000,
                "nickname": "测试者",
                "plate": "初将",
                "additional_rating": [],
            },
        )
        await _assert_reply(
            app,
            bind.df_user,
            "绑定水鱼用户名 测试者",
            "已绑定水鱼账号「测试者」（公开查询）。\n"
            "如需查询全量成绩（牌子/表格），请使用「绑定水鱼token <Import-Token>」；"
            "如需成绩写入/导分等全功能，请发送「绑定水鱼」走 OAuth 授权",
        )
    binding = await binding_service.get("OneBot V11", "12345678")
    assert binding is not None
    assert binding.divingfish_username == "测试者"


@pytest.mark.asyncio
async def test_bind_divingfish_username_rejects_unknown(app: App, db):
    """「绑定水鱼用户名」绑定即验证：查无此人（400）拒绝落库。

    误绑无效用户名曾导致 OAuth 绑定后公开查询仍走无效用户名必败
    （2026-11-06），验证在入口拦下；隐私关闭（403，账号存在）不拦截。
    """
    import respx

    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.ext.divingfish import QUERY_PLAYER_URL

    with respx.mock(assert_all_called=False) as m:
        route = m.post(QUERY_PLAYER_URL).respond(
            400, json={"message": "user not exists"}
        )
        await _assert_reply(
            app,
            bind.df_user,
            "绑定水鱼用户名 不存在的名字",
            "水鱼查分器没有「不存在的名字」这个用户名，"
            "请到水鱼个人页核对后重试（用户名以个人页显示为准）",
        )
        assert route.called
    # 请求体确实按用户名探测
    body = route.calls[0].request.content.decode()
    assert '"username"' in body
    assert await binding_service.get("OneBot V11", "12345678") is None


@pytest.mark.asyncio
async def test_bind_divingfish_username_privacy_allowed(app: App, db):
    """「绑定水鱼用户名」：隐私关闭（403）说明账号存在，不阻塞绑定。"""
    import respx

    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.ext.divingfish import QUERY_PLAYER_URL

    with respx.mock(assert_all_called=False) as m:
        m.post(QUERY_PLAYER_URL).respond(403, json={"message": "该用户开启了隐私保护"})
        await _assert_reply(
            app,
            bind.df_user,
            "绑定水鱼用户名 隐私玩家",
            "已绑定水鱼账号「隐私玩家」（公开查询）。\n"
            "如需查询全量成绩（牌子/表格），请使用「绑定水鱼token <Import-Token>」；"
            "如需成绩写入/导分等全功能，请发送「绑定水鱼」走 OAuth 授权",
        )
    binding = await binding_service.get("OneBot V11", "12345678")
    assert binding is not None
    assert binding.divingfish_username == "隐私玩家"


@pytest.mark.asyncio
async def test_bind_divingfish_rejects_username_arg(app: App, db):
    """「绑定水鱼 <用户名>」：OAuth 指令不收参数，软引导到「绑定水鱼用户名」
    且不落库（拒绝输入不 ensure）。"""
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    await _assert_reply(
        app,
        bind.df_bind,
        "绑定水鱼 测试者",
        "「绑定水鱼」是 OAuth 授权指令，不接收参数。\n"
        "绑定用户名公开查询请发送「绑定水鱼用户名 测试者」",
    )
    assert await binding_service.get("OneBot V11", "12345678") is None


@pytest.mark.asyncio
async def test_bind_divingfish_noarg_without_oauth(app: App, db):
    """「绑定水鱼」无参 + OAuth 未配置：管理员配置提示 + 用户名档引导，不落库。"""
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    await _assert_reply(
        app,
        bind.df_bind,
        "绑定水鱼",
        "BOT 管理员尚未配置水鱼 OAuth\n"
        "（AWMC_DIVINGFISH_OAUTH_CLIENT_ID/SECRET）。\n"
        "仍可直接绑定：绑定水鱼用户名 <水鱼用户名>（公开查询）",
    )
    assert await binding_service.get("OneBot V11", "12345678") is None


@pytest.mark.asyncio
async def test_bind_divingfish_token(app: App, db):
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    await _assert_reply(
        app,
        bind.df_token,
        "绑定水鱼token abc-def-1234567890",
        "已保存水鱼 Import-Token（仅存于本机数据库，用于查询全量成绩）",
    )
    binding = await binding_service.get("OneBot V11", "12345678")
    assert binding is not None
    assert binding.divingfish_import_token == "abc-def-1234567890"


@pytest.mark.asyncio
async def test_bind_divingfish_rejects_token_lookalike(app: App, db):
    """「绑定水鱼用户名 <Import-Token>」：形似 token 的参数软引导且不落库。

    生产事故（2026-09-28）：token 被当用户名落库后 b50 按用户名查必败。
    """
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    await _assert_reply(
        app,
        bind.df_user,
        f"绑定水鱼用户名 {'c9ab' * 32}",
        "这串内容像是水鱼 Import-Token 而不是用户名，为避免误绑未做保存：\n"
        "保存 Token 请发送「绑定水鱼token <Import-Token>」；\n"
        "绑定公开查询请发送「绑定水鱼用户名 <水鱼用户名>」（水鱼个人页显示的用户名）。",
    )
    assert await binding_service.get("OneBot V11", "12345678") is None


@pytest.mark.asyncio
async def test_bind_lxns_direct_and_switch(app: App, db):
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    await _assert_reply(
        app,
        bind.lx_bind,
        "绑定落雪 123456789",
        "已绑定落雪好友码 123456789（需要部署配置开发者 Token 才能查询）",
    )
    binding = await binding_service.get("OneBot V11", "12345678")
    assert binding is not None
    assert binding.lxns_friend_code == 123456789

    # 数据源切换到落雪（已有好友码，允许）
    await _assert_reply(app, bind.set_provider, "数据源 1", "数据源已切换为落雪")
    # 未配置水鱼凭据 → 切回水鱼仍可（公开查询）
    await _assert_reply(app, bind.set_provider, "数据源 0", "数据源已切换为水鱼")
    # 无落雪凭据的用户切换 → 拒绝
    await _assert_reply(
        app,
        bind.set_provider,
        "数据源 1",
        "尚未绑定落雪查分器，无法切换数据源",
        user_id=999,
    )


@pytest.mark.asyncio
async def test_theme_and_mybind_and_unbind(app: App, db):
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    await _assert_reply(app, bind.set_theme, "主题 1", "主题已切换")
    binding = await binding_service.get("OneBot V11", "12345678")
    assert binding is not None
    assert binding.theme == "circle"
    # active_game 默认舞萌（C1 多游戏框架：存量行自动默认值，D4）
    assert binding.active_game == "maimai"

    await _assert_reply(
        app,
        bind.my_bind,
        "我的绑定",
        "当前游戏：舞萌DX\n数据源：水鱼\n主题：圆圈版式",
    )
    await _assert_reply(app, bind.unbind, "解绑", "已解除绑定")
    await _assert_reply(app, bind.unbind, "解绑", "尚未绑定")


@pytest.mark.asyncio
async def test_default_service_public_query(app: App, db):
    """未绑定时 my_bind 显示尚未绑定；ensure 自动创建默认源（qq 公开查询凭据）。"""
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    await _assert_reply(app, bind.my_bind, "我的绑定", "尚未绑定")
    binding = await binding_service.ensure("OneBot V11", "12345678")
    assert binding.service == "divingfish"  # 部署默认


@pytest.mark.asyncio
async def test_lxns_oauth_flow(app: App, db, monkeypatch):
    """落雪 OAuth 授权流：发「绑定落雪」返回新文案（90 秒/直接回复）并开启回填会话。"""
    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.ext import lxns as lxns_ext
    from nonebot_plugin_awmc_helper.core.binding import pending_bindings

    monkeypatch.setattr(plugin_config, "awmc_lxns_client_id", "cid")
    monkeypatch.setattr(plugin_config, "awmc_lxns_client_secret", "secret")
    monkeypatch.setattr(plugin_config, "awmc_lxns_redirect_uri", "oob")

    link = lxns_ext.build_authorize_url()
    await _assert_reply(
        app,
        bind.lx_bind,
        "绑定落雪",
        f"请点击以下链接完成落雪授权（授权码 90 秒内有效）：\n{link}\n\n"
        "完成后请直接把授权码回复给我（无需任何前缀）",
    )
    assert pending_bindings.is_active("OneBot V11", "12345678", "lxns")


@pytest.mark.asyncio
async def test_lxns_pending_expiry_hint(app: App, db, monkeypatch):
    """回填会话超时后仍发码 → 超时指引而非静默。"""
    import time as _time
    from types import SimpleNamespace

    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import pending_bindings

    fake_sess = SimpleNamespace(
        platform=None,
        adapter=SimpleNamespace(value="OneBot V11"),
        user=SimpleNamespace(id="12345678"),
    )

    async def fake_get_session(bot, event):
        return fake_sess

    # get_session 已提为 matchers 模块顶层 import：patch 目标改为消费者
    # 模块（模块级 import 的运行时解析点即此），不再 patch uninfo 本体
    monkeypatch.setattr(bind.matchers, "get_session", fake_get_session)

    pending_bindings.start("OneBot V11", "12345678", "lxns")
    sess = pending_bindings._sessions._sessions[("OneBot V11", "12345678")]
    sess.expire_at = _time.monotonic() - 1  # 置为已过期

    event = fake_group_message_event_v11(message="X7TF-J3TU-AXSH")
    async with app.test_matcher(bind.bind_code_fill) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        ctx.should_call_send(
            event,
            Message(
                [
                    MessageSegment.at("12345678"),
                    MessageSegment.text(
                        " 落雪授权已超时，请重新发送「绑定落雪」获取新的授权链接"
                    ),
                ]
            ),
            result=None,
            bot=bot,
        )


@pytest.mark.asyncio
async def test_df_oauth_device_flow(app: App, db, monkeypatch):
    """水鱼 OAuth 设备码绑定（handoff=code 确认码回填，对齐 Hoshino 上游）：

    「绑定水鱼」无参 → 发起设备码授权并回授权链接（绑定身份遮罩 + 有效期），
    开启 20 分钟回填会话；回填确认码 → confirmation-code 兑换 → 落
    divingfish_oauth 标志与水鱼用户 ID。"""
    import re
    import hashlib
    import urllib.parse

    import respx

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import (
        binding_service,
        pending_bindings,
    )

    monkeypatch.setattr(plugin_config, "awmc_divingfish_oauth_client_id", "cid")
    monkeypatch.setattr(plugin_config, "awmc_divingfish_oauth_client_secret", "sec")

    def fake_jwt(sub: str) -> str:
        payload = (
            base64.urlsafe_b64encode(b'{"sub":"' + sub.encode() + b'"}')
            .decode()
            .rstrip("=")
        )
        return f"eyJhbGciOiJQUzI1NiJ9.{payload}.sig"

    with respx.mock(assert_all_called=False) as m:
        m.post(url__regex=r".*/oauth/device_authorization").respond(
            200,
            json={
                "device_code": "dev",
                "user_code": "BCDF-GHJK-LMNP",
                "verification_uri": "https://auth.diving-fish.com/device",
                "verification_uri_complete": "https://auth.diving-fish.com/device?user_code=BCDF-GHJK-LMNP",
                "expires_in": 1200,
                "interval": 5,
            },
        )
        await _assert_reply(
            app,
            bind.df_bind,
            "绑定水鱼",
            (
                "水鱼已要求所有成绩写入走 OAuth 授权，请完成一次绑定：\n\n"
                "1. 打开以下链接并登录水鱼账号，授权本 BOT 访问您的水鱼查分器数据\n"
                "=======================\n"
                "https://auth.diving-fish.com/device?user_code=BCDF-GHJK-LMNP\n"
                "=======================\n"
                "2. 确认页面显示的绑定身份为「QQ 12****78」后点击「同意授权」\n"
                "3. 复制页面给出的确认码，直接发送给我（无需任何前缀）\n\n"
                "本次绑定 20 分钟内有效，确认码只能使用一次；"
                "超时或失效后请重新发送「绑定水鱼」。\n"
                "=======================\n"
                "请注意！！链接与确认码都仅供您本人使用，请勿转发他人。\n"
                "确认码建议在与 BOT 的私聊中发送，避免被他人看到。\n"
                "如需取消授权，请前往 https://auth.diving-fish.com/apps"
            ),
        )
        assert pending_bindings.is_active("OneBot V11", "12345678", "divingfish")
        # 发起请求确实带 handoff=code（device_code 换不到令牌）与 subject_ref 摘要
        device_calls = [c for c in m.routes[-1].calls if c.request.content]
        assert device_calls, "设备码发起请求未发出"
        form = urllib.parse.parse_qs(device_calls[0].request.content.decode())
        assert form["handoff"] == ["code"]
        assert form["scope"] == [
            "prober.records.read prober.records.write chunithm.records.read"
        ]
        expect_ref = hashlib.sha256(b"cid:12345678").hexdigest()
        assert form["subject_ref"] == [expect_ref]
        assert form["binding_label"] == ["QQ 12****78"]

        # 回填确认码 → 兑换 → 落标志 → 用本次令牌同步本人资料（记下用户名）
        m.post(url__regex=r".*/oauth/token").respond(
            200,
            json={
                "access_token": fake_jwt("987654321"),
                "token_type": "Bearer",
                "expires_in": 900,
                "scope": (
                    "prober.records.read prober.records.write chunithm.records.read"
                ),
                "sub": "987654321",
            },
        )
        records = m.get(url__regex=r".*/player/records").respond(
            200,
            json={
                "username": "tester",
                "nickname": "tester",
                "rating": 3000,
                "additional_rating": 0,
                "plate": None,
                "records": [],
            },
        )
        await _assert_reply(
            app,
            bind.df_code,
            "水鱼授权码 BCDF-GHJK-LMNP",
            "水鱼查分器授权完成，现在可以直接使用查询指令了。\n"
            "已同步水鱼用户名「tester」",
        )
        # 资料读取用的就是本次兑换令牌（不另换票）
        assert records.calls[0].request.headers["Authorization"] == (
            f"Bearer {fake_jwt('987654321')}"
        )
        row = await store.get_binding("OneBot V11", "12345678")
        assert row is not None
        assert row.divingfish_oauth is True
        assert row.divingfish_sub == "987654321"
        assert row.divingfish_username == "tester"
        assert not pending_bindings.is_active("OneBot V11", "12345678", "divingfish")
        # subject 与水鱼侧公式一致（冻结在 consent 时点的 QQ 摘要，记下用户名不牵动）
        from nonebot_plugin_awmc_helper.config import plugin_config as cfg

        expect = (
            "ref:"
            + hashlib.sha256(
                f"{cfg.awmc_divingfish_oauth_client_id}:12345678".encode()
            ).hexdigest()
        )
        binding = await binding_service.get("OneBot V11", "12345678")
        assert binding is not None
        assert binding_service.divingfish_subject(binding) == expect
        assert re.fullmatch(r"[0-9a-f]{64}", expect[4:])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("bound", "records_status", "expect_username", "expect_note"),
    [
        # 水鱼账号未绑本 QQ、也没绑用户名（2026-11-06 生产实况）：记下用户名
        (None, 200, "real_name", "\n已同步水鱼用户名「real_name」"),
        # 误绑/他人用户名：以授权账号为准
        (
            "bogus_name",
            200,
            "real_name",
            "\n公开查询用户名已由「bogus_name」更新为授权账号的「real_name」",
        ),
        # 账号未同意水鱼用户协议：授权照常完成，当场给处置指引
        (None, 403, None, None),
    ],
)
async def test_df_oauth_completion_profile_sync(
    app: App,
    db,
    monkeypatch,
    bound: str | None,
    records_status: int,
    expect_username: str | None,
    expect_note: str | None,
):
    """OAuth 完成时用本次兑换令牌同步本人资料（2026-11-06 修复）：

    公开 /query/player 只认 QQ/用户名，水鱼账号未绑本 QQ 的授权用户 b50 卡头
    必「没有找到这个玩家」——授权完成即读 Bearer 记录端点把公开查询用户名对齐
    到授权账号；subject 冻结在 consent 时点摘要，改名不牵动。账号未同意
    水鱼用户协议时不报「可以直接查询」，改给处置指引。
    """
    import hashlib

    import respx

    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import (
        binding_service,
        pending_bindings,
    )
    from nonebot_plugin_awmc_helper.core.sources import DF_AGREEMENT_HINT

    monkeypatch.setattr(plugin_config, "awmc_divingfish_oauth_client_id", "cid")
    monkeypatch.setattr(plugin_config, "awmc_divingfish_oauth_client_secret", "sec")

    binding = await binding_service.ensure("OneBot V11", "12345678")
    if bound is not None:  # 存量误绑行：服务层直造，绕过入口验证
        await binding_service.bind_divingfish_username(binding, bound)
    external_id = bound or "12345678"
    expect_ref = "ref:" + hashlib.sha256(f"cid:{external_id}".encode()).hexdigest()
    pending_bindings.start("OneBot V11", "12345678", "divingfish", ttl=600)

    with respx.mock(assert_all_called=False) as m:
        redeem = m.post(url__regex=r".*/oauth/token").respond(
            200,
            json={
                "access_token": "redeem-token",
                "token_type": "Bearer",
                "expires_in": 900,
                "sub": "987654321",
            },
        )
        if records_status == 200:
            m.get(url__regex=r".*/player/records").respond(
                200,
                json={
                    "username": "real_name",
                    "nickname": "Real",
                    "rating": 3000,
                    "additional_rating": 0,
                    "plate": None,
                    "records": [],
                },
            )
        else:
            m.get(url__regex=r".*/player/records").respond(
                403, json={"message": "该用户未同意用户协议", "status": "error"}
            )
        expected = (
            "水鱼查分器授权完成，现在可以直接使用查询指令了。" + expect_note
            if expect_note is not None
            else "水鱼查分器授权完成。\n" + DF_AGREEMENT_HINT
        )
        await _assert_reply(app, bind.df_code, "水鱼授权码 BCDF-GHJK-LMNP", expected)
        # 兑换用的是 consent 时点派生摘要（所绑用户名或 QQ）
        redeem_form = redeem.calls[0].request.content.decode()
        assert f"subject_ref={expect_ref[4:]}" in redeem_form

    row = await store.get_binding("OneBot V11", "12345678")
    assert row is not None
    assert row.divingfish_oauth is True
    assert row.divingfish_username == (expect_username or bound)
    assert not pending_bindings.is_active("OneBot V11", "12345678", "divingfish")
    # subject 冻结为 consent 时点摘要，同步/换绑用户名不再牵动
    assert row.divingfish_ref == expect_ref
    row.divingfish_username = "another_name"
    assert binding_service.divingfish_subject(row) == expect_ref


@pytest.mark.asyncio
async def test_df_subject_derivable_regardless_of_service(db, monkeypatch):
    """subject 派生不依赖 service（导分插件对 service=net/lxns 用户同样要
    装配水鱼 OAuth 目标；2026-09-28 写路径强制 OAuth）。"""
    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.store import UserBinding
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    monkeypatch.setattr(plugin_config, "awmc_divingfish_oauth_client_id", "cid")
    monkeypatch.setattr(plugin_config, "awmc_divingfish_oauth_client_secret", "sec")

    b = UserBinding(platform="OneBot V11", user_id="123456789", service="net")
    assert binding_service.divingfish_subject(b) is not None
    assert binding_service.divingfish_subject(b) == binding_service.divingfish_subject(
        UserBinding(platform="OneBot V11", user_id="123456789", service="divingfish")
    )


def test_bind_command_names_disjoint():
    """on_command 的命令名/别名两两不相交（撞名回归测试）。

    「水鱼授权码」曾同时是 df_token 的别名与 df_code 的命令名：同优先级
    matcher 在 NoneBot 中并发运行（block 只截断向更低优先级的传播），
    两条会同时响应——确认码被当 Import-Token 落库污染凭据。matcher 级
    nonebug 测试绕过真实 dispatch，测不出这类撞名，只能结构化断言。
    """
    from nonebot.rule import CommandRule

    from nonebot_plugin_awmc_helper.plugins import bind

    owners: dict[str, str] = {}
    matchers = [
        bind.df_bind,
        bind.df_user,
        bind.df_token,
        bind.lx_bind,
        bind.lx_code,
        bind.df_code,
        bind.net_bind,
        bind.unbind,
        bind.set_provider,
        bind.set_theme,
        bind.my_bind,
    ]
    for matcher in matchers:
        for checker in matcher.rule.checkers:
            if not isinstance(checker, CommandRule):
                continue
            for path in checker.commands:  # type: ignore[attr-defined]
                name = "".join(path)
                assert name not in owners, (
                    f"命令撞名：「{name}」同时属于 {owners[name]} 与 {matcher}"
                )
                owners[name] = str(matcher)


async def _run_silent(app: App, matcher, text: str, *, user_id=12345678):
    """残片静默路径：NoTail 守卫在依赖解析阶段终止（无回复、handler 体不执行）。
    NoneBot 对依赖解析 shield，uninfo 会话构建照常发生，两次取群信息照常注册。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter

    event = fake_group_message_event_v11(message=text, user_id=user_id)
    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        ctx.should_call_api(
            "get_group_info",
            {"group_id": 87654321},
            result={
                "group_id": 87654321,
                "group_name": "测试群",
                "member_count": 10,
                "max_member_count": 100,
            },
        )
        ctx.should_call_api(
            "get_group_member_info",
            {"group_id": 87654321, "user_id": user_id, "no_cache": True},
            result={
                "user_id": user_id,
                "role": "member",
                "card": "",
                "nickname": "test",
            },
        )
        ctx.should_finished()


@pytest.mark.asyncio
async def test_stray_tail_silent(app: App, db):
    """闲聊残片静默（2026-10-19 误触发排查）：「解绑了」不再真的解绑、
    「我的绑定呢」「主题是什么」「数据源有哪些」不再回话。"""
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await binding_service.set_theme(binding, "circle")

    await _run_silent(app, bind.unbind, "解绑了")
    await _run_silent(app, bind.my_bind, "我的绑定呢")
    await _run_silent(app, bind.set_theme, "主题是什么")
    await _run_silent(app, bind.set_provider, "数据源有哪些")

    # 静默路径无副作用：绑定行未被解绑、主题未被改动
    binding = await binding_service.get("OneBot V11", "12345678")
    assert binding is not None
    assert binding.theme == "circle"


# ---------------------------------------------------------------------------
# 多游戏框架 C1：切换游戏（D4）与群级中二开关（D9）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_switch_game(app: App, db):
    """「切换游戏 <舞萌|中二>」：0/1 与中英短名均可，active_game 落库；
    残片（非枚举参数）静默；未知值不落库。"""
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    await _assert_reply(
        app,
        bind.switch_game,
        "切换游戏 中二",
        "已切换到中二节奏"
        "（查歌/定数表/有什么别名等指令将返回中二数据；"
        "切回舞萌请发送「切换游戏 舞萌」）",
    )
    binding = await binding_service.get("OneBot V11", "12345678")
    assert binding is not None
    assert binding.active_game == "chunithm"

    # 0/1 与英文短名同效
    await _assert_reply(app, bind.switch_game, "切换游戏 0", "已切换到舞萌DX")
    binding = await binding_service.get("OneBot V11", "12345678")
    assert binding is not None
    assert binding.active_game == "maimai"
    await _assert_reply(
        app,
        bind.switch_game,
        "切换游戏 chu",
        "已切换到中二节奏"
        "（查歌/定数表/有什么别名等指令将返回中二数据；"
        "切回舞萌请发送「切换游戏 舞萌」）",
    )

    # 切换后「我的绑定」展示当前游戏
    await _assert_reply(
        app,
        bind.my_bind,
        "我的绑定",
        "当前游戏：中二节奏\n数据源：水鱼\n主题：PRiSM PLUS 版式",
    )

    # 残片静默（严格枚举参数表）：未知词不回话、不落库
    await _run_silent(app, bind.switch_game, "切换游戏 音击")
    binding = await binding_service.get("OneBot V11", "12345678")
    assert binding is not None
    assert binding.active_game == "chunithm"  # 保持上一次成功切换


async def _assert_admin_reply(app, matcher, text: str, reply: str, *, role="admin"):
    """带群管角色的回复断言（群级开关用例；_assert_reply 不支持 role）。"""
    import nonebot
    from fake import fake_group_message_event_v11
    from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
    from nonebot.adapters.onebot.v11 import Adapter as OnebotV11Adapter
    from nonebot.adapters.onebot.v11.event import Sender

    event = fake_group_message_event_v11(
        message=text, sender=Sender(card="", nickname="test", role=role)
    )
    async with app.test_matcher(matcher) as ctx:
        bot = ctx.create_bot(base=Bot, adapter=nonebot.get_adapter(OnebotV11Adapter))
        ctx.receive_event(bot, event)
        # 权限判定与 handler 各建一次 uninfo 会话（对齐 arcade._run 的
        # session_fetches=2 口径）
        for _ in range(2):
            ctx.should_call_api(
                "get_group_info",
                {"group_id": 87654321},
                result={
                    "group_id": 87654321,
                    "group_name": "测试群",
                    "member_count": 10,
                    "max_member_count": 100,
                },
            )
            ctx.should_call_api(
                "get_group_member_info",
                {"group_id": 87654321, "user_id": 12345678, "no_cache": True},
                result={
                    "user_id": 12345678,
                    "role": role,
                    "card": "",
                    "nickname": "test",
                },
            )
        ctx.should_call_send(
            event,
            Message([MessageSegment.at(12345678), MessageSegment.text(f" {reply}")]),
            result=None,
            bot=bot,
        )
        ctx.should_finished()


@pytest.mark.asyncio
async def test_chunithm_group_switch(app: App, db):
    """「开启/关闭中二」：成员拒绝；管理员开启后群级覆盖（group_switch 落库）；
    关闭恢复默认。部署级默认含 chunithm（本仓默认值），开启无部署提示。"""
    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.games.registry import (
        CHUNITHM_SWITCH_FEATURE,
    )

    await _assert_admin_reply(
        app, bind.chunithm_switch, "开启中二", "权限不足：仅群管理员可用", role="member"
    )
    await _assert_admin_reply(
        app,
        bind.chunithm_switch,
        "开启中二",
        "已开启本群中二节奏（群内「切换游戏 中二」即可使用中二查歌/定数表/别名）",
    )
    assert await store.get_switch("87654321", CHUNITHM_SWITCH_FEATURE, True) is True
    await _assert_admin_reply(
        app,
        bind.chunithm_switch,
        "关闭中二",
        "已关闭本群中二节奏（群内已切换中二的成员将自动回落舞萌）",
    )
    assert await store.get_switch("87654321", CHUNITHM_SWITCH_FEATURE, True) is False


@pytest.mark.asyncio
async def test_chu_lxns_bind_oauth_auto_and_fallback(app: App, db, monkeypatch):
    """「绑定中二落雪」纯 OAuth 自动链路 + 404 未同步提示 + 好友码 fallback：
    - 已有站点级落雪 OAuth token 不重走授权，直调个人 API 自动拿中二好友码落
      profile(chunithm)，且不干扰舞萌好友码与数据源；
    - 个人 API 404 → 提示先到落雪同步中二数据；
    - 无 token 时走落雪 OAuth 授权流（kind=lxns_chu）；
    - 带好友码参数为 fallback（开发者 API 校验，404 拒落库）。
    """
    import respx

    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import (
        SERVICE_LXNS,
        binding_service,
        pending_bindings,
    )
    from nonebot_plugin_awmc_helper.core.sources import ChuLxnsSource, source_for
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM
    from nonebot_plugin_awmc_helper.core.games.chunithm.lxns import ChunithmLxnsClient

    src = source_for(GAME_CHUNITHM, SERVICE_LXNS)
    assert isinstance(src, ChuLxnsSource)
    test_client = ChunithmLxnsClient(developer_token="dev-tok")
    monkeypatch.setattr(src, "_client", lambda: test_client)

    # 1) 已有落雪 OAuth token：直接复用，不重走授权
    b = await binding_service.ensure("OneBot V11", "12345678")
    await binding_service.bind_lxns(b, token="shared-jwt", friend_code=111222333)
    await binding_service.set_service(b, "divingfish")  # 舞萌偏好水鱼

    player_data = {
        "name": "ChuOAuthPlayer",
        "rating": 16.80,
        "friend_code": 9998887776665,
        "level": 60,
    }
    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player").respond(
            json={"success": True, "code": 200, "data": player_data}
        )
        await _assert_reply(
            app,
            bind.chu_lx_bind,
            "绑定中二落雪",
            "中二落雪已就绪：ChuOAuthPlayer（好友码 9998887776665），"
            "中二数据源已设为落雪",
        )
    # 舞萌与中二档案互不串（D6 验收项）
    mai_after = await binding_service.get("OneBot V11", "12345678")
    chu_after = await binding_service.get_profile(
        "OneBot V11", "12345678", GAME_CHUNITHM
    )
    assert mai_after is not None
    assert mai_after.service == "divingfish"
    assert mai_after.lxns_friend_code == 111222333
    assert chu_after is not None
    assert chu_after.service == "lxns"
    assert chu_after.lxns_friend_code == 9998887776665

    # 2) 个人 API 404 → 提示先同步中二数据
    b2 = await binding_service.ensure("OneBot V11", "22334455")
    await binding_service.bind_lxns(b2, token="jwt-unsync", friend_code=None)
    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player").respond(
            status_code=404
        )
        await _assert_reply(
            app,
            bind.chu_lx_bind,
            "绑定中二落雪",
            "该落雪账号尚未同步中二节奏数据：\n"
            "请先登录落雪查分器（https://maimai.lxns.net/）同步一次中二成绩后重试",
            user_id=22334455,
        )

    # 3) 无 OAuth token 且已配落雪 OAuth → 发起一次两游戏通用授权（kind=lxns_chu）
    monkeypatch.setattr(plugin_config, "awmc_lxns_client_id", "cid")
    monkeypatch.setattr(plugin_config, "awmc_lxns_client_secret", "sec")
    monkeypatch.setattr(plugin_config, "awmc_lxns_redirect_uri", "oob")
    from nonebot_plugin_awmc_helper.core.ext import lxns as lxns_ext

    link = lxns_ext.build_authorize_url()
    await _assert_reply(
        app,
        bind.chu_lx_bind,
        "绑定中二落雪",
        "落雪 OAuth 授权两游戏通用（舞萌/中二共用），请点击以下链接完成一次授权"
        f"（授权码 90 秒内有效）：\n{link}\n\n"
        "完成后请直接把授权码回复给我（无需任何前缀），将自动同步您的中二资料",
        user_id=33445566,
    )
    assert pending_bindings.is_active("OneBot V11", "33445566", "lxns_chu")
    pending_bindings.discard("OneBot V11", "33445566")

    # 4) 带好友码 fallback：开发者 API 校验 200 落库 / 404 拒落库
    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/chunithm/player/1234567890123").respond(
            json={"success": True, "code": 200, "data": player_data}
        )
        await _assert_reply(
            app,
            bind.chu_lx_bind,
            "绑定中二落雪 1234567890123",
            "已绑定中二落雪好友码 1234567890123（玩家：ChuOAuthPlayer），"
            "中二数据源已设为落雪",
            user_id=44556677,
        )
    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/chunithm/player/9999999999999").respond(
            status_code=404
        )
        await _assert_reply(
            app,
            bind.chu_lx_bind,
            "绑定中二落雪 9999999999999",
            "未在落雪查到好友码 9999999999999 的中二数据，请核对好友码后重试",
            user_id=44556677,
        )


@pytest.mark.asyncio
async def test_chu_provider_theme_and_mybind_isolated(app: App, db):
    """同账号舞萌/中二数据源与主题互不串（D6 验收）：
    切到中二后改数据源/主题只写 profile(chunithm)，舞萌偏好原封不动；
    「我的绑定」按游戏分列展示。
    """
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    # 舞萌先设为 落雪 + circle
    b = await binding_service.ensure("OneBot V11", "12345678")
    await binding_service.bind_lxns(b, token="tok", friend_code=123456)
    await binding_service.set_theme(b, "circle")

    # 切到中二：改数据源为水鱼（0）、主题为 mint（0），NET（2）被拒
    await binding_service.set_active_game(b, GAME_CHUNITHM)
    await _assert_reply(
        app,
        bind.set_provider,
        "数据源 2",
        "中二节奏暂不支持日服 NET 数据源，可选：0 = 水鱼，1 = 落雪",
    )
    await _assert_reply(
        app, bind.set_provider, "数据源 0", "中二节奏数据源已切换为水鱼"
    )
    await _assert_reply(app, bind.set_theme, "主题 0", "中二节奏主题已切换为薄荷版式")

    # 舞萌侧保持落雪 + circle，中二侧为水鱼 + mint，互不串
    mai = await binding_service.get("OneBot V11", "12345678")
    chu = await binding_service.get_profile("OneBot V11", "12345678", GAME_CHUNITHM)
    assert mai is not None
    assert (mai.service, mai.theme) == ("lxns", "circle")
    assert chu is not None
    assert (chu.service, chu.theme) == ("divingfish", "mint")

    # 我的绑定按游戏展示
    await _assert_reply(
        app,
        bind.my_bind,
        "我的绑定",
        "当前游戏：中二节奏\n"
        "数据源：落雪\n"
        "落雪好友码：123456\n"
        "落雪 Token：tok****\n"
        "主题：圆圈版式\n"
        "【中二节奏】\n"
        "中二数据源：水鱼\n"
        "中二主题：薄荷版式",
    )
