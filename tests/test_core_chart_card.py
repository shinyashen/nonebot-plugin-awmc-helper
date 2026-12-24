"""core/chart_card 主题取值单测（无渲染，mock 出图函数）。

导入放函数内：顶层 import 会在 nonebug 初始化前触发插件包加载（见 conftest）。
"""

import pytest


def _plain_song():
    """无谱面数据的普通曲（is_banquet 判 False 即可）。"""
    from types import SimpleNamespace

    return SimpleNamespace(
        id=231, difficulties=SimpleNamespace(standard=[], dx=[], utage=[])
    )


def _banquet_song():
    """无谱面数据的纯宴曲（is_banquet 判 True 即可）。"""
    from types import SimpleNamespace

    return SimpleNamespace(
        id=199,
        difficulties=SimpleNamespace(standard=[], dx=[], utage=[object()]),
    )


@pytest.mark.asyncio
async def test_theme_survives_b50_failure(monkeypatch):
    """B50 拉取失败只丢成绩嵌入，查歌卡仍用绑定主题（修复前退默认配色）。"""
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core import chart_card
    from nonebot_plugin_awmc_helper.core.score import UserScoreError

    async def fail_b50(binding):
        raise UserScoreError("boom")

    seen = {}

    def fake_chart_info(song, calc, is_full, best_list, theme, prefer_type, jp):
        seen.update(calc=calc, best_list=best_list, theme=theme)
        return b"img"

    binding = SimpleNamespace(theme="circle")
    monkeypatch.setattr(chart_card, "binding_service_ident", lambda b: object())
    monkeypatch.setattr(chart_card.score_service, "get_b50", fail_b50)
    monkeypatch.setattr(chart_card.nb_chart, "song_chart_info", fake_chart_info)

    out = await chart_card.chart_card_bytes(_plain_song(), binding)  # type: ignore[arg-type]
    assert out == b"img"
    assert seen["theme"] == "circle"
    assert seen["calc"] is False
    assert seen["best_list"] == []


@pytest.mark.asyncio
async def test_theme_applies_without_identifier(monkeypatch):
    """绑定无可用凭据（ident=None）时同样按绑定主题出卡。"""
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core import chart_card

    seen = {}

    def fake_chart_info(song, calc, is_full, best_list, theme, prefer_type, jp):
        seen["theme"] = theme
        return b"img"

    binding = SimpleNamespace(theme="circle")
    monkeypatch.setattr(chart_card, "binding_service_ident", lambda b: None)
    monkeypatch.setattr(chart_card.nb_chart, "song_chart_info", fake_chart_info)

    await chart_card.chart_card_bytes(_plain_song(), binding)  # type: ignore[arg-type]
    assert seen["theme"] == "circle"


@pytest.mark.asyncio
async def test_banquet_chart_uses_binding_theme(monkeypatch):
    """宴会谱面卡同样把绑定主题写给渲染层（修复前恒 PRiSM PLUS）。"""
    from types import SimpleNamespace

    from nonebot_plugin_awmc_helper.core import chart_card
    from nonebot_plugin_awmc_helper.core.render import jp_cover

    seen = {}

    async def no_prefetch(_song_id):
        return None

    def fake_banquet(song, utage_diffs=None, jp=False, *, theme):
        seen["theme"] = theme
        return b"img"

    monkeypatch.setattr(jp_cover, "get_cover_path", no_prefetch)
    monkeypatch.setattr(chart_card.nb_chart, "song_chart_banquet_info", fake_banquet)

    binding = SimpleNamespace(theme="prism_plus")
    out = await chart_card.chart_card_bytes(_banquet_song(), binding)  # type: ignore[arg-type]
    assert out == b"img"
    assert seen["theme"] == "prism_plus"


@pytest.mark.asyncio
async def test_banquet_lookup_uses_binding_theme(monkeypatch):
    """「是什么歌」宴条目出卡同样沿用绑定主题。"""
    from types import SimpleNamespace

    from mocks import make_song, make_utage

    from nonebot_plugin_awmc_helper.core import chart_card
    from nonebot_plugin_awmc_helper.core.render import jp_cover

    song = make_song(199, "チルノ", utage=[make_utage(diff_id=100199)])
    seen = {}

    async def same_cn_map(_songs):
        return {song.id: song}

    async def no_prefetch(_song_id):
        return None

    def fake_banquet(song, utage_diffs=None, jp=False, *, theme):
        seen["theme"] = theme
        return b"img"

    monkeypatch.setattr(chart_card, "cn_song_map", same_cn_map)
    monkeypatch.setattr(jp_cover, "get_cover_path", no_prefetch)
    monkeypatch.setattr(chart_card.nb_chart, "song_chart_banquet_info", fake_banquet)

    binding = SimpleNamespace(theme="prism_plus")
    message = await chart_card.song_lookup_reply([(100199, song, None)], binding)
    assert message is not None
    assert seen["theme"] == "prism_plus"


@pytest.mark.asyncio
async def test_lookup_ignores_cleared_binding_service(monkeypatch):
    """迁移清空 service 后，「是什么歌」仍按国服视图出卡而非报错。"""
    from types import SimpleNamespace

    from mocks import make_song

    from nonebot_plugin_awmc_helper.core import chart_card
    from nonebot_plugin_awmc_helper.constants import DEFAULT_THEME
    from nonebot_plugin_awmc_helper.core.render import jp_cover

    song = make_song(8, "True Love Song")
    seen = {}

    async def same_cn_map(_songs):
        return {song.id: song}

    async def no_prefetch(_song_id):
        return None

    def fake_chart_info(song, calc, is_full, best_list, theme, prefer_type, jp):
        seen.update(theme=theme, jp=jp, calc=calc)
        return b"img"

    monkeypatch.setattr(chart_card, "cn_song_map", same_cn_map)
    monkeypatch.setattr(chart_card, "binding_service_ident", lambda _binding: None)
    monkeypatch.setattr(jp_cover, "get_cover_path", no_prefetch)
    monkeypatch.setattr(chart_card.nb_chart, "song_chart_info", fake_chart_info)

    binding = SimpleNamespace(service="", theme="")
    message = await chart_card.song_lookup_reply([(song.id, song, None)], binding)

    assert message is not None
    assert seen == {"theme": DEFAULT_THEME, "jp": False, "calc": False}
