"""测试公共工具：真实样例曲构造与曲库缓存注入。

样例曲取真实曲目（2026-09-29 取材，值与 tests/data/snapshots/ 一致）：
チルノのパーフェクトさんすう教室(199，SD+DX+蛸宴)、True Love Song(8)、
KISS CANDY FLAVOR(624)——后两首在柚子别名库共持真实别名「糖糖」，天然构成
多命中场景。别名均为柚子实测；disabled 路径当前真实数据无原型，构造补位。
"""

from typing import TYPE_CHECKING
from pathlib import Path
from collections.abc import Callable

import pytest
from maimai_py import (
    Song,
    Genre,
    SongType,
    LevelIndex,
    SongDifficulty,
    SongDifficulties,
)
from maimai_py.models import BuddyNotes, CurveObject, SongDifficultyUtage

if TYPE_CHECKING:
    from maimai_py import FCType, FSType, ScoreExtend

    from nonebot_plugin_awmc_helper.core.songs import SongService

# NB 版视觉移植的底图来自本地素材包 static/（永不入库，见 AGENTS.md 硬性规则 5）；
# CI 等无素材环境下跳过依赖底图的渲染测试。
ASSETS_READY = Path("static/mai/pic/prism_plus/b50.png").exists()
requires_assets = pytest.mark.skipif(
    not ASSETS_READY, reason="需本地素材包 static/（不入库），CI 无此环境"
)


def make_diff(
    *,
    type: SongType = SongType.DX,
    level_index: LevelIndex = LevelIndex.MASTER,
    level: str = "13",
    level_value: float = 13.0,
    note_designer: str | None = "まぐランド",
    version: int = 26000,
    tap_num: int = 457,
    hold_num: int = 43,
    slide_num: int = 107,
    touch_num: int = 49,
    break_num: int = 37,
    curve: CurveObject | None = None,
) -> SongDifficulty:
    """默认谱面 = 199 チルノ DX MASTER 真实值。"""
    return SongDifficulty(
        type=type,
        level=level,
        level_value=level_value,
        level_index=level_index,
        note_designer=note_designer or "-",  # 上游模型非可选；None 归 "-"（宴谱同口径）
        version=version,
        tap_num=tap_num,
        hold_num=hold_num,
        slide_num=slide_num,
        touch_num=touch_num,
        break_num=break_num,
        curve=curve,
    )


def make_utage(
    *,
    diff_id: int = 100199,
    level: str = "12+",
    level_value: float = 12.7,
    kanji: str = "蛸",
    description: str = "パーフェクトホールド教室",
    is_buddy: bool = False,
    buddy_notes: "BuddyNotes | None" = None,
    tap_num: int = 58,
    hold_num: int = 217,
    slide_num: int = 27,
    touch_num: int = 0,
    break_num: int = 7,
    version: int = 24000,
    note_designer: str = "-",
) -> SongDifficultyUtage:
    """默认宴谱 = 100199 [蛸]チルノのパーフェクトさんすう教室 真实值。"""
    return SongDifficultyUtage(
        type=SongType.UTAGE,
        level=level,
        level_value=level_value,
        level_index=LevelIndex.BASIC,
        note_designer=note_designer,
        version=version,
        tap_num=tap_num,
        hold_num=hold_num,
        slide_num=slide_num,
        touch_num=touch_num,
        break_num=break_num,
        curve=None,
        kanji=kanji,
        description=description,
        diff_id=diff_id,
        is_buddy=is_buddy,
        buddy_notes=buddy_notes,
    )


def make_buddy_notes(
    left: tuple[int, int, int, int, int] = (183, 76, 53, 164, 173),
    right: tuple[int, int, int, int, int] = (172, 63, 53, 102, 216),
) -> BuddyNotes:
    """左右手物量（真实 [協]ラグトレイン，五元组 [Tap, Hold, Slide, Touch, Break]）。"""
    return BuddyNotes(
        left_tap_num=left[0],
        left_hold_num=left[1],
        left_slide_num=left[2],
        left_touch_num=left[3],
        left_break_num=left[4],
        right_tap_num=right[0],
        right_hold_num=right[1],
        right_slide_num=right[2],
        right_touch_num=right[3],
        right_break_num=right[4],
    )


def make_song(
    song_id: int,
    title: str,
    *,
    artist: str = "ARM＋夕野ヨシミ(IOSYS)feat. miko",
    genre: Genre = Genre.東方Project,
    bpm: int = 175,
    aliases: list[str] | None = None,
    version: int = 26000,
    disabled: bool = False,
    diffs: list[SongDifficulty] | None = None,
    utage: list[SongDifficultyUtage] | None = None,
) -> Song:
    if diffs is None:
        diffs = [
            # 199 SD EXPERT 真实值
            make_diff(
                type=SongType.STANDARD,
                level_index=LevelIndex.EXPERT,
                level="10",
                level_value=10.4,
                note_designer="はっぴー",
                version=12000,
                tap_num=248,
                hold_num=86,
                slide_num=26,
                touch_num=0,
                break_num=4,
            ),
            # 199 DX MASTER 真实值
            make_diff(),
        ]
    return Song(
        id=song_id,
        title=title,
        artist=artist,
        genre=genre,
        bpm=bpm,
        map=None,
        version=version,
        rights=None,
        aliases=aliases,
        disabled=disabled,
        difficulties=SongDifficulties(
            standard=[d for d in diffs if d.type == SongType.STANDARD],
            dx=[d for d in diffs if d.type == SongType.DX],
            utage=utage or [],
        ),
    )


def sample_songs() -> list[Song]:
    """一套覆盖各查询路径的真实样例曲库（别名/物量/定数均为实测值）。"""
    return [
        # チルノ：SD+DX 双谱 + 蛸宴（多组宿主）；别名真实（柚子）
        make_song(
            199,
            "チルノのパーフェクトさんすう教室",
            aliases=[
                "琪露诺的完美算术教室",
                "数学课堂",
                "⑨",
                "算数教室",
                "琪露诺",
                "baka",
                "算术教室",
            ],
            version=12000,
            diffs=[
                # SD 四谱（真实）
                make_diff(
                    type=SongType.STANDARD,
                    level_index=LevelIndex.BASIC,
                    level="3",
                    level_value=3.0,
                    note_designer=None,
                    version=12000,
                    tap_num=84,
                    hold_num=30,
                    slide_num=4,
                    touch_num=0,
                    break_num=4,
                ),
                make_diff(
                    type=SongType.STANDARD,
                    level_index=LevelIndex.ADVANCED,
                    level="7",
                    level_value=7.2,
                    note_designer=None,
                    version=12000,
                    tap_num=157,
                    hold_num=27,
                    slide_num=18,
                    touch_num=0,
                    break_num=5,
                ),
                make_diff(
                    type=SongType.STANDARD,
                    level_index=LevelIndex.EXPERT,
                    level="10",
                    level_value=10.4,
                    note_designer="はっぴー",
                    version=12000,
                    tap_num=248,
                    hold_num=86,
                    slide_num=26,
                    touch_num=0,
                    break_num=4,
                ),
                make_diff(
                    type=SongType.STANDARD,
                    level_index=LevelIndex.MASTER,
                    level="13",
                    level_value=13.3,
                    note_designer="某S氏",
                    version=12000,
                    tap_num=402,
                    hold_num=74,
                    slide_num=29,
                    touch_num=0,
                    break_num=21,
                ),
                # DX 四谱（真实，CiRCLE 重制）
                make_diff(
                    type=SongType.DX,
                    level_index=LevelIndex.BASIC,
                    level="3",
                    level_value=3.0,
                    note_designer=None,
                    version=26000,
                    tap_num=147,
                    hold_num=9,
                    slide_num=4,
                    touch_num=6,
                    break_num=2,
                ),
                make_diff(
                    type=SongType.DX,
                    level_index=LevelIndex.ADVANCED,
                    level="6",
                    level_value=6.5,
                    note_designer=None,
                    version=26000,
                    tap_num=262,
                    hold_num=12,
                    slide_num=4,
                    touch_num=11,
                    break_num=6,
                ),
                make_diff(
                    type=SongType.DX,
                    level_index=LevelIndex.EXPERT,
                    level="9+",
                    level_value=9.7,
                    note_designer="サファ太",
                    version=26000,
                    tap_num=186,
                    hold_num=122,
                    slide_num=19,
                    touch_num=26,
                    break_num=9,
                ),
                make_diff(
                    type=SongType.DX,
                    level_index=LevelIndex.MASTER,
                    level="13",
                    level_value=13.0,
                    note_designer="まぐランド",
                    version=26000,
                    tap_num=457,
                    hold_num=43,
                    slide_num=107,
                    touch_num=49,
                    break_num=37,
                ),
            ],
            utage=[make_utage()],
        ),
        # True Love Song：别名「糖糖」（与 624 共持，真实多命中锚）
        make_song(
            8,
            "True Love Song",
            aliases=[
                "true love song",
                "会员制餐厅",
                "真的爱情歌",
                "糖糖",
                "小管弦乐",
                "真爱歌",
                "真爱",
                "真情歌",
            ],
            artist="Kai/クラシック「G線上のアリア」",
            genre=Genre.maimai,
            bpm=150,
            version=10000,
            diffs=[
                make_diff(
                    type=SongType.STANDARD,
                    level_index=LevelIndex.BASIC,
                    level="5",
                    level_value=5.0,
                    note_designer=None,
                    version=10000,
                    tap_num=63,
                    hold_num=23,
                    slide_num=8,
                    touch_num=0,
                    break_num=2,
                ),
                make_diff(
                    type=SongType.STANDARD,
                    level_index=LevelIndex.ADVANCED,
                    level="7",
                    level_value=7.2,
                    note_designer=None,
                    version=10000,
                    tap_num=85,
                    hold_num=27,
                    slide_num=6,
                    touch_num=0,
                    break_num=4,
                ),
                make_diff(
                    type=SongType.STANDARD,
                    level_index=LevelIndex.EXPERT,
                    level="10",
                    level_value=10.2,
                    note_designer="譜面-100号",
                    version=10000,
                    tap_num=110,
                    hold_num=56,
                    slide_num=9,
                    touch_num=0,
                    break_num=2,
                ),
                make_diff(
                    type=SongType.STANDARD,
                    level_index=LevelIndex.MASTER,
                    level="12",
                    level_value=12.4,
                    note_designer="ニャイン",
                    version=10000,
                    tap_num=263,
                    hold_num=14,
                    slide_num=19,
                    touch_num=0,
                    break_num=6,
                ),
            ],
        ),
        # KISS CANDY FLAVOR：与 8 共持别名「糖糖」；同持「kcf」等
        make_song(
            624,
            "KISS CANDY FLAVOR",
            aliases=[
                "kiss candy flavor",
                "小女孩福瑞",
                "kcf",
                "糖糖",
                "亲甜滴",
                "糖的味道",
                "小红帽",
                "亲糖口味",
            ],
            artist="Ao",
            genre=Genre.ゲームバラエティ,
            bpm=140,
            version=18500,
            diffs=[
                make_diff(
                    type=SongType.STANDARD,
                    level_index=LevelIndex.BASIC,
                    level="4",
                    level_value=4.0,
                    note_designer=None,
                    version=18500,
                    tap_num=184,
                    hold_num=6,
                    slide_num=6,
                    touch_num=0,
                    break_num=7,
                ),
                make_diff(
                    type=SongType.STANDARD,
                    level_index=LevelIndex.MASTER,
                    level="13",
                    level_value=13.4,
                    note_designer="Moon Strix",
                    version=18500,
                    tap_num=558,
                    hold_num=39,
                    slide_num=119,
                    touch_num=0,
                    break_num=14,
                ),
            ],
        ),
        # 构造补位（快照无原型）：disabled 路径（落雪 disabled 当前实测为 0）
        make_song(902, "（构造）下架样例", disabled=True),
    ]


def make_bulk_level_songs(
    count: int,
    *,
    song_id_base: int = 30000,
    level: str = "13+",
    level_value: float = 13.7,
    genre: Genre = Genre.東方Project,
    make_diffs: "Callable[[int], list[SongDifficulty]] | None" = None,
) -> list[Song]:
    """批量构造同标级「（构造）」压测曲：图长收缩回归专用（快照无此原型）。

    断言只消费条目数量/难度档，不涉曲名别名展示；``make_diffs(i)`` 自定义
    谱面组（如 MASTER+Re:MASTER 双谱），缺省单张 DX MASTER。
    """
    return [
        make_song(
            song_id_base + i,
            f"（构造）压测曲{song_id_base + i}",
            genre=genre,
            diffs=make_diffs(i)
            if make_diffs is not None
            else [make_diff(level=level, level_value=level_value)],
        )
        for i in range(count)
    ]


async def seed_service(
    service: "SongService", songs: list[Song] | None = None
) -> list[Song]:
    """向曲库服务注入样例数据（绕过网络）。"""
    songs = songs if songs is not None else sample_songs()
    service._ready.clear()
    await service.inject(songs)
    return songs


def seed_plate_cache(content: dict) -> None:
    """注入柚子牌单进程内新鲜缓存（Q60 过筛测试用，绕过网络与 DB）。"""
    import time

    from nonebot_plugin_awmc_helper.core import plate_source

    plate_source._cache_clear()
    plate_source._cache = {
        **plate_source._normalize(content),
        "fetched_at": time.time(),
    }


def load_yuzu_plate() -> dict:
    """真实柚子逐牌曲单快照（tests/data/snapshots/yuzu_plate.json 全量）。"""
    import json
    from pathlib import Path

    return json.loads(
        (Path(__file__).parent / "data" / "snapshots" / "yuzu_plate.json").read_text(
            encoding="utf-8"
        )
    )


def make_score(
    song_id: int,
    ach: float = 100.0,
    *,
    version: int = 26000,
    li: "LevelIndex | None" = None,
    fc: "FCType | None" = None,
    fs: "FSType | None" = None,
    song_type: "SongType | None" = None,
    dx_score: int = 2000,
    dx_max: int = 3000,
    level_value: float = 13.5,
) -> "ScoreExtend":
    """真实形状的 SSSP/AP 成绩（199 DX MASTER 系数）；song_type 可换条目类型。
    dx_score/dx_max/level_value 供 star50 等按 DX 分数口径构造行。"""
    from maimai_py import FCType, RateType, SongType, LevelIndex, ScoreExtend
    from maimai_py.utils import ScoreCoefficient

    return ScoreExtend(
        id=song_id,
        level="13+",
        level_index=li or LevelIndex.MASTER,
        achievements=ach,
        fc=fc if fc is not None else (FCType.AP if ach >= 100 else None),
        fs=fs,
        dx_score=dx_score,
        dx_rating=int(ScoreCoefficient(ach).ra(level_value)),
        play_count=1,
        play_time=None,
        rate=RateType._from_achievement(ach),
        type=song_type or SongType.DX,
        title="t",
        level_value=level_value,
        level_dx_score=dx_max,
        dx_star=None,
        version=version,
    )


async def seed_divingfish_oauth(binding, username: str = "tester"):
    """测试造数：把既有绑定置为已完成水鱼 OAuth 的稳定状态。

    正式代码不再提供用户名/手工 Token 绑定入口；需要水鱼绑定的用例统一经
    此入口模拟设备码授权完成后的冻结 subject，不依赖部署级 client_secret。
    """
    from nonebot_plugin_awmc_helper.constants import SERVICE_DIVINGFISH
    from nonebot_plugin_awmc_helper.core.binding import binding_service

    binding.divingfish_oauth = True
    binding.divingfish_ref = binding.divingfish_ref or f"ref:{'0' * 64}"
    binding.divingfish_username = username
    await binding_service.set_service(binding, SERVICE_DIVINGFISH)
    return binding
