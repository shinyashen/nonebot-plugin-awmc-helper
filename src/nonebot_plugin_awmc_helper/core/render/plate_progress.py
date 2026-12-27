"""牌子进度总览（NB core/image/plate_table.py::DrawPlateProgress 的移植）。

三色渐变底 + 毛玻璃卡：顶部牌子表头与总进度条，下方按难度倒序逐节展示
各难度「n/N + 百分比 + 未达成谱面封面网格（13 列，超过 51 个折叠显示）」。

牌子的达成判定与范围由 maimai_py ``MaimaiPlates`` 完成，本模块只做渲染；
数据由调用方组装为倒序的槽节列表（Re:MASTER → Basic）。
"""

from PIL import Image, ImageDraw

from .fonts import FONT_RODIN, font
from .tools import (
    WHITE,
    CELL_COVER_80,
    ID_TEXT_COLORS,
    credit_text,
    image_to_bytes,
    draw_cover_cell,
    theme_text_color,
    theme_title_color,
    generate_frosted_card,
)
from .assets import assets
from .theme_card import table_bg, draw_credit
from ...constants import (
    THEME_CIRCLE,
    DEFAULT_THEME,
    DIFF_DISPLAY_NAMES,
)
from .table_layout import grid_rows, iter_grid

_START_X, _START_Y, _GAP = 84, 455, 96

_GRID_COLS = 13
"""未达成封面网格列数（NB DrawPlateProgress 同款）。"""
_FOLD_AFTER = 51
"""折叠阈值：自此下标起画「余 N 个未完成」；只剩 1 个时仍画完封面。"""
_MAX_ROWS = 4
"""每槽节网格最大行数（NB _get_display_row_count）。"""


def paste_progress(
    im: Image.Image,
    img: Image.Image,
    pos: tuple[int, int],
    *,
    width: int,
    ratio: float,
    height: int | None = None,
) -> None:
    """进度条按比例裁剪贴图（进度总览/完成表两版式公共原语）。

    取 ``img`` 左上角 ``int(width * ratio)`` 宽、``height or 素材全高`` 高的
    条带原尺寸叠于 ``pos``；``ratio <= 0``（空进度）不画。``width`` 是
    「满进度条宽」（progress_big 993 / progress_small 系 176|230，各素材
    不同）；``height`` 供 progress_small 系裁掉素材下部空边（46），不传即
    全高（Hoshino 按 92 高裁而素材包 progress_big 实为 43，全高即其口径）。
    """
    if ratio <= 0:
        return
    crop_h = img.height if height is None else min(height, img.height)
    im.alpha_composite(img.crop((0, 0, int(width * ratio), crop_h)), pos)


def _progress_bar(im: Image.Image, y: int, progress: float) -> None:
    """总进度条（progress_big 按 993 宽裁剪；高度以素材实际为准）。"""
    paste_progress(
        im, assets.pic("progress_big.png"), (204, y), width=993, ratio=progress
    )


def progress_header(
    im: Image.Image,
    draw: ImageDraw.ImageDraw,
    completed: int,
    total: int,
    *,
    theme: str = DEFAULT_THEME,
) -> None:
    """进度头部：进度条 + n/N + 百分比（进度总览与牌子完成表同源同坐标）。"""
    progress = completed / total if total else 0
    _progress_bar(im, 219, progress)
    text = "COMPLETED!!!" if completed == total else f"{completed}/{total}"
    color = theme_text_color(theme)
    draw.text(
        (700, 240),
        text,
        font=font(30, FONT_RODIN),
        fill=color,
        anchor="mm",
        stroke_width=3,
        stroke_fill=WHITE,
    )
    draw.text(
        (1190, 240),
        f"{round(progress * 100, 2)}%",
        font=font(30, FONT_RODIN),
        fill=color,
        anchor="rm",
        stroke_width=3,
        stroke_fill=WHITE,
    )


def plate_progress_bytes(
    version: str,
    kind: str,
    *,
    service: str | None = None,
    slots: list[dict],
    total_count: int,
    completed_count: int,
    theme: str = DEFAULT_THEME,
) -> bytes:
    """绘制牌子进度总览。

    ``slots``：倒序槽节（Re:MASTER → Basic），每节含 ``level_index``、
    ``cleared``、``total`` 与未达成 ``items``（``(song_id, level_index, 定数)``）。
    """
    # 高度预算（NB _get_display_row_count：每节最多 4 行；行数算式单源
    # grid_rows，空节仍占 1 行）
    current_y = 395
    for slot in slots:
        rows = max(1, min(grid_rows(len(slot["items"]), _GRID_COLS), _MAX_ROWS))
        current_y += rows * _GAP + 100
    height = current_y + 180

    im = table_bg(theme, height, separator_y=305)
    im = generate_frosted_card(im, (50, 349, 1350, current_y))

    im.alpha_composite(assets.pic("plate_progress_2.png"), (175, 20))
    plate_bg = assets.plate_version(version, kind)
    if plate_bg is not None:
        im.alpha_composite(plate_bg.resize((1000, 161)), (200, 35))

    dr = ImageDraw.Draw(im)

    start_y = _START_Y
    for slot in slots:
        li = slot["level_index"]
        items = slot["items"]
        cleared, total = slot["cleared"], slot["total"]
        im.alpha_composite(assets.pic("progress_bg.png"), (198, start_y - 85))
        group_progress = cleared / total if total else 0
        _progress_bar(im, start_y - 79, group_progress)
        g_text = "COMPLETED!!!" if cleared == total else f"{cleared}/{total}"
        # 每槽节文案按槽位配色（Hoshino new_color：id 配色倒序取用）
        color = ID_TEXT_COLORS[li]
        dr.text(
            (220, start_y - 57),
            DIFF_DISPLAY_NAMES[li],
            font=font(34, FONT_RODIN),
            fill=color,
            anchor="lm",
            stroke_width=4,
            stroke_fill=WHITE,
        )
        dr.text(
            (700, start_y - 57),
            g_text,
            font=font(36, FONT_RODIN),
            fill=color,
            anchor="mm",
            stroke_width=4,
            stroke_fill=WHITE,
        )
        dr.text(
            (1190, start_y - 57),
            f"{round(group_progress * 100, 2)}%",
            font=font(20, FONT_RODIN),
            fill=color,
            anchor="rm",
            stroke_width=2,
            stroke_fill=WHITE,
        )

        # 未达成封面网格（13 列；超过 51 个折叠显示剩余数）。逐格坐标走
        # iter_grid 单源；组推进**保持手写**：折叠提前断行后组占高按实际
        # 画出行数（max_row+1）计，小于 grid_rows 的满组行数，且节间固定
        # +100 与组尾 max_row 耦合，不合 grid_height 的通用形状
        max_row = 0
        id_bg = assets.pic("border_table_base.png")
        for x, y, (song_id, li_v, _lv), num in iter_grid(
            items,
            cols=_GRID_COLS,
            start_x=_START_X,
            start_y=start_y,
            row_step=_GAP,
            col_step=_GAP,
        ):
            max_row = max(max_row, num // _GRID_COLS)
            if num >= _FOLD_AFTER and len(items[num:]) != 1:
                dr.multiline_text(
                    (x, y + 35),
                    f"余「{len(items[num:])}」\n个未完成",
                    font=font(20, FONT_RODIN),
                    fill=theme_title_color(theme),
                    anchor="lm",
                )
                break
            draw_cover_cell(
                im,
                dr,
                x,
                y,
                song_id=song_id,
                id_text=str(song_id),
                cover_size=CELL_COVER_80,
                border=id_bg,
                font_size=16,
                fill=WHITE,
            )
        start_y += (max_row + 1) * _GAP + 100

    draw_credit(
        dr,
        700,
        height - 75,
        credit_text(service),
        color=theme_title_color(theme),
        size=22,
        stroke=3 if theme == THEME_CIRCLE else 0,
    )
    return image_to_bytes(im)
