"""成绩行基础校验：隔离数据源返回的跨谱面与不可能成绩。

谱面身份仍以 ``Score.type`` + ``Score.id`` + ``level_index`` 为准；本模块不根据
数值猜宴谱。宴谱必须保留六位 ``diff_id`` 并交由宴谱链路，普通谱则拒绝超过
对应谱面物量上限或达成率上限的异常记录。
"""

from collections.abc import Iterable

from nonebot import logger
from maimai_py import SongType, ScoreExtend

from ..constants import UTAGE_ID_BASE

_ACHIEVEMENT_LIMIT = 101.0
_BUDDY_UTAGE_ACHIEVEMENT_LIMIT = 202.0
_ACHIEVEMENT_EPSILON = 1e-6


def score_validation_reason(score: ScoreExtend) -> str | None:
    """返回成绩行不可信原因；合法行返回 None。

    - 宴谱必须是六位 diff_id，普通谱必须处于 SD/DX id 空间；
    - 达成率不得超过普通谱 101%（buddy 宴谱 202%）；
    - DX 分不得为负，也不得超过该谱面的物量上限。
    """
    if score.type == SongType.UTAGE:
        if score.id < UTAGE_ID_BASE:
            return "宴谱记录缺少六位 diff_id"
        achievement_limit = _BUDDY_UTAGE_ACHIEVEMENT_LIMIT
    else:
        if score.id >= UTAGE_ID_BASE:
            return "六位宴谱 id 被标记为普通谱"
        achievement_limit = _ACHIEVEMENT_LIMIT

    achievements = score.achievements
    if achievements is not None and not (
        -_ACHIEVEMENT_EPSILON
        <= achievements
        <= achievement_limit + _ACHIEVEMENT_EPSILON
    ):
        return f"达成率 {achievements:.4f}% 超出上限 {achievement_limit:.0f}%"

    dx_score = score.dx_score
    if dx_score is None:
        return None
    if dx_score < 0:
        return f"DX 分为负数（{dx_score}）"
    dx_limit = score.level_dx_score
    if dx_limit is not None and dx_limit > 0 and dx_score > dx_limit:
        return f"DX 分 {dx_score} 超出谱面上限 {dx_limit}"
    return None


def filter_valid_scores(
    scores: Iterable[ScoreExtend], *, context: str = "成绩查询"
) -> list[ScoreExtend]:
    """过滤不可信成绩行；每条异常只留下可供排障的诊断日志。"""
    valid: list[ScoreExtend] = []
    for score in scores:
        reason = score_validation_reason(score)
        if reason is None:
            valid.append(score)
            continue
        logger.warning(
            f"{context}：忽略异常成绩 id={score.id} type={score.type.value} "
            f"title={score.title!r} level_index={score.level_index.value}：{reason}"
        )
    return valid
