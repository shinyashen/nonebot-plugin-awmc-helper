"""star50 渲染件：6★/7★ 合成 DX 星图标 + 帮助说明图。

DX 星图标官方素材只有 1-5（游戏口径，1★ 绿→5★ 金的 N 颗✦条）；☆6/☆7 是
2fRATE 的扩展档（99%/100%），合成「N⭐」＝金色数字 + 单颗金黄✦：形状取自
1★ 图标（全套素材唯一的单颗完整 ✦；5★ 条是 2+3 锯齿排布、矩形裁切必沾邻
星），颜色按 5★ 黄✦ 本体色做亮度映射重着色（1★ 官方为绿色）。仅 star50 卡
使用——其余卡面 DX 星渲染行为不变（assets.dx_star_icon 未动）。

帮助图与 linfo/分数线卡同体系（主题底图/白卡投影/字体/署名全部复用），内容：
☆ 分档、单曲 rate 公式、三种标准与理论最大值、段位表（真牌缩略图）与星档
规则、指令一览。
"""

from pathlib import Path

from PIL import Image, ImageDraw

from .fonts import FONT_HAN, FONT_NUM, font
from .tools import credit_text, image_to_bytes, theme_text_color
from .assets import assets
from .nb_chart import paste_logo
from ..star_rate import RANKS, SHIFT, RANK_PLATES, STAR_THRESHOLDS
from .score_line import _DARK, _GRAY, _card, _theme_bg, _theme_style
from ...constants import DEFAULT_THEME

_ICON_SIZE = (47, 26)
"""成绩行 DX 星图标槽位（draw_score_row 同款）。"""


def dx_star67_icon(star: int, theme: str = DEFAULT_THEME) -> Image.Image | None:
    """☆6/☆7 合成图标「N⭐」（仅 star50 卡经 ``draw_score_row`` 的 star50
    分支使用；官方 1-5★ 素材路径不受影响）。"""
    one = assets.pic_optional("UI_GAM_Gauge_DXScoreIcon_01.png", theme)
    five = assets.pic_optional("UI_GAM_Gauge_DXScoreIcon_05.png", theme)
    if one is None or five is None:
        return None
    # 像素访问走 tobytes（RGBA 每像素 4 字节，bytes 索引原生 int，类型干净）
    w, h = one.size
    raw = one.convert("RGBA").tobytes()

    def _alpha(x: int, y: int) -> int:
        return raw[(y * w + x) * 4 + 3]

    cols = [any(_alpha(x, y) > 128 for y in range(h)) for x in range(w)]
    x0 = cols.index(True)
    x1 = len(cols) - 1 - cols[::-1].index(True)
    rows = [any(_alpha(x, y) > 128 for x in range(x0, x1 + 1)) for y in range(h)]
    y0 = rows.index(True)
    y1 = len(rows) - 1 - rows[::-1].index(True)
    single = one.crop((x0, y0, x1 + 1, y1 + 1))
    # 5★ 条的黄色本体：r+g-2b 最大的像素（该指标下黄核远高于白色描边）
    fw, fh = five.size
    fraw = five.convert("RGBA").tobytes()
    gold = max(
        (
            (
                fraw[(y * fw + x) * 4],
                fraw[(y * fw + x) * 4 + 1],
                fraw[(y * fw + x) * 4 + 2],
                fraw[(y * fw + x) * 4 + 3],
            )
            for y in range(fh)
            for x in range(fw)
            if fraw[(y * fw + x) * 4 + 3] > 200
        ),
        key=lambda p: p[0] + p[1] - 2 * p[2],
    )[:3]

    # 亮度映射重着色：1★ 形状（绿）→ 5★ 金黄，保明暗层次（核亮缘白）
    def lum(p: tuple[int, int, int, int]) -> float:
        return (0.299 * p[0] + 0.587 * p[1] + 0.114 * p[2]) / 255

    sw, sh = single.size
    sraw = single.convert("RGBA").tobytes()

    def _pix(x: int, y: int) -> tuple[int, int, int, int]:
        o = (y * sw + x) * 4
        return (sraw[o], sraw[o + 1], sraw[o + 2], sraw[o + 3])

    lum_max = (
        max((lum(_pix(x, y)) for x in range(sw) for y in range(sh)), default=1.0) or 1.0
    )
    recolored = Image.new("RGBA", single.size, (0, 0, 0, 0))
    recolored.putdata(
        [
            (0, 0, 0, 0)
            if _pix(x, y)[3] == 0
            else (
                *tuple(
                    min(255, round(c * min(lum(_pix(x, y)) / lum_max * 1.25, 1.0)))
                    for c in gold
                ),
                _pix(x, y)[3],
            )
            for y in range(sh)
            for x in range(sw)
        ]
    )
    scale = 16 / sh
    single = recolored.resize((max(1, round(sw * scale)), 16), Image.Resampling.LANCZOS)
    sp = Image.new("RGBA", _ICON_SIZE, (0, 0, 0, 0))
    d = ImageDraw.Draw(sp)
    d.text((14, 13), str(star), font=font(22, FONT_NUM), fill=(*gold, 255), anchor="mm")
    sp.alpha_composite(single, (24, (_ICON_SIZE[1] - single.height) // 2))
    return sp


# ---- 帮助图版式（主题底图 + 白卡；坐标经 local/scratch star50_preview
# ---- 样张比对定稿） ----

_H = 1460


def star50_help(theme: str = DEFAULT_THEME) -> bytes:
    """star50 计算说明图（linfo/分数线卡同款主题体系）。"""
    style = _theme_style(theme)
    im = _theme_bg(theme, _H)
    draw = ImageDraw.Draw(im)
    paste_logo(im, theme, (40, 24))
    draw.text(
        (600, 84),
        "star50 计算说明",
        font=font(52, FONT_HAN),
        fill=(255, 255, 255, 255),
        anchor="mm",
        stroke_width=4,
        stroke_fill=style["title_stroke"],
    )

    def header(x: int, y: int, text: str) -> None:
        draw.text(
            (x, y), text, font=font(30, FONT_HAN), fill=style["accent"], anchor="lm"
        )

    pic = assets.static_path() / "mai" / "pic"

    # ---- Card A：计算规则 ----
    _card(im, (60, 140, 1140, 470))
    header(100, 182, "☆ 的决定（DX 分数取得率）")
    pill_w, pill_h, pill_gap, x0, y0 = 130, 66, 12, 100, 212
    for i, (s, pct) in enumerate(STAR_THRESHOLDS):
        px = x0 + i * (pill_w + pill_gap)
        draw.rounded_rectangle(
            (px, y0, px + pill_w, y0 + pill_h),
            12,
            fill=(255, 255, 255, 210),
            outline=style["divider"],
            width=2,
        )
        draw.text(
            (px + pill_w / 2, y0 + 22),
            f"☆{s}",
            font=font(26, FONT_HAN),
            fill=_DARK,
            anchor="mm",
        )
        draw.text(
            (px + pill_w / 2, y0 + 50),
            "100%" if pct == 100 else f"{pct}%+",
            font=font(16, FONT_NUM),
            fill=_GRAY,
            anchor="mm",
        )
    draw.text(
        (100, 306),
        "取得率 = 当前 DX 分数 ÷ 最大 DX 分数（物量×3）；<85% 不参与计算。"
        "☆ 小数部＝档内进度 0.1 步进（向下取整）",
        font=font(19, FONT_HAN),
        fill=_GRAY,
        anchor="lm",
    )
    header(100, 352, "单曲 rate 与 star50")
    draw.text(
        (100, 398),
        "单曲 rate ＝（定数²×☆整数部 ＋ 定数²×☆小数部×0.5）÷100"
        " ＋ 0.1（达到档位上限时）",
        font=font(22, FONT_HAN),
        fill=_DARK,
        anchor="lm",
    )
    draw.text(
        (100, 436),
        "star50 ＝ 单曲 rate 最高的 50 张谱面的平均值（不足 50 张也 ÷50）",
        font=font(22, FONT_HAN),
        fill=_DARK,
        anchor="lm",
    )

    # ---- Card B：三种标准 ----
    _card(im, (60, 500, 1140, 800))
    header(100, 542, "三种标准")
    rows = [
        ("5star50", "☆5 まで：☆5 以上一律按 ☆5.0 计（默认）", "11.350"),
        ("6star50", "☆6 まで：☆6 以上一律按 ☆6.0 计", "13.600"),
        ("7star50", "☆7 まで：按实际 ☆ 原值计算", "15.850"),
    ]
    for i, (cmd, desc, mx) in enumerate(rows):
        y = 592 + i * 58
        draw.rounded_rectangle((100, y - 16, 240, y + 16), 10, fill=style["header"])
        draw.text(
            (170, y),
            cmd,
            font=font(22, FONT_NUM),
            fill=(255, 255, 255, 255),
            anchor="mm",
        )
        draw.text((270, y), desc, font=font(22, FONT_HAN), fill=_DARK, anchor="lm")
        draw.text(
            (1060, y), f"最大 {mx}", font=font(22, FONT_HAN), fill=_GRAY, anchor="rm"
        )
    draw.text(
        (100, 776),
        "※ 最大值＝定数 15.0 谱面满 ☆ 口径；日服另有希少加成 +0.15，国服数据源不适用",
        font=font(17, FONT_HAN),
        fill=_GRAY,
        anchor="lm",
    )

    # ---- Card C：段位与星档 ----
    _card(im, (60, 830, 1140, 1270))
    header(
        100, 872, "段位（阈值为 5star50 口径；6star50 全线 +1.00、7star50 全线 +1.50）"
    )
    cap5 = SHIFT[5]
    ladder = [
        (name, "<5.50" if mn == float("-inf") else f"≥{mn - cap5:.2f}")
        for name, mn in RANKS
    ]
    for i, (rname, th) in enumerate(ladder):
        col, row = divmod(i, 6)
        x, y = 100 + col * 520, 912 + row * 44
        asset_rel = RANK_PLATES[rname]
        draw.text((x, y), rname, font=font(19, FONT_NUM), fill=_DARK, anchor="lm")
        draw.text((x + 178, y), th, font=font(19, FONT_HAN), fill=_GRAY, anchor="lm")
        thumb = Image.open(Path(assets.static_path()) / "mai" / "pic" / asset_rel)
        thumb = thumb.convert("RGBA").resize((150, 28))
        im.alpha_composite(thumb, (x + 250, y - 14))
    star = assets.get(pic / "circle" / "UI_CMN_DXRating_Star_02.png").resize((14, 24))
    im.alpha_composite(star, (100, 1166))
    draw.text(
        (124, 1180),
        "段位牌带星（GOLD 以上）：带内位置 <25% ★1、<50% ★2、"
        "<75% ★3、≥75% ★4（带宽 0.50）",
        font=font(20, FONT_HAN),
        fill=_DARK,
        anchor="lm",
    )
    draw.text(
        (124, 1208),
        "LEGEND 每 0.25 一星（5star50 口径：★1 ≥10.50、★2 ≥10.75、"
        "★3 ≥11.00、★4 ≥11.25）",
        font=font(17, FONT_HAN),
        fill=_GRAY,
        anchor="lm",
    )
    draw.text(
        (124, 1236),
        "银及以下牌面无星位不加星",
        font=font(19, FONT_HAN),
        fill=_GRAY,
        anchor="lm",
    )

    # ---- Card D：指令 ----
    _card(im, (60, 1300, 1140, 1400))
    draw.text(
        (100, 1350),
        "指令：star50（＝ 5star50，默认 ☆5 まで）・ 6star50 ・ 7star50"
        " ・ 本说明：star50 帮助",
        font=font(22, FONT_HAN),
        fill=_DARK,
        anchor="lm",
    )

    draw.text(
        (600, _H - 30),
        credit_text(),
        font=font(20),
        fill=theme_text_color(theme),
        anchor="mm",
        stroke_width=3,
        stroke_fill=(255, 255, 255, 255),
    )
    return image_to_bytes(im)
