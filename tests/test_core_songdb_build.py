"""core/songdb 合并管线：rebuild 入库、缺失/删除规则、pending、外部源。

断言值全部取自 tests/data/snapshots/ 真实快照（2026-09-29 取材）的派生结果；
外部源合并机制类用例的临时文档为构造 fixture（测机制不测数据，已注明）。
"""

import copy
import json

import pytest
from songdb_fixtures import (
    make_lxns,
    make_all_data,
    make_dschange,
    make_divingfish,
    make_otoge_live,
    make_pending_item,
    make_otoge_deleted,
    make_pending_revealed,
)


@pytest.fixture
async def db(tmp_path):
    """独立临时数据库。"""
    from nonebot_plugin_awmc_helper.core import store

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    yield store
    store.set_db_file(None)


def full_payloads(**overrides):
    payloads = {
        "maimaiinfo": make_all_data(),
        "dschange": make_dschange(),
        "otoge_db": make_otoge_live(),
        "otoge_deleted": make_otoge_deleted(),
        "lxns": make_lxns(),
        "divingfish": make_divingfish(),
    }
    payloads.update(overrides)
    return payloads


@pytest.mark.asyncio
async def test_rebuild_full_union(db):
    """全量重建：并集入库、组级版本、日期规则、封面、宴字段、定数历史。"""
    from nonebot_plugin_awmc_helper.core import songdb

    result = await songdb.rebuild(full_payloads())
    state = await songdb.State.load()
    # 并集：快照 14 根曲 − 青春コンプレックス（maimaiinfo 滞留 × otoge 已下架
    # 20260807）− 12 レーザービーム（from=未知、otoge 现役/下架皆无）−
    # 1396 テリトリーバトル（UNiVERSE PLUS、otoge 亦无——两首均为真实无记录
    # 删除）+ 构造国服限定 9002 = 12
    assert result["songs"] == 12
    assert result["removed"] == 3
    assert set(result["removed_ids"]) == {12, 1396, 1634}
    # closed-world（2026-10-24 定案）：标题不在 otoge 现役集 = JP 已移除，
    # maimaiinfo 机台全集的「在列」不构成反证
    assert 12 not in state.songs
    assert 1396 not in state.songs
    # 构造国服限定曲（日侧无）：version=None、version_cn=25500
    g = state.groups[(9002, "sd")]
    assert g.version is None
    assert g.version_cn == 25500
    # 日服限定组（199 DX＝チルノ CiRCLE 重制，国服源无）：version=26000、version_cn=None
    g = state.groups[(199, "dx")]
    assert g.version == 26000
    assert g.version_cn is None
    # increments 新曲组（10267 Ignite Infinity，CiRCLE PLUS 登场）：version=26500
    assert state.groups[(267, "dx")].version == 26500
    assert state.groups[(267, "dx")].version_cn is None
    # 组级版本：8 True Love Song SD 来自 from（maimai）；version_cn 取组内谱面值
    assert state.groups[(8, "sd")].version == 10000
    assert state.groups[(8, "sd")].version_cn == 10000
    # 落雪 CN 本地 id（BLACK ROSE 落雪 1001 ↔ 水鱼/日服 11001）正常合流
    assert state.songs[1001].title == "BLACK ROSE"
    assert state.groups[(1001, "dx")].version_cn == 20000
    # 日期规则（当前 otoge 现役 payload 已不含 date_added，只保留 release）：
    # sd/dx 无可得日期 → None；宴 = release（复活日）优先
    assert state.groups[(8, "sd")].date is None
    assert state.groups[(199, "utage")].date == 231225
    assert state.groups[(1355, "utage")].date == 230914
    # 封面（otoge-db 唯一来源）与宴字段
    assert state.songs[8].image_url == "c7cfd8a91e0436ac.png"
    utage = state.charts[(199, "utage", 0)]
    assert utage.kanji == "蛸"
    assert utage.comment == "パーフェクトホールド教室"
    assert not utage.is_buddy
    # buddy 宴左右物量（[協]ラグトレイン，otoge/all_data/lxns 三源同值）
    buddy = state.charts[(1355, "utage", 1)]
    assert buddy.is_buddy
    assert buddy.notes_left is not None
    assert buddy.notes_right is not None
    assert json.loads(buddy.notes_left) == [183, 76, 53, 164, 173]
    assert json.loads(buddy.notes_right) == [172, 63, 53, 102, 216]
    # 主物量不变式：buddy 行主列 ≡ 左右之和（dx 星按主物量算 max DX）
    assert (
        buddy.notes_tap,
        buddy.notes_hold,
        buddy.notes_slide,
        buddy.notes_touch,
        buddy.notes_break,
    ) == (355, 139, 106, 266, 389)
    # 定数历史（变化点）与宴推导值：8 BASIC 自初代 4.0（旧框历史恢复）、
    # UNiVERSE PLUS 4.0→5.0；蛸宴标级 12+? 推导 12.7
    assert state.history_of(8, "sd", 0) == [(10000, 4.0), (22500, 5.0)]
    assert state.history_of(199, "utage", 0) == [(24000, 12.7)]
    # 标准 JSON 与指纹已生成
    doc = await db.kv_get("songdb_json")
    assert doc["8"]["sheets"]["sd"]["version_cn"] == 10000
    # 01 文档线格式：自登场版本（DX 初代）起 14 值，UNiVERSE PLUS 起变 5.0
    assert doc["8"]["sheets"]["sd"]["contents"][0]["level"] == [4.0] * 5 + [5.0] * 9
    assert doc["8"]["sheets"]["sd"]["contents"][0]["notes"] == [63, 23, 8, 0, 2]
    # 宴为单元素标级浮点列表
    assert doc["199"]["sheets"]["utage"]["contents"][0]["level"] == [12.7]
    fp = songdb.CURRENT_FINGERPRINT
    assert fp is not None
    assert len(fp) == 32
    # 国服当前版本 = max(version_cn) = 25500（PRiSM PLUS，快照时点）
    assert state.cn_current_version() == 25500


@pytest.mark.asyncio
async def test_cn_derivation_and_fallback(db):
    """国服定数推导：≤ 国服版本末值；同步上线曲走首值兜底（§5.3）。

    真实锚：239 System "Z" Re:MASTER 在 CiRCLE PLUS 由 14.0→14.2，国服
    （PRiSM PLUS）仍为 14.0——落雪实测与推导一致。
    """
    from nonebot_plugin_awmc_helper.core.songdb import State, rebuild, cn_level_value

    await rebuild(full_payloads())
    state = await State.load()
    assert state.history_of(239, "sd", 4) == [
        (21000, 13.9),
        (21500, 14.0),
        (26500, 14.2),
    ]
    assert state.resolve_chart_level(239, "sd", 4) == 14.2  # JP 最新
    assert state.resolve_chart_level(239, "sd", 4, version=25500) == 14.0  # 国服视角
    assert cn_level_value(state.history_of(239, "sd", 4), 25500) == 14.0
    # carry-forward 边界：早于首行 → None（该版本尚无此谱面）
    assert state.resolve_chart_level(239, "sd", 4, version=20000) is None
    # 国服推导的首值兜底：区间无值取日服首值（同步上线的曲，§5.3 已验证 20/20）
    assert cn_level_value(state.history_of(239, "sd", 4), 20000) == 13.9


def test_cn_merged_package_uses_later_component_level():
    """舞萌DX2027 归属码 26000，但定数取 CiRCLE PLUS 26500 的最终值。

    真实锚：Zitronectar DX MASTER 在 CiRCLE PLUS 为 14.4。
    """
    from maimai_py import SongType, LevelIndex

    from nonebot_plugin_awmc_helper.core.songdb import State, all_songs

    state = State()
    state.song(1823).title = "Zitronectar"
    state.group(1823, "dx").version_cn = 26000
    state.chart(1823, "dx", LevelIndex.MASTER.value)
    state.set_history(
        1823,
        "dx",
        LevelIndex.MASTER.value,
        [(25500, 14.3), (26500, 14.4)],
    )

    (song,) = all_songs(state, "cn")
    (diff,) = song.get_difficulties(SongType.DX)
    assert diff.level_value == 14.4
    assert diff.version == 26000  # 卡片归属仍是国服合并包


@pytest.mark.asyncio
async def test_cn_missing_and_restore(db):
    """CN 缺失/恢复：双源消失置 NULL 且历史保留；单源消失不动；回归直接回填。"""
    from nonebot_plugin_awmc_helper.core import songdb

    await songdb.rebuild(full_payloads())
    # 双源同时失去 9002 → 国服下架（version_cn 置 NULL），记录保留（日服无 → 整曲删除）
    await songdb.rebuild(
        full_payloads(
            lxns=make_lxns(drop_ids={9002}), divingfish=make_divingfish(drop_ids={9002})
        )
    )
    state = await songdb.State.load()
    assert 9002 not in state.songs  # JP 也无 → 两侧皆无才删
    # 单源消失（仅水鱼）不动作
    await songdb.rebuild(full_payloads(divingfish=make_divingfish(drop_ids={9002})))
    # 回归：国服重新上架 → version_cn 回填
    await songdb.rebuild(full_payloads())
    state = await songdb.State.load()
    assert state.groups[(9002, "sd")].version_cn == 25500


@pytest.mark.asyncio
async def test_jp_missing_and_cn_absence_delete(db):
    """缺失矩阵：一侧缺失保留、两侧信号皆无删除；JP 历史不受 CN 波动影响。"""
    from nonebot_plugin_awmc_helper.core import songdb

    await songdb.rebuild(full_payloads())
    # 日服限定组（199 DX）：国服源始终无 → version_cn=None，记录与 JP 定数历史保留
    state = await songdb.State.load()
    g = state.groups[(199, "dx")]
    assert g.version == 26000
    assert g.version_cn is None
    assert state.history_of(199, "dx", 0) == [(26000, 3.0)]
    # 国服在列曲（9002）双源同时消失：JP 也无 → 两侧信号皆无 → 整曲删除
    await songdb.rebuild(
        full_payloads(
            lxns=make_lxns(drop_ids={9002}), divingfish=make_divingfish(drop_ids={9002})
        )
    )
    state = await songdb.State.load()
    assert 9002 not in state.songs
    # JP 侧波动不影响其余曲（8 仍在且历史完好）
    assert state.history_of(8, "sd", 0) == [(10000, 4.0), (22500, 5.0)]


@pytest.mark.asyncio
async def test_cn_baseline_history_for_cn_first_song(db):
    """CN 先行曲（maimaiinfo 无历史）以落雪实测退化为 version_cn 锚单行。

    魔法仕掛けのファンタジア 12025 形态：CN 视图原本标级/定数恒 "?"/0.0
    （定数历史只来自 maimaiinfo dschange）；基线写入后标级由定数推导，
    maimaiinfo 跟进时 apply_jp 的 set_history 以真实历史整行替换。
    """
    from nonebot_plugin_awmc_helper.core import songdb

    await songdb.rebuild(full_payloads())
    state = await songdb.State.load()
    # 构造国服限定 9002：落雪 level_value=7.2、version_cn=25500
    assert state.history_of(9002, "sd", 0) == [(25500, 7.2)]
    song = songdb.build_song(state, 9002, "cn")
    assert song is not None
    diff = song.get_difficulties()[0]
    assert diff.level == "7"
    assert diff.level_value == 7.2
    # 落雪重测纠偏：同构单行值刷新
    await songdb.rebuild(full_payloads())
    state = await songdb.State.load()
    assert state.history_of(9002, "sd", 0) == [(25500, 7.2)]


@pytest.mark.asyncio
async def test_rebuild_drops_unreleased_cn_song(db):
    """重建级：仅落雪预注册（未上线）的曲 → CN 不在列 + JP 无源 → 整曲不入；
    上线日（release_date 翻过去）后重建自动回填。"""

    from nonebot_plugin_awmc_helper.core import songdb

    payloads = full_payloads()
    # 「未来上线日」用远期常量：写死临近日期会被真实时钟翻过去（2026-11-13
    # 实测 2026-11-11 已成过去时，未上线形态变上线形态）
    future = {
        "id": 1876,
        "title": "Retribution ～ Cycle of Redemption ～",
        "artist": "x",
        "genre": "maimai",
        "bpm": 200,
        "release_date": "2099-12-31",
        "difficulties": {
            "dx": [
                {
                    "type": "dx",
                    "difficulty": 0,
                    "level": "6",
                    "level_value": 6.5,
                    "version": 25506,
                }
            ]
        },
    }
    payloads["lxns"]["songs"].append(future)
    await songdb.rebuild(payloads)
    state = await songdb.State.load()
    assert 1876 not in state.songs  # CN 预注册不算在列、JP 无源 → 不入库
    # 上线：日期翻过去 → 回填
    payloads2 = full_payloads()
    future2 = dict(future, release_date="2026-10-01")
    payloads2["lxns"]["songs"].append(future2)
    await songdb.rebuild(payloads2)
    state = await songdb.State.load()
    assert 1876 in state.songs
    g = state.groups[(1876, "dx")]
    assert g.version_cn == 25506
    # 标级/定数基线（CN 先行形态）
    assert state.history_of(1876, "dx", 0) == [(25506, 6.5)]


@pytest.mark.asyncio
async def test_closed_world_cn_keeps_jp_removed(db):
    """closed-world：JP 移除（otoge 标题缺席）而国服在列 → JP 版本列置 NULL、
    国服列与曲保留（人マニア形态：JP 已删・CN 在列，§2.17 逐源可用性）。"""
    from nonebot_plugin_awmc_helper.core import songdb

    payloads = full_payloads()
    # 构造：True Love Song 从 otoge 现役表移除（CN 仍在列）
    payloads["otoge_db"] = [
        m for m in payloads["otoge_db"] if m.get("title") != "True Love Song"
    ]
    await songdb.rebuild(payloads)
    state = await songdb.State.load()
    assert 8 in state.songs
    g = state.groups[(8, "sd")]
    assert g.version is None  # JP 移除
    assert g.version_cn == 10000  # 国服在列保留


@pytest.mark.asyncio
async def test_closed_world_utage_group(db):
    """closed-world 宴组：宿主标题不在现役宴宿主集 → 宴组 JP 版本置 NULL；
    宿主 sd/dx 现役在列不受影响（下架粒度 = 单张宴谱，§2.17）。"""
    from nonebot_plugin_awmc_helper.core import songdb

    payloads = full_payloads()
    # 构造：[蛸]チルノのパーフェクトさんすう教室 宴条目从现役表移除（宿主仍现役）
    payloads["otoge_db"] = [
        m
        for m in payloads["otoge_db"]
        if not (m.get("lev_utage") and "チルノ" in (m.get("title") or ""))
    ]
    await songdb.rebuild(payloads)
    state = await songdb.State.load()
    assert state.groups[(199, "utage")].version is None
    # 宿主本体现役：sd/dx 组不动
    assert state.groups[(199, "sd")].version == 12000
    assert state.groups[(199, "dx")].version == 26000


@pytest.mark.asyncio
async def test_source_failure_tolerated(db):
    """单源失败：该源列不动、不做缺省同步（落雪失败时 version_cn 保持）。"""
    from nonebot_plugin_awmc_helper.core import songdb

    await songdb.rebuild(full_payloads())
    await songdb.rebuild(full_payloads(lxns=None, divingfish=None))
    state = await songdb.State.load()
    assert state.groups[(8, "sd")].version_cn == 10000  # 未被误清
    assert 9002 in state.songs
    # maimaiinfo 失败：otoge 充实跳过，JP/CN 列保持
    await songdb.rebuild(full_payloads(maimaiinfo=None, dschange=None))
    state = await songdb.State.load()
    assert state.groups[(8, "sd")].version == 10000
    # otoge 双文件失败：closed-world 主信号缺席 → maimaiinfo 在列回落
    # （机台全集口径宁滥勿删，无记录删除曲暂回潮、下轮恢复后自愈）
    await songdb.rebuild(full_payloads(otoge_db=None, otoge_deleted=None))
    state = await songdb.State.load()
    assert 12 in state.songs
    assert state.groups[(8, "sd")].version == 10000


# ---------------------------------------------------------------------------
# 复活/轮换码覆盖（2026-10-24）：条目取材真实场景——Can Do（2026-10-16 MAGiCAL
# 复活，maimaiinfo/otoge 字段照抄上游实值）、居並ぶ穀物（2026-10-02 MAGiCAL SD
# 追加）、[宴]Oshama（2023-10 轮换回归）；谱面列表为机制测试最小化裁剪。
# ---------------------------------------------------------------------------

_CAN_DO_INFO = {
    "type": "SD",
    "ds": [4.0, 6.8, 9.0, 11.8],
    "level": ["4", "6", "9", "11+"],
    "charts": [{"notes": [135, 6, 3, 7], "charter": "-"}],
    "basic_info": {
        "title": "Can Do",
        "artist": "GRANRODEO [PV]",
        "genre": "流行&动漫",
        "bpm": "200",
        "from": "maimai ORANGE PLUS",
    },
}
_CAN_DO_OTOGE = {
    "title": "Can Do",
    "artist": "GRANRODEO",
    "catcode": "POPS＆アニメ",
    "version": "27003",
    "bpm": "200",
    "date_added": "20261016",
    "release": "261016",
    "lev_bas": "4",
    "lev_bas_i": "4.0",
    "lev_bas_notes_tap": "146",
}
_KOKUMOTO_INFO = {
    "type": "DX",
    "ds": [3.0, 6.5, 9.5, 12.5],
    "level": ["3", "6", "9+", "13"],
    "charts": [{"notes": [201, 12, 30, 4, 8], "charter": "奏"}],
    "basic_info": {
        "title": "居並ぶ穀物と溜息まじりの運送屋",
        "artist": "kategaho",
        "genre": "舞萌",
        "bpm": "128",
        "from": "maimai でらっくす Splash",
    },
}
_KOKUMOTO_OTOGE = {
    "title": "居並ぶ穀物と溜息まじりの運送屋",
    "catcode": "maimai",
    "version": "27002",
    "date_added": "20200917",
    "release": "261002",
    # 双族字段：SD 追加使条目同时带 dx/sd 谱面——歌级码属追加批次
    "dx_lev_bas": "4",
    "dx_lev_bas_i": "4.0",
    "lev_bas": "3",
    "lev_bas_i": "3.0",
}
_OSHAMA_INFO = {
    "type": "UTAGE",
    "level": ["10+"],
    "charts": [{"notes": [300, 20, 40, 10]}],
    "basic_info": {
        "title": "[宴]Oshama Scramble!",
        "artist": "黒泽ダイスケ",
        "genre": "ゲームバラエティ",
        "bpm": "160",
        "from": "maimai でらっくす BUDDiES",
    },
}
_OSHAMA_OTOGE = {
    "title": "[宴]Oshama Scramble!",
    "catcode": "宴会場",
    "version": "24003",
    "date_added": "20170309",
    "release": "231012",
    "lev_utage": "10+",
    "lev_utage_i": "10.6",
}


def _revival_payloads():
    payloads = full_payloads()
    payloads["maimaiinfo"] = {
        **payloads["maimaiinfo"],
        "397": _CAN_DO_INFO,
        "11154": _KOKUMOTO_INFO,
        "100845": _OSHAMA_INFO,
    }
    payloads["otoge_db"] = [
        *payloads["otoge_db"],
        _CAN_DO_OTOGE,
        _KOKUMOTO_OTOGE,
        _OSHAMA_OTOGE,
    ]
    return payloads


@pytest.mark.asyncio
async def test_revival_version_override(db):
    """复活/轮换码覆盖：otoge 单族上架事件码 > maimaiinfo 初登场码 → 组级换锚。

    maimaiinfo 含删除曲（机台全集），``from`` 恒为初登场版本；整曲复活（Can Do）
    与宴轮换回归（Wonderland 形态）的当前批次码只在 otoge。追加形态（居並ぶ
    穀物 SD 追加 → otoge 条目双族）的歌级码不归属先登组，DX 组保持登场版本；
    同代细粒码（Oshama 24003 vs 24000）同样不动。
    """
    from nonebot_plugin_awmc_helper.core import songdb

    result = await songdb.rebuild(_revival_payloads())
    state = await songdb.State.load()
    # Can Do：sd 组 15000 → 复活码 27003，日期 = otoge date_added（复活收录日）
    g = state.groups[(397, "sd")]
    assert g.version == 27003
    assert g.date == 20261016
    assert any("Can Do」sd 复活换谱" in w for w in result["warnings"])
    # 屠並ぶ穀物：双族条目（SD 追加）歌级码不归属 DX 组
    assert state.groups[(1154, "dx")].version == 21000
    # Oshama：同代细粒码（24003 vs 24000）不覆盖；宴历史锚随组级一致
    assert state.groups[(845, "utage")].version == 24000
    assert state.history_of(845, "utage", 0) == [(24000, 10.7)]


@pytest.mark.asyncio
async def test_revival_override_utage_history_anchors_to_rotation(db):
    """宴轮换回归（Wonderland 形态）：组级换锚到轮换批次，定数历史随行平移。"""
    from nonebot_plugin_awmc_helper.core import songdb

    payloads = _revival_payloads()
    # Wonderland 宴轮换回归（真实原型：release=260401、ver=26501、宿主 from=BUDDiES）
    payloads["maimaiinfo"]["100429"] = {
        "type": "UTAGE",
        "level": ["9+"],
        "charts": [{"notes": [250, 15, 35, 8]}],
        "basic_info": {
            "title": "[宴]Wonderland Wars　オープニング",
            "artist": "SEGA",
            "genre": "ゲームバラエティ",
            "bpm": "143",
            "from": "maimai でらっくす BUDDiES",
        },
    }
    payloads["otoge_db"].append(
        {
            "title": "[宴]Wonderland Wars　オープニング",
            "catcode": "宴会場",
            "version": "26501",
            "date_added": "20260401",
            "release": "260401",
            "lev_utage": "9+",
            "lev_utage_i": "9.6",
        }
    )
    await songdb.rebuild(payloads)
    state = await songdb.State.load()
    assert state.groups[(429, "utage")].version == 26501
    # 解析层按 from 锚的单行历史随组级换锚平移（9+ → 9.7）
    assert state.history_of(429, "utage", 0) == [(26501, 9.7)]


@pytest.mark.asyncio
async def test_disabled_means_cn_absent(db):
    """落雪 disabled（删除/宴下架）= CN 缺失，压过水鱼滞后在列；组粒度互不影响。

    落雪对删除曲打标留在列表，宴条目（11xxxx 命名空间）独立于普通谱条目——
    按真实 payload 粒度（raw id）禁用。水鱼仍保留删除曲时不得重新纳入。
    """
    from nonebot_plugin_awmc_helper.core import songdb

    await songdb.rebuild(full_payloads())
    # 8 被落雪禁用、但水鱼仍滞后在列：sd 组 version_cn 仍置 NULL
    await songdb.rebuild(full_payloads(lxns=make_lxns(disable_ids={8})))
    state = await songdb.State.load()
    assert 8 in state.songs
    g = state.groups[(8, "sd")]
    assert g.version == 10000
    assert g.version_cn is None
    # 其他曲不受影响
    assert state.groups[(30, "sd")].version_cn == 10000
    # 宴条目单独禁用（[協]ラグトレイン 宴条目 111355）：仅宴组置 NULL，
    # 同曲 DX 普通谱组（ラグトレイン 1355 条目）version_cn 保持
    await songdb.rebuild(full_payloads(lxns=make_lxns(disable_ids={111355})))
    state = await songdb.State.load()
    assert state.groups[(1355, "utage")].version_cn is None
    assert state.groups[(1355, "utage")].version == 24000
    assert state.groups[(1355, "dx")].version_cn == 22007
    # 构造国服限定曲 9002 被禁用 + JP 也无 → 整曲删除
    await songdb.rebuild(
        full_payloads(
            lxns=make_lxns(disable_ids={9002}),
            divingfish=make_divingfish(drop_ids={9002}),
        )
    )
    state = await songdb.State.load()
    assert 9002 not in state.songs


@pytest.mark.asyncio
async def test_pending_and_flush(db):
    """otoge 独有的无 id 条目进 pending；id 到位后归并清理。

    真实锚：MAGiCAL 新曲「物語はここから」已在 otoge 现役（version 27000）但
    maimaiinfo 快照未收录 → 唯一 pending；「id 到位」按真实演进模拟——maimaiinfo
    未来收录（此处以 MuNET 真实条目 id 2020 转换为 all_data 形态注入）。
    """
    from nonebot_plugin_awmc_helper.core import store, songdb

    await songdb.rebuild(full_payloads())
    from sqlmodel import select

    async with store.session() as session:
        pending = list((await session.exec(select(store.SongPending))).all())
    assert [(p.key, p.reason) for p in pending] == [
        ("title:物語はここから", "missing_id")
    ]
    # id 到位：maimaiinfo 收录（MuNET 真实值：DX id 10202 → 根 id 202，DX 四谱，
    # 定数 4.0/7.5/10.9/13.5）
    payloads = full_payloads()
    payloads["maimaiinfo"]["10202"] = {
        "id": "10202",
        "title": "物語はここから",
        "type": "DX",
        "ds": [4.0, 7.5, 10.9, 13.5],
        "level": ["4", "7", "10+", "13"],
        "charts": [
            {"notes": [192, 12, 4, 4, 4], "charter": "-"},
            {"notes": [262, 14, 7, 40, 4], "charter": "-"},
            {"notes": [348, 73, 39, 12, 25], "charter": "けんけん法師"},
            {"notes": [564, 65, 80, 32, 68], "charter": "Luxizhel"},
        ],
        "basic_info": {
            "title": "物語はここから",
            "artist": "OSTER project feat. Kanata.N",
            "genre": "舞萌",
            "bpm": "190",
            "from": "maimai でらっくす MAGiCAL",
        },
    }
    await songdb.rebuild(payloads)
    merged = await songdb.flush_pending()
    assert merged == 1
    state = await songdb.State.load()
    assert 202 in state.songs
    assert state.groups[(202, "dx")].version == 27000
    assert state.history_of(202, "dx", 3) == [(27000, 13.5)]
    async with store.session() as session:
        remain = list((await session.exec(select(store.SongPending))).all())
    assert remain == []


@pytest.mark.asyncio
async def test_external_sources_merge(db, tmp_path, monkeypatch):
    """外部补充源：仅日服侧、override/fill、version_cn 拒写、哈希变化才应用。

    被合并非真实数据（构造文档测机制）；被操作的真实行是 8 True Love Song
    （sd1 designer 为空「-」、sd0 已有 UNiVERSE PLUS 变更点）。
    """
    from nonebot_plugin_awmc_helper.core import songdb

    await songdb.rebuild(full_payloads())
    extra = tmp_path / "extra.json"
    extra.write_text(
        json.dumps(
            {
                "8": {
                    "sheets": {
                        "sd": {
                            "version_cn": 99999,  # 国服内容：必须被忽略
                            "version": 21000,  # 自 21000 起，列表为 12 值（21000→最新）
                            "contents": [
                                {
                                    "level_id": 0,
                                    "designer": "EXTRA!",
                                    # 文档线格式：自登场版本 21000 起 12 值
                                    "level": [4.2] * 12,
                                },
                                {
                                    "level_id": 1,
                                    "designer": "FILLED",
                                    "notes": [1, 0, 0, 0, 0],
                                },
                            ],
                        }
                    }
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    # 阶段一：fill 模式 —— 空字段被填充、已有字段不动
    monkeypatch.setattr(
        "nonebot_plugin_awmc_helper.config.plugin_config.awmc_extra_song_sources",
        [f"{extra}::fill"],
    )
    summary = await songdb.apply_external_sources()
    assert summary["changed"]
    assert summary["applied"] > 0
    state = await songdb.State.load()
    assert state.charts[(8, "sd", 1)].designer == "FILLED"  # 原 designer 为空 → 填充
    assert state.charts[(8, "sd", 1)].notes_tap == 85  # 已有物量不被 fill 覆盖
    assert state.history_of(8, "sd", 1) == [
        (10000, 6.0),
        (12000, 6.4),
        (23000, 7.2),
        (27000, 7.9),
    ]  # 已有历史不被 fill 覆盖（含 MAGiCAL 真实调整点）
    assert state.groups[(8, "sd")].version_cn == 10000  # version_cn 拒写（国服唯二源）
    assert state.groups[(8, "sd")].version == 10000  # fill：已有 version 不动
    # 阶段二：override 模式 —— 日服字段被覆盖、version_cn 仍被拒绝
    monkeypatch.setattr(
        "nonebot_plugin_awmc_helper.config.plugin_config.awmc_extra_song_sources",
        [f"{extra}::override"],
    )
    summary = await songdb.apply_external_sources()
    assert summary["changed"]
    state = await songdb.State.load()
    assert state.groups[(8, "sd")].version == 21000
    assert state.groups[(8, "sd")].version_cn == 10000
    assert state.charts[(8, "sd", 0)].designer == "EXTRA!"
    assert state.charts[(8, "sd", 1)].notes_tap == 1  # override 覆盖物量
    # 扁平列表按登场版本 21000 对位重建变化点（连续去重后单点）
    assert state.history_of(8, "sd", 0) == [(21000, 4.2)]
    # 哈希未变 → 不重复应用
    summary2 = await songdb.apply_external_sources()
    assert not summary2["changed"]


@pytest.mark.asyncio
async def test_external_source_invalid_not_blocking(db, tmp_path, monkeypatch):
    from nonebot_plugin_awmc_helper.core import songdb

    await songdb.rebuild(full_payloads())
    bad = tmp_path / "bad.json"
    bad.write_text("{invalid", encoding="utf-8")
    monkeypatch.setattr(
        "nonebot_plugin_awmc_helper.config.plugin_config.awmc_extra_song_sources",
        [str(bad)],
    )
    summary = await songdb.apply_external_sources()
    assert not summary["changed"]
    assert summary["applied"] == 0
    state = await songdb.State.load()
    assert state.groups[(8, "sd")].version == 10000  # 数据无恙


@pytest.mark.asyncio
async def test_external_source_current_level(db, tmp_path, monkeypatch):
    """单元素 level = 快照源「当前定数」语义（§7.5-C）：

    - 有历史且末值不同：锚定日服当前版本**追加**变化点，绝不清掉既有变化点；
    - 末值相同：幂等 no-op；
    - 无历史：退化为登场版本单行；
    - fill 模式：已有历史一律不动。
    """
    from nonebot_plugin_awmc_helper.core import songdb

    await songdb.rebuild(full_payloads())
    doc = tmp_path / "magical.json"
    doc.write_text(
        json.dumps(
            {
                # sd0 已有历史 [(20000,4.0),(22500,5.0)]，快照当前定数 4.8（构造）
                "8": {
                    "sheets": {
                        "sd": {
                            "contents": [{"level_id": 0, "level": [4.8]}],
                        }
                    }
                },
                # 无历史（from=未知、无 dschange）：登场版本在文档中给出。
                # 12 已被 closed-world 剔除 → 走外部源「创建缺失曲」路径（须带 title）
                "12": {
                    "title": "レーザービーム",
                    "sheets": {
                        "sd": {
                            "version": 23000,
                            "contents": [{"level_id": 0, "level": [5.2]}],
                        }
                    },
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "nonebot_plugin_awmc_helper.config.plugin_config.awmc_extra_song_sources",
        [str(doc)],
    )
    summary = await songdb.apply_external_sources()
    assert summary["changed"]
    state = await songdb.State.load()
    # 既有变化点保留，末尾按日服当前版本（夹具 max 组版本 = 26500 increments 曲）追加
    assert state.history_of(8, "sd", 0) == [
        (10000, 4.0),
        (22500, 5.0),
        (26500, 4.8),
    ]
    # 无历史 → 登场版本单行（§6 退化口径）
    assert state.groups[(12, "sd")].version == 23000
    assert state.history_of(12, "sd", 0) == [(23000, 5.2)]
    # 幂等：同值重放（绕过哈希门直接合并）不再追加
    await songdb._merge_extra_docs(
        [("magical.json", "override", json.loads(doc.read_text(encoding="utf-8")))]
    )
    state = await songdb.State.load()
    assert state.history_of(8, "sd", 0) == [
        (10000, 4.0),
        (22500, 5.0),
        (26500, 4.8),
    ]
    # fill 模式：已有历史不动
    fill_doc = tmp_path / "fill.json"
    fill_doc.write_text(
        json.dumps(
            {"8": {"sheets": {"sd": {"contents": [{"level_id": 0, "level": [9.9]}]}}}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "nonebot_plugin_awmc_helper.config.plugin_config.awmc_extra_song_sources",
        [f"{fill_doc}::fill"],
    )
    await songdb.apply_external_sources()
    state = await songdb.State.load()
    assert state.history_of(8, "sd", 0) == [
        (10000, 4.0),
        (22500, 5.0),
        (26500, 4.8),
    ]


@pytest.mark.asyncio
async def test_external_source_forced_reapply_after_rebuild(db, tmp_path, monkeypatch):
    """回归（2026-09-25）：重建以基础源覆写外部字段后，必须强制重应用外部源。

    apply_jp 无条件写回 maimaiinfo 物量/定数历史，外部源合并曾按文件哈希门控
    ——文件未变即跳过，机台校正活不过下一次每日重建。refresh_all 现以 force
    重放；无真实值变化时 changed=False（不触发无谓底图重建）。
    """
    from nonebot_plugin_awmc_helper.core import songdb

    await songdb.rebuild(full_payloads())
    doc = tmp_path / "magical.json"
    doc.write_text(
        json.dumps(
            {
                "8": {
                    "sheets": {
                        "sd": {
                            "contents": [
                                {
                                    "level_id": 0,
                                    "notes": [9, 9, 9, 9, 9],
                                    "level": [7.7],
                                }
                            ]
                        }
                    }
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "nonebot_plugin_awmc_helper.config.plugin_config.awmc_extra_song_sources",
        [str(doc)],
    )
    summary = await songdb.apply_external_sources(force=True)
    assert summary["changed"]
    assert summary["applied"] > 0
    state = await songdb.State.load()
    assert (
        state.charts[(8, "sd", 0)].notes_tap,
        state.charts[(8, "sd", 0)].notes_touch,
    ) == (9, 9)

    # 模拟次日重建：maimaiinfo 旧物量/定数历史写回，机台校正被冲掉
    await songdb.rebuild(full_payloads())
    state = await songdb.State.load()
    assert state.charts[(8, "sd", 0)].notes_tap == 63
    assert state.history_of(8, "sd", 0) == [(10000, 4.0), (22500, 5.0)]

    # 文件未变，force 重放：校正恢复且 changed 反映真实变化
    summary = await songdb.apply_external_sources(force=True)
    assert summary["changed"]
    state = await songdb.State.load()
    assert (
        state.charts[(8, "sd", 0)].notes_tap,
        state.charts[(8, "sd", 0)].notes_touch,
    ) == (9, 9)
    assert state.history_of(8, "sd", 0) == [
        (10000, 4.0),
        (22500, 5.0),
        (26500, 7.7),
    ]

    # 幂等：再次 force 无真实变化 → changed=False（不触发底图重建）
    summary = await songdb.apply_external_sources(force=True)
    assert not summary["changed"]

    # 非 force：哈希未变仍跳过（上传路径语义保持）
    summary = await songdb.apply_external_sources()
    assert not summary["changed"]


@pytest.mark.asyncio
async def test_external_source_none_fields_do_not_wipe(db, tmp_path, monkeypatch):
    """回归（2026-09-25 封面全挂事故）：文档显式 None 的字段不得清空既有值。

    机台源无官方封面哈希名，条目曾带 image_url: None——override 合并把它写进
    既有行，导致全表封面被抹（此前每次上传后"封面消失又恢复"即此因）。
    """
    from nonebot_plugin_awmc_helper.core import songdb

    await songdb.rebuild(full_payloads())
    state = await songdb.State.load()
    state.song(8).image_url = "cover.png"
    await state.save()

    doc = tmp_path / "magical.json"
    doc.write_text(
        json.dumps(
            {
                "8": {
                    "title": "True Love Song",
                    "image_url": None,
                    "sheets": {},
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "nonebot_plugin_awmc_helper.config.plugin_config.awmc_extra_song_sources",
        [str(doc)],
    )
    summary = await songdb.apply_external_sources(force=True)
    assert not summary["changed"]
    state = await songdb.State.load()
    assert state.songs[8].image_url == "cover.png"  # 未被 None 抹掉


@pytest.mark.asyncio
async def test_external_source_creates_missing_song(db, tmp_path, monkeypatch):
    """骨架外新曲（文档自带 id）直接创建日侧行，并经 extra 在列信号免于误删。

    真实演进锚：MAGiCAL 曲「物語はここから」先经机台快照（MuNET）建行——
    maimaiinfo 未收录，但 otoge 现役在列，title 在列信号即可保行（真实链路：
    MAGiCAL 曲不会因 maimaiinfo 滞后被误删）。
    """
    from nonebot_plugin_awmc_helper.core import songdb

    await songdb.rebuild(full_payloads())
    doc = tmp_path / "new.json"
    doc.write_text(
        json.dumps(
            {
                # MuNET 真实条目（id 2020）转换为标准 JSON 形态
                "2020": {
                    "title": "物語はここから",
                    "artist": "OSTER project feat. Kanata.N",
                    "genre": "maimai",
                    "bpm": "190",
                    "sheets": {
                        "dx": {
                            "version": 27000,
                            "contents": [
                                {"level_id": 0, "level": [4.0]},
                                {
                                    "level_id": 3,
                                    "level": [13.5],
                                    "designer": "Luxizhel",
                                },
                            ],
                        }
                    },
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "nonebot_plugin_awmc_helper.config.plugin_config.awmc_extra_song_sources",
        [str(doc)],
    )
    summary = await songdb.apply_external_sources()
    assert summary["changed"]
    state = await songdb.State.load()
    assert state.songs[2020].title == "物語はここから"
    assert state.groups[(2020, "dx")].version == 27000
    assert state.groups[(2020, "dx")].version_cn is None  # 恒 NULL（日侧行）
    assert state.history_of(2020, "dx", 3) == [(27000, 13.5)]
    doc_json = songdb.standard_json(state)
    assert doc_json["2020"]["title"] == "物語はここから"
    # 无 extra 信号重建：otoge 现役 title 在列 → 曲与组版本保留（真实在列信号）
    await songdb.rebuild(full_payloads())
    state = await songdb.State.load()
    assert 2020 in state.songs
    assert state.songs[2020].image_url == "7562b43964819ada.png"
    assert state.groups[(2020, "dx")].version == 27000
    assert state.history_of(2020, "dx", 3) == [(27000, 13.5)]

    # 对照（构造条目，测「两侧皆无」路径）：otoge/maimaiinfo 均不知晓 → 整曲删除
    doc2 = tmp_path / "ghost.json"
    doc2.write_text(
        json.dumps(
            {
                "6001": {
                    "title": "（构造）幽灵样例曲",
                    "sheets": {
                        "dx": {
                            "version": 27000,
                            "contents": [{"level_id": 3, "level": [13.5]}],
                        }
                    },
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "nonebot_plugin_awmc_helper.config.plugin_config.awmc_extra_song_sources",
        [str(doc2)],
    )
    summary = await songdb.apply_external_sources()
    assert summary["changed"]
    await songdb.rebuild(full_payloads())
    state = await songdb.State.load()
    assert 6001 not in state.songs


def test_genre_alias_normalization():
    """国服口径分类名（落雪/水鱼）归一为 maimai_py Genre 值，未知名回落 maimai。"""
    from maimai_py import Genre

    from nonebot_plugin_awmc_helper.core.songdb import _genre_of

    assert _genre_of("其他游戏") == Genre.ゲームバラエティ
    assert _genre_of("流行&动漫") == Genre.POPSアニメ
    assert _genre_of("niconico & VOCALOID") == Genre.niconicoボーカロイド
    assert _genre_of("东方Project") == Genre.東方Project
    assert _genre_of("音击&中二节奏") == Genre.オンゲキCHUNITHM
    assert _genre_of("舞萌") == Genre.maimai
    assert _genre_of("未实装") == Genre.maimai


@pytest.mark.asyncio
async def test_external_merge_syncs_fingerprint(db, tmp_path, monkeypatch):
    """外部源直写主表后必须同步指纹，否则日服视图缓存失效键不变、读不到新曲。"""
    from nonebot_plugin_awmc_helper.core import store, songdb

    await songdb.rebuild(full_payloads())
    fp_before = songdb.CURRENT_FINGERPRINT
    extra = tmp_path / "new_song.json"
    extra.write_text(
        json.dumps(
            {
                # 构造条目（测指纹机制，快照中无此 id）
                "2041": {
                    "title": "（构造）指纹新曲",
                    "sheets": {
                        "dx": {
                            "version": 27000,
                            "contents": [{"level_id": 1, "level": [7.5]}],
                        }
                    },
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "nonebot_plugin_awmc_helper.config.plugin_config.awmc_extra_song_sources",
        [str(extra)],
    )
    summary = await songdb.apply_external_sources()
    assert summary["changed"]
    assert songdb.CURRENT_FINGERPRINT != fp_before
    # 全库标准 JSON 同步包含新曲
    doc = await store.kv_get("songdb_json")
    assert "（构造）指纹新曲" in json.dumps(doc, ensure_ascii=False)


@pytest.mark.asyncio
async def test_otoge_fills_external_created_row(db, tmp_path, monkeypatch):
    """maimaiinfo 未收录、外部源已建行的曲：otoge title join 直接充实，不进暂存。

    真实链路：MAGiCAL 曲「物語はここから」先经机台快照建行（此时 otoge 载荷
    在场）→ otoge 现役条目（封面 7562b43964819ada.png / release 260917）title
    join 充实，pending 不再收纳；物量列按 otoge「后续补数」的演进形态断言
    （值取 MuNET 真实物量，字段名按 otoge 约定构造）。
    """
    from sqlmodel import select

    from nonebot_plugin_awmc_helper.core import store, songdb

    await songdb.rebuild(full_payloads())
    extra = tmp_path / "extra_first.json"
    extra.write_text(
        json.dumps(
            {
                # 键为根 id（标准 JSON 契约空间；MuNET musicId 2020 ↔ 根 202）
                "202": {
                    "title": "物語はここから",
                    "sheets": {
                        "dx": {
                            "version": 27000,
                            "contents": [{"level_id": 3, "level": [13.5]}],
                        }
                    },
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "nonebot_plugin_awmc_helper.config.plugin_config.awmc_extra_song_sources",
        [str(extra)],
    )
    summary = await songdb.apply_external_sources()
    assert summary["changed"]
    # 下一轮重建：otoge 载荷含同名条目 → 直接充实已有行；此处同时模拟 otoge
    # 为 MAGiCAL 新曲补数的真实演进（追加物量字段，值取 MuNET 实测）
    payloads = full_payloads()
    for item in payloads["otoge_db"]:
        if item["title"] == "物語はここから":
            item.update(
                {
                    "dx_lev_mas_notes_tap": "564",
                    "dx_lev_mas_notes_hold": "65",
                    "dx_lev_mas_notes_slide": "80",
                    "dx_lev_mas_notes_touch": "32",
                    "dx_lev_mas_notes_break": "68",
                }
            )
    await songdb.rebuild(payloads)
    # 首轮重建留下的 pending 行由周期 flush 清理（真实生产流程）
    merged = await songdb.flush_pending()
    assert merged == 1
    state = await songdb.State.load()
    assert state.songs[202].image_url == "7562b43964819ada.png"
    assert state.songs[202].genre == "maimai"
    assert state.groups[(202, "dx")].date == 260917  # dx = release 优先
    chart = state.charts[(202, "dx", 3)]
    assert (
        chart.notes_tap,
        chart.notes_hold,
        chart.notes_slide,
        chart.notes_touch,
        chart.notes_break,
    ) == (564, 65, 80, 32, 68)
    async with store.session() as session:
        pend = list((await session.exec(select(store.SongPending))).all())
    assert all("物語はここから" not in p.key for p in pend)


@pytest.mark.asyncio
async def test_external_merge_buddy_utage(db, tmp_path, monkeypatch):
    """外部源宴 buddy 谱：notes_left/notes_right 与 is_buddy 合并进谱面行。

    构造行（外部源测机制），左右物量取真实 [協]ラグトレイン 值。
    """
    from nonebot_plugin_awmc_helper.core import songdb

    await songdb.rebuild(full_payloads())
    extra = tmp_path / "extra_buddy.json"
    extra.write_text(
        json.dumps(
            {
                "1903": {
                    "title": "（构造）外部源 buddy 宴样例",
                    "sheets": {
                        "utage": {
                            "version": 27000,
                            "contents": [
                                {
                                    "level_id": 1,
                                    "kanji": "協",
                                    "is_buddy": True,
                                    "level": [13.0],
                                    "notes_left": [183, 76, 53, 164, 173],
                                    "notes_right": [172, 63, 53, 102, 216],
                                }
                            ],
                        }
                    },
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "nonebot_plugin_awmc_helper.config.plugin_config.awmc_extra_song_sources",
        [str(extra)],
    )
    summary = await songdb.apply_external_sources()
    assert summary["changed"]
    state = await songdb.State.load()
    chart = state.charts[(1903, "utage", 1)]
    assert chart.is_buddy
    assert chart.notes_left is not None
    assert json.loads(chart.notes_left) == [183, 76, 53, 164, 173]
    assert chart.notes_right is not None
    assert json.loads(chart.notes_right) == [172, 63, 53, 102, 216]
    # 主物量入库即存左右合计（dx 星按主物量算 max DX，留 0 会除零）
    assert (
        chart.notes_tap,
        chart.notes_hold,
        chart.notes_slide,
        chart.notes_touch,
        chart.notes_break,
    ) == (355, 139, 106, 266, 389)
    assert state.groups[(1903, "utage")].version == 27000


def test_pending_to_song_placeholder_fields():
    """物化为临时 Song：id=0、缺失字段按「0 即 -」约定、版本未知 logo 缺席。

    真实形态：MAGiCAL 曲「物語はここから」otoge 现役条目定数未揭 → gate 拒之
    门外；MuNET 揭晓形态（make_pending_revealed）物化后，谱师/物量缺的难度行
    仍按「0 即 -」展示。
    """
    from maimai_py import SongType

    from nonebot_plugin_awmc_helper.core.songdb import (
        pending_to_song,
        parse_pending_item,
    )

    # 定数未揭（真实现役形态）：gate 直接拒之门外
    assert parse_pending_item(make_pending_item()) is None

    bare = parse_pending_item(
        make_pending_revealed(artist=None, bpm=None, catcode="未知分类", version=None)
    )
    assert bare is not None
    assert bare.genre_display is None
    song = pending_to_song(bare)
    assert song.id == 0  # 临时 id，不参与任何 id 键路径
    assert song.bpm == 0  # 「0 即 -」：卡面画 -
    assert song.artist == "-"
    assert song.version == 0  # from_value(0) 为 None → 版本 logo 自然缺席
    assert all(d.version == 0 for d in song.difficulties.dx)
    # 真实标级串：otoge 现役 4/7/10+/13
    assert [d.level for d in song.difficulties.dx] == ["4", "7", "10+", "13"]
    # 谱师仅 exp/mas 有（MuNET 实测），bas/adv 画 -
    assert (
        next(d for d in song.difficulties.dx if d.level_index.value == 2).note_designer
        == "けんけん法師"
    )
    assert (
        next(d for d in song.difficulties.dx if d.level_index.value == 0).note_designer
        == "-"
    )
    assert all(
        d.type == SongType.DX and d.level_value > 0 for d in song.difficulties.dx
    )

    full = parse_pending_item(make_pending_revealed())
    assert full is not None
    assert full.genre_display == "舞萌"
    song = pending_to_song(full)
    # 真实现役条目未收录 bpm（MAGiCAL 新曲常态）→ 0 画 -
    assert song.bpm == 0
    assert song.artist == "OSTER project feat. Kanata.N"
    mas = next(d for d in song.difficulties.dx if d.level_index.value == 3)
    assert mas.level == "13"
    assert mas.level_value == 13.5  # MuNET 实测
    assert mas.note_designer == "Luxizhel"
    exp = next(d for d in song.difficulties.dx if d.level_index.value == 2)
    assert exp.note_designer == "けんけん法師"
    # 无谱师字段的两级画 -
    assert (
        next(d for d in song.difficulties.dx if d.level_index.value == 0).note_designer
        == "-"
    )
    assert all(
        d.type == SongType.DX and d.level_value > 0 for d in song.difficulties.dx
    )


def test_cover_key_stable_per_title():
    """封面缓存键按标题派生（pending 曲无 id，不能按 id 缓存）。"""
    from nonebot_plugin_awmc_helper.core.songdb import parse_pending_item

    a = parse_pending_item(make_pending_revealed())
    b = parse_pending_item(make_pending_revealed(title="別の新曲"))
    assert a is not None
    assert b is not None
    assert a.cover_key == a.cover_key
    assert a.cover_key != b.cover_key


@pytest.mark.asyncio
async def test_pending_search_filters(db):
    """搜索过滤：gate 排除无定数行、reason 限定 missing_id、标题归一子串与定数区间。

    真实两态：otoge 现役条目定数未揭（gate 拒之门外）；MuNET 定数揭晓后可查。
    """
    from nonebot_plugin_awmc_helper.core.songdb import pending_search, upsert_pending

    await upsert_pending(
        "otoge-db", "title:物語はここから", "missing_id", make_pending_item()
    )
    # 定数未揭（真实现役形态）：gate 不过，任何搜索都不出
    assert await pending_search() == []
    assert await pending_search(title="物語") == []

    # 定数揭晓（MuNET 实测值）：可查
    await upsert_pending(
        "otoge-db", "title:物語はここから", "missing_id", make_pending_revealed()
    )
    all_pending = await pending_search()
    assert [p.title for p in all_pending] == ["物語はここから"]

    hit = await pending_search(title="物語")  # 子串
    assert len(hit) == 1
    assert hit[0].key == "title:物語はここから"
    assert hit[0].source == "otoge-db"
    assert not await pending_search(title="ここからじゃない")  # 不含关键词

    in_range = await pending_search(ds_range=(13.0, 14.0))
    assert len(in_range) == 1
    assert not await pending_search(ds_range=(15.0, 16.0))

    # 非 missing_id 行不参与
    await upsert_pending(
        "otoge-db",
        "title:（构造）別理由",
        "other_reason",
        make_pending_revealed(title="（构造）別理由"),
    )
    assert [p.title for p in await pending_search()] == ["物語はここから"]


@pytest.mark.asyncio
async def test_song_service_pending_wrappers(db):
    """SongService 包装层透传（music_query 实际调用入口）。"""
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.songdb import upsert_pending

    await upsert_pending(
        "otoge-db", "title:物語はここから", "missing_id", make_pending_revealed()
    )
    assert len(await song_service.pending_by_title_fuzzy("物語")) == 1
    assert len(await song_service.pending_by_level_value(13.0, 14.0)) == 1
    assert await song_service.pending_by_title_fuzzy("没有的歌") == []


# ---------------------------------------------------------------------------
# otoge 先发补齐 JP 视图（2026-11-30 定案）：日服最新版本新曲不依赖 maimaiinfo。
# 取材原型 = 魔法仕掛けのファンタジア 12025（2026-10-29 日服 MAGiCAL 27004 批次
# 上线、CN 在 PRiSM PLUS 世代同步——落雪实测在列、maimaiinfo 停更未收录的真实
# 形态）。otoge 侧为真实现役条目（music-ex 2026-11-27 批次逐字）；落雪侧按真实
# 曲目合理构造（未入裁剪快照，定数与 otoge/官方一致）。
# ---------------------------------------------------------------------------

_FANTASIA_TITLE = "魔法仕掛けのファンタジア"

_FANTASIA_MUSIC_EX = {
    "sort": "1041",
    "title": _FANTASIA_TITLE,
    "title_kana": "マホウシカケノフアンタシア",
    "artist": "igel",
    "catcode": "maimai",
    "version": "27004",
    "bpm": "280",
    "image_url": "46b18f69a1d0d331.png",
    "release": "261029",
    "dx_lev_bas": "5",
    "dx_lev_adv": "8",
    "dx_lev_exp": "12",
    "dx_lev_mas": "14+",
    "dx_lev_bas_i": "5.0",
    "dx_lev_adv_i": "8.0",
    "dx_lev_exp_i": "12.2",
    "dx_lev_mas_i": "14.8",
    "dx_lev_exp_designer": "アマリリス",
    "dx_lev_mas_designer": "lynx magical symphony",
    "dx_lev_mas_notes_tap": "620",
    "dx_lev_mas_notes_hold": "97",
    "dx_lev_mas_notes_slide": "87",
    "dx_lev_mas_notes_touch": "105",
    "dx_lev_mas_notes_break": "146",
}

_FANTASIA_LXNS = {
    "id": 12025,
    "title": _FANTASIA_TITLE,
    "artist": "igel",
    "genre": "maimai",
    "bpm": 280,
    "version": 25500,
    "difficulties": {
        "standard": [],
        "dx": [
            {
                "type": "dx",
                "difficulty": i,
                "level": lv,
                "level_value": val,
                "note_designer": designer,
                "version": 25500,
            }
            for i, (lv, val, designer) in enumerate(
                [
                    ("5", 5.0, ""),
                    ("8", 8.0, ""),
                    ("12", 12.2, "アマリリス"),
                    ("14+", 14.8, "lynx magical symphony"),
                ]
            )
        ],
        "utage": [],
    },
}


def _fantasia_variants(song_id: int, title: str) -> tuple[dict, dict]:
    """同形态构造变体（复活/旧版本甄别用例）。"""
    otoge = {**copy.deepcopy(_FANTASIA_MUSIC_EX), "title": title}
    lxns = {**copy.deepcopy(_FANTASIA_LXNS), "id": song_id, "title": title}
    return otoge, lxns


@pytest.mark.asyncio
async def test_otoge_completion_enters_jp_view(db):
    """otoge 先发补齐：maimaiinfo 滞后窗口内的落雪同步先行曲（12025 形态）
    以 otoge 版本/定数单行进入 JP 视图；落雪 CN 基线单行整行替换为 JP 单点，
    CN 定数推导回落首值（同步上线曲口径）不回归。"""
    from nonebot_plugin_awmc_helper.core import songdb

    payloads = full_payloads()
    payloads["lxns"]["songs"].append(copy.deepcopy(_FANTASIA_LXNS))
    payloads["otoge_db"].append(copy.deepcopy(_FANTASIA_MUSIC_EX))
    await songdb.rebuild(payloads)
    state = await songdb.State.load()
    group = state.groups[(2025, "dx")]
    # 批次码 27004 对齐版本基码（与 maimaiinfo 版本名粒度一致）
    assert group.version == 27000
    assert group.version_cn == 25500
    assert group.date == 261029
    # 落雪 CN 基线单行被整行替换为 JP 单点
    assert state.history_of(2025, "dx", 3) == [(27000, 14.8)]
    # JP 视图收录且定数/标级（由定数推导）/谱师齐备
    song = songdb.build_song(state, 2025, "jp")
    assert song is not None
    mas = next(d for d in song.get_difficulties() if d.level_value == 14.8)
    assert mas.level == "14+"
    assert mas.version == 27000
    assert mas.note_designer == "lynx magical symphony"
    # CN 视图定数不回归（区间无值回落首值 = 同一单点）
    cn_song = songdb.build_song(state, 2025, "cn")
    assert cn_song is not None
    assert cn_song.difficulties.dx[3].level_value == 14.8


@pytest.mark.asyncio
async def test_otoge_completion_skips_revived_song(db):
    """复活曲（原始下架记录在案）不合成：真实历史跨代多变点，等 maimaiinfo；
    落雪 CN 基线单行保留原样。"""
    from nonebot_plugin_awmc_helper.core import songdb

    otoge, lxns = _fantasia_variants(12026, "（构造）复活样例曲")
    payloads = full_payloads()
    payloads["lxns"]["songs"].append(lxns)
    payloads["otoge_db"].append(otoge)
    payloads["otoge_deleted"].append(
        {"title": "（构造）复活样例曲", "deleted_date": "20250101"}
    )
    await songdb.rebuild(payloads)
    state = await songdb.State.load()
    group = state.groups[(2026, "dx")]
    assert group.version is None
    assert state.history_of(2026, "dx", 3) == [(25500, 14.8)]
    assert songdb.build_song(state, 2026, "jp") is None
    # CN 视图不受影响
    assert songdb.build_song(state, 2026, "cn") is not None


@pytest.mark.asyncio
async def test_otoge_completion_skips_old_version(db):
    """旧版本曲（版本基码低于日服最新版本）不合成：maimaiinfo 覆盖域，
    缺失属其自身缺口。"""
    from nonebot_plugin_awmc_helper.core import songdb

    otoge, lxns = _fantasia_variants(12027, "（构造）旧版本样例曲")
    otoge["version"] = "26512"  # CiRCLE PLUS 代内批次码
    payloads = full_payloads()
    payloads["lxns"]["songs"].append(lxns)
    payloads["otoge_db"].append(otoge)
    await songdb.rebuild(payloads)
    state = await songdb.State.load()
    assert state.groups[(2027, "dx")].version is None
    assert state.history_of(2027, "dx", 3) == [(25500, 14.8)]
    assert songdb.build_song(state, 2027, "jp") is None


@pytest.mark.asyncio
async def test_otoge_completion_yields_to_maimaiinfo(db):
    """maimaiinfo 跟进后真历史整行替换 otoge 先发单点（MASTER 值取 14.9 ≠
    otoge 14.8 以证明来源）；otoge title-join 不再介入（known_titles 命中）。"""
    from nonebot_plugin_awmc_helper.core import songdb

    payloads = full_payloads()
    payloads["lxns"]["songs"].append(copy.deepcopy(_FANTASIA_LXNS))
    payloads["otoge_db"].append(copy.deepcopy(_FANTASIA_MUSIC_EX))
    payloads["maimaiinfo"]["12025"] = {
        "id": "12025",
        "title": _FANTASIA_TITLE,
        "type": "DX",
        "ds": [5.0, 8.0, 12.2, 14.9],
        "level": ["5", "8", "12", "14+"],
        "cids": [1, 1, 1, 1],
        "charts": [
            {"notes": [164, 15, 8, 15, 4], "charter": "-"},
            {"notes": [248, 8, 18, 15, 2], "charter": "-"},
            {"notes": [477, 50, 50, 4, 36], "charter": "アマリリス"},
            {"notes": [620, 97, 87, 105, 146], "charter": "lynx magical symphony"},
        ],
        "basic_info": {
            "title": _FANTASIA_TITLE,
            "artist": "igel",
            "genre": "maimai",
            "bpm": "280",
            "release_date": "20261029",
            "from": "maimai でらっくす MAGiCAL",
            "is_new": True,
        },
    }
    payloads["dschange"]["12025"] = {
        "id": "12025",
        "name": _FANTASIA_TITLE,
        "ds": [
            {"maimai でらっくす MAGiCAL": 5.0},
            {"maimai でらっくす MAGiCAL": 8.0},
            {"maimai でらっくす MAGiCAL": 12.2},
            {"maimai でらっくす MAGiCAL": 14.9},
        ],
    }
    await songdb.rebuild(payloads)
    state = await songdb.State.load()
    assert state.history_of(2025, "dx", 3) == [(27000, 14.9)]
    assert state.groups[(2025, "dx")].version == 27000
    song = songdb.build_song(state, 2025, "jp")
    assert song is not None
    mas = next(d for d in song.get_difficulties() if d.level_value == 14.9)
    assert mas.level == "14+"


@pytest.mark.asyncio
async def test_otoge_completion_no_refresh_on_existing_jp_point(db):
    """既有 JP 形态单点（模拟 MuNET 快照合并的原位机台校正）不被合成冲回
    otoge 社区表值——防两者互相震荡（otoge *_i 实测滞后于机台常数）。"""
    from nonebot_plugin_awmc_helper.core import songdb

    payloads = full_payloads()
    payloads["lxns"]["songs"].append(copy.deepcopy(_FANTASIA_LXNS))
    payloads["otoge_db"].append(copy.deepcopy(_FANTASIA_MUSIC_EX))
    await songdb.rebuild(payloads)
    state = await songdb.State.load()
    assert state.history_of(2025, "dx", 3) == [(27000, 14.8)]
    # 模拟 MuNET 快照合并的原位校正（机台定数 14.9 ≠ otoge 14.8）
    state.levels[(2025, "dx", 3)] = [(27000, 14.9)]
    await state.save()
    await songdb.rebuild(payloads)  # 同 payloads 的下一轮重建
    state = await songdb.State.load()
    assert state.history_of(2025, "dx", 3) == [(27000, 14.9)]


@pytest.mark.asyncio
async def test_flush_pending_utage_title(db):
    """宴 pending（``[kanji]宿主``）在宿主与宴谱已入库时清理。

    真实锚：快照含 `[協]ラグトレイン`（宿主 1355，kanji 協）；此前 flush 只对
    歌名，宴条目标题永不命中 → 永久滞留（生产 ``[僕]ボックスワンターバ〜ン``
    实测 attempts 180），2026-12-06 起按宿主+kanji 判定归并。
    """
    from sqlmodel import select

    from nonebot_plugin_awmc_helper.core import store, songdb

    await songdb.rebuild(full_payloads())
    await songdb.upsert_pending("otoge-db", "title:[協]ラグトレイン", "missing_id", {})
    assert await songdb.flush_pending() == 1
    async with store.session() as session:
        remain = list((await session.exec(select(store.SongPending))).all())
    # id 未到位的普通 pending 不受影响
    assert [p.key for p in remain] == ["title:物語はここから"]


@pytest.mark.asyncio
async def test_revival_rechart_overwrites_history(db):
    """复活换谱（Can Do）：同名重上架按 otoge 新条目整组覆盖旧谱与定数历史。

    （机制构造：Can Do 不在裁剪快照内，曲名/定数/物量取 otoge-db 真实条目；
    老曲取 maimaiinfo ORANGE PLUS 真实四谱。2026-12-06 用户澄清 Q79 拍板
    含义 = 覆盖历史。）
    """
    from nonebot_plugin_awmc_helper.core import songdb

    old = {
        "397": {
            "type": "SD",
            "basic_info": {
                "title": "Can Do",
                "artist": "GRANRODEO [PV]",
                "genre": "流行&动漫",
                "bpm": "200",
                "from": "maimai ORANGE PLUS",
            },
            "charts": [
                {"notes": [135, 6, 3, 7], "charter": "-"},
                {"notes": [273, 9, 5, 12], "charter": "-"},
                {"notes": [368, 14, 19, 22], "charter": "Jack"},
                {"notes": [446, 37, 64, 34], "charter": "mai-Star"},
            ],
            "ds": [4.0, 6.8, 9.0, 11.8],
            "level": ["4", "6+", "9", "11+"],
        }
    }
    new = {
        "title": "Can Do",
        "artist": "GRANRODEO",
        "catcode": "POPS＆アニメ",
        "version": "27003",
        "release": "261016",
        "date_added": "20261016",
        "bpm": "200",
        "image_url": "7d34a09716db3d75.png",
        "lev_bas": "4",
        "lev_adv": "7+",
        "lev_exp": "10+",
        "lev_mas": "13",
        "lev_remas": "13+",
        "lev_bas_i": "4.0",
        "lev_adv_i": "7.7",
        "lev_exp_i": "10.8",
        "lev_mas_i": "13.4",
        "lev_remas_i": "13.7",
        "lev_bas_notes": "162",
        "lev_bas_notes_tap": "146",
        "lev_bas_notes_hold": "8",
        "lev_bas_notes_slide": "4",
        "lev_bas_notes_break": "4",
        "lev_adv_notes": "233",
        "lev_adv_notes_tap": "199",
        "lev_adv_notes_hold": "22",
        "lev_adv_notes_slide": "6",
        "lev_adv_notes_break": "6",
        "lev_exp_notes": "415",
        "lev_exp_notes_tap": "337",
        "lev_exp_notes_hold": "33",
        "lev_exp_notes_slide": "25",
        "lev_exp_notes_break": "20",
        "lev_exp_designer": "はっぴー",
        "lev_mas_notes": "581",
        "lev_mas_notes_tap": "446",
        "lev_mas_notes_hold": "37",
        "lev_mas_notes_slide": "64",
        "lev_mas_notes_break": "34",
        "lev_mas_designer": "mai-Star",
        "lev_remas_notes": "614",
        "lev_remas_notes_tap": "446",
        "lev_remas_notes_hold": "19",
        "lev_remas_notes_slide": "106",
        "lev_remas_notes_break": "43",
        "lev_remas_designer": "Luxizhel",
    }
    payloads = {
        "maimaiinfo": old,
        "dschange": {},
        "otoge_db": [new],
        "otoge_deleted": [],
        "lxns": None,
        "divingfish": None,
    }
    await songdb.rebuild(payloads)
    state = await songdb.State.load()
    assert state.groups[(397, "sd")].version == 27003
    assert state.groups[(397, "sd")].date == 20261016
    assert state.songs[397].image_url == "7d34a09716db3d75.png"
    # 旧四谱被新条目整组覆盖：物量/定数历史全部替换，新增 Re:MASTER
    assert [(k, lid) for (sid, k, lid) in state.charts if sid == 397] == [
        ("sd", 0),
        ("sd", 1),
        ("sd", 2),
        ("sd", 3),
        ("sd", 4),
    ]
    assert state.history_of(397, "sd", 3) == [(27003, 13.4)]
    assert state.history_of(397, "sd", 4) == [(27003, 13.7)]
    mas = state.charts[(397, "sd", 3)]
    rem = state.charts[(397, "sd", 4)]
    assert (mas.notes_tap, mas.notes_hold, mas.notes_slide, mas.notes_break) == (
        446,
        37,
        64,
        34,
    )
    assert (
        rem.notes_tap,
        rem.notes_hold,
        rem.notes_slide,
        rem.notes_touch,
        rem.notes_break,
    ) == (446, 19, 106, 0, 43)
    assert rem.designer == "Luxizhel"
    # 幂等：下一轮 maimaiinfo 旧谱在场也不回退
    await songdb.rebuild(payloads)
    state = await songdb.State.load()
    assert state.history_of(397, "sd", 3) == [(27003, 13.4)]
    assert state.history_of(397, "sd", 4) == [(27003, 13.7)]
    assert state.charts[(397, "sd", 3)].notes_tap == 446


def test_revival_rechart_version_guards_same_gen_new_song():
    """复活换谱判定：同代新曲（27001/27002 明细批次）不误判，只有跨代才覆盖。

    生产实测误判面：OV3RCLOCK（组 27002/源 27000）、天靈靈地靈靈等四首
    MAGiCAL 期内新曲组版本来自 MuNET 明细批次，源版本同为 27000 基码——
    若按「组版本 == otoge 版本」直接重放，会把新曲当复活换谱覆盖。
    """
    from nonebot_plugin_awmc_helper.core import store, songdb

    can_do = [
        {"title": "Can Do", "version": "27003", "release": "261016", "lev_bas": "4"}
    ]
    same_gen = [
        {"title": "OV3RCLOCK", "version": "27001", "release": "260925", "lev_bas": "4"}
    ]
    g = store.SongSheetGroup(song_id=1, kind="sd", version=15000)
    assert songdb._revival_rechart_version(g, 15000, can_do, "sd") == 27003
    g.version = 27003
    assert songdb._revival_rechart_version(g, 15000, can_do, "sd") == 27003
    g.version = 27001
    assert songdb._revival_rechart_version(g, 27000, same_gen, "sd") is None
    # 新曲首建（组=源=otoge 版本）同样不动
    g.version = 27001
    fresh = [{"title": "X", "version": "27001", "release": "260925", "lev_bas": "4"}]
    assert songdb._revival_rechart_version(g, 27001, fresh, "sd") is None
