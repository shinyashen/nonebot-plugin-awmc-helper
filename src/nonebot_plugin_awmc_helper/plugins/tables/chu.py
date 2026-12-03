"""中二定数表（C1，tables 复用指令的中二分支）：标级过滤 + 文本列表。

仅曲库不依赖成绩（C3 才接成绩染色）；定数域 = EXPERT/MASTER/ULTIMA
（bas/adv 官方不公布定数、WE 无定数，均不参与）。空条件/非标级条件静默
返回（对齐解析失败静默惯例：「紫谱」「东方」等舞萌 combo 条件不适用
中二；「中二定数表」裸形态在舞萌侧是 combo 类别语义，本分支静默不夺走，
D13）。
"""

import re

from nonebot_plugin_alconna.uniseg import UniMessage

from ...core.chunithm_songs import chu_song_service
from ...core.games.chunithm.enums import ChuDifficulty

_LEVEL_RE = re.compile(r"^[0-9]{1,2}\+?$")
"""中二标级形态：整数 + 可选「+」（otoge/落雪标级词表口径，1–15）。"""

USAGE = " 用法：chu <标级>定数表（如 chu 14定数表 / chu 13+定数表 2）"
"""无标级条件的穿透形态提示（显式前缀已是明确指令意图，给用法而非静默）。"""

_CONST_DOMAIN = frozenset(
    {ChuDifficulty.EXPERT, ChuDifficulty.MASTER, ChuDifficulty.ULTIMA}
)
"""定数表过滤的难度域（bas/adv 无定数、WE 无定数，不参与）。"""

PER_PAGE = 40
"""文本列表每页行数（单屏可读上限）。"""


async def chunithm_ds_table(cond_text: str, page: int) -> None:
    """中二定数表：`<标级>` 过滤谱面定数域 → 文本列表（定数降序）。

    无条件/非标级条件静默 return；「chu/chunithm + 空白」前缀形态由
    matchers 的专属 matcher 接管，进本函数的是中二态 active_game 路径
    （如「14定数表」）。
    """
    level = cond_text.strip()
    if not level or not _LEVEL_RE.fullmatch(level):
        return
    rows: list[tuple[float, int, str, str]] = []
    catalog = await chu_song_service.ensure_loaded()
    for song in catalog.values():
        if not song.is_cn:
            continue
        for chart in song.charts:
            if (
                chart.difficulty in _CONST_DOMAIN
                and chart.level == level
                and chart.level_value is not None
            ):
                rows.append(
                    (chart.level_value, song.id, song.title, chart.difficulty.name)
                )
    if not rows:
        await UniMessage.text(f" 中二曲库没有标级 {level} 的定数谱面").finish(
            at_sender=True
        )
    rows.sort(key=lambda item: (-item[0], item[1], item[3]))
    lines = [
        f"{value:.1f}｜{song_id}｜{title}｜{diff}"
        for value, song_id, title, diff in rows
    ]
    start = max(page - 1, 0) * PER_PAGE
    shown = lines[start : start + PER_PAGE]
    text = f"中二 标级 {level} 定数表（{len(rows)} 谱面，按定数降序）\n" + "\n".join(
        shown
    )
    if len(rows) > PER_PAGE:
        text += f"\n第 {page} 页，可「chu {level}定数表 {page + 1}」翻页"
    await UniMessage.text(" " + text).finish(at_sender=True)
