"""多游戏框架运行时（NoneBot 侧胶水，架构定案 D2/D3/D5/D9）。

协议 (:mod:`.protocol`) 的注册表与 NoneBot 侧机制在本模块收口：

- :func:`register_adapter` / :func:`adapter_of`：游戏适配器注册表（各游戏
  在模块 import 时自注册一行；舞萌=默认游戏，注册表构建即含）；
- :func:`session_game`：会话生效游戏解析（显式前缀 > 用户 active_game；
  游戏级开关关闭的中二自动降级回舞萌，D9）；
- :func:`game_gate`：单游戏专属指令的静默门禁 Rule（D3：非当前游戏专属
  指令一律静默不触发，对齐既有解析失败静默惯例；Rule 形态对齐
  ``arcade_gate`` 不消费事件）；
- :func:`strip_game_prefix` / :func:`GAME_PREFIX_HEADS`：消息头游戏前缀词
  解析（D3 显式前缀单次执行；词表与边界规则见 :data:`GAME_PREFIX_HEADS`）。

导入本模块即完成舞萌适配器注册（maimai 适配器构造仅持有服务引用，零 I/O）。
"""

from typing import TYPE_CHECKING

from nonebot.rule import Rule
from nonebot_plugin_uninfo import Session, UniSession

from .. import store
from .maimai import MaimaiAdapter
from ...config import plugin_config
from .protocol import GAME_MAIMAI, GAME_DISPLAY, GAME_CHUNITHM, GameId

if TYPE_CHECKING:
    from .protocol import GameAdapter

# ---------------------------------------------------------------------------
# 适配器注册表
# ---------------------------------------------------------------------------

_ADAPTERS: "dict[GameId, GameAdapter]" = {}


def register_adapter(adapter: "GameAdapter") -> None:
    """注册一个游戏适配器（同键重复注册以后注册者为准——插件重载语义）。"""
    _ADAPTERS[adapter.game] = adapter


def adapter_of(game: GameId) -> "GameAdapter | None":
    """游戏注册键 → 适配器；未注册（游戏级开关禁用等）返回 None。"""
    return _ADAPTERS.get(game)


def registered_games() -> "list[GameId]":
    """已注册的游戏键（注册序）。"""
    return list(_ADAPTERS)


def _register_builtin_adapters() -> None:
    """注册内置两游戏适配器（模块导入期一次性）。

    中二适配器（core.chunithm_songs.ChunithmAdapter）延迟导入——其模块链
    （chunithm_db 等）较重，且中二视图按指纹懒加载，注册时不触发任何 I/O。
    """
    register_adapter(MaimaiAdapter())
    from ..chunithm_songs import ChunithmAdapter

    register_adapter(ChunithmAdapter())


_register_builtin_adapters()

# ---------------------------------------------------------------------------
# 游戏级开关（D9）
# ---------------------------------------------------------------------------

CHUNITHM_SWITCH_FEATURE = "game_chunithm"
"""群级「开启/关闭中二」的 group_switch 特征键（部署级默认走
``awmc_enabled_games``）。"""


def deployment_game_enabled(game: GameId) -> bool:
    """部署级游戏开关（``awmc_enabled_games``；未配置键视为关闭）。"""
    return game in plugin_config.awmc_enabled_games


async def group_game_enabled(session: "Session", game: GameId) -> bool:
    """会话内该游戏是否可用：部署级默认 + 群级显式覆盖（仅群聊有覆盖）。

    对齐 :func:`core.store.get_switch` 语义：群级只记显式覆盖，缺省取部署
    默认；私聊恒部署默认。
    """
    if not deployment_game_enabled(game):
        return False
    from ..utils import group_id_of

    group_id = group_id_of(session)
    if group_id is None:
        return True
    return await store.get_switch(group_id, CHUNITHM_SWITCH_FEATURE, True)


# ---------------------------------------------------------------------------
# 会话生效游戏解析（D4/D9）
# ---------------------------------------------------------------------------


async def session_game(
    session: "Session", *, explicit: "GameId | None" = None
) -> GameId:
    """会话生效游戏：显式前缀（D3 单次执行）> 用户 ``active_game`` > 舞萌。

    中二被游戏级开关关闭（部署级禁用或本群关闭）时**自动降级回舞萌**
    （D9：关闭时群内 active_game=中二 的用户按舞萌执行，静默降级不提示）。
    用户无绑定行时按默认舞萌，不在解析路径建行（门禁高频路径零写入）。
    """
    game: GameId = explicit or GAME_MAIMAI
    if explicit is None:
        platform = session_keys_platform(session)
        binding = await store.get_binding(platform, str(session.user.id))
        if binding is not None:
            game = active_game_of(binding)
    if game != GAME_MAIMAI and not await group_game_enabled(session, game):
        return GAME_MAIMAI
    return game


def session_keys_platform(session: "Session") -> str:
    """会话绑定键的 platform（core.binding.session_keys 的 platform 侧单源）。

    延迟导入防循环（binding 模块 import 链重）；口径与
    :func:`core.binding.session_keys` 一致（platform 优先 uninfo，否则适配器
    标识取 ``.value``）。
    """
    from ..binding import session_keys

    return session_keys(session)[0]


def active_game_of(binding: "store.UserBinding") -> GameId:
    """绑定行 → 生效游戏（存量行/未知值回落舞萌）。"""
    return GAME_CHUNITHM if binding.active_game == GAME_CHUNITHM else GAME_MAIMAI


async def resolve_session_game(session: "Session", explicit: "GameId | None") -> GameId:
    """:func:`session_game` 的「ensure 建行」形态（handler 查询路径用：
    与 SessionBinding 的自动建行语义一致）。"""
    from ..binding import binding_service

    if explicit is None:
        binding = await binding_service.ensure(
            session_keys_platform(session), str(session.user.id)
        )
        explicit = active_game_of(binding)
    return await session_game(session, explicit=explicit)


# ---------------------------------------------------------------------------
# 静默门禁 Rule（D3）
# ---------------------------------------------------------------------------


async def game_allowed(session: "Session", games: "frozenset[GameId]") -> bool:
    """门禁判定本体（:func:`game_gate` 的依赖注入与测试共用单源）。"""
    return await session_game(session) in games


def game_gate(*games: GameId) -> Rule:
    """单游戏专属指令门禁：会话生效游戏 ∉ ``games`` 时静默不触发。

    放在 rule 而非 handler 开头：门禁失败即不消费事件（对齐
    ``arcade_gate`` 形态），宽正则不会吞掉本属于其他插件的消息。当前游戏
    解析含游戏级开关降级（本群关闭中二时 active_game=chunithm 视作舞萌，
    舞萌专属指令照常响应）。
    """
    allowed = frozenset(games)

    async def _allowed(session: "Session" = UniSession()) -> bool:
        return await game_allowed(session, allowed)

    return Rule(_allowed)


MAI_GATE = game_gate(GAME_MAIMAI)
"""舞萌专属指令的共享门禁单例（on_command/on_regex 的 ``rule=`` 直接传）。"""

CHU_GATE = game_gate(GAME_CHUNITHM)
"""中二专属指令的共享门禁单例（舞萌态或群关闭中二时静默不触发，D3/Q70）。"""

# ---------------------------------------------------------------------------
# 游戏前缀词（D3 显式前缀单次执行）
# ---------------------------------------------------------------------------

GAME_PREFIX_HEADS: "dict[str, GameId]" = {
    "中二": GAME_CHUNITHM,
    "中二节奏": GAME_CHUNITHM,
    "chunithm": GAME_CHUNITHM,
    "chu": GAME_CHUNITHM,
    "舞萌": GAME_MAIMAI,
    "舞萌dx": GAME_MAIMAI,
    "maimai": GAME_MAIMAI,
    "mai": GAME_MAIMAI,
}
"""消息头游戏前缀词 → 游戏（匹配键按 ``normalize_text`` 归一后比对，大小写
不敏感；最长优先）。边界规则（防夺走舞萌既有语义，D13）：

- 前缀词后必须紧跟**指令头**或空白 + 内容，「前缀词」本身是消息首个词才
  识别（``^`` 锚定，曲名含前缀词的查询不受影响）；
- 与舞萌既有指令语义冲突的形态不识别（如「中二定数表」在舞萌侧是 combo
  类别条件——tables 侧不收紧贴前缀，「chu/chunithm + 空白」穿透形态无冲突）；
- 「<名称>是什么歌」「有什么别名」等自由关键词指令不收前缀（曲名歧义
  保护），由 active_game 决定游戏。
"""


def strip_game_prefix(text: str) -> "tuple[GameId | None, str]":
    """消息头游戏前缀词剥离：返回 ``(显式游戏, 剥后文本)``。

    前缀与余部间的空白一并吞掉；无前缀返回 ``(None, 原文)``。前缀词按
    小写归一比对（词表全为 ASCII/CJK 直书，无简繁/全角形态），余部保持
    原文（后续指令解析不受影响）。
    """
    stripped = text.lstrip()
    if not stripped:
        return None, text
    lower = stripped.lower()
    # 最长优先：chunithm > maimai > 舞萌dx/中二节奏 > chu/mai > 中二/舞萌
    for head in sorted(GAME_PREFIX_HEADS, key=len, reverse=True):
        if not lower.startswith(head):
            continue
        rest = stripped[len(head) :].lstrip()
        if not rest:
            return None, text  # 消息只有前缀词本身：闲聊不识别
        return GAME_PREFIX_HEADS[head], rest
    return None, text


__all__ = [
    "CHUNITHM_SWITCH_FEATURE",
    "CHU_GATE",
    "GAME_CHUNITHM",
    "GAME_DISPLAY",
    "GAME_MAIMAI",
    "GAME_PREFIX_HEADS",
    "MAI_GATE",
    "GameId",
    "MaimaiAdapter",
    "active_game_of",
    "adapter_of",
    "deployment_game_enabled",
    "game_gate",
    "group_game_enabled",
    "register_adapter",
    "registered_games",
    "resolve_session_game",
    "session_game",
    "strip_game_prefix",
]
