"""中二节奏 b50（B30 + N20）成绩卡渲染（mint 主题 C8 头部三栏 + C1 行卡定稿）。

版式与坐标逐像素对齐 ``chunithm-mint-theme-spec.md`` §2 C1/C8 与精调脚本
``tune_c1_rect_v3.py``：

- 画幅 1400×1600（``static/chu/<theme>/b50.png`` 母底），顶栏三栏（左 528px
  官方 SRD 坐标名片 / 中 510×180 磨砂 Rating 面板 / 右 286px 2026 Logo）；
- BEST 30 区（y_sep=222，6×5 行卡）+ NEW 20 区（y_sep=972，4×5 行卡）；
- 页脚复用 C5 ``design.png`` 星翼薄荷框署名（``chu_credit_text``）；
- 全部小字走 2× 超采样 + 墨迹对齐（``ink_x_shift``），行卡「定数 -> Ra」
  例外维持原始 advance 对齐（spec §1.3 用户定案）；
- 精灵资源兼容双路径：素材包 v2（现网已部署，含 ``b50.png`` / ``b50_score_*`` /
  字体 / 版本 Logo）开箱即渲染，短灯条 / Rating 10 档彩数 / 称号条 / 段位徽章
  用 2× 超采样 PIL 精确绘制；若未来追加官方位图精灵（``static/chu/ui/``）自动
  无缝优先贴图，零代码改动。
"""

import asyncio
from typing import TYPE_CHECKING
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from . import kit, adapt
from . import assets as chu_assets
from .kit import (
    WHITE,
    GRAY_TEXT,
    TEXT_MINT,
    DIFF_SPECS,
    TITLE_STROKE,
    DEFAULT_CHU_THEME,
    f_num,
    f_main,
    f_title,
    theme_img,
    ink_x_shift,
    truncate_px,
    linear_grad_h,
    linear_grad_v,
    chu_credit_text,
    tint_white_sprite,
    theme_img_optional,
    draw_rect_frosted_panel,
)
from ..tools import image_to_bytes
from ....config import plugin_config
from ....constants import SERVICE_LXNS, SERVICE_DISPLAY
from ...games.chunithm.enums import (
    ChuRankType,
    ChuDifficulty,
    ChuFullComboType,
    rank_of_score,
)

if TYPE_CHECKING:
    from ...sources import ChuB50Result
    from ...games.chunithm.combo import ChuComboResult
    from ...games.chunithm.fusion import ChuSongData
    from ...games.chunithm.models import ChuScore, ChuPlayer

# ---------------------------------------------------------------------------
# 10 档 Rating 阈值、色板与可选官方精灵路径（spec §1.5 / tune_c1_rect_v3）
# ---------------------------------------------------------------------------

DIFF_INDEX_TO_KEY: dict[int, str] = {
    0: "basic",
    1: "advanced",
    2: "expert",
    3: "master",
    4: "ultima",
    5: "worlds_end",
}

CLASS_NUM_TO_KEY: dict[int, str] = {
    1: "I",
    2: "II",
    3: "III",
    4: "IV",
    5: "V",
    6: "INF",
}

_CLASS_ROMAN_DISPLAY: dict[int, str] = {
    1: "I",
    2: "II",
    3: "III",
    4: "IV",
    5: "V",
    6: "∞",
}

_CLASS_COLORS: dict[int, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    1: ((86, 178, 224), (48, 122, 176)),
    2: ((228, 152, 68), (186, 98, 26)),
    3: ((230, 88, 108), (176, 42, 66)),
    4: ((170, 96, 232), (118, 52, 184)),
    5: ((238, 186, 54), (192, 128, 20)),
    6: ((88, 214, 198), (156, 114, 242)),
}

_RANK_DISPLAY: dict[ChuRankType, str] = {
    ChuRankType.SSSP: "SSS+",
    ChuRankType.SSS: "SSS",
    ChuRankType.SSP: "SS+",
    ChuRankType.SS: "SS",
    ChuRankType.SP: "S+",
    ChuRankType.S: "S",
    ChuRankType.AAA: "AAA",
    ChuRankType.AA: "AA",
    ChuRankType.A: "A",
    ChuRankType.BBB: "BBB",
    ChuRankType.BB: "BB",
    ChuRankType.B: "B",
    ChuRankType.C: "C",
    ChuRankType.D: "D",
}

_RANK_FILE_KEY: dict[ChuRankType, str] = {
    ChuRankType.SSSP: "SSSp",
    ChuRankType.SSS: "SSS",
    ChuRankType.SSP: "SSp",
    ChuRankType.SS: "SS",
    ChuRankType.SP: "Sp",
    ChuRankType.S: "S",
    ChuRankType.AAA: "AAA",
    ChuRankType.AA: "AA",
    ChuRankType.A: "A",
    ChuRankType.BBB: "BBB",
    ChuRankType.BB: "BB",
    ChuRankType.B: "B",
    ChuRankType.C: "C",
    ChuRankType.D: "D",
}

_FC_FILE_KEY: dict[ChuFullComboType, str] = {
    ChuFullComboType.AJC: "AJC",
    ChuFullComboType.AJ: "AJ",
    ChuFullComboType.FC: "FC",
}

_TROPHY_STYLES: dict[
    str, tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]
] = {
    "normal": ((242, 246, 250), (222, 230, 238), (152, 166, 182)),
    "bronze": ((246, 216, 188), (218, 166, 126), (168, 108, 66)),
    "silver": ((244, 248, 254), (206, 220, 236), (130, 152, 178)),
    "gold": ((255, 242, 182), (246, 206, 86), (196, 146, 28)),
    "platina": ((236, 250, 255), (196, 234, 248), (104, 176, 214)),
    "platinum": ((236, 250, 255), (196, 234, 248), (104, 176, 214)),
    "rainbow": ((196, 250, 232), (218, 202, 255), (126, 178, 236)),
    "staff": ((255, 226, 232), (242, 172, 190), (196, 86, 114)),
    "ongeki": ((255, 228, 242), (236, 184, 248), (194, 96, 186)),
    "maimai": ((214, 240, 255), (186, 218, 255), (84, 146, 224)),
}

_TROPHY_COLOR_FILE: dict[str, str] = {
    "normal": "trophy_00_normal.png",
    "bronze": "trophy_01_bronze.png",
    "silver": "trophy_02_silver.png",
    "gold": "trophy_03_gold.png",
    "platina": "trophy_04_platinum.png",
    "platinum": "trophy_04_platinum.png",
    "rainbow": "trophy_05_rainbow.png",
    "staff": "trophy_06_staff.png",
    "ongeki": "trophy_07_ongeki.png",
    "maimai": "trophy_08_maimai.png",
}


def _ui_sprite(rel: str) -> "Image.Image | None":
    """可选官方位图精灵（static/chu/ui/<rel>）：存在即用，缺省走 PIL 2× 矢量绘。"""
    path = Path(plugin_config.awmc_static_path) / "chu" / "ui" / rel
    return Image.open(path).convert("RGBA") if path.exists() else None


_Rgb = tuple[int, int, int]


def rating_tier_spec(
    rating: float,
) -> "tuple[str, str, str, _Rgb | None, _Rgb, _Rgb]":
    """10 档 Rating 阈值 → (大字目录, 小字目录, 框文件名, 染色或 None,
    渐变首色, 渐变尾色)。"""
    if rating >= 17.00:
        return (
            "10_rainbow_ex",
            "rainbow_ex",
            "rating_frame_wide_5_rainbow.png",
            None,
            (255, 116, 168),
            (64, 212, 236),
        )
    if rating >= 16.00:
        return (
            "09_rainbow",
            "rainbow",
            "rating_frame_wide_5_rainbow.png",
            None,
            (255, 138, 92),
            (132, 112, 246),
        )
    if rating >= 15.25:
        return (
            "08_platinum",
            "platinum",
            "rating_frame_wide_4_platinum.png",
            None,
            (110, 212, 238),
            (182, 162, 242),
        )
    if rating >= 14.50:
        return (
            "07_gold",
            "gold",
            "rating_frame_wide_3_gold.png",
            None,
            (252, 212, 62),
            (236, 146, 26),
        )
    if rating >= 13.25:
        return (
            "06_silver",
            "silver",
            "rating_frame_wide_2_silver.png",
            None,
            (182, 206, 230),
            (122, 152, 186),
        )
    if rating >= 12.00:
        return (
            "05_bronze",
            "bronze",
            "rating_frame_wide_1_bronze.png",
            None,
            (226, 152, 96),
            (172, 98, 48),
        )
    if rating >= 10.00:
        return (
            "04_purple",
            "normal",
            "rating_frame_wide_0_normal.png",
            (176, 86, 238),
            (188, 98, 244),
            (136, 56, 204),
        )
    if rating >= 7.00:
        return (
            "03_red",
            "normal",
            "rating_frame_wide_0_normal.png",
            (236, 62, 78),
            (244, 88, 102),
            (204, 42, 62),
        )
    if rating >= 4.00:
        return (
            "02_orange",
            "normal",
            "rating_frame_wide_0_normal.png",
            (246, 148, 34),
            (250, 166, 54),
            (224, 114, 18),
        )
    return (
        "01_green",
        "normal",
        "rating_frame_wide_0_normal.png",
        (42, 198, 128),
        (54, 210, 142),
        (26, 166, 104),
    )


# ---------------------------------------------------------------------------
# 短灯条 / Rating 彩数 / 称号条 / 段位徽章（精灵优先 + 2× 超采样 PIL 兜底）
# ---------------------------------------------------------------------------


def _draw_pill_badge(
    size: "tuple[int, int]",
    label: str,
    c0: "tuple[int, int, int]",
    c1: "tuple[int, int, int]",
    *,
    border: "tuple[int, int, int]",
    text_fill: "tuple[int, int, int, int]",
    stroke_fill: "tuple[int, int, int, int] | None" = None,
    font_size: float = 11.5,
) -> Image.Image:
    """2× 超采样标准直角短灯条（74×22，对齐官方 68×20 短灯条视觉比例）。"""
    S = 2
    w, h = size
    sw, sh = w * S, h * S
    im = linear_grad_h(sw, sh, c0, c1)
    d = ImageDraw.Draw(im)
    # 顶半柔和玻璃高光带
    hi = Image.new("RGBA", (sw, sh // 2), (255, 255, 255, 42))
    im.alpha_composite(hi, (0, 0))
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, sw - 1, sh - 1], outline=(*border, 235), width=S)
    font = f_num(round(font_size * S))
    d.text(
        (sw / 2, sh / 2 + 1),
        label,
        font=font,
        fill=text_fill,
        anchor="mm",
        stroke_width=S if stroke_fill else 0,
        stroke_fill=stroke_fill,
    )
    return im.resize((w, h), Image.Resampling.LANCZOS)


def _rank_badge(rank: ChuRankType, size: "tuple[int, int]" = (74, 22)) -> Image.Image:
    key = _RANK_FILE_KEY[rank]
    sp = _ui_sprite(f"badges_short_68x20/rank_{key}.png")
    if sp is not None:
        return sp.resize(size, Image.Resampling.LANCZOS)
    label = _RANK_DISPLAY[rank]
    if rank == ChuRankType.SSSP:
        return _draw_pill_badge(
            size,
            label,
            (255, 234, 146),
            (255, 186, 212),
            border=(214, 150, 44),
            text_fill=(136, 62, 16, 255),
            stroke_fill=(255, 252, 238, 255),
            font_size=12.0,
        )
    if rank == ChuRankType.SSS:
        return _draw_pill_badge(
            size,
            label,
            (255, 238, 162),
            (248, 198, 72),
            border=(198, 142, 24),
            text_fill=(124, 68, 10, 255),
            stroke_fill=(255, 252, 236, 255),
            font_size=12.0,
        )
    if rank in (ChuRankType.SSP, ChuRankType.SS):
        return _draw_pill_badge(
            size,
            label,
            (226, 242, 255),
            (176, 216, 248),
            border=(82, 148, 210),
            text_fill=(32, 82, 142, 255),
            stroke_fill=(255, 255, 255, 235),
            font_size=12.0,
        )
    if rank in (ChuRankType.SP, ChuRankType.S):
        return _draw_pill_badge(
            size,
            label,
            (218, 248, 242),
            (164, 228, 218),
            border=(56, 162, 148),
            text_fill=(24, 104, 92, 255),
            stroke_fill=(255, 255, 255, 230),
            font_size=12.0,
        )
    return _draw_pill_badge(
        size,
        label,
        (238, 242, 248),
        (216, 224, 234),
        border=(148, 162, 178),
        text_fill=(68, 80, 96, 255),
        font_size=11.5,
    )


def _lamp_badge(
    fc: ChuFullComboType, size: "tuple[int, int]" = (74, 22)
) -> Image.Image:
    key = _FC_FILE_KEY[fc]
    sp = _ui_sprite(f"badges_short_68x20/lamp_{key}.png")
    if sp is not None:
        return sp.resize(size, Image.Resampling.LANCZOS)
    if fc == ChuFullComboType.AJC:
        return _draw_pill_badge(
            size,
            "AJC",
            (184, 250, 232),
            (228, 188, 255),
            border=(136, 118, 222),
            text_fill=(72, 44, 144, 255),
            stroke_fill=(255, 255, 255, 240),
            font_size=11.5,
        )
    if fc == ChuFullComboType.AJ:
        return _draw_pill_badge(
            size,
            "ALL JUSTICE",
            (255, 232, 142),
            (246, 174, 52),
            border=(198, 122, 18),
            text_fill=(112, 54, 8, 255),
            stroke_fill=(255, 250, 224, 230),
            font_size=8.5,
        )
    return _draw_pill_badge(
        size,
        "FULL COMBO",
        (178, 244, 224),
        (94, 212, 184),
        border=(36, 152, 126),
        text_fill=(18, 92, 76, 255),
        stroke_fill=(242, 255, 250, 220),
        font_size=8.5,
    )


def _render_gradient_rating_text(
    text: str,
    font_size: float,
    c0: "tuple[int, int, int]",
    c1: "tuple[int, int, int]",
    *,
    stroke_width: float = 2.5,
    stroke_fill: "tuple[int, int, int, int]" = (36, 46, 68, 235),
) -> Image.Image:
    """2× 超采样 10 档渐变描边 Rating 数字（缺官方位图精灵时的等品质兜底）。"""
    S = 2
    font = f_num(round(font_size * S))
    sw_px = round(stroke_width * S)
    dummy = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    bb = dummy.textbbox((0, 0), text, font=font, stroke_width=sw_px)
    pad = sw_px + 6
    tw = max(1, int(bb[2] - bb[0]) + pad * 2)
    th = max(1, int(bb[3] - bb[1]) + pad * 2)
    ox, oy = pad - bb[0], pad - bb[1]

    # 描边底
    out = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    ImageDraw.Draw(out).text(
        (ox, oy),
        text,
        font=font,
        fill=stroke_fill,
        stroke_width=sw_px,
        stroke_fill=stroke_fill,
    )
    # 渐变前景按字形 alpha 裁出
    mask = Image.new("L", (tw, th), 0)
    ImageDraw.Draw(mask).text((ox, oy), text, font=font, fill=255)
    grad = linear_grad_v(tw, th, c0, c1)
    grad.putalpha(mask)
    out.alpha_composite(grad, (0, 0))

    crop_bb = out.getbbox()
    if crop_bb:
        out = out.crop(crop_bb)
    return out.resize(
        (max(1, round(out.width / S)), max(1, round(out.height / S))),
        Image.Resampling.LANCZOS,
    )


def _draw_class_emblem(
    dst: Image.Image, center: "tuple[int, int]", class_base: int, class_medal: int
) -> None:
    """CLASS 勋章（官方精灵优先，缺失则绘 2× 超采样简约盾章）。"""
    ecx, ecy = center
    drew_sprite = False
    if class_base in CLASS_NUM_TO_KEY:
        ck = CLASS_NUM_TO_KEY[class_base]
        cb = _ui_sprite(f"class_emblem/class_base_S_{ck}.png")
        if cb is not None:
            cb_r = cb.resize(
                (int(cb.width * 0.86), int(cb.height * 0.86)),
                Image.Resampling.LANCZOS,
            )
            dst.alpha_composite(cb_r, (ecx - cb_r.width // 2, ecy - cb_r.height // 2))
            drew_sprite = True
    if class_medal in CLASS_NUM_TO_KEY:
        mk = CLASS_NUM_TO_KEY[class_medal]
        cm = _ui_sprite(f"class_emblem/class_medal_S_{mk}.png")
        if cm is not None:
            cm_r = cm.resize(
                (int(cm.width * 0.82), int(cm.height * 0.82)),
                Image.Resampling.LANCZOS,
            )
            dst.alpha_composite(
                cm_r, (ecx - cm_r.width // 2, ecy - cm_r.height // 2 - 2)
            )
            drew_sprite = True
    if drew_sprite or (class_base <= 0 and class_medal <= 0):
        return
    tier = class_medal if class_medal in _CLASS_COLORS else class_base
    if tier not in _CLASS_COLORS:
        return
    c0, c1 = _CLASS_COLORS[tier]
    roman = _CLASS_ROMAN_DISPLAY.get(class_medal or class_base, "")
    badge = _draw_pill_badge(
        (68, 22),
        f"CLASS {roman}",
        c0,
        c1,
        border=(255, 255, 255),
        text_fill=(255, 255, 255, 255),
        font_size=9.5,
    )
    dst.alpha_composite(badge, (ecx - badge.width // 2, ecy - badge.height // 2))


# ---------------------------------------------------------------------------
# 行卡 / 玩家名片 / 中心 Rating 面板 / 整页拼装（C1 + C8 定稿）
# ---------------------------------------------------------------------------


def render_score_card(
    card_bg: Image.Image,
    *,
    diff_key: str,
    jacket: Image.Image,
    idx_num: int,
    song_id: str,
    title: str,
    score_str: str,
    ds_str: str,
    ra_str: str,
    rank: ChuRankType,
    fc: "ChuFullComboType | None",
) -> Image.Image:
    """C1 定稿行卡（264×109）：2× 超采样文字 + 同色系深阴影 + 墨迹对齐。"""
    im = card_bg.copy()
    spec = DIFF_SPECS[diff_key]
    acc = spec["accent"]
    sh_col = spec["shadow"]

    # 1. 曲绘与短灯条 1× 贴图
    jk = jacket.resize((73, 73), Image.Resampling.LANCZOS)
    im.alpha_composite(jk, (12, 9))

    bw, bh = 74, 22
    by = 90 - bh // 2
    if fc is not None:
        im.alpha_composite(_lamp_badge(fc, (bw, bh)), (96, by))
    im.alpha_composite(_rank_badge(rank, (bw, bh)), (96 + bw + 7, by))

    # 2. 2× 超采样文字层（528×218 -> LANCZOS 264×109）
    S = 2
    txt_layer = Image.new("RGBA", (im.width * S, im.height * S), (0, 0, 0, 0))
    td = ImageDraw.Draw(txt_layer)

    def draw_t(
        pos: "tuple[float, float]",
        text: str,
        font,
        fill,
        anchor: str = "lm",
        shadow: bool = True,
        ink_align: bool = False,
    ) -> None:
        px, py = pos[0] * S, pos[1] * S
        dx = ink_x_shift(font, text, anchor) if ink_align else 0.0
        if shadow:
            td.text(
                (px + 1.5 + dx, py + 1.5),
                text,
                font=font,
                fill=sh_col,
                anchor=anchor,
            )
        td.text((px + dx, py), text, font=font, fill=fill, anchor=anchor)

    if idx_num > 0:
        draw_t(
            (10, 95),
            f"#{idx_num}",
            f_num(11 * S),
            (*acc, 255),
            anchor="lm",
            shadow=False,
        )
        draw_t(
            (86, 95),
            f"ID {song_id}",
            f_main(10 * S),
            (94, 108, 124, 255),
            anchor="rm",
            shadow=False,
        )
    else:
        draw_t(
            (48, 95),
            f"ID {song_id}",
            f_main(11 * S),
            (*acc, 255),
            anchor="mm",
            shadow=False,
        )

    f_t2 = f_main(13 * S)
    t_show = truncate_px(title, f_t2, 160 * S)
    draw_t((95, 15.5), t_show, f_t2, WHITE, anchor="lm", shadow=True, ink_align=True)
    draw_t(
        (95, 43),
        score_str,
        f_num(22 * S),
        WHITE,
        anchor="lm",
        shadow=True,
        ink_align=True,
    )
    # 定数 -> Ra 行保持原始 advance 对齐（spec §1.3 用户定案）
    sub = f"{ds_str} -> {ra_str}" if ra_str else ds_str
    draw_t(
        (95, 64), sub, f_main(12 * S), (246, 251, 255, 252), anchor="lm", shadow=True
    )

    return Image.alpha_composite(
        im, txt_layer.resize(im.size, Image.Resampling.LANCZOS)
    )


def build_player_card(
    *,
    level: int,
    player_name: str,
    rating: float,
    trophy_text: str,
    trophy_color: str,
    plate_img: "Image.Image | None",
    character_img: Image.Image,
    class_base: int = 0,
    class_medal: int = 0,
    target_w: int = 528,
    theme: str = DEFAULT_CHU_THEME,
) -> Image.Image:
    """C8 玩家名片（官方 576×228 SRD 坐标缩至 528px）。"""
    W, H = 576, 228
    plate = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    if plate_img is not None:
        p_resized = plate_img.convert("RGBA").resize((W, H), Image.Resampling.LANCZOS)
        sh_a = p_resized.getchannel("A").point(lambda a: int(a * 0.28))
        sh = Image.new("RGBA", (W, H), (36, 62, 86, 255))
        sh.putalpha(sh_a)
        sh = sh.filter(ImageFilter.GaussianBlur(4))
        plate.alpha_composite(sh, (3, 4))
        plate.alpha_composite(p_resized, (0, 0))
    else:
        bw, bh = 572, 190
        verse_bg = theme_img("base_verse.png", theme)
        p_bg = verse_bg.resize((bw, bh), Image.Resampling.LANCZOS)
        ov = linear_grad_h(bw, bh, (56, 118, 152), (112, 178, 220), (146, 116, 212))
        ov.putalpha(Image.new("L", (bw, bh), 84))
        p_bg = Image.alpha_composite(p_bg, ov)
        grid64 = theme_img_optional("grid_cross_64.png", theme)
        if grid64 is not None:
            gl = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
            for gy in range(0, bh, 64):
                for gx in range(0, bw, 64):
                    gl.alpha_composite(grid64, (gx, gy))
            gl.putalpha(gl.getchannel("A").point(lambda a: int(a * 0.26)))
            p_bg = Image.alpha_composite(p_bg, gl)
        ImageDraw.Draw(p_bg).rectangle(
            [0, 0, bw - 1, bh - 1], outline=(255, 255, 255, 232), width=3
        )
        sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rectangle([4, 8, 575, 198], fill=(46, 84, 114, 58))
        sh = sh.filter(ImageFilter.GaussianBlur(4))
        plate = Image.alpha_composite(plate, sh)
        plate.alpha_composite(p_bg, (0, 4))

    x_shift = 0 if plate_img is not None else -36
    S = 2

    # 1. 称号条（426×50 @ (135 + x_shift, 31)）
    trophy_fn = _TROPHY_COLOR_FILE.get(trophy_color, "trophy_00_normal.png")
    tr_sp = _ui_sprite(f"trophy_large_608x72/{trophy_fn}")
    if tr_sp is not None:
        tr_im = tr_sp.resize((426, 50), Image.Resampling.LANCZOS)
    else:
        tc0, tc1, tbd = _TROPHY_STYLES.get(trophy_color, _TROPHY_STYLES["normal"])
        tr_im = linear_grad_h(426, 50, tc0, tc1)
        tr_im.putalpha(Image.new("L", (426, 50), 238))
        td0 = ImageDraw.Draw(tr_im)
        td0.rectangle([0, 0, 425, 49], outline=(*tbd, 235), width=2)
        td0.rectangle([4, 4, 421, 45], outline=(255, 255, 255, 160), width=1)
    plate.alpha_composite(tr_im, (135 + x_shift, 31))

    if trophy_text:
        tr_layer = Image.new("RGBA", (426 * S, 50 * S), (0, 0, 0, 0))
        trd = ImageDraw.Draw(tr_layer)
        f_tr = (f_main if trophy_text.isascii() else f_title)(17 * S)
        tr_show = truncate_px(trophy_text, f_tr, 370 * S)
        trd.text(
            (213 * S, 25 * S), tr_show, font=f_tr, fill=(32, 36, 52, 255), anchor="mm"
        )
        plate.alpha_composite(
            tr_layer.resize((426, 50), Image.Resampling.LANCZOS), (135 + x_shift, 31)
        )

    # 2. 信息主框（328×90 @ (140 + x_shift, 81)）
    lg_dir_name, sm_dir_name, frame_fn, normal_tint, grad_c0, grad_c1 = (
        rating_tier_spec(rating)
    )
    rf_sp = _ui_sprite(f"rating_frames/{frame_fn}")
    if rf_sp is not None:
        rf_im = rf_sp.resize((328, 90), Image.Resampling.LANCZOS)
        if frame_fn == "rating_frame_wide_0_normal.png":
            rf_comp = Image.new("RGBA", (328, 90), (255, 255, 255, 238))
            ImageDraw.Draw(rf_comp).line(
                [(8, 55), (320, 55)], fill=(156, 168, 184, 210), width=2
            )
        else:
            rf_backing = Image.new("RGBA", (328, 90), (255, 255, 255, 232))
            rf_comp = Image.alpha_composite(rf_backing, rf_im)
    else:
        rf_comp = Image.new("RGBA", (328, 90), (255, 255, 255, 238))
        # 顶缘 3px 档位色带呼应官方 rating_frame_wide_* 色彩层级
        tb = linear_grad_h(328, 3, grad_c0, grad_c1)
        rf_comp.alpha_composite(tb, (0, 0))
        ImageDraw.Draw(rf_comp).line(
            [(8, 55), (320, 55)], fill=(156, 168, 184, 210), width=2
        )
    ImageDraw.Draw(rf_comp).rectangle(
        [0, 0, 327, 89], outline=(182, 206, 224, 230), width=2
    )
    plate.alpha_composite(rf_comp, (140 + x_shift, 81))

    # 上半行：Lv. + 等级（>0 时绘制）+ 昵称（2× 超采样，ls 基线对齐）
    info_layer = Image.new("RGBA", (328 * S, 90 * S), (0, 0, 0, 0))
    idr = ImageDraw.Draw(info_layer)
    f_lv_lbl = f_main(15 * S)
    f_lv_num = f_num(22 * S)
    f_name = f_main(24 * S)
    base_y = 122 - 81
    x_cur = 12
    if level > 0:
        idr.text(
            (x_cur * S, base_y * S),
            "Lv.",
            font=f_lv_lbl,
            fill=(46, 54, 68, 255),
            anchor="ls",
        )
        x_cur += int(f_lv_lbl.getlength("Lv.") / S) + 2
        lv_s = str(level)
        idr.text(
            ((x_cur + ink_x_shift(f_lv_num, lv_s, "ls") / S) * S, base_y * S),
            lv_s,
            font=f_lv_num,
            fill=(28, 34, 48, 255),
            anchor="ls",
        )
        x_cur += int(f_lv_num.getlength(lv_s) / S) + 12
    nm_show = truncate_px(player_name, f_name, (318 - x_cur) * S)
    idr.text(
        (x_cur * S, base_y * S),
        nm_show,
        font=f_name,
        fill=(24, 30, 44, 255),
        anchor="ls",
    )
    plate.alpha_composite(
        info_layer.resize((328, 90), Image.Resampling.LANCZOS), (140 + x_shift, 81)
    )

    # 下半行：RATING 标 + 10 档小数字 + 可选 Class Emblem
    lbl_sp = _ui_sprite(f"digits_small_7tier/{sm_dir_name}/label_rating.png")
    if lbl_sp is not None:
        if normal_tint is not None:
            lbl_sp = tint_white_sprite(lbl_sp, normal_tint)
        plate.alpha_composite(lbl_sp, (148 + x_shift, 140))
        dx = 222 + x_shift
        for ch in f"{rating:.2f}":
            fn = "dot.png" if ch == "." else f"{ch}.png"
            if normal_tint is not None:
                dg = _ui_sprite(f"digits_large_10tier/{lg_dir_name}/{fn}")
                if dg is not None:
                    sc = 0.37
                    dg = dg.resize(
                        (max(1, int(dg.width * sc)), max(1, int(dg.height * sc))),
                        Image.Resampling.LANCZOS,
                    )
                    plate.alpha_composite(dg, (dx - 1, 154) if ch == "." else (dx, 141))
                    dx += dg.width - 1
            else:
                dg = _ui_sprite(f"digits_small_7tier/{sm_dir_name}/{fn}")
                if dg is not None:
                    if ch == ".":
                        plate.alpha_composite(dg, (dx - 1, 144))
                        dx += 9
                    else:
                        plate.alpha_composite(dg, (dx, 139))
                        dx += 16
    else:
        rt_lbl = _render_gradient_rating_text(
            "RATING", 12.0, grad_c0, grad_c1, stroke_width=0.6
        )
        plate.alpha_composite(rt_lbl, (148 + x_shift, 146))
        rt_val = _render_gradient_rating_text(
            f"{rating:.2f}", 21.0, grad_c0, grad_c1, stroke_width=1.4
        )
        plate.alpha_composite(rt_val, (220 + x_shift, 141))

    _draw_class_emblem(plate, (412 + x_shift, 152), class_base, class_medal)

    # 3. 角色头像框（90×90 标准直角 @ (470 + x_shift, 81)）
    pd = ImageDraw.Draw(plate)
    cx0 = 470 + x_shift
    pd.rectangle(
        [cx0, 81, cx0 + 89, 170],
        fill=(255, 255, 255, 250),
        outline=(146, 204, 224, 240),
        width=2,
    )
    ch_av = character_img.convert("RGBA").resize((82, 82), Image.Resampling.LANCZOS)
    plate.alpha_composite(ch_av, (cx0 + 4, 85))

    scale = target_w / W
    return plate.resize((target_w, round(H * scale)), Image.Resampling.LANCZOS)


def draw_center_rating_panel(
    canvas: Image.Image,
    box: "tuple[int, int, int, int]",
    *,
    total_rating: float,
    sub_left_line: str,
    b30_avg: float,
    b30_note: str,
    n20_avg: float,
    n20_note: str,
    b30_label: str = "BEST 30 AVG",
    n20_label: str = "NEW 20 AVG",
    n20_val_fmt: str = "{:.2f}",
) -> Image.Image:
    """C8 顶部中栏磨砂 B30 / N20 Rating 面板 (566, 22, 1076, 202)。

    槽位/字号/色值勿改（mint spec 冻结）；``b30_label``/``n20_label``/
    ``n20_val_fmt`` 供条件50 flat 版式换语义复用（左箱=RATING AVG、右箱=
    SCORE AVG 整数形态），像素零变化。
    """
    out = draw_rect_frosted_panel(
        canvas, box, fill_alpha=232, border_grad=True, top_bar=True, shadow_alpha=44
    )
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    S = 2
    t_layer = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
    td = ImageDraw.Draw(t_layer)

    td.text((20 * S, 34 * S), "RATING", font=f_num(18 * S), fill=TEXT_MINT, anchor="lm")
    td.text(
        (20 * S, 60 * S),
        sub_left_line,
        font=(f_main if sub_left_line.isascii() else f_title)(12 * S),
        fill=GRAY_TEXT,
        anchor="lm",
    )

    div_y = 88
    lg_dir_name, _, _, _, grad_c0, grad_c1 = rating_tier_spec(total_rating)
    glyphs: list[tuple[str, Image.Image]] = []
    sprite_ok = True
    for ch in f"{total_rating:.2f}":
        fn = "dot.png" if ch == "." else f"{ch}.png"
        g = _ui_sprite(f"digits_large_10tier/{lg_dir_name}/{fn}")
        if g is None:
            sprite_ok = False
            break
        sc = 0.86
        glyphs.append(
            (
                ch,
                g.resize(
                    (int(g.width * sc), int(g.height * sc)), Image.Resampling.LANCZOS
                ),
            )
        )
    if sprite_ok and glyphs:
        total_gw = sum(g.width - 2 for _, g in glyphs) + 2
        gx = w - 22 - total_gw
        gy_base = 75
        for ch, g in glyphs:
            gy = gy_base - g.height - (2 if ch == "." else 0)
            out.alpha_composite(g, (x0 + gx, y0 + gy))
            gx += g.width - 2
    else:
        big = _render_gradient_rating_text(
            f"{total_rating:.2f}", 44.0, grad_c0, grad_c1, stroke_width=2.8
        )
        out.alpha_composite(big, (x0 + w - 22 - big.width, y0 + 75 - big.height))

    d = ImageDraw.Draw(out)
    d.line(
        [(x0 + 16, y0 + div_y), (x1 - 16, y0 + div_y)],
        fill=(190, 232, 224, 255),
        width=2,
    )

    gap = 12
    pad = 16
    cw = (w - 2 * pad - gap) // 2
    cy0, cy1 = div_y + 10, h - 12

    for i, (label, val, note_s, accent_bar, val_col) in enumerate(
        [
            (
                b30_label,
                f"{b30_avg:.2f}",
                b30_note,
                (132, 76, 206, 255),
                (50, 60, 82, 255),
            ),
            (
                n20_label,
                n20_val_fmt.format(n20_avg),
                n20_note,
                (40, 174, 146, 255),
                (28, 138, 120, 255),
            ),
        ]
    ):
        bx0 = pad + i * (cw + gap)
        bx1 = bx0 + cw
        d.rectangle(
            [x0 + bx0, y0 + cy0, x0 + bx1, y0 + cy1],
            fill=(238, 251, 249, 240),
            outline=(198, 232, 228, 255),
            width=1,
        )
        d.rectangle([x0 + bx0, y0 + cy0, x0 + bx0 + 4, y0 + cy1], fill=accent_bar)
        td.text(
            ((bx0 + 12) * S, (cy0 + 16) * S),
            label,
            font=f_num(11 * S),
            fill=GRAY_TEXT,
            anchor="lm",
        )
        f_val = f_num(25 * S)
        td.text(
            ((bx0 + 12 + ink_x_shift(f_val, val, "lm") / S) * S, (cy0 + 42) * S),
            val,
            font=f_val,
            fill=val_col,
            anchor="lm",
        )
        td.text(
            ((bx1 - 10) * S, (cy1 - 13) * S),
            note_s,
            font=f_main(11 * S),
            fill=(96, 114, 132, 255),
            anchor="rm",
        )

    out.alpha_composite(t_layer.resize((w, h), Image.Resampling.LANCZOS), (x0, y0))
    return out


def draw_section_hdr(
    canvas: Image.Image,
    sep_im: Image.Image,
    y_sep: int,
    title_en: str,
    sub_txt: str,
    accent: "tuple[int, int, int]",
) -> None:
    """分区极光分割线 + 描边白标题 + 2× 超采样副标白胶囊。"""
    canvas.alpha_composite(
        sep_im.resize((1352, 18), Image.Resampling.LANCZOS), (24, y_sep)
    )
    dd = ImageDraw.Draw(canvas)
    ty = y_sep + 22
    dd.rectangle([24, ty + 2, 32, ty + 28], fill=(*accent, 255))
    S = 2
    lw, lh = 460, 44
    tw = int(f_num(23).getlength(title_en))
    sw = int(f_main(13).getlength(sub_txt)) + 16 if sub_txt else 0
    sx0 = 18 + tw + 14
    if sx0 + sw + 4 > lw:
        lw = sx0 + sw + 4
    tl = Image.new("RGBA", (lw * S, lh * S), (0, 0, 0, 0))
    td = ImageDraw.Draw(tl)
    td.text(
        (18 * S, 15 * S),
        title_en,
        font=f_num(23 * S),
        fill=WHITE,
        stroke_width=4 * S,
        stroke_fill=TITLE_STROKE,
        anchor="lm",
    )
    if sub_txt:
        td.rectangle(
            [sx0 * S, 4 * S, (sx0 + sw) * S, 26 * S],
            fill=(255, 255, 255, 224),
            outline=(*accent, 200),
            width=S,
        )
        td.text(
            ((sx0 + sw / 2) * S, 15 * S),
            sub_txt,
            font=f_main(13 * S),
            fill=(44, 62, 82, 255),
            anchor="mm",
        )
    canvas.alpha_composite(tl.resize((lw, lh), Image.Resampling.LANCZOS), (24, ty))


def draw_b50_page(
    *,
    player_card: Image.Image,
    total_rating: float,
    sub_left_line: str,
    b30_avg: float,
    b30_note: str,
    b30_hdr_sub: str,
    n20_avg: float,
    n20_note: str,
    n20_hdr_sub: str,
    b30_items: list[dict],
    n20_items: list[dict],
    service: "str | None" = SERVICE_LXNS,
    theme: str = DEFAULT_CHU_THEME,
) -> Image.Image:
    """整页 1400×1600 中二 b50 卡拼装（纯同步 PIL，素材从主题目录加载）。"""
    b50 = theme_img("b50.png", theme)
    sep = theme_img("separator.png", theme)
    cards_bg = {
        dk: theme_img(f"b50_score_{dk}.png", theme)
        for dk in ("basic", "advanced", "expert", "master", "ultima", "worlds_end")
    }

    # 1) 顶部左：玩家名片
    b50.alpha_composite(player_card, (24, 18))

    # 2) 顶部中：B30 / N20 Rating 面板 (y=22..202)
    b50 = draw_center_rating_panel(
        b50,
        (566, 22, 1076, 202),
        total_rating=total_rating,
        sub_left_line=sub_left_line,
        b30_avg=b30_avg,
        b30_note=b30_note,
        n20_avg=n20_avg,
        n20_note=n20_note,
    )

    # 3) 顶部右：中二节奏 2026 图标
    logo_raw = theme_img_optional("chunithm_cn_2026.png", theme) or theme_img_optional(
        "logo.png", theme
    )
    if logo_raw is not None:
        lbb = logo_raw.getbbox()
        if lbb:
            logo_raw = logo_raw.crop(lbb)
        logo_fit = logo_raw.copy()
        logo_fit.thumbnail((286, 192), Image.Resampling.LANCZOS)
        lx = 1090 + (286 - logo_fit.width) // 2
        ly = 22 + (180 - logo_fit.height) // 2
        b50.alpha_composite(logo_fit, (lx, ly))

    # 4) BEST 30 区
    draw_section_hdr(b50, sep, 222, "BEST 30", b30_hdr_sub, (132, 76, 206))
    for i, item in enumerate(b30_items[:30]):
        r, c = divmod(i, 5)
        card = render_score_card(cards_bg[item["diff_key"]], idx_num=i + 1, **item)
        b50.alpha_composite(card, (24 + c * 272, 278 + r * 114))

    # 5) NEW 20 区
    draw_section_hdr(b50, sep, 972, "NEW 20", n20_hdr_sub, (38, 168, 140))
    for i, item in enumerate(n20_items[:20]):
        r, c = divmod(i, 5)
        card = render_score_card(cards_bg[item["diff_key"]], idx_num=i + 1, **item)
        b50.alpha_composite(card, (24 + c * 272, 1028 + r * 114))

    # 6) 页脚署名（复用 C5 design.png，2× 超采样文字）
    des_im = theme_img_optional("design.png", theme)
    S = 2
    if des_im is not None:
        fw, fh, fy = 920, 68, 1506
        b50.alpha_composite(
            des_im.resize((fw, fh), Image.Resampling.LANCZOS), (240, fy)
        )
    else:
        fw, fh, fy = 920, 54, 1510
        b50 = draw_rect_frosted_panel(
            b50,
            (240, fy, 1160, fy + fh),
            fill_alpha=232,
            border_grad=True,
            shadow_alpha=36,
        )
    ft_layer = Image.new("RGBA", (fw * S, fh * S), (0, 0, 0, 0))
    ImageDraw.Draw(ft_layer).text(
        (fw / 2 * S, fh / 2 * S),
        chu_credit_text(service),
        font=f_main(16 * S),
        fill=TEXT_MINT,
        anchor="mm",
    )
    b50.alpha_composite(ft_layer.resize((fw, fh), Image.Resampling.LANCZOS), (240, fy))
    return b50


def draw_b50_flat_page(
    *,
    player_card: Image.Image,
    total_rating: float,
    sub_left_line: str,
    hdr_title: str,
    hdr_sub: str,
    rating_avg: float,
    rating_note: str,
    score_avg: float,
    score_note: str,
    items: list[dict],
    service: "str | None" = SERVICE_LXNS,
    theme: str = DEFAULT_CHU_THEME,
) -> Image.Image:
    """条件50 flat 满卡（§6.20 平铺形态）：复用 b50 母底与 6×5+4×5 网格，
    50 槽**连续排行 #1…#50**、**一段式区头**（不分 BEST/NEW 两区；10 行
    y=278+r*114 铺满原两区总跨度，末行收 1413、页脚位置不变）。

    中心面板左箱 = 所列成绩 RATING AVG、右箱 = SCORE AVG（寸/名刀等分数
    语境查询的直读口径）；头部 rating 位 = 所列成绩 rating 合计
    （``total_rating``），称号条由装配层传「条件 · 条数 · 合计」标注。
    """
    b50 = theme_img("b50.png", theme)
    sep = theme_img("separator.png", theme)
    cards_bg = {
        dk: theme_img(f"b50_score_{dk}.png", theme)
        for dk in ("basic", "advanced", "expert", "master", "ultima", "worlds_end")
    }

    # 1) 顶部左：玩家名片（称号条由装配层替换为条件口径串）
    b50.alpha_composite(player_card, (24, 18))

    # 2) 顶部中：合计 Rating 面板（左右箱换 RATING/SCORE AVG 语义，同像素）
    b50 = draw_center_rating_panel(
        b50,
        (566, 22, 1076, 202),
        total_rating=total_rating,
        sub_left_line=sub_left_line,
        b30_avg=rating_avg,
        b30_note=rating_note,
        n20_avg=score_avg,
        n20_note=score_note,
        b30_label="RATING AVG",
        n20_label="SCORE AVG",
        n20_val_fmt="{:,.0f}",
    )

    # 3) 顶部右：中二节奏 2026 图标
    logo_raw = theme_img_optional("chunithm_cn_2026.png", theme) or theme_img_optional(
        "logo.png", theme
    )
    if logo_raw is not None:
        lbb = logo_raw.getbbox()
        if lbb:
            logo_raw = logo_raw.crop(lbb)
        logo_fit = logo_raw.copy()
        logo_fit.thumbnail((286, 192), Image.Resampling.LANCZOS)
        lx = 1090 + (286 - logo_fit.width) // 2
        ly = 22 + (180 - logo_fit.height) // 2
        b50.alpha_composite(logo_fit, (lx, ly))

    # 4) 一段式区头 + 50 槽连续排行（#1…#50，10 行 × 5 列）
    draw_section_hdr(b50, sep, 222, hdr_title, hdr_sub, (38, 168, 140))
    for i, item in enumerate(items[:50]):
        r, c = divmod(i, 5)
        card = render_score_card(cards_bg[item["diff_key"]], idx_num=i + 1, **item)
        b50.alpha_composite(card, (24 + c * 272, 278 + r * 114))

    # 5) 页脚署名（与标准卡一致）
    des_im = theme_img_optional("design.png", theme)
    S = 2
    if des_im is not None:
        fw, fh, fy = 920, 68, 1506
        b50.alpha_composite(
            des_im.resize((fw, fh), Image.Resampling.LANCZOS), (240, fy)
        )
    else:
        fw, fh, fy = 920, 54, 1510
        b50 = draw_rect_frosted_panel(
            b50,
            (240, fy, 1160, fy + fh),
            fill_alpha=232,
            border_grad=True,
            shadow_alpha=36,
        )
    ft_layer = Image.new("RGBA", (fw * S, fh * S), (0, 0, 0, 0))
    ImageDraw.Draw(ft_layer).text(
        (fw / 2 * S, fh / 2 * S),
        chu_credit_text(service),
        font=f_main(16 * S),
        fill=TEXT_MINT,
        anchor="mm",
    )
    b50.alpha_composite(ft_layer.resize((fw, fh), Image.Resampling.LANCZOS), (240, fy))
    return b50


# ---------------------------------------------------------------------------
# 业务数据装配 + 异步入口（成绩 → 预热素材 → PNG 字节）
# ---------------------------------------------------------------------------


def _pool_stats(scores: "list[ChuScore]", cap: int) -> "tuple[float, str]":
    """分区均值与副标：满格显最高–最低区间，不满格按满分母折算均值并附实玩曲数。"""
    ratings = [float(s.rating or 0.0) for s in scores[:cap]]
    if not ratings:
        return 0.0, f"0/{cap}"
    avg = sum(ratings) / cap
    if len(ratings) < cap:
        played_avg = sum(ratings) / len(ratings)
        return avg, f"{len(ratings)}/{cap} · avg {played_avg:.2f}"
    return avg, f"{max(ratings):.2f} - {min(ratings):.2f}"


def _score_to_item(
    score: "ChuScore",
    catalog: "dict[int, ChuSongData]",
    theme: str,
) -> dict:
    diff_key = DIFF_INDEX_TO_KEY.get(score.level_index, "master")
    row = catalog.get(score.id)
    title = score.song_name or (row.title if row is not None else f"ID {score.id}")
    is_we = score.level_index == ChuDifficulty.WORLDS_END.value
    if is_we:
        # WE 行：宿主/条目 id 均可能（键双注册口径），kanji☆star 展示优先
        ds_str = score.level or "WE"
        if row is not None:
            we_chart = next(
                (c for c in row.charts if c.is_we and c.we_id in (score.id, row.id)),
                None,
            )
            if we_chart is not None:
                star = f"☆{we_chart.star}" if we_chart.star is not None else ""
                ds_str = f"WE {we_chart.we_kanji}{star}".strip()
    else:
        ds_str = score.level or "-"
    if row is not None and not is_we:
        try:
            diff_enum = ChuDifficulty(score.level_index)
        except ValueError:
            diff_enum = None
        if diff_enum is not None:
            chart = next(
                (c for c in row.charts if c.difficulty == diff_enum and not c.is_we),
                None,
            )
            if (const := adapt.const_of(chart)) is not None:
                ds_str = f"{const:.1f}"
    ra_str = f"{score.rating:.2f}" if score.rating is not None else ""
    rank = score.rank or rank_of_score(score.score)
    return {
        "diff_key": diff_key,
        "jacket": chu_assets.jacket_image(score.id, theme=theme),
        "song_id": str(score.id),
        "title": title,
        "score_str": f"{score.score:,}",
        "ds_str": ds_str,
        "ra_str": ra_str,
        "rank": rank,
        "fc": score.full_combo,
    }


async def _identity_card(
    player: "ChuPlayer | None",
    *,
    player_name: str,
    rating: float,
    qqid: "int | None",
    trophy_text: str,
    trophy_color: str,
    theme: str,
) -> Image.Image:
    """C8 玩家名片装配单源（b50 与条件50 共用）：并发预热装备角色/名牌 +
    QQ 头像回退链（spec §2.1：落雪装备角色 → QQ 头像 → 官方默认小企鹅）。

    ``trophy_text``/``trophy_color``：b50 传数据源称号；条件50 传条件口径串
    强制覆盖（称号条防误读口径，对齐舞萌 2026-10-01 QoL）。
    """
    tasks: list = []
    char_id = player.character.id if (player and player.character) else None
    plate_id = player.name_plate.id if (player and player.name_plate) else None
    if char_id is not None:
        tasks.append(chu_assets.ensure_collection("character", char_id))
    if plate_id is not None:
        tasks.append(chu_assets.ensure_collection("plate", plate_id))
    if tasks:
        await asyncio.gather(*tasks)

    char_img: Image.Image | None = (
        chu_assets.collection_image("character", char_id)
        if char_id is not None
        else None
    )
    if char_img is None and qqid is not None:
        char_img = await chu_assets.fetch_qq_avatar(qqid)
    if char_img is None:
        char_img = chu_assets.default_character_image(theme)
    plate_img: Image.Image | None = (
        chu_assets.collection_image("plate", plate_id) if plate_id is not None else None
    )
    return build_player_card(
        level=player.level if player else 0,
        player_name=player_name,
        rating=rating,
        trophy_text=trophy_text,
        trophy_color=trophy_color,
        plate_img=plate_img,
        character_img=char_img,
        class_base=player.class_emblem.base if player else 0,
        class_medal=player.class_emblem.medal if player else 0,
        target_w=528,
        theme=theme,
    )


async def chu_b50_bytes(
    result: "ChuB50Result",
    *,
    catalog: "dict[int, ChuSongData] | None" = None,
    service: str = "lxns",
    theme: str = DEFAULT_CHU_THEME,
) -> bytes:
    """中二 b50 卡异步渲染入口：并发预热曲绘/收藏品/QQ 头像 → 拼装 → PNG 字节。"""
    cat = catalog or {}
    b30_scores = result.bests.bests[:30]
    n20_scores = result.bests.new_bests[:20]

    # 1. 并发预热曲绘 + 玩家名片（收藏品/头像回退在 _identity_card 单源）
    jacket_targets = [
        (s.id, cat[s.id].image if s.id in cat else None)
        for s in (*b30_scores, *n20_scores)
    ]
    player = result.player
    await asyncio.gather(chu_assets.ensure_jackets(jacket_targets))
    b30_avg, b30_note = _pool_stats(b30_scores, 30)
    n20_avg, n20_note = _pool_stats(n20_scores, 20)
    if player is not None and player.over_power > 0:
        sub_left = f"OP {player.over_power:.2f} ({player.over_power_progress:.2f}%)"
    else:
        sub_left = f"B30 {b30_avg:.2f}  ·  N20 {n20_avg:.2f}"

    trophy_text = (
        player.trophy.name
        if (player and player.trophy and player.trophy.name)
        else "CHUNITHM"
    )
    trophy_color = (
        (player.trophy.color or "normal") if (player and player.trophy) else "normal"
    )
    player_card = await _identity_card(
        player,
        player_name=result.player_name,
        rating=result.rating,
        qqid=result.qqid,
        trophy_text=trophy_text,
        trophy_color=trophy_color,
        theme=theme,
    )

    b30_items = [_score_to_item(s, cat, theme) for s in b30_scores]
    n20_items = [_score_to_item(s, cat, theme) for s in n20_scores]
    svc_label = SERVICE_DISPLAY.get(service, service)
    img = draw_b50_page(
        player_card=player_card,
        total_rating=result.rating,
        sub_left_line=sub_left,
        b30_avg=b30_avg,
        b30_note=b30_note,
        b30_hdr_sub=f"AVG {b30_avg:.2f}  /  Top {len(b30_items)} Charts",
        n20_avg=n20_avg,
        n20_note=n20_note,
        n20_hdr_sub=f"AVG {n20_avg:.2f}  /  New {len(n20_items)} Charts",
        b30_items=b30_items,
        n20_items=n20_items,
        service=svc_label,
        theme=theme,
    )
    return image_to_bytes(img.convert("RGB"))


async def chu_combo_bytes(
    result: "ChuComboResult",
    *,
    player: "ChuPlayer | None" = None,
    player_name: str = "PLAYER",
    qqid: "int | None" = None,
    catalog: "dict[int, ChuSongData] | None" = None,
    service: str = "lxns",
    theme: str = DEFAULT_CHU_THEME,
) -> bytes:
    """中二条件50卡异步渲染入口（§6.26）：拆分版式沿用 30/20 标准卡、
    flat 平铺版式 50 槽连续排行；称号条恒传「条件 · 条数 · 合计 Rating」
    口径串（强制覆盖数据源称号防误读），头部 rating 位 = 所列成绩合计。"""
    cat = catalog or {}
    scores = result.scores

    jacket_targets = [(s.id, cat[s.id].image if s.id in cat else None) for s in scores]
    await asyncio.gather(chu_assets.ensure_jackets(jacket_targets))

    # 称号条条件口径强制覆盖（颜色沿用数据源称号档）
    trophy_color = (
        (player.trophy.color or "normal") if (player and player.trophy) else "normal"
    )
    label = (
        f"{result.title} · {len(result.scores)} 条 · 合计 Rating "
        f"{result.total_rating:.2f}"
    )
    player_card = await _identity_card(
        player,
        player_name=player_name,
        rating=result.total_rating,
        qqid=qqid,
        trophy_text=label,
        trophy_color=trophy_color,
        theme=theme,
    )

    svc_label = SERVICE_DISPLAY.get(service, service)
    if result.flat:
        ratings = [float(s.rating or 0.0) for s in result.old_scores]
        raw_scores = [s.score for s in result.old_scores]
        rating_avg = sum(ratings) / len(ratings) if ratings else 0.0
        score_avg = sum(raw_scores) / len(raw_scores) if raw_scores else 0.0
        rating_note = f"{len(ratings)} Charts"
        score_note = f"{len(result.old_scores)} Charts"
        img = draw_b50_flat_page(
            player_card=player_card,
            total_rating=result.total_rating,
            sub_left_line=f"{result.title} · flat",
            hdr_title="RANKING 50",
            hdr_sub=f"{result.title}  /  Top {len(result.old_scores)} Charts",
            rating_avg=rating_avg,
            rating_note=rating_note,
            score_avg=score_avg,
            score_note=score_note,
            items=[_score_to_item(s, cat, theme) for s in result.old_scores],
            service=svc_label,
            theme=theme,
        )
    else:
        old_ratings = [float(s.rating or 0.0) for s in result.old_scores]
        new_ratings = [float(s.rating or 0.0) for s in result.new_scores]
        b30_avg = sum(old_ratings) / len(old_ratings) if old_ratings else 0.0
        n20_avg = sum(new_ratings) / len(new_ratings) if new_ratings else 0.0
        b30_note = f"{len(old_ratings)} Charts"
        n20_note = f"{len(new_ratings)} Charts"
        img = draw_b50_page(
            player_card=player_card,
            total_rating=result.total_rating,
            sub_left_line=f"{result.title} · 30+20",
            b30_avg=b30_avg,
            b30_note=b30_note,
            b30_hdr_sub=f"AVG {b30_avg:.2f}  /  Top {len(result.old_scores)} Charts",
            n20_avg=n20_avg,
            n20_note=n20_note,
            n20_hdr_sub=f"AVG {n20_avg:.2f}  /  New {len(result.new_scores)} Charts",
            b30_items=[_score_to_item(s, cat, theme) for s in result.old_scores],
            n20_items=[_score_to_item(s, cat, theme) for s in result.new_scores],
            service=svc_label,
            theme=theme,
        )
    return image_to_bytes(img.convert("RGB"))


__all__ = [
    "build_player_card",
    "chu_b50_bytes",
    "chu_combo_bytes",
    "draw_b50_flat_page",
    "draw_b50_page",
    "kit",
    "rating_tier_spec",
    "render_score_card",
]
