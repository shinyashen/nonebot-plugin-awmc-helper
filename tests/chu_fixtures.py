"""中二测试样例数据构造（真实快照裁剪，2026-12-03 取材）。

全部真实条目裁剪自 ``tests/data/snapshots/chu_*.json``（字段与值未手改，
溯源见该目录 meta.json「chunithm_*」节）；场景选条依据见
``docs/chunithm-songdb.md`` §10。

「当前态」口径与舞萌侧 ``songdb_fixtures`` 一致：随版本推进失效的语义
（落雪 WE 当前留存 52 张、otoge 上游日更）以快照为准构造，版本推进后
连断言一起重算。全部融合场景均有 2026-12-03 真实原型（无（构造）补位）。
**中二样例绝不进 ``mocks.py``**（与传分仓逐字节同步契约，D16）。
"""

import copy
import json
from typing import Any
from pathlib import Path
from functools import cache

_SNAP = Path(__file__).parent / "data" / "snapshots"


@cache
def _snapshot(name: str) -> Any:
    return json.loads((_SNAP / name).read_text(encoding="utf-8"))


def _fresh(name: str) -> Any:
    """快照不可变：每次返回独立副本，允许用例就地改写。"""
    return copy.deepcopy(_snapshot(name))


# ---------------------------------------------------------------------------
# 落雪 CHUNITHM（CN 主源）：10 条场景选条
# ---------------------------------------------------------------------------


def make_chu_lxns_songs(**over: Any) -> dict:
    """落雪 ``song/list?notes=true`` 裁剪（{"songs": [...]} 形态）。

    场景条目（id → 用途）：
    - 3 B.B.K.K.B.K.K.：普通五难度 + Ultima（交集曲，otoge 同 id）、WE「戻」
      条目（8020）的原曲、别名 bbkkbkk/bk；
    - 6 Reach For The Stars：别名「追星/索尼克色彩」（别名融合对拍）；
    - 27 タイガーランペイジ：普通交集曲；
    - 304 / 982：rights / map 可选键样例；
    - 2605 優勝Princess♡：locked（B50 不可入）；
    - 2816 RE Aoharu：24000 最新批次；
    - 8000 / 8020 / 8024：WE 独立条目（止/戻/改），8024 的 origin_id=242
      **不在落雪**（原曲 Garakuta Doll Play 原曲未收录国服）→ 原曲行补建
      场景。
    ``drop_ids`` 按条目 id 模拟消失（容错路径）。
    """
    songs = _fresh("chu_lxns_songs.json")["songs"]
    if drop := over.get("drop_ids"):
        songs = [s for s in songs if s["id"] not in drop]
    return {"songs": songs}


def make_chu_lxns_aliases() -> dict:
    """落雪 ``alias/list`` 全量（807 曲社区别名）。"""
    return _fresh("chu_lxns_alias.json")


# ---------------------------------------------------------------------------
# otoge-db（JP 基线）：17 条真实 + 1 条（构造）
# ---------------------------------------------------------------------------


def make_otoge_live() -> list[dict]:
    """otoge ``music-ex.json`` 裁剪（现役条目，id 为字符串）。

    场景条目：
    - 3 / 2175 / 2267：与落雪交集（2175 シル・ヴ・プレジデント 含 Ultima、
      intl=1；2267 Random 宿主）；
    - 8244–8249：Random WE ×6（同宿主多 WE，kanji 同「分」star 5、仅条目
      id 各异——``we_id`` 参与主键的依据；``lev_we`` 标级缺失 = Random 类
      WE 无固定标级的真实形态，物量字段仍在）；
    - 8123 / 8129 / 8159：otoge 无宿主 WE（GEMINI -M- 舞 / Starlight Disco
      舞 / コーチンズカップ・クラシック！）——落雪有同 we_id 归挂 → 跳过
      （CN 主源为准）；
    - 8090：otoge 无宿主 WE（Title 招）且落雪无此条目 → 独立建 JP 行
      （真实原型）；
    - 2490 ALIVE：JP-only（国服未收录）+ newflag=1 + intl=0；
    - 2510 Beat Eater：交集 + intl=0；
    - 3024 SOMA TONE：Mate 代 JP-only（日服最新代国服未跟上）。
    """
    return _fresh("chu_otoge_live.json")


def make_otoge_intl() -> list[dict]:
    """otoge ``music-ex-intl.json`` 裁剪（国际服在位条目）。

    含 live 选条交集与 **live 缺席 id**（8098/8168 = 落雪独有 WE、525 =
    日服已删国际服在位）——验证 ``intl_ids`` 与现役表独立。
    """
    return _fresh("chu_otoge_intl.json")


def make_otoge_deleted() -> list[dict]:
    """otoge ``music-ex-deleted.json`` 裁剪：2107 FLARE（普通曲，2024-06-20
    下架）+ 8262 なにやってもうまくいかない（WE「光」）。「当前删除」=
    记录 ∖ 现役。"""
    return _fresh("chu_otoge_deleted.json")


def make_chu_catalog() -> "dict[int, Any]":
    """快照 → 并集 catalog（``fusion.fuse`` 本地纯解析，无网络）。

    指令层 e2e（中二分派测试注入 ``chu_song_service``）与服务层测试共用；
    与 test_core_chunithm_db 的 respx 全链覆盖不同层。落雪侧 CN + otoge
    侧 JP 全量参与（含 WE 归原曲与 8090 独立行）。
    """
    from nonebot_plugin_awmc_helper.core.games.chunithm import (
        otoge as chu_otoge,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm import (
        fusion,
    )
    from nonebot_plugin_awmc_helper.core.games.chunithm.models import ChuSong

    songs = [ChuSong.model_validate(s) for s in make_chu_lxns_songs()["songs"]]
    otoge_data = chu_otoge.parse_music_ex(
        make_otoge_live(), make_otoge_intl(), make_otoge_deleted()
    )
    return fusion.fuse(songs, otoge_data)


def make_chu_judge_timing(
    *,
    threshold: float = -0.5,
    guide_offset: float = -1.0,
    hold_centre: float = -0.5,
) -> bytes:
    """构造覆盖生命周期/音效对拍所需字段的 0xb0c 字节判定配置。

    默认值取自当前落雪 ``judge-timing.bin`` 的默认行；其余字段保持 0，
    合成用例只依赖这里显式写入的字段。
    """
    import struct

    data = bytearray(0xB0C)
    fields = {
        0x588: -6.0,
        0x5C0: -5.0,
        0x5F8: -6.0,
        0x630: -5.0,
        0x70C: -2.0,
        0x720: 9.999999747378752e-06,
        0x87C: hold_centre,
        0xB00: guide_offset,
        0xB04: threshold,
    }
    for offset, value in fields.items():
        struct.pack_into("<f", data, offset, value)
    early_rows = (-10.0, -16.0, -10.0, -16.0, -10.0, -16.0, -16.0, -16.0)
    for row, early in enumerate(early_rows):
        base = 0x898 + 60 * row
        struct.pack_into("<f", data, base, 0.0)
        struct.pack_into("<f", data, base + 0x14, early)
    return bytes(data)
