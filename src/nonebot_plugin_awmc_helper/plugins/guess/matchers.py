"""猜歌指令入口：猜歌 / 猜曲绘 / 重置猜歌 / 群开关 与 priority=0 答案拦截。"""

from nonebot import on_regex, on_command, on_message
from nonebot.rule import Rule
from nonebot.params import RegexGroup
from nonebot.adapters import Bot, Event
from nonebot_plugin_uninfo import Session, UniSession, get_session
from nonebot_plugin_alconna.uniseg import UniMessage

from .game import GUESS_FEATURE, _games, _reveal, _game_of, _start_game, _handle_answer
from ...core.help import CommandSpec, help_registry
from ...core.utils import NoTail, group_id_of, handle_errors, apply_group_switch
from ...core.games.protocol import GAME_MAIMAI
from ...core.games.registry import MAI_GATE

# 猜歌族为舞萌曲池（中二池随 C4，届时改复用分派）：MAI_GATE 中二态
# 静默（D3）；guess_answer 不挂——答案拦截是对局状态机的一部分，
# 不受游戏切换影响（局内锁开局者游戏归 C4，D4）
guess = on_command("猜歌", block=True, rule=MAI_GATE)
guess_pic = on_command("猜曲绘", block=True, rule=MAI_GATE)
guess_reset = on_command("重置猜歌", block=True, rule=MAI_GATE)
guess_switch = on_regex(r"^(开启|关闭)mai猜歌$", block=True, rule=MAI_GATE)


async def _is_guess_answer(bot: Bot, event: Event) -> bool:
    """priority=0 答案拦截规则：群内存在对局且消息为非空文本。"""
    # 空对局先短路：免每条消息白构造 uninfo Session
    if not _games:
        return False
    session = await get_session(bot, event)
    if session is None:
        return False
    if _game_of(group_id_of(session)) is None:
        return False
    return bool(event.get_plaintext().strip())


# priority=0 让答案判定先于常规指令，但 block=False 不吞事件：
# 对局期间同群其他指令（含 重置猜歌 / 开关）照常响应
guess_answer = on_message(rule=Rule(_is_guess_answer), priority=0, block=False)


@guess_answer.handle()
@handle_errors()
async def _(event: Event, session: Session = UniSession()):
    await _handle_answer(session, event.get_plaintext())


@guess.handle()
@handle_errors()
async def _(
    _: NoTail,  # 「猜歌啊」类闲聊不开局（首位：先于会话构建取消，见 core.NoTail）
    bot: Bot,
    event: Event,
    session: Session = UniSession(),
):
    await _start_game(session, pic_mode=False, bot=bot, event=event)


@guess_pic.handle()
@handle_errors()
async def _(
    _: NoTail,
    bot: Bot,
    event: Event,
    session: Session = UniSession(),
):
    await _start_game(session, pic_mode=True, bot=bot, event=event)


@guess_reset.handle()
@handle_errors()
async def _(_: NoTail, session: Session = UniSession()):
    group_id = group_id_of(session)
    game = _game_of(group_id)
    if game is None:
        await UniMessage.text(" 当前没有进行中的猜歌").finish(at_sender=True)
    await _reveal(game, "已强制结束。")


@guess_switch.handle()
@handle_errors()
async def _(
    bot: Bot,
    event: Event,
    session: Session = UniSession(),
    groups: tuple = RegexGroup(),
):
    enabled = groups[0] == "开启"
    group_id = await apply_group_switch(
        session,
        bot,
        event,
        switch_key=GUESS_FEATURE,
        enabled=enabled,
        feature="猜歌开关",
    )
    if not enabled:
        game = _game_of(group_id)
        if game is not None:
            await _reveal(game, "猜歌已关闭。")
    state = "开启" if enabled else "关闭"
    await UniMessage.text(f" 已{state}本群猜歌").finish(at_sender=True)


# ---------------------------------------------------------------- 帮助声明

_MAI_GAMES = frozenset({GAME_MAIMAI})
"""全块指令为舞萌专属（D5）；中二态由 MAI_GATE 静默门禁（D3）。"""

help_registry.declare(
    plugin="awmc.guess",
    title="猜歌",
    category="fun",
    description="群内猜歌游戏（按群开关）",
    commands=[
        CommandSpec(
            games=_MAI_GAMES,
            matcher=guess,
            name="猜歌",
            brief="开启猜歌对局（特征提示逐轮递进，超时揭晓）",
            detail=(
                "发送「猜歌」开启对局："
                "6 条特征提示逐轮递进 + 曲绘裁剪，猜中或超时揭晓答案。"
            ),
        ),
        CommandSpec(
            games=_MAI_GAMES,
            matcher=guess_pic,
            name="猜曲绘",
            brief="开启猜曲绘对局（直接发裁剪曲绘）",
        ),
        CommandSpec(
            games=_MAI_GAMES,
            matcher=guess_reset,
            name="重置猜歌",
            brief="强制结束当前对局并揭晓答案",
        ),
        CommandSpec(
            games=_MAI_GAMES,
            matcher=guess_switch,
            name="开启/关闭mai猜歌",
            scope="群管",
            brief="本群猜歌开关（关闭时终止进行中对局）",
        ),
    ],
)
