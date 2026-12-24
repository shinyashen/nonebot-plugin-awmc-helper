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
async def test_bind_divingfish_rejects_username_arg(app: App, db):
    """「绑定水鱼 <用户名>」：OAuth-only 指令不收参数且不落库。"""
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    await _assert_reply(
        app,
        bind.df_bind,
        "绑定水鱼 测试者",
        "「绑定水鱼」是 OAuth 授权指令，不接收参数；"
        "请直接发送「绑定水鱼」获取授权链接。",
    )
    assert await binding_service.get("OneBot V11", "12345678") is None


@pytest.mark.asyncio
async def test_bind_divingfish_noarg_without_oauth(app: App, db):
    """「绑定水鱼」无参 + OAuth 未配置：管理员配置提示，不落库。"""
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    await _assert_reply(
        app,
        bind.df_bind,
        "绑定水鱼",
        "BOT 管理员尚未配置水鱼 OAuth\n"
        "（AWMC_DIVINGFISH_OAUTH_CLIENT_ID/SECRET），当前无法完成水鱼绑定",
    )
    assert await binding_service.get("OneBot V11", "12345678") is None


@pytest.mark.asyncio
async def test_bindings_expose_only_oauth_paths():
    """旧用户名/Import-Token/人工 Token 绑定入口已从插件与帮助注册表移除。"""
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.help import help_registry

    assert not hasattr(bind, "df_user")
    assert not hasattr(bind, "df_token")
    for name in ("绑定水鱼用户名", "绑定水鱼token"):
        assert help_registry.lookup_command(name) is None


@pytest.mark.asyncio
async def test_bind_lxns_rejects_direct_credentials(app: App, db):
    """「绑定落雪 <好友码|Token>」不再接受人工凭据，且不落库。"""
    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    await _assert_reply(
        app,
        bind.lx_bind,
        "绑定落雪 123456789",
        "「绑定落雪」是 OAuth 授权指令，不接收参数；"
        "请直接发送「绑定落雪」获取授权链接。",
    )
    assert await binding_service.get("OneBot V11", "12345678") is None


@pytest.mark.asyncio
async def test_provider_switch_requires_oauth(app: App, db):
    """没有对应 OAuth 凭据的用户不能切换数据源。"""
    from nonebot_plugin_awmc_helper.plugins import bind

    await _assert_reply(
        app,
        bind.set_provider,
        "数据源 1",
        "尚未绑定落雪查分器：落雪查分器仅支持 OAuth 绑定，请发送「绑定落雪」完成授权",
    )
    await _assert_reply(
        app,
        bind.set_provider,
        "数据源 0",
        "尚未绑定水鱼查分器：水鱼查分器仅支持 OAuth 绑定，请发送「绑定水鱼」完成授权",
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
                "水鱼查分器统一使用 OAuth 授权，请完成一次绑定：\n\n"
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
    binding.service = ""  # 模拟 OAuth-only 迁移清理后的旧行
    await binding_service._save(binding)
    if bound is not None:  # 存量误绑行：服务层直造，绕过入口验证
        binding.divingfish_username = bound
        await binding_service._save(binding)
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
    assert row.service == "divingfish"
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

    注册表与 matcher 任何路径都不得出现重名；结构性断言可捕获 nonebug
    绕过真实 dispatch 时测不到的同级并发响应。
    """
    from nonebot.rule import CommandRule

    from nonebot_plugin_awmc_helper.plugins import bind

    owners: dict[str, str] = {}
    matchers = [
        bind.df_bind,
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
        "当前游戏：中二节奏\n数据源：水鱼\n主题：圆圈版式",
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
async def test_lxns_bind_syncs_chunithm_profile(app: App, db, monkeypatch):
    """落雪 OAuth 授权码回填：落库 token 链并 best-effort 同步中二资料。"""
    import respx

    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.ext import lxns as lxns_ext
    from nonebot_plugin_awmc_helper.core.binding import (
        SERVICE_LXNS,
        binding_service,
    )
    from nonebot_plugin_awmc_helper.core.sources import ChuLxnsSource, source_for
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM
    from nonebot_plugin_awmc_helper.core.games.chunithm.lxns import ChunithmLxnsClient

    src = source_for(GAME_CHUNITHM, SERVICE_LXNS)
    assert isinstance(src, ChuLxnsSource)
    test_client = ChunithmLxnsClient(developer_token="dev-tok")
    monkeypatch.setattr(src, "_client", lambda: test_client)

    # 1) OAuth 授权码回填：token + refresh_token 一起落库，同步中二侧
    player_data = {
        "name": "ChuOAuthPlayer",
        "rating": 16.80,
        "friend_code": 9998887776665,
        "level": 60,
    }

    async def fake_fetch(_code: str):
        return lxns_ext.LxnsToken(
            access_token="shared-jwt",
            refresh_token="shared-refresh",
            friend_code=9998887776665,
        )

    monkeypatch.setattr(lxns_ext, "fetch_token", fake_fetch)
    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player").respond(
            json={"success": True, "code": 200, "data": player_data}
        )
        await _assert_reply(
            app,
            bind.lx_code,
            "落雪授权码 ABCD-EFGH-IJKL",
            "落雪授权完成（舞萌/中二通用）！已同步中二资料：ChuOAuthPlayer"
            "（好友码 9998887776665），中二数据源设为落雪",
        )
    mai_after = await binding_service.get("OneBot V11", "12345678")
    chu_after = await binding_service.get_profile(
        "OneBot V11", "12345678", GAME_CHUNITHM
    )
    assert mai_after is not None
    assert mai_after.lxns_token == "shared-jwt"
    assert mai_after.lxns_refresh_token == "shared-refresh"
    assert chu_after is not None
    assert chu_after.service == "lxns"
    assert chu_after.lxns_friend_code == 9998887776665

    # 2) 授权成功但中二个人 API 404（未同步中二数据）→ 静默，仍完成 OAuth 绑定
    b2 = await binding_service.ensure("OneBot V11", "22334455")
    assert b2 is not None

    async def fake_fetch_unsync(_code: str):
        return lxns_ext.LxnsToken(
            access_token="unsync-jwt",
            refresh_token="unsync-refresh",
            friend_code=1112223334445,
        )

    monkeypatch.setattr(lxns_ext, "fetch_token", fake_fetch_unsync)
    with respx.mock(assert_all_called=True) as m:
        m.get("https://maimai.lxns.net/api/v0/user/chunithm/player").respond(
            status_code=404
        )
        await _assert_reply(
            app,
            bind.lx_code,
            "落雪授权码 JKLM-NPQR-STUV",
            "落雪绑定成功，好友码 1112223334445",
            user_id=22334455,
        )
    assert (
        await binding_service.get_profile("OneBot V11", "22334455", GAME_CHUNITHM)
        is not None
    )  # best-effort 同步已建档，仅好友码未落

    # 3) 授权响应缺 refresh_token：明确拒绝，不落半截 OAuth 凭据链
    async def fake_fetch_no_refresh(_code: str):
        return lxns_ext.LxnsToken(
            access_token="only-access",
            refresh_token=None,
            friend_code=2223334445556,
        )

    monkeypatch.setattr(lxns_ext, "fetch_token", fake_fetch_no_refresh)
    await _assert_reply(
        app,
        bind.lx_code,
        "落雪授权码 VWXY-ZABC-DEFG",
        "落雪授权未返回完整 OAuth 令牌（缺少 access/refresh token），"
        "请重新发送「绑定落雪」",
        user_id=33445566,
    )
    # 缺 refresh_token 时在落库前拒绝，不创建半截绑定行
    assert await binding_service.get("OneBot V11", "33445566") is None


@pytest.mark.asyncio
async def test_chu_provider_theme_and_mybind_isolated(app: App, db):
    """同账号舞萌/中二数据源与主题互不串（D6 验收）：
    切到中二后改数据源/主题只写 profile(chunithm)，舞萌偏好原封不动；
    「我的绑定」按游戏分列展示。
    """
    from mocks import seed_divingfish_oauth

    from nonebot_plugin_awmc_helper.plugins import bind
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.protocol import GAME_CHUNITHM

    # 舞萌先设为 落雪 + circle
    b = await binding_service.ensure("OneBot V11", "12345678")
    await seed_divingfish_oauth(b, "tester")
    await binding_service.bind_lxns(
        b,
        token="tok",
        refresh_token="refresh",
        friend_code=123456,
    )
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
        "水鱼用户名：tester\n"
        "水鱼 OAuth：已授权\n"
        "落雪 OAuth：已授权\n"
        "落雪好友码：123456\n"
        "主题：圆圈版式\n"
        "【中二节奏】\n"
        "中二数据源：水鱼\n"
        "中二主题：薄荷版式",
    )
