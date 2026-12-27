"""曲目相关绘图：谱面信息卡、搜索结果列表、随机谱面结果。

搜索列表图为 Hoshino core/image/song.py::song_list 版式移植：PRiSM 装饰底 +
毛玻璃卡 + 两列曲卡网格（``song_card.png`` 底、80×80 曲绘、版本 logo、
SD/DX 徽章、难度条定数、BPM/分类行）。每页条数沿用本项目 25/页口径
（Hoshino PAGE_SIZE=14 属其翻页 UX，非坐标），网格几何随条数自适应。
"""

from PIL import Image, ImageDraw
from maimai_py import Song, SongType, LevelIndex

from .fonts import FONT_HAN, FONT_MONO, FONT_RODIN, font
from .tools import (
    WHITE,
    CELL_COVER_80,
    DIFF_TEXT_COLORS,
    fit_text,
    text_size,
    fit_height,
    credit_text,
    rounded_mask,
    image_to_bytes,
    theme_text_color,
    truncate_hoshino,
    generate_frosted_card,
    tricolor_gradient_prism_plus,
)
from ..utils import paginate
from .assets import assets
from .nb_chart import major_type_of, chart_version_of, paste_version_logo
from .theme_card import theme_bg, draw_credit
from ...constants import (
    GENRE_TO_ZH,
    THEME_CIRCLE,
    DEFAULT_THEME,
    ds_text,
    version_zh,
    chart_display_id,
)

LEVEL_COLORS = {
    LevelIndex.BASIC: "#22bb5b",
    LevelIndex.ADVANCED: "#fb9a0f",
    LevelIndex.EXPERT: "#f64861",
    LevelIndex.MASTER: "#a45eeb",
    LevelIndex.ReMASTER: "#ba5cf5",
}

CARD_BG = "#f2f3f5"
CARD_W = 720


def draw_song_card(song: Song, id_override: int | None = None) -> Image.Image:
    """绘制谱面信息卡：曲绘 + 基本信息 + 各难度谱面数据。

    ``id_override``：谱面级展示 id（查分器 id 形状）。曲级卡不传，显示根 id；
    代表具体谱面的卡（随机谱面等）应传 :func:`chart_display_id` 的结果。
    """
    diffs = [
        d for d in song.get_difficulties() if d.type in (SongType.STANDARD, SongType.DX)
    ]
    diffs.sort(key=lambda d: (d.type != SongType.STANDARD, d.level_index.value))
    utage = song.get_difficulties(SongType.UTAGE)

    cover_size = 200
    row_h = 42
    header_h = cover_size + 40
    body_h = row_h * (len(diffs) + len(utage)) + 24 + (30 if utage else 0)
    card_h = header_h + body_h + 16

    img = Image.new("RGBA", (CARD_W, card_h), CARD_BG)
    draw = ImageDraw.Draw(img)

    # —— 头部：曲绘 + 标题信息 ——
    cover = assets.cover(song.id).resize((cover_size, cover_size))
    cover = Image.composite(
        cover, Image.new("RGBA", cover.size, CARD_BG), rounded_mask(cover.size, 12)
    )
    img.paste(cover, (20, 20), cover)

    f_title = font(30)
    f_text = font(24)
    f_small = font(20)
    x = cover_size + 40
    y = 26
    draw.text(
        (x, y),
        f"{song.id if id_override is None else id_override}",
        font=font(26, FONT_MONO),
        fill="#8a8f99",
    )
    y += 40
    draw.text(
        (x, y),
        fit_text(song.title, f_title, CARD_W - x - 24),
        font=f_title,
        fill="#333",
    )
    y += 44
    draw.text(
        (x, y),
        fit_text(f"曲师：{song.artist}", f_text, CARD_W - x - 24),
        font=f_text,
        fill="#666",
    )
    y += 36
    genre = GENRE_TO_ZH.get(song.genre, song.genre.value)
    bpm_text = f"分类：{genre}　BPM：{song.bpm}　版本：{version_zh(song.version)}"
    draw.text(
        (x, y), fit_text(bpm_text, f_small, CARD_W - x - 24), font=f_small, fill="#666"
    )

    # —— 难度行 ——
    f_lvl = font(24, FONT_MONO)
    y = header_h
    for diff in diffs:
        color = LEVEL_COLORS.get(diff.level_index, "#999")
        draw.rounded_rectangle((20, y, 132, y + row_h - 8), 8, fill=color)
        # 单谱面类型缩写经 major_type_of 派生（diffs 已过滤为标准/DX 两型，
        # 以谱面自身类型为偏好时判定结果与 diff.type 逐字等价）
        is_sd = major_type_of(song, diff.type) == SongType.STANDARD
        type_abbr = "SD" if is_sd else "DX"
        lvl_name = f"{type_abbr} {diff.level}"
        lvl_w = text_size(lvl_name, f_lvl)[0]
        draw.text((20 + (112 - lvl_w) // 2, y + 5), lvl_name, font=f_lvl, fill="#fff")
        info = (
            f"{ds_text(diff.level_value)}　"
            f"TAP {diff.tap_num}　HOLD {diff.hold_num}　"
            f"SLIDE {diff.slide_num}　TOUCH {diff.touch_num}　BRK {diff.break_num}　"
            # 谱师缺省（真实数据 SD BASIC/ADVANCED 常无谱师）按「0 即 -」约定画 -
            f"谱师 {fit_text(diff.note_designer or '-', f_small, 150)}"
        )
        draw.text((152, y + 4), info, font=f_small, fill="#555")
        y += row_h
    for diff in utage:
        draw.rounded_rectangle((20, y, 132, y + row_h - 8), 8, fill="#c79b5f")
        lvl_name = f"宴 {diff.level}"
        lvl_w = text_size(lvl_name, f_lvl)[0]
        draw.text((20 + (112 - lvl_w) // 2, y + 5), lvl_name, font=f_lvl, fill="#fff")
        kanji = getattr(diff, "kanji", "")
        desc = fit_text(getattr(diff, "description", ""), f_small, 300)
        draw.text((152, y + 4), f"[{kanji}] {desc}", font=f_small, fill="#555")
        y += row_h

    return img


def list_entries(songs: list[Song]) -> "list[tuple[Song, SongType]]":
    """查歌列表条目展开：双谱曲拆 SD/DX 两行（2026-11-13 用户拍板）。

    Hoshino/NB 数据模型中双谱歌曲本就是两个条目（各带类型/版本/谱面表），
    合并视图一行带过时行卡只能画主类型的徽章与定数，版本 logo 取曲级最小
    版本会与徽章错代（bpm查歌 240 实测：411 初音ミクの消失 DX 行配 PiNK
    logo）。展开 per-type 条目后行内 id/徽章/定数/版本全部按类型自洽
    （``id 411``、``id 10411`` 与行信息一一对应），与别名流「条目展开」
    及详卡 ``chart_version_of`` 的 per-type 语义对齐。

    条目规则：有标准谱 → STANDARD 条、有 DX 谱 → DX 条（SD 前 DX 后，与
    详卡 SD 优先排序一致）。纯宴曲不产出条目（2026-11-14 用户拍板：查歌族
    不搜宴谱，上游 ``SongService._songs_of_scope`` 已排除，此处为渲染侧
    不变量双保险）；宿主曲挂宴谱只出普通谱条目（宴谱经 6 位 id 召唤）。
    展开**必须发生在分页/计数之前**：调用方一并消费条目数，避免图文计数错位。
    """
    entries: "list[tuple[Song, SongType]]" = []
    for song in songs:
        if song.difficulties.standard:
            entries.append((song, SongType.STANDARD))
        if song.difficulties.dx:
            entries.append((song, SongType.DX))
    return entries


def list_entry_id(song: Song, entry_type: SongType) -> int:
    """列表条目展示 id（查分器 id 形状，:func:`chart_display_id` 单源）：
    SD=根 id、DX=根 id+10000。"""
    return chart_display_id(song, song.get_difficulties(entry_type)[0])


def draw_song_list(
    entries: "list[tuple[Song, SongType]]",
    page: int = 1,
    per_page: int = 25,
    *,
    theme: str = DEFAULT_THEME,
) -> Image.Image:
    """搜索结果列表图（Hoshino song_list 版式，默认 25 条/页）。

    入参为 :func:`list_entries` 展开后的 ``(曲, 条目类型)`` 条目：徽章/定数/
    版本 logo/展示 id 按条目类型取侧，版本即该类型组登场版本
    （:func:`chart_version_of` 语义）。
    """
    page_data, total = paginate(entries, page, per_page)
    if not page_data:  # 页码越界回落末页（Hoshino clamp 同语义）
        page = total
        page_data = entries[(page - 1) * per_page : page * per_page]

    lines = -(-len(page_data) // 2)  # 两列行数（Hoshino sum(divmod(n,2)) 同值）
    height = 200 + lines * 145 + 200

    if theme == THEME_CIRCLE:
        im = theme_bg(theme, height, width=1000)
    else:
        # PRiSM 装饰底为 Hoshino song_list 版式的 1000 宽变体：各素材的
        # 缩放与摆放同 1400 宽版式**刻意不同源**，勿合并。
        im = tricolor_gradient_prism_plus(1000, height)
        im.alpha_composite(assets.pic("aurora.png").resize((1000, 174)))
        im.alpha_composite(assets.pic("bg_shines.png").resize((1000, 442)))
        pattern = assets.pic("pattern.png").resize((1000, 256))
        for h in range(height // 256 + 1):
            im.alpha_composite(pattern, (0, (256 + 6) * h))
        im.alpha_composite(
            assets.pic("rainbow.png").resize((550, 288)), (225, height - 435)
        )
        im.alpha_composite(
            assets.pic("rainbow_bottom.png").resize((786, 164)), (107, height - 260)
        )

    im = generate_frosted_card(im, (50, 150, 950, 150 + lines * 145 + 100), alpha=0.2)
    chara = assets.pic("chara_left.png", theme)
    if theme == THEME_CIRCLE:
        chara = fit_height(chara, 187)
        im.alpha_composite(chara, (956 - chara.width, 0))
    else:
        im.alpha_composite(chara.resize((156, 187)), (800, 0))
    if theme == THEME_CIRCLE:
        logo = assets.pic_optional("logo.png", theme)
    else:
        im.alpha_composite(assets.pic("moon.png").resize((120, 120)), (60, 20))
        logo = assets.pic_optional("maimai でらっくす PRiSM PLUS.png")
    if logo is not None:
        im.alpha_composite(logo.resize((210, 101)), (15, 20))
    draw = ImageDraw.Draw(im)
    text_color = theme_text_color(theme)

    x_gap, y_gap, start_x, start_y = 450, 145, 70, 200
    for num, (song, entry_type) in enumerate(page_data):
        row, col = divmod(num, 2)
        x = start_x + col * x_gap
        y = start_y + row * y_gap

        im.alpha_composite(assets.pic("song_card.png"), (x, y))
        im.alpha_composite(
            assets.cover(song.id).resize(CELL_COVER_80), (x + 10, y + 10)
        )
        # 条目类型即行卡的谱面侧：版本 logo 取该类型组登场版本
        # （chart_version_of），不用曲级最小版本（旧实测：411 DX 行配 PiNK logo）
        paste_version_logo(
            im,
            chart_version_of(song, entry_type == SongType.STANDARD),
            (x + 315, y - 30, 104, 50),
        )
        if badge := assets.type_badge(
            "SD" if entry_type == SongType.STANDARD else "DX", (40, 15)
        ):
            im.alpha_composite(badge, (x + 50, y + 75))
        im.alpha_composite(assets.pic("sl_diff.png"), (x + 100, y + 95))
        draw.text(
            (x + 50, y + 105),
            str(list_entry_id(song, entry_type)),
            font=font(15, FONT_RODIN),
            fill=text_color,
            anchor="mm",
        )
        title = truncate_hoshino(song.title, 20)
        draw.text(
            (x + 100, y + 25),
            title,
            font=font(20, FONT_RODIN),
            fill=text_color,
            anchor="lm",
        )
        artist = truncate_hoshino(song.artist, 26)
        draw.text(
            (x + 100, y + 50),
            artist,
            font=font(12, FONT_RODIN),
            fill=text_color,
            anchor="lm",
        )
        draw.text(
            (x + 100, y + 80),
            f"BPM: {song.bpm}",
            font=font(15, FONT_RODIN),
            fill=text_color,
            anchor="lm",
        )
        draw.text(
            (x + 230, y + 80),
            GENRE_TO_ZH.get(song.genre, song.genre.value),
            font=font(12, FONT_HAN),
            fill=text_color,
            anchor="lm",
        )
        # 条目类型定侧：只画该类型组的定数
        for diff in song.get_difficulties(entry_type):
            # 难度配色单源 tools.DIFF_TEXT_COLORS（0-3 白、ReM 紫）
            color = DIFF_TEXT_COLORS[diff.level_index.value]
            draw.text(
                (x + 125 + 50 * diff.level_index.value, y + 105),
                ds_text(diff.level_value),
                font=font(15, FONT_RODIN),
                fill=color,
                anchor="mm",
            )

    draw.text(
        (500, 70),
        "曲目列表",
        font=font(55, FONT_RODIN),
        fill=text_color,
        anchor="mm",
        stroke_width=3,
        stroke_fill=WHITE,
    )
    draw.text(
        (500, height - 100),
        f"Page {page}/{total}",
        font=font(35, FONT_RODIN),
        fill=text_color,
        anchor="mm",
        stroke_width=3,
        stroke_fill=WHITE,
    )
    draw_credit(
        draw, 500, height - 30, credit_text(), color=text_color, size=18, stroke=3
    )
    return im


def song_card_bytes(song: Song) -> bytes:
    return image_to_bytes(draw_song_card(song))


def song_list_bytes(
    entries: "list[tuple[Song, SongType]]",
    page: int = 1,
    per_page: int = 25,
    *,
    theme: str = DEFAULT_THEME,
) -> bytes:
    return image_to_bytes(draw_song_list(entries, page, per_page, theme=theme))
