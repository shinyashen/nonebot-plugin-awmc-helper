"""SaltMeta compacted-next 解析与日服 fill 回填测试。"""

import httpx
import respx
import pytest
from sqlmodel import select
from songdb_fixtures import (
    make_lxns,
    make_all_data,
    make_dschange,
    make_divingfish,
    make_otoge_live,
    make_otoge_deleted,
)


@pytest.fixture
async def db(tmp_path):
    from nonebot_plugin_awmc_helper.core import store

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    yield store
    store.set_db_file(None)


def _chart(
    kind_index: int,
    difficulty: int,
    level: str,
    value: float,
    *,
    designer: str = "-",
    notes: list | None = None,
    jp: bool = True,
    cn: bool = False,
) -> list:
    regions = []
    if jp:
        regions.append(["jp", level, value, 0])
    if cn:
        regions.append(["cn", level, value, ["raw", "舞萌DX 2026"]])
    return [
        kind_index,
        difficulty,
        regions,
        designer,
        notes if notes is not None else [10, 2, 1, 0, 3],
        None,
    ]


def _music(
    song_id: int,
    title: str,
    charts: list[list],
    *,
    artist: str = "artist",
    bpm: int | None = 150,
    aliases: list[str] | None = None,
    comment: str | None = None,
) -> list:
    return [
        song_id,
        title,
        artist,
        bpm,
        4,
        False,
        charts,
        aliases,
        comment,
    ]


def _payload(musics: list[list]) -> dict:
    return {
        "version": 1,
        "musics": musics,
        "versions": [["MAGiCAL", "", "2026-09-17", 2027]],
    }


def _catalog():
    from nonebot_plugin_awmc_helper.core.ext import saltmeta

    return saltmeta.parse_metadata(
        _payload(
            [
                _music(
                    2062,
                    "物語たる迄",
                    [
                        _chart(1, 0, "4", 4.0, notes=[192, 12, 4, 4, 4]),
                        _chart(
                            1,
                            3,
                            "13",
                            13.5,
                            designer="Luxizhel",
                            notes=[564, 65, 80, 32, 68],
                        ),
                    ],
                    artist="Mono. feat. るる",
                    bpm=190,
                ),
                _music(
                    2086,
                    "Can Do",
                    [_chart(0, 0, "4", 4.0)],
                ),
                _music(
                    1154,
                    "居並ぶ穀物と溜息まじりの運送屋",
                    [
                        _chart(0, 3, "13", 13.8),
                        _chart(1, 3, "14", 14.0),
                    ],
                ),
                _music(
                    111983,
                    "[奏]T氏の話を信じるな",
                    [
                        _chart(
                            2,
                            10,
                            "【奏】",
                            13.0,
                            designer="SaltMeta",
                            notes=[None, None, None, 0, None],
                        )
                    ],
                    artist="ピノキオピー",
                    bpm=143,
                    comment="salt comment",
                ),
            ]
        )
    )


def test_parse_compacted_filters_jp_and_folds_utage_id():
    """只保留 JP；宴 6 位 id 拆根/level；纯 CN 重复条目不进入索引。"""
    from nonebot_plugin_awmc_helper.core.ext import saltmeta

    catalog = saltmeta.parse_metadata(
        _payload(
            [
                _music(
                    8,
                    "True Love Song",
                    [
                        _chart(
                            0,
                            0,
                            "5",
                            5.0,
                            notes=[63, 23, 8, None, 2],
                        )
                    ],
                ),
                _music(
                    100851,
                    "犬日和。(はっぴー歌唱Ver)",
                    [_chart(2, 10, "13?", 13.0, jp=False, cn=True)],
                ),
                _music(
                    100851,
                    "[幸]犬日和。(はっぴー歌唱Ver)",
                    [_chart(2, 10, "【幸】", 13.0)],
                ),
            ]
        )
    )

    assert len(catalog.musics) == 2
    normal = catalog.find("True Love Song", "sd")[0]
    assert normal.root_id == 8
    assert normal.charts[0].notes == (63, 23, 8, 0, 2)
    utage = catalog.find("[幸]犬日和。(はっぴー歌唱Ver)", "utage")[0]
    assert utage.raw_id == 100851
    assert utage.root_id == 851
    assert utage.utage_level_id == 0
    assert catalog.find("犬日和。(はっぴー歌唱Ver)", "utage") == []


def test_parse_rejects_unsupported_compacted_version():
    from nonebot_plugin_awmc_helper.core.ext import ExtError, saltmeta

    with pytest.raises(ExtError):
        saltmeta.parse_metadata({"version": 2, "musics": [], "versions": []})


@respx.mock
@pytest.mark.asyncio
async def test_fetch_catalog_reads_cdn_compacted_payload():
    from nonebot_plugin_awmc_helper.core.ext import saltmeta

    route = respx.get(saltmeta._CDN_URL).mock(
        return_value=httpx.Response(200, json=_payload([]))
    )
    catalog = await saltmeta.fetch_catalog()
    assert route.called
    assert catalog.musics == ()


def test_build_fill_docs_normal_utage_missing_group_and_conflict():
    """覆盖新曲、宴谱、已有曲缺组与同名异 id 冲突四类形态。"""
    from nonebot_plugin_awmc_helper.core import songdb
    from nonebot_plugin_awmc_helper.core.ext import saltmeta

    state = songdb.State()
    # Can Do 已有旧根 id，但尚无组；SaltMeta 的新 id 不得重绑。
    state.song(397).title = "Can Do"
    # 居並ぶ只有 DX 组；SaltMeta 应只补缺的 SD 组。
    state.song(1154).title = "居並ぶ穀物と溜息まじりの運送屋"
    state.group(1154, "dx").version = 21000

    normal_item = {
        "title": "物語たる迄",
        "artist": "Mono. feat. るる",
        "catcode": "maimai",
        "version": "27006",
        "date_added": "20261127",
        "release": "261127",
        "bpm": "190",
        "image_url": "cover-normal.png",
        "dx_lev_bas": "4",
        "dx_lev_bas_i": "4.0",
        "dx_lev_bas_notes_tap": "192",
        "dx_lev_bas_notes_hold": "12",
        "dx_lev_bas_notes_slide": "4",
        "dx_lev_bas_notes_touch": "4",
        "dx_lev_bas_notes_break": "4",
        "dx_lev_mas": "13",
        "dx_lev_mas_i": "13.5",
        "dx_lev_mas_designer": "Luxizhel",
        "dx_lev_mas_notes_tap": "564",
        "dx_lev_mas_notes_hold": "65",
        "dx_lev_mas_notes_slide": "80",
        "dx_lev_mas_notes_touch": "32",
        "dx_lev_mas_notes_break": "68",
    }
    can_do_item = {
        "title": "Can Do",
        "artist": "GRANRODEO",
        "catcode": "POPS＆アニメ",
        "version": "27003",
        "date_added": "20261016",
        "lev_bas": "4",
        "lev_bas_i": "4.0",
    }
    inarau_item = {
        "title": "居並ぶ穀物と溜息まじりの運送屋",
        "artist": "kategaho",
        "catcode": "maimai",
        "version": "27002",
        "date_added": "20200917",
        "release": "261002",
        "lev_bas": "3",
        "lev_bas_i": "3.0",
        "dx_lev_bas": "4",
        "dx_lev_bas_i": "4.0",
    }
    utage_item = {
        "title": "[奏]T氏の話を信じるな",
        "artist": "ピノキオピー",
        "catcode": "宴会場",
        "version": "27006",
        "date_added": "20261127",
        "release": "261127",
        "bpm": "143",
        "image_url": "cover-utage.png",
        "lev_utage": "13?",
        "lev_utage_designer": "T氏の譜面は右側だ",
        "buddy": "○",
        "kanji": "奏",
        "comment": "T氏の譜面は右側だ",
    }

    docs, stats = saltmeta.build_fill_docs(
        _catalog(),
        state,
        [can_do_item, inarau_item, normal_item, utage_item],
    )

    assert set(docs) == {"1983", "2062", "1154"}
    assert "2086" not in docs
    assert "397" not in docs
    assert stats["conflicts"] >= 1

    normal = docs["2062"]
    assert normal["title"] == "物語たる迄"
    assert normal["bpm"] == "190"
    assert normal["image_url"] == "cover-normal.png"
    dx = normal["sheets"]["dx"]
    assert dx["version"] == 27006
    assert dx["date"] == 261127
    assert [c["level_id"] for c in dx["contents"]] == [0, 3]
    assert dx["contents"][1]["level"] == [13.5]
    assert dx["contents"][1]["designer"] == "Luxizhel"
    assert dx["contents"][1]["notes"] == [564, 65, 80, 32, 68]

    missing_sd = docs["1154"]
    assert set(missing_sd["sheets"]) == {"sd"}
    assert missing_sd["sheets"]["sd"]["version"] == 27002
    # SD 日期口径沿用 otoge/apply_jp：取 date_added，而非复活/追加 release。
    assert missing_sd["sheets"]["sd"]["date"] == 20200917

    utage = docs["1983"]["sheets"]["utage"]
    assert utage["version"] == 27006
    assert utage["date"] == 261127
    content = utage["contents"][0]
    assert content["level_id"] == 1
    assert content["kanji"] == "奏"
    assert content["is_buddy"] is True
    assert content["level"] == [13.0]
    assert content["comment"] == "T氏の譜面は右側だ"


def _payloads():
    return {
        "maimaiinfo": make_all_data(),
        "dschange": make_dschange(),
        "otoge_db": make_otoge_live(),
        "otoge_deleted": make_otoge_deleted(),
        "lxns": make_lxns(),
        "divingfish": make_divingfish(),
    }


@pytest.mark.asyncio
async def test_full_refresh_runs_saltmeta_after_munet_and_clears_pending(
    db, monkeypatch
):
    """完整管线：MuNET 后跑 SaltMeta，同轮建曲并清 pending，二次执行幂等。"""
    from nonebot_plugin_awmc_helper.core import (
        dan,
        work,
        store,
        songdb,
    )
    from nonebot_plugin_awmc_helper.core import (
        songs as songs_mod,
    )
    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.ext import munet, saltmeta

    payloads = _payloads()
    utage_item = {
        "title": "[奏]T氏の話を信じるな",
        "artist": "ピノキオピー",
        "catcode": "宴会場",
        "version": "27006",
        "date_added": "20261127",
        "release": "261127",
        "bpm": "143",
        "image_url": "cover-utage.png",
        "lev_utage": "13?",
        "kanji": "奏",
        "comment": "T氏の譜面は右側だ",
        "buddy": "○",
    }
    payloads["otoge_db"] = [
        (
            {**entry, "version": "27006", "date_added": "261127"}
            if entry["title"] == "物語はここから"
            else entry
        )
        for entry in payloads["otoge_db"]
    ] + [utage_item]
    catalog = saltmeta.parse_metadata(
        _payload(
            [
                _music(
                    2020,
                    "物語はここから",
                    [
                        _chart(
                            1,
                            0,
                            "4",
                            4.0,
                            notes=[192, 12, 4, 4, 4],
                        ),
                        _chart(
                            1,
                            3,
                            "13",
                            13.5,
                            designer="Luxizhel",
                            notes=[564, 65, 80, 32, 68],
                        ),
                    ],
                    artist="OSTER project feat. Kanata.N",
                    bpm=190,
                ),
                _music(
                    111983,
                    "[奏]T氏の話を信じるな",
                    [_chart(2, 10, "【奏】", 13.0)],
                    artist="ピノキオピー",
                    bpm=143,
                ),
            ]
        )
    )

    monkeypatch.setattr(plugin_config, "awmc_munet_batch", True)
    monkeypatch.setattr(plugin_config, "awmc_saltmeta_fill", True)

    async def fake_refresh_all(
        *,
        include_cn: bool,
        include_jp: bool,
        capture: dict | None = None,
        flush_pending_after: bool = True,
    ) -> dict:
        assert include_cn
        assert include_jp
        assert flush_pending_after is False
        result = await songdb.rebuild(payloads)
        if capture is not None:
            capture["otoge_db"] = payloads["otoge_db"]
        return result

    async def fake_munet() -> dict:
        # 常规曲由 MuNET 先建；SaltMeta 后置后不得覆盖其谱师/定数。
        await songdb.apply_supplement_docs(
            "munet",
            {
                "2020": {
                    "title": "物語はここから",
                    "artist": "OSTER project feat. Kanata.N",
                    "genre": "maimai",
                    "bpm": "190",
                    "sheets": {
                        "dx": {
                            "version": 27006,
                            "date": 261127,
                            "contents": [
                                {
                                    "level_id": 3,
                                    "designer": "MuNET",
                                    "notes": [564, 65, 80, 32, 68],
                                    "level": [13.5],
                                }
                            ],
                        }
                    },
                }
            },
        )
        return {"status": "batch", "entries": 1}

    async def fake_fetch() -> saltmeta.SaltMetaCatalog:
        return catalog

    async def noop_prerender() -> str:
        return "ok"

    async def noop_ensure() -> None:
        return None

    async def noop_refresh_songs() -> bool:
        return True

    async def noop_dan_refresh() -> dict:
        return {}

    monkeypatch.setattr(songdb, "refresh_all", fake_refresh_all)
    monkeypatch.setattr(munet, "run_batch_supplement", fake_munet)
    monkeypatch.setattr(saltmeta, "fetch_catalog", fake_fetch)
    monkeypatch.setattr(songs_mod, "prerender_templates", noop_prerender)
    monkeypatch.setattr(songs_mod, "_ensure_templates", noop_ensure)
    monkeypatch.setattr(songs_mod.song_service, "refresh", noop_refresh_songs)
    monkeypatch.setattr(dan, "refresh", noop_dan_refresh)
    monkeypatch.setattr(work, "schedule_rebuild", lambda: None)

    result = await songs_mod.full_refresh()
    assert result["munet_batch"]["entries"] == 1
    assert result["saltmeta_fill"]["created"] == 1
    assert result["pending_merged"] == 2
    state = await songdb.State.load()
    assert state.songs[2020].title == "物語はここから"
    assert state.groups[(2020, "dx")].version == 27006
    assert state.chart(2020, "dx", 3).designer == "MuNET"
    assert state.history_of(2020, "dx", 3) == [(27006, 13.5)]
    assert state.chart(1983, "utage", 1).kanji == "奏"
    assert state.chart(1983, "utage", 1).is_buddy

    async with store.session() as session:
        pending = list((await session.exec(select(store.SongPending))).all())
    assert pending == []

    # 第二轮：已有组，SaltMeta 不再重复生成/覆盖。
    second = await saltmeta.run_fill(otoge_entries=payloads["otoge_db"])
    assert second["matched_songs"] == 0
    assert second["created"] == 0


@pytest.mark.asyncio
async def test_saltmeta_fill_can_be_disabled(db, monkeypatch):
    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.ext import saltmeta

    monkeypatch.setattr(plugin_config, "awmc_saltmeta_fill", False)
    assert await saltmeta.run_fill() == {"status": "disabled"}


@pytest.mark.asyncio
async def test_cold_start_uses_full_pipeline(db, monkeypatch):
    """空库冷启动必须走含 MuNET/SaltMeta 的完整管线，不再直调基础重建。"""
    from nonebot_plugin_awmc_helper.core import songs as songs_mod
    from nonebot_plugin_awmc_helper.core import songdb

    called = False

    async def fake_is_empty() -> bool:
        return True

    async def fake_full_refresh() -> dict:
        nonlocal called
        called = True
        return {"songs": 1}

    async def should_not_load() -> bool:
        raise AssertionError("空库完整刷新后不应再手工 load")

    monkeypatch.setattr(songdb, "is_empty", fake_is_empty)
    monkeypatch.setattr(songs_mod, "full_refresh", fake_full_refresh)
    monkeypatch.setattr(songs_mod.song_service, "load", should_not_load)
    await songs_mod._startup_load()
    assert called
