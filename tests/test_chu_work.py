"""同曲匹配纯算法测试（纯 pytest；导入放函数内）。

规则（D7，宁可漏合绝不误合）：norm_title 相等 **且** 曲师归一交集非空。
"""


def test_normalize_artist_strips_brackets():
    """曲师归一：剥全部「」出处段 + 分隔切署名单元（中二署名常带出处）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.work import normalize_artist

    assert normalize_artist("ClariS「リコリス・リコイル」") == {"claris"}
    assert normalize_artist("nora2r") == {"nora2r"}
    assert normalize_artist("A / B") == {"a", "b"}
    assert normalize_artist("曲師 feat. 歌手") == {"曲師", "歌手"}
    # 署名全在「」内 → 空集（与任何集合无交集 = 宁可漏合）
    assert normalize_artist("「オールオケ」") == set()


def test_artist_overlap():
    """交集判定：单元相等即算；舞萌曲师与中二带出处署名可对上。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.work import artist_overlap

    assert artist_overlap("ClariS", "ClariS「リコリス・リコイル」")
    assert not artist_overlap("ClariS", "LiSA")
    assert not artist_overlap("ClariS", "「ClariS」")  # 归一后空集 → 无交集


def test_norm_title_matches_maimai_side():
    """norm_title 与舞萌侧 songdb.norm_title 同规则（枢纽 join 一致性）。"""
    from nonebot_plugin_awmc_helper.core.songdb import norm_title as maimai_norm
    from nonebot_plugin_awmc_helper.core.games.chunithm.work import norm_title

    for title in ("ALIVE", "ＢＢＫＫ ｂｋ！！", "チルノのパーフェクトさんすう教室"):
        assert norm_title(title) == maimai_norm(title)


def test_match_pairs_requires_both_conditions():
    """双条件：同名不同师不挂、同名同师挂、异名同师不挂。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm.work import (
        WorkCandidate,
        match_pairs,
    )

    mai = [
        WorkCandidate("maimai", 100, "ALIVE", "ClariS"),
        WorkCandidate("maimai", 200, "ALIVE", "LiSA"),  # 同名不同师
        WorkCandidate("maimai", 300, "Silver Sky", "P*Light"),
    ]
    chu = [
        WorkCandidate("chunithm", 2490, "ALIVE", "ClariS「リコリス・リコイル」"),
        WorkCandidate("chunithm", 2400, "ALIVE", "nano.RIPE"),
        WorkCandidate("chunithm", 2500, "silver  sky", "P*Light"),  # norm 后同名
    ]
    pairs = match_pairs(mai, chu)
    got = {(a.song_id, b.song_id) for a, b in pairs}
    assert got == {(100, 2490), (300, 2500)}  # (200, 2400) 双条件缺曲师不挂
