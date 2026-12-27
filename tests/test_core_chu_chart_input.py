"""落雪页面谱面输入端点的迁移测试。"""

from __future__ import annotations

from types import SimpleNamespace
from dataclasses import dataclass

import pytest


def _chart(*lines: str) -> bytes:
    return ("\n".join(lines) + "\n").encode()


def _song() -> bytes:
    return _chart(
        "&format=lxchu/1",
        "&id=1086",
        "&title=Title",
        "&artist=Artist",
        "&genre=ORIGINAL",
        "",
        "&lv_3=15+",
        "&base_3=15.7",
        "&des_3=",
        "&chart_3=",
        "bpm 0 150",
        "",
        "&lv_4=15",
        "&base_4=15.4",
        "&chart_4=",
        "bpm 0 150",
    )


def test_chart_input_reads_song_difficulties_and_worlds_end_metadata():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_input import (  # noqa: E501
        ChartSong,
        ChartDifficultyOption,
        read_chart_song,
        read_chart_difficulties,
    )

    song = _song()
    assert read_chart_song(song, 3) == ChartSong(
        title="Title",
        artist="Artist",
        difficulty="MASTER",
        raw_level=15,
        level_decimal=50,
        ex_type=0,
    )
    assert read_chart_song(song, 4) == ChartSong(
        title="Title",
        artist="Artist",
        difficulty="ULTIMA",
        raw_level=15,
        level_decimal=0,
        ex_type=0,
    )

    ends = _chart(
        "&format=lxchu/1",
        "&id=8000",
        "&title=End",
        "&artist=Artist",
        "&we_kanji=止",
        "&we_star=3",
        "",
        "&des_5=",
        "&chart_5=",
        "bpm 0 150",
    )
    assert read_chart_song(ends, 5).as_hud_dict() == {
        "title": "End",
        "artist": "Artist",
        "difficulty": "WORLD'S END",
        "rawLevel": 0,
        "levelDecimal": 0,
        "exType": 2,
        "starDifType": 5,
        "worldsEndTag": "止",
    }
    unstarred = _chart(
        "&format=lxchu/1",
        "&title=End",
        "&artist=A",
        "&chart_5=",
    )
    unstarred_song = read_chart_song(unstarred, 5).as_hud_dict()
    assert "starDifType" not in unstarred_song
    assert "worldsEndTag" not in unstarred_song

    assert read_chart_difficulties(song) == (
        ChartDifficultyOption("3", "MASTER 15+"),
        ChartDifficultyOption("4", "ULTIMA 15"),
    )
    assert read_chart_difficulties(ends) == (
        ChartDifficultyOption("5", "WORLD'S END 止"),
    )


def test_chart_input_rejects_missing_difficulty_level_and_non_lxchu():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_input import (  # noqa: E501
        read_chart_song,
    )

    with pytest.raises(ValueError, match="所选难度"):
        read_chart_song(_song(), 2)
    with pytest.raises(ValueError, match="no level"):
        read_chart_song(
            _chart(
                "&format=lxchu/1",
                "&title=T",
                "&artist=A",
                "&chart_3=",
            ),
            3,
        )
    with pytest.raises(ValueError, match="Not an lxchu"):
        read_chart_song(_chart("VERSION\t1.13.00"), 3)


@dataclass
class _Signal:
    aborted: bool = False


async def _load(
    text: bytes,
    difficulty: int | None = None,
    mirror: bool = False,
):
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_input import (  # noqa: E501
        load_chart_input,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.judge_timing import (  # noqa: E501
        JUDGE_TIMING_SIZE,
    )

    requested: list[str] = []
    config = bytes(JUDGE_TIMING_SIZE)
    music_id = (
        int(text.decode().split("&id=", 1)[1].split("\n", 1)[0])
        if b"&id=" in text
        else 8000
    )

    async def fetcher(url: str, _signal):
        requested.append(url)
        if url.endswith("/judge-timing.bin"):
            return SimpleNamespace(status_code=200, content=config)
        if url in {
            "https://assets2.lxns.net/chunithm/chart/8000.txt",
            "https://assets2.lxns.net/chunithm/chart/1086.txt",
        }:
            return SimpleNamespace(status_code=200, content=text)
        return SimpleNamespace(status_code=404, content=b"")

    loaded = await load_chart_input(
        asset_base="http://assets.test/engine/",
        music_id=music_id,
        difficulty=difficulty,
        mirror=mirror,
        signal=_Signal(),
        fetcher=fetcher,
    )
    return loaded, requested, config


async def test_chart_input_load_falls_back_to_highest_difficulty_and_keeps_mirror():
    loaded, requested, config = await _load(_song(), 2)
    assert loaded.difficulty == 4
    assert loaded.song.difficulty == "ULTIMA"
    assert [item.value for item in loaded.difficulties] == ["3", "4"]
    assert loaded.jacket_url == "https://assets2.lxns.net/chunithm/jacket/1086.png"
    assert loaded.music_url == "https://assets2.lxns.net/chunithm/music/1086.mp3"
    assert loaded.config == config
    assert sorted(requested) == [
        "http://assets.test/engine/judge-timing.bin",
        "https://assets2.lxns.net/chunithm/chart/1086.txt",
    ]
    mirrored, *_ = await _load(_song(), 3, True)
    assert mirrored.mirror is True


async def test_chart_input_load_reads_worlds_end_stage_and_original_resources():
    ends = _chart(
        "&format=lxchu/1",
        "&id=8000",
        "&title=End",
        "&artist=Artist",
        "&stage=510",
        "&we_origin=1086",
        "&we_kanji=止",
        "",
        "&chart_5=",
        "bpm 0 150",
    )
    loaded, *_ = await _load(ends)
    assert loaded.difficulty == 5
    assert loaded.stage == 510
    assert loaded.mirror is False
    assert loaded.music_id == 8000
    assert loaded.jacket_url == "https://assets2.lxns.net/chunithm/jacket/1086.png"
    assert loaded.music_url == "https://assets2.lxns.net/chunithm/music/1086.mp3"


async def test_chart_input_load_checks_abort_before_network():
    from nonebot_plugin_awmc_helper.core.games.chunithm.chart_preview.chart_input import (  # noqa: E501
        ChartInputAbortedError,
        load_chart_input,
    )

    called = False

    async def fetcher(_url: str, _signal):
        nonlocal called
        called = True
        return b""

    with pytest.raises(ChartInputAbortedError) as raised:
        await load_chart_input(
            asset_base="http://assets.test/engine/",
            music_id=1086,
            difficulty=3,
            mirror=False,
            signal=_Signal(True),
            fetcher=fetcher,
        )
    assert raised.value.name == "AbortError"
    assert called is False
