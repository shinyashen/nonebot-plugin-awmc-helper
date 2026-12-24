"""core/store 列自动迁移与生态引擎工厂测试。

覆盖：
- 旧库缺列经 init_db 自动补齐（简单列按模型定义生成 ADD COLUMN），
  旧行保留且新列取模型语义默认值（如 ``divingfish_oauth`` 旧行读 False）；
- 全新库建表路径不变（各表列集与模型完全一致）；
- 幂等：连续两次 init_db 不报错、不重复加列；
- 自动迁移不可为的列（NOT NULL + default_factory）走 warning 并跳过；
- ``create_plugin_engine`` / ``init_plugin_db`` 工厂直调（兄弟仓接法）。
"""

import sqlite3
from pathlib import Path

import pytest
from sqlmodel import SQLModel
from sqlalchemy import inspect as sa_inspect

# 旧版 user_binding（补 divingfish_oauth 等列前的真实形态，与
# test_core_store.py 的历史用例同源）：缺 5 个后加简单列
_LEGACY_USER_BINDING_DDL = (
    "CREATE TABLE user_binding ("
    "platform VARCHAR NOT NULL, user_id VARCHAR NOT NULL, service VARCHAR, "
    "divingfish_username VARCHAR, divingfish_import_token VARCHAR, "
    "lxns_friend_code INTEGER, lxns_token VARCHAR, theme VARCHAR, "
    "bound_at VARCHAR, PRIMARY KEY (platform, user_id))"
)

# 旧版 arcade（缺后加简单列 updated_by）
_LEGACY_ARCADE_DDL = (
    "CREATE TABLE arcade ("
    "id INTEGER NOT NULL, name VARCHAR NOT NULL, address VARCHAR NOT NULL, "
    "province VARCHAR NOT NULL, mall VARCHAR NOT NULL, machines INTEGER NOT NULL, "
    "person INTEGER NOT NULL, is_custom BOOLEAN NOT NULL, "
    "updated_at VARCHAR NOT NULL, PRIMARY KEY (id))"
)


def _pragma_columns(db_path: Path, table: str) -> set[str]:
    """读某表现有列名集合。"""
    con = sqlite3.connect(db_path)
    try:
        return {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
    finally:
        con.close()


@pytest.mark.asyncio
async def test_auto_migration_backfills_legacy_columns(tmp_path: Path):
    """旧库缺简单列 → init_db 按模型定义自动补齐，旧行保留、默认值符合模型语义。"""
    from nonebot_plugin_awmc_helper.core import store

    legacy = tmp_path / "legacy.db"
    con = sqlite3.connect(legacy)
    con.execute(_LEGACY_USER_BINDING_DDL)
    con.execute(_LEGACY_ARCADE_DDL)
    con.execute(
        "INSERT INTO user_binding (platform, user_id, service, theme, bound_at) "
        "VALUES ('qq', '10001', 'divingfish', 'circle', '2026-01-01 00:00:00')"
    )
    con.execute(
        "INSERT INTO arcade (id, name, address, province, mall, machines, person, "
        "is_custom, updated_at) "
        "VALUES (1, '游戏厅', '某地', '某省', '某mall', 4, 2, 1, '2026-01-01 00:00:00')"
    )
    con.commit()
    con.close()

    store.set_db_file(legacy)
    try:
        await store.init_db()

        # 两表列集都与模型对齐（多表一次遍历）
        assert _pragma_columns(legacy, "user_binding") == set(
            store.UserBinding.__table__.columns.keys()
        )
        assert _pragma_columns(legacy, "arcade") == set(
            store.Arcade.__table__.columns.keys()
        )

        # 旧行保留；后加 bool 列旧行读 False 而非 NULL（与原手写
        # NOT NULL DEFAULT 0 的语义一致，`is True` 类判定不漏行）
        binding = await store.get_binding("qq", "10001")
        assert binding is not None
        # 旧行没有 OAuth 标记：保留个人字段，但 source 偏好按 OAuth-only 清理
        assert (binding.service, binding.theme) == ("", "circle")
        assert binding.divingfish_oauth is False
        assert binding.lxns_refresh_token is None

        arcade = await store.get_arcade(1)
        assert arcade is not None
        assert (arcade.name, arcade.machines, arcade.person) == ("游戏厅", 4, 2)
        assert arcade.is_custom is True
        assert arcade.updated_by == ""  # 常量默认补齐

        # 后加列可正常写入读出
        binding.lxns_refresh_token = "rt"
        await store.save_binding(binding)
        got = await store.get_binding("qq", "10001")
        assert got is not None
        assert got.lxns_refresh_token == "rt"
    finally:
        store.set_db_file(None)


@pytest.mark.asyncio
async def test_fresh_db_schema_matches_models(tmp_path: Path):
    """全新库：建表路径不变，本仓全部表一次建齐、列集与模型一致。"""
    from nonebot_plugin_awmc_helper.core import store

    fresh = tmp_path / "fresh.db"
    store.set_db_file(fresh)
    try:
        await store.init_db()
        tables = store._own_tables()
        assert len(tables) >= 19
        for name, table in tables.items():
            assert _pragma_columns(fresh, name) == set(table.columns.keys()), (
                f"表 {name} 列集与模型不一致"
            )
    finally:
        store.set_db_file(None)


@pytest.mark.asyncio
async def test_default_theme_migration_to_circle_is_one_shot(tmp_path: Path):
    """历史持久化的 prism_plus 默认值一次性迁移；迁移后显式选择不再覆盖。"""
    from sqlmodel import delete

    from nonebot_plugin_awmc_helper.core import store

    db = tmp_path / "theme-migration.db"
    store.set_db_file(db)
    try:
        await store.init_db()
        binding = store.UserBinding(
            platform="qq",
            user_id="10001",
            service="divingfish",
            theme="prism_plus",
        )
        profile = store.UserGameProfile(
            platform="qq",
            user_id="10001",
            game="maimai",
            service="divingfish",
            theme="prism_plus",
        )
        await store.save_binding(binding)
        await store.save_profile(profile)
        async with store.session() as session:
            await session.exec(
                delete(store.KvCache).where(
                    store.KvCache.key == "migrate_default_theme_circle_v1"
                )
            )
            await session.commit()

        await store.init_db()
        got = await store.get_binding("qq", "10001")
        got_profile = await store.get_profile("qq", "10001", "maimai")
        assert got is not None
        assert got.theme == "circle"
        assert got_profile is not None
        assert got_profile.theme == "circle"

        got.theme = "prism_plus"
        got_profile.theme = "prism_plus"
        await store.save_binding(got)
        await store.save_profile(got_profile)
        await store.init_db()
        got = await store.get_binding("qq", "10001")
        got_profile = await store.get_profile("qq", "10001", "maimai")
        assert got is not None
        assert got.theme == "prism_plus"
        assert got_profile is not None
        assert got_profile.theme == "prism_plus"
    finally:
        store.set_db_file(None)


@pytest.mark.asyncio
async def test_normalize_invalid_service_preferences(tmp_path: Path):
    """迁移留下的悬空数据源必须清空；有效凭据选择保持原值。"""
    from nonebot_plugin_awmc_helper.core import store

    db = tmp_path / "service-normalize.db"
    store.set_db_file(db)
    try:
        await store.init_db()
        bindings = [
            store.UserBinding(
                platform="OneBot V11",
                user_id="invalid-lxns",
                service="lxns",
            ),
            store.UserBinding(
                platform="OneBot V11",
                user_id="valid-df",
                service="divingfish",
                divingfish_oauth=True,
                divingfish_ref="ref:subject",
            ),
            store.UserBinding(
                platform="OneBot V11",
                user_id="valid-lxns",
                service="lxns",
                lxns_token="jwt",
                lxns_refresh_token="rt",
                lxns_friend_code=123456789012,
            ),
            store.UserBinding(
                platform="OneBot V11",
                user_id="invalid-net",
                service="net",
                net_sega_id="sega",
            ),
        ]
        for binding in bindings:
            await store.save_binding(binding)
        profiles = [
            store.UserGameProfile(
                platform="OneBot V11",
                user_id="invalid-lxns",
                game="maimai",
                service="lxns",
                theme="circle",
            ),
            store.UserGameProfile(
                platform="OneBot V11",
                user_id="invalid-lxns",
                game="chunithm",
                service="lxns",
                theme="mint",
                lxns_friend_code=345678901234,
            ),
            store.UserGameProfile(
                platform="OneBot V11",
                user_id="valid-df",
                game="chunithm",
                service="divingfish",
                theme="mint",
            ),
            store.UserGameProfile(
                platform="OneBot V11",
                user_id="invalid-net",
                game="maimai",
                service="net",
                theme="circle",
            ),
            store.UserGameProfile(
                platform="OneBot V11",
                user_id="invalid-net",
                game="chunithm",
                service="net",
                theme="mint",
            ),
        ]
        for profile in profiles:
            await store.save_profile(profile)

        await store.init_db()

        async def services(platform: str, user_id: str):
            binding = await store.get_binding(platform, user_id)
            maimai = await store.get_profile(platform, user_id, "maimai")
            chunithm = await store.get_profile(platform, user_id, "chunithm")
            return (
                binding.service if binding else "<missing>",
                maimai.service if maimai else None,
                chunithm.service if chunithm else None,
            )

        assert await services("OneBot V11", "invalid-lxns") == ("", "", "")
        assert await services("OneBot V11", "valid-df") == (
            "divingfish",
            None,
            "divingfish",
        )
        assert await services("OneBot V11", "valid-lxns") == ("lxns", None, None)
        assert await services("OneBot V11", "invalid-net") == ("", "", "")
    finally:
        store.set_db_file(None)


@pytest.mark.asyncio
async def test_init_db_idempotent(tmp_path: Path):
    """连续两次 init_db：不报错、不重复加列（列集不变）。"""
    from nonebot_plugin_awmc_helper.core import store

    db = tmp_path / "idem.db"
    store.set_db_file(db)
    try:
        await store.init_db()
        snapshot = {name: _pragma_columns(db, name) for name in store._own_tables()}
        await store.init_db()
        assert {
            name: _pragma_columns(db, name) for name in store._own_tables()
        } == snapshot
    finally:
        store.set_db_file(None)


@pytest.mark.asyncio
async def test_unmigratable_column_warns_and_skips(tmp_path: Path, monkeypatch):
    """NOT NULL + default_factory 列（kv_cache.updated_at）无法自动迁移：
    log.error 提醒走特例通道，跳过该列且不中断建库（error 级：旧库该列
    将永久缺失、运行期触列才爆，建库期就该高优暴露）。"""
    from nonebot_plugin_awmc_helper.core import store

    legacy = tmp_path / "warn.db"
    con = sqlite3.connect(legacy)
    con.execute(
        "CREATE TABLE kv_cache ("
        "key VARCHAR NOT NULL, payload VARCHAR NOT NULL, PRIMARY KEY (key))"
    )
    con.commit()
    con.close()

    errors: list[str] = []

    class _Recorder:
        def error(self, msg, *args):
            errors.append(str(msg) % args if args else str(msg))

    monkeypatch.setattr(store, "logger", _Recorder())

    store.set_db_file(legacy)
    try:
        await store.init_db()  # 不因缺列抛错
        assert any("kv_cache.updated_at" in e for e in errors), (
            f"未对不可迁移列告警：{errors}"
        )
        # 缺列保持缺失（等特例通道登记），其余表正常建齐
        assert _pragma_columns(legacy, "kv_cache") == {"key", "payload"}
        names = {
            row[0]
            for row in sqlite3.connect(legacy).execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert "user_binding" in names
    finally:
        store.set_db_file(None)


@pytest.mark.asyncio
async def test_create_plugin_engine_factory(tmp_path: Path):
    """引擎工厂直调（兄弟仓 arcade/score-updater 后续的接法）：
    拼路径建 aiosqlite 引擎 → init_plugin_db 幂等建表 → 文件落位、表存在。"""
    from nonebot_plugin_awmc_helper.core import store

    engine = store.create_plugin_engine(str(tmp_path), "factory.db")  # str 形参覆盖
    try:
        await store.init_plugin_db(engine, SQLModel.metadata)
        await store.init_plugin_db(engine, SQLModel.metadata)  # 幂等
        assert (tmp_path / "factory.db").exists()
        async with engine.connect() as conn:
            tables = await conn.run_sync(
                lambda sync_conn: set(sa_inspect(sync_conn).get_table_names())
            )
        assert {"user_binding", "arcade", "kv_cache"} <= tables
    finally:
        await engine.dispose()


class _StubConn:
    """create_all 桩：run_sync 按脚本逐轮抛错，脚本耗尽后成功。"""

    def __init__(self, script: list[Exception]):
        self.script = script
        self.calls = 0

    async def run_sync(self, fn, *args, **kwargs):
        self.calls += 1
        if self.calls <= len(self.script):
            raise self.script[self.calls - 1]
        return None


class _StubEngine:
    def __init__(self, script: list[Exception]):
        self.conn = _StubConn(script)

    def begin(self):
        return self

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *exc_info):
        return False


@pytest.mark.asyncio
async def test_init_plugin_db_race_retry():
    """建表竞态有界重试（2026-10-06 CI py3.14 实锤：xdist 多 worker 交错时
    单轮重试可再次撞 already-exists）：连续两轮撞车第三轮收敛；非竞态
    OperationalError 不重试、首轮即上抛。"""
    from nonebot_plugin_awmc_helper.core import store

    race = _StubEngine(
        [
            sqlite3.OperationalError("table arcade already exists"),
            sqlite3.OperationalError("table kv_cache already exists"),
        ]
    )
    await store.init_plugin_db(race, SQLModel.metadata)  # 第三轮收敛不抛
    assert race.conn.calls == 3

    fatal = _StubEngine([sqlite3.OperationalError("unable to open database file")])
    with pytest.raises(sqlite3.OperationalError, match="unable to open"):
        await store.init_plugin_db(fatal, SQLModel.metadata)
    assert fatal.conn.calls == 1


@pytest.mark.asyncio
async def test_binding_row_without_profile_falls_back(tmp_path: Path):
    """D6 拆表：绑定行有、档案行无（一次性迁移脚本未跑/未触写路径）时
    运行时自洽——读路径回落绑定列原值，写路径懒建档（回填脚本本身不入库、
    不在测试引用面，local/scratch/migrate_user_game_profile.py）。"""
    from nonebot_plugin_awmc_helper.core import store

    legacy = tmp_path / "split.db"
    con = sqlite3.connect(legacy)
    con.execute(
        "CREATE TABLE user_binding ("
        "platform VARCHAR NOT NULL, user_id VARCHAR NOT NULL, service VARCHAR, "
        "divingfish_username VARCHAR, divingfish_import_token VARCHAR, "
        "lxns_friend_code INTEGER, lxns_token VARCHAR, theme VARCHAR, "
        "net_sega_id VARCHAR, net_password VARCHAR, bound_at VARCHAR, "
        "PRIMARY KEY (platform, user_id))"
    )
    con.execute(
        "INSERT INTO user_binding (platform, user_id, service, theme, "
        "lxns_friend_code, net_sega_id, net_password, bound_at) "
        "VALUES ('qq', '10001', 'lxns', 'circle', 123456, 'sega', 'pw', "
        "'2026-01-01 00:00:00')"
    )
    con.commit()
    con.close()

    store.set_db_file(legacy)
    try:
        await store.init_db()
        # 旧人工 Token 无 refresh_token，不再构成 OAuth，service 清理但字段保留
        assert await store.get_profile("qq", "10001", "maimai") is None
        binding = await store.get_binding("qq", "10001")
        assert binding is not None
        assert (binding.service, binding.theme, binding.lxns_friend_code) == (
            "",
            "circle",
            123456,
        )
        # 写路径懒建档（BindingService._save 双写）：首次保存即对齐
        binding.net_password = "pw2"
        await store.save_binding(binding)
        await store.save_profile_from_binding("qq", "10001", "maimai", binding)
        profile = await store.get_profile("qq", "10001", "maimai")
        assert profile is not None
        assert (profile.service, profile.theme, profile.net_password) == (
            "",
            "circle",
            "pw2",
        )
    finally:
        store.set_db_file(None)


@pytest.mark.asyncio
async def test_binding_service_profile_mirror(tmp_path: Path):
    """D6 读路径镜像 + 双写：BindingService.get 以档案为权威覆盖内存字段，
    写路径（set_service 等）同步回写两表；解绑清档案。"""
    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core import binding as binding_mod

    db = tmp_path / "mirror.db"
    store.set_db_file(db)
    try:
        await store.init_db()
        svc = binding_mod.binding_service

        b = await svc.ensure("qq", "10001")
        # ensure 已双写舞萌默认档案
        profile = await store.get_profile("qq", "10001", "maimai")
        assert profile is not None
        assert profile.service == b.service

        # 档案为权威：直接改档案后 get 读到镜像值（绑定行列不变）
        profile.theme = "circle"
        profile.lxns_friend_code = 424242
        await store.save_profile(profile)
        got = await svc.get("qq", "10001")
        assert got is not None
        assert (got.theme, got.lxns_friend_code) == ("circle", 424242)

        # 写路径双写：set_service 同步进档案
        await svc.bind_lxns(got, token="jwt", refresh_token="rt", friend_code=777)
        mirrored = await store.get_profile("qq", "10001", "maimai")
        assert mirrored is not None
        assert (mirrored.service, mirrored.lxns_friend_code) == ("lxns", 777)
        assert (await store.get_binding("qq", "10001")).lxns_friend_code == 777

        # 中二档案默认值：service 取中二部署默认（lxns）、theme mint（D17）
        chu = await svc.profile_of(got, "chunithm")
        assert (chu.service, chu.theme) == ("lxns", "mint")
        await svc.bind_chunithm_friend_code(chu, 999)
        chu2 = await store.get_profile("qq", "10001", "chunithm")
        assert chu2 is not None
        assert chu2.lxns_friend_code == 999

        # 解绑：绑定行与全游戏档案一起清
        assert await svc.unbind("qq", "10001")
        assert await store.get_binding("qq", "10001") is None
        assert await store.get_profile("qq", "10001", "maimai") is None
        assert await store.get_profile("qq", "10001", "chunithm") is None
    finally:
        store.set_db_file(None)
