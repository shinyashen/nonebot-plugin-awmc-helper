"""中二数据层枚举与模型测试（纯 pytest；D16 禁 nonebug/fake.py）。

值域对照落雪 payload 与 Rikka ``_schema.py``；rating 色档阈值对照 Rikka
painters/chunithm/_config.py 实测口径。导入放函数内（顶层 import 会在
nonebug 初始化前触发插件包加载）。
"""

import chu_fixtures


def test_difficulty_values():
    """难度枚举与落雪 payload 数字一一对应（勿自造）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import enums as chu_enums

    assert chu_enums.ChuDifficulty.BASIC.value == 0
    assert chu_enums.ChuDifficulty.ADVANCED.value == 1
    assert chu_enums.ChuDifficulty.EXPERT.value == 2
    assert chu_enums.ChuDifficulty.MASTER.value == 3
    assert chu_enums.ChuDifficulty.ULTIMA.value == 4
    assert chu_enums.ChuDifficulty.WORLDS_END.value == 5
    assert int(chu_enums.ChuDifficulty.WORLDS_END) == 5


def test_clear_fc_chain_rank_domains():
    """clear/fc/fullchain/rank 值域 = 落雪字符串口径（Rikka 同款）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import enums as chu_enums

    assert chu_enums.ChuClearType.BRAVE.value == "brave"
    assert chu_enums.ChuClearType.CATASTROPHY.value == "catastrophy"
    assert {t.value for t in chu_enums.ChuFullComboType} == {
        "alljusticecritical",
        "alljustice",
        "fullcombo",
    }
    assert {t.value for t in chu_enums.ChuFullChainType} == {"fullchain", "fullchain2"}
    assert chu_enums.ChuRankType.SSSP.value == "sssp"
    assert chu_enums.ChuRankType.D.value == "d"


def test_rating_color_thresholds():
    """rating 10 色档：降序取首个达标档；低于全部阈值回落 green。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import enums as chu_enums

    assert chu_enums.rating_color(17.5) == "rainbow"
    assert chu_enums.rating_color(16.0) == "platinum"
    assert chu_enums.rating_color(15.25) == "gold"
    assert chu_enums.rating_color(14.5) == "silver"
    assert chu_enums.rating_color(13.25) == "bronze"
    assert chu_enums.rating_color(12.0) == "murasaki"
    assert chu_enums.rating_color(10.0) == "red"
    assert chu_enums.rating_color(7.0) == "orange"
    assert chu_enums.rating_color(4.0) == "green"
    assert chu_enums.rating_color(0.0) == "green"
    assert chu_enums.rating_color(-1.0) == "green"


def test_version_tables():
    """版本表：CN 码显示映射（2026-12-03 逐曲对拍定案）+ 日服 22 代序。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import enums as chu_enums

    assert chu_enums.cn_version_name(22000) == "CHUNITHM LUMINOUS"
    assert chu_enums.cn_version_name(24000) == "CHUNITHM X-VERSE"
    assert chu_enums.cn_version_name(15500) == "CHUNITHM PARADISE LOST"
    assert chu_enums.cn_version_name(None) is None
    assert chu_enums.cn_version_name(99999) is None  # 未知码禁猜
    order = chu_enums.JP_VERSION_ORDER
    assert order[:2] == ("無印", "PLUS")
    assert order[-2:] == ("X-VERSE-X", "Mate")
    assert chu_enums.jp_version_index("LUMINOUS") == 16
    assert chu_enums.jp_version_index("未知代") is None


def test_song_model_from_payload():
    """曲/谱模型反序列化：普通谱与 WE 谱可选键（origin_id/kanji/star）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import models as chu_models

    payload = chu_fixtures.make_chu_lxns_songs()
    songs = [chu_models.ChuSong.model_validate(s) for s in payload["songs"]]
    bkk = next(s for s in songs if s.id == 3)
    assert bkk.title == "B.B.K.K.B.K.K."
    assert bkk.genre == "其他游戏"  # 落雪中文分类
    assert bkk.bpm == 170
    assert len(bkk.difficulties) == 5  # 含 Ultima，无 WE
    assert bkk.difficulties[0].note_designer == "ロシェ＠ペンギン"
    assert bkk.difficulties[0].notes.tap == 219
    assert not bkk.locked
    we_entry = next(s for s in songs if s.id == 8020)
    we_chart = we_entry.difficulties[0]
    assert we_chart.is_we
    assert we_chart.kanji == "戻"
    assert we_chart.star == 4
    assert we_chart.origin_id == 3  # 归原曲展示的宿主 id
    assert we_chart.level_value == 0  # WE 无定数（源值原样）


def test_score_bests_player_models():
    """成绩/构成/玩家模型（Rikka 口径，C2 查分消费）。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import enums as chu_enums
    from nonebot_plugin_awmc_helper.core.games.chunithm import models as chu_models

    score = chu_models.ChuScore.model_validate(
        {
            "id": 3,
            "level_index": 3,
            "score": 1008500,
            "rating": 15.84,
            "clear": "catastrophy",
            "full_combo": "alljusticecritical",
            "full_chain": "fullchain",
            "rank": "sssp",
            "song_name": "B.B.K.K.B.K.K.",
            "level": "13+",
        }
    )
    assert score.clear == chu_enums.ChuClearType.CATASTROPHY
    assert score.full_combo == chu_enums.ChuFullComboType.AJC
    assert score.full_chain == chu_enums.ChuFullChainType.FULLCHAIN
    assert score.rank == chu_enums.ChuRankType.SSSP

    bests = chu_models.ChuBests(
        bests=[score],
        selections=[score],
        new_bests=[score],
    )
    assert bests.rating == 15.84 * 3  # 三池浮点和（展示取整归调用方）

    player = chu_models.ChuPlayer.model_validate(
        {
            "name": "テスト",
            "rating": 16.5,
            "friend_code": 1234567890,
            "level": 120,
            "class_emblem": {"base": 4, "medal": 3},
            "over_power": 15.2,
            "trophy": {"id": 1, "name": "NEW COMER"},
        }
    )
    assert player.class_emblem.base == 4
    assert player.trophy is not None
    assert player.trophy.name == "NEW COMER"


def test_trophy_required_model():
    """称号结构化 required（C5 判定消费）：嵌套 songs 列表。"""
    from nonebot_plugin_awmc_helper.core.games.chunithm import models as chu_models

    trophy = chu_models.ChuTrophy.model_validate(
        {
            "id": 100,
            "name": "MASTER 15 HARD 製覇",
            "color": "gold",
            "required": [
                {
                    "difficulties": [3],
                    "rank": "aa",
                    "full_combo": None,
                    "songs": [{"id": 3, "title": "B.B.K.K.B.K.K."}],
                }
            ],
        }
    )
    assert trophy.required is not None
    req = trophy.required[0]
    assert req.difficulties == [3]
    assert req.songs is not None
    assert req.songs[0].id == 3
