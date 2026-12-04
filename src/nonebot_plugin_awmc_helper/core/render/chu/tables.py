"""表格族渲染（C3 图片对接，mint 主题动态延展底）：定数表染色 / 完成表 /
版本进度 / 成绩列表 / 推分推荐。

版式对标 ``song_list.draw_song_list`` 的动态高度骨架（``generate_mint_dynamic_bg``
任意高度不拉伸 + 标题描边 + 页脚署名）与 ``chart_info``/``score_info`` 的
磨砂面板表格语法（彩色顶条表头 + 斑马纹行 + 墨迹居中文字）；评级/连击徽章
复用 ``b50`` 官方精灵。渲染纯同步 PIL，数据为调用方拼好的行 dict（素材
缺失抛 FileNotFoundError——调用方按文本降级链处理）。
"""

from typing import TYPE_CHECKING

from PIL import Image, ImageDraw

from . import kit
from . import assets as chu_assets
from .b50 import _ui_sprite, _lamp_badge, _rank_badge
from .kit import (
    WHITE,
    DARK_TEXT,
    GRAY_TEXT,
    TEXT_MINT,
    f_num,
    f_main,
    f_title,
    theme_img,
    truncate_px,
    draw_ss_text,
    linear_grad_h,
    chu_credit_text,
    theme_img_optional,
    _paste_ink_centered,
    draw_rect_frosted_panel,
    generate_mint_dynamic_bg,
)

if TYPE_CHECKING:
    from ...games.chunithm.enums import ChuRankType, ChuFullComboType

PAGE_W = 1200
"""画幅宽（song_list 同款；高度随行数延展）。"""

_PANEL = (50, 0, 1150)
"""磨砂面板左右缘（x0, x1 固定，y 由调用方按行数计算）。"""

_IN_X0, _IN_X1 = 52, 1148
"""面板内窗（score_info 同口径）。"""

_HDR_H = 48
"""表头行高（chart_info 中卡同款：彩色顶条 + 列名）。"""

_TITLE_Y = 70
_CHROME_TOP = 150
"""标题带（动态底 chara/Logo + 大标题）到面板上缘的跨度。"""

_CHROME_BOTTOM = 130
"""面板下缘到画布底的跨度（页码 + 署名）。"""

_ACCENT = (38, 168, 140)
"""表格族默认强调色（NEW 20 区 mint）。"""

_GRID_W = 1400
"""封面网格画幅宽（b50 同宽，C2 v3 实战 demo 契约）。"""

_GRID_STEP_X = 97
_GRID_STEP_Y = 96
"""格距（demo `190 + col * 97` / `gy + gi * 96`：85 框体间 11/10px 呼吸缝）。"""

_COVER_IN = 4
"""曲绘溢流压边起点（C2：77×77 @ (4,4)，内窗 [5..79] 0px 漏缝）。"""

_COVER_SIZE = 77

_COLS = 12
_START_X = 190
_LABEL_CX = 111
"""节标签中心 x（demo 标签区 46..176，与该节首行上下居中）。"""

_GROUP_GAP = 30
_MAX_ROWS = 40
"""条件化封面表单页行数上限（组不拆、凑满即分页，单组超限独占一页）。"""

_BAR_POS = (230, 136)
"""完成表统计栏贴位（940×146 于 1400 画幅居中，demo (230,136)）。"""

_SEP_Y = 294
_PANEL_X = (34, 1366)
_FOOTER_PANEL = (240, -58, 1160, -16)
"""页脚署名磨砂条（demo (240,1284,1160,1326) 的相对底边形态）。"""

# --- 版本制覇表页头（定稿场景②，tune_c2_borders_v3.py 逐行同构）-----------
# demo 面板上缘 594 → 本页 136（对齐①系标题墨迹上沿）；以下纵距均为相对
# 面板上缘的定稿 delta：Logo +16 / 牌 +20 / 条件行 +84 / 进度格 +22 /
# 栏内分隔线 +118 / 网格首行 +134（demo 分隔线→行 +16）。
_CONQUEST_PANEL_TOP = 136

_CONQUEST_LOGO_POS = (58, 16)
_CONQUEST_LOGO_BOX = (156, 98)
"""版本 Logo（demo thumbnail((156, 98)) 贴 (58, 610)=面板+16）。"""

_CONQUEST_PLATE_BOX = (490, 58)
_CONQUEST_PLATE_POS = (228, 20)
"""官方制霸牌 608×72 → 定稿缩放 490×58，贴 (228, 614)=面板+20。"""

_CONQUEST_COND_POS = (232, 84)
"""条件行 500×26（f_title 12.5 GRAY_TEXT，demo (232, 678)=面板+84）。"""

_CONQUEST_PROG_POS_X = 744
_CONQUEST_PROG_POS_Y = 22
_CONQUEST_PROG_STEP = 148
_CONQUEST_PROG_BOX = (138, 76)
_CONQUEST_PROG_BAND_H = 22
_CONQUEST_PROG_COLORS = {
    "basic": (46, 188, 138),
    "advanced": (242, 154, 46),
    "expert": (232, 86, 105),
    "master": (151, 86, 219),
}
"""四难度进度格（demo `px0 = 744 + pi * 148`，138×76，头带 22px；配色
BASIC 绿 / ADVANCED 橙 / EXPERT 红 / MASTER 紫——定稿逐项同值）。"""

_CONQUEST_SEP_Y = 118
"""栏内分隔线（demo `d2.line([(56,712),(1344,712)])` = 面板+118，2px 薄荷）。"""

_CONQUEST_ROW_OFF = 134
"""网格首行纵距（分隔线 +16，demo 824）。"""

_DIFF_SLOT_KEYS: "tuple[str, ...]" = ("basic", "advanced", "expert", "master")
"""制霸达成点槽序（BAS→MAS，色取 :data:`_CONQUEST_PROG_COLORS`）。"""


_STAMP_COLORS: "dict[str, tuple[int, int, int]]" = {
    "天地": (151, 86, 219),
    "绝": (66, 158, 226),
    "勇": (238, 152, 40),
    "hard": (232, 86, 105),
    "clear": (106, 122, 138),
    "failed": (232, 86, 105),
}
"""中二章法达成标用色（CLEAR 徽章汉字锚定色；评级档另走 mint）。"""

_NONE_COLOR = (156, 168, 182)
"""未游玩/缺项灰。"""


def _diff_accent(diff_key: str) -> "tuple[int, int, int]":
    return kit.DIFF_SPECS.get(diff_key, kit.DIFF_SPECS["master"])["accent"]


def _stamp_color(stamp: str, played: bool) -> "tuple[int, int, int]":
    if not played:
        return _NONE_COLOR
    if stamp in _STAMP_COLORS:
        return _STAMP_COLORS[stamp]
    return _ACCENT  # 评级档/其他 → mint


def _base(
    height: int,
    title: str,
    sub: str,
    *,
    theme: str,
    footer: str,
) -> Image.Image:
    """动态延展底 + 标题带 + 页脚（song_list 同骨架）。"""
    im = generate_mint_dynamic_bg(PAGE_W, height, theme=theme)
    chara = theme_img_optional("chara_left.png", theme)
    if chara is not None:
        chara.thumbnail((156, 187), Image.Resampling.LANCZOS)
        im.alpha_composite(chara, (1000, 0))
    logo = theme_img_optional("chunithm_cn_2026.png", theme)
    if logo is not None:
        logo.thumbnail((230, 110), Image.Resampling.LANCZOS)
        im.alpha_composite(logo, (20, 20))
    draw_ss_text(
        im,
        (600, _TITLE_Y),
        title,
        f_title,
        52,
        WHITE,
        anchor="mm",
        stroke_width=4,
        stroke_fill=kit.TITLE_STROKE,
    )
    draw_ss_text(
        im,
        (600, _TITLE_Y + 52),
        sub,
        f_title,
        20,
        WHITE,
        anchor="mm",
        stroke_width=2,
        stroke_fill=kit.TITLE_STROKE,
    )
    draw_ss_text(
        im,
        (600, height - 92),
        footer,
        f_title,
        26,
        WHITE,
        anchor="mm",
        stroke_width=3,
        stroke_fill=kit.TITLE_STROKE,
    )
    draw_ss_text(
        im,
        (600, height - 32),
        chu_credit_text(),
        f_main,
        16,
        TEXT_MINT,
        anchor="mm",
        stroke_width=2,
        stroke_fill=WHITE,
    )
    return im


def _table_panel(
    im: Image.Image,
    y0: int,
    y1: int,
    headers: "list[tuple[str, int, int]]",
    *,
    accent: "tuple[int, int, int]",
) -> Image.Image:
    """磨砂面板 + 彩色顶条表头（chart_info 中卡语法；列名居中）。

    ``draw_rect_frosted_panel`` 返回新画布（阴影层 composite），接回后
    就地画表头并返回。"""
    x0, _, x1 = _PANEL
    im = draw_rect_frosted_panel(
        im, (x0, y0, x1, y1), fill_alpha=240, border_grad=False, top_bar=False
    )
    d = ImageDraw.Draw(im)
    d.rectangle(
        [_IN_X0, y0 + 2, _IN_X1 - 1, y0 + _HDR_H - 1], fill=(242, 250, 252, 250)
    )
    d.line(
        [(_IN_X0, y0 + _HDR_H), (_IN_X1 - 1, y0 + _HDR_H)],
        fill=(186, 224, 226, 255),
        width=2,
    )
    for txt, cx0, cx1 in headers:
        d = ImageDraw.Draw(im)
        d.rectangle([cx0, y0 + 2, cx1 - 1, y0 + 6], fill=(*accent, 255))
        d.line(
            [(cx0, y0 + 7), (cx0, y0 + _HDR_H - 1)],
            fill=(214, 234, 236, 200),
            width=1,
        )
        _paste_ink_centered(
            im,
            ((cx0 + cx1) / 2, y0 + 7 + (_HDR_H - 7) / 2),
            txt,
            f_num if txt.isascii() else f_title,
            15,
            (*accent, 255),
        )
    return im


def _zebra(im: Image.Image, y0: int, i: int, row_h: int) -> None:
    if i % 2 == 1:
        ImageDraw.Draw(im).rectangle(
            [_IN_X0, y0, _IN_X1 - 1, y0 + row_h - 1], fill=(238, 250, 249, 190)
        )
    if i > 0:
        ImageDraw.Draw(im).line(
            [(_IN_X0, y0), (_IN_X1 - 1, y0)], fill=(212, 236, 234, 210), width=1
        )


def _page_height(n_rows: int, row_h: int, *, extra: int = 0) -> int:
    return _CHROME_TOP + _HDR_H + n_rows * row_h + _CHROME_BOTTOM + extra


# ---------------------------------------------------------------------------
# 定数表（成绩染色）：定数 | ID | 曲名 | 难度 | 达成标
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 封面网格（完成表/定数表形态 = 薄荷定稿 C2 v3 契约，代码基准
# local/scratch/chu_extract/tune_c2_borders_v3.py）：85×85 切耳框体 +
# 曲绘 77×77 @ (4,4) 溢流压边 + 盖章严格居中 (42.5,42.5)（评级
# Result_Rank 立体字含冷靛影 / CLEAR 徽章 badges_circle 圆章）+
# complete.png 统计栏由 build_complete_stats_bar 定稿生成器直出 +
# 耳标 ID 2× 超采样（f_num 10 + 同色系深阴影）。素材缺失（ui/ 精灵或
# border/complete 主题件）抛 FileNotFoundError → 调用方文本降级链。
# ---------------------------------------------------------------------------


def pack_groups(
    groups: "list[tuple[str, list[dict]]]",
) -> "list[list[tuple[str, list[dict]]]]":
    """节分组 → 页列表：按组序贪心打包，**整组不拆**（凑满即分页；单组
    超限独占一页，谱面零丢弃）。"""
    pages: "list[list[tuple[str, list[dict]]]]" = []
    current: "list[tuple[str, list[dict]]]" = []
    used = 0
    for label, cells in groups:
        rows = _group_rows(cells)
        if current and used + rows > _MAX_ROWS:
            pages.append(current)
            current = []
            used = 0
        current.append((label, cells))
        used += rows
    if current or not pages:
        pages.append(current)
    return pages


def _group_rows(cells: "list[dict]") -> int:
    return (-(-len(cells) // _COLS)) if cells else 0


def _rank_art_for_cell(
    rank_key: str, max_w: "int | None" = None, max_h: "int | None" = None
) -> "Image.Image | None":
    """Result_Rank 立体字按包络缩放（定稿 get_rank_art_for_cell 同构：
    bbox 裁净 → 宽高比分档 70×29 / 58×31 / 44×34）。"""
    art = _ui_sprite(f"rank_art_composed/rank_art_{rank_key}.png")
    if art is None:
        return None
    box = art.getbbox()
    if box:
        art = art.crop(box)
    if max_w is None or max_h is None:
        # C2 定稿包络（按宽高比分档）；显式传参时用调用方包络（rise 卡 63×28）
        ratio = art.width / max(1, art.height)
        if ratio >= 2.3:
            max_w, max_h = 70, 29
        elif ratio >= 1.5:
            max_w, max_h = 58, 31
        else:
            max_w, max_h = 44, 34
    sc = min(max_w / art.width, max_h / art.height)
    return art.resize(
        (max(1, round(art.width * sc)), max(1, round(art.height * sc))),
        Image.Resampling.LANCZOS,
    )


def _circle_for_cell(circle_key: str) -> "Image.Image | None":
    """官方圆章缩放（定稿 get_circle_for_cell 同构：bbox 裁净 → ≤50×46）。"""
    art = _ui_sprite(f"badges_circle/circle_{circle_key}.png")
    if art is None:
        return None
    box = art.getbbox()
    if box:
        art = art.crop(box)
    sc = min(50 / art.width, 46 / art.height)
    return art.resize(
        (max(1, round(art.width * sc)), max(1, round(art.height * sc))),
        Image.Resampling.LANCZOS,
    )


def _render_cell(
    border_im: Image.Image,
    *,
    diff_key: str,
    jacket: Image.Image,
    song_id: str,
    mode: str = "plain",
    rank_key: "str | None" = None,
    circle_key: "str | None" = None,
    kanji: "str | None" = None,
    ds_text: "str | None" = None,
    dots: "list[int] | None" = None,
) -> Image.Image:
    """85×85 单元格（定稿 ``render_cell_v3`` 逐行同构）：曲绘 77×77 @ (4,4)
    → 白罩/黑罩 @ (5,5) 75×75 → 立体字（白罩下冷靛影）或圆章严格居中
    (42.5,42.5) → 框体最后压边 → 右上耳标 (62.5,7.5) 2× 超采样纯数字 ID
    （同色系深阴影 + 白字）。``kanji``：WE 汉字标附加于左下（定稿无此
    要素——中二 WE 谱的 kanji☆star 语境扩展，白字深描边）。``ds_text``：
    左上定数小标 (22.5,7.5)（与耳标对称位、同规格——定数表连续网格形态
    的定数信息位，替代分节标签）。``dots``：难度达成点槽位（制霸表，舞萌
    牌单完成表同构——达标的每个难度槽一枚色点，⌀17 缝 2 底行撑满内窗，
    槽序 BAS→MAS，色 = 页头四难度格同源配色）。"""
    from PIL import ImageFilter

    s = 85
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    jk = jacket.resize((_COVER_SIZE, _COVER_SIZE), Image.Resampling.LANCZOS)
    im.alpha_composite(jk, (_COVER_IN, _COVER_IN))

    cx, cy = 42.5, 42.5
    if mode in ("rank_pass", "rank_fail") and rank_key:
        tint = (255, 255, 255, 152) if mode == "rank_pass" else (18, 24, 38, 152)
        im.alpha_composite(Image.new("RGBA", (75, 75), tint), (5, 5))
        rk = _rank_art_for_cell(rank_key)
        if rk is not None:
            rx = round(cx - rk.width / 2)
            ry = round(cy - rk.height / 2)
            if mode == "rank_pass":
                sh_a = rk.getchannel("A").point(lambda a: int(a * 0.42))
                sh = Image.new("RGBA", rk.size, (42, 48, 86, 255))
                sh.putalpha(sh_a)
                sh = sh.filter(ImageFilter.GaussianBlur(1.4))
                im.alpha_composite(sh, (rx + 1, ry + 2))
            im.alpha_composite(rk, (rx, ry))
    elif mode == "circle_pass" and circle_key:
        im.alpha_composite(Image.new("RGBA", (75, 75), (255, 255, 255, 152)), (5, 5))
        ci = _circle_for_cell(circle_key)
        if ci is not None:
            im.alpha_composite(
                ci, (round(cx - ci.width / 2), round(cy - ci.height / 2))
            )

    im.alpha_composite(border_im, (0, 0))

    if kanji:
        tl = Image.new("RGBA", (85 * 2, 24 * 2), (0, 0, 0, 0))
        ImageDraw.Draw(tl).text(
            (2, 12 * 2),
            kanji,
            font=f_title(13 * 2),
            fill=WHITE,
            anchor="lm",
            stroke_width=2,
            stroke_fill=(36, 46, 68, 235),
        )
        im.alpha_composite(tl.resize((85, 24), Image.Resampling.LANCZOS), (0, 58))

    S = 2
    tl = Image.new("RGBA", (s * S, s * S), (0, 0, 0, 0))
    td = ImageDraw.Draw(tl)
    if dots:
        # 难度达成点（舞萌牌单同构：14×14 圆点、槽序 BAS→MAS、白描边；
        # 内窗底行 y 63..77，色与页头四难度格同源）
        for slot in dots:
            # ⌀17 / 缝 2：四点撑满内窗宽 74/75、底缘贴窗底（用户定：密集观感）
            x0 = round((5.5 + 19 * slot) * S)
            td.ellipse(
                [x0, 62 * S, x0 + 17 * S - 1, 62 * S + 17 * S - 1],
                fill=(*_CONQUEST_PROG_COLORS[_DIFF_SLOT_KEYS[slot]], 255),
                outline=(*WHITE[:3], 235),
                width=S,
            )
    shadow = kit.DIFF_SPECS[diff_key]["shadow"]
    td.text(
        (62.5 * S + 1, 7.5 * S + 1),
        song_id,
        font=f_num(10 * S),
        fill=shadow,
        anchor="mm",
    )
    td.text((62.5 * S, 7.5 * S), song_id, font=f_num(10 * S), fill=WHITE, anchor="mm")
    if ds_text:
        # 左上定数小标（与右上耳标对称位、同规格）
        td.text(
            (22.5 * S + 1, 7.5 * S + 1),
            ds_text,
            font=f_num(10 * S),
            fill=shadow,
            anchor="mm",
        )
        td.text(
            (22.5 * S, 7.5 * S), ds_text, font=f_num(10 * S), fill=WHITE, anchor="mm"
        )
    return Image.alpha_composite(im, tl.resize((s, s), Image.Resampling.LANCZOS))


def _complete_stats_bar(stats: "dict[str, str] | None" = None) -> Image.Image:
    """940×146 完成表统计栏（定稿 ``build_complete_stats_bar`` 逐行同构：
    Row1 CLEAR/ALL(208) + 评级六档(112×6)；Row2 FC/AJ/AJC + F-CHAIN 金/虹 +
    HARD/BRAVE/ABSOLUTE/CATASTROPHY（98×9）。``stats`` 缺席键显空。"""
    from PIL import ImageFilter

    W, H = 940, 146
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    S = 2
    tl = Image.new("RGBA", (W * S, H * S), (0, 0, 0, 0))
    td = ImageDraw.Draw(tl)

    def draw_stat_box(
        x,
        y,
        bw,
        bh,
        label,
        hdr_grad,
        val_txt="",
        lbl_size=12,
        border_col=(170, 212, 224),
        val_col=None,
    ):
        hdr_h = 26
        sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rectangle(
            [x + 2, y + 3, x + bw + 1, y + bh + 2], fill=(64, 104, 130, 38)
        )
        sh = sh.filter(ImageFilter.GaussianBlur(2))
        nonlocal im
        im = Image.alpha_composite(im, sh)

        d = ImageDraw.Draw(im)
        d.rectangle([x, y, x + bw - 1, y + bh - 1], fill=(255, 255, 255, 244))
        if len(hdr_grad) == 2:
            hg = kit.linear_grad_h(bw, hdr_h, hdr_grad[0], hdr_grad[1])
        else:
            hg = kit.linear_grad_h(bw, hdr_h, hdr_grad[0], hdr_grad[1], hdr_grad[2])
        im.alpha_composite(hg, (x, y))
        d = ImageDraw.Draw(im)
        d.rectangle([x, y, x + bw - 1, y + bh - 1], outline=(*border_col, 225), width=2)
        td.text(
            ((x + bw / 2) * S + 1, (y + hdr_h / 2) * S + 1),
            label,
            font=f_num(lbl_size * S),
            fill=(22, 30, 48, 130),
            anchor="mm",
        )
        td.text(
            ((x + bw / 2) * S, (y + hdr_h / 2) * S),
            label,
            font=f_num(lbl_size * S),
            fill=WHITE,
            anchor="mm",
        )
        if val_txt:
            td.text(
                ((x + bw / 2) * S, (y + hdr_h + (bh - hdr_h) / 2) * S),
                val_txt,
                font=f_num(20 * S),
                fill=val_col or DARK_TEXT,
                anchor="mm",
            )

    row1 = [
        (
            "clear_all",
            "CLEAR / ALL",
            208,
            ((40, 186, 156), (62, 162, 224)),
            (56, 178, 176),
            kit.TEXT_MINT,
        ),
        ("s", "S", 112, ((98, 146, 224), (76, 118, 206)), (96, 140, 214), DARK_TEXT),
        ("sp", "S+", 112, ((98, 146, 224), (76, 118, 206)), (96, 140, 214), DARK_TEXT),
        ("ss", "SS", 112, ((248, 164, 48), (234, 128, 28)), (236, 148, 42), DARK_TEXT),
        (
            "sssp_",
            "SS+",
            112,
            ((248, 164, 48), (234, 128, 28)),
            (236, 148, 42),
            DARK_TEXT,
        ),
        (
            "sss",
            "SSS",
            112,
            ((96, 218, 206), (138, 164, 246), (228, 136, 218)),
            (152, 146, 232),
            DARK_TEXT,
        ),
        (
            "sssp",
            "SSS+",
            112,
            ((96, 218, 206), (138, 164, 246), (228, 136, 218)),
            (152, 146, 232),
            DARK_TEXT,
        ),
    ]
    x = 0
    for key, lbl, bw, grad, bcol, vcol in row1:
        draw_stat_box(
            x,
            4,
            bw,
            64,
            lbl,
            grad,
            (stats or {}).get(key, ""),
            lbl_size=13,
            border_col=bcol,
            val_col=vcol,
        )
        x += bw + 10

    row2 = [
        ("fc", "FC", ((246, 178, 36), (228, 138, 20)), (232, 158, 36), 12),
        ("aj", "AJ", ((86, 198, 238), (136, 128, 244)), (112, 162, 238), 12),
        (
            "ajc",
            "AJC",
            ((78, 224, 186), (118, 182, 250), (236, 118, 192)),
            (148, 152, 236),
            12,
        ),
        ("fcn_g", "FULL CHAIN", ((242, 182, 38), (218, 148, 22)), (218, 166, 36), 10),
        (
            "fcn_r",
            "FULL CHAIN",
            ((72, 216, 168), (126, 186, 244), (226, 140, 228)),
            (118, 192, 212),
            10,
        ),
        ("hard", "HARD", ((236, 86, 98), (206, 52, 68)), (218, 72, 86), 12),
        ("brave", "BRAVE", ((166, 76, 212), (124, 46, 178)), (148, 66, 198), 11),
        ("abs", "ABSOLUTE", ((212, 46, 92), (146, 26, 74)), (186, 42, 86), 10),
        ("cata", "CATASTROPHY", ((46, 36, 56), (26, 20, 34)), (222, 48, 92), 8.5),
    ]
    x = 1
    for key, lbl, grad, bcol, lsz in row2:
        draw_stat_box(
            x,
            78,
            98,
            64,
            lbl,
            grad,
            (stats or {}).get(key, ""),
            lbl_size=lsz,
            border_col=bcol,
        )
        x += 98 + 7

    return Image.alpha_composite(im, tl.resize((W, H), Image.Resampling.LANCZOS))


_CONQUEST_TROPHY_FILE: "dict[str, str]" = {
    "spirit": "trophy_02_silver.png",
    "tribute": "trophy_03_gold.png",
    "legend": "trophy_05_rainbow.png",
}
"""称号条通用底框（v3 精灵 608×72 全 10 色之三，2026-12-04 用户拍板：
牌未发放时以「称号框 + 纯文本」拼一枚真称号——银/金/彩对应框色）。"""


def _paste_conquest_title(
    im: Image.Image, text: str, tier_key: str, pos: "tuple[int, int]"
) -> None:
    """称号条拼装（b50 名片称号逐行同构）：官方通用框 → b50 几何（426×50
    槽内文字 2× 超采样 f(17) mm (213,25)，ASCII 走 f_main / CJK 走 f_title，
    墨色 (32,36,52)，truncate 370）→ LANCZOS 到 490×58 牌位槽（与官方牌同
    一缩放口径）。框缺失抛 FileNotFoundError（调用方文本降级链）。"""
    S = 2
    trophy_fn = _CONQUEST_TROPHY_FILE.get(tier_key, "trophy_00_normal.png")
    tr_sp = _ui_sprite(f"trophy_large_608x72/{trophy_fn}")
    if tr_sp is None:
        raise FileNotFoundError(f"chu/ui/trophy_large_608x72/{trophy_fn} 缺失")
    tr_im = tr_sp.resize((426, 50), Image.Resampling.LANCZOS)
    layer = Image.new("RGBA", (426 * S, 50 * S), (0, 0, 0, 0))
    f_tr = (f_main if text.isascii() else f_title)(17 * S)
    show = truncate_px(text, f_tr, 370 * S)
    ImageDraw.Draw(layer).text(
        (213 * S, 25 * S), show, font=f_tr, fill=(32, 36, 52, 255), anchor="mm"
    )
    tr_im.alpha_composite(layer.resize((426, 50), Image.Resampling.LANCZOS))
    im.alpha_composite(tr_im.resize(_CONQUEST_PLATE_BOX, Image.Resampling.LANCZOS), pos)


def _conquest_header(im: Image.Image, header: dict) -> None:
    """版本制覇表页头（定稿场景②逐行同构，绘制于磨砂面板内）：

    版本 Logo ≤156×98 @(58,+16)（thumbnail 等比，素材缺失跳过——宁缺勿错
    代）→ 官方制霸牌 608×72 定稿缩放 490×58 @(228,+20)（``plate_rel`` 缺
    位但 ``plate_text`` 在 → 称号条框 + 纯文本拼装真称号：银/金/彩框色
    （2026-12-04 用户拍板）；两者皆缺抛 FileNotFoundError → 调用方文本降
    级链）
    → 条件行 500×26 f_title(12.5) GRAY_TEXT @(232,+84) → 四难度进度格
    138×76（白底 (242,252,250,245) + 档色描边 2px + 档色头带 22px，label
    f_num(10) 白字 @(69,11) / 计数 f_num(19) 墨色 (44,56,72) @(69,49)）→
    栏内分隔线 (56..1344,+118) 2px (192,234,226)。
    """
    pos = (_CONQUEST_PLATE_POS[0], _CONQUEST_PANEL_TOP + _CONQUEST_PLATE_POS[1])
    plate_rel = header.get("plate_rel")
    if plate_rel:
        plate = _ui_sprite(plate_rel)
        if plate is None:
            raise FileNotFoundError(f"chu/ui/{plate_rel} 缺失")
        plate = plate.resize(_CONQUEST_PLATE_BOX, Image.Resampling.LANCZOS)
        im.alpha_composite(plate, pos)
    elif header.get("plate_text"):
        _paste_conquest_title(
            im, header["plate_text"], header.get("plate_tier", "spirit"), pos
        )
    else:
        raise FileNotFoundError("制霸牌素材与色字称号均缺位")
    logo = chu_assets.version_logo_by_nn(header.get("logo_nn"))
    if logo is not None:
        logo.thumbnail(_CONQUEST_LOGO_BOX, Image.Resampling.LANCZOS)
        im.alpha_composite(
            logo,
            (_CONQUEST_LOGO_POS[0], _CONQUEST_PANEL_TOP + _CONQUEST_LOGO_POS[1]),
        )
    S = 2
    tl = Image.new("RGBA", (500 * S, 26 * S), (0, 0, 0, 0))
    ImageDraw.Draw(tl).text(
        (4 * S, 13 * S),
        header["cond_text"],
        font=f_title(12.5 * S),
        fill=GRAY_TEXT,
        anchor="lm",
    )
    im.alpha_composite(
        tl.resize((500, 26), Image.Resampling.LANCZOS),
        (_CONQUEST_COND_POS[0], _CONQUEST_PANEL_TOP + _CONQUEST_COND_POS[1]),
    )
    d = ImageDraw.Draw(im)
    for pi, (dlbl, cnt_s, col) in enumerate(header["diff_stats"]):
        px0 = _CONQUEST_PROG_POS_X + pi * _CONQUEST_PROG_STEP
        py0 = _CONQUEST_PANEL_TOP + _CONQUEST_PROG_POS_Y
        d.rectangle(
            [px0, py0, px0 + _CONQUEST_PROG_BOX[0], py0 + _CONQUEST_PROG_BOX[1]],
            fill=(242, 252, 250, 245),
            outline=(*col, 220),
            width=2,
        )
        d.rectangle(
            [px0, py0, px0 + _CONQUEST_PROG_BOX[0], py0 + _CONQUEST_PROG_BAND_H],
            fill=(*col, 245),
        )
        tl_p = Image.new(
            "RGBA",
            (_CONQUEST_PROG_BOX[0] * S, _CONQUEST_PROG_BOX[1] * S),
            (0, 0, 0, 0),
        )
        tpd = ImageDraw.Draw(tl_p)
        tpd.text(
            (69 * S, 11 * S),
            dlbl,
            font=f_num(10 * S),
            fill=WHITE,
            anchor="mm",
        )
        tpd.text(
            (69 * S, 49 * S),
            cnt_s,
            # 计数默认数字字体；CJK 计数（预览「待实装」）落标题字
            # 体（f_num 数字字库缺简体字形，豆腐块）
            font=(f_num if cnt_s.isascii() else f_title)(19 * S),
            fill=(44, 56, 72, 255),
            anchor="mm",
        )
        im.alpha_composite(
            tl_p.resize(
                (_CONQUEST_PROG_BOX[0], _CONQUEST_PROG_BOX[1]), Image.Resampling.LANCZOS
            ),
            (px0, py0),
        )
    d.line(
        [
            (56, _CONQUEST_PANEL_TOP + _CONQUEST_SEP_Y),
            (1344, _CONQUEST_PANEL_TOP + _CONQUEST_SEP_Y),
        ],
        fill=(192, 234, 226, 255),
        width=2,
    )


def render_cover_grid(
    page: "list[tuple[str, list[dict]]]",
    *,
    title: str,
    footer: str,
    stats: "dict[str, str] | None" = None,
    show_ds: bool = False,
    header: "dict | None" = None,
    service: "str | None" = None,
    theme: str = kit.DEFAULT_CHU_THEME,
) -> Image.Image:
    """封面网格页拼装（C2 v3 实战 demo 场景①契约）：

    - 标题 f_title(40) 白字冰海蓝描边居中 (700, 98)；
    - ``stats`` 提供时贴 940×146 统计栏（(230,136)，分隔线 y=294）；
    - ``show_ds``：定数表连续网格形态——不分节（标签空段整段铺满），每格
      左上角标定数小标（稀疏节免横向留白）；
    - ``header``（版本制覇表，demo 场景②契约）：制霸页头替代标题/统计栏
      ——版本 Logo ≤156×98 @(58,+16) + 官方牌 608×72→490×58 @(228,+20) +
      条件行 (232,+84) + 四难度进度格 138×76 @(744+i·148,+22) + 栏内分隔
      线 (56..1344,+118)，网格首行 +134（面板上缘 136，对齐①系标题墨迹
      上沿）；键 ``plate_rel``/``logo_nn``/``cond_text``/``diff_stats``；
    - 磨砂面板 (34..1366, top_bar) + 节标签（f_num 30 TEXT_MINT，与节首行
      上下居中）+ 12 列网格（步距 97/96）；
    - cell 组装见 :func:`_render_cell`（stamp → rank_pass/circle_pass/plain
      三态；``kanji`` = WE 汉字标）。封面为同步读（缓存/占位），在线预热
      由调用方 ``ensure_jackets`` 先行；素材缺失抛 FileNotFoundError。
    """
    gh = (
        sum(_group_rows(cells) for _, cells in page) * _GRID_STEP_Y
        + max(0, len(page) - 1) * _GROUP_GAP
    )
    pad = _GROUP_GAP  # 面板内上下留白 = 等级节间距（30px，对称，用户定）
    if header is not None:
        grid_top = _CONQUEST_PANEL_TOP
        row_off = _CONQUEST_ROW_OFF
    else:
        grid_top = 350 + pad
        row_off = pad
    grid_bottom = grid_top + row_off + gh + pad
    height = grid_bottom + 128  # 页码行 + 署名条 + 底缘（随 grid_top 同步 +20）
    im = generate_mint_dynamic_bg(_GRID_W, height, theme=theme)
    if header is None:
        # 页头无 Logo/立绘（C2 v3 demo 契约：标题 + 统计栏裸排，顶部装饰交由
        # 动态底的顶饰/星光自然承担；b50 的 286 Logo 是名片卡专属）
        draw_ss_text(
            im,
            (700, 138),
            title,
            f_title,
            40,
            WHITE,
            anchor="mm",
            stroke_width=5,
            stroke_fill=kit.TITLE_STROKE,
        )
        if stats is not None:
            bar_off = grid_top - 340
            im.alpha_composite(_complete_stats_bar(stats), (230, _BAR_POS[1] + bar_off))
            sep = theme_img("separator.png", theme)
            im.alpha_composite(
                sep.resize((1332, 18), Image.Resampling.LANCZOS),
                (34, _SEP_Y + bar_off),
            )
    im = draw_rect_frosted_panel(
        im,
        (_PANEL_X[0], grid_top, _PANEL_X[1], grid_bottom),
        fill_alpha=226,
        border_grad=True,
        top_bar=True,
        shadow_alpha=38,
    )
    if header is not None:
        _conquest_header(im, header)
    cur = grid_top + row_off
    for label, cells in page:
        if label:  # 定数表连续网格形态以空标签整段铺满（稀疏节免留白）
            tl = Image.new("RGBA", (130 * 2, 85 * 2), (0, 0, 0, 0))
            ImageDraw.Draw(tl).text(
                (65 * 2, 42.5 * 2),
                label,
                font=f_num(30 * 2),
                fill=TEXT_MINT,
                anchor="mm",
            )
            im.alpha_composite(
                tl.resize((130, 85), Image.Resampling.LANCZOS), (46, cur)
            )
        for idx, cell in enumerate(cells):
            r, c = divmod(idx, _COLS)
            x = _START_X + c * _GRID_STEP_X
            y = cur + r * _GRID_STEP_Y
            cover = chu_assets.jacket_image(cell["song_id"], theme=theme)
            # 盖章三态由调用方显式给出（舞萌评级完成表同构：恒画评级字，
            # 白罩=达标 / 黑罩=未达标；定数表 = plain 纯封面，C2 demo 同款）
            mode = cell.get("mode", "plain")
            rank_key = cell.get("rank_key")
            circle_key = cell.get("circle_key")
            # 制霸表单格 = base 中性框（舞萌牌单完成表同构，diff_key 取代表
            # 难度 master 仅供耳标阴影配色）
            border = (
                theme_img("border_table_base.png", theme)
                if cell.get("base_frame")
                else theme_img(f"border_{cell['diff_key']}.png", theme)
            )
            im.alpha_composite(
                _render_cell(
                    border,
                    diff_key=cell["diff_key"],
                    jacket=cover,
                    song_id=str(cell["song_id"]),
                    mode=mode,
                    rank_key=rank_key,
                    circle_key=circle_key,
                    kanji=cell.get("kanji"),
                    ds_text=f"{cell['ds']:.1f}" if show_ds and cell.get("ds") else None,
                    dots=cell.get("dots"),
                ),
                (x, y),
            )
        cur += _group_rows(cells) * _GRID_STEP_Y + _GROUP_GAP

    # 页码信息行（网格下方一行）+ 署名磨砂条（demo (240,1284,1160,1326)
    # 契约：条内 = chu_credit_text(service)、f_main 按定稿——署名恒 ASCII
    # （NICKNAME 部署值 furina）；页码含中文走 f_title）
    draw_ss_text(
        im,
        (700, grid_bottom + 30),
        footer,
        f_title,
        22,
        WHITE,
        anchor="mm",
        stroke_width=3,
        stroke_fill=kit.TITLE_STROKE,
    )
    fp = _FOOTER_PANEL
    im = draw_rect_frosted_panel(
        im,
        (fp[0], height + fp[1], fp[2], height + fp[3]),
        fill_alpha=232,
        border_grad=True,
        shadow_alpha=32,
    )
    tl = Image.new("RGBA", (920 * 2, 42 * 2), (0, 0, 0, 0))
    ImageDraw.Draw(tl).text(
        (460 * 2, 21 * 2),
        chu_credit_text(service),
        font=f_main(15 * 2),
        fill=TEXT_MINT,
        anchor="mm",
    )
    im.alpha_composite(
        tl.resize((920, 42), Image.Resampling.LANCZOS), (fp[0], height + fp[1])
    )
    return im


def render_progress(
    rows: "list[dict]", *, title: str, theme: str = kit.DEFAULT_CHU_THEME
) -> Image.Image:
    """版本进度：CN 批次分区行 + 渐变进度条（码降序）。

    ``rows`` 条目：``{name, code, played, total}``；``title`` 含合计
    （「全库 · 12/345（3.5%）」）。
    """
    row_h = 48
    height = _page_height(len(rows), row_h)
    im = _base(
        height,
        "版本进度",
        title,
        theme=theme,
        footer="分区 = 国服批次（谱面级版本码降序）",
    )
    y0 = _CHROME_TOP
    headers = [
        ("批次", 52, 402),
        ("码", 402, 502),
        ("游玩/总数", 502, 652),
        ("进度", 662, 1032),
        ("达成率", 1032, 1148),
    ]
    im = _table_panel(im, y0, y0 + _HDR_H + len(rows) * row_h, headers, accent=_ACCENT)
    bar_x0, bar_x1 = 672, 1022
    for i, r in enumerate(rows):
        ry = y0 + _HDR_H + i * row_h
        cy = ry + row_h / 2.0
        _zebra(im, ry, i, row_h)
        draw_ss_text(
            im,
            (64, cy),
            truncate_px(r["name"], f_main(15), 330),
            f_main,
            15,
            DARK_TEXT,
            anchor="lm",
        )
        _paste_ink_centered(im, (452, cy), str(r["code"]), f_num, 13, GRAY_TEXT)
        _paste_ink_centered(
            im, (577, cy), f"{r['played']}/{r['total']}", f_num, 15, DARK_TEXT
        )
        # 进度条：浅色轨道 + mint→冰青渐变填充（宽 = pct）
        pct = r["played"] / r["total"] if r["total"] else 0.0
        by = int(cy) - 8
        ImageDraw.Draw(im).rounded_rectangle(
            [bar_x0, by, bar_x1, by + 16], radius=8, fill=(226, 240, 240, 255)
        )
        if pct > 0:
            fill_w = max(16, round((bar_x1 - bar_x0) * pct))
            bar = linear_grad_h(fill_w, 16, (64, 214, 178), (112, 196, 246))
            im.alpha_composite(bar, (bar_x0, by))
        draw_ss_text(im, (1090, cy), f"{pct:.1%}", f_num, 15, _ACCENT, anchor="rm")
    return im


# ---------------------------------------------------------------------------
# 成绩列表：Ra | SCORE | 评级/连击徽章 | CLEAR | 难度 | ID | 曲名
# ---------------------------------------------------------------------------


def render_score_list(
    rows: "list[dict]", *, title: str, theme: str = kit.DEFAULT_CHU_THEME
) -> Image.Image:
    """成绩列表行卡（mint 表格 + b50 官方徽章精灵）。

    ``rows`` 条目：``{ra, score, rank, fc, clear, diff_key, song_id, title}``
    （rating 降序；rank/fc 为枚举、None 跳过徽章）。
    """
    row_h = 48
    height = _page_height(len(rows), row_h)
    im = _base(
        height,
        "成绩列表",
        title,
        theme=theme,
        footer=f"共 {len(rows)} 条 · rating 降序",
    )
    y0 = _CHROME_TOP
    headers = [
        ("Ra", 52, 172),
        ("SCORE", 172, 382),
        ("评级", 382, 470),
        ("连击", 480, 568),
        ("CLEAR", 578, 698),
        ("难度", 698, 818),
        ("ID", 818, 898),
        ("曲名", 898, 1148),
    ]
    im = _table_panel(
        im, y0, y0 + _HDR_H + len(rows) * row_h, headers, accent=(66, 158, 226)
    )
    for i, r in enumerate(rows):
        ry = y0 + _HDR_H + i * row_h
        cy = ry + row_h / 2.0
        _zebra(im, ry, i, row_h)
        ra = r["ra"]
        _paste_ink_centered(
            im, (112, cy), f"{ra:.2f}" if ra is not None else "-", f_num, 16, TEXT_MINT
        )
        _paste_ink_centered(im, (277, cy), f"{r['score']:,}", f_num, 16, DARK_TEXT)
        rank: "ChuRankType | None" = r["rank"]
        if rank is not None:
            im.alpha_composite(_rank_badge(rank, (74, 22)), (389, int(cy) - 11))
        fc: "ChuFullComboType | None" = r["fc"]
        if fc is not None:
            im.alpha_composite(_lamp_badge(fc, (74, 22)), (487, int(cy) - 11))
        clear: "str | None" = r["clear"]
        if clear:
            color = _STAMP_COLORS.get(clear, DARK_TEXT)
            _paste_ink_centered(
                im, (638, cy), clear, f_num if clear.isascii() else f_title, 14, color
            )
        _paste_ink_centered(
            im, (758, cy), r["diff_key"].upper(), f_num, 13, _diff_accent(r["diff_key"])
        )
        _paste_ink_centered(im, (858, cy), str(r["song_id"]), f_num, 13, GRAY_TEXT)
        draw_ss_text(
            im,
            (910, cy),
            truncate_px(r["title"], f_main(15), 226),
            f_main,
            15,
            DARK_TEXT,
            anchor="lm",
        )
    return im


# ---------------------------------------------------------------------------
# 推分推荐：双行行卡（# + 曲名 + 增益 / 难度定数 + 当前 → 目标）
# ---------------------------------------------------------------------------


def render_recommend(
    rows: "list[dict]", *, theme: str = kit.DEFAULT_CHU_THEME
) -> Image.Image:
    """推分推荐 Top N：边际 rating 增益降序（C3 中二口径）。

    ``rows`` 条目：``{idx, title, diff_key, ds, score, rating, target_score,
    target_rating, gain}``。
    """
    row_h = 64
    height = _page_height(len(rows), row_h, extra=10)
    im = _base(
        height,
        "推分推荐",
        "边际 rating 增益（推到 SSS+ 1,009,000）",
        theme=theme,
        footer=f"Top {len(rows)} · 增益 = 定数 + 2.15 − 当前 rating",
    )
    y0 = _CHROME_TOP
    headers = [("#", 52, 102), ("曲名", 102, 702), ("当前 → 目标", 702, 1148)]
    im = _table_panel(
        im, y0, y0 + _HDR_H + len(rows) * row_h, headers, accent=(238, 152, 40)
    )
    for i, r in enumerate(rows):
        ry = y0 + _HDR_H + i * row_h
        _zebra(im, ry, i, row_h)
        # 行 1：# + 曲名 + 右侧增益
        cy1 = ry + 22.0
        _paste_ink_centered(im, (77, cy1), str(r["idx"]), f_num, 18, TEXT_MINT)
        draw_ss_text(
            im,
            (114, cy1),
            truncate_px(r["title"], f_main(16), 560),
            f_main,
            16,
            DARK_TEXT,
            anchor="lm",
        )
        gain = r["gain"]
        draw_ss_text(im, (1130, cy1), f"＋{gain:.2f}", f_num, 18, _ACCENT, anchor="rm")
        # 行 2：难度定数 + 当前 → 目标
        cy2 = ry + 46.0
        diff_s = f"{r['diff_key'].upper()} {r['ds']:.1f}"
        draw_ss_text(
            im,
            (114, cy2),
            diff_s,
            f_num,
            13,
            _diff_accent(r["diff_key"]),
            anchor="lm",
        )
        route = (
            f"{r['score']:,}（{r['rating']:.2f}）→ SSS+ "
            f"{r['target_score']:,}（{r['target_rating']:.2f}）"
        )
        draw_ss_text(im, (420, cy2), route, f_num, 13, GRAY_TEXT, anchor="lm")
    return im


__all__ = [
    "PAGE_W",
    "pack_groups",
    "render_cover_grid",
    "render_progress",
    "render_recommend",
    "render_score_list",
]


# ---------------------------------------------------------------------------
# 行卡分段页（成绩列表 / 进度三段 / 推分推荐——舞萌 draw_score_list /
# draw_plan 同构：C1 行卡 5 列 × 4 行 = 20/段，title_lengthen 段头 + 计数，
# design.png 页脚署名；进度未游玩段用 border 封面网格）
# ---------------------------------------------------------------------------

_CARD_STEP_X, _CARD_STEP_Y = 276, 114
"""行卡网格（舞萌 table_layout.SCORE_ROW_COL_STEP/GAP：276/114 步进）。"""

_CARD_START_X = 16
_CARD_COLS = 5
_SECTION_HEAD = 140
"""段头高（舞萌 draw_score_list：段头条 y+20、行卡自 y+140 起）。"""


def _card_section_height(n: int) -> int:
    rows = (-(-n // _CARD_COLS)) if n else 0
    return _SECTION_HEAD + rows * _CARD_STEP_Y


def render_card_sections(
    sections: "list[tuple[str, list[dict]]]",
    *,
    title: str,
    footer: str,
    service: "str | None" = None,
    theme: str = kit.DEFAULT_CHU_THEME,
) -> Image.Image:
    """行卡分段页（舞萌 ``draw_score_list`` 逐项同构）：

    - 段头：C5 ``title_lengthen.png``（450×100）**1:1** 贴 (475, y+20)，
      文案 f_title 28 居中 (700, y+67)；行卡自 y+140 起；
    - 行卡网格：``SCORE_ROW_START_X=16`` / ``COL_STEP=276`` / ``GAP=114``
      （舞萌 table_layout 同源）5 列 × N 行 = 20/段；
    - 页脚：C5 ``design.png``（1000×90）**1:1** (200, height−153) + 文案
      f_title 25 (700, height−110) + 署名 f_title 25 (700, height−35) 描边 2。
    """
    from .b50 import render_score_card

    content_end = 180 + sum(_card_section_height(len(r)) for _, r in sections)
    height = content_end + 180  # design.png 贴 height-153，须留出其下 90 高
    im = generate_mint_dynamic_bg(_GRID_W, height, theme=theme)
    draw_ss_text(
        im,
        (700, 138),
        title,
        f_title,
        40,
        WHITE,
        anchor="mm",
        stroke_width=5,
        stroke_fill=kit.TITLE_STROKE,
    )
    cards_bg = {dk: theme_img(f"b50_score_{dk}.png", theme) for dk in kit.DIFF_KEYS_5}
    cards_bg["worlds_end"] = theme_img("b50_score_worlds_end.png", theme)
    bar = theme_img("title_lengthen.png", theme)  # C5 450×100 1:1，勿缩放
    y = 180
    for head, rows in sections:
        im.alpha_composite(bar, (475, y + 20))
        draw_ss_text(im, (700, y + 67), head, f_title, 28, DARK_TEXT, anchor="mm")
        for i, item in enumerate(rows):
            r, c = divmod(i, _CARD_COLS)
            card = render_score_card(cards_bg[item["diff_key"]], idx_num=0, **item)
            im.alpha_composite(
                card,
                (
                    _CARD_START_X + c * _CARD_STEP_X,
                    y + _SECTION_HEAD + r * _CARD_STEP_Y,
                ),
            )
        y += _card_section_height(len(rows))
    im.alpha_composite(theme_img("design.png", theme), (200, height - 153))
    draw_ss_text(im, (700, height - 110), footer, f_title, 25, DARK_TEXT, anchor="mm")
    draw_ss_text(
        im,
        (700, height - 35),
        chu_credit_text(service),
        f_title,
        25,
        DARK_TEXT,
        anchor="mm",
        stroke_width=2,
        stroke_fill=WHITE,
    )
    return im


def render_progress_sections(
    completed: "list[dict]",
    unfinished: "list[dict]",
    notplayed: "list[dict]",
    *,
    title: str,
    goal: str,
    service: "str | None" = None,
    theme: str = kit.DEFAULT_CHU_THEME,
) -> Image.Image:
    """进度三段总览（舞萌 ``draw_plan`` 逐项同构）：

    - 段头：``_section_title`` 同构——C5 ``title_lengthen`` 1:1 贴
      (475, y−47)、文案 f_title 25 居中 (700, y)；行卡自 y+63 起；
    - 已完成/未完成 = C1 行卡段（5 列 276/114 网格）；
    - 未游玩 = ``_while_pic`` 同构封面小卡：20 列 × 步距 65、起点 x=55，
      曲绘 55×55、难度框外扩 4px（border_* 缩 63）、id 小字 (x+36, y+3)；
    - 页脚：design.png 1:1 + 剩余数文案 + 署名（舞萌 _footer 坐标）。
    """
    from .b50 import render_score_card

    comp, unf = completed[:30], unfinished[:30]
    n_rows = (-(-len(notplayed) // 20)) if notplayed else 0
    grid_h = 63 + n_rows * 65 + 20
    height = 160 + sum(_card_section_height(len(r)) for r in (comp, unf)) + grid_h + 160
    im = generate_mint_dynamic_bg(_GRID_W, height, theme=theme)
    draw_ss_text(
        im,
        (700, 138),
        title,
        f_title,
        40,
        WHITE,
        anchor="mm",
        stroke_width=5,
        stroke_fill=kit.TITLE_STROKE,
    )
    cards_bg = {dk: theme_img(f"b50_score_{dk}.png", theme) for dk in kit.DIFF_KEYS_5}
    cards_bg["worlds_end"] = theme_img("b50_score_worlds_end.png", theme)
    bar = theme_img("title_lengthen.png", theme)

    def _section(y: int, text: str) -> None:
        im.alpha_composite(bar, (475, y - 47))
        draw_ss_text(im, (700, y), text, f_title, 25, DARK_TEXT, anchor="mm")

    y = 97
    for head, rows in (
        (f"已完成谱面「{len(completed)}」个", comp),
        (f"未完成谱面「{len(unfinished)}」个", unf),
    ):
        _section(y, head)
        for i, item in enumerate(rows):
            r, c = divmod(i, _CARD_COLS)
            card = render_score_card(cards_bg[item["diff_key"]], idx_num=0, **item)
            im.alpha_composite(
                card,
                (_CARD_START_X + c * _CARD_STEP_X, y + 63 + r * _CARD_STEP_Y),
            )
        y += _card_section_height(len(rows))
    _section(y, f"未游玩谱面「{len(notplayed)}」个")
    for i, cell in enumerate(notplayed):
        r, c = divmod(i, 20)
        x = 55 + c * 65
        yy = y + 63 + r * 65
        cover = chu_assets.jacket_image(cell["song_id"], theme=theme)
        im.alpha_composite(cover.resize((55, 55), Image.Resampling.LANCZOS), (x, yy))
        border = theme_img(f"border_{cell['diff_key']}.png", theme)
        b = border.resize((63, 63), Image.Resampling.LANCZOS)
        im.alpha_composite(b, (x - 4, yy - 4))
        draw_ss_text(
            im,
            (x + 36, yy + 3),
            str(cell["song_id"]),
            f_num,
            12,
            _diff_accent(cell["diff_key"]),
            anchor="mm",
        )
    im.alpha_composite(theme_img("design.png", theme), (200, height - 153))
    remaining = len(unfinished) + len(notplayed)
    draw_ss_text(
        im,
        (700, height - 110),
        f"剩余「{remaining}」个谱面未完成「{goal}」",
        f_title,
        25,
        DARK_TEXT,
        anchor="mm",
    )
    draw_ss_text(
        im,
        (700, height - 35),
        chu_credit_text(service),
        f_title,
        25,
        DARK_TEXT,
        anchor="mm",
        stroke_width=2,
        stroke_fill=WHITE,
    )
    return im


def _rise_card(item: dict, theme: str) -> Image.Image:
    """推分宽卡 460×150（舞萌 ``rise_score_*.png`` 同尺寸、卡内相对坐标
    全部取自 ``_while_rise_pic``：封面 80@(25,41)、旧/新评级章 63×28@(115/275,82)、
    标题 (112,44)、旧/新达成率 (180/340,71)、旧/新 Ra (215/385,96)、
    ID (115,124)、等级 (285,124)、Ra+增益 (360,124)）。"""
    from PIL import ImageFilter

    w, h = 460, 150
    accent = _diff_accent(item["diff_key"])
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rectangle([3, 4, w - 1, h - 1], fill=(64, 108, 134, 40))
    sh = sh.filter(ImageFilter.GaussianBlur(3))
    im.alpha_composite(sh)
    d = ImageDraw.Draw(im)
    d.rectangle(
        [0, 0, w - 2, h - 5],
        fill=(255, 255, 255, 246),
        outline=(*accent, 220),
        width=2,
    )
    d.rectangle([2, 2, w - 4, 6], fill=(*accent, 245))
    im.alpha_composite(
        chu_assets.jacket_image(item["song_id"], theme=theme).resize(
            (80, 80), Image.Resampling.LANCZOS
        ),
        (25, 41),
    )
    # 旧/新评级章（Result_Rank 立体字，63×28 包络）
    for rel_x, display in ((115, item.get("old_rank")), (275, item.get("new_rank"))):
        art = _rank_art_for_cell(display, 63, 28) if display else None
        if art is not None:
            im.alpha_composite(art, (rel_x, 82))
    # 难度小标（中二无 SD/DX 型别，位置放难度缩写）
    d.rectangle([210, 114, 270, 136], fill=(*accent, 235))
    draw_ss_text(im, (240, 125), item["diff_label"], f_num, 12, WHITE, anchor="mm")
    draw_ss_text(
        im,
        (112, 44),
        truncate_px(item["title"], f_title(17), 200),
        f_title,
        17,
        accent,
        anchor="lm",
    )
    draw_ss_text(
        im, (115, 124), f"ID: {item['song_id']}", f_num, 18, accent, anchor="lm"
    )
    draw_ss_text(im, (180, 71), item["old_ach"], f_num, 23, DARK_TEXT, anchor="mm")
    draw_ss_text(
        im, (215, 96), f"Ra: {item['old_ra']}", f_num, 16, GRAY_TEXT, anchor="mm"
    )
    draw_ss_text(im, (340, 71), item["new_ach"], f_num, 23, TEXT_MINT, anchor="mm")
    draw_ss_text(
        im, (385, 96), f"Ra: {item['new_ra']}", f_num, 16, TEXT_MINT, anchor="mm"
    )
    draw_ss_text(
        im, (285, 124), f"ds:{item['ds']:.1f}", f_num, 17, DARK_TEXT, anchor="lm"
    )
    draw_ss_text(
        im, (360, 124), f"Ra +{item['gain']:.2f}", f_num, 17, DARK_TEXT, anchor="lm"
    )
    return im


def render_rise_sections(
    old_items: "list[dict]",
    new_items: "list[dict]",
    *,
    footer: str,
    service: "str | None" = None,
    theme: str = kit.DEFAULT_CHU_THEME,
) -> Image.Image:
    """推分推荐（舞萌 ``draw_rise`` 同构）：旧/新版本两栏，每栏宽卡 460×150、
    起点 (200,120)/(700,120)、步距 140；栏头 title.png 273×80 @ (314/814,30)
    + 文案 18pt (450/950,68)；页脚免责文案 25pt + 署名 18pt。
    """
    n = max(len(old_items), len(new_items))
    content_end = 120 + (n - 1) * 140 + 150 if n else 120
    height = content_end + 160
    im = generate_mint_dynamic_bg(_GRID_W, height, theme=theme)
    cap = theme_img("title.png", theme).resize((273, 80), Image.Resampling.LANCZOS)
    for base_x, cap_x, cap_cx, label, items in (
        (200, 314, 450, "旧版本谱面推荐", old_items),
        (700, 814, 950, "新版本谱面推荐", new_items),
    ):
        im.alpha_composite(cap, (cap_x, 50))
        draw_ss_text(im, (cap_cx, 88), label, f_title, 18, DARK_TEXT, anchor="mm")
        for i, item in enumerate(items[:5]):
            im.alpha_composite(_rise_card(item, theme), (base_x + 30, 140 + i * 140))
    draw_ss_text(
        im,
        (700, height - 84),
        "「谱面推荐不使用任何算法，仅供参考」",
        f_title,
        25,
        DARK_TEXT,
        anchor="mm",
    )
    draw_ss_text(
        im,
        (700, height - 36),
        chu_credit_text(service),
        f_title,
        18,
        DARK_TEXT,
        anchor="mm",
        stroke_width=2,
        stroke_fill=WHITE,
    )
    return im
