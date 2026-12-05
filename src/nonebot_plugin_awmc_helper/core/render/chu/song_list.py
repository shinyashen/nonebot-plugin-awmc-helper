"""搜歌列表渲染（C7 定稿曲卡 408×128 双列网格，查歌族多结果出口）。

单卡版式（spec §2 C7 定稿）：74×74 曲绘 + 右上微破框动态版本 Logo +
曲名/曲师 + 迷你节拍器 BPM·分类行 + 底通栏 ID + 5 格独立定数条（294×23，
ULTIMA 纯黑深暗块 / 无谱浅灰 `-` / WE 柔彩全宽条）。页面拼装对标舞萌
``render/song.py::draw_song_list``（mint 动态底两列网格 + 标题/页码/署名）。
"""

from PIL import Image, ImageDraw

from . import kit, chart_info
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
    soft_we_texture,
    theme_img_optional,
    _paste_ink_centered,
    generate_mint_dynamic_bg,
)

PER_PAGE = 24
"""列表每页曲卡数（双列 12 行，舞萌 25/页口径的双列变体）。"""


def draw_ultima_mini_block(
    cw: int, h: int, val: str, variant: str = "U1"
) -> Image.Image:
    """55×23 小尺寸 ULTIMA 定数块（定稿 U1：纯黑深炭纯块，零红框零斜条）。"""
    S = 4
    w4, h4 = cw * S, h * S
    im4 = linear_grad_h(w4, h4, (32, 24, 34), (20, 16, 24))
    d4 = ImageDraw.Draw(im4)
    if variant == "U2":
        im4 = linear_grad_h(w4, h4, (36, 30, 48), (24, 20, 36))
        d4 = ImageDraw.Draw(im4)
        c = int(h4 * 0.34)
        d4.polygon([(0, 0), (c, 0), (0, c)], fill=(236, 52, 98, 255))
        d4.polygon([(w4, h4), (w4 - c, h4), (w4, h4 - c)], fill=(236, 52, 98, 255))
    elif variant == "U3":
        im4 = linear_grad_h(w4, h4, (36, 30, 48), (24, 20, 36))
        d4 = ImageDraw.Draw(im4)
        d4.rectangle([0, h4 - 2 * S, w4 - 1, h4 - 1], fill=(236, 52, 98, 255))
    elif variant == "U4":
        im4 = linear_grad_h(w4, h4, (34, 28, 46), (22, 18, 34))
        d4 = ImageDraw.Draw(im4)
        d4.polygon(
            [(0, h4), (10 * S, h4), (18 * S, 0), (8 * S, 0)], fill=(236, 52, 98, 125)
        )
        d4.polygon(
            [(w4 - 16 * S, h4), (w4 - 10 * S, h4), (w4 - 2 * S, 0), (w4 - 8 * S, 0)],
            fill=(236, 52, 98, 95),
        )

    im1 = im4.resize((cw, h), Image.Resampling.LANCZOS)
    # 23px 奇高精确中点 11.0 与 9px 奇高数字形成 7px/7px 上下对称
    _paste_ink_centered(im1, (cw / 2.0, (h - 1) / 2.0 + 0.5), val, f_num, 13, WHITE)
    return im1


def make_sl_diff_v2(
    diffs: "list[str | None]",
    *,
    w: int = 294,
    h: int = 23,
    gap: int = 4,
    ultima_variant: str = "U1",
    is_we: bool = False,
    we_label: str = "WORLD'S END  狂 ☆☆☆☆☆",
    theme: str = kit.DEFAULT_CHU_THEME,
) -> Image.Image:
    """5 格独立定数条（WE 柔彩全宽 / 缺谱浅灰 `-` / ULTIMA 深黑块）。"""
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    cy_txt = (h - 1) / 2.0 + 0.5
    if is_we:
        we_bg = soft_we_texture(w, h, theme)
        glaze = Image.new("RGBA", (w, h), (28, 38, 72, 128))
        im = Image.alpha_composite(we_bg, glaze)
        ImageDraw.Draw(im).rectangle(
            [0, 0, w - 1, h - 1], outline=(112, 198, 242, 235), width=1
        )
        _paste_ink_centered(im, (w / 2.0, cy_txt), we_label, f_title, 12, WHITE)
        return im

    bw = (w - 4 * gap) // 5
    for i, dk in enumerate(kit.DIFF_KEYS_5):
        x0 = i * (bw + gap)
        x1 = (w - 1) if i == 4 else (x0 + bw - 1)
        cw = x1 - x0 + 1
        val = diffs[i] if i < len(diffs) else None
        if val is None:
            ImageDraw.Draw(im).rectangle(
                [x0, 0, x1, h - 1],
                fill=(230, 238, 244, 235),
                outline=(200, 212, 222, 220),
                width=1,
            )
            _paste_ink_centered(
                im, (x0 + cw / 2.0, cy_txt), "-", f_num, 13, (156, 168, 182, 255)
            )
            continue
        if dk == "ultima":
            im.alpha_composite(
                draw_ultima_mini_block(cw, h, val, variant=ultima_variant), (x0, 0)
            )
        else:
            im.alpha_composite(
                linear_grad_h(cw, h, *kit.DIFF_SPECS[dk]["grad"]), (x0, 0)
            )
            _paste_ink_centered(im, (x0 + cw / 2.0, cy_txt), val, f_num, 13, WHITE)
    return im


def render_song_card_v2(
    song: dict, *, ultima_variant: str = "U1", theme: str = kit.DEFAULT_CHU_THEME
) -> "tuple[Image.Image, Image.Image, tuple[int, int]]":
    """单卡实装：返回 (408×128 曲卡, 右上微破框版本 Logo, 相对偏移)。

    底板读素材包定稿产物 ``song_card.png``（与运行时重画逐像素同源）。"""
    card = theme_img("song_card.png", theme)
    if card.size != (408, 128):
        card = card.resize((408, 128), Image.Resampling.LANCZOS)

    # 上左 74×74 曲绘垂直居中于上雪白区（中心 y=48.5）
    card.alpha_composite(
        song["jacket"].resize((74, 74), Image.Resampling.LANCZOS), (12, 12)
    )
    ImageDraw.Draw(card).rectangle(
        [11, 11, 86, 86], outline=(146, 210, 216, 220), width=1
    )

    # 上右：曲名（留右上 Logo 位）+ 曲师 + 迷你节拍器 BPM·分类行
    t_show = truncate_px(song["title"], f_main(17), 208)
    draw_ss_text(card, (99, 25), t_show, f_main, 17, DARK_TEXT, anchor="lm")

    a_show = truncate_px(song["artist"], f_main(11.5), 290)
    draw_ss_text(card, (99, 49), a_show, f_main, 11.5, GRAY_TEXT, anchor="lm")

    metro = chart_info.make_metronome_icon(18)
    card.alpha_composite(metro, (99, 64))
    meta_str = f"BPM {song['bpm']}  ·  {song['genre']}"
    meta_w = f_title(12).getlength(meta_str)
    _paste_ink_centered(
        card, (122 + meta_w / 2.0, 73.5), meta_str, f_title, 12, TEXT_MINT
    )

    # 底部通栏：左 ID + 右 5 格定数条
    _paste_ink_centered(card, (49, 107.5), f"ID {song['id']}", f_num, 12, TEXT_MINT)
    sl = make_sl_diff_v2(
        song["diffs"],
        ultima_variant=ultima_variant,
        is_we=song.get("is_we", False),
        we_label=song.get("we_label", ""),
        theme=theme,
    )
    card.alpha_composite(sl, (99, 96))

    # 右上动态版本 Logo 微破框浮贴
    if song.get("ver_logo") is not None:
        vl = chart_info.fit_chu_version_logo(
            song["ver_logo"], (84, 42), min_h=28, min_w=62
        )
        return card, vl, (402 - vl.width, -10)
    return card, Image.new("RGBA", (1, 1)), (0, 0)


def draw_song_list(
    rows: "list[dict]",
    page: int = 1,
    per_page: int = PER_PAGE,
    *,
    total: "int | None" = None,
    jp_note: str = "",
    theme: str = kit.DEFAULT_CHU_THEME,
) -> Image.Image:
    """列表页拼装：mint 动态底 + 双列曲卡网格 + 标题/页码/署名。

    ``rows`` 为 :mod:`.adapt` 拼好的**当前页**曲卡 dict（含 jacket/ver_logo
    注入），分页切片由调用方先行完成（本函数不再二次切片）；
    ``total`` = 搜索结果**全量**曲数，页脚「第 n/N 页 · 共 X 首」据此算
    总页数——只传当前页 dict 时必须一并传入，否则按本页条数算、多页结果
    的页脚恒显「第 1/1 页」；缺省按 ``len(rows)`` 计。
    """
    count = len(rows) if total is None else total
    total_pages = max(1, -(-count // per_page))
    page = max(1, min(page, total_pages))
    page_rows = rows

    lines = -(-len(page_rows) // 2)
    height = 200 + lines * 145 + 200
    im = generate_mint_dynamic_bg(1200, height, theme=theme)

    chara = theme_img_optional("chara_left.png", theme)
    if chara is not None:
        chara.thumbnail((156, 187), Image.Resampling.LANCZOS)
        im.alpha_composite(chara, (1000, 0))
    logo = theme_img_optional("chunithm_cn_2026.png", theme)
    if logo is not None:
        logo.thumbnail((230, 110), Image.Resampling.LANCZOS)
        im.alpha_composite(logo, (20, 20))

    draw = ImageDraw.Draw(im)
    draw.text(
        (600, 70),
        "曲目列表",
        font=f_title(55),
        fill=WHITE,
        anchor="mm",
        stroke_width=4,
        stroke_fill=kit.TITLE_STROKE,
    )

    x_gap, y_gap, start_x, start_y = 460, 145, 120, 200
    for num, song in enumerate(page_rows):
        row, col = divmod(num, 2)
        x = start_x + col * x_gap
        y = start_y + row * y_gap
        card, vl, vo = render_song_card_v2(song, theme=theme)
        im.alpha_composite(card, (x, y))
        if vl.width > 1:
            im.alpha_composite(vl, (x + vo[0], y + vo[1]))

    footer = f"第 {page}/{total_pages} 页 · 共 {count} 首"
    if jp_note:
        footer += f" · {jp_note}"
    draw_ss_text(
        im,
        (600, height - 100),
        footer,
        f_title,
        32,
        WHITE,
        anchor="mm",
        stroke_width=3,
        stroke_fill=kit.TITLE_STROKE,
    )
    draw_ss_text(
        im,
        (600, height - 34),
        chu_credit_text(),
        f_main,
        16,
        TEXT_MINT,
        anchor="mm",
        stroke_width=2,
        stroke_fill=WHITE,
    )
    return im


__all__ = ["PER_PAGE", "draw_song_list", "make_sl_diff_v2", "render_song_card_v2"]
