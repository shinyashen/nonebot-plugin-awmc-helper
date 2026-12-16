"""成绩行谱面元数据校准：统一以当前规范表视图为准。

成绩源返回的 ``ScoreExtend`` 可能携带旧曲库缓存中的 ``version`` /
``level_value`` / 物量上限，而 ``dx_rating`` 已是服务端按新数据算出的值。
所有成绩输出在进入业务和渲染前都必须经过本模块，避免同一行混用两套谱面元数据。
"""

import dataclasses
from collections.abc import Iterable

from maimai_py import Song, SongType, ScoreExtend

from .songs import song_service
from .songdb import Scope
from ..constants import root_song_id


async def canonicalize_scores(
    scores: Iterable[ScoreExtend],
    scope: Scope,
    *,
    songs: list[Song] | None = None,
) -> list[ScoreExtend]:
    """回填成绩行的规范谱面元数据，保留成绩本身与服务端 RA。

    ``songs`` 可传入调用方已持有的当前视图行（minfo 单曲路径），缺省按
    ``scope`` 读取完整当前视图。宴谱不在 B50 范围，保持源对象不动。
    """
    rows = list(scores)
    if not rows:
        return rows
    if songs is None:
        songs = await (
            song_service.jp_all() if scope == "jp" else song_service.get_all()
        )
    by_root = {song.id: song for song in songs}
    canonical_by_id: dict[int, ScoreExtend] = {}

    def canonical(score: ScoreExtend) -> ScoreExtend:
        cached = canonical_by_id.get(id(score))
        if cached is not None:
            return cached
        if score.type == SongType.UTAGE:
            canonical_by_id[id(score)] = score
            return score
        song = by_root.get(root_song_id(score.id))
        if song is None:
            canonical_by_id[id(score)] = score
            return score
        diff = song.get_difficulty(score.type, score.level_index)
        if diff is None:
            canonical_by_id[id(score)] = score
            return score
        level_dx_score = (
            diff.tap_num
            + diff.hold_num
            + diff.slide_num
            + diff.touch_num
            + diff.break_num
        ) * 3
        normalized = dataclasses.replace(
            score,
            title=song.title,
            version=diff.version,
            level=diff.level,
            level_value=diff.level_value,
            level_dx_score=level_dx_score,
        )
        canonical_by_id[id(score)] = normalized
        return normalized

    return [canonical(score) for score in rows]
