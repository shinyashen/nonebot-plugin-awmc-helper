"""落雪页面的谱面输入读取合同。

对应 ``pages/public/Chart/chunithm/assets/chartInput.ts``。页面层在进入完整
C2S/lxchu 解析前先读取 header，用于难度下拉、HUD 歌曲信息和 WE 原曲资源；
这层对缺失字段的宽松/报错边界必须与完整谱面解析分开保留。
"""

from __future__ import annotations

import re
import asyncio
import inspect
from typing import Protocol
from dataclasses import dataclass
from urllib.parse import urljoin
from collections.abc import Mapping, Callable, Awaitable

import httpx

from ....render.chunithm_chart_video.asset_urls import (
    get_chunithm_chart_url,
    get_chunithm_music_url,
    get_chunithm_jacket_url,
)

_FORMAT_RE = re.compile(r"^&format=lxchu/1(?:\.\d+)?\r?$")
_DIFFICULTIES = (
    "BASIC",
    "ADVANCED",
    "EXPERT",
    "MASTER",
    "ULTIMA",
    "WORLD'S END",
)
_WORLDS_END = 5
_WORLDS_END_EX_TYPE = 2
_JUDGE_TIMING_FILE = "judge-timing.bin"
_MAX_SAFE_INTEGER = (1 << 53) - 1


class ChartInputAbortedError(RuntimeError):
    """页面加载请求已中止；Python 侧保留 DOMException 的名称。"""

    name = "AbortError"


class AbortSignal(Protocol):
    @property
    def aborted(self) -> bool: ...


class FetchResponse(Protocol):
    status_code: int
    content: bytes


Fetch = Callable[[str, AbortSignal | None], Awaitable[FetchResponse | bytes]]


@dataclass(frozen=True, slots=True)
class ChartDifficultyOption:
    value: str
    label: str


@dataclass(frozen=True, slots=True)
class ChartSong:
    title: str
    artist: str
    difficulty: str
    raw_level: int
    level_decimal: int
    ex_type: int
    star_dif_type: int | None = None
    worlds_end_tag: str | None = None

    def as_hud_dict(self) -> dict[str, object]:
        """返回与落雪 ``HudSong`` 同键名的公开字典。"""
        output: dict[str, object] = {
            "title": self.title,
            "artist": self.artist,
            "difficulty": self.difficulty,
            "rawLevel": self.raw_level,
            "levelDecimal": self.level_decimal,
            "exType": self.ex_type,
        }
        if self.star_dif_type is not None:
            output["starDifType"] = self.star_dif_type
        if self.worlds_end_tag is not None:
            output["worldsEndTag"] = self.worlds_end_tag
        return output


@dataclass(frozen=True, slots=True)
class LoadedChartInput:
    bytes: bytes
    config: bytes
    difficulty: int
    mirror: bool
    music_id: int
    song: ChartSong
    difficulties: tuple[ChartDifficultyOption, ...]
    stage: int | None
    jacket_url: str
    music_url: str


def _aborted(signal: AbortSignal | None) -> bool:
    return signal is not None and bool(signal.aborted)


def _throw_if_aborted(signal: AbortSignal | None) -> None:
    if _aborted(signal):
        raise ChartInputAbortedError("Chart input loading was aborted")


def _read_chart_keys(data: bytes) -> dict[str, str]:
    lines = data.decode("utf-8", errors="replace").split("\n")
    if not lines or _FORMAT_RE.fullmatch(lines[0].rstrip("\n")) is None:
        raise ValueError("Not an lxchu/1 chart")
    keys: dict[str, str] = {}
    for raw in lines:
        equals = raw.find("=")
        if raw.startswith("&") and equals > 0:
            key = raw[1:equals]
            if key not in keys:
                value = raw[equals + 1 :]
                keys[key] = value[:-1] if value.endswith("\r") else value
    return keys


def _integer_key(keys: Mapping[str, str], key: str) -> int | None:
    value = keys.get(key)
    if value is not None and re.fullmatch(r"[0-9]+", value):
        return int(value)
    return None


def _difficulties_of(
    keys: Mapping[str, str],
) -> tuple[ChartDifficultyOption, ...]:
    output: list[ChartDifficultyOption] = []
    for difficulty, name in enumerate(_DIFFICULTIES):
        if f"chart_{difficulty}" not in keys:
            continue
        level = (
            keys.get("we_kanji")
            if difficulty == _WORLDS_END
            else keys.get(f"lv_{difficulty}")
        )
        label = f"{name} {level}" if level else name
        output.append(ChartDifficultyOption(str(difficulty), label))
    return tuple(output)


def _song_of(keys: Mapping[str, str], difficulty: int) -> ChartSong:
    if (
        type(difficulty) is not int
        or difficulty < 0
        or difficulty >= len(_DIFFICULTIES)
        or f"chart_{difficulty}" not in keys
    ):
        raise ValueError("这首歌没有所选难度的谱面")
    title = keys.get("title")
    artist = keys.get("artist")
    if not title or artist is None:
        raise ValueError("The chart names no song")
    name = _DIFFICULTIES[difficulty]
    if difficulty == _WORLDS_END:
        stars = _integer_key(keys, "we_star")
        tag = keys.get("we_kanji")
        return ChartSong(
            title=title,
            artist=artist,
            difficulty=name,
            raw_level=0,
            level_decimal=0,
            ex_type=_WORLDS_END_EX_TYPE,
            star_dif_type=stars * 2 - 1 if stars is not None and stars >= 1 else None,
            worlds_end_tag=tag if tag else None,
        )
    match = re.fullmatch(r"(\d+)(\+?)", keys.get(f"lv_{difficulty}") or "")
    if match is None:
        raise ValueError(f"The chart has no level for difficulty {difficulty}")
    return ChartSong(
        title=title,
        artist=artist,
        difficulty=name,
        raw_level=int(match.group(1)),
        level_decimal=50 if match.group(2) else 0,
        ex_type=0,
    )


def read_chart_difficulties(data: bytes) -> tuple[ChartDifficultyOption, ...]:
    """返回 header 声明的难度及显示等级。"""
    return _difficulties_of(_read_chart_keys(data))


def read_chart_song(data: bytes, difficulty: int) -> ChartSong:
    """从 header 读取页面 HUD 使用的歌曲与等级信息。"""
    return _song_of(_read_chart_keys(data), difficulty)


async def _default_fetch(
    url: str,
    signal: AbortSignal | None,
) -> httpx.Response:
    async with httpx.AsyncClient(follow_redirects=True) as client:
        if signal is not None:
            # 通用 httpx 请求无法接受浏览器 AbortSignal 对象；请求前后仍检查其状态。
            _throw_if_aborted(signal)
        response = await client.get(url)
        _throw_if_aborted(signal)
        return response


async def _fetch_bytes(
    url: str,
    signal: AbortSignal | None,
    failure: Callable[[int], str],
    fetcher: Fetch | None,
) -> bytes:
    _throw_if_aborted(signal)
    response = (
        await _default_fetch(url, signal) if fetcher is None else fetcher(url, signal)
    )
    if inspect.isawaitable(response):
        response = await response
    if isinstance(response, bytes):
        status, content = 200, response
    else:
        status = getattr(response, "status_code", getattr(response, "status", None))
        content = getattr(response, "content", getattr(response, "body", None))
    if type(status) is not int or not isinstance(content, bytes):
        raise TypeError("资源响应必须包含整数 status 和 bytes content")
    if not 200 <= status < 300:
        raise RuntimeError(failure(status))
    _throw_if_aborted(signal)
    return content


async def load_chart_input(
    *,
    asset_base: str,
    music_id: int,
    difficulty: int | None,
    mirror: bool,
    signal: AbortSignal | None = None,
    fetcher: Fetch | None = None,
) -> LoadedChartInput:
    """并行下载谱面和判定配置，并回填页面难度、WE 原曲资源和 mirror 输入。"""
    _throw_if_aborted(signal)
    if type(music_id) is not int or music_id < 0 or music_id > _MAX_SAFE_INTEGER:
        raise ValueError("A known music identity is required for chart loading")
    chart_url = get_chunithm_chart_url(music_id)
    config_url = urljoin(asset_base, _JUDGE_TIMING_FILE)
    values = await asyncio.gather(
        _fetch_bytes(
            chart_url,
            signal,
            lambda status: f"谱面加载失败（{status}）。",
            fetcher,
        ),
        _fetch_bytes(
            config_url,
            signal,
            lambda status: f"判定配置加载失败（{status}）。",
            fetcher,
        ),
    )
    _throw_if_aborted(signal)
    chart_bytes, config = values
    keys = _read_chart_keys(chart_bytes)
    difficulties = _difficulties_of(keys)
    if not difficulties:
        raise ValueError("这首歌没有谱面")
    selected = (
        difficulty
        if type(difficulty) is int
        and any(int(item.value) == difficulty for item in difficulties)
        else int(difficulties[-1].value)
    )
    origin = _integer_key(keys, "we_origin")
    we_origin = origin if origin is not None else music_id
    return LoadedChartInput(
        bytes=chart_bytes,
        config=config,
        difficulty=selected,
        mirror=mirror,
        music_id=music_id,
        song=_song_of(keys, selected),
        difficulties=difficulties,
        stage=_integer_key(keys, "stage"),
        jacket_url=get_chunithm_jacket_url(we_origin),
        music_url=get_chunithm_music_url(we_origin),
    )


__all__ = [
    "AbortSignal",
    "ChartDifficultyOption",
    "ChartInputAbortedError",
    "ChartSong",
    "Fetch",
    "LoadedChartInput",
    "load_chart_input",
    "read_chart_difficulties",
    "read_chart_song",
]
