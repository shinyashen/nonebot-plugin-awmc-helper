"""单曲成绩卡渲染（minfo 中二态，C3）：顶卡曲元信息 + 逐难度成绩表。

版式自 mint 主题件拼装（顶卡复用 ``chart_info.draw_top_card_v3``，槽位零
变化；成绩表行高随谱面数自适应——宿主挂多张 WE 谱（Random ×6 真实形态）
时不溢出）。成绩键匹配单源 :func:`match_song_scores`：普通谱
``(song_id, difficulty)``、WE 谱 ``we_id``/宿主 id 双形态（与条件组合查询
的键口径一致，落雪成绩 id 的 WE 语义以双键覆盖）。

数据入参全部为纯模型（ChuSongData/ChuScore），渲染函数不触库不触网
（曲绘经 :func:`song_scores_bytes` 预热后注入）。
"""

from typing import TYPE_CHECKING

from PIL import Image, ImageDraw

from . import kit
from .kit import (
    WHITE,
    DARK_TEXT,
    DIFF_LIST,
    TEXT_MINT,
    f_num,
    f_main,
    f_title,
    draw_ss_text,
    draw_panel_outer_border,
    draw_rect_frosted_panel,
)
from ..tools import image_to_bytes
from .chart_info import draw_top_card_v3, draw_diff_cell_v2

if TYPE_CHECKING:
    from ...games.chunithm.fusion import ChuSongData, ChuChartData
    from ...games.chunithm.models import ChuScore

WE_LEVEL_INDEX = 5

_CLEAR_DISPLAY: "dict[str, str]" = {
    "catastrophy": "天地",
    "absolute": "绝",
    "brave": "勇",
    "hard": "hard",
    "clear": "clear",
    "failed": "failed",
}


def match_song_scores(
    row: "ChuSongData", scores: "list[ChuScore]"
) -> "list[tuple[ChuChartData, ChuScore | None]]":
    """曲行 × 成绩 → 逐谱面配对（普通谱 id+难度、WE 谱 we_id/宿主双键）。

    同键多成绩取分数最高一条（成绩流理论同键唯一，防御性取 max）；
    WE-only 独立行（宿主缺失补建的行，``row.id`` 即 WE 条目 id）同键成立。
    """
    by_normal: "dict[int, ChuScore]" = {}
    we_pool: "list[ChuScore]" = []
    for s in scores:
        if s.level_index == WE_LEVEL_INDEX:
            we_pool.append(s)
        elif s.id == row.id and (
            s.level_index not in by_normal or s.score > by_normal[s.level_index].score
        ):
            by_normal[s.level_index] = s
    pairs: "list[tuple[ChuChartData, ChuScore | None]]" = []
    for chart in row.charts:
        score: "ChuScore | None" = None
        if chart.is_we:
            hit = [s for s in we_pool if s.id in (chart.we_id, row.id)]
            if hit:
                score = max(hit, key=lambda s: s.score)
        else:
            score = by_normal.get(chart.difficulty.value)
        pairs.append((chart, score))
    return pairs


def has_any_score(pairs) -> bool:
    """配对结果是否存在任一成绩（全空 → 调用方出「尚未游玩」文本）。"""
    return any(s is not None for _, s in pairs)


def render_song_scores(
    row: "ChuSongData",
    pairs: "list[tuple[ChuChartData, ChuScore | None]]",
    *,
    theme: str = kit.DEFAULT_CHU_THEME,
) -> Image.Image:
    """成绩卡出口：顶卡（曲元信息）+ 逐谱面成绩表（未游玩行灰显「-」）。"""
    from .b50 import _lamp_badge, _rank_badge
    from .adapt import lv_str_of
    from ...games.chunithm.enums import rank_of_score

    im = kit.build_mint_base_1200x1300(theme)
    from . import assets as chu_assets

    song_dict = {
        "id": str(row.id),
        "title": row.title,
        "artist": row.artist,
        "genre": row.genre_cn or row.genre_jp or "-",
        "bpm": str(row.bpm),
        # 版本 Logo 缺失回落 2026 图标（fit_chu_version_logo 不接受 None）
        "ver_logo": chu_assets.version_logo_image(row, theme=theme)
        or kit.theme_img("chunithm_cn_2026.png", theme),
        "jacket": chu_assets.jacket_image(row.id, theme=theme),
    }
    im = draw_top_card_v3(im, song_dict, theme=theme, title="成績詳情")

    # === 成绩表面板（468..1228，随谱面数自适应行高） ===
    box = (50, 468, 1150, 1228)
    im = draw_rect_frosted_panel(
        im, box, fill_alpha=240, border_grad=False, top_bar=False, shadow_alpha=44
    )
    x0, y0, x1, y1 = 52, 470, 1148, 1226
    hdr_h = 48
    d = ImageDraw.Draw(im)
    d.rectangle([x0, y0, x1 - 1, y0 + hdr_h - 1], fill=(242, 250, 252, 250))
    d.line([(x0, y0 + hdr_h), (x1 - 1, y0 + hdr_h)], fill=(186, 224, 226, 255), width=2)
    kit._paste_ink_centered(
        im, (x0 + 83, y0 + hdr_h / 2), "譜面", f_title, 16, TEXT_MINT
    )
    cols = [
        ("SCORE", 216, 470, (42, 168, 146)),
        ("Ra", 470, 620, (152, 96, 232)),
        ("评级", 620, 756, (98, 134, 236)),
        ("连击", 756, 892, (238, 152, 40)),
        ("CLEAR", 892, 1026, (66, 158, 226)),
    ]
    for txt, cx0, cx1, col in cols:
        d = ImageDraw.Draw(im)
        d.rectangle([cx0, y0, cx1 - 1, y0 + 4], fill=(*col, 255))
        d.line(
            [(cx0, y0 + 5), (cx0, y0 + hdr_h - 1)], fill=(214, 234, 236, 200), width=1
        )
        kit._paste_ink_centered(
            im, ((cx0 + cx1) / 2, y0 + 5 + (hdr_h - 5) / 2), txt, f_num, 16, (*col, 255)
        )
    n_rows = len(pairs)
    note_h = 34
    body_h = (y1 - y0) - hdr_h - note_h
    row_h = min(76, body_h // max(1, n_rows))
    played = has_any_score(pairs)
    for i, (chart, score) in enumerate(pairs):
        ry = y0 + hdr_h + i * row_h
        row_cy = ry + row_h / 2.0
        d = ImageDraw.Draw(im)
        if i % 2 == 1:
            d.rectangle([x0, ry, x1 - 1, ry + row_h - 1], fill=(238, 250, 249, 190))
        if i > 0:
            d.line([(x0, ry), (x1 - 1, ry)], fill=(212, 236, 234, 210), width=1)
        # 难度块 + 标级（WE = kanji☆star；行高压缩时只显难度名）
        if chart.is_we:
            star = f"☆{chart.star}" if chart.star is not None else ""
            lv = f"{chart.we_kanji}{star}".strip()
            draw_diff_cell_v2(
                im, x0, ry, 164, row_h, "worlds_end", lv if row_h >= 62 else "WE"
            )
        else:
            spec = DIFF_LIST[chart.difficulty.value]
            draw_diff_cell_v2(
                im,
                x0,
                ry,
                164,
                row_h,
                spec[0],
                (lv_str_of(chart) or spec[1]) if row_h >= 62 else spec[1],
            )
        if score is None:
            kit._paste_ink_centered(
                im, ((216 + 470) / 2, row_cy), "-", f_num, 20, (176, 188, 202, 255)
            )
            continue
        kit._paste_ink_centered(
            im, ((216 + 470) / 2, row_cy), f"{score.score:,}", f_num, 21, DARK_TEXT
        )
        ra_txt = f"{score.rating:.2f}" if score.rating is not None else "-"
        kit._paste_ink_centered(
            im, ((470 + 620) / 2, row_cy), ra_txt, f_num, 18, TEXT_MINT
        )
        rank = score.rank or rank_of_score(score.score)
        im.alpha_composite(
            _rank_badge(rank, (74, 22)),
            (620 + (136 - 74) // 2, int(row_cy) - 11),
        )
        if score.full_combo is not None:
            im.alpha_composite(
                _lamp_badge(score.full_combo, (74, 22)),
                (756 + (136 - 74) // 2, int(row_cy) - 11),
            )
        clear_txt = (
            _CLEAR_DISPLAY.get(score.clear.value, score.clear.value)
            if score.clear is not None
            else "-"
        )
        kit._paste_ink_centered(
            im, ((892 + 1026) / 2, row_cy), clear_txt, f_main, 15, DARK_TEXT
        )

    # 底部说明条
    note_y = y1 - note_h
    d = ImageDraw.Draw(im)
    d.rectangle([x0, note_y, x1 - 1, y1 - 1], fill=(234, 248, 246, 245))
    d.line([(x0, note_y), (x1 - 1, note_y)], fill=(186, 224, 226, 255), width=1)
    note = "尚未游玩的谱面以「-」灰显" if played else "该曲目暂无成绩"
    kit._paste_ink_centered(
        im, (600, note_y + note_h / 2.0), note, f_title, 13, (56, 108, 122, 255)
    )
    im = draw_panel_outer_border(im, box)
    draw_ss_text(
        im,
        (600, 1262),
        kit.chu_credit_text(None),
        f_main,
        17,
        TEXT_MINT,
        anchor="mm",
        stroke_width=2.5,
        stroke_fill=WHITE,
    )
    return im


async def song_scores_bytes(
    row: "ChuSongData",
    pairs: "list[tuple[ChuChartData, ChuScore | None]]",
    *,
    theme: str = kit.DEFAULT_CHU_THEME,
) -> bytes:
    """成绩卡异步渲染入口（预热曲绘后出 PNG 字节）。"""
    from . import assets as chu_assets

    await chu_assets.ensure_jackets([(row.id, row.image)])
    return image_to_bytes(render_song_scores(row, pairs, theme=theme).convert("RGB"))
