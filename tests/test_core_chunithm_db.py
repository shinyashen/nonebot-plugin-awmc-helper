"""中二数据层管线测试（core.chunithm_db：拉取/写库/指纹/容错/视图）。

respx mock 落雪与 GitHub raw；数据库走 tmp_path 隔离；指纹进程变量在
fixture 内重置。
"""

from pathlib import Path

import respx
import pytest

BASE_LXNS = "https://maimai.lxns.net/api/v0/chunithm"
BASE_OTOGE = "https://raw.githubusercontent.com/zvuc/otoge-db/main/chunithm/data"
BASE_CHUNICONST = (
    "https://raw.githubusercontent.com/unknnownnn003/chuni-const/main/site/data"
)


@pytest.fixture
async def db(tmp_path: Path, monkeypatch):
    from nonebot_plugin_awmc_helper.core import store, chunithm_db

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    chunithm_db.CURRENT_CHU_FINGERPRINT = None
    yield
    store.set_db_file(None)
    chunithm_db.CURRENT_CHU_FINGERPRINT = None


def _mock_lxns(m):
    """落雪端点 mock（快照驱动）。"""
    import chu_fixtures

    m.get(f"{BASE_LXNS}/song/list?notes=true").respond(
        json={"success": True, "code": 0, "data": chu_fixtures.make_chu_lxns_songs()}
    )
    m.get(f"{BASE_LXNS}/alias/list").respond(
        json={"success": True, "code": 0, "data": chu_fixtures.make_chu_lxns_aliases()}
    )


def _mock_otoge(m):
    """otoge-db 三文件 mock。"""
    import chu_fixtures

    for name, data in (
        ("music-ex.json", chu_fixtures.make_otoge_live()),
        ("music-ex-intl.json", chu_fixtures.make_otoge_intl()),
        ("music-ex-deleted.json", chu_fixtures.make_otoge_deleted()),
    ):
        m.get(f"{BASE_OTOGE}/{name}").respond(json=data)


@respx.mock
@pytest.mark.asyncio
async def test_fetch_chuniconst_binary_catalog():
    """catalog.gz 必须按原始字节下载，不能先走 JSON 解析。

    回归：此前误用 ``fetch_github_raw``，Response.json() 在 gzip 字节上
    抛 ``InvalidJSON``，补充源因此每轮都报“返回了无效数据”。
    """
    import gzip
    import json

    from nonebot_plugin_awmc_helper.core import chunithm_db

    snapshot = Path(__file__).parent / "data/snapshots/chu_chuniconst_catalog.json"
    catalog = json.loads(snapshot.read_text(encoding="utf-8"))
    index = "catalog-test.json.gz"
    with respx.mock(assert_all_called=True) as m:
        m.get(f"{BASE_CHUNICONST}/manifest.json").respond(json={"index": index})
        m.get(f"{BASE_CHUNICONST}/{index}").respond(
            content=gzip.compress(json.dumps(catalog).encode())
        )
        table = await chunithm_db.fetch_chuniconst()

    assert table is not None
    assert table[2490][2] == 9.0


@respx.mock
@pytest.mark.asyncio
async def test_refresh_full_pipeline(db):
    """全链：双源在场 → 整表替换 + 别名快照 + 指纹 + 视图可用。"""
    from nonebot_plugin_awmc_helper.core import store, chunithm_db

    with respx.mock(assert_all_called=False) as m:
        _mock_lxns(m)
        _mock_otoge(m)
        result = await chunithm_db.refresh()
    assert result["status"] == "ok"
    assert result["jp_available"]
    assert result["cn_songs"] == 13
    assert result["we_charts"] == 13  # 落雪 6 + Random×6 + 独立 1
    assert result["aliases"] > 0
    # 库落表：曲/谱/别名行齐
    song_rows, chart_rows = await store.load_chu_catalog()
    assert len(song_rows) == result["songs"]
    assert len(chart_rows) == result["charts"]
    aliases = await store.load_chu_aliases(["lxns"])
    assert 3 in aliases  # B.B.K.K.B.K.K. 别名入库
    # 指纹：进程变量 + kv 一致
    assert chunithm_db.CURRENT_CHU_FINGERPRINT == result["fingerprint"]
    assert (await store.kv_get(chunithm_db.FP_KV_KEY)) == result["fingerprint"]
    # 视图：CN 口径物化
    view = await chunithm_db.chu_songs()
    assert len(view) == 13
    bkk = next(s for s in view if s.id == 3)
    assert bkk.locked is False
    locked_row = next(s for s in view if s.id == 2605)
    assert locked_row.locked  # 落雪 locked 透传


@pytest.mark.asyncio
async def test_chart_link_backfill_detection(db):
    """升级后的旧库只要整列 chart_link 为空，就触发后台回填。"""
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core import store, chunithm_db

    song_rows, chart_rows = chunithm_db._catalog_to_rows(
        chu_fixtures.make_chu_catalog()
    )
    for row in chart_rows:
        row.chart_link = None
    await store.replace_chu_catalog(song_rows, chart_rows)
    assert await chunithm_db._needs_chart_link_backfill()

    song_rows, chart_rows = chunithm_db._catalog_to_rows(
        chu_fixtures.make_chu_catalog()
    )
    for row in chart_rows:
        row.chart_link = None
    chart_rows[0].chart_link = "01/01046mst"
    await store.replace_chu_catalog(song_rows, chart_rows)
    assert not await chunithm_db._needs_chart_link_backfill()


@respx.mock
@pytest.mark.asyncio
async def test_refresh_lxns_failure_keeps_snapshot(db):
    """落雪缺档 → 整轮放弃，库内现状（快照降级）不变、指纹不变。"""
    from nonebot_plugin_awmc_helper.core import chunithm_db

    with respx.mock(assert_all_called=False) as m:
        _mock_lxns(m)
        _mock_otoge(m)
        await chunithm_db.refresh()
    fp = chunithm_db.CURRENT_CHU_FINGERPRINT
    with respx.mock(assert_all_called=False) as m:
        m.get(f"{BASE_LXNS}/song/list?notes=true").respond(status_code=503)
        result = await chunithm_db.refresh()
    assert result["status"] == "cn_unavailable"
    assert chunithm_db.CURRENT_CHU_FINGERPRINT == fp  # 快照降级：库与指纹不动


@respx.mock
@pytest.mark.asyncio
async def test_refresh_otoge_failure_merges_cn_only(db):
    """otoge 缺档 → 键级合并 CN 行：JP 列与 JP-only 行保留旧值。"""
    from nonebot_plugin_awmc_helper.core import store, chunithm_db

    with respx.mock(assert_all_called=False) as m:
        _mock_lxns(m)
        _mock_otoge(m)
        await chunithm_db.refresh()
    with respx.mock(assert_all_called=False) as m:
        _mock_lxns(m)
        m.get(f"{BASE_OTOGE}/music-ex.json").respond(status_code=500)
        result = await chunithm_db.refresh()
    assert result["status"] == "ok"
    assert not result["jp_available"]
    song_rows, chart_rows = await store.load_chu_catalog()
    by_id = {r.id: r for r in song_rows}
    # JP-only 行保留（ALIVE 2490）
    assert 2490 in by_id
    assert by_id[2490].version_jp == "LUMINOUS"
    # 交集曲 JP 列保留旧值
    assert by_id[3].version_jp == "無印"
    assert by_id[3].image is not None
    # CN 列照常刷新（locked 仍在）
    assert by_id[2605].locked
    # otoge chart_link 属于 JP 侧字段：otoge 缺档合并时保留旧链接。
    assert (
        next(
            c
            for c in chart_rows
            if c.song_id == 3 and c.difficulty == 2 and c.we_id == 0
        ).chart_link
        == "01/01046exp"
    )
    # otoge 先发谱行保留（2175 Ultima JP 行）
    assert any(
        c.difficulty == 4 and c.version_cn is None
        for c in chart_rows
        if c.song_id == 2175
    )
    # 落雪 WE 归挂行保留（we_id=8020）
    assert any(c.we_id == 8020 for c in chart_rows)


@respx.mock
@pytest.mark.asyncio
async def test_refresh_empty_payload_aborts(db):
    """融合产物为空（异常 payload）→ 本轮放弃。"""
    import chu_fixtures

    from nonebot_plugin_awmc_helper.core import chunithm_db

    with respx.mock(assert_all_called=False) as m:
        m.get(f"{BASE_LXNS}/song/list?notes=true").respond(json={"songs": []})
        m.get(f"{BASE_LXNS}/alias/list").respond(
            json=chu_fixtures.make_chu_lxns_aliases()
        )
        result = await chunithm_db.refresh()
    assert result["status"] == "empty"


@respx.mock
@pytest.mark.asyncio
async def test_restore_fingerprint_from_kv(db):
    """冷启动指纹恢复：kv 回填进程变量（幂等，不覆盖已有值）。"""
    from nonebot_plugin_awmc_helper.core import store, chunithm_db

    await store.kv_set(chunithm_db.FP_KV_KEY, "abc123")
    chunithm_db.CURRENT_CHU_FINGERPRINT = None
    await chunithm_db.restore_fingerprint()
    assert chunithm_db.CURRENT_CHU_FINGERPRINT == "abc123"
    chunithm_db.CURRENT_CHU_FINGERPRINT = "already"
    await chunithm_db.restore_fingerprint()
    assert chunithm_db.CURRENT_CHU_FINGERPRINT == "already"  # 幂等


@respx.mock
@pytest.mark.asyncio
async def test_rows_catalog_roundtrip(db):
    """行 ⇄ 融合态往返：物量 JSON、we_id/kanji/star、双轨字段无损。"""
    from nonebot_plugin_awmc_helper.core import store, chunithm_db
    from nonebot_plugin_awmc_helper.core.games.chunithm import fusion
    from nonebot_plugin_awmc_helper.core.games.chunithm.enums import ChuDifficulty

    with respx.mock(assert_all_called=False) as m:
        _mock_lxns(m)
        _mock_otoge(m)
        result = await chunithm_db.refresh()
    song_rows, chart_rows = await store.load_chu_catalog()
    catalog = chunithm_db._rows_to_catalog(song_rows, chart_rows)
    assert fusion.fingerprint(catalog) == result["fingerprint"]  # 往返指纹一致
    bkk = catalog[3]
    we = next(c for c in bkk.charts if c.difficulty == ChuDifficulty.WORLDS_END)
    assert we.we_id == 8020
    assert we.we_kanji == "戻"
    assert we.star == 4
    assert we.notes is not None
    assert we.notes.tap == 599
    exp = next(c for c in bkk.charts if c.difficulty == ChuDifficulty.EXPERT)
    assert exp.chart_link == "01/01046exp"


# ---------------------------------------------------------------------------
# CN 定数交叉对账（水鱼 vs 落雪，2026-12-03 接入：防单源错值无感知）
# ---------------------------------------------------------------------------


@respx.mock
@pytest.mark.asyncio
async def test_crosscheck_divingfish(db):
    """对账四态：交集一致零差异、差异记 warning、0.0 哨兵跳过、水鱼失败
    返回 -1 不影响主管线。"""

    import respx

    from nonebot_plugin_awmc_helper.core import chunithm_db

    base = "https://www.diving-fish.com/api/chunithmprober"

    def _lxns_payload():
        import chu_fixtures

        return chu_fixtures.make_chu_lxns_songs()

    with respx.mock(assert_all_called=False) as m:
        _mock_lxns(m)
        # 水鱼：B.B.K.K.B.K.K.(3) EXP 落雪 10.0 一致、MASTER 改 9.9 制造差异、
        # BAS 0.0 哨兵跳过；其余曲目条目缺失 = 天然不在交集
        df_rows = [
            {
                "id": 3,
                "title": "B.B.K.K.B.K.K.",
                "ds": [0.0, 6.0, 10.0, 9.9, 13.7, 0.0],
            }
        ]
        m.get(f"{base}/music_data").respond(json=df_rows)
        songs = await chunithm_db._fetch_lxns_songs_for_test()
        diffs = await chunithm_db._crosscheck_divingfish(songs)
        assert diffs == 1  # 仅 MASTER 一处差异（BAS 哨兵跳过、EXP 一致）

    # 水鱼失败 → -1（主管线不受影响）
    with respx.mock(assert_all_called=False) as m2:
        _mock_lxns(m2)
        m2.get(f"{base}/music_data").respond(500)
        songs = await chunithm_db._fetch_lxns_songs_for_test()
        assert await chunithm_db._crosscheck_divingfish(songs) == -1


# ---------------------------------------------------------------------------
# 曲目削除判定（Q71，用户拍板 2026-12-03）：CN disabled/条目消失、JP 现役
# 缺席、复活自动恢复；缺档轮不误报
# ---------------------------------------------------------------------------


def _lxns_with_disabled():
    import copy

    import chu_fixtures

    songs = copy.deepcopy(chu_fixtures.make_chu_lxns_songs()["songs"])
    for s in songs:
        if s["id"] == 3:  # B.B.K.K.B.K.K. 打标国服下架
            s["disabled"] = True
    return {"songs": songs}


@respx.mock
@pytest.mark.asyncio
async def test_disabled_song_excluded_from_cn_view(db):
    """落雪 disabled 打标 → CN 列不设（CN 视图排除）；otoge 在役走 JP 行。"""

    from nonebot_plugin_awmc_helper.core import store, chunithm_db

    with respx.mock(assert_all_called=False) as m:
        m.get(f"{BASE_LXNS}/song/list?notes=true").respond(
            json={"success": True, "code": 0, "data": _lxns_with_disabled()}
        )
        m.get(f"{BASE_LXNS}/alias/list").respond(
            json={"success": True, "code": 0, "data": {"aliases": []}}
        )
        _mock_otoge(m)
        result = await chunithm_db.refresh()

    assert result["status"] == "ok"
    rows, _ = await store.load_chu_catalog()
    by_id = {r.id: r for r in rows}
    # 3 号曲：CN 列不设（otoge 现役 → JP 行形态）
    assert by_id[3].version_cn is None
    assert by_id[3].version_jp is not None
    # 其余曲不受影响（27 タイガーランペイジ 正常 CN）
    assert by_id[27].version_cn is not None


@respx.mock
@pytest.mark.asyncio
async def test_removal_and_revival_detection(db):
    """删除检测：首轮正常入库（含 ALIVE JP 行）→ 二轮 otoge 移除 ALIVE →
    报告 jp_removed 并整表替换后行消失；三轮 otoge 恢复 → 复活（jp_added）。"""
    import copy

    import chu_fixtures

    from nonebot_plugin_awmc_helper.core import chunithm_db

    with respx.mock(assert_all_called=False) as m:
        _mock_lxns(m)
        _mock_otoge(m)
        first = await chunithm_db.refresh()
    assert first["status"] == "ok"
    assert first["removals"]["jp_removed"] == 0  # 首轮无旧库对比基线差异

    live = copy.deepcopy(chu_fixtures.make_otoge_live())
    live = [e for e in live if e.get("id") != "2490"]  # otoge 移除 ALIVE（id 为字符串）
    with respx.mock(assert_all_called=False) as m:
        _mock_lxns(m)
        m.get(f"{BASE_OTOGE}/music-ex.json").respond(json=live)
        m.get(f"{BASE_OTOGE}/music-ex-intl.json").respond(
            json=chu_fixtures.make_otoge_intl()
        )
        m.get(f"{BASE_OTOGE}/music-ex-deleted.json").respond(
            json=chu_fixtures.make_otoge_deleted()
        )
        second = await chunithm_db.refresh()
    assert second["removals"]["jp_removed"] == 1
    from nonebot_plugin_awmc_helper.core import store

    rows, _ = await store.load_chu_catalog()
    assert all(r.id != 2490 for r in rows)  # 行删除语义（整表替换）

    with respx.mock(assert_all_called=False) as m:
        _mock_lxns(m)
        _mock_otoge(m)  # ALIVE 回归现役 → 复活
        third = await chunithm_db.refresh()
    assert third["removals"]["jp_added"] >= 1
    rows, _ = await store.load_chu_catalog()
    assert any(r.id == 2490 for r in rows)


@respx.mock
@pytest.mark.asyncio
async def test_removal_jp_skipped_when_otoge_missing(db):
    """otoge 缺档轮：JP 侧不判定（防整轮误报消失），CN 侧照常。"""

    from nonebot_plugin_awmc_helper.core import chunithm_db

    with respx.mock(assert_all_called=False) as m:
        _mock_lxns(m)
        _mock_otoge(m)
        await chunithm_db.refresh()
    with respx.mock(assert_all_called=False) as m:
        _mock_lxns(m)
        m.get(f"{BASE_OTOGE}/music-ex.json").respond(500)
        m.get(f"{BASE_OTOGE}/music-ex-intl.json").respond(500)
        m.get(f"{BASE_OTOGE}/music-ex-deleted.json").respond(500)
        result = await chunithm_db.refresh()
    assert result["status"] == "ok"
    assert result["removals"]["jp_removed"] == 0
    assert result["removals"]["jp_added"] == 0
