"""单曲成绩卡渲染（minfo 中二态，C3）：定稿薄荷直角双栏卡（1200×900）。

左栏曲元信息（曲绘/分类/版本 Logo/曲名/曲师/ID·BPM 双格）+ 右栏 **5 主
难度固定成绩行**（BASIC→ULTIMA，行高固定 122px，``DIFF_LIST_5`` 定数循环，
无谱位画灰行）。**WE 谱行不绘制**：定稿 C3 为 5 行开放式底线，WE 展示属
未落地的可选增补——配对结果仍含 WE 谱，供「是否游玩过」判定与后续增补。
成绩键匹配单源 :func:`match_song_scores`：普通谱 ``(song_id, difficulty)``、
WE 谱 ``we_id``/宿主 id 双形态（与条件组合查询的键口径一致，落雪成绩 id
的 WE 语义以双键覆盖）。

数据入参全部为纯模型（ChuSongData/ChuScore），渲染函数不触库不触网
（曲绘经 :func:`song_scores_bytes` 预热后注入）。
"""

from typing import TYPE_CHECKING, cast

from PIL import Image, ImageDraw, ImageFilter

from . import kit
from . import assets as chu_assets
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
    draw_rect_frosted_panel,
    generate_mint_dynamic_bg,
)
from ..tools import image_to_bytes
from ...games.chunithm.enums import rank_of_score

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


DIFF_LIST_5: "list[tuple[str, str, tuple[int, int, int]]]" = [
    ("basic", "BASIC", (36, 194, 134)),
    ("advanced", "ADVANCED", (246, 158, 34)),
    ("expert", "EXPERT", (238, 78, 92)),
    ("master", "MASTER", (162, 88, 232)),
    ("ultima", "ULTIMA", (36, 32, 46)),
]
"""C3 v3 难度行配置（tune_c3_play_info_v3 的 c3.DIFF_LIST 同源）。"""

_LG_CORE_OFFSET: "dict[int, tuple[int, int]]" = {276: (4, 4), 272: (2, 2), 270: (3, 4)}
"""官方 badges_result_lg 可见主体裁净偏移（raw 画布 276×48 / 272×44 两类，
统一裁 268×40 再等比缩 160×24——tune_c3_play_info_v3 定稿）。"""


def _mint_base_900(theme: str) -> Image.Image:
    """1200×900 薄荷动态底（kit.generate_mint_dynamic_bg，与定稿
    build_mint_base_1200x900 同一素材组合）。"""
    return generate_mint_dynamic_bg(1200, 900, theme=theme)


def _draw_header_footer(im: Image.Image, theme: str, service: "str | None") -> None:
    """顶栏（左上 2026 Logo + 居中「遊玩詳情」+ 右上 Uni 齐腰渐隐）+ 页脚署名。"""
    logo = theme_img("chunithm_cn_2026.png", theme)
    lbb = logo.getbbox()
    if lbb:
        logo = logo.crop(lbb)
    logo.thumbnail((238, 146), Image.Resampling.LANCZOS)
    im.alpha_composite(logo, (40, 14 + (142 - logo.height) // 2))
    draw_ss_text(
        im,
        (600, 84),
        "遊玩詳情",
        f_title,
        48,
        WHITE,
        anchor="mm",
        stroke_width=5,
        stroke_fill=kit.TITLE_STROKE,
    )
    uni = theme_img("chara.png", theme)
    bust = uni.crop((0, 0, uni.width, int(uni.height * 0.56)))
    bust.thumbnail((210, 212), Image.Resampling.LANCZOS)
    alpha = bust.getchannel("A").copy()
    px = alpha.load()
    assert px is not None  # PIL stub：L 通道 load() 恒非 None
    fade = 24
    for y in range(bust.height - fade, bust.height):
        k = max(0.0, (bust.height - 1 - y) / fade)
        for x in range(bust.width):
            px[x, y] = int(cast(int, px[x, y]) * k)
    bust.putalpha(alpha)
    im.alpha_composite(bust, (960, 6))
    draw_ss_text(
        im,
        (600, 862),
        chu_credit_text(service),
        f_main,
        16,
        TEXT_MINT,
        anchor="mm",
        stroke_width=2.5,
        stroke_fill=WHITE,
    )


def _draw_left_column(
    im: Image.Image,
    *,
    jacket: Image.Image,
    ver_logo: "Image.Image | None",
    title: str,
    artist: str,
    genre: str,
    song_id: str,
    bpm: str,
    x0: int = 62,
    col_w: int = 340,
) -> None:
    """左栏（定稿 draw_left_song_column 逐行同构，x0=62/col_w=340）。"""
    fx0 = x0 + (col_w - 324) // 2
    fy0 = 196
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).rectangle(
        [fx0 + 4, fy0 + 5, fx0 + 328, fy0 + 329], fill=(64, 108, 134, 48)
    )
    sh = sh.filter(ImageFilter.GaussianBlur(4))
    im.alpha_composite(sh)
    im.alpha_composite(
        linear_grad_h(324, 324, (92, 232, 198), (118, 200, 248), (188, 146, 246)),
        (fx0, fy0),
    )
    d = ImageDraw.Draw(im)
    d.rectangle([fx0 + 4, fy0 + 4, fx0 + 319, fy0 + 319], fill=(255, 255, 255, 255))
    im.alpha_composite(
        jacket.resize((310, 310), Image.Resampling.LANCZOS), (fx0 + 7, fy0 + 7)
    )
    # 分类标 + 版本 Logo 独立一行
    # 中文分类须用 f_title 测宽（Rodin 无简中字形，f_num.getlength 偏小会截字）
    gw = int((f_title if not genre.isascii() else f_num)(13).getlength(genre)) + 20
    d = ImageDraw.Draw(im)
    d.rectangle(
        [fx0, 544, fx0 + gw, 570],
        fill=(234, 249, 246, 255),
        outline=(92, 200, 184, 230),
        width=2,
    )
    kit._paste_ink_centered(
        im,
        (fx0 + gw / 2, 557),
        genre,
        f_num if genre.isascii() else f_title,
        13,
        TEXT_MINT,
    )
    if ver_logo is not None:
        vl = ver_logo.copy()
        vbb = vl.getbbox()
        if vbb:
            vl = vl.crop(vbb)
        vl.thumbnail((134, 56), Image.Resampling.LANCZOS)
        im.alpha_composite(vl, (fx0 + 324 - vl.width, 557 - vl.height // 2))
    # 曲名（≤322px 单行；超长两行不断字）+ 曲师
    f_t = f_main(22)
    if f_t.getlength(title) <= 322:
        draw_ss_text(im, (fx0, 610), title, f_main, 22, DARK_TEXT, anchor="lm")
        art_y = 646
    else:
        cut = len(title)
        while cut > 1 and f_t.getlength(title[:cut]) > 322:
            cut -= 1
        line1 = title[:cut]
        line2 = truncate_px(title[cut:], f_t, 322)
        draw_ss_text(im, (fx0, 604), line1, f_main, 21, DARK_TEXT, anchor="lm")
        draw_ss_text(im, (fx0, 632), line2, f_main, 21, DARK_TEXT, anchor="lm")
        art_y = 666
    art_show = truncate_px(artist, f_main(15), 322)
    draw_ss_text(im, (fx0, art_y), art_show, f_main, 15, GRAY_TEXT, anchor="lm")
    # 底部 ID / BPM 双格（154 宽、16 间距）
    d = ImageDraw.Draw(im)
    bw = 154
    for i, (lbl, val) in enumerate((("ID", song_id), ("BPM", bpm))):
        bx0 = fx0 + i * (bw + 16)
        d.rectangle(
            [bx0, 718, bx0 + bw, 790],
            fill=(240, 251, 249, 242),
            outline=(186, 228, 222, 255),
            width=2,
        )
        d.rectangle([bx0, 718, bx0 + bw, 742], fill=(64, 184, 166, 235))
        draw_ss_text(im, (bx0 + bw / 2, 730), lbl, f_num, 13, WHITE, anchor="mm")
        draw_ss_text(im, (bx0 + bw / 2, 766), val, f_num, 22, DARK_TEXT, anchor="mm")


def _ultima_line(w: int, h: int = 4) -> Image.Image:
    """ULTIMA 底线 v3（4px 同规格；红斜条仅前端 ~180px、密度减半）。"""
    S = 4
    W4, H4 = w * S, h * S
    im4 = Image.new("RGBA", (W4, H4), (34, 30, 48, 250))
    d4 = ImageDraw.Draw(im4)
    slashes = [
        (0, 26, (238, 52, 98, 255)),
        (52, 34, (238, 52, 98, 255)),
        (116, 20, (238, 52, 98, 235)),
        (156, 14, (238, 52, 98, 190)),
    ]
    skew = int(H4 * 1.15)
    for xb, sw, col in slashes:
        x0 = xb * S
        sw4 = sw * S
        d4.polygon(
            [(x0, H4), (x0 + sw4, H4), (x0 + sw4 + skew, 0), (x0 + skew, 0)],
            fill=col,
        )
    return im4.resize((w, h), Image.Resampling.LANCZOS)


def _hollow_slot(w: int = 160, h: int = 24) -> Image.Image:
    """纯空心灯条占位槽（定稿：淡薄荷雾底 + 浅灰蓝 2px 直角细框 + 内高光）。"""
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rectangle(
        [0, 0, w - 1, h - 1],
        fill=(236, 245, 248, 128),
        outline=(172, 198, 210, 215),
        width=2,
    )
    d.rectangle([2, 2, w - 3, h - 3], outline=(255, 255, 255, 160), width=1)
    return im


def _lamp_core(name: str, w: int = 160, h: int = 24) -> "Image.Image | None":
    """官方大号灯条：按 raw 宽取偏移裁 268×40 可见主体，再等比缩 160×24。"""
    from .b50 import _ui_sprite

    raw = _ui_sprite(f"badges_result_lg/{name}.png")
    if raw is None:
        return None
    ox, oy = _LG_CORE_OFFSET.get(raw.width, (2, 2))
    core = raw.crop((ox, oy, ox + 268, oy + 40))
    return core.resize((w, h), Image.Resampling.LANCZOS)


_CLEAR_LAMP: "dict[str, str]" = {
    "clear": "lg_CLEAR",
    "hard": "lg_HARD",
    "brave": "lg_BRAVE",
    "absolute": "lg_ABSOLUTE",
    "catastrophy": "lg_CATASTROPHY",
}
_FC_LAMP: "dict[str, str]" = {
    "fullcombo": "lg_FC",
    "alljustice": "lg_AJ",
    "alljusticecritical": "lg_AJC",
}
_RANK_FILE = {"SSS+": "SSSp", "SS+": "SSp", "S+": "Sp"}


def _rank_art_row(
    display: str, max_w: int = 98, max_h: int = 36
) -> "Image.Image | None":
    """行内 Result_Rank 立体字（定稿 get_rank_art_h：bbox 裁净 + 98×36 包络）。"""
    from .b50 import _ui_sprite

    key = _RANK_FILE.get(display, display)
    if not key:
        return None
    art = _ui_sprite(f"rank_art_composed/rank_art_{key}.png")
    if art is None:
        return None
    bb = art.getbbox()
    if bb:
        art = art.crop(bb)
    sc = min(max_w / art.width, max_h / art.height)
    return art.resize(
        (max(1, round(art.width * sc)), max(1, round(art.height * sc))),
        Image.Resampling.LANCZOS,
    )


def render_song_scores(
    row: "ChuSongData",
    pairs: "list[tuple[ChuChartData, ChuScore | None]]",
    *,
    theme: str = kit.DEFAULT_CHU_THEME,
    service: "str | None" = None,
) -> Image.Image:
    """单曲游玩成绩卡（薄荷定稿 C3 v3 `build_play_info_v3` 逐行同构）：

    1200×900 动态底 + 磨砂主板 (44,166,1156,822) + 顶栏/页脚；左栏
    x0=62/col_w=340（曲绘 324 框 + 310 图、分类/版本 Logo 行、双行曲名、
    曲师、ID/BPM 154 双格）；右栏 5 难度行 ry=192+i*122：色块+定数框
    (574..634)、底线 y=ry+99 宽 681（ULTIMA 收敛斜纹版）、cy=ry+63 主行
    （分数 452 lm 30px / 评级字居中 x=722 + 冷靛影 / ra_dx 盒 796 / 双长
    灯条 x=970 上 CLEAR 下 FC，空心槽定稿）。
    """
    im = _mint_base_900(theme)
    im = draw_rect_frosted_panel(
        im,
        (44, 166, 1156, 822),
        fill_alpha=230,
        border_grad=True,
        top_bar=True,
        shadow_alpha=46,
    )
    _draw_header_footer(im, theme, service)
    d = ImageDraw.Draw(im)
    d.line([(424, 196), (424, 792)], fill=(198, 234, 228, 235), width=2)

    from .assets import version_logo_image

    _draw_left_column(
        im,
        jacket=chu_assets.jacket_image(row.id, theme=theme),
        ver_logo=version_logo_image(row, theme=theme),
        title=row.title,
        artist=row.artist,
        genre=row.genre_cn or row.genre_jp or "-",
        song_id=str(row.id),
        bpm=str(row.bpm),
        x0=62,
        col_w=340,
    )

    rx0, rx1 = 450, 1130
    row_w = rx1 - rx0 + 1
    ult_line = _ultima_line(row_w, h=4)
    slot_empty = _hollow_slot()
    charts = {c.difficulty.value: c for c, _ in pairs if not c.is_we}
    score_of = {c.difficulty.value: s for c, s in pairs if not c.is_we}
    for i, (dk, dlabel, drgb) in enumerate(DIFF_LIST_5):
        ry = 192 + i * 122
        chart = charts.get(i)
        score = score_of.get(i)
        has_chart = chart is not None
        bar_c = drgb if has_chart else (168, 178, 192)
        d = ImageDraw.Draw(im)
        d.rectangle([rx0, ry, rx0 + 124, ry + 26], fill=(*bar_c, 245))
        if dk == "ultima" and has_chart:
            d.rectangle([rx0, ry, rx0 + 6, ry + 26], fill=(238, 52, 98, 255))
        draw_ss_text(im, (rx0 + 62, ry + 13), dlabel, f_num, 13, WHITE, anchor="mm")
        ds_txt = "-"
        if chart is not None and chart.level_value is not None:
            ds_txt = f"{chart.level_value:.1f}"
        d.rectangle(
            [rx0 + 124, ry, rx0 + 184, ry + 26],
            fill=(255, 255, 255, 248),
            outline=(*bar_c, 230),
            width=2,
        )
        draw_ss_text(
            im, (rx0 + 154, ry + 13), ds_txt, f_num, 14, (*bar_c, 255), anchor="mm"
        )
        line_y = ry + 99
        if dk == "ultima" and has_chart:
            im.alpha_composite(ult_line, (rx0, line_y))
        else:
            d.rectangle([rx0, line_y, rx1, line_y + 3], fill=(*bar_c, 240))
        cy = ry + 63
        if not has_chart:
            draw_ss_text(
                im,
                ((rx0 + rx1) / 2, cy),
                "没有该难度",
                f_title,
                24,
                (152, 166, 182, 255),
                anchor="mm",
            )
            continue
        if score is None:
            draw_ss_text(
                im,
                ((rx0 + rx1) / 2, cy),
                "未游玩",
                f_title,
                24,
                (110, 158, 166, 255),
                anchor="mm",
            )
            continue
        draw_ss_text(
            im, (rx0 + 2, cy), f"{score.score:,}", f_num, 30, DARK_TEXT, anchor="lm"
        )
        rank = score.rank or rank_of_score(score.score)
        from ...games.chunithm.combo import RATE_DISPLAY

        art = _rank_art_row(RATE_DISPLAY.get(rank, ""))
        if art is not None:
            rkx, rky = 722 - art.width // 2, int(cy) - art.height // 2
            sh_a = art.getchannel("A").point(lambda a: int(a * 0.36))
            sh = Image.new("RGBA", art.size, (42, 48, 86, 255))
            sh.putalpha(sh_a)
            sh = sh.filter(ImageFilter.GaussianBlur(1.4))
            im.alpha_composite(sh, (rkx + 1, rky + 2))
            im.alpha_composite(art, (rkx, rky))
        box = theme_img("ra_dx.png", theme)
        im.alpha_composite(box, (796, int(cy) - 27))
        ra_s = f"{score.rating:.2f}" if score.rating is not None else ""
        op_s = f"{score.over_power:.2f}" if score.over_power else ""
        if ra_s:
            kit._paste_ink_centered(
                im,
                (796 + 92.5, int(cy) - 27 + 14.0),
                ra_s,
                f_num,
                16,
                (34, 146, 132, 255),
            )
        if op_s:
            kit._paste_ink_centered(
                im,
                (796 + 92.5, int(cy) - 27 + 39.5),
                op_s,
                f_main,
                13,
                (116, 90, 196, 255),
            )
        lx = 970
        clear_key = (
            _CLEAR_LAMP.get(score.clear.value) if score.clear is not None else None
        )
        fc_key = (
            _FC_LAMP.get(score.full_combo.value)
            if score.full_combo is not None
            else None
        )
        lamp = _lamp_core(clear_key) if clear_key else None
        im.alpha_composite(lamp if lamp is not None else slot_empty, (lx, int(cy) - 27))
        lamp_fc = _lamp_core(fc_key) if fc_key else None
        im.alpha_composite(
            lamp_fc if lamp_fc is not None else slot_empty, (lx, int(cy) + 3)
        )
    return im


async def song_scores_bytes(
    row: "ChuSongData",
    pairs: "list[tuple[ChuChartData, ChuScore | None]]",
    *,
    theme: str = kit.DEFAULT_CHU_THEME,
    service: "str | None" = None,
) -> bytes:
    """成绩卡异步渲染入口（预热曲绘后出 PNG 字节）。"""
    await chu_assets.ensure_jackets([(row.id, row.image)])
    return image_to_bytes(
        render_song_scores(row, pairs, theme=theme, service=service).convert("RGB")
    )
