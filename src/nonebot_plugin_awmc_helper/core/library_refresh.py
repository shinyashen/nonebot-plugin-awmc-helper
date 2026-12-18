"""跨游戏曲库刷新编排。

`刷新歌曲库` 运维入口必须同时重建舞萌与中二规范表。两套管线写同一个
SQLite 文件，顺序执行以避免写锁争用；任一游戏失败只记录该侧结果，不阻止
另一侧继续刷新。
"""

from __future__ import annotations

from nonebot import logger

from . import songs, chunithm_db


async def refresh_all_games() -> dict[str, dict]:
    """顺序刷新舞萌与中二规范表，返回两侧各自的统计结果。"""
    results: dict[str, dict] = {}
    try:
        results["maimai"] = await songs.full_refresh()
    except Exception:
        logger.exception("歌曲库刷新：舞萌规范表刷新失败")
        results["maimai"] = {}
    try:
        results["chunithm"] = await chunithm_db.refresh()
    except Exception:
        logger.exception("歌曲库刷新：中二规范表刷新失败")
        results["chunithm"] = {}
    return results
