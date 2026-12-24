"""跨游戏枢纽测试（music_work 重算 / 别名读时继承 / 本地别名共享写入）。

可用插件栈 fixture（D16 共享层口径）；数据库走 tmp_path 隔离。
"""

from pathlib import Path

import pytest

GAME_MAI = "maimai"
GAME_CHU = "chunithm"


@pytest.fixture
async def db(tmp_path: Path):
    from nonebot_plugin_awmc_helper.core import store

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    yield
    store.set_db_file(None)


async def _seed(db, mai_rows, chu_rows):
    """写入舞萌/中二曲条目（重算匹配输入）。"""
    from nonebot_plugin_awmc_helper.core import store

    async with store.session() as s:
        for sid, title, artist in mai_rows:
            s.add(store.SongRow(id=sid, title=title, artist=artist))
        for sid, title, artist in chu_rows:
            s.add(store.ChuSongRow(id=sid, title=title, artist=artist))
        await s.commit()


@pytest.mark.asyncio
async def test_rebuild_auto_and_manual(db):
    """重算：双条件自动挂接；manual/locked 成员与作品永不撤销。"""
    from nonebot_plugin_awmc_helper.core import work, store

    await _seed(
        db,
        [(100, "ALIVE", "ClariS"), (200, "Silver Sky", "P*Light")],
        [
            (2490, "ALIVE", "ClariS「リコリス・リコイル」"),
            (2500, "silver  sky", "P*Light"),
        ],
    )
    result = await work.rebuild_music_work()
    assert result["auto_pairs"] == 2
    members = await store.load_music_work_members()
    assert len(members) == 4
    same_work = {
        m.work_id for m in members if m.game == GAME_MAI and m.song_id == 100
    } & {m.work_id for m in members if m.game == GAME_CHU and m.song_id == 2490}
    assert same_work  # ALIVE 双侧同作品

    # 人工挂接（manual+locked）固定：把 100/2490 转人工，然后重算——成员保持
    async with store.session() as s:
        for m in await store.load_music_work_members():
            if m.song_id in (100, 2490):
                m.match_method = "manual"
                m.locked = True
                s.add(m)
        await s.commit()
    # 改掉中二侧曲师使自动条件不再满足
    async with store.session() as s:
        row = await s.get(store.ChuSongRow, 2490)
        row.artist = "别的人"
        s.add(row)
        await s.commit()
    result = await work.rebuild_music_work()
    members = await store.load_music_work_members()
    locked = [m for m in members if m.locked]
    assert {m.song_id for m in locked} == {100, 2490}
    # manual 2 行保留 + (200, 2500) auto 对仍在（双条件仍满足）→ 共 4 行；
    # manual 侧成员不被重建为 auto 行（无同 PK 脏写）
    assert len(members) == 4
    assert not any(
        m.song_id in (100, 2490) and m.match_method == "auto" for m in members
    )


@pytest.mark.asyncio
async def test_rebuild_conflicting_manual_works_skipped(db):
    """两侧分别在**不同**人工作品中的对跳过（同名不同曲的人工裁定优先）。"""
    from nonebot_plugin_awmc_helper.core import work, store

    await _seed(db, [(100, "ALIVE", "A")], [(2490, "ALIVE", "A")])
    # 预置两个独立人工作品，两侧各挂其一
    async with store.session() as s:
        s.add(store.MusicWork(work_id=1, canonical_title="ALIVE 案 A"))
        s.add(store.MusicWork(work_id=2, canonical_title="ALIVE 案 B"))
        s.add(
            store.MusicWorkMember(
                work_id=1,
                game=GAME_MAI,
                song_id=100,
                match_method="manual",
                locked=True,
            )
        )
        s.add(
            store.MusicWorkMember(
                work_id=2,
                game=GAME_CHU,
                song_id=2490,
                match_method="manual",
                locked=True,
            )
        )
        await s.commit()
    result = await work.rebuild_music_work()
    assert result["auto_pairs"] == 0  # 冲突对跳过
    members = await store.load_music_work_members()
    assert len(members) == 2  # 只剩人工两行


@pytest.mark.asyncio
async def test_rebuild_orphan_work_cleanup(db):
    """auto 行拆除后无成员的作品清理（canonical 不留孤儿）。"""
    from sqlmodel import select

    from nonebot_plugin_awmc_helper.core import work, store

    await _seed(db, [(100, "ALIVE", "A")], [(2490, "ALIVE", "A")])
    await work.rebuild_music_work()
    # 中二侧曲师改掉 → auto 拆 → work 孤儿清理
    async with store.session() as s:
        row = await s.get(store.ChuSongRow, 2490)
        row.artist = "B"
        s.add(row)
        await s.commit()
    await work.rebuild_music_work()
    async with store.session() as s:
        works = list((await s.exec(select(store.MusicWork))).all())
        members = list((await s.exec(select(store.MusicWorkMember))).all())
    assert members == []
    assert works == []


@pytest.mark.asyncio
async def test_aliases_of_inherit_with_strip_and_exclude(db):
    """读时继承：原生 > 继承；剥谱面前后缀；黑名单命中不继承。"""
    from nonebot_plugin_awmc_helper.core import work, store

    await _seed(
        db, [(39, "larva", "Hiro"), (2490, "ALIVE", "ClariS")], [(525, "larva", "Hiro")]
    )
    # 建挂接
    await work.rebuild_music_work()
    # 舞萌侧别名：带 [宴] 前缀 / dx 后缀 / 正常名
    await store.save_song_aliases("yuzu", {39: ["[宴]larva", "ラルヴァdx", "毛毛虫"]})
    # 黑名单：毛毛虫 不继承到中二
    await store.add_alias_exclude(GAME_CHU, 525, "毛毛虫")
    native, inherited = await work.aliases_of(GAME_CHU, 525)
    assert native == []
    assert inherited == ["larva", "ラルヴァ"]  # [宴] 与 dx 已剥；黑名单过滤
    # 反向：舞萌读中二继承
    mai_native, mai_inherited = await work.aliases_of(GAME_MAI, 39)
    assert mai_native == ["[宴]larva", "ラルヴァdx", "毛毛虫"]
    assert mai_inherited == []
    # 中二原生别名同样反向继承到舞萌，并沿用同一套去后缀规则。
    await store.save_chu_aliases("lxns", {525: ["幼虫dx"]})
    mai_native, mai_inherited = await work.aliases_of(GAME_MAI, 39)
    assert mai_native == ["[宴]larva", "ラルヴァdx", "毛毛虫"]
    assert mai_inherited == ["幼虫"]


@pytest.mark.asyncio
async def test_alias_exclude_survives_normalizer_upgrade(db):
    """存量 alias_norm 使用旧归一键时，读写均按原文重算并可移除。"""
    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.constants import normalize_text

    async with store.session() as session:
        session.add(
            store.WorkAliasExclude(
                game=GAME_CHU,
                song_id=525,
                alias_norm="旧算法键",
                alias="藏発両覚",
            )
        )
        await session.commit()

    assert normalize_text("藏発両覚") in (
        await store.load_alias_excludes(GAME_CHU)
    ).get(525, set())
    assert await store.remove_alias_exclude(GAME_CHU, 525, "藏发两觉")
    assert (await store.load_alias_excludes(GAME_CHU)).get(525, set()) == set()

    # 新键包含补充平面私用区类字符；SQLite 持久化与读回必须无损。
    assert await store.add_alias_exclude(GAME_CHU, 525, "藏発両覚")
    assert normalize_text("藏发两觉") in (
        await store.load_alias_excludes(GAME_CHU)
    ).get(525, set())
    assert await store.remove_alias_exclude(GAME_CHU, 525, "藏发两觉")


@pytest.mark.asyncio
async def test_local_alias_shared_write(db):
    """本地别名共享写入（D7）：已挂接同曲双游戏生效；单向传递防环。"""
    from nonebot_plugin_awmc_helper.core import work, store

    await _seed(db, [(39, "larva", "Hiro")], [(525, "larva", "Hiro")])
    await work.rebuild_music_work()
    assert await store.add_local_alias(39, "毛毛虫", "u1")
    rows = {r.game: r for r in await store.get_local_aliases(GAME_MAI)}
    rows_chu = {r.game: r for r in await store.get_local_aliases(GAME_CHU)}
    assert 39 in {r.song_id for r in rows.values()}
    assert 525 in {r.song_id for r in rows_chu.values()}  # 双游戏生效
    # 未挂接曲：只写本游戏
    assert await store.add_local_alias(100, "孤儿", "u1")
    assert [r.song_id for r in await store.get_local_aliases(GAME_CHU)] == [525]


@pytest.mark.asyncio
async def test_reload_alias_indexes_skips_unloaded(db):
    """双索引热更新：舞萌侧索引即时可见；中二曲库未加载时不触发加载
    （纯舞萌部署不为一次别名写入拉起中二 catalog）。"""
    from nonebot_plugin_awmc_helper.core import work, store
    from nonebot_plugin_awmc_helper.constants import normalize_text
    from nonebot_plugin_awmc_helper.core.songs import song_service
    from nonebot_plugin_awmc_helper.core.chunithm_songs import chu_song_service

    key = normalize_text("毛毛虫")
    chu_song_service._catalog = None
    chu_song_service._ready.clear()
    try:
        assert await store.add_local_alias(39, "毛毛虫", "u1")
        await work.reload_alias_indexes()
        assert song_service._alias_index.get(key) == {39}
        assert not chu_song_service.is_loaded()
    finally:
        # 进程内单例：不留脏键给后续用例
        song_service._alias_index.pop(key, None)
        chu_song_service._catalog = None
        chu_song_service._ready.clear()
