"""跨游戏曲库刷新编排测试。"""

import pytest


@pytest.mark.asyncio
async def test_refresh_all_games_refreshes_both_specs(monkeypatch):
    from nonebot_plugin_awmc_helper.core import library_refresh

    calls: list[str] = []

    async def fake_maimai() -> dict:
        calls.append("maimai")
        return {"songs": 1}

    async def fake_chunithm() -> dict:
        calls.append("chunithm")
        return {"status": "ok", "songs": 2}

    monkeypatch.setattr(library_refresh.songs, "full_refresh", fake_maimai)
    monkeypatch.setattr(library_refresh.chunithm_db, "refresh", fake_chunithm)

    result = await library_refresh.refresh_all_games()

    assert calls == ["maimai", "chunithm"]
    assert result == {
        "maimai": {"songs": 1},
        "chunithm": {"status": "ok", "songs": 2},
    }


@pytest.mark.asyncio
async def test_refresh_all_games_isolates_side_failure(monkeypatch):
    from nonebot_plugin_awmc_helper.core import library_refresh

    async def broken_maimai() -> dict:
        raise RuntimeError("maimai failed")

    async def fake_chunithm() -> dict:
        return {"status": "ok", "songs": 2}

    monkeypatch.setattr(library_refresh.songs, "full_refresh", broken_maimai)
    monkeypatch.setattr(library_refresh.chunithm_db, "refresh", fake_chunithm)

    result = await library_refresh.refresh_all_games()

    assert result["maimai"] == {}
    assert result["chunithm"]["status"] == "ok"
