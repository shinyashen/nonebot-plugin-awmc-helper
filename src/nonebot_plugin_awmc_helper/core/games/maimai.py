"""舞萌DX 游戏适配器（D13 零破坏）：现有 song 服务外面包一层薄接口。

只做「曲对象 → :class:`~core.games.protocol.SongBrief`」的查询压缩与转发，
全部查询语义（日服 fallback、条目展开、别名合并）仍以 ``core.songs`` 为
唯一事实源——本适配器不新增任何行为，舞萌既有指令链路也不经此（保持原
路径），消费方是多游戏分派层与未来跨游戏通用设施（C4 猜歌池等）。
"""

from ..songs import song_service
from .protocol import GameId, SongBrief
from ...constants import GENRE_TO_ZH, version_zh


def brief_of_song(game: GameId, song, *, aliases: list[str] | None = None) -> SongBrief:
    """舞萌曲对象 → SongBrief（曲级根 id；展示名口径与查歌文本一致）。"""
    return SongBrief(
        game=game,
        song_id=song.id,
        title=song.title,
        artist=song.artist,
        category=GENRE_TO_ZH.get(song.genre, str(song.genre)),
        version=version_zh(song.version),
        aliases=list(aliases or song.aliases or []),
    )


class MaimaiAdapter:
    """舞萌DX 适配器：:class:`~core.games.protocol.GameAdapter` 协议实现。

    查询域默认 CN 运行时视图（插件「国服为主、日服补充」既定口径）；搜索
    域排宴谱等细节由 ``song_service._songs_of_scope`` 的既有语义承载。
    """

    game: GameId = "maimai"
    zh_name = "舞萌DX"

    async def brief_of(self, song_id: int) -> SongBrief | None:
        song = await song_service.by_id(song_id)
        return brief_of_song(self.game, song) if song is not None else None

    async def briefs_by_title(self, keyword: str) -> list[SongBrief]:
        songs = await song_service.by_title_fuzzy(keyword)
        return [brief_of_song(self.game, s) for s in songs]

    async def briefs_by_artist(self, artist: str) -> list[SongBrief]:
        songs = await song_service.by_artist(artist)
        return [brief_of_song(self.game, s) for s in songs]

    async def briefs_by_bpm(self, minimum: float, maximum: float) -> list[SongBrief]:
        songs = await song_service.by_bpm(minimum, maximum)
        return [brief_of_song(self.game, s) for s in songs]

    async def briefs_by_level_value(
        self, min_ds: float, max_ds: float
    ) -> list[SongBrief]:
        songs = await song_service.by_level_value(min_ds, max_ds)
        return [brief_of_song(self.game, s) for s in songs]

    async def briefs_for_name(self, name: str) -> list[SongBrief]:
        songs = await song_service.by_alias(name)
        return [brief_of_song(self.game, s) for s in songs]

    async def aliases_of(self, song_id: int) -> tuple[list[str], list[str]]:
        aliases = await song_service.aliases_of(song_id)
        return (list(aliases) if aliases is not None else []), []
