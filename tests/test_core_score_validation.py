"""core/score_validation：数据源异常成绩行的统一防御。"""

from mocks import make_score


def test_normal_score_rejects_dx_score_over_chart_limit():
    """水鱼孤儿宴谱折叠为普通 DX BASIC：不按数值猜宴谱，只拒绝伪普通行。"""
    from maimai_py import SongType, LevelIndex

    from nonebot_plugin_awmc_helper.core.score_validation import (
        score_validation_reason,
    )

    score = make_score(
        11516,
        li=LevelIndex.BASIC,
        song_type=SongType.DX,
        dx_score=2871,
        dx_max=735,
    )
    assert "超出谱面上限" in (score_validation_reason(score) or "")


def test_utage_requires_six_digit_diff_id():
    """宴谱身份必须由六位 diff_id 明确表达，不能落在普通 id 空间。"""
    from maimai_py import SongType, LevelIndex

    from nonebot_plugin_awmc_helper.core.score_validation import (
        score_validation_reason,
    )

    missing_id = make_score(11516, song_type=SongType.UTAGE)
    valid = make_score(
        111516,
        li=LevelIndex.BASIC,
        song_type=SongType.UTAGE,
        dx_score=2871,
        dx_max=3807,
        ach=101.0,
    )
    assert "缺少六位 diff_id" in (score_validation_reason(missing_id) or "")
    assert score_validation_reason(valid) is None


def test_six_digit_id_cannot_enter_normal_type():
    """即使数据源误标普通类型，六位宴谱 id 也不能进入普通谱成绩。"""
    from maimai_py import SongType

    from nonebot_plugin_awmc_helper.core.score_validation import (
        score_validation_reason,
    )

    score = make_score(111516, song_type=SongType.DX, dx_score=2000, dx_max=3000)
    assert "六位宴谱 id" in (score_validation_reason(score) or "")


def test_achievement_caps_differ_by_chart_type():
    """普通谱上限 101%，buddy 合计宴谱上限 202%。"""
    from maimai_py import SongType

    from nonebot_plugin_awmc_helper.core.score_validation import (
        score_validation_reason,
    )

    normal = make_score(199, ach=101.1, song_type=SongType.DX)
    utage = make_score(100199, ach=150.0, song_type=SongType.UTAGE)
    assert "超出上限 101%" in (score_validation_reason(normal) or "")
    assert score_validation_reason(utage) is None
