"""多游戏共享协议（架构定案 D2：最小交集）。

只抽象真正跨游戏同构、且已有消费方的部分——不做「大一统超级 Song 类」
（舞萌 sd/dx/utage 三层谱面组与中二五难度+WE 语义差异太大，强行合类只会
制造满屏 Optional 与运行时 ``if game == ...``）：

- :data:`GameId`：游戏注册键（``"maimai"`` / ``"chunithm"``，与 store 的
  ``GAME_*`` 常量同值——常量在本模块定义、store 再导出，保持本模块零依赖）；
- :class:`SongBrief`：跨游戏查歌条目（指令分派层把各游戏异构曲对象压缩成
  的展示用轻结构，文本渲染直接消费）；
- :class:`GameAdapter`：游戏适配器协议（曲库查询的最小交集面）。

本模块保持纯净（零 nonebot/sqlmodel/maimai_py 依赖），与
``core/games/chunithm/`` 的拆包边界（D1）同规；NoneBot 侧胶水
（适配器注册表、会话游戏解析、门禁 Rule、游戏前缀解析）在
:mod:`core.games.registry`。
"""

from typing import Final, Literal, Protocol, runtime_checkable
from dataclasses import field, dataclass

GameId = Literal["maimai", "chunithm"]
"""游戏注册键类型：第 3 款游戏 = 枚举值 + 独立领域模型 + 一个 GameAdapter +
注册一行（D2），不动现有游戏。"""

GAME_MAIMAI: Final[GameId] = "maimai"
"""舞萌DX 注册键（store.GAME_MAIMAI 的定义源）。"""

GAME_CHUNITHM: Final[GameId] = "chunithm"
"""中二节奏（CHUNITHM）注册键（store.GAME_CHUNITHM 的定义源）。"""

GAME_DISPLAY: dict[str, str] = {
    GAME_MAIMAI: "舞萌DX",
    GAME_CHUNITHM: "中二节奏",
}
"""游戏注册键 → 面向用户的显示名（切换游戏/帮助视角标题等文案单源）。"""


@dataclass
class SongBrief:
    """跨游戏查歌条目（各游戏异构曲对象 → 指令展示层的统一压缩形态）。

    字段是 D2 定案的最小交集；``version`` 为**显示串**（舞萌代名 / 中二
    CN 批次名或日服代名），各游戏适配器自行取口径，不做数据换算。
    """

    game: GameId
    song_id: int
    title: str
    artist: str = ""
    category: str = ""
    version: str = ""
    aliases: list[str] = field(default_factory=list)
    cover_key: str | None = None
    """封面缓存键（``<game>/<曲绘标识>`` 形态；C1 文本面不消费，字段随
    D2 定案落位，渲染接入（C2）起使用）。"""


@runtime_checkable
class GameAdapter(Protocol):
    """游戏适配器协议：跨游戏指令分派层消费的最小查询面。

    声明式属性 + 异步查询方法；实现方 = 舞萌 :class:`~core.games.registry`
    注册的薄包装（现有 ``song_service``/``score_service`` 服务零破坏包一层）
    与中二查歌服务适配。新增能力域时在此扩方法并给两侧实现——协议保持
    「两侧都真有消费方」的最小交集，禁止预留无人调用的方法。
    """

    game: GameId
    zh_name: str
    """面向用户的游戏显示名（文案单源 :data:`GAME_DISPLAY`，实现方引用）。"""

    async def brief_of(self, song_id: int) -> "SongBrief | None":
        """按曲 id 取条目；不存在返回 None。"""
        ...

    async def briefs_by_title(self, keyword: str) -> "list[SongBrief]":
        """标题子串查歌（大小写不敏感、精确命中置顶，对齐舞萌语义）。"""
        ...

    async def briefs_by_artist(self, artist: str) -> "list[SongBrief]":
        """曲师查歌（精确匹配）。"""
        ...

    async def briefs_by_bpm(self, minimum: float, maximum: float) -> "list[SongBrief]":
        """BPM 查歌（闭区间）。"""
        ...

    async def briefs_by_level_value(
        self, min_ds: float, max_ds: float
    ) -> "list[SongBrief]":
        """定数查歌（闭区间；宿主谱面任一定数落入即命中）。"""
        ...

    async def briefs_for_name(self, name: str) -> "list[SongBrief]":
        """别名/标题/数字 id 定位（「是什么歌」语义）。"""
        ...

    async def aliases_of(self, song_id: int) -> "tuple[list[str], list[str]]":
        """曲目别名 ``(native, inherited)``：当前游戏原生 > 跨游戏继承
        （core.work 读时继承单源；不存在返回 ``([], [])``）。"""
        ...
