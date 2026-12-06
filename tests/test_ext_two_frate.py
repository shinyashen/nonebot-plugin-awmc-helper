"""core/ext/two_frate：2fRATE 排行榜拉取层测试（respx mock + kv_cache 行为）。

榜单/单人帧走 Worker 公开 JSON（登记制自申告数据）；缓存礼仪（榜单 10min /
单人 30min）与过期回退口径为消费契约，网络失败降级旧缓存亦在此覆盖。
"""

import httpx
import respx
import pytest

API = "https://2frate.want131611.workers.dev/"


@pytest.fixture
def tf():
    """被测模块（懒导入：collection 时 nonebot 未初始化）。"""
    from nonebot_plugin_awmc_helper.core.ext import two_frate as mod

    return mod


@pytest.fixture
async def db(tmp_path):
    from nonebot_plugin_awmc_helper.core import store

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    yield
    store.set_db_file(None)


def _raw_entry(**overrides):
    """最小榜单条目（ＲｅＭｉＲｉＡ 形状：v3 + magical + 三档 rate 齐全）。"""
    entry = {
        "id": "2d79dd1af5a54324",
        "name": "ＲｅＭｉＲｉＡ",
        "icon": "2ff489b159eec051.png",
        "anonymous": False,
        "rateFull": 13.324,
        "rateCap6": 12.288,
        "rateCap5": 11.037,
        "hasTop50": True,
        "updatedAt": "2026-11-30T07:49:38.579Z",
        "formulaVersion": "v3",
        "constVersion": "magical",
    }
    entry.update(overrides)
    return entry


def _raw_frame():
    """单人三帧最小样本（full 两行 / cap6 一行 / cap5 一行）。"""
    return {
        "full": [
            {
                "name": "カゲロウデイズ",
                "kind": "ST",
                "diff": "Re:MASTER",
                "level": "14",
                "const": 14.1,
                "estimated": False,
                "score": 2628,
                "max": 2628,
                "star": 7,
                "value": 14.017,
                "rare": 0,
            },
            {
                "name": "ViRTUS",
                "kind": "DX",
                "diff": "MASTER",
                "level": "14+",
                "const": 14.6,
                "estimated": False,
                "score": 3187,
                "max": 3189,
                "star": 6.9,
                "value": 13.749,
                "rare": 0.15,
            },
        ],
        "cap6": [
            {
                "name": "ViRTUS",
                "kind": "DX",
                "diff": "MASTER",
                "level": "14+",
                "const": 14.6,
                "estimated": False,
                "score": 3187,
                "max": 3189,
                "star": 6.0,
                "value": 13.22,
                "rare": 0.15,
            }
        ],
        "cap5": [
            {
                "name": "ViRTUS",
                "kind": "DX",
                "diff": "MASTER",
                "level": "14+",
                "const": 14.6,
                "estimated": False,
                "score": 3187,
                "max": 3189,
                "star": 5.0,
                "value": 10.66,
                "rare": 0,
            }
        ],
    }


@respx.mock
async def test_fetch_ranking_list_parses_and_caches(tf, db):
    """榜单解析为条目 + 二次调用走缓存（仅一次 HTTP）。"""
    route = respx.get(url__startswith=API).mock(
        return_value=httpx.Response(
            200,
            json={
                "ok": True,
                "updated": "2026-12-06T00:00:00Z",
                "list": [_raw_entry()],
            },
        )
    )
    entries = await tf.fetch_ranking_list()
    assert len(entries) == 1
    e = entries[0]
    assert e.name == "ＲｅＭｉＲｉＡ"
    assert e.id == "2d79dd1af5a54324"
    assert e.rate_full == 13.324
    assert e.has_top50 is True
    assert route.call_count == 1
    again = await tf.fetch_ranking_list()
    assert route.call_count == 1  # TTL 内走 kv_cache
    assert again[0].name == e.name


@respx.mock
async def test_fetch_ranking_list_stale_fallback_on_error(tf, db, monkeypatch):
    """缓存过期 + 上游业务错误：降级回旧缓存不抛错；无缓存才抛 ExtError。"""
    route = respx.get(url__startswith=API).mock(
        return_value=httpx.Response(200, json={"ok": True, "list": [_raw_entry()]})
    )
    await tf.fetch_ranking_list()
    assert route.call_count == 1
    # TTL 过期（time.time 前跳）→ 重拉失败 → 回退旧缓存
    real_time = tf.time.time
    monkeypatch.setattr(
        "nonebot_plugin_awmc_helper.core.ext.two_frate.time",
        type("T", (), {"time": staticmethod(lambda: real_time() + tf.LIST_TTL + 1)}),
    )
    route.mock(return_value=httpx.Response(200, json={"ok": False}))
    stale = await tf.fetch_ranking_list()
    assert stale[0].name == "ＲｅＭｉＲｉＡ"
    # 清空缓存 → 失败直接抛 ExtError
    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core.ext import ExtError

    await store.kv_set(tf._KV_LIST, None)
    with pytest.raises(ExtError):
        await tf.fetch_ranking_list()


@respx.mock
async def test_fetch_player_top50_shape_and_cache(tf, db):
    """单人帧只回 top50 本体（favorite 不混入）；二次调用走缓存。"""
    respx.get(url__regex=r".*\?top50=abc&t=\d+").mock(
        return_value=httpx.Response(
            200, json={"ok": True, "top50": _raw_frame(), "favorite": None}
        )
    )
    frame = await tf.fetch_player_top50("abc")
    assert set(frame.keys()) == {"full", "cap6", "cap5"}
    assert len(frame["full"]) == 2
    frame2 = await tf.fetch_player_top50("abc")
    assert frame2 == frame


@respx.mock
async def test_fetch_player_icon_hash_and_reject(tf, db, tmp_path, monkeypatch):
    """图标：非哈希名直接 None 不出网；哈希名取图落盘缓存（二次不出网）。"""
    monkeypatch.setattr(tf, "online_item_cache_dir", lambda kind: tmp_path / kind)
    route = respx.get(tf.ICON_BASE + "2ff489b159eec051.png").mock(
        return_value=httpx.Response(200, content=b"pngbytes")
    )
    assert await tf.fetch_player_icon("camera") is None
    data = await tf.fetch_player_icon("2ff489b159eec051.png")
    assert data == b"pngbytes"
    assert route.call_count == 1
    again = await tf.fetch_player_icon("2ff489b159eec051.png")
    assert again == b"pngbytes"
    assert route.call_count == 1  # 第二次走文件缓存


def test_entries_filters_invalid_rows(tf):
    """非对象行 / 无名行剔除；has_top50 需 id 俱在。"""
    raw = [
        _raw_entry(),
        {"name": "无名无 id", "hasTop50": True},
        "junk",
        {"id": "x", "anonymous": True, "name": "匿名#XYZ"},
    ]
    entries = tf._entries(raw)
    assert len(entries) == 3
    assert entries[0].has_top50 is True
    assert entries[1].has_top50 is False  # 无 id → 视为未公开 b50
    assert entries[2].anonymous is True
