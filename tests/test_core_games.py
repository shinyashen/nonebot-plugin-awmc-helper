"""多游戏框架基座测试（C1）：共享协议 / 注册表 / 会话游戏解析 / 门禁 /
前缀解析（架构定案 D2/D3/D4/D9 的机制层）。

中二数据层细节归 test_chu_*（纯 pytest 纪律）；本文件是 NoneBot 侧胶水层
（core.games.registry），可用插件栈与 store fixture。
"""

from types import SimpleNamespace

import pytest


@pytest.fixture
async def db(tmp_path):
    from nonebot_plugin_awmc_helper.core import store

    store.set_db_file(tmp_path / "awmc.db")
    await store.init_db()
    yield
    store.set_db_file(None)


def _fake_session(*, user_id="12345678", group=True):
    """registry 解析函数消费的最小 uninfo Session 形态（scene/user/platform）。"""
    from nonebot_plugin_uninfo import SceneType

    scene_type = SceneType.GROUP if group else SceneType.PRIVATE
    return SimpleNamespace(
        scene=SimpleNamespace(type=scene_type, id="87654321"),
        user=SimpleNamespace(id=user_id),
        platform=None,
        adapter=SimpleNamespace(value="OneBot V11"),
    )


# ---------------------------------------------------------------------------
# 协议与注册表（D2）
# ---------------------------------------------------------------------------


def test_registry_has_maimai_adapter():
    """舞萌适配器随模块导入注册（默认游戏），按注册键取用。"""
    from nonebot_plugin_awmc_helper.core.games.registry import (
        GAME_MAIMAI,
        adapter_of,
    )

    adapter = adapter_of(GAME_MAIMAI)
    assert adapter is not None
    assert adapter.game == GAME_MAIMAI
    assert adapter.zh_name == "舞萌DX"


def test_song_brief_fields():
    """SongBrief 是跨游戏条目的展示压缩形态（D2 最小交集字段）。"""
    from nonebot_plugin_awmc_helper.core.games.protocol import (
        GAME_CHUNITHM,
        SongBrief,
    )

    brief = SongBrief(game=GAME_CHUNITHM, song_id=1, title="テスト")
    assert brief.game == GAME_CHUNITHM
    assert brief.aliases == []  # 惰性默认


# ---------------------------------------------------------------------------
# 游戏前缀解析（D3）
# ---------------------------------------------------------------------------


def test_strip_game_prefix_hits():
    """前缀词命中：中英短名、紧贴指令头、空白分隔、大小写归一。"""
    from nonebot_plugin_awmc_helper.core.games.registry import (
        GAME_MAIMAI,
        GAME_CHUNITHM,
        strip_game_prefix,
    )

    assert strip_game_prefix("中二查歌 テスト") == (GAME_CHUNITHM, "查歌 テスト")
    assert strip_game_prefix("chu 查歌 test") == (GAME_CHUNITHM, "查歌 test")
    assert strip_game_prefix("CHUNITHM 查歌") == (GAME_CHUNITHM, "查歌")
    assert strip_game_prefix("中二节奏 id 321") == (GAME_CHUNITHM, "id 321")
    assert strip_game_prefix("mai 查歌") == (GAME_MAIMAI, "查歌")
    assert strip_game_prefix("舞萌帮助") == (GAME_MAIMAI, "帮助")
    assert strip_game_prefix("MAI minfo") == (GAME_MAIMAI, "minfo")


def test_strip_game_prefix_no_hit():
    """非前缀消息原样返回；仅前缀词本身（闲聊）不识别；曲名含前缀词不受影响。"""
    from nonebot_plugin_awmc_helper.core.games.registry import strip_game_prefix

    assert strip_game_prefix("查歌 chu") == (None, "查歌 chu")
    assert strip_game_prefix("琪露诺是什么歌") == (None, "琪露诺是什么歌")
    # 前缀词后无内容：闲聊不识别
    assert strip_game_prefix("中二") == (None, "中二")
    assert strip_game_prefix("mai ") == (None, "mai ")
    # 空消息
    assert strip_game_prefix("") == (None, "")
    assert strip_game_prefix("   ") == (None, "   ")
    # 最长优先：「中二节奏」不被「中二」抢先拆出「节奏…」
    from nonebot_plugin_awmc_helper.core.games.registry import GAME_CHUNITHM

    assert strip_game_prefix("中二节奏帮助") == (GAME_CHUNITHM, "帮助")


# ---------------------------------------------------------------------------
# 会话游戏解析与降级（D4/D9）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_session_game_default_maimai(db):
    """无绑定行：按默认舞萌，且不在解析路径建行。"""
    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core.games.registry import (
        GAME_MAIMAI,
        session_game,
    )

    session = _fake_session()
    assert await session_game(session) == GAME_MAIMAI
    assert await store.get_binding("OneBot V11", "12345678") is None


@pytest.mark.asyncio
async def test_session_game_follows_active_game(db):
    """active_game=chunithm 的用户：解析出中二；显式前缀单次覆盖。"""
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.registry import (
        GAME_MAIMAI,
        GAME_CHUNITHM,
        session_game,
    )

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await binding_service.set_active_game(binding, GAME_CHUNITHM)

    session = _fake_session()
    assert await session_game(session) == GAME_CHUNITHM
    # 显式前缀（D3 单次执行）：即便 active_game=舞萌也按字面游戏
    assert await session_game(session, explicit=GAME_CHUNITHM) == GAME_CHUNITHM

    await binding_service.set_active_game(binding, GAME_MAIMAI)
    assert await session_game(session, explicit=GAME_CHUNITHM) == GAME_CHUNITHM


@pytest.mark.asyncio
async def test_session_game_group_disabled_falls_back(db):
    """群级关闭中二（D9）：active_game=chunithm 与显式中二前缀均降级舞萌；
    私聊不受群级开关影响。"""
    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.registry import (
        GAME_MAIMAI,
        GAME_CHUNITHM,
        CHUNITHM_SWITCH_FEATURE,
        session_game,
    )

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await binding_service.set_active_game(binding, GAME_CHUNITHM)
    await store.set_group_switch("87654321", CHUNITHM_SWITCH_FEATURE, False)

    session = _fake_session()
    assert await session_game(session) == GAME_MAIMAI
    assert await session_game(session, explicit=GAME_CHUNITHM) == GAME_MAIMAI

    private = _fake_session(group=False)
    assert await session_game(private) == GAME_CHUNITHM


@pytest.mark.asyncio
async def test_session_game_deployment_disabled(db, monkeypatch):
    """部署级禁用（awmc_enabled_games 不含 chunithm）：群级开启也无效。"""
    from nonebot_plugin_awmc_helper.config import plugin_config
    from nonebot_plugin_awmc_helper.core.games.registry import (
        GAME_MAIMAI,
        GAME_CHUNITHM,
        session_game,
    )

    monkeypatch.setattr(plugin_config, "awmc_enabled_games", {"maimai"})
    session = _fake_session()
    assert await session_game(session, explicit=GAME_CHUNITHM) == GAME_MAIMAI
    assert await session_game(session) == GAME_MAIMAI


@pytest.mark.asyncio
async def test_active_game_of_unknown_value_falls_back(db):
    """存量行/脏值（None 或未知串）回落舞萌，不炸解析。"""
    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core.games.registry import (
        GAME_MAIMAI,
        active_game_of,
    )

    binding = store.UserBinding(platform="OneBot V11", user_id="1")
    assert active_game_of(binding) == GAME_MAIMAI
    binding.active_game = "ongeki"  # 未来新增游戏前的旧值/脏值
    assert active_game_of(binding) == GAME_MAIMAI


# ---------------------------------------------------------------------------
# 静默门禁 Rule（D3）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_game_gate_allows_current_game(db):
    """门禁：当前游戏在声明集内放行；群关中二后 chunithm 门禁静默（降级态
    不命中）。"""
    from nonebot_plugin_awmc_helper.core import store
    from nonebot_plugin_awmc_helper.core.binding import binding_service
    from nonebot_plugin_awmc_helper.core.games.registry import (
        GAME_MAIMAI,
        GAME_CHUNITHM,
        CHUNITHM_SWITCH_FEATURE,
        game_allowed,
    )

    mai_gate_set = frozenset({GAME_MAIMAI})
    chu_gate_set = frozenset({GAME_CHUNITHM})
    session = _fake_session()

    binding = await binding_service.ensure("OneBot V11", "12345678")
    await binding_service.set_active_game(binding, GAME_CHUNITHM)
    assert await game_allowed(session, chu_gate_set) is True
    assert await game_allowed(session, mai_gate_set) is False

    await store.set_group_switch("87654321", CHUNITHM_SWITCH_FEATURE, False)
    # 群关中二 → 生效游戏降级舞萌：舞萌门禁放行、中二门禁静默
    assert await game_allowed(session, mai_gate_set) is True
    assert await game_allowed(session, chu_gate_set) is False
