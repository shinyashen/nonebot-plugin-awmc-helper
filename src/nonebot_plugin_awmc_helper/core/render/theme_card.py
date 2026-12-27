"""主题卡面公共套件：主题配色/底图/白色圆角卡（score_line 系卡面共用）。

历史上是 score_line.py 的私有名（``_theme_style/_theme_bg/_card/_DARK/_GRAY``），
star50 帮助图与 linfo 定数历史卡诞生起即跨模块 import 该私有名；本模块将其
提升为公共 API，score_line 保留同名薄别名防既有 import 破坏。

⚠️ ``card`` 与 :func:`tools.generate_frosted_card` 是**两套独立投影参数**
（圆角/底色/blur/偏移均不同，定案：不合并）：本卡投影 = 圆角 30 /
底色 (80,60,120,70) / blur 8 / 有效偏移 (6,10)；frosted 卡 = 圆角 25 /
(0,0,0,50) / blur 3 / 默认偏移 (10,10)。任一侧调参都只是各自卡面的视觉
变更，不会连带另一侧——调参须各自验证。
"""

from PIL import Image, ImageDraw, ImageFilter
from maimai_py import SongType

from .fonts import FONT_HAN, FONT_NUM, FONT_RODIN, font
from .tools import (
    WHITE,
    CIRCLE_PINK,
    UTAGE_PURPLE,
    theme_text_color,
    truncate_hoshino,
    generate_prism_bg,
)
from .assets import assets
from .nb_chart import paste_logo, major_type_of, paste_version_logo
from ...constants import GENRE_TO_ZH, THEME_CIRCLE, chart_display_id

W, H = 1200, 1400

# 行卡文字用深灰（半透白卡上对比稳定，双主题共用）
DARK = (90, 88, 108, 255)
GRAY = (120, 118, 138, 255)
_CARD_ALPHA = 195


def theme_style(theme: str) -> dict:
    """主题配色单源：accent 正文/强调色对齐 :func:`theme_text_color`（tools
    单源引用），表头、标题描边、分隔线随主题取色（prism 蓝紫系 / circle 粉系）。"""
    if theme == THEME_CIRCLE:
        return {
            "accent": theme_text_color(theme),
            "title_stroke": (214, 31, 130, 255),
            "header": CIRCLE_PINK,
            "divider": (246, 214, 226, 255),
        }
    return {
        "accent": theme_text_color(theme),
        "title_stroke": (159, 141, 250, 255),
        "header": (129, 122, 246, 255),
        "divider": (220, 216, 240, 255),
    }


def theme_bg(theme: str, height: int | None = None, *, width: int = W) -> Image.Image:
    """主题底图：prism_plus 程序渐变（generate_prism_bg）；circle 用主题
    b50.png 大底图（1400×1600 RGB）缩放到画布尺寸。

    ``height`` 缺省取本卡画布高 ``H``；其他卡面（linfo 定数历史卡等）
    复用同款主题底图时传入自身高度；表格等 1400 宽画布传 ``width=1400``。
    渐变/渐隐区间随高度自适应，避免绑死固定画布。"""
    h = height if height is not None else H
    if theme == THEME_CIRCLE:
        im = assets.pic("b50.png", theme).convert("RGBA")
        im = im.resize((width, h), Image.Resampling.LANCZOS)
        # 底图自带的游乐园装饰带（下部 ~1129-1400）会干扰页脚文字：
        # 叠一层向下渐隐的粉白，装饰淡出、署名可读（起点按高度等比）
        fade = Image.new("RGBA", (width, h), (0, 0, 0, 0))
        fade_draw = ImageDraw.Draw(fade)
        y0 = round(h * 1120 / H)
        for y in range(y0, h):
            alpha = min(235, int((y - y0) * 235 / (h - y0)))
            fade_draw.line(((0, y), (width, y)), fill=(255, 235, 245, alpha))
        return Image.alpha_composite(im, fade)
    return generate_prism_bg(h, width=width)


def table_bg(
    theme: str,
    height: int,
    *,
    separator_y: int | None = None,
    width: int = 1400,
) -> Image.Image:
    """表格族主题底图：CIRCLE 用主题大底图，其余沿用 PRiSM 装饰底图。

    表格各版式的分隔线位置不同，故单独保留 ``separator_y``；默认宽度与
    PRiSM 表格画布一致，避免调用方重复传值。
    """
    if theme == THEME_CIRCLE:
        return theme_bg(theme, height, width=width)
    return generate_prism_bg(height, separator_y, width=width)


def card(im: Image.Image, box: tuple[int, int, int, int]) -> None:
    """白色半透明圆角卡 + 柔和投影（投影口径见模块 docstring，勿与 frosted 合并）。"""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    shadow = Image.new("RGBA", (w + 40, h + 40), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        (20, 20, 20 + w, 20 + h), 30, fill=(80, 60, 120, 70)
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(8))
    im.alpha_composite(shadow, (x0 - 20 + 6, y0 - 20 + 10))
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(
        (0, 0, w - 1, h - 1), 30, fill=(255, 255, 255, _CARD_ALPHA)
    )
    im.alpha_composite(layer, (x0, y0))


def draw_page_title(
    im: Image.Image, draw: ImageDraw.ImageDraw, theme: str, text: str
) -> None:
    """页面大标题行：左上主 logo + 居中 52pt 大字（主题描边）。分数线卡/
    定数历史卡/star50 帮助图三卡同位（logo (40,24)、标题 (600,84)），
    字号/坐标为三卡定稿，勿单独改动其一。"""
    paste_logo(im, theme, (40, 24))
    draw.text(
        (600, 84),
        text,
        font=font(52, FONT_HAN),
        fill=WHITE,
        anchor="mm",
        stroke_width=4,
        stroke_fill=theme_style(theme)["title_stroke"],
    )


def draw_credit(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    *,
    color,
    size: int,
    stroke: int = 0,
    font_name: str = FONT_RODIN,
) -> None:
    """底部署名行的调用形状收口（credit_text + Rodin + mm 锚）。

    坐标/字号/颜色/描边宽度仍由调用方传入——各卡版式定稿各异，本函数只
    统一「text + mm 锚 + 可选白描边」的绘制形状。``stroke=0`` 无描边；
    ``font_name`` 缺省 Rodin（star50 帮助图历史口径为中文字体，传
    :data:`~.fonts.FONT_HAN` 保持原像素）。
    """
    draw.text(
        (x, y),
        text,
        font=font(size, font_name),
        fill=color,
        anchor="mm",
        stroke_width=stroke,
        stroke_fill=WHITE if stroke else None,
    )


def draw_song_info_header(
    im: Image.Image,
    draw: ImageDraw.ImageDraw,
    song,
    diff,
    *,
    theme_style: dict,
    genre_max: int | None = None,
    utage_badge: bool = False,
    jp: bool = False,
) -> None:
    """歌曲信息卡头部（分数线卡与定数历史卡同源版式，坐标定稿勿动）：
    白卡底 → 封面 → 标题/曲师/BPM/分类/ID → SD/DX 徽章（或宴谱药丸）→ 版本
    logo（谱面登场版本，日服口径走 ``jp=True``）。

    ``genre_max``：分类显示列上限（截断避让右侧元素）——linfo 传 10（右侧
    定数大数字更近），score_line 不传（徽章区更远、不截）；两卡现状差异
    即此参数。``utage_badge``：宴谱徽章分支（药丸 + 宴汉字 + 「宴谱面」），
    仅 score_line 可达（linfo 宴谱由调用方拦截）。
    """
    _ = theme_style  # 版式色已由各卡自取；占位保持关键字签名稳定
    card(im, (60, 160, 1140, 470))
    im.alpha_composite(assets.cover(song.id).resize((242, 242)), (100, 194))
    draw.text(
        (390, 214),
        truncate_hoshino(song.title, 15),
        font=font(30, FONT_RODIN),
        fill=DARK,
        anchor="lm",
    )
    draw.text(
        (392, 264),
        truncate_hoshino(song.artist, 21),
        font=font(21),
        fill=GRAY,
        anchor="lm",
    )
    draw.text(
        (392, 370),
        f"BPM {song.bpm if song.bpm else '-'}",
        font=font(23, FONT_NUM),
        fill=DARK,
        anchor="lm",
    )
    # 分类行用中文字体（Torus 无 CJK 字形，东方Project 等会缺字）
    genre = GENRE_TO_ZH.get(song.genre) or song.genre.value or "-"
    if genre_max is not None:
        genre = truncate_hoshino(genre, genre_max)
    draw.text((530, 370), genre, font=font(21), fill=GRAY, anchor="lm")
    draw.text(
        (392, 408),
        f"ID {chart_display_id(song, diff)}",
        font=font(22, FONT_NUM),
        fill=DARK,
        anchor="lm",
    )
    if utage_badge:
        # 宴谱徽章：药丸形（两头整半圆）白边 + 宴色填充 + 宴汉字（日文字体，
        # 对齐宴会卡的紫描边配色），替代 DX/SD 圆标的位置
        kanji = getattr(diff, "kanji", "") or "宴"
        draw.rounded_rectangle(
            (530, 396, 610, 426),
            radius=15,
            fill=UTAGE_PURPLE,
            outline=WHITE,
            width=2,
        )
        draw.text(
            (570, 411),
            kanji,
            font=font(20 if len(kanji) == 1 else 15, FONT_RODIN),
            fill=WHITE,
            anchor="mm",
        )
        draw.text((624, 408), "宴谱面", font=font(18), fill=GRAY, anchor="lm")
    else:
        # major_type_of 以谱面自身类型为偏好时与 diff.type 判定等价
        is_sd = major_type_of(song, diff.type) == SongType.STANDARD
        type_abbr = "SD" if is_sd else "DX"
        if badge := assets.type_badge(type_abbr, (80, 30)):
            im.alpha_composite(badge, (530, 408 - 12))
        draw.text(
            (624, 408), f"{type_abbr} 谱面", font=font(18), fill=GRAY, anchor="lm"
        )
    paste_version_logo(im, diff.version or song.version, (840, 204, 240, 104), jp=jp)
