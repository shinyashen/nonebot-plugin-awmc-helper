"""猜歌族中二分支（C4）：中二曲池、答案别名与特征提示（无注册副作用）。

数据出口 = core.chunithm_songs（CN 视图）；揭晓/今日运势/随机曲共用的
mint 详情卡出图在 core.render.chu.adapt.detail_png（子插件互不 import，
共享下沉 core）。入池口径（multigame-architecture §6.2 定案）：CN 视图
排 WE-only 独立行——对齐中二搜索域排 WE 先例（同舞萌「纯宴曲不入查歌
搜索域」同构）；宿主行附 WE 谱不影响入池（题目按曲不按谱）。
"""

import random as _random

from ...core.chunithm_songs import (
    chart_line,
    version_display,
    category_display,
    chu_song_service,
)
from ...core.games.chunithm.enums import ChuDifficulty
from ...core.games.chunithm.fusion import ChuSongData

_HINT_COUNT = 6
"""提示条数（对标舞萌 8 选 6；中二特征域不足 6 条时全量给出）。"""


async def pick_song() -> "ChuSongData | None":
    """中二猜歌池：CN 视图排 WE-only 独立行，全曲等权抽取。"""
    pool = await chu_song_service.cn_rows()
    return _random.choice(pool) if pool else None


async def aliases_of(row: "ChuSongData") -> "list[str]":
    """题目答案别名：native + inherited 全量（core.work 读时继承单源）。"""
    native, inherited = await chu_song_service.aliases_of(row.id)
    return [*native, *inherited]


def build_hints(row: "ChuSongData") -> "list[str]":
    """中二特征提示（对标舞萌难度/分类/版本/曲师/DX/SD/BPM 8 选 6）：
    各难度标级（有谱面的档位）/分类/版本/曲师/BPM，洗牌后取前 6。"""
    by_diff: "dict[ChuDifficulty, object]" = {}
    for c in row.charts:
        by_diff.setdefault(c.difficulty, c)
    options: "list[str]" = []
    for diff, name in (
        (ChuDifficulty.EXPERT, "Expert"),
        (ChuDifficulty.MASTER, "Master"),
        (ChuDifficulty.ULTIMA, "Ultima"),
    ):
        chart = by_diff.get(diff)
        if chart is not None:
            options.append(f"它的 {name} 难度是 {chart_line(chart)}")
    options.append(f"它的分类是 {category_display(row)}")
    options.append(f"它的版本是 {version_display(row)}")
    options.append(f"它的曲师是 {row.artist}")
    if row.bpm:
        options.append(f"它的 BPM 是 {row.bpm}")
    _random.shuffle(options)
    return _random.sample(options, min(_HINT_COUNT, len(options)))


async def cover_hint_bytes(row: "ChuSongData") -> bytes:
    """猜曲绘素材：中二曲绘（落雪 CDN 本地缓存，缺失回占位图）FFT 裁剪。"""
    from ...core.render.chu import assets as chu_assets
    from ...core.render.cover import crop_cover_randomly
    from ...core.render.tools import image_to_bytes

    await chu_assets.ensure_jacket(row.id, image_hash=row.image)
    return image_to_bytes(crop_cover_randomly(chu_assets.jacket_image(row.id)))
