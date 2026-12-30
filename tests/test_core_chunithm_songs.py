"""中二查歌族服务测试（core.chunithm_songs：双视图/WE 排除/别名索引/fallback）。

数据 = 真实快照端到端（respx mock 落雪/otoge → refresh 写库 → 服务从库读），
与 test_core_chunithm_db 同源快照；锚定曲与场景见 chu_fixtures docstring。
"""

from pathlib import Path

import respx
import pytest

BASE_LXNS = "https://maimai.lxns.net/api/v0/chunithm"
BASE_OTOGE = "https://raw.githubusercontent.com/zvuc/otoge-db/main/chunithm/data"


@pytest.fixture
async def db(tmp_path: Path, monkeypatch):
    from nonebot_plugin_awmc_helper.core import store, chunithm_db

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    chunithm_db.CURRENT_CHU_FINGERPRINT = None
    yield
    store.set_db_file(None)
    chunithm_db.CURRENT_CHU_FINGERPRINT = None


@pytest.fixture(autouse=True)
def _reset_service(db):
    """服务缓存按用例隔离（catalog/索引随库重建；xdist 防串库）。"""
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service

    chu_song_service._catalog = None
    chu_song_service._fingerprint = None
    chu_song_service._alias_index = {}
    chu_song_service._ready.clear()
    yield
    chu_song_service._catalog = None
    chu_song_service._fingerprint = None
    chu_song_service._alias_index = {}
    chu_song_service._ready.clear()


async def _load_library() -> None:
    """快照端到端：双源 mock → refresh 写库 → 服务就绪。"""
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core import chunithm_db

    with respx.mock(assert_all_called=False) as m:
        m.get(f"{BASE_LXNS}/song/list?notes=true").respond(
            json={
                "success": True,
                "code": 0,
                "data": chu_fixtures.make_chu_lxns_songs(),
            }
        )
        m.get(f"{BASE_LXNS}/alias/list").respond(
            json={
                "success": True,
                "code": 0,
                "data": chu_fixtures.make_chu_lxns_aliases(),
            }
        )
        for name, data in (
            ("music-ex.json", chu_fixtures.make_otoge_live()),
            ("music-ex-intl.json", chu_fixtures.make_otoge_intl()),
            ("music-ex-deleted.json", chu_fixtures.make_otoge_deleted()),
        ):
            m.get(f"{BASE_OTOGE}/{name}").respond(json=data)
        result = await chunithm_db.refresh()
    assert result["status"] == "ok"


@pytest.mark.asyncio
async def test_views_cn_and_jp(db):
    """CN 视图 = 落雪口径（is_cn）；JP 视图含 JP-only 曲（完整日服视图）。"""
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service

    await _load_library()
    catalog = await chu_song_service.ensure_loaded()
    # 真实锚：B.B.K.K.B.K.K.（3，交集）/ ALIVE（2490，JP-only）/ SOMA TONE
    # （3024，Mate 代 JP-only）
    assert catalog[3].is_cn
    assert catalog[3].is_jp
    assert not catalog[2490].is_cn
    assert catalog[2490].is_jp

    cn_rows = await chu_song_service._view("cn")
    jp_rows = await chu_song_service._view("jp")
    assert all(r.is_cn for r in cn_rows)
    assert all(r.is_jp for r in jp_rows)
    assert 3 in {r.id for r in cn_rows}
    assert 2490 in {r.id for r in jp_rows}
    assert 2490 not in {r.id for r in cn_rows}


@pytest.mark.asyncio
async def test_we_only_row_excluded_from_search(db):
    """WE-only 独立行（8090 Title 招）不进搜索域，id 直查可达（对齐舞萌排宴）。"""
    from nonebot_plugin_awmc_helper.core.chunithm_songs import (
        is_we_only,
        chu_song_service,
    )

    await _load_library()
    row = await chu_song_service.by_id(8090, "jp")
    assert row is not None
    assert is_we_only(row)
    # 搜索域排除（标题/定数/曲师均不命中 WE-only 行）
    assert 8090 not in {r.id for r in await chu_song_service.search_title("Title")}
    assert 8090 not in {r.id for r in await chu_song_service.search_title("招", "jp")}
    # id 直查可达（JP fallback 打标）
    hit = await chu_song_service.resolve_id(8090)
    assert hit is not None
    got, jp = hit
    assert got.id == 8090
    assert jp is True


@pytest.mark.asyncio
async def test_resolve_id_cn_first_jp_fallback(db):
    """resolve_id：CN 命中不打标；JP-only 打「日服限定」标。"""
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service

    await _load_library()
    hit = await chu_song_service.resolve_id(3)
    assert hit is not None
    row, jp = hit
    assert row.id == 3
    assert jp is False
    hit = await chu_song_service.resolve_id(2490)
    assert hit is not None
    row, jp = hit
    assert row.id == 2490
    assert jp is True
    assert await chu_song_service.resolve_id(99999999) is None


@pytest.mark.asyncio
async def test_search_title_exact_first(db):
    """标题子串匹配精确命中置顶（对齐舞萌 by_title_fuzzy 语义）。"""
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service

    await _load_library()
    # ALIVE 为 JP-only：CN 视图未命中、JP 视图精确命中置顶（真实快照原型）
    assert await chu_song_service.search_title("ALIVE", "cn") == []
    rows = await chu_song_service.search_title("ALIVE", "jp")
    assert rows
    assert rows[0].title.lower() == "alive"


@pytest.mark.asyncio
async def test_search_designer_equivalence_exact_first(db, monkeypatch):
    """谱师查歌等价类包含式 + 精确命中置前（Q78①，对齐舞萌 by_note_designer）：

    - 实名包含式：查询 Techno Kitchen 命中 CN 曲 3/6/2175，JP 视图另有 JP-only
      的 2267（合作串「Techno Kitchen + ?」只挂在 2267 的 WE 谱——WE 谱师不
      参与，2267 经其 MASTER 署名命中）；仅 WE 署名的曲（805 厨二級・亜馬森杯）
      不命中；
    - 查询别名（中文昵称）：「杰克」→ Jack → 3（ADV）/27（EXP）；昵称不出
      现于署名，恒走包含式；
    - 排序：署名与查询全等的曲在前——快照无「精确与部分命中并存」的真实
      谱面对，借真实曲行 3 把 ADVANCED 署名改写为（构造）合作串验证。"""
    from nonebot_plugin_awmc_helper.core import designer
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty

    # 别名图为进程态（舞萌侧用例可能升温）：置空保证 needle 集只含查询别名
    monkeypatch.setattr(designer, "_alias_graph_memo", None)
    await _load_library()

    rows = await chu_song_service.search_designer("Techno Kitchen")
    assert [r.id for r in rows] == [3, 6, 2175]
    assert [
        r.id for r in await chu_song_service.search_designer("Techno Kitchen", "jp")
    ] == [3, 2175, 2267]
    # 归一包含式：大小写/空白差异不敏（与舞萌谱师查歌同原语）
    assert [r.id for r in await chu_song_service.search_designer("technokitchen")] == [
        3,
        6,
        2175,
    ]
    assert await chu_song_service.search_designer("厨二級・亜馬森杯") == []

    # 查询别名：中文昵称 → 等价类代表名
    assert {r.id for r in await chu_song_service.search_designer("杰克")} == {3, 27}

    # 精确命中置前：（构造）合作串署名 = 部分命中
    catalog = await chu_song_service.ensure_loaded()
    adv = next(
        c
        for c in catalog[3].charts
        if c.difficulty == ChuDifficulty.ADVANCED and not c.is_we
    )
    assert adv.note_designer == "Jack"
    adv.note_designer = "Jack×Test（构造）"
    rows = await chu_song_service.search_designer("Jack")
    assert [r.id for r in rows] == [27, 3]


@pytest.mark.asyncio
async def test_search_level_value_skips_we_and_null(db):
    """定数搜索：bas/adv（定数 NULL）与 WE 不参与；宿主谱面命中即整曲命中。"""
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service

    await _load_library()
    catalog = await chu_song_service.ensure_loaded()
    bbbkk = catalog[3]
    # 快照曲必有 EXP/MAS 定数（真实 payload 全谱面带物量与定数）
    ds_values = [
        c.level_value for c in bbbkk.charts if c.level_value is not None and not c.is_we
    ]
    assert ds_values
    lo, hi = min(ds_values), max(ds_values)
    rows = await chu_song_service.search_level_value(lo, hi)
    assert 3 in {r.id for r in rows}


@pytest.mark.asyncio
async def test_alias_index_native_lookup(db):
    """别名索引：落雪快照别名（bbkkbkk → B.B.K.K.B.K.K.）可定位 CN 视图。"""
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service

    await _load_library()
    rows, _ = await chu_song_service.by_alias_detail("bbkkbkk")
    assert [r.id for r in rows] == [3]


@pytest.mark.asyncio
async def test_alias_strip_prefix_fallback(db):
    """手写谱面前缀（未收录形态）剥一层重查兜底。"""
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service

    await _load_library()
    rows, strip_info = await chu_song_service.by_alias_detail("dx bbkkbkk")
    assert [r.id for r in rows] == [3]
    assert strip_info is not None
    assert strip_info[1] == "dx"


@pytest.mark.asyncio
async def test_local_alias_hot_reload(db):
    """本地别名写入 → reload_aliases 热更新索引（对齐舞萌 reload_alias_index）。"""
    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service

    await _load_library()
    await chu_song_service.ensure_loaded()  # 预热：索引在写入前已建
    assert await store.add_local_alias(3, "测试本地别名", "u1", game="chunithm")
    rows, _ = await chu_song_service.by_alias_detail("测试本地别名")
    assert rows == []  # 未热更新前不命中
    await chu_song_service.reload_aliases()
    rows, _ = await chu_song_service.by_alias_detail("测试本地别名")
    assert [r.id for r in rows] == [3]


@pytest.mark.asyncio
async def test_aliases_of_native_and_inherited(db):
    """aliases_of 返回 (native, inherited)：native 含快照+本地，inherited 走
    挂接继承（无挂接时空组）。"""
    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service

    await _load_library()
    native, inherited = await chu_song_service.aliases_of(3)
    assert "bbkkbkk" in native
    assert inherited == []
    # 挂接继承：舞萌规范表写同 norm_title 曲（构造原型，同曲师）→ 重算挂接
    # （song_alias 读时继承测试在 test_core_work，此处只验证服务出口）
    from nonebot_plugin_awmc_helper.core import work

    async with store.session() as db:
        db.add(store.SongRow(id=8, title="B.B.K.K.B.K.K.", artist="nora2r"))
        await db.commit()
    await work.rebuild_music_work()
    await chu_song_service.reload_aliases()
    native, inherited = await chu_song_service.aliases_of(3)
    assert inherited == []  # 舞萌行无别名快照：继承组为空但挂接已成立
    peers = await store.work_peers_of("chunithm", 3)
    assert [(p.game, p.song_id) for p in peers] == [("maimai", 8)]


@pytest.mark.asyncio
async def test_adapter_briefs(db):
    """ChunithmAdapter 协议面：brief 字段与查歌列表（注册表内可达）。"""
    from nonebot_plugin_awmc_helper.core.games.registry import (
        GAME_CHUNITHM,
        adapter_of,
    )

    await _load_library()
    adapter = adapter_of(GAME_CHUNITHM)
    assert adapter is not None
    brief = await adapter.brief_of(3)
    assert brief is not None
    assert brief.game == GAME_CHUNITHM
    assert brief.song_id == 3
    assert brief.title == "B.B.K.K.B.K.K."
    assert brief.version  # CN 批次名（显示串非数字码）
    assert {
        b.song_id
        for b in await adapter.briefs_by_title(
            "ALIVE",
        )
    } == set()
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service

    jp_rows = await chu_song_service.search_title("ALIVE", "jp")
    assert {r.id for r in jp_rows} == {2490}


@pytest.mark.asyncio
async def test_search_title_normalized(db):
    """标题搜索走 normalize_text 归一（2026-12-04 线上「中二查歌 神鸣」
    NOT_FOUND 回归）：日文汉字标题对简体输入可命中。

    快照原型：2605「優勝Princess♡」→ 简体输入「优胜」；2838「神鳴」
    不在快照，用同类简繁对（優→优）等价构造。"""
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service

    await _load_library()
    rows = await chu_song_service.search_title("优胜")
    assert [r.id for r in rows] == [2605]
    # 精确优先仍生效（归一后相等置顶）
    rows = await chu_song_service.search_title("優勝Princess♡")
    assert rows
    assert rows[0].id == 2605


@pytest.mark.asyncio
async def test_search_title_han_skeleton(db):
    """中二标题走汉字骨架：假名与变体字形不阻断简体查询。"""
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service
    from nonebot_plugin_awmc_helper.core.games.chunithm.fusion import ChuSongData

    await chu_song_service.inject(
        {
            9001: ChuSongData(
                id=9001,
                title="橙の幻想郷音頭",
                artist="テスト",
                version_cn=10000,
            ),
            9002: ChuSongData(
                id=9002,
                title="零號車輛",
                artist="seatrus",
                version_cn=10000,
            ),
            9003: ChuSongData(
                id=9003,
                title="（构造）白色标题",
                artist="テスト",
                version_cn=10000,
            ),
        }
    )
    assert [row.id for row in await chu_song_service.search_title("橙幻想乡音头")] == [
        9001
    ]
    assert [row.id for row in await chu_song_service.search_title("〇号车辆")] == [9002]
    assert await chu_song_service.search_title("白coy") == []


@pytest.mark.asyncio
async def test_search_title_safe_folding_and_exact_readings(db):
    """中二视图共用特殊字母转写与精确标题读法，且不扩散人工规则。"""
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service
    from nonebot_plugin_awmc_helper.core.games.chunithm.fusion import ChuSongData

    await chu_song_service.inject(
        {
            2539: ChuSongData(
                id=2539,
                title="Ωκεανος",
                artist="テスト",
                version_cn=10000,
            ),
            2767: ChuSongData(
                id=2767,
                title="HeinousЯeaper",
                artist="テスト",
                version_cn=10000,
            ),
            9101: ChuSongData(
                id=9101,
                title="FLΛME/FRΦST",
                artist="テスト",
                version_cn=10000,
            ),
            9102: ChuSongData(
                id=9102,
                title="NEVER GET OVER",
                artist="テスト",
                version_cn=10000,
            ),
            9103: ChuSongData(
                id=9103,
                title="HYP3RTRIBE",
                artist="テスト",
                version_cn=10000,
            ),
        }
    )

    async def ids(query: str) -> list[int]:
        return [row.id for row in await chu_song_service.search_title(query)]

    assert await ids("okeanos") == [2539]
    assert await ids("Ωκεανος") == [2539]
    assert await ids("heinousreaper") == [2767]
    assert await ids("HeinousЯeaper") == [2767]
    assert await ids("flame frost") == [9101]
    assert await ids("flame/frost") == [9101]
    assert await ids("n3v3r") == [9102]
    assert await ids("hypertribe") == [9103]
