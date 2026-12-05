"""谱面详情卡渲染（C4 定稿版式：1200×1300 固定画幅，查歌单曲命中出口）。

版式与槽位自 mint 精调定稿（spec §2 C4 + tune_c4 系列）像素级移植：
顶卡（曲绘 + 曲名/曲师/BPM/ID/分类标 + 版本 Logo + 企鹅立绘）、中卡
（官方 5 色音符物量表：谱师/TOTAL/TAP/HOLD/SLIDE/AIR/FLICK × 5 难度）、
底卡（EXP/MAS/ULT 的分段 Rating + `aA+bJ` 容错 + AJC OP 理论值）。

数据入参 :func:`render_chart_info` 是**适配层拼好的 dict**（:mod:`.adapt`
单源），渲染函数不触库、不触网（曲绘/版本 Logo 以 PIL Image 注入）。
"""

import math

from PIL import Image, ImageDraw

from . import kit
from .kit import (
    WHITE,
    DARK_TEXT,
    DIFF_LIST,
    GRAY_TEXT,
    TEXT_MINT,
    NOTE_COLORS,
    f_num,
    f_main,
    f_title,
    theme_img,
    truncate_px,
    draw_ss_text,
    linear_grad_h,
    chu_credit_text,
    draw_panel_outer_border,
    draw_rect_frosted_panel,
    build_mint_base_1200x1300,
)

# ---------------------------------------------------------------------------
# 基础件
# ---------------------------------------------------------------------------


def chu_rating_table(ds: float) -> "dict[str, float]":
    """中二 VERSE / X-VERSE-X 单曲各分数段 Rating + 理论值 OP。"""
    return {
        "SSSp": ds + 2.15,
        "SSS": ds + 2.00,
        "SSp": ds + 1.50,
        "SS": ds + 1.00,
        "Sp": ds + 0.60,
        "S": ds + 0.00,
        "OP": (ds + 3.00) * 5.0,
    }


def paste_mascot_badge(
    im: Image.Image,
    cx: int,
    cy: int,
    size: int = 44,
    *,
    theme: str = kit.DEFAULT_CHU_THEME,
) -> None:
    """表格表头左上角贴薄荷围兜小企鹅（呼应舞萌 chart_info 左上吉祥物）。"""
    m = theme_img("chara_right.png", theme)
    m.thumbnail((size, size), Image.Resampling.LANCZOS)
    im.alpha_composite(m, (cx - m.width // 2, cy - m.height // 2))


def make_metronome_icon(size: int = 38) -> Image.Image:
    """4× 超采样纯几何节拍器 BPM 图标（薄荷全直角风格）。"""
    S = 4
    sz = size * S
    im = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
    im.alpha_composite(linear_grad_h(sz, sz, (48, 192, 168), (88, 158, 228)), (0, 0))
    d = ImageDraw.Draw(im)
    d.rectangle([S, S, sz - S - 1, sz - S - 1], outline=(255, 255, 255, 110), width=S)

    cx = sz / 2
    top_y = sz * 0.17
    bot_y = sz * 0.83
    tw = sz * 0.18
    bw = sz * 0.34
    d.polygon(
        [(cx - tw, top_y), (cx + tw, top_y), (cx + bw, bot_y), (cx - bw, bot_y)],
        fill=(255, 255, 255, 250),
    )
    in_top = sz * 0.27
    in_bot = sz * 0.68
    in_tw = sz * 0.10
    in_bw = sz * 0.21
    d.polygon(
        [
            (cx - in_tw, in_top),
            (cx + in_tw, in_top),
            (cx + in_bw, in_bot),
            (cx - in_bw, in_bot),
        ],
        fill=(64, 174, 198, 255),
    )
    d.line(
        [(cx, in_top + 2 * S), (cx, in_bot - 2 * S)],
        fill=(255, 255, 255, 160),
        width=max(2, S // 2),
    )
    px0, py0 = cx, sz * 0.72
    px1, py1 = cx + sz * 0.25, sz * 0.22
    d.line([(px0, py0), (px1, py1)], fill=(255, 255, 255, 255), width=int(2.6 * S))
    wx = px0 + (px1 - px0) * 0.60
    wy = py0 + (py1 - py0) * 0.60
    r = 3.2 * S
    d.polygon(
        [(wx, wy - r), (wx + r, wy), (wx, wy + r), (wx - r, wy)],
        fill=(255, 255, 255, 255),
    )
    d.rectangle(
        [cx - bw - 1.5 * S, bot_y - 2 * S, cx + bw + 1.5 * S, bot_y + 1.5 * S],
        fill=(255, 255, 255, 255),
    )
    return im.resize((size, size), Image.Resampling.LANCZOS)


def format_chu_tolerance(total_notes: int, max_loss: float) -> str:
    """按中二精确换算（1 ATTACK = 51 JUSTICE）算单档容错 `aA+bJ`（不足 1A 仅 `bJ`）。"""
    if total_notes <= 0:
        return "-"
    j_loss = 10000.0 / total_notes
    max_j = math.floor(max_loss / j_loss + 1e-9)
    a_cnt, j_rem = divmod(max_j, 51)
    if a_cnt == 0:
        return f"{j_rem}J"
    if j_rem == 0:
        return f"{a_cnt}A"
    return f"{a_cnt}A+{j_rem}J"


def draw_diff_cell_v2(
    im: Image.Image,
    x0: int,
    y0: int,
    w: int,
    h: int,
    dk: str,
    dlabel: str,
    lv_str: "str | None" = None,
) -> None:
    """左侧难度直角色块（中表 16px+21px；底表 19px）。"""
    d = ImageDraw.Draw(im)
    for key, label, rgb in DIFF_LIST:
        if key == dk:
            break
    if dk == "ultima":
        d.rectangle([x0, y0, x0 + w - 1, y0 + h - 1], fill=(34, 30, 48, 248))
        d.rectangle([x0, y0, x0 + 7, y0 + h - 1], fill=(238, 52, 98, 255))
        d.polygon(
            [
                (x0 + w - 26, y0 + h - 1),
                (x0 + w - 14, y0 + h - 1),
                (x0 + w - 1, y0 + h - 14),
                (x0 + w - 1, y0 + h - 26),
            ],
            fill=(238, 52, 98, 125),
        )
    else:
        im.alpha_composite(linear_grad_h(w, h, *kit.DIFF_SPECS[dk]["grad"]), (x0, y0))
    sh = kit.DIFF_SPECS[dk]["shadow"]
    if lv_str:
        draw_ss_text(
            im,
            (x0 + w / 2, y0 + h * 0.30),
            dlabel,
            f_num,
            16,
            WHITE,
            anchor="mm",
            shadow_fill=sh,
        )
        draw_ss_text(
            im,
            (x0 + w / 2, y0 + h * 0.68),
            lv_str,
            f_num,
            21,
            WHITE,
            anchor="mm",
            shadow_fill=sh,
        )
    else:
        draw_ss_text(
            im,
            (x0 + w / 2, y0 + h / 2),
            dlabel,
            f_num,
            19,
            WHITE,
            anchor="mm",
            shadow_fill=sh,
        )


def fit_chu_version_logo(
    img: Image.Image,
    box: "tuple[int, int]" = (182, 86),
    *,
    min_h: int = 64,
    min_w: int = 132,
) -> Image.Image:
    """1:1 移植舞萌 nb_chart.fit_version_logo 双下限等比缩放（版本 Logo 视觉等大）。"""
    if bb := kit.threshold_bbox(img, 16):
        img = img.crop(bb)
    scale = max(min_h / max(1, img.height), min_w / max(1, img.width))
    scale = min(scale, box[0] / max(1, img.width), box[1] / max(1, img.height))
    return img.resize(
        (max(1, round(img.width * scale)), max(1, round(img.height * scale))),
        Image.Resampling.LANCZOS,
    )


# ---------------------------------------------------------------------------
# 顶卡与整卡
# ---------------------------------------------------------------------------


def draw_top_card_v3(
    im: Image.Image,
    song: dict,
    *,
    theme: str = kit.DEFAULT_CHU_THEME,
    title: str = "譜面詳情",
) -> Image.Image:
    """顶卡：对齐舞萌 chart_info 布局 + 动态版本 Logo 贴于右下槽位。

    ``title``：大标题文案（谱面详情/成绩详情共用版式，槽位零变化）。
    """
    logo = theme_img("chunithm_cn_2026.png", theme)
    lbb = kit.threshold_bbox(logo, 16)
    if lbb:
        logo = logo.crop(lbb)
    logo.thumbnail((230, 138), Image.Resampling.LANCZOS)
    im.alpha_composite(logo, (44, 10 + (138 - logo.height) // 2))

    draw_ss_text(
        im,
        (600, 80),
        title,
        f_title,
        48,
        WHITE,
        anchor="mm",
        stroke_width=5,
        stroke_fill=kit.TITLE_STROKE,
    )

    top_box = (50, 158, 1150, 442)
    im = draw_rect_frosted_panel(
        im, top_box, fill_alpha=236, border_grad=False, top_bar=True, shadow_alpha=44
    )

    # 曲绘框
    fx0, fy0 = 74, 178
    im.alpha_composite(
        linear_grad_h(244, 244, (92, 232, 198), (118, 200, 248), (188, 146, 246)),
        (fx0, fy0),
    )
    d = ImageDraw.Draw(im)
    d.rectangle([fx0 + 4, fy0 + 4, fx0 + 239, fy0 + 239], fill=(255, 255, 255, 255))
    im.alpha_composite(
        song["jacket"].resize((230, 230), Image.Resampling.LANCZOS), (fx0 + 7, fy0 + 7)
    )

    # 右侧曲目元信息：曲名/曲师 -> BPM -> ID + 分类标 + 右下版本 Logo
    tx0, tx1 = 348, 946
    title_show = truncate_px(song["title"], f_main(28), tx1 - tx0)
    draw_ss_text(im, (tx0, 204), title_show, f_main, 28, DARK_TEXT, anchor="lm")

    im.alpha_composite(
        linear_grad_h(tx1 - tx0, 3, (52, 198, 172), (112, 186, 246), (180, 138, 244)),
        (tx0, 234),
    )

    art_show = truncate_px(song["artist"], f_main(17), tx1 - tx0)
    draw_ss_text(im, (tx0, 260), art_show, f_main, 17, GRAY_TEXT, anchor="lm")

    metro = make_metronome_icon(38)
    im.alpha_composite(metro, (tx0, 324 - metro.height // 2))
    draw_ss_text(
        im, (tx0 + 50, 324), f"BPM {song['bpm']}", f_num, 23, TEXT_MINT, anchor="lm"
    )

    draw_ss_text(im, (tx0, 396), f"ID {song['id']}", f_num, 21, DARK_TEXT, anchor="lm")

    d = ImageDraw.Draw(im)
    genre_txt = song["genre"]
    gw = int(f_title(17).getlength(genre_txt)) + 24
    gx0 = tx0 + 162
    d.rectangle(
        [gx0, 381, gx0 + gw, 411],
        fill=(234, 249, 246, 250),
        outline=(92, 200, 184, 220),
        width=2,
    )
    draw_ss_text(
        im, (gx0 + gw / 2, 396), genre_txt, f_title, 16, TEXT_MINT, anchor="mm"
    )

    # 版本 Logo（动态等比缩放；适配层保证非 None，缺图形态由适配层给占位）
    vl = fit_chu_version_logo(song["ver_logo"], (182, 86), min_h=64, min_w=132)
    vl_box_x, vl_box_y, vl_box_w, vl_box_h = 758, 342, 182, 86
    im.alpha_composite(
        vl,
        (vl_box_x + (vl_box_w - vl.width) // 2, vl_box_y + (vl_box_h - vl.height) // 2),
    )

    im = draw_panel_outer_border(im, top_box)

    peng = theme_img("chara_left.png", theme)
    peng.thumbnail((182, 252), Image.Resampling.LANCZOS)
    im.alpha_composite(peng, (972, 134))

    draw_ss_text(
        im,
        (600, 1262),
        chu_credit_text(None),
        f_main,
        17,
        TEXT_MINT,
        anchor="mm",
        stroke_width=2.5,
        stroke_fill=WHITE,
    )
    return im


def build_chart_info_v3(
    song: dict, *, theme: str = kit.DEFAULT_CHU_THEME
) -> Image.Image:
    """谱面详情卡 v3 定稿版式（顶卡 + 5 色音符物量中卡 + Ra/容错底卡）。"""
    im = build_mint_base_1200x1300(theme)
    im = draw_top_card_v3(im, song, theme=theme)

    left_w = 166

    # === 中卡：官方 5 色音符物量表（内窗 1096×416 = 表头 51 + 5 行×73） ===
    mid_box = (50, 468, 1150, 888)
    im = draw_rect_frosted_panel(
        im, mid_box, fill_alpha=240, border_grad=False, top_bar=False, shadow_alpha=44
    )
    in_x0, in_y0, in_x1, _in_y1 = 52, 470, 1148, 886
    hdr_h = 51
    d = ImageDraw.Draw(im)
    d.rectangle([in_x0, in_y0, in_x1 - 1, in_y0 + hdr_h - 1], fill=(242, 250, 252, 250))
    d.line(
        [(in_x0, in_y0 + hdr_h), (in_x1 - 1, in_y0 + hdr_h)],
        fill=(186, 224, 226, 255),
        width=2,
    )
    paste_mascot_badge(
        im, in_x0 + (left_w - 2) // 2, in_y0 + hdr_h // 2, 42, theme=theme
    )

    cols_b = [
        ("譜師", 216, 434, (74, 152, 206)),
        ("TOTAL", 434, 554, (42, 168, 146)),
        ("TAP", 554, 672, NOTE_COLORS["TAP"]),
        ("HOLD", 672, 790, NOTE_COLORS["HOLD"]),
        ("SLIDE", 790, 908, NOTE_COLORS["SLIDE"]),
        ("AIR", 908, 1026, NOTE_COLORS["AIR"]),
        ("FLICK", 1026, in_x1, NOTE_COLORS["FLICK"]),
    ]
    for txt, x0, x1, col in cols_b:
        d = ImageDraw.Draw(im)
        d.rectangle([x0, in_y0, x1 - 1, in_y0 + 4], fill=(*col, 255))
        d.line(
            [(x0, in_y0 + 5), (x0, in_y0 + hdr_h - 1)],
            fill=(214, 234, 236, 200),
            width=1,
        )
        f_fn = f_title if not txt.isascii() else f_num
        kit._paste_ink_centered(
            im, ((x0 + x1) / 2, in_y0 + 5 + (hdr_h - 5) / 2), txt, f_fn, 17, (*col, 255)
        )

    row_h = 73
    for i, (dk, dlabel, _rgb) in enumerate(DIFF_LIST):
        ry = in_y0 + hdr_h + i * row_h
        d = ImageDraw.Draw(im)
        if i % 2 == 1:
            d.rectangle(
                [50 + left_w, ry, in_x1 - 1, ry + row_h - 1], fill=(238, 250, 249, 190)
            )
        if i > 0:
            d.line(
                [(50 + left_w, ry), (in_x1 - 1, ry)], fill=(212, 236, 234, 210), width=1
            )
        ch = song["diffs"][i]
        draw_diff_cell_v2(
            im, in_x0, ry, left_w - 2, row_h, dk, dlabel, ch.get("lv_str")
        )

        charter = truncate_px(ch.get("charter") or "-", f_main(16), 200)
        kit._paste_ink_centered(
            im, (325, ry + row_h / 2), charter, f_main, 16, DARK_TEXT
        )

        ns = ch.get("notes")
        vals = [
            ns.get(k) if ns else None
            for k in ("total", "tap", "hold", "slide", "air", "flick")
        ]
        for ci, (_t, x0, x1, col) in enumerate(cols_b[1:]):
            v = vals[ci]
            txt = "-" if v is None else str(v)
            tc = (
                (*col, 255)
                if (ci == 0 and v is not None)
                else ((138, 152, 168, 255) if v == 0 else DARK_TEXT)
            )
            kit._paste_ink_centered(
                im, ((x0 + x1) / 2, ry + row_h / 2), txt, f_num, 20, tc
            )

    im = draw_panel_outer_border(im, mid_box)

    # === 底卡：融合 Ra + 容错表（内窗 1096×310 = 表头 48 + 3 行×76 + 说明条 34） ===
    bot_box = (50, 914, 1150, 1228)
    im = draw_rect_frosted_panel(
        im, bot_box, fill_alpha=240, border_grad=False, top_bar=False, shadow_alpha=44
    )
    bx0, by0, bx1, by1 = 52, 916, 1148, 1226
    bh_h = 48
    d = ImageDraw.Draw(im)
    d.rectangle([bx0, by0, bx1 - 1, by0 + bh_h - 1], fill=(242, 250, 252, 250))
    d.line(
        [(bx0, by0 + bh_h), (bx1 - 1, by0 + bh_h)], fill=(186, 224, 226, 255), width=2
    )
    kit._paste_ink_centered(
        im,
        (bx0 + (left_w - 2) / 2, by0 + bh_h / 2),
        "Ra / 容錯",
        f_title,
        16,
        TEXT_MINT,
    )

    bot_cols = [
        ("SSS+", 216, 349, (152, 96, 232)),
        ("SSS", 349, 482, (98, 134, 236)),
        ("SS+", 482, 615, (238, 152, 40)),
        ("SS", 615, 748, (236, 122, 66)),
        ("S+", 748, 881, (66, 158, 226)),
        ("S", 881, 1014, (52, 178, 156)),
        ("AJC OP", 1014, bx1, (226, 76, 118)),
    ]
    for m_l, x0, x1, col in bot_cols:
        d = ImageDraw.Draw(im)
        d.rectangle([x0, by0, x1 - 1, by0 + 4], fill=(*col, 255))
        d.line(
            [(x0, by0 + 5), (x0, by0 + bh_h - 1)], fill=(214, 234, 236, 200), width=1
        )
        kit._paste_ink_centered(
            im, ((x0 + x1) / 2, by0 + 5 + (bh_h - 5) / 2), m_l, f_num, 16, (*col, 255)
        )

    r_bh = 76
    tier_specs = [
        ("SSSp", 1000.0),
        ("SSS", 2500.0),
        ("SSp", 5000.0),
        ("SS", 10000.0),
        ("Sp", 20000.0),
        ("S", 35000.0),
    ]
    for bi, idx in enumerate([2, 3, 4]):  # EXPERT / MASTER / ULTIMA
        dk, dlabel, _rgb = DIFF_LIST[idx]
        ch = song["diffs"][idx]
        ry = by0 + bh_h + bi * r_bh
        row_cy = ry + r_bh / 2.0
        d = ImageDraw.Draw(im)
        if bi % 2 == 1:
            d.rectangle(
                [50 + left_w, ry, bx1 - 1, ry + r_bh - 1], fill=(238, 250, 249, 190)
            )
        if bi > 0:
            d.line(
                [(50 + left_w, ry), (bx1 - 1, ry)], fill=(212, 236, 234, 210), width=1
            )
        draw_diff_cell_v2(im, bx0, ry, left_w - 2, r_bh, dk, dlabel)

        if not ch.get("has_chart", True) or ch.get("const") is None:
            # 无该谱面（老曲无 ULTIMA 等）或定数未公布且无标级下限可推
            # （异常数据防御）：画难度块后占位收行（参照物 = 难度块右侧
            # 内容区，与 Ra/容错数字列同域）
            label = "没有该谱面" if not ch.get("has_chart", True) else "定数未公布"
            draw_ss_text(
                im,
                ((bx0 + left_w + bx1) / 2, row_cy),
                label,
                f_title,
                22,
                (152, 166, 182, 255),
                anchor="mm",
            )
            continue

        # 物量缺失（JP-only 曲 otoge 谱面 notes 为空，2026-12-04 线上实测
        # TypeError）：容错无法计算（依赖 TOTAL）→ 该列取 0 走 "-"；Ra 表与
        # AJC OP 只依赖定数，照常渲染
        tot = (ch.get("notes") or {}).get("total") or 0
        rt = chu_rating_table(float(ch["const"]))
        # 个人增益角标（Q72，2026-12-05 用户方案）：已游玩且未达 SSS+ 的行，
        # 在 SSS+ 列（推分目标列）Ra 数值的右上角做薄荷上标 `+x.xx`（增益
        # 语义与推分宽卡新值同色）——x 随数值实际宽度紧跟其后（超列宽时右
        # 对齐收口），y 取数值顶部的上标位；整元素严格在行内，不触表头顶带、
        # 不碰容错小字行。未绑定/未游玩/已 MAX 无角标，版式零变化。
        _gain = (song.get("score_gains") or {}).get(dk.lower())
        if _gain is not None:
            _ss_cx = (bot_cols[0][1] + bot_cols[0][2]) / 2
            _badge = f"+{_gain:.2f}"
            _bx = _ss_cx + f_num(19).getlength(f"{rt['SSSp']:.2f}") / 2 + 3
            _bw = f_num(12).getlength(_badge)
            _gx1 = bot_cols[0][2]
            if _bx + _bw > _gx1 - 3:  # 稳妥收口：不越列右缘
                _bx = _gx1 - 3 - _bw
            draw_ss_text(
                im, (_bx, row_cy - 16), _badge, f_num, 12, TEXT_MINT, anchor="ls"
            )

        for ci, (tkey, max_loss) in enumerate(tier_specs):
            x0, x1, col = bot_cols[ci][1], bot_cols[ci][2], bot_cols[ci][3]
            cx = (x0 + x1) / 2.0
            ra_col = (*col, 255) if ci == 0 else DARK_TEXT
            tol_s = format_chu_tolerance(tot, max_loss)
            kit._paste_ink_centered(
                im, (cx, row_cy - 7.0), f"{rt[tkey]:.2f}", f_num, 19, ra_col
            )
            kit._paste_ink_centered(
                im, (cx, row_cy + 13.0), tol_s, f_main, 12, GRAY_TEXT
            )

        # 第 7 列 AJC OP：干净单值，墨迹严格居中于列中心与行正中
        x0, x1, col = bot_cols[6][1], bot_cols[6][2], bot_cols[6][3]
        kit._paste_ink_centered(
            im, ((x0 + x1) / 2.0, row_cy), f"{rt['OP']:.2f}", f_num, 20, (*col, 255)
        )

    # 底部固定换算说明条（完全落在外框内侧）
    note_y = by0 + bh_h + 3 * r_bh
    d = ImageDraw.Draw(im)
    d.rectangle([bx0, note_y, bx1 - 1, by1 - 1], fill=(234, 248, 246, 245))
    d.line([(bx0, note_y), (bx1 - 1, note_y)], fill=(186, 224, 226, 255), width=1)
    note_str = (
        "固定判定换算：1 ATTACK (绿) = 51 JUSTICE (小J)   ·   1 MISS = 101 JUSTICE"
        "   ·   容错以「a绿 + b小J」表示（不足 1 绿仅显 J）"
    )
    if song.get("score_gains"):
        note_str += "   ·   SSS+ 右上角 +x.xx = 推到 SSS+（1,009,000）的 Ra 增益"
    kit._paste_ink_centered(
        im,
        (600, note_y + (by1 - note_y) / 2.0),
        note_str,
        f_title,
        13,
        (56, 108, 122, 255),
    )
    im = draw_panel_outer_border(im, bot_box)
    return im


def render_chart_info(song: dict, *, theme: str = kit.DEFAULT_CHU_THEME) -> Image.Image:
    """谱面详情卡出口（:func:`build_chart_info_v3` 的稳定命名）。"""
    return build_chart_info_v3(song, theme=theme)


__all__ = [
    "build_chart_info_v3",
    "chu_rating_table",
    "fit_chu_version_logo",
    "render_chart_info",
]
