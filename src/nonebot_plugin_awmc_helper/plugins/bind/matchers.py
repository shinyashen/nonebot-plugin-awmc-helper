"""awmc.bind 指令入口：绑定/设置指令的 matcher 与 handler。

NET 绑定验证域的业务逻辑在 :mod:`.net`（无注册副作用）；本模块只做
参数解析、门禁与文案组装。
"""

from collections.abc import Callable

from nonebot import on_regex, on_command, on_message
from nonebot.rule import Rule
from nonebot.params import CommandArg, RegexGroup
from nonebot.adapters import Bot, Event, Message
from nonebot_plugin_uninfo import Session, UniSession, get_session
from nonebot_plugin_alconna.uniseg import UniMessage

from . import net
from ...core.ext import lxns as lxns_ext
from ...core.ext import divingfish as df_ext
from ...constants import (
    CHU_THEMES,
    SERVICE_ZH,
    THEME_CIRCLE,
    THEME_DISPLAY,
    THEME_PRISM_PLUS,
    CHU_THEME_DISPLAY,
    DEFAULT_CHU_THEME,
)
from ...core.help import CommandSpec, help_registry
from ...core.utils import (
    NoTail,
    handle_errors,
    apply_group_switch,
    is_private_session,
)
from ...core.binding import (
    SERVICE_NET,
    QQ_PLATFORMS,
    SERVICE_LXNS,
    LXNS_PENDING_TTL,
    SERVICE_DIVINGFISH,
    BindingError,
    DivingFishProfileSync,
    session_keys,
    binding_service,
    pending_bindings,
)
from ...core.sources import (
    DF_AGREEMENT_HINT,
    ChuLxnsSource,
    UserScoreError,
    source_for,
    command_hints,
)
from ...core.games.protocol import GAME_MAIMAI, GAME_DISPLAY, GAME_CHUNITHM
from ...core.games.registry import (
    CHUNITHM_SWITCH_FEATURE,
    session_game,
    deployment_game_enabled,
)

# 落雪好友码位数区间（纯数字直绑判定，实测口径；中二好友码 13–15 位）
_FRIEND_CODE_MIN_DIGITS = 9
_FRIEND_CODE_MAX_DIGITS = 12
_CHU_FRIEND_CODE_MIN_DIGITS = 6
_CHU_FRIEND_CODE_MAX_DIGITS = 20
# 水鱼设备码授权 expires_in 缺失时的兜底有效期（秒；设备码流默认 20 分钟，
# 本地会话窗与之取小，见 df_bind handler）
_DF_DEVICE_CODE_FALLBACK_TTL = 1200

# 水鱼 OAuth 设备码绑定文案（对齐 Hoshino oauth_message.py 措辞）
DIVINGFISH_NO_SESSION_MSG = "请先发送「绑定水鱼」获取授权链接，完成授权后再发送确认码。"
DIVINGFISH_INVALID_CODE_MSG = (
    "未识别到有效的水鱼确认码。\n"
    "请发送授权完成页面显示的完整确认码，形如 BCDF-GHJK-LMNP。"
)
DIVINGFISH_MISMATCH_MSG = (
    "水鱼绑定失败：这串确认码对应的授权不属于您的账号。\n"
    "确认码只能由发起绑定的本人使用，请勿使用他人转发给您的确认码。\n"
    "如需绑定自己的账号，请发送「绑定水鱼」重新走一遍授权。"
)
DIVINGFISH_BIND_SUCCESS_MSG = "水鱼查分器授权完成，现在可以直接使用查询指令了。"
DIVINGFISH_TOKEN_LOOKALIKE_MSG = (
    "这串内容像是水鱼 Import-Token 而不是用户名，为避免误绑未做保存：\n"
    "保存 Token 请发送「绑定水鱼token <Import-Token>」；\n"
    "绑定公开查询请发送「绑定水鱼用户名 <水鱼用户名>」（水鱼个人页显示的用户名）。"
)

df_bind = on_command("绑定水鱼", aliases={"绑定df", "dfbind"}, block=True)
df_user = on_command("绑定水鱼用户名", aliases={"dfuser", "绑定df用户名"}, block=True)
df_token = on_command("绑定水鱼token", aliases={"dftoken"}, block=True)
lx_bind = on_command("绑定落雪", aliases={"绑定lx", "lxbind"}, block=True)
lx_code = on_command("落雪授权码", aliases={"lxcode"}, block=True)
df_code = on_command("水鱼授权码", aliases={"dfcode"}, block=True)
net_bind = on_command("绑定日服", aliases={"绑定net", "netbind"}, block=True)
chu_lx_bind = on_command(
    "绑定中二落雪", aliases={"绑定中二lx", "chulxbind"}, block=True
)
unbind = on_command("解绑", block=True)
set_provider = on_command("数据源", block=True)
set_theme = on_command("主题", block=True)
my_bind = on_command("我的绑定", block=True)
switch_game = on_command("切换游戏", block=True)
chunithm_switch = on_regex(r"^(开启|关闭)中二$", block=True)


_CODE_SERVICES: tuple[tuple[str, Callable[[str], str | None]], ...] = (
    ("lxns", lxns_ext.extract_authorization_code),
    ("lxns_chu", lxns_ext.extract_authorization_code),
    ("divingfish", df_ext.extract_confirmation_code),
)
"""回填会话覆盖的数据源 → 授权码提取函数（单一来源：_code_fill_state 与
回填 handler 均由本表派生；两家授权码长相一样，靠会话 kind 区分归属；
``lxns_chu`` 为「绑定中二落雪」发起的首次落雪 OAuth，换票后顺带同步中二档案）。"""

_CODE_EXTRACTORS: dict[str, Callable[[str], str | None]] = dict(_CODE_SERVICES)


async def _code_fill_state(
    bot: Bot, event: Event
) -> "tuple[tuple[str, str], str, str] | None":
    """回填消息全量判定：返回 ((platform, user_id), service, "pending"|"expired")，
    非回填消息 None。

    pending 优先：会话活跃且文本为对应授权码 → 回填；会话刚超时仍发码 →
    给重发指引而非静默。四条近似 rule 收进一个 matcher（原 2×2 组合）。
    """
    keys = await _keys_of(bot, event)
    if keys is None:
        return None
    event_text = event.get_plaintext()
    for service, extract in _CODE_SERVICES:
        if extract(event_text) is None:
            continue
        if pending_bindings.is_active(*keys, service):
            return keys, service, "pending"
        if pending_bindings.expired_recently(*keys, service):
            return keys, service, "expired"
    return None


async def _is_code_fill(bot: Bot, event: Event) -> bool:
    """回填 matcher 的 rule（checker 须返回 bool；具体状态 handler 再判定）。"""
    # 空会话表先短路：免每条消息白构造 uninfo Session
    if not pending_bindings.any_active():
        return False
    return await _code_fill_state(bot, event) is not None


async def _keys_of(bot: Bot, event: Event) -> tuple[str, str] | None:
    session = await get_session(bot, event)
    if session is None:
        return None
    return session_keys(session)


bind_code_fill = on_message(rule=Rule(_is_code_fill), priority=0, block=True)


@bind_code_fill.handle()
@handle_errors("绑定失败，请稍后再试")
async def _(bot: Bot, event: Event):
    state = await _code_fill_state(bot, event)
    assert state is not None
    keys, service, phase = state
    if phase == "expired":
        if service == "lxns_chu":
            zh, cmd = SERVICE_ZH[SERVICE_LXNS], "「绑定中二落雪」"
        else:
            zh = SERVICE_ZH[service]
            cmd = "「绑定落雪」" if service == "lxns" else "「绑定水鱼」"
        await UniMessage.text(
            f" {zh}授权已超时，请重新发送{cmd}获取新的授权链接"
        ).finish(at_sender=True)
    text = event.get_plaintext()
    code = _CODE_EXTRACTORS[service](text)
    assert code is not None
    if service == "lxns":
        await _complete_lxns(*keys, code)
    elif service == "lxns_chu":
        await _complete_lxns(*keys, code, sync_chu=True)
    else:
        await _complete_df(*keys, code)


@df_code.handle()
@handle_errors("绑定失败，请稍后再试")
async def _(session: Session = UniSession(), message: Message = CommandArg()):
    platform, user_id = session_keys(session)
    code = df_ext.extract_confirmation_code(message.extract_plain_text())
    if code is None:
        await UniMessage.text(" " + DIVINGFISH_INVALID_CODE_MSG).finish(at_sender=True)
    await _complete_df(platform, user_id, code)


@df_bind.handle()
@handle_errors("绑定失败，请稍后再试")
async def _(session: Session = UniSession(), message: Message = CommandArg()):
    """「绑定水鱼」：OAuth 设备码授权（handoff=code 确认码回填，对齐
    Hoshino 上游与落雪同构 UX）；带确认码 → 回填收尾；其他参数一律软引导
    （用户名档走「绑定水鱼用户名」，拒绝输入不落行）。"""
    platform, user_id = session_keys(session)
    arg = message.extract_plain_text().strip()
    if arg:
        code = df_ext.extract_confirmation_code(arg)
        if code is not None:
            if pending_bindings.is_active(platform, user_id, "divingfish"):
                await _complete_df(platform, user_id, code)
            await UniMessage.text(" " + DIVINGFISH_NO_SESSION_MSG).finish(
                at_sender=True
            )
        if df_ext.looks_like_import_token(arg):
            # 误投 token 会把凭据存成用户名、b50 按用户名查必败；
            # 软引导到 token 指令，且不 ensure（拒绝输入不落行）
            await UniMessage.text(" " + DIVINGFISH_TOKEN_LOOKALIKE_MSG).finish(
                at_sender=True
            )
        await UniMessage.text(
            " 「绑定水鱼」是 OAuth 授权指令，不接收参数。\n"
            f"绑定用户名公开查询请发送「绑定水鱼用户名 {arg}」"
        ).finish(at_sender=True)
    if platform in QQ_PLATFORMS and df_ext.oauth_ready():
        # 设备码授权（divingfish-oauth-sunset.md §3.2 完整版）：handoff=code
        # 确认码回填，scope 一次带齐 read+write（水鱼已要求所有写入走 OAuth）。
        # 仅 QQ 平台提供：非 QQ 平台用户没有 QQ 身份标识可派生 subject
        # （导分写目标缺口，已知边界：此类绑定无法作为导分的写入目标）。
        binding = await binding_service.ensure(platform, user_id)
        ref = binding_service.divingfish_subject(binding)
        if ref is None:  # pragma: no cover —— QQ 平台必可派生
            await UniMessage.text(
                " 当前绑定缺少水鱼授权所需的身份标识，请重新发送「绑定水鱼」"
            ).finish(at_sender=True)
        label = df_ext.binding_label(user_id)
        try:
            device = await df_ext.device_authorize(ref[4:], label)
        except df_ext.ExtError as e:
            await UniMessage.text(f" 水鱼授权发起失败：{e}").finish(at_sender=True)
        expires_in = int(device.get("expires_in", _DF_DEVICE_CODE_FALLBACK_TTL))
        # 本地会话窗与服务端有效期取小：服务端更短时提前过期，
        # 免得用户在死会话里反复回填（服务端兜底靠 invalid_grant）
        pending_bindings.start(
            platform,
            user_id,
            "divingfish",
            ttl=min(_DF_DEVICE_CODE_FALLBACK_TTL, expires_in),
        )
        link = device.get("verification_uri_complete") or device.get(
            "verification_uri", ""
        )
        minutes = max(expires_in // 60, 1)
        await UniMessage.text(
            "水鱼已要求所有成绩写入走 OAuth 授权，请完成一次绑定：\n\n"
            "1. 打开以下链接并登录水鱼账号，授权本 BOT 访问您的水鱼查分器数据\n"
            "=======================\n"
            f"{link}\n"
            "=======================\n"
            f"2. 确认页面显示的绑定身份为「{label}」后点击「同意授权」\n"
            "3. 复制页面给出的确认码，直接发送给我（无需任何前缀）\n\n"
            f"本次绑定 {minutes} 分钟内有效，确认码只能使用一次；"
            "超时或失效后请重新发送「绑定水鱼」。\n"
            "=======================\n"
            "请注意！！链接与确认码都仅供您本人使用，请勿转发他人。\n"
            "确认码建议在与 BOT 的私聊中发送，避免被他人看到。\n"
            f"如需取消授权，请前往 {df_ext.REVOKE_URL}"
        ).finish(at_sender=True)
    if platform in QQ_PLATFORMS:
        await UniMessage.text(
            " BOT 管理员尚未配置水鱼 OAuth\n"
            "（AWMC_DIVINGFISH_OAUTH_CLIENT_ID/SECRET）。\n"
            "仍可直接绑定：绑定水鱼用户名 <水鱼用户名>（公开查询）"
        ).finish(at_sender=True)
    await UniMessage.text(
        " 水鱼 OAuth 授权需要 QQ 身份标识，当前平台暂不支持。\n"
        "请使用「绑定水鱼用户名 <水鱼用户名>」绑定公开查询"
    ).finish(at_sender=True)


@df_user.handle()
@handle_errors("绑定失败，请稍后再试")
async def _(session: Session = UniSession(), message: Message = CommandArg()):
    """「绑定水鱼用户名」：用户名公开查询档（玩家信息/b50/RA 排名）。

    绑定即验证（2026-11-06，对齐「绑定日服」）：公开 ``query/player`` 探测
    用户名，查无此人拒绝落库——无效用户名一旦落库，公开查询路径（b50 卡头
    玩家资料等）必败。仅确定性「查无此人」拦截：网络异常/隐私关闭（403，
    账号真实存在只是关了第三方查询）不阻塞绑定，避免暂时性故障误伤。
    """
    platform, user_id = session_keys(session)
    arg = message.extract_plain_text().strip()
    if not arg:
        await UniMessage.text(
            " 用法：绑定水鱼用户名 <水鱼用户名>（水鱼个人页显示的用户名）"
        ).finish(at_sender=True)
    if df_ext.looks_like_import_token(arg):
        # 误投 token 会把凭据存成用户名、b50 按用户名查必败；
        # 软引导到 token 指令，且不 ensure（拒绝输入不落行）
        await UniMessage.text(" " + DIVINGFISH_TOKEN_LOOKALIKE_MSG).finish(
            at_sender=True
        )
    try:
        await df_ext.query_player_public(username=arg)
    except df_ext.DivingFishUserNotFoundError:
        await UniMessage.text(
            f" 水鱼查分器没有「{arg}」这个用户名，请到水鱼个人页核对后重试"
            "（用户名以个人页显示为准）"
        ).finish(at_sender=True)
    except df_ext.ExtError:
        pass  # 验证 best-effort：暂时性故障不阻塞绑定
    binding = await binding_service.ensure(platform, user_id)
    await binding_service.bind_divingfish_username(binding, arg)
    await UniMessage.text(
        f" 已绑定水鱼账号「{arg}」（公开查询）。\n"
        "如需查询全量成绩（牌子/表格），请使用「绑定水鱼token <Import-Token>」；"
        "如需成绩写入/导分等全功能，请发送「绑定水鱼」走 OAuth 授权"
    ).finish(at_sender=True)


async def _complete_df(platform: str, user_id: str, code: str) -> None:
    """确认码回填收尾：兑换令牌（水鱼侧校验回填人 = 发起人）→ 落 OAuth 标志
    （内部冻结 subject）→ 用本次令牌同步本人水鱼资料。

    资料同步（core ``sync_divingfish_profile``）把公开查询用户名对齐到授权
    账号：水鱼账号未绑本 QQ 的用户不再因 b50 卡头公开查询查无此人而失败；
    账号未同意水鱼用户协议时当场给出处置指引，而不是报「可以直接查询」。
    同步失败不影响授权完成（查询路径另有同源兜底）。
    """
    binding = await binding_service.get(platform, user_id)
    if binding is None:
        await UniMessage.text(" " + DIVINGFISH_NO_SESSION_MSG).finish(at_sender=True)
    ref = binding_service.divingfish_subject(binding)
    if ref is None:  # pragma: no cover —— 会话期间标识不会消失
        await UniMessage.text(
            " 当前绑定缺少水鱼授权所需的身份标识，请重新发送「绑定水鱼」"
        ).finish(at_sender=True)
    try:
        result = await df_ext.redeem(ref[4:], code)
    except df_ext.DivingFishSubjectMismatch:
        await UniMessage.text(" " + DIVINGFISH_MISMATCH_MSG).finish(at_sender=True)
    except df_ext.ExtError as e:
        await UniMessage.text(f" {e}").finish(at_sender=True)
    access_token = result.get("access_token") or ""
    sub = df_ext.token_subject(access_token) or result.get("sub")
    await binding_service.bind_divingfish_oauth(binding, sub=sub)
    pending_bindings.discard(platform, user_id)
    if not access_token:  # 防御：兑换响应缺令牌，资料留待查询路径兜底
        await UniMessage.text(" " + DIVINGFISH_BIND_SUCCESS_MSG).finish(at_sender=True)
    sync = await binding_service.sync_divingfish_profile(binding, access_token)
    await UniMessage.text(" " + _df_bind_success_text(sync)).finish(at_sender=True)


def _df_bind_success_text(sync: DivingFishProfileSync) -> str:
    """水鱼授权完成提示：按本人资料同步结果附说明。"""
    if sync.status == "agreement_required":
        return "水鱼查分器授权完成。\n" + DF_AGREEMENT_HINT
    if sync.status == "learned":
        return DIVINGFISH_BIND_SUCCESS_MSG + f"\n已同步水鱼用户名「{sync.new}」"
    if sync.status == "updated":
        return (
            DIVINGFISH_BIND_SUCCESS_MSG
            + f"\n公开查询用户名已由「{sync.old}」更新为授权账号的「{sync.new}」"
        )
    return DIVINGFISH_BIND_SUCCESS_MSG


@df_token.handle()
@handle_errors("绑定失败，请稍后再试")
async def _(session: Session = UniSession(), message: Message = CommandArg()):
    platform, user_id = session_keys(session)
    token = message.extract_plain_text().strip()
    if not token:
        await UniMessage.text(
            "用法：绑定水鱼token <Import-Token>\n"
            "获取方式：水鱼查分器个人页 → 设置 → 生成 Import-Token"
        ).finish(at_sender=True)
    binding = await binding_service.ensure(platform, user_id)
    await binding_service.bind_divingfish_token(binding, token)
    await UniMessage.text(
        " 已保存水鱼 Import-Token（仅存于本机数据库，用于查询全量成绩）"
    ).finish(at_sender=True)


@lx_bind.handle()
@handle_errors("绑定失败，请稍后再试")
async def _(session: Session = UniSession(), message: Message = CommandArg()):
    platform, user_id = session_keys(session)
    arg = message.extract_plain_text().strip()
    if not arg:
        if lxns_ext.oauth_configured():
            pending_bindings.start(platform, user_id, "lxns", ttl=LXNS_PENDING_TTL)
            await UniMessage.text(
                "请点击以下链接完成落雪授权"
                f"（授权码 {LXNS_PENDING_TTL} 秒内有效）：\n"
                f"{lxns_ext.build_authorize_url()}\n\n"
                "完成后请直接把授权码回复给我（无需任何前缀）"
            ).finish(at_sender=True)
        await UniMessage.text(
            "BOT 管理员尚未配置落雪 OAuth\n"
            "（AWMC_LXNS_CLIENT_ID/SECRET/REDIRECT_URI）。\n"
            "仍可直接绑定：绑定落雪 <个人Token> 或 绑定落雪 <好友码>"
        ).finish(at_sender=True)
    # 带参数直绑：好友码（纯数字）或个人 Token
    binding = await binding_service.ensure(platform, user_id)
    if arg.isdigit() and _FRIEND_CODE_MIN_DIGITS <= len(arg) <= _FRIEND_CODE_MAX_DIGITS:
        await binding_service.bind_lxns(binding, token=None, friend_code=int(arg))
        await UniMessage.text(
            f" 已绑定落雪好友码 {arg}（需要部署配置开发者 Token 才能查询）"
        ).finish(at_sender=True)
    await binding_service.bind_lxns(binding, token=arg, friend_code=None)
    await UniMessage.text(" 已绑定落雪个人 Token（仅存于本机数据库）").finish(
        at_sender=True
    )


@lx_code.handle()
@handle_errors("绑定失败，请稍后再试")
async def _(session: Session = UniSession(), message: Message = CommandArg()):
    platform, user_id = session_keys(session)
    code = lxns_ext.extract_authorization_code(message.extract_plain_text())
    if code is None:
        await UniMessage.text(" 授权码格式有误，请重新提交").finish(at_sender=True)
    sync_chu = pending_bindings.is_active(platform, user_id, "lxns_chu")
    await _complete_lxns(platform, user_id, code, sync_chu=sync_chu)


async def _sync_chu_lxns_profile(binding) -> str:
    """用已有站点级落雪 OAuth token 调一次个人 API /user/chunithm/player：
    自动拿中二好友码落 profile(chunithm) 并置 service=lxns（纯 OAuth 自动链路，
    multigame-architecture §1.14）。返回成功文案；404/失败抛 UserScoreError。"""
    src = source_for(GAME_CHUNITHM, SERVICE_LXNS)
    assert isinstance(src, ChuLxnsSource)
    profile = await binding_service.profile_of(binding, GAME_CHUNITHM)
    player = await src.chu_player(binding, profile)
    if player.friend_code:
        await binding_service.bind_chunithm_friend_code(profile, player.friend_code)
    await binding_service.set_game_service(profile, SERVICE_LXNS)
    fc = f"（好友码 {player.friend_code}）" if player.friend_code else ""
    return f"中二落雪已就绪：{player.name}{fc}，中二数据源已设为落雪"


async def _complete_lxns(
    platform: str, user_id: str, code: str, *, sync_chu: bool = False
) -> None:
    try:
        token = await lxns_ext.fetch_token(code)
    except Exception as e:
        await UniMessage.text(f" 落雪授权失败：{e}").finish(at_sender=True)
    binding = await binding_service.ensure(platform, user_id)
    await binding_service.bind_lxns(
        binding,
        token=token.access_token,
        friend_code=token.friend_code,
        refresh_token=token.refresh_token,
    )
    pending_bindings.discard(platform, user_id)
    if sync_chu:
        try:
            chu_note = await _sync_chu_lxns_profile(binding)
        except UserScoreError as e:
            await UniMessage.text(
                f" 落雪 OAuth 授权已完成（两游戏通用），但中二侧同步失败：\n{e}"
            ).finish(at_sender=True)
        await UniMessage.text(f" 落雪授权完成（两游戏通用）！{chu_note}").finish(
            at_sender=True
        )
    fc = f"，好友码 {token.friend_code}" if token.friend_code else ""
    await UniMessage.text(f" 落雪绑定成功{fc}").finish(at_sender=True)


@chu_lx_bind.handle()
@handle_errors(
    "绑定失败，请稍后再试", except_with_message=(UserScoreError, BindingError)
)
async def _(session: Session = UniSession(), message: Message = CommandArg()):
    """「绑定中二落雪」——纯 OAuth 自动链路（multigame-architecture §1.14）：

    - 无参 + 已有落雪 OAuth token：**绝不重走授权**，直接调个人 API
      ``/user/chunithm/player`` 自动取得中二好友码落 profile(chunithm) 并置
      service=lxns；个人 API 404（未同步中二数据）提示先到落雪同步；
    - 无参 + 未绑落雪 OAuth：复用现有落雪 OAuth 授权流（完成后自动同步中二）；
    - 带好友码参数（fallback）：开发者 API 校验后落 profile(chunithm)——好友码
      唯一用途 = 落雪 @代查他人 / 无 OAuth 兜底。
    """
    platform, user_id = session_keys(session)
    arg = message.extract_plain_text().strip()
    if arg:
        if not (
            arg.isdigit()
            and _CHU_FRIEND_CODE_MIN_DIGITS <= len(arg) <= _CHU_FRIEND_CODE_MAX_DIGITS
        ):
            await UniMessage.text(
                " 用法：绑定中二落雪（推荐，自动复用落雪 OAuth）"
                " 或 绑定中二落雪 <中二好友码>"
            ).finish(at_sender=True)
        fc = int(arg)
        binding = await binding_service.ensure(platform, user_id)
        profile = await binding_service.profile_of(binding, GAME_CHUNITHM)
        src = source_for(GAME_CHUNITHM, SERVICE_LXNS)
        assert isinstance(src, ChuLxnsSource)
        # fallback 好友码经开发者 API 校验（404 拒落库；隐私/未配 dev token 保留带提示）
        note = ""
        try:
            # 临时纯好友码绑定视图，避免有 token 时误走个人 API
            temp_binding = binding.model_copy(update={"lxns_token": None})
            temp_profile = profile.model_copy(update={"lxns_friend_code": fc})
            player = await src.chu_player(temp_binding, temp_profile)
            note = f"（玩家：{player.name}）"
        except UserScoreError as e:
            text_err = str(e)
            if "尚未同步" in text_err or "没有找到" in text_err:
                await UniMessage.text(
                    f" 未在落雪查到好友码 {fc} 的中二数据，请核对好友码后重试"
                ).finish(at_sender=True)
            note = f"\n⚠️ 校验提示：{text_err}"
        await binding_service.bind_chunithm_friend_code(profile, fc)
        await binding_service.set_game_service(profile, SERVICE_LXNS)
        await UniMessage.text(
            f" 已绑定中二落雪好友码 {fc}{note}，中二数据源已设为落雪"
        ).finish(at_sender=True)

    # 无参：优先复用已有站点级落雪 OAuth token（绝不重走授权）
    binding = await binding_service.get(platform, user_id)
    if binding is not None and binding.lxns_token:
        msg = await _sync_chu_lxns_profile(binding)
        await UniMessage.text(f" {msg}").finish(at_sender=True)

    # 尚未完成落雪 OAuth → 复用现有落雪 OAuth 授权流（一次授权两游戏通用）
    if lxns_ext.oauth_configured():
        pending_bindings.start(platform, user_id, "lxns_chu", ttl=LXNS_PENDING_TTL)
        await UniMessage.text(
            "落雪 OAuth 授权两游戏通用（舞萌/中二共用），请点击以下链接完成一次授权"
            f"（授权码 {LXNS_PENDING_TTL} 秒内有效）：\n"
            f"{lxns_ext.build_authorize_url()}\n\n"
            "完成后请直接把授权码回复给我（无需任何前缀），将自动同步您的中二资料"
        ).finish(at_sender=True)
    await UniMessage.text(
        " BOT 管理员尚未配置落雪 OAuth。\n"
        "仍可直接绑定：绑定中二落雪 <中二好友码>（需部署配置落雪开发者 Token）"
    ).finish(at_sender=True)


@net_bind.handle()
@handle_errors("绑定失败，请稍后再试")
async def _(session: Session = UniSession(), message: Message = CommandArg()):
    """绑定日服 NET：`绑定日服 <SEGA ID> <密码>`（一次完成，绑定即验证登录）。

    仅限私聊：SEGA 账号密码敏感级别高于查分器 token，非私聊场景（群聊/
    GUILD 频道）提交都会把密码留在聊天记录（协议端也有留存），凭据本体
    不回显、不在完成消息中出现。
    """
    if not is_private_session(session):
        await UniMessage.text(
            " 绑定日服需要提交 SEGA 账号密码，请私聊机器人操作"
        ).finish(at_sender=True)
    platform, user_id = session_keys(session)
    arg = message.extract_plain_text().strip()
    sega_id, sep, password = arg.partition(" ")
    if not arg or not sep or not password.strip():
        await UniMessage.text(
            "用法：绑定日服 <SEGA ID> <密码>\n\n"
            "⚠️ 该数据源需提供 SEGA 账号密码（仅存于本机数据库，用于登录"
            "官方 maimai NET 抓取成绩）。密码级别敏感，不要使用与其他服务"
            "相同的密码。"
        ).finish(at_sender=True)
    binding = await binding_service.ensure(platform, user_id)
    password = password.strip()
    # 绑定即验证：能区分密码错误与临时故障（域模块 net，见本包 net.py）
    ok, verify_note = await net.verify_net_credentials(sega_id, password)
    if not ok:
        await UniMessage.text(net.INVALID_CREDENTIALS).finish(at_sender=True)
    await binding_service.bind_net(binding, sega_id=sega_id, password=password)
    # 支持指令清单从数据源注册表派生（能力扩充后自动跟进，不手写）
    await UniMessage.text(
        f" 已绑定日服 NET（SEGA ID：{sega_id}），当前数据源已切换为日服。"
        f"支持指令：{command_hints(SERVICE_NET)}" + verify_note
    ).finish(at_sender=True)


@unbind.handle()
@handle_errors("操作失败，请稍后再试")
async def _(_: NoTail, session: Session = UniSession()):
    platform, user_id = session_keys(session)
    if await binding_service.unbind(platform, user_id):
        await UniMessage.text(" 已解除绑定").finish(at_sender=True)
    await UniMessage.text(" 尚未绑定").finish(at_sender=True)


@set_provider.handle()
@handle_errors("设置失败，请稍后再试", except_with_message=(BindingError,))
async def _(session: Session = UniSession(), message: Message = CommandArg()):
    arg = message.extract_plain_text().strip()
    game = await session_game(session)
    if game == GAME_CHUNITHM:
        if not arg:
            await UniMessage.text(
                " 用法：数据源 <0|1>（中二节奏：0 = 水鱼，1 = 落雪）"
            ).finish(at_sender=True)
        if arg == "2":
            await UniMessage.text(
                " 中二节奏暂不支持日服 NET 数据源，可选：0 = 水鱼，1 = 落雪"
            ).finish(at_sender=True)
        service = {"0": SERVICE_DIVINGFISH, "1": SERVICE_LXNS}.get(arg)
        if service is None:
            return
        platform, user_id = session_keys(session)
        binding = await binding_service.ensure(platform, user_id)
        profile = await binding_service.profile_of(binding, GAME_CHUNITHM)
        await binding_service.set_game_service(profile, service)
        await UniMessage.text(
            f" 中二节奏数据源已切换为{SERVICE_ZH.get(service, service)}"
        ).finish(at_sender=True)

    if not arg:
        await UniMessage.text(
            " 用法：数据源 <0|1|2>（0 = 水鱼，1 = 落雪，2 = 日服 NET）"
        ).finish(at_sender=True)
    service = {"0": SERVICE_DIVINGFISH, "1": SERVICE_LXNS, "2": SERVICE_NET}.get(arg)
    if service is None:
        # 残片（「数据源有哪些」类闲聊）静默：参数表为严格枚举，非 0/1/2
        # 的尾巴不是指令（裸发仍出用法）
        return
    platform, user_id = session_keys(session)
    binding = await binding_service.ensure(platform, user_id)
    await binding_service.set_service(binding, service)
    await UniMessage.text(f" 数据源已切换为{SERVICE_ZH.get(service, service)}").finish(
        at_sender=True
    )


@set_theme.handle()
@handle_errors("设置失败，请稍后再试", except_with_message=(BindingError,))
async def _(session: Session = UniSession(), message: Message = CommandArg()):
    arg = message.extract_plain_text().strip()
    game = await session_game(session)
    if game == GAME_CHUNITHM:
        if not arg:
            opts = "，".join(
                f"{i} = {CHU_THEME_DISPLAY[t]}（{t}）" for i, t in enumerate(CHU_THEMES)
            )
            await UniMessage.text(f" 用法：主题 <编号>（中二节奏：{opts}）").finish(
                at_sender=True
            )
        chosen: str | None = None
        if arg.isdigit() and 0 <= int(arg) < len(CHU_THEMES):
            chosen = CHU_THEMES[int(arg)]
        elif arg.lower() in CHU_THEMES:
            chosen = arg.lower()
        if chosen is None:
            return
        platform, user_id = session_keys(session)
        binding = await binding_service.ensure(platform, user_id)
        profile = await binding_service.profile_of(binding, GAME_CHUNITHM)
        await binding_service.set_game_theme(profile, chosen)
        await UniMessage.text(
            f" 中二节奏主题已切换为{CHU_THEME_DISPLAY[chosen]}"
        ).finish(at_sender=True)

    if not arg:
        await UniMessage.text(
            f" 用法：主题 <0|1>（0 = {THEME_DISPLAY[THEME_PRISM_PLUS]}"
            f"（{THEME_PRISM_PLUS}），1 = {THEME_DISPLAY[THEME_CIRCLE]}"
            f"（{THEME_CIRCLE}））"
        ).finish(at_sender=True)
    if arg not in ("0", "1"):
        # 残片（「主题是什么」类闲聊）静默：参数表为严格枚举，非 0/1 的
        # 尾巴不是指令（裸发仍出用法）
        return
    platform, user_id = session_keys(session)
    binding = await binding_service.ensure(platform, user_id)
    await binding_service.set_theme(
        binding, THEME_PRISM_PLUS if arg == "0" else THEME_CIRCLE
    )
    await UniMessage.text(" 主题已切换").finish(at_sender=True)


@switch_game.handle()
@handle_errors("设置失败，请稍后再试", except_with_message=(BindingError,))
async def _(session: Session = UniSession(), message: Message = CommandArg()):
    """「切换游戏 <舞萌|中二>」：个人当前游戏切换（多游戏框架 C1，D4）。

    只改 ``active_game`` 偏好：查分数据源与凭据不随游戏切换（落雪 scope
    游戏无关，D6）；群级开关关闭中二的群里切换会被查询解析自动降级回舞萌
    （不在此拦截——偏好照存，开关恢复后即生效）。
    """
    arg = message.extract_plain_text().strip()
    # 参数表：0/1 与中文名/英文短名均收（对齐「数据源 <0|1|2>」风格）
    game = {
        "0": GAME_MAIMAI,
        "舞萌": GAME_MAIMAI,
        "maimai": GAME_MAIMAI,
        "mai": GAME_MAIMAI,
        "1": GAME_CHUNITHM,
        "中二": GAME_CHUNITHM,
        "中二节奏": GAME_CHUNITHM,
        "chunithm": GAME_CHUNITHM,
        "chu": GAME_CHUNITHM,
    }.get(arg.lower() if arg.isascii() else arg)
    if game is None:
        # 残片（「切换游戏是什么」类闲聊）静默：参数表为严格枚举
        return
    platform, user_id = session_keys(session)
    binding = await binding_service.ensure(platform, user_id)
    await binding_service.set_active_game(binding, game)
    await UniMessage.text(
        f" 已切换到{GAME_DISPLAY[game]}"
        + (
            "（查歌/定数表/有什么别名等指令将返回中二数据；"
            "切回舞萌请发送「切换游戏 舞萌」）"
            if game == GAME_CHUNITHM
            else ""
        )
    ).finish(at_sender=True)


@chunithm_switch.handle()
@handle_errors("设置失败，请稍后再试")
async def _(
    bot: Bot,
    event: Event,
    session: Session = UniSession(),
    groups: tuple = RegexGroup(),
):
    """「开启/关闭中二」：群级游戏开关（D9，group_switch 显式覆盖）。

    关闭时群内 active_game=中二 的用户自动降级回舞萌（解析层静默降级，
    core.games.registry）；部署级 AWMC_ENABLED_GAMES 未含 chunithm 时群级
    开启不生效（提示部署配置）。
    """
    enabled = groups[0] == "开启"
    await apply_group_switch(
        session,
        bot,
        event,
        switch_key=CHUNITHM_SWITCH_FEATURE,
        enabled=enabled,
        feature="游戏开关",
    )
    if enabled and not deployment_game_enabled(GAME_CHUNITHM):
        await UniMessage.text(
            "已开启本群中二节奏，但部署未启用该游戏"
            "（AWMC_ENABLED_GAMES 需包含 chunithm），指令仍按舞萌执行"
        ).finish(at_sender=True)
    if enabled:
        await UniMessage.text(
            " 已开启本群中二节奏（群内「切换游戏 中二」即可使用中二查歌/定数表/别名）"
        ).finish(at_sender=True)
    await UniMessage.text(
        " 已关闭本群中二节奏（群内已切换中二的成员将自动回落舞萌）"
    ).finish(at_sender=True)


@my_bind.handle()
@handle_errors("查询失败，请稍后再试")
async def _(_: NoTail, session: Session = UniSession()):
    platform, user_id = session_keys(session)
    binding = await binding_service.get(platform, user_id)
    if binding is None:
        await UniMessage.text(" 尚未绑定").finish(at_sender=True)
    service_name = SERVICE_ZH.get(binding.service, binding.service)
    active_game = GAME_DISPLAY.get(binding.active_game, GAME_DISPLAY[GAME_MAIMAI])
    lines = [f" 当前游戏：{active_game}", f"数据源：{service_name}"]
    if binding.divingfish_username:
        lines.append(f"水鱼用户名：{binding.divingfish_username}")
    if binding.divingfish_import_token:
        lines.append(f"水鱼 Import-Token：{binding.divingfish_import_token[:4]}****")
    if binding.divingfish_oauth:
        lines.append("水鱼 OAuth：已授权（写入走 OAuth 统一凭据）")
    if binding.lxns_friend_code:
        lines.append(f"落雪好友码：{binding.lxns_friend_code}")
    if binding.lxns_token:
        lines.append(f"落雪 Token：{binding.lxns_token[:4]}****")
    if binding.net_sega_id:
        shown = binding.net_sega_id
        lines.append(
            f"日服 NET SEGA ID：{shown[:2]}****"
            if len(shown) > 4
            else "日服 NET：已绑定"
        )
    # 与 set_theme 同口径归一展示（theme 缺失回落 circle，保持原行为）
    theme = THEME_PRISM_PLUS if binding.theme == THEME_PRISM_PLUS else THEME_CIRCLE
    lines.append(f"主题：{THEME_DISPLAY[theme]}")
    # 中二节奏档案（D6 拆表）：已建中二档案时追加分游戏展示
    # （未建中二档案的老用户与纯切换游戏场景零输出变化，D16 既有测试零迁移）
    chu_profile = await binding_service.get_profile(platform, user_id, GAME_CHUNITHM)
    if chu_profile is not None:
        chu_svc = chu_profile.service
        chu_theme = chu_profile.theme or DEFAULT_CHU_THEME
        lines.append("【中二节奏】")
        lines.append(f"中二数据源：{SERVICE_ZH.get(chu_svc, chu_svc)}")
        if chu_profile.lxns_friend_code:
            lines.append(f"中二落雪好友码：{chu_profile.lxns_friend_code}")
        lines.append(f"中二主题：{CHU_THEME_DISPLAY.get(chu_theme, chu_theme)}")
    await UniMessage.text("\n".join(lines)).finish(at_sender=True)


# ---------------------------------------------------------------- 帮助声明

help_registry.declare(
    plugin="awmc.bind",
    title="绑定与设置",
    category="bind",
    description="查分器绑定与个人设置（绑定类指令建议私聊操作）",
    commands=[
        CommandSpec(
            matcher=df_bind,
            name="绑定水鱼",
            aliases=("绑定df", "dfbind"),
            scope="QQ 平台",
            brief="水鱼 OAuth 设备码授权（成绩写入/导分必需）",
            detail=(
                "水鱼 OAuth 设备码授权（成绩写入/导分必须）：\n"
                "发送「绑定水鱼」获取授权链接与确认码，\n"
                "完成后用「水鱼授权码 <确认码>」回填。"
            ),
        ),
        CommandSpec(
            matcher=df_user,
            name="绑定水鱼用户名",
            aliases=("dfuser", "绑定df用户名"),
            brief="绑定水鱼用户名（公开查询档，不能写入成绩）",
            detail=(
                "格式：绑定水鱼用户名 <用户名>"
                "（公开查询档：玩家信息/B50/RA 排名，不能写入成绩）。"
            ),
        ),
        CommandSpec(
            matcher=df_token,
            name="绑定水鱼token",
            aliases=("dftoken",),
            brief="Import-Token 全量读取档（牌子/表格）；写入成绩请用 绑定水鱼 授权",
            detail=(
                "格式：绑定水鱼token <Import-Token>\n"
                "水鱼写入权限已收敛到 OAuth：导入 Token 仅保留全量成绩/牌子的读取，"
                "导分/写成绩需发「绑定水鱼」完成授权。"
            ),
        ),
        CommandSpec(
            matcher=lx_bind,
            name="绑定落雪",
            aliases=("绑定lx", "lxbind"),
            brief="落雪 OAuth 授权或好友码/Token 直绑",
            detail=(
                f"无参发起落雪授权（需部署配置），授权码 {LXNS_PENDING_TTL} 秒内"
                "直接回复给 bot 即可；\n"
                f"带参直绑好友码（{_FRIEND_CODE_MIN_DIGITS}-"
                f"{_FRIEND_CODE_MAX_DIGITS} 位数字）或个人 Token。"
            ),
        ),
        CommandSpec(
            matcher=lx_code,
            name="落雪授权码",
            aliases=("lxcode",),
            brief="回填落雪 OAuth 授权码完成绑定",
            detail=(
                f"格式：落雪授权码 <授权码>；"
                f"授权码 {LXNS_PENDING_TTL} 秒内有效（超时请重新发起绑定）。"
            ),
        ),
        CommandSpec(
            matcher=df_code,
            name="水鱼授权码",
            aliases=("dfcode",),
            brief="回填水鱼 OAuth 确认码完成绑定",
            detail="格式：水鱼授权码 <确认码>。",
        ),
        CommandSpec(
            matcher=net_bind,
            name="绑定日服",
            aliases=("绑定net", "netbind"),
            scope="仅私聊",
            brief="绑定日服 NET（SEGA ID+密码，绑定即验证登录）",
            detail=(
                "格式：绑定日服 <SEGA ID> <密码>；完成后自动切换数据源为日服。\n"
                "密码仅落本地库。"
            ),
        ),
        CommandSpec(
            games=frozenset({GAME_CHUNITHM}),
            matcher=chu_lx_bind,
            name="绑定中二落雪",
            aliases=("绑定中二lx", "chulxbind"),
            brief="绑定中二落雪（自动复用落雪 OAuth，或手动补好友码）",
            detail=(
                "无参发送「绑定中二落雪」：已绑定落雪 OAuth 的用户直接复用现有"
                "授权，自动读取中二好友码并设为默认中二数据源（不重走授权）；"
                "未授权则走一次落雪 OAuth（舞萌/中二通用）。\n"
                "带参「绑定中二落雪 <中二好友码>」为无 OAuth 时的手动兜底。"
            ),
        ),
        CommandSpec(matcher=unbind, name="解绑", brief="解除当前用户全部绑定"),
        CommandSpec(
            matcher=set_provider,
            name="数据源",
            brief="切换默认查分数据源",
            detail=(
                "切换默认查分数据源。格式：数据源 <0|1|2>（水鱼/落雪/日服）；"
                "目标源未绑定会被拒绝。\n"
                "当前游戏为中二节奏时格式为：数据源 <0|1>（水鱼/落雪），"
                "偏好按游戏独立记忆。"
            ),
        ),
        CommandSpec(
            matcher=set_theme,
            name="主题",
            brief="切换成绩卡主题",
            detail=(
                "切换成绩卡主题。"
                f"格式：主题 <0|1>（{THEME_PRISM_PLUS}/{THEME_CIRCLE}）。\n"
                "当前游戏为中二节奏时切换中二主题（当前：薄荷 mint），"
                "偏好按游戏独立记忆。"
            ),
        ),
        CommandSpec(
            matcher=switch_game,
            name="切换游戏",
            brief="切换当前游戏（舞萌DX / 中二节奏）",
            detail=(
                "切换当前游戏。格式：切换游戏 <舞萌|中二>（0/1 与"
                " maimai/chunithm 等写法均可）。\n"
                "查歌/定数表/有什么别名等复用指令按当前游戏返回数据；"
                "查分凭据不随游戏切换（落雪授权两游戏通用）。"
            ),
            example="切换游戏 中二 / 切换游戏 舞萌",
        ),
        CommandSpec(
            matcher=chunithm_switch,
            name="开启/关闭中二",
            scope="群管",
            brief="本群中二节奏功能开关（部署默认开）",
            detail=(
                "格式：开启中二 / 关闭中二（仅群管理员）。\n"
                "关闭后群内已切换中二的成员自动回落舞萌执行；"
                "部署级 AWMC_ENABLED_GAMES 可整体禁用该游戏。"
            ),
        ),
        CommandSpec(
            matcher=my_bind,
            name="我的绑定",
            brief="查看当前绑定详情（敏感信息打码）",
            detail=(
                "查看当前绑定详情（敏感信息打码）。\n"
                "含舞萌DX 与中二节奏两游戏的数据源/好友码/主题分列展示"
                "（站点级凭据两游戏通用，仅展示一次）。"
            ),
        ),
    ],
)
