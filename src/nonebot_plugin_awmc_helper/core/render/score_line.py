"""分数线计算卡（2026-10-10 新版式，草稿定稿移植）。

双主题（prism_plus 渐变底 / circle 粉底图，best50 同体系）+ 三段白色半透
圆角卡：歌曲信息 / 目标线与总预算 / 判定损失表。数值由
:func:`~nonebot_plugin_awmc_helper.core.calc.score_line` 按专栏口径计算
（等效 GREAT TAP；BREAK 七档含额外分通道折算）。

⚠️ PIL 的 ``ImageDraw`` 在 RGBA 图上直写像素不做 alpha 合成——半透明白
行背景必须走 crop → ``Image.alpha_composite`` → paste（直写会把 RGB 落成
纯白、透明度只进 alpha 通道，聊天客户端白底下合成即变纯白）。
"""

from PIL import Image, ImageDraw
from maimai_py import SongType, LevelIndex, SongDifficulty

from .fonts import FONT_HAN, FONT_NUM, FONT_RODIN, font
from .tools import (
    WHITE,
    CIRCLE_PINK,
    UTAGE_PURPLE,
    ID_TEXT_COLORS,
    credit_text,
    image_to_bytes,
)
from .assets import assets
from .theme_card import (
    DARK as _DARK,
)
from .theme_card import (
    GRAY as _GRAY,
)
from .theme_card import (
    card as _card,
)
from .theme_card import (
    theme_bg as _theme_bg,
)
from .theme_card import (
    draw_credit,
    draw_page_title,
    draw_song_info_header,
)
from .theme_card import (
    theme_style as _theme_style,
)
from ...constants import (
    DEFAULT_THEME,
    DIFF_DISPLAY_NAMES,
    ds_text,
)

# 斑马纹（奇偶行透明度区分，用户定稿 80/120）；合成式叠加透出底图淡彩
_ROW_ALPHA_ODD = 80
_ROW_ALPHA_EVEN = 120

W, H = 1200, 1400


def _row_fill(im: Image.Image, box: tuple[int, int, int, int], alpha: int) -> None:
    """半透明白行背景（合成式，见模块 docstring 的直写坑）。"""
    region = im.crop(box)
    overlay = Image.new("RGBA", region.size, (255, 255, 255, alpha))
    im.paste(Image.alpha_composite(region, overlay), box[:2])


def _table(
    im: Image.Image,
    box: tuple[int, int, int, int],
    head_x: int,
    col_xs: list[int],
    header: list[str],
    rows: list[list[str]],
    row_alphas: list[int],
    row_h: int = 64,
    header_size: int = 24,
    body_size: int = 26,
    *,
    header_fill: tuple,
) -> int:
    """主题色头表格：head_x 行头列左对齐、col_xs 数值列居中（均相对 box 左缘）。

    返回结束 y。行高 ``row_h``，逐行底色取 ``row_alphas`` 循环。``header_fill``
    必传（两处调用均显式传 ``style["header"]``；曾留 prism 头色默认值但从未
    生效，徒增第二份字面量，2026-10-04 删除）。"""
    x0, y0, w, _ = box
    hh = 56
    head_h = hh + 12
    draw = ImageDraw.Draw(im)
    draw.rounded_rectangle((x0, y0, x0 + w, y0 + head_h), 16, fill=header_fill)
    draw.rectangle((x0, y0 + hh - 14, x0 + w, y0 + head_h), fill=header_fill)
    draw.text(
        (x0 + head_x, y0 + head_h // 2),
        header[0],
        font=font(header_size),
        fill=WHITE,
        anchor="lm",
    )
    for cx, text in zip(col_xs, header[1:]):
        draw.text(
            (x0 + cx, y0 + head_h // 2),
            text,
            font=font(header_size),
            fill=WHITE,
            anchor="mm",
        )
    y = y0 + head_h
    for i, row in enumerate(rows):
        _row_fill(im, (x0, y, x0 + w, y + row_h), row_alphas[i % len(row_alphas)])
        draw.text(
            (x0 + head_x, y + row_h // 2),
            row[0],
            font=font(body_size),
            fill=_DARK,
            anchor="lm",
        )
        for cx, text in zip(col_xs, row[1:]):
            draw.text(
                (x0 + cx, y + row_h // 2),
                text,
                font=font(body_size, FONT_NUM),
                fill=_DARK,
                anchor="mm",
            )
        y += row_h
    return y


def score_line_card(
    song,
    diff: SongDifficulty,
    line: float,
    result: dict,
    *,
    theme: str = DEFAULT_THEME,
    jp: bool = False,
) -> bytes:
    """分数线计算卡。

    ``song`` / ``diff``：曲对象与命中谱面；``line``：目标达成率；
    ``result``：:func:`~nonebot_plugin_awmc_helper.core.calc.score_line`
    的返回；``jp=True`` 版本 logo 走日服世代图（与查歌卡同口径）。
    """
    notes = (
        diff.tap_num,
        diff.hold_num,
        diff.slide_num,
        diff.touch_num,
        diff.break_num,
    )
    li = diff.level_index
    style = _theme_style(theme)
    im = _theme_bg(theme)
    draw = ImageDraw.Draw(im)

    # 标题行：logo 左上 + 主题描边大标题（prism 紫描边 / circle 白描边）
    draw_page_title(im, draw, theme, "分数线计算")

    # ---- 歌曲信息卡 ------------------------------------------------------
    is_utage = diff.type == SongType.UTAGE
    draw_song_info_header(
        im, draw, song, diff, theme_style=style, utage_badge=is_utage, jp=jp
    )

    # 难度徽章（底边 = 封面底缘 436）：宴谱用宴色；Re:Master 浅紫底深紫字
    # （对齐歌曲行卡 b50_score_remaster 配色）；其余难度彩底白字
    if is_utage:
        badge_fill = UTAGE_PURPLE
        badge_text = WHITE
        # 日文字体无简体「场」，用官方日文写法「宴会場」
        diff_name, lv_text = "宴会場", f"Lv {diff.level}"
    elif li == LevelIndex.ReMASTER:
        badge_fill = (230, 197, 255, 255)
        badge_text = ID_TEXT_COLORS[li.value]
        diff_name = DIFF_DISPLAY_NAMES[li.value]
        lv_text = f"Lv {ds_text(diff.level_value)}"
    else:
        badge_fill = ID_TEXT_COLORS[li.value]
        badge_text = WHITE
        diff_name = DIFF_DISPLAY_NAMES[li.value]
        lv_text = f"Lv {ds_text(diff.level_value)}"
    bx0, by0, bx1, by1 = 830, 336, 1090, 436
    draw.rounded_rectangle((bx0, by0, bx1, by1), 22, fill=badge_fill)
    bcx = (bx0 + bx1) // 2
    draw.text(
        (bcx, by0 + 32),
        diff_name,
        font=font(26, FONT_RODIN),
        fill=badge_text,
        anchor="mm",
    )
    draw.text(
        (bcx, by0 + 72),
        lv_text,
        font=font(26, FONT_NUM),
        fill=badge_text,
        anchor="mm",
    )

    # 版本 logo 已由 draw_song_info_header 落位（与难度徽章水平居中对齐，
    # 中心 x=960；两区域 bbox 不相交，绘制先后不影响像素）

    # ---- 目标线卡 --------------------------------------------------------
    _card(im, (60, 490, 1140, 710))
    from ..calc import rate_type_of

    rank_img = assets.rate_badge(rate_type_of(diff, line), theme, size=(204, 96))
    if rank_img is not None:
        im.alpha_composite(rank_img, (110, 586 - 48))
    # 标签括注每等效 GREAT TAP 的达成率损失（用户要求的口径）；字号 20：
    # 22 号实测 416px 会撞右栏（「99.5000 %」行右栏最左 769，20 号止于 738）
    draw.text(
        (360, 528),
        f"目标达成率（每个GREAT TAP-{result['per_great']:.4f}%）",
        font=font(20),
        fill=_GRAY,
        anchor="lm",
    )
    f_big = font(54, FONT_RODIN)
    pct_text = f"{line:.4f} %"
    draw.text((360, 586), pct_text, font=f_big, fill=_DARK, anchor="lm")
    # 分隔线按数字实测宽度定位（与 % 保持间距，不随位数变化贴字）
    line_x = round(360 + draw.textlength(pct_text, font=f_big)) + 34
    draw.line((line_x, 528, line_x, 624), fill=style["divider"], width=3)
    draw.text(
        (line_x + 20, 528),
        "允许损失（等效 GREAT TAP 数）",
        font=font(19),
        fill=_GRAY,
        anchor="lm",
    )
    draw.text(
        (line_x + 20, 582),
        f"约 {result['budget']:.2f} 个",
        font=font(48),
        # 双主题恒粉强调色：产品定案固定粉（2026-10-05 确认，随主题 accent
        # 的历史三元系两分支同值笔误，已去）
        fill=CIRCLE_PINK,
        anchor="lm",
    )
    # 物量摘要：World's end 级别的物量串很长，按实测宽度自适应缩字号
    # （可用宽 ~740px：360 → 卡右缘 1140 减余量），下限 14
    note_text = (
        f"TAP {notes[0]} · HOLD {notes[1]} · SLIDE {notes[2]} · TOUCH {notes[3]}"
        f" · BREAK {notes[4]}　(基础分 {result['total_basic']:,})"
    )
    note_size = 20
    while note_size > 14 and draw.textlength(note_text, font=font(note_size)) > 730:
        note_size -= 1
    draw.text(
        (360, 656),
        note_text,
        font=font(note_size),
        fill=_GRAY,
        anchor="lm",
    )
    if result.get("buddy"):
        # 双人宴谱：上限 202、物量为左右机台合计（用户要求的提醒口径）
        draw.text(
            (360, 684),
            "双人宴谱：达成率上限 202%（200 基础 + 2 额外）；物量为左右机台合计",
            font=font(18),
            fill=UTAGE_PURPLE,
            anchor="lm",
        )

    # ---- 判定损失表卡 ----------------------------------------------------
    _card(im, (60, 730, 1140, 1290))
    draw.text(
        (100, 772),
        "各判定损失的等效 GREAT TAP 数",
        font=font(26, FONT_HAN),
        fill=style["accent"],
        anchor="lm",
    )
    from ..calc import NOTE_JUDGES

    end_a = _table(
        im,
        (100, 806, 1000, 0),
        head_x=40,
        col_xs=[420, 640, 860],
        header=["判定", "GREAT", "GOOD", "MISS"],
        rows=[
            [name, f"{v[0]:.1f}", f"{v[1]:.1f}", f"{v[2]:.1f}"]
            for name, v in NOTE_JUDGES
        ],
        row_alphas=[_ROW_ALPHA_ODD, _ROW_ALPHA_EVEN, _ROW_ALPHA_ODD],
        header_fill=style["header"],
    )
    _table(
        im,
        (100, end_a + 24, 1000, 0),
        head_x=40,
        col_xs=[230, 343, 457, 570, 683, 797, 910],
        header=["BREAK 判定", *[name for name, _ in result["break_rows"]]],
        rows=[["等效数", *[f"{v:.2f}" for _, v in result["break_rows"]]]],
        row_alphas=[_ROW_ALPHA_ODD],
        header_size=22,
        body_size=24,
        header_fill=style["header"],
    )

    # ---- 底部说明 + 署名 -------------------------------------------------
    draw.text(
        (600, 1252),
        # 单行渲染（隐式拼接不含 \n；ruff E501 按物理行不超限）
        "※ 1 等效 GREAT TAP = 1 个 TAP 从 Critical Perfect "
        "掉到 GREAT 的损失 (100 基础分)；BREAK 各档含基础分档差与 CP 额外分折算",
        font=font(17),
        fill=_GRAY,
        anchor="mm",
    )
    draw_credit(
        draw, 600, 1340, credit_text(), color=style["accent"], size=20, stroke=3
    )
    return image_to_bytes(im)
